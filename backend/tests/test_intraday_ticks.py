"""分笔成交、源端精度和跨日降级。"""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.api.v1 import market
from app.core.calendar import CN_TZ
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.core.symbol import normalize_symbol
from app.engines.universe import MarketUniverseEngine
from app.providers.builtin.eastmoney import EastmoneyDirectProvider
from app.providers.builtin.intraday_ticks import parse_eastmoney_ticks, parse_tencent_ticks
from app.providers.builtin.tencent import TencentQuoteProvider
from app.providers.router import DataRouter
from app.schemas.market import GetIntradayTicksResponse
from app.storage.cache import MemoryTTLCache
from app.tools.price_queries import query_intraday_ticks

SYMBOL = "920208.BJ"
BLOCK = "785/15:30:02/9.50/0.00/7000/6559000/S"


def tencent(*rows, day="20261231"):
    return {"code": 0, "data": {"date": day, "data": list(rows)}}


def eastmoney(code="920208", market_id=0, lots=7000):
    return {"rc": 0, "data": {"c": code, "m": market_id, "data": [
        {"t": 153002, "p": 9500, "v": lots, "bs": 1},
    ]}}


def response(payload):
    return httpx.Response(200, request=httpx.Request("GET", "https://example.test"), json=payload)


@pytest.fixture
async def feed(freeze_market_clock, monkeypatch):
    freeze_market_clock(datetime(2026, 12, 31, 16, tzinfo=CN_TZ))
    plugins = PluginManager()
    primary, fallback = TencentQuoteProvider(), EastmoneyDirectProvider()
    for provider in (primary, fallback):
        monkeypatch.setattr(provider._client, "get", AsyncMock(side_effect=AssertionError("意外请求")))
        plugins.register(PluginDescriptor(
            plugin_id=provider.provider_id, name=provider.provider_id,
            category=PluginCategory.PROVIDER, instance=provider,
        ))
    router = DataRouter(plugins)
    c = SimpleNamespace(
        cache=MemoryTTLCache(), data_router=router,
        universe_engine=MarketUniverseEngine.__new__(MarketUniverseEngine),
    )
    monkeypatch.setattr(market, "get_container", lambda: c)
    try:
        yield c, primary._client.get, fallback._client.get
    finally:
        await router.close_all()


async def test_reported_amount_latest_first_and_curve_uses_same_window(feed):
    c, primary, fallback = feed
    primary.side_effect = [response(tencent(
        BLOCK, "784/15:00:02/9.50/0.00/5000/4750000/B",
        "783/15:00:02/9.50/0.00/5/4750/B", "782/14:58:55/9.50/0.00/2106/2000700/M",
    ))]
    c.universe_engine._seal_history = {"2026-12-30": {SYMBOL: [{"time": "14:55"}]}}
    data = GetIntradayTicksResponse.model_validate(await market.get_intraday_ticks(SYMBOL, 100))
    assert data.trade_date == "2026-12-31" and data.source == "tencent"
    assert data.data_status == "reported" and data.seal_history == []
    assert "仅标记盘后时段" in data.note and "未披露交易方式" in data.note
    assert data.items[0].is_after_hours and data.items[0].is_super_large
    assert not data.items[1].is_after_hours and data.items[-1].side == "N"
    assert data.large_sell_amount == 6_559_000
    assert data.large_buy_amount == 4_750_000
    assert data.large_net_amount == -1_809_000
    assert "第一条最新" in data.note and "时间正序" in data.note
    assert [p.time for p in data.large_flow_curve] == [t.time for t in reversed(data.items)]
    assert [p.cum_net_wan for p in data.large_flow_curve] == [0, 0, 475, -180.9]
    assert primary.call_args.kwargs["params"] == {"code": "bj920208", "direction": 1, "limit": 100}
    assert primary.call_args.args[0].endswith("/getMingxiV2")
    point = {"time": "15:00", "price": 9.5, "seal_amount": 0, "is_sealed": False}
    c.universe_engine._seal_history = {"2026-12-31": {SYMBOL: [point]}}
    assert (await market.get_intraday_ticks(SYMBOL, 100))["seal_history"] == [point]
    primary.assert_awaited_once()
    fallback.assert_not_awaited()


