# OwnGraph Architecture (Task 003)

## Overview

OwnGraph separates ingestion/validation, canonical domain modeling, Neo4j graph persistence, and read-only HTTP serving into distinct layers:

1. **Ingestion & Validation (`src/owngraph/ingestion/`, `src/owngraph/validation/`):**
   - Fetches and caches raw payloads (`data/raw/{gleif,wikidata}/`) under rolling-window rate limits (`<=45 req/60s`).
   - Validates canonical invariants including ISO 17442 MOD 97-10 LEI checksums before persistence.
2. **Canonical Domain Layer (`src/owngraph/models/`):**
   - Source-independent models (`Entity`, `EntityIdentifier`, `EntityAlias`, `Relationship`, `RelationshipObservation`, `CandidateObservation`, `SourceEvidence`, `ReportingException`, `IngestionRun`, `EntityRedirect`).
   - Quarantines unverified secondary claims (`CandidateObservation`) outside the corporate graph.
3. **Graph Persistence Layer (`src/owngraph/database/`):**
   - Neo4j 5.26.2 Community Edition via official Python driver `neo4j==5.28.8`.
   - Idempotent schema creation and transactional batch `MERGE` importer synchronizing direct corporate traversal edges with immutable `RelationshipObservation` nodes.
4. **Repository & Read-Only API (`src/owngraph/repositories/`, `src/owngraph/api/`):**
   - Parameterized Cypher read queries in `Neo4jGraphRepository`.
   - Versioned FastAPI read-only service (`/health`, `/api/v1/*`) with typed Pydantic schemas, bounded pagination, and restricted development CORS.
