import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from services.control_plane.router import router as control_plane_router
from services.control_plane.seed import seed_initial_data
from services.gateway.router import router as gateway_router
from services.mcp_server.router import router as mcp_router
from services.refund_agent.router import router as refund_agent_router
from services.trace_worker.worker import run_trace_worker
from shared.db import get_session_factory, init_db
from shared.providers_catalog import get_enabled_providers


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    factory = get_session_factory()
    async with factory() as db:
        await seed_initial_data(db)

    stop_event = asyncio.Event()
    worker_task = asyncio.create_task(run_trace_worker(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Tomato AI Platform",
    description="OpenAI-compatible LLM Gateway, Control Plane, Async Trace Pipeline, Eval Runner & Refund Agent",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(gateway_router)
app.include_router(control_plane_router)
app.include_router(refund_agent_router)
app.include_router(mcp_router)


@app.get("/health")
async def health():
    return {"status": "ok", "providers": get_enabled_providers()}


# Serve built React frontend in production if frontend/dist exists
_dist_dir = Path(__file__).parent / "frontend" / "dist"
if _dist_dir.exists():
    app.mount("/assets", StaticFiles(directory=str(_dist_dir / "assets")), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        if full_path.startswith(("v1/", "api/", "health")):
            return {"detail": "Not found"}
        index_file = _dist_dir / "index.html"
        if index_file.exists():
            return FileResponse(str(index_file))
        return {"detail": "Frontend not built"}
