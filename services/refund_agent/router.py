import json
from typing import Any
import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from services.control_plane.seed import DEMO_SUPPORT_KEY
from shared.db import get_db
from shared.models import MockOrder

router = APIRouter()

REFUND_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "lookup_order",
            "description": "Look up an order in the Tomato orders database by order_id (e.g. ORD-1001).",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_refund_policy",
            "description": "Check Tomato refund eligibility rules for an order.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["order_id", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "issue_refund",
            "description": "Issue an instant refund for an eligible order.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["order_id", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "escalate_ticket",
            "description": "Escalate a high-value or edge-case refund request to a human supervisor.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["order_id", "reason"],
            },
        },
    },
]


async def _exec_tool(db: AsyncSession, name: str, args: dict[str, Any]) -> dict[str, Any]:
    order_id = str(args.get("order_id", "")).upper().strip()
    order = await db.get(MockOrder, order_id)
    if not order:
        return {"error": f"Order {order_id} not found"}

    if name == "lookup_order":
        return {
            "order_id": order.order_id,
            "customer_name": order.customer_name,
            "customer_phone": order.customer_phone,
            "item_name": order.item_name,
            "amount_inr": order.amount_inr,
            "status": order.status,
            "days_since_delivery": order.days_since_delivery,
            "is_perishable": order.is_perishable,
        }

    if name == "check_refund_policy":
        if order.status == "refunded":
            return {"eligible": False, "decision": "DENIED", "reason": "Order is already refunded."}
        if order.status == "in_transit":
            return {"eligible": False, "decision": "DENIED", "reason": "Order is still in transit; wait for delivery."}
        if order.amount_inr > 5000:
            return {"eligible": False, "decision": "ESCALATE", "reason": "Orders above ₹5000 require supervisor approval."}
        if order.is_perishable and order.days_since_delivery > 1:
            return {"eligible": False, "decision": "DENIED", "reason": "Perishable items must be reported within 1 day of delivery."}
        if not order.is_perishable and order.days_since_delivery > 7:
            return {"eligible": False, "decision": "DENIED", "reason": "Non-perishable return window (7 days) has expired."}
        return {"eligible": True, "decision": "APPROVED", "reason": "Order meets Tomato refund policy criteria."}

    if name == "issue_refund":
        order.status = "refunded"
        order.refund_reason = str(args.get("reason", "Customer request"))
        await db.commit()
        return {"status": "refunded", "order_id": order.order_id, "amount_inr": order.amount_inr}

    if name == "escalate_ticket":
        order.refund_reason = f"ESCALATED: {args.get('reason', '')}"
        await db.commit()
        return {"status": "escalated", "order_id": order.order_id}

    return {"error": f"Unknown tool: {name}"}


@router.get("/api/agent/orders")
async def list_mock_orders(db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(MockOrder).order_by(MockOrder.order_id))
    orders = res.scalars().all()
    return {
        "orders": [
            {
                "order_id": o.order_id,
                "customer_name": o.customer_name,
                "item_name": o.item_name,
                "amount_inr": o.amount_inr,
                "status": o.status,
                "days_since_delivery": o.days_since_delivery,
                "is_perishable": o.is_perishable,
                "refund_reason": o.refund_reason,
            }
            for o in orders
        ]
    }


class RefundAgentRequest(BaseModel):
    message: str
    api_key: str | None = None
    model: str = "auto"


@router.post("/api/agent/refund")
async def run_refund_agent(
    body: RefundAgentRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Tomato Refund-Resolution Agent.
    Talks to LLMs EXCLUSIVELY through POST /v1/chat/completions on the Tomato Gateway.
    """
    gateway_key = body.api_key or DEMO_SUPPORT_KEY
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "You are Tomato's Refund-Resolution Agent. Always call lookup_order first, "
                "then check_refund_policy, then call issue_refund or escalate_ticket if appropriate, "
                "and finally give a clear, polite answer to the customer."
            ),
        },
        {"role": "user", "content": body.message},
    ]

    tool_trace: list[dict[str, Any]] = []
    gateway_hops: list[dict[str, Any]] = []
    final_answer = ""

    # Use ASGI transport against our own app so it hits the exact /v1/chat/completions contract
    transport = httpx.ASGITransport(app=request.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://tomato-gateway") as client:
        for _turn in range(5):
            resp = await client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {gateway_key}"},
                json={
                    "model": body.model,
                    "messages": messages,
                    "tools": REFUND_TOOLS,
                    "temperature": 0.0,
                },
            )
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "gateway_status": resp.status_code,
                    "error": resp.json(),
                    "tool_trace": tool_trace,
                }

            data = resp.json()
            gateway_hops.append({
                "provider": resp.headers.get("X-Tomato-Provider", ""),
                "model": resp.headers.get("X-Tomato-Model", data.get("model", "")),
                "fallback": resp.headers.get("X-Tomato-Fallback", "false"),
            })

            msg = data["choices"][0]["message"]
            messages.append(msg)
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                final_answer = msg.get("content") or ""
                break

            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                try:
                    fn_args = json.loads(tc["function"].get("arguments") or "{}")
                except Exception:
                    fn_args = {}
                result = await _exec_tool(db, fn_name, fn_args)
                tool_trace.append({"tool": fn_name, "args": fn_args, "result": result})
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "name": fn_name,
                    "content": json.dumps(result),
                })

    return {
        "status": "completed",
        "answer": final_answer,
        "tool_trace": tool_trace,
        "gateway_hops": gateway_hops,
    }
