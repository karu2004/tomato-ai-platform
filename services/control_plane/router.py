import re
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.config import get_settings
from shared.db import get_db
from shared.models import (
    ApiKey,
    EvalDataset,
    EvalRun,
    PromptTemplate,
    PromptVersion,
    Team,
    Trace,
)
from shared.providers_catalog import get_enabled_providers
from shared.security import generate_api_key

router = APIRouter()


# ---------- Automated Eval Test Hooks (Exact Contract) ----------

class EvalTeamRequest(BaseModel):
    rpm: int = 60
    budget_inr: float = 500.0
    blocked_topics: list[str] = Field(default_factory=list)
    routing_policy: str = "cheapest"
    name: str | None = None


@router.post("/api/eval/team")
async def create_eval_team(body: EvalTeamRequest | None = None, db: AsyncSession = Depends(get_db)):
    settings = get_settings()
    if not settings.enable_eval_hooks:
        raise HTTPException(status_code=404, detail="Eval hooks disabled")

    req = body or EvalTeamRequest()
    team = Team(
        name=req.name or "eval-team",
        routing_policy=req.routing_policy,
        budget_inr=req.budget_inr,
        blocked_topics=req.blocked_topics,
    )
    db.add(team)
    await db.flush()

    raw_key, key_prefix, key_hash = generate_api_key()
    key = ApiKey(
        team_id=team.id,
        key_prefix=key_prefix,
        key_hash=key_hash,
        label="eval-key",
        rpm_limit=req.rpm,
    )
    db.add(key)
    await db.commit()
    return {"api_key": raw_key, "team_id": team.id}


@router.get("/api/eval/providers")
async def get_eval_providers():
    settings = get_settings()
    if not settings.enable_eval_hooks:
        raise HTTPException(status_code=404, detail="Eval hooks disabled")
    return {"providers": get_enabled_providers()}


# ---------- Control Plane: Teams & API Keys ----------

class TeamCreate(BaseModel):
    name: str
    routing_policy: str = "cheapest"
    budget_inr: float = 500.0
    token_budget: int = 5_000_000
    blocked_topics: list[str] = Field(default_factory=list)
    pii_redaction_enabled: bool = True
    semantic_cache_enabled: bool = True
    cache_similarity_threshold: float = 0.90
    cache_ttl_seconds: int = 3600
    shadow_model: str | None = None


class TeamUpdate(BaseModel):
    routing_policy: str | None = None
    budget_inr: float | None = None
    token_budget: int | None = None
    blocked_topics: list[str] | None = None
    pii_redaction_enabled: bool | None = None
    semantic_cache_enabled: bool | None = None
    cache_similarity_threshold: float | None = None
    cache_ttl_seconds: int | None = None
    shadow_model: str | None = None


@router.get("/api/teams")
async def list_teams(db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(Team).order_by(desc(Team.created_at)))
    teams = res.scalars().all()
    out = []
    for t in teams:
        keys_res = await db.execute(select(ApiKey).where(ApiKey.team_id == t.id))
        keys = keys_res.scalars().all()
        out.append({
            "id": t.id,
            "name": t.name,
            "routing_policy": t.routing_policy,
            "budget_inr": t.budget_inr,
            "spent_inr": round(t.spent_inr, 4),
            "token_budget": t.token_budget,
            "tokens_used": t.tokens_used,
            "blocked_topics": t.blocked_topics,
            "pii_redaction_enabled": t.pii_redaction_enabled,
            "semantic_cache_enabled": t.semantic_cache_enabled,
            "cache_similarity_threshold": t.cache_similarity_threshold,
            "cache_ttl_seconds": t.cache_ttl_seconds,
            "shadow_model": t.shadow_model,
            "keys": [
                {
                    "id": k.id,
                    "key_prefix": k.key_prefix,
                    "label": k.label,
                    "rpm_limit": k.rpm_limit,
                    "is_active": k.is_active,
                }
                for k in keys
            ],
        })
    return {"teams": out}


