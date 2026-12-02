"""Tests for Task 001 audit and canonical dataset invariant validation."""

import unittest
from pathlib import Path

import tests  # noqa: F401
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
)
from owngraph.validation import audit_task_001, validate_canonical_dataset

ROOT = Path(__file__).resolve().parents[1]


class TestValidationAndAudit(unittest.TestCase):
    def test_task001_audit_matches_real_preserved_outputs(self) -> None:
        report = audit_task_001(ROOT / "research")
        self.assertEqual(report.entity_row_count, 253)
        self.assertEqual(report.unique_lei_count, 253)
        self.assertEqual(report.relationships_csv_total_rows, 262)
        self.assertEqual(report.relationship_row_count, 246)
        self.assertEqual(report.unique_relationship_count, 246)
        self.assertEqual(report.reporting_exception_count, 16)
        self.assertEqual(report.missing_relationship_endpoints, [])
        self.assertEqual(report.invalid_leis, [])
        self.assertEqual(report.child_count_mismatches, [])
        self.assertEqual(len(report.direct_vs_ultimate_same_endpoint_pairs), 2)

    def test_canonical_validator_catches_missing_endpoint_and_exception_leak_and_conflict(self) -> None:
        e1 = Entity("ent_1", "Child Co", EntityType.LEGAL_ENTITY, entity_status="ACTIVE", registration_status="LAPSED")
        e2 = Entity("ent_2", "Parent Co", EntityType.LEGAL_ENTITY)
        ev = SourceEvidence("ev_1", "GLEIF", "R1", "https://api.gleif.org/r", "run_1", "2026-12-01T00:00:00Z")

        # Identifier conflict: same LEI mapped to 2 entities
        id1 = EntityIdentifier("id_1", "ent_1", IdentifierScheme.LEI, "335800ZJKU9GPQRE2U66")
        id2 = EntityIdentifier("id_2", "ent_2", IdentifierScheme.LEI, "335800ZJKU9GPQRE2U66")

        # Missing target endpoint + exception leaked as edge + accounting period used as validity_start
        bad_rel = Relationship(
            relationship_id="rel_bad",
            source_entity_id="ent_1",
            target_entity_id="ent_missing",
            relationship_type=RelationshipType.DIRECT_ACCOUNTING_PARENT,
            relationship_basis="REPORTING_EXCEPTION",
            relationship_status="ACTIVE",
            validity_start="2024-04-01",
            accounting_period_start="2024-04-01",
            evidence_ids=["ev_1"],
            retrieval_timestamp="2026-12-01T00:00:00Z",
        )
        exc = ReportingException(
            "exc_1", "ent_1", "DIRECT_ACCOUNTING_CONSOLIDATION_PARENT", "NON_CONSOLIDATING",
            "https://api.gleif.org/exc", "run_1", "2026-12-01T00:00:00Z"
        )
        issues = validate_canonical_dataset([e1, e2], [id1, id2], [bad_rel], [ev], [exc])
        codes = {i.code for i in issues}
        self.assertIn("IDENTIFIER_CONFLICT", codes)
        self.assertIn("MISSING_TARGET_ENDPOINT", codes)
        self.assertIn("EXCEPTION_LEAKED_TO_EDGE", codes)
        self.assertIn("ACCOUNTING_AS_VALIDITY", codes)

    def test_c4_extended_pre_import_validation_rules(self) -> None:
        e1 = Entity("ent_1", "Alpha Ltd", EntityType.LEGAL_ENTITY)
        e2 = Entity("ent_2", "Beta Ltd", EntityType.LEGAL_ENTITY)
        run1 = IngestionRun("run_1", "GLEIF")
        ev1 = SourceEvidence("ev_1", "GLEIF", "R1", "https://api.gleif.org/r", "run_missing", "2026-12-01T00:00:00Z")

        # Duplicate CIN within same authority + missing identifier evidence
        id1 = EntityIdentifier("id_1", "ent_1", IdentifierScheme.CIN, "U12345MH2000PTC000001", authority="RA000394", evidence_ids=["ev_1"])
        id2 = EntityIdentifier("id_2", "ent_2", IdentifierScheme.CIN, "U12345MH2000PTC000001", authority="RA000394", evidence_ids=[])
        orphan_alias = EntityAlias("al_1", "ent_missing", "Alpha", "alpha", AliasType.LEGAL_NAME)

        # Duplicate logical relationship key + missing observation on second relationship
        rel1 = Relationship("rel_1", "ent_1", "ent_2", RelationshipType.DIRECT_ACCOUNTING_PARENT, "ACCOUNTING_CONSOLIDATION", "ACTIVE", "2026-12-01T00:00:00Z", evidence_ids=["ev_1"])
        rel2 = Relationship("rel_2", "ent_1", "ent_2", RelationshipType.DIRECT_ACCOUNTING_PARENT, "ACCOUNTING_CONSOLIDATION", "INACTIVE", "2026-12-01T00:00:00Z", evidence_ids=["ev_1"])
        obs1 = RelationshipObservation("obs_1", "rel_1", "R1", "INACTIVE", "2026-12-01T00:00:00Z", "run_1", evidence_ids=("ev_1",))

        issues = validate_canonical_dataset(
            entities=[e1, e2],
            identifiers=[id1, id2],
            relationships=[rel1, rel2],
            evidence=[ev1],
            exceptions=[],
            observations=[obs1],
            aliases=[orphan_alias],
            ingestion_runs=[run1],
        )
        codes = {i.code for i in issues}
        self.assertIn("MISSING_INGESTION_RUN", codes)
        self.assertIn("CIN_CONFLICT", codes)
        self.assertIn("MISSING_IDENTIFIER_EVIDENCE", codes)
        self.assertIn("ORPHAN_ALIAS", codes)
        self.assertIn("DUPLICATE_LOGICAL_RELATIONSHIP", codes)
        self.assertIn("MISSING_RELATIONSHIP_OBSERVATION", codes)
        self.assertIn("OBSERVATION_RELATIONSHIP_MISMATCH", codes)


if __name__ == "__main__":
    unittest.main()
