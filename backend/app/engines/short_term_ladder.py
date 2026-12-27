"""短线情绪的板型、晋级率和题材矩阵计算。输入为同一交易日、同一筛选口径的股票池。"""

import math
from collections import Counter
from typing import Any

from app.core.symbol import calc_limit_prices
from app.engines.trade_advisor import classify_theme_lifecycle
from app.providers.base import QuoteSnapshot

from .short_term_pools import Pool


def classify_board(item: dict[str, Any], quote: QuoteSnapshot | None) -> str:
    """优先依据实时开盘与最低价区分一字板和 T 字板，缺行情时只采用已知开板次数与首封时刻。"""
    breaks = int(item.get("broken_count") or 0)
    first_seal = str(item.get("first_seal_time") or "").strip()
    has_quote = quote is not None and quote.prev_close > 0
    if has_quote:
        limit, _ = calc_limit_prices(
            quote.prev_close, item["symbol"], str(item.get("name") or quote.name)
        )
        tolerance = max(0.01, quote.prev_close * 0.0015)
        if limit > 0 and quote.open >= limit - tolerance:
            if quote.low < limit - tolerance:
                return f"T字回封(开{breaks}次)" if breaks >= 2 else "T字回封"
            if breaks == 0:
                return "一字板"
    if breaks >= 2:
        return f"烂板回封(开{breaks}次)"
    if breaks == 0 and "09:25:00" <= first_seal <= "09:35:00":
        return "秒板"
    if breaks == 1 and has_quote:
        return "换手回封"
    return "换手板"


def build_ladder(
    limit_up_pool: Pool,
    official_limit_up_stats: dict[str, Any] | None,
    prev_k_sets: dict[int, set[str]],
) -> tuple[Pool, int, list[int]]:
    # 若本地尚未积累昨日涨停档案，复用扶摇官方 `limit-up-statistics` 档位晋级率补全参考值
    official_promo_by_level: dict[int, float] = {}
    if isinstance(official_limit_up_stats, dict):
        lvl_map = {"two": 2, "three": 3, "four": 4, "five_plus": 5}
        for pb in official_limit_up_stats.get("page_boards") or []:
            if not isinstance(pb, dict):
                continue
            lvl_num = lvl_map.get(str(pb.get("board_level") or ""))
            p_val = pb.get("promotion_rate")
            if lvl_num is not None and p_val is not None:
                official_promo_by_level[lvl_num] = round(float(p_val) * 100.0, 1)

    # 连板天梯按高度分组与严格集合交集分层晋级率核算（FIX-03）
    ladder_groups: dict[int, list[dict[str, Any]]] = {}
    for item in limit_up_pool:
        b = int(item["continuous_boards"])
        ladder_groups.setdefault(b, []).append(item)

    max_board = max(ladder_groups, default=0)
    ladder: list[dict[str, Any]] = []
    missing_levels: list[int] = []
    for level in range(max_board, 0, -1):
        members = ladder_groups.get(level, [])
        if not members:
            missing_levels.append(level)
        if level >= 2:
            prev_set = prev_k_sets.get(level - 1, set())
            today_set = {m["symbol"] for m in members}
            denom = len(prev_set)
            if denom > 0:
                matched_cnt = len(today_set & prev_set)
                # 若今日连板股票代码在昨池中存在真实交集，严格采用集合交集；防止不同源口径错位导致 >100%
                promo_rate = round(matched_cnt / denom * 100.0, 1)
            else:
                official_key = 5 if level >= 5 else level
                promo_rate = official_promo_by_level.get(official_key, 0.0)
        else:
            denom = 0
            promo_rate = 0.0
        ladder.append(
            {
                "board_level": level,
                "label": f"{level}连板" if level > 1 else "首板",
                "count": len(members),
                "prev_base_count": denom if level >= 2 else None,
                "promotion_rate": promo_rate,
                "stocks": members,
            }
        )
    return ladder, max_board, missing_levels