@router.post("/api/teams")
async def create_team(body: TeamCreate, db: AsyncSession = Depends(get_db)):
    team = Team(**body.model_dump())
    db.add(team)
    await db.flush()
    raw_key, key_prefix, key_hash = generate_api_key()
    key = ApiKey(team_id=team.id, key_prefix=key_prefix, key_hash=key_hash, label="default")
    db.add(key)
    await db.commit()
    return {"team_id": team.id, "name": team.name, "api_key": raw_key}


@router.patch("/api/teams/{team_id}")
async def update_team(team_id: str, body: TeamUpdate, db: AsyncSession = Depends(get_db)):
    team = await db.get(Team, team_id)
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")
    for field, val in body.model_dump(exclude_unset=True).items():
        setattr(team, field, val)
    await db.commit()
    return {"status": "updated", "team_id": team.id}


class KeyCreate(BaseModel):
    label: str = "api-key"
    rpm_limit: int = 60


@router.post("/api/teams/{team_id}/keys")
async def create_api_key(team_id: str, body: KeyCreate, db: AsyncSession = Depends(get_db)):
    team = await db.get(Team, team_id)
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")
    raw_key, key_prefix, key_hash = generate_api_key()
    key = ApiKey(
        team_id=team.id,
        key_prefix=key_prefix,
        key_hash=key_hash,
        label=body.label,
        rpm_limit=body.rpm_limit,
    )
    db.add(key)
    await db.commit()
    return {"id": key.id, "api_key": raw_key, "key_prefix": key_prefix, "rpm_limit": key.rpm_limit}


@router.delete("/api/keys/{key_id}")
async def revoke_key(key_id: str, db: AsyncSession = Depends(get_db)):
    key = await db.get(ApiKey, key_id)
    if not key:
        raise HTTPException(status_code=404, detail="Key not found")
    key.is_active = False
    await db.commit()
    return {"status": "revoked"}


# ---------- Control Plane: Prompt Registry ----------

class PromptCreate(BaseModel):
    name: str
    description: str = ""
    system_prompt: str
    user_template: str


class PromptVersionCreate(BaseModel):
    system_prompt: str
    user_template: str


def _extract_vars(text: str) -> list[str]:
    return sorted(set(re.findall(r"\{\{(\w+)\}\}", text)))


@router.get("/api/prompts")
async def list_prompts(db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(PromptTemplate).order_by(PromptTemplate.name))
    templates = res.scalars().all()
    out = []
    for tpl in templates:
        v_res = await db.execute(
            select(PromptVersion)
            .where(PromptVersion.template_id == tpl.id)
            .order_by(PromptVersion.version)
        )
        versions = v_res.scalars().all()
        out.append({
            "id": tpl.id,
            "name": tpl.name,
            "description": tpl.description,
            "active_version": tpl.active_version,
            "versions": [
                {
                    "id": v.id,
                    "version": v.version,
                    "system_prompt": v.system_prompt,
                    "user_template": v.user_template,
                    "variables": v.variables,
                    "created_at": v.created_at.isoformat(),
                }
                for v in versions
            ],
        })
    return {"prompts": out}


@router.post("/api/prompts")
async def create_prompt(body: PromptCreate, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(PromptTemplate).where(PromptTemplate.name == body.name))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Prompt name already exists")
    tpl = PromptTemplate(name=body.name, description=body.description, active_version=1)
    db.add(tpl)
    await db.flush()
    vars_list = _extract_vars(body.system_prompt + " " + body.user_template)
    ver = PromptVersion(
        template_id=tpl.id,
        version=1,
        system_prompt=body.system_prompt,
        user_template=body.user_template,
        variables=vars_list,
    )
    db.add(ver)
    await db.commit()
    return {"id": tpl.id, "name": tpl.name, "active_version": 1}


