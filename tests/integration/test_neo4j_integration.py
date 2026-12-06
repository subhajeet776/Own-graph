"""Live Neo4j integration and acceptance tests (Part H + Task 003B C1-C6).

- Read-only acceptance checks run against the controlled development database
  (NEO4J_URI) without mutating or deleting records.
- Mutating / synthetic-graph / historical-protection tests require an explicit
  isolated test Neo4j instance (NEO4J_TEST_URI != NEO4J_URI) and NEVER fall
  back to the development database.
"""

from __future__ import annotations

import copy
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

import tests  # noqa: F401
from owngraph.api import create_app
from owngraph.database import (
    Neo4jDatasetImporter,
    Neo4jSettings,
    check_connectivity,
    create_driver,
    load_canonical_bundle,
)
from owngraph.models import (
    Entity,
    EntityType,
    IngestionRun,
    Relationship,
    RelationshipObservation,
    RelationshipType,
    SourceEvidence,
    make_stable_id,
)
from owngraph.repositories import Neo4jGraphRepository

ROOT = Path(__file__).resolve().parents[2]


def _probe_live(settings: Neo4jSettings | None) -> Neo4jSettings | None:
    if settings is None or not settings.password:
        return None
    driver = create_driver(settings)
    try:
        ok, _ = check_connectivity(driver, settings.database)
        return settings if ok else None
    finally:
        driver.close()


DEV_SETTINGS = _probe_live(Neo4jSettings.from_env())
TEST_SETTINGS = _probe_live(Neo4jSettings.for_isolated_test())

DEV_SKIP_REASON = "Development Neo4j database is unavailable (check Neo4j service and .env)."
TEST_SKIP_REASON = "Isolated test Neo4j instance is unavailable (set NEO4J_TEST_URI != NEO4J_URI and NEO4J_TEST_PASSWORD)."


