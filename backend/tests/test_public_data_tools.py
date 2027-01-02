"""以生产路由测试公开数据目录、角色隔离及调用结果。行情源用受控的指定日样本。"""

import asyncio
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException

from app.api.v1 import global_macro, market, mcp, short_term, tools
from app.core.config import get_settings
from app.engines.sector_linkage import SectorLinkageEngine
from app.engines.sentiment_replay import SentimentReplayEngine
from app.engines.short_term_auction import ShortTermEngineAuctionMixin
from app.engines.short_term_fuyao import ShortTermEngineFuyaoMixin
from app.main import create_app
from app.mcp.server import AlphaPulseMcpServer
from app.operations import discover
from app.operations.scope import observing, public_only
from app.providers.base import DailyBar, QuoteSnapshot, SecurityInfo
from app.storage.cache import MemoryTTLCache
from app.tools.base import ToolDefinition
from app.tools.builtin import register_builtin_tools
from app.tools.registry import AlphaPulseToolRegistry

pytestmark = pytest.mark.asyncio

INTERACTIVE = {"Origin": "http://test", "X-AP-Session": "a" * 48, "X-AP-UI-Key": "ui-test"}
PUBLIC = {"X-API-Key": "external-test"}
DAY = date(2026, 6, 16)
CODE = "600519.SH"


@pytest.fixture
def service(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "external_api_key", PUBLIC["X-API-Key"])
    monkeypatch.setattr(settings, "ui_key", INTERACTIVE["X-AP-UI-Key"])
    ctx = SimpleNamespace(
        settings=settings,
        data_router=SimpleNamespace(get_provider=lambda _: None),
        fuyao_mcp=SimpleNamespace(is_configured=False),
        global_macro_engine=SimpleNamespace(),
    )
    registry = ctx.tool_registry = AlphaPulseToolRegistry(ctx)
    register_builtin_tools(registry)
    ctx.mcp_server = AlphaPulseMcpServer(ctx)
    for module in (tools, mcp, global_macro, market, short_term):
        monkeypatch.setattr(module, "get_container", lambda: ctx)
    ctx.transport = httpx.ASGITransport(app=create_app())
    return ctx


def connect(ctx, headers=PUBLIC):
    return httpx.AsyncClient(
        transport=ctx.transport, base_url="http://test/api/v1/", headers=headers
    )


async def rpc(client, method, **params):
    response = await client.post(
        "mcp/rpc", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    )
    assert response.status_code == 200
    return response.json()


async def test_only_audited_market_queries_can_be_discovered_or_executed(service):
    async with connect(service, {}) as client:
        assert (await client.get("mcp/status")).status_code == 401
        assert (await client.post("mcp/rpc", json={"method": "tools/list"})).status_code == 401
        assert (await client.post("extensions/market_daily_bars/read", json={})).status_code == 401
        client.headers.update(PUBLIC)
        directory = (await client.get("mcp/status")).json()
        assert not directory.keys() & {
            "local_tools",
            "tool_runtime",
            "fuyao_mcp",
            "data_sources_summary",
        }
        expected = {
            "analysis": "sentiment flows news intel national_etf",
            "macro": "catalog history",
            "global_macro": "calendar cot cot_history fedwatch overview",
            "market": (
                "core_indices batch_quotes search_securities equity_turnovers breadth_distribution "
                "stock_risk_radar kline_with_indicators intraday_ticks multi_period_resonance "
                "stock_fundamentals same_theme_leaders daily_bars historical_minutes lhb_list lhb_details equity_directory equity_snapshot"
            ),
            "intraday": "sector_linkage_compare sector_intraday_radar sector_minute_samples batch_intraday_1m",
            "options": "overview option_chain cffex_institutions stock_derivatives_fusion",
            "research": "trend_overview macro_timing_overview market_cycle_resonance left_right_analysis national_etf_overview news_feed",
            "short_term": "auction_radar anomaly_and_capital sentiment_and_ladder stock_auction_curve hot_rank_snapshot lhb_branch_stats",
        }
        published = {f"{domain}_{key}" for domain, keys in expected.items() for key in keys.split()}
        schemas = {item["name"]: item["inputSchema"] for item in directory["tools"]}
        assert schemas.keys() == published
        assert all(
            item["mcp_exposed"] and item["rest_exposed"] and item["read_only"]
            for item in directory["tools"]
        )
        assert all(
            not (s["properties"].keys() & {"refresh", "force_refresh", "persist", "auto_sync"})
            for s in schemas.values()
        )
        assert not directory["extension_tools"]
        listed = (await rpc(client, "tools/list"))["result"]["tools"]
        assert {item["name"]: item["inputSchema"] for item in listed} == schemas
        resources = (await rpc(client, "resources/list"))["result"]["resources"]
        assert {r["uri"].split("/")[-1] for r in resources} == {
            k for k, s in schemas.items() if not s.get("required")
        }
        assert (await client.get("market/kline/" + CODE)).status_code == 403
        assert (await client.get("global-macro/overview")).status_code == 403
        assert (
            await client.post("operations/market_daily_bars", json={"symbol": CODE})
        ).status_code == 403
        assert (await client.post("research/news/refresh", json={})).status_code == 403
        for name in discover().keys() - published | {"unknown_tool"}:
            response = await client.post(f"extensions/{name}/read", json={})
            assert response.status_code == 403, name
            assert (await rpc(client, "tools/call", name=name))["error"]["code"] == -32602, name
        assert "error" in await rpc(
            client, "resources/read", uri="alphapulse://operations/work_jobs"
        )
        service.global_macro_engine.get_overview = AsyncMock()
        batch = {
            "calls": [{"tool": "global_macro_overview"}, {"tool": "research_simulated_portfolio"}]
        }
        assert (await client.post("extensions/batch", json=batch)).status_code == 403
        service.global_macro_engine.get_overview.assert_not_awaited()


