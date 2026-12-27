"""交易所公开行情的口径、限流边界和降级路径。"""

from datetime import datetime

import httpx
import pytest

from app.core.calendar import CN_TZ
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.providers.base import ProviderUnsupportedError
from app.providers.builtin import exchange_quotes as ex
from app.providers.router import DataRouter


@pytest.fixture
def feeds(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 26, 10, tzinfo=CN_TZ)

    sh = {"date": 20261225, "time": 162902, "list": [
        ["000001", "上证指数", 3557.7365, 3583.7241, 3577.831, 3600.3928, 3555.5924, 386261986, 556386297557],
        ["600519", "贵州茅台", 1531.49, 1526.75, 1518.75, 1537.7, 1518, 2068055, 3166580645],
    ]}
    sz = {"code": "0", "data": {
        "code": "000001", "name": "平安银行", "now": "12.06", "close": "12.06", "open": "12.05",
        "high": "12.13", "low": "12.01", "volume": 800925, "amount": 968212327.33,
        "marketTime": "2026-12-25 15:30:00",
        "sellbuy5": [{"price": p, "volume": 300} for p in
                     (12.06, 12.07, 12.08, 12.09, 12.10, 12.05, 12.04, 12.03, 12.02, 12.01)],
    }}
    calls = []

    def handle(request):
        calls.append(request.url)
        return httpx.Response(200, json=sh if request.url.host == "yunhq.sse.com.cn" else sz)

    monkeypatch.setattr(ex, "datetime", Clock)
    monkeypatch.setattr(ex, "create_direct_async_client",
                        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    return sh, sz, calls


@pytest.mark.asyncio
async def test_exchange_failover_and_units(feeds):
    manager = PluginManager()
    for provider in (ex.SseQuoteProvider(), ex.SzseQuoteProvider()):
        manager.register(PluginDescriptor(
            plugin_id=provider.provider_id, category=PluginCategory.PROVIDER,
            name=provider.display_name, instance=provider,
        ))
    router = DataRouter(manager)
    try:
        quotes, source = await router.fetch_spot_quotes(["600519.SH", "000001.SZ", "000001.SH"])
        assert source == "exchange_fallback"
        stock, bank, index = quotes
        assert stock.volume == 2068055 and stock.exchange_timestamp is None
        assert bank.volume == 80092500 and bank.exchange_timestamp.hour == 15
        assert bank.has_orderbook and bank.bid1_price == 12.05 and bank.ask1_price == 12.06
        assert bank.bids[0].volume_lots == 300
        assert (index.volume, index.price, index.change, index.pct_chg) == (38626198600, 3557.74, -25.98, -0.72)
        assert len(feeds[2]) == 2
        assert any(u.path.endswith("600519_000001") for u in feeds[2])
    finally:
        await router.close_all()


@pytest.mark.asyncio
async def test_exchange_rejects_stale_and_wrong_security(feeds):
    sh, sz, _ = feeds
    sse, szse = ex.SseQuoteProvider(), ex.SzseQuoteProvider()
    try:
        sh["date"] = 20261224
        with pytest.raises(ValueError):
            await sse.fetch_spot_quotes(["600519.SH"])
        sh["date"] = 20261225
        sh["list"][1][2] = "nan"
        with pytest.raises(ValueError):
            await sse.fetch_spot_quotes(["600519.SH"])
        with pytest.raises(ValueError):
            await szse.fetch_spot_quotes(["300750.SZ"])
        sz["data"]["marketTime"] = "2026-12-25 10:10:00"
        with pytest.raises(ValueError):
            await szse.fetch_spot_quotes(["000001.SZ"])
    finally:
        await sse.close()
        await szse.close()


@pytest.mark.asyncio
async def test_exchange_rejects_bulk_before_network(feeds):
    for provider, symbols in (
        (ex.SseQuoteProvider(), ["600519.SH"] * 21),
        (ex.SzseQuoteProvider(), ["000001.SZ"] * 4),
        (ex.SseQuoteProvider(), ["000001.SZ"]),
    ):
        try:
            with pytest.raises(ProviderUnsupportedError):
                await provider.fetch_spot_quotes(symbols)
        finally:
            await provider.close()
    assert not feeds[2]
