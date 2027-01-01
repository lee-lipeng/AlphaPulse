"""全市场批量扫描、分市场恢复与数据完整性回归。"""

import asyncio
from datetime import datetime

import httpx
import pytest

from app.core.calendar import CN_TZ
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.providers.base import BaseDataProvider, DataCapability, QuoteSnapshot
from app.providers.builtin import exchange_quotes as ex
from app.providers.builtin.market_batches import scan_batches
from app.providers.router import AllProvidersFailedError, DataRouter

pytestmark = pytest.mark.asyncio


async def test_scan_request_budget_and_gateway_limit():
    calls = []
    active = peak = 0

    async def fetch(batch):
        nonlocal active, peak
        calls.append(len(batch))
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        if len(batch) > 90 and batch[0] == "0":
            request = httpx.Request("GET", "https://test.invalid")
            httpx.Response(414, request=request).raise_for_status()
        return "\n".join(batch)

    codes = [str(i) for i in range(6202)]
    assert await scan_batches(codes, fetch, str.splitlines) == codes
    assert peak == 5 and max(calls) == 750
    assert sum(n > 90 for n in calls) == 9
    assert sum(n <= 90 for n in calls) == 9


class Feed(BaseDataProvider):
    capabilities = {DataCapability.SPOT_QUOTE}

    def __init__(self, key, suffix):
        self.provider_id = key
        self.suffix = suffix
        self.calls = []

    async def fetch_spot_quotes(self, symbols):
        self.calls.append(symbols)
        return [
            QuoteSnapshot(symbol=s, name=s, price=10, prev_close=9, source=self.provider_id)
            for s in symbols
            if s.endswith(self.suffix)
        ]


def router_for(*providers):
    pm = PluginManager()
    for p in providers:
        pm.register(
            PluginDescriptor(
                plugin_id=p.provider_id,
                name=p.provider_id,
                category=PluginCategory.PROVIDER,
                instance=p,
            )
        )
    return DataRouter(pm)


async def test_market_recovery_uses_declared_scope_and_retries_next_provider():
    primary = Feed("regular", ".SH")
    broken = Feed("broken", ".SZ")
    backup = Feed("regional", ".BJ")
    broken.scan_markets = backup.scan_markets = ("BJ",)
    symbols = ["600000.SH", "920001.BJ", "920001.BJ", "invalid"]
    quotes, source = await router_for(primary, broken, backup).fetch_full_market_snapshot(symbols)
    assert source == "regional+regular"
    assert broken.calls == backup.calls == [["920001.BJ"]]
    assert [q.symbol for q in quotes] == symbols[:2]
    with pytest.raises(AllProvidersFailedError):
        await router_for(primary, broken).fetch_full_market_snapshot(symbols)


async def test_declared_exchange_time_rejects_missing_time():
    feed = Feed("timestamped", ".SH")
    feed.has_exchange_time = True
    with pytest.raises(AllProvidersFailedError):
        await router_for(feed).fetch_full_market_snapshot(["600000.SH"])


async def test_large_market_cannot_hide_missing_bse():
    stocks = [f"{i:06d}.SZ" for i in range(1, 101)]
    missing = ["920879.BJ", "920157.BJ"]
    primary, recovery = Feed("regular", ".SZ"), Feed("bse", ".BJ")
    recovery.scan_markets = ("BJ",)
    recovery.has_exchange_time = False
    with pytest.raises(AllProvidersFailedError):
        await router_for(primary).fetch_full_market_snapshot(stocks + missing)
    router = router_for(primary, recovery)
    quotes, source = await router.fetch_full_market_snapshot(stocks + missing)
    assert {q.symbol for q in quotes} == set(stocks + missing)
    assert source == "bse+regular"
    assert len(recovery.calls) == 1 and set(recovery.calls[0]) == set(missing)
    with pytest.raises(AllProvidersFailedError):
        await router.fetch_full_market_snapshot(
            stocks + missing, required_session=datetime.today().date()
        )
    assert len(recovery.calls) == 1


