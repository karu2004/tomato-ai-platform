import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any
import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.models import SemanticCacheEntry, Team

EMBED_DIM = 256
ID_OR_NUMBER_RE = re.compile(r"\b(?:ORD-\d+|\d+(?:\.\d+)?)\b", re.IGNORECASE)


def compute_embedding(text: str) -> list[float]:
    """Fast, deterministic 256-dim n-gram + token embedding (zero network overhead on hot path)."""
    vec = np.zeros(EMBED_DIM, dtype=np.float32)
    normalized = re.sub(r"\s+", " ", text.lower().strip())
    tokens = normalized.split(" ")
    for tok in tokens:
        if not tok:
            continue
        idx = int(hashlib.md5(tok.encode("utf-8")).hexdigest()[:8], 16) % EMBED_DIM
        vec[idx] += 2.0
        for i in range(max(0, len(tok) - 2)):
            tri = tok[i : i + 3]
            idx3 = int(hashlib.md5(tri.encode("utf-8")).hexdigest()[:8], 16) % EMBED_DIM
            vec[idx3] += 1.0
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec = vec / norm
    return vec.tolist()


def cosine_similarity(a: list[float], b: list[float]) -> float:
    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom == 0.0:
        return 0.0
    return float(np.dot(va, vb) / denom)


def extract_prompt_text(messages: list[dict[str, Any]]) -> str:
    parts = []
    for m in messages:
        if m.get("role") in ("user", "system"):
            c = m.get("content")
            if isinstance(c, str):
                parts.append(f"{m.get('role')}:{c}")
    return "\n".join(parts)


def compute_request_signature(body: dict[str, Any], blocked_topics: list[str]) -> str:
    sig_obj = {
        "tools": body.get("tools"),
        "response_format": body.get("response_format"),
        "blocked_topics": sorted(blocked_topics),
    }
    return hashlib.sha256(json.dumps(sig_obj, sort_keys=True).encode("utf-8")).hexdigest()


def _entities_compatible(query_text: str, cached_text_ids: set[str]) -> bool:
    """Prevent false cache hits when critical IDs or numbers differ (e.g. ORD-1001 vs ORD-1002)."""
    query_ids = set(ID_OR_NUMBER_RE.findall(query_text))
    return query_ids == cached_text_ids


async def lookup_semantic_cache(
    db: AsyncSession,
    team: Team,
    messages: list[dict[str, Any]],
    body: dict[str, Any],
) -> tuple[dict[str, Any] | None, str, list[float], str]:
    """
    Returns (cached_response_dict | None, prompt_hash, embedding, request_signature).
    Never serves across teams, expired TTLs, mismatched tools/schemas, or differing entity IDs.
    """
    prompt_text = extract_prompt_text(messages)
    prompt_hash = hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()
    embedding = compute_embedding(prompt_text)
    req_sig = compute_request_signature(body, team.blocked_topics or [])

    # Skip cache for high-temperature creative requests or explicit tool result continuations
    temp = body.get("temperature", 0.0)
    if temp is not None and float(temp) > 0.4:
        return None, prompt_hash, embedding, req_sig
    if any(m.get("role") == "tool" for m in messages):
        return None, prompt_hash, embedding, req_sig
    if not team.semantic_cache_enabled:
        return None, prompt_hash, embedding, req_sig

    now = datetime.now(timezone.utc)
    res = await db.execute(
        select(SemanticCacheEntry)
        .where(
            SemanticCacheEntry.team_id == team.id,
            SemanticCacheEntry.request_signature == req_sig,
            SemanticCacheEntry.expires_at > now,
        )
        .limit(100)
    )
    entries = res.scalars().all()
    if not entries:
        return None, prompt_hash, embedding, req_sig

    query_ids = set(ID_OR_NUMBER_RE.findall(prompt_text))
    best_entry = None
    best_sim = -1.0

    for entry in entries:
        if entry.prompt_hash == prompt_hash:
            best_entry = entry
            best_sim = 1.0
            break
        sim = cosine_similarity(embedding, entry.embedding)
        if sim >= team.cache_similarity_threshold and sim > best_sim:
            # Verify entity/ID compatibility via stored response or prompt_hash metadata
            cached_meta = json.loads(entry.response_json)
            cached_ids = set(cached_meta.get("_cached_query_ids", []))
            if query_ids == cached_ids:
                best_sim = sim
                best_entry = entry

    if best_entry is None:
        return None, prompt_hash, embedding, req_sig

    best_entry.hits += 1
    await db.commit()
    payload = json.loads(best_entry.response_json)
    payload.pop("_cached_query_ids", None)
    return payload, prompt_hash, embedding, req_sig


async def store_semantic_cache(
    db: AsyncSession,
    team: Team,
    messages: list[dict[str, Any]],
    prompt_hash: str,
    embedding: list[float],
    req_sig: str,
    response_payload: dict[str, Any],
    provider: str,
    model: str,
) -> None:
    if not team.semantic_cache_enabled:
        return
    if any(m.get("role") == "tool" for m in messages):
        return
    prompt_text = extract_prompt_text(messages)
    to_store = dict(response_payload)
    to_store["_cached_query_ids"] = list(set(ID_OR_NUMBER_RE.findall(prompt_text)))

    usage = response_payload.get("usage") or {}
    entry = SemanticCacheEntry(
        team_id=team.id,
        prompt_hash=prompt_hash,
        embedding=embedding,
        request_signature=req_sig,
        response_json=json.dumps(to_store),
        model=model,
        provider=provider,
        tokens_saved=int(usage.get("total_tokens", 0)),
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=team.cache_ttl_seconds),
    )
    db.add(entry)
    await db.commit()