async def test_credentialed_and_desktop_trials_share_safe_output_and_cannot_force_refresh(
    service, monkeypatch
):
    marker = "local-only-value"

    async def overview(**kwargs):
        assert observing.get() and public_only.get()
        return {
            "banner": {
                "cycle_quadrant": "recovery",
                "positions": [{"name": marker}],
                "api_key": marker,
            },
            "network": {"value": marker},
            "lake_stats": {"count": 32},
            "last_sync_at": marker,
            "data_mode_label": marker,
            "sync_in_progress": True,
        }

    service.global_macro_engine.get_overview = overview
    kline = AsyncMock(
        return_value={
            "symbol": CODE,
            "plugin_indicators": [{"name": marker}],
            "indicators": {"ma5": [None, *range(1, 241)], "ext_personal": [100.0]},
            "bars": [
                {"time": str(i), "close": i, "amount": None, "avg_cost": marker} for i in range(241)
            ],
        }
    )
    monkeypatch.setattr(market, "query_kline_with_indicators", kline)
    async with connect(service) as client:
        for headers in ({}, INTERACTIVE):
            client.headers.update(headers)
            rest = (await client.post("extensions/global_macro_overview/read", json={})).json()
            result = await rpc(client, "tools/call", name="global_macro_overview")
            resource = await rpc(
                client, "resources/read", uri="alphapulse://operations/global_macro_overview"
            )
            data = {"banner": {"cycle_quadrant": "recovery"}}
            assert rest["data"] == result["result"]["structuredContent"] == data
            assert json.loads(resource["result"]["contents"][0]["text"]) == data
            assert marker not in str((rest, result, resource))
            intel = (
                await client.post(
                    "extensions/analysis_intel/read", json={"arguments": {"symbol": CODE}}
                )
            ).json()
            assert intel["ok"] and "configured" not in intel["data"] and "Key" not in str(intel)
            name = "market_kline_with_indicators"
            args = {"symbol": CODE, "limit": 241}
            batch = {
                "calls": [{"tool": name, "arguments": args}, {"tool": "global_macro_overview"}]
            }
            packet = (await client.post("extensions/batch", json=batch)).json()
            assert packet["ok_count"] == 2 and marker not in str(packet)
            series = packet["results"][0]["data"]
            assert len(series["bars"]) == 241 and series["bars"][0]["amount"] is None
            assert series["indicators"] == {"ma5": [None, *range(1, 241)]}
            assert (await rpc(client, "tools/call", name=name, arguments=args))["result"][
                "structuredContent"
            ] == series
            assert kline.await_args.kwargs["force_refresh"] is False
            kline.reset_mock()
            for override in (
                {"force_refresh": True},
                {"refresh": True},
                {"persist": True},
                {"limit": 2000},
            ):
                bad = await rpc(client, "tools/call", name=name, arguments=args | override)
                assert bad["result"]["isError"]
                rest = await client.post(
                    f"extensions/{name}/read", json={"arguments": args | override}
                )
                assert not rest.json()["ok"]
            kline.assert_not_awaited()
        kline.side_effect = HTTPException(400, marker)
        failed = await rpc(client, "tools/call", name=name, arguments=args)
        assert failed["result"]["isError"] and marker not in str(failed)


