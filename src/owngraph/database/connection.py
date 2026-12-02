"""Environment-driven Neo4j driver configuration and health check helpers."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from neo4j import Driver, GraphDatabase
from neo4j.exceptions import Neo4jError, ServiceUnavailable


def load_dotenv_if_present(dotenv_path: Path | None = None) -> None:
    """Load simple KEY=VALUE pairs from a local .env file without overriding os.environ."""
    target = dotenv_path or (Path(__file__).resolve().parents[3] / ".env")
    if not target.exists():
        return
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


@dataclass(frozen=True)
class Neo4jSettings:
    """Connection settings read from environment variables."""

    uri: str
    user: str
    password: str
    database: str = "neo4j"
    connection_timeout: float = 5.0

    @classmethod
    def from_env(cls, dotenv_path: Path | None = None) -> "Neo4jSettings":
        load_dotenv_if_present(dotenv_path)
        uri = os.environ.get("NEO4J_URI", "bolt://127.0.0.1:7687").strip()
        user = os.environ.get("NEO4J_USER", "neo4j").strip()
        password = os.environ.get("NEO4J_PASSWORD", "").strip()
        database = os.environ.get("NEO4J_DATABASE", "neo4j").strip() or "neo4j"
        return cls(uri=uri, user=user, password=password, database=database)

    @classmethod
    def for_isolated_test(cls, dotenv_path: Path | None = None) -> "Neo4jSettings | None":
        """Load explicit isolated test database settings without falling back to dev DB.

        Returns ``None`` if ``NEO4J_TEST_URI`` is unset or points to the same URI
        as the development database (protecting dev data from mutating tests).
        """
        load_dotenv_if_present(dotenv_path)
        dev_uri = os.environ.get("NEO4J_URI", "bolt://127.0.0.1:7687").strip()
        test_uri = os.environ.get("NEO4J_TEST_URI", "").strip()
        if not test_uri or test_uri == dev_uri:
            return None
        user = os.environ.get("NEO4J_TEST_USER", os.environ.get("NEO4J_USER", "neo4j")).strip()
        password = os.environ.get("NEO4J_TEST_PASSWORD", os.environ.get("NEO4J_PASSWORD", "")).strip()
        database = os.environ.get("NEO4J_TEST_DATABASE", "neo4j").strip() or "neo4j"
        if not password:
            return None
        return cls(uri=test_uri, user=user, password=password, database=database)


def create_driver(settings: Neo4jSettings) -> Driver:
    """Construct an official Neo4j Python driver instance."""
    return GraphDatabase.driver(
        settings.uri,
        auth=(settings.user, settings.password),
        connection_timeout=settings.connection_timeout,
    )


def check_connectivity(driver: Driver, database: str = "neo4j") -> tuple[bool, str | None]:
    """Verify real Neo4j connectivity without leaking credentials or stack traces."""
    try:
        driver.verify_connectivity()
        with driver.session(database=database) as session:
            record = session.run("RETURN 1 AS ok").single()
            if record and record["ok"] == 1:
                return True, None
        return False, "Neo4j connectivity check returned unexpected result."
    except ServiceUnavailable:
        return False, "Neo4j database service is unavailable."
    except Neo4jError as exc:
        return False, f"Neo4j error ({exc.code or 'UNKNOWN'})."
    except OSError:
        return False, "Network or socket connection to Neo4j failed."