def theme_lifecycle_summary(
    limit_up_pool: Pool, broken_pool: Pool, limit_down_pool: Pool
) -> tuple[Pool, dict[str, Pool]]:
    # ADVICE-03：聚合当日热门题材生命周期五阶段时钟（供情绪页展示高低切指引）
    th_lu_map: dict[str, list[dict[str, Any]]] = {}
    for item in limit_up_pool:
        th = str(item.get("theme") or "").strip()
        if th and th not in ("A股涨停", "A股标的", "活跃标的"):
            th_lu_map.setdefault(th, []).append(item)
    th_zb_cnt = Counter(str(item.get("theme") or "").strip() for item in broken_pool)
    th_dt_cnt = Counter(str(item.get("theme") or "").strip() for item in limit_down_pool)

    theme_lifecycles: list[dict[str, Any]] = []
    for th, lu_list in sorted(th_lu_map.items(), key=lambda kv: len(kv[1]), reverse=True)[:8]:
        if len(lu_list) < 2:
            continue
        top_b = max((int(x.get("continuous_boards") or 1) for x in lu_list), default=1)
        lu_lead = max(
            lu_list,
            key=lambda x: (
                int(x.get("continuous_boards") or 1),
                float(x.get("seal_amount") or 0.0),
            ),
        )
        lead_seal = float(lu_lead.get("seal_amount") or 0.0)
        lead_amt = max(float(lu_lead.get("amount") or 0.0), 1.0)
        lead_fst = str(lu_lead.get("first_seal_time") or "09:35:00")
        is_lead_locked = (lead_fst <= "09:35:00" and lead_seal >= 1.5e8) or (
            int(lu_lead.get("continuous_boards") or 1) >= 2
            and (lead_seal / lead_amt * 100.0) >= 35.0
        )
        th_heat = round(
            max(
                12.0,
                min(
                    98.0,
                    22.0 * math.log1p(len(lu_list))
                    + min(20.0, top_b * 3.8)
                    + min(14.0, math.log1p(max(0.0, lead_seal) / 2e7) * 3.8),
                ),
            ),
            1,
        )
        lc = classify_theme_lifecycle(
            limit_up_count=len(lu_list),
            max_board=top_b,
            broken_count=th_zb_cnt.get(th, 0),
            limit_down_count=th_dt_cnt.get(th, 0),
            heat_score=th_heat,
            leader_locked=is_lead_locked,
        )
        theme_lifecycles.append(
            {
                "theme": th,
                "limit_up_count": len(lu_list),
                "broken_count": th_zb_cnt.get(th, 0),
                "limit_down_count": th_dt_cnt.get(th, 0),
                "max_board": top_b,
                "leader_name": lu_lead["name"],
                "leader_symbol": lu_lead["symbol"],
                **lc,
            }
        )
    return theme_lifecycles, th_lu_map


