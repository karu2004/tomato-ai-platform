import asyncio
import logging
from shared.db import get_session_factory
from shared.models import Trace
from shared.redis_client import get_queue_client

logger = logging.getLogger("tomato.trace_worker")


async def run_trace_worker(stop_event: asyncio.Event) -> None:
    """Continuously drain trace events from queue (Redis Streams or memory) and persist to Trace store."""
    queue = get_queue_client()
    factory = get_session_factory()

    while not stop_event.is_set():
        event = await queue.pop_trace(timeout_s=0.3)
        if event is None:
            continue
        try:
            async with factory() as session:
                trace = Trace(
                    request_id=event.get("request_id", ""),
                    team_id=event.get("team_id", ""),
                    team_name=event.get("team_name", ""),
                    api_key_id=event.get("api_key_id", ""),
                    route=event.get("route", "/v1/chat/completions"),
                    policy=event.get("policy", "cheapest"),
                    requested_model=event.get("requested_model", "auto"),
                    resolved_model=event.get("resolved_model", ""),
                    provider=event.get("provider", ""),
                    status_code=int(event.get("status_code", 200)),
                    prompt_tokens=int(event.get("prompt_tokens", 0)),
                    completion_tokens=int(event.get("completion_tokens", 0)),
                    total_tokens=int(event.get("total_tokens", 0)),
                    cost_inr=float(event.get("cost_inr", 0.0)),
                    latency_ms=float(event.get("latency_ms", 0.0)),
                    provider_latency_ms=float(event.get("provider_latency_ms", 0.0)),
                    gateway_overhead_ms=float(event.get("gateway_overhead_ms", 0.0)),
                    cache_hit=bool(event.get("cache_hit", False)),
                    fallback_used=bool(event.get("fallback_used", False)),
                    fallback_from=event.get("fallback_from"),
                    guardrail_action=event.get("guardrail_action", "none"),
                    ab_variant=event.get("ab_variant"),
                    shadow_model=event.get("shadow_model"),
                    shadow_latency_ms=event.get("shadow_latency_ms"),
                    shadow_match=event.get("shadow_match"),
                    redacted_prompt_preview=event.get("redacted_prompt_preview", ""),
                    error_message=event.get("error_message"),
                )
                session.add(trace)
                await session.commit()
        except Exception as exc:
            logger.warning("Failed to persist trace event: %s", exc)
