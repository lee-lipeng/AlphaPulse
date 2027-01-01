"""交易所、中证指数日线的单位、日期与降级边界。"""

from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.calendar import CN_TZ, trading_calendar
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    ProviderUnsupportedError,
    QuoteSnapshot,
)
from app.providers.builtin.exchange_quotes import SseQuoteProvider, SzseQuoteProvider
from app.providers.builtin.index_history import (
    CniIndexProvider,
    CsIndexProvider,
    SohuIndexProvider,
    exchange_daily,
)
from app.providers.builtin.tdx import TdxNativeProvider
from app.providers.router import DataRouter

START = date(2026, 12, 24)
END = date(2026, 12, 31)


def _reply(data):
    return httpx.Response(200, json=data, request=httpx.Request("GET", "https://example.test"))


@pytest.mark.parametrize("market", ["SH", "SZ"])
async def test_exchange_daily_units_dates_and_market_guard(monkeypatch, market):
    if market == "SH":
        p = SseQuoteProvider()
        symbol = "000001.SH"
        payload = {"code": "000001", "kline": [
            [20261231, 10, 15, 9, 11, 123, 130300],
            [20261227, 10, 15, 9, 11, 123, 130300],
            [20261230, 10, 15, 9, 10, 123, 130300],
            [20261229, 10, 15, 12, 10, 123, 130300],
            [20261228, 10, 15, 9, 10, 0, 130300],
        ]}
    else:
        p = SzseQuoteProvider()
        symbol = "399001.SZ"
        payload = {"code": "0", "data": {"code": "399001", "picupdata": [
            ["2026-12-30", "10", "10", "9", "15", "0", "0", 123, 130300],
            ["2026-12-31", "10", "11", "9", "15", "1", "10", 123, 130300],
            ["2026-12-22", "10", "11", "9", "15", "1", "10", 123, 130300],
        ]}}
    get = AsyncMock(return_value=_reply(payload))
    monkeypatch.setattr(p._client, "get", get)
    try:
        bars = await p.fetch_daily_bars(symbol, START, END, is_index=True)
        assert [b.trade_date.day for b in bars] == [30, 31]
        b = bars[-1]
        assert (b.open, b.high, b.low, b.close, b.volume, b.amount, b.pct_chg) == (10, 15, 9, 11, 12300, 130300, 10)
        with pytest.raises(ProviderUnsupportedError):
            await p.fetch_daily_bars("000922.SH", START, END, is_index=True)
        with pytest.raises(ProviderUnsupportedError):
            await p.fetch_daily_bars("600519.SH", START, END)
        assert get.await_count == 1
    finally:
        await p.close()


def test_exchange_conflicting_rows_and_wrong_instrument():
    payload = {"code": "000300", "kline": [
        [20261231, 10, 15, 9, 11, 123, 130300], [20261231, 10, 15, 9, 12, 123, 130300],
    ]}
    with pytest.raises(ValueError, match="冲突"):
        exchange_daily(payload, "000300.SH", START, END)
    with pytest.raises(ValueError, match="代码"):
        exchange_daily(payload, "000001.SH", START, END)


async def test_csindex_excludes_boundary_weekend_and_wrong_code(monkeypatch):
    p = CsIndexProvider()
    row = dict(indexCode="899050", open=10, high=12, low=9, close=11, tradingVol=12345,
               tradingValue=23.56, changePct=2.5)
    data = [dict(row, tradeDate=td) for td in ["20261223", "20261226", "20261231"]]
    get = AsyncMock(return_value=_reply({"code": "200", "data": data}))
    monkeypatch.setattr(p._client, "get", get)
    try:
        bar, = await p.fetch_daily_bars("899050.BJ", START, END, is_index=True)
        assert get.await_args.kwargs["params"]["startDate"] == "20261223"
        assert (bar.trade_date, bar.volume, bar.amount) == (END, 12345, 2_356_000_000)
        with pytest.raises(ValueError, match="代码"):
            await p.fetch_daily_bars("000922.SH", START, END, is_index=True)
        with pytest.raises(ProviderUnsupportedError):
            await p.fetch_daily_bars("399001.SZ", START, END, is_index=True)
    finally:
        await p.close()


