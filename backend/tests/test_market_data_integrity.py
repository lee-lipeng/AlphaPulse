"""Reproductions from the AlphaPulse audit, with isolated time, providers and data lake."""

from __future__ import annotations

import struct
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import polars as pl
import pytest

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.core.symbol import CORE_INDICES, calc_limit_prices, normalize_symbol
from app.engines.auto_sync import AutoLakeSyncService
from app.engines.macro_timing import MacroTimingEngine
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


@pytest.mark.parametrize(
    ("exclude_st", "exclude_bse", "expected"),
    [(True, False, (2, 2, 0, 1)), (False, False, (3, 0, 0, 2)), (True, True, (1, 2, 1, 1))],
)
def test_breadth_scope_counts_match_page_and_assistant(post_close, exclude_st, exclude_bse, expected):
    """同一只 ST 无成交股不能扣两次，指数和 ETF 也不能充当 A 股样本。"""
    from app.operations import discover
    from app.operations.actions import current_owner
    from app.operations.results import capture, describe_refs, lookup, reference

    stamp = datetime(2026, 12, 14, 15, 1, tzinfo=CN_TZ)
    halted = {"open": 0, "volume": 0, "amount": 0}
    quotes = [
        _quote("600519.SH", stamp),
        _quote("000001.SZ", stamp).model_copy(update={"name": "*ST样本"}),
        _quote("000002.SZ", stamp).model_copy(update={"name": "ST无成交", **halted}),
        _quote("600036.SH", stamp).model_copy(update=halted),
        _quote("920001.BJ", stamp),
        _quote("000001.SH", stamp),
        _quote("510300.SH", stamp),
    ]
    raw = MarketUniverseEngine._summarize_distribution(quotes, "tencent", 0, None, exclude_st, exclude_bse)
    spec = discover()["market_breadth_distribution"]
    data = spec.output.model_validate(raw).model_dump(exclude_unset=True, mode="json")
    assert data["snapshot_count"] == 5
    keys = ("sample_count", "excluded_st_count", "excluded_bse_count", "no_trade_count")
    assert tuple(data[k] for k in keys) == expected
    assert sum(expected) == data["snapshot_count"]
    assert sum(data[k] for k in ("up_count", "flat_count", "down_count")) == data["sample_count"]
    assert data["as_of"] == "2026-12-14 15:01:00"
    owner = current_owner.set("breadth-scope-test")
    token = reference.set("")
    try:
        capture(spec, spec.inputs(exclude_st=exclude_st), data)
        labels = describe_refs([reference.get()])
        assert f"exclude_st={str(exclude_st).lower()}" in labels[reference.get()]
        result = lookup(reference.get())
        assert result["filters"]["exclude_st"] is exclude_st
        assert result["data"]["st_scope"] == data["st_scope"] == ("剔除 ST" if exclude_st else "含 ST")
        assert "无法确认停牌" in result["data"]["no_trade_note"]
        for k in (*keys, "snapshot_count", "exclude_st", "exclude_bse", "source", "as_of", "data_status"):
            assert result["data"][k] == data[k]
    finally:
        reference.reset(token)
        current_owner.reset(owner)


@pytest.mark.parametrize("exclude_st", [False, True])
def test_breadth_filter_label_does_not_depend_on_sample_or_excluded_count(post_close, exclude_st):
    """没有 ST 股票时两种口径的计数相同，页面和助手仍须能区分筛选条件。"""
    from app.schemas.market import GetMarketBreadthDistributionResponse

    quote = _quote("600519.SH", datetime(2026, 12, 14, 15, 1, tzinfo=CN_TZ))
    for quotes in ([], [quote]):
        data = MarketUniverseEngine._summarize_distribution(quotes, "tencent", 0, None, exclude_st, False)
        row = GetMarketBreadthDistributionResponse.model_validate(data)
        assert row.excluded_st_count == 0
        assert row.st_scope == ("剔除 ST" if exclude_st else "含 ST")


def test_breadth_keeps_either_trade_signal_and_lake_preserves_unknown(lake, post_close):
    """成交量、成交额只要一项为正就保留。没有交易标记的估值导入不能臆造状态。"""
    stamp = datetime(2026, 12, 14, 15, 1, tzinfo=CN_TZ)
    volume_only = _quote("600519.SH", stamp).model_copy(update={"amount": 0})
    amount_only = _quote("000001.SZ", stamp).model_copy(update={"volume": 0})
    raw = MarketUniverseEngine._summarize_distribution(
        [volume_only, amount_only], "tencent", 0, None, True, False
    )
    assert raw["sample_count"] == 2 and raw["no_trade_count"] == 0
    lake.upsert_valuation_snapshots([{"symbol": volume_only.symbol, "trade_date": TRADE_DATE, "close": 10}])
    assert lake.conn.execute("SELECT no_trade FROM daily_valuation_snapshot").fetchone() == (None,)


def test_breadth_invalid_quotes_are_excluded_and_never_published_as_flat(post_close):
    from app.schemas.market import GetMarketBreadthDistributionResponse

    stamp = datetime(2026, 12, 14, 15, 1, tzinfo=CN_TZ)
    issues = [
        {"price": 0}, {"prev_close": 0}, {"price": float("inf")}, {"pct_chg": float("nan")},
        {"amount": float("inf")}, {"volume": -1}, {"prev_close": float("nan")},
    ]
    quotes = [_quote(f"6000{i:02d}.SH", stamp).model_copy(update=issue) for i, issue in enumerate(issues)]
    for include_one in (False, True):
        inputs = quotes + ([_quote("000001.SZ", stamp)] if include_one else [])
        raw = MarketUniverseEngine._summarize_distribution(inputs, "tencent", None, None, False, False)
        row = GetMarketBreadthDistributionResponse.model_validate(raw)
        assert row.sample_count == row.flat_count == int(include_one)
        assert row.invalid_quote_count == len(issues)
        assert row.snapshot_count == row.invalid_quote_count + row.sample_count
        assert sum(b["count"] for b in row.buckets) == row.sample_count
        assert row.top5_pct_turnover_share is None and row.scissors_diff is None