async def test_raw_market_sources_are_date_bound_and_do_not_use_local_profiles(service):
    def bar(symbol, day):
        return DailyBar(symbol=symbol, trade_date=day, open=5, close=6, low=4, high=7, volume=20)

    router = service.data_router
    router.fetch_daily_bars = AsyncMock(
        return_value=(
            [
                bar(CODE, DAY),
                bar(CODE, date(2026, 6, 12)),
                bar("600000.SH", DAY),
            ],
            "exchange",
        )
    )
    router.fetch_historical_minutes = AsyncMock(
        return_value=(
            [
                {"time": f"{DAY} 09:30", "close": 16.8, "volume": 900, "raw_error": "hidden"},
            ],
            "tencent",
        )
    )
    router.fetch_lhb_list = AsyncMock(
        return_value=(
            [
                {
                    "name": "示例",
                    "trade_date": str(DAY),
                    "symbol": CODE,
                    "reason": "公开披露",
                    "seat_label": "hidden",
                }
            ],
            "exchange",
        )
    )
    seat = {
        "rank": 1,
        "branch_name": "示例营业部",
        "buy_amount": 50,
        "sell_amount": 20,
        "net_amount": 30,
        "is_3day_list": False,
        "seat_label": "hidden",
        "last_error": "hidden",
    }
    router.fetch_lhb_details = AsyncMock(return_value=({"buy": [seat], "sell": [seat]}, "exchange"))
    args = {"trade_date": str(DAY)}
    requests = {
        "market_lhb_list": args,
        "market_lhb_details": args | {"symbol": CODE},
        "market_historical_minutes": args | {"symbol": CODE},
        "market_daily_bars": {"symbol": CODE, "start_date": str(DAY), "end_date": str(DAY)},
    }
    async with connect(service, {"Authorization": "Bearer external-test"}) as client:
        results = {}
        for name, params in requests.items():
            rest = (await client.post(f"extensions/{name}/read", json={"arguments": params})).json()
            result = await rpc(client, "tools/call", name=name, arguments=params)
            assert rest["ok"] and rest["data"] == result["result"]["structuredContent"]
            assert "hidden" not in str((rest, result))
            results[name] = rest["data"]
        assert results["market_lhb_details"]["buy"][0]["net_amount"] == 30
        assert results["market_historical_minutes"]["points"][0]["time"] == f"{DAY} 09:30"
        assert [r["trade_date"] for r in results["market_daily_bars"]["bars"]] == [str(DAY)]
        assert router.fetch_lhb_details.await_args.args == (CODE, DAY)
        for name, params in requests.items():
            bad = params | (
                {"end_date": "1999-01-01"} if "end_date" in params else {"trade_date": "2026-06-14"}
            )
            assert (await rpc(client, "tools/call", name=name, arguments=bad))["result"]["isError"]
        assert all(
            method.await_count == 2
            for method in vars(router).values()
            if isinstance(method, AsyncMock)
        )


async def test_identical_desktop_calls_do_not_share_personal_scope_or_results():
    registry = AlphaPulseToolRegistry(SimpleNamespace())
    waiting = asyncio.Event()
    release = asyncio.Event()

    async def handler(ctx, args):
        if not public_only.get():
            waiting.set()
            await release.wait()
            return {"scope": "local"}
        return {"scope": "public"}

    definition = ToolDefinition(
        name="scope_test",
        label="测试",
        category="sample",
        description="权限隔离",
        input_schema={},
        external=True,
        handler=handler,
    )
    registry.register(definition)
    local = asyncio.create_task(registry.execute(definition.name, {}))
    await asyncio.wait_for(waiting.wait(), 2)
    try:
        result = await asyncio.wait_for(registry.execute_public(definition, {}), 2)
        assert result.data == {"scope": "public"} and not public_only.get()
    finally:
        release.set()
    assert (await local).data == {"scope": "local"}


