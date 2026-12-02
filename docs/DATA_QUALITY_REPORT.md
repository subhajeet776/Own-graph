# OwnGraph Data Quality & Task 001 Audit Report

Generated from [`audit_task_001.json`](file:///d:/OwnGraphs/data/processed/audit_task_001.json) and [`validation_report.json`](file:///d:/OwnGraphs/data/processed/validation_report.json).

## 1. Independent Task 001 Audit Findings

| Audit Check | Observed Result |
|---|---:|
| Entity row count (`research/samples/entities.csv`) | 253 |
| Unique LEI count | 253 |
| Duplicate entity LEIs | 0 |
| Invalid LEI format (`^[A-Z0-9]{20}$`) | 0 |
| `relationships.csv` total data rows | 262 |
| Relationship rows (`record_kind=relationship`) | 246 |
| Unique relationship `record_id` count | 246 |
| Duplicate relationship rows | 0 |
| Reporting exception rows (`record_kind=reporting_exception`) | 16 |
| Missing relationship endpoints (in `record_kind=relationship`) | 0 |
| Missing required entity fields (`lei`, `legal_name`, `jurisdiction`, `country`, `category`, `status`, `reg_status`, `last_update`, `source_url`, `retrieved_at`) | 0 across all 10 fields |
| Missing required relationship fields | 0 across all 7 required fields |
| Entities missing `registration_authority_entity_id` | 2 (`254900CQRUY3YNAVV168`, `335800Z51O14ZLJFOC20`) |
| `direct_children_count` vs `IS_DIRECTLY_CONSOLIDATED_BY` mismatches | 0 |
| Raw manifest entries / raw JSON payload files | 85 / 85 |

### Breakdowns (Task 001)
- **By `relationship_type` (all 262 rows):** `IS_DIRECTLY_CONSOLIDATED_BY` = 243, `IS_ULTIMATELY_CONSOLIDATED_BY` = 2, `IS_INTERNATIONAL_BRANCH_OF` = 1, `DIRECT_ACCOUNTING_CONSOLIDATION_PARENT` = 8, `ULTIMATE_ACCOUNTING_CONSOLIDATION_PARENT` = 8.
- **By `corroboration_level` (246 relationships):** `FULLY_CORROBORATED` = 211, `ENTITY_SUPPLIED_ONLY` = 32, `PARTIALLY_CORROBORATED` = 3.
- **By `registration_status` (246 relationships):** `PUBLISHED` = 235, `LAPSED` = 11.
- **By `relationship_status` (all 262 rows):** `ACTIVE` = 246, `EXCEPTION` = 16.
- **By `entity_category` (253 entities):** `GENERAL` = 252, `BRANCH` = 1 (`254900C9EP3HFDT6EN57`, `NO`).
- **By `registration_status` (253 entities):** `ISSUED` = 242, `LAPSED` = 11.
- **By `legal_address_country` (253 entities):** `IN` = 211, `US` = 6, `DE` = 3, `GB` = 3, `MX` = 3, `CH` = 2, `CN` = 2, `SE` = 2, `SG` = 2, plus 19 countries with 1 entity each (`AE`, `AT`, `AU`, `BG`, `BM`, `BR`, `CA`, `CL`, `CR`, `IT`, `KR`, `LU`, `MU`, `NO`, `OM`, `RO`, `TH`, `TR`, `ZA`).

## 2. Discrepancies Resolved

1. **246 Relationships vs. 16 Reporting Exceptions in `relationships.csv`:**
   `research/samples/relationships.csv` contains **262 data rows** (`246` relationship rows + `16` reporting exception rows). Reporting exceptions had empty `end_node_lei` and `relationship_status = EXCEPTION`. Task 002 isolates reporting exceptions into [`reporting_exceptions.json`](file:///d:/OwnGraphs/data/processed/reporting_exceptions.json), keeping [`relationships.json`](file:///d:/OwnGraphs/data/processed/relationships.json) strictly limited to the `246` graph edges.
2. **247 Raw Observations vs. 246 Unique Relationships:**
   Task 001 retrieved `2` direct-parent, `2` ultimate-parent, `242` direct-child, and `1` head-office observation (`247` total). `335800ZJKU9GPQRE2U66` → `335800YLT7FVL71YN622` (`IS_DIRECTLY_CONSOLIDATED_BY`) was observed twice (via Tata Sons' `direct-children` and TCS's `direct-parent`), and Task 001 dropped the second provenance link. Task 002 preserves **both** `SourceEvidence` records (`ev_079b3557d04452a4` and `ev_55f639fc8f885a00`) on canonical relationship `rel_b9fd587cc89856d7`.
3. **Direct vs. Ultimate Parent Same-Endpoint Pairs:**
   Verified that `335800ZJKU9GPQRE2U66 -> 335800YLT7FVL71YN622` (TCS → Tata Sons) and `335800YTEXC3DO4Z6F68 -> 3358001EH4I4IDMGQ326` (Bajaj Finance → Bajaj Finserv) retain separate `DIRECT_ACCOUNTING_PARENT` and `ULTIMATE_ACCOUNTING_PARENT` edges.

## 3. Task 002 Canonical Validation

Running `validate_canonical_dataset` on [`data/processed/`](file:///d:/OwnGraphs/data/processed/validation_report.json) returned **0 errors and 0 warnings** (`issue_count: 0`).
