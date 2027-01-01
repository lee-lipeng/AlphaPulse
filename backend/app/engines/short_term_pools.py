"""将全市场行情与已有涨停、炸板、跌停池按证券代码对齐。"""

from __future__ import annotations

from typing import Any, NamedTuple

from app.core.calendar import CN_TZ
from app.core.symbol import (
    MarketBoard,
    calc_limit_prices,
    get_limit_pct,
    normalize_symbol,
    normalize_theme_name,
)
from app.providers.base import QuoteSnapshot

from .short_term_common import UNIVERSE_THEME_MAP

type Pool = list[dict[str, Any]]

# 仅用于 A 股，以小于半个报价单位的容差吸收浮点误差，避免把差一分钱算作触板。
PRICE_TOLERANCE = 0.004


class LimitState(NamedTuple):
    limit_up: bool
    limit_down: bool
    broken: bool


def limit_state(q: QuoteSnapshot) -> LimitState:
    """首页和情绪页共享触板口径。有盘口量时须单边封单，另一侧没有可成交报价。"""
    stamp = q.exchange_timestamp
    day = stamp.astimezone(CN_TZ).date() if stamp and stamp.tzinfo else None
    upper, lower = calc_limit_prices(q.prev_close, q.symbol, q.name, trade_date=day)
    at_upper = upper > 0 and q.price >= upper - PRICE_TOLERANCE and q.pct_chg > 0
    at_lower = lower > 0 and q.price <= lower + PRICE_TOLERANCE and q.pct_chg < 0
    if (at_upper or at_lower) and (
        any(lv.volume_lots > 0 for lv in q.bids) or any(lv.volume_lots > 0 for lv in q.asks)
    ):
        bid = q.bids[0] if q.bids else None
        ask = q.asks[0] if q.asks else None
        if at_upper:
            at_upper = bool(bid and bid.volume_lots > 0) and not (
                ask and ask.volume_lots > 0 and ask.price <= upper
            )
        if at_lower:
            at_lower = bool(ask and ask.volume_lots > 0) and not (
                bid and bid.volume_lots > 0 and bid.price >= lower
            )
    broken = not at_upper and upper > 0 and q.high >= upper - PRICE_TOLERANCE
    return LimitState(at_upper, at_lower, broken)


def supplement_pools(
    prev_day_lu_map: dict[str, dict[str, Any]],
    stock_quotes: list[QuoteSnapshot],
    ind_map: dict[str, str],
    limit_up_pool: Pool,
    broken_pool: Pool,
    limit_down_pool: Pool,
    *,
    bse_only: bool,
    supplement_st: bool = False,
) -> None:
    """保留专题池的首封时间和开板次数，缺少北交所或 ST 时按行情补全。"""
    up_seen, broken_seen, down_seen = (
        {row["symbol"] for row in pool} for pool in (limit_up_pool, broken_pool, limit_down_pool)
    )
    for q in stock_quotes:
        if q.volume <= 0 or q.prev_close <= 0:
            continue
        bse = normalize_symbol(q.symbol).board == MarketBoard.BSE
        if bse_only and not bse and not (supplement_st and "ST" in q.name.upper()):
            continue
        up, down, broken = limit_state(q)
        if not (up or down or broken):
            continue
        theme = ind_map.get(q.symbol) or ("北交所" if bse else "A股标的")
        item = {
            "symbol": q.symbol,
            "name": q.name,
            "theme": normalize_theme_name(theme),
            "price": q.price,
            "pct_chg": q.pct_chg,
            "turnover_rate": q.turnover_rate or 0.0,
            "amount": q.amount,
            "circ_mv": q.circ_mv,
            "first_seal_time": "",
            "broken_count": 0,
        }
        if up and q.symbol not in up_seen:
            previous = prev_day_lu_map.get(q.symbol)
            item.update(
                continuous_boards=previous["continuous_boards"] + 1 if previous else 1,
                first_seal_time="盘中封板",
                last_seal_time="盘中封板",
                seal_amount=round(q.bids[0].price * q.bids[0].volume_lots * 100.0, 2)
                if q.bids
                else 0.0,
            )
            limit_up_pool.append(item)
            up_seen.add(q.symbol)
        if broken or down:
            high_pct = (
                round((q.high - q.prev_close) / q.prev_close * 100.0, 2)
                if q.high > 0
                else q.pct_chg
            )
            item["pullback_pct"] = round(max(0.0, high_pct - q.pct_chg), 2)
            if broken and q.symbol not in broken_seen and q.symbol not in up_seen:
                broken_pool.append({**item, "high_pct": high_pct, "broken_count": 1})
                broken_seen.add(q.symbol)
            if down and q.symbol not in down_seen:
                limit_down_pool.append(item)
                down_seen.add(q.symbol)
    if not bse_only:
        limit_up_pool.sort(
            key=lambda x: (x["continuous_boards"], x["seal_amount"], x["amount"]), reverse=True
        )
        broken_pool.sort(key=lambda x: x.get("pullback_pct") or 0, reverse=True)
        limit_down_pool.sort(key=lambda x: x.get("amount") or 0, reverse=True)