async def test_equity_pages_are_stable_for_both_channels(service):
    symbols = [CODE, "000001.SZ", "600000.SH", "601318.SH"]
    directory = [SecurityInfo(symbol=s, name=s, exchange=s[-2:], code=s[:6]) for s in symbols]
    quotes = [QuoteSnapshot(symbol=s, name=s, price=10, prev_close=9) for s in reversed(symbols)]
    service.universe_engine = SimpleNamespace(
        get_equity_directory=AsyncMock(return_value=directory),
        get_market_snapshot=AsyncMock(return_value=(quotes, "source")),
    )
    async with connect(service) as client:
        for name in ("market_equity_directory", "market_equity_snapshot"):
            params = {"exchange": "SH", "page_size": 2}
            first = (
                await client.post(f"extensions/{name}/read", json={"arguments": params})
            ).json()["data"]
            second = (await rpc(client, "tools/call", name=name, arguments=params | {"page": 2}))[
                "result"
            ]["structuredContent"]
            assert first["total"] == second["total"] == 3
            assert [row["symbol"] for row in first["items"] + second["items"]] == [
                "600000.SH",
                CODE,
                "601318.SH",
            ]
            for bad in (
                {"page": 0},
                {"page_size": 1000},
                {"exchange": "unknown"},
                {"force_refresh": True},
            ):
                assert (await rpc(client, "tools/call", name=name, arguments=bad))["result"][
                    "isError"
                ]
    assert service.universe_engine.get_market_snapshot.await_count == 2


async def test_public_auction_uses_market_slices_only(service):
    async def run(fn):
        return fn()

    engine = service.short_term_engine = ShortTermEngineAuctionMixin()
    market_ticks = {
        "0919_trial": {CODE: {"bid1_vol": 100, "tick_time": "09:19:55"}},
        "0920_locked": {CODE: {"bid1_vol": 75, "tick_time": "09:20:05"}},
    }
    engine._lake = SimpleNamespace(run_async=run, get_auction_ticks=lambda *_a, **_kw: market_ticks)
    async with connect(service, INTERACTIVE) as client:
        assert (await client.post("mcp/rpc", json={"method": "tools/list"})).status_code == 401
        client.headers.update(PUBLIC)
        args = {"trade_date": str(DAY), "symbol": CODE}
        data = (
            await rpc(client, "tools/call", name="short_term_stock_auction_curve", arguments=args)
        )["result"]["structuredContent"]
        assert (
            len(data["points"]) == 2
            and data["cancel_rate_pct"] == -25
            and not data["has_fine_curve"]
        )
        market_ticks.clear()
        packet = (
            await client.post(
                "extensions/short_term_stock_auction_curve/read", json={"arguments": args}
            )
        ).json()
        assert packet["ok"] and packet["data"]["points"] == []


async def test_public_rank_and_branch_reads_do_not_change_sampling_or_sync(service):
    provider = SimpleNamespace(
        fetch_hot_rank_fast=AsyncMock(return_value=[{"symbol": CODE, "rank": 3}]),
        fetch_active_branch_stats_fast=AsyncMock(
            return_value=[{"branch_name": "营业部", "buy_count": 3, "style_inferred": "hidden"}]
        ),
    )
    router = SimpleNamespace(get_provider=lambda name: provider if name == "eastmoney" else None)
    linkage = service.sector_linkage_engine = object.__new__(SectorLinkageEngine)
    linkage._router = router
    linkage._cache = MemoryTTLCache()
    linkage._universe = SimpleNamespace(get_name_and_industry_maps=AsyncMock(return_value=({}, {})))
    linkage._ensure_quote_map = AsyncMock(
        return_value={CODE: QuoteSnapshot(symbol=CODE, name="示例", price=8, prev_close=8)}
    )
    linkage._empty_spot_until = {}
    linkage._prev_hot_ranks = {CODE: 6}
    service.lake = SimpleNamespace(
        run_async=AsyncMock(return_value=[]), get_hot_rank_daily=object()
    )
    replay = service.sentiment_replay_engine = object.__new__(SentimentReplayEngine)
    replay._cache = linkage._cache
    replay._router = router
    replay._load_branch_stats_map = AsyncMock(return_value={})
    async with connect(service) as client:
        for _ in range(2):
            hot = (
                await client.post("extensions/short_term_hot_rank_snapshot/read", json={})
            ).json()
            assert hot["ok"] and hot["data"]["items"][0]["rank_change"] == 3
            branches = (await rpc(client, "tools/call", name="short_term_lhb_branch_stats"))[
                "result"
            ]["structuredContent"]
            assert branches["items"] == [{"branch_name": "营业部", "buy_count": 3}]
        old = await rpc(
            client,
            "tools/call",
            name="short_term_hot_rank_snapshot",
            arguments={"trade_date": str(DAY)},
        )
        assert old["result"]["structuredContent"]["count"] == 0
    service.lake.run_async.assert_awaited_once_with(service.lake.get_hot_rank_daily, str(DAY), 50)
    provider.fetch_hot_rank_fast.assert_awaited_once()
    provider.fetch_active_branch_stats_fast.assert_awaited_once()
    assert linkage._prev_hot_ranks == {CODE: 6}


