"""统一数据工具注册表、AI Copilot Function Calling、升级版 MCP 协议与 Open REST 工具网关综合测试。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from httpx import ASGITransport, AsyncClient

from app.ai.copilot import CopilotAgentService
from app.container import AppContainer
from app.core.config import Settings
from app.core.plugin_manager import PluginCategory, PluginDescriptor
from app.main import create_app
from app.mcp.server import AlphaPulseMcpServer
from app.providers.base import DailyBar, QuoteSnapshot
from app.tools.base import BaseDataTool, serialize_tool_payload_for_llm
from app.tools.facade import resolve_symbol_or_name


class _CustomDemoTool(BaseDataTool):
    tool_name = "ext_demo_ping"
    label = "自定义扩展测试工具"
    category = "external"
    description = "验证通过 PluginCategory.TOOL 热注册到 AI/MCP/REST 的扩展能力"
    input_schema = {
        "type": "object",
        "properties": {"echo": {"type": "string", "default": "ok"}},
    }
    pages = ("overview",)
    tags = ("demo",)

    async def execute(self, container: Any, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"echo": str(arguments.get("echo") or "ok"), "app": container.settings.app_name}

    def summarize(self, result: dict[str, Any]) -> str:
        return f"回显 {result.get('echo')}"


def _make_stub_bars(symbol: str, count: int = 90) -> list[DailyBar]:
    base = date.today() - timedelta(days=count + 20)
    price = 1500.0 if symbol == "600519.SH" else 25.0
    out: list[DailyBar] = []
    for i in range(count):
        price = round(price * 1.003, 2)
        out.append(
            DailyBar(
                symbol=symbol,
                trade_date=base + timedelta(days=i),
                open=round(price * 0.996, 2),
                high=round(price * 1.012, 2),
                low=round(price * 0.992, 2),
                close=price,
                volume=120_000.0,
                amount=round(price * 120_000.0, 2),
                pct_chg=0.3,
                turnover_rate=1.5,
            )
        )
    return out


def _patch_container_offline_data(container: AppContainer, monkeypatch: pytest.MonkeyPatch) -> None:
    """将核心引擎的数据抓取方法替换为确定性离线桩，确保测试 <2s 内零外网稳定通过。"""

    async def _fake_spot_quotes(symbols: list[str]) -> tuple[list[QuoteSnapshot], str]:
        items: list[QuoteSnapshot] = []
        for s in symbols:
            name = "贵州茅台" if s == "600519.SH" else ("宁德时代" if s == "300750.SZ" else f"测试-{s}")
            price = 1688.0 if s == "600519.SH" else 235.5
            items.append(
                QuoteSnapshot(
                    symbol=s,
                    name=name,
                    price=price,
                    prev_close=round(price / 1.025, 2),
                    open=round(price * 0.99, 2),
                    high=round(price * 1.01, 2),
                    low=round(price * 0.985, 2),
                    pct_chg=2.5,
                    volume=250_000.0,
                    amount=420_000_000.0,
                    turnover_rate=1.85,
                    pe_ttm=24.5,
                    pb=6.8,
                )
            )
        return items, "stub_live"

    async def _fake_ensure_period_bars(
        symbol: str,
        period: str = "day",
        limit: int = 240,
        adjust: str = "qfq",
        force_refresh: bool = False,
    ) -> tuple[pl.DataFrame, str]:
        bars = _make_stub_bars(symbol, count=min(limit, 90))
        return pl.DataFrame([b.model_dump() for b in bars]), "stub_lake"

    async def _fake_sentiment_and_ladder(exclude_st: bool = True) -> dict[str, Any]:
        return {
            "data_status": "live",
            "session": "trading",
            "source": "stub_live",
            "exclude_st": exclude_st,
            "lhb_trade_date": "2026-12-01",
            "theme_lifecycles": [
                {"theme": "AI算力", "limit_up_count": 12, "max_board": 5, "stage": "主升发酵"}
            ],
            "regulatory_watch": [
                {"symbol": "002261.SZ", "name": "拓维信息", "boards": 5, "status": "临近异动"}
            ],
            "sentiment": {
                "score": 68.5,
                "stage": "发酵期",
                "up_ratio": 64.2,
                "limit_up_count": 62,
                "limit_down_count": 4,
                "broken_board_rate": 18.5,
                "max_continuous_board": 5,
                "position_advice": "60%-75% 顺势围绕主线操作",
                "strategy_hint": "聚焦 AI算力 龙头与低位补涨",
            },
            "ladder": [
                {
                    "boards": 5,
                    "label": "5连板",
                    "count": 1,
                    "promotion_rate": 50.0,
                    "stocks": [
                        {
                            "symbol": "002261.SZ",
                            "name": "拓维信息",
                            "price": 32.5,
                            "pct_chg": 10.02,
                            "continuous_boards": 5,
                            "theme": "AI算力",
                            "seal_amount": 380_000_000.0,
                            "first_seal_time": "09:32:10",
                        }
                    ],
                },
                {
                    "boards": 3,
                    "label": "3连板",
                    "count": 2,
                    "promotion_rate": 40.0,
                    "stocks": [
                        {
                            "symbol": "300474.SZ",
                            "name": "景嘉微",
                            "price": 88.2,
                            "pct_chg": 20.0,
                            "continuous_boards": 3,
                            "theme": "芯片国产替代",
                        }
                    ],
                },
            ],
            "pools": {
                "limit_up": [
                    {
                        "symbol": "002261.SZ",
                        "name": "拓维信息",
                        "price": 32.5,
                        "pct_chg": 10.02,
                        "continuous_boards": 5,
                        "theme": "AI算力",
                    },
                    {
                        "symbol": "300474.SZ",
                        "name": "景嘉微",
                        "price": 88.2,
                        "pct_chg": 20.0,
                        "continuous_boards": 3,
                        "theme": "芯片国产替代",
                    },
                ],
                "broken": [
                    {
                        "symbol": "000977.SZ",
                        "name": "浪潮信息",
                        "price": 51.0,
                        "pct_chg": 5.4,
                        "theme": "AI算力",
                    }
                ],
                "limit_down": [
                    {
                        "symbol": "600001.SH",
                        "name": "跌停样本",
                        "price": 8.1,
                        "pct_chg": -10.0,
                        "theme": "传统制造",
                    }
                ],
                "prev_limit_up": [],
            },
            "dragon_tiger": [
                {"symbol": "002261.SZ", "name": "拓维信息", "net_buy": 125_000_000.0, "reason": "三日涨幅偏离"}
            ],
            "history": [{"date": "2026-12-01", "score": 68.5, "limit_up_count": 62}],
        }

    async def _fake_news_feed(**kwargs: Any) -> dict[str, Any]:
        kw = str(kwargs.get("keyword") or "")
        sym = str(kwargs.get("symbol") or "")
        items = [
            {
                "id": 1,
                "source": "财联社电报 · 金十数据 共振",
                "title": "工信部发布新一代AI算力基础设施行动计划",
                "content": "加大国产智算芯片与高速互联集群部署力度。",
                "importance": "S",
                "sentiment": "bullish",
                "sentiment_score": 0.92,
                "symbols": ["002261.SZ", "600519.SH"],
                "themes": ["AI算力", "芯片国产替代"],
                "published_at": "2026-12-01 10:15:00",
            }
        ]
        if kw and kw not in items[0]["title"] and kw not in items[0]["content"]:
            items = []
        if sym and sym not in items[0]["symbols"]:
            items = []
        return {
            "stats": {"total": len(items), "s_count": len(items), "bullish": len(items)},
            "source_counts": {"财联社电报": len(items)},
            "available_sources": ["ALL", "财联社电报", "金十数据", "同花顺扶摇"],
            "items": items,
            "updated_at": "2026-12-01 10:20:00",
        }

    async def _fake_risk_scan(symbol: str, spot: Any = None) -> dict[str, Any]:
        return {
            "symbol": symbol,
            "name": "贵州茅台" if symbol == "600519.SH" else symbol,
            "risk_level": "green",
            "label": "绿灯常态安全",
            "summary": "未见退市、立案或重大减持高危公告。",
            "red_flags": [],
            "yellow_flags": [],
            "positive_catalysts": ["[2026-11-28] 公司实施股份回购进展公告"],
            "valuation": {"pe_ttm": 24.5, "pb": 6.8, "total_mv_yi": 21200.0},
            "announcements": [],
            "data_status": "live",
        }

    async def _fake_left_right(symbol: str) -> dict[str, Any]:
        return {
            "symbol": symbol,
            "name": "贵州茅台" if symbol == "600519.SH" else symbol,
            "theme": "白酒消费",
            "price": 1688.0,
            "pct_chg": 2.5,
            "verdict": "右侧多头占优",
            "left_side": {"score": 62.0, "knife_risk_triggered": False},
            "right_side": {"score": 78.5, "stop_loss_price": 1612.0, "target_price": 1820.0},
            "metrics": {"ma20": 1640.0, "rsi14": 61.2},
        }

    monkeypatch.setattr(container.data_router, "fetch_spot_quotes", _fake_spot_quotes)
    monkeypatch.setattr(container.market_sync, "ensure_period_bars", _fake_ensure_period_bars)
    monkeypatch.setattr(container.short_term_engine, "get_sentiment_and_ladder", _fake_sentiment_and_ladder)
    monkeypatch.setattr(container.news_engine, "get_news_feed", _fake_news_feed)
    monkeypatch.setattr(container.risk_engine, "scan_stock_risk", _fake_risk_scan)
    monkeypatch.setattr(container.trend_sides_engine, "analyze_left_right", _fake_left_right)


@pytest.mark.asyncio
async def test_tool_registry_plugin_extensibility_and_compaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证统一工具注册表、中文名称解析、连板完整四池、动态插件扩展与智能 JSON 压缩。"""
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    _patch_container_offline_data(container, monkeypatch)
    try:
        # 1. 验证全部核心内置工具与 14 页面映射均已就位
        builtin_names = {t.name for t in container.tool_registry.list_definitions()}
        assert len(builtin_names) >= 22
        assert {
            "search_securities",
            "get_spot_quote",
            "get_market_overview",
            "get_stock_kline_analysis",
            "get_stock_intraday_detail",
            "get_stock_fundamentals_and_risk",
            "get_stock_trade_plan",
            "analyze_left_right",
            "get_sentiment_cycle",
            "get_auction_radar",
            "get_anomaly_and_capital",
            "get_intraday_strategies",
            "get_national_etf_flow",
            "get_news_catalyst",
            "run_strategy_screener",
            "get_watchlist",
            "get_portfolio_overview",
            "get_daily_review",
            "get_page_snapshot",
            "query_fuyao_mcp",
        }.issubset(builtin_names)
        assert len(container.tool_registry.list_page_mappings()) == 18

        # 2. 验证中文简称/拼音/代码统一解析
        sym1, _ = await resolve_symbol_or_name(container, "贵州茅台")
        sym2, _ = await resolve_symbol_or_name(container, "gzmt")
        sym3, _ = await resolve_symbol_or_name(container, "600519")
        sym4, _ = await resolve_symbol_or_name(container, "沪指")
        assert sym1 == sym2 == sym3 == "600519.SH"
        assert sym4 == "000001.SH"

        # 3. 验证连板与情绪工具完整返回真实梯队、四池、龙虎榜及题材过滤
        sent_res = await container.tool_registry.execute(
            "get_sentiment_cycle", {"include_pools": True, "theme": "AI算力"}
        )
        assert sent_res.ok is True
        assert sent_res.data is not None
        assert sent_res.data["sentiment"]["max_continuous_board"] == 5
        assert sent_res.data["ladder"][0]["stocks"][0]["name"] == "拓维信息"
        assert len(sent_res.data["pools"]["limit_up"]) == 1
        assert sent_res.data["pools"]["limit_up"][0]["symbol"] == "002261.SZ"
        assert len(sent_res.data["dragon_tiger"]) == 1

        # 4. 验证外部插件扩展点 PluginCategory.TOOL 热注册与动态启停
        demo_tool = _CustomDemoTool()
        container.plugin_manager.register(
            PluginDescriptor(
                plugin_id=demo_tool.tool_name,
                name=demo_tool.label,
                category=PluginCategory.TOOL,
                builtin=False,
                description=demo_tool.description,
                instance=demo_tool,
            )
        )
        assert container.tool_registry.get_definition("ext_demo_ping") is not None
        assert any(t["name"] == "ext_demo_ping" for t in container.mcp_server.list_tools())
        ext_out = await container.tool_registry.execute("ext_demo_ping", {"echo": "hello"})
        assert ext_out.ok is True
        assert ext_out.data == {"echo": "hello", "app": "AlphaPulse"}

        # 禁用后立即从 AI / MCP / REST 隐藏
        container.plugin_manager.set_enabled(PluginCategory.TOOL, "ext_demo_ping", False)
        assert container.tool_registry.get_definition("ext_demo_ping") is None

        # 5. 验证 Token 预算智能结构化压缩始终产出合法 JSON
        huge_payload = {
            "summary": {"count": 500},
            "rows": [{"symbol": f"60{i:04d}.SH", "desc": "A" * 300} for i in range(200)],
        }
        compact_text, was_truncated = serialize_tool_payload_for_llm(huge_payload, max_chars=4000)
        assert was_truncated is True
        assert len(compact_text) <= 4000
        parsed_back = json.loads(compact_text)
        assert isinstance(parsed_back, dict)
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_copilot_function_calling_and_dual_fallbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证 Copilot 原生多轮并行 Function Calling、不支持 Tools 自动预取降级与离线真实数据降级。"""
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    _patch_container_offline_data(container, monkeypatch)
    try:
        # --- A. 原生多轮并行 Function Calling ---
        captured_messages: list[list[dict[str, Any]]] = []

        class _NativeFcGateway:
            async def stream_chat_round(
                self,
                messages: list[dict[str, Any]],
                *,
                tools: list[dict[str, Any]] | None = None,
                tier: str = "default",
                model_override: str | None = None,
                temperature: float = 0.25,
            ) -> AsyncIterator[dict[str, Any]]:
                captured_messages.append(list(messages))
                if len(captured_messages) == 1:
                    assert tools is not None and 0 < len(tools) <= 15
                    names = {item["function"]["name"] for item in tools}
                    assert {"get_sentiment_cycle", "get_stock_kline_analysis", "get_news_catalyst"} <= names
                    assert len(names) == len(tools)
                    # 第一轮并发调用：连板情绪 + 贵州茅台 K线 + AI算力消息
                    yield {
                        "type": "round_end",
                        "content": "",
                        "model": "mock/fc-model",
                        "tool_calls": [
                            {
                                "id": "tc_1",
                                "type": "function",
                                "function": {"name": "get_sentiment_cycle", "arguments": "{}"},
                            },
                            {
                                "id": "tc_2",
                                "type": "function",
                                "function": {
                                    "name": "get_stock_kline_analysis",
                                    "arguments": json.dumps({"symbol": "贵州茅台"}, ensure_ascii=False),
                                },
                            },
                            {
                                "id": "tc_3",
                                "type": "function",
                                "function": {
                                    "name": "get_news_catalyst",
                                    "arguments": json.dumps({"keyword": "AI算力"}, ensure_ascii=False),
                                },
                            },
                        ],
                    }
                else:
                    # 验证第二轮确实收到了 3 条真实 tool 消息
                    tool_msgs = [m for m in messages if m.get("role") == "tool"]
                    assert len(tool_msgs) == 3
                    joined = "\n".join(str(m.get("content")) for m in tool_msgs)
                    assert "拓维信息" in joined
                    assert "600519.SH" in joined
                    assert "工信部发布新一代AI算力" in joined
                    yield {"type": "text", "content": "今日情绪发酵期（68.5分），5连板龙头拓维信息；"}
                    yield {"type": "text", "content": "贵州茅台(600519.SH)现价1688.0元。"}
                    yield {"type": "round_end", "content": "done", "tool_calls": [], "model": "mock/fc-model"}

        copilot_fc = CopilotAgentService(container, _NativeFcGateway(), container.tool_registry)  # type: ignore[arg-type]
        events_fc: list[dict[str, Any]] = []
        async for ev in copilot_fc.stream_chat_events(
            question="结合今天连板数据、AI算力消息和贵州茅台帮我分析",
            page_context="连板与情绪",
            history=[{"role": "user", "content": "上一轮问候"}, {"role": "assistant", "content": "您好"}],
            page_state={"page_id": "sentiment", "exclude_st": True},
        ):
            events_fc.append(ev)

        assert events_fc[0]["type"] == "meta"
        tool_starts = [e for e in events_fc if e["type"] == "tool_start"]
        tool_results = [e for e in events_fc if e["type"] == "tool_result"]
        assert len(tool_starts) == 3
        assert len(tool_results) == 3
        assert all(r["ok"] is True for r in tool_results)
        # 验证历史对话被正确传入
        assert any(m.get("content") == "上一轮问候" for m in captured_messages[0])
        full_reply = "".join(e["content"] for e in events_fc if e["type"] == "delta")
        assert "拓维信息" in full_reply and "600519.SH" in full_reply
        assert events_fc[-1]["type"] == "done"
        assert events_fc[-1]["mode"] == "function_call"
        assert events_fc[-1]["tool_calls_count"] == 3

        # --- B. 模型不支持 Function Calling 自动切换智能预取降级 ---
        class _NoToolsGateway:
            async def stream_chat_round(
                self,
                messages: list[dict[str, Any]],
                *,
                tools: list[dict[str, Any]] | None = None,
                tier: str = "default",
                model_override: str | None = None,
                temperature: float = 0.25,
            ) -> AsyncIterator[dict[str, Any]]:
                if tools:
                    raise RuntimeError("BadRequestError: reasoning models do not support tools")
                last_user = str(messages[-1]["content"])
                assert "拓维信息" in last_user
                yield {"type": "text", "content": "已通过智能预取获取真实连板数据：拓维信息5连板。"}
                yield {"type": "round_end", "content": "", "tool_calls": [], "model": "mock/r1"}

        copilot_fb = CopilotAgentService(container, _NoToolsGateway(), container.tool_registry)  # type: ignore[arg-type]
        events_fb: list[dict[str, Any]] = []
        async for ev in copilot_fb.stream_chat_events(
            question="今天连板龙头是谁？涨停情绪怎么样？",
            page_context="连板与情绪",
        ):
            events_fb.append(ev)

        assert any(e["type"] == "tool_result" and e["tool"] == "get_sentiment_cycle" and e["ok"] for e in events_fb)
        assert events_fb[-1]["type"] == "done"
        assert events_fb[-1]["mode"] == "prefetch_fallback"

        # --- C. 完全离线降级依然拉取真实数据生成结构化速答 ---
        class _OfflineGateway:
            async def stream_chat_round(self, *args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
                raise ConnectionError("network unreachable")
                yield {}  # pragma: no cover

        copilot_off = CopilotAgentService(container, _OfflineGateway(), container.tool_registry)  # type: ignore[arg-type]
        events_off: list[dict[str, Any]] = []
        async for ev in copilot_off.stream_chat_events(
            question="查一下连板高度和贵州茅台最新价",
            page_context="市场全景",
        ):
            events_off.append(ev)

        off_text = "".join(e["content"] for e in events_off if e["type"] == "delta")
        assert "拓维信息" in off_text
        assert "贵州茅台" in off_text
        assert events_off[-1]["mode"] == "quant_fallback"
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_mcp_protocol_resources_prompts_and_open_rest_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证升级版 MCP（Tools/Resources/Prompts/Notifications/Batch）及 Open REST Tool Gateway + API Key 鉴权。"""
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
        host="::",
        port=18275,
        external_api_key="test-secret-key-999",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    _patch_container_offline_data(container, monkeypatch)

    monkeypatch.setattr("app.container._container", container)
    monkeypatch.setattr("app.api.v1.mcp.get_container", lambda: container)
    monkeypatch.setattr("app.api.v1.tools.get_container", lambda: container)
    monkeypatch.setattr("app.api.v1.agents.get_container", lambda: container)

    app = create_app()
    transport = ASGITransport(app=app)
    auth_headers = {"Authorization": "Bearer test-secret-key-999"}
    try:
        # 1. MCP Server 协议级验证
        mcp = AlphaPulseMcpServer(container, registry=container.tool_registry)
        init_r = await mcp.handle_jsonrpc(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}
        )
        assert init_r is not None
        assert init_r["result"]["protocolVersion"] == "2025-03-26"
        assert "resources" in init_r["result"]["capabilities"]
        assert "prompts" in init_r["result"]["capabilities"]

        # Notification 返回 None
        notif_r = await mcp.handle_jsonrpc({"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert notif_r is None

        # Resources list + read
        res_list = await mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "resources/list"})
        assert res_list is not None
        uris = {r["uri"] for r in res_list["result"]["resources"]}
        assert "alphapulse://market/sentiment" in uris
        assert "alphapulse://market/news" in uris

        res_read = await mcp.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "resources/read",
                "params": {"uri": "alphapulse://market/sentiment"},
            }
        )
        assert res_read is not None
        assert "拓维信息" in res_read["result"]["contents"][0]["text"]

        # Prompts list + get
        p_get = await mcp.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "prompts/get",
                "params": {"name": "deep_stock_analysis", "arguments": {"symbol": "贵州茅台"}},
            }
        )
        assert p_get is not None
        assert "贵州茅台" in p_get["result"]["messages"][0]["content"]["text"]

        # 2. HTTP Open REST Tool Gateway + API Key 鉴权验证
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 未带密钥应返回 401
            r_unauth = await client.get("/api/v1/tools")
            assert r_unauth.status_code == 401

            r_rpc_unauth = await client.post(
                "/api/v1/mcp/rpc", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}
            )
            assert r_rpc_unauth.status_code == 401

            # 携带 Bearer 密钥放行
            r_tools = await client.get("/api/v1/tools", headers=auth_headers)
            assert r_tools.status_code == 200
            body_tools = r_tools.json()
            assert body_tools["count"] >= 22

            r_schema = await client.get("/api/v1/tools/openai-schema", headers=auth_headers)
            assert r_schema.status_code == 200
            assert r_schema.json()["tools"][0]["type"] == "function"

            r_pages = await client.get("/api/v1/tools/pages", headers=auth_headers)
            assert r_pages.status_code == 200
            assert len(r_pages.json()["items"]) == 18

            # 单工具调用（X-API-Key 同样生效）
            r_invoke = await client.post(
                "/api/v1/tools/get_sentiment_cycle/invoke",
                json={"arguments": {"include_pools": True}},
                headers={"X-API-Key": "test-secret-key-999"},
            )
            assert r_invoke.status_code == 200
            inv = r_invoke.json()
            assert inv["ok"] is True
            assert inv["data"]["ladder"][0]["stocks"][0]["name"] == "拓维信息"

            # 并发批量调用
            r_batch = await client.post(
                "/api/v1/tools/batch",
                json={
                    "calls": [
                        {"tool": "get_spot_quote", "arguments": {"symbols": ["贵州茅台"]}},
                        {"tool": "get_news_catalyst", "arguments": {"keyword": "AI算力"}},
                        {"tool": "get_page_snapshot", "arguments": {"page": "连板与情绪"}},
                    ]
                },
                headers=auth_headers,
            )
            assert r_batch.status_code == 200
            batch_body = r_batch.json()
            assert batch_body["total"] == 3
            assert batch_body["ok_count"] == 3

            # MCP HTTP 状态与通知帧 202
            r_status = await client.get("/api/v1/mcp/status")
            assert r_status.status_code == 200
            st_body = r_status.json()
            assert st_body["auth_required"] is True
            assert st_body["rpc_endpoint"] == "http://[::1]:18275/api/v1/mcp/rpc"
            assert st_body["tools_rest_endpoint"] == "http://[::1]:18275/api/v1/tools"
            assert st_body["stdio_snippet"]["mcpServers"]["alphapulse"]["args"][-1] == st_body["rpc_endpoint"]
            assert len(st_body["resources"]) >= 10

            r_notif = await client.post(
                "/api/v1/mcp/rpc",
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                headers=auth_headers,
            )
            assert r_notif.status_code == 202

            # MCP Batch JSON-RPC
            r_mcp_batch = await client.post(
                "/api/v1/mcp/rpc",
                json=[
                    {"jsonrpc": "2.0", "id": 10, "method": "ping"},
                    {
                        "jsonrpc": "2.0",
                        "id": 11,
                        "method": "tools/call",
                        "params": {"name": "get_spot_quote", "arguments": {"symbols": ["600519.SH"]}},
                    },
                ],
                headers=auth_headers,
            )
            assert r_mcp_batch.status_code == 200
            arr = r_mcp_batch.json()
            assert len(arr) == 2
            assert arr[1]["result"]["structuredContent"]["items"][0]["symbol"] == "600519.SH"

            # 3. 端到端验证 /api/v1/agents/copilot/stream SSE 协议（使用离线网关降级仍产出真实工具事件与数据）
            async def _offline_round(*args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
                raise ConnectionError("offline sse test")
                yield {}  # pragma: no cover

            monkeypatch.setattr(container.llm_gateway, "stream_chat_round", _offline_round)
            r_sse = await client.post(
                "/api/v1/agents/copilot/stream",
                json={
                    "question": "帮我看一下今天连板天梯和贵州茅台",
                    "page_context": "连板与情绪",
                    "focus_symbol": "600519.SH",
                    "page_state": {"page_id": "sentiment"},
                },
            )
            assert r_sse.status_code == 200
            sse_lines = [
                json.loads(line[5:].strip())
                for line in r_sse.text.splitlines()
                if line.startswith("data:")
            ]
            sse_types = [ev["type"] for ev in sse_lines]
            assert sse_types[0] == "meta"
            assert "tool_start" in sse_types
            assert "tool_result" in sse_types
            assert "delta" in sse_types
            assert sse_types[-1] == "done"
            sse_text = "".join(ev.get("content", "") for ev in sse_lines if ev["type"] == "delta")
            assert "拓维信息" in sse_text
            assert "贵州茅台" in sse_text
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_tool_registry_readonly_singleflight_telemetry_and_mcp_mutation_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证只读工具并发单飞合并、运行遥测、MCP 变更写工具拦截与 /mcp/status 数据源健康汇总。"""
    import asyncio

    from app.tools.base import ToolDefinition

    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    monkeypatch.setattr("app.container._container", container)
    monkeypatch.setattr("app.api.v1.mcp.get_container", lambda: container)
    monkeypatch.setattr("app.api.v1.tools.get_container", lambda: container)

    call_count = 0

    async def _slow_readonly(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        nonlocal call_count
        call_count += 1
        await asyncio.sleep(0.06)
        return {"echo": args.get("q", ""), "run_no": call_count}

    async def _mutation_tool(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        return {"mutated": True}

    container.tool_registry.register(
        ToolDefinition(
            name="test_sf_readonly",
            label="单飞只读测试工具",
            category="system",
            description="用于验证只读单飞合并",
            input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
            handler=_slow_readonly,
            read_only=True,
            access_level="read_only",
        )
    )
    container.tool_registry.register(
        ToolDefinition(
            name="test_blocked_mutation",
            label="受限变更提案工具",
            category="system",
            description="外部 MCP 禁止直接调用",
            input_schema={"type": "object", "properties": {}},
            handler=_mutation_tool,
            read_only=False,
            access_level="propose_mutation",
        )
    )

    try:
        # 1. 3 个并发只读调用应合并为 1 次底层执行
        results = await asyncio.gather(
            container.tool_registry.execute("test_sf_readonly", {"q": "alpha"}),
            container.tool_registry.execute("test_sf_readonly", {"q": "alpha"}),
            container.tool_registry.execute("test_sf_readonly", {"q": "alpha"}),
        )
        assert call_count == 1
        assert all(r.ok and r.data == {"echo": "alpha", "run_no": 1} for r in results)

        rt = container.tool_registry.get_runtime_stats()
        assert rt["coalesced_calls"] >= 2
        assert rt["by_tool"]["test_sf_readonly"]["calls"] == 3
        assert rt["by_tool"]["test_sf_readonly"]["coalesced_count"] == 2

        # 2. MCP JSON-RPC tools/call 严格拦截 propose_mutation 工具
        mcp_block = await container.mcp_server.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 99,
                "method": "tools/call",
                "params": {"name": "test_blocked_mutation", "arguments": {}},
            }
        )
        assert mcp_block is not None
        assert "error" in mcp_block
        assert mcp_block["error"]["code"] == -32602
        assert "安全边界拦截" in mcp_block["error"]["message"]

        # 3. 新增 MCP 只读资源 alphapulse://system/data-sources 返回多源与 push2 状态
        ds_res = await container.mcp_server.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 100,
                "method": "resources/read",
                "params": {"uri": "alphapulse://system/data-sources"},
            }
        )
        assert ds_res is not None
        ds_payload = json.loads(ds_res["result"]["contents"][0]["text"])
        assert "providers" in ds_payload
        scans = {p["provider_id"]: p["scan_markets"] for p in ds_payload["providers"]}
        assert scans["tencent"] == scans["sina"] == ["SH", "SZ", "BJ"]
        assert scans["sse"] == ["SH"] and scans["bse"] == ["BJ"]
        assert scans["szse"] == []
        assert "push2_cooldown" in ds_payload
        assert "tool_runtime" in ds_payload

        # 4. /api/v1/mcp/status 与 /api/v1/tools 返回同步后的多源摘要与运行遥测
        app = create_app()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r_st = await client.get("/api/v1/mcp/status")
            assert r_st.status_code == 200
            st = r_st.json()
            assert st["data_sources_summary"]["total_count"] == len(scans)
            labels = {p["provider_id"]: p["short_name"] for p in ds_payload["providers"]}
            assert all(labels.values())
            assert {p["provider_id"]: p["short_name"] for p in st["data_sources_summary"]["providers"]} == labels
            assert {p["provider_id"]: p["scan_markets"] for p in st["data_sources_summary"]["providers"]} == scans
            assert "push2_cooldown" in st["data_sources_summary"]
            assert st["tool_runtime"]["coalesced_calls"] >= 2
            assert "fuyao_mcp" in st

            r_tl = await client.get("/api/v1/tools")
            assert r_tl.status_code == 200
            tl = r_tl.json()
            assert tl["gateway_runtime"]["coalesced_calls"] >= 2
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_fuyao_mcp_probe_singleflight_and_domain_latencies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证扶摇六域 MCP 探测具备并发单飞、5 分钟缓存与逐域耗时遥测。"""
    import asyncio

    from app.mcp.fuyao_client import FuyaoMcpClient

    post_calls = 0

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "result": {
                    "tools": [{"name": "mock_tool", "description": "desc"}]
                }
            }

    class _FakeClient:
        async def post(self, url: str, **kwargs: Any) -> _FakeResp:
            nonlocal post_calls
            post_calls += 1
            await asyncio.sleep(0.03)
            return _FakeResp()

    monkeypatch.setattr("app.mcp.fuyao_client.shared_http_pool.get_client", lambda: _FakeClient())

    client = FuyaoMcpClient(api_key="test-fuyao-key")
    # 并发 3 次 probe 应合并为 1 轮（6 个域共 6 次 POST）
    p1, p2, p3 = await asyncio.gather(client.probe(), client.probe(), client.probe())
    assert post_calls == 6
    assert p1["online"] is True
    assert p1["domains"]["a-share"] == 1
    assert "domain_latencies_ms" in p1 and "a-share" in p1["domain_latencies_ms"]
    assert p2["total_duration_ms"] == p1["total_duration_ms"]
    assert p3["online"] is True

    # 缓存期内不再发起网络请求
    p4 = await client.probe()
    assert post_calls == 6
    assert p4["online"] is True

    # 本地摘要准确反映缓存态
    local_st = client.get_local_status()
    assert local_st["configured"] is True
    assert local_st["cached_online"] is True
    assert local_st["cached_tool_count"] == 6

    # force_refresh=True 强制重探
    await client.probe(force_refresh=True)
    assert post_calls == 12


