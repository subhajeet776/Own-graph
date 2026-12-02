# OwnGraph — Corporate Intelligence Knowledge Graph & Data Foundation

Corporate entity resolution, provenance-backed graph modeling, Neo4j Community Edition persistence, and a minimal read-only FastAPI query service.

## Repository Layout

- `docker-compose.yml` & `.env.example` — Local Neo4j `5.26.2-community` container definition with persistent volumes and health check.
- `src/owngraph/models/` — Validated canonical models with ISO 17442 MOD 97-10 LEI validation, immutable `RelationshipObservation`, `CandidateObservation`, and `EntityRedirect`.
- `src/owngraph/resolution/` — Deterministic heuristic identity-resolution baseline.
- `src/owngraph/validation/` — Task 001 audit and canonical dataset validator.
- `src/owngraph/ingestion/` — Rate-limited (`<=45 req/60s`) GLEIF and Wikidata ingestion pipelines.
- `src/owngraph/database/` — Neo4j driver configuration, Community Edition schema constraints/indexes, and transactional idempotent importer.
- `src/owngraph/repositories/` — Parameterized read-only Neo4j Cypher repository (`Neo4jGraphRepository`).
- `src/owngraph/api/` — Read-only FastAPI service (`/health`, `/api/v1/*`).
- `tests/` & `tests/integration/` — Unit, API validation, and live Neo4j integration suites.
- `data/raw/{gleif,wikidata}/` & `data/processed/` — Cached raw payloads and canonical JSON datasets.
- `docs/` — [`ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`GRAPH_SCHEMA.md`](docs/GRAPH_SCHEMA.md), [`DATA_MODEL.md`](docs/DATA_MODEL.md), [`API_SPECIFICATION.md`](docs/API_SPECIFICATION.md), [`LOCAL_SETUP.md`](docs/LOCAL_SETUP.md), [`DATA_QUALITY_REPORT.md`](docs/DATA_QUALITY_REPORT.md), [`DECISION_LOG.md`](docs/DECISION_LOG.md).
- `research/` — Preserved Task 001 (`gleif_probe.py`, `samples/`, `FEASIBILITY_RESULTS.md`), Task 002 ([`TASK_002_REPORT.md`](research/TASK_002_REPORT.md)), and Task 003 ([`TASK_003_REPORT.md`](research/TASK_003_REPORT.md)) reports.

## Windows PowerShell Quickstart

### 1. Environment Setup
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env and set a strong NEO4J_PASSWORD (minimum 8 characters)
```

### 2. Database Startup
```powershell
docker compose up -d
docker compose ps
```

### 3. Database Import (Idempotent)
```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m owngraph.database.importer --processed-dir data\processed
```

### 4. API Startup
```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m uvicorn owngraph.api.app:app --host 127.0.0.1 --port 8000
```

### 5. Test Execution
```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe research\gleif_probe.py --self-test
```

### 6. Database Shutdown
```powershell
docker compose down
```
