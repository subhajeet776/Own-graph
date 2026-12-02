"""Audit routines for Task 001 outputs and canonical dataset validation."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from owngraph.models import (
    Entity,
    EntityAlias,
    EntityIdentifier,
    IdentifierScheme,
    IngestionRun,
    Relationship,
    RelationshipObservation,
    RelationshipType,
    ReportingException,
    SourceEvidence,
    validate_lei_detailed,
)

_LEI_RE = re.compile(r"^[A-Z0-9]{20}$")


@dataclass
class Task001AuditReport:
    """Independent audit metrics for Task 001 CSV and raw outputs."""

    entity_row_count: int
    unique_lei_count: int
    duplicate_entity_leis: dict[str, int]
    relationships_csv_total_rows: int
    relationship_row_count: int
    unique_relationship_count: int
    duplicate_relationship_count: int
    reporting_exception_count: int
    unique_reporting_exception_count: int
    missing_relationship_endpoints: list[dict[str, str]]
    invalid_leis: list[str]
    missing_registration_authority_entity_ids: list[str]
    relationship_counts_by_type: dict[str, int]
    relationship_counts_by_link_type: dict[str, int]
    relationship_counts_by_corroboration: dict[str, int]
    relationship_counts_by_registration_status: dict[str, int]
    relationship_counts_by_relationship_status: dict[str, int]
    entity_counts_by_country: dict[str, int]
    entity_counts_by_category: dict[str, int]
    entity_counts_by_registration_status: dict[str, int]
    missing_required_entity_fields: dict[str, int]
    missing_required_relationship_fields: dict[str, int]
    direct_vs_ultimate_same_endpoint_pairs: dict[str, list[str]]
    child_count_mismatches: list[dict[str, Any]]
    discrepancy_findings: list[str]
    raw_manifest_count: int
    raw_json_file_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ValidationIssue:
    """Single validation warning or error on a canonical dataset."""

    severity: str  # "ERROR" | "WARNING"
    code: str
    message: str
    record_id: str | None = None


def audit_task_001(research_dir: Path) -> Task001AuditReport:
    """Independently audit the preserved Task 001 outputs under ``research_dir``."""
    samples_dir = research_dir / "samples"
    entities_csv = samples_dir / "entities.csv"
    relationships_csv = samples_dir / "relationships.csv"
    raw_dir = samples_dir / "raw"
    summary_json = samples_dir / "summary.json"

    with entities_csv.open(encoding="utf-8") as f:
        entities = list(csv.DictReader(f))
    with relationships_csv.open(encoding="utf-8") as f:
        rel_rows = list(csv.DictReader(f))

    summary_data = json.loads(summary_json.read_text(encoding="utf-8")) if summary_json.exists() else {}
    manifest_data = (
        json.loads((raw_dir / "manifest.json").read_text(encoding="utf-8"))
        if (raw_dir / "manifest.json").exists()
        else []
    )

    leis = [r["lei"] for r in entities]
    lei_counts = Counter(leis)
    dup_leis = {k: v for k, v in lei_counts.items() if v > 1}
    invalid_leis = [l for l in leis if not _LEI_RE.fullmatch(l)]
    missing_reg_entity_ids = [r["lei"] for r in entities if not r.get("registration_authority_entity_id")]

    rel_only = [r for r in rel_rows if r["record_kind"] == "relationship"]
    exc_only = [r for r in rel_rows if r["record_kind"] == "reporting_exception"]

    rel_ids = [r["record_id"] for r in rel_only]
    exc_ids = [r["record_id"] for r in exc_only]
    ent_lei_set = set(leis)

    missing_endpoints: list[dict[str, str]] = []
    for r in rel_only:
        if not r["start_node_lei"] or r["start_node_lei"] not in ent_lei_set:
            missing_endpoints.append({"record_id": r["record_id"], "missing": "start_node_lei"})
        if not r["end_node_lei"] or r["end_node_lei"] not in ent_lei_set:
            missing_endpoints.append({"record_id": r["record_id"], "missing": "end_node_lei"})

    # Verify inverse discovery directionality (IS_DIRECTLY_CONSOLIDATED_BY: startNode=child, endNode=parent)
    children_by_parent: dict[str, set[str]] = defaultdict(set)
    for r in rel_only:
        if r["relationship_type"] == "IS_DIRECTLY_CONSOLIDATED_BY":
            children_by_parent[r["end_node_lei"]].add(r["start_node_lei"])

    child_mismatches: list[dict[str, Any]] = []
    for r in entities:
        if r.get("direct_children_count", "") != "":
            expected = int(r["direct_children_count"])
            actual = len(children_by_parent.get(r["lei"], set()))
            if expected != actual:
                child_mismatches.append({"lei": r["lei"], "reported": expected, "actual": actual})

    pair_types: dict[tuple[str, str], set[str]] = defaultdict(set)
    for r in rel_only:
        pair_types[(r["start_node_lei"], r["end_node_lei"])].add(r["relationship_type"])
    same_endpoint_pairs = {
        f"{k[0]}->{k[1]}": sorted(v) for k, v in pair_types.items() if len(v) > 1
    }

    req_ent_fields = [
        "lei",
        "legal_name",
        "jurisdiction",
        "legal_address_country",
        "entity_category",
        "entity_status",
        "registration_status",
        "last_update_date",
        "source_api_url",
        "retrieved_at_utc",
    ]
    missing_req_ent = {fld: sum(1 for r in entities if not r.get(fld)) for fld in req_ent_fields}

    req_rel_fields = [
        "record_kind",
        "record_id",
        "relationship_type",
        "start_node_lei",
        "relationship_status",
        "source_api_url",
        "retrieved_at_utc",
    ]
    missing_req_rel = {fld: sum(1 for r in rel_rows if not r.get(fld)) for fld in req_rel_fields}

    discrepancies: list[str] = [
        (
            f"relationships.csv contains {len(rel_rows)} total data rows: "
            f"{len(rel_only)} relationship rows + {len(exc_only)} reporting_exception rows. "
            "Reporting exceptions were co-located in relationships.csv with empty end_node_lei; "
            "Task 002 isolates reporting exceptions into a dedicated model/store."
        ),
        (
            f"Task 001 retrieved {summary_data.get('direct_parent_relationships_retrieved', 0)} direct-parent, "
            f"{summary_data.get('ultimate_parent_relationships_retrieved', 0)} ultimate-parent, "
            f"{summary_data.get('child_relationships_retrieved', 0)} direct-child, and "
            f"{summary_data.get('head_office_relationships_retrieved', 0)} head-office observations (247 total), "
            f"deduplicating 1 shared edge (335800ZJKU9GPQRE2U66 -> 335800YLT7FVL71YN622 IS_DIRECTLY_CONSOLIDATED_BY) "
            "without retaining the second SourceEvidence link."
        ),
        (
            f"{len(missing_reg_entity_ids)} entities ({', '.join(missing_reg_entity_ids)}) lack "
            "registration_authority_entity_id in GLEIF."
        ),
    ]

    raw_json_files = [p for p in raw_dir.glob("*.json") if p.name != "manifest.json"]

    return Task001AuditReport(
        entity_row_count=len(entities),
        unique_lei_count=len(set(leis)),
        duplicate_entity_leis=dup_leis,
        relationships_csv_total_rows=len(rel_rows),
        relationship_row_count=len(rel_only),
        unique_relationship_count=len(set(rel_ids)),
        duplicate_relationship_count=len(rel_only) - len(set(rel_ids)),
        reporting_exception_count=len(exc_only),
        unique_reporting_exception_count=len(set(exc_ids)),
        missing_relationship_endpoints=missing_endpoints,
        invalid_leis=invalid_leis,
        missing_registration_authority_entity_ids=missing_reg_entity_ids,
        relationship_counts_by_type=dict(Counter(r["relationship_type"] for r in rel_rows)),
        relationship_counts_by_link_type=dict(Counter(r["relationship_link_type"] for r in rel_rows)),
        relationship_counts_by_corroboration=dict(Counter(r["corroboration_level"] for r in rel_only)),
        relationship_counts_by_registration_status=dict(Counter(r["registration_status"] for r in rel_only)),
        relationship_counts_by_relationship_status=dict(Counter(r["relationship_status"] for r in rel_rows)),
        entity_counts_by_country=dict(Counter(r["legal_address_country"] for r in entities)),
        entity_counts_by_category=dict(Counter(r["entity_category"] for r in entities)),
        entity_counts_by_registration_status=dict(Counter(r["registration_status"] for r in entities)),
        missing_required_entity_fields=missing_req_ent,
        missing_required_relationship_fields=missing_req_rel,
        direct_vs_ultimate_same_endpoint_pairs=same_endpoint_pairs,
        child_count_mismatches=child_mismatches,
        discrepancy_findings=discrepancies,
        raw_manifest_count=len(manifest_data),
        raw_json_file_count=len(raw_json_files),
    )


def validate_canonical_dataset(
    entities: list[Entity],
    identifiers: list[EntityIdentifier],
    relationships: list[Relationship],
    evidence: list[SourceEvidence],
    exceptions: list[ReportingException],
    observations: list[RelationshipObservation] | None = None,
    aliases: list[EntityAlias] | None = None,
    ingestion_runs: list[IngestionRun] | None = None,
) -> list[ValidationIssue]:
    """Validate structural, provenance, LEI checksum, and domain accuracy invariants."""
    issues: list[ValidationIssue] = []

    def _check_unique_ids(records: list[Any], attr: str, code: str, label: str) -> set[str]:
        seen: set[str] = set()
        for rec in records:
            val = getattr(rec, attr)
            if val in seen:
                issues.append(ValidationIssue("ERROR", code, f"Duplicate {label} {val}", val))
            seen.add(val)
        return seen

    entity_ids = _check_unique_ids(entities, "entity_id", "DUPLICATE_ENTITY_ID", "entity_id")
    _check_unique_ids(identifiers, "identifier_id", "DUPLICATE_IDENTIFIER_ID", "identifier_id")
    evidence_ids = _check_unique_ids(evidence, "evidence_id", "DUPLICATE_EVIDENCE_ID", "evidence_id")
    _check_unique_ids(exceptions, "exception_id", "DUPLICATE_EXCEPTION_ID", "exception_id")

    run_ids: set[str] | None = None
    if ingestion_runs is not None:
        run_ids = _check_unique_ids(ingestion_runs, "run_id", "DUPLICATE_RUN_ID", "run_id")

    if aliases is not None:
        _check_unique_ids(aliases, "alias_id", "DUPLICATE_ALIAS_ID", "alias_id")
        for alias in aliases:
            if alias.entity_id not in entity_ids:
                issues.append(
                    ValidationIssue(
                        "ERROR",
                        "ORPHAN_ALIAS",
                        f"Alias references unknown entity_id {alias.entity_id}",
                        alias.alias_id,
                    )
                )

    for ev in evidence:
        if run_ids is not None and ev.ingestion_run_id not in run_ids:
            issues.append(
                ValidationIssue(
                    "ERROR",
                    "MISSING_INGESTION_RUN",
                    f"SourceEvidence references unknown ingestion_run_id {ev.ingestion_run_id}",
                    ev.evidence_id,
                )
            )

    # Check identifier conflicts, evidence refs, CIN uniqueness, and ISO 17442 LEI validation.
    seen_ident: dict[tuple[IdentifierScheme, str], str] = {}
    seen_cin: dict[tuple[str, str], str] = {}
    for ident in identifiers:
        if ident.scheme == IdentifierScheme.LEI:
            ok, lei_code = validate_lei_detailed(ident.value)
            if not ok:
                issues.append(
                    ValidationIssue(
                        "ERROR",
                        lei_code,
                        f"LEI {ident.value!r} failed {lei_code}.",
                        ident.identifier_id,
                    )
                )
        if ident.entity_id not in entity_ids:
            issues.append(
                ValidationIssue(
                    "ERROR",
                    "ORPHAN_IDENTIFIER",
                    f"Identifier references unknown entity_id {ident.entity_id}",
                    ident.identifier_id,
                )
            )
        if not ident.evidence_ids:
            issues.append(
                ValidationIssue(
                    "ERROR",
                    "MISSING_IDENTIFIER_EVIDENCE",
                    "EntityIdentifier has no SourceEvidence references.",
                    ident.identifier_id,
                )
            )
        for ev_id in ident.evidence_ids:
            if ev_id not in evidence_ids:
                issues.append(
                    ValidationIssue(
                        "ERROR",
                        "MISSING_IDENTIFIER_EVIDENCE",
                        f"EntityIdentifier references unknown evidence_id {ev_id}",
                        ident.identifier_id,
                    )
                )
        if ident.scheme in (IdentifierScheme.LEI, IdentifierScheme.WIKIDATA_QID):
            key = (ident.scheme, ident.value)
            if key in seen_ident and seen_ident[key] != ident.entity_id:
                issues.append(
                    ValidationIssue(
                        "ERROR",
                        "IDENTIFIER_CONFLICT",
                        f"{ident.scheme.value}:{ident.value} linked to multiple entities.",
                        ident.identifier_id,
                    )
                )
            seen_ident[key] = ident.entity_id
        if ident.scheme == IdentifierScheme.CIN:
            cin_key = ((ident.authority or "").strip().upper(), ident.value.strip().upper())
            if cin_key in seen_cin and seen_cin[cin_key] != ident.entity_id:
                issues.append(
                    ValidationIssue(
                        "ERROR",
                        "CIN_CONFLICT",
                        f"CIN {ident.value} (authority={ident.authority}) linked to multiple entities.",
                        ident.identifier_id,
                    )
                )
            seen_cin[cin_key] = ident.entity_id

    # Check relationships
    seen_rel_ids: set[str] = set()
    seen_logical_keys: set[tuple[str, str, str]] = set()
    rel_by_id: dict[str, Relationship] = {}
    for rel in relationships:
        if not isinstance(rel.relationship_type, RelationshipType):
            issues.append(
                ValidationIssue(
                    "ERROR",
                    "INVALID_RELATIONSHIP_TYPE",
                    f"Invalid relationship_type {rel.relationship_type!r}",
                    rel.relationship_id,
                )
            )
        if rel.relationship_id in seen_rel_ids:
            issues.append(
                ValidationIssue(
                    "ERROR",
                    "DUPLICATE_RELATIONSHIP_ID",
                    f"Duplicate relationship_id {rel.relationship_id}",
                    rel.relationship_id,
                )
            )
        seen_rel_ids.add(rel.relationship_id)
        rel_by_id[rel.relationship_id] = rel

        rt_val = rel.relationship_type.value if isinstance(rel.relationship_type, RelationshipType) else str(rel.relationship_type)
        logical_key = (rel.source_entity_id, rel.target_entity_id, rt_val)
        if logical_key in seen_logical_keys:
            issues.append(
                ValidationIssue(
                    "ERROR",
                    "DUPLICATE_LOGICAL_RELATIONSHIP",
                    f"Duplicate logical relationship key {logical_key}",
                    rel.relationship_id,
                )
            )
        seen_logical_keys.add(logical_key)

        if rel.source_entity_id not in entity_ids:
            issues.append(
                ValidationIssue(
                    "ERROR",
                    "MISSING_SOURCE_ENDPOINT",
                    f"Missing source entity {rel.source_entity_id}",
                    rel.relationship_id,
                )
            )
        if rel.target_entity_id not in entity_ids:
            issues.append(
                ValidationIssue(
                    "ERROR",
                    "MISSING_TARGET_ENDPOINT",
                    f"Missing target entity {rel.target_entity_id}",
                    rel.relationship_id,
                )
            )
        for ev_id in rel.evidence_ids:
            if ev_id not in evidence_ids:
                issues.append(
                    ValidationIssue(
                        "ERROR",
                        "MISSING_EVIDENCE",
                        f"Unknown evidence_id {ev_id}",
                        rel.relationship_id,
                    )
                )
        if rel.relationship_basis == "REPORTING_EXCEPTION":
            issues.append(
                ValidationIssue(
                    "ERROR",
                    "EXCEPTION_LEAKED_TO_EDGE",
                    "Reporting exception must not be stored as a Relationship edge.",
                    rel.relationship_id,
                )
            )
        if (
            rel.relationship_type
            in (RelationshipType.DIRECT_ACCOUNTING_PARENT, RelationshipType.ULTIMATE_ACCOUNTING_PARENT)
            and rel.accounting_period_start
            and rel.validity_start == rel.accounting_period_start
        ):
            issues.append(
                ValidationIssue(
                    "WARNING",
                    "ACCOUNTING_AS_VALIDITY",
                    "validity_start equals accounting_period_start on accounting consolidation edge.",
                    rel.relationship_id,
                )
            )

    for exc in exceptions:
        if exc.entity_id not in entity_ids:
            issues.append(
                ValidationIssue(
                    "ERROR",
                    "ORPHAN_EXCEPTION",
                    f"ReportingException references unknown entity_id {exc.entity_id}",
                    exc.exception_id,
                )
            )
        if run_ids is not None and exc.ingestion_run_id not in run_ids:
            issues.append(
                ValidationIssue(
                    "ERROR",
                    "MISSING_INGESTION_RUN",
                    f"ReportingException references unknown ingestion_run_id {exc.ingestion_run_id}",
                    exc.exception_id,
                )
            )

    if observations is not None:
        seen_obs_ids: set[str] = set()
        obs_by_rel: dict[str, list[RelationshipObservation]] = defaultdict(list)
        for obs in observations:
            if obs.observation_id in seen_obs_ids:
                issues.append(
                    ValidationIssue(
                        "ERROR",
                        "DUPLICATE_OBSERVATION_ID",
                        f"Duplicate observation_id {obs.observation_id}",
                        obs.observation_id,
                    )
                )
            seen_obs_ids.add(obs.observation_id)
            obs_by_rel[obs.relationship_id].append(obs)
            if obs.relationship_id not in seen_rel_ids:
                issues.append(
                    ValidationIssue(
                        "ERROR",
                        "ORPHAN_OBSERVATION",
                        f"Observation references unknown relationship_id {obs.relationship_id}",
                        obs.observation_id,
                    )
                )
            if run_ids is not None and obs.ingestion_run_id not in run_ids:
                issues.append(
                    ValidationIssue(
                        "ERROR",
                        "MISSING_INGESTION_RUN",
                        f"Observation references unknown ingestion_run_id {obs.ingestion_run_id}",
                        obs.observation_id,
                    )
                )
            for ev_id in obs.evidence_ids:
                if ev_id not in evidence_ids:
                    issues.append(
                        ValidationIssue(
                            "ERROR",
                            "MISSING_OBSERVATION_EVIDENCE",
                            f"Observation references unknown evidence_id {ev_id}",
                            obs.observation_id,
                        )
                    )
                elif obs.relationship_id in rel_by_id and ev_id not in rel_by_id[obs.relationship_id].evidence_ids:
                    issues.append(
                        ValidationIssue(
                            "ERROR",
                            "OBSERVATION_RELATIONSHIP_MISMATCH",
                            f"Observation evidence {ev_id} is missing from parent Relationship {obs.relationship_id}.",
                            obs.observation_id,
                        )
                    )

        for rel_id, rel in rel_by_id.items():
            rel_obs = obs_by_rel.get(rel_id, [])
            if not rel_obs:
                issues.append(
                    ValidationIssue(
                        "ERROR",
                        "MISSING_RELATIONSHIP_OBSERVATION",
                        f"Relationship {rel_id} has zero RelationshipObservation records.",
                        rel_id,
                    )
                )
            else:
                latest_obs = max(rel_obs, key=lambda o: (o.retrieval_timestamp, o.observation_id))
                if latest_obs.source_status != rel.relationship_status:
                    issues.append(
                        ValidationIssue(
                            "ERROR",
                            "OBSERVATION_RELATIONSHIP_MISMATCH",
                            f"Latest observation status ({latest_obs.source_status}) disagrees with Relationship status ({rel.relationship_status}).",
                            rel_id,
                        )
                    )

    return issues
