# OwnGraph Canonical Data Model

Implemented in [`canonical.py`](file:///d:/OwnGraphs/src/owngraph/models/canonical.py).

## 1. Design Principles & Task 003 Hardening

1. **LEI-Independent Stable Identities & Redirects:** `Entity.entity_id` uses deterministic UUIDv5-derived identifiers (`make_stable_id("ent", ...)`). Adding new aliases, secondary identifiers (e.g., `WIKIDATA_QID`), or updating `canonical_name` never mutates `entity_id`. Future merges of previously separate entities use immutable `EntityRedirect` records (`from_entity_id -> to_entity_id`) rather than deleting or rewriting historical IDs. Conflicting LEIs are never auto-merged.
2. **ISO 17442 MOD 97-10 LEI Validation:** `validate_lei_detailed` and `validate_lei` enforce both 20-character alphanumeric syntax (`LeiFormatError` / `INVALID_LEI_FORMAT`) and the ISO 17442 MOD 97-10 checksum (`LeiChecksumError` / `INVALID_LEI_CHECKSUM`). All `253/253` real LEIs in `data/processed/identifiers.json` pass both checks.
3. **Explicit Relationship Direction:** Every `Relationship` uses `source_entity_id -> target_entity_id`:

| `RelationshipType` | Direction (`source -> target`) | Source Mappings |
|---|---|---|
| `DIRECT_ACCOUNTING_PARENT` | child → direct consolidating parent | GLEIF `IS_DIRECTLY_CONSOLIDATED_BY` |
| `ULTIMATE_ACCOUNTING_PARENT` | child → ultimate consolidating parent | GLEIF `IS_ULTIMATELY_CONSOLIDATED_BY` |
| `BRANCH_OF` | branch → head office | GLEIF `IS_INTERNATIONAL_BRANCH_OF` |
| `SUBSIDIARY_OF` | subsidiary → parent organization | Verified statutory subsidiary links |
| `OWNED_BY` | owned entity → owner entity | Verified equity ownership links |
| `BRAND_OWNED_BY` | brand → owning organization | Reserved for brand-to-owner edges |
| `INVESTED_IN` | investor → investee | Reserved for non-controlling stakes |
| `AFFILIATED_WITH` | `min(id_a, id_b)` ↔ `max(id_a, id_b)` | Symmetric affiliation with deterministic ordering |

4. **Immutable Historical Observations (`RelationshipObservation`):** `Relationship.relationship_id` identifies the logical connection, while each `RelationshipObservation` (frozen dataclass) captures an immutable timestamped observation (`observation_id`, `relationship_id`, `source_record_id`, `source_status`, `retrieval_timestamp`, `accounting_period_start`/`end`, `validity_start`/`end`, `ownership_percentage`, `evidence_ids`, `ingestion_run_id`). Repeated ingestion of identical observations is idempotent; genuinely new observations append without erasing history. Absence from an incomplete run never implies a relationship ended.
5. **Wikidata Candidate Isolation (`CandidateObservation`):** Wikidata `P749`, `P355`, and `P127` statements represent organizational or community claims rather than verified legal subsidiary proof. They are materialized as `CandidateObservation` records (`data/processed/candidate_observations.json`) preserving original property, qualifiers, statement rank, and references, and are never promoted into published corporate graph edges.
6. **Matching Score Semantics:** Heuristic scores returned by `resolve_entity` (`CandidateMatch.score`) are deterministic rule-based ranking scores in `[0.0, 1.0]`, not calibrated probabilities or trained ML outputs.
7. **Exception Isolation:** `ReportingException` is stored separately from `Relationship` edges, preserving verbatim `source_category` and `source_reason`.

## 2. Canonical Models

1. **`Entity`** — `entity_id`, `canonical_name`, `entity_type` (`LEGAL_ENTITY`, `BRANCH`, `BRAND`, `OTHER_ORGANIZATION`), `jurisdiction`, `country`, `entity_status`, `registration_status`, `legal_form`, `industry`, `official_website`, `created_at_utc`, `updated_at_utc`.
2. **`EntityIdentifier`** — `identifier_id`, `entity_id`, `scheme`, `value`, `authority`, `is_primary`, `evidence_ids`.
3. **`EntityAlias`** — `alias_id`, `entity_id`, `alias_name`, `normalized_name`, `alias_type`, `language`, `source_system`.
4. **`Relationship`** — `relationship_id`, `source_entity_id`, `target_entity_id`, `relationship_type`, `relationship_basis`, `relationship_status`, `registration_status`, `ownership_percentage`, `validity_start`, `validity_end`, `accounting_period_start`, `accounting_period_end`, `evidence_ids`, `retrieval_timestamp`, `verification_status`.
5. **`RelationshipObservation`** — Immutable observation record keyed by `observation_id` linking `relationship_id`, `source_record_id`, `source_status`, `retrieval_timestamp`, `accounting_period_*`, `validity_*`, `ownership_percentage`, `evidence_ids`, `ingestion_run_id`.
6. **`CandidateObservation`** — Quarantined/secondary candidate record for unverified Wikidata `P749`/`P355`/`P127` statements.
7. **`SourceEvidence`** — `evidence_id`, `source_system`, `source_record_id`, `source_url`, `ingestion_run_id`, `retrieval_timestamp`, `corroboration_level`, `corroboration_documents`, `statement_rank`, `qualifiers`, `references`, `raw_payload_path`, `notes`.
8. **`ReportingException`** — `exception_id`, `entity_id`, `lei`, `source_category`, `source_reason`, `reference`, `source_url`, `ingestion_run_id`, `retrieval_timestamp`, `notes`.
9. **`IngestionRun`** — `run_id`, `source_system`, `started_at_utc`, `finished_at_utc`, `parameters`, `requests_attempted`, `requests_succeeded`, `cache_hits`, `errors`, `records_ingested`, `status`.
10. **`EntityRedirect`** — Immutable redirect mapping (`redirect_id`, `from_entity_id`, `to_entity_id`, `reason`, `created_at_utc`, `evidence_ids`).
