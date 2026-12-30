"""Daily fills require independently sourced, unadjusted prices and a session reference.

Adjusted OHLC is *only* a signal series. A reference-price change is not a cash
dividend or a split ratio: without entitlement records we cannot value a holder.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import TYPE_CHECKING, NamedTuple

from app.core.calendar import trading_calendar

if TYPE_CHECKING:
    import polars as pl


class ExecutionBar(NamedTuple):
    open: float
    high: float
    low: float
    close: float
    reference: float
    suspended: bool


def execution_series(frame: pl.DataFrame) -> dict[str, ExecutionBar]:
    """Absent evidence stays absent; factor=1 also describes already-adjusted OHLC."""
    columns = ["raw_open", "raw_high", "raw_low", "raw_close", "raw_reference", "raw_suspended"]
    if not set(columns).issubset(frame.columns):
        return {}
    return {
        str(day): ExecutionBar(op, hi, lo, cl, ref, bool(suspended))
        for day, op, hi, lo, cl, ref, suspended in frame.select("trade_date", *columns)
        .drop_nulls()
        .iter_rows()
    }


def observed_session_timeline(
    observed: set[str],
    benchmark_days: Iterable[str],
    start: str,
    end: str,
) -> list[str]:
    """Merge positive evidence for sessions; do not equate missing data with holidays.

    The built-in recent holiday fallback cannot accurately reconstruct decades of
    historic market closures. A dated benchmark or exact exchange calendar can
    prove a session even when every selected symbol has a common data hole.
    """
    known = (
        observed
        | set(benchmark_days)
        | {
            d.isoformat()
            for d in trading_calendar.known_trade_days(
                date.fromisoformat(start), date.fromisoformat(end)
            )
        }
    )
    return sorted(day for day in known if start <= day <= end)


def first_unconfirmed_session(previous: str, following: str) -> str | None:
    """A gap may be a data hole or a closure; only positively known closures may be skipped."""
    day = date.fromisoformat(previous) + timedelta(days=1)
    end = date.fromisoformat(following)
    while day < end:
        if not trading_calendar.known_closed_day(day):
            return day.isoformat()
        day += timedelta(days=1)
    return None
