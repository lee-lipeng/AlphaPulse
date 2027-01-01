"""历史龙虎榜的交易日、榜别、跨源回退与多席位计数。"""

import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pandas as pd
import pytest
from sqlalchemy import func, select

from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.engines.lhb_dynamics import LhbDynamicsEngine
from app.engines.lhb_dynamics_common import distinct_seat_trades
from app.engines.sentiment_replay import SentimentReplayEngine
from app.engines.short_term_akshare import ShortTermEngineAkshareMixin
from app.operations.scope import observing
from app.providers.builtin.eastmoney import EastmoneyDirectProvider
from app.providers.builtin.sina_lhb import SinaLhbProvider, parse_listing, parse_seats
from app.providers.lhb import checked_lhb_detail
from app.providers.router import AllProvidersFailedError, DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import LhbSeatDetail

DAY = date(2026, 12, 30)
TD = DAY.isoformat()
NEXT = "2026-12-31"
SYM = "000938.SZ"


def _page(td=TD, kind="01", reason="日涨幅偏离"):
    return (
        "<tr><td>1</td><td>000938</td><td>证券甲</td><td>12</td>"
        "<td>10</td><td>50</td><td>600</td>"
        f"""<td><a onclick="showDetail('{kind}','000938','{td}',this)">详情</a></td></tr>"""
        f'<tr id="stock{kind}_000938"><td>上榜原因：{reason}&emsp;</td></tr>'
    )


def _seats():
    def row(i):
        return dict(SYMBOL="000938", type="01", comName="机构专用" if i < 3 else f"营业部（{i}）",
                    buyAmount=str(10 - i), sellAmount=str(i + 1))

    return {"buy": [row(i) for i in (4, 1, 7, 3, 3)], "sell": [row(i) for i in (2, 4, 5, 6, 0)]}


def _body(data):
    return "var details=(" + json.dumps(data) + ");"


def test_listing_requires_exact_day_and_prefers_one_day():
    page = _page(NEXT) + _page(kind="38", reason="") + _page()
    assert not parse_listing(page, "2026-12-29")
    item = parse_listing(page, TD)[SYM]
    assert not item["is_3day_list"] and item["total_amount"] == 6_000_000 and item["list_type"] == "01"
    assert parse_listing(_page(kind="38", reason=""), TD)[SYM]["is_3day_list"]
    assert not parse_listing(_page().replace("stock01_000938", "stock01_000939"), TD)


def test_incomplete_or_conflicting_backup_seats_are_rejected():
    item = parse_listing(_page(), TD)[SYM]
    for key, value in (("type", "05"), ("SYMBOL", "000939"), ("buyAmount", "nan")):
        data = _seats()
        data["buy"][0][key] = value
        with pytest.raises(ValueError):
            parse_seats(_body(data), item)
    data = _seats()
    data["buy"].pop()
    with pytest.raises(ValueError, match="不足"):
        parse_seats(_body(data), item)
    data = _seats()
    data["buy"][0] = data["buy"][1]
    with pytest.raises(ValueError, match="核对"):
        parse_seats(_body(data), item)


def _response(**kwargs):
    return httpx.Response(200, request=httpx.Request("GET", "https://example.test"), **kwargs)


async def test_eastmoney_checks_disclosure_dates_and_stock(monkeypatch):
    em = EastmoneyDirectProvider()
    ok = dict(SECURITY_CODE="000938", TRADE_DATE=TD + " 00:00:00", BUY=200, SELL=30,
              OPERATEDEPT_NAME="机构专用", EXPLANATION="单日上榜")
    data = [ok, dict(ok, SECURITY_CODE="000001"), dict(ok, SECURITY_CODE="000002", TRADE_DATE=NEXT),
            dict(ok, BUY=300), dict(ok, BUY=900, EXPLANATION="连续3个交易日达到阈值")]
    monkeypatch.setattr(em._client, "get", AsyncMock(return_value=_response(json={"result": {"data": data}})))
    try:
        listings = await em.fetch_lhb_list_by_date_fast(TD)
        assert {r["symbol"] for r in listings} == {SYM, "000001.SZ"}
        actual = await em.fetch_lhb_seat_details_fast(SYM, TD)
        assert [r["buy_amount"] for r in actual["buy"]] == [300, 200]
        assert len(actual["sell"]) == 2
    finally:
        await em.close()


