"""Integration & unit tests for rate-limited HTTP client and GLEIF pipeline."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

import tests  # noqa: F401
from owngraph.ingestion import (
    GleifPipeline,
    RateLimitedHttpClient,
    SeedCompanyConfig,
    build_cache_from_task001_raw,
)
from owngraph.models import EntityType, RelationshipType
from owngraph.resolution import ResolutionStatus

ROOT = Path(__file__).resolve().parents[1]
SYNTHETIC = json.loads((ROOT / "tests" / "fixtures" / "synthetic_edge_cases.json").read_text(encoding="utf-8"))


class TestRateLimitedClientAndGleifPipeline(unittest.TestCase):
    def test_retries_count_toward_rolling_rate_limit_and_retry_after(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock_session = MagicMock()
            mock_session.headers = {}
            r429 = MagicMock(status_code=429, headers={"Retry-After": "1"}, url="https://api.gleif.org/test")
            r200 = MagicMock(
                status_code=200,
                headers={},
                url="https://api.gleif.org/test",
                json=lambda: {"data": []},
            )
            mock_session.get.side_effect = [r429, r429, r200]

            sleep_calls: list[float] = []
            clock = [100.0]

            def fake_monotonic() -> float:
                return clock[0]

            def fake_sleep(sec: float) -> None:
                sleep_calls.append(sec)
                clock[0] += sec

            with patch("time.monotonic", side_effect=fake_monotonic), patch("time.sleep", side_effect=fake_sleep):
                # Window max=2 so the 3rd attempt (2nd retry) triggers rolling-window throttling!
                client = RateLimitedHttpClient(
                    raw_dir=Path(tmp),
                    session=mock_session,
                    max_requests_per_window=2,
                    window_seconds=60.0,
                    min_interval_seconds=0.0,
                    use_cache=False,
                )
                payload, _, _, _ = client.get_json("https://api.gleif.org/test", context="rate_test")

            self.assertEqual(payload, {"data": []})
            self.assertEqual(client.requests_attempted, 3)
            # Attempt 1 (t=100) expired after 58.05s sleep; attempt 2 (t=101) + attempt 3 (t=160.05) remain.
            self.assertEqual(len(client._timestamps), 2)
            self.assertTrue(any(s >= 50.0 for s in sleep_calls))

    def test_timeout_and_pagination_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock_session = MagicMock()
            mock_session.headers = {}
            p1 = MagicMock(
                status_code=200,
                headers={},
                url="https://api.gleif.org/p1",
                json=lambda: {"links": {"next": "https://api.gleif.org/p2"}, "data": [{"id": "A"}]},
            )
            p2 = MagicMock(
                status_code=200,
                headers={},
                url="https://api.gleif.org/p2",
                json=lambda: {"links": {"next": None}, "data": [{"id": "B"}]},
            )
            mock_session.get.side_effect = [requests.Timeout("timed out"), p1, p2]

            with patch("time.sleep", return_value=None):
                client = RateLimitedHttpClient(
                    raw_dir=Path(tmp), session=mock_session, min_interval_seconds=0.0, use_cache=False
                )
                pipeline = GleifPipeline(client=client)
                items = pipeline.fetch_paginated("https://api.gleif.org/p1", context="page_test")

            self.assertEqual([x[0]["id"] for x in items], ["A", "B"])
            self.assertEqual(len(client.errors), 1)
            self.assertEqual(client.errors[0].error_type, "Timeout")

    def test_reproducible_cached_gleif_pipeline_is_idempotent_and_preserves_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "gleif_cache"
            imported = build_cache_from_task001_raw(ROOT / "research" / "samples" / "raw", cache_dir)
            self.assertEqual(imported, 85)

            client = RateLimitedHttpClient(
                raw_dir=cache_dir,
                min_interval_seconds=0.0,
                use_cache=True,
                offline_only=True,
            )
            pipeline = GleifPipeline(client=client, page_size=20)
            res1 = pipeline.run()
            res2 = pipeline.run()

            # Zero live network calls, 100% cache hit, identical entity/relationship counts across runs.
            self.assertEqual(res1.run.requests_attempted, 0)
            self.assertEqual(len(res1.entities), 253)
            self.assertEqual(len(res1.relationships), 246)
            self.assertEqual(len(res1.exceptions), 16)
            self.assertEqual(len(res1.entities), len(res2.entities))
            self.assertEqual(len(res1.relationships), len(res2.relationships))

            # Verify branch preservation & head-office direction.
            no_branch_id = res1.lei_to_entity_id["254900C9EP3HFDT6EN57"]
            in_hq_id = res1.lei_to_entity_id["335800ZJKU9GPQRE2U66"]
            tata_sons_id = res1.lei_to_entity_id["335800YLT7FVL71YN622"]
            self.assertEqual(res1.entities[no_branch_id].entity_type, EntityType.BRANCH)
            self.assertEqual(res1.entities[in_hq_id].entity_type, EntityType.LEGAL_ENTITY)

            # Verify TCS resolution with explicit IN + GENERAL filter.
            tcs_res = [r for r in res1.resolutions if r.query.legal_name == "Tata Consultancy Services Limited"][0]
            self.assertEqual(tcs_res.status, ResolutionStatus.MATCHED)
            self.assertEqual(tcs_res.selected.candidate.lei, "335800ZJKU9GPQRE2U66")

            # Verify multi-evidence deduplication on TCS -> Tata Sons DIRECT_ACCOUNTING_PARENT.
            tcs_direct = [
                r for r in res1.relationships.values()
                if r.source_entity_id == in_hq_id
                and r.target_entity_id == tata_sons_id
                and r.relationship_type == RelationshipType.DIRECT_ACCOUNTING_PARENT
            ]
            tcs_ult = [
                r for r in res1.relationships.values()
                if r.source_entity_id == in_hq_id
                and r.target_entity_id == tata_sons_id
                and r.relationship_type == RelationshipType.ULTIMATE_ACCOUNTING_PARENT
            ]
            self.assertEqual(len(tcs_direct), 1)
            self.assertEqual(len(tcs_ult), 1)
            self.assertEqual(len(tcs_direct[0].evidence_ids), 2)
            self.assertIsNone(tcs_direct[0].ownership_percentage)
            self.assertEqual(tcs_direct[0].validity_start, "2026-07-09T16:00:00Z")
            self.assertNotEqual(tcs_direct[0].validity_start, tcs_direct[0].accounting_period_start)
            self.assertIsNotNone(tcs_direct[0].accounting_period_start)

            # Verify LAPSED LEI does not imply INACTIVE entity_status.
            lapsed_entities = [e for e in res1.entities.values() if e.registration_status == "LAPSED"]
            self.assertEqual(len(lapsed_entities), 11)
            self.assertTrue(all(e.entity_status == "ACTIVE" for e in lapsed_entities))

    def test_synthetic_missing_endpoint_relationship_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = RateLimitedHttpClient(raw_dir=Path(tmp), offline_only=True)
            pipeline = GleifPipeline(client=client)
            from owngraph.ingestion.gleif import GleifIngestionResult
            from owngraph.models import IngestionRun

            res = GleifIngestionResult(run=IngestionRun("run_syn", "GLEIF"))
            pipeline._upsert_relationship(
                res,
                SYNTHETIC["missing_endpoint_relationship"],
                "direct-parent",
                "https://synthetic.local/rel",
                "2026-12-01T00:00:00Z",
                None,
                "run_syn",
            )
            self.assertEqual(len(res.relationships), 0)


if __name__ == "__main__":
    unittest.main()