@pytest.mark.parametrize("issue", ["absent", "failed", "stale", "no_time", "bad_close", "flat"])
async def test_breadth_does_not_invent_flat_index(lake, post_close, issue):
    stamp = datetime(2026, 12, 14, 15, 15, tzinfo=CN_TZ)
    quote = _quote("600519.SH", stamp).model_copy(update={"pct_chg": 1.2, "price": 10.12})
    index = _quote("000001.SH", stamp)
    if issue == "stale":
        index.exchange_timestamp = stamp - timedelta(days=3)
    if issue == "no_time":
        index.exchange_timestamp = None
    if issue == "bad_close":
        index.prev_close = 0
    fetch = AsyncMock(return_value=([] if issue == "absent" else [index], "stub"))
    if issue == "failed":
        fetch.side_effect = AllProvidersFailedError("offline")
    engine = MarketUniverseEngine(SimpleNamespace(fetch_spot_quotes=fetch), lake, None, None, MemoryTTLCache())
    engine.get_market_snapshot = AsyncMock(return_value=([quote], "stub"))
    raw = await engine.get_market_breadth_distribution()
    assert raw["sample_count"] == raw["up_count"] == 1
    assert raw["equal_weight_pct"] == raw["yellow_line_pct"] == 1.2
    pair = raw["yellow_white_scissors"]
    if issue == "flat":
        assert pair["white_line_pct"] == raw["white_line_pct"] == 0
        assert pair["scissors_diff"] == raw["scissors_diff"] == 1.2
    else:
        assert pair["white_line_pct"] is raw["white_line_pct"] is None
        assert pair["scissors_diff"] is raw["scissors_diff"] is None
        assert "无法比较" in raw["structure_label"]


def test_breadth_empty_input_and_empty_filter_never_invent_market_time(post_close):
    from app.schemas.market import GetMarketBreadthDistributionResponse

    stamp = datetime(2026, 12, 14, 15, 1, tzinfo=CN_TZ)
    q = _quote("600519.SH", stamp).model_copy(update={"name": "ST样本"})
    for quotes in ([], [q]):
        raw = MarketUniverseEngine._summarize_distribution(quotes, "tencent", 0, None, True, False)
        row = GetMarketBreadthDistributionResponse.model_validate(raw)
        assert row.snapshot_count == row.excluded_st_count == len(quotes)
        assert row.st_scope == "剔除 ST"
        assert row.data_status == "unavailable" and row.sample_count == 0
        assert row.median_pct is row.equal_weight_pct is row.up_ratio is row.total_amount_yi is None
        assert row.scissors_diff is row.top5_pct_turnover_share is None
        assert row.as_of == "行情时间未核实"


def test_breadth_live_requires_all_quotes_to_have_valid_time(freeze_market_clock, monkeypatch):
    from app.core import calendar

    now = datetime(2026, 12, 14, 10, 15, tzinfo=CN_TZ)
    freeze_market_clock(now)
    monkeypatch.setattr("app.engines.universe_breadth.datetime", calendar.datetime)
    first = _quote("600519.SH", now - timedelta(seconds=1))
    for delta, expected in [(0, "live"), (-91, "cached"), (30, "cached"), (None, "cached")]:
        second = _quote("000001.SZ", now + timedelta(seconds=delta or 0), exchange_time=delta is not None)
        raw = MarketUniverseEngine._summarize_distribution([first, second], "tencent", 0, None, True, False)
        assert raw["data_status"] == expected


def test_bse_tick_boundaries_and_sse_share_reform_price():
    # 北交所前收 21.22 的 30% 边界为 27.586 和 14.854，报价必须留在边界内。
    assert calc_limit_prices(21.22, "920207.BJ", "众诚科技") == (27.58, 14.86)
    assert calc_limit_prices(8.76, "920000.BJ", "安徽凤凰") == (11.38, 6.14)
    assert calc_limit_prices(8.70, "920001.BJ", "样本") == (11.31, 6.09)
    assert calc_limit_prices(74.35, "920316.BJ", "N鑫巨宏") == (0, 0)
    assert calc_limit_prices(9.98, "600182.SH", "S佳通", trade_date=TRADE_DATE) == (10.48, 9.48)
    assert calc_limit_prices(9.98, "600182.SH", "ST样本", trade_date=TRADE_DATE) == (10.98, 8.98)
    assert calc_limit_prices(9.98, "600182.SH", "SMIC", trade_date=TRADE_DATE) == (10.98, 8.98)


def test_breadth_pool_matching_uses_each_quote_once(post_close):
    stamp = datetime(2026, 12, 14, 15, tzinfo=CN_TZ)
    q = _quote("600182.SH", stamp, price=10.48).model_copy(
        update={"name": "S佳通", "prev_close": 9.98, "pct_chg": 5.01}
    )
    other = _quote("600036.SH", stamp, price=10.45).model_copy(update={"pct_chg": 4.5})
    bse = _quote("920207.BJ", stamp, price=27.58).model_copy(update={"prev_close": 21.22, "pct_chg": 29.97})
    no_trade = _quote("000001.SZ", stamp).model_copy(update={"volume": 0, "amount": 0})
    pools = {
        "limit_up": [
            {"symbol": q.symbol, "price": q.price},
            {"symbol": q.symbol, "price": q.price},
            {"symbol": other.symbol, "price": other.price},
            {"symbol": bse.symbol, "price": bse.price},
            {"symbol": "600999.SH", "price": 18},
            {"symbol": no_trade.symbol, "price": 10},
        ],
    }
    quotes = [q, other, bse, no_trade]
    read = MarketUniverseEngine._summarize_distribution
    data = read(quotes, "tencent", 0, pools, False, False)
    bins = {b["label"]: b["count"] for b in data["buckets"]}
    assert data["snapshot_count"] == 4 and data["no_trade_count"] == 1
    assert data["sample_count"] == sum(bins.values()) == 3
    assert bins["涨停"] == data["limit_up_count"] == 2 and bins["3~5%"] == 1
    assert data["limit_pool_matched_count"] == 2
    assert data["buckets"] == read(quotes, "tencent", 0, None, False, False)["buckets"]
    for conflicting in (
        {"limit_down": [{"symbol": q.symbol, "price": q.price}]},
        {"limit_up": [{"symbol": q.symbol, "price": q.price - .01}]},
        {"limit_up": [{"symbol": q.symbol, "price": "bad"}, None]},
        {"limit_up": [{"symbol": q.symbol, "price": q.price}], "broken": [{"symbol": q.symbol, "price": q.price}]},
    ):
        data = read([q], "tencent", 0, conflicting, False, False)
        assert data["limit_pool_matched_count"] == 0 and data["limit_up_count"] == 1
    q.exchange_timestamp = stamp - timedelta(days=1)
    assert read([q], "tencent", 0, pools, False, False)["limit_pool_matched_count"] == 0


