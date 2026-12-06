# OwnGraph Read-Only API Specification (`v0.3.1`)

Implemented in [`app.py`](file:///d:/OwnGraphs/src/owngraph/api/app.py) and [`schemas.py`](file:///d:/OwnGraphs/src/owngraph/api/schemas.py).

- **Read-Only Guarantee:** Only `GET` routes are exposed; `POST`/`PUT`/`PATCH`/`DELETE` return `405 Method Not Allowed`.
- **Error Format:** `{"error": {"code": "<CODE>", "message": "<SAFE_MESSAGE>"}}` (no credentials, stack traces, or internal file paths exposed). Client query validation failures raise `InvalidQueryError` (`422 VALIDATION_ERROR`), while unexpected internal errors—including internal `ValueError` bugs—return HTTP `500 INTERNAL_SERVER_ERROR` without masking programming defects.
- **CORS:** Restricted to configured development origins (`OWNGRAPH_CORS_ORIGINS`, default `http://localhost:3000,http://127.0.0.1:3000`) with `allow_methods=["GET"]`.

## Endpoints

1. **`GET /health`**
   - Executes real Neo4j connectivity verification (`RETURN 1 AS ok`).
   - Returns `200` `{"status": "ok", "database": "connected", "detail": null}` when healthy, or `503` `{"status": "degraded", "database": "unavailable", "detail": "Neo4j database service is unavailable."}` when unreachable.
2. **`GET /api/v1/stats`**
   - Returns node counts by label, corporate relationship counts by type, and metadata link counts separately.
3. **`GET /api/v1/entities/search?q=...`**
   - Query params: `q` (1..200 chars, NFKC-normalized & whitespace-trimmed; ASCII/Unicode whitespace-only queries return HTTP `422`), `jurisdiction` (optional), `entity_type` (optional), `limit` (1..100, default 20), `offset` (0..10000, default 0).
   - **Pagination-Independent Ambiguity:** Computed over the complete matched candidate set prior to slicing:
     - `UNIQUE_EXACT_IDENTIFIER` (`ambiguous: false`)
     - `MULTIPLE_EXACT_IDENTIFIER_MATCHES` (`ambiguous: true`)
     - `UNIQUE_EXACT_NAME_OR_ALIAS` (`ambiguous: false`)
     - `MULTIPLE_EXACT_NAME_OR_ALIAS_MATCHES` (`ambiguous: true`)
     - `BROAD_PARTIAL_MATCHES` (`ambiguous: false`, broad search results without exact name collision)
     - `NO_MATCHES` (`ambiguous: false`)
4. **`GET /api/v1/entities/{entity_id}`**
   - Returns full `EntityProfileResponse` including identifiers, aliases, and isolated `reporting_exceptions` (`404` if not found).
5. **`GET /api/v1/entities/{entity_id}/relationships`**
   - Query params: `relationship_type` (optional `RelationshipType` enum), `direction` (`all` | `outgoing` | `incoming`), `limit` (1..100, default 50), `offset` (0..10000).
   - Preserves relationship direction, status, verification status, freshness (`retrieval_timestamp`), and displays null ownership percentages as `"unknown"`.
6. **`GET /api/v1/entities/{entity_id}/graph?depth=1`**
   - Query params: `depth` (`1` or `2`), `max_nodes` (1..200, default 100), `max_edges` (1..500, default 200).
   - Uses deterministic hop-by-hop bounded expansion with query timeouts (`10s`) excluding provenance/metadata/exception nodes. Always preserves the root entity (`max_nodes=1` returns `[root]`, `edges=[]`) and ensures every edge has both endpoints in `nodes`. Includes `truncated`, `nodes_truncated`, and `edges_truncated` flags.
7. **`GET /api/v1/relationships/{relationship_id}/evidence`**
   - Returns the corporate edge, immutable `RelationshipObservation` history, and linked `SourceEvidence` records (`404` if not found).
