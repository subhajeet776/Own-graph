"""Wikidata proof-of-concept ingestion using SPARQL (P1278) and wbgetentities."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Any

from owngraph.models import (
    CandidateObservation,
    Entity,
    EntityIdentifier,
    EntityType,
    IdentifierScheme,
    IngestionRun,
    Relationship,
    RelationshipType,
    SourceEvidence,
    VerificationStatus,
    make_stable_id,
)
from owngraph.models.canonical import utc_now_iso

from .http_client import RateLimitedHttpClient

logger = logging.getLogger(__name__)

WIKIDATA_SPARQL_URL = "https://query.wikidata.org/sparql"
WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"

PROP_LEI = "P1278"
PROP_OFFICIAL_WEBSITE = "P856"
PROP_INDUSTRY = "P452"
PROP_COUNTRY = "P17"
PROP_INSTANCE_OF = "P31"
PROP_PARENT_ORG = "P749"
PROP_OWNED_BY = "P127"
PROP_SUBSIDIARY = "P355"
QID_HUMAN = "Q5"


@dataclass(frozen=True)
class WikidataTargetSpec:
    """Existing GLEIF entity to investigate in Wikidata."""

    label: str
    lei: str
    gleif_entity_id: str


DEFAULT_WIKIDATA_TARGETS: list[WikidataTargetSpec] = [
    WikidataTargetSpec("Tata Sons", "335800YLT7FVL71YN622", make_stable_id("ent", "LEI", "335800YLT7FVL71YN622")),
    WikidataTargetSpec("Tata Consultancy Services", "335800ZJKU9GPQRE2U66", make_stable_id("ent", "LEI", "335800ZJKU9GPQRE2U66")),
    WikidataTargetSpec("Reliance Industries", "5493003UOETFYRONLG31", make_stable_id("ent", "LEI", "5493003UOETFYRONLG31")),
    WikidataTargetSpec("Infosys", "335800TYLGG93MM7PR89", make_stable_id("ent", "LEI", "335800TYLGG93MM7PR89")),
    WikidataTargetSpec("ITC", "335800WLOU3OFWFTMP43", make_stable_id("ent", "LEI", "335800WLOU3OFWFTMP43")),
]


@dataclass
class WikidataStatementRecord:
    """Extracted Wikidata statement retaining rank, qualifiers, and references."""

    statement_id: str
    subject_qid: str
    property_id: str
    target_qid: str
    target_label: str
    target_instance_of: list[str]
    rank: str
    qualifiers: dict[str, list[Any]]
    references: list[dict[str, Any]]
    is_referenced: bool
    excluded_as_human: bool
    mapped_relationship_type: str | None
    mapped_direction: str | None
    promotion_status: str  # "QUARANTINED_UNREFERENCED" | "EXCLUDED_HUMAN_OWNER" | "SECONDARY_REFERENCED_CANDIDATE"
    source_url: str
    retrieval_timestamp: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WikidataEntityMatch:
    """Matching outcome and extracted metadata for one GLEIF target in Wikidata."""

    target_name: str
    gleif_lei: str
    gleif_entity_id: str
    match_method: str  # "EXACT_P1278_LEI" | "NAME_SEARCH_UNCONFIRMED" | "AMBIGUOUS_NAME_CANDIDATES" | "NOT_FOUND" | "API_ERROR"
    auto_merged_with_gleif: bool
    matched_qid: str | None
    candidate_qids: list[str] = field(default_factory=list)
    candidate_summaries: list[dict[str, Any]] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=dict)
    aliases: list[str] = field(default_factory=list)
    lei_on_wikidata: str | None = None
    official_websites: list[str] = field(default_factory=list)
    industries: list[dict[str, str]] = field(default_factory=list)
    countries: list[dict[str, str]] = field(default_factory=list)
    classifications: list[dict[str, str]] = field(default_factory=list)
    statements: list[WikidataStatementRecord] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["statements"] = [s.to_dict() for s in self.statements]
        return d


@dataclass
class WikidataIngestionResult:
    """Complete output of the Wikidata POC run."""

    run: IngestionRun
    matches: list[WikidataEntityMatch] = field(default_factory=list)
    confirmed_identifiers: list[EntityIdentifier] = field(default_factory=list)
    secondary_candidate_entities: dict[str, Entity] = field(default_factory=dict)
    secondary_relationships: list[Relationship] = field(default_factory=list)
    quarantined_unreferenced: list[WikidataStatementRecord] = field(default_factory=list)
    excluded_person_records: list[WikidataStatementRecord] = field(default_factory=list)
    evidence: dict[str, SourceEvidence] = field(default_factory=dict)

    def to_candidate_observations(self) -> list[CandidateObservation]:
        """Materialize all Wikidata relationship claims as typed CandidateObservation records.

        None of these claims are automatically promoted into published corporate graph edges.
        """
        candidates: list[CandidateObservation] = []
        for match in self.matches:
            for stmt in match.statements:
                candidates.append(
                    CandidateObservation(
                        candidate_id=make_stable_id("cand", "WIKIDATA", stmt.statement_id),
                        source_system="WIKIDATA",
                        source_property=stmt.property_id,
                        subject_id=stmt.subject_qid,
                        target_id=stmt.target_qid,
                        target_label=stmt.target_label,
                        proposed_relationship_type=stmt.mapped_relationship_type or stmt.property_id,
                        statement_rank=stmt.rank,
                        promotion_status=stmt.promotion_status,
                        retrieval_timestamp=stmt.retrieval_timestamp,
                        source_url=stmt.source_url,
                        qualifiers=stmt.qualifiers,
                        references=stmt.references,
                    )
                )
        return candidates

    def to_dict(self) -> dict[str, Any]:
        return {
            "run": self.run.to_dict(),
            "matches": [m.to_dict() for m in self.matches],
            "confirmed_identifiers": [i.to_dict() for i in self.confirmed_identifiers],
            "secondary_candidate_entities": [e.to_dict() for e in self.secondary_candidate_entities.values()],
            "secondary_relationships": [r.to_dict() for r in self.secondary_relationships],
            "quarantined_unreferenced": [q.to_dict() for q in self.quarantined_unreferenced],
            "excluded_person_records": [p.to_dict() for p in self.excluded_person_records],
            "evidence": [ev.to_dict() for ev in self.evidence.values()],
        }


def _extract_snak_value(snak: dict[str, Any]) -> Any:
    dv = (snak or {}).get("datavalue") or {}
    val = dv.get("value")
    if isinstance(val, dict):
        if "id" in val:
            return val["id"]
        if "time" in val:
            return val["time"]
        if "amount" in val:
            return val["amount"]
        if "text" in val:
            return val["text"]
    return val


def _extract_qualifiers(stmt: dict[str, Any]) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for prop_id, snak_list in (stmt.get("qualifiers") or {}).items():
        vals = [_extract_snak_value(snak) for snak in snak_list]
        out[prop_id] = [v for v in vals if v is not None]
    return out


def _extract_references(stmt: dict[str, Any]) -> list[dict[str, Any]]:
    refs_out: list[dict[str, Any]] = []
    for ref in stmt.get("references") or []:
        snaks_dict: dict[str, list[Any]] = {}
        for prop_id, snak_list in (ref.get("snaks") or {}).items():
            vals = [_extract_snak_value(snak) for snak in snak_list]
            snaks_dict[prop_id] = [v for v in vals if v is not None]
        if snaks_dict:
            refs_out.append({"hash": ref.get("hash"), "snaks": snaks_dict})
    return refs_out


class WikidataPipeline:
    """Wikidata POC extractor preserving full statements, qualifiers, and references."""

    def __init__(self, client: RateLimitedHttpClient) -> None:
        self.client = client

    def _query_lei_sparql(self, leis: list[str]) -> tuple[dict[str, list[str]], bool]:
        """Return mapping {lei: [qid, ...]} via exact wdt:P1278 SPARQL query."""
        values_clause = " ".join(f'"{lei}"' for lei in leis)
        sparql = (
            "SELECT ?item ?lei WHERE {\n"
            f"  VALUES ?lei {{ {values_clause} }}\n"
            "  ?item wdt:P1278 ?lei .\n"
            "}"
        )
        payload, _, _, _ = self.client.get_json(
            WIKIDATA_SPARQL_URL,
            params={"query": sparql, "format": "json"},
            context="wikidata_sparql_p1278",
        )
        if payload is None:
            return {}, True
        bindings = ((payload.get("results") or {}).get("bindings")) or []
        out: dict[str, list[str]] = {}
        for row in bindings:
            lei_val = (row.get("lei") or {}).get("value")
            uri = (row.get("item") or {}).get("value") or ""
            qid = uri.rstrip("/").split("/")[-1]
            if lei_val and qid.startswith("Q"):
                out.setdefault(lei_val, []).append(qid)
        return out, False

    def _search_by_name(self, name: str) -> tuple[list[dict[str, Any]], bool]:
        payload, _, _, _ = self.client.get_json(
            WIKIDATA_API_URL,
            params={
                "action": "wbsearchentities",
                "search": name,
                "language": "en",
                "format": "json",
                "limit": 5,
            },
            context=f"wikidata_search_{name}",
        )
        if payload is None:
            return [], True
        return payload.get("search") or [], False

    def _fetch_entities_full(self, qids: list[str], context: str) -> tuple[dict[str, dict[str, Any]], str, str, str | None]:
        """Fetch full Wikidata entities with complete claims, ranks, qualifiers, and references."""
        if not qids:
            return {}, WIKIDATA_API_URL, utc_now_iso(), None
        unique_qids = sorted(set(qids))
        entities: dict[str, dict[str, Any]] = {}
        last_url = WIKIDATA_API_URL
        last_ts = utc_now_iso()
        last_raw: str | None = None
        for i in range(0, len(unique_qids), 40):
            batch = unique_qids[i : i + 40]
            payload, url, ts, raw_path = self.client.get_json(
                WIKIDATA_API_URL,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(batch),
                    "format": "json",
                    "props": "labels|aliases|descriptions|claims",
                },
                context=f"{context}_b{i // 40 + 1}",
            )
            last_url, last_ts, last_raw = url, ts, raw_path
            if payload and isinstance(payload.get("entities"), dict):
                entities.update(payload["entities"])
        return entities, last_url, last_ts, last_raw

    def run(
        self,
        targets: list[WikidataTargetSpec] | None = None,
        run_id: str | None = None,
    ) -> WikidataIngestionResult:
        """Run the Wikidata proof-of-concept extraction."""
        target_list = targets if targets is not None else DEFAULT_WIKIDATA_TARGETS
        resolved_run_id = run_id or make_stable_id("run", "WIKIDATA", utc_now_iso())
        run_meta = IngestionRun(
            run_id=resolved_run_id,
            source_system="WIKIDATA",
            parameters={"target_count": len(target_list)},
        )
        result = WikidataIngestionResult(run=run_meta)

        lei_to_qids, sparql_err = self._query_lei_sparql([t.lei for t in target_list])

        pending_matches: list[WikidataEntityMatch] = []
        qids_to_fetch: list[str] = []

        for t in target_list:
            exact_qids = lei_to_qids.get(t.lei, [])
            if len(exact_qids) == 1:
                qid = exact_qids[0]
                qids_to_fetch.append(qid)
                pending_matches.append(
                    WikidataEntityMatch(
                        target_name=t.label,
                        gleif_lei=t.lei,
                        gleif_entity_id=t.gleif_entity_id,
                        match_method="EXACT_P1278_LEI",
                        auto_merged_with_gleif=True,
                        matched_qid=qid,
                        candidate_qids=[qid],
                        notes="Unambiguously matched to GLEIF entity via exact P1278 (LEI).",
                    )
                )
            elif len(exact_qids) > 1:
                qids_to_fetch.extend(exact_qids)
                pending_matches.append(
                    WikidataEntityMatch(
                        target_name=t.label,
                        gleif_lei=t.lei,
                        gleif_entity_id=t.gleif_entity_id,
                        match_method="AMBIGUOUS_P1278_LEI",
                        auto_merged_with_gleif=False,
                        matched_qid=None,
                        candidate_qids=exact_qids,
                        notes="Multiple Wikidata items share P1278; not auto-merged.",
                    )
                )
            else:
                hits, search_err = self._search_by_name(t.label)
                if search_err and sparql_err:
                    pending_matches.append(
                        WikidataEntityMatch(
                            target_name=t.label,
                            gleif_lei=t.lei,
                            gleif_entity_id=t.gleif_entity_id,
                            match_method="API_ERROR",
                            auto_merged_with_gleif=False,
                            matched_qid=None,
                            notes="Both Wikidata SPARQL and wbsearchentities failed.",
                        )
                    )
                    continue
                cand_qids = [h["id"] for h in hits if h.get("id")]
                cand_summaries = [
                    {"qid": h.get("id"), "label": h.get("label"), "description": h.get("description")}
                    for h in hits
                ]
                qids_to_fetch.extend(cand_qids)
                method = "NOT_FOUND" if not cand_qids else (
                    "NAME_SEARCH_UNCONFIRMED" if len(cand_qids) == 1 else "AMBIGUOUS_NAME_CANDIDATES"
                )
                pending_matches.append(
                    WikidataEntityMatch(
                        target_name=t.label,
                        gleif_lei=t.lei,
                        gleif_entity_id=t.gleif_entity_id,
                        match_method=method,
                        auto_merged_with_gleif=False,
                        matched_qid=None,
                        candidate_qids=cand_qids,
                        candidate_summaries=cand_summaries,
                        notes=(
                            "No P1278 LEI property on Wikidata; candidate(s) retrieved via name search "
                            "and kept unmerged pending human/corroborated verification."
                        ),
                    )
                )

        # Fetch full statements for matched/primary candidate QIDs.
        primary_qids = [
            m.matched_qid or (m.candidate_qids[0] if m.candidate_qids else "")
            for m in pending_matches
        ]
        primary_qids = [q for q in primary_qids if q]
        primary_entities, primary_url, primary_ts, primary_raw = self._fetch_entities_full(
            primary_qids, context="wikidata_primary"
        )

        # Collect linked QIDs (countries, industries, classes, parents, owners, subsidiaries) for label + Q5 human checks.
        linked_qids: set[str] = set()
        for qid in primary_qids:
            claims = (primary_entities.get(qid) or {}).get("claims") or {}
            for prop_id in (PROP_INDUSTRY, PROP_COUNTRY, PROP_INSTANCE_OF, PROP_PARENT_ORG, PROP_OWNED_BY, PROP_SUBSIDIARY):
                for stmt in claims.get(prop_id) or []:
                    val = _extract_snak_value(stmt.get("mainsnak") or {})
                    if isinstance(val, str) and val.startswith("Q"):
                        linked_qids.add(val)

        linked_entities, _, _, _ = self._fetch_entities_full(
            sorted(linked_qids - set(primary_entities.keys())), context="wikidata_linked"
        )
        all_wd_entities = {**primary_entities, **linked_entities}

        def _wd_label(qid: str) -> str:
            ent = all_wd_entities.get(qid) or {}
            labels = ent.get("labels") or {}
            for lang in ("en", "mul", "en-gb", "en-us"):
                val = (labels.get(lang) or {}).get("value")
                if val:
                    return val
            for entry in labels.values():
                if isinstance(entry, dict) and entry.get("value"):
                    return entry["value"]
            return qid

        def _wd_p31(qid: str) -> list[str]:
            ent = all_wd_entities.get(qid) or {}
            vals = []
            for s in (ent.get("claims") or {}).get(PROP_INSTANCE_OF) or []:
                v = _extract_snak_value(s.get("mainsnak") or {})
                if isinstance(v, str) and v.startswith("Q"):
                    vals.append(v)
            return vals

        for m in pending_matches:
            inspect_qid = m.matched_qid or (m.candidate_qids[0] if m.candidate_qids else None)
            if not inspect_qid or inspect_qid not in all_wd_entities:
                result.matches.append(m)
                continue

            ent = all_wd_entities[inspect_qid]
            claims = ent.get("claims") or {}
            en_label = ((ent.get("labels") or {}).get("en") or {}).get("value") or ""
            m.labels = {lang: v.get("value", "") for lang, v in (ent.get("labels") or {}).items() if lang in ("en", "hi")}
            m.aliases = [a.get("value", "") for a in (ent.get("aliases") or {}).get("en") or [] if a.get("value")]

            lei_claims = claims.get(PROP_LEI) or []
            if lei_claims:
                m.lei_on_wikidata = _extract_snak_value(lei_claims[0].get("mainsnak") or {})

            m.official_websites = [
                str(_extract_snak_value(s.get("mainsnak") or {}))
                for s in (claims.get(PROP_OFFICIAL_WEBSITE) or [])
                if _extract_snak_value(s.get("mainsnak") or {})
            ]
            for prop_id, target_list_attr in (
                (PROP_INDUSTRY, m.industries),
                (PROP_COUNTRY, m.countries),
                (PROP_INSTANCE_OF, m.classifications),
            ):
                for s in claims.get(prop_id) or []:
                    qid_val = _extract_snak_value(s.get("mainsnak") or {})
                    if isinstance(qid_val, str) and qid_val.startswith("Q"):
                        target_list_attr.append({"qid": qid_val, "label": _wd_label(qid_val)})

            # Confirmed P1278 match attaches WIKIDATA_QID to the canonical GLEIF entity.
            if m.auto_merged_with_gleif and m.matched_qid:
                ev_id = make_stable_id("ev", "WIKIDATA", "ENTITY", m.matched_qid, primary_url)
                result.evidence[ev_id] = SourceEvidence(
                    evidence_id=ev_id,
                    source_system="WIKIDATA",
                    source_record_id=m.matched_qid,
                    source_url=primary_url,
                    ingestion_run_id=resolved_run_id,
                    retrieval_timestamp=primary_ts,
                    corroboration_level="EXACT_P1278_LEI_MATCH",
                    raw_payload_path=primary_raw,
                )
                result.confirmed_identifiers.append(
                    EntityIdentifier(
                        identifier_id=make_stable_id("id", m.gleif_entity_id, "WIKIDATA_QID", m.matched_qid),
                        entity_id=m.gleif_entity_id,
                        scheme=IdentifierScheme.WIKIDATA_QID,
                        value=m.matched_qid,
                        authority="WIKIDATA",
                        is_primary=False,
                        evidence_ids=[ev_id],
                    )
                )

            # Extract complete relationship statements (P749, P127, P355).
            for prop_id in (PROP_PARENT_ORG, PROP_OWNED_BY, PROP_SUBSIDIARY):
                for stmt in claims.get(prop_id) or []:
                    target_qid = _extract_snak_value(stmt.get("mainsnak") or {})
                    if not isinstance(target_qid, str) or not target_qid.startswith("Q"):
                        continue

                    stmt_id = stmt.get("id") or f"{inspect_qid}${prop_id}${target_qid}"
                    rank = stmt.get("rank") or "normal"
                    qualifiers = _extract_qualifiers(stmt)
                    references = _extract_references(stmt)
                    is_ref = len(references) > 0
                    target_p31 = _wd_p31(target_qid)
                    is_human = QID_HUMAN in target_p31

                    if prop_id == PROP_PARENT_ORG:
                        rel_type = RelationshipType.SUBSIDIARY_OF
                        direction = f"{inspect_qid} -> {target_qid}"
                        basis = "WIKIDATA_P749_PARENT_ORGANIZATION"
                    elif prop_id == PROP_OWNED_BY:
                        rel_type = RelationshipType.OWNED_BY
                        direction = f"{inspect_qid} -> {target_qid}"
                        basis = "WIKIDATA_P127_OWNED_BY"
                    else:  # PROP_SUBSIDIARY: subject is parent, object is subsidiary -> invert to SUBSIDIARY_OF
                        rel_type = RelationshipType.SUBSIDIARY_OF
                        direction = f"{target_qid} -> {inspect_qid}"
                        basis = "WIKIDATA_P355_SUBSIDIARY"

                    if is_human:
                        promo = "EXCLUDED_HUMAN_OWNER"
                    elif not is_ref:
                        promo = "QUARANTINED_UNREFERENCED"
                    else:
                        promo = "SECONDARY_REFERENCED_CANDIDATE"

                    rec = WikidataStatementRecord(
                        statement_id=stmt_id,
                        subject_qid=inspect_qid,
                        property_id=prop_id,
                        target_qid=target_qid,
                        target_label=_wd_label(target_qid),
                        target_instance_of=target_p31,
                        rank=rank,
                        qualifiers=qualifiers,
                        references=references,
                        is_referenced=is_ref,
                        excluded_as_human=is_human,
                        mapped_relationship_type=rel_type.value,
                        mapped_direction=direction,
                        promotion_status=promo,
                        source_url=primary_url,
                        retrieval_timestamp=primary_ts,
                    )
                    m.statements.append(rec)

                    if is_human:
                        result.excluded_person_records.append(rec)
                        continue
                    if not is_ref:
                        result.quarantined_unreferenced.append(rec)
                        continue

                    # Referenced corporate statement: preserve as secondary candidate, NOT promoted into GLEIF verified tier.
                    subj_ent_id = (
                        m.gleif_entity_id
                        if m.auto_merged_with_gleif
                        else make_stable_id("ent", "WIKIDATA_QID", inspect_qid)
                    )
                    tgt_ent_id = make_stable_id("ent", "WIKIDATA_QID", target_qid)
                    for qid_node, ent_id_node, lbl in (
                        (inspect_qid, subj_ent_id, en_label or m.target_name),
                        (target_qid, tgt_ent_id, _wd_label(target_qid)),
                    ):
                        if not (qid_node == inspect_qid and m.auto_merged_with_gleif) and ent_id_node not in result.secondary_candidate_entities:
                            result.secondary_candidate_entities[ent_id_node] = Entity(
                                entity_id=ent_id_node,
                                canonical_name=lbl,
                                entity_type=EntityType.OTHER_ORGANIZATION,
                                created_at_utc=primary_ts,
                                updated_at_utc=primary_ts,
                            )

                    src_node = tgt_ent_id if prop_id == PROP_SUBSIDIARY else subj_ent_id
                    dst_node = subj_ent_id if prop_id == PROP_SUBSIDIARY else tgt_ent_id
                    ev_id = make_stable_id("ev", "WIKIDATA", "STMT", stmt_id)
                    result.evidence[ev_id] = SourceEvidence(
                        evidence_id=ev_id,
                        source_system="WIKIDATA",
                        source_record_id=stmt_id,
                        source_url=primary_url,
                        ingestion_run_id=resolved_run_id,
                        retrieval_timestamp=primary_ts,
                        corroboration_level="WIKIDATA_REFERENCED",
                        statement_rank=rank,
                        qualifiers=qualifiers,
                        references=references,
                        raw_payload_path=primary_raw,
                        notes=f"Secondary Wikidata statement ({prop_id}); not auto-promoted to GLEIF-verified tier.",
                    )
                    result.secondary_relationships.append(
                        Relationship(
                            relationship_id=make_stable_id("rel", src_node, dst_node, rel_type.value, "WIKIDATA"),
                            source_entity_id=src_node,
                            target_entity_id=dst_node,
                            relationship_type=rel_type,
                            relationship_basis=basis,
                            relationship_status="SECONDARY_CANDIDATE",
                            validity_start=(qualifiers.get("P580") or [None])[0],
                            validity_end=(qualifiers.get("P582") or [None])[0],
                            evidence_ids=[ev_id],
                            retrieval_timestamp=primary_ts,
                            verification_status=VerificationStatus.REFERENCED_SECONDARY,
                        )
                    )

            result.matches.append(m)

        run_meta.finished_at_utc = utc_now_iso()
        run_meta.requests_attempted = self.client.requests_attempted
        run_meta.requests_succeeded = self.client.requests_succeeded
        run_meta.cache_hits = self.client.cache_hits
        run_meta.errors = [e.to_dict() for e in self.client.errors]
        run_meta.records_ingested = {
            "targets_queried": len(target_list),
            "exact_p1278_matches": sum(1 for x in result.matches if x.match_method == "EXACT_P1278_LEI"),
            "secondary_candidate_relationships": len(result.secondary_relationships),
            "quarantined_unreferenced": len(result.quarantined_unreferenced),
            "excluded_person_records": len(result.excluded_person_records),
        }
        run_meta.status = "COMPLETED_WITH_ERRORS" if self.client.errors else "COMPLETED"
        return result
