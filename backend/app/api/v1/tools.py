"""受控扩展只读入口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app.container import get_container
from app.core.net_guard import check_external_api_key
from app.schemas import tools as responses
from app.tools.base import ToolDefinition

router = APIRouter(prefix="/extensions", tags=["统一数据工具开放网关"])


def verify_external_api_key(
    authorization: str | None = None,
    x_api_key: str | None = None,
) -> None:
    """若配置了 `ALPHAPULSE_EXTERNAL_API_KEY`，校验外部调用方凭据（默认留空不拦截本机使用）。"""
    c = get_container()
    expected = (c.settings.external_api_key or "").strip() if getattr(c, "settings", None) else ""
    if not check_external_api_key(expected, authorization=authorization, x_api_key=x_api_key):
        raise HTTPException(
            status_code=401,
            detail="未授权访问：请通过 Authorization: Bearer <key> 或 X-API-Key 提供有效密钥",
        )


def _require_gateway_tool(registry, name: str) -> ToolDefinition:
    """单项与批量调用均仅允许读取当前已发布的工具，不披露本地目录。"""
    definition = registry.get_definition(name)
    if not definition or not definition.gateway_readable:
        raise HTTPException(403, "未知或未授权的开放数据工具")
    return definition


class ToolInvokeRequest(BaseModel):
    """单项数据工具调用请求体。"""

    arguments: dict[str, Any] = Field(default_factory=dict, description="工具入参字典")
    timeout_sec: float | None = Field(default=None, ge=1.0, le=90.0, description="可选超时秒数覆盖")


class ToolBatchCallItem(BaseModel):
    """批量调用中的单项工具描述。"""

    tool: str = Field(..., min_length=1, max_length=120, description="工具名称")
    arguments: dict[str, Any] = Field(default_factory=dict, description="工具入参字典")


class ToolBatchInvokeRequest(BaseModel):
    """并发批量数据工具调用请求体。"""

    calls: list[ToolBatchCallItem] = Field(..., min_length=1, max_length=20)
    max_concurrency: int = Field(default=6, ge=1, le=12)


@router.post("/batch", openapi_extra={"x-external": True}, response_model=responses.InvokeToolsBatchResponse, response_model_exclude_unset=True)
async def invoke_tools_batch(
    req: ToolBatchInvokeRequest,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    """单次 HTTP 请求并发执行多个 AlphaPulse 数据工具（适用于外部系统聚合拉数与多维分析）。"""
    verify_external_api_key(authorization, x_api_key)
    c = get_container()
    authorized = {item.tool: _require_gateway_tool(c.tool_registry, item.tool) for item in req.calls}
    results = await c.tool_registry.execute_batch(
        [item.model_dump() for item in req.calls],
        max_concurrency=req.max_concurrency,
        authorized=authorized,
    )
    ok_count = sum(1 for r in results if r.ok)
    return {
        "total": len(results),
        "ok_count": ok_count,
        "failed_count": len(results) - ok_count,
        "results": [r.to_public_dict() for r in results],
    }


@router.post("/{tool_name}/read", openapi_extra={"x-external": True}, response_model=responses.InvokeSingleToolResponse, response_model_exclude_unset=True)
async def invoke_single_tool(
    tool_name: str,
    req: ToolInvokeRequest,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    """调用已获授权的单项只读数据工具。"""
    verify_external_api_key(authorization, x_api_key)
    c = get_container()
    definition = _require_gateway_tool(c.tool_registry, tool_name)
    res = await c.tool_registry.execute_public(
        definition, req.arguments, timeout_override=req.timeout_sec,
    )
    return res.to_public_dict()