@router.post("/api/prompts/{name}/versions")
async def add_prompt_version(name: str, body: PromptVersionCreate, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(PromptTemplate).where(PromptTemplate.name == name))
    tpl = res.scalar_one_or_none()
    if not tpl:
        raise HTTPException(status_code=404, detail="Prompt not found")
    v_res = await db.execute(
        select(PromptVersion)
        .where(PromptVersion.template_id == tpl.id)
        .order_by(desc(PromptVersion.version))
        .limit(1)
    )
    latest = v_res.scalar_one_or_none()
    next_ver = (latest.version + 1) if latest else 1
    vars_list = _extract_vars(body.system_prompt + " " + body.user_template)
    ver = PromptVersion(
        template_id=tpl.id,
        version=next_ver,
        system_prompt=body.system_prompt,
        user_template=body.user_template,
        variables=vars_list,
    )
    db.add(ver)
    await db.commit()
    return {"name": tpl.name, "version": next_ver, "variables": vars_list}


@router.post("/api/prompts/{name}/promote/{version}")
async def promote_prompt_version(name: str, version: int, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(PromptTemplate).where(PromptTemplate.name == name))
    tpl = res.scalar_one_or_none()
    if not tpl:
        raise HTTPException(status_code=404, detail="Prompt not found")
    v_res = await db.execute(
        select(PromptVersion).where(
            PromptVersion.template_id == tpl.id,
            PromptVersion.version == version,
        )
    )
    if not v_res.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Version not found")
    tpl.active_version = version
    await db.commit()
    return {"name": tpl.name, "active_version": tpl.active_version}


# ---------- Control Plane: Eval Datasets & Runs ----------

class EvalDatasetCreate(BaseModel):
    name: str
    description: str = ""
    items: list[dict]


class EvalRunCreate(BaseModel):
    dataset_name: str
    prompt_name: str
    versions: list[int] = [1, 2]
    models: list[str] = Field(default_factory=list)


@router.get("/api/evals/datasets")
async def list_eval_datasets(db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(EvalDataset).order_by(desc(EvalDataset.created_at)))
    return {
        "datasets": [
            {
                "id": d.id,
                "name": d.name,
                "description": d.description,
                "items_count": len(d.items),
                "items": d.items,
            }
            for d in res.scalars().all()
        ]
    }


@router.post("/api/evals/datasets")
async def create_eval_dataset(body: EvalDatasetCreate, db: AsyncSession = Depends(get_db)):
    ds = EvalDataset(name=body.name, description=body.description, items=body.items)
    db.add(ds)
    await db.commit()
    return {"id": ds.id, "name": ds.name}


