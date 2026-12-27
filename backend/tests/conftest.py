"""Shared test fixtures for a consistent market clock."""

from datetime import datetime

import pytest

from app.core import calendar
from app.engines import (
    market_sync,
    short_term_anomaly,
    short_term_auction,
    short_term_capital,
    short_term_journal,
    short_term_premarket,
    short_term_review,
)


@pytest.fixture
def freeze_market_clock(monkeypatch):
    """Align all market-session checks without touching the system clock."""
    current: datetime

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return current.astimezone().replace(tzinfo=None)
            return current.astimezone(tz)

    def freeze(at: datetime) -> None:
        nonlocal current
        if at.utcoffset() is None:
            raise ValueError("The market test time must include a time zone")
        current = at
        for module in (calendar, market_sync, short_term_auction, short_term_anomaly, short_term_capital, short_term_journal, short_term_premarket, short_term_review):
            monkeypatch.setattr(module, "datetime", FrozenDateTime)

    return freeze
