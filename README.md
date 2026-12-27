# Tomato AI Platform

Internal AI Platform & OpenAI-compatible LLM Gateway for Tomato's 40 product teams: multi-provider routing, automatic fallbacks & circuit breakers, per-team ₹/token budgets, per-key RPM limits, semantic cache, PII/topic/schema guardrails, prompt registry, eval runner, async observability, a refund-resolution reference agent, and an MCP server.

## Quickstart (Local)

### 1. Configure Environment
```bash
cp .env.example .env
# Add at least 2 real provider API keys (e.g. GROQ_API_KEY and GEMINI_API_KEY)
```

### 2. Run Backend (Gateway + Control Plane + Trace Worker + Refund Agent)
```bash
python -m venv .venv
# Windows:
.\.venv\Scripts\activate
pip install -r requirements.txt
uvicorn app:app --reload --port 8000
```

### 3. Run Frontend (Admin & Observability UI)
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173` (or `http://localhost:8000` when `frontend/dist` is built).

## Demo Test Keys (Seeded Automatically)
- **Customer Support Team** (`best_quality`, ₹500 budget): `tmt_demo_support_2026`
- **Growth & Search Team** (`cheapest`, ₹300 budget): `tmt_demo_growth_2026`

## Automated Test Hooks (`ENABLE_EVAL_HOOKS=true`)
- `POST /api/eval/team` — optional `{"rpm", "budget_inr", "blocked_topics"}` -> returns `{"api_key"}`
- `GET /api/eval/providers` -> returns `{"providers": ["groq", "gemini", ...]}`
- `POST /v1/chat/completions` — supports `model: "auto"`, `stream: true`, `tools`, and `X-Tomato-Chaos: fail-provider=<name>`

## Feature Status
| Area | Status | Notes |
|---|---|---|
| M1 Gateway (SSE + Tools + Multi-provider) | Done | Groq, Gemini, OpenAI, OpenRouter |
| M2 Routing, Fallback & Circuit Breaker | Done | `cheapest`, `fastest`, `best_quality`, `X-Tomato-Chaos` |
| M3 Budgets & Rate Limits | Done | Per-team ₹/token budgets, per-key RPM, 429s |
| M4 Semantic Cache | Done | Team-isolated, TTL, threshold, entity-ID guard |
| M5 Guardrails | Done | Phone/Email/Aadhaar/PAN + Hindi PII, topics, JSON schema repair |
| M6 Prompt Registry & Evals | Done | Versioning, zero-deploy promotion, v1 vs v2 evals |
| M7 Async Observability | Done | Queue -> Trace Worker -> p50/p95/spend dashboard |
| M8 Refund-Resolution Agent | Done | Mock orders DB + tool calls strictly via gateway |
| G1 Admin UI | Done | React + Tailwind control plane & playground |
| G2 Load Test (50 concurrent streams) | Done | See `scripts/load_test.py` & numbers below |
| G3 Shadow Traffic | Done | Async shadow model comparison |
| Bonus: MCP Server, A/B Routing, Hindi PII | Done | `services/mcp_server/server.py` + `/api/mcp/call` |

## Tests & Load Test
```bash
pytest tests/test_platform.py -v
python scripts/load_test.py
```

**G2 Load Test Results (50 Concurrent SSE Streams, `scripts/load_test.py`):**
- **Requests**: 50 / 50 `200 OK` (Wall time: `1.19s`)
- **Gateway Overhead p50**: `3.58 ms`
- **Gateway Overhead p95**: `6.45 ms` (Target: `< 50 ms`)

## AI Usage Log
- Built with assistance from Antigravity AI coding assistant for architecture scaffolding, FastAPI/React implementation, and test generation. All routing, circuit breaker, guardrail, and test behaviors were verified locally.
