"""
G2 Load Test: 50 concurrent SSE streams through the Tomato Gateway.
Measures gateway overhead p50 and p95 (excluding provider latency) via X-Tomato-Overhead-Ms.
"""
import asyncio
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import httpx

os.environ.setdefault("MOCK_PROVIDERS", "true")

from app import app
from services.control_plane.seed import DEMO_SUPPORT_KEY, seed_initial_data
from shared.db import get_session_factory, init_db


async def run_stream(client: httpx.AsyncClient, idx: int) -> tuple[int, float, float]:
    t0 = time.perf_counter()
    async with client.stream(
        "POST",
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {DEMO_SUPPORT_KEY}"},
        json={
            "model": "auto",
            "stream": True,
            "messages": [{"role": "user", "content": f"Load test stream #{idx}: summarize refund policy."}],
        },
    ) as resp:
        overhead_ms = float(resp.headers.get("X-Tomato-Overhead-Ms", "0.0"))
        await resp.aread()
        total_ms = (time.perf_counter() - t0) * 1000.0
        return resp.status_code, overhead_ms, total_ms


async def main():
    await init_db()
    factory = get_session_factory()
    async with factory() as db:
        await seed_initial_data(db)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://tomato-load") as client:
        # Warm up 1 request
        await run_stream(client, 0)

        t_start = time.perf_counter()
        results = await asyncio.gather(*[run_stream(client, i) for i in range(1, 51)])
        wall_s = time.perf_counter() - t_start

    statuses = [r[0] for r in results]
    overheads = sorted(r[1] for r in results)
    totals = sorted(r[2] for r in results)

    p50_oh = statistics.median(overheads)
    p95_oh = overheads[int(0.95 * (len(overheads) - 1))]
    p95_tot = totals[int(0.95 * (len(totals) - 1))]

    print("=== Tomato Gateway 50-Concurrent-Stream Load Test ===")
    print(f"Requests: {len(results)} | 200 OK: {statuses.count(200)} | Wall time: {wall_s:.2f}s")
    print(f"Gateway Overhead p50: {p50_oh:.2f} ms")
    print(f"Gateway Overhead p95: {p95_oh:.2f} ms (Target < 50 ms)")
    print(f"End-to-End Stream p95: {p95_tot:.2f} ms")


if __name__ == "__main__":
    asyncio.run(main())
