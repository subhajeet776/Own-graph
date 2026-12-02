"""Idempotent transactional Neo4j importer for OwnGraph canonical datasets."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, TypeVar

from neo4j import Driver, ManagedTransaction
from neo4j.exceptions import Neo4jError

from owngraph.models import (
    Entity,
    EntityAlias,
    EntityIdentifier,
    IngestionRun,
    Relationship,
    RelationshipObservation,
    RelationshipType,
    ReportingException,
    SourceEvidence,
)
from owngraph.resolution import normalize_name_ampersand
from owngraph.validation import ValidationIssue, validate_canonical_dataset

from .connection import Neo4jSettings, create_driver
from .schema import apply_schema

logger = logging.getLogger(__name__)
T = TypeVar("T")


class DatasetValidationError(ValueError):
    """Raised when pre-import canonical dataset validation fails."""

    def __init__(self, issues: list[ValidationIssue]) -> None:
        self.issues = issues
        summary = "; ".join(f"[{i.code}] {i.message}" for i in issues[:5])
        super().__init__(f"Dataset validation failed with {len(issues)} issue(s): {summary}")


class BatchImportError(RuntimeError):
    """Raised when a transactional Neo4j batch write fails."""

    def __init__(self, stage: str, batch_index: int, batch_size: int, detail: str) -> None:
        self.stage = stage
        self.batch_index = batch_index
        self.batch_size = batch_size
        self.detail = detail
        super().__init__(f"Batch import failed at stage={stage} batch={batch_index} (rows={batch_size}): {detail}")


class ImportVerificationError(RuntimeError):
    """Raised when post-import Neo4j counts fail to match validated input bundle counts."""

    def __init__(self, discrepancies: list[str]) -> None:
        self.discrepancies = discrepancies
        super().__init__(f"Post-import verification failed: {'; '.join(discrepancies)}")


@dataclass
class CanonicalDatasetBundle:
    """Validated collection of canonical models ready for Neo4j import."""

    entities: list[Entity]
    identifiers: list[EntityIdentifier]
    aliases: list[EntityAlias]
    relationships: list[Relationship]
    observations: list[RelationshipObservation]
    evidence: list[SourceEvidence]
    exceptions: list[ReportingException]
    ingestion_runs: list[IngestionRun]


@dataclass
class ImportSummary:
    """Actual Neo4j import execution counters and node/edge deltas."""

    elapsed_seconds: float
    schema: dict[str, int]
    input_counts: dict[str, int]
    db_node_counts: dict[str, int]
    db_relationship_counts: dict[str, int]
    db_metadata_link_counts: dict[str, int]
    batches_executed: int
    verification_passed: bool = True
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    failed_batches: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _chunked(items: list[T], size: int) -> Iterable[tuple[int, list[T]]]:
    for idx in range(0, len(items), size):
        yield idx // size, items[idx : idx + size]


def load_canonical_bundle(processed_dir: Path) -> CanonicalDatasetBundle:
    """Load and validate canonical JSON datasets (excluding quarantined candidates)."""
    def _read_json(name: str) -> list[dict[str, Any]]:
        path = processed_dir / name
        if not path.exists():
            raise FileNotFoundError(f"Required canonical dataset file missing: {path}")
        return json.loads(path.read_text(encoding="utf-8"))

    entities = [Entity(**row) for row in _read_json("entities.json")]
    identifiers = [EntityIdentifier(**row) for row in _read_json("identifiers.json")]
    aliases = [EntityAlias(**row) for row in _read_json("aliases.json")]
    relationships = [Relationship(**row) for row in _read_json("relationships.json")]

    obs_raw = _read_json("relationship_observations.json")
    observations = [
        RelationshipObservation(
            observation_id=row["observation_id"],
            relationship_id=row["relationship_id"],
            source_record_id=row["source_record_id"],
            source_status=row["source_status"],
            retrieval_timestamp=row["retrieval_timestamp"],
            ingestion_run_id=row["ingestion_run_id"],
            accounting_period_start=row.get("accounting_period_start"),
            accounting_period_end=row.get("accounting_period_end"),
            validity_start=row.get("validity_start"),
            validity_end=row.get("validity_end"),
            ownership_percentage=row.get("ownership_percentage"),
            evidence_ids=tuple(row.get("evidence_ids") or ()),
        )
        for row in obs_raw
    ]

    evidence = [SourceEvidence(**row) for row in _read_json("source_evidence.json")]
    exceptions = [ReportingException(**row) for row in _read_json("reporting_exceptions.json")]
    ingestion_runs = [IngestionRun(**row) for row in _read_json("ingestion_runs.json")]

    return CanonicalDatasetBundle(
        entities=entities,
        identifiers=identifiers,
        aliases=aliases,
        relationships=relationships,
        observations=observations,
        evidence=evidence,
        exceptions=exceptions,
        ingestion_runs=ingestion_runs,
    )


def _merge_runs(tx: ManagedTransaction, rows: list[dict[str, Any]]) -> None:
    tx.run(
        """
        UNWIND $rows AS row
        MERGE (r:IngestionRun {run_id: row.run_id})
        ON CREATE SET
            r.source_system = row.source_system,
            r.started_at_utc = row.started_at_utc,
            r.finished_at_utc = row.finished_at_utc,
            r.status = row.status,
            r.requests_attempted = row.requests_attempted,
            r.requests_succeeded = row.requests_succeeded,
            r.cache_hits = row.cache_hits,
            r.parameters_json = row.parameters_json,
            r.records_ingested_json = row.records_ingested_json
        """,
        rows=rows,
    ).consume()


def _merge_entities(tx: ManagedTransaction, rows: list[dict[str, Any]]) -> None:
    tx.run(
        """
        UNWIND $rows AS row
        MERGE (e:Entity {entity_id: row.entity_id})
        SET
            e.canonical_name = row.canonical_name,
            e.normalized_name = row.normalized_name,
            e.entity_type = row.entity_type,
            e.jurisdiction = row.jurisdiction,
            e.country = row.country,
            e.entity_status = row.entity_status,
            e.registration_status = row.registration_status,
            e.legal_form = row.legal_form,
            e.industry = row.industry,
            e.official_website = row.official_website,
            e.created_at_utc = coalesce(e.created_at_utc, row.created_at_utc),
            e.updated_at_utc = row.updated_at_utc
        """,
        rows=rows,
    ).consume()


def _merge_evidence(tx: ManagedTransaction, rows: list[dict[str, Any]]) -> None:
    tx.run(
        """
        UNWIND $rows AS row
        MERGE (ev:SourceEvidence {evidence_id: row.evidence_id})
        ON CREATE SET
            ev.source_system = row.source_system,
            ev.source_record_id = row.source_record_id,
            ev.source_url = row.source_url,
            ev.ingestion_run_id = row.ingestion_run_id,
            ev.retrieval_timestamp = row.retrieval_timestamp,
            ev.corroboration_level = row.corroboration_level,
            ev.corroboration_documents = row.corroboration_documents,
            ev.statement_rank = row.statement_rank,
            ev.qualifiers_json = row.qualifiers_json,
            ev.references_json = row.references_json,
            ev.raw_payload_path = row.raw_payload_path,
            ev.notes = row.notes
        WITH ev, row
        MATCH (r:IngestionRun {run_id: row.ingestion_run_id})
        MERGE (ev)-[:CAPTURED_IN]->(r)
        """,
        rows=rows,
    ).consume()


def _merge_identifiers(tx: ManagedTransaction, rows: list[dict[str, Any]]) -> None:
    tx.run(
        """
        UNWIND $rows AS row
        MERGE (i:EntityIdentifier {identifier_id: row.identifier_id})
        SET
            i.entity_id = row.entity_id,
            i.scheme = row.scheme,
            i.value = row.value,
            i.authority = row.authority,
            i.is_primary = row.is_primary
        WITH i, row
        MATCH (e:Entity {entity_id: row.entity_id})
        MERGE (e)-[:HAS_IDENTIFIER]->(i)
        WITH i, row
        UNWIND row.evidence_ids AS ev_id
        MATCH (ev:SourceEvidence {evidence_id: ev_id})
        MERGE (i)-[:SUPPORTED_BY]->(ev)
        """,
        rows=rows,
    ).consume()


def _merge_aliases(tx: ManagedTransaction, rows: list[dict[str, Any]]) -> None:
    tx.run(
        """
        UNWIND $rows AS row
        MERGE (a:EntityAlias {alias_id: row.alias_id})
        SET
            a.entity_id = row.entity_id,
            a.alias_name = row.alias_name,
            a.normalized_name = row.normalized_name,
            a.alias_type = row.alias_type,
            a.language = row.language,
            a.source_system = row.source_system
        WITH a, row
        MATCH (e:Entity {entity_id: row.entity_id})
        MERGE (e)-[:HAS_ALIAS]->(a)
        """,
        rows=rows,
    ).consume()


def _merge_exceptions(tx: ManagedTransaction, rows: list[dict[str, Any]]) -> None:
    tx.run(
        """
        UNWIND $rows AS row
        MERGE (ex:ReportingException {exception_id: row.exception_id})
        ON CREATE SET
            ex.entity_id = row.entity_id,
            ex.lei = row.lei,
            ex.source_category = row.source_category,
            ex.source_reason = row.source_reason,
            ex.reference = row.reference,
            ex.source_url = row.source_url,
            ex.ingestion_run_id = row.ingestion_run_id,
            ex.retrieval_timestamp = row.retrieval_timestamp,
            ex.notes = row.notes
        WITH ex, row
        MATCH (e:Entity {entity_id: row.entity_id})
        MERGE (e)-[:HAS_REPORTING_EXCEPTION]->(ex)
        WITH ex, row
        MATCH (r:IngestionRun {run_id: row.ingestion_run_id})
        MERGE (ex)-[:RECORDED_IN]->(r)
        """,
        rows=rows,
    ).consume()


def _merge_relationship_and_observations_tx(
    tx: ManagedTransaction,
    rel_type: RelationshipType,
    rel_rows: list[dict[str, Any]],
    obs_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Synchronize corporate traversal edges and immutable observations in one transaction.

    Protects newer relationship state against older imports, remains idempotent on
    identical re-imports, and reports equal-timestamp conflicting content without
    silently overwriting.
    """
    edge_cypher = f"""
        UNWIND $rows AS row
        MATCH (src:Entity {{entity_id: row.source_entity_id}})
        MATCH (dst:Entity {{entity_id: row.target_entity_id}})
        MERGE (src)-[r:{rel_type.value} {{relationship_id: row.relationship_id}}]->(dst)
        WITH r, row,
             (r.retrieval_timestamp IS NULL) AS is_new,
             (r.retrieval_timestamp IS NOT NULL AND row.retrieval_timestamp > r.retrieval_timestamp) AS is_newer,
             (r.retrieval_timestamp IS NOT NULL AND row.retrieval_timestamp = r.retrieval_timestamp AND (
                 coalesce(r.relationship_status, '') <> coalesce(row.relationship_status, '') OR
                 coalesce(toString(r.ownership_percentage), '') <> coalesce(toString(row.ownership_percentage), '') OR
                 coalesce(r.validity_start, '') <> coalesce(row.validity_start, '') OR
                 coalesce(r.validity_end, '') <> coalesce(row.validity_end, '') OR
                 coalesce(r.accounting_period_start, '') <> coalesce(row.accounting_period_start, '') OR
                 coalesce(r.accounting_period_end, '') <> coalesce(row.accounting_period_end, '')
             )) AS has_conflict
        FOREACH (_ IN CASE WHEN is_new OR is_newer THEN [1] ELSE [] END |
            SET r.relationship_basis = row.relationship_basis,
                r.relationship_status = row.relationship_status,
                r.registration_status = row.registration_status,
                r.ownership_percentage = row.ownership_percentage,
                r.validity_start = row.validity_start,
                r.validity_end = row.validity_end,
                r.accounting_period_start = row.accounting_period_start,
                r.accounting_period_end = row.accounting_period_end,
                r.verification_status = row.verification_status,
                r.retrieval_timestamp = row.retrieval_timestamp,
                r.has_timestamp_conflict = false
        )
        FOREACH (_ IN CASE WHEN has_conflict THEN [1] ELSE [] END |
            SET r.has_timestamp_conflict = true
        )
        WITH r, row, has_conflict,
             reduce(acc = coalesce(r.evidence_ids, []), x IN row.evidence_ids |
                    CASE WHEN x IN acc THEN acc ELSE acc + x END) AS merged_ev
        SET r.evidence_ids = merged_ev,
            r.evidence_count = size(merged_ev)
        WITH row, has_conflict, r
        WHERE has_conflict
        RETURN row.relationship_id AS relationship_id,
               row.retrieval_timestamp AS timestamp,
               r.relationship_status AS existing_status,
               row.relationship_status AS incoming_status
    """
    conflicts = [dict(rec) for rec in tx.run(edge_cypher, rows=rel_rows)]

    if obs_rows:
        tx.run(
            """
            UNWIND $obs_rows AS obs
            MATCH (src:Entity {entity_id: obs.source_entity_id})
            MATCH (dst:Entity {entity_id: obs.target_entity_id})
            MERGE (o:RelationshipObservation {observation_id: obs.observation_id})
            ON CREATE SET
                o.relationship_id = obs.relationship_id,
                o.source_record_id = obs.source_record_id,
                o.source_status = obs.source_status,
                o.retrieval_timestamp = obs.retrieval_timestamp,
                o.ingestion_run_id = obs.ingestion_run_id,
                o.accounting_period_start = obs.accounting_period_start,
                o.accounting_period_end = obs.accounting_period_end,
                o.validity_start = obs.validity_start,
                o.validity_end = obs.validity_end,
                o.ownership_percentage = obs.ownership_percentage
            MERGE (src)-[:OBSERVATION_SOURCE]->(o)
            MERGE (o)-[:OBSERVATION_TARGET]->(dst)
            WITH o, obs
            MATCH (r:IngestionRun {run_id: obs.ingestion_run_id})
            MERGE (o)-[:RECORDED_IN]->(r)
            WITH o, obs
            UNWIND obs.evidence_ids AS ev_id
            MATCH (ev:SourceEvidence {evidence_id: ev_id})
            MERGE (o)-[:SUPPORTED_BY]->(ev)
            """,
            obs_rows=obs_rows,
        ).consume()

    return conflicts


