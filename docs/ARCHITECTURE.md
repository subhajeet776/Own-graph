# OwnGraph Architecture (Task 003 / 003B)

## Overview

OwnGraph separates ingestion/validation, canonical domain modeling, Neo4j graph persistence, and read-only HTTP serving into distinct layers:

1. **Ingestion & Validation (`src/owngraph/ingestion/`, `src/owngraph/validation/`):**
   - Fetches and caches raw payloads (`data/raw/{gleif,wikidata}/`) under rolling-window rate limits (`<=45 req/60s`).
   - Enforces full pre-import referential integrity, duplicate-ID checks across all collections, CIN-within-authority uniqueness, logical relationship uniqueness, observation/relationship consistency, and ISO 17442 MOD 97-10 LEI checksums.
2. **Canonical Domain Layer (`src/owngraph/models/`):**
   - Source-independent models (`Entity`, `EntityIdentifier`, `EntityAlias`, `Relationship`, `RelationshipObservation`, `CandidateObservation`, `SourceEvidence`, `ReportingException`, `IngestionRun`, `EntityRedirect`).
   - Quarantines unverified secondary claims (`CandidateObservation`) outside the corporate graph.
3. **Graph Persistence Layer (`src/owngraph/database/`):**
   - Native Windows Neo4j `5.26.34` Community Edition (isolated process-scoped Java `21`) via official Python driver `neo4j==5.28.8` (plus `docker-compose.yml` for containerized deployment).
   - Idempotent schema creation, transactional batch `MERGE` importer with historical timestamp protection (`row.retrieval_timestamp > r.retrieval_timestamp`), equal-timestamp conflict reporting, and post-import count verification.
4. **Repository & Read-Only API (`src/owngraph/repositories/`, `src/owngraph/api/`):**
   - Parameterized Cypher read queries in `Neo4jGraphRepository` with pagination-independent ambiguity classification and bounded hop-by-hop neighborhood expansion (`depth` `1..2`, query timeout, truncation flags).
   - Versioned FastAPI read-only service (`/health`, `/api/v1/*`) with typed Pydantic schemas, trimmed/normalized search input validation, and restricted development CORS.
