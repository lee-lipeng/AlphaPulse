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
