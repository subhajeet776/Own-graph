"""FastAPI service validation, health-check failure, and read-only endpoint tests."""

import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from neo4j.exceptions import ServiceUnavailable

import tests  # noqa: F401
from owngraph.api import create_app
from owngraph.database import Neo4jSettings


class TestFastApiService(unittest.TestCase):
    def _settings(self) -> Neo4jSettings:
        return Neo4jSettings(uri="bolt://127.0.0.1:17687", user="neo4j", password="test_only_password")

    def test_health_returns_503_without_leaking_credentials_when_db_unavailable(self) -> None:
        mock_driver = MagicMock()
        mock_driver.verify_connectivity.side_effect = ServiceUnavailable("connection refused to bolt://127.0.0.1:17687")
        with patch("owngraph.api.app.create_driver", return_value=mock_driver):
            with TestClient(create_app(settings=self._settings())) as client:
                resp = client.get("/health")
        self.assertEqual(resp.status_code, 503)
        body = resp.json()
        self.assertEqual(body["status"], "degraded")
        self.assertEqual(body["database"], "unavailable")
        self.assertNotIn("test_only_password", resp.text)
        self.assertNotIn("Traceback", resp.text)

    def test_health_returns_200_when_connected(self) -> None:
        mock_driver = MagicMock()
        mock_session = MagicMock()
        mock_driver.session.return_value.__enter__.return_value = mock_session
        mock_session.run.return_value.single.return_value = {"ok": 1}
        with patch("owngraph.api.app.create_driver", return_value=mock_driver):
            with TestClient(create_app(settings=self._settings())) as client:
                resp = client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok", "database": "connected", "detail": None})

    def test_input_validation_and_read_only_enforcement(self) -> None:
        mock_driver = MagicMock()
        with patch("owngraph.api.app.create_driver", return_value=mock_driver):
            with TestClient(create_app(settings=self._settings())) as client:
                # Invalid depth (>2) -> 422
                r_depth = client.get("/api/v1/entities/ent_1/graph?depth=5")
                self.assertEqual(r_depth.status_code, 422)
                self.assertEqual(r_depth.json()["error"]["code"], "VALIDATION_ERROR")

                # Empty & whitespace-only (ASCII + Unicode) search queries -> 422 (never HTTP 500)
                for bad_q in ("", "   ", "\t\n ", "\u00a0\u2003\u3000"):
                    r_empty = client.get("/api/v1/entities/search", params={"q": bad_q})
                    self.assertEqual(r_empty.status_code, 422, f"Expected 422 for {bad_q!r}")
                    self.assertEqual(r_empty.json()["error"]["code"], "VALIDATION_ERROR")

                # Valid padded query trims cleanly and executes repository search -> 200
                mock_session = MagicMock()
                mock_driver.session.return_value.__enter__.return_value = mock_session
                mock_session.run.return_value.single.return_value = {
                    "total": 1,
                    "exact_id_count": 0,
                    "exact_name_or_alias_count": 1,
                    "items": [
                        {
                            "entity_id": "ent_tata",
                            "canonical_name": "TATA SONS PRIVATE LIMITED",
                            "entity_type": "LEGAL_ENTITY",
                            "jurisdiction": "IN",
                            "country": "IN",
                            "entity_status": "ACTIVE",
                            "registration_status": "ISSUED",
                            "match_reason": "EXACT_NORMALIZED_NAME",
                            "identifiers": [],
                        }
                    ],
                }
                r_padded = client.get("/api/v1/entities/search", params={"q": "  Tata\u00a0Sons   Private Limited  "})
                self.assertEqual(r_padded.status_code, 200)
                self.assertEqual(r_padded.json()["query"], "Tata Sons Private Limited")
                self.assertFalse(r_padded.json()["ambiguous"])
                self.assertEqual(r_padded.json()["ambiguity_reason"], "UNIQUE_EXACT_NAME_OR_ALIAS")

                # Over-limit pagination -> 422
                r_lim = client.get("/api/v1/entities/search?q=Tata&limit=500")
                self.assertEqual(r_lim.status_code, 422)

                # Invalid relationship_type -> 422
                r_rel = client.get("/api/v1/entities/ent_1/relationships?relationship_type=DROP_TABLE")
                self.assertEqual(r_rel.status_code, 422)

                # Mutation HTTP methods forbidden / not defined -> 405
                r_post = client.post("/api/v1/entities/search?q=Tata")
                self.assertEqual(r_post.status_code, 405)

    def test_unexpected_internal_value_error_returns_500_not_422(self) -> None:
        mock_driver = MagicMock()
        mock_session = MagicMock()
        mock_driver.session.return_value.__enter__.return_value = mock_session
        mock_session.run.side_effect = ValueError("unexpected internal programming bug with secret_detail")
        with patch("owngraph.api.app.create_driver", return_value=mock_driver):
            with TestClient(create_app(settings=self._settings()), raise_server_exceptions=False) as client:
                resp = client.get("/api/v1/stats")
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.json(), {"error": {"code": "INTERNAL_SERVER_ERROR", "message": "Internal server error."}})
        self.assertNotIn("secret_detail", resp.text)


if __name__ == "__main__":
    unittest.main()
