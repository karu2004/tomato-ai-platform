import asyncio
import json
import time
from collections import defaultdict, deque
from typing import Any
from shared.config import get_settings

try:
    import redis.asyncio as aioredis
except ImportError:
    aioredis = None


class InMemoryBackend:
    """Thread/async-safe in-memory fallback when REDIS_URL is not configured."""

    def __init__(self):
        self._rpm_windows: dict[str, deque[float]] = defaultdict(deque)
        self._trace_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=10_000)
        self._lock = asyncio.Lock()

    async def check_rate_limit(self, key_id: str, rpm_limit: int) -> tuple[bool, int, int]:
        now = time.time()
        window_start = now - 60.0
        async with self._lock:
            q = self._rpm_windows[key_id]
            while q and q[0] < window_start:
                q.popleft()
            current = len(q)
            if current >= rpm_limit:
                retry_after = max(1, int(60 - (now - q[0])))
                return False, current, retry_after
            q.append(now)
            return True, current + 1, 0

    async def push_trace(self, trace_event: dict[str, Any]) -> None:
        try:
            self._trace_queue.put_nowait(trace_event)
        except asyncio.QueueFull:
            # Never block the gateway hot path if trace queue is saturated
            pass

    async def pop_trace(self, timeout_s: float = 0.5) -> dict[str, Any] | None:
        try:
            return await asyncio.wait_for(self._trace_queue.get(), timeout=timeout_s)
        except asyncio.TimeoutError:
            return None


class RedisOrMemoryClient:
    def __init__(self):
        self._memory = InMemoryBackend()
        self._redis = None
        self._stream_key = "tomato:traces"
        self._last_stream_id = "0-0"

    async def _get_redis(self):
        settings = get_settings()
        if not settings.redis_url or aioredis is None:
            return None
        if self._redis is None:
            self._redis = aioredis.from_url(settings.redis_url, decode_responses=True)
        return self._redis

    async def check_rate_limit(self, key_id: str, rpm_limit: int) -> tuple[bool, int, int]:
        r = await self._get_redis()
        if r is None:
            return await self._memory.check_rate_limit(key_id, rpm_limit)

        now = time.time()
        bucket = int(now // 60)
        redis_key = f"tomato:rpm:{key_id}:{bucket}"
        try:
            pipe = r.pipeline()
            pipe.incr(redis_key)
            pipe.expire(redis_key, 70)
            count, _ = await pipe.execute()
            if count > rpm_limit:
                retry_after = max(1, 60 - int(now % 60))
                return False, int(count), retry_after
            return True, int(count), 0
        except Exception:
            return await self._memory.check_rate_limit(key_id, rpm_limit)

    async def push_trace(self, trace_event: dict[str, Any]) -> None:
        r = await self._get_redis()
        if r is None:
            await self._memory.push_trace(trace_event)
            return
        try:
            await r.xadd(self._stream_key, {"payload": json.dumps(trace_event)}, maxlen=50_000)
        except Exception:
            await self._memory.push_trace(trace_event)

    async def pop_trace(self, timeout_s: float = 0.5) -> dict[str, Any] | None:
        r = await self._get_redis()
        if r is None:
            return await self._memory.pop_trace(timeout_s)
        try:
            res = await r.xread({self._stream_key: self._last_stream_id}, count=1, block=int(timeout_s * 1000))
            if not res:
                return None
            _, messages = res[0]
            msg_id, fields = messages[0]
            self._last_stream_id = msg_id
            return json.loads(fields["payload"])
        except Exception:
            return await self._memory.pop_trace(timeout_s)


_client: RedisOrMemoryClient | None = None


def get_queue_client() -> RedisOrMemoryClient:
    global _client
    if _client is None:
        _client = RedisOrMemoryClient()
    return _client
