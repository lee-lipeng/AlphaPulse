"""验证业务响应对外投影、实时与归档分时边界，不依赖外网。"""

import asyncio
import json
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError

from app.api.v1 import market
from app.api.v1.options import OptionsSyncRequest
from app.core.calendar import CN_TZ, trading_calendar
from app.domains import changes
from app.engines.intraday_strategy import IntradayStrategyEngine
from app.engines.options_derivatives import OptionsDerivativesEngine
from app.engines.sector_linkage_timeline import SectorLinkageEngineTimelineMixin
from app.engines.sentiment_replay import SentimentReplayEngine
from app.operations import Input, discover, project, results
from app.operations.actions import current_owner
from app.operations.discovery import RunTools
from app.operations.scope import observing
from app.providers.builtin.tencent import TencentQuoteProvider
from app.schemas.evolution import (
    GetEvolutionOverviewResponse,
    GetLhbDriftRadarResponse,
    ListDecisionSignalsReplayResponse,
)
from app.schemas.intraday import GetBatchIntraday1MResponse, GetIntradayOverviewResponse
from app.schemas.options import GetCffexInstitutionsResponse
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.tools.base import (
    ChronologicalSeries,
    ToolDefinition,
    ToolExecutionResult,
    serialize_tool_payload_for_llm,
)


class Observation(BaseModel):
    date: str
    value: float | None
    token: str = ""
    file_path: str = ""
    note: str = Field("", json_schema_extra={"private": True})


class History(BaseModel):
    items: list[Observation | None] | None = Field(None, json_schema_extra={"chronological": True})
    summary: str


def test_snapshot_restores_series_and_keeps_latest_with_missing_values(monkeypatch):
    spec = SimpleNamespace(
        name="history", inputs=Input, output=History, version=1, columns=frozenset(), preview=None
    )
    monkeypatch.setattr(results, "discover", lambda: {"history": spec})
    monkeypatch.setattr(results, "_cache", results.OrderedDict())
    rows = [
        dict(
            date="D" + str(i) + "x" * 610,
            value=i,
            note="hidden",
            token="secret",
            file_path="/private/path",
        )
        for i in range(180)
    ]
    rows[-2] = None
    data = {"items": rows, "summary": "样本"}
    token = current_owner.set("first")
    marker = results.reference.set("")
    try:
        results.capture(spec, Input(), data)
        key = results.reference.get()
        assert key
        payload = results.lookup(key)
        series = payload["data"]["items"]
        assert isinstance(series, ChronologicalSeries)
        assert len(series) == 30 and series[-2] is None and series[-1]["value"] == 179
        assert set(series[-1]) == {"value", "date"}
        text, trimmed = serialize_tool_payload_for_llm(payload, 900)
        assert trimmed and len(text) <= 900
        assert json.loads(text)["data"]["items"][-1]["value"] == 179
        assert "hidden" not in text and "secret" not in text
        current_owner.set("second")
        assert results.lookup(key) is None
        current_owner.set("first")
        spec.version += 1
        assert results.lookup(key) is None
    finally:
        current_owner.reset(token)
        results.reference.reset(marker)


async def test_news_and_anomaly_share_the_business_response_schema():
    """页面回读和直接查阅都保留同一份业务内容，外部响应额外字段不进入助手。"""
    specs = discover()
    title = "市场快讯" * 36
    article = {"title": title, "content": "公告正文" * 400, "webhook_url": "hidden", "extra": "hidden"}
    for name in ("analysis_news", "research_news_feed"):
        spec = specs[name]
        data = spec.output.model_validate({"items": [article]}).model_dump(mode="json", exclude_unset=True)
        row = project(data, spec.output.model_json_schema(), columns=spec.columns)["items"][0]
        assert row["title"] == title and 96 < len(row["content"]) <= 1000 and "hidden" not in str(row)
    spec = specs["short_term_anomaly_and_capital"]
    result = project(
        {"anomalies": [{"type": "封单骤减预警", "detail": title, "url": "hidden"}]},
        spec.output.model_json_schema(), columns=spec.columns,
    )
    assert result["anomalies"] == [{"type": "封单骤减预警", "detail": title}]
    ctx = SimpleNamespace(data_router=SimpleNamespace(get_provider=lambda _: None))
    res = await specs["analysis_intel"].tool().handler(ctx, {"symbol": "600519.SH"})
    assert res["configured"] is False and "未配置" in res["message"]