def test_lower_limit_needs_no_executable_bid_and_st_is_supplemented():
    from app.engines.short_term_pools import limit_state, supplement_pools
    from app.providers.base import OrderBookLevel

    stamp = datetime(2026, 12, 14, 15, tzinfo=CN_TZ)
    q = _quote("000590.SZ", stamp, price=7.26).model_copy(update={
        "prev_close": 8.07, "pct_chg": -10.04, "name": "*ST样本",
        "bids": [OrderBookLevel(price=7.26, volume_lots=1127)],
        "asks": [OrderBookLevel(price=7.27, volume_lots=147)],
    })
    assert not limit_state(q).limit_down
    q.bids, q.asks = [], [OrderBookLevel(price=7.26, volume_lots=2)]
    assert limit_state(q).limit_down
    rows = []
    supplement_pools({}, [q, q], {}, [], [], rows, bse_only=True, supplement_st=True)
    assert [r["symbol"] for r in rows] == [q.symbol]
    q.exchange_timestamp = datetime(2026, 7, 3, 15, tzinfo=CN_TZ)
    q.prev_close, q.price, q.pct_chg = 10, 9.50, -5.0
    assert limit_state(q).limit_down


async def test_breadth_never_uses_previous_pool_session(post_close):
    from app.core.cache_keys import CacheKeys

    cache = MemoryTTLCache()
    stamp = datetime(2026, 12, 14, 15, 1, tzinfo=CN_TZ)
    q = _quote("600519.SH", stamp, price=11).model_copy(update={"pct_chg": 10})
    rows = {"limit_up": [{"symbol": q.symbol, "price": 11}]}
    for key in (
        CacheKeys.FOUR_POOLS_AK, CacheKeys.four_pools("20261211", "post_market"),
        CacheKeys.four_pools("20261214", "morning"),
    ):
        await cache.set(key, rows, ttl_seconds=120)
    fetch = AsyncMock(side_effect=[OSError("failed"), rows])
    engine = MarketUniverseEngine.__new__(MarketUniverseEngine)
    engine._cache = cache
    engine._router = SimpleNamespace(
        get_provider=lambda _: SimpleNamespace(fetch_four_pools_fast=fetch),
        fetch_spot_quotes=AsyncMock(return_value=([], "test")),
    )
    engine.get_market_snapshot = AsyncMock(return_value=([q], "test"))
    initial = await engine.get_market_breadth_distribution()
    assert initial["limit_pool_matched_count"] == 0 and initial["limit_up_count"] == 1
    current = await engine.get_market_breadth_distribution(force_refresh=True)
    assert current["limit_pool_matched_count"] == 1 and fetch.await_count == 2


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


@pytest.mark.parametrize("count", [10, 3500])
async def test_cold_directory_read_never_persists_or_uses_seed_as_market(lake, count):
    from app.operations.scope import observing
    from app.providers.base import SecurityInfo

    rows = [SecurityInfo(
        symbol=f"{600000+i}.SH", code=str(600000+i), name="样本股", exchange="SH",
    ) for i in range(count)]
    directory = [*rows, rows[0], rows[0].model_copy(update={"symbol": "510300.SH", "board": "etf"}),
                 rows[0].model_copy(update={"symbol": "000001.SH", "is_index": True})]
    router = SimpleNamespace(
        fetch_security_list=AsyncMock(return_value=(directory, "source")),
        fetch_spot_quotes=AsyncMock(return_value=([], "unavailable")),
    )
    sync = SimpleNamespace(sync_security_directory=AsyncMock())
    engine = MarketUniverseEngine(router, lake, None, sync, MemoryTTLCache())
    engine._local_equities = AsyncMock(return_value=rows[:10])
    scope = observing.set(True)
    try:
        assert await engine.get_market_snapshot() == ([], "unavailable")
        names, _ = await engine.get_name_and_industry_maps()
        if count == 3500:
            assert len(names) == 3500
            router.fetch_spot_quotes.assert_awaited_once_with([r.symbol for r in rows])
        else:
            assert not names
            router.fetch_spot_quotes.assert_not_awaited()
        sync.sync_security_directory.assert_not_awaited()
        router.fetch_security_list.assert_awaited_once()
    finally:
        observing.reset(scope)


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


async def test_settled_turnover_corrects_rounding_and_survives_qfq(lake, post_close):
    sym = "600519.SH"
    raw = dict(_bar(sym, TRADE_DATE, 1568), volume=2_882_400, amount=4_513_419_264, adj_factor=0.8)
    quote = _quote(sym, datetime(2026, 12, 14, 15, 35, tzinfo=CN_TZ), price=1568)
    quote.volume, quote.amount = 2_882_500, 4_513_419_388
    lake.upsert_daily_bars([raw])
    engine = MarketUniverseEngine(None, lake, None, None, MemoryTTLCache())
    engine.get_market_snapshot = AsyncMock(return_value=([quote], "tencent"))
    for corrected in (1, 0):
        result = await engine.persist_eod_snapshot_to_lake()
        assert result["existing_bars"] == 1 and result["persisted_bars"] == 0
        assert result["corrected_turnovers"] == corrected
        frame = lake.get_daily_bars(sym)
        assert frame["adj_factor"][-1] == 0.8
        assert "turnover_settled" not in frame.columns
        assert (frame["volume"][-1], frame["amount"][-1]) == (quote.volume, quote.amount)
    # 历史重校准允许更新价格与复权因子，成交量和成交额始终取当日核实值。
    lake.upsert_daily_bars([dict(raw, open=1500, high=1500, low=1500, close=1500, adj_factor=0.7)])
    frame = lake.get_daily_bars(sym)
    assert (frame["close"][-1], frame["adj_factor"][-1]) == (1500, 0.7)
    assert (frame["volume"][-1], frame["amount"][-1]) == (quote.volume, quote.amount)


@pytest.mark.parametrize("conflict", [{"open": 11.0, "high": 11.0}, {"volume": 2000}, {"amount": 50000}])
def test_close_never_overwrites_inconsistent_history(lake, conflict):
    sym = "600519.SH"
    prior = _bar(sym, TRADE_DATE, 10)
    lake.upsert_daily_bars([prior])
    assert lake.upsert_settled_equities([dict(prior, **conflict)], TRADE_DATE) == (0, 0)
    stored = lake.conn.execute("SELECT open, volume, amount, turnover_settled FROM daily_bars").fetchone()
    assert stored == (10, 1000, 10000, False)


