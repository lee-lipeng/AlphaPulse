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