async def test_intel_bad_row_or_outage_does_not_hide_other_evidence(monkeypatch):
    from unittest.mock import AsyncMock

    from app.domains import analysis

    symbol = "600519.SH"
    monkeypatch.setattr(analysis, "resolve_symbol_or_name", AsyncMock(return_value=(symbol, "贵州茅台")))
    provider = SimpleNamespace(
        is_available=lambda: True,
        fetch_stock_notices=AsyncMock(return_value={"items": [
            {"seq": [], "title": "坏记录"}, {"seq": "B", "title": "可用公告", "token": "hidden"},
        ]}),
        fetch_notice_detail=AsyncMock(return_value={"seq": "A", "summary": "其他公告的解读"}),
        fetch_stock_timeline_news=AsyncMock(return_value={"items": [
            {"title": "午盘", "summary": "公开摘要", "url": "hidden"},
            {"title": "坏记录", "summary": {"token": "hidden"}},
        ]}),
        fetch_dragon_tiger_stock_institution=AsyncMock(return_value={"thscode": symbol, "net_value": "不详"}),
        fetch_anomaly_analysis_stock=AsyncMock(return_value=[
            {"thscode": symbol, "keyword_list": "错误格式"}, {"thscode": "000001.SZ", "stock_name": "错误股票"},
            {"thscode": symbol, "keyword_list": ["可用"]},
        ]),
        fetch_abnormal_monitor_list=AsyncMock(side_effect=TimeoutError("hidden")),
    )
    ctx = SimpleNamespace(data_router=SimpleNamespace(get_provider=lambda _: provider))
    result = await discover()["analysis_intel"].tool().handler(ctx, {"symbol": symbol})
    provider.fetch_notice_detail.assert_awaited_once_with("B")
    assert result["notices"][0]["title"] == "可用公告"
    assert not result.get("latest_notice_interpretation") and not result.get("dragon_tiger_institution")
    assert result["timeline_news"][0]["summary"] == "公开摘要"
    assert result["anomaly_analysis"][0]["keyword_list"] == ["可用"]
    assert "hidden" not in str(result) and "错误股票" not in str(result)
    for label in ("公告解读", "分时新闻", "监管监控", "异动解读", "机构龙虎榜"):
        assert label in result["message"]


async def test_result_directory_disambiguates_panels_without_exposing_inputs(monkeypatch):
    class Filter(Input):
        symbol: str
        group_id: str = "dyn_a123ef90"
        focus_symbol: str = "000001.SZ"
        keyword: str
        trade_date: str

    specs = {
        f"panel_{i}": SimpleNamespace(
            name=f"panel_{i}", title=f"面板{i}", inputs=Filter, output=History,
            version=1, columns=frozenset(), preview=None,
        )
        for i in range(7)
    }
    monkeypatch.setattr(results, "discover", lambda: specs)
    monkeypatch.setattr(results, "_cache", results.OrderedDict())
    registry = SimpleNamespace(list_definitions=lambda: [])
    token = current_owner.set("owner")
    marker = results.reference.set("")
    try:
        refs = []
        for i, spec in enumerate(specs.values()):
            args = Filter(symbol=f"60000{i}.SH", keyword="不可进入工具目录", trade_date="2026-12-31")
            results.capture(spec, args, {"summary": "正文不进入目录"})
            refs.append(results.reference.get())
        specs["panel_6"].version += 1
        requested = [*refs, "无效引用"]
        run = RunTools(registry, "核对页面", "", refs=requested)
        tool = next(t["function"] for t in run.schemas() if t["function"]["name"] == "view_result")
        assert set(tool["parameters"]["properties"]["ref"]["enum"]) == set(refs[:6])
        directory = tool["description"]
        assert "不可进入" not in directory and "正文" not in directory and "无效引用" not in directory
        assert "2026-12-31" in directory and "panel_6" not in directory
        assert "group_id=dyn_a123ef90" in directory and "focus_symbol=000001.SZ" in directory
        keys = set()
        for i, ref in enumerate(refs[:6]):
            assert ref in directory and f"panel_{i}" in directory and f"60000{i}.SH" in directory
            keys.add(run.targets("view_result", {"ref": ref}))
            receipt = await run.execute("view_result", {"ref": ref})
            assert receipt.ok and receipt.data["operation"] == f"panel_{i}"
        assert len(keys) == 6 and run.remaining == 10
        run.remaining = 0
        limited = await run.execute("view_result", {"ref": refs[0]})
        assert not limited.ok and "预算" in limited.error
        run.remaining = 10
        assert not (await run.execute("view_result", {"ref": refs[0], "extra": True})).ok
        assert not RunTools(registry, "", "", refs=requested, enabled=False).refs
        current_owner.set("someone_else")
        assert not RunTools(registry, "", "", refs=requested).refs
        assert not (await run.execute("view_result", {"ref": refs[0]})).ok
        current_owner.set("owner")
        monkeypatch.setattr(results, "time", SimpleNamespace(monotonic=lambda: float("inf")))
        assert not RunTools(registry, "", "", refs=requested).refs
        assert not (await run.execute("view_result", {"ref": refs[0]})).ok
    finally:
        current_owner.reset(token)
        results.reference.reset(marker)