def test_missing_turnover_survives_history_and_recovers_from_exact_close(lake):
    raw = dict(_bar("600519.SH", TRADE_DATE, 1568), turnover_rate=None, adj_factor=0.8)
    final = dict(raw, turnover_rate=0.23, adj_factor=1.0)
    assert lake.upsert_settled_equities([raw], TRADE_DATE) == (1, 0)
    assert lake.upsert_settled_equities([dict(final, volume=raw["volume"] + 1)], TRADE_DATE) == (0, 0)
    assert lake.get_daily_bars(raw["symbol"])["turnover_rate"][-1] is None
    assert lake.upsert_settled_equities([final], TRADE_DATE) == (0, 0)
    lake.upsert_daily_bars([dict(final, trade_date=PREVIOUS)])
    lake.upsert_daily_bars([raw, dict(raw, trade_date=PREVIOUS), dict(raw, symbol="600000.SH")])
    assert lake.get_daily_bars(raw["symbol"])["turnover_rate"].to_list() == [0.23, 0.23]
    assert lake.get_daily_bars(raw["symbol"])["adj_factor"].to_list() == [0.8, 0.8]
    assert lake.get_daily_bars("600000.SH")["turnover_rate"][-1] is None
    lake.upsert_daily_bars([dict(raw, turnover_rate=0.0)])
    assert lake.get_daily_bars(raw["symbol"])["turnover_rate"][-1] == 0.0


def test_bulk_settled_turnover_isolated_by_date_and_symbol(lake):
    rows = [dict(_bar(f"600{i:03d}.SH", TRADE_DATE, 11), adj_factor=1.0) for i in range(310)]
    assert lake.upsert_settled_equities(rows, TRADE_DATE) == (310, 0)
    assert lake.upsert_settled_equities(rows, TRADE_DATE) == (0, 0)
    history = [dict(r, volume=900, amount=None) for r in rows]
    lake.upsert_daily_bars(history + [dict(history[0], trade_date=PREVIOUS)])
    assert lake.conn.execute("SELECT count(*) FROM daily_bars WHERE turnover_settled AND amount=11000").fetchone() == (310,)
    assert lake.conn.execute("SELECT volume, amount FROM daily_bars WHERE NOT turnover_settled").fetchone() == (900, None)


@pytest.mark.parametrize("issue", [
    "", "missing_day", "duplicate", "altered_high", "wrong_previous", "wrong_close", "wrong_volume", "wrong_amount",
    "wrong_symbol", "offline",
])
async def test_close_rebases_only_proven_cash_dividends(lake, post_close, issue):
    sym = "920238.BJ"
    earlier = PREVIOUS - timedelta(days=1)
    original = [
        dict(_bar(sym, earlier, 42.28), volume=960, amount=40123, pct_chg=1.3, turnover_rate=2.0, adj_factor=1.0),
        dict(_bar(sym, PREVIOUS, 41.83), volume=970, amount=40600, pct_chg=-1.06, turnover_rate=2.1, adj_factor=1.0),
    ]
    assert lake.upsert_daily_bars(original) == 2
    q = _quote(sym, datetime(2026, 12, 14, 15, 35, tzinfo=CN_TZ), price=40.7)
    q.prev_close, q.volume, q.amount = 41.41, 1410100, 57125298
    history = [
        _bar(sym, earlier, 41.86), _bar(sym, PREVIOUS, 41.41),
        dict(_bar(sym, TRADE_DATE, 40.7), volume=1410100, amount=57125300),
    ]
    if issue == "missing_day":
        history.pop(0)
    elif issue == "duplicate":
        history.append(history[-1])
    elif issue == "altered_high":
        history[0]["high"] += 0.01
    elif issue == "wrong_previous":
        history[1] = _bar(sym, PREVIOUS, 41.4)
    elif issue == "wrong_close":
        history[-1]["high"] += 0.01
    elif issue == "wrong_volume":
        history[-1]["volume"] += 200
    elif issue == "wrong_amount":
        history[-1]["amount"] += 100
    elif issue == "wrong_symbol":
        history[0]["symbol"] = "000001.SZ"
    fetch = AsyncMock(return_value=([DailyBar(**r) for r in history], "daily"))
    if issue == "offline":
        fetch.side_effect = AllProvidersFailedError("暂无可核验来源")
    router = SimpleNamespace(fetch_daily_bars=fetch)
    service = MarketSyncService(router, lake, None)
    engine = MarketUniverseEngine(router, lake, None, service, MemoryTTLCache())
    engine.get_market_snapshot = AsyncMock(return_value=([q], "live"))
    receipt = await engine.persist_eod_snapshot_to_lake()
    fetch.assert_awaited_once_with(sym, start_date=earlier, end_date=TRADE_DATE, adjust="qfq")
    assert receipt["rebased_symbols"] == ([] if issue else [sym])
    assert receipt["reference_mismatch_symbols"] == ([sym] if issue else [])
    assert receipt["rebased_count"] == receipt["persisted_bars"] == (0 if issue else 1)
    frame = lake.get_daily_bars(sym)
    assert frame["close"].to_list() == ([42.28, 41.83] if issue else [41.86, 41.41, 40.7])
    for field in ("volume", "amount", "turnover_rate", "pct_chg", "adj_factor"):
        assert frame[field].to_list()[:2] == [row[field] for row in original]
    if not issue:
        assert frame["amount"][-1] == q.amount
        again = await engine.persist_eod_snapshot_to_lake()
        assert again["rebased_count"] == again["persisted_bars"] == 0 and again["existing_bars"] == 1
        assert fetch.await_count == 1


async def test_tencent_extended_day_supports_beijing_and_preserves_units(monkeypatch):
    from app.providers.builtin import tencent

    get = AsyncMock(return_value={"data": {"bj920238": {"qfqday": [
        ["2026-12-30", "41.420", "41.410", "42.150", "40.620", "12405.00", {}, "5.76", "5160.30", ""],
        ["2026-12-31", "41.100", "40.700", "41.500", "39.830", "14101.00", {}, "6.54", "5712.53", ""],
    ]}}})
    monkeypatch.setattr(tencent, "get_json_with_host_failover", get)
    provider = TencentQuoteProvider()
    try:
        day = date(2026, 12, 31)
        row, = await provider.fetch_daily_bars("920238.BJ", day, day)
        assert get.await_args.args[2] == "/appstock/app/newfqkline/get"
        assert (row.amount, row.volume, row.turnover_rate) == (57125300, 1410100, 6.54)
        assert row.close == 40.7 and row.pct_chg == -1.71
    finally:
        await provider.close()


