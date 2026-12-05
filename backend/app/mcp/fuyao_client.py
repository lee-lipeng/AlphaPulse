"""同花顺·扶摇多域 MCP 客户端适配器（零付费免费开发者 Key 通道）。

实测官方分域 HTTP MCP 端点：
- `https://fuyao.aicubes.cn/mcp/a-share`（21 项：实时快照、历史行情、涨跌停池、连板天梯、龙虎榜、热股榜、飙升榜、竞价）
- `https://fuyao.aicubes.cn/mcp/a-share-index`（4 项：同花顺指数与板块成分股）
- `https://fuyao.aicubes.cn/mcp/fund`（36 项：场内基金/ETF 净值、份额、持仓与资讯）
- `https://fuyao.aicubes.cn/mcp/meta`（2 项：全市场标的检索）
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from app.core.http import shared_http_pool

FUYAO_MCP_DOMAINS = ("a-share", "a-share-index", "fund", "meta")


class FuyaoMcpClient:
    """消费同花顺扶摇多域 MCP HTTP 端点的异步客户端。"""

    def __init__(
        self,
        base_mcp_url: str = "https://fuyao.aicubes.cn/mcp",
        api_key: str | None = None,
    ) -> None:
        self._base_url = base_mcp_url.rstrip("/")
        self._api_key = (api_key or "").strip()

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

    def configure(self, api_key: str | None, base_mcp_url: str | None = None) -> None:
        self._api_key = (api_key or "").strip()
        if base_mcp_url:
            self._base_url = base_mcp_url.rstrip("/")

    async def call_tool(
        self, domain: str, tool_name: str, arguments: dict[str, Any] | None = None, timeout: float = 6.0
    ) -> dict[str, Any]:
        """调用指定同花顺扶摇 MCP 域下的工具并解包 structuredContent/text JSON。"""
        if not self._api_key:
            raise RuntimeError("未配置同花顺扶摇 API Key")
        url = f"{self._base_url}/{domain.lstrip('/')}"
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "X-api-key": self._api_key,
        }
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments or {}},
        }
        client = shared_http_pool.get_client()
        payload: dict[str, Any] = {}
        for attempt in range(2):
            try:
                resp = await client.post(
                    url,
                    json=body,
                    headers=headers,
                    timeout=httpx.Timeout(timeout, connect=2.0),
                )
                if getattr(resp, "status_code", 200) in (429, 502, 503, 504) and attempt == 0:
                    await asyncio.sleep(0.25)
                    continue
                resp.raise_for_status()
                payload = resp.json()
                break
            except (httpx.TimeoutException, httpx.TransportError):
                if attempt == 0:
                    await asyncio.sleep(0.22)
                    continue
                raise
        if "error" in payload:
            raise RuntimeError(str(payload["error"]))
        res = payload.get("result") or {}
        if isinstance(res.get("structuredContent"), dict):
            return res["structuredContent"]
        content_list = res.get("content") or []
        if content_list and isinstance(content_list[0], dict) and content_list[0].get("text"):
            return json.loads(content_list[0]["text"])
        return res

    async def probe(self) -> dict[str, Any]:
        """并发探测同花顺扶摇四大核心 MCP 域（a-share / a-share-index / fund / meta）并汇总工具清单。"""
        if not self._api_key:
            return {
                "configured": False,
                "online": False,
                "endpoint": self._base_url,
                "tools": [],
                "domains": {},
                "message": "尚未配置同花顺·扶摇免费 API Key（可在系统配置页填入后启用扶摇 60+ 项官方 MCP 工具）",
            }

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "X-api-key": self._api_key,
        }
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}

        async def _probe_domain(dom: str) -> tuple[str, list[dict[str, Any]]]:
            try:
                client = shared_http_pool.get_client()
                resp = await client.post(
                    f"{self._base_url}/{dom}",
                    json=body,
                    headers=headers,
                    timeout=httpx.Timeout(4.5, connect=2.0),
                )
                resp.raise_for_status()
                tools = (resp.json().get("result") or {}).get("tools") or []
                return dom, [
                    {
                        "domain": dom,
                        "name": str(t.get("name") or ""),
                        "description": str(t.get("description") or "")[:140],
                    }
                    for t in tools
                ]
            except Exception:  # noqa: BLE001
                return dom, []

        pairs = await asyncio.gather(*[_probe_domain(d) for d in FUYAO_MCP_DOMAINS])
        all_tools: list[dict[str, Any]] = []
        domain_counts: dict[str, int] = {}
        for dom, tlist in pairs:
            domain_counts[dom] = len(tlist)
            all_tools.extend(tlist)

        online = len(all_tools) > 0
        return {
            "configured": True,
            "online": online,
            "endpoint": self._base_url,
            "tools": all_tools,
            "domains": domain_counts,
            "message": (
                f"同花顺·扶摇 MCP 已连通，共发现 {len(all_tools)} 项官方金融工具"
                f"（a-share:{domain_counts.get('a-share', 0)} / index:{domain_counts.get('a-share-index', 0)}"
                f" / fund:{domain_counts.get('fund', 0)} / meta:{domain_counts.get('meta', 0)}）"
                if online
                else "扶摇 MCP 暂未连通，请检查 Key 有效性或网络连接（已保持本地免费引擎运行）"
            ),
        }