def test_turnover_requires_matching_ohlcv_and_prefers_finer_amount():
    primary, exchange, csi = (BaseDataProvider() for _ in range(3))
    primary.provider_id, exchange.provider_id, csi.provider_id = "sina", "sse", "csindex"
    exchange.index_volume_step = 100
    csi.index_amount_step = 1_000_000
    payload = {"code": "000300", "kline": [[20261231, 10, 15, 9, 11, 123, 130300]]}
    exact, = exchange_daily(payload, "000300.SH", START, END)
    base = exact.model_copy(update={"amount": None, "volume": 12301})
    rounded = exact.model_copy(update={"amount": 100000, "volume": 12301})
    result, source = DataRouter._select_index_bars([([base], primary), ([rounded], csi), ([exact], exchange)])
    assert source == "sina+sse" and result[0].amount == 130300 and base.amount is None
    for key in ("open", "high", "low", "close", "volume"):
        mismatch = exact.model_copy(update={key: 50000})
        result, source = DataRouter._select_index_bars([([base], primary), ([mismatch], exchange)])
        assert source == "sina" and result[0].amount is None


def _router(*providers):
    manager = PluginManager()
    for p in providers:
        manager.register(PluginDescriptor(
            plugin_id=p.provider_id, name=p.display_name, category=PluginCategory.PROVIDER, instance=p,
        ))
    return DataRouter(manager)


def _quote(source, volume, amount):
    stamp = datetime(2026, 12, 31, 15, tzinfo=CN_TZ)
    return QuoteSnapshot(
        symbol="399006.SZ", name="创业板指", source=source,
        price=2227.20, prev_close=2195.34, open=2188.27, high=2233.71, low=2186.64,
        volume=volume, amount=amount, updated_at=stamp, exchange_timestamp=stamp,
    )


def _sources(monkeypatch):
    monkeypatch.setattr(trading_calendar, "latest_completed_trading_day", lambda now=None: END)
    monkeypatch.setattr(trading_calendar, "is_market_live", lambda now=None: False)
    feed, exchange = BaseDataProvider(), SzseQuoteProvider()
    feed.provider_id, feed.priority = "feed", 1
    feed.capabilities = exchange.capabilities
    first = _quote("feed", 14_884_988_000, 310_225_269_088)
    ref = _quote("szse", 15_879_243_100, 312_830_071_237.1)
    monkeypatch.setattr(feed, "fetch_spot_quotes", AsyncMock(return_value=[first]))
    monkeypatch.setattr(exchange, "fetch_spot_quotes", AsyncMock(return_value=[ref]))
    return _router(feed, exchange), feed, exchange, first, ref


async def test_closed_index_snapshot_and_archive_use_whole_exchange_record(monkeypatch):
    router, _, exchange, first, ref = _sources(monkeypatch)
    try:
        (q,), source = await router.fetch_spot_quotes([first.symbol])
        assert (source, q.source, q.volume, q.amount) == ("szse", "szse", ref.volume, ref.amount)
        q.volume = 1  # 使用方修改了结果，不能污染归档共享的终盘记录。
        (saved,), source = await router.fetch_verified_spot_quotes(
            [first.symbol], accept=lambda row: row.is_final_for(END),
        )
        assert source == "szse" and saved.volume == ref.volume and saved.amount == ref.amount
        (limited,), source = await router.fetch_verified_spot_quotes(
            [first.symbol], accept=lambda row: row.source == "feed",
        )
        assert limited is first and source == "feed"
        exchange.fetch_spot_quotes.assert_awaited_once_with([first.symbol])
        assert first.amount == 310_225_269_088
    finally:
        await router.close_all()