def query_database_counts(driver: Driver, database: str = "neo4j") -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """Query exact node counts, corporate edge counts, and provenance link counts."""
    node_labels = [
        "Entity",
        "EntityIdentifier",
        "EntityAlias",
        "RelationshipObservation",
        "SourceEvidence",
        "ReportingException",
        "IngestionRun",
    ]
    corp_types = [rt.value for rt in RelationshipType]
    meta_types = [
        "HAS_IDENTIFIER",
        "HAS_ALIAS",
        "HAS_REPORTING_EXCEPTION",
        "OBSERVATION_SOURCE",
        "OBSERVATION_TARGET",
        "SUPPORTED_BY",
        "CAPTURED_IN",
        "RECORDED_IN",
    ]

    node_counts: dict[str, int] = {}
    corp_counts: dict[str, int] = {}
    meta_counts: dict[str, int] = {}

    with driver.session(database=database) as session:
        for lbl in node_labels:
            rec = session.run(f"MATCH (n:{lbl}) RETURN count(n) AS cnt").single()
            node_counts[lbl] = int(rec["cnt"]) if rec else 0
        for rt in corp_types:
            rec = session.run(f"MATCH ()-[r:{rt}]->() RETURN count(r) AS cnt").single()
            corp_counts[rt] = int(rec["cnt"]) if rec else 0
        for mt in meta_types:
            rec = session.run(f"MATCH ()-[r:{mt}]->() RETURN count(r) AS cnt").single()
            meta_counts[mt] = int(rec["cnt"]) if rec else 0

    return node_counts, corp_counts, meta_counts