def build_theme_height_matrix(
    th_lu_map: dict[str, Pool], max_board: int, rebound_dragons: Pool
) -> dict[str, Any]:
    # 题材 × 连板高度二维天梯矩阵（纵轴：高度层 + 断板反包，横轴：Top 6 强势主线题材）
    top_themes_2d = [
        th
        for th, _ in sorted(
            th_lu_map.items(),
            key=lambda kv: (len(kv[1]), max(int(x.get("continuous_boards") or 1) for x in kv[1])),
            reverse=True,
        )[:6]
    ]
    height_buckets = range(max_board, 1, -1)
    matrix_rows: list[dict[str, Any]] = []
    for b_lvl in height_buckets:
        cells: dict[str, list[dict[str, Any]]] = {}
        for th in top_themes_2d:
            cells[th] = [
                {
                    "symbol": x["symbol"],
                    "name": x["name"],
                    "board_type": x.get("board_type") or "换手板",
                    "first_seal_time": x.get("first_seal_time") or "",
                    "seal_amount": x.get("seal_amount") or 0.0,
                    "n_day_m_board": x.get("n_day_m_board") or f"{b_lvl}板",
                }
                for x in th_lu_map.get(th, [])
                if int(x.get("continuous_boards") or 1) == b_lvl
            ]
        matrix_rows.append({"row_key": f"{b_lvl}b", "label": f"{b_lvl}连板", "cells": cells})
    # 追加「断板反包/N天M板」行与「首板」行
    rebound_cells: dict[str, list[dict[str, Any]]] = {th: [] for th in top_themes_2d}
    for rd in rebound_dragons:
        if rd["theme"] in rebound_cells:
            rebound_cells[rd["theme"]].append(
                {
                    "symbol": rd["symbol"],
                    "name": rd["name"],
                    "board_type": rd["status"],
                    "first_seal_time": "",
                    "seal_amount": 0.0,
                    "n_day_m_board": rd["n_day_m_board"],
                }
            )
    if any(rebound_cells.values()):
        matrix_rows.append({"row_key": "rebound", "label": "反包/N天M板", "cells": rebound_cells})
    first_cells: dict[str, list[dict[str, Any]]] = {}
    for th in top_themes_2d:
        first_cells[th] = [
            {
                "symbol": x["symbol"],
                "name": x["name"],
                "board_type": x.get("board_type") or "首板",
                "first_seal_time": x.get("first_seal_time") or "",
                "seal_amount": x.get("seal_amount") or 0.0,
                "n_day_m_board": x.get("n_day_m_board") or "首板",
            }
            for x in th_lu_map.get(th, [])
            if int(x.get("continuous_boards") or 1) == 1
        ][:6]
    matrix_rows.append({"row_key": "1b", "label": "首板前排", "cells": first_cells})
    return {"themes": top_themes_2d, "rows": matrix_rows}


def build_drawdown_pool(
    stock_quotes: list[QuoteSnapshot],
    limit_down_pool: Pool,
    ind_map: dict[str, str],
    exclude_st: bool,
) -> Pool:
    # 大面与核按钮核查池（日内回撤 >= 10% 或 跌幅 <= -7% 或 天地板/一字跌停）
    big_noodle_pool: list[dict[str, Any]] = []
    ld_sym_set = {x["symbol"] for x in limit_down_pool}
    for q in stock_quotes:
        if exclude_st and "ST" in q.name.upper():
            continue
        if q.price <= 0 or q.prev_close <= 0 or (q.volume <= 0 and q.amount <= 0):
            continue
        dd_hi = (
            round((q.high - q.price) / q.high * 100.0, 2)
            if (q.high > 0 and q.high > q.price)
            else 0.0
        )
        up_l, dn_l = calc_limit_prices(q.prev_close, q.symbol, q.name)
        is_sky_floor = bool(
            up_l > 0 and dn_l > 0 and q.high >= up_l - 0.004 and q.price <= dn_l + 0.004
        )
        is_one_word_ld = bool(
            dn_l > 0
            and q.open <= dn_l + 0.004
            and q.high <= dn_l + 0.004
            and q.price <= dn_l + 0.004
        )
        if dd_hi >= 10.0 or q.pct_chg <= -7.0 or q.symbol in ld_sym_set:
            tag = (
                "天地板"
                if is_sky_floor
                else (
                    "一字跌停"
                    if is_one_word_ld
                    else (
                        "跌停核按钮"
                        if q.symbol in ld_sym_set
                        else ("冲高大面" if dd_hi >= 10.0 else "深水核按钮")
                    )
                )
            )
            big_noodle_pool.append(
                {
                    "symbol": q.symbol,
                    "name": q.name,
                    "theme": ind_map.get(q.symbol) or "A股标的",
                    "price": round(float(q.price), 2),
                    "pct_chg": round(float(q.pct_chg), 2),
                    "drawdown_from_high_pct": dd_hi,
                    "amount": round(float(q.amount), 2),
                    "turnover_rate": round(float(q.turnover_rate or 0.0), 2),
                    "noodle_tag": tag,
                }
            )
    big_noodle_pool.sort(
        key=lambda x: (
            x["noodle_tag"] in ("天地板", "一字跌停"),
            x["drawdown_from_high_pct"],
            -x["pct_chg"],
        ),
        reverse=True,
    )
    return big_noodle_pool[:40]