@pytest.mark.parametrize("issue", [
    {"volume": 0, "amount": 0}, {"amount": 0}, {"price": 0}, {"low": 12},
    {"prev_close": 0}, {"pct_chg": float("nan")}, {"volume": float("inf")},
])
async def test_eod_rejects_empty_tradable_batch_without_touching_lake(lake, post_close, issue):
    from fastapi import HTTPException

    from app.api.v1.market import sync_close_snapshot

    stamp = datetime(2026, 12, 14, 15, 35, tzinfo=CN_TZ)
    q = _quote("600000.SH", stamp).model_copy(update={"turnover_scope": "daily_total", **issue})
    router = SimpleNamespace(fetch_turnovers=AsyncMock(return_value=[]))
    engine = MarketUniverseEngine(router, lake, None, None, MemoryTTLCache())
    engine.get_market_snapshot = AsyncMock(return_value=([q], "stub"))
    lake.upsert_valuation_snapshots([{"symbol": q.symbol, "trade_date": TRADE_DATE, "close": 11}])
    with pytest.raises(HTTPException) as exc:
        await sync_close_snapshot(SimpleNamespace(universe_engine=engine))
    assert exc.value.status_code == 409
    assert not lake.get_session_close_map(TRADE_DATE)
    assert lake.conn.execute("SELECT close, no_trade FROM daily_valuation_snapshot").fetchall() == [(11, None)]
    router.fetch_turnovers.assert_not_awaited()


async def test_eod_receipt_separates_existing_no_trade_and_bad_reference(lake, post_close):
    from app.operations import project
    from app.schemas.market import TriggerEodLakeSyncResponse

    syms = [f"6000{i:02d}.SH" for i in range(5)]
    now = datetime(2026, 12, 14, 15, 35, tzinfo=CN_TZ)
    data = [_quote(sym, now) for sym in syms]
    data[2] = data[2].model_copy(update={"volume": 0, "amount": 0})
    data[3] = data[3].model_copy(update={"low": 12.0})
    lake.upsert_daily_bars([_bar(syms[1], TRADE_DATE, 11), _bar(syms[4], PREVIOUS, 12)])
    engine = MarketUniverseEngine(None, lake, None, None, MemoryTTLCache())
    engine.get_market_snapshot = AsyncMock(return_value=(data, "source"))
    for count in (1, 0):
        receipt = await engine.persist_eod_snapshot_to_lake()
        obj = TriggerEodLakeSyncResponse.model_validate(receipt)
        assert obj.persisted_valuations == len(data)
        assert obj.persisted_bars == count and obj.existing_bars == 2 - count
        assert obj.no_trade_count == obj.invalid_bar_count == obj.reference_mismatch_count == 1
        visible = project(receipt, obj.model_json_schema())
        assert visible["reference_mismatch_symbols"] == [syms[4]]
        assert visible["no_trade_count"] == 1 and "无法确认停牌" in visible["no_trade_note"]
        flags = lake.conn.execute("SELECT symbol, no_trade FROM daily_valuation_snapshot ORDER BY symbol").fetchall()
        assert flags == [(symbol, symbol == syms[2]) for symbol in syms]
    assert lake.get_session_close_map(TRADE_DATE) == {syms[0]: 10, syms[1]: 11}


@pytest.mark.parametrize("partial", ["only_today", "gap"])
async def test_incomplete_qfq_recalibration_preserves_all_stored_days(lake, post_close, partial):
    sym, other = "600000.SH", "600519.SH"
    days = [PREVIOUS - timedelta(days=2), PREVIOUS - timedelta(days=1), PREVIOUS]
    lake.upsert_daily_bars([_bar(sym, d, 20.0) for d in days])
    missing = [TRADE_DATE] if partial == "only_today" else [days[0], PREVIOUS, TRADE_DATE]
    bars = [DailyBar(**_bar(sym, d, 10.0)) for d in missing]
    batch = {sym: bars, other: [DailyBar(**_bar(other, TRADE_DATE, 10.0))]}
    router = SimpleNamespace(
        fetch_daily_bars=AsyncMock(return_value=(bars, "partial")),
        fetch_daily_bars_batch=AsyncMock(return_value=(batch, "partial")),
    )
    service = MarketSyncService(router, lake, None, MemoryTTLCache())
    df, source = await service.ensure_daily_bars(sym, limit=3)
    assert source == "local_duckdb_fallback" and df["close"].to_list() == [20] * 3
    synced, _ = await service.ensure_daily_bars_batch([sym])
    assert synced == set()
    assert lake.get_close_map(sym) == dict.fromkeys(days, 20)
    assert lake.get_close_map(other) == {}
    assert lake.get_qfq_verified_through(sym) is None
    batch[sym] = [DailyBar(**_bar(sym, d, 10.0)) for d in [*days, TRADE_DATE]]
    synced, _ = await service.ensure_daily_bars_batch([sym])
    assert synced == {sym} and lake.get_qfq_verified_through(sym) == TRADE_DATE
    assert lake.get_close_map(sym) == dict.fromkeys([*days, TRADE_DATE], 10)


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


@pytest.mark.parametrize("minute, target", [(29, PREVIOUS), (30, TRADE_DATE)])
async def test_equity_batches_filter_unsettled_bars_even_when_source_ignores_end_date(
    lake, freeze_market_clock, minute, target,
):
    freeze_market_clock(datetime(2026, 12, 14, 15, minute, tzinfo=CN_TZ))
    sym = "600519.SH"
    bars = [DailyBar(**_bar(sym, td, 10.0)) for td in (PREVIOUS, TRADE_DATE)]
    router = SimpleNamespace(fetch_daily_bars_batch=AsyncMock(return_value=({sym: bars}, "source")))
    service = MarketSyncService(router, lake, None, MemoryTTLCache())
    synced, _ = await service.ensure_daily_bars_batch([sym])
    assert synced == {sym}
    assert router.fetch_daily_bars_batch.await_args.kwargs["end_date"] == target
    assert lake.get_bar_stats(sym)[0] == lake.get_qfq_verified_through(sym) == target

    service.ensure_daily_bars = AsyncMock(return_value=(pl.DataFrame(), "no_history"))
    assert await service.hydrate_lake_batch(batch_size=1) == 0
    assert router.fetch_daily_bars_batch.await_count == 2
    assert router.fetch_daily_bars_batch.await_args.kwargs["end_date"] == target
    assert lake.get_bar_stats(sym)[0] == lake.get_qfq_verified_through(sym) == target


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