class Neo4jDatasetImporter:
    """Validates canonical bundles and imports them idempotently into Neo4j."""

    def __init__(self, driver: Driver, database: str = "neo4j", batch_size: int = 100, verify_counts: bool = True) -> None:
        self.driver = driver
        self.database = database
        self.batch_size = max(1, batch_size)
        self.verify_counts = verify_counts

    def _run_batch(self, stage: str, batch_idx: int, row_count: int, fn: Any, *args: Any) -> Any:
        try:
            with self.driver.session(database=self.database) as session:
                return session.execute_write(fn, *args)
        except Neo4jError as exc:
            raise BatchImportError(stage, batch_idx, row_count, f"{exc.code}: {exc.message}") from exc

    def _verify_imported_counts(
        self,
        bundle: CanonicalDatasetBundle,
        node_counts: dict[str, int],
        corp_counts: dict[str, int],
        meta_counts: dict[str, int],
    ) -> None:
        """Compare actual Neo4j counts against bundle counts to detect silent drops."""
        discrepancies: list[str] = []
        expected_nodes = {
            "Entity": len(bundle.entities),
            "EntityIdentifier": len(bundle.identifiers),
            "EntityAlias": len(bundle.aliases),
            "RelationshipObservation": len(bundle.observations),
            "SourceEvidence": len(bundle.evidence),
            "ReportingException": len(bundle.exceptions),
            "IngestionRun": len(bundle.ingestion_runs),
        }
        for label, min_expected in expected_nodes.items():
            actual = node_counts.get(label, 0)
            if actual < min_expected:
                discrepancies.append(f"Node {label}: expected >= {min_expected}, got {actual}")

        expected_rel_by_type: dict[str, int] = defaultdict(int)
        for r in bundle.relationships:
            expected_rel_by_type[r.relationship_type.value] += 1
        for rtype, min_expected in expected_rel_by_type.items():
            actual = corp_counts.get(rtype, 0)
            if actual < min_expected:
                discrepancies.append(f"Edge {rtype}: expected >= {min_expected}, got {actual}")

        unique_obs_ev = len({(o.observation_id, ev) for o in bundle.observations for ev in o.evidence_ids})
        unique_id_ev = len({(i.identifier_id, ev) for i in bundle.identifiers for ev in i.evidence_ids})
        expected_meta = {
            "HAS_IDENTIFIER": len(bundle.identifiers),
            "HAS_ALIAS": len(bundle.aliases),
            "HAS_REPORTING_EXCEPTION": len(bundle.exceptions),
            "OBSERVATION_SOURCE": len(bundle.observations),
            "OBSERVATION_TARGET": len(bundle.observations),
            "SUPPORTED_BY": unique_obs_ev + unique_id_ev,
            "CAPTURED_IN": len(bundle.evidence),
            "RECORDED_IN": len(bundle.observations) + len(bundle.exceptions),
        }
        for mtype, min_expected in expected_meta.items():
            actual = meta_counts.get(mtype, 0)
            if actual < min_expected:
                discrepancies.append(f"Metadata link {mtype}: expected >= {min_expected}, got {actual}")

        if discrepancies:
            raise ImportVerificationError(discrepancies)

    def import_bundle(self, bundle: CanonicalDatasetBundle) -> ImportSummary:
        """Validate, apply schema, and execute transactional idempotent import."""
        started = time.monotonic()

        issues = validate_canonical_dataset(
            entities=bundle.entities,
            identifiers=bundle.identifiers,
            relationships=bundle.relationships,
            evidence=bundle.evidence,
            exceptions=bundle.exceptions,
            observations=bundle.observations,
            aliases=bundle.aliases,
            ingestion_runs=bundle.ingestion_runs,
        )
        errors = [i for i in issues if i.severity == "ERROR"]
        if errors:
            raise DatasetValidationError(errors)

        schema_res = apply_schema(self.driver, database=self.database)
        batches_executed = 0
        all_conflicts: list[dict[str, Any]] = []

        # 1. IngestionRuns
        run_rows = [
            {
                "run_id": r.run_id,
                "source_system": r.source_system,
                "started_at_utc": r.started_at_utc,
                "finished_at_utc": r.finished_at_utc,
                "status": r.status,
                "requests_attempted": r.requests_attempted,
                "requests_succeeded": r.requests_succeeded,
                "cache_hits": r.cache_hits,
                "parameters_json": json.dumps(r.parameters, ensure_ascii=False),
                "records_ingested_json": json.dumps(r.records_ingested, ensure_ascii=False),
            }
            for r in bundle.ingestion_runs
        ]
        for b_idx, chunk in _chunked(run_rows, self.batch_size):
            self._run_batch("ingestion_runs", b_idx, len(chunk), _merge_runs, chunk)
            batches_executed += 1

        # 2. Entities
        ent_rows = [
            {
                **e.to_dict(),
                "normalized_name": normalize_name_ampersand(e.canonical_name),
            }
            for e in bundle.entities
        ]
        for b_idx, chunk in _chunked(ent_rows, self.batch_size):
            self._run_batch("entities", b_idx, len(chunk), _merge_entities, chunk)
            batches_executed += 1

        # 3. SourceEvidence
        ev_rows = [
            {
                "evidence_id": ev.evidence_id,
                "source_system": ev.source_system,
                "source_record_id": ev.source_record_id,
                "source_url": ev.source_url,
                "ingestion_run_id": ev.ingestion_run_id,
                "retrieval_timestamp": ev.retrieval_timestamp,
                "corroboration_level": ev.corroboration_level,
                "corroboration_documents": ev.corroboration_documents,
                "statement_rank": ev.statement_rank,
                "qualifiers_json": json.dumps(ev.qualifiers, ensure_ascii=False),
                "references_json": json.dumps(ev.references, ensure_ascii=False),
                "raw_payload_path": ev.raw_payload_path,
                "notes": ev.notes,
            }
            for ev in bundle.evidence
        ]
        for b_idx, chunk in _chunked(ev_rows, self.batch_size):
            self._run_batch("source_evidence", b_idx, len(chunk), _merge_evidence, chunk)
            batches_executed += 1

        # 4. EntityIdentifiers
        id_rows = [i.to_dict() for i in bundle.identifiers]
        for b_idx, chunk in _chunked(id_rows, self.batch_size):
            self._run_batch("entity_identifiers", b_idx, len(chunk), _merge_identifiers, chunk)
            batches_executed += 1

        # 5. EntityAliases
        alias_rows = [a.to_dict() for a in bundle.aliases]
        for b_idx, chunk in _chunked(alias_rows, self.batch_size):
            self._run_batch("entity_aliases", b_idx, len(chunk), _merge_aliases, chunk)
            batches_executed += 1

        # 6. ReportingExceptions (isolated from corporate edges)
        exc_rows = [ex.to_dict() for ex in bundle.exceptions]
        for b_idx, chunk in _chunked(exc_rows, self.batch_size):
            self._run_batch("reporting_exceptions", b_idx, len(chunk), _merge_exceptions, chunk)
            batches_executed += 1

        # 7. Corporate Relationships + synchronized RelationshipObservations (grouped by RelationshipType)
        obs_by_rel_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
        rel_endpoints: dict[str, tuple[str, str]] = {
            r.relationship_id: (r.source_entity_id, r.target_entity_id) for r in bundle.relationships
        }
        for obs in bundle.observations:
            src_id, dst_id = rel_endpoints[obs.relationship_id]
            obs_dict = obs.to_dict()
            obs_dict["source_entity_id"] = src_id
            obs_dict["target_entity_id"] = dst_id
            obs_by_rel_id[obs.relationship_id].append(obs_dict)

        rels_by_type: dict[RelationshipType, list[dict[str, Any]]] = defaultdict(list)
        for rel in bundle.relationships:
            rels_by_type[rel.relationship_type].append(rel.to_dict())

        for rel_type, rows in rels_by_type.items():
            for b_idx, chunk in _chunked(rows, self.batch_size):
                chunk_obs: list[dict[str, Any]] = []
                for row in chunk:
                    chunk_obs.extend(obs_by_rel_id.get(row["relationship_id"], []))
                batch_conflicts = self._run_batch(
                    f"relationships_{rel_type.value}",
                    b_idx,
                    len(chunk),
                    _merge_relationship_and_observations_tx,
                    rel_type,
                    chunk,
                    chunk_obs,
                )
                if isinstance(batch_conflicts, list):
                    all_conflicts.extend(batch_conflicts)
                batches_executed += 1

        node_counts, corp_counts, meta_counts = query_database_counts(self.driver, self.database)
        if self.verify_counts:
            self._verify_imported_counts(bundle, node_counts, corp_counts, meta_counts)
        elapsed = round(time.monotonic() - started, 3)

        return ImportSummary(
            elapsed_seconds=elapsed,
            schema=schema_res,
            input_counts={
                "entities": len(bundle.entities),
                "identifiers": len(bundle.identifiers),
                "aliases": len(bundle.aliases),
                "relationships": len(bundle.relationships),
                "relationship_observations": len(bundle.observations),
                "evidence": len(bundle.evidence),
                "reporting_exceptions": len(bundle.exceptions),
                "ingestion_runs": len(bundle.ingestion_runs),
            },
            db_node_counts=node_counts,
            db_relationship_counts=corp_counts,
            db_metadata_link_counts=meta_counts,
            batches_executed=batches_executed,
            verification_passed=True,
            conflicts=all_conflicts,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Import OwnGraph canonical JSON dataset into Neo4j.")
    parser.add_argument(
        "--processed-dir",
        type=Path,
        default=Path(__file__).resolve().parents[3] / "data" / "processed",
        help="Path to normalized canonical JSON directory.",
    )
    parser.add_argument("--batch-size", type=int, default=100, help="Transactional batch size.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Neo4jSettings.from_env()
    if not settings.password:
        print("ERROR: NEO4J_PASSWORD is not set in environment or .env.", file=sys.stderr)
        return 2

    bundle = load_canonical_bundle(args.processed_dir)
    driver = create_driver(settings)
    try:
        importer = Neo4jDatasetImporter(driver=driver, database=settings.database, batch_size=args.batch_size)
        summary = importer.import_bundle(bundle)
        print(json.dumps(summary.to_dict(), indent=2, ensure_ascii=False))
        return 0
    finally:
        driver.close()


if __name__ == "__main__":
    sys.exit(main())
