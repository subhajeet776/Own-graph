# OwnGraph — Task 003B: Environment Setup, Code Review Fixes & Live Verification Report

## 1. Environment & Software Installation Status

- **Workspace:** `d:\OwnGraphs` (`Python 3.12.10` in `.venv\`)
- **Existing Java:** `JAVA_HOME=C:\java\jdk1.8.0_501` (`Java 1.8.0_501-b08`), required by existing `D:\hadoop`, `D:\hbase-1.4.9`, `D:\hive`, and `D:\CASSANDRA` installations (left untouched).
- **Target Native Windows Versions Selected:**
  - **Java 21 JDK:** Adoptium Temurin `jdk-21.0.13.1+2` (`OpenJDK21U-jdk_x64_windows_hotspot_21.0.13.1_2.zip`, `205,447,663` bytes, SHA256 `bbebea1469996b276683c9299c227b294f85c847039c82633218186a4ad4fbf2`)
  - **Neo4j Community Edition:** `5.26.34` LTS (`neo4j-community-5.26.34-windows.zip`, `140,064,749` bytes, SHA256 `b9e110ca379b06fde84baac0f0ae31ae2453d6c314e0f474f98253736beefd25`)
- **Download Blocker Encountered:**
  - Partial downloads completed into `D:\tools\downloads\` (`138,703,512` bytes of Java 21 and `51,654,921` bytes of Neo4j `5.26.34`) before TCP reset at `13:56:19`.
  - Subsequent download attempts hit TLS verification failure from an untrusted network SSL inspection proxy (`CN=Sophos SSL CA_gmXSmNOqrVD2iZx`, `O=Sophos`):
    - Windows Schannel (`curl.exe`): `SEC_E_UNTRUSTED_ROOT (0x80090325)`
    - Python `requests`/OpenSSL: `SSLCertVerificationError: self-signed certificate in certificate chain`
  - Neither machine nor user Windows Root CA stores trust `Sophos SSL CA_gmXSmNOqrVD2iZx`. Per security rules, TLS certificate verification was **not** bypassed.
- **Process-Scoped Java 21 Isolation Scripts Created:**
  - [`start-neo4j.ps1`](file:///d:/OwnGraphs/scripts/start-neo4j.ps1), [`stop-neo4j.ps1`](file:///d:/OwnGraphs/scripts/stop-neo4j.ps1), [`start-neo4j-test.ps1`](file:///d:/OwnGraphs/scripts/start-neo4j-test.ps1), [`stop-neo4j-test.ps1`](file:///d:/OwnGraphs/scripts/stop-neo4j-test.ps1), [`start-api.ps1`](file:///d:/OwnGraphs/scripts/start-api.ps1).

## 2. Git Initialization Status (Part B)

- Initialized local Git repository at `d:\OwnGraphs` (`master` branch, using existing global config `user.name=Subh`, `user.email=subhajeetbarua5@gmail.com`; no remotes or pushes).
- Updated [`.gitignore`](file:///d:/OwnGraphs/.gitignore) to exclude `.env*` (preserving `.env.example`), `.venv/`, `__pycache__/`, `*.log`, IDE files, `neo4j_data/`, `*.zip` (`src.zip`, `tests.zip`), and large/duplicate raw dumps (`data/raw/gleif/*.json`, `data/raw/wikidata/wikidata_linked_*.json`).
- Created compact reproducible Wikidata fixture subset under [`tests/fixtures/wikidata_real_subset/`](file:///d:/OwnGraphs/tests/fixtures/wikidata_real_subset/cache_index.json) (`529.6 KB`).

## 3. Code Review Defects Corrected (Part C1–C6)

- **C1 (Search Input Validation):** Normalized Unicode (`NFKC`) and collapsed whitespace in [`app.py`](file:///d:/OwnGraphs/src/owngraph/api/app.py) and [`graph_repository.py`](file:///d:/OwnGraphs/src/owngraph/repositories/graph_repository.py); ASCII/Unicode whitespace-only queries (`"   "`, `"\t\n "`, `"\u00a0\u2003\u3000"`) return HTTP `422` (`VALIDATION_ERROR`); added global `ValueError` handler so validation errors never become HTTP `500`.
- **C2 (Pagination-Independent Ambiguity):** Computed `exact_id_count` and `exact_name_or_alias_count` in Cypher across the complete matched candidate set prior to `$offset..$offset+$limit` slicing, adding `ambiguity_reason` (`UNIQUE_EXACT_IDENTIFIER`, `MULTIPLE_EXACT_IDENTIFIER_MATCHES`, `UNIQUE_EXACT_NAME_OR_ALIAS`, `MULTIPLE_EXACT_NAME_OR_ALIAS_MATCHES`, `BROAD_PARTIAL_MATCHES`, `NO_MATCHES`). Broad partial searches (`q="Tata"`) are no longer misclassified as identity conflicts.
- **C3 (Bounded Graph Traversal):** Replaced `*1..2` path collection in `Neo4jGraphRepository.get_corporate_neighborhood` with deterministic hop-by-hop bounded expansion using `neo4j.Query(..., timeout=10.0)`, preserving `root` even for `max_nodes=1` or isolated nodes, enforcing both endpoints inside `nodes`, excluding metadata/evidence/exception nodes, and returning `truncated`, `nodes_truncated`, and `edges_truncated` flags.
- **C4 (Complete Pre-Import & Post-Import Validation):** Extended [`validate_canonical_dataset`](file:///d:/OwnGraphs/src/owngraph/validation/audit.py) to verify duplicate IDs across all 8 canonical record collections, orphan aliases, missing entity endpoints, missing identifier/observation/relationship evidence, missing ingestion-run references, CIN uniqueness per authority, duplicate logical relationship keys, observation/relationship consistency, invalid relationship types, and exception isolation. Added `ImportVerificationError` in [`importer.py`](file:///d:/OwnGraphs/src/owngraph/database/importer.py) comparing expected bundle counts against actual Neo4j node, edge, and metadata link counts.
- **C5 (Historical Relationship Protection):** Updated `_merge_relationship_and_observations_tx` in [`importer.py`](file:///d:/OwnGraphs/src/owngraph/database/importer.py) so current edge properties update only when `row.retrieval_timestamp > r.retrieval_timestamp`, older imports never overwrite newer state while preserving immutable `:RelationshipObservation` history, and equal-timestamp semantic conflicts set `has_timestamp_conflict=true` and emit entries in `ImportSummary.conflicts`.
- **C6 (Database Test Isolation):** Added `Neo4jSettings.for_isolated_test()` in [`connection.py`](file:///d:/OwnGraphs/src/owngraph/database/connection.py) requiring explicit `NEO4J_TEST_URI != NEO4J_URI`; split [`test_neo4j_integration.py`](file:///d:/OwnGraphs/tests/integration/test_neo4j_integration.py) into read-only dev acceptance tests (`TestDevReadOnlyAcceptance`) and isolated mutating tests (`TestIsolatedNeo4jMutations`).

## 4. Test Execution Summary

- **Task 002 + Task 003 + Task 003B Suite (`python -m unittest discover -s tests -v`):**
  - `39` tests discovered: **`35` passed**, **`0` failed**, **`4` skipped**.
  - **Skipped tests (live Neo4j prerequisite unavailable):**
    1. `test_expected_canonical_counts_in_dev_database` (`TestDevReadOnlyAcceptance`)
    2. `test_mandatory_read_only_repository_and_api_checks` (`TestDevReadOnlyAcceptance`)
    3. `test_import_idempotency_and_historical_relationship_protection` (`TestIsolatedNeo4jMutations`)
    4. `test_isolated_entity_and_deterministic_graph_traversal` (`TestIsolatedNeo4jMutations`)
- **Preserved Task 001 Self-Tests (`python research/gleif_probe.py --self-test`):**
  - **`4` passed**, **`0` failed**.

## 5. Remaining Manual Steps for Project Owner

1. On a trusted network (or with the organization's Sophos CA installed by an administrator), finish downloading:
   - `OpenJDK21U-jdk_x64_windows_hotspot_21.0.13.1_2.zip` (`SHA256: bbebea1469996b276683c9299c227b294f85c847039c82633218186a4ad4fbf2`) → extract to `D:\tools\java\`
   - `neo4j-community-5.26.34-windows.zip` (`SHA256: b9e110ca379b06fde84baac0f0ae31ae2453d6c314e0f474f98253736beefd25`) → extract to `D:\tools\neo4j\` and `D:\tools\neo4j-test\`
2. Configure memory, localhost binding, and auth in `neo4j.conf` for dev (`7474`/`7687`) and isolated test (`17474`/`17687`), set `.env` passwords, and run:
   - `.\scripts\start-neo4j.ps1` and `.\scripts\start-neo4j-test.ps1`
   - `$env:PYTHONPATH = "src"; .\.venv\Scripts\python.exe -m owngraph.database.importer --processed-dir data\processed` (twice for idempotency)
   - `.\scripts\start-api.ps1` and `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`