@pytest.mark.parametrize("limit", [2, 19, 64, 258, 1040])
def test_tool_result_budget_includes_escaping(limit):
    text, cut = serialize_tool_payload_for_llm(
        {str(i): '引号"\\' * 999 for i in range(30)}, max_chars=limit
    )
    assert cut and len(text) <= limit
    assert isinstance(json.loads(text), dict)


def test_only_typed_keys_and_fields_reach_assistant():
    values = dict(
        price=10, points=[dict(hhmm="14:59", price=10, pct=1, hidden=True)], raw_error="bad"
    )
    data = {"series": {"600519.SH": values, "not_a_symbol": values, "token": values}}
    result = project(data, GetBatchIntraday1MResponse.model_json_schema())
    assert list(result["series"]) == ["600519.SH"]
    quote = result["series"]["600519.SH"]
    assert set(quote) == {"price", "points"}
    assert isinstance(quote["points"], ChronologicalSeries)
    assert "hidden" not in quote["points"][0]


async def test_batch_and_invoke_account_for_actual_operations():
    a, b = "market_one", "market_two"
    defs = {
        key: ToolDefinition(
            name=key, label=key, description=key, category="market", input_schema={}, handler=AsyncMock(),
        )
        for key in (a, b)
    }

    async def execute(key, args, *, expected):
        assert expected is defs[key]
        return ToolExecutionResult(
            key, key, key == a, 12, data={"value": 42}, error="不可用" if key == b else None
        )

    registry = SimpleNamespace(
        list_definitions=defs.values, get_definition=defs.get, execute=execute
    )
    run = RunTools(registry, "market", "market")
    query = {"name": a, "arguments": {}}
    other = {"name": b, "arguments": {}}
    assert run.targets("invoke", query) == (a,)
    assert run.targets("batch", {"calls": [query, other, query]}) == (a, b, a)
    assert run.targets("search", {}) == ()
    assert run.targets("batch", None) == ("batch",)
    for bad in ({}, None, {"calls": ["oops"]}, {"calls": [query] * 5}, {"calls": [{"name": []}]}):
        assert not (await run.execute("batch", bad)).ok
    result = await run.execute("batch", {"calls": [query, other]})
    assert result.ok and result.data["succeeded"] == result.data["failed"] == 1
    assert result.data["results"][1]["error"] == "不可用"
    assert result.duration_ms == 12 and run.remaining == 14
    assert not (await run.execute("batch", {"calls": [other]})).ok
    assert not (await run.execute("invoke", {"name": a, "arguments": {"force_refresh": True}})).ok


async def test_options_read_only_fallback_has_valid_iso_date_and_public_positions(monkeypatch):
    yesterday = date(2026, 12, 30)
    monkeypatch.setattr(trading_calendar, "latest_completed_trading_day", lambda: yesterday)
    assert OptionsSyncRequest(products=[" IF ", "if", "mo"]).products == ["IF", "MO"]
    with pytest.raises(ValidationError):
        OptionsSyncRequest(products=["unknown"])

    async def run(fn, *args):
        return fn(*args)

    lake = SimpleNamespace(
        run_async=run,
        get_cffex_inst_positions_by_date=lambda *a: (None, []),
        get_cffex_net_history=lambda *a, **kw: [],
        get_daily_bars=lambda *a, **kw: None,
    )
    engine = OptionsDerivativesEngine(None, lake, MemoryTTLCache())
    broker = dict(
        product="IF",
        trade_date=yesterday,
        broker="中信期货",
        long_oi=100,
        short_oi=60,
        net_oi=40,
        long_chg=3,
        short_chg=1,
        net_chg=2,
    )
    engine._fetch_cffex_ccpm_for_date = AsyncMock(return_value=([broker], None))
    token = observing.set(True)
    try:
        assert engine._recent_trading_days(1) == [yesterday]
        data = await engine.get_institution_positions(product="IF")
        obj = GetCffexInstitutionsResponse.model_validate(data)
        assert obj.trade_date == obj.key_brokers[0].trade_date == "2026-12-30"
        projected = project(obj.model_dump(mode="json"), obj.model_json_schema())
        assert projected["summary"]["top20_net_oi"] == 40
        assert projected["key_brokers"][0]["short_oi"] == 60
    finally:
        observing.reset(token)
        await engine.close()


