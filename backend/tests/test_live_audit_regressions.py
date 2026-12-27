"""真实页面审查中发现的行情精度与首屏等待回归。"""

import asyncio
from types import SimpleNamespace

import pytest

from app.core.plugin_manager import PluginManager
from app.providers.builtin.fuyao_common import _parse_snapshot_payload
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.tools.security_search import query_core_indices


def _quotes():
    return _parse_snapshot_payload(
        {"timestamp": 1798279200000, "items": [
            {"thscode": "000001.SH", "last_price": 3557.74, "prev_price": 3583.72,
             "price_change": -25.99, "price_change_ratio_pct": -0.73},
            {"thscode": "399001.SZ", "last_price": 12345.0},
        ]},
        source="fuyao", asset_kind="index",
    )


def test_index_precision_and_weekend_timestamp():
    quotes = DataRouter(PluginManager())._enrich_and_cache_quotes(_quotes())
    assert len(quotes) == 1
    quote = quotes[0]
    assert quote.change == -25.98
    assert quote.pct_chg == -0.72
    assert quote.exchange_timestamp is None
    assert quote.updated_at.isoformat().startswith("2026-12-25T15:00")


@pytest.mark.asyncio
async def test_sparkline_fetch_does_not_block_index_prices():
    gate = asyncio.Event()

    async def spot(symbols, *, require_orderbook=False):
        if require_orderbook:
            assert "000001.SH" not in symbols
            return [_quotes()[0].model_copy(update={"symbol": "000922.SH", "source": "tencent"})], "tencent"
        return _quotes(), "fuyao"

    async def bars(*args, **kwargs):
        await gate.wait()
        return [{"close": p} for p in (3556, 3557, 3557.74)], "fuyao"

    container = SimpleNamespace(
        cache=MemoryTTLCache(),
        data_router=SimpleNamespace(fetch_spot_quotes=spot, fetch_period_bars=bars),
    )
    first = await asyncio.wait_for(query_core_indices(container), timeout=1)
    gate.set()
    assert [row["symbol"] for row in first["items"]] == ["000001.SH", "000922.SH"]
    assert first["quotes_pending"]
    assert first["sparklines_pending"]
    assert first["items"][0]["price"] == 3557.74
    second = await query_core_indices(container)
    assert not second["sparklines_pending"]
    assert second["items"][0]["sparkline"] == [3556, 3557, 3557.74]
