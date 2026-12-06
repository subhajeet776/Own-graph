# OwnGraph — Task 003C: Installation and Live Verification Report

## 1. Installed Software Versions & Download Integrity

Installed on `D:\tools\` outside the `d:\OwnGraphs` repository while keeping global `JAVA_HOME=C:\java\jdk1.8.0_501` (`Java 1.8.0_501-b08`) untouched for Hadoop, HBase, Hive, and Cassandra:

- **Java 21 JDK (process-scoped):** Adoptium Temurin `jdk-21.0.13.1+2` (`OpenJDK Runtime Environment Temurin-21.0.13.1+2 (build 21.0.13.1+2-LTS)`)
  - Archive: `D:\tools\downloads\OpenJDK21U-jdk_x64_windows_hotspot_21.0.13.1_2.zip`
  - Verified SHA-256: `BBEBEA1469996B276683C9299C227B294F85C847039C82633218186A4AD4FBF2` (matched `api.adoptium.net` checksum)
  - Extracted to: `D:\tools\java\jdk-21.0.13.1+2`
- **Neo4j Community Edition:** `5.26.34` LTS
  - Archive: `D:\tools\downloads\neo4j-community-5.26.34-windows.zip`
  - Verified SHA-256: `B9E110CA379B06FDE84BAAC0F0AE31AE2453D6C314E0F474F98253736BEEFD25` (matched `dist.neo4j.org/neo4j-community-5.26.34-windows.zip.sha256`)
  - Extracted to:
    - Development instance: `D:\tools\neo4j\neo4j-community-5.26.34` (`127.0.0.1:7474` HTTP, `127.0.0.1:7687` Bolt, `D:\tools\neo4j\data`, `1.00GiB` max heap, `512.00MiB` pagecache)
    - Isolated test instance: `D:\tools\neo4j-test\neo4j-community-5.26.34` (`127.0.0.1:17474` HTTP, `127.0.0.1:17687` Bolt, `D:\tools\neo4j-test\data`, `512.00MiB` max heap, `256.00MiB` pagecache)
- **Neo4j Python Driver:** `neo4j==5.28.8` (`.venv\`)

## 2. Actual Database Counts & Quarantine Verification

Verified against `bolt://127.0.0.1:7687` (`dev` Neo4j) and dynamic file counts from `data/processed/*.json`:

- **Nodes by Label:**
  - `Entity`: `253`
  - `EntityIdentifier`: `507`
  - `EntityAlias`: `299`
  - `RelationshipObservation`: `247`
  - `SourceEvidence`: `508`
  - `ReportingException`: `16`
  - `IngestionRun`: `2`
- **Corporate Relationships by Type (`246` total):**
  - `DIRECT_ACCOUNTING_PARENT`: `243`
  - `ULTIMATE_ACCOUNTING_PARENT`: `2`
  - `BRANCH_OF`: `1`
  - `SUBSIDIARY_OF`, `OWNED_BY`, `BRAND_OWNED_BY`, `INVESTED_IN`, `AFFILIATED_WITH`: `0` (confirming none of the `10` quarantined Wikidata candidate claims in `candidate_observations.json` were promoted)
- **Metadata & Evidence Links (`2,845` total):**
  - `HAS_IDENTIFIER`: `507`
  - `HAS_ALIAS`: `299`
  - `HAS_REPORTING_EXCEPTION`: `16`
  - `OBSERVATION_SOURCE`: `247`
  - `OBSERVATION_TARGET`: `247`
  - `SUPPORTED_BY`: `754` (`507` identifier-evidence + `247` observation-evidence)
  - `CAPTURED_IN`: `508`
  - `RECORDED_IN`: `263` (`247` observations + `16` reporting exceptions)

## 3. Import Idempotency & Restart Persistence

- **Import Run 1:** `15.719s`, `25` transactional batches, `7` constraints + `15` indexes applied, `verification_passed: true`, `conflicts: []`, `failed_batches: []`.
- **Import Run 2 (Idempotency):** `3.156s`, `25` batches, `verification_passed: true`, `conflicts: []`, `failed_batches: []`, and **100% identical** node (`253/507/299/247/508/16/2`), corporate edge (`243/2/1`), and metadata link (`507/299/16/247/247/754/508/263`) counts.
- **Restart Persistence:** Stopped `dev` Neo4j (`GET /health` returned `503` `degraded` in `3.636s`), restarted `dev` Neo4j on `127.0.0.1:7687`, and verified all node, corporate edge, and metadata link counts persisted identically.

## 4. Live FastAPI HTTP Verification (`http://127.0.0.1:8000`)

Observed live HTTP responses against running `uvicorn` + `dev` Neo4j:

- `GET /health` → `200` (`33.9 ms`): `{"status": "ok", "database": "connected", "detail": null}`
- `GET /api/v1/stats` → `200` (`195.8 ms`): `total_entities=253`, `total_corporate_relationships=246`, `total_reporting_exceptions=16`
- `GET /api/v1/entities/search?q=Tata&limit=5` → `200` (`1780.3 ms`): `total=24`, `ambiguous=false`, `ambiguity_reason="BROAD_PARTIAL_MATCHES"`
- `GET /api/v1/entities/search?q=Tata+Consultancy+Services+Limited` → `200` (`863.7 ms`): `total=2`, `ambiguous=true`, `ambiguity_reason="MULTIPLE_EXACT_NAME_OR_ALIAS_MATCHES"` (`335800ZJKU9GPQRE2U66` `IN` `LEGAL_ENTITY` and `254900C9EP3HFDT6EN57` `NO` `BRANCH`)
- `GET /api/v1/entities/ent_ff7acf4fa7a85909` (Tata Sons) → `200` (`462.8 ms`): includes `LEI` + `CIN` identifiers and `2` isolated `reporting_exceptions` (`NON_CONSOLIDATING`)
- `GET /api/v1/entities/ent_ff7acf4fa7a85909/relationships?direction=incoming&limit=5` → `200` (`395.7 ms`): `total=23` (`22` `DIRECT_ACCOUNTING_PARENT` children + `1` `ULTIMATE_ACCOUNTING_PARENT` from TCS)
- `GET /api/v1/entities/ent_05f5f70a87045e58/relationships?direction=outgoing` (Bajaj Finance) → `200` (`286.8 ms`): `total=2` (separate `DIRECT_ACCOUNTING_PARENT` and `ULTIMATE_ACCOUNTING_PARENT` to Bajaj Finserv, `ownership_percentage_display="unknown"`)
- `GET /api/v1/entities/ent_75f459193b0353ce/graph?depth=1` (TCS India) → `200` (`633.6 ms`): `node_count=10`, `edge_count=10`, `truncated=false`
- `GET /api/v1/entities/ent_75f459193b0353ce/graph?depth=2&max_nodes=15&max_edges=20` → `200` (`442.0 ms`): `node_count=15`, `edge_count=15`, `truncated=true`, `nodes_truncated=true`, `edges_truncated=false`
- `GET /api/v1/relationships/rel_b9fd587cc89856d7/evidence` (TCS → Tata Sons direct parent) → `200` (`502.6 ms`): `evidence_count=2`, `2` `RelationshipObservation`s, `2` `SourceEvidence` records
- `GET /api/v1/entities/search?q=%20%20%20%C2%A0%20` → `422` (`11.4 ms`): `VALIDATION_ERROR`
- `GET /api/v1/entities/ent_unknown_id` → `404` (`31.6 ms`): `NOT_FOUND`
- `GET /api/v1/entities/ent_75f459193b0353ce/graph?depth=3` → `422` (`16.3 ms`): `VALIDATION_ERROR`
- `POST /api/v1/entities/search?q=Tata` → `405` (`13.3 ms`): `Method Not Allowed`
- `GET /health` while `dev` Neo4j stopped → `503` (`3.636 s`): `{"status": "degraded", "database": "unavailable", "detail": "Neo4j database service is unavailable."}`

## 5. Defects Discovered & Corrected

1. **Global `ValueError` Exception Handler (`src/owngraph/api/app.py`, `src/owngraph/repositories/graph_repository.py`):** Replaced the catch-all `ValueError -> 422` handler with a dedicated `InvalidQueryError(ValueError)` handler (`422 VALIDATION_ERROR`) and an explicit catch-all `Exception -> 500 INTERNAL_SERVER_ERROR` handler so internal programming bugs are never misclassified as client validation errors.
2. **TCS Legal Jurisdiction Disambiguation (`tests/integration/test_neo4j_integration.py`):** Live Neo4j execution revealed that GLEIF assigns head-office legal `jurisdiction='IN'` to the Norwegian branch (`country='NO'`, `entity_type='BRANCH'`). Thus filtering by `jurisdiction='IN'` alone keeps TCS ambiguous (`2` candidates), while `jurisdiction='IN'` + `entity_type='LEGAL_ENTITY'` uniquely isolates TCS India (`335800ZJKU9GPQRE2U66`).

## 6. Complete Test Suite Results

- **Full Unit + API + Live Neo4j Integration Suite (`python -m unittest discover -s tests -v`):**
  - **`40` tests run — `40` passed, `0` failed, `0` skipped (`10.201s`)**
- **Preserved Task 001 Self-Tests (`python research/gleif_probe.py --self-test`):**
  - **`4` tests run — `4` passed, `0` failed (`0.020s`)**

## 7. Remaining Limitations

- **Browser Screenshots Blocked by Chrome Remote Debugging Config:** Chrome DevTools MCP could not attach (`ENOENT` for `C:\Users\subha\AppData\Local\Google\Chrome\User Data\DevToolsActivePort`) because Chrome remote debugging (`chrome://inspect/#remote-debugging`) is not enabled on the host. No screenshots were fabricated.
- **Process Lifetime Note:** Background `Start-Process` shells spawned from ephemeral subshells exit when their parent job object exits; long-running Neo4j/FastAPI servers should be run via `.\scripts\start-neo4j.ps1 -Foreground` and `.\scripts\start-api.ps1` in dedicated PowerShell windows (currently kept running as managed daemon tasks for immediate inspection).
