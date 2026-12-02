# OwnGraph Architectural & Data Decision Log

## ADR-001: Preserve Task 001 Outputs Read-Only and Warm Task 002 Cache
- **Decision:** Keep `research/gleif_probe.py`, `research/samples/*`, and `research/FEASIBILITY_RESULTS.md` unmodified; import the 85 raw GLEIF responses into `data/raw/gleif/` via `build_cache_from_task001_raw`.
- **Rationale:** Satisfies reproducibility and offline testability without overwriting baseline research artifacts or hammering the GLEIF API.

## ADR-002: Explicit `source -> target` Orientation and Separate Direct/Ultimate Edges
- **Decision:** Model `DIRECT_ACCOUNTING_PARENT`, `ULTIMATE_ACCOUNTING_PARENT`, `BRANCH_OF`, `SUBSIDIARY_OF`, and `OWNED_BY` uniformly as `child/branch/owned -> parent/head-office/owner`, inverting Wikidata `P355` (`subsidiary`) during ingestion, and hashing `relationship_type` into `relationship_id`.
- **Rationale:** Prevents accidental edge reversal on inverse queries (`direct-children`, `P355`) and guarantees direct and ultimate parent relationships never collapse into one edge when pointing to the same entity.

## ADR-003: Strict Isolation of Reporting Exceptions & Unreferenced Wikidata Claims
- **Decision:** Store GLEIF reporting exceptions in `ReportingException` (never as `Relationship` edges), exclude `Q5` human owners from corporate ownership POC ingestion, and quarantine Wikidata claims with zero references (`references == []`).
- **Rationale:** Prevents unverified claims (e.g., unreferenced `P749` `ITC -> LIC` or brand `Classmate Stationery` listed under `P355`) and non-corporate natural-person stakes (e.g., `Reliance -> Mukesh Ambani`) from polluting canonical corporate graph edges.

## ADR-004: Deterministic Tiered Identity Resolution Without Silent Merging
- **Decision:** Resolve entities deterministically across `EXACT_LEI`, `EXACT_REGISTRATION_ID`, `EXACT_UNICODE_NAME`, `NORMALIZED_AMPERSAND_NAME`, `EXACT_ALIAS`, and `NAME_SIMILARITY`, respecting explicit `jurisdiction` and `entity_category` filters while retaining distinct LEI records (such as international branches) separately.
- **Rationale:** Avoids merging legal entities and branches solely by name, exposes identifier conflicts explicitly (`CONFLICT`), and provides an interpretable baseline prior to any future ML matching.

## ADR-005: Neo4j 5.26.2 Community Edition + `neo4j==5.28.8` Driver
- **Decision:** Pin `neo4j:5.26.2-community` in `docker-compose.yml` (localhost-bound, persistent named volumes, conservative 512m–1G heap / 512m pagecache for 16 GB Windows hosts) paired with official Python driver `neo4j==5.28.8`.
- **Rationale:** Stable Neo4j 5 LTS-era Community image compatible with the 5.x Bolt driver without requiring Enterprise Edition features.

## ADR-006: `RelationshipObservation` Node Pattern Synchronized With Direct Corporate Edges
- **Decision:** Model historical observations as immutable `:RelationshipObservation` nodes (`OBSERVATION_SOURCE` / `OBSERVATION_TARGET` + `SUPPORTED_BY` `:SourceEvidence`) sharing `relationship_id` with direct `:Entity -> :Entity` traversal edges, updated together inside single Neo4j write transactions.
- **Rationale:** Neo4j relationships cannot be endpoints of other relationships; separating observation history into addressable nodes enables append-only historical tracking and multi-evidence attachment without polluting corporate neighborhood path traversals (`*1..2`).

## ADR-007: Community Edition Uniqueness Enforcement & Wikidata Candidate Quarantine
- **Decision:** Use Community-supported `IS UNIQUE` node constraints and range indexes in Cypher, enforcing cross-type uniqueness, LEI MOD 97-10 checksums, and non-null checks in `validate_canonical_dataset` prior to import; materialize Wikidata `P749`/`P355`/`P127` claims strictly as `CandidateObservation` outside the Neo4j importer.
- **Rationale:** Avoids Enterprise-only constraint syntax (`IS NOT NULL`, relationship uniqueness) and guarantees unverified secondary claims never enter the published corporate graph.
