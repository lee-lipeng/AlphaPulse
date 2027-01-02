"""Phase 4 双向 MCP 协议端点（对外暴露 AlphaPulse MCP Server + 探测同花顺扶摇 MCP）。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Response

from app.api.v1.tools import verify_external_api_key
from app.container import get_container
from app.core.http import push2_cooldown_guard
from app.core.net_guard import check_external_api_key
from app.mcp.server import MCP_PROTOCOL_VERSION, SUPPORTED_PROTOCOL_VERSIONS
from app.operations.actions import current_owner
from app.operations.scope import public_only
from app.schemas import mcp as responses

router = APIRouter(prefix="/mcp", tags=["Phase4 双向 MCP 生态"])


def _rest_examples(base_url: str, tools: list[dict[str, Any]]) -> dict[str, Any]:
    """从本次发布的参数契约挑选示例，缺少必填示例的工具留给用户手动调参。"""
    gateway = f"{base_url}/api/v1/extensions"
    result: dict[str, Any] = {
        "directory": {"method": "GET", "url": f"{base_url}/api/v1/mcp/status", "fields": ["tools", "extension_tools"]}
    }
    calls = []
    for row in tools:
        schema = row["inputSchema"]
        required = schema.get("required", [])
        props = schema.get("properties", {})
        if all(props.get(k, {}).get("examples") for k in required):
            calls.append({"tool": row["name"], "arguments": {k: props[k]["examples"][0] for k in required}})
    if calls:
        # 目录扩充后，示例优先选取轻量查询，避免默认试调触发多个深度数据源请求。
        preferred = {"market_batch_quotes": 0, "market_search_securities": 1, "macro_catalog": 2}
        calls.sort(key=lambda call: preferred.get(call["tool"], len(preferred)))
        first = calls[0]
        result["read"] = {
            "method": "POST", "url": f"{gateway}/{first['tool']}/read", "body": {"arguments": first["arguments"]},
        }
        result["batch"] = {"method": "POST", "url": f"{gateway}/batch", "body": {"calls": calls[:3]}}
    return result


def _local_diagnostics(c, runtime_stats: dict[str, Any]) -> dict[str, Any]:
    """外部工具目录不附带本机源状态、调用统计和远程连接信息。"""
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

    return {
        "data_sources_summary": data_sources_summary,
        "tool_runtime": {
            "total_calls": runtime_stats.get("total_calls", 0),
            "ok_calls": runtime_stats.get("ok_calls", 0),
            "error_calls": runtime_stats.get("error_calls", 0),
            "coalesced_calls": runtime_stats.get("coalesced_calls", 0),
            "avg_duration_ms": runtime_stats.get("avg_duration_ms", 0.0),
        },
        "fuyao_mcp": fuyao_local,
    }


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
    interactive = bool(current_owner.get()) and not public_only.get()
    definitions = c.tool_registry.data_catalog(interactive=interactive, extension_access=extension_access)
    runtime_stats = (
        c.tool_registry.get_runtime_stats()
        if interactive and hasattr(c.tool_registry, "get_runtime_stats")
        else {}
    )
    by_tool_stats = runtime_stats.get("by_tool") or {}
    enriched_tools: list[dict[str, Any]] = []
    extension_tools: list[dict[str, Any]] = []
    local_tools: list[dict[str, Any]] = []
    for tool in definitions:
        row = tool.to_catalog_dict()
        if interactive:
            row["runtime"] = by_tool_stats.get(tool.name)
        if tool.mcp_readable:
            enriched_tools.append({**row, **tool.to_mcp_tool()})
        elif tool.gateway_readable:
            extension_tools.append(row)
        else:
            local_tools.append(row)

    http_entry: dict[str, Any] = {
        "type": "streamable-http",
        "url": rpc_url,
    }
    if auth_required:
        http_entry["headers"] = {"Authorization": "Bearer <YOUR_ALPHAPULSE_API_KEY>"}

    # 桌面版无需另装命令行工具。仅向交互终端提供已就绪的内置运行时路径。
    embedded = interactive and Path(sys.executable).with_name(".ready").is_file()
    stdio_args = ["-I", "-B", "-X", "utf8", "-m", "app.cli"] if embedded else []
    return {
        "server_name": "alphapulse-mcp",
        "protocol_version": MCP_PROTOCOL_VERSION,
        "supported_protocol_versions": list(SUPPORTED_PROTOCOL_VERSIONS),
        "rpc_endpoint": rpc_url,
        "tools_rest_endpoint": tools_rest_url,
        "auth_required": auth_required,
        **(_local_diagnostics(c, runtime_stats) if interactive else {}),
        "tools": enriched_tools,
        "extension_access": extension_access,
        "extension_tools": extension_tools,
        **({"local_tools": local_tools} if interactive else {}),
        "resources": c.mcp_server.list_resources(enriched_tools),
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
                    "command": sys.executable if embedded else "alphapulse",
                    "args": [*stdio_args, "mcp-stdio", "--url", rpc_url],
                    **({"env": {"ALPHAPULSE_EXTERNAL_API_KEY": "<YOUR_ALPHAPULSE_API_KEY>"}} if auth_required else {}),
                }
            }
        },
        "rest_examples": _rest_examples(base_url, enriched_tools),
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
