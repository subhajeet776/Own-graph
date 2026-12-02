# OwnGraph — Task 002: Data Foundation & Secondary Source Validation Report

## 1. Executive Summary

Task 002 audited Task 001 outputs, built a validated source-independent canonical data model (`src/owngraph/models/`), implemented a deterministic identity-resolution baseline (`src/owngraph/resolution/`), refactored the GLEIF pipeline (`src/owngraph/ingestion/gleif.py`) with rolling-window rate limiting and multi-evidence deduplication, and conducted a live Wikidata proof of concept (`src/owngraph/ingestion/wikidata.py`) on 5 target corporate entities.

## 2. Task 001 Audit Highlights

- **Verified exact totals:** `253` unique LEI entities, `246` unique graph relationships, `16` reporting exceptions (`262` total rows in `research/samples/relationships.csv`), `0` missing relationship endpoints, `0` invalid LEI formats, `0` child-count directionality mismatches, and `85` raw JSON payloads matching `manifest.json`.
- **Resolved discrepancies:** Separated the `16` reporting exceptions from the `246` relationships and preserved the second `SourceEvidence` observation on `335800ZJKU9GPQRE2U66 -> 335800YLT7FVL71YN622` (`DIRECT_ACCOUNTING_PARENT`) that Task 001 had dropped during flat CSV deduplication.

## 3. Identity Resolution Baseline Results

Tested via [`identity_resolution_eval.json`](file:///d:/OwnGraphs/data/processed/identity_resolution_eval.json):

1. **Mahindra & Mahindra vs. `MAHINDRA AND MAHINDRA LIMITED`:** `MATCHED` (`NORMALIZED_AMPERSAND_NAME`, score `0.90`, LEI `3358003B573EV4KB4Z02`).
2. **TCS India with constraints (`IN`, `GENERAL`) vs. Norwegian branch:** `MATCHED` to `335800ZJKU9GPQRE2U66` (`EXACT_UNICODE_NAME`, score `0.92`) while retaining `254900C9EP3HFDT6EN57` (`BRANCH`, `NO`) as a separate canonical record. Without constraints, resolution returns `AMBIGUOUS` with both candidates.
3. **Multiple unrelated similar names:** Returns `AMBIGUOUS` with all candidate scores and reasons; never silently picks one.
4. **Missing registration identifiers:** Still resolves cleanly by LEI or exact normalized name with a clear diagnostic note (`Missing registration_id on candidate`).
5. **Exact LEI match:** Resolves uniquely (`EXACT_LEI`, score `1.00`).
6. **Conflicting identifiers:** Matching LEI with mismatched `registration_id` returns `CONFLICT` with explicit mismatch details.

## 4. Wikidata Proof-of-Concept Results

Target entities queried against `https://query.wikidata.org/sparql` (`P1278`) and `https://www.wikidata.org/w/api.php` (`wbsearchentities`, `wbgetentities`):

| Entity | GLEIF LEI | Wikidata Match Method | QID(s) | Auto-Merged? | Extracted Statements & Disposition |
|---|---|---|---|---|---|
| **Tata Sons** | `335800YLT7FVL71YN622` | `NAME_SEARCH_UNCONFIRMED` (no `P1278`) | `Q2377884` | No | 0 parent/owner/subsidiary statements (`P31=Q219577` holding company, `P856=http://tata.com`) |
| **Tata Consultancy Services** | `335800ZJKU9GPQRE2U66` | `AMBIGUOUS_NAME_CANDIDATES` (no `P1278`) | `Q13227919` (+ `Q11282555`, `Q131890071`) | No | `P749` (`SUBSIDIARY_OF` → `Q331715` Tata Group, 1 ref) & `P127` (`OWNED_BY` → `Q331715` Tata Group, 1 ref) kept as `SECONDARY_REFERENCED_CANDIDATE` |
| **Reliance Industries** | `5493003UOETFYRONLG31` | `EXACT_P1278_LEI` | `Q908931` | Yes (`WIKIDATA_QID` added) | `P127` (`Q298547` Mukesh Ambani, `P31=Q5`) **excluded** as human owner; 4 `P355` subsidiaries (`Network 18`, `Reliance Industries (United States)`, `Jio Platforms`, `Indiawin Sports`) **quarantined** (`0` references) |
| **Infosys** | `335800TYLGG93MM7PR89` | `EXACT_P1278_LEI` | `Q26989` | Yes (`WIKIDATA_QID` added) | Website (`https://www.infosys.com/`) & industry (`Q1481411`) extracted; 0 parent/owner/subsidiary statements |
| **ITC** | `335800WLOU3OFWFTMP43` | `EXACT_P1278_LEI` | `Q1655008` | Yes (`WIKIDATA_QID` added) | `P749` (`Q2767170` Life Insurance Corporation of India, 0 refs) and 2 `P355` claims (`Sunrise Foods`, `Classmate Stationery`, 0 refs) **quarantined** (`0` references) |

### Key Takeaways from Wikidata POC
- **Exact LEI (`P1278`) matching is high-precision:** Even when name search for `"ITC"` missed `ITC Limited` in the top 5 hits, `P1278` matched `Q1655008` unambiguously.
- **Unreferenced statement quarantine is essential:** Without reference filtering, Wikidata would have falsely promoted `LIC` as ITC's parent organization (`P749`, 0 refs) and `Classmate Stationery` (a consumer brand) as a subsidiary (`P355`, 0 refs).
- **Group concepts vs. legal parents:** On TCS, referenced Wikidata statements point to `Tata Group` (`Q331715`), whereas GLEIF identifies the legal consolidating parent `TATA SONS PRIVATE LIMITED` (`335800YLT7FVL71YN622`). Both semantics must remain distinct in OwnGraph.