async def test_minute_archive_strictly_pins_day_and_reports_actual_coverage(tmp_path, monkeypatch):
    today, previous = date(2026, 12, 31), date(2026, 12, 30)
    monkeypatch.setattr(trading_calendar, "effective_data_trading_day", lambda *_: today)
    quote = TencentQuoteProvider()
    cache = MemoryTTLCache()
    db = DatabaseManager("sqlite+aiosqlite:///" + (tmp_path / "test.db").as_posix())
    await db.initialize()
    lake = MarketDataLake(tmp_path / "test.duckdb", tmp_path / "pq")
    lake.initialize()

    async def payload(*args, **kwargs):
        code = kwargs["params"]["code"]
        days = [{"date": "20261231", "prec": "11", "data": ["0930 12 1 1200"]}]
        if code == "sz000408":
            days.append({"date": "20261230", "prec": "10", "data": ["0930 10 1 1000"]})
        if code == "sh000001":
            days.append(
                {"date": "20261230", "prec": "10", "data": ["0930 10 1 1000", "1500 11 2 2100"]}
            )
        return {"data": {code: {"data": days}}}

    monkeypatch.setattr("app.providers.builtin.tencent.get_json_with_host_failover", payload)

    async def fetch(sym, target, *, is_index):
        return await quote.fetch_historical_minutes(sym, target, is_index=is_index), "tencent"

    router = SimpleNamespace(fetch_historical_minutes=fetch)
    engine = SentimentReplayEngine(router, lake, db, cache, None, None)
    try:
        result = await engine.archive_eod_focus_1m_bars(previous.isoformat())
        assert result["trade_date"] == previous.isoformat()
        assert result["archived_symbols"] == 1 and result["bars_written"] == 2
        assert result["missing_symbols"] == ["399001.SZ", "399006.SZ"]
        assert not lake.get_intraday_focus_bars(today.isoformat(), ["399001.SZ", "000001.SH"])
        bars = lake.get_intraday_focus_bars(previous.isoformat(), ["000001.SH"])["000001.SH"]
        assert bars[-1]["prev_close"] == 10 and bars[-1]["pct_chg"] == 10
        # 盘中入池、收盘已退出的标的仍要回补，同一代码的其他交易日不参与。
        lake.upsert_intraday_focus_bars([
            {"symbol": "000408.SZ", "trade_date": previous.isoformat(), "hhmm": "13:10", "close": 12},
            {"symbol": "000001.SZ", "trade_date": today.isoformat(), "hhmm": "09:31", "close": 11},
        ])
        assert lake.list_unfinished_focus_symbols(previous.isoformat(), 4) == ["000408.SZ"]
        result = await engine.archive_eod_focus_1m_bars(previous.isoformat(), max_symbols=4)
        assert result["symbols"] == 4 and result["archived_symbols"] == 1
        assert result["missing_symbols"] == ["399001.SZ", "399006.SZ", "000408.SZ"]
        retained = lake.get_intraday_focus_bars(previous.isoformat(), ["000408.SZ"])["000408.SZ"]
        assert [r["hhmm"] for r in retained] == ["13:10"]
        lake.upsert_intraday_focus_bars([
            {"symbol": "000408.SZ", "trade_date": previous.isoformat(), "hhmm": "15:00", "close": 11},
        ])
        assert lake.list_unfinished_focus_symbols(previous.isoformat(), 4) == []
        with pytest.raises(ValueError, match="交易日"):
            await engine.archive_eod_focus_1m_bars("2027-01-05")
    finally:
        lake.close()
        await db.close()
        await quote.close()


