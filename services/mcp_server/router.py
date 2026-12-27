from fastapi import APIRouter
from pydantic import BaseModel
from services.mcp_server.server import (
    get_platform_health,
    promote_prompt_version,
    which_team_spent_most,
)

router = APIRouter()


class McpCallRequest(BaseModel):
    tool: str
    arguments: dict = {}


@router.get("/api/mcp/tools")
async def list_mcp_tools():
    return {
        "tools": [
            {"name": "which_team_spent_most", "description": "Which team spent the most INR yesterday / in window"},
            {"name": "get_platform_health", "description": "Live provider circuit breakers, error rate, cache hit rate"},
            {"name": "promote_prompt_version", "description": "Promote a prompt version without a deploy"},
        ]
    }


@router.post("/api/mcp/call")
async def invoke_mcp_tool(body: McpCallRequest):
    if body.tool == "which_team_spent_most":
        return await which_team_spent_most(days=int(body.arguments.get("days", 1)))
    if body.tool == "get_platform_health":
        return await get_platform_health()
    if body.tool == "promote_prompt_version":
        return await promote_prompt_version(
            prompt_name=str(body.arguments.get("prompt_name", "refund-decision")),
            version=int(body.arguments.get("version", 2)),
        )
    return {"error": f"Unknown MCP tool: {body.tool}"}
