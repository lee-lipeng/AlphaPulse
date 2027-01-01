"""按日期、代码、交易口径和披露精度核验盘后数据。"""

from __future__ import annotations

import math
from datetime import date

from loguru import logger

from app.core.calendar import CN_TZ
from app.core.symbol import daily_turnover_final_time
from app.providers.base import QuoteSnapshot, Turnover, TurnoverRecord


def _quote_records(q: QuoteSnapshot, day: date) -> list[TurnoverRecord]:
    records = []
    if (
        q.turnover_scope and q.volume_step and q.amount_step and q.source
        and math.isfinite(q.volume) and math.isfinite(q.amount)
        and q.volume >= 0 and q.amount >= 0 and (q.volume == 0) == (q.amount == 0)
    ):
        records.append(TurnoverRecord(
            symbol=q.symbol, trade_date=day, close=q.price, source=q.source,
            segment="daily_total" if q.turnover_scope == "daily_total" else "auction",
            volume=q.volume, volume_step=q.volume_step, amount=q.amount, amount_step=q.amount_step,
        ))
    if q.after_hours and q.turnover_scope == "auction_only":
        records.append(TurnoverRecord(
            symbol=q.symbol, trade_date=day, close=q.price, segment="after_hours", **q.after_hours.model_dump(),
        ))
    return records


def _matches(a: Turnover, b: Turnover) -> bool:
    return (
        abs(a.volume - b.volume) <= max(a.volume_step, b.volume_step) / 2
        and abs(a.amount - b.amount) <= max(a.amount_step, b.amount_step) / 2 + 1e-6
    )


def _can_refine(q: QuoteSnapshot, ref: QuoteSnapshot, day: date) -> bool:
    if q.turnover_scope != ref.turnover_scope or any(
        getattr(q, k) != getattr(ref, k) for k in ("open", "high", "low", "price", "prev_close")
    ):
        return False
    # 独立核对源只提供计量精度。主行情仍须通过完整的收盘时间检查。
    if ref.turnover_scope == "auction_only":
        return ref.has_closing_price_for(day)
    stamp = ref.turnover_published_at
    if not stamp or not stamp.tzinfo:
        return False
    local = stamp.astimezone(CN_TZ)
    return local.date() == day and local.time() >= daily_turnover_final_time(q.symbol, day)


def _consistent(total: TurnoverRecord, known: list[TurnoverRecord]) -> bool:
    # 深交所日报以百股、百元展示，逐笔披露的精度误差还会累积。只校验，不反推缺项。
    for value in ("volume", "amount"):
        components = sum(getattr(r, value) for r in known)
        step = value + "_step"
        slack = getattr(total, step) + sum(getattr(r, step) * r.records for r in known)
        if getattr(total, value) + slack < components:
            return False
        if len(known) == 3 and getattr(total, value) - slack > components:
            return False
    return True


def merge_turnovers(
    quotes: list[QuoteSnapshot], day: date, precise: list[QuoteSnapshot], disclosures: list[TurnoverRecord],
) -> list[TurnoverRecord]:
    """交易方式分别保存，沪市没有独立总额时不拼凑，北交所总额不再累加大宗。"""
    originals = {q.symbol: q for q in quotes if q.is_final_for(day) and math.isfinite(q.price) and q.price > 0}
    items = {(r.symbol, r.segment): r for q in originals.values() for r in _quote_records(q, day)}
    for q in precise:
        original = originals.get(q.symbol)
        if not original or not _can_refine(original, q, day):
            continue
        for r in _quote_records(q, day):
            key = r.symbol, r.segment
            previous = items.get(key)
            if previous is None:
                if r.segment == "after_hours" and q.is_final_for(day):
                    items[key] = r
            elif (
                r.volume_step <= previous.volume_step and r.amount_step <= previous.amount_step
                and _matches(r, previous)
            ):
                items[key] = r

    for r in sorted(disclosures, key=lambda row: row.segment == "daily_total"):
        quote = originals.get(r.symbol)
        if not quote or r.trade_date != day or (r.close is not None and r.close != quote.price):
            continue
        if r.segment == "daily_total":
            parts = [items[r.symbol, k] for k in ("auction", "block", "after_hours") if (r.symbol, k) in items]
            if not _consistent(r, parts):
                logger.warning("全天披露与成交分项不符，跳过 {} {}", day, r.symbol)
                continue
        items.setdefault((r.symbol, r.segment), r)
    return list(items.values())
