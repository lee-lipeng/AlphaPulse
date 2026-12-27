"""验证 APScheduler 登记的回调，不启动网络或盘后定时器。"""

from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.container import AppContainer
from app.core.calendar import CN_TZ, trading_calendar
from app.engines.auto_sync import latest_closed_trading_day


@pytest.mark.asyncio
async def test_schedule_refreshes_review_and_respects_market_auto_sync_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(trading_calendar, "is_trading_day", lambda: True)
    scheduler = Mock()
    auto_sync = SimpleNamespace(run_catchup_cycle=AsyncMock())
    market_sync = SimpleNamespace(sync_security_directory=AsyncMock(), hydrate_lake_batch=AsyncMock())
    automation = SimpleNamespace(**{
        name: AsyncMock() for name in [
            "run_auction_tick_capture", "run_personal_brief", "run_auction_brief",
            "run_intraday_alerts", "run_watchlist_price_alerts", "run_daily_review_push",
        ]
    })
    review = SimpleNamespace(get_daily_review=AsyncMock())
    container = SimpleNamespace(
        _parse_hhmm=AppContainer._parse_hhmm,
        scheduler=scheduler,
        settings=SimpleNamespace(auto_sync_enabled=False, env="production"),
        auto_sync=auto_sync,
        market_sync=market_sync,
        automation_engine=automation,
        short_term_engine=review,
        intraday_strategy_engine=SimpleNamespace(record_tail_t1_signals=AsyncMock()),
    )
    AppContainer._configure_scheduler(container)
    scheduled = {call.kwargs["id"]: call for call in scheduler.add_job.call_args_list}

    await scheduled["daily_eod_full_market_lake_sync"].args[0]()
    await scheduled["background_lake_history_hydrator"].args[0]()
    auto_sync.run_catchup_cycle.assert_not_awaited()
    market_sync.hydrate_lake_batch.assert_not_awaited()

    container.settings.auto_sync_enabled = True
    await scheduled["daily_eod_full_market_lake_sync"].args[0]()
    await scheduled["background_lake_history_hydrator"].args[0]()
    auto_sync.run_catchup_cycle.assert_awaited_once_with(force=False, reason="eod_1535")
    market_sync.hydrate_lake_batch.assert_awaited_once_with(batch_size=60)

    await scheduled["daily_review_post_lhb_sync"].args[0]()
    review.get_daily_review.assert_awaited_once_with(force_refresh=True)

    price_alert_job = scheduled["auto_watchlist_price_alerts_poll"]
    assert price_alert_job.kwargs["seconds"] == 15
    assert price_alert_job.args[0] is automation.run_watchlist_price_alerts
    assert scheduled["auto_intraday_alerts_poll"].kwargs["kwargs"] == {"include_price_alerts": False}


def test_lake_cutoff_accounts_for_post_close_fixed_price_trading() -> None:
    assert latest_closed_trading_day(datetime(2026, 12, 14, 15, 29, tzinfo=CN_TZ)) == date(2026, 12, 11)
    assert latest_closed_trading_day(datetime(2026, 12, 14, 15, 30, tzinfo=CN_TZ)) == date(2026, 12, 14)
    assert latest_closed_trading_day(datetime(2026, 12, 13, 14, 0, tzinfo=CN_TZ)) == date(2026, 12, 11)


@pytest.mark.asyncio
async def test_ws_resting_session_only_fetches_missing_quotes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from app.api import ws
    from app.core.calendar import MarketSession
    from app.providers.base import QuoteSnapshot

    reference = datetime(2026, 12, 14, 12, 30, tzinfo=CN_TZ)

    class LunchClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return reference

    monkeypatch.setattr(ws, "datetime", LunchClock)
    fetch = AsyncMock(side_effect=lambda symbols, *, require_orderbook: (
        [
            QuoteSnapshot(
                symbol=s, name=s, price=3, prev_close=2,
                exchange_timestamp=reference.replace(hour=11),
            )
            for s in symbols
        ],
        "fixture",
    ))
    monkeypatch.setattr(ws, "get_container", lambda: SimpleNamespace(
        data_router=SimpleNamespace(fetch_spot_quotes=fetch),
    ))
    monkeypatch.setattr(ws.trading_calendar, "get_session", lambda *_: MarketSession.LUNCH_BREAK)
    monkeypatch.setattr(ws.trading_calendar, "is_market_live", lambda *_: False)
    hub = ws.MarketBroadcastHub()
    monkeypatch.setattr(hub, "_bus_subscribed", True)
    cid, sub = await hub.register(Mock())
    try:
        await asyncio.wait_for(sub.queue.get(), 1)
        assert fetch.await_count == 1
        await hub.update_symbols(cid, ["000001.SH"])
        assert not (await asyncio.wait_for(sub.queue.get(), 1))["is_live"]
        assert fetch.await_count == 1
        await hub.update_symbols(cid, ["688981.SH"])
        assert (await asyncio.wait_for(sub.queue.get(), 1))["items"][0]["symbol"] == "688981.SH"
        fetch.assert_awaited_with(["688981.SH"], require_orderbook=True)
        assert fetch.await_count == 2
    finally:
        await hub.unregister(cid)


def test_quote_frame_includes_orderbook_and_session_changes() -> None:
    from app.api.ws import _ClientSub

    sub = _ClientSub(Mock(), symbols=["A"])
    quotes = {"A": {"symbol": "A", "price": 2, "bids": [{"volume_lots": 10}]}}
    assert sub.quote_frame(quotes, "morning", True, "qa")["incremental"] is False
    quotes["A"]["updated_at"] = "10:05"
    assert sub.quote_frame(quotes, "morning", True, "qa") is None
    quotes["A"]["bids"] = [{"volume_lots": 11}]
    assert sub.quote_frame(quotes, "morning", True, "qa")["items"] == [quotes["A"]]
    assert sub.quote_frame(quotes, "lunch", False, "qa")["is_live"] is False


def test_browser_market_socket_authentication(monkeypatch: pytest.MonkeyPatch) -> None:
    import base64

    from fastapi import FastAPI, WebSocketDisconnect
    from fastapi.testclient import TestClient

    from app.api import ws

    app = FastAPI()
    app.include_router(ws.router)
    settings = SimpleNamespace(external_api_key="test/key+", cors_origins=["http://localhost"])
    monkeypatch.setattr(ws, "get_container", lambda: SimpleNamespace(settings=settings))
    hub = ws.MarketBroadcastHub()
    monkeypatch.setattr(ws, "ws_hub", hub)
    monkeypatch.setattr(hub, "_bus_subscribed", True)
    monkeypatch.setattr(hub, "_poll_loop", AsyncMock())
    token = base64.urlsafe_b64encode(settings.external_api_key.encode()).decode().rstrip("=")
    with TestClient(app) as client:
        for value in ["auth.bad", "auth.!", "auth."]:
            with pytest.raises(WebSocketDisconnect), client.websocket_connect(
                "/ws/market", subprotocols=["alphapulse", value]
            ):
                pytest.fail("无效凭证不应建立连接")
        with client.websocket_connect("/ws/market", subprotocols=["alphapulse", "auth." + token]) as socket:
            assert socket.accepted_subprotocol == "alphapulse"
            socket.send_json({"action": "ping"})
            assert socket.receive_json() == {"type": "pong"}
