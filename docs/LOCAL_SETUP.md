# OwnGraph Local Setup & Operations Guide (Windows PowerShell)

## 1. Architecture & Prerequisites
Local development uses **native Windows Neo4j 5.26.34 Community Edition** paired with a **process-scoped Adoptium Temurin Java 21 JDK**, leaving global `JAVA_HOME` (`Java 8`) untouched for Hadoop, HBase, Hive, and Cassandra. (`docker-compose.yml` is preserved for containerized deployments.)

- **Python:** `3.12.10` (`.venv\`)
- **Java 21 (process-scoped):** `D:\tools\java\jdk-21.0.13.1+2`
- **Neo4j Dev Instance:** `D:\tools\neo4j\neo4j-community-5.26.34` (`127.0.0.1:7474` HTTP, `127.0.0.1:7687` Bolt)
- **Neo4j Isolated Test Instance:** `D:\tools\neo4j-test\neo4j-community-5.26.34` (`127.0.0.1:17474` HTTP, `127.0.0.1:17687` Bolt)
- **Memory Limits (16 GB RAM Host):** `512m` initial heap, `1G` max heap, `512m` pagecache

## 2. Environment Setup
```powershell
cd d:\OwnGraphs
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env and set NEO4J_PASSWORD and NEO4J_TEST_PASSWORD (min 8 characters)
```

## 3. Native Neo4j Startup & Shutdown (Java 21 Isolated)
```powershell
# Start development Neo4j instance (sets JAVA_HOME to Java 21 for this process only)
.\scripts\start-neo4j.ps1

# Optional: Start isolated test Neo4j instance for mutating integration tests
.\scripts\start-neo4j-test.ps1

# Stop instances (preserves persistent data directories)
.\scripts\stop-neo4j.ps1
.\scripts\stop-neo4j-test.ps1
```

## 4. Database Import & Idempotency Verification
```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m owngraph.database.importer --processed-dir data\processed

# Re-run to verify idempotency and historical observation protection
.\.venv\Scripts\python.exe -m owngraph.database.importer --processed-dir data\processed
```

## 5. FastAPI Read-Only Backend Startup
```powershell
.\scripts\start-api.ps1
# Or directly:
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m uvicorn owngraph.api.app:app --host 127.0.0.1 --port 8000
```

## 6. Test Execution
```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe research\gleif_probe.py --self-test
```

## 7. Alternative Docker Compose Workflow (Optional)
```powershell
docker compose up -d
docker compose ps
docker compose down
```
