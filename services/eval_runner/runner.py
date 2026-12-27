import asyncio
import time
from datetime import datetime, timezone
from sqlalchemy import select

from services.gateway.provider_client import call_provider_completion
from shared.db import get_session_factory
from shared.models import EvalDataset, EvalRun, PromptTemplate, PromptVersion
from shared.providers_catalog import PROVIDER_CATALOG, calculate_cost_inr


def _render(template_str: str, variables: dict) -> str:
    out = template_str
    for k, v in variables.items():
        out = out.replace(f"{{{{{k}}}}}", str(v))
    return out


async def _eval_single_case(provider: str, model: str, pv: PromptVersion, item: dict) -> dict:
    vars_dict = item.get("input_vars", {})
    expected = str(item.get("expected_contains", "")).strip()
    sys_msg = _render(pv.system_prompt, vars_dict)
    usr_msg = _render(pv.user_template, vars_dict)

    t0 = time.perf_counter()
    try:
        resp = await asyncio.wait_for(
            call_provider_completion(
                provider,
                model,
                {
                    "messages": [
                        {"role": "system", "content": sys_msg},
                        {"role": "user", "content": usr_msg},
                    ],
                    "temperature": 0.0,
                },
            ),
            timeout=15.0,
        )
        lat_ms = (time.perf_counter() - t0) * 1000.0
        output = resp["choices"][0]["message"].get("content") or ""
        usage = resp.get("usage") or {}
        cost = calculate_cost_inr(
            provider,
            int(usage.get("prompt_tokens", 0)),
            int(usage.get("completion_tokens", 0)),
        )
        ok = expected.lower() in output.lower() if expected else True
        return {
            "order_id": vars_dict.get("order_id", ""),
            "expected": expected,
            "output": output[:200],
            "passed": ok,
            "latency_ms": round(lat_ms, 2),
            "cost_inr": cost,
        }
    except Exception as exc:
        lat_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "order_id": vars_dict.get("order_id", ""),
            "expected": expected,
            "output": f"ERROR: {exc}",
            "passed": False,
            "latency_ms": round(lat_ms, 2),
            "cost_inr": 0.0,
        }


async def execute_eval_run(run_id: str) -> None:
    factory = get_session_factory()
    async with factory() as db:
        run = await db.get(EvalRun, run_id)
        if not run:
            return
        run.status = "running"
        await db.commit()

        try:
            dataset = await db.get(EvalDataset, run.dataset_id)
            if not dataset:
                run.status = "failed"
                run.results = {"error": "Dataset not found"}
                await db.commit()
                return

            comparisons = []
            for pv_spec in run.prompt_versions:
                tpl_name = pv_spec["template_name"]
                ver_num = int(pv_spec["version"])
                tpl_res = await db.execute(select(PromptTemplate).where(PromptTemplate.name == tpl_name))
                tpl = tpl_res.scalar_one_or_none()
                if not tpl:
                    continue
                pv_res = await db.execute(
                    select(PromptVersion).where(
                        PromptVersion.template_id == tpl.id,
                        PromptVersion.version == ver_num,
                    )
                )
                pv = pv_res.scalar_one_or_none()
                if not pv:
                    continue

                for provider_or_model in run.models:
                    if provider_or_model in PROVIDER_CATALOG:
                        provider = provider_or_model
                        model = PROVIDER_CATALOG[provider].default_model
                    else:
                        provider = "groq"
                        model = provider_or_model
                        for pname, spec in PROVIDER_CATALOG.items():
                            if provider_or_model in (spec.default_model, spec.fast_model, spec.quality_model):
                                provider = pname
                                break

                    cases = await asyncio.gather(
                        *[_eval_single_case(provider, model, pv, item) for item in dataset.items]
                    )
                    passed = sum(1 for c in cases if c["passed"])
                    total_lat = sum(c["latency_ms"] for c in cases)
                    total_cost = sum(c["cost_inr"] for c in cases)
                    n = max(1, len(dataset.items))
                    comparisons.append({
                        "prompt": f"{tpl_name}@v{ver_num}",
                        "provider": provider,
                        "model": model,
                        "accuracy": round((passed / n) * 100.0, 1),
                        "passed": passed,
                        "total": len(dataset.items),
                        "avg_latency_ms": round(total_lat / n, 2),
                        "total_cost_inr": round(total_cost, 6),
                        "cases": cases,
                    })

            run.results = {"comparisons": comparisons}
            run.status = "completed"
            run.completed_at = datetime.now(timezone.utc)
            await db.commit()
        except Exception as exc:
            run.status = "failed"
            run.results = {"error": str(exc)}
            run.completed_at = datetime.now(timezone.utc)
            await db.commit()
