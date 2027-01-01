"""交易所在市名单、目录失效保护和全市场样本边界。"""

from datetime import date, datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from app.core.calendar import CN_TZ
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.core.symbol import normalize_symbol
from app.engines.auto_sync import compute_market_breadth_from_lake
from app.engines.market_sync import MarketSyncService
from app.engines.screener_scoring import ScreenerEngineScoringMixin
from app.engines.universe import MarketUniverseEngine
from app.providers.base import BaseDataProvider, DataCapability, QuoteSnapshot, SecurityInfo
from app.providers.builtin.exchange_listings import _listing, _szse_listings, sse_listings
from app.providers.market_scan import LISTING_MARKETS
from app.providers.router import AllProvidersFailedError, DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.listings import ListingFact, load_periods
from app.storage.models import Security, SecurityListing
from app.tools.security_search import query_search_securities

DAY = date(2026, 12, 31)


def info(symbol, venue=None):
    s = normalize_symbol(symbol)
    return SecurityInfo(
        symbol=symbol, code=s.code, exchange=s.exchange.value, name=f"样本{s.code}",
        board=s.board.value, listing_source=venue,
    )


class Directory(BaseDataProvider):
    capabilities = {DataCapability.SECURITY_LIST}

    def __init__(self, pid, market, symbols, *, inactive=False):
        self.provider_id = pid
        self.listing_market = market
        self.includes_inactive_securities = inactive
        self.fetch_security_list = AsyncMock(return_value=[info(s) for s in symbols])


async def test_directory_recovers_only_missing_venue_and_never_replaces_it_with_history(monkeypatch):
    monkeypatch.setitem(LISTING_MARKETS, "SH", 1)
    monkeypatch.setitem(LISTING_MARKETS, "SZ", 1)
    monkeypatch.setitem(LISTING_MARKETS, "BJ", 1)
    sh = Directory("sh", "SH", ["600519.SH"])
    sz = Directory("sz", "SZ", ["000034.SZ", "000034.SZ"])
    bj = Directory("bj", "BJ", ["920208.BJ"])
    legacy = Directory("dictionary", "", ["000003.SZ"], inactive=True)
    recovery = Directory("recovery", "", ["000001.SZ", "600000.SH"])
    pm = PluginManager()
    for p in [sh, sz, bj, legacy, recovery]:
        pm.register(PluginDescriptor(
            plugin_id=p.provider_id, name=p.provider_id, category=PluginCategory.PROVIDER, instance=p,
        ))
    router = DataRouter(pm)
    try:
        items, source = await router.fetch_security_list()
        assert set(source.split("+")) == {"sh", "bj", "recovery"}
        assert {s.symbol: s.listing_source for s in items} == {
            "600519.SH": "sh", "920208.BJ": "bj", "000001.SZ": None,
        }
        recovery.fetch_security_list.return_value = []
        with pytest.raises(AllProvidersFailedError):
            await router.fetch_security_list()
        legacy.fetch_security_list.assert_not_awaited()
    finally:
        await router.close_all()


async def test_directory_cross_checks_dictionary_against_trading_session(monkeypatch, freeze_market_clock):
    freeze_market_clock(datetime(2026, 12, 31, 16, tzinfo=CN_TZ))
    for market in LISTING_MARKETS:
        monkeypatch.setitem(LISTING_MARKETS, market, 1)
    pm = PluginManager()
    codes = ["600519.SH", "000001.SZ", "920208.BJ", "600555.SH", "000003.SZ", "600002.SH"]
    dictionary = Directory("dictionary", "", codes, inactive=True)
    check = Directory("timed", "", [])
    check.capabilities = {DataCapability.SPOT_QUOTE}
    check.has_exchange_time = True
    check.scan_markets = set(LISTING_MARKETS)
    # 当日 09:25 起有效，停牌零成交也保留。初始化、昨日或无时区的时间戳均不作上市凭证。
    stamp = datetime(2026, 12, 31, 9, 25, tzinfo=CN_TZ)
    dates = [stamp, stamp, stamp, stamp.replace(minute=10), stamp.replace(day=30), stamp.replace(tzinfo=None)]
    check.fetch_spot_quotes = AsyncMock(return_value=[
        QuoteSnapshot(symbol=s, name="样本", price=10, prev_close=10, exchange_timestamp=t)
        for s, t in zip(codes, dates, strict=True)
    ])
    for p in (dictionary, check):
        pm.register(PluginDescriptor(
            plugin_id=p.provider_id, name=p.provider_id, category=PluginCategory.PROVIDER, instance=p,
        ))
    router = DataRouter(pm)
    try:
        items, source = await router.fetch_security_list()
        assert {s.symbol for s in items} == set(codes[:3])
        assert all(s.listing_source is None for s in items)
        assert source == "dictionary+timed"
        check.fetch_spot_quotes.return_value = check.fetch_spot_quotes.return_value[:2]
        with pytest.raises(AllProvidersFailedError):
            await router.fetch_security_list()
    finally:
        await router.close_all()


