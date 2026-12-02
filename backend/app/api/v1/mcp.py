"""Phase 4 双向 MCP 协议端点（对外暴露 AlphaPulse MCP Server + 探测同花顺扶摇 MCP）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, Response

from app.api.v1.tools import verify_external_api_key
from app.container import get_container
from app.mcp.server import MCP_PROTOCOL_VERSION, SUPPORTED_PROTOCOL_VERSIONS

router = APIRouter(prefix="/mcp", tags=["Phase4 双向 MCP 生态"])


@router.get("/status")
async def get_mcp_status() -> dict[str, Any]:
    """返回 AlphaPulse 本地 MCP Server 端点信息、全量工具/资源/提示词清单及多形态客户端接入配置。"""
    c = get_container()
    base_url = f"http://{c.settings.host}:{c.settings.port}"
    rpc_url = f"{base_url}/api/v1/mcp/rpc"
    tools_rest_url = f"{base_url}/api/v1/tools"
    openai_schema_url = f"{base_url}/api/v1/tools/openai-schema"
    auth_required = bool((c.settings.external_api_key or "").strip())

    # 合并标准 MCP 工具 Schema 与分类/页面元信息（保持与既有前端字段完全兼容）
    catalog_by_name = {item["name"]: item for item in c.tool_registry.to_catalog_items()}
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
                "builtin": meta.get("builtin", True),
            }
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
        "openai_schema_endpoint": openai_schema_url,
        "auth_required": auth_required,
        "tools": enriched_tools,
        "resources": c.mcp_server.list_resources(),
        "resource_templates": c.mcp_server.list_resource_templates(),
        "prompts": c.mcp_server.list_prompts(),
        "pages": c.tool_registry.list_page_mappings(),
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
            "discover_tools": f"GET {tools_rest_url}",
            "openai_schema": f"GET {openai_schema_url}",
            "invoke_single": {
                "method": "POST",
                "url": f"{tools_rest_url}/get_sentiment_cycle/invoke",
                "body": {"arguments": {"include_pools": True, "pool_limit": 20}},
            },
            "invoke_batch": {
                "method": "POST",
                "url": f"{tools_rest_url}/batch",
                "body": {
                    "calls": [
                        {"tool": "get_spot_quote", "arguments": {"symbols": ["600519.SH"]}},
                        {"tool": "get_news_catalyst", "arguments": {"symbol": "600519.SH", "limit": 5}},
                    ]
                },
            },
        },
    }


@router.post("/rpc")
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


@router.get("/fuyao/probe")
async def probe_fuyao_mcp() -> dict[str, Any]:
    """探测同花顺·扶摇远端 MCP 连通性与可用工具列表。"""
    return await get_container().fuyao_mcp.probe()
