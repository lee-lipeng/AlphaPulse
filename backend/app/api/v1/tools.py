"""受控扩展只读入口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app.container import get_container
from app.core.net_guard import check_external_api_key
from app.schemas import tools as responses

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
    for item in req.calls:
        defn = c.tool_registry.get_definition(item.tool)
        if not defn or not defn.gateway_readable:
            raise HTTPException(
                status_code=403,
                detail=f"开放 REST 网关未授权读取该工具 [{item.tool}]，请在本地终端操作",
            )
    results = await c.tool_registry.execute_batch(
        [item.model_dump() for item in req.calls],
        max_concurrency=req.max_concurrency,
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
    """通过开放 REST 接口直接调用任意单个 AlphaPulse 数据工具。"""
    verify_external_api_key(authorization, x_api_key)
    c = get_container()
    defn = c.tool_registry.get_definition(tool_name)
    if defn is None:
        raise HTTPException(status_code=404, detail=f"未找到数据工具: {tool_name}")
    if not defn or not defn.gateway_readable:
        raise HTTPException(
            status_code=403,
            detail=f"开放 REST 网关未授权读取该工具 [{tool_name}]，请在本地终端操作",
        )
    res = await c.tool_registry.execute(
        tool_name,
        req.arguments,
        timeout_override=req.timeout_sec,
    )
    return res.to_public_dict()