def test_listing_effective_date_and_venue(freeze_market_clock):
    freeze_market_clock(datetime(2026, 12, 31, 16, tzinfo=CN_TZ))
    assert _listing("SZ", "302132", "样本", "J 金融业", "2026-12-31").industry == "金融业"
    assert _listing("SH", "600000", "样本", "", "20270101") is None
    assert _listing("SH", "600000", "样本", "", "20200101", "20261231") is None
    with pytest.raises(ValueError):
        _listing("SH", "000001", "样本", "", "20101010")


def test_szse_export_checks_declared_count_and_header():
    from openpyxl import Workbook

    book = Workbook()
    book.active.append(["所属行业", "A股简称", "A股代码", "A股上市日期"])
    book.active.append(["C 制造业", "样本", "302132", "2020-01-01"])
    buf = BytesIO()
    book.save(buf)
    book.close()
    item, = _szse_listings(buf.getvalue(), 1)
    assert item.industry == "制造业" and item.board == "chinext"
    assert item.listed_on == date(2020, 1, 1)
    with pytest.raises(ValueError, match="行数"):
        _szse_listings(buf.getvalue(), 2)


async def test_sse_directory_requires_complete_parts():
    def respond(request):
        code = request.url.params["STOCK_TYPE"]
        assert code in ("1", "8")
        row = dict(STOCK_TYPE=code, A_STOCK_CODE="600000" if code == "1" else "689009",
                   SEC_NAME_CN="样本", CSRC_CODE_DESC="制造业", LIST_DATE="20200101", DELIST_DATE="-")
        data = dict(pageNo=1, pageCount=1, total=2 if truncated and code == "8" else 1, data=[row])
        return httpx.Response(200, json={"pageHelp": data})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        truncated = False
        result = await sse_listings(client, AsyncMock())
        assert [r.symbol for r in result] == ["600000.SH", "689009.SH"]
        truncated = True
        with pytest.raises(ValueError, match="记录数"):
            await sse_listings(client, AsyncMock())


async def test_partial_listing_supplement_only_fills_missing_dates(tmp_path, monkeypatch):
    current = info("600519.SH", "sse")
    current.listed_on = date(2001, 8, 27)
    missing = info("600000.SH", "sse")
    report = {"status": "received", "accepted": 2}
    fallback = [
        ListingFact(item.symbol, date(2020, 1, 1), None, DAY, "sse_listed")
        for item in (current, missing)
    ]
    feed = AsyncMock(side_effect=[([], {}), (fallback, {"sse_listed": report})])
    monkeypatch.setattr("app.engines.market_sync.fetch_exchange_listings", feed)
    router = SimpleNamespace(fetch_security_list=AsyncMock(return_value=([current, missing], "sse")))
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'partial.db').as_posix()}")
    await db.initialize()
    try:
        receipt = await MarketSyncService(router, None, db, MemoryTTLCache()).sync_security_directory()
        feed.assert_awaited_with(("sse_listed",))
        assert receipt["listing_sources"]["sse_listed"] == {
            "status": "partial", "accepted": 1, "supplement": report,
        }
        async with db.read_session() as session:
            periods = await load_periods(session, [current.symbol, missing.symbol])
        assert [p.listed_on for p in periods[current.symbol]] == [current.listed_on]
        assert periods[missing.symbol] == [fallback[1]]
    finally:
        await db.close()