def test_lake_freshness_and_breadth_share_equity_only_universe(lake):
    from pydantic import ValidationError

    from app.engines.auto_sync import compute_market_breadth_from_lake
    from app.operations import project
    from app.schemas.market import GetAutoSyncStatusResponse

    stocks = ["600519.SH", "688981.SH", "000001.SZ", "300750.SZ", "920045.BJ"]
    others = ["510300.SH", "563300.SH", "159338.SZ", "900901.SH", "113001.SH"]
    rows = [
        _bar(sym, TRADE_DATE - timedelta(days=i), 50.0 - i if sym in stocks else 50.0 + i)
        for sym in stocks + others for i in range(20)
    ]
    assert lake.upsert_daily_bars(rows) == len(rows)
    summary = compute_market_breadth_from_lake(SimpleNamespace(lake=lake), min_stocks_per_day=5)
    assert summary["latest_date"] == TRADE_DATE.isoformat()
    assert lake.get_market_breadth_history(limit=1)[0]["pct_above_ma20"] == 100
    coverage = lake.get_lake_freshness_summary(TRADE_DATE)
    assert coverage["daily_bars_target_count"] == len(stocks)
    assert coverage["breadth_sample_count"] == len(stocks)
    assert coverage["breadth_date"] == TRADE_DATE.isoformat()
    for invalid in (None, {}):
        with pytest.raises(ValidationError):
            GetAutoSyncStatusResponse(
                coverage=invalid, all_fresh=False, latest_closed_day=TRADE_DATE.isoformat()
            )
    data = GetAutoSyncStatusResponse(
        coverage=coverage, all_fresh=False, latest_closed_day=TRADE_DATE.isoformat()
    )
    visible = project(data.model_dump(exclude_unset=True), data.model_json_schema())
    assert visible["coverage"] == coverage and visible["all_fresh"] is False


@pytest.mark.parametrize("interrupted", [False, True])
async def test_manual_sync_reports_persisted_breadth_samples_and_stops_at_threshold(
    lake, freeze_market_clock, monkeypatch, interrupted,
):
    """只给目标日的短历史 A 股补日线，首批落库后即可从状态接口看到真实进度。"""
    freeze_market_clock(datetime(2026, 12, 15, 10, tzinfo=CN_TZ))
    lake.upsert_daily_bars([_bar(sym, TRADE_DATE, 10) for sym in CORE_INDICES], is_index=True)
    lake.conn.execute(
        """
        INSERT INTO daily_bars (symbol, trade_date, open, high, low, close, volume)
        SELECT (600000 + i)::VARCHAR || '.SH', ?::DATE - j::INT, 10, 10, 10, 10, 1
        FROM range(3500) t(i), range(15) d(j) WHERE i < 1939 OR j = 0
        """, [TRADE_DATE],
    )
    lake.upsert_daily_bars([_bar("510300.SH", TRADE_DATE, 10), _bar("000001.SZ", PREVIOUS, 10)])
    cache = MemoryTTLCache()
    calls = []
    failed = False

    async def fetch(symbols, **kwargs):
        nonlocal failed
        assert kwargs["end_date"] == TRADE_DATE and kwargs["adjust"] == "qfq"
        assert not set(symbols).intersection({"510300.SH", "000001.SZ", *calls})
        assert all(601939 <= int(s[:6]) < 603500 for s in symbols)
        status = await sync.get_status()
        assert status["state"] == "syncing" and status["current_step"] == "补齐历史日线"
        assert status["coverage"]["breadth_sample_count"] == 1939 + len(calls)
        if interrupted and calls and not failed:
            failed = True
            raise TimeoutError
        calls.extend(symbols)
        return {
            sym: [DailyBar(**_bar(sym, TRADE_DATE - timedelta(days=i), 10)) for i in range(15)]
            for sym in symbols
        }, "test"

    router = SimpleNamespace(get_provider=lambda _: None, fetch_daily_bars_batch=fetch)
    market = MarketSyncService(router, lake, None, cache)
    sync = AutoLakeSyncService(SimpleNamespace(lake=lake, market_sync=market, data_router=router, cache=cache))
    monkeypatch.setattr("app.engines.auto_sync.reconcile_sentiment_history", AsyncMock(return_value={}))
    initial = await sync.run_catchup_cycle(reason="startup", include_aux=False)
    assert not calls and not initial["coverage"]["breadth_date"]
    result = await sync.run_catchup_cycle(reason="manual", include_aux=False)
    if interrupted:
        assert "超时" in result["last_error"] and "1999/2000" in result["last_error"]
        assert not result["coverage"]["breadth_date"] and result["state"] == "degraded"
        result = await sync.run_catchup_cycle(reason="manual", include_aux=False)
    assert len(calls) == 61
    assert result["coverage"]["breadth_sample_count"] == 1939 + len(calls)
    assert result["coverage"]["breadth_required_count"] == 2000
    assert result["coverage"]["breadth_date"] == TRADE_DATE.isoformat()
    assert not result["last_error"]
    count = len(calls)
    await sync.run_catchup_cycle(reason="manual", include_aux=False)
    assert len(calls) == count


async def test_erp_query_cache_cannot_skip_persistence(lake, monkeypatch):
    from app.operations.scope import observing

    day = TRADE_DATE.isoformat()
    fetch = AsyncMock(return_value={
        "pe_by_dt": {day: 12.5}, "bond_by_dt": {day: (2.4, 4.1)}, "cn10y": 2.4, "as_of": day,
    })
    monkeypatch.setattr("app.engines.macro_timing_valuation._fetch_erp_series", fetch)
    engine = MacroTimingEngine(None, lake, MemoryTTLCache())
    token = observing.set(True)
    try:
        assert (await engine._compute_erp_valuation())["data_status"] == "live"
        assert not lake.get_macro_pe_history()
    finally:
        observing.reset(token)
    await engine._compute_erp_valuation(sync_target=TRADE_DATE)
    assert lake.get_macro_pe_history() == [
        {"trade_date": day, "hs300_pe": 12.5, "cn10y_yield": 2.4, "erp_pct": 5.6}
    ]
    assert lake.get_lake_freshness_summary(TRADE_DATE)["macro_date"] == day
    fetch.assert_awaited_once()


