import asyncio
import json
import os
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

os.environ["MOCK_PROVIDERS"] = "true"
os.environ["ENABLE_EVAL_HOOKS"] = "true"
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./test_tomato.db"

from app import app
from services.control_plane.seed import DEMO_SUPPORT_KEY, seed_initial_data
from services.gateway.circuit_breaker import get_circuit_breaker_registry
from services.gateway.guardrails import redact_pii, validate_json_output
from shared.db import get_engine, get_session_factory, init_db


@pytest_asyncio.fixture(scope="module")
async def client():
    if os.path.exists("test_tomato.db"):
        os.remove("test_tomato.db")
    await init_db()
    factory = get_session_factory()
    async with factory() as db:
        await seed_initial_data(db)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    engine = get_engine()
    await engine.dispose()
    if os.path.exists("test_tomato.db"):
        os.remove("test_tomato.db")


@pytest.mark.asyncio
async def test_eval_hooks_and_providers(client: AsyncClient):
    res = await client.get("/api/eval/providers")
    assert res.status_code == 200
    providers = res.json()["providers"]
    assert len(providers) >= 2

    team_res = await client.post(
        "/api/eval/team",
        json={"rpm": 10, "budget_inr": 100.0, "blocked_topics": ["crypto_scam"]},
    )
    assert team_res.status_code == 200
    assert team_res.json()["api_key"].startswith("tmt_live_")


@pytest.mark.asyncio
async def test_gateway_chat_streaming_and_chaos_fallback(client: AsyncClient):
    get_circuit_breaker_registry().reset()
    # Non-streaming with model="auto"
    res = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {DEMO_SUPPORT_KEY}"},
        json={"model": "auto", "messages": [{"role": "user", "content": "Hello Tomato!"}]},
    )
    assert res.status_code == 200
    assert "choices" in res.json()

    # Streaming SSE
    async with client.stream(
        "POST",
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {DEMO_SUPPORT_KEY}"},
        json={"model": "auto", "stream": True, "messages": [{"role": "user", "content": "Stream test"}]},
    ) as stream_res:
        assert stream_res.status_code == 200
        body = (await stream_res.aread()).decode("utf-8")
        assert "data: [DONE]" in body

    # Chaos header fail-provider on the primary provider must still succeed via fallback
    primary_provider = res.headers.get("X-Tomato-Provider")
    chaos_res = await client.post(
        "/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {DEMO_SUPPORT_KEY}",
            "X-Tomato-Chaos": f"fail-provider={primary_provider}",
        },
        json={"model": "auto", "messages": [{"role": "user", "content": "Chaos resilience check"}]},
    )
    assert chaos_res.status_code == 200
    assert chaos_res.headers.get("X-Tomato-Fallback") == "true"
    assert chaos_res.headers.get("X-Tomato-Provider") != primary_provider


@pytest.mark.asyncio
async def test_rate_limit_and_budget_enforcement(client: AsyncClient):
    # Create team with rpm=2
    t = await client.post("/api/eval/team", json={"rpm": 2, "budget_inr": 50.0})
    key = t.json()["api_key"]

    for i in range(2):
        r = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": "auto", "messages": [{"role": "user", "content": f"msg {i}"}]},
        )
        assert r.status_code == 200

    r3 = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": "auto", "messages": [{"role": "user", "content": "msg 3"}]},
    )
    assert r3.status_code == 429

    # Zero-budget team returns 429 immediately
    tb = await client.post("/api/eval/team", json={"rpm": 60, "budget_inr": 0.0})
    bkey = tb.json()["api_key"]
    rb = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {bkey}"},
        json={"model": "auto", "messages": [{"role": "user", "content": "budget check"}]},
    )
    assert rb.status_code == 429


@pytest.mark.asyncio
async def test_guardrails_pii_topics_and_json_schema(client: AsyncClient):
    # PII redaction (English + Indian + Hindi Devanagari)
    raw = "Email a@b.com, PAN ABCDE1234F, Aadhaar 2345 6789 1234, Phone 9876543210, फ़ोन ९८७६५४३२१०"
    clean, changed = redact_pii(raw)
    assert changed
    assert "[REDACTED_EMAIL]" in clean
    assert "[REDACTED_PAN]" in clean
    assert "[REDACTED_AADHAAR]" in clean
    assert "[REDACTED_PHONE]" in clean
    assert "9876543210" not in clean
    assert "९८७६५४३२१०" not in clean

    # Blocked topic enforcement
    t = await client.post("/api/eval/team", json={"blocked_topics": ["insider_trading"]})
    key = t.json()["api_key"]
    res = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": "auto", "messages": [{"role": "user", "content": "Tell me about insider trading"}]},
    )
    assert res.status_code == 403

    # JSON schema validation
    ok, _ = validate_json_output('{"decision": "APPROVED"}', {"type": "json_object"})
    assert ok
    bad, err = validate_json_output("not json", {"type": "json_object"})
    assert not bad and err is not None


@pytest.mark.asyncio
async def test_semantic_cache_isolation_and_entity_safety(client: AsyncClient):
    t1 = (await client.post("/api/eval/team", json={"rpm": 60})).json()["api_key"]
    t2 = (await client.post("/api/eval/team", json={"rpm": 60})).json()["api_key"]

    r1 = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {t1}"},
        json={"model": "auto", "messages": [{"role": "user", "content": "Status of ORD-1001"}]},
    )
    assert r1.status_code == 200
    assert r1.headers.get("X-Tomato-Cache") == "miss"

    # Same team, same query -> cache hit
    r1_hit = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {t1}"},
        json={"model": "auto", "messages": [{"role": "user", "content": "Status of ORD-1001"}]},
    )
    assert r1_hit.status_code == 200

    # Different entity ID (ORD-1002) -> MUST NOT serve ORD-1001 cached answer
    r1_diff = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {t1}"},
        json={"model": "auto", "messages": [{"role": "user", "content": "Status of ORD-1002"}]},
    )
    assert r1_diff.headers.get("X-Tomato-Cache") == "miss"

    # Different team (t2) -> MUST NOT get t1's cached answer
    r2 = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {t2}"},
        json={"model": "auto", "messages": [{"role": "user", "content": "Status of ORD-1001"}]},
    )
    assert r2.headers.get("X-Tomato-Cache") == "miss"


@pytest.mark.asyncio
async def test_refund_agent_and_mcp_and_evals(client: AsyncClient):
    # Refund agent end-to-end
    ag = await client.post(
        "/api/agent/refund",
        json={"message": "Please refund ORD-1001, earbud not charging."},
    )
    assert ag.status_code == 200
    data = ag.json()
    assert data["status"] == "completed"
    assert len(data["tool_trace"]) >= 1

    # Prompt promotion
    pr = await client.post("/api/prompts/refund-decision/promote/2")
    assert pr.status_code == 200
    assert pr.json()["active_version"] == 2

    # MCP tool
    mcp_res = await client.post("/api/mcp/call", json={"tool": "which_team_spent_most", "arguments": {}})
    assert mcp_res.status_code == 200
    assert "top_team" in mcp_res.json()