@pytest.mark.asyncio
async def test_copilot_reasoning_quota_synthesis_steer_stop_and_continue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证 Copilot 推理思考流、工具超限无空回汇总、实时插话、主动停止与断点续写全链路。"""
    import asyncio
    from types import SimpleNamespace

    from app.ai.gateway import _extract_text_and_thinking

    # 1. 验证多网关思考流字段兼容解析（Kimi/DeepSeek/内容块列表）
    t1, r1 = _extract_text_and_thinking(
        SimpleNamespace(content="正文", reasoning_content="先查行情")
    )
    assert (t1, r1) == ("正文", "先查行情")
    t2, r2 = _extract_text_and_thinking(
        {
            "content": [
                {"type": "thinking", "thinking": "块级思考"},
                {"type": "text", "text": "块级正文"},
            ]
        }
    )
    assert (t2, r2) == ("块级正文", "块级思考")

    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    _patch_container_offline_data(container, monkeypatch)
    monkeypatch.setattr("app.container._container", container)
    monkeypatch.setattr("app.api.v1.agents.get_container", lambda: container)

    try:
        # 2. 复现“反复调用同类工具 + 超过总工具上限”场景：
        #    必须拦截单工具刷屏（MAX_CALLS_PER_TOOL=4）、回传 reasoning_content、
        #    切换到无 tool_calls 帧的干净汇总，且绝不输出空正文。
        seen_rounds: list[dict[str, Any]] = []
        multi_tool_names = [
            "get_market_overview",
            "get_sentiment_cycle",
            "get_anomaly_and_capital",
            "get_intraday_strategies",
            "get_news_catalyst",
            "get_spot_quote",
        ]

        class _QuotaAndReasoningGateway:
            async def stream_chat_round(
                self,
                messages: list[dict[str, Any]],
                *,
                tools: list[dict[str, Any]] | None = None,
                tier: str = "default",
                model_override: str | None = None,
                temperature: float = 0.25,
            ) -> AsyncIterator[dict[str, Any]]:
                r_no = len(seen_rounds) + 1
                seen_rounds.append({"tools": tools, "messages": list(messages)})
                if r_no == 1:
                    # 单工具连刷 8 次新闻 + 多样工具触发总上限 16
                    tcs = [
                        {
                            "id": f"tc_news_{i}",
                            "type": "function",
                            "function": {
                                "name": "get_news_catalyst",
                                "arguments": json.dumps({"keyword": f"AI算力{i}"}),
                            },
                        }
                        for i in range(8)
                    ] + [
                        {
                            "id": f"tc_mix_{i}",
                            "type": "function",
                            "function": {
                                "name": multi_tool_names[i % len(multi_tool_names)],
                                "arguments": json.dumps(
                                    {"symbols": [f"6005{10 + i}.SH"]}
                                    if multi_tool_names[i % len(multi_tool_names)] == "get_spot_quote"
                                    else {"idx": i}
                                ),
                            },
                        }
                        for i in range(14)
                    ]
                    yield {"type": "reasoning", "content": "先并行拉取多维度数据"}
                    yield {
                        "type": "round_end",
                        "content": "",
                        "reasoning": "先并行拉取多维度数据",
                        "tool_calls": tcs,
                        "finish_reason": "tool_calls",
                        "model": "mock/kimi-k3",
                    }
                else:
                    # 超过工具上限后必须进入干净汇总：tools=None 且消息中不含 role=="tool"
                    assert tools is None
                    assert all(m.get("role") != "tool" for m in messages)
                    yield {"type": "reasoning", "content": "整理全部真实数据结论"}
                    yield {"type": "text", "content": "下周一重点关注AI算力主线与5连板龙头拓维信息。"}
                    yield {
                        "type": "round_end",
                        "content": "下周一重点关注AI算力主线与5连板龙头拓维信息。",
                        "reasoning": "整理全部真实数据结论",
                        "tool_calls": [],
                        "finish_reason": "stop",
                        "model": "mock/kimi-k3",
                    }

        copilot_q = CopilotAgentService(container, _QuotaAndReasoningGateway(), container.tool_registry)  # type: ignore[arg-type]
        ev_quota = [
            ev
            async for ev in copilot_q.stream_chat_events(
                question="结合周末消息面和短线走势分析下周一机会",
                page_context="全球宏观与资讯",
            )
        ]
        news_calls_executed = [
            e for e in ev_quota if e["type"] == "tool_result" and e["tool"] == "get_news_catalyst"
        ]
        assert len(news_calls_executed) == 4
        assert any(e["type"] == "reasoning" for e in ev_quota)
        assert any(e["type"] == "status" and e["phase"] == "synthesizing" for e in ev_quota)
        final_text = "".join(e["content"] for e in ev_quota if e["type"] == "delta")
        assert "拓维信息" in final_text
        assert ev_quota[-1]["type"] == "done"
        assert ev_quota[-1]["tool_calls_count"] == 16

        # 3. 验证“模型仅输出思考流、正文为空”时绝不静默返回空 done（兜底产出真实数据速答）
        class _EmptyContentGateway:
            async def stream_chat_round(
                self,
                messages: list[dict[str, Any]],
                *,
                tools: list[dict[str, Any]] | None = None,
                tier: str = "default",
                model_override: str | None = None,
                temperature: float = 0.25,
            ) -> AsyncIterator[dict[str, Any]]:
                if tools:
                    yield {
                        "type": "round_end",
                        "content": "",
                        "reasoning": "思考一下",
                        "tool_calls": [
                            {
                                "id": "tc_only",
                                "type": "function",
                                "function": {"name": "get_sentiment_cycle", "arguments": "{}"},
                            }
                        ],
                        "finish_reason": "tool_calls",
                        "model": "mock/r1",
                    }
                    return
                yield {"type": "reasoning", "content": "只输出思考但未产出正文"}
                yield {
                    "type": "round_end",
                    "content": "",
                    "reasoning": "只输出思考但未产出正文",
                    "tool_calls": [],
                    "finish_reason": "length",
                    "model": "mock/r1",
                }

        copilot_empty = CopilotAgentService(container, _EmptyContentGateway(), container.tool_registry)  # type: ignore[arg-type]
        ev_empty = [
            ev
            async for ev in copilot_empty.stream_chat_events(
                question="分析连板情绪", page_context="短线情绪与联动"
            )
        ]
        empty_deltas = "".join(e["content"] for e in ev_empty if e["type"] == "delta")
        assert "拓维信息" in empty_deltas
        assert ev_empty[-1]["type"] == "done"

        # 4. 验证实时插话（steer_run）与断点续写（continue_from + cached_tool_context）
        steer_messages_seen: list[list[dict[str, Any]]] = []

        class _SteerGateway:
            async def stream_chat_round(
                self,
                messages: list[dict[str, Any]],
                *,
                tools: list[dict[str, Any]] | None = None,
                tier: str = "default",
                model_override: str | None = None,
                temperature: float = 0.25,
            ) -> AsyncIterator[dict[str, Any]]:
                steer_messages_seen.append(list(messages))
                if len(steer_messages_seen) == 1:
                    yield {
                        "type": "round_end",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "tc_s1",
                                "type": "function",
                                "function": {"name": "get_sentiment_cycle", "arguments": "{}"},
                            }
                        ],
                        "finish_reason": "tool_calls",
                        "model": "mock/steer",
                    }
                else:
                    yield {"type": "text", "content": "已按实时补充指令聚焦贵州茅台与AI算力。"}
                    yield {
                        "type": "round_end",
                        "content": "已按实时补充指令聚焦贵州茅台与AI算力。",
                        "tool_calls": [],
                        "finish_reason": "stop",
                        "model": "mock/steer",
                    }

        copilot_steer = CopilotAgentService(container, _SteerGateway(), container.tool_registry)  # type: ignore[arg-type]
        ev_steer: list[dict[str, Any]] = []
        steered = False
        async for ev in copilot_steer.stream_chat_events(
            question="看下今天盘面",
            page_context="市场总览",
            run_id="run_live_steer_1",
        ):
            ev_steer.append(ev)
            if ev["type"] == "tool_result" and not steered:
                steered = True
                res = copilot_steer.steer_run("run_live_steer_1", "重点补充贵州茅台")
                assert res["accepted"] is True
                assert res["queued_count"] == 1

        assert any(
            e["type"] == "steer_applied" and "贵州茅台" in e["message"] for e in ev_steer
        )
        assert any(
            "重点补充贵州茅台" in str(m.get("content") or "")
            for m in steer_messages_seen[-1]
        )

        # 验证续写参数透传
        cont_msgs: list[list[dict[str, Any]]] = []

        class _ContinueGateway:
            async def stream_chat_round(
                self,
                messages: list[dict[str, Any]],
                *,
                tools: list[dict[str, Any]] | None = None,
                tier: str = "default",
                model_override: str | None = None,
                temperature: float = 0.25,
            ) -> AsyncIterator[dict[str, Any]]:
                cont_msgs.append(list(messages))
                yield {"type": "text", "content": "（续写部分）关键风控位关注30日线。"}
                yield {
                    "type": "round_end",
                    "content": "（续写部分）关键风控位关注30日线。",
                    "tool_calls": [],
                    "finish_reason": "stop",
                    "model": "mock/cont",
                }

        copilot_cont = CopilotAgentService(container, _ContinueGateway(), container.tool_registry)  # type: ignore[arg-type]
        ev_cont = [
            ev
            async for ev in copilot_cont.stream_chat_events(
                question="分析茅台",
                continue_from="第一部分：茅台当前处于强势区，",
                cached_tool_context=[{"tool": "get_spot_quote", "label": "实时报价", "summary": "现价1688"}],
            )
        ]
        assert any("第一部分：茅台当前处于强势区" in str(m.get("content") or "") for m in cont_msgs[0])
        assert any("现价1688" in str(m.get("content") or "") for m in cont_msgs[0])
        assert "续写部分" in "".join(e["content"] for e in ev_cont if e["type"] == "delta")

        # 5. 验证主动停止（stop_run）立即中断阻塞中的模型等待，且 REST 控制端点可用
        class _SlowCancelGateway:
            async def stream_chat_round(self, *args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
                await asyncio.sleep(30)
                yield {"type": "round_end", "content": "", "tool_calls": [], "model": "mock/slow"}

        copilot_stop = CopilotAgentService(container, _SlowCancelGateway(), container.tool_registry)  # type: ignore[arg-type]
        stopped_events: list[dict[str, Any]] = []

        async def _consume_until_stop() -> None:
            async for ev in copilot_stop.stream_chat_events(
                question="慢查询测试", run_id="run_stop_1"
            ):
                stopped_events.append(ev)

        consumer_task = asyncio.create_task(_consume_until_stop())
        await asyncio.sleep(0.08)
        stop_res = copilot_stop.stop_run("run_stop_1")
        assert stop_res == {"stopped": True, "run_id": "run_stop_1"}
        await asyncio.wait_for(consumer_task, timeout=2.0)
        assert stopped_events[-1]["type"] == "done"
        assert stopped_events[-1]["stopped"] is True

        # 验证 HTTP 控制路由返回规范响应
        app = create_app()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r_steer = await client.post(
                "/api/v1/agents/copilot/runs/nonexistent_run/steer",
                json={"message": "补充分析半导体"},
            )
            assert r_steer.status_code == 200
            assert r_steer.json() == {"accepted": False, "run_id": "nonexistent_run", "queued_count": 0}

            r_stop = await client.post("/api/v1/agents/copilot/runs/nonexistent_run/stop")
            assert r_stop.status_code == 200
            assert r_stop.json() == {"stopped": False, "run_id": "nonexistent_run"}
    finally:
        await container.shutdown()
