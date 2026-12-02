"""Unit tests for canonical OwnGraph data models."""

import unittest

import tests  # noqa: F401
from owngraph.models import (
    Entity,
    EntityIdentifier,
    EntityType,
    IdentifierScheme,
    Relationship,
    RelationshipType,
    ReportingException,
    SourceEvidence,
    VerificationStatus,
    make_stable_id,
)


class TestCanonicalModels(unittest.TestCase):
    def test_entity_does_not_require_lei_and_supports_brands_and_branches(self) -> None:
        brand = Entity(
            entity_id=make_stable_id("ent", "BRAND", "Classmate"),
            canonical_name="Classmate",
            entity_type=EntityType.BRAND,
            country="IN",
        )
        branch = Entity(
            entity_id=make_stable_id("ent", "LEI", "254900C9EP3HFDT6EN57"),
            canonical_name="Tata Consultancy Services Limited",
            entity_type=EntityType.BRANCH,
            country="NO",
        )
        self.assertTrue(brand.entity_id.startswith("ent_"))
        self.assertEqual(brand.entity_type, EntityType.BRAND)
        self.assertEqual(branch.entity_type, EntityType.BRANCH)

    def test_identifier_validation(self) -> None:
        valid_lei = EntityIdentifier(
            identifier_id="id_1",
            entity_id="ent_1",
            scheme=IdentifierScheme.LEI,
            value="335800ZJKU9GPQRE2U66",
            is_primary=True,
        )
        self.assertEqual(valid_lei.value, "335800ZJKU9GPQRE2U66")

        with self.assertRaises(ValueError):
            EntityIdentifier("id_2", "ent_1", IdentifierScheme.LEI, "BAD_LEI")
        with self.assertRaises(ValueError):
            EntityIdentifier("id_3", "ent_1", IdentifierScheme.WIKIDATA_QID, "12345")

    def test_nullable_ownership_percentage_and_bounds(self) -> None:
        rel = Relationship(
            relationship_id="rel_1",
            source_entity_id="ent_child",
            target_entity_id="ent_parent",
            relationship_type=RelationshipType.DIRECT_ACCOUNTING_PARENT,
            relationship_basis="ACCOUNTING_CONSOLIDATION",
            relationship_status="ACTIVE",
            retrieval_timestamp="2026-12-01T20:00:00Z",
            ownership_percentage=None,
            evidence_ids=["ev_1"],
            verification_status=VerificationStatus.CORROBORATED,
        )
        self.assertIsNone(rel.ownership_percentage)
        with self.assertRaises(ValueError):
            Relationship(
                relationship_id="rel_bad",
                source_entity_id="ent_child",
                target_entity_id="ent_parent",
                relationship_type=RelationshipType.OWNED_BY,
                relationship_basis="EQUITY",
                relationship_status="ACTIVE",
                retrieval_timestamp="2026-12-01T20:00:00Z",
                ownership_percentage=105.0,
                evidence_ids=["ev_1"],
            )

    def test_separate_direct_and_ultimate_parent_ids(self) -> None:
        direct_id = make_stable_id("rel", "ent_c", "ent_p", RelationshipType.DIRECT_ACCOUNTING_PARENT.value)
        ult_id = make_stable_id("rel", "ent_c", "ent_p", RelationshipType.ULTIMATE_ACCOUNTING_PARENT.value)
        self.assertNotEqual(direct_id, ult_id)

    def test_multiple_evidence_and_exception_model(self) -> None:
        rel = Relationship(
            relationship_id="rel_multi",
            source_entity_id="ent_a",
            target_entity_id="ent_b",
            relationship_type=RelationshipType.DIRECT_ACCOUNTING_PARENT,
            relationship_basis="ACCOUNTING_CONSOLIDATION",
            relationship_status="ACTIVE",
            retrieval_timestamp="2026-12-01T20:00:00Z",
            evidence_ids=["ev_1"],
        )
        rel.add_evidence("ev_2")
        rel.add_evidence("ev_1")
        self.assertEqual(rel.evidence_ids, ["ev_1", "ev_2"])

        exc = ReportingException(
            exception_id="exc_1",
            entity_id="ent_a",
            lei="335800YLT7FVL71YN622",
            source_category="DIRECT_ACCOUNTING_CONSOLIDATION_PARENT",
            source_reason="NON_CONSOLIDATING",
            source_url="https://api.gleif.org/exc",
            ingestion_run_id="run_1",
            retrieval_timestamp="2026-12-01T20:00:00Z",
        )
        self.assertEqual(exc.source_reason, "NON_CONSOLIDATING")

        ev = SourceEvidence(
            evidence_id="ev_1",
            source_system="GLEIF",
            source_record_id="REC1",
            source_url="https://api.gleif.org/rel",
            ingestion_run_id="run_1",
            retrieval_timestamp="2026-12-01T20:00:00Z",
        )
        self.assertEqual(ev.source_system, "GLEIF")


if __name__ == "__main__":
    unittest.main()
