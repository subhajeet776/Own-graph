"""Refactored, idempotent GLEIF JSON:API ingestion pipeline."""

from __future__ import annotations

import json
import logging
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from owngraph.models import (
    AliasType,
    Entity,
    EntityAlias,
    EntityIdentifier,
    EntityType,
    IdentifierScheme,
    IngestionRun,
    Relationship,
    RelationshipObservation,
    RelationshipType,
    ReportingException,
    SourceEvidence,
    VerificationStatus,
    make_stable_id,
)
from owngraph.models.canonical import utc_now_iso
from owngraph.resolution import (
    EntityCandidate,
    ResolutionQuery,
    ResolutionResult,
    ResolutionStatus,
    normalize_name_unicode,
    resolve_entity,
)

from .http_client import RateLimitedHttpClient

logger = logging.getLogger(__name__)

GLEIF_API_BASE = "https://api.gleif.org/api/v1"
GLEIF_LEI_RECORDS_URL = f"{GLEIF_API_BASE}/lei-records"
_CIN_RE = re.compile(r"^[LU][0-9]{5}[A-Z]{2}[0-9]{4}[A-Z]{3}[0-9]{6}$")


@dataclass(frozen=True)
class SeedCompanyConfig:
    """Configurable seed company query with optional explicit disambiguation filters."""

    legal_name: str
    jurisdiction: str | None = None
    entity_category: str | None = None
    lei: str | None = None
    registration_authority: str | None = None
    registration_id: str | None = None


DEFAULT_SEED_COMPANIES: list[SeedCompanyConfig] = [
    SeedCompanyConfig("Tata Sons Private Limited", jurisdiction="IN", entity_category="GENERAL"),
    SeedCompanyConfig("Tata Consultancy Services Limited", jurisdiction="IN", entity_category="GENERAL"),
    SeedCompanyConfig("Reliance Industries Limited", jurisdiction="IN", entity_category="GENERAL"),
    SeedCompanyConfig("Adani Enterprises Limited", jurisdiction="IN", entity_category="GENERAL"),
    SeedCompanyConfig("Mahindra & Mahindra Limited", jurisdiction="IN", entity_category="GENERAL"),
    SeedCompanyConfig("ITC Limited", jurisdiction="IN", entity_category="GENERAL"),
    SeedCompanyConfig("Infosys Limited", jurisdiction="IN", entity_category="GENERAL"),
    SeedCompanyConfig("HCL Technologies Limited", jurisdiction="IN", entity_category="GENERAL"),
    SeedCompanyConfig("Bajaj Finance Limited", jurisdiction="IN", entity_category="GENERAL"),
    SeedCompanyConfig("Godrej Industries Limited", jurisdiction="IN", entity_category="GENERAL"),
]


