# Tomato AI Platform — Architecture & Design Trade-offs

## System Diagram

```mermaid
flowchart LR
    Client["Product Teams / Refund Agent / Eval Tests"] -->|POST /v1/chat/completions| GW["Gateway (FastAPI Data Plane)"]
    GW -->|Auth + RPM| Redis["Redis / In-Memory Sliding Window"]
    GW -->|Budget + Cache Lookup| DB[("PostgreSQL / SQLite")]
    GW -->|PII Redact + Topic Block| Guard["Guardrails Engine"]
    GW -->|Route + Retry + Circuit Breaker| Providers["Groq / Gemini / OpenAI / OpenRouter"]
    GW -.->|Async Fire-and-Forget| Queue["Redis Streams / Async Queue"]
    Queue --> Worker["Async Trace Worker"]
    Worker --> DB
    Admin["React Admin & Observability UI"] --> CP["Control Plane APIs"]
    CP --> DB
    EvalRunner["Background Eval Runner"] --> Providers
    MCP["MCP Server (FastMCP)"] --> DB
```

## Data Model

- **teams**: `id`, `name`, `routing_policy` (`cheapest`, `fastest`, `best_quality`, `ab_test`), `budget_inr`, `spent_inr`, `token_budget`, `tokens_used`, `blocked_topics` (JSON), `pii_redaction_enabled`, `semantic_cache_enabled`, `cache_similarity_threshold`, `cache_ttl_seconds`, `shadow_model`.
- **api_keys**: `id`, `team_id` (FK), `key_prefix`, `key_hash` (SHA-256), `label`, `rpm_limit`, `is_active`.
- **prompt_templates & prompt_versions**: versioned `system_prompt`, `user_template` (`{{var}}`), `active_version` (zero-deploy promotion).
- **eval_datasets & eval_runs**: benchmark cases and per-(prompt_version, model) accuracy, latency, and cost comparisons.
- **traces**: `request_id`, `team_id`, `provider`, `resolved_model`, `status_code`, `prompt_tokens`, `completion_tokens`, `cost_inr`, `latency_ms`, `gateway_overhead_ms`, `cache_hit`, `fallback_used`, `guardrail_action`, `redacted_prompt_preview`, `shadow_model`, `shadow_match`.
- **semantic_cache_entries**: `team_id`, `prompt_hash`, `embedding` (256-dim normalized vector), `request_signature`, `response_json`, `expires_at`.
- **mock_orders**: order records for the Tomato Refund-Resolution Agent.

## Walkthrough Deep-Dive Answers

### 1. Where the hot path ends
- **Non-streaming**: The hot path ends immediately after receiving the provider response (and running optional JSON-schema validation/repair) and preparing the `JSONResponse`. Usage accounting (`_record_usage_async`), trace emission (`_emit_trace` to Redis Streams / in-memory queue), and shadow traffic (`_run_shadow_call`) are scheduled via `asyncio.create_task` and never block the HTTP response.
- **Streaming (SSE)**: The hot path ends the instant the final SSE chunk (`data: [DONE]`) is yielded from `sse_generator()`. Token accounting and trace queue push happen asynchronously after the stream closes.

### 2. How the circuit breaker opens and closes
- Implemented per-provider in `services/gateway/circuit_breaker.py` (`CLOSED` -> `OPEN` -> `HALF_OPEN` -> `CLOSED`):
  - **CLOSED -> OPEN**: After `CIRCUIT_BREAKER_FAILURE_THRESHOLD` (default `3`) consecutive retryable failures (`429`, `5xx`, timeout, or `X-Tomato-Chaos`), the breaker transitions to `OPEN` and records `opened_at`. Subsequent requests skip that provider immediately with zero wasted timeout latency.
  - **OPEN -> HALF_OPEN**: Once `CIRCUIT_BREAKER_COOLDOWN_S` (default `30s`) elapses, the next request transitions the breaker to `HALF_OPEN` and sends a single probe request.
  - **HALF_OPEN -> CLOSED / OPEN**: If the probe succeeds, `consecutive_failures` resets to `0` and the breaker closes (`CLOSED`). If the probe fails, it immediately re-opens (`OPEN`) for another cooldown window.

### 3. How we stop the semantic cache from serving a wrong answer
1. **Strict Team Isolation**: Queries filter by `team_id == current_team.id`.
2. **Request Signature Hashing**: We hash `tools`, `response_format`, and `blocked_topics` into `request_signature`; a cache entry only matches if the signature is identical.
3. **Entity & Number Guard**: We extract order IDs and numeric literals (e.g. `ORD-1001` vs `ORD-1002`) from the prompt and require an exact set match (`query_ids == cached_ids`), preventing high-similarity false positives across different orders.
4. **Temperature & Tool-Turn Guard**: Requests with `temperature > 0.4` or `role == "tool"` continuations bypass the cache.
5. **TTL & Similarity Threshold**: Entries past `expires_at` are ignored, and cosine similarity must meet `team.cache_similarity_threshold` (default `0.90`).

### 4. What breaks first at 10x traffic (and how we scale it)
- **What breaks first**:
  1. **Semantic cache linear scan in SQLite/Postgres**: Currently `lookup_semantic_cache` loads up to 100 entries per team and computes cosine similarity in Python. At 10x traffic, DB read contention and O(N) vector scan latency grow. **Fix**: Move semantic cache vectors to `pgvector` (IVFFlat/HNSW index) or `Qdrant` + Redis hot-key cache.
  2. **SQLite write lock**: Single-writer SQLite locks under concurrent trace/usage writes. **Fix**: Use PostgreSQL with `asyncpg` connection pooling (already configured in `docker-compose.yml`) and batch trace inserts in `trace_worker`.
  3. **In-process circuit breaker state**: Across multiple gateway replicas, circuit breaker state would diverge. **Fix**: Store breaker counters/state in Redis with atomic `INCR`/`EXPIRE`.
