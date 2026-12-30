"""Directory enrichments are additive; dated evidence filters current selection, not user records."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import httpx
import polars as pl
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.api.v1 import market, system
from app.engines import market_sync, screener_scoring
from app.engines.market_sync import MarketSyncService
from app.engines.screener import ScreenerEngine
from app.engines.universe import MarketUniverseEngine
from app.providers.base import SecurityInfo
from app.providers.exchange_listings import _parse
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.listings import (
    ListingFact,
    current_episode,
    listing_state,
    load_periods,
    merge_periods,
    restrict_history,
)
from app.storage.models import Security, WatchlistItem

SYM = "300090.SZ"
D = date.fromisoformat
END = ListingFact(SYM, D("2010-06-25"), D("2020-08-25"), D("2026-12-30"), "szse_ended")
# An artificial later listing used only in the relisting edge-case test.
RELIST = ListingFact(SYM, D("2024-06-05"), None, D("2026-12-30"), "szse_listed")


@pytest.fixture
async def db(tmp_path):
    handle = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'settings.db'}")
    await handle.initialize()
    try:
        yield handle
    finally:
        await handle.close()


def test_strict_exchange_parsing():
    facts, bad = _parse(
        [
            {"证券代码": "300090", "上市日期": "2010-06-25", "终止上市日期": "2020-08-25"},
            {"证券代码": "300090", "上市日期": "2010-06-25", "暂停上市日期": "2011-01-01"},
            {"证券代码": "300091", "上市日期": "2020-08-25", "终止上市日期": "2010-06-25"},
            {"证券代码": "200001", "上市日期": "1992-02-01", "终止上市日期": "2010-01-01"},
        ],
        "szse_ended",
        END.observed_on,
    )
    assert facts == [END] and bad == 2
    conflict = [
        {"证券代码": "300090", "上市日期": "2010-06-25", "终止上市日期": v}
        for v in ("2020-08-25", "2021-08-25")
    ]
    assert _parse(conflict, "szse_ended", END.observed_on) == ([], 2)
    assert _parse(
        [{"COMPANY_CODE": "600222", "LIST_DATE": "2000-01-01", "DELIST_DATE": "-"}],
        "sse_ended",
        END.observed_on,
    ) == ([], 1)
    assert (
        _parse(
            [{"A_STOCK_CODE": "600222", "LIST_DATE": "2000-01-01"}], "sse_listed", END.observed_on
        )[0][0].ended_on
        is None
    )


async def test_user_api_and_current_scopes_preserve_archives(db, monkeypatch):
    cache = MemoryTTLCache()
    monkeypatch.setattr(market_sync.trading_calendar, "today_cn", lambda: END.observed_on)

    async def catalog():
        return [SecurityInfo(symbol=SYM, code="300090", name="盛运退", exchange="SZ")], "cninfo"

    async def feed():
        return [END], {"sse_ended": {"status": "unavailable"}, "szse_ended": {"status": "received"}}

    monkeypatch.setattr(market_sync, "fetch_exchange_listings", feed)
    sync = MarketSyncService(SimpleNamespace(fetch_security_list=catalog), None, db, cache)
    c = SimpleNamespace(db=db, cache=cache, market_sync=sync)
    monkeypatch.setattr(market, "get_container", lambda: c)
    monkeypatch.setattr(system, "get_container", lambda: c)
    app = FastAPI()
    app.include_router(market.router, prefix="/api/v1")
    app.include_router(system.router, prefix="/api/v1")
    async with db.session() as sess:
        sess.add(WatchlistItem(symbol=SYM, name="盛运退", note="retain", group_name="研究"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://local"
    ) as client:

        async def search(q, **options):
            res = await client.get("/api/v1/market/search", params={"q": q, **options})
            assert res.status_code == 200, res.text
            return res.json()["items"]

        res = await client.post("/api/v1/system/sync/securities")
        assert (
            res.status_code == 200
            and res.json()["listing_sources"]["sse_ended"]["status"] == "unavailable"
        )
        for q in ["300090", "盛运退", "syt", "shengyuntui"]:
            assert not await search(q)
            hits = await search(q, include_inactive="true")
            assert hits[0]["symbol"] == SYM and hits[0]["listing_status"] == "delisted"
        assert not await search("300090", as_of="2010-06-24")
        assert (await search("300090", as_of="2010-06-25"))[0]["listing_status"] == "listed"
        assert (await search("300090", as_of="2020-08-24"))[0]["symbol"] == SYM
        assert not await search("300090", as_of="2020-08-25")
        assert (await search("600519"))[0]["listing_status"] == "unknown"

        async def broken():
            raise OSError("exchange temporarily unavailable")

        monkeypatch.setattr(market_sync, "fetch_exchange_listings", broken)
        res = await client.post("/api/v1/system/sync/securities")
        assert res.status_code == 200 and res.json()["source"] == "cninfo"
        assert res.json()["listing_sources"]["exchange_listings"]["status"] == "unavailable"
        assert not await search("300090")

    universe = MarketUniverseEngine(None, None, db, sync, cache)
    assert SYM not in {r.symbol for r in await universe.get_equity_directory()}
    lake = SimpleNamespace(list_mature_symbols=lambda **kwargs: [SYM])
    screener = ScreenerEngine(None, lake, db, sync, None, None, cache)
    monkeypatch.setattr(screener_scoring, "ACTIVE_UNIVERSE", [(SYM, "盛运退", "test")])
    assert SYM not in {row[0] for row in await screener._resolve_universe("watchlist")}
    assert await screener._resolve_universe("lake") == []
    assert await screener._resolve_universe("core") == []
    # Live screen uses the selected (now empty) pool, not a benchmark/stock fallback.
    screen = await screener.run_screen(strategy_id="builtin_right_ma_bull", universe_scope="lake")
    assert screen["scanned_count"] == 0 and screen["matches"] == []
    async with db.read_session() as sess:
        assert (
            await sess.scalar(select(WatchlistItem).where(WatchlistItem.symbol == SYM))
        ).note == "retain"
        assert (await sess.get(Security, SYM)).name == "盛运退"


async def test_relisting_and_stale_snapshots(db):
    stale = ListingFact(SYM, END.listed_on, None, D("2018-12-13"), "szse_listed")
    async with db.session() as sess:
        await merge_periods(sess, [END, stale, RELIST])
    async with db.session() as sess:
        await merge_periods(sess, [])
        await merge_periods(sess, [stale])
    async with db.read_session() as sess:
        periods = (await load_periods(sess, [SYM]))[SYM]
    assert periods == [RELIST, END]
    assert [
        listing_state(periods, D(day))
        for day in ("2020-08-24", "2020-08-25", "2024-06-04", "2024-06-05", "2030-01-01")
    ] == ["listed", "delisted", "delisted", "listed", "unknown"]
    frame = pl.DataFrame({"trade_date": [D("2020-08-24"), D("2020-08-25"), D("2024-06-04")]})
    valid, terminal = restrict_history(frame, periods)
    assert valid["trade_date"].to_list() == [D("2020-08-24")] and terminal == "2020-08-25"
    assert frame.height == 3  # original bars retained
    assert current_episode(frame, periods, D("2025-01-01")).is_empty()
    mixed = pl.concat([frame, pl.DataFrame({"trade_date": [RELIST.listed_on]})])
    assert current_episode(mixed, periods, D("2025-01-01"))["trade_date"].to_list() == [
        RELIST.listed_on
    ]
    with pytest.raises(ValueError, match="多个上市阶段"):
        restrict_history(
            pl.concat([frame, pl.DataFrame({"trade_date": [D("2024-06-05")]})]), periods
        )


async def test_portfolio_panel_keeps_pre_delisting_only(db):
    from datetime import timedelta

    from app.engines.backtest import PortfolioBacktestEngine

    async with db.session() as sess:
        await merge_periods(sess, [END])
    days = [END.ended_on + timedelta(days=i) for i in range(-100, 4)]
    other = "000001.SZ"
    frame = pl.DataFrame(
        {
            "trade_date": days,
            **{key: [10.0] * len(days) for key in ("open", "high", "low", "close")},
            "volume": [100000.0] * len(days),
            "amount": [1000000.0] * len(days),
        }
    )
    lake = SimpleNamespace(
        list_mature_symbols=lambda *_: [SYM, other],
        get_daily_bars_batch=lambda *_, **kw: {SYM: frame, other: frame},
        get_daily_bars=lambda *_, **kw: pl.DataFrame(),
        get_valuations_history_batch=lambda *_: {},
        get_capital_flows_history_batch=lambda *_: {},
    )
    engine = PortfolioBacktestEngine(
        lake, ScreenerEngine(None, lake, db, None, None, None, MemoryTTLCache())
    )
    ctx = await engine._prepare_context(
        custom_dsl={"rules": [{"field": "pct_chg", "op": ">=", "value": 0}]}
    )
    assert ctx["ok"] and ctx["stock_series"][SYM]["listing_end"] == "2020-08-25"
    assert SYM in dict(ctx["daily_candidates"]["2020-08-24"])
    assert SYM not in dict(ctx["daily_candidates"]["2020-08-25"])
    assert ctx["stock_series"][SYM]["dates"][-1] == "2020-08-24"
    assert ctx["timeline"][-1] > "2020-08-25"  # other symbols unaffected
