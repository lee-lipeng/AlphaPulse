"""Phase 4 多智能体多空辩论、自然语言选股与双向 MCP 协议单元测试。"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from app.ai.agents import MultiAgentResearchService
from app.core.plugin_manager import PluginManager
from app.engines.etf_national import NationalEtfEngine
from app.engines.news_catalyst import NewsCatalystEngine
from app.engines.screener import ScreenerEngine
from app.engines.short_term import ShortTermEngine
from app.engines.technical import TechnicalEngine
from app.engines.trend_sides import TrendAndSidesEngine
from app.mcp.fuyao_client import FuyaoMcpClient
from app.mcp.server import AlphaPulseMcpServer
from app.notifiers.dispatcher import NotifierDispatcher
from app.providers.base import DailyBar, QuoteSnapshot
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake


class _StubRouter:
    async def fetch_spot_quotes(self, symbols: list[str], *, require_orderbook=False) -> tuple[list[QuoteSnapshot], str]:
        return [
            QuoteSnapshot(
                symbol=s,
                name=f"标的-{s}",
                price=16.5,
                prev_close=16.0,
                open=16.1,
                high=16.7,
                low=16.05,
                pct_chg=3.12,
                volume=1_800_000.0,
                amount=3_100_000_000.0,
            )
            for s in symbols
        ], "stub"

    async def fetch_daily_bars(
        self, symbol: str, start_date: date, end_date: date, is_index: bool = False, adjust: str = "qfq"
    ) -> tuple[list[DailyBar], str]:
        base = date.today() - timedelta(days=140)
        p = 10.0
        bars: list[DailyBar] = []
        for i in range(110):
            p = round(p * 1.0045, 4)
            bars.append(
                DailyBar(
                    symbol=symbol,
                    trade_date=base + timedelta(days=i),
                    open=round(p * 0.995, 4),
                    high=round(p * 1.01, 4),
                    low=round(p * 0.99, 4),
                    close=p,
                    volume=1_200_000.0,
                    amount=round(p * 1_200_000.0, 2),
                    pct_chg=0.45,
                )
            )
        return bars, "stub"


class _StubMarketSync:
    def __init__(self, router: _StubRouter) -> None:
        self._router = router

    async def ensure_daily_bars(
        self, symbol: str, lookback_days: int = 420, limit: int = 360, adjust: str = "qfq", force_refresh: bool = False
    ) -> tuple[pl.DataFrame, str]:
        bars, src = await self._router.fetch_daily_bars(
            symbol, date.today() - timedelta(days=lookback_days), date.today(), False, adjust
        )
        return pl.DataFrame([b.model_dump() for b in bars]).tail(limit), src


class _DummyLLMGateway:
    async def complete_text(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("offline test mode")


class _StubContainer:
    def __init__(self, router: Any, agent_service: Any, screener: Any, trend: Any, st: Any, etf: Any) -> None:
        self.data_router = router
        self.agent_service = agent_service
        self.screener_engine = screener
        self.trend_sides_engine = trend
        self.short_term_engine = st
        self.national_etf_engine = etf


@pytest.mark.asyncio
async def test_nl_to_dsl_compiler_and_multi_agent_dag(tmp_path: Path) -> None:
    """验证自然语言转透明 JSON DSL 编译与 7 节点多智能体多空辩论 DAG 流。"""
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'p4.db').as_posix()}")
    await db.initialize()
    try:
        router = _StubRouter()
        msync = _StubMarketSync(router)
        pm = PluginManager()
        tech = TechnicalEngine(pm)
        cache = MemoryTTLCache()
        from app.core.crypto import SecretCipher

        notifier = NotifierDispatcher(pm, db, SecretCipher(tmp_path / "master.key"))
        st = ShortTermEngine(router, lake, db, cache, notifier)
        trend = TrendAndSidesEngine(router, lake, msync, tech, cache)
        etf = NationalEtfEngine(router, lake, msync, cache)
        news = NewsCatalystEngine(router, db, cache)
        screener = ScreenerEngine(router, lake, db, msync, tech, pm, cache)

        svc = MultiAgentResearchService(_DummyLLMGateway(), st, trend, etf, news, screener)  # type: ignore[arg-type]

        # 1. 测试中文自然语言选股编译 -> 合法 DSL
        parsed = await svc.parse_natural_language_to_dsl(
            "找出站上20日线且均线多头排列、放量且成交额大于20亿、RSI在45到70之间的强势股",
            use_llm=False,
        )
        assert parsed["parser_mode"] == "rule_compiler"
        rules = parsed["dsl"]["rules"]
        fields = {r["field"] for r in rules}
        assert {"above_ma20", "ma_bullish", "volume_ratio", "amount_yi", "rsi14"}.issubset(fields)
        screener._validate_dsl(parsed["dsl"])

        # 2. 测试 7 节点多智能体多空辩论流式输出
        events: list[dict[str, Any]] = []
        async for evt in svc.stream_multi_agent_debate("688981.SH", use_llm=False):
            events.append(evt)

        roles = [e["role_id"] for e in events if e.get("type") == "agent_report"]
        assert len(roles) == 7
        assert set(roles[:4]) == {
            "technical_analyst",
            "capital_analyst",
            "sentiment_analyst",
            "news_analyst",
        }
        assert roles[4:6] == ["bull_advocate", "bear_advocate"]
        assert roles[6] == "chief_strategist"
        assert events[-1]["type"] == "done"

        # 3. 测试 AlphaPulse MCP Server JSON-RPC 2.0 协议
        stub_c = _StubContainer(router, svc, screener, trend, st, etf)
        mcp_srv = AlphaPulseMcpServer(stub_c)  # type: ignore[arg-type]

        init_resp = await mcp_srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert init_resp["result"]["serverInfo"]["name"] == "alphapulse-mcp"

        list_resp = await mcp_srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = {t["name"] for t in list_resp["result"]["tools"]}
        assert {"market_batch_quotes", "market_search_securities", "macro_catalog"} <= tool_names

        call_resp = await mcp_srv.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "market_batch_quotes", "arguments": {"symbols": "688981.SH"}},
            }
        )
        assert call_resp["result"]["isError"] is False
        assert "688981.SH" in call_resp["result"]["content"][0]["text"]

        err_resp = await mcp_srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 4, "method": "unknown/op"})
        assert err_resp["error"]["code"] == -32601

        # 4. 测试未配置 Key 时扶摇 MCP 客户端优雅降级提示
        fuyao_probe = await FuyaoMcpClient(api_key="").probe()
        assert fuyao_probe["configured"] is False
        assert fuyao_probe["online"] is False
    finally:
        await db.close()
        lake.close()
