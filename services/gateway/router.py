import asyncio
import json
import random
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from services.gateway.circuit_breaker import get_circuit_breaker_registry
from services.gateway.guardrails import (
    check_blocked_topics,
    redact_messages,
    redact_pii,
    validate_json_output,
)
from services.gateway.provider_client import (
    ProviderError,
    call_provider_completion,
    stream_provider_completion,
)
from services.gateway.router_policy import resolve_candidate_routes
from services.gateway.semantic_cache import (
    lookup_semantic_cache,
    store_semantic_cache,
)
from shared.db import get_db, get_session_factory
from shared.models import ApiKey, Team
from shared.providers_catalog import calculate_cost_inr, get_enabled_providers
from shared.redis_client import get_queue_client
from shared.security import hash_api_key

router = APIRouter()


def _parse_chaos_header(chaos_header: str | None) -> str | None:
    if not chaos_header:
        return None
    for part in chaos_header.split(","):
        part = part.strip()
        if part.startswith("fail-provider="):
            return part.split("=", 1)[1].strip()
    return None


async def _authenticate(authorization: str | None, db: AsyncSession) -> tuple[ApiKey, Team]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization: Bearer token")
    raw_key = authorization.split(" ", 1)[1].strip()
    key_hash = hash_api_key(raw_key)
    res = await db.execute(
        select(ApiKey).where(ApiKey.key_hash == key_hash, ApiKey.is_active == True)  # noqa: E712
    )
    api_key = res.scalar_one_or_none()
    if not api_key:
        raise HTTPException(status_code=401, detail="Invalid or revoked API key")
    team = await db.get(Team, api_key.team_id)
    if not team:
        raise HTTPException(status_code=401, detail="Team not found for API key")
    return api_key, team


def _preview_prompt(messages: list[dict[str, Any]]) -> str:
    for m in reversed(messages):
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            clean, _ = redact_pii(m["content"])
            return clean[:200]
    return ""


async def _emit_trace(event: dict[str, Any]) -> None:
    await get_queue_client().push_trace(event)


async def _record_usage_async(team_id: str, tokens: int, cost_inr: float) -> None:
    if tokens <= 0 and cost_inr <= 0:
        return
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(
            update(Team)
            .where(Team.id == team_id)
            .values(
                tokens_used=Team.tokens_used + tokens,
                spent_inr=Team.spent_inr + cost_inr,
            )
        )
        await session.commit()


async def _run_shadow_call(
    request_id: str,
    team_id: str,
    team_name: str,
    shadow_model: str,
    payload: dict[str, Any],
    primary_content: str,
) -> None:
    routes, _ = resolve_candidate_routes(shadow_model, "cheapest")
    if not routes:
        return
    provider, model = routes[0]
    t0 = time.perf_counter()
    try:
        resp = await call_provider_completion(provider, model, payload)
        shadow_lat = (time.perf_counter() - t0) * 1000.0
        shadow_content = resp["choices"][0]["message"].get("content") or ""
        match = shadow_content.strip().lower()[:60] == primary_content.strip().lower()[:60]
        await _emit_trace({
            "request_id": f"{request_id}-shadow",
            "team_id": team_id,
            "team_name": team_name,
            "route": "/v1/chat/completions#shadow",
            "policy": "shadow",
            "requested_model": shadow_model,
            "resolved_model": model,
            "provider": provider,
            "status_code": 200,
            "prompt_tokens": resp.get("usage", {}).get("prompt_tokens", 0),
            "completion_tokens": resp.get("usage", {}).get("completion_tokens", 0),
            "total_tokens": resp.get("usage", {}).get("total_tokens", 0),
            "cost_inr": calculate_cost_inr(
                provider,
                resp.get("usage", {}).get("prompt_tokens", 0),
                resp.get("usage", {}).get("completion_tokens", 0),
            ),
            "latency_ms": shadow_lat,
            "provider_latency_ms": shadow_lat,
            "gateway_overhead_ms": 0.0,
            "shadow_model": shadow_model,
            "shadow_latency_ms": shadow_lat,
            "shadow_match": match,
            "redacted_prompt_preview": "[SHADOW]",
        })
    except Exception:
        pass


