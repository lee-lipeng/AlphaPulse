"""AlphaPulse 标准 MCP Stdio 传输桥接器（供 Claude Desktop / Cursor / 其他本地项目以子进程接入）。

支持两种运行模式：
1. 轻量代理模式（默认）：通过本机 HTTP 将 stdin 的 JSON-RPC 2.0 帧转发至运行中的 AlphaPulse 后端
   `/api/v1/mcp/rpc`，零冷启动耗时且共享同一份内存缓存与 DuckDB 连接；
2. 独立进程模式（`--standalone`）：在当前进程内直接启动 `AppContainer`，无需预先启动 HTTP 服务。
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

import httpx
from loguru import logger


def _configure_stderr_logging() -> None:
    """确保所有日志严格输出至 stderr，避免污染 MCP stdout 协议流。"""
    logger.remove()
    logger.add(sys.stderr, level="WARNING")


def _write_jsonrpc_line(obj: dict[str, Any] | list[dict[str, Any]]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


async def run_mcp_stdio(
    *,
    rpc_url: str | None = None,
    api_key: str = "",
    standalone: bool = False,
) -> None:
    """运行基于 stdin/stdout 的行分隔 JSON-RPC 2.0 MCP 服务循环。"""
    _configure_stderr_logging()

    container = None
    http_client: httpx.AsyncClient | None = None
    try:
        if standalone:
            from app.container import AppContainer

            container = AppContainer()
            await container.startup()
        else:
            from app.core.config import get_settings

            rpc_url = rpc_url or get_settings().mcp_rpc_url
            headers = {"Content-Type": "application/json"}
            if api_key.strip():
                headers["Authorization"] = f"Bearer {api_key.strip()}"
            http_client = httpx.AsyncClient(
                headers=headers,
                timeout=httpx.Timeout(60.0, connect=5.0),
                trust_env=False,
            )

        loop = asyncio.get_running_loop()
        while True:
            raw_line = await loop.run_in_executor(None, sys.stdin.readline)
            if not raw_line:
                break
            line = raw_line.strip()
            if not line:
                continue

            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                _write_jsonrpc_line(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"Parse error: {exc}"},
                    }
                )
                continue

            if standalone and container is not None:
                resp = await container.mcp_server.handle_jsonrpc_payload(msg)
                if resp is not None:
                    _write_jsonrpc_line(resp)
            elif http_client is not None:
                try:
                    r = await http_client.post(rpc_url, json=msg)
                    if r.status_code == 202 or not r.content:
                        continue
                    r.raise_for_status()
                    _write_jsonrpc_line(r.json())
                except Exception as exc:  # noqa: BLE001
                    req_id = msg.get("id") if isinstance(msg, dict) else None
                    if isinstance(msg, dict) and str(msg.get("method") or "").startswith("notifications/"):
                        continue
                    _write_jsonrpc_line(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {
                                "code": -32000,
                                "message": f"无法连接 AlphaPulse HTTP MCP 端点 ({rpc_url}): {exc}",
                            },
                        }
                    )
    finally:
        if http_client is not None:
            await http_client.aclose()
        if container is not None:
            await container.shutdown()