def hydrate_pool(
    pool: Pool,
    fallback_theme: str,
    quote_map: dict[str, QuoteSnapshot],
    ind_map: dict[str, str],
    *,
    is_limit_up: bool = False,
) -> None:
    for item in pool:
        sym = item["symbol"]
        live_q = quote_map.get(sym)
        if live_q is not None:
            if not item.get("name") or item["name"] == sym:
                item["name"] = live_q.name or sym
            if float(item.get("price") or 0.0) <= 0 and live_q.price > 0:
                item["price"] = live_q.price
            if float(item.get("turnover_rate") or 0.0) <= 0 and live_q.turnover_rate:
                item["turnover_rate"] = round(float(live_q.turnover_rate), 2)
            if float(item.get("amount") or 0.0) <= 0 and live_q.amount > 0:
                item["amount"] = live_q.amount
            if live_q.circ_mv is not None:
                item["circ_mv"] = live_q.circ_mv
        raw_pct = float(item.get("pct_chg") or 0.0)
        if raw_pct <= -50.0 or (is_limit_up and raw_pct <= 0.0):
            repaired_pct: float | None = None
            if (
                live_q is not None
                and -40.0 < live_q.pct_chg < 40.0
                and (not is_limit_up or live_q.pct_chg > 0)
            ):
                repaired_pct = round(float(live_q.pct_chg), 2)
            elif (
                live_q is not None and float(item.get("price") or 0.0) > 0 and live_q.prev_close > 0
            ):
                calc_pct = (float(item["price"]) - live_q.prev_close) / live_q.prev_close * 100.0
                if -40.0 < calc_pct < 40.0 and (not is_limit_up or calc_pct > 0):
                    repaired_pct = round(calc_pct, 2)
            if repaired_pct is not None:
                item["pct_chg"] = repaired_pct
            elif is_limit_up:
                item["pct_chg"] = round(get_limit_pct(sym, str(item.get("name") or "")) * 100.0, 2)
            elif raw_pct <= -50.0:
                item["pct_chg"] = 0.0
        raw_theme = normalize_theme_name(str(item.get("theme") or "").strip())
        if (
            not raw_theme
            or raw_theme.startswith("开板")
            or raw_theme.startswith("首封")
            or raw_theme in ("炸板股", "跌停股", "涨停标的")
        ):
            item["theme"] = normalize_theme_name(
                ind_map.get(sym) or UNIVERSE_THEME_MAP.get(sym) or fallback_theme
            )
        else:
            item["theme"] = raw_theme


def is_st_item(item: dict[str, Any]) -> bool:
    return "ST" in str(item.get("name") or "").upper()


def previous_limit_pool(
    official: Pool,
    archive: dict[str, dict[str, Any]],
    quote_map: dict[str, QuoteSnapshot],
    ind_map: dict[str, str],
    exclude_st: bool,
) -> tuple[Pool, dict[int, set[str]]]:
    """昨日晋级基数含停牌股。只有具备有效昨收的个股才用实时行情重建溢价。"""
    levels: dict[int, set[str]] = {}
    if official:
        rows = [dict(row) for row in official if not exclude_st or not is_st_item(row)]
        hydrate_pool(rows, "昨涨停", quote_map, ind_map)
        for row in rows:
            levels.setdefault(int(row.get("prev_boards") or 1), set()).add(row["symbol"])
        return rows, levels

    prev_zt_pool: Pool = []
    for sym, rec in archive.items():
        if exclude_st and is_st_item(rec):
            continue
        b_cnt = int(rec["continuous_boards"] or 1)
        levels.setdefault(b_cnt, set()).add(sym)
        live_q = quote_map.get(sym)
        if live_q and live_q.prev_close > 0:
            open_prem = (
                round((live_q.open - live_q.prev_close) / live_q.prev_close * 100.0, 2)
                if live_q.open > 0
                else 0.0
            )
            prev_zt_pool.append(
                {
                    "symbol": sym,
                    "name": live_q.name or rec["name"],
                    "theme": rec["theme"] or ind_map.get(sym, "昨涨停"),
                    "open_premium_pct": open_prem,
                    "current_pct": live_q.pct_chg,
                    "price": live_q.price,
                    "amount": live_q.amount,
                    "prev_boards": b_cnt,
                }
            )
    prev_zt_pool.sort(key=lambda x: x["current_pct"], reverse=True)
    return prev_zt_pool, levels