async def test_disclosure_pages_separate_investor_summaries_and_branches(monkeypatch):
    em = EastmoneyDirectProvider()
    aggregate = dict(SECURITY_CODE="000938", TRADE_DATE=TD, OPERATEDEPT_NAME="自然人",
                     EXPLANATION="连续10个交易日内异常波动", BUY=999, SELL=909)
    regular = dict(aggregate, OPERATEDEPT_NAME="机构专用", EXPLANATION="连续三个交易日内涨幅偏离", BUY=32, SELL=20)
    summary_only = dict(aggregate, SECURITY_CODE="002439", EXPLANATION="严重异常期间涨幅偏离")
    # 同一标的多个原因分散在不同页。名单以营业部榜为准，只有分类统计的标的单列。
    getter = AsyncMock(side_effect=[
        _response(json={"result": {"pages": 2, "count": 3, "data": [aggregate, summary_only]}}),
        _response(json={"result": {"pages": 2, "count": 3, "data": [regular]}}),
    ])
    monkeypatch.setattr(em._client, "get", getter)
    try:
        stocks = await em.fetch_lhb_list_by_date_fast(TD)
        assert [(s["symbol"], s["seat_period"]) for s in stocks] == [(SYM, 3), ("002439.SZ", None)]
        assert getter.await_args_list[1].kwargs["params"]["pageNumber"] == "2"
        groups = [aggregate] * 10 + [dict(regular, BUY=32 + k) for k in range(5)]
        getter = AsyncMock(return_value=_response(json={"result": {"count": 15, "data": groups}}))
        monkeypatch.setattr(em._client, "get", getter)
        detail = await em.fetch_lhb_seat_details_fast(SYM, TD)
        assert int(getter.await_args.kwargs["params"]["pageSize"]) >= 15
        for side in detail.values():
            assert len(side) == 5 and all(r["branch_name"] == "机构专用" and r["is_3day_list"] for r in side)
    finally:
        await em.close()


async def test_single_side_network_loss_replaces_both_sides(monkeypatch):
    em, alt = EastmoneyDirectProvider(), SinaLhbProvider()
    pm = PluginManager()
    for p in (em, alt):
        pm.register(PluginDescriptor(
            plugin_id=p.provider_id, name=p.display_name, category=PluginCategory.PROVIDER, instance=p,
        ))
    router = DataRouter(pm)
    monkeypatch.setattr(em, "fetch_lhb_list_by_date_fast", AsyncMock(return_value=[{"trade_date": NEXT, "symbol": SYM}]))
    monkeypatch.setattr(em, "fetch_lhb_seat_details_fast", AsyncMock(return_value={"buy": [{}], "sell": []}))
    get = AsyncMock(side_effect=[
        _response(content=_page().encode("gb18030")), _response(content=_body(_seats()).encode()),
    ])
    monkeypatch.setattr(alt._client, "get", get)
    try:
        items, listing_source = await router.fetch_lhb_list(DAY)
        details, source = await router.fetch_lhb_details(SYM, DAY)
        assert items[0]["symbol"] == SYM and source == listing_source == "sina_lhb"
        assert get.await_count == 2
        assert all(c.kwargs["params"]["tradedate"] == TD for c in get.await_args_list)
        assert [r["buy_amount"] for r in details["buy"]] == [100000, 90000, 80000, 70000, 60000]
        assert [r["sell_amount"] for r in details["sell"]] == [80000, 70000, 60000, 50000, 40000]
        assert details["buy"][3]["branch_name"] == "营业部(3)"
    finally:
        await em.close()
        await alt.close()


