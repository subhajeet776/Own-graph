# GLEIF API v1 — Data Source Feasibility Results (Task 001)

**Experiment Date (UTC):** 2026-12-01 (`19:56:17Z` to `19:58:03Z`)  
**API Base URL:** `https://api.gleif.org/api/v1`  
**Script:** [`gleif_probe.py`](file:///d:/OwnGraphs/research/gleif_probe.py)  
**Outputs:** [`entities.csv`](file:///d:/OwnGraphs/research/samples/entities.csv), [`relationships.csv`](file:///d:/OwnGraphs/research/samples/relationships.csv), [`summary.json`](file:///d:/OwnGraphs/research/samples/summary.json), [`raw/manifest.json`](file:///d:/OwnGraphs/research/samples/raw/manifest.json)

---

## 1. Retrieval Summary Statistics

| Metric | Observed Value |
|---|---:|
| Companies searched | 10 |
| Successful unambiguous matches | 9 |
| Ambiguous matches | 1 (`Tata Consultancy Services Limited`) |
| Not found matches | 0 |
| Errored searches | 0 |
| Unique entities retrieved (`entities.csv`) | 253 |
| Direct parent relationships retrieved (from target/candidate lookups) | 2 |
| Ultimate parent relationships retrieved (from target/candidate lookups) | 2 |
| Child relationships retrieved (`direct-children`) | 242 |
| Head-office relationships retrieved (`head-office`) | 1 |
| Unique relationship records written (`relationships.csv`, deduplicated by record ID) | 246 |
| Reporting exception records written (`relationships.csv`) | 16 |
| Missing or exception records (16 reporting exceptions + 2 absent parent links on NO branch) | 18 |
| Total HTTP requests attempted / succeeded | 85 / 85 |
| Raw JSON payloads saved (`research/samples/raw/`) | 85 responses + `manifest.json` (86 files) |
| API errors encountered | 0 |
| Approximate execution time | 106.47 seconds (with 1.15s / <=45 req/min pacing) |

> **Note on relationship deduplication:** `335800ZJKU9GPQRE2U66` (`TATA CONSULTANCY SERVICES LIMITED`) -> `335800YLT7FVL71YN622` (`TATA SONS PRIVATE LIMITED`) appeared both in Tata Sons' `direct-children` list and in TCS's `direct-parent` lookup with the identical GLEIF `relationship-records` ID (`335800ZJKU9GPQRE2U66|LEI|IS_DIRECTLY_CONSOLIDATED_BY|14|...`). `relationships.csv` deduplicates by GLEIF `record_id`, yielding `246` unique relationship rows (`242 + 2 + 2 + 1 - 1 = 246`) plus `16` reporting exception rows (`262` rows total).

---

## 2. Per-Company Search Resolution Breakdown

| Search Query | Resolution Status | Match Type | API Total Results | Pages Fetched | Resolved / Candidate LEI(s) |
|---|---|---|---:|---:|---|
| Tata Sons Private Limited | `matched` | `exact_legal_name` | 1 | 1 | `335800YLT7FVL71YN622` (`GENERAL`, `IN`) |
| Tata Consultancy Services Limited | `ambiguous` | `exact_legal_name` | 8 | 1 | `254900C9EP3HFDT6EN57` (`BRANCH`, `NO`), `335800ZJKU9GPQRE2U66` (`GENERAL`, `IN`) |
| Reliance Industries Limited | `matched` | `exact_legal_name` | 5 | 1 | `5493003UOETFYRONLG31` (`GENERAL`, `IN`) |
| Adani Enterprises Limited | `matched` | `exact_legal_name` | 1 | 1 | `335800OTN96B3M38HC30` (`GENERAL`, `IN`) |
| Mahindra & Mahindra Limited | `matched` | `normalized_ampersand` | 80 | 4 | `3358003B573EV4KB4Z02` (`GENERAL`, `IN`, stored as `MAHINDRA AND MAHINDRA LIMITED`) |
| ITC Limited | `matched` | `exact_legal_name` | 13 | 1 | `335800WLOU3OFWFTMP43` (`GENERAL`, `IN`) |
| Infosys Limited | `matched` | `exact_legal_name` | 17 | 1 | `335800TYLGG93MM7PR89` (`GENERAL`, `IN`) |
| HCL Technologies Limited | `matched` | `exact_legal_name` | 5 | 1 | `549300C1F8OLYSOQYB65` (`GENERAL`, `IN`) |
| Bajaj Finance Limited | `matched` | `exact_legal_name` | 2 | 1 | `335800YTEXC3DO4Z6F68` (`GENERAL`, `IN`) |
| Godrej Industries Limited | `matched` | `exact_legal_name` | 1 | 1 | `335800689NQUP1QC7221` (`GENERAL`, `IN`) |

---

## 3. Observed Entity & Relationship Characteristics

### Level 1 Entity Coverage (253 Unique Entities)
- **Entity Categories:** `252` `GENERAL`, `1` `BRANCH` (`254900C9EP3HFDT6EN57`).
- **Entity Status:** `253` `ACTIVE`.
- **Registration Status:** `242` `ISSUED`, `11` `LAPSED` (all `LAPSED` records were discovered as `related_child` entities).
- **Registration Authority Traceability:** `253/253` entities include `registration_authority_id` (`RA000394` for 210 Indian ROC entities) and `251/253` include `registration_authority_entity_id` (e.g., Indian CINs like `L22210MH1995PLC084781`).
- **Alternative Names:** `36/253` entities populate `other_names`.
- **Geographic Spread:** `IN` (211), `US` (6), `DE` (3), `MX` (3), `GB` (3), `SE` (2), `CH` (2), `SG` (2), `CN` (2), plus additional subsidiary jurisdictions.

### Level 2 Relationship Coverage (246 Relationship Rows + 16 Reporting Exceptions)
- **Parent Link Outcomes across the 11 Inspected Target/Candidate Entities:**
  - **Direct & Ultimate Parent Reported (2 entities):**
    - `TATA CONSULTANCY SERVICES LIMITED` (`335800ZJKU9GPQRE2U66`) -> `TATA SONS PRIVATE LIMITED` (`335800YLT7FVL71YN622`) for both direct and ultimate accounting consolidation.
    - `BAJAJ FINANCE LIMITED` (`335800YTEXC3DO4Z6F68`) -> `BAJAJ FINSERV LIMITED` (`3358001EH4I4IDMGQ326`) for both direct and ultimate accounting consolidation.
  - **Reporting Exceptions (8 entities, 16 exception records):**
    - `NON_CONSOLIDATING` (direct + ultimate): `Tata Sons Private Limited`, `Reliance Industries Limited`, `Adani Enterprises Limited`, `Godrej Industries Limited`.
    - `NO_KNOWN_PERSON` (direct + ultimate): `Mahindra & Mahindra Limited`, `ITC Limited`, `Infosys Limited`, `HCL Technologies Limited`.
  - **Branch Entity Without Parent Consolidation Links (1 entity):**
    - `254900C9EP3HFDT6EN57` (`Tata Consultancy Services Limited`, Norway `BRANCH`) lacks `direct-parent` and `ultimate-parent` links; instead, it exposes a documented `head-office` relationship (`IS_INTERNATIONAL_BRANCH_OF` -> `335800ZJKU9GPQRE2U66`), and unexpectedly also has `1` child (`335800Z51O14ZLJFOC20`, `TATA SONS & CONSULTANCY SERVICES EMPLOYEES WELFARE TRUST`).
- **Corroboration Quality (across 246 unique relationship rows):**
  - `FULLY_CORROBORATED`: `211`
  - `ENTITY_SUPPLIED_ONLY`: `32`
  - `PARTIALLY_CORROBORATED`: `3`
- **Direct Children Counts per Inspected Entity:**
  - Reliance Industries Limited: `85`
  - Adani Enterprises Limited: `47`
  - Mahindra & Mahindra Limited: `29`
  - Infosys Limited: `23`
  - Tata Sons Private Limited: `22`
  - HCL Technologies Limited: `16`
  - ITC Limited: `7`
  - Tata Consultancy Services Limited (`IN` / `GENERAL`): `7`
  - Godrej Industries Limited: `3`
  - Bajaj Finance Limited: `2`
  - Tata Consultancy Services Limited (`NO` / `BRANCH`): `1`

---

## 4. Technical Limitations & Data Accuracy Observations

1. **Search Filtering Is Substring/Token-Based, Not Exact:** `filter[entity.legalName]` returned 80 records for `"Mahindra & Mahindra Limited"` and 17 for `"Infosys Limited"`. Moreover, GLEIF stores `"MAHINDRA AND MAHINDRA LIMITED"` with `AND` instead of `&` and empty `otherNames`, requiring explicit, auditable name normalization (`&` -> `and`) rather than raw string equality.
2. **Name Collisions Between Head Offices and International Branches:** Searching `"Tata Consultancy Services Limited"` produced two distinct LEIs with identical legal names (`335800ZJKU9GPQRE2U66` as `GENERAL` in `IN`, and `254900C9EP3HFDT6EN57` as `BRANCH` in `NO`). Production resolution in OwnGraph must never silently pick the first hit; it must apply explicit disambiguation (e.g., `entity.category == GENERAL`, country, CIN/registration ID, or user confirmation).
3. **Accounting Consolidation Is Not Equity Ownership:** GLEIF Level 2 records represent `IS_DIRECTLY_CONSOLIDATED_BY` and `IS_ULTIMATELY_CONSOLIDATED_BY` relationships per financial accounting rules. They do **not** include ownership percentages, voting rights, minority stakes, joint ventures, associates, or beneficial ownership by natural persons.
4. **Top-Level Ownership Blind Spot:** 8 of 10 searched Indian groups terminate at `NON_CONSOLIDATING` or `NO_KNOWN_PERSON` reporting exceptions. Promoter holdings, family trusts, holding-company webs below/above consolidation thresholds, and public shareholding structures must come from national corporate registries (e.g., MCA / SEBI disclosures in India), not GLEIF alone.
5. **Rate Limit & Registration Freshness:** GLEIF enforces 60 requests/minute per user/IP without an API key (requiring respectful pacing or bulk Golden Copy downloads for large graph ingestion), and `11/253` retrieved child LEIs had `registration_status = LAPSED`, meaning metadata may be stale.

---

## 5. Feasibility Verdict

**Verdict: Technically viable as the canonical global entity-spine and accounting-consolidation baseline, NOT sufficient alone for full equity/beneficial-ownership intelligence.**

- **Strengths for OwnGraph:** Free CC0-licensed JSON:API, zero-auth access, strong canonical identifiers (LEI + mapped national registry IDs like Indian CIN via `RA000394`), well-structured pagination (`links.next`), explicit Level 2 corroboration levels (`FULLY_CORROBORATED` vs `ENTITY_SUPPLIED_ONLY`), and formal reporting-exception semantics.
- **Required Complement:** To compute confirmed ownership percentages, promoter/beneficial-owner graphs, and non-consolidated minority stakes, OwnGraph should pair GLEIF (as the Level 1 entity backbone + Level 2 consolidation layer) with jurisdiction-specific statutory filings (e.g., MCA/ROC and stock-exchange shareholding disclosures).
