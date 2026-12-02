# OwnGraph — Corporate Intelligence Knowledge Graph & Data Foundation

Corporate entity resolution, provenance-backed graph modeling, native Windows Neo4j Community Edition persistence, and a minimal read-only FastAPI query service.

## Repository Layout

- `scripts/` — Windows PowerShell helpers (`start-neo4j.ps1`, `stop-neo4j.ps1`, `start-neo4j-test.ps1`, `stop-neo4j-test.ps1`, `start-api.ps1`) using process-scoped Java 21 without modifying global `JAVA_HOME`.
- `docker-compose.yml` & `.env.example` — Container deployment config (preserved) and environment template.
- `src/owngraph/models/` — Validated canonical models with ISO 17442 MOD 97-10 LEI validation, immutable `RelationshipObservation`, `CandidateObservation`, and `EntityRedirect`.
- `src/owngraph/resolution/` — Deterministic heuristic identity-resolution baseline.
- `src/owngraph/validation/` — Task 001 audit and complete pre-import dataset validator.
- `src/owngraph/ingestion/` — Rate-limited (`<=45 req/60s`) GLEIF and Wikidata ingestion pipelines.
- `src/owngraph/database/` — Neo4j driver configuration, Community Edition schema constraints/indexes, and transactional idempotent importer with historical protection.
- `src/owngraph/repositories/` — Parameterized read-only Neo4j Cypher repository (`Neo4jGraphRepository`).
- `src/owngraph/api/` — Read-only FastAPI service (`/health`, `/api/v1/*`).
- `tests/` & `tests/integration/` — Unit, API validation, and isolated/read-only Neo4j integration suites.
- `data/raw/{gleif,wikidata}/` & `data/processed/` — Cached raw payloads and canonical JSON datasets.
- `docs/` — [`ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`GRAPH_SCHEMA.md`](docs/GRAPH_SCHEMA.md), [`DATA_MODEL.md`](docs/DATA_MODEL.md), [`API_SPECIFICATION.md`](docs/API_SPECIFICATION.md), [`LOCAL_SETUP.md`](docs/LOCAL_SETUP.md), [`DATA_QUALITY_REPORT.md`](docs/DATA_QUALITY_REPORT.md), [`DECISION_LOG.md`](docs/DECISION_LOG.md).
- `research/` — Preserved Task 001 (`gleif_probe.py`, `samples/`, `FEASIBILITY_RESULTS.md`), Task 002 ([`TASK_002_REPORT.md`](research/TASK_002_REPORT.md)), Task 003 ([`TASK_003_REPORT.md`](research/TASK_003_REPORT.md)), and Task 003B reports.

## Windows PowerShell Quickstart

### 1. Environment Setup
```powershell
cd d:\OwnGraphs
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env and set NEO4J_PASSWORD and NEO4J_TEST_PASSWORD (minimum 8 characters)
```

### 2. Database Startup (Native Windows Neo4j 5.26.34 + Process-Scoped Java 21)
```powershell
.\scripts\start-neo4j.ps1
# Optional isolated test instance on ports 17474 / 17687:
.\scripts\start-neo4j-test.ps1
```

### 3. Database Import (Idempotent)
```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m owngraph.database.importer --processed-dir data\processed
```

### 4. API Startup
```powershell
.\scripts\start-api.ps1
```

### 5. Test Execution
```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe research\gleif_probe.py --self-test
```

### 6. Database Shutdown
```powershell
.\scripts\stop-neo4j.ps1
.\scripts\stop-neo4j-test.ps1
```
