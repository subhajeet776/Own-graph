"""Part B hardening tests: ISO 17442 LEI checksum, stable IDs, observations, Wikidata isolation."""

import json
import unittest
from pathlib import Path

import tests  # noqa: F401
from owngraph.database.importer import load_canonical_bundle
from owngraph.ingestion import RateLimitedHttpClient, WikidataPipeline
from owngraph.models import (
    CandidateObservation,
    Entity,
    EntityIdentifier,
    EntityRedirect,
    EntityType,
    IdentifierScheme,
    LeiChecksumError,
    LeiFormatError,
    RelationshipObservation,
    compute_lei_check_digits,
    make_stable_id,
    validate_lei,
    validate_lei_detailed,
)

ROOT = Path(__file__).resolve().parents[1]


class TestPartBHardening(unittest.TestCase):
    def test_lei_format_vs_checksum_and_all_253_real_leis(self) -> None:
        # Format error vs checksum error are strictly distinguished.
        ok_fmt, code_fmt = validate_lei_detailed("SHORT_LEI")
        self.assertFalse(ok_fmt)
        self.assertEqual(code_fmt, "INVALID_LEI_FORMAT")
        with self.assertRaises(LeiFormatError):
            validate_lei("bad-lei-123")

        # Valid syntax, corrupted check digit -> LeiChecksumError
        real_lei = "335800YLT7FVL71YN622"
        bad_chk_lei = real_lei[:-2] + "99"
        ok_chk, code_chk = validate_lei_detailed(bad_chk_lei)
        self.assertFalse(ok_chk)
        self.assertEqual(code_chk, "INVALID_LEI_CHECKSUM")
        with self.assertRaises(LeiChecksumError):
            validate_lei(bad_chk_lei)

        # Synthetic helper generates valid MOD 97-10 LEIs.
        syn = "999900SYNTHETIC000" + compute_lei_check_digits("999900SYNTHETIC000")
        self.assertEqual(validate_lei_detailed(syn), (True, "OK"))

        # Every real LEI in data/processed/identifiers.json must pass ISO 17442 MOD 97-10.
        idents = json.loads((ROOT / "data" / "processed" / "identifiers.json").read_text(encoding="utf-8"))
        real_leis = [i["value"] for i in idents if i["scheme"] == "LEI"]
        self.assertEqual(len(real_leis), 253)
        for lei in real_leis:
            validate_lei(lei)

    def test_stable_entity_id_preserved_across_updates_and_redirects(self) -> None:
        base_id = make_stable_id("ent", "LEI", "335800ZJKU9GPQRE2U66")
        e1 = Entity(base_id, "TATA CONSULTANCY SERVICES LIMITED", EntityType.LEGAL_ENTITY)
        # Updating canonical display name or attaching secondary identifier preserves entity_id.
        e1.canonical_name = "Tata Consultancy Services Ltd."
        qid = EntityIdentifier("id_q", e1.entity_id, IdentifierScheme.WIKIDATA_QID, "Q13227919")
        self.assertEqual(e1.entity_id, base_id)
        self.assertEqual(qid.entity_id, base_id)

        redirect = EntityRedirect(
            redirect_id=make_stable_id("redir", "ent_old", base_id),
            from_entity_id="ent_old",
            to_entity_id=base_id,
            reason="Confirmed statutory merger",
            evidence_ids=("ev_1",),
        )
        self.assertEqual(redirect.to_entity_id, base_id)

    def test_immutable_historical_observations_dedup_and_append(self) -> None:
        obs_id_1 = RelationshipObservation.make_id(
            relationship_id="rel_1",
            source_record_id="REC_1",
            source_status="ACTIVE",
            retrieval_timestamp="2026-12-01T19:56:20Z",
            accounting_period_start="2024-04-01",
            accounting_period_end="2025-03-31",
        )
        obs_id_repeat = RelationshipObservation.make_id(
            relationship_id="rel_1",
            source_record_id="REC_1",
            source_status="ACTIVE",
            retrieval_timestamp="2026-12-01T19:56:20Z",
            accounting_period_start="2024-04-01",
            accounting_period_end="2025-03-31",
        )
        # New observation at later timestamp/status creates a distinct immutable observation ID.
        obs_id_new = RelationshipObservation.make_id(
            relationship_id="rel_1",
            source_record_id="REC_1",
            source_status="ACTIVE",
            retrieval_timestamp="2027-01-15T00:00:00Z",
            accounting_period_start="2025-04-01",
            accounting_period_end="2026-03-31",
        )
        self.assertEqual(obs_id_1, obs_id_repeat)
        self.assertNotEqual(obs_id_1, obs_id_new)

        o1 = RelationshipObservation(
            observation_id=obs_id_1,
            relationship_id="rel_1",
            source_record_id="REC_1",
            source_status="ACTIVE",
            retrieval_timestamp="2026-12-01T19:56:20Z",
            ingestion_run_id="run_1",
            evidence_ids=("ev_1",),
        )
        with self.assertRaises(Exception):
            setattr(o1, "source_status", "INACTIVE")

    def test_wikidata_candidates_remain_isolated_from_canonical_graph_bundle(self) -> None:
        client = RateLimitedHttpClient(
            raw_dir=ROOT / "data" / "raw" / "wikidata", use_cache=True, offline_only=True
        )
        wd_res = WikidataPipeline(client=client).run()
        cands = wd_res.to_candidate_observations()
        self.assertEqual(len(cands), 10)
        self.assertTrue(all(isinstance(c, CandidateObservation) for c in cands))

        # Canonical importer bundle loads ONLY approved corporate edges, zero Wikidata candidate edges.
        bundle = load_canonical_bundle(ROOT / "data" / "processed")
        self.assertEqual(len(bundle.entities), 253)
        self.assertEqual(len(bundle.relationships), 246)
        self.assertEqual(len(bundle.observations), 247)
        self.assertTrue(all("WIKIDATA" not in r.relationship_basis for r in bundle.relationships))


if __name__ == "__main__":
    unittest.main()