async def test_explicit_day_has_its_own_lhb_list(monkeypatch):
    import akshare as ak

    engine = ShortTermEngineAkshareMixin()
    engine._cache = MemoryTTLCache()
    engine._router = SimpleNamespace(get_provider=lambda _: object(), fetch_lhb_list=AsyncMock())
    engine.get_sentiment_and_ladder = AsyncMock(return_value={"lhb_trade_date": NEXT, "dragon_tiger": [{"symbol": "最新"}]})
    await engine._cache.set("short_term:real_lhb", ([{"symbol": "默认缓存"}], NEXT))
    get = Mock(return_value=pd.DataFrame([
        {"上榜日": NEXT, "代码": "002439", "名称": "次日榜单"},
        {"上榜日": TD, "代码": "000938", "名称": "当日榜单", "上榜原因": "单日涨幅"},
    ]))
    monkeypatch.setattr(ak, "stock_lhb_detail_em", get)
    items, day = await engine.get_lhb_seat_candidates(DAY)
    assert [item["symbol"] for item in items] == [SYM] and day == TD and TD in items[0]["reason"]
    assert await engine.get_lhb_seat_candidates(DAY) == (items, day)
    get.assert_called_once_with(start_date="20261230", end_date="20261230")
    engine.get_sentiment_and_ladder.assert_not_awaited()
    assert await engine.get_lhb_seat_candidates(None) == ([{"symbol": "最新"}], NEXT)
    engine._router.fetch_lhb_list.return_value = ([{"symbol": SYM, "total_amount": 1234}], "sina_lhb")
    engine._try_fetch_akshare_lhb = AsyncMock(return_value=([{"symbol": "错日"}], NEXT))
    assert (await engine.get_lhb_seat_candidates(DAY))[0][0]["symbol"] == SYM


async def test_archive_and_read_cache_preserve_all_seats(tmp_path):
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'lhb.db').as_posix()}")
    await db.initialize()

    def row(buy, sell):
        return dict(branch_name="机构专用", buy_amount=buy, sell_amount=sell, net_amount=buy - sell,
                    is_3day_list=False, explanation="单日榜")

    common = row(50_000_000, 20_000_000)
    detail = {"buy": [common, row(45_000_000, 0)], "sell": [common, row(0, 10_000_000)]}
    fetch = AsyncMock(return_value=(detail, "feed"))
    router = SimpleNamespace(fetch_lhb_details=fetch, get_provider=lambda _: SimpleNamespace(short_name="行情源"))
    engine = SentimentReplayEngine(router, None, db, MemoryTTLCache(), None, None)
    engine._load_branch_stats_map = AsyncMock(return_value={})
    items = [dict(symbol=f"{i:06d}.SZ", name=str(i)) for i in range(1, 16)]

    async def count():
        async with db.read_session() as session:
            return await session.scalar(select(func.count()).select_from(LhbSeatDetail))

    try:
        token = observing.set(True)
        try:
            short = await engine.sync_and_profile_lhb_seats(items, TD)
            full = await engine.sync_and_profile_lhb_seats(items, TD, max_stocks=15)
            assert len(short) == 12 and len(full) == 15
            assert await count() == 0
            assert list(await engine.sync_and_profile_lhb_seats(items[::-1], TD))[0] == items[-1]["symbol"]
        finally:
            observing.reset(token)
        result = await engine.sync_and_profile_lhb_seats(items, TD, max_stocks=15)
        assert await count() == 60 and result == full
        for profile in result.values():
            assert profile["inst_net_yi"] == 0.65
            assert len(profile["buy_seats"]) == 2 and len(profile["sell_seats"]) == 2
            assert profile["source_name"] == "行情源" and profile["reason"] == "单日榜"
        fetch.reset_mock()
        engine._cache = MemoryTTLCache()
        assert await engine.sync_and_profile_lhb_seats(items, TD, max_stocks=15) == full
        fetch.assert_not_awaited()
    finally:
        await db.close()


def test_duplicate_same_side_is_preserved_in_either_order():
    for sides in (["sell", "buy", "buy"], ["buy", "buy", "sell"]):
        entries = ((side, ("机构专用", 20, 10), n) for n, side in enumerate(sides))
        assert len(list(distinct_seat_trades(entries))) == 2