async def test_index_minutes_use_matching_close_for_live_replay_and_archive(tmp_path, monkeypatch):
    day = date(2026, 12, 31)
    monkeypatch.setattr(trading_calendar, "effective_data_trading_day", lambda *_: day)
    snapshot = [""] * 31
    snapshot[2], snapshot[4], snapshot[30] = "000001", "3583.57", "20261231153427"

    async def payload(*args, **kwargs):
        return {"data": {"sh000001": {
            "data": {"date": "20261231", "data": [
                "0930 3578.37 11817806 3880825615.70", "1500 3610.97 449202503 604121509221.40",
            ]},
            "qt": {"sh000001": snapshot},
        }}}

    monkeypatch.setattr("app.providers.builtin.tencent.get_json_with_host_failover", payload)
    quote = TencentQuoteProvider()
    lake = MarketDataLake(tmp_path / "index.duckdb", tmp_path / "pq")
    lake.initialize()
    cache = MemoryTTLCache()

    async def fetch(sym, **options):
        return await quote.fetch_period_bars(sym, **options), "tencent"

    router = SimpleNamespace(fetch_period_bars=fetch)
    timeline = SectorLinkageEngineTimelineMixin()
    timeline._router, timeline._cache = router, cache
    timeline._ensure_quote_map = AsyncMock(return_value={})
    replay = SentimentReplayEngine(
        router, lake, None, cache, SimpleNamespace(get_latest_quotes_map=lambda: {}), timeline,
    )
    args = dict(
        prev_close=0, target_td=day.isoformat(), is_historical=False, archived_rows=None,
        sem=asyncio.Semaphore(1), is_index=True,
    )
    try:
        for field, wrong in [(30, "20261230150000"), (2, "000002"), (4, "0")]:
            original = snapshot[field]
            snapshot[field] = wrong
            assert await timeline._load_symbol_1m_points("000001.SH", **args) == ([], 0.0)
            snapshot[field] = original
        for _ in range(2):
            points, previous = await timeline._load_symbol_1m_points("000001.SH", **args)
            assert previous == 3583.57
            assert [p["pct"] for p in points] == [-0.15, 0.76]
        curve = await replay._load_index_1m_curve(day.isoformat(), is_historical=False)
        assert [p["pct"] for p in curve] == [-0.15, 0.76]
        summary = await replay.archive_eod_focus_1m_bars(day.isoformat(), max_symbols=1)
        assert summary["bars_written"] == 2
        stored = lake.get_intraday_focus_bars(day.isoformat(), ["000001.SH"])["000001.SH"]
        assert {p["prev_close"] for p in stored} == {3583.57}
        assert [p["pct_chg"] for p in stored] == [-0.15, 0.76]
    finally:
        lake.close()
        await quote.close()


async def test_live_minutes_ignore_incomplete_archive_and_other_day():
    engine = SectorLinkageEngineTimelineMixin()
    engine._cache = MemoryTTLCache()
    rows = [
        {"time": "2026-12-30 15:00", "close": 10},
        {"time": "2026-12-31 13:12", "close": 11},
    ]
    engine._router = SimpleNamespace(fetch_period_bars=AsyncMock(return_value=(rows, "source")))
    args = dict(
        prev_close=10,
        target_td="2026-12-31",
        is_historical=False,
        archived_rows=[{"hhmm": "11:30", "close": 10}],
        sem=asyncio.Semaphore(1),
    )
    pts, base = await engine._load_symbol_1m_points("600519.SH", **args)
    assert base == 10 and pts[0]["pct"] == 10.0
    assert len(pts) == 1 and pts[0]["hhmm"] == "13:12"
    assert (
        await engine._load_symbol_1m_points("000001.SZ", **{**args, "target_td": "2027-01-05"})
        == ([], 10)
    )


async def test_batch_quote_contract_accepts_120_standard_symbols(monkeypatch):
    quotes = AsyncMock(return_value=([], "test"))
    container = SimpleNamespace(data_router=SimpleNamespace(fetch_spot_quotes=quotes))
    monkeypatch.setattr(market, "get_container", lambda: container)
    symbols = [f"{600000 + i}.SH" for i in range(120)]
    args = discover()["market_batch_quotes"].parse({"symbols": ",".join(symbols)})
    assert (await market.get_batch_quotes(args.symbols))["source"] == "test"
    quotes.assert_awaited_once_with(symbols, require_orderbook=False)
    with pytest.raises(HTTPException) as error:
        await market.get_batch_quotes(args.symbols + ",600519.SH")
    assert error.value.status_code == 400 and "120" in error.value.detail
    assert quotes.await_count == 1


