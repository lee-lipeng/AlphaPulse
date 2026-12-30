"""交易所上市区间：没有证据的代码兼容离线目录，但不宣称仍在上市。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.storage.models import SecurityListingPeriod as Period


@dataclass(frozen=True)
class ListingFact:
    symbol: str
    listed_on: date
    ended_on: date | None
    observed_on: date
    source: str


def eligible_clause(symbol, day: date):
    """最新一次上市优先，退市日不含；从未覆盖的标的维持原行为。"""
    latest = (
        select(Period.ended_on.is_(None) | (Period.ended_on > day))
        .where(Period.symbol == symbol, Period.listed_on <= day)
        .order_by(Period.listed_on.desc())
        .limit(1)
        .correlate_except(Period)
        .scalar_subquery()
    )
    known = exists(select(1).where(Period.symbol == symbol).correlate_except(Period))
    return func.coalesce(latest, ~known)


async def load_periods(sess: AsyncSession, symbols: Sequence[str]) -> dict[str, list[ListingFact]]:
    result: dict[str, list[ListingFact]] = {}
    for i in range(0, len(symbols), 500):
        rows = (
            await sess.scalars(
                select(Period)
                .where(Period.symbol.in_(symbols[i : i + 500]))
                .order_by(Period.listed_on.desc())
            )
        ).all()
        for row in rows:
            fact = ListingFact(row.symbol, row.listed_on, row.ended_on, row.observed_on, row.source)
            result.setdefault(row.symbol, []).append(fact)
    return result


INACTIVE_STATES = frozenset({"delisted", "before_known_listing"})


def listing_state(periods: Sequence[ListingFact], day: date) -> str:
    if not periods:
        return "unknown"
    for p in periods:  # newest admission first
        if p.listed_on <= day:
            if p.ended_on is not None and p.ended_on <= day:
                return "delisted"
            return "listed" if p.ended_on is not None or day <= p.observed_on else "unknown"
    return "before_known_listing"


async def merge_periods(sess: AsyncSession, facts: Sequence[ListingFact]) -> None:
    if not facts:
        return
    rows = (await sess.scalars(select(Period))).all()
    known = {(r.symbol, r.listed_on): r for r in rows}
    for f in facts:
        key = (f.symbol, f.listed_on)
        row = known.get(key)
        if row is None:
            row = Period(
                symbol=f.symbol,
                listed_on=f.listed_on,
                ended_on=f.ended_on,
                observed_on=f.observed_on,
                source=f.source,
            )
            known[key] = row
            sess.add(row)
            continue
        if row.ended_on is not None and f.ended_on is None:
            continue  # “在市”行不能撤销同一上市区间已有的终止证据。
        new_terminal = f.ended_on is not None and row.ended_on is None
        if new_terminal or f.observed_on >= row.observed_on:
            row.ended_on, row.source = f.ended_on, f.source
            row.observed_on = max(f.observed_on, row.observed_on)


def restrict_history(frame, periods: Sequence[ListingFact]):
    """不使用今日是否退市回删历史。只截取交易所确认的区间，不将同代码两次上市拼成一个持仓。"""
    if not periods or frame.is_empty():
        return frame, None
    import polars as pl

    days = frame.get_column("trade_date").cast(pl.Date)
    newer_start = None
    selected = None
    terminal = None
    for p in periods:
        end = (
            min(p.ended_on, newer_start)
            if p.ended_on and newer_start
            else p.ended_on or newer_start
        )
        mask = days >= p.listed_on
        if end is not None:
            mask &= days < end
        if mask.any():
            if selected is not None:
                raise ValueError(f"{p.symbol} 该窗口含多个上市阶段，无法验证跨期持仓或连续指标。")
            selected = frame if mask.all() else frame.filter(mask)
            terminal = end.isoformat() if end else None
        newer_start = p.listed_on
    return (selected if selected is not None else frame.head(0)), terminal


def current_episode(frame, periods: Sequence[ListingFact], day: date):
    """选股器只用当期上市后的指标历史，不能用旧上市阶段的 K 线为新阶段预热。"""
    if not periods or frame.is_empty():
        return frame
    if listing_state(periods, day) in INACTIVE_STATES:
        return frame.head(0)
    period = next(p for p in periods if p.listed_on <= day)
    if str(frame["trade_date"][0])[:10] >= period.listed_on.isoformat():
        return frame  # 正常有序单阶段行情的快路径
    import polars as pl

    return frame.filter(pl.col("trade_date").cast(pl.Date) >= period.listed_on)