async def test_daily_sync_tracks_missing_symbols_and_retries_without_truncation(tmp_path, monkeypatch):
    from app.engines import lhb_dynamics

    lake = MarketDataLake(tmp_path / "coverage.duckdb", tmp_path / "pq")
    lake.initialize()
    listed = [dict(symbol=f"{i:06d}.SZ") for i in range(1, 74)]
    listed.append(dict(symbol="999999.SZ", reason="分类统计", seat_period=None))
    failed = {"000002.SZ"}

    async def details(sym, day):
        if sym in failed:
            raise AllProvidersFailedError("单只暂缺")
        row = dict(rank=1, branch_name="机构专用", buy_amount=20, sell_amount=8, net_amount=12)
        return dict(buy=[row], sell=[row]), "direct"

    router = SimpleNamespace(
        fetch_lhb_list=AsyncMock(return_value=(listed, "direct")), fetch_lhb_details=details,
        fetch_lhb_batch=AsyncMock(return_value={}),
    )
    service = LhbDynamicsEngine(router=router, lake=lake, db=None, cache=MemoryTTLCache(), policy_registry=None)
    monkeypatch.setattr(lhb_dynamics, "random", SimpleNamespace(uniform=lambda *_: 0))
    monkeypatch.setattr(lhb_dynamics.trading_calendar, "latest_completed_trading_day", lambda: DAY)
    monkeypatch.setattr(service, "rebuild_trajectories_and_profiles", AsyncMock())
    monkeypatch.setattr(service, "backfill_from_sqlite_seats", AsyncMock())
    try:
        partial = await service.sync_daily_lhb_full(TD)
        assert partial["status"] == "partial" and partial["stocks"] == 72
        assert partial["expected_stocks"] == 73 and partial["missing_symbols"] == list(failed)
        assert partial["summary_only"] == {"999999.SZ": "分类统计"}
        assert lake.completed_lhb_dates() == set()
        failed.clear()
        res = await service.hydrate_history_batch(target_days=1)
        assert res["synced_dates"] == [TD] and res["rows_inserted"] == 146
        assert lake.completed_lhb_dates() == {TD}
        assert (await service.hydrate_history_batch(target_days=1))["checked_missing"] == 0
        assert router.fetch_lhb_list.await_count == 2
        with lake.read_cursor() as conn:
            assert conn.execute("SELECT COUNT(*) FROM lhb_seat_history").fetchone()[0] == 146
    finally:
        lake.close()


def _day_rows(symbol=SYM, day=TD, top=5):
    return [
        dict(symbol=symbol, trade_date=day, side=side, rank=i, branch_name=f"营业部{i}",
             buy_amount=20, sell_amount=8, net_amount=12, is_3day_list=False)
        for side in ("buy", "sell") for i in range(1, top + 1)
    ]


def test_snapshot_replaces_changed_ranks_and_rollback_preserves_manifest(tmp_path, monkeypatch):
    lake = MarketDataLake(tmp_path / "ranks.duckdb", tmp_path / "pq")
    lake.initialize()
    other = "000002.SZ"
    try:
        original = _day_rows() + _day_rows(other)
        assert lake.save_lhb_day(TD, original, {SYM, other}, set()) == (20, True)
        assert lake.save_lhb_day(NEXT, _day_rows(day=NEXT), {SYM}, set()) == (10, True)
        # 备源漏股、单股中断时都保留另一只证券，整日须重试。
        updated = _day_rows(top=3)
        updated[0]["branch_name"] = "更正后的第一名"
        for expected in ({SYM, other}, {SYM}):
            assert lake.save_lhb_day(TD, updated, expected, set()) == (6, False)
            assert lake.completed_lhb_dates() == {NEXT}
            assert lake.upsert_lhb_seat_history(original, keep_existing=True) == 0
            assert lake.conn.execute("SELECT count(*) FROM lhb_seat_history WHERE trade_date=?", [TD]).fetchone() == (16,)
        # 只剩分类统计时不应在明细表保留历史营业部，旧缓存不得重建。
        assert lake.save_lhb_day(TD, updated, {SYM}, {other}) == (6, True)
        assert lake.upsert_lhb_seat_history(original, keep_existing=True) == 0
        assert lake.completed_lhb_dates() == {TD, NEXT}
        with monkeypatch.context() as m:
            def fail(_):
                raise RuntimeError("写后检查失败")

            m.setattr(lake, "_lhb_coverage_sql", fail)
            with pytest.raises(RuntimeError, match="写后检查"):
                lake.save_lhb_day(TD, original, {SYM, other}, set())
        assert lake.completed_lhb_dates() == {TD, NEXT}
        assert lake.conn.execute(
            "SELECT branch_name FROM lhb_seat_history WHERE trade_date=? AND side='buy' AND rank=1", [TD],
        ).fetchall() == [("更正后的第一名",)]
        lake.conn.execute("DELETE FROM lhb_seat_history WHERE trade_date=? AND side='buy' AND rank=3", [TD])
        assert lake.completed_lhb_dates() == {NEXT}
        for corrupted in (updated[1:], updated + updated[:1], _day_rows(day=NEXT), _day_rows(other)):
            with pytest.raises(ValueError):
                lake.save_lhb_day(TD, corrupted, {SYM}, set())
    finally:
        lake.close()


