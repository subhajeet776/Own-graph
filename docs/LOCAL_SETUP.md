# OwnGraph Local Setup & Operations Guide (Windows PowerShell)

## 1. Prerequisites
- **Python:** `3.12.10` (virtual environment at `.venv\`)
- **Docker Engine / Docker Desktop (with WSL2)** for running `neo4j:5.26.2-community` via `docker-compose.yml`
  - *Alternative if not using Docker:* Local Neo4j 5.26.x Community Edition + **Java 17 or Java 21** (Java 8 is incompatible with Neo4j 5).
- **System RAM:** 16 GB Windows development machine (Docker Compose configures `512m` initial heap, `1G` max heap, `512m` pagecache).

## 2. Environment Setup
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env and set a strong NEO4J_PASSWORD (minimum 8 characters)
```

## 3. Database Startup, Health, and Shutdown
```powershell
# Start Neo4j Community Edition in background
docker compose up -d

# Check container health status
docker compose ps
docker compose logs -f neo4j

# Shutdown (preserves persistent volumes owngraph_neo4j_data and owngraph_neo4j_logs)
docker compose down
```

## 4. Database Import & Persistence Verification
```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m owngraph.database.importer --processed-dir data\processed

# Re-run to verify idempotency (node, edge, and observation counts must remain unchanged)
.\.venv\Scripts\python.exe -m owngraph.database.importer --processed-dir data\processed
```

## 5. API Startup
```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m uvicorn owngraph.api.app:app --host 127.0.0.1 --port 8000
```

## 6. Test Execution
```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe research\gleif_probe.py --self-test
```

## 7. Recovery & Backup Notes
- Persistent volumes (`owngraph_neo4j_data`, `owngraph_neo4j_logs`) survive `docker compose down` and `docker compose restart`.
- Never run `docker compose down -v` unless you intend to erase local Neo4j volumes.
- To rebuild a clean database from canonical JSON datasets: restart Neo4j (`docker compose up -d`) and re-run `python -m owngraph.database.importer`.
