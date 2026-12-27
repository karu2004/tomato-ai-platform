import asyncio
import json
import ssl
import time
import uuid
from typing import Any, AsyncIterator
import httpx

from shared.config import get_settings
from shared.providers_catalog import get_provider_api_key, get_provider_base_url


class ProviderError(Exception):
    def __init__(self, status_code: int, message: str, retryable: bool = True):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.retryable = retryable


_http_client: httpx.AsyncClient | None = None


def get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None:
        settings = get_settings()
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.default_request_timeout_s, connect=5.0),
            limits=httpx.Limits(max_connections=200, max_keepalive_connections=50),
            verify=ssl.create_default_context(),
        )
    return _http_client


def _mock_response(provider: str, model: str, payload: dict[str, Any]) -> dict[str, Any]:
    messages = payload.get("messages", [])
    last_user = ""
    for m in reversed(messages):
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            last_user = m["content"]
            break

    tools = payload.get("tools") or []
    has_tool_result = any(m.get("role") == "tool" for m in messages)
    response_format = payload.get("response_format") or {}

    # Simulate tool calling if tools provided and no tool result yet
    if tools and not has_tool_result:
        first_tool = tools[0]["function"]["name"]
        args = {}
        if "order" in first_tool:
            import re
            m = re.search(r"ORD-\d+", last_user, re.IGNORECASE)
            args = {"order_id": m.group(0).upper() if m else "ORD-1001"}
        return {
            "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"call_{uuid.uuid4().hex[:10]}",
                                "type": "function",
                                "function": {
                                    "name": first_tool,
                                    "arguments": json.dumps(args),
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 42, "completion_tokens": 18, "total_tokens": 60},
        }

    # Simulate JSON output if requested
    if response_format.get("type") in ("json_object", "json_schema"):
        content = json.dumps({
            "decision": "APPROVED",
            "reason": "Simulated policy-compliant JSON response",
            "provider": provider,
        })
    elif "ESCALATE" in last_user or "18500" in last_user:
        content = "High value order requires supervisor review. ESCALATE"
    elif "spoiled" in last_user.lower() or "not charging" in last_user.lower() or "ORD-1001" in last_user:
        content = f"[{provider}/{model}] Refund request verified and APPROVED."
    elif "15" in last_user or "Mangoes" in last_user:
        content = f"[{provider}/{model}] Outside return policy window. DENIED"
    else:
        content = f"[{provider}/{model}] Processed: {last_user[:120]}"

    prompt_tokens = max(10, len(last_user.split()) * 2 + 15)
    completion_tokens = max(8, len(content.split()) * 2)
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


async def call_provider_completion(
    provider: str,
    model: str,
    payload: dict[str, Any],
    chaos_fail_provider: str | None = None,
) -> dict[str, Any]:
    if chaos_fail_provider and chaos_fail_provider.lower() == provider.lower():
        raise ProviderError(503, f"Chaos injected failure for provider '{provider}'", retryable=True)

    api_key = get_provider_api_key(provider)
    settings = get_settings()
    if settings.mock_providers:
        await asyncio.sleep(0.015)
        return _mock_response(provider, model, payload)

    if not api_key:
        raise ProviderError(500, f"No API key configured for provider '{provider}'", retryable=True)

    base_url = get_provider_base_url(provider).rstrip("/")
    url = f"{base_url}/chat/completions"
    req_body = dict(payload)
    req_body["model"] = model
    req_body["stream"] = False

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    client = get_http_client()
    try:
        resp = await client.post(url, json=req_body, headers=headers)
    except httpx.TimeoutException as exc:
        raise ProviderError(504, f"Timeout calling {provider}: {exc}", retryable=True)
    except httpx.RequestError as exc:
        raise ProviderError(502, f"Network error calling {provider}: {exc}", retryable=True)

    if resp.status_code == 429 or resp.status_code >= 500:
        raise ProviderError(resp.status_code, f"{provider} error {resp.status_code}: {resp.text[:300]}", retryable=True)
    if resp.status_code >= 400:
        raise ProviderError(resp.status_code, f"{provider} client error {resp.status_code}: {resp.text[:300]}", retryable=False)

    return resp.json()


async def stream_provider_completion(
    provider: str,
    model: str,
    payload: dict[str, Any],
    chaos_fail_provider: str | None = None,
) -> AsyncIterator[bytes]:
    if chaos_fail_provider and chaos_fail_provider.lower() == provider.lower():
        raise ProviderError(503, f"Chaos injected failure for provider '{provider}'", retryable=True)

    api_key = get_provider_api_key(provider)
    settings = get_settings()
    if settings.mock_providers:
        mock_res = _mock_response(provider, model, payload)
        content = mock_res["choices"][0]["message"].get("content") or ""
        chunk_base = {
            "id": mock_res["id"],
            "object": "chat.completion.chunk",
            "created": mock_res["created"],
            "model": model,
        }
        words = content.split(" ") if content else [""]
        for i, w in enumerate(words):
            token = w if i == 0 else " " + w
            chunk = dict(chunk_base, choices=[{"index": 0, "delta": {"content": token}, "finish_reason": None}])
            yield f"data: {json.dumps(chunk)}\n\n".encode("utf-8")
            await asyncio.sleep(0.002)
        final_chunk = dict(
            chunk_base,
            choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}],
            usage=mock_res["usage"],
        )
        yield f"data: {json.dumps(final_chunk)}\n\n".encode("utf-8")
        yield b"data: [DONE]\n\n"
        return

    if not api_key:
        raise ProviderError(500, f"No API key configured for provider '{provider}'", retryable=True)

    base_url = get_provider_base_url(provider).rstrip("/")
    url = f"{base_url}/chat/completions"
    req_body = dict(payload)
    req_body["model"] = model
    req_body["stream"] = True

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    client = get_http_client()
    try:
        async with client.stream("POST", url, json=req_body, headers=headers) as resp:
            if resp.status_code == 429 or resp.status_code >= 500:
                text = await resp.aread()
                raise ProviderError(resp.status_code, f"{provider} stream error {resp.status_code}: {text[:200]}", retryable=True)
            if resp.status_code >= 400:
                text = await resp.aread()
                raise ProviderError(resp.status_code, f"{provider} stream client error {resp.status_code}: {text[:200]}", retryable=False)

            async for line in resp.aiter_lines():
                if line:
                    yield (line + "\n\n").encode("utf-8")
    except httpx.TimeoutException as exc:
        raise ProviderError(504, f"Stream timeout calling {provider}: {exc}", retryable=True)
    except httpx.RequestError as exc:
        raise ProviderError(502, f"Stream network error calling {provider}: {exc}", retryable=True)