async def test_desktop_stdio_path_is_only_in_interactive_catalog(service, tmp_path, monkeypatch):
    python = str(tmp_path / "runtime-python.exe")
    (tmp_path / ".ready").touch()
    monkeypatch.setattr(mcp, "sys", SimpleNamespace(executable=python))
    async with connect(service) as client:
        public = (await client.get("mcp/status")).json()
        assert (
            python not in str(public)
            and public["stdio_snippet"]["mcpServers"]["alphapulse"]["command"] == "alphapulse"
        )
        client.headers.update(INTERACTIVE)
        desktop = (await client.get("mcp/status")).json()
        bridge = desktop["stdio_snippet"]["mcpServers"]["alphapulse"]
        assert bridge["command"] == python
        assert bridge["args"] == [
            "-I",
            "-B",
            "-X",
            "utf8",
            "-m",
            "app.cli",
            "mcp-stdio",
            "--url",
            desktop["rpc_endpoint"],
        ]
        assert PUBLIC["X-API-Key"] not in str(bridge)
        malformed = await client.post(
            "mcp/rpc", json={"id": 1, "method": "tools/call", "params": [CODE]}
        )
        assert malformed.json()["error"]["code"] == -32602


async def test_auction_quote_cache_is_specific_to_the_requested_securities():
    engine = ShortTermEngineFuyaoMixin()
    engine._cache = MemoryTTLCache()
    engine._fuyao_mcp = SimpleNamespace(is_configured=True)
    endpoint = AsyncMock(side_effect=lambda symbols, **kw: {sym: {"price": 1} for sym in symbols})
    engine._get_fuyao_rest = lambda: SimpleNamespace(fetch_auction_snapshot=endpoint)
    local = [CODE, "000001.SZ"]
    assert set(await engine._try_fetch_fuyao_auction_snapshots(local)) == set(local)
    assert set(await engine._try_fetch_fuyao_auction_snapshots([CODE])) == {CODE}
    assert set(await engine._try_fetch_fuyao_auction_snapshots(local[::-1])) == set(local)
    assert endpoint.await_count == 2


async def test_default_comparison_uses_leading_sector_with_peers():
    engine = object.__new__(SectorLinkageEngine)
    members = {
        "行业一": [CODE],
        "行业二": [CODE, "600000.SH"],
        "行业三": ["600000.SH", "000001.SZ"],
    }
    flows = [
        {"theme": theme, "main_net_inflow": amount}
        for theme, amount in (("无成分", 90), ("行业一", 80), ("行业三", 10), ("行业二", 60))
    ]
    engine._load_concept_members_and_map = AsyncMock(return_value=({}, members, {}, {}))
    engine._fetch_dual_sector_flows = AsyncMock(return_value=(flows, {}, "market"))
    assert await engine.get_leading_sector_members() == ("行业二", members["行业二"])
    assert engine._leading_sector_members(flows, {}) == ("", [])
    assert engine._resolve_peer_symbols("无成分", members) == ("无成分", [])
    assert engine._resolve_peer_symbols("行业一", members) == ("行业一", [CODE])