async def test_erp_partial_rows_and_future_dates_cannot_mask_missing_target(lake, monkeypatch):
    yesterday = date.today() - timedelta(days=1)
    existing = {"hs300_pe": 12.5, "cn10y_yield": 2.4, "erp_pct": 5.6}
    lake.upsert_macro_market_daily([
        *[dict(existing, trade_date=yesterday - timedelta(days=i)) for i in range(30)],
        {"trade_date": date.today(), "hs300_pe": 13.0},
        dict(existing, trade_date=date.today() + timedelta(days=1)),
    ])
    assert lake.get_latest_erp_date(date.today()) == yesterday.isoformat()
    fetch = AsyncMock(return_value={"pe_by_dt": {yesterday.isoformat(): 12.5, date.today().isoformat(): 13.0}})
    monkeypatch.setattr("app.engines.macro_timing_valuation._fetch_erp_series", fetch)
    engine = MacroTimingEngine(None, lake, MemoryTTLCache())
    await engine._compute_erp_valuation(sync_target=date.today())
    fetch.assert_awaited_once_with(True, 31)
    assert lake.get_latest_erp_date(date.today()) == yesterday.isoformat()


@pytest.mark.parametrize("failure", ["empty", "write_error"])
async def test_auto_sync_never_marks_unpersisted_erp_as_success(lake, monkeypatch, failure):
    monkeypatch.setattr("app.engines.auto_sync.latest_closed_trading_day", lambda *_: TRADE_DATE)
    day = TRADE_DATE.isoformat()
    coverage = dict.fromkeys(
        ("indices_date", "daily_bars_full_date", "breadth_date", "sentiment_date", "etf_date", "options_date"),
        day,
    )
    coverage.update(missing_indices=[], daily_bars_target_count=5000, macro_date="")
    monkeypatch.setattr(lake, "get_lake_freshness_summary", lambda _: coverage)
    cache = MemoryTTLCache()
    engine = MacroTimingEngine(None, lake, cache)
    series = {}
    if failure == "write_error":
        series = {"pe_by_dt": {day: 12.5}, "bond_by_dt": {day: (2.4, 4.1)}, "cn10y": 2.4}

        def reject_write(rows):
            raise OSError("模拟写入失败")

        monkeypatch.setattr(lake, "upsert_macro_market_daily", reject_write)
    monkeypatch.setattr("app.engines.macro_timing_valuation._fetch_erp_series", AsyncMock(return_value=series))
    sync = AutoLakeSyncService(SimpleNamespace(
        lake=lake, cache=cache, macro_engine=engine, data_router=SimpleNamespace(get_provider=lambda _: None)
    ))
    result = await sync.run_catchup_cycle(reason="manual")
    assert result["all_fresh"] and not result["coverage"]["macro_date"]
    assert not result["last_actions"] and "宏观估值" in result["last_error"]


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


@pytest.mark.parametrize("symbol", ["688981.SH", "300750.SZ", "600000.SH", "000001.SZ", "510300.SH", "830799.BJ", "920208.BJ"])
def test_turnover_is_not_final_at_regular_close(symbol):
    assert not _quote(symbol, datetime(2026, 12, 14, 15, 0, tzinfo=CN_TZ)).is_final_for(TRADE_DATE)
    assert not _quote(symbol, datetime(2026, 12, 14, 15, 29, 59, tzinfo=CN_TZ)).is_final_for(TRADE_DATE)
    assert _quote(symbol, datetime(2026, 12, 14, 15, 30, tzinfo=CN_TZ)).is_final_for(TRADE_DATE)
    assert _quote("899050.BJ", datetime(2026, 12, 14, 15, 0, tzinfo=CN_TZ)).is_final_for(TRADE_DATE)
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
    from app.operations.scope import observing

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

    token = observing.set(True)
    try:
        shown = service.fuse_live_quote_into_df(existing, quote, persist_post_market=True)
        assert shown["amount"].to_list() == [None, quote.amount]
        assert lake.get_daily_bars(symbol)["amount"].to_list() == [None, None]
        with pytest.raises(RuntimeError, match="查询不能写入数据湖"):
            lake.fill_missing_bar_amount({**latest, "amount": quote.amount})
    finally:
        observing.reset(token)

    # 同步作业可以持久化，已经有实值的日线不能被其他供货源改写。
    filled = service.fuse_live_quote_into_df(existing, quote, persist_post_market=True)
    assert filled["amount"].to_list() == lake.get_daily_bars(symbol)["amount"].to_list()
    output = TechnicalEngine().analyze(filled, symbol=symbol)["bars"]
    assert [bar["amount"] for bar in output] == [None, 4_294_661_591.0]
    assert not lake.fill_missing_bar_amount({**latest, "amount": 4_500_000_000.0})


@pytest.mark.parametrize("fallback", [False, True])
async def test_trend_query_computes_but_does_not_store_breadth(lake, post_close, monkeypatch, fallback):
    from app.engines.trend_sides import TrendAndSidesEngine
    from app.operations.scope import observing
    from app.storage.cache import MemoryTTLCache

    rows = [
        _bar(f"600{i:03d}.SH", TRADE_DATE - timedelta(days=offset), 20.0 - offset / 100)
        for i in range(20) for offset in range(260)
    ]
    lake.upsert_daily_bars(rows)
    if fallback:
        monkeypatch.setattr(lake, "compute_market_breadth_sql", lambda **kw: ([], 0))
    router = SimpleNamespace(fetch_spot_quotes=AsyncMock(return_value=([], "stub")))
    engine = TrendAndSidesEngine(router, lake, MarketSyncService(router, lake, None), TechnicalEngine(), MemoryTTLCache())
    engine._load_bars_safe = AsyncMock(return_value=lake.get_daily_bars("600000.SH"))
    engine.compute_industry_rrg_and_breadth = AsyncMock(return_value={})
    token = observing.set(True)
    try:
        observed = await engine.get_trend_overview()
        assert observed["breadth"]["sample_count"] == 20
        assert observed["breadth_history"][-1]["trade_date"] == TRADE_DATE.isoformat()
        assert not lake.get_market_breadth_history()
    finally:
        observing.reset(token)
    synced = await engine._compute_trend_overview()
    assert observed["breadth_history"] == synced["breadth_history"]
    assert lake.get_market_breadth_history()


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