@router.post("/v1/chat/completions")
async def chat_completions(
    request: Request,
    authorization: str | None = Header(default=None),
    x_tomato_chaos: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    req_start = time.perf_counter()
    request_id = f"req_{uuid.uuid4().hex[:16]}"
    api_key, team = await _authenticate(authorization, db)

    # 1. Per-key RPM Rate Limit
    queue = get_queue_client()
    allowed, current_rpm, retry_after = await queue.check_rate_limit(api_key.id, api_key.rpm_limit)
    if not allowed:
        await _emit_trace({
            "request_id": request_id,
            "team_id": team.id,
            "team_name": team.name,
            "api_key_id": api_key.id,
            "policy": team.routing_policy,
            "status_code": 429,
            "error_message": f"Rate limit exceeded ({current_rpm}/{api_key.rpm_limit} RPM)",
            "latency_ms": (time.perf_counter() - req_start) * 1000.0,
        })
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(retry_after)},
            content={
                "error": {
                    "message": f"Rate limit exceeded: {api_key.rpm_limit} requests per minute.",
                    "type": "rate_limit_exceeded",
                    "code": 429,
                }
            },
        )

    # 2. Per-team ₹ & Token Budget Check
    if team.spent_inr >= team.budget_inr or team.tokens_used >= team.token_budget:
        await _emit_trace({
            "request_id": request_id,
            "team_id": team.id,
            "team_name": team.name,
            "api_key_id": api_key.id,
            "policy": team.routing_policy,
            "status_code": 429,
            "error_message": f"Team budget exceeded (spent ₹{team.spent_inr:.2f} / ₹{team.budget_inr:.2f})",
            "latency_ms": (time.perf_counter() - req_start) * 1000.0,
        })
        return JSONResponse(
            status_code=429,
            content={
                "error": {
                    "message": f"Team budget exceeded (spent ₹{team.spent_inr:.2f} of ₹{team.budget_inr:.2f}).",
                    "type": "budget_exceeded",
                    "code": 429,
                }
            },
        )

    body: dict[str, Any] = await request.json()
    messages: list[dict[str, Any]] = body.get("messages", [])
    requested_model: str = body.get("model", "auto")
    stream: bool = bool(body.get("stream", False))
    response_format = body.get("response_format")

    # 3. Input Guardrails: Blocked Topics + PII Redaction
    matched_topic = check_blocked_topics(messages, team.blocked_topics or [])
    if matched_topic:
        await _emit_trace({
            "request_id": request_id,
            "team_id": team.id,
            "team_name": team.name,
            "api_key_id": api_key.id,
            "policy": team.routing_policy,
            "requested_model": requested_model,
            "status_code": 403,
            "guardrail_action": "topic_blocked",
            "redacted_prompt_preview": _preview_prompt(messages),
            "error_message": f"Blocked topic policy triggered: {matched_topic}",
            "latency_ms": (time.perf_counter() - req_start) * 1000.0,
        })
        return JSONResponse(
            status_code=403,
            content={
                "error": {
                    "message": f"Request blocked by team policy (topic: {matched_topic}).",
                    "type": "guardrail_blocked_topic",
                    "code": 403,
                }
            },
        )

    guardrail_action = "none"
    if team.pii_redaction_enabled:
        messages, pii_redacted = redact_messages(messages)
        if pii_redacted:
            guardrail_action = "pii_redacted"
    clean_body = dict(body)
    clean_body["messages"] = messages
    prompt_preview = _preview_prompt(messages)

    # 4. Semantic Cache Lookup (isolated per team)
    cached_resp, prompt_hash, embedding, req_sig = await lookup_semantic_cache(
        db, team, messages, clean_body
    )
    if cached_resp is not None:
        total_ms = (time.perf_counter() - req_start) * 1000.0
        await _emit_trace({
            "request_id": request_id,
            "team_id": team.id,
            "team_name": team.name,
            "api_key_id": api_key.id,
            "policy": team.routing_policy,
            "requested_model": requested_model,
            "resolved_model": cached_resp.get("model", "cached"),
            "provider": "semantic_cache",
            "status_code": 200,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cost_inr": 0.0,
            "latency_ms": total_ms,
            "provider_latency_ms": 0.0,
            "gateway_overhead_ms": total_ms,
            "cache_hit": True,
            "guardrail_action": guardrail_action,
            "redacted_prompt_preview": prompt_preview,
        })
        if stream:
            async def _cached_sse():
                content = cached_resp["choices"][0]["message"].get("content") or ""
                chunk = {
                    "id": cached_resp.get("id", f"chatcmpl-{request_id}"),
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": cached_resp.get("model", "cached"),
                    "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": "stop"}],
                }
                yield f"data: {json.dumps(chunk)}\n\n".encode("utf-8")
                yield b"data: [DONE]\n\n"

            return StreamingResponse(_cached_sse(), media_type="text/event-stream")
        return JSONResponse(content=cached_resp)

    # 5. Routing + Chaos + Retries + Circuit Breaker
    chaos_fail_provider = _parse_chaos_header(x_tomato_chaos)
    candidates, ab_variant = resolve_candidate_routes(requested_model, team.routing_policy)
    if not candidates:
        raise HTTPException(
            status_code=503,
            detail=f"No LLM providers configured. Enabled providers: {get_enabled_providers()}",
        )

    cb = get_circuit_breaker_registry()
    healthy_candidates = [(p, m) for (p, m) in candidates if cb.allow_request(p)]
    if not healthy_candidates:
        # All circuits open: probe the first non-chaos candidate
        healthy_candidates = [c for c in candidates if c[0] != chaos_fail_provider] or candidates

    # Streaming hot path
    if stream:
        return await _handle_streaming_request(
            request_id=request_id,
            req_start=req_start,
            team=team,
            api_key=api_key,
            requested_model=requested_model,
            clean_body=clean_body,
            candidates=healthy_candidates,
            chaos_fail_provider=chaos_fail_provider,
            guardrail_action=guardrail_action,
            ab_variant=ab_variant,
            prompt_preview=prompt_preview,
        )

    # Non-streaming hot path with retries, backoff, fallback & JSON schema repair
    last_error: Exception | None = None
    fallback_used = False
    fallback_from: str | None = None
    provider_latency_ms = 0.0
    chosen_provider = ""
    chosen_model = ""
    resp_json: dict[str, Any] | None = None

    for idx, (provider, model) in enumerate(healthy_candidates):
        if idx > 0:
            fallback_used = True
            if fallback_from is None:
                fallback_from = healthy_candidates[0][0]

        max_attempts = 1 if (chaos_fail_provider and chaos_fail_provider.lower() == provider.lower()) else 2
        for attempt in range(max_attempts):
            p_start = time.perf_counter()
            try:
                resp_json = await call_provider_completion(
                    provider, model, clean_body, chaos_fail_provider=chaos_fail_provider
                )
                provider_latency_ms += (time.perf_counter() - p_start) * 1000.0
                cb.record_success(provider)
                chosen_provider = provider
                chosen_model = model
                break
            except ProviderError as exc:
                provider_latency_ms += (time.perf_counter() - p_start) * 1000.0
                last_error = exc
                cb.record_failure(provider)
                if not exc.retryable:
                    break
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(0.08 * (2**attempt) + random.uniform(0, 0.03))
        if resp_json is not None:
            break

    if resp_json is None:
        total_ms = (time.perf_counter() - req_start) * 1000.0
        await _emit_trace({
            "request_id": request_id,
            "team_id": team.id,
            "team_name": team.name,
            "api_key_id": api_key.id,
            "policy": team.routing_policy,
            "requested_model": requested_model,
            "status_code": 502,
            "latency_ms": total_ms,
            "provider_latency_ms": provider_latency_ms,
            "gateway_overhead_ms": max(0.0, total_ms - provider_latency_ms),
            "fallback_used": fallback_used,
            "fallback_from": fallback_from,
            "guardrail_action": guardrail_action,
            "redacted_prompt_preview": prompt_preview,
            "error_message": str(last_error),
        })
        raise HTTPException(status_code=502, detail=f"All providers failed: {last_error}")

    # 6. Output Guardrails: JSON Schema Validation + 1 Automatic Repair Retry
    choice_msg = resp_json.get("choices", [{}])[0].get("message", {})
    content_text = choice_msg.get("content")
    if isinstance(content_text, str) and response_format:
        valid, err_msg = validate_json_output(content_text, response_format)
        if not valid:
            repair_body = dict(clean_body)
            repair_body["messages"] = list(messages) + [
                {"role": "assistant", "content": content_text},
                {
                    "role": "user",
                    "content": f"Your previous output failed JSON validation ({err_msg}). Return ONLY valid JSON matching the requested schema.",
                },
            ]
            try:
                p_start = time.perf_counter()
                repaired = await call_provider_completion(chosen_provider, chosen_model, repair_body)
                provider_latency_ms += (time.perf_counter() - p_start) * 1000.0
                resp_json = repaired
                guardrail_action = "schema_repaired"
            except Exception:
                pass

    # 7. Accounting, Semantic Cache Store & Async Trace (post-hot-path)
    usage = resp_json.get("usage") or {}
    pt = int(usage.get("prompt_tokens", 0))
    ct = int(usage.get("completion_tokens", 0))
    tt = int(usage.get("total_tokens", pt + ct))
    cost_inr = calculate_cost_inr(chosen_provider, pt, ct)

    await store_semantic_cache(
        db, team, messages, prompt_hash, embedding, req_sig, resp_json, chosen_provider, chosen_model
    )

    total_ms = (time.perf_counter() - req_start) * 1000.0
    overhead_ms = max(0.0, total_ms - provider_latency_ms)

    asyncio.create_task(_record_usage_async(team.id, tt, cost_inr))
    asyncio.create_task(
        _emit_trace({
            "request_id": request_id,
            "team_id": team.id,
            "team_name": team.name,
            "api_key_id": api_key.id,
            "policy": team.routing_policy,
            "requested_model": requested_model,
            "resolved_model": chosen_model,
            "provider": chosen_provider,
            "status_code": 200,
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "total_tokens": tt,
            "cost_inr": cost_inr,
            "latency_ms": total_ms,
            "provider_latency_ms": provider_latency_ms,
            "gateway_overhead_ms": overhead_ms,
            "cache_hit": False,
            "fallback_used": fallback_used,
            "fallback_from": fallback_from,
            "guardrail_action": guardrail_action,
            "ab_variant": ab_variant,
            "redacted_prompt_preview": prompt_preview,
        })
    )

    if team.shadow_model and isinstance(content_text, str):
        asyncio.create_task(
            _run_shadow_call(request_id, team.id, team.name, team.shadow_model, clean_body, content_text)
        )

    return JSONResponse(
        content=resp_json,
        headers={
            "X-Tomato-Provider": chosen_provider,
            "X-Tomato-Model": chosen_model,
            "X-Tomato-Fallback": str(fallback_used).lower(),
            "X-Tomato-Cache": "miss",
        },
    )