async def test_exchange_bulk_rejects_repeated_page_and_keeps_share_units(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 26, 10, tzinfo=CN_TZ)

    repeat = False
    extra = False

    def handle(req):
        if req.url.host == "yunhq.sse.com.cn":
            return httpx.Response(
                200,
                json={
                    "date": 20261225,
                    "time": 162902,
                    "total": 1,
                    "list": [
                        ["600000", "浦发银行", 10.90, 10.81, 10.83, 11, 10.81, 40113771, 438503617]
                    ],
                },
            )
        if req.method == "GET":
            return httpx.Response(200)
        n = int(b"page=1" in req.content)
        row = {
            "hqzqdm": "920001" if repeat or not n else "920002",
            "hqzqjc": "测试",
            "hqjsrq": "20261225",
            "hqgxsj": "153244",
            "hqzjcj": 9.69,
            "hqzrsp": 9.88,
            "hqjrkp": 9.88,
            "hqzgcj": 9.92,
            "hqzdcj": 9.61,
            "hqcjsl": 896142,
            "hqcjje": 8165943.65,
        }
        return httpx.Response(
            200,
            json=[
                {
                    "number": n,
                    "totalPages": 2,
                    "totalElements": 2,
                    "content": [row, row] if extra else [row],
                }
            ],
        )

    monkeypatch.setattr(ex, "datetime", Clock)
    monkeypatch.setattr(
        ex,
        "create_direct_async_client",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    sh, bj = ex.SseQuoteProvider(), ex.BseQuoteProvider()
    try:
        items = await sh.fetch_spot_quotes([f"{600000 + i}.SH" for i in range(1000)])
        assert items[0].volume == 40113771 and items[0].exchange_timestamp is None
        symbols = [f"{920001 + i}.BJ" for i in range(200)]
        quotes = await bj.fetch_spot_quotes(symbols)
        assert len(quotes) == 2 and quotes[0].volume == 896142
        assert quotes[0].exchange_timestamp is None
        extra = True
        with pytest.raises(ValueError, match="分页"):
            await bj.fetch_spot_quotes(symbols)
        extra = False
        repeat = True
        with pytest.raises(ValueError, match="分页"):
            await bj.fetch_spot_quotes(symbols)
    finally:
        await sh.close()
        await bj.close()


def _closing_quote(symbol="920208.BJ", stamp="15:30:02", scope="auction_only"):
    issued = datetime.fromisoformat(f"2026-12-31T{stamp}+08:00")
    return QuoteSnapshot(
        symbol=symbol, name="测试", source="sina", price=9.50, prev_close=9.47,
        open=9.42, high=9.60, low=9.38, volume=1_448_508, amount=13_718_140.01,
        updated_at=issued, exchange_timestamp=issued, turnover_scope=scope,
    )


class ClosingFeed(BaseDataProvider):
    capabilities = {DataCapability.SPOT_QUOTE}
    provider_id = "sina"
    priority = 1
    has_exchange_time = True

    def __init__(self, quote):
        self.quote = quote

    async def fetch_spot_quotes(self, symbols):
        return [self.quote] if self.quote.symbol in symbols else []


class Totals(Feed):
    settled_turnover_markets = ("BJ",)
    has_exchange_time = False
    scan_markets = ("BJ",)

    def __init__(self, patch=None):
        super().__init__("bse", ".BJ")
        self.patch = patch or {}

    async def fetch_settled_turnovers(self, symbols, trade_date):
        self.calls.append(symbols)
        row = _closing_quote().model_copy(update={
            "volume": 2_148_508, "amount": 20_277_140.01, "source": "bse",
            "exchange_timestamp": None, "turnover_scope": "daily_total",
            "turnover_published_at": datetime(2026, 12, 31, 15, 33, 32, tzinfo=CN_TZ),
            **self.patch,
        })
        return [row]


async def test_settled_turnover_keeps_original_price_time_and_does_not_add_twice(freeze_market_clock):
    freeze_market_clock(datetime(2026, 12, 31, 17, tzinfo=CN_TZ))
    q = _closing_quote()
    day = q.exchange_timestamp.date()
    totals = Totals()
    router = router_for(ClosingFeed(q), totals)
    router.configure_network_limit(1)
    for rows, source in (
        await router.fetch_spot_quotes([q.symbol]),
        await router.fetch_verified_spot_quotes([q.symbol], accept=lambda row: row.is_final_for(day)),
        await router.fetch_full_market_snapshot([q.symbol], required_session=day),
    ):
        row, = rows
        assert source == row.source == "sina+bse"
        assert row.is_final_for(day) and row.exchange_timestamp == q.exchange_timestamp
        assert row.turnover_scope == "daily_total" and row.turnover_published_at.hour == 15
        assert (row.volume, row.amount) == (2_148_508, 20_277_140.01)
    assert totals.calls == [[q.symbol]]
    assert not q.is_final_for(day) and q.amount == 13_718_140.01


@pytest.mark.parametrize("patch", [
    {"symbol": "920258.BJ"}, {"price": 9.51}, {"prev_close": 9.48}, {"low": 9.37},
    {"volume": 0}, {"amount": 13_718_140}, {"amount": float("inf")},
    {"turnover_published_at": None}, {"turnover_scope": None}, {"source": "unverified"},
    {"turnover_published_at": datetime(2026, 12, 31, 15, 29, 59, tzinfo=CN_TZ)},
    {"turnover_published_at": datetime(2026, 12, 30, 15, 31, tzinfo=CN_TZ)},
])
async def test_unverified_turnover_is_not_persistable(freeze_market_clock, patch):
    freeze_market_clock(datetime(2026, 12, 31, 17, tzinfo=CN_TZ))
    q = _closing_quote()
    day = q.exchange_timestamp.date()
    router = router_for(ClosingFeed(q), Totals(patch))
    rows, src = await router.fetch_spot_quotes([q.symbol])
    assert src == "sina" and not rows[0].is_final_for(day)
    with pytest.raises(AllProvidersFailedError):
        await router.fetch_full_market_snapshot([q.symbol], required_session=day)
    with pytest.raises(AllProvidersFailedError):
        await router.fetch_verified_spot_quotes([q.symbol], accept=lambda item: item.is_final_for(day))


async def test_published_total_does_not_replace_intraday_time(freeze_market_clock):
    raw = _closing_quote(stamp="14:59:59")
    for now, q in [(17, raw), (15, _closing_quote(stamp="15:00:00"))]:
        freeze_market_clock(datetime(2026, 12, 31, now, 1, tzinfo=CN_TZ))
        totals = Totals()
        rows, src = await router_for(ClosingFeed(q), totals).fetch_spot_quotes([q.symbol])
        assert src == "sina" and not totals.calls
        assert not rows[0].is_final_for(q.exchange_timestamp.date())


async def test_sina_settlement_scope_by_market_and_security_type():
    from app.core.symbol import normalize_symbol
    from app.providers.base import ProviderUnsupportedError
    from app.providers.builtin.sina import SinaQuoteProvider

    p = SinaQuoteProvider()
    try:
        for code, stamp, expected in (
            ("920208.BJ", "15:30:02", "auction_only"),
            ("899050.BJ", "15:00:00", None),
            ("600007.SH", "15:00:02", "auction_only"),
            ("600519.SH", "15:34:58", "auction_only"),
        ):
            sym = normalize_symbol(code)
            fields = ["测试", "9.42", "9.47", "9.50", "9.60", "9.38", "0", "0",
                      "1448508", "13718140.01", *(["0"] * 20), "2026-12-31", stamp, "00"]
            raw = f'var hq_str_{sym.tencent_code}="{",".join(fields)}";'
            row, = p._parse_hq_lines(raw, {sym.tencent_code: sym})
            assert row.turnover_scope == expected
        day = datetime(2026, 12, 31).date()
        with pytest.raises(ProviderUnsupportedError, match="大宗交易"):
            await p.fetch_daily_bars("920208.BJ", day, day, adjust="none")
    finally:
        await p.close()


async def test_exchange_publish_time_is_only_evidence_for_daily_totals(monkeypatch, freeze_market_clock):
    from app.core import calendar

    now = datetime(2026, 12, 31, 17, tzinfo=CN_TZ)
    freeze_market_clock(now)
    monkeypatch.setattr(ex, "datetime", calendar.datetime)

    def handle(request):
        if request.url.host == "www.bse.cn":
            if request.method == "GET":
                return httpx.Response(200)
            assert b"zqdm=920208" in request.content
            row = dict(hqzqdm="920208", hqzqjc="测试", hqjsrq="20261231", hqgxsj="153332",
                       hqzjcj=9.5, hqzrsp=9.47, hqjrkp=9.42, hqzgcj=9.60, hqzdcj=9.38,
                       hqcjsl=2_148_508, hqcjje=20_277_140.01)
            return httpx.Response(200, json=[dict(number=0, totalPages=1, totalElements=1, content=[row])])
        return httpx.Response(200, json={
            "date": "20261231", "time": "162906",
            "list": [["600007", "测试", 9.50, 9.47, 9.42, 9.60, 9.38, 1_448_508, 13_718_140.01]],
        })

    monkeypatch.setattr(
        ex, "create_direct_async_client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    for provider, code, stamp in (
        (ex.SseQuoteProvider(), "600007.SH", "16:29:06"), (ex.BseQuoteProvider(), "920208.BJ", "15:33:32"),
    ):
        try:
            rows = await provider.fetch_settled_turnovers([code], now.date())
            assert rows[0].exchange_timestamp is None and not rows[0].is_final_for(now.date())
            assert rows[0].turnover_scope == ("daily_total" if code.endswith(".BJ") else "auction_only")
            assert rows[0].turnover_published_at.strftime("%H:%M:%S") == stamp
            raw = _closing_quote(code, stamp="15:00:02")
            router = router_for(ClosingFeed(raw), provider)
            verified, _ = await router.fetch_full_market_snapshot([code], required_session=now.date())
            assert verified[0].exchange_timestamp == raw.exchange_timestamp
            assert verified[0].is_final_for(now.date())
        finally:
            await provider.close()