@pytest.mark.parametrize("index,counts,units", [(True, True, 10_000), (True, False, 10_000), (False, False, 100)])
def test_tdx_daily_volume_and_index_trailer(index, counts, units):
    from app.providers.builtin.tdx import TdxNativeProvider

    # 真实返回的涨跌家数字节可等于 20250901。按年份猜测是否跳过会丢掉后续全部记录。
    packet = bytes(16) + struct.pack("<H", 2)
    for day in (20261211, 20261214):
        packet += struct.pack("<I4Bff", day, 10, 0, 0, 0, 123.0, 1e8)
        if counts:
            packet += struct.pack("<I", 20250901)
    rows = TdxNativeProvider._parse_bars_resp(packet, category=9, is_index=index)
    assert [r["date_int"] for r in rows] == [20261211, 20261214]
    assert [r["volume"] for r in rows] == [123 * units, 123 * units]


async def test_index_optional_amount_never_opens_breaker_or_duplicates_request():
    symbol = "399006.SZ"
    daily = DailyBar(**_bar(symbol, TRADE_DATE, 2300.0))

    class IndexFeed(BaseDataProvider):
        capabilities = {DataCapability.INDEX_DAILY_BAR}

        def __init__(self, name, step, data):
            self.provider_id = name
            self.index_volume_step = step
            self.fetch_daily_bars = AsyncMock(return_value=data)

    precise = IndexFeed("precise", 1, [daily.model_copy(update={"amount": None, "volume": 2_000_002})])
    rounded = IndexFeed("rounded", 10_000, [daily.model_copy(update={"volume": 2_000_000})])
    pm = PluginManager()
    for feed in (precise, rounded):
        pm.register(PluginDescriptor(
            plugin_id=feed.provider_id, name=feed.provider_id, category=PluginCategory.PROVIDER, instance=feed,
        ))
    router = DataRouter(pm)
    for _ in range(4):
        bars, source = await router.fetch_daily_bars(symbol, PREVIOUS, TRADE_DATE, is_index=True)
        assert source == "precise+rounded" and bars[0].amount == daily.amount
        assert bars[0].volume == 2_000_002
    assert precise.fetch_daily_bars.await_count == rounded.fetch_daily_bars.await_count == 4
    for feed in (precise, rounded):
        metrics = router._get_cap_breaker(feed.provider_id, DataCapability.INDEX_DAILY_BAR).metrics
        assert metrics.success_calls == 4 and metrics.failure_calls == 0
    for mismatch in ({"volume": 2_100_000}, {"close": 2300.2}, {"symbol": "399001.SZ"}, {"trade_date": PREVIOUS}):
        rounded.fetch_daily_bars.return_value = [daily.model_copy(update={"volume": 2_000_000, **mismatch})]
        bars, source = await router.fetch_daily_bars(symbol, PREVIOUS, TRADE_DATE, is_index=True)
        assert source == "precise" and bars[0].amount is None


async def test_settled_index_turnover_requires_complete_same_day_quote(lake):
    end = datetime(2026, 12, 14, 15, 35, tzinfo=CN_TZ)
    quotes = [
        _quote("000922.SH", end, price=5625.8),
        _quote("399006.SZ", end, exchange_time=False),
        _quote("000905.SH", end - timedelta(days=3)),
        _quote("000300.SH", end).model_copy(update={"low": 0}),
        _quote("000001.SH", end - timedelta(hours=2)),
        _quote("600519.SH", end),
        _quote("000688.SH", end),
    ]
    router = SimpleNamespace(fetch_verified_spot_quotes=AsyncMock(return_value=(quotes, "test")))
    service = MarketSyncService(router, lake, None, MemoryTTLCache())
    assert await service.sync_settled_indices([q.symbol for q in quotes[:-1]], TRADE_DATE) == {"000922.SH"}
    # 价格不完整的备源只补新日期，不能清空已验证的完整收盘行。
    lake.upsert_daily_bars([
        {**_bar("000922.SH", day, 5625.7), "amount": None} for day in (PREVIOUS, TRADE_DATE)
    ], is_index=True)
    frame = lake.get_daily_bars("000922.SH", is_index=True, adjust="none")
    assert frame["close"].to_list() == [5625.7, 5625.8]
    assert frame["amount"].to_list() == [None, quotes[0].amount]


async def test_first_directory_scan_shared_by_home_views_and_survives_one_cancellation(lake):
    import asyncio

    started, release = asyncio.Event(), asyncio.Event()
    engine = MarketUniverseEngine(None, lake, None, None, MemoryTTLCache())
    rows = [
        SimpleNamespace(symbol=f"{600000 + i}.SH", name="样本股", industry="", board="main")
        for i in range(3500)
    ]

    async def scan():
        started.set()
        await release.wait()
        return rows

    engine._local_equities = AsyncMock(side_effect=scan)
    views = [asyncio.create_task(engine.get_name_and_industry_maps()) for _ in range(8)]
    directory = asyncio.create_task(engine.get_equity_directory())
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        views[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await views[0]
    finally:
        release.set()
    assert await directory == rows
    maps = await asyncio.gather(*views[1:])
    assert all(len(names) == 3500 and not industries for names, industries in maps)
    engine._local_equities.assert_awaited_once()


async def test_batch_intraday_loads_names_only_when_quote_missing():
    from app.engines.sector_linkage_timeline import SectorLinkageEngineTimelineMixin

    timeline = SectorLinkageEngineTimelineMixin()
    symbol = "600519.SH"
    quote = SimpleNamespace(name="行情名称", price=100.0, prev_close=100.0, pct_chg=0.0)
    directory = AsyncMock(return_value=({symbol: "目录名称"}, {}))
    timeline._universe = SimpleNamespace(get_name_and_industry_maps=directory)
    timeline._ensure_quote_map = AsyncMock(return_value={symbol: quote})
    timeline._lake = SimpleNamespace(get_intraday_focus_bars=None, run_async=AsyncMock(return_value={}))
    timeline._load_symbol_1m_points = AsyncMock(return_value=([], 100.0))
    now = datetime(2026, 12, 31, 14, tzinfo=CN_TZ)
    full = await timeline.get_batch_intraday_1m([symbol], now=now)
    assert full["series"][symbol]["name"] == "行情名称"
    directory.assert_not_awaited()

    quote.name = ""
    missing = await timeline.get_batch_intraday_1m([symbol], now=now)
    assert missing["series"][symbol]["name"] == "目录名称"
    directory.assert_awaited_once()
