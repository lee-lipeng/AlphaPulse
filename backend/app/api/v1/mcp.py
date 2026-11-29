"""Phase 4 双向 MCP 协议端点（对外暴露 AlphaPulse MCP Server + 探测同花顺扶摇 MCP）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.container import get_container

router = APIRouter(prefix="/mcp", tags=["Phase4 双向 MCP 生态"])


@router.get("/status")
async def get_mcp_status() -> dict[str, Any]:
    """返回 AlphaPulse 本地 MCP Server 端点信息、对外暴露的工具清单及客户端接入示例配置。"""
    c = get_container()
    base_url = f"http://{c.settings.host}:{c.settings.port}"
    rpc_url = f"{base_url}/api/v1/mcp/rpc"
    return {
        "server_name": "alphapulse-mcp",
        "protocol_version": "2024-11-05",
        "rpc_endpoint": rpc_url,
        "tools": c.mcp_server.list_tools(),
        "client_snippet": {
            "mcpServers": {
                "alphapulse": {
                    "type": "streamable-http",
                    "url": rpc_url,
                }
            }
        },
    }


@router.post("/rpc")
async def handle_mcp_jsonrpc(payload: dict[str, Any]) -> dict[str, Any]:
    """标准 MCP JSON-RPC 2.0 入口（支持 initialize / ping / tools/list / tools/call）。"""
    return await get_container().mcp_server.handle_jsonrpc(payload)


@router.get("/fuyao/probe")
async def probe_fuyao_mcp() -> dict[str, Any]:
    """探测同花顺·扶摇远端 MCP 连通性与可用工具列表。"""
    return await get_container().fuyao_mcp.probe()
