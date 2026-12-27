"""同花顺·扶摇六域 MCP 客户端适配器（零付费免费开发者 Key 通道）。

官方六大公开 HTTP MCP 端点（2026-12 Financial-API 契约）：
- `https://fuyao.aicubes.cn/mcp/a-share`（A 股行情、财务、估值、竞价、涨跌停、龙虎榜、热股榜、异动）
- `https://fuyao.aicubes.cn/mcp/a-share-index`（同花顺指数与板块目录、成分股、行情）
- `https://fuyao.aicubes.cn/mcp/fund`（公募基金/ETF 净值、波动、回测、持仓、份额与场内行情）
- `https://fuyao.aicubes.cn/mcp/meta`（全市场标的搜索、名称消歧与代码表）
- `https://fuyao.aicubes.cn/mcp/futures`（期货品种、合约、持仓、仓单、基差、日程与行情）
- `https://fuyao.aicubes.cn/mcp/options`（期权品种、合约与行情）

注：资讯与港股新股仅提供 REST API（由 `FuyaoProvider` 直连消费）。
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import date
from typing import Any

import httpx

from app.core.calendar import trading_calendar
from app.core.http import shared_http_pool

FUYAO_MCP_DOMAINS = ("a-share", "a-share-index", "fund", "meta", "futures", "options")


class FuyaoMcpClient:
    """消费同花顺扶摇六域 MCP HTTP 端点的异步客户端（含日限额短融与探测缓存）。"""

    def __init__(
        self,
        base_mcp_url: str = "https://fuyao.aicubes.cn/mcp",
        api_key: str | None = None,
    ) -> None:
        self._base_url = base_mcp_url.rstrip("/")
        self._api_key = (api_key or "").strip()
        self._daily_limited_date: date | None = None
        self._probe_cache: tuple[float, dict[str, Any]] | None = None
        self._probe_task: asyncio.Task[dict[str, Any]] | None = None

    @property
    def is_daily_limited(self) -> bool:
        return self._daily_limited_date == trading_calendar.today_cn()

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key) and not self.is_daily_limited

    def configure(self, api_key: str | None, base_mcp_url: str | None = None) -> None:
        self._api_key = (api_key or "").strip()
        if base_mcp_url:
            self._base_url = base_mcp_url.rstrip("/")
        self._daily_limited_date = None
        self._probe_cache = None
        self._probe_task = None

    def get_local_status(self) -> dict[str, Any]:
        """零网络开销返回扶摇远端 MCP 本地配置与最近一次探测缓存摘要。"""
        cached = self._probe_cache[1] if self._probe_cache is not None else None
        return {
            "configured": bool(self._api_key),
            "daily_limited": self.is_daily_limited,
            "endpoint": self._base_url,
            "cached_online": bool(cached.get("online")) if isinstance(cached, dict) else None,
            "cached_tool_count": len(cached.get("tools") or []) if isinstance(cached, dict) else 0,
            "cached_domains": dict(cached.get("domains") or {}) if isinstance(cached, dict) else {},
        }

    async def call_tool(
        self, domain: str, tool_name: str, arguments: dict[str, Any] | None = None, timeout: float = 6.0
    ) -> dict[str, Any]:
        """调用指定同花顺扶摇 MCP 域下的工具并解包 structuredContent/text JSON。"""
        if not self._api_key:
            raise RuntimeError("未配置同花顺扶摇 API Key")
        if self.is_daily_limited:
            raise RuntimeError("同花顺扶摇今日调用额度已达上限 (daily_limited)")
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
                status_code = getattr(resp, "status_code", 200)
                if status_code == 429:
                    raw_text = ""
                    try:
                        raw_text = str(resp.text or "").lower()
                    except Exception:  # noqa: BLE001
                        raw_text = ""
                    if "daily_limited" in raw_text:
                        self._daily_limited_date = trading_calendar.today_cn()
                        raise RuntimeError("同花顺扶摇今日调用额度已达上限 (daily_limited)")
                    if attempt == 0:
                        await asyncio.sleep(0.35)
                        continue
                if status_code in (502, 503, 504) and attempt == 0:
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
            err_s = str(payload["error"])
            if "daily_limited" in err_s.lower():
                self._daily_limited_date = trading_calendar.today_cn()
            raise RuntimeError(err_s)
        res = payload.get("result") or {}
        if isinstance(res.get("structuredContent"), dict):
            unpacked = res["structuredContent"]
        else:
            content_list = res.get("content") or []
            if content_list and isinstance(content_list[0], dict) and content_list[0].get("text"):
                unpacked = json.loads(content_list[0]["text"])
            else:
                unpacked = res
        if (
            isinstance(unpacked, dict)
            and unpacked.get("code") == 4001
            and "daily_limited" in str(unpacked.get("message") or "").lower()
        ):
            self._daily_limited_date = trading_calendar.today_cn()
            raise RuntimeError(f"同花顺扶摇今日调用额度已达上限: {unpacked.get('message')}")
        return unpacked

    async def probe(self, *, force_refresh: bool = False) -> dict[str, Any]:
        """并发探测同花顺扶摇六大公开 MCP 域（a-share / a-share-index / fund / meta / futures / options）。"""
        if not self._api_key:
            return {
                "configured": False,
                "online": False,
                "endpoint": self._base_url,
                "tools": [],
                "domains": {},
                "message": "尚未配置同花顺·扶摇免费 API Key（可在系统配置页填入后启用扶摇六域 90+ 官方 MCP 工具及高速 REST 通道）",
            }
        if self.is_daily_limited:
            return {
                "configured": True,
                "online": False,
                "endpoint": self._base_url,
                "tools": [],
                "domains": {},
                "message": "同花顺·扶摇今日免费额度已达上限（daily_limited），系统已自动保持本地免费数据源无感运行，次日自动恢复",
            }
        if not force_refresh and self._probe_cache is not None:
            ts, cached_res = self._probe_cache
            if (time.monotonic() - ts) < 300.0:
                return cached_res

        # 并发单飞保护：连续点击探测或并发触发时合并为单次六域探测
        if not force_refresh and self._probe_task is not None and not self._probe_task.done():
            return await asyncio.shield(self._probe_task)

        async def _run_probe() -> dict[str, Any]:
            t_all = time.perf_counter()
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "X-api-key": self._api_key,
            }
            body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}

            async def _probe_domain(dom: str) -> tuple[str, list[dict[str, Any]], int]:
                t0 = time.perf_counter()
                try:
                    client = shared_http_pool.get_client()
                    resp = await client.post(
                        f"{self._base_url}/{dom}",
                        json=body,
                        headers=headers,
                        timeout=httpx.Timeout(4.0, connect=1.8),
                    )
                    resp.raise_for_status()
                    tools = (resp.json().get("result") or {}).get("tools") or []
                    return (
                        dom,
                        [
                            {
                                "domain": dom,
                                "name": str(t.get("name") or ""),
                                "description": str(t.get("description") or "")[:140],
                            }
                            for t in tools
                        ],
                        int((time.perf_counter() - t0) * 1000),
                    )
                except Exception:  # noqa: BLE001
                    return dom, [], int((time.perf_counter() - t0) * 1000)

            pairs = await asyncio.gather(*[_probe_domain(d) for d in FUYAO_MCP_DOMAINS])
            all_tools: list[dict[str, Any]] = []
            domain_counts: dict[str, int] = {}
            domain_latencies_ms: dict[str, int] = {}
            for dom, tlist, lat_ms in pairs:
                domain_counts[dom] = len(tlist)
                domain_latencies_ms[dom] = lat_ms
                all_tools.extend(tlist)

            online = len(all_tools) > 0
            total_ms = int((time.perf_counter() - t_all) * 1000)
            result = {
                "configured": True,
                "online": online,
                "endpoint": self._base_url,
                "tools": all_tools,
                "domains": domain_counts,
                "domain_latencies_ms": domain_latencies_ms,
                "total_duration_ms": total_ms,
                "message": (
                    f"同花顺·扶摇 MCP 六域已连通（{total_ms}ms），共发现 {len(all_tools)} 项官方金融工具"
                    f"（a-share:{domain_counts.get('a-share', 0)} / index:{domain_counts.get('a-share-index', 0)}"
                    f" / fund:{domain_counts.get('fund', 0)} / meta:{domain_counts.get('meta', 0)}"
                    f" / futures:{domain_counts.get('futures', 0)} / options:{domain_counts.get('options', 0)}）"
                    if online
                    else "扶摇 MCP 暂未连通，请检查 Key 有效性或网络连接（已保持本地免费引擎运行）"
                ),
            }
            if online:
                self._probe_cache = (time.monotonic(), result)
            return result

        task = asyncio.create_task(_run_probe())
        self._probe_task = task
        try:
            return await asyncio.shield(task)
        finally:
            if self._probe_task is task:
                self._probe_task = None