@router.get("/api/evals/runs")
async def list_eval_runs(db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(EvalRun).order_by(desc(EvalRun.created_at)).limit(20))
    runs = res.scalars().all()
    return {
        "runs": [
            {
                "id": r.id,
                "dataset_id": r.dataset_id,
                "status": r.status,
                "prompt_versions": r.prompt_versions,
                "models": r.models,
                "results": r.results,
                "created_at": r.created_at.isoformat(),
                "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            }
            for r in runs
        ]
    }


@router.post("/api/evals/runs")
async def start_eval_run(
    body: EvalRunCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    from services.eval_runner.runner import execute_eval_run

    ds_res = await db.execute(select(EvalDataset).where(EvalDataset.name == body.dataset_name))
    ds = ds_res.scalar_one_or_none()
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")

    models = body.models or get_enabled_providers()[:2]
    run = EvalRun(
        dataset_id=ds.id,
        status="pending",
        prompt_versions=[{"template_name": body.prompt_name, "version": v} for v in body.versions],
        models=models,
        results={},
    )
    db.add(run)
    await db.commit()

    background_tasks.add_task(execute_eval_run, run.id)
    return {"run_id": run.id, "status": "pending", "models": models}


# ---------- Control Plane: Observability & Dashboard ----------

@router.get("/api/observability/summary")
async def get_observability_summary(db: AsyncSession = Depends(get_db)):
    from services.gateway.circuit_breaker import get_circuit_breaker_registry

    res = await db.execute(select(Trace).order_by(desc(Trace.created_at)).limit(500))
    traces = res.scalars().all()

    total = len(traces)
    latencies = sorted([t.latency_ms for t in traces]) if traces else []
    p50 = latencies[int(0.50 * (total - 1))] if total else 0.0
    p95 = latencies[int(0.95 * (total - 1))] if total else 0.0
    errors = sum(1 for t in traces if t.status_code >= 400)
    cache_hits = sum(1 for t in traces if t.cache_hit)
    fallbacks = sum(1 for t in traces if t.fallback_used)

    teams_res = await db.execute(select(Team))
    teams = teams_res.scalars().all()
    spend_by_team = [
        {
            "team_id": tm.id,
            "team_name": tm.name,
            "spent_inr": round(tm.spent_inr, 4),
            "budget_inr": tm.budget_inr,
            "tokens_used": tm.tokens_used,
            "policy": tm.routing_policy,
        }
        for tm in teams
    ]

    # A/B and Shadow comparisons
    ab_stats: dict[str, dict] = {}
    shadow_diffs = []
    for t in traces:
        if t.ab_variant:
            st = ab_stats.setdefault(t.ab_variant, {"count": 0, "total_latency": 0.0, "total_cost": 0.0})
            st["count"] += 1
            st["total_latency"] += t.latency_ms
            st["total_cost"] += t.cost_inr
        if t.shadow_model:
            shadow_diffs.append({
                "request_id": t.request_id,
                "primary_model": t.resolved_model,
                "shadow_model": t.shadow_model,
                "primary_latency_ms": round(t.latency_ms, 2),
                "shadow_latency_ms": round(t.shadow_latency_ms or 0.0, 2),
                "shadow_match": t.shadow_match,
            })

    cb_registry = get_circuit_breaker_registry()
    return {
        "total_requests": total,
        "p50_latency_ms": round(p50, 2),
        "p95_latency_ms": round(p95, 2),
        "error_rate": round((errors / total) * 100, 2) if total else 0.0,
        "cache_hit_rate": round((cache_hits / total) * 100, 2) if total else 0.0,
        "fallback_count": fallbacks,
        "spend_by_team": spend_by_team,
        "provider_health": cb_registry.snapshot(get_enabled_providers()),
        "ab_stats": {
            k: {
                "count": v["count"],
                "avg_latency_ms": round(v["total_latency"] / v["count"], 2),
                "avg_cost_inr": round(v["total_cost"] / v["count"], 6),
            }
            for k, v in ab_stats.items()
        },
        "shadow_report": shadow_diffs[:20],
    }


@router.get("/api/observability/traces")
async def list_traces(limit: int = 50, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(Trace).order_by(desc(Trace.created_at)).limit(min(limit, 200)))
    traces = res.scalars().all()
    return {
        "traces": [
            {
                "id": t.id,
                "request_id": t.request_id,
                "team_id": t.team_id,
                "team_name": t.team_name,
                "route": t.route,
                "policy": t.policy,
                "requested_model": t.requested_model,
                "resolved_model": t.resolved_model,
                "provider": t.provider,
                "status_code": t.status_code,
                "prompt_tokens": t.prompt_tokens,
                "completion_tokens": t.completion_tokens,
                "total_tokens": t.total_tokens,
                "cost_inr": round(t.cost_inr, 6),
                "latency_ms": round(t.latency_ms, 2),
                "gateway_overhead_ms": round(t.gateway_overhead_ms, 2),
                "cache_hit": t.cache_hit,
                "fallback_used": t.fallback_used,
                "fallback_from": t.fallback_from,
                "guardrail_action": t.guardrail_action,
                "redacted_prompt_preview": t.redacted_prompt_preview,
                "error_message": t.error_message,
                "created_at": t.created_at.isoformat(),
            }
            for t in traces
        ]
    }
