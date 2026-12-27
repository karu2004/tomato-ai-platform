from datetime import datetime, timedelta, timezone
from mcp.server.fastmcp import FastMCP
from sqlalchemy import desc, func, select

from services.gateway.circuit_breaker import get_circuit_breaker_registry
from shared.db import get_session_factory, init_db
from shared.models import PromptTemplate, PromptVersion, Team, Trace
from shared.providers_catalog import get_enabled_providers

mcp = FastMCP("tomato-ai-platform")


@mcp.tool()
async def which_team_spent_most(days: int = 1) -> dict:
    """Find which Tomato product team spent the most INR over the last N days (or overall)."""
    await init_db()
    factory = get_session_factory()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    async with factory() as db:
        res = await db.execute(
            select(Trace.team_name, func.sum(Trace.cost_inr).label("spend"), func.count(Trace.id).label("reqs"))
            .where(Trace.created_at >= since)
            .group_by(Trace.team_name)
            .order_by(desc("spend"))
        )
        rows = res.all()
        if not rows:
            # Fallback to total team spend
            t_res = await db.execute(select(Team).order_by(desc(Team.spent_inr)))
            teams = t_res.scalars().all()
            if not teams:
                return {"message": "No teams found"}
            top = teams[0]
            return {
                "top_team": top.name,
                "spent_inr": round(top.spent_inr, 4),
                "budget_inr": top.budget_inr,
                "window": "all_time",
            }
        top = rows[0]
        return {
            "top_team": top[0] or "unknown",
            "spent_inr": round(float(top[1] or 0.0), 4),
            "requests": int(top[2] or 0),
            "window_days": days,
            "breakdown": [
                {"team": r[0], "spent_inr": round(float(r[1] or 0.0), 4), "requests": int(r[2] or 0)}
                for r in rows
            ],
        }


@mcp.tool()
async def get_platform_health() -> dict:
    """Get live circuit breaker health, enabled providers, and request error rate."""
    await init_db()
    cb = get_circuit_breaker_registry()
    factory = get_session_factory()
    async with factory() as db:
        res = await db.execute(select(Trace).order_by(desc(Trace.created_at)).limit(200))
        traces = res.scalars().all()
        total = len(traces)
        errors = sum(1 for t in traces if t.status_code >= 400)
        cache_hits = sum(1 for t in traces if t.cache_hit)
    return {
        "providers": cb.snapshot(get_enabled_providers()),
        "recent_requests": total,
        "error_rate_pct": round((errors / total) * 100, 2) if total else 0.0,
        "cache_hit_rate_pct": round((cache_hits / total) * 100, 2) if total else 0.0,
    }


@mcp.tool()
async def promote_prompt_version(prompt_name: str, version: int) -> dict:
    """Promote a prompt template version to active without deploying code."""
    await init_db()
    factory = get_session_factory()
    async with factory() as db:
        tpl_res = await db.execute(select(PromptTemplate).where(PromptTemplate.name == prompt_name))
        tpl = tpl_res.scalar_one_or_none()
        if not tpl:
            return {"error": f"Prompt '{prompt_name}' not found"}
        v_res = await db.execute(
            select(PromptVersion).where(PromptVersion.template_id == tpl.id, PromptVersion.version == version)
        )
        if not v_res.scalar_one_or_none():
            return {"error": f"Version {version} not found for '{prompt_name}'"}
        tpl.active_version = version
        await db.commit()
        return {"prompt": tpl.name, "active_version": tpl.active_version, "status": "promoted"}


if __name__ == "__main__":
    mcp.run()
