# Test Fixtures

- **Real saved responses:** Stored in `data/raw/gleif/` and `data/raw/wikidata/` (and preserved Task 001 files in `research/samples/`) and used directly by reproducible offline integration tests.
- **Synthetic edge-case fixtures:** `synthetic_edge_cases.json` contains **strictly synthetic** test payloads labelled `_synthetic: true` for testing missing endpoints, conflicting identifiers, pagination, and Wikidata qualifiers/deprecated ranks. These fixtures are excluded from all real data statistics.