@pytest.mark.parametrize("case", ["intraday", "wrong_day", "wrong_symbol", "price", "rounding", "empty", "offline"])
async def test_exchange_verification_preserves_original_on_uncertainty(monkeypatch, case):
    router, _, exchange, first, ref = _sources(monkeypatch)
    if case == "intraday":
        monkeypatch.setattr(trading_calendar, "is_market_live", lambda now=None: True)
    elif case == "wrong_day":
        ref.exchange_timestamp -= timedelta(days=1)
    elif case == "wrong_symbol":
        ref.symbol = "399001.SZ"
    elif case == "price":
        ref.high += 1
    elif case == "rounding":
        ref.volume, ref.amount = first.volume + 50, first.amount + 0.41
    elif case == "empty":
        ref.amount = 0
    elif case == "offline":
        exchange.fetch_spot_quotes.side_effect = TimeoutError()
    try:
        (q,), source = await router.fetch_spot_quotes([first.symbol])
        assert q is first and source == "feed"
        assert exchange.fetch_spot_quotes.await_count == (0 if case == "intraday" else 1)
    finally:
        await router.close_all()


@pytest.mark.parametrize("batch", [True, False])
async def test_index_aggregate_difference_replaces_complete_row_only(monkeypatch, batch):
    router, feed, exchange, first, ref = _sources(monkeypatch)
    sym = first.symbol
    bars = [
        DailyBar(
            symbol=sym, trade_date=END - timedelta(days=offset), open=first.open, close=first.price,
            high=first.high, low=first.low, volume=first.volume, amount=first.amount,
        )
        for offset in (3, 1, 0)
    ]
    official = [
        bar.model_copy(update={"volume": ref.volume, "amount": ref.amount, "open": first.open + shift})
        for bar, shift in zip(bars[1:], (1, 0.003), strict=True)
    ]
    missing = official[-1].model_copy(update={"trade_date": END - timedelta(days=2)})
    official.insert(0, missing)
    monkeypatch.setattr(feed, "fetch_daily_bars", AsyncMock(return_value=bars))
    monkeypatch.setattr(exchange, "fetch_daily_bars", AsyncMock(return_value=official))
    try:
        if batch:
            class BulkFeed(BaseDataProvider):
                provider_id, priority = "bulk", 1
                capabilities = {DataCapability.INDEX_DAILY_BAR}

                async def fetch_daily_bars_batch(self, *args, **kwargs):
                    return {sym: bars}

            batch_router = _router(BulkFeed(), exchange)
            series, source = await batch_router.fetch_daily_bars_batch([sym], bars[0].trade_date, END, is_index=True)
            result = series[sym]
            assert source == "bulk+szse"
        else:
            result, source = await router.fetch_daily_bars(sym, bars[0].trade_date, END, is_index=True)
            assert source == "feed+szse"
        # 首日不在交易所窗口，随后分别验证主源缺日、价格冲突、同价不同量额。
        assert result == [bars[0], missing, bars[1], official[-1]]
        assert bars[-1].volume == first.volume
    finally:
        await router.close_all()


async def test_cnindex_units_scope_and_named_columns(monkeypatch):
    provider = CniIndexProvider()
    fields = ["timestamp", "percent", "low", "volume", "high", "open", "close", "amount"]
    stamp = int(datetime(2026, 12, 31, tzinfo=CN_TZ).timestamp() * 1000)
    row = [stamp, 0.0233607741, 7760.4302, 29380482691, 7978.2408, 7760.4302, 7956.9052, 375102178356.31]
    data = dict(indexCode="399303", item=fields, data=[row])
    get = AsyncMock(return_value=_reply({"code": 200, "data": data}))
    monkeypatch.setattr(provider._client, "get", get)
    try:
        result, = await provider.fetch_daily_bars("399303.SZ", START, END, is_index=True)
        assert (result.trade_date, result.close, result.pct_chg) == (END, 7956.9052, 2.34)
        assert (result.volume, result.amount) == (29380482691, 375102178356.31)
        for unsupported in ("399001.SZ", "399006.SZ", "000001.SH"):
            with pytest.raises(ProviderUnsupportedError):
                await provider.fetch_daily_bars(unsupported, START, END, is_index=True)
        assert get.await_count == 1
        get.return_value = _reply({"code": 200, "data": dict(data, indexCode="399006")})
        with pytest.raises(ValueError, match="代码"):
            await provider.fetch_daily_bars("399303.SZ", START, END, is_index=True)
    finally:
        await provider.close()