async def test_signal_capture_is_explicit_idempotent_and_survives_restart(tmp_path, monkeypatch):
    from app import container
    from app.storage.models import IntradaySignalLog

    now = datetime(2026, 12, 31, 13, 27, tzinfo=CN_TZ)
    day = now.date().isoformat()
    strategy = "strat_07_holding_t0"
    symbol = "600519.SH"
    key = f"{day}:{strategy}:{symbol}"
    signal = dict(
        signal_id=key, strategy_id=strategy, symbol=symbol, name="测试",
        strategy_name="持仓", sub_tag="观察", triggered_at="13:26:42", theme="测试",
        trigger_price=9.87, price=9.88, vwap=10.46, dist_vwap_pct=-5.54,
        confidence_score=90, entry_zone="", stop_rule="", reasons=[],
    )
    db = DatabaseManager("sqlite+aiosqlite:///" + (tmp_path / "signals.db").as_posix())
    await db.initialize()
    cache = MemoryTTLCache()

    def engine():
        return IntradayStrategyEngine(None, None, db, cache, None, None, None, None)

    try:
        live = engine()
        monkeypatch.setattr(trading_calendar, "effective_data_trading_day", lambda *_: now.date())
        monkeypatch.setattr(trading_calendar, "is_market_live", lambda dt: dt.hour == 13)
        monkeypatch.setattr(container, "get_container", lambda: SimpleNamespace(intraday_strategy_engine=live))
        compute = AsyncMock(return_value={"trade_date": day, "signals_by_strategy": {strategy: [signal]}})
        monkeypatch.setattr(live, "_compute_overview_unlocked", compute)
        args = discover()["intraday_act_on_intraday_signal"].parse(
            {"signal_id": key, "symbol": symbol, "action": "watching"}
        )
        async with db.read_session() as session:
            with pytest.raises(HTTPException) as error:
                await changes.signal(session, args)
            assert error.value.status_code == 409
            live._emitted_signals[key] = symbol
            before = await changes.signal(session, args)
        token = observing.set(True)
        try:
            assert await live.capture_live_signals(now) == 0
        finally:
            observing.reset(token)
        assert await live.capture_live_signals(now.replace(hour=15)) == 0
        compute.assert_not_awaited()
        assert sum(await asyncio.gather(live.capture_live_signals(now), live.capture_live_signals(now))) == 1
        assert compute.await_args.kwargs == {"now": now, "capture_features": True}
        signal["trigger_price"] = 9.99
        assert await live._persist_signal_logs(day, [signal]) == 0
        live = engine()
        await live._hydrate_today_triggers(day)
        assert live._signal_first_price[(day, strategy, symbol)] == 9.87
        assert live._signal_first_ts[(day, strategy, symbol)][0] == "13:26:42"
        async with db.read_session() as session:
            after = await changes.signal(session, args)
            assert before["fingerprint"] == after["fingerprint"]
            assert (await session.get(IntradaySignalLog, 1)).signal_id == key
        await live.set_signal_action(key, symbol=symbol, action="watching")
        await cache.set("intraday:overview:v2:ALL:1", {"old": True}, ttl_seconds=60)
        await live.set_signal_action(key, symbol=symbol, action="clear")
        assert await cache.get("intraday:overview:v2:ALL:1") is None
    finally:
        await db.close()


def test_new_indicator_series_is_published_with_latest_values_without_field_registration():
    from app.schemas.market import GetKlineWithIndicatorsResponse

    key = "ext_sample_trend"
    values = [None] * 20 + [float(i) for i in range(240)]
    result = GetKlineWithIndicatorsResponse.model_validate(
        {"indicators": {key: values, "private_token": [1.0]}}
    )
    shown = project(result.model_dump(exclude_unset=True), result.model_json_schema())
    assert list(shown["indicators"]) == [key]
    sequence = shown["indicators"][key]
    assert isinstance(sequence, ChronologicalSeries)
    assert sequence == values[-150:]
    compact, _ = serialize_tool_payload_for_llm(shown, max_chars=600)
    assert json.loads(compact)["indicators"][key][-1] == 239


def test_large_ladder_keeps_totals_ranked_stocks_and_newest_history(monkeypatch):
    from app.schemas.short_term import GetSentimentAndLadderResponse

    spec = SimpleNamespace(
        name="ladder", inputs=Input, output=GetSentimentAndLadderResponse,
        version=1, columns=frozenset(), preview=None,
    )
    stocks = [{"name": "股" * 730, "symbol": f"60{i:04}.SH", "internal": "hidden"} for i in range(140)]
    data = {
        "sentiment": {"limit_up_count": 140, "promotion_rate": 12.5, "up_ratio": 40.0},
        "ladder": [{"board_level": 1, "count": 140, "stocks": stocks}],
        "history": [{"limit_up_count": n} for n in range(80)],
    }
    monkeypatch.setattr(results, "discover", lambda: {"ladder": spec})
    monkeypatch.setattr(results, "_cache", results.OrderedDict())
    token = current_owner.set("owner")
    marker = results.reference.set("")
    try:
        results.capture(spec, Input(), data)
        snapshot = results.lookup(results.reference.get())
        assert "可见行数" in snapshot["series_window"]
        actual = snapshot["data"]
        assert actual["sentiment"] == data["sentiment"]
        level = actual["ladder"][0]
        assert level["count"] == 140 and 0 < len(level["stocks"]) <= 30
        assert level["stocks"][0]["symbol"] == "600000.SH"
        assert "internal" not in level["stocks"][0]
        assert actual["history"][-1]["limit_up_count"] == 79
        assert isinstance(actual["history"], ChronologicalSeries)
    finally:
        results.reference.reset(marker)
        current_owner.reset(token)


