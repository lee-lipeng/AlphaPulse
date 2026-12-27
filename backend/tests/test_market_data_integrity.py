"""Reproductions from the AlphaPulse audit, with isolated time, providers and data lake."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import polars as pl
import pytest

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.core.symbol import calc_limit_prices, normalize_symbol
from app.engines.market_sync import MarketSyncService
from app.engines.technical import TechnicalEngine
from app.engines.universe import MarketUniverseEngine
from app.providers.base import BaseDataProvider, DailyBar, DataCapability, QuoteSnapshot
from app.providers.builtin.sina import SinaQuoteProvider
from app.providers.builtin.tencent import TencentQuoteProvider
from app.providers.router import AllProvidersFailedError, DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.lake import MarketDataLake

TRADE_DATE = date(2026, 12, 14)
PREVIOUS = date(2026, 12, 11)


def _bar(sym: str, d: date, close: float) -> dict:
    return dict(
        symbol=sym, trade_date=d, open=close, high=close, low=close, close=close,
        volume=1000.0, amount=close * 1000,
    )


def _quote(sym: str, ts: datetime, exchange_time: bool = True, price: float = 10.0) -> QuoteSnapshot:
    return QuoteSnapshot(
        symbol=sym, name="测试", price=price, prev_close=10.0, open=price, high=price,
        low=price, volume=1000, amount=1000 * price, updated_at=ts,
        exchange_timestamp=ts if exchange_time else None,
    )


@pytest.fixture
def lake(tmp_path: Path):
    db = MarketDataLake(tmp_path / "market.db", tmp_path / "parquet")
    db.initialize()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def post_close(freeze_market_clock):
    freeze_market_clock(datetime(2026, 12, 14, 15, 35, tzinfo=CN_TZ))


def test_live_tencent_star_volume_unit():
    """Actual field values captured 2026-12-14; return same shares as daily K-line."""
    provider = TencentQuoteProvider.__new__(TencentQuoteProvider)
    fields = ["0"] * 37
    for index, value in {
        1: "中芯国际", 3: "120.75", 4: "119.34", 5: "120.59", 6: "35777474",
        7: "19259629", 8: "16517845", 30: "20261214154029", 33: "121.01", 34: "119.17",
        35: "120.75/35777474/4294661591",
    }.items():
        fields[index] = value
    q, = provider._parse_quote_chunk(
        f'v_sh688981="{ "~".join(fields) }";',
        {"sh688981": normalize_symbol("688981.SH")},
    )
    assert q.volume == 35_777_474
    assert q.amount == 4_294_661_591
    assert q.low <= q.amount / q.volume <= q.high
    assert q.outer_vol == pytest.approx(192596.29)
    assert q.exchange_timestamp == datetime(2026, 12, 14, 15, 40, 29, tzinfo=CN_TZ)


def test_dated_exchange_limits():
    for sym in ("603398.SH", "002306.SZ"):
        assert calc_limit_prices(5, sym, "*ST样本", trade_date=date(2026, 7, 3)) == (5.25, 4.75)
        assert calc_limit_prices(5, sym, "*ST样本", trade_date=date(2026, 7, 6)) == (5.50, 4.50)
    assert calc_limit_prices(1.354, "159819.SZ", "人工智能ETF易方达") == (1.489, 1.219)
    assert calc_limit_prices(0.877, "159995.SZ", "芯片ETF华夏") == (0.965, 0.789)


async def test_full_snapshot_rejects_partial_and_repeated_symbols():
    symbols = [f"{600000 + i}.SH" for i in range(5300)]
    end = datetime(2026, 12, 14, 15, 30, tzinfo=CN_TZ)

    class Provider(BaseDataProvider):
        capabilities = {DataCapability.SPOT_QUOTE}

        def __init__(self, key, n, repetitions, ts):
            self.provider_id, self.n, self.repetitions, self.ts = key, n, repetitions, ts

        async def fetch_spot_quotes(self, selected):
            return [_quote(s, self.ts) for s in selected[:self.n]] * self.repetitions

    pm = PluginManager()
    for key, provider in [
        ("partial", Provider("partial", 50, 110, end)),
        ("before_close", Provider("before_close", 5300, 1, end - timedelta(minutes=3))),
        ("valid", Provider("valid", 5300, 1, end)),
    ]:
        pm.register(PluginDescriptor(plugin_id=key, name=key, category=PluginCategory.PROVIDER, instance=provider))
    router = DataRouter(pm)
    _, source = await router.fetch_full_market_snapshot(symbols)
    assert source == "before_close"
    quotes, source = await router.fetch_full_market_snapshot(symbols, required_session=TRADE_DATE)
    assert source == "valid"
    assert len(quotes) == 5300


async def test_intentional_eod_does_not_reuse_swr_or_overwrite_final(lake, post_close, monkeypatch):
    sym = "600000.SH"
    router = SimpleNamespace(fetch_spot_quotes=AsyncMock())
    cache = MemoryTTLCache()
    service = MarketSyncService(router, lake, None, cache)
    engine = MarketUniverseEngine(router, lake, None, service, cache)
    engine.get_equity_directory = AsyncMock(return_value=[SimpleNamespace(symbol=sym)])
    early = _quote(sym, datetime(2026, 12, 14, 14, 57, tzinfo=CN_TZ))
    await cache.set(f"universe:full_a_spot:{TRADE_DATE}", ([early], "stub"), ttl_seconds=5)
    router.fetch_spot_quotes.side_effect = AllProvidersFailedError("offline")
    assert (await engine.persist_eod_snapshot_to_lake())["persisted_bars"] == 0
    router.fetch_spot_quotes.side_effect = None
    router.fetch_spot_quotes.return_value = ([early], "stub")
    assert (await engine.persist_eod_snapshot_to_lake())["persisted_bars"] == 0
    late = _quote(sym, datetime(2026, 12, 14, 15, 35, tzinfo=CN_TZ))
    router.fetch_spot_quotes.return_value = ([late.model_copy(update={"exchange_timestamp": None})], "stub")
    assert (await engine.persist_eod_snapshot_to_lake())["persisted_bars"] == 0
    router.fetch_spot_quotes.return_value = ([late], "stub")
    assert (await engine.persist_eod_snapshot_to_lake())["persisted_bars"] == 1
    lake.upsert_daily_bars([_bar(sym, TRADE_DATE, 12.0)])
    assert (await engine.persist_eod_snapshot_to_lake())["persisted_bars"] == 0
    df = lake.get_daily_bars(sym)
    assert df["close"][-1] == 12
    assert service.fuse_live_quote_into_df(df, early, persist_post_market=True).equals(df)
    old = _quote(sym, datetime(2026, 12, 11, 15, tzinfo=CN_TZ))
    assert service.fuse_live_quote_into_df(df, old, persist_post_market=True).equals(df)
    assert lake.get_close_map(sym)[TRADE_DATE] == 12

    monkeypatch.setattr(trading_calendar, "get_session", lambda _=None: MarketSession.LUNCH_BREAK)
    monkeypatch.setattr(trading_calendar, "is_post_close_of_day", lambda _=None: False)
    assert (await engine.persist_eod_snapshot_to_lake(allow_intraday=True))["source"] == "skipped_intraday"


async def test_latest_snapshot_does_not_skip_qfq_rebase(lake, post_close):
    sym = "600000.SH"
    older = PREVIOUS - timedelta(days=100)
    lake.upsert_daily_bars([_bar(sym, d, 20.0) for d in (older, PREVIOUS)])
    lake.upsert_daily_bars([_bar(sym, TRADE_DATE, 10.0)])
    router = SimpleNamespace(fetch_daily_bars=AsyncMock())

    async def _fetch(s, start_date, end_date, is_index, adjust):
        return [
            DailyBar(**_bar(s, d, 10.0))
            for d in (older, PREVIOUS, TRADE_DATE) if start_date <= d <= end_date
        ], "corrected"

    router.fetch_daily_bars.side_effect = _fetch
    service = MarketSyncService(router, lake, None, MemoryTTLCache())
    df, source = await service.ensure_daily_bars(sym, limit=3)
    assert source == "corrected(recalibrated)"
    assert df["close"].to_list() == [10.0, 10.0, 10.0]
    assert lake.get_qfq_verified_through(sym) == TRADE_DATE
    assert router.fetch_daily_bars.await_count == 2
    _, source = await service.ensure_daily_bars(sym, limit=3)
    assert source == "local_duckdb"
    assert router.fetch_daily_bars.await_count == 2


async def test_hydrator_advances_past_failure_and_reports_actual_completion(lake, post_close, monkeypatch):
    monkeypatch.setattr(trading_calendar, "latest_completed_trading_day", lambda _=None: TRADE_DATE)
    class Noon(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 14, 12, tzinfo=tz)
    monkeypatch.setattr("app.engines.market_sync.datetime", Noon)
    s1, s2 = "600000.SH", "600001.SH"
    for s in (s1, s2):
        lake.upsert_daily_bars([_bar(s, PREVIOUS, 10.0)])
    service = MarketSyncService(None, lake, None, MemoryTTLCache())
    days = sorted(TRADE_DATE - timedelta(days=i) for i in range(60))

    async def _ensure(s, **_kwargs):
        if s == s1:
            return pl.DataFrame([_bar(s, PREVIOUS, 10.0)]), "local_duckdb_fallback"
        return pl.DataFrame([_bar(s, d, 10.0) for d in days]), "provider"

    service.ensure_daily_bars = AsyncMock(side_effect=_ensure)
    assert await service.hydrate_lake_batch(batch_size=1) == 0
    assert await service.hydrate_lake_batch(batch_size=1) == 1
    assert [call.args[0] for call in service.ensure_daily_bars.await_args_list] == [s1, s2]


def test_warehouse_rejects_inconsistent_ohlc_and_does_not_scale_turnover(lake):
    bar = _bar("688981.SH", TRADE_DATE, 1000.0)
    bar.update(amount=61e9, volume=61e6)
    wrong_range = {**bar, "high": 900.0}
    nan_value = {**bar, "close": float("nan")}
    neg_amount = {**bar, "amount": -1}
    assert lake.upsert_daily_bars([wrong_range, nan_value, neg_amount]) == 0
    assert lake.upsert_daily_bars([bar]) == 1
    row = lake.get_daily_bars("688981.SH").tail(1).row(0, named=True)
    assert row["amount"] == 61e9
    assert row["volume"] == 61e6


@pytest.mark.parametrize("symbol", ["688981.SH", "300750.SZ", "600000.SH", "000001.SZ", "510300.SH"])
def test_sh_sz_turnover_is_not_final_at_regular_close(symbol):
    assert not _quote(symbol, datetime(2026, 12, 14, 15, 0, tzinfo=CN_TZ)).is_final_for(TRADE_DATE)
    assert not _quote(symbol, datetime(2026, 12, 14, 15, 29, 59, tzinfo=CN_TZ)).is_final_for(TRADE_DATE)
    assert _quote(symbol, datetime(2026, 12, 14, 15, 30, tzinfo=CN_TZ)).is_final_for(TRADE_DATE)
    assert _quote("830799.BJ", datetime(2026, 12, 14, 15, 0, tzinfo=CN_TZ)).is_final_for(TRADE_DATE)
    assert _quote("000001.SH", datetime(2026, 12, 14, 15, 0, tzinfo=CN_TZ)).is_final_for(TRADE_DATE)
    assert _quote("600000.SH", datetime(2026, 7, 3, 15, 0, tzinfo=CN_TZ)).is_final_for(date(2026, 7, 3))


async def test_star_daily_does_not_persist_incomplete_after_hours(lake, post_close, monkeypatch):
    class BeforeFinal(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 14, 15, 12, tzinfo=tz)
    monkeypatch.setattr("app.engines.market_sync.datetime", BeforeFinal)
    sym = "688981.SH"
    router = SimpleNamespace(fetch_daily_bars=AsyncMock(return_value=(
        [DailyBar(**_bar(sym, d, 10.0)) for d in (PREVIOUS, TRADE_DATE)], "provider"
    )))
    service = MarketSyncService(router, lake, None, MemoryTTLCache())
    df, _ = await service.ensure_daily_bars(sym, limit=2)
    assert router.fetch_daily_bars.await_args.kwargs["end_date"] == PREVIOUS
    assert df["trade_date"].to_list() == [PREVIOUS]
    assert lake.get_qfq_verified_through(sym) == PREVIOUS


async def test_provider_turnover_never_guesses_volume_times_price():
    # 实盘新浪、腾讯六字段负载的 OHLCV，不含成交额。
    payload = [{
        "day": "2026-12-14 15:00:00", "open": "120.59", "high": "121.01",
        "low": "119.17", "close": "120.75", "volume": "35777474",
    }]
    provider = SinaQuoteProvider.__new__(SinaQuoteProvider)
    provider._bucket = SimpleNamespace(acquire=AsyncMock())
    response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)
    provider._client = SimpleNamespace(get=AsyncMock(return_value=response))
    day, = await provider.fetch_daily_bars("688981.SH", PREVIOUS, TRADE_DATE, adjust="none")
    minute, = await provider.fetch_period_bars("688981.SH")
    assert day.amount is None and minute["amount"] is None
    payload[0]["amount"] = "4294661591"
    day, = await provider.fetch_daily_bars("688981.SH", PREVIOUS, TRADE_DATE, adjust="none")
    assert day.amount == 4_294_661_591
    tencent, = TencentQuoteProvider._parse_kline_rows(
        "688981.SH", [["2026-12-14", "120.59", "120.75", "121.01", "119.17", "35777474"]]
    )
    assert tencent.amount is None and tencent.volume == 35_777_474


def test_reconcile_missing_only_from_matching_final_ohlcv(lake, post_close):
    symbol = "688981.SH"
    yesterday = {**_bar(symbol, PREVIOUS, 119.34), "amount": None}
    latest = {
        **_bar(symbol, TRADE_DATE, 120.75), "open": 120.59, "high": 121.01,
        "low": 119.17, "volume": 35_777_474, "amount": None,
    }
    assert lake.upsert_daily_bars([yesterday, latest]) == 2
    service = MarketSyncService(None, lake, None)
    quote = _quote(symbol, datetime(2026, 12, 14, 15, 40, tzinfo=CN_TZ), price=120.75).model_copy(
        update={"open": 120.59, "high": 121.01, "low": 119.17, "volume": 35_777_474, "amount": 4_294_661_591.0}
    )
    existing = lake.get_daily_bars(symbol)
    for update in (
        {"volume": 35_700_000}, {"symbol": "688256.SH"}, {"high": 121.02},
        {"exchange_timestamp": datetime(2026, 12, 11, 15, 40, tzinfo=CN_TZ)},
        {"exchange_timestamp": datetime(2026, 12, 14, 14, 59, tzinfo=CN_TZ)},
        {"exchange_timestamp": None},
    ):
        rejected = service.fill_missing_settled_amount(existing, quote.model_copy(update=update), persist=True)
        assert rejected["amount"].to_list() == [None, None]
    derived = service.fill_missing_settled_amount(existing, quote, persist=False)
    assert derived["amount"].to_list() == [None, 4_294_661_591.0]
    assert lake.get_daily_bars(symbol)["amount"].to_list() == [None, None]

    # qfq 图表调用融合并持久化；已经有实值的日线不能被其他供货源改写。
    filled = service.fuse_live_quote_into_df(existing, quote, persist_post_market=True)
    assert filled["amount"].to_list() == lake.get_daily_bars(symbol)["amount"].to_list()
    output = TechnicalEngine().analyze(filled, symbol=symbol)["bars"]
    assert [bar["amount"] for bar in output] == [None, 4_294_661_591.0]
    assert not lake.fill_missing_bar_amount({**latest, "amount": 4_500_000_000.0})


def test_period_unknown_amount_survives_aggregation():
    df = MarketSyncService._rows_to_period_df(
        [{
            "time": "2026-12-14 14:55", "open": 10., "high": 11., "low": 9.,
            "close": 10., "volume": 1000., "amount": None,
        }],
        limit=10, period="5m",
    )
    assert df["amount"].to_list() == [None]
    summary = MarketSyncService._resample_daily_to_period(
        pl.DataFrame([
            _bar("688981.SH", date(2026, 12, 14), 10.),
            {**_bar("688981.SH", date(2026, 12, 15), 10.), "amount": None},
        ]),
        period="week",
    )
    assert summary["amount"].to_list() == [None]


async def test_akshare_index_fallback_uses_market_prefix_and_supported_keywords(monkeypatch):
    import akshare as ak
    import pandas as pd

    from app.providers.builtin.akshare_provider import AkShareProvider

    def fetch_index(*, symbol, start_date, end_date):
        assert (symbol, start_date, end_date) == ("sh000001", "20261211", "20261214")
        return pd.DataFrame([{
            "date": "2026-12-14", "open": 3200.0, "high": 3260.0, "low": 3190.0,
            "close": 3240.0, "volume": 1e7, "amount": 3e10,
        }])

    monkeypatch.setattr(ak, "index_zh_daily_em", fetch_index)
    provider = AkShareProvider()
    bars = await provider.fetch_daily_bars("000001.SH", PREVIOUS, TRADE_DATE, is_index=True)
    assert len(bars) == 1
    assert bars[0].close == 3240 and bars[0].amount == 3e10


def test_historical_cutoff_is_applied_before_window_limit(lake):
    with lake.write_connection() as conn:
        for day in (PREVIOUS, TRADE_DATE):
            conn.execute(
                "INSERT INTO sentiment_daily VALUES (?, 50, '中性', 20, 5, 10, 2, 1, 20, 50, 1000, 1, 'live')",
                [day],
            )
            conn.execute(
                "INSERT INTO market_breadth_daily VALUES (?, 50, 50, 50, 50, 10, 5, 5, '中性')",
                [day],
            )
            conn.execute(
                "INSERT INTO option_daily_stats (underlying, trade_date) VALUES ('A', ?), ('B', ?)",
                [day, day],
            )
    for read in (lake.get_sentiment_history, lake.get_market_breadth_history, lake.get_option_daily_stats_history):
        assert {r["trade_date"] for r in read(limit=1)} == {TRADE_DATE.isoformat()}
        assert {r["trade_date"] for r in read(limit=1, end_date=PREVIOUS)} == {PREVIOUS.isoformat()}
    options = lake.get_option_daily_stats_history(limit=1, end_date=PREVIOUS)
    assert [r["underlying"] for r in options] == ["A", "B"]
    assert lake.get_option_daily_stats_history("B", 1, end_date=PREVIOUS) == options[1:]


def test_limit_pool_tolerance_orderbook_and_duplicate_quotes():
    from app.engines.short_term_pools import limit_state, supplement_pools
    from app.providers.base import OrderBookLevel

    q = _quote("600000.SH", datetime(2026, 12, 14, 15, tzinfo=CN_TZ), price=10.99)
    q.pct_chg = 9.9
    assert not any(limit_state(q))
    q.price = q.high = 11
    assert limit_state(q).limit_up
    q.asks = [OrderBookLevel(price=11, volume_lots=1)]
    assert limit_state(q).broken
    q.price = 9
    q.pct_chg = -10
    up, broken, down = [], [], []
    supplement_pools({}, [q, q], {}, up, broken, down, bse_only=False)
    assert not up and len(broken) == len(down) == 1
    assert broken[0]["broken_count"] == 1 and down[0]["broken_count"] == 0