def build_cache_from_task001_raw(task001_raw_dir: Path, target_raw_dir: Path) -> int:
    """Copy preserved Task 001 raw payloads into ``target_raw_dir`` and build cache_index.json.

    Task 001 files under ``task001_raw_dir`` are only read, never modified.
    """
    manifest_path = task001_raw_dir / "manifest.json"
    if not manifest_path.exists():
        return 0
    target_raw_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    cache_index: dict[str, dict[str, Any]] = {}
    cache_index_path = target_raw_dir / "cache_index.json"
    if cache_index_path.exists():
        try:
            cache_index = json.loads(cache_index_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            cache_index = {}

    imported = 0
    for item in manifest:
        fname = item.get("filename")
        url = item.get("url")
        if not fname or not url:
            continue
        src_file = task001_raw_dir / fname
        if not src_file.exists():
            continue
        dst_file = target_raw_dir / fname
        if not dst_file.exists():
            shutil.copy2(src_file, dst_file)
        cache_index[url] = {
            "filename": fname,
            "url": url,
            "retrieved_at_utc": item.get("retrieved_at_utc", utc_now_iso()),
            "context": item.get("context", "task001_import"),
        }
        imported += 1

    cache_index_path.write_text(json.dumps(cache_index, indent=2, ensure_ascii=False), encoding="utf-8")
    return imported


@dataclass
class GleifIngestionResult:
    """Normalized canonical outputs produced by :class:`GleifPipeline`."""

    run: IngestionRun
    entities: dict[str, Entity] = field(default_factory=dict)
    identifiers: dict[str, EntityIdentifier] = field(default_factory=dict)
    aliases: dict[str, EntityAlias] = field(default_factory=dict)
    relationships: dict[str, Relationship] = field(default_factory=dict)
    observations: dict[str, RelationshipObservation] = field(default_factory=dict)
    evidence: dict[str, SourceEvidence] = field(default_factory=dict)
    exceptions: dict[str, ReportingException] = field(default_factory=dict)
    resolutions: list[ResolutionResult] = field(default_factory=list)
    lei_to_entity_id: dict[str, str] = field(default_factory=dict)


def _map_corroboration(level: str | None) -> VerificationStatus:
    if level == "FULLY_CORROBORATED":
        return VerificationStatus.CORROBORATED
    if level == "PARTIALLY_CORROBORATED":
        return VerificationStatus.PARTIALLY_CORROBORATED
    return VerificationStatus.ENTITY_SUPPLIED_ONLY


def _map_relationship_type(gleif_type: str, link_type: str) -> RelationshipType:
    if gleif_type == "IS_DIRECTLY_CONSOLIDATED_BY":
        return RelationshipType.DIRECT_ACCOUNTING_PARENT
    if gleif_type == "IS_ULTIMATELY_CONSOLIDATED_BY":
        return RelationshipType.ULTIMATE_ACCOUNTING_PARENT
    if gleif_type == "IS_INTERNATIONAL_BRANCH_OF" or link_type == "head-office":
        return RelationshipType.BRANCH_OF
    return RelationshipType.AFFILIATED_WITH


class GleifPipeline:
    """Reusable, idempotent GLEIF API v1 ingestion pipeline."""

    def __init__(self, client: RateLimitedHttpClient, page_size: int = 20) -> None:
        self.client = client
        self.page_size = page_size

    def fetch_paginated(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        context: str = "gleif_page",
    ) -> list[tuple[dict[str, Any], str, str, str | None]]:
        """Follow documented JSON:API ``links.next`` pagination safely."""
        items: list[tuple[dict[str, Any], str, str, str | None]] = []
        visited: set[str] = set()
        next_url: str | None = url
        next_params = dict(params) if params else None
        page = 0

        while next_url:
            if next_url in visited and page > 0:
                break
            visited.add(next_url)
            page += 1
            payload, resolved_url, retrieved_at, raw_path = self.client.get_json(
                next_url, params=next_params, context=f"{context}_p{page}"
            )
            next_params = None
            if payload is None:
                break

            data = payload.get("data")
            if isinstance(data, list):
                for obj in data:
                    items.append((obj, resolved_url, retrieved_at, raw_path))
            elif isinstance(data, dict):
                items.append((data, resolved_url, retrieved_at, raw_path))

            links = payload.get("links") or {}
            cand_next = links.get("next")
            next_url = cand_next if (cand_next and cand_next not in visited) else None

        return items

    def _upsert_entity(
        self,
        result: GleifIngestionResult,
        lei_record: dict[str, Any],
        source_url: str,
        retrieved_at: str,
        raw_path: str | None,
        run_id: str,
    ) -> str:
        lei = lei_record["id"]
        attrs = lei_record.get("attributes") or {}
        ent = attrs.get("entity") or {}
        reg = attrs.get("registration") or {}
        legal_name_obj = ent.get("legalName") or {}
        legal_name = (legal_name_obj.get("name") or lei).strip()
        category = (ent.get("category") or "GENERAL").upper()
        entity_type = EntityType.BRANCH if category == "BRANCH" else EntityType.LEGAL_ENTITY

        entity_id = make_stable_id("ent", "LEI", lei)
        ev_id = make_stable_id("ev", "GLEIF", "ENTITY", lei, source_url)
        if ev_id not in result.evidence:
            result.evidence[ev_id] = SourceEvidence(
                evidence_id=ev_id,
                source_system="GLEIF",
                source_record_id=lei,
                source_url=source_url,
                ingestion_run_id=run_id,
                retrieval_timestamp=retrieved_at,
                corroboration_level=reg.get("corroborationLevel"),
                raw_payload_path=raw_path,
            )

        # Keep entity_status distinct from registration_status (never infer INACTIVE from LAPSED).
        if entity_id not in result.entities:
            result.entities[entity_id] = Entity(
                entity_id=entity_id,
                canonical_name=legal_name,
                entity_type=entity_type,
                jurisdiction=ent.get("jurisdiction"),
                country=(ent.get("legalAddress") or {}).get("country"),
                entity_status=ent.get("status"),
                registration_status=reg.get("status"),
                legal_form=(ent.get("legalForm") or {}).get("id"),
                created_at_utc=retrieved_at,
                updated_at_utc=reg.get("lastUpdateDate") or retrieved_at,
            )
        result.lei_to_entity_id[lei] = entity_id

        # Primary LEI identifier
        lei_ident_id = make_stable_id("id", entity_id, "LEI", lei)
        if lei_ident_id not in result.identifiers:
            result.identifiers[lei_ident_id] = EntityIdentifier(
                identifier_id=lei_ident_id,
                entity_id=entity_id,
                scheme=IdentifierScheme.LEI,
                value=lei,
                authority=reg.get("managingLou"),
                is_primary=True,
                evidence_ids=[ev_id],
            )

        # National / registration authority identifier (e.g., Indian CIN at RA000394)
        reg_at = (ent.get("registeredAt") or {}).get("id")
        reg_as = (ent.get("registeredAs") or "").strip()
        if reg_as:
            scheme = IdentifierScheme.CIN if (reg_at == "RA000394" and _CIN_RE.fullmatch(reg_as)) else IdentifierScheme.REG_AUTHORITY_ID
            reg_ident_id = make_stable_id("id", entity_id, scheme.value, reg_as)
            if reg_ident_id not in result.identifiers:
                result.identifiers[reg_ident_id] = EntityIdentifier(
                    identifier_id=reg_ident_id,
                    entity_id=entity_id,
                    scheme=scheme,
                    value=reg_as,
                    authority=reg_at,
                    is_primary=False,
                    evidence_ids=[ev_id],
                )

        # Aliases: legalName + otherNames + transliteratedOtherNames
        def _add_alias(name_val: str, alias_type: AliasType, lang: str | None) -> None:
            cleaned = (name_val or "").strip()
            if not cleaned:
                return
            norm = normalize_name_unicode(cleaned)
            aid = make_stable_id("alias", entity_id, alias_type.value, norm)
            if aid not in result.aliases:
                result.aliases[aid] = EntityAlias(
                    alias_id=aid,
                    entity_id=entity_id,
                    alias_name=cleaned,
                    normalized_name=norm,
                    alias_type=alias_type,
                    language=lang,
                    source_system="GLEIF",
                )

        _add_alias(legal_name, AliasType.LEGAL_NAME, legal_name_obj.get("language"))
        for entry in ent.get("otherNames") or []:
            if isinstance(entry, dict):
                _add_alias(entry.get("name", ""), AliasType.OTHER_NAME, entry.get("language"))
        for entry in ent.get("transliteratedOtherNames") or []:
            if isinstance(entry, dict):
                _add_alias(entry.get("name", ""), AliasType.TRANSLITERATED_NAME, entry.get("language"))

        return entity_id

    def _upsert_relationship(
        self,
        result: GleifIngestionResult,
        rel_record: dict[str, Any],
        link_type: str,
        source_url: str,
        retrieved_at: str,
        raw_path: str | None,
        run_id: str,
    ) -> None:
        attrs = rel_record.get("attributes") or {}
        rel = attrs.get("relationship") or {}
        reg = attrs.get("registration") or {}
        start_lei = ((rel.get("startNode") or {}).get("id") or "").strip()
        end_lei = ((rel.get("endNode") or {}).get("id") or "").strip()
        if not start_lei or not end_lei:
            logger.warning("Skipping GLEIF relationship %s due to missing endpoint", rel_record.get("id"))
            return

        source_entity_id = result.lei_to_entity_id.get(start_lei) or make_stable_id("ent", "LEI", start_lei)
        target_entity_id = result.lei_to_entity_id.get(end_lei) or make_stable_id("ent", "LEI", end_lei)

        gleif_type = rel.get("type") or ""
        rel_type = _map_relationship_type(gleif_type, link_type)
        rel_id = make_stable_id("rel", source_entity_id, target_entity_id, rel_type.value)

        src_rec_id = rel_record.get("id") or f"{start_lei}->{end_lei}:{gleif_type}"
        ev_id = make_stable_id("ev", "GLEIF", "REL", src_rec_id, link_type, source_url)
        corrob = reg.get("corroborationLevel")
        if ev_id not in result.evidence:
            result.evidence[ev_id] = SourceEvidence(
                evidence_id=ev_id,
                source_system="GLEIF",
                source_record_id=src_rec_id,
                source_url=source_url,
                ingestion_run_id=run_id,
                retrieval_timestamp=retrieved_at,
                corroboration_level=corrob,
                corroboration_documents=reg.get("corroborationDocuments"),
                raw_payload_path=raw_path,
                notes=f"Discovered via GLEIF link '{link_type}' ({gleif_type})",
            )

        acct_start: str | None = None
        acct_end: str | None = None
        for p in rel.get("periods") or []:
            if isinstance(p, dict) and p.get("type") == "ACCOUNTING_PERIOD":
                acct_start = p.get("startDate")
                acct_end = p.get("endDate")
                break

        rel_status = rel.get("status") or "ACTIVE"
        valid_from = attrs.get("validFrom")
        valid_to = attrs.get("validTo")

        obs_id = RelationshipObservation.make_id(
            relationship_id=rel_id,
            source_record_id=src_rec_id,
            source_status=rel_status,
            retrieval_timestamp=retrieved_at,
            accounting_period_start=acct_start,
            accounting_period_end=acct_end,
            validity_start=valid_from,
            validity_end=valid_to,
            ownership_percentage=None,
        )
        if obs_id not in result.observations:
            result.observations[obs_id] = RelationshipObservation(
                observation_id=obs_id,
                relationship_id=rel_id,
                source_record_id=src_rec_id,
                source_status=rel_status,
                retrieval_timestamp=retrieved_at,
                ingestion_run_id=run_id,
                accounting_period_start=acct_start,
                accounting_period_end=acct_end,
                validity_start=valid_from,
                validity_end=valid_to,
                ownership_percentage=None,
                evidence_ids=(ev_id,),
            )

        if rel_id in result.relationships:
            # Idempotent deduplication: preserve multiple SourceEvidence links on same canonical relationship.
            result.relationships[rel_id].add_evidence(ev_id)
            return

        basis = "INTERNATIONAL_BRANCH" if rel_type == RelationshipType.BRANCH_OF else "ACCOUNTING_CONSOLIDATION"
        result.relationships[rel_id] = Relationship(
            relationship_id=rel_id,
            source_entity_id=source_entity_id,
            target_entity_id=target_entity_id,
            relationship_type=rel_type,
            relationship_basis=basis,
            relationship_status=rel_status,
            registration_status=reg.get("status"),
            ownership_percentage=None,
            validity_start=valid_from,
            validity_end=valid_to,
            accounting_period_start=acct_start,
            accounting_period_end=acct_end,
            evidence_ids=[ev_id],
            retrieval_timestamp=retrieved_at,
            verification_status=_map_corroboration(corrob),
        )

    def _upsert_exception(
        self,
        result: GleifIngestionResult,
        exc_record: dict[str, Any],
        source_url: str,
        retrieved_at: str,
        run_id: str,
    ) -> None:
        attrs = exc_record.get("attributes") or {}
        lei = (attrs.get("lei") or "").strip()
        entity_id = result.lei_to_entity_id.get(lei) or make_stable_id("ent", "LEI", lei)
        category = (attrs.get("category") or "UNKNOWN").strip()
        reason = (attrs.get("reason") or "UNKNOWN").strip()
        exc_id = make_stable_id("exc", entity_id, category, reason)
        if exc_id not in result.exceptions:
            result.exceptions[exc_id] = ReportingException(
                exception_id=exc_id,
                entity_id=entity_id,
                lei=lei or None,
                source_category=category,
                source_reason=reason,
                reference=attrs.get("reference"),
                source_url=source_url,
                ingestion_run_id=run_id,
                retrieval_timestamp=retrieved_at,
                notes="GLEIF reporting exception; isolated from graph edges and never inferred as independent ownership.",
            )

    def _follow_relationships(
        self,
        result: GleifIngestionResult,
        lei_record: dict[str, Any],
        run_id: str,
        inspected_leis: set[str],
    ) -> None:
        lei = lei_record["id"]
        if lei in inspected_leis:
            return
        inspected_leis.add(lei)

        rels = lei_record.get("relationships") or {}
        for rel_key in ("direct-parent", "ultimate-parent"):
            links = (rels.get(rel_key) or {}).get("links") or {}
            parent_url = links.get("lei-record")
            if parent_url:
                parent_hint = parent_url.rstrip("/").split("/")[-1]
                if parent_hint not in result.lei_to_entity_id:
                    p_payload, p_url, p_ts, p_raw = self.client.get_json(
                        parent_url, context=f"{rel_key}_entity_{lei}"
                    )
                    if p_payload and isinstance(p_payload.get("data"), dict):
                        self._upsert_entity(result, p_payload["data"], p_url, p_ts, p_raw, run_id)

            rel_rec_url = links.get("relationship-record")
            if rel_rec_url:
                r_payload, r_url, r_ts, r_raw = self.client.get_json(
                    rel_rec_url, context=f"{rel_key}_rel_{lei}"
                )
                if r_payload and isinstance(r_payload.get("data"), dict):
                    self._upsert_relationship(result, r_payload["data"], rel_key, r_url, r_ts, r_raw, run_id)

            exc_url = links.get("reporting-exception")
            if exc_url:
                e_payload, e_url, e_ts, _ = self.client.get_json(
                    exc_url, context=f"{rel_key}_exception_{lei}"
                )
                if e_payload and isinstance(e_payload.get("data"), dict):
                    self._upsert_exception(result, e_payload["data"], e_url, e_ts, run_id)

        child_links = (rels.get("direct-children") or {}).get("links") or {}
        child_rel_url = child_links.get("relationship-records")
        child_ent_url = child_links.get("related")
        child_rels: list[tuple[dict[str, Any], str, str, str | None]] = []
        if child_rel_url:
            child_rels = self.fetch_paginated(child_rel_url, context=f"direct_child_rels_{lei}")
        if child_ent_url and child_rels:
            child_ents = self.fetch_paginated(child_ent_url, context=f"direct_child_entities_{lei}")
            for c_ent, ce_url, ce_ts, ce_raw in child_ents:
                self._upsert_entity(result, c_ent, ce_url, ce_ts, ce_raw, run_id)
        for c_rel, cr_url, cr_ts, cr_raw in child_rels:
            self._upsert_relationship(result, c_rel, "direct-children", cr_url, cr_ts, cr_raw, run_id)

        ho_links = (rels.get("head-office") or {}).get("links") or {}
        if ho_links.get("lei-record"):
            ho_url = ho_links["lei-record"]
            ho_hint = ho_url.rstrip("/").split("/")[-1]
            if ho_hint not in result.lei_to_entity_id:
                ho_payload, h_url, h_ts, h_raw = self.client.get_json(ho_url, context=f"head_office_entity_{lei}")
                if ho_payload and isinstance(ho_payload.get("data"), dict):
                    self._upsert_entity(result, ho_payload["data"], h_url, h_ts, h_raw, run_id)
        if ho_links.get("relationship-record"):
            ho_rel_payload, hr_url, hr_ts, hr_raw = self.client.get_json(
                ho_links["relationship-record"], context=f"head_office_rel_{lei}"
            )
            if ho_rel_payload and isinstance(ho_rel_payload.get("data"), dict):
                self._upsert_relationship(result, ho_rel_payload["data"], "head-office", hr_url, hr_ts, hr_raw, run_id)

    def run(
        self,
        seeds: list[SeedCompanyConfig] | None = None,
        run_id: str | None = None,
    ) -> GleifIngestionResult:
        """Execute end-to-end GLEIF ingestion and deterministic resolution."""
        seed_list = seeds if seeds is not None else DEFAULT_SEED_COMPANIES
        resolved_run_id = run_id or make_stable_id("run", "GLEIF", utc_now_iso())
        run_meta = IngestionRun(
            run_id=resolved_run_id,
            source_system="GLEIF",
            parameters={
                "seed_count": len(seed_list),
                "page_size": self.page_size,
                "max_requests_per_window": self.client.max_requests_per_window,
            },
        )
        result = GleifIngestionResult(run=run_meta)
        inspected_leis: set[str] = set()

        for seed in seed_list:
            records = self.fetch_paginated(
                GLEIF_LEI_RECORDS_URL,
                params={"filter[entity.legalName]": seed.legal_name, "page[size]": self.page_size},
                context=f"search_{seed.legal_name}",
            )

            # Build candidate pool for deterministic resolver.
            rec_by_lei: dict[str, tuple[dict[str, Any], str, str, str | None]] = {}
            pool: list[EntityCandidate] = []
            for rec, src_url, ts, raw_path in records:
                lei = rec["id"]
                rec_by_lei[lei] = (rec, src_url, ts, raw_path)
                ent = (rec.get("attributes") or {}).get("entity") or {}
                aliases = tuple(
                    x.get("name", "")
                    for x in ((ent.get("otherNames") or []) + (ent.get("transliteratedOtherNames") or []))
                    if isinstance(x, dict) and x.get("name")
                )
                pool.append(
                    EntityCandidate(
                        entity_id=make_stable_id("ent", "LEI", lei),
                        legal_name=((ent.get("legalName") or {}).get("name")) or "",
                        lei=lei,
                        registration_authority=(ent.get("registeredAt") or {}).get("id"),
                        registration_id=ent.get("registeredAs"),
                        jurisdiction=ent.get("jurisdiction"),
                        entity_category=ent.get("category"),
                        aliases=aliases,
                    )
                )

            res = resolve_entity(
                ResolutionQuery(
                    legal_name=seed.legal_name,
                    lei=seed.lei,
                    registration_authority=seed.registration_authority,
                    registration_id=seed.registration_id,
                    jurisdiction=seed.jurisdiction,
                    entity_category=seed.entity_category,
                ),
                pool,
            )
            result.resolutions.append(res)

            # Retain exact-name candidates (e.g., Norwegian branch alongside IN GENERAL) as separate records.
            for match in res.candidates:
                if match.match_tier in ("EXACT_LEI", "EXACT_REGISTRATION_ID", "EXACT_UNICODE_NAME", "NORMALIZED_AMPERSAND_NAME"):
                    c_lei = match.candidate.lei
                    if c_lei and c_lei in rec_by_lei:
                        rec, src_url, ts, raw_path = rec_by_lei[c_lei]
                        self._upsert_entity(result, rec, src_url, ts, raw_path, resolved_run_id)
                        self._follow_relationships(result, rec, resolved_run_id, inspected_leis)

        run_meta.finished_at_utc = utc_now_iso()
        run_meta.requests_attempted = self.client.requests_attempted
        run_meta.requests_succeeded = self.client.requests_succeeded
        run_meta.cache_hits = self.client.cache_hits
        run_meta.errors = [e.to_dict() for e in self.client.errors]
        run_meta.records_ingested = {
            "entities": len(result.entities),
            "identifiers": len(result.identifiers),
            "aliases": len(result.aliases),
            "relationships": len(result.relationships),
            "relationship_observations": len(result.observations),
            "evidence": len(result.evidence),
            "reporting_exceptions": len(result.exceptions),
        }
        run_meta.status = "COMPLETED_WITH_ERRORS" if self.client.errors else "COMPLETED"
        return result