@pytest.mark.parametrize("change", [
    {"rank": 2}, {"net_amount": 0}, {"sell_amount": float("nan")}, {"is_3day_list": True}, {"branch_name": ""},
])
def test_router_rejects_invalid_disclosed_pairs(change):
    buy, sell = _day_rows(top=1)
    with pytest.raises(ValueError):
        checked_lhb_detail({"buy": [dict(buy, **change)], "sell": [sell]})


async def test_bulk_disclosure_pages_and_single_security_fallback(monkeypatch, tmp_path):
    em = EastmoneyDirectProvider()
    pm = PluginManager()
    pm.register(PluginDescriptor(
        plugin_id=em.provider_id, name=em.display_name, category=PluginCategory.PROVIDER, instance=em,
    ))
    router = DataRouter(pm)
    other = "000002.SZ"
    lake = MarketDataLake(tmp_path / "batch.duckdb", tmp_path / "pq")
    lake.initialize()
    engine = LhbDynamicsEngine(router=router, lake=lake, db=None, cache=MemoryTTLCache(), policy_registry=None)
    repeated = False

    async def respond(url, params, **kwargs):
        assert params["filter"] == f"(TRADE_DATE='{TD}')"
        first = params["pageNumber"] == "1" or repeated
        row = dict(SECURITY_CODE=SYM[:6] if first else other[:6], TRADE_DATE=TD, OPERATEDEPT_NAME="机构专用",
                   EXPLANATION="单日上榜", BUY=100, SELL=10, NET=90)
        if not first and params["reportName"].endswith("SELL"):
            row["NET"] = 10
        return _response(json={"result": {"count": 2, "pages": 2, "data": [row]}})

    get = AsyncMock(side_effect=respond)
    buy, sell = _day_rows(symbol=other, top=1)
    fallback = AsyncMock(return_value=({"buy": [buy], "sell": [sell]}, "sina_lhb"))
    listed = [{"symbol": SYM}, {"symbol": other}]
    monkeypatch.setattr(em._client, "get", get)
    monkeypatch.setattr(router, "fetch_lhb_list", AsyncMock(return_value=(listed, em.provider_id)))
    monkeypatch.setattr(router, "fetch_lhb_details", fallback)
    try:
        result = await engine.sync_daily_lhb_full(TD)
        assert result["status"] == "ok" and result["rows"] == 4 and get.await_count == 4
        assert result["seat_sources"] == {SYM: "eastmoney", other: "sina_lhb"}
        fallback.assert_awaited_once_with(other, DAY)
        repeated = True
        assert not await router.fetch_lhb_batch([SYM, other], DAY, em.provider_id)
    finally:
        lake.close()
        await em.close()


@pytest.mark.parametrize("reason", [
    "单只标的证券的当日融资买入数量达到当日该证券总交易量的50％以上",
    "单只证券当日融券卖出数量达到规定比例",
    "连续30个交易日内严重异常波动",
])
async def test_unpaired_disclosures_do_not_fall_back_to_synthetic_pairs(monkeypatch, reason):
    item = parse_listing(_page(reason=reason), TD)[SYM]
    assert item["seat_period"] is None
    assert parse_listing(_page(reason=reason) + _page(kind="38", reason=""), TD)[SYM]["seat_period"] == 3
    with pytest.raises(ValueError, match="单侧"):
        parse_seats(_body(_seats()), item)
    buy, sell = _day_rows(top=1)
    with pytest.raises(ValueError, match="非双侧"):
        checked_lhb_detail({"buy": [dict(buy, explanation=reason)], "sell": [sell]})
    em, backup = EastmoneyDirectProvider(), SinaLhbProvider()
    response = dict(SECURITY_CODE="000938", TRADE_DATE=TD, EXPLANATION=reason, BILLBOARD_BUY_AMT=10)
    monkeypatch.setattr(em._client, "get", AsyncMock(return_value=_response(json={"result": {"data": [response]}})))
    monkeypatch.setattr(backup, "_listing", AsyncMock(return_value={SYM: item}))
    get = AsyncMock()
    monkeypatch.setattr(backup._client, "get", get)
    try:
        assert (await em.fetch_lhb_list_by_date_fast(TD))[0]["seat_period"] is None
        assert await backup.fetch_lhb_seat_details_fast(SYM, TD) == {"buy": [], "sell": []}
        get.assert_not_awaited()
    finally:
        await em.close()
        await backup.close()
