# OwnGraph — Task 003: Knowledge Graph Database and Read-Only API Report

## 1. Environment & Prerequisite Audit (Part A)

- **Workspace:** `d:\OwnGraphs` (not a Git repository: `fatal: not a git repository`)
- **Python:** `Python 3.12.10` in `.venv\`
- **Available Disk Space:** `D:\` ~`70.1 GB` free; `C:\` ~`19.3 GB` free
- **Pre-Task Baseline Verification:**
  - Canonical dataset verified: `253` entities, `507` identifiers, `299` aliases, `246` relationships, `508` source evidence records, `16` reporting exceptions (`0` pre-existing failures).
  - Tests verified before changes: `19/19` Task 002 tests + `4/4` Task 001 self-tests passed.
- **Database Runtime Prerequisite Blocker:**
  - **Docker:** Not installed (`docker` missing from PATH and `C:\Program Files\Docker\...` absent).
  - **WSL2:** Not registered (`Wsl/CallMsi/Install/REGDB_E_CLASSNOTREG`).
  - **Local Neo4j:** Not installed (`where.exe neo4j` returned nothing; no Neo4j service).
  - **Java:** Only `Java 1.8.0_501` installed (incompatible with Neo4j 5.x, which requires Java 17 or 21).

Because no Docker engine or local Neo4j server exists on this host, live Neo4j database import, repeated-import DB count verification, restart persistence checks, and Neo4j Browser screenshots are **blocked on prerequisite installation** and were **not fabricated or mocked as passing**.

## 2. Implemented Deliverables

- **Part B Data Model Hardening (`src/owngraph/models/canonical.py`, `src/owngraph/validation/audit.py`):**
  - Added ISO 17442 MOD 97-10 LEI validation (`validate_lei_detailed`, `validate_lei`, `LeiFormatError`, `LeiChecksumError`, `compute_lei_check_digits`). Verified all `253/253` real LEIs pass MOD 97-10 (`0` format errors, `0` checksum errors).
  - Preserved stable UUIDv5 `entity_id`s and added immutable `EntityRedirect` for future merge redirects without mutating IDs.
  - Added immutable `RelationshipObservation` (`247` initial records generated from existing retrieved GLEIF data in `data/processed/relationship_observations.json`) and `CandidateObservation` (`10` typed Wikidata candidate claims quarantined in `data/processed/candidate_observations.json`).
  - Documented deterministic matching score semantics as heuristic scores (`CandidateMatch.score`), not calibrated probabilities or ML outputs.
- **Part C Neo4j Environment (`docker-compose.yml`, `.env.example`, `.gitignore`):**
  - Pinned `neo4j:5.26.2-community`, localhost port bindings (`127.0.0.1:7474`, `127.0.0.1:7687`), persistent named volumes, env-based auth, 16 GB Windows memory settings (`512m`–`1G` heap, `512m` pagecache), and `cypher-shell` health check.
- **Part D & E Graph Schema & Importer (`src/owngraph/database/`):**
  - Implemented `Neo4jSettings`, `create_driver`, `check_connectivity`, Community-compatible `apply_schema` (7 uniqueness constraints + 15 indexes), and transactional batch `Neo4jDatasetImporter` with pre-import validation and explicit `BatchImportError` diagnostics.
- **Part F & G Repository & FastAPI Service (`src/owngraph/repositories/`, `src/owngraph/api/`):**
  - Implemented `Neo4jGraphRepository` with parameterized Cypher covering all 10 required read capabilities.
  - Implemented read-only FastAPI app (`GET /health`, `GET /api/v1/stats`, `GET /api/v1/entities/search`, `GET /api/v1/entities/{entity_id}`, `GET /api/v1/entities/{entity_id}/relationships`, `GET /api/v1/entities/{entity_id}/graph`, `GET /api/v1/relationships/{relationship_id}/evidence`) with typed Pydantic schemas, input validation, restricted CORS, and safe error handling.

## 3. Verification Executed

- **Pipeline Re-run (`python -m owngraph.pipeline`):** `0` validation issues across `253` entities, `507` identifiers, `299` aliases, `246` relationships, `247` `RelationshipObservation`s, `10` quarantined `CandidateObservation`s, `508` `SourceEvidence`s, and `16` `ReportingException`s.
- **Automated Test Suite (`python -m unittest discover -s tests -v`):**
  - `32` total tests discovered: **`30` passed**, **`0` failed**, **`2` skipped** (`tests/integration/test_neo4j_integration.py` skipped explicitly due to missing live Neo4j database).
- **Task 001 Self-Tests (`python research/gleif_probe.py --self-test`):** **`4/4` passed**.
- **Live `uvicorn` HTTP Probe (with Neo4j unavailable):**
  - `GET /health` → `503` `{"status": "degraded", "database": "unavailable", "detail": "Neo4j database service is unavailable."}`
  - `GET /api/v1/entities/search?q=` → `422` `{"error": {"code": "VALIDATION_ERROR", "message": "query.q: String should have at least 1 character"}}`
  - `GET /api/v1/stats` → `503` `{"error": {"code": "DATABASE_UNAVAILABLE", "message": "Database connection failed."}}`
