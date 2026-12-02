"""Integration & unit tests for Wikidata POC ingestion (Part E)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import tests  # noqa: F401
from owngraph.ingestion import RateLimitedHttpClient, WikidataPipeline
from owngraph.ingestion.wikidata import WikidataTargetSpec

ROOT = Path(__file__).resolve().parents[1]
SYNTHETIC = json.loads((ROOT / "tests" / "fixtures" / "synthetic_edge_cases.json").read_text(encoding="utf-8"))


class TestWikidataPipeline(unittest.TestCase):
    def test_real_saved_wikidata_responses_offline_integration(self) -> None:
        wd_dir = ROOT / "data" / "raw" / "wikidata"
        if not (wd_dir / "wikidata_linked_b1_f6466c6a99f5.json").exists():
            wd_dir = ROOT / "tests" / "fixtures" / "wikidata_real_subset"
        client = RateLimitedHttpClient(
            raw_dir=wd_dir,
            use_cache=True,
            offline_only=True,
        )
        pipeline = WikidataPipeline(client=client)
        res = pipeline.run()

        self.assertEqual(res.run.requests_attempted, 0)
        self.assertEqual(res.run.cache_hits, 5)
        self.assertEqual(len(res.matches), 5)

        by_name = {m.target_name: m for m in res.matches}
        # Exact P1278 matches
        self.assertEqual(by_name["Reliance Industries"].matched_qid, "Q908931")
        self.assertTrue(by_name["Reliance Industries"].auto_merged_with_gleif)
        self.assertEqual(by_name["Infosys"].matched_qid, "Q26989")
        self.assertEqual(by_name["ITC"].matched_qid, "Q1655008")

        # Non-P1278 candidates must NOT auto-merge
        self.assertFalse(by_name["Tata Sons"].auto_merged_with_gleif)
        self.assertEqual(by_name["Tata Sons"].match_method, "NAME_SEARCH_UNCONFIRMED")
        self.assertFalse(by_name["Tata Consultancy Services"].auto_merged_with_gleif)
        self.assertEqual(by_name["Tata Consultancy Services"].match_method, "AMBIGUOUS_NAME_CANDIDATES")

        # Individual-person owner (Mukesh Ambani Q298547) excluded; unreferenced claims quarantined
        self.assertEqual(len(res.excluded_person_records), 1)
        self.assertEqual(res.excluded_person_records[0].target_qid, "Q298547")
        self.assertEqual(len(res.quarantined_unreferenced), 7)

        # TCS P749/P127 target Q331715 resolves 'mul' label -> 'Tata Group'
        tcs_stmts = by_name["Tata Consultancy Services"].statements
        self.assertEqual(len(tcs_stmts), 2)
        self.assertTrue(all(s.target_label == "Tata Group" for s in tcs_stmts))

    def test_synthetic_qualifiers_rank_human_exclusion_and_unreferenced_quarantine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock_session = MagicMock()
            mock_session.headers = {}

            sparql_resp = MagicMock(
                status_code=200,
                headers={},
                url="https://query.wikidata.org/sparql",
                json=lambda: {
                    "results": {
                        "bindings": [
                            {
                                "lei": {"value": "999900SYNTHETIC00025"},
                                "item": {"value": "http://www.wikidata.org/entity/Q999999001"},
                            }
                        ]
                    }
                },
            )
            primary_resp = MagicMock(
                status_code=200,
                headers={},
                url="https://www.wikidata.org/w/api.php",
                json=lambda: {"entities": {"Q999999001": SYNTHETIC["wikidata_entity_with_qualifiers_and_person"]["entities"]["Q999999001"]}},
            )
            linked_resp = MagicMock(
                status_code=200,
                headers={},
                url="https://www.wikidata.org/w/api.php",
                json=lambda: {
                    "entities": {
                        k: v
                        for k, v in SYNTHETIC["wikidata_entity_with_qualifiers_and_person"]["entities"].items()
                        if k != "Q999999001"
                    }
                },
            )
            mock_session.get.side_effect = [sparql_resp, primary_resp, linked_resp]

            client = RateLimitedHttpClient(
                raw_dir=Path(tmp), session=mock_session, min_interval_seconds=0.0, use_cache=False
            )
            pipeline = WikidataPipeline(client=client)
            res = pipeline.run(
                targets=[WikidataTargetSpec("Synthetic Corp", "999900SYNTHETIC00025", "ent_syn_1")]
            )

            self.assertEqual(len(res.excluded_person_records), 1)
            self.assertEqual(len(res.quarantined_unreferenced), 1)
            self.assertEqual(len(res.secondary_relationships), 1)
            rel = res.secondary_relationships[0]
            self.assertEqual(rel.validity_start, "+2022-04-01T00:00:00Z")
            ev = res.evidence[rel.evidence_ids[0]]
            self.assertEqual(ev.statement_rank, "preferred")
            self.assertEqual(ev.qualifiers["P1107"], ["+0.51"])


if __name__ == "__main__":
    unittest.main()
