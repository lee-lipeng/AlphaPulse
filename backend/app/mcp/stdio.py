"""仅向主后端转发 MCP 请求，代理不初始化存储或调度。"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any
from urllib.parse import urlsplit

import httpx
from loguru import logger

from app import API_PREFIX

_RPC_PATH = f"{API_PREFIX}/mcp/rpc"


def _configure_stderr_logging() -> None:
    """确保所有日志严格输出至 stderr，避免污染 MCP stdout 协议流。"""
    logger.remove()
    logger.add(sys.stderr, level="WARNING")


def _write_jsonrpc_line(obj: dict[str, Any] | list[dict[str, Any]]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def validate_endpoint(url: str) -> None:
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname not in {"127.0.0.1", "::1", "localhost"}
        or parsed.username is not None
        or parsed.path != _RPC_PATH
        or parsed.query or parsed.fragment
    ):
        raise ValueError(f"stdio 仅允许转发到本机主服务的 {_RPC_PATH}")


async def run_mcp_stdio(
    *,
    rpc_url: str | None = None,
    api_key: str = "",
) -> None:
    """运行基于 stdin/stdout 的行分隔 JSON-RPC 2.0 MCP 服务循环。"""
    _configure_stderr_logging()

    http_client = None
    try:
        from app.core.config import get_settings

        rpc_url = rpc_url or get_settings().mcp_rpc_url
        validate_endpoint(rpc_url)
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
                            "message": f"请启动新版 AlphaPulse 主服务并检查 MCP 端点 ({rpc_url}): {exc}",
                        },
                    }
                )
    finally:
        if http_client is not None:
            await http_client.aclose()
