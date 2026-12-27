"""Open REST Tool Gateway（/api/v1/tools）。

面向其他外部项目、量化脚本、工作流引擎（Dify/n8n/Coze/FastGPT）与自定义 AI Agent 的统一开放数据接口：
- `GET  /api/v1/tools`                —— 查询全部可用数据工具目录（支持按分类/页面/标签筛选）
- `GET  /api/v1/tools/openai-schema`  —— 一键导出标准 OpenAI Function Calling `tools` Schema
- `GET  /api/v1/tools/pages`          —— 获取前端 14 个工作台页面与对应数据工具映射
- `POST /api/v1/tools/{name}/invoke`  —— 统一调用任意单项数据工具
- `POST /api/v1/tools/batch`          —— 单次 HTTP 请求并发批量调用多个数据工具
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.container import get_container
from app.core.net_guard import check_external_api_key
from app.schemas import tools as responses

router = APIRouter(prefix="/tools", tags=["统一数据工具开放网关"])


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


@router.get("", response_model=responses.ListDataToolsResponse, response_model_exclude_unset=True)
async def list_data_tools(
    category: str | None = Query(None, description="按分类过滤，如 market/stock/short_term/intraday/research/news/screener/portfolio/review/system/external"),
    page: str | None = Query(None, description="按页面 ID 或中文名称过滤，如 sentiment / 连板与情绪 / technical / 个股分析"),
    tag: str | None = Query(None, description="按标签过滤"),
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    """返回 AlphaPulse 统一工具注册表中的全部可用数据工具（含外部插件工具）。"""
    verify_external_api_key(authorization, x_api_key)
    c = get_container()
    items = c.tool_registry.to_catalog_items(category=category, page=page, tag=tag)
    all_items = c.tool_registry.to_catalog_items()
    cat_counts: dict[str, int] = {}
    for it in all_items:
        cat = str(it["category"])
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
    runtime_stats = (
        c.tool_registry.get_runtime_stats()
        if hasattr(c.tool_registry, "get_runtime_stats")
        else {}
    )
    return {
        "count": len(items),
        "total_registered": len(all_items),
        "categories": cat_counts,
        "gateway_runtime": {
            "total_calls": runtime_stats.get("total_calls", 0),
            "coalesced_calls": runtime_stats.get("coalesced_calls", 0),
            "avg_duration_ms": runtime_stats.get("avg_duration_ms", 0.0),
        },
        "items": items,
    }


@router.get("/openai-schema", response_model=responses.ExportOpenaiToolsSchemaResponse, response_model_exclude_unset=True)
async def export_openai_tools_schema(
    category: str | None = Query(None, description="可选按分类过滤"),
    page: str | None = Query(None, description="可选按页面过滤"),
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    """一键导出标准 OpenAI / LiteLLM Function Calling `tools` Schema，方便外部 Agent 直接挂载。"""
    verify_external_api_key(authorization, x_api_key)
    c = get_container()
    tools = c.tool_registry.to_openai_tools(category=category, page=page)
    base_url = f"http://{c.settings.host}:{c.settings.port}"
    return {
        "count": len(tools),
        "invoke_endpoint_template": f"{base_url}/api/v1/tools/{{tool_name}}/invoke",
        "batch_endpoint": f"{base_url}/api/v1/tools/batch",
        "tools": tools,
    }


@router.get("/pages", response_model=responses.ListPageToolMappingsResponse, response_model_exclude_unset=True)
async def list_page_tool_mappings(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    """返回 AlphaPulse 全终端页面与对应数据工具的权威映射。"""
    verify_external_api_key(authorization, x_api_key)
    c = get_container()
    return {"items": c.tool_registry.list_page_mappings()}


@router.post("/batch", response_model=responses.InvokeToolsBatchResponse, response_model_exclude_unset=True)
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
        if defn is not None and defn.access_level == "propose_mutation":
            raise HTTPException(
                status_code=403,
                detail=f"安全边界拦截：开放 REST 网关不允许直接批量执行变更提案工具 [{item.tool}]，请在本地终端操作",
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


@router.post("/{tool_name}/invoke", response_model=responses.InvokeSingleToolResponse, response_model_exclude_unset=True)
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
    if defn.access_level == "propose_mutation":
        raise HTTPException(
            status_code=403,
            detail=f"安全边界拦截：开放 REST 网关不允许直接执行变更提案工具 [{tool_name}]，请在本地终端操作",
        )
    res = await c.tool_registry.execute(
        tool_name,
        req.arguments,
        timeout_override=req.timeout_sec,
    )
    return res.to_public_dict()
