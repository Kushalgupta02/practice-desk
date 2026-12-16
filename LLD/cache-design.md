# Cache Design & Invalidation (`backend/app/retrieval/cache.py`)

## 1. Cache Key Composition

Each search or chat request computes a SHA-256 `cache_key` from:

```json
{
  "kind": "chat | search:{top_k}",
  "firm_id": "<uuid>",
  "client_workspace_id": "<uuid>",
  "document_scope": "<document_id> | ALL_READY",
  "normalized_query": "<lowercased whitespace-collapsed query>",
  "index_version": 4,
  "config_version": "hybrid-bm25-bge-small-v1",
  "llm_provider": "none | gemini | openai"
}
```

## 2. Two-Tier Storage & Bounds

- **L1 (Redis)**: `practicedesk:qcache:{firm_id}:{workspace_id}:{cache_key}` with `SETEX` TTL (`CACHE_TTL_SECONDS = 300s`).
- **L2 (PostgreSQL `query_cache`)**: Persistent bounded table (`CACHE_MAX_ENTRIES = 500`, FIFO eviction of expired/oldest rows) tracking `hit_count` and `expires_at`.
- Every `/search` and `/chat` response exposes `cache_status` (`HIT`, `MISS`, or `BYPASS`), `cache_key`, `index_version`, and `latency_ms` so reviewers can observe reuse directly.

## 3. Guaranteed Freshness & Invalidation

1. **Tenant Switching**: `firm_id` and `client_workspace_id` are mandatory in both the key hash and DB lookup filters; Firm A can never read Firm B's cache, and Juniper can never read Meridian's cache.
2. **Document Readiness / Index Mutation**: Whenever any document in a workspace reaches `READY`, `pipeline_runner.py` atomically increments `client_workspaces.index_version` in the same DB commit. Subsequent queries read the new `index_version`, generating a new `cache_key` and forcing a fresh computation (`CACHE MISS`) — stale pre-upload answers are never returned.
3. **Filter or Model Change**: Changing `document_id`, `top_k`, `RETRIEVAL_CONFIG_VERSION`, or `LLM_PROVIDER` produces a distinct `cache_key`.
4. **Explicit Bypass**: Passing `bypass_cache: true` skips cache lookup and write (`cache_status = "BYPASS"`).