def test_odd_lot_and_fractional_lots_preserve_source_precision():
    tick = parse_tencent_ticks("003018.SZ", tencent("1/15:05:00/24.42/0.00/0/488/S"), 10).items[0]
    assert tick.volume_lots == 0 and tick.amount == 488
    stock = normalize_symbol("688981.SH")
    for raw, expected in [(3.0, 3), (143.579997, 143.58)]:
        tape = parse_eastmoney_ticks(stock, eastmoney("688981", 1, raw), 10)
        assert tape.trade_date is None and tape.items[0].volume_lots == expected
        assert tape.items[0].amount is None and tape.items[0].is_large is None


@pytest.mark.parametrize("payload", [
    tencent(BLOCK, day="20261230"), tencent(BLOCK, BLOCK),
    tencent(BLOCK, BLOCK.replace("785/", "783/")), tencent(BLOCK.replace("9.50", "nan")),
    tencent(BLOCK.replace("6559000", "0")), tencent(BLOCK.replace("15:30:02", "25:01:01")),
    tencent(BLOCK.replace("15:30:02", "14:00:01"), BLOCK.replace("785/", "784/")),
    {"code": False}, tencent(BLOCK, day="2026-W53-4"),
])
async def test_bad_primary_falls_back_without_inventing_day_or_net_and_recovers(feed, payload):
    c, primary, fallback = feed
    primary.side_effect = [response(payload), response(tencent(BLOCK))]
    fallback.side_effect = [response(eastmoney())]
    result = await query_intraday_ticks(c, SYMBOL)
    assert result["source"] == "eastmoney" and result["data_status"] == "price_volume_only"
    assert result["trade_date"] is None and result["items"][0]["amount"] is None
    assert "仅标记盘后时段" in result["note"] and "未披露交易方式" in result["note"]
    assert "无法由末价和手数推算成交额" in result["note"]
    assert result["large_net_amount"] is result["large_buy_amount"] is result["large_sell_amount"] is None
    assert not result["large_flow_curve"]
    assert (await query_intraday_ticks(c, SYMBOL))["data_status"] == "reported"
    fallback.assert_awaited_once()


@pytest.mark.parametrize("payload", [
    eastmoney("920209"), eastmoney(market_id=1), eastmoney(lots=False), eastmoney(lots=-0.001),
    dict(eastmoney(), rc=False),
])
def test_fallback_rejects_wrong_instrument_or_bad_numbers(payload):
    with pytest.raises(ValueError):
        parse_eastmoney_ticks(normalize_symbol(SYMBOL), payload, 10)


async def test_cache_rolls_to_new_day_and_distinguishes_no_trades_from_failure(feed, freeze_market_clock):
    c, primary, fallback = feed
    freeze_market_clock(datetime(2026, 12, 30, 16, tzinfo=CN_TZ))
    primary.side_effect = [response(tencent(BLOCK, day="20261230")), response(tencent()), httpx.ReadTimeout("源超时")]
    fallback.side_effect = [httpx.ReadTimeout("备源超时")]
    assert (await query_intraday_ticks(c, SYMBOL))["data_status"] == "reported"
    freeze_market_clock(datetime(2026, 12, 31, 10, tzinfo=CN_TZ))
    empty = await query_intraday_ticks(c, SYMBOL)
    assert empty["data_status"] == "empty" and empty["trade_date"] == "2026-12-31"
    assert empty["items"] == [] and empty["large_net_amount"] is None
    unavailable = await query_intraday_ticks(c, "000001.SZ")
    assert unavailable["data_status"] == "unavailable" and unavailable["large_net_amount"] is None
    for index in ("399102", "000001.SH", "899050.BJ"):
        assert (await query_intraday_ticks(c, index))["data_status"] == "unsupported"
    assert primary.await_count == 3 and fallback.await_count == 1
