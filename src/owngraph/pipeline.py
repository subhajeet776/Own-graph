"""End-to-end Task 002 pipeline runner: Audit -> GLEIF -> Resolution -> Wikidata -> Validation."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from owngraph.ingestion import (
    GleifPipeline,
    RateLimitedHttpClient,
    WikidataPipeline,
    build_cache_from_task001_raw,
)
from owngraph.models import make_stable_id
from owngraph.resolution import (
    EntityCandidate,
    ResolutionQuery,
    resolve_entity,
)
from owngraph.validation import audit_task_001, validate_canonical_dataset

logger = logging.getLogger(__name__)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def run_identity_resolution_benchmark(gleif_result: Any) -> list[dict[str, Any]]:
    """Run the 6 explicit Part B deterministic identity-resolution test cases."""
    pool: list[EntityCandidate] = []
    # Map entity_id -> identifiers & aliases for realistic candidate pool.
    id_by_ent: dict[str, dict[str, tuple[str | None, str]]] = {}
    for ident in gleif_result.identifiers.values():
        id_by_ent.setdefault(ident.entity_id, {})[ident.scheme.value] = (ident.authority, ident.value)
    alias_by_ent: dict[str, list[str]] = {}
    for al in gleif_result.aliases.values():
        alias_by_ent.setdefault(al.entity_id, []).append(al.alias_name)

    for ent in gleif_result.entities.values():
        ids = id_by_ent.get(ent.entity_id, {})
        lei = ids.get("LEI", (None, None))[1]
        reg_auth, reg_val = ids.get("CIN") or ids.get("REG_AUTHORITY_ID") or (None, None)
        cat = "BRANCH" if ent.entity_type.value == "BRANCH" else "GENERAL"
        pool.append(
            EntityCandidate(
                entity_id=ent.entity_id,
                legal_name=ent.canonical_name,
                lei=lei,
                registration_authority=reg_auth,
                registration_id=reg_val,
                jurisdiction=ent.jurisdiction,
                entity_category=cat,
                aliases=tuple(alias_by_ent.get(ent.entity_id, [])),
            )
        )

    # Synthetic candidate without registration_id + conflicting-ID test cases against real pool.
    missing_reg_pool = [
        EntityCandidate(
            entity_id="ent_missing_reg_test",
            legal_name="EXAMPLE UNREGISTERED TRUST",
            lei="254900CQRUY3YNAVV168",
            registration_authority="RA888888",
            registration_id=None,
            jurisdiction="IN",
            entity_category="GENERAL",
        )
    ]

    scenarios: list[tuple[str, ResolutionQuery, list[EntityCandidate]]] = [
        (
            "1_mahindra_ampersand_vs_and",
            ResolutionQuery(legal_name="Mahindra & Mahindra Limited", jurisdiction="IN", entity_category="GENERAL"),
            pool,
        ),
        (
            "2a_tcs_india_with_constraints",
            ResolutionQuery(legal_name="Tata Consultancy Services Limited", jurisdiction="IN", entity_category="GENERAL"),
            pool,
        ),
        (
            "2b_tcs_without_constraints_ambiguous",
            ResolutionQuery(legal_name="Tata Consultancy Services Limited"),
            pool,
        ),
        (
            "3_similar_unrelated_names_ambiguous",
            ResolutionQuery(legal_name="Tata Services Limited", min_similarity=0.70),
            [
                EntityCandidate("e1", "TATA CONSULTANCY SERVICES LIMITED", lei="335800ZJKU9GPQRE2U66", jurisdiction="IN", entity_category="GENERAL"),
                EntityCandidate("e2", "TATA TELESERVICES LIMITED", lei="335800DUMMY000000001", jurisdiction="IN", entity_category="GENERAL"),
            ],
        ),
        (
            "4_missing_registration_id_still_resolves_by_lei_or_name",
            ResolutionQuery(legal_name="Example Unregistered Trust", jurisdiction="IN", entity_category="GENERAL"),
            missing_reg_pool,
        ),
        (
            "5_exact_lei_match",
            ResolutionQuery(legal_name="Infosys", lei="335800TYLGG93MM7PR89"),
            pool,
        ),
        (
            "6_conflicting_identifiers",
            ResolutionQuery(
                legal_name="Tata Consultancy Services Limited",
                lei="335800ZJKU9GPQRE2U66",
                registration_authority="RA000394",
                registration_id="WRONG_CIN_99999",
            ),
            pool,
        ),
    ]

    eval_out: list[dict[str, Any]] = []
    for scenario_name, q, cand_pool in scenarios:
        res = resolve_entity(q, cand_pool)
        eval_out.append(
            {
                "scenario": scenario_name,
                "status": res.status.value,
                "selected_entity_id": res.selected.candidate.entity_id if res.selected else None,
                "selected_lei": res.selected.candidate.lei if res.selected else None,
                "selected_tier": res.selected.match_tier if res.selected else None,
                "selected_score": res.selected.score if res.selected else None,
                "candidate_count": len(res.candidates),
                "notes": res.notes,
                "candidates": [
                    {
                        "entity_id": c.candidate.entity_id,
                        "legal_name": c.candidate.legal_name,
                        "lei": c.candidate.lei,
                        "jurisdiction": c.candidate.jurisdiction,
                        "category": c.candidate.entity_category,
                        "score": c.score,
                        "tier": c.match_tier,
                        "excluded": c.excluded_by_constraint,
                        "reasons": c.reasons,
                        "conflicts": c.conflicts,
                    }
                    for c in res.candidates
                ],
            }
        )
    return eval_out


def run_all(root: Path) -> dict[str, Any]:
    """Run Task 001 audit, refactored GLEIF ingestion, identity eval, Wikidata POC, and validation."""
    research_dir = root / "research"
    gleif_raw_dir = root / "data" / "raw" / "gleif"
    wikidata_raw_dir = root / "data" / "raw" / "wikidata"
    processed_dir = root / "data" / "processed"
    processed_dir.mkdir(parents=True, exist_ok=True)

    # 1. Part A: Audit preserved Task 001 files.
    audit_report = audit_task_001(research_dir)
    _write_json(processed_dir / "audit_task_001.json", audit_report.to_dict())

    # 2. Part D: Warm GLEIF cache from preserved Task 001 raw responses (read-only) and run pipeline.
    imported_count = build_cache_from_task001_raw(research_dir / "samples" / "raw", gleif_raw_dir)
    logger.info("Imported %d Task 001 raw responses into GLEIF cache", imported_count)

    gleif_client = RateLimitedHttpClient(
        raw_dir=gleif_raw_dir,
        headers={
            "Accept": "application/vnd.api+json",
            "User-Agent": "OwnGraph-DataFoundation/0.2",
        },
        max_requests_per_window=45,
        window_seconds=60.0,
        min_interval_seconds=0.5,
        use_cache=True,
    )
    gleif_pipeline = GleifPipeline(client=gleif_client, page_size=20)
    gleif_res = gleif_pipeline.run()

    # 3. Part B: Evaluate deterministic identity resolution baseline.
    resolution_eval = run_identity_resolution_benchmark(gleif_res)
    _write_json(processed_dir / "identity_resolution_eval.json", resolution_eval)

    # 4. Part E: Run Wikidata POC for 5 target entities.
    wd_client = RateLimitedHttpClient(
        raw_dir=wikidata_raw_dir,
        headers={
            "User-Agent": "OwnGraph-Research-POC/0.2 (https://github.com/owngraph-poc; research@owngraph.local)",
            "Accept": "application/json",
        },
        max_requests_per_window=30,
        window_seconds=60.0,
        min_interval_seconds=0.5,
        use_cache=True,
    )
    wd_pipeline = WikidataPipeline(client=wd_client)
    wd_res = wd_pipeline.run()
    _write_json(processed_dir / "wikidata_poc.json", wd_res.to_dict())

    # Merge ONLY confirmed exact P1278 Wikidata identifiers and evidence into canonical store.
    all_identifiers = dict(gleif_res.identifiers)
    all_evidence = dict(gleif_res.evidence)
    for ident in wd_res.confirmed_identifiers:
        all_identifiers[ident.identifier_id] = ident
    for ev_id, ev in wd_res.evidence.items():
        if ev.corroboration_level == "EXACT_P1278_LEI_MATCH":
            all_evidence[ev_id] = ev

    # Update website/industry on matched GLEIF entities from exact P1278 matches (provenance-backed).
    for m in wd_res.matches:
        if m.auto_merged_with_gleif and m.gleif_entity_id in gleif_res.entities:
            ent = gleif_res.entities[m.gleif_entity_id]
            if m.official_websites and not ent.official_website:
                ent.official_website = m.official_websites[0]
            if m.industries and not ent.industry:
                ent.industry = "; ".join(i["label"] for i in m.industries)

    entities_list = [gleif_res.entities[k] for k in sorted(gleif_res.entities.keys())]
    identifiers_list = [all_identifiers[k] for k in sorted(all_identifiers.keys())]
    aliases_list = [gleif_res.aliases[k] for k in sorted(gleif_res.aliases.keys())]
    relationships_list = [gleif_res.relationships[k] for k in sorted(gleif_res.relationships.keys())]
    observations_list = [gleif_res.observations[k] for k in sorted(gleif_res.observations.keys())]
    candidate_observations_list = wd_res.to_candidate_observations()
    evidence_list = [all_evidence[k] for k in sorted(all_evidence.keys())]
    exceptions_list = [gleif_res.exceptions[k] for k in sorted(gleif_res.exceptions.keys())]

    # 5. Validate canonical dataset invariants.
    validation_issues = validate_canonical_dataset(
        entities=entities_list,
        identifiers=identifiers_list,
        relationships=relationships_list,
        evidence=evidence_list,
        exceptions=exceptions_list,
        observations=observations_list,
        aliases=aliases_list,
        ingestion_runs=[gleif_res.run, wd_res.run],
    )

    _write_json(processed_dir / "entities.json", [e.to_dict() for e in entities_list])
    _write_json(processed_dir / "identifiers.json", [i.to_dict() for i in identifiers_list])
    _write_json(processed_dir / "aliases.json", [a.to_dict() for a in aliases_list])
    _write_json(processed_dir / "relationships.json", [r.to_dict() for r in relationships_list])
    _write_json(processed_dir / "relationship_observations.json", [o.to_dict() for o in observations_list])
    _write_json(processed_dir / "candidate_observations.json", [c.to_dict() for c in candidate_observations_list])
    _write_json(processed_dir / "source_evidence.json", [ev.to_dict() for ev in evidence_list])
    _write_json(processed_dir / "reporting_exceptions.json", [ex.to_dict() for ex in exceptions_list])
    _write_json(processed_dir / "ingestion_runs.json", [gleif_res.run.to_dict(), wd_res.run.to_dict()])
    _write_json(
        processed_dir / "validation_report.json",
        {
            "issue_count": len(validation_issues),
            "issues": [
                {"severity": i.severity, "code": i.code, "message": i.message, "record_id": i.record_id}
                for i in validation_issues
            ],
        },
    )

    return {
        "audit_entity_count": audit_report.entity_row_count,
        "audit_relationship_count": audit_report.relationship_row_count,
        "audit_exception_count": audit_report.reporting_exception_count,
        "gleif_run": gleif_res.run.to_dict(),
        "wikidata_run": wd_res.run.to_dict(),
        "canonical_counts": {
            "entities": len(entities_list),
            "identifiers": len(identifiers_list),
            "aliases": len(aliases_list),
            "relationships": len(relationships_list),
            "relationship_observations": len(observations_list),
            "candidate_observations": len(candidate_observations_list),
            "source_evidence": len(evidence_list),
            "reporting_exceptions": len(exceptions_list),
        },
        "validation_issue_count": len(validation_issues),
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    summary = run_all(Path(__file__).resolve().parents[2])
    print(json.dumps(summary, indent=2, ensure_ascii=False))