async def test_directory_sync_keeps_history_but_filters_search_and_screener(tmp_path, monkeypatch):
    async def terminal_reports():
        return [], {}

    terminal = AsyncMock(side_effect=terminal_reports)
    monkeypatch.setattr("app.engines.market_sync.fetch_exchange_listings", terminal)
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'listing.db').as_posix()}")
    await db.initialize()
    try:
        cache = MemoryTTLCache()
        current, old = info("600519.SH", "sse"), info("600555.SH", "sse")
        other = info("000001.SZ", "szse")
        for item in (current, old, other):
            item.listed_on = date(2005, 1, 1)
        router = SimpleNamespace(fetch_security_list=AsyncMock(return_value=([current, old, other], "sse+szse")))
        lake = SimpleNamespace(list_mature_symbols=lambda **kw: [current.symbol, old.symbol, other.symbol])
        sync = MarketSyncService(router, lake, db, cache)
        receipt = await sync.sync_security_directory()
        terminal.assert_awaited_once_with()
        assert receipt["listing_sources"]["sse_listed"] == {"status": "received", "accepted": 2}
        assert receipt["listing_sources"]["szse_listed"]["accepted"] == 1
        router.fetch_security_list.return_value = [current], "sse"
        await cache.set("universe:meta_maps", "stale", ttl_seconds=60)
        await sync.sync_security_directory()
        assert terminal.await_count == 2
        assert await cache.get("universe:meta_maps") is None
        async with db.read_session() as session:
            assert await session.get(Security, old.symbol)
            periods = await load_periods(session, [old.symbol])
            assert periods[old.symbol][0].listed_on == old.listed_on
            assert set(await session.scalars(select(SecurityListing.symbol))) == {current.symbol, other.symbol}
        engine = MarketUniverseEngine(router, lake, db, sync, cache)
        assert {r.symbol for r in await engine._local_equities()} == {current.symbol, other.symbol}
        assert (await query_search_securities(SimpleNamespace(db=db), q=old.code, limit=5))["items"] == []
        symbols = await ScreenerEngineScoringMixin._resolve_universe(
            SimpleNamespace(_db=db, _lake=lake), "lake",
        )
        assert {s for s, _, _ in symbols} == {current.symbol, other.symbol}
    finally:
        await db.close()


def test_whole_market_includes_tail_beyond_5500_and_excludes_funds(tmp_path):
    lake = MarketDataLake(tmp_path / "market.db", tmp_path / "parquet")
    lake.initialize()
    try:
        lake.conn.execute(
            """
            INSERT INTO daily_bars (symbol, trade_date, open, high, low, close, volume, amount)
            SELECT symbol, DATE '2026-01-01' + CAST(d AS INTEGER), price, price, price, price, 100, price*100
            FROM (
                SELECT CASE WHEN i = 5501 THEN '510300.SH' ELSE CAST(i + 600000 AS VARCHAR) || '.SH' END AS symbol,
                       d, IF(i >= 5500, 100 - d, 100 + d) AS price
                FROM range(5502) s(i) CROSS JOIN range(30) t(d)
            )
            """
        )
        assert len(lake.list_mature_symbols(equities_only=True)) == 5501
        assert len(lake.list_covered_symbols()) == 5502
        assert lake.list_mature_symbols(limit=1) == ["510300.SH"]
        rows, count = lake.compute_market_breadth_sql(limit_days=5)
        assert count == lake.get_breadth_sample_count(rows[-1]["trade_date"]) == 5501
        assert rows[-1]["nh_count"] == 5500 and rows[-1]["nl_count"] == 1
        assert rows[-1]["pct_above_ma60"] is None
        report = compute_market_breadth_from_lake(SimpleNamespace(lake=lake), lookback_days=5)
        assert report["updated_days"] == 5
        stored = lake.get_market_breadth_history(limit=1)[0]
        assert stored["nh_count"] == 5500 and stored["nl_count"] == 1
        panel = lake.get_rrg_daily_panel()
        assert panel["symbol"].n_unique() == 5501 and "510300.SH" not in panel["symbol"]
    finally:
        lake.close()