@unittest.skipUnless(DEV_SETTINGS is not None, DEV_SKIP_REASON)
class TestDevReadOnlyAcceptance(unittest.TestCase):
    """Read-only verification against the imported development Neo4j database."""

    @classmethod
    def setUpClass(cls) -> None:
        assert DEV_SETTINGS is not None
        cls.settings = DEV_SETTINGS
        cls.driver = create_driver(cls.settings)
        cls.repo = Neo4jGraphRepository(cls.driver, database=cls.settings.database)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.driver.close()

    def test_expected_canonical_counts_in_dev_database(self) -> None:
        stats = self.repo.get_database_stats()
        self.assertEqual(stats["node_counts_by_label"]["Entity"], 253)
        self.assertEqual(stats["node_counts_by_label"]["EntityIdentifier"], 507)
        self.assertEqual(stats["node_counts_by_label"]["EntityAlias"], 299)
        self.assertEqual(stats["node_counts_by_label"]["RelationshipObservation"], 247)
        self.assertEqual(stats["node_counts_by_label"]["SourceEvidence"], 508)
        self.assertEqual(stats["node_counts_by_label"]["ReportingException"], 16)
        self.assertEqual(stats["node_counts_by_label"]["IngestionRun"], 2)
        self.assertEqual(stats["total_corporate_relationships"], 246)

    def test_mandatory_read_only_repository_and_api_checks(self) -> None:
        tata_sons_id = make_stable_id("ent", "LEI", "335800YLT7FVL71YN622")
        tcs_in_id = make_stable_id("ent", "LEI", "335800ZJKU9GPQRE2U66")
        tcs_no_id = make_stable_id("ent", "LEI", "254900C9EP3HFDT6EN57")
        bajaj_fin_id = make_stable_id("ent", "LEI", "335800YTEXC3DO4Z6F68")
        reliance_id = make_stable_id("ent", "LEI", "5493003UOETFYRONLG31")

        # 1. Tata Sons direct accounting children
        children = self.repo.get_direct_children(tata_sons_id)
        self.assertIsNotNone(children)
        self.assertEqual(children["total"], 22)

        # 2. Pagination-independent ambiguity on TCS vs broad partial search "Tata"
        tcs_p1 = self.repo.search_entities("Tata Consultancy Services Limited", limit=1, offset=0)
        tcs_p2 = self.repo.search_entities("Tata Consultancy Services Limited", limit=1, offset=1)
        self.assertTrue(tcs_p1["ambiguous"])
        self.assertTrue(tcs_p2["ambiguous"])
        self.assertEqual(tcs_p1["ambiguity_reason"], "MULTIPLE_EXACT_NAME_OR_ALIAS_MATCHES")
        self.assertEqual(tcs_p2["ambiguity_reason"], "MULTIPLE_EXACT_NAME_OR_ALIAS_MATCHES")

        # Norway branch shares legal jurisdiction='IN' (with country='NO', entity_type='BRANCH'),
        # so jurisdiction='IN' alone stays ambiguous until entity_type='LEGAL_ENTITY' is supplied.
        tcs_jur_only = self.repo.search_entities("Tata Consultancy Services Limited", jurisdiction="IN")
        self.assertTrue(tcs_jur_only["ambiguous"])
        tcs_in_filtered = self.repo.search_entities(
            "Tata Consultancy Services Limited", jurisdiction="IN", entity_type="LEGAL_ENTITY"
        )
        self.assertFalse(tcs_in_filtered["ambiguous"])
        self.assertEqual(tcs_in_filtered["ambiguity_reason"], "UNIQUE_EXACT_NAME_OR_ALIAS")
        self.assertEqual(tcs_in_filtered["items"][0]["entity_id"], tcs_in_id)

        broad_tata = self.repo.search_entities("Tata", limit=5, offset=0)
        self.assertGreater(broad_tata["total"], 1)
        self.assertFalse(broad_tata["ambiguous"])
        self.assertEqual(broad_tata["ambiguity_reason"], "BROAD_PARTIAL_MATCHES")

        lei_p2 = self.repo.search_entities("335800ZJKU9GPQRE2U66", limit=1, offset=0)
        self.assertFalse(lei_p2["ambiguous"])
        self.assertEqual(lei_p2["ambiguity_reason"], "UNIQUE_EXACT_IDENTIFIER")

        # 3. TCS Norway branch -> Indian head office
        branch_rels = self.repo.get_branch_relationships(tcs_no_id)
        self.assertEqual(branch_rels["total"], 1)
        self.assertEqual(branch_rels["items"][0]["target_entity_id"], tcs_in_id)

        # 4. Bajaj Finance separate direct & ultimate parents
        dp = self.repo.get_direct_parents(bajaj_fin_id)
        up = self.repo.get_ultimate_parents(bajaj_fin_id)
        self.assertEqual(dp["total"], 1)
        self.assertEqual(up["total"], 1)
        self.assertNotEqual(dp["items"][0]["relationship_id"], up["items"][0]["relationship_id"])

        # 5 & 6. TCS -> Tata Sons direct parent retains 2 evidence & 2 observations
        tcs_dp = self.repo.get_direct_parents(tcs_in_id)
        rel_id = tcs_dp["items"][0]["relationship_id"]
        ev_bundle = self.repo.get_relationship_evidence(rel_id)
        self.assertEqual(len(ev_bundle["evidence"]), 2)
        self.assertEqual(len(ev_bundle["observations"]), 2)

        # 7. Bounded graph checks (max_nodes=1, truncation on high-degree Reliance hub, depth=2)
        g_one = self.repo.get_corporate_neighborhood(tata_sons_id, depth=1, max_nodes=1, max_edges=10)
        self.assertEqual(g_one["node_count"], 1)
        self.assertEqual(g_one["edge_count"], 0)
        self.assertTrue(g_one["truncated"])
        self.assertTrue(g_one["nodes_truncated"])

        g_rel = self.repo.get_corporate_neighborhood(reliance_id, depth=1, max_nodes=10, max_edges=5)
        self.assertTrue(g_rel["truncated"])
        self.assertTrue(g_rel["nodes_truncated"])
        self.assertTrue(g_rel["edges_truncated"])
        node_ids = {n["entity_id"] for n in g_rel["nodes"]}
        self.assertIn(reliance_id, node_ids)
        for edge in g_rel["edges"]:
            self.assertIn(edge["source_entity_id"], node_ids)
            self.assertIn(edge["target_entity_id"], node_ids)

        # 8. FastAPI HTTP verification across all required endpoints
        with TestClient(create_app(self.settings)) as client:
            self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(client.get("/api/v1/stats").status_code, 200)
            self.assertEqual(client.get("/api/v1/entities/search?q=Tata").status_code, 200)
            self.assertEqual(client.get("/api/v1/entities/search?q=%20%20%20").status_code, 422)
            self.assertEqual(client.get(f"/api/v1/entities/{tata_sons_id}").status_code, 200)
            self.assertEqual(client.get("/api/v1/entities/ent_does_not_exist").status_code, 404)
            self.assertEqual(client.get(f"/api/v1/entities/{tata_sons_id}/relationships").status_code, 200)
            self.assertEqual(client.get(f"/api/v1/entities/{tcs_in_id}/graph?depth=1").status_code, 200)
            self.assertEqual(client.get(f"/api/v1/entities/{tcs_in_id}/graph?depth=2").status_code, 200)
            self.assertEqual(client.get(f"/api/v1/entities/{tcs_in_id}/graph?depth=3").status_code, 422)
            self.assertEqual(client.get(f"/api/v1/relationships/{rel_id}/evidence").status_code, 200)
            self.assertEqual(client.post("/api/v1/entities/search?q=Tata").status_code, 405)


