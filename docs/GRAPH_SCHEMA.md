# OwnGraph Neo4j Graph Schema

Implemented in [`schema.py`](file:///d:/OwnGraphs/src/owngraph/database/schema.py) and [`importer.py`](file:///d:/OwnGraphs/src/owngraph/database/importer.py).

## 1. Node Labels

| Label | Unique Key Constraint | Key Properties |
|---|---|---|
| `:Entity` | `uniq_entity_id` (`entity_id`) | `canonical_name`, `normalized_name`, `entity_type`, `jurisdiction`, `country`, `entity_status`, `registration_status`, `legal_form`, `industry`, `official_website` |
| `:EntityIdentifier` | `uniq_identifier_id` (`identifier_id`) | `entity_id`, `scheme`, `value`, `authority`, `is_primary` |
| `:EntityAlias` | `uniq_alias_id` (`alias_id`) | `entity_id`, `alias_name`, `normalized_name`, `alias_type`, `language`, `source_system` |
| `:RelationshipObservation` | `uniq_observation_id` (`observation_id`) | `relationship_id`, `source_record_id`, `source_status`, `retrieval_timestamp`, `ingestion_run_id`, `accounting_period_start`, `accounting_period_end`, `validity_start`, `validity_end`, `ownership_percentage` |
| `:SourceEvidence` | `uniq_evidence_id` (`evidence_id`) | `source_system`, `source_record_id`, `source_url`, `ingestion_run_id`, `retrieval_timestamp`, `corroboration_level`, `corroboration_documents`, `statement_rank` |
| `:ReportingException` | `uniq_exception_id` (`exception_id`) | `entity_id`, `lei`, `source_category`, `source_reason`, `reference`, `source_url`, `retrieval_timestamp` |
| `:IngestionRun` | `uniq_run_id` (`run_id`) | `source_system`, `started_at_utc`, `finished_at_utc`, `status`, `requests_attempted`, `requests_succeeded`, `cache_hits` |

## 2. Relationship Types

### Corporate Graph Edges (`:Entity -> :Entity`)
Traversed exclusively by bounded hop-by-hop corporate neighborhood expansion (`depth=1` or `2`, excluding metadata/evidence/exception nodes):
- `DIRECT_ACCOUNTING_PARENT` (child → direct accounting consolidating parent)
- `ULTIMATE_ACCOUNTING_PARENT` (child → ultimate accounting consolidating parent)
- `BRANCH_OF` (branch → head-office legal entity)
- `SUBSIDIARY_OF` (subsidiary → parent organization)
- `OWNED_BY` (owned organization → owner)
- `BRAND_OWNED_BY` (brand → owning organization)
- `INVESTED_IN` (investor → investee)
- `AFFILIATED_WITH` (undirected/symmetric affiliation; future merges/ingestions must enforce canonical lexicographic ordering `min(id_a, id_b) -> max(id_a, id_b)` before `MERGE` to prevent duplicate reversed edges)

Each corporate traversal edge stores `relationship_id`, `relationship_basis`, `relationship_status`, `registration_status`, `ownership_percentage` (nullable), `validity_start`/`validity_end`, `accounting_period_start`/`accounting_period_end`, `verification_status`, `retrieval_timestamp`, `evidence_ids`, and `evidence_count`.

### Provenance & Metadata Links (Excluded from Corporate Path Calculations)
- `(:Entity)-[:HAS_IDENTIFIER]->(:EntityIdentifier)`
- `(:Entity)-[:HAS_ALIAS]->(:EntityAlias)`
- `(:Entity)-[:HAS_REPORTING_EXCEPTION]->(:ReportingException)`
- `(:Entity)-[:OBSERVATION_SOURCE]->(:RelationshipObservation)-[:OBSERVATION_TARGET]->(:Entity)`
- `(:RelationshipObservation)-[:SUPPORTED_BY]->(:SourceEvidence)`
- `(:EntityIdentifier)-[:SUPPORTED_BY]->(:SourceEvidence)`
- `(:SourceEvidence)-[:CAPTURED_IN]->(:IngestionRun)`
- `(:RelationshipObservation)-[:RECORDED_IN]->(:IngestionRun)`
- `(:ReportingException)-[:RECORDED_IN]->(:IngestionRun)`

### Observation & Edge Synchronization Design
Because Neo4j relationships cannot be endpoints of other relationships, each historical `RelationshipObservation` is modeled as an immutable node linked to both endpoint `:Entity` nodes (`OBSERVATION_SOURCE` / `OBSERVATION_TARGET`), sharing `relationship_id` with the direct corporate traversal edge. Inside `Neo4jDatasetImporter`, both the corporate edge `MERGE` and the `RelationshipObservation` `MERGE ... ON CREATE SET` execute within the same `session.execute_write` transaction. Current edge properties are updated only when an incoming observation has a strictly newer `retrieval_timestamp` (`row.retrieval_timestamp > r.retrieval_timestamp`); older re-imports never overwrite newer state, and equal-timestamp semantic conflicts are flagged (`has_timestamp_conflict=true`) and reported in `ImportSummary.conflicts`.

## 3. Community Edition Indexes & Application-Layer Guarantees
- Node indexes: `Entity(canonical_name)`, `Entity(normalized_name)`, `Entity(entity_type)`, `EntityAlias(normalized_name)`, `EntityIdentifier(scheme, value)`, `EntityIdentifier(value)`, `RelationshipObservation(relationship_id)`.
- Relationship indexes: `relationship_id` indexed across all 8 corporate relationship types.
- Because Neo4j Community Edition does not support property existence constraints (`IS NOT NULL`) or cross-type relationship uniqueness constraints, those invariants are enforced in Python by `validate_canonical_dataset` prior to import and via deterministic `MERGE` keys.