def test_intraday_forecast_uses_the_same_contract_for_holdings_and_strategy():
    from app.schemas.intraday import GetIntradayOverviewResponse

    forecast = {"dominant_label": "测试", "hold_support_prob": 0.31}
    signal = {"symbol": "600000.SH", "lhb_next_day_forecast": {**forecast, "internal": True}}
    payload = {
        "signals": [signal],
        "holding_t_signals": [signal],
        "signals_by_strategy": {"strat_one": [signal]},
    }
    model = GetIntradayOverviewResponse.model_validate(payload)
    visible = project(model.model_dump(exclude_unset=True), model.model_json_schema())
    assert visible["signals"] == visible["holding_t_signals"] == visible["signals_by_strategy"]["strat_one"]
    assert visible["signals"][0]["lhb_next_day_forecast"] == forecast


def test_nested_business_results_retain_public_details_and_hide_undeclared_fields():
    from app.schemas.evolution import GetEvolutionOverviewResponse
    from app.schemas.research import GetSimulatedPortfolioResponse
    from app.schemas.short_term import GetPostMarketReplayResponse

    def visible(model, raw):
        payload = model.model_validate(raw).model_dump(exclude_unset=True)
        assert "internal_only" in str(payload)
        public = project(payload, model.model_json_schema())
        assert "internal_only" not in str(public)
        return public

    stock = {"symbol": "600519.SH", "name": "样本", "role_key": "leader", "role_label": "领涨"}
    replay = visible(GetPostMarketReplayResponse, {"replay_cockpit": {
        "roles": {"领涨": [{**stock, "internal_only": 7}]},
        "overlay_series": [{
            **stock, "is_focus": True, "pct_chg": 2.0,
            "points": [{"hhmm": "15:00", "price": 10.2, "pct": 2.0, "internal_only": 9}],
            "events": [{"hhmm": "14:57", "type": "break", "label": "突破", "pct": 1.8}],
        }],
    }})["replay_cockpit"]
    assert replay["roles"]["领涨"][0] == stock
    assert isinstance(replay["overlay_series"][0]["points"], ChronologicalSeries)
    assert replay["overlay_series"][0]["events"][0]["label"] == "突破"
    portfolio = visible(GetSimulatedPortfolioResponse, {"quant_risk": {"high_corr_pairs": [{
        "sym_a": "600519.SH", "sym_b": "000001.SZ", "name_a": "甲", "name_b": "乙",
        "corr": 0.9, "internal_only": True,
    }]}})
    assert portfolio["quant_risk"]["high_corr_pairs"][0]["corr"] == 0.9
    evolution = visible(GetEvolutionOverviewResponse, {
        "regime": {"confidence": 0.5, "regime_label": "震荡", "internal_only": "x"},
        "audit_events": [{"id": 2, "actor": "system", "action_type": "check", "metadata": {
            "candidate_backfilled": 5, "watchdog_rolled_back": [], "internal_only": "private",
        }}],
    })
    assert evolution["regime"]["regime_label"] == "震荡"
    assert evolution["audit_events"][0]["metadata"]["candidate_backfilled"] == 5


def test_policy_projection_uses_registered_strategy_ids_only():
    from app.api.v1.evolution import POLICY_COLUMNS
    from app.core.policy_models import DEFAULT_INTRADAY_STRATEGY_IDS
    from app.schemas.evolution import ListPolicyDomainsResponse

    multipliers = dict.fromkeys(DEFAULT_INTRADAY_STRATEGY_IDS, 1.0)
    data = {"items": [{"payload": {"multipliers": {
        **multipliers, "strat_unknown_private": 9, "api_key": "private",
    }}}]}
    visible = project(data, ListPolicyDomainsResponse.model_json_schema(), columns=POLICY_COLUMNS)
    assert visible["items"][0]["payload"]["multipliers"] == multipliers


def test_desktop_parent_pipe_requires_only_read_access(monkeypatch):
    import os

    from app.cli import _parent_pipe_open

    if os.name == "nt":
        def forbid_mode_change(*args):
            raise PermissionError("只读管道不允许修改属性")

        monkeypatch.setattr(os, "set_blocking", forbid_mode_change)

    read_fd, write_fd = os.pipe()
    try:
        try:
            parent_open = _parent_pipe_open(read_fd)
            assert parent_open()
            os.write(write_fd, b"still running")
            assert parent_open()
        finally:
            os.close(write_fd)
        assert not parent_open()
    finally:
        os.close(read_fd)