@unittest.skipUnless(TEST_SETTINGS is not None, TEST_SKIP_REASON)
class TestIsolatedNeo4jMutations(unittest.TestCase):
    """Mutating, idempotency, historical protection, and synthetic graph tests in isolated test DB."""

    @classmethod
    def setUpClass(cls) -> None:
        assert TEST_SETTINGS is not None
        cls.settings = TEST_SETTINGS
        cls.driver = create_driver(cls.settings)
        cls.importer = Neo4jDatasetImporter(cls.driver, database=cls.settings.database)
        cls.repo = Neo4jGraphRepository(cls.driver, database=cls.settings.database)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.driver.close()

    def _reset_test_db(self) -> None:
        with self.driver.session(database=self.settings.database) as session:
            session.run("MATCH (n) DETACH DELETE n").consume()

    def test_import_idempotency_and_historical_relationship_protection(self) -> None:
        self._reset_test_db()
        bundle = load_canonical_bundle(ROOT / "data" / "processed")
        s1 = self.importer.import_bundle(bundle)
        s2 = self.importer.import_bundle(bundle)
        self.assertTrue(s1.verification_passed)
        self.assertTrue(s2.verification_passed)
        self.assertEqual(s1.db_node_counts, s2.db_node_counts)
        self.assertEqual(s1.db_relationship_counts, s2.db_relationship_counts)
        self.assertEqual(s1.db_metadata_link_counts, s2.db_metadata_link_counts)
        self.assertEqual(s2.conflicts, [])

        # C5: Import a newer observation (2027) then an older observation (2024) on a synthetic isolated pair.
        e_c = Entity(make_stable_id("ent", "SYN_C5_C"), "Synthetic Child C5", EntityType.LEGAL_ENTITY)
        e_p = Entity(make_stable_id("ent", "SYN_C5_P"), "Synthetic Parent C5", EntityType.LEGAL_ENTITY)
        run_new = IngestionRun("run_c5_new", "GLEIF")
        ev_new = SourceEvidence("ev_c5_new", "GLEIF", "REC_C5", "https://example.org/new", "run_c5_new", "2027-02-01T00:00:00Z")
        rel_id = make_stable_id("rel", e_c.entity_id, e_p.entity_id, RelationshipType.DIRECT_ACCOUNTING_PARENT.value)
        rel_new = Relationship(
            relationship_id=rel_id,
            source_entity_id=e_c.entity_id,
            target_entity_id=e_p.entity_id,
            relationship_type=RelationshipType.DIRECT_ACCOUNTING_PARENT,
            relationship_basis="ACCOUNTING_CONSOLIDATION",
            relationship_status="INACTIVE",
            retrieval_timestamp="2027-02-01T00:00:00Z",
            evidence_ids=[ev_new.evidence_id],
        )
        obs_new = RelationshipObservation(
            observation_id=RelationshipObservation.make_id(rel_id, "REC_C5", "INACTIVE", "2027-02-01T00:00:00Z"),
            relationship_id=rel_id,
            source_record_id="REC_C5",
            source_status="INACTIVE",
            retrieval_timestamp="2027-02-01T00:00:00Z",
            ingestion_run_id="run_c5_new",
            evidence_ids=(ev_new.evidence_id,),
        )

        from owngraph.database.importer import CanonicalDatasetBundle
        newer_bundle = CanonicalDatasetBundle([e_c, e_p], [], [], [rel_new], [obs_new], [ev_new], [], [run_new])
        self.importer.import_bundle(newer_bundle)

        run_old = IngestionRun("run_c5_old", "GLEIF")
        ev_old = SourceEvidence("ev_c5_old", "GLEIF", "REC_C5", "https://example.org/old", "run_c5_old", "2025-01-01T00:00:00Z")
        rel_old = copy.deepcopy(rel_new)
        rel_old.relationship_status = "ACTIVE"
        rel_old.retrieval_timestamp = "2025-01-01T00:00:00Z"
        rel_old.evidence_ids = [ev_old.evidence_id]
        obs_old = RelationshipObservation(
            observation_id=RelationshipObservation.make_id(rel_id, "REC_C5", "ACTIVE", "2025-01-01T00:00:00Z"),
            relationship_id=rel_id,
            source_record_id="REC_C5",
            source_status="ACTIVE",
            retrieval_timestamp="2025-01-01T00:00:00Z",
            ingestion_run_id="run_c5_old",
            evidence_ids=(ev_old.evidence_id,),
        )
        older_bundle = CanonicalDatasetBundle([e_c, e_p], [], [], [rel_old], [obs_old], [ev_old], [], [run_old])
        self.importer.import_bundle(older_bundle)

        # Current edge must keep newer state (INACTIVE, 2027-02-01) while retaining both historical observations!
        ev_info = self.repo.get_relationship_evidence(rel_id)
        self.assertEqual(ev_info["relationship"]["relationship_status"], "INACTIVE")
        self.assertEqual(ev_info["relationship"]["retrieval_timestamp"], "2027-02-01T00:00:00Z")
        self.assertEqual(len(ev_info["observations"]), 2)

        # Equal-timestamp conflicting status must emit explicit conflict without overwriting!
        ev_conflict = SourceEvidence("ev_c5_conf", "GLEIF", "REC_C5", "https://example.org/conf", "run_c5_new", "2027-02-01T00:00:00Z")
        rel_conflict = copy.deepcopy(rel_new)
        rel_conflict.relationship_status = "ACTIVE"
        rel_conflict.evidence_ids = [ev_conflict.evidence_id]
        obs_conflict = RelationshipObservation(
            observation_id=RelationshipObservation.make_id(rel_id, "REC_C5", "ACTIVE", "2027-02-01T00:00:00Z"),
            relationship_id=rel_id,
            source_record_id="REC_C5",
            source_status="ACTIVE",
            retrieval_timestamp="2027-02-01T00:00:00Z",
            ingestion_run_id="run_c5_new",
            evidence_ids=(ev_conflict.evidence_id,),
        )
        conf_summary = self.importer.import_bundle(
            CanonicalDatasetBundle([e_c, e_p], [], [], [rel_conflict], [obs_conflict], [ev_conflict], [], [run_new])
        )
        self.assertEqual(len(conf_summary.conflicts), 1)
        self.assertEqual(self.repo.get_relationship_evidence(rel_id)["relationship"]["relationship_status"], "INACTIVE")

    def test_isolated_entity_and_deterministic_graph_traversal(self) -> None:
        self._reset_test_db()
        iso = Entity(make_stable_id("ent", "SYN_ISO"), "Synthetic Isolated Corp", EntityType.LEGAL_ENTITY)
        from owngraph.database.importer import CanonicalDatasetBundle
        self.importer.import_bundle(CanonicalDatasetBundle([iso], [], [], [], [], [], [], []))
        g = self.repo.get_corporate_neighborhood(iso.entity_id, depth=2, max_nodes=10, max_edges=10)
        self.assertEqual(g["node_count"], 1)
        self.assertEqual(g["edge_count"], 0)
        self.assertFalse(g["truncated"])
        self.assertEqual(g["nodes"][0]["entity_id"], iso.entity_id)


if __name__ == "__main__":
    unittest.main()
