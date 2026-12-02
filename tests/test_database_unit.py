"""Unit tests for Neo4j schema, importer validation/batching, and repository query safety."""

import unittest
from pathlib import Path
from unittest.mock import MagicMock

from neo4j import Query
from neo4j.exceptions import Neo4jError

import tests  # noqa: F401
from owngraph.database import (
    CONSTRAINT_STATEMENTS,
    INDEX_STATEMENTS,
    ImportVerificationError,
    Neo4jDatasetImporter,
    Neo4jSettings,
    apply_schema,
    load_canonical_bundle,
)
from owngraph.database.importer import BatchImportError, DatasetValidationError
from owngraph.models import Relationship, RelationshipType
from owngraph.repositories import Neo4jGraphRepository

ROOT = Path(__file__).resolve().parents[1]


class TestDatabaseUnit(unittest.TestCase):
    def test_schema_statements_are_community_edition_compatible(self) -> None:
        self.assertEqual(len(CONSTRAINT_STATEMENTS), 7)
        self.assertGreaterEqual(len(INDEX_STATEMENTS), 15)
        for stmt in CONSTRAINT_STATEMENTS + INDEX_STATEMENTS:
            self.assertIn("IF NOT EXISTS", stmt)
            self.assertNotIn("IS NOT NULL", stmt)  # Enterprise-only syntax forbidden

        mock_driver = MagicMock()
        mock_session = MagicMock()
        mock_driver.session.return_value.__enter__.return_value = mock_session
        res = apply_schema(mock_driver, database="neo4j")
        self.assertEqual(res["constraints_applied"], len(CONSTRAINT_STATEMENTS))
        self.assertEqual(res["indexes_applied"], len(INDEX_STATEMENTS))

    def test_importer_rejects_invalid_bundle_before_db_write(self) -> None:
        bundle = load_canonical_bundle(ROOT / "data" / "processed")
        # Inject missing endpoint relationship
        bundle.relationships.append(
            Relationship(
                relationship_id="rel_broken",
                source_entity_id=bundle.entities[0].entity_id,
                target_entity_id="ent_nonexistent",
                relationship_type=RelationshipType.DIRECT_ACCOUNTING_PARENT,
                relationship_basis="ACCOUNTING_CONSOLIDATION",
                relationship_status="ACTIVE",
                retrieval_timestamp="2026-12-01T00:00:00Z",
                evidence_ids=[bundle.evidence[0].evidence_id],
            )
        )
        mock_driver = MagicMock()
        importer = Neo4jDatasetImporter(driver=mock_driver)
        with self.assertRaises(DatasetValidationError):
            importer.import_bundle(bundle)
        mock_driver.session.assert_not_called()

    def test_importer_batch_failure_raises_diagnostic_error(self) -> None:
        bundle = load_canonical_bundle(ROOT / "data" / "processed")
        mock_driver = MagicMock()
        mock_session = MagicMock()
        mock_driver.session.return_value.__enter__.return_value = mock_session
        mock_session.execute_write.side_effect = Neo4jError("ConstraintViolation")

        importer = Neo4jDatasetImporter(driver=mock_driver, batch_size=50)
        with self.assertRaises(BatchImportError) as ctx:
            importer.import_bundle(bundle)
        self.assertEqual(ctx.exception.stage, "ingestion_runs")
        self.assertEqual(ctx.exception.batch_index, 0)

    def test_repository_rejects_unbounded_depth_and_uses_parameterized_queries(self) -> None:
        mock_driver = MagicMock()
        mock_session = MagicMock()
        mock_driver.session.return_value.__enter__.return_value = mock_session
        mock_session.run.return_value.single.return_value = {"total": 0, "items": []}

        repo = Neo4jGraphRepository(driver=mock_driver)
        with self.assertRaises(ValueError):
            repo.get_corporate_neighborhood("ent_1", depth=3)
        with self.assertRaises(ValueError):
            repo.search_entities("   ")

        # Cypher injection payload must be passed strictly as a query parameter, never interpolated.
        injection = "Tata' OR 1=1 WITH * MATCH (n) DETACH DELETE n //"
        repo.search_entities(injection)
        query_arg = mock_session.run.call_args.args[0]
        cypher_executed = query_arg.text if isinstance(query_arg, Query) else str(query_arg)
        kwargs_executed = mock_session.run.call_args.kwargs
        self.assertNotIn("DETACH DELETE", cypher_executed)
        self.assertIn("$norm_q", cypher_executed)
        self.assertIn("detach delete", kwargs_executed["norm_q"])

    def test_pagination_independent_ambiguity_classification(self) -> None:
        mock_driver = MagicMock()
        mock_session = MagicMock()
        mock_driver.session.return_value.__enter__.return_value = mock_session
        repo = Neo4jGraphRepository(driver=mock_driver)

        # Broad partial search on page 1 -> NOT ambiguous conflict
        mock_session.run.return_value.single.return_value = {
            "total": 12,
            "exact_id_count": 0,
            "exact_name_or_alias_count": 0,
            "items": [{"entity_id": "e1", "canonical_name": "TATA A", "match_reason": "PARTIAL_NAME", "identifiers": []}],
        }
        res_broad = repo.search_entities("Tata", limit=1, offset=5)
        self.assertFalse(res_broad["ambiguous"])
        self.assertEqual(res_broad["ambiguity_reason"], "BROAD_PARTIAL_MATCHES")

        # Duplicate exact names remain ambiguous even when offset=1 returns only 1 item
        mock_session.run.return_value.single.return_value = {
            "total": 8,
            "exact_id_count": 0,
            "exact_name_or_alias_count": 2,
            "items": [{"entity_id": "e2", "canonical_name": "TATA CONSULTANCY SERVICES LIMITED", "match_reason": "EXACT_NORMALIZED_NAME", "identifiers": []}],
        }
        res_dup = repo.search_entities("Tata Consultancy Services Limited", limit=1, offset=1)
        self.assertTrue(res_dup["ambiguous"])
        self.assertEqual(res_dup["ambiguity_reason"], "MULTIPLE_EXACT_NAME_OR_ALIAS_MATCHES")

    def test_bounded_neighborhood_max_nodes_one_and_isolated_root(self) -> None:
        mock_driver = MagicMock()
        mock_session = MagicMock()
        mock_driver.session.return_value.__enter__.return_value = mock_session
        repo = Neo4jGraphRepository(driver=mock_driver)

        root_row = {
            "node": {
                "entity_id": "ent_root",
                "canonical_name": "Root Corp",
                "entity_type": "LEGAL_ENTITY",
                "jurisdiction": "IN",
                "country": "IN",
                "entity_status": "ACTIVE",
                "registration_status": "ISSUED",
            }
        }
        # 1) max_nodes=1 on entity that DOES have a corporate neighbor -> truncated=True, root kept
        mock_session.run.return_value.single.side_effect = [root_row, {"node": {"entity_id": "ent_nbr"}}]
        g_one = repo.get_corporate_neighborhood("ent_root", depth=1, max_nodes=1, max_edges=10)
        self.assertEqual(g_one["node_count"], 1)
        self.assertEqual(g_one["edge_count"], 0)
        self.assertTrue(g_one["truncated"])
        self.assertTrue(g_one["nodes_truncated"])

        # 2) Isolated entity -> truncated=False, node_count=1
        mock_session.run.return_value.single.side_effect = [root_row]
        mock_session.run.return_value.__iter__.return_value = iter([])
        g_iso = repo.get_corporate_neighborhood("ent_root", depth=2, max_nodes=10, max_edges=10)
        self.assertEqual(g_iso["node_count"], 1)
        self.assertEqual(g_iso["edge_count"], 0)
        self.assertFalse(g_iso["truncated"])

    def test_post_import_count_verification_catches_silent_drops(self) -> None:
        bundle = load_canonical_bundle(ROOT / "data" / "processed")
        mock_driver = MagicMock()
        importer = Neo4jDatasetImporter(driver=mock_driver)
        with self.assertRaises(ImportVerificationError):
            importer._verify_imported_counts(
                bundle,
                node_counts={"Entity": 252},
                corp_counts={},
                meta_counts={},
            )

    def test_isolated_test_settings_never_fall_back_to_dev_uri(self) -> None:
        import os
        from unittest.mock import patch

        with patch.dict(os.environ, {"NEO4J_URI": "bolt://127.0.0.1:7687", "NEO4J_PASSWORD": "pw"}, clear=True):
            self.assertIsNone(Neo4jSettings.for_isolated_test(dotenv_path=Path("nonexistent.env")))
        with patch.dict(
            os.environ,
            {"NEO4J_URI": "bolt://127.0.0.1:7687", "NEO4J_TEST_URI": "bolt://127.0.0.1:7687", "NEO4J_PASSWORD": "pw"},
            clear=True,
        ):
            self.assertIsNone(Neo4jSettings.for_isolated_test(dotenv_path=Path("nonexistent.env")))
        with patch.dict(
            os.environ,
            {
                "NEO4J_URI": "bolt://127.0.0.1:7687",
                "NEO4J_TEST_URI": "bolt://127.0.0.1:17687",
                "NEO4J_TEST_PASSWORD": "testpw",
            },
            clear=True,
        ):
            ts = Neo4jSettings.for_isolated_test(dotenv_path=Path("nonexistent.env"))
            self.assertIsNotNone(ts)
            self.assertEqual(ts.uri, "bolt://127.0.0.1:17687")


if __name__ == "__main__":
    unittest.main()