async def test_sohu_gbk_units_and_malformed_prices(monkeypatch):
    import json

    provider = SohuIndexProvider()
    row = ["2026-12-31", "2188.27", "2227.20", "31.86", "1.45%", "2186.64", "2233.71", "158792432", "31283006.00"]
    invalid = ["2026-12-30", "3896.17", "4033.54", "203.19", "5.30%", "3844.08", "4033.53", "228651232", "79620752"]
    payload = [{"status": 0, "code": "zs_399006", "hq": [row, invalid], "stat": ["汇总"]}]
    get = AsyncMock(return_value=httpx.Response(
        200, request=httpx.Request("GET", "https://example.test"),
        content=json.dumps(payload, ensure_ascii=False).encode("gbk"),
    ))
    monkeypatch.setattr(provider._client, "get", get)
    try:
        bar, = await provider.fetch_daily_bars("399006.SZ", START, END, is_index=True)
        assert bar.symbol == "399006.SZ" and bar.trade_date == END
        assert (bar.open, bar.close, bar.high, bar.low) == (2188.27, 2227.20, 2233.71, 2186.64)
        assert (bar.volume, bar.amount, bar.pct_chg) == (15879243200, 312830060000, 1.45)
        with pytest.raises(ValueError, match="代码"):
            await provider.fetch_daily_bars("399001.SZ", START, END, is_index=True)
    finally:
        await provider.close()


def test_older_index_turnover_needs_same_day_evidence_and_whole_record():
    feed = BaseDataProvider()
    feed.provider_id = "primary"
    daily = DailyBar(
        symbol="399006.SZ", trade_date=START, open=3185.128, close=3224.624, low=3177.603, high=3236.679,
        volume=19582658733, amount=None,
    )
    backup = daily.model_copy(update={"volume": 20221580800, "amount": 504556280000, "close": 3224.62})
    witness = backup.model_copy(update={"volume": 20221580000, "amount": 504556281856})

    def select(proof):
        return DataRouter._select_index_bars([
            ([daily], feed), ([backup], SohuIndexProvider), ([proof], TdxNativeProvider),
        ])

    result, source = select(witness)
    assert result == [backup] and source == "primary+sohu_index"
    assert daily.amount is None and daily.volume == 19582658733
    for rejected in (
        {"symbol": "399001.SZ"}, {"trade_date": START - timedelta(days=1)},
        {"amount": 600000000000}, {"volume": 202215800}, {"amount": None},
    ):
        assert select(witness.model_copy(update=rejected)) == ([daily], "primary")
    complete = daily.model_copy(update={"amount": 485600000000})
    assert DataRouter._select_index_bars([([complete], feed), ([backup], SohuIndexProvider)]) == (
        [complete], "primary",
    )


@pytest.mark.parametrize("batch", [True, False])
async def test_index_middle_gap_and_short_window_use_supplement_once(monkeypatch, batch):
    symbol = "399006.SZ"
    bars = [
        DailyBar(symbol=symbol, trade_date=END - timedelta(days=i), open=10, high=11, low=9, close=10,
                 volume=1000, amount=50000)
        for i in (2, 1, 0)
    ]

    class Feed(BaseDataProvider):
        provider_id, priority = "feed", 1
        capabilities = {DataCapability.INDEX_DAILY_BAR}

        async def fetch_daily_bars(self, *args, **kwargs):
            return bars[::2]

        async def fetch_daily_bars_batch(self, *args, **kwargs):
            return {symbol: bars[::2]}

    exchange, supplement = SzseQuoteProvider(), SohuIndexProvider()
    get_ref = AsyncMock(return_value=bars[::2])
    get_supp = AsyncMock(return_value=bars)
    monkeypatch.setattr(exchange, "fetch_daily_bars", get_ref)
    monkeypatch.setattr(supplement, "fetch_daily_bars", get_supp)
    router = _router(Feed(), exchange, supplement)

    async def query():
        if batch:
            series, src = await router.fetch_daily_bars_batch([symbol], bars[0].trade_date, END, is_index=True)
            return series[symbol], src
        return await router.fetch_daily_bars(symbol, bars[0].trade_date, END, is_index=True)

    try:
        assert await query() == (bars, "feed+sohu_index")
        get_ref.return_value = bars
        rows, source = await query()
        assert rows == bars and "sohu_index" not in source
        assert get_supp.await_count == 1
    finally:
        await router.close_all()
