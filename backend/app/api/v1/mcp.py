"""Phase 4 双向 MCP 协议端点（对外暴露 AlphaPulse MCP Server + 探测同花顺扶摇 MCP）。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Response

from app.api.v1.tools import verify_external_api_key
from app.container import get_container
from app.core.http import push2_cooldown_guard
from app.core.net_guard import check_external_api_key
from app.mcp.server import MCP_PROTOCOL_VERSION, SUPPORTED_PROTOCOL_VERSIONS
from app.schemas import mcp as responses

router = APIRouter(prefix="/mcp", tags=["Phase4 双向 MCP 生态"])


@router.get("/status", openapi_extra={"x-external": True}, response_model=responses.GetMcpStatusResponse, response_model_exclude_unset=True)
async def get_mcp_status(
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> dict[str, Any]:
    """返回 AlphaPulse 本地 MCP Server 端点信息、全量工具/资源/提示词清单及多形态客户端接入配置。"""
    c = get_container()
    base_url = c.settings.local_api_url
    rpc_url = c.settings.mcp_rpc_url
    tools_rest_url = f"{base_url}/api/v1/extensions"
    auth_required = bool((c.settings.external_api_key or "").strip())

    # 非交互调用方也须先通过外部鉴权，扩展参数沿用 REST 网关的发布条件。
    extension_access = check_external_api_key(c.settings.external_api_key, authorization, x_api_key)
    definitions = c.tool_registry.list_definitions()
    catalog_by_name = {tool.name: tool.to_catalog_dict() for tool in definitions if tool.external}
    runtime_stats = (
        c.tool_registry.get_runtime_stats()
        if hasattr(c.tool_registry, "get_runtime_stats")
        else {"total_calls": 0, "ok_calls": 0, "error_calls": 0, "coalesced_calls": 0, "avg_duration_ms": 0.0, "by_tool": {}}
    )
    by_tool_stats = runtime_stats.get("by_tool") or {}
    enriched_tools: list[dict[str, Any]] = []
    for t in c.mcp_server.list_tools():
        meta = catalog_by_name.get(t["name"], {})
        enriched_tools.append(
            {
                **t,
                "label": meta.get("label", t["name"]),
                "category": meta.get("category", "market"),
                "pages": meta.get("pages", []),
                "tags": meta.get("tags", []),
                "read_only": meta.get("read_only", True),
                "access_level": meta.get("access_level", "read_only"),
                "builtin": meta.get("builtin", True),
                "runtime": by_tool_stats.get(t["name"]),
                "mcp_exposed": True,
            }
        )

    extension_tools = [
        {
            **tool.to_catalog_dict(),
            "mcp_exposed": False,
            "runtime": by_tool_stats.get(tool.name),
        }
        for tool in definitions
        if extension_access and tool.gateway_readable and not tool.external
    ]

    # 汇总已注册数据源实时健康状态与东财 push2 限流保护守卫
    raw_providers = (
        c.data_router.get_health_snapshot()
        if hasattr(c.data_router, "get_health_snapshot")
        else []
    )
    provider_cards: list[dict[str, Any]] = []
    healthy_count = 0
    for p in raw_providers:
        h = p.get("health") or {}
        state = str(h.get("state") or "closed")
        is_ok = bool(p.get("enabled", True)) and bool(p.get("available", True)) and state == "closed"
        if is_ok:
            healthy_count += 1
        provider_cards.append(
            {
                "provider_id": p.get("provider_id"),
                "name": p.get("name"),
                "short_name": p.get("short_name") or p.get("name"),
                "description": p.get("description", ""),
                "scan_markets": p.get("scan_markets", []),
                "priority": p.get("priority"),
                "enabled": bool(p.get("enabled", True)),
                "available": bool(p.get("available", True)),
                "circuit_state": state,
                "total_calls": int(h.get("total_calls") or 0),
                "total_failures": int(h.get("total_failures") or 0),
                "success_rate": float(h.get("success_rate") if h.get("success_rate") is not None else 100.0),
                "avg_latency_ms": float(h.get("avg_latency_ms") or 0.0),
                "capabilities": list(p.get("capabilities") or []),
                "last_error": "最近一次请求异常，详情见本机日志" if h.get("last_error") else "",
            }
        )
    data_sources_summary = {
        "healthy_count": healthy_count,
        "total_count": len(provider_cards),
        "push2_cooldown": push2_cooldown_guard.status_dict(),
        "providers": provider_cards,
    }
    fuyao_local = (
        c.fuyao_mcp.get_local_status()
        if hasattr(c.fuyao_mcp, "get_local_status")
        else {"configured": bool(c.fuyao_mcp.is_configured)}
    )

    http_entry: dict[str, Any] = {
        "type": "streamable-http",
        "url": rpc_url,
    }
    if auth_required:
        http_entry["headers"] = {"Authorization": "Bearer <YOUR_ALPHAPULSE_API_KEY>"}

    return {
        "server_name": "alphapulse-mcp",
        "protocol_version": MCP_PROTOCOL_VERSION,
        "supported_protocol_versions": list(SUPPORTED_PROTOCOL_VERSIONS),
        "rpc_endpoint": rpc_url,
        "tools_rest_endpoint": tools_rest_url,
        "auth_required": auth_required,
        "data_sources_summary": data_sources_summary,
        "tool_runtime": {
            "total_calls": runtime_stats.get("total_calls", 0),
            "ok_calls": runtime_stats.get("ok_calls", 0),
            "error_calls": runtime_stats.get("error_calls", 0),
            "coalesced_calls": runtime_stats.get("coalesced_calls", 0),
            "avg_duration_ms": runtime_stats.get("avg_duration_ms", 0.0),
        },
        "fuyao_mcp": fuyao_local,
        "tools": enriched_tools,
        "extension_access": extension_access,
        "extension_tools": extension_tools,
        "resources": c.mcp_server.list_resources(),
        "resource_templates": c.mcp_server.list_resource_templates(),
        "prompts": c.mcp_server.list_prompts(),
        "pages": [],
        "client_snippet": {
            "mcpServers": {
                "alphapulse": http_entry,
            }
        },
        "stdio_snippet": {
            "mcpServers": {
                "alphapulse": {
                    "command": "alphapulse",
                    "args": ["mcp-stdio", "--url", rpc_url],
                }
            }
        },
        "rest_examples": {
            "directory": {"method": "GET", "url": f"{base_url}/api/v1/mcp/status", "fields": ["tools", "extension_tools"]},
            "read": {
                "method": "POST", "url": f"{tools_rest_url}/market_batch_quotes/read",
                "body": {"arguments": {"symbols": "600519.SH"}},
            },
            "batch": {
                "method": "POST", "url": f"{tools_rest_url}/batch",
                "body": {"calls": [{"tool": "macro_catalog", "arguments": {}}]},
            },
        },
    }


@router.post("/rpc", openapi_extra={"x-external": True})
async def handle_mcp_jsonrpc(
    payload: dict[str, Any] | list[dict[str, Any]],
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> Any:
    """标准 MCP JSON-RPC 2.0 入口（支持 tools / resources / prompts / notifications / batch）。"""
    verify_external_api_key(authorization, x_api_key)
    resp = await get_container().mcp_server.handle_jsonrpc_payload(payload)
    if resp is None:
        return Response(status_code=202)
    return resp


@router.get("/fuyao/probe", response_model=responses.ProbeFuyaoMcpResponse, response_model_exclude_unset=True)
async def probe_fuyao_mcp(
    force_refresh: bool = Query(default=False, description="是否跳过 5 分钟缓存强制重新探测扶摇六域 MCP"),
) -> dict[str, Any]:
    """探测同花顺·扶摇远端 MCP 连通性与可用工具列表。"""
    return await get_container().fuyao_mcp.probe(force_refresh=force_refresh)