async def _handle_streaming_request(
    request_id: str,
    req_start: float,
    team: Team,
    api_key: ApiKey,
    requested_model: str,
    clean_body: dict[str, Any],
    candidates: list[tuple[str, str]],
    chaos_fail_provider: str | None,
    guardrail_action: str,
    ab_variant: str | None,
    prompt_preview: str,
) -> StreamingResponse:
    cb = get_circuit_breaker_registry()
    pre_stream_overhead_ms = (time.perf_counter() - req_start) * 1000.0

    # Find first working stream generator (pre-flight check handles chaos & immediate 429/5xx fallback)
    chosen_provider = ""
    chosen_model = ""
    fallback_used = False
    fallback_from: str | None = None
    first_chunk: bytes | None = None
    active_gen = None
    last_err: Exception | None = None

    for idx, (provider, model) in enumerate(candidates):
        if idx > 0:
            fallback_used = True
            if fallback_from is None:
                fallback_from = candidates[0][0]
        try:
            gen = stream_provider_completion(
                provider, model, clean_body, chaos_fail_provider=chaos_fail_provider
            )
            first_chunk = await gen.__anext__()
            active_gen = gen
            chosen_provider = provider
            chosen_model = model
            cb.record_success(provider)
            break
        except StopAsyncIteration:
            cb.record_success(provider)
            chosen_provider = provider
            chosen_model = model
            active_gen = gen
            break
        except ProviderError as exc:
            last_err = exc
            cb.record_failure(provider)
            continue

    if active_gen is None:
        raise HTTPException(status_code=502, detail=f"All streaming providers failed: {last_err}")

    async def sse_generator():
        prompt_tokens = 0
        completion_tokens = 0
        p_start = time.perf_counter()
        chunks_yielded = 0

        def _inspect_usage(raw_bytes: bytes):
            nonlocal prompt_tokens, completion_tokens
            text = raw_bytes.decode("utf-8", errors="ignore")
            for line in text.splitlines():
                if line.startswith("data: ") and "[DONE]" not in line:
                    try:
                        obj = json.loads(line[6:])
                        if "usage" in obj and isinstance(obj["usage"], dict):
                            prompt_tokens = int(obj["usage"].get("prompt_tokens", prompt_tokens))
                            completion_tokens = int(obj["usage"].get("completion_tokens", completion_tokens))
                    except Exception:
                        pass

        if first_chunk is not None:
            chunks_yielded += 1
            _inspect_usage(first_chunk)
            yield first_chunk

        async for chunk in active_gen:
            chunks_yielded += 1
            _inspect_usage(chunk)
            yield chunk

        # Hot path ends right here after final SSE chunk is yielded!
        total_ms = (time.perf_counter() - req_start) * 1000.0
        provider_ms = (time.perf_counter() - p_start) * 1000.0
        if prompt_tokens == 0 and completion_tokens == 0:
            completion_tokens = max(1, chunks_yielded)
            prompt_tokens = max(10, len(prompt_preview.split()) * 2)
        total_tokens = prompt_tokens + completion_tokens
        cost_inr = calculate_cost_inr(chosen_provider, prompt_tokens, completion_tokens)

        asyncio.create_task(_record_usage_async(team.id, total_tokens, cost_inr))
        asyncio.create_task(
            _emit_trace({
                "request_id": request_id,
                "team_id": team.id,
                "team_name": team.name,
                "api_key_id": api_key.id,
                "policy": team.routing_policy,
                "requested_model": requested_model,
                "resolved_model": chosen_model,
                "provider": chosen_provider,
                "status_code": 200,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
                "cost_inr": cost_inr,
                "latency_ms": total_ms,
                "provider_latency_ms": provider_ms,
                "gateway_overhead_ms": pre_stream_overhead_ms,
                "cache_hit": False,
                "fallback_used": fallback_used,
                "fallback_from": fallback_from,
                "guardrail_action": guardrail_action,
                "ab_variant": ab_variant,
                "redacted_prompt_preview": prompt_preview,
            })
        )

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers={
            "X-Tomato-Provider": chosen_provider,
            "X-Tomato-Model": chosen_model,
            "X-Tomato-Fallback": str(fallback_used).lower(),
            "X-Tomato-Overhead-Ms": f"{pre_stream_overhead_ms:.2f}",
        },
    )
