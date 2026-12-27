"""首页驾驶舱慢请求不应阻塞个人账本。"""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.api.v1 import overview
from app.storage.cache import MemoryTTLCache


@pytest.fixture
def personal_items(monkeypatch):
    for module, name, payload in (
        (overview.watchlist, "list_watchlist", {"items": []}),
        (overview.research, "get_simulated_portfolio", {}),
        (overview.notify, "list_notify_logs", {"items": [], "pagination": {}}),
        (overview.short_term, "list_daily_battle_plan", {"items": [], "count": 0}),
    ):
        monkeypatch.setattr(module, name, AsyncMock(return_value=payload))


@pytest.mark.asyncio
async def test_deferred_deck_keeps_shared_load_alive(monkeypatch, personal_items):
    cache = MemoryTTLCache()
    ready = asyncio.Event()
    deck = {"session": "closed"}

    async def compute():
        await ready.wait()
        return deck

    loader = AsyncMock(side_effect=compute)

    async def fetch():
        return await cache.get_or_swr("deck", loader)

    monkeypatch.setattr(overview.market, "get_command_deck", fetch)
    try:
        result = await asyncio.wait_for(overview.personal_overview(defer_deck=True), 1)
        assert set(result) == {"watchlist", "portfolio", "logs", "plan", "errors"}
        assert not result["errors"]
        ready.set()
        assert await fetch() == deck
        loader.assert_awaited_once()
    finally:
        ready.set()
        await cache.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("deferred", [False, True])
async def test_ready_deck_is_included(monkeypatch, personal_items, deferred):
    deck = {"session": "closed"}
    monkeypatch.setattr(overview.market, "get_command_deck", AsyncMock(return_value=deck))
    result = await overview.personal_overview(defer_deck=deferred)
    assert result["deck"] == deck
    assert not result["errors"]