def test_lhb_graph_survives_nested_projection_without_new_private_fields():
    relation = {
        "branch_a": "席位甲",
        "branch_b": "席位乙",
        "co_buy_count": 2,
        "pmi_score": 0.83,
        "same_exit_ratio": 0.0,
        "synergy_alpha_pct": -7.35,
        "relation_tag": "toxic_pair",
    }
    raw = {"graph_highlights": [{**relation, "internal_memo": "内部"}]}
    for response, payload, key in (
        (GetLhbDriftRadarResponse, raw, None),
        (GetEvolutionOverviewResponse, {"lhb_radar": raw}, "lhb_radar"),
    ):
        data = response.model_validate(payload).model_dump(exclude_unset=True)
        public = project(data, response.model_json_schema())
        assert (public[key] if key else public) == {"graph_highlights": [relation]}


def test_replay_snapshot_includes_strategy_values_and_filters_undeclared_fields():
    context = {"vwap": 1.486, "dist_vwap_pct": -5.11, "gate_score": None, "priority": "P1"}
    raw = {"items": [{"context_snapshot": {**context, "private_notes": "内部"}}]}
    public = project(raw, ListDecisionSignalsReplayResponse.model_json_schema())
    assert public == {"items": [{"context_snapshot": context}]}

    signal = {
        "close_price": 1.51,
        "lhb_next_day_forecast": {"action_probs": {"hold": 0.47, "dump": 0.53}},
    }
    data = GetIntradayOverviewResponse(replay_timeline=[{**signal, "debug_info": 1}])
    assert project(data.model_dump(exclude_unset=True), data.model_json_schema()) == {
        "replay_timeline": [signal]
    }


@pytest.mark.asyncio
async def test_shared_news_fallback_keeps_the_engine_cache_pristine(monkeypatch):
    from app.tools import research_queries as queries

    code = "600519.SH"
    monkeypatch.setattr(queries, "resolve_symbol_or_name", AsyncMock(return_value=(code, "贵州茅台")))
    cached = {"items": [{"symbols": [code]}]}
    fetch = AsyncMock(side_effect=[{"items": []}, cached, {"items": []}])
    quotes = {code: SimpleNamespace(name="贵州茅台", price=100.0, pct_chg=1.2)}
    c = SimpleNamespace(
        news_engine=SimpleNamespace(get_news_feed=fetch),
        universe_engine=SimpleNamespace(
            get_latest_quotes_map=lambda: quotes,
            get_microstructure_map=lambda: {},
            get_name_and_industry_maps=AsyncMock(return_value=({}, {})),
        ),
    )
    args = dict(importance="", sentiment="", source="", category="", hide_noise=True, symbol=code, limit=8)
    news = await queries.query_news_feed(c, **args, keyword="", force_refresh=True)
    first, fallback = fetch.await_args_list
    assert first.kwargs["symbol"] == code and first.kwargs["force_refresh"]
    assert fallback.kwargs["keyword"] == "贵州茅台" and not fallback.kwargs["force_refresh"]
    assert news["matched_by"] == "keyword:贵州茅台"
    assert news["items"][0]["live_symbols"][0]["pct_chg"] == 1.2
    assert cached == {"items": [{"symbols": [code]}]}
    assert await queries.query_news_feed(c, **args, keyword="指定查询") == {"items": []}
    assert fetch.await_count == 3


@pytest.mark.asyncio
async def test_shared_etf_distinguishes_missing_shares_from_observed_zero(monkeypatch):
    from app.tools import research_queries as queries

    monkeypatch.setattr(queries, "resolve_symbol_or_name", AsyncMock(return_value=("510300.SH", "")))
    cached = {"summary": {"total_net_flow_5d": 0}}
    fetch = AsyncMock(side_effect=[
        cached, {**cached, "shares_as_of": "2026-12-31"},
        {"summary": {"total_net_flow_5d": -125_000_000}},
    ])
    c = SimpleNamespace(national_etf_engine=SimpleNamespace(get_overview=fetch))
    args = dict(focus_symbol="510300", holder_category="", window_days=20, report_period="")
    missing, observed, actual = [await queries.query_national_etf(c, **args) for _ in range(3)]
    assert missing["summary"]["total_net_flow_5d"] is None
    assert missing["summary"]["total_net_flow_5d_yi"] is None
    assert observed["summary"]["total_net_flow_5d_yi"] == 0
    assert actual["summary"]["total_net_flow_5d_yi"] == -1.25
    assert cached == {"summary": {"total_net_flow_5d": 0}}
