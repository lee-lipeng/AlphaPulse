"""Offline regressions for columnar screening and fresh automated alerts."""

from datetime import date, datetime, timedelta
from unittest.mock import ANY, AsyncMock

import polars as pl
import pytest
from sqlalchemy import delete

from app.core.calendar import CN_TZ
from app.engines.automation import AutomationAlertEngine
from app.engines.universe import MarketUniverseEngine
from app.providers.base import QuoteSnapshot
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import WatchlistItem

SYMBOL = "600519.SH"
NOW = datetime(2026, 12, 14, 10, 15, tzinfo=CN_TZ)
YESTERDAY = NOW - timedelta(days=3)


def quote(price, timestamp):
    return QuoteSnapshot(
        symbol=SYMBOL, name="fixture", price=price, prev_close=10, updated_at=timestamp, exchange_timestamp=timestamp
    )


@pytest.fixture
async def market(tmp_path):
    lake = MarketDataLake(tmp_path / "data.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path}/state.sqlite")
    await db.initialize()
    try:
        yield lake, db
    finally:
        await db.close()
        lake.close()


def test_batch_bars_order_nulls_and_adjustment(market):
    lake, _ = market
    lake.conn.execute("""
        INSERT INTO daily_bars (symbol, trade_date, open, high, low, close, volume, amount, pct_chg, turnover_rate, adj_factor) VALUES
          ('600519.SH', '2026-12-09', 8.00007, 9, 7, 8, 10, 100, NULL, NULL, .5),
          ('600519.SH', '2026-12-10', 8.00007, 9, 7, 8, 10, 100, NULL, NULL, .5),
          ('600519.SH', '2026-12-11', 4, 5, 3, 4, 10, 100, 1.0, NULL, NULL),
          ('000001.SZ', '2026-12-10', 8.00007, 9, 7, 8, 10, 100, NULL, NULL, 1),
          ('000001.SZ', '2026-12-11', 8.00007, 9, 7, 8, 10, 100, 1.0, 2.5, 1)
    """)
    out = lake.get_daily_bars_batch([SYMBOL, "000001.SZ", SYMBOL, "unavailable"], 2)
    assert set(out) == {SYMBOL, "000001.SZ"}
    assert out[SYMBOL]["trade_date"].dtype == pl.Date
    assert out[SYMBOL]["trade_date"].to_list() == [date(2026, 12, 10), date(2026, 12, 11)]
    assert out[SYMBOL]["close"].to_list() == [4.0, 4.0]
    assert out[SYMBOL]["adj_factor"].to_list() == [0.5, None]
    assert out[SYMBOL]["turnover_rate"].to_list() == [None, None]
    assert out["000001.SZ"]["open"].to_list() == [8.00007, 8.00007]
    assert out["000001.SZ"]["pct_chg"].to_list() == [None, 1.0]
    assert out["000001.SZ"]["turnover_rate"].to_list() == [None, 2.5]
    assert lake.get_daily_bars_batch(["unavailable"]) == {}


@pytest.fixture
async def alert_engine(market):
    lake, db = market
    async with db.session() as sess:
        await sess.execute(delete(WatchlistItem))
        sess.add(WatchlistItem(symbol=SYMBOL, name="fixture", alert_above=10.0))
    router, short, etf, notifier = AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock()
    short._lake = lake
    short.get_sentiment_and_ladder.return_value = {
        "sentiment": {"broken_board_rate": 45.0, "limit_up_count": 10}
    }
    etf.get_overview.return_value = {"intervention_monitor": {"overall_score": 0}}
    notifier.dispatch.return_value = []
    universe = MarketUniverseEngine(router, lake, db, None, MemoryTTLCache())
    engine = AutomationAlertEngine(router, db, short, etf, notifier, universe_engine=universe)
    return engine, universe, router, short, notifier


@pytest.mark.parametrize("old,new,hit", [(10.2, 9.9, False), (9.9, 10.2, True)])
async def test_watchlist_refetches_yesterdays_snapshot(alert_engine, old, new, hit):
    engine, universe, router, _, notifier = alert_engine
    universe.push_snapshot_frame([quote(old, YESTERDAY)], wall_dt=YESTERDAY)
    router.fetch_verified_spot_quotes.return_value = ([quote(new, NOW)], "fixture")
    out = await engine.run_watchlist_price_alerts(now=NOW)
    router.fetch_verified_spot_quotes.assert_awaited_once_with([SYMBOL], accept=ANY)
    assert out["triggered_count"] == int(hit)
    if hit:
        assert "10.20" in notifier.dispatch.await_args.args[0].summary
        # Manual invocation and frequent polling share cooldown; no repeat event.
        out = await engine.run_intraday_alerts(force=True, now=NOW)
        assert all(item["type"] != "price_alert" for item in out["triggered"])


async def test_alert_is_unavailable_when_fallback_quote_is_stale(alert_engine):
    engine, universe, router, _, notifier = alert_engine
    old = quote(10.2, NOW - timedelta(minutes=2))
    universe.push_snapshot_frame([old], wall_dt=old.updated_at)
    router.fetch_verified_spot_quotes.return_value = ([old], "memory_last_good")
    out = await engine.run_watchlist_price_alerts(now=NOW)
    assert out["quote_unavailable_symbols"] == [SYMBOL]
    assert out["triggered"] == []
    notifier.dispatch.assert_not_awaited()


async def test_synthetic_timestamp_does_not_trigger_a_price_alert(alert_engine):
    engine, universe, router, _, notifier = alert_engine
    quote_without_timestamp = quote(10.2, NOW).model_copy(update={"exchange_timestamp": None})
    universe.push_snapshot_frame([quote_without_timestamp], wall_dt=NOW)
    router.fetch_verified_spot_quotes.return_value = ([quote_without_timestamp], "fixture")
    out = await engine.run_watchlist_price_alerts(now=NOW)
    assert out["quote_unavailable_symbols"] == [SYMBOL]
    notifier.dispatch.assert_not_awaited()


async def test_alert_note_omitted_and_explicitly_cleared(alert_engine):
    engine, *_ = alert_engine
    args = {"rule_type": "market_systemic_risk", "threshold": 80.0}
    await engine.upsert_alert_rule(**args, note="复核")
    assert (await engine.upsert_alert_rule(**args))["note"] == "复核"
    assert (await engine.upsert_alert_rule(**args, note=""))["note"] == ""


async def test_systemic_threshold_uses_persisted_value(alert_engine):
    engine, _, router, short, notifier = alert_engine
    router.fetch_verified_spot_quotes.return_value = ([quote(9.9, NOW)], "fixture")
    await engine.upsert_alert_rule(rule_type="market_systemic_risk", threshold=80.0)
    out = await engine.run_intraday_alerts(now=NOW, include_price_alerts=False)
    assert out["triggered"] == []
    notifier.dispatch.assert_not_awaited()

    short.get_sentiment_and_ladder.return_value["sentiment"]["broken_board_rate"] = 80.0
    out = await engine.run_intraday_alerts(now=NOW, include_price_alerts=False)
    assert [item["type"] for item in out["triggered"]] == ["market_systemic_risk"]
