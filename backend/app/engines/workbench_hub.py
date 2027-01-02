"""高价值交易工作台聚合与本土量化引擎（WorkbenchHub）。

提供五大低摩擦、零新增付费数据源的高粘性核心能力：
1. `build_command_deck`：交易时钟自适应主控台聚合（按盘前/竞价/盘中/尾盘/盘后动态切换作战焦点）；
2. `match_history_rhymes`：本地 DuckDB 历史相似 K 线与量价形态向量化检索（纯 NumPy 毫秒级 T+3/5/10 分布扇形）；
3. `get_theme_leaders`：同题材四维身位比价雷达（空间龙头 / 20cm 弹性先锋 / 百亿中军 / 跟风排序）；
4. `adopt_trade_plan`：个股买卖前 3 秒闭环（一键写入自选预警 + 模拟持仓 + 止损规则 + 计划日志）；
5. `get_review_calendar`：月度交易盈亏日历热力图与个人纪律体检 3 条量化洞察；
6. `build_stock_workspace`：个股决策舱单次 BFF 聚合端点（消除 7 路并发重复计算，并注入真实账户本金）。
"""
from __future__ import annotations

import asyncio
import calendar as py_calendar
from collections import defaultdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.core.calendar import trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
from app.core.symbol import (
    CORE_INDICES,
    MarketBoard,
    get_limit_pct,
    normalize_mv_yi,
    normalize_symbol,
)
from app.storage.models import (
    DailyReviewSnapshot,
    PortfolioPosition,
    Security,
    SecurityConcept,
    TradeExecution,
    TradeJournalEntry,
    WatchlistItem,
)
from app.tools.facade import (
    query_kline_with_indicators,
    query_multi_period_resonance,
    query_stock_fundamentals,
    resolve_symbol_or_name,
)

if TYPE_CHECKING:
    from app.container import AppContainer

from .workbench_deck import _build_command_deck_core as _build_command_deck_core
from .workbench_deck import _resolve_deck_mode as _resolve_deck_mode
from .workbench_deck import build_command_deck as build_command_deck
from .workbench_rhymes import _zscore_vec as _zscore_vec
from .workbench_rhymes import match_history_rhymes as match_history_rhymes


async def get_theme_leaders(
    container: AppContainer,
    *,
    concept: str = "",
    symbol: str = "",
    limit: int = 16,
) -> dict[str, Any]:
    """同题材四维身位比价雷达（空间龙头 / 20cm 弹性先锋 / 百亿中军 / 当前标的身位定位）。"""
    clean_concept = concept.strip()
    focus_std = ""
    related_concepts: list[str] = []

    if symbol.strip():
        resolved_sym, _ = await resolve_symbol_or_name(container, symbol.strip())
        focus_std = normalize_symbol(resolved_sym).standard

    async with container.db.read_session() as sess:
        if focus_std:
            c_rows = (
                await sess.execute(
                    select(SecurityConcept.concept_name).where(SecurityConcept.symbol == focus_std)
                )
            ).scalars().all()
            related_concepts = list(dict.fromkeys(str(c) for c in c_rows if c))
            if not clean_concept and related_concepts:
                clean_concept = related_concepts[0]
            if not clean_concept:
                sec = await sess.scalar(select(Security).where(Security.symbol == focus_std))
                if sec and sec.industry:
                    clean_concept = sec.industry

        peer_syms: list[str] = []
        peer_names: dict[str, str] = {}
        if clean_concept:
            c_peers = (
                await sess.execute(
                    select(SecurityConcept.symbol)
                    .where(SecurityConcept.concept_name == clean_concept)
                    .limit(120)
                )
            ).scalars().all()
            peer_syms.extend(str(s) for s in c_peers)
            if len(peer_syms) < 6:
                ind_peers = (
                    await sess.execute(
                        select(Security.symbol, Security.name)
                        .where(Security.current_filter(), Security.industry == clean_concept, Security.is_index.is_(False))
                        .limit(80)
                    )
                ).all()
                for s, nm in ind_peers:
                    peer_syms.append(str(s))
                    peer_names[str(s)] = str(nm or s)
            if peer_syms:
                meta_rows = (
                    await sess.execute(
                        select(Security.symbol, Security.name).where(Security.symbol.in_(peer_syms[:120]))
                    )
                ).all()
                for s, nm in meta_rows:
                    peer_names[str(s)] = str(nm or s)

    if not clean_concept and not symbol.strip():
        clean_concept, peer_syms = await container.sector_linkage_engine.get_leading_sector_members()
    if focus_std and focus_std not in peer_syms:
        peer_syms.insert(0, focus_std)
    peer_syms = list(dict.fromkeys(peer_syms))[:100]

    if not clean_concept or not peer_syms:
        return {
            "concept": clean_concept or "未归属概念",
            "focus_symbol": focus_std,
            "related_concepts": related_concepts,
            "total_peers": 0,
            "up_ratio_pct": 0.0,
            "leader": None,
            "items": [],
        }

    # 优先零开销读取全市场快照内存字典，不足再按需批量拉取实时行情
    quote_map = dict(container.universe_engine.get_latest_quotes_map())
    missing = [s for s in peer_syms if s not in quote_map][:30]
    if missing:
        try:
            fetched, _ = await container.data_router.fetch_spot_quotes(missing)
            for q in fetched:
                quote_map[q.symbol] = q
        except Exception:  # noqa: BLE001
            pass

    items: list[dict[str, Any]] = []
    up_cnt = 0
    for sym in peer_syms:
        q = quote_map.get(sym)
        if q is None or float(getattr(q, "price", 0.0) or 0.0) <= 0:
            continue
        pct = float(getattr(q, "pct_chg", 0.0) or 0.0)
        amt = float(getattr(q, "amount", 0.0) or 0.0)
        mv_yi = normalize_mv_yi(getattr(q, "total_mv", None))
        turn = float(getattr(q, "turnover_rate", 0.0) or 0.0)
        name = str(getattr(q, "name", "") or peer_names.get(sym) or sym)
        if pct > 0:
            up_cnt += 1

        norm = normalize_symbol(sym)
        lim_pct = get_limit_pct(sym, name) * 100.0
        is_zt = pct >= lim_pct - 0.35
        is_20cm = norm.board in (MarketBoard.CHINEXT, MarketBoard.STAR)

        if is_zt:
            role = "涨停前排"
            role_priority = 0
        elif is_20cm and pct >= 7.0:
            role = "20cm 弹性先锋"
            role_priority = 1
        elif (amt >= 15e8 or (mv_yi is not None and mv_yi >= 200.0)) and pct >= 2.0:
            role = "容量中军"
            role_priority = 2
        elif pct >= 3.0:
            role = "前排跟随"
            role_priority = 3
        else:
            role = "后排补涨" if pct >= 0 else "弱势掉队"
            role_priority = 4 if pct >= 0 else 5

        items.append(
            {
                "symbol": sym,
                "name": name,
                "board": norm.board.value,
                "price": round(float(q.price), 2),
                "pct_chg": round(pct, 2),
                "amount": round(amt, 2),
                "total_mv": mv_yi,
                "turnover_rate": round(turn, 2) if turn > 0 else None,
                "is_limit_up": is_zt,
                "role": role,
                "_prio": role_priority,
                "is_focus": sym == focus_std,
            }
        )

    items.sort(key=lambda x: (x["_prio"], -x["pct_chg"], -x["amount"]))
    leader_pct = items[0]["pct_chg"] if items else 0.0
    focus_rank: int | None = None
    for idx, it in enumerate(items, start=1):
        it["rank"] = idx
        it["gap_to_leader_pct"] = round(it["pct_chg"] - leader_pct, 2)
        it.pop("_prio", None)
        if it["is_focus"]:
            focus_rank = idx

    # 保证 focus_symbol 即使排名靠后也出现在返回列表中
    display_items = items[:limit]
    if focus_std and not any(it["is_focus"] for it in display_items):
        found = next((it for it in items if it["is_focus"]), None)
        if found is not None:
            display_items.append(found)

    return {
        "concept": clean_concept,
        "focus_symbol": focus_std,
        "focus_rank": focus_rank,
        "related_concepts": related_concepts[:8],
        "total_peers": len(items),
        "up_ratio_pct": round(up_cnt / len(items) * 100.0, 1) if items else 0.0,
        "leader": items[0] if items else None,
        "items": display_items,
    }


async def adopt_trade_plan(
    container: AppContainer,
    *,
    symbol: str,
    entry_price: float,
    stop_loss: float,
    target_price: float | None = None,
    shares: int = 0,
    thesis: str = "",
    strategy_tag: str = "交易计划",
    add_to_watchlist: bool = True,
    add_to_portfolio: bool = False,
    record_journal: bool = True,
) -> dict[str, Any]:
    """个股买卖前 3 秒闭环：一键串联自选+预警价+模拟持仓+买前逻辑日志。"""
    resolved_sym, resolved_name = await resolve_symbol_or_name(container, symbol)
    norm = normalize_symbol(resolved_sym)
    std_sym = norm.standard
    clean_thesis = thesis.strip() or f"{strategy_tag} · 入场 {entry_price:.2f} / 止损 {stop_loss:.2f}"
    actions_done: list[str] = []

    if add_to_watchlist:
        async with container.db.session() as sess:
            existing = await sess.scalar(
                select(WatchlistItem).where(WatchlistItem.symbol == std_sym).limit(1)
            )
            if existing is None:
                sess.add(
                    WatchlistItem(
                        symbol=std_sym,
                        name=resolved_name,
                        group_name="计划跟踪",
                        note=clean_thesis[:250],
                        alert_above=target_price,
                        alert_below=stop_loss,
                    )
                )
                actions_done.append("已加入「计划跟踪」自选并挂单上下预警价")
            else:
                existing.alert_below = stop_loss
                if target_price is not None:
                    existing.alert_above = target_price
                existing.note = clean_thesis[:250]
                actions_done.append("已更新自选股止损/目标预警价")

    if add_to_portfolio and shares > 0:
        await container.risk_engine.upsert_position(
            raw_symbol=std_sym,
            shares=shares,
            avg_cost=entry_price,
            stop_loss=stop_loss,
            target_price=target_price,
            thesis=clean_thesis[:250],
        )
        actions_done.append(f"已登记模拟持仓 {shares} 股（硬止损 {stop_loss:.2f}）")

    if record_journal:
        today_str = trading_calendar.today_cn().isoformat()
        async with container.db.session() as sess:
            sess.add(
                TradeJournalEntry(
                    trade_date=today_str,
                    symbol=std_sym,
                    name=resolved_name,
                    direction="plan",
                    mistake_tag=strategy_tag[:60],
                    reflection=clean_thesis,
                    next_plan=(
                        f"入场 {entry_price:.2f} | 硬止损 {stop_loss:.2f}"
                        + (f" | 目标 {target_price:.2f}" if target_price else "")
                    ),
                    created_at=datetime.now(UTC),
                )
            )
        actions_done.append("已写入买前交易计划日志")

    return {
        "adopted": True,
        "symbol": std_sym,
        "name": resolved_name,
        "actions": actions_done,
    }


async def get_review_calendar(
    container: AppContainer,
    *,
    year: int | None = None,
    month: int | None = None,
) -> dict[str, Any]:
    """月度交易盈亏日历热力图与个人纪律体检 3 条量化洞察。"""
    today = trading_calendar.today_cn()
    yr = int(year) if year else today.year
    mo = max(1, min(12, int(month) if month else today.month))
    ym_prefix = f"{yr:04d}-{mo:02d}-"
    _, days_in_month = py_calendar.monthrange(yr, mo)

    async with container.db.read_session() as sess:
        execs = (await sess.execute(select(TradeExecution))).scalars().all()
        snaps = (await sess.execute(select(DailyReviewSnapshot))).scalars().all()
        journals = (await sess.execute(select(TradeJournalEntry))).scalars().all()

    day_pnl: dict[str, float] = defaultdict(float)
    day_trades: dict[str, int] = defaultdict(int)
    day_wins: dict[str, int] = defaultdict(int)
    day_mistakes: dict[str, int] = defaultdict(int)
    snap_dates: dict[str, bool] = {}

    for s in snaps:
        if s.trade_date.startswith(ym_prefix):
            snap_dates[s.trade_date] = bool((s.user_note or "").strip())

    # 全量 90 日统计用于提炼纪律洞察
    strat_stats: dict[str, list[float]] = defaultdict(list)
    mistake_counts: dict[str, int] = defaultdict(int)
    all_closed_pnl_pct: list[float] = []

    for ex in execs:
        if ex.trade_date.startswith(ym_prefix):
            day_trades[ex.trade_date] += 1
            if ex.realized_pnl_yuan is not None:
                day_pnl[ex.trade_date] += float(ex.realized_pnl_yuan)
                if ex.realized_pnl_yuan > 0:
                    day_wins[ex.trade_date] += 1
        if ex.realized_pnl_pct is not None:
            pct_v = float(ex.realized_pnl_pct)
            all_closed_pnl_pct.append(pct_v)
            strat_stats[ex.strategy_tag or "常规交易"].append(pct_v)

    positive_discipline_tags = frozenset({"严守纪律", "知行合一", "按计划执行", "计划内止盈", "计划内止损", "复盘记录"})
    for j in journals:
        tag = (j.mistake_tag or "").strip()
        is_real_mistake = bool(tag and tag not in positive_discipline_tags and j.direction != "plan")
        if j.trade_date.startswith(ym_prefix) and is_real_mistake:
            day_mistakes[j.trade_date] += 1
        if is_real_mistake:
            mistake_counts[tag] += 1

    days: list[dict[str, Any]] = []
    month_pnl_yuan = 0.0
    win_days = 0
    loss_days = 0
    total_month_trades = 0

    for d_num in range(1, days_in_month + 1):
        d_str = f"{yr:04d}-{mo:02d}-{d_num:02d}"
        pnl = round(day_pnl.get(d_str, 0.0), 2)
        t_cnt = day_trades.get(d_str, 0)
        has_snap = d_str in snap_dates
        has_note = snap_dates.get(d_str, False)
        m_cnt = day_mistakes.get(d_str, 0)
        month_pnl_yuan += pnl
        total_month_trades += t_cnt
        if pnl > 0:
            win_days += 1
            status = "win"
        elif pnl < 0:
            loss_days += 1
            status = "loss"
        elif t_cnt > 0:
            status = "flat"
        elif has_snap or has_note:
            status = "note_only"
        else:
            status = "empty"

        days.append(
            {
                "date": d_str,
                "day": d_num,
                "weekday": datetime(yr, mo, d_num).weekday(),
                "realized_pnl_yuan": pnl,
                "trade_count": t_cnt,
                "win_count": day_wins.get(d_str, 0),
                "has_snapshot": has_snap,
                "has_note": has_note,
                "mistake_count": m_cnt,
                "status": status,
            }
        )

    # 提炼 3 条零废话个人纪律体检洞察
    insights: list[dict[str, str]] = []
    if strat_stats:
        ranked_strats = sorted(
            [
                (
                    k,
                    len(v),
                    sum(1 for x in v if x > 0) / len(v) * 100.0,
                    sum(v) / len(v),
                )
                for k, v in strat_stats.items()
                if len(v) >= 1
            ],
            key=lambda x: x[3],
            reverse=True,
        )
        best = ranked_strats[0]
        insights.append(
            {
                "level": "ok",
                "title": f"最赚钱战法：「{best[0]}」",
                "detail": f"共 {best[1]} 笔平仓，胜率 {best[2]:.0f}%，笔均收益 {best[3]:+.2f}%；建议将仓位向该优势模式倾斜。",
            }
        )
        if len(ranked_strats) >= 2 and ranked_strats[-1][3] < 0:
            worst = ranked_strats[-1]
            insights.append(
                {
                    "level": "danger",
                    "title": f"失血拖累项：「{worst[0]}」",
                    "detail": f"共 {worst[1]} 笔平仓，胜率 {worst[2]:.0f}%，笔均 {worst[3]:+.2f}%；建议先缩小半仓或暂停该模式。",
                }
            )
    if mistake_counts:
        top_tag, top_cnt = max(mistake_counts.items(), key=lambda x: x[1])
        insights.append(
            {
                "level": "warn",
                "title": f"高频错题：「{top_tag}」（{top_cnt} 次）",
                "detail": "下单前请强制执行个股页「买前风控体检」与以损定仓，打断同类情绪化失误。",
            }
        )
    if all_closed_pnl_pct and len(insights) < 3:
        wins = [x for x in all_closed_pnl_pct if x > 0]
        losses = [abs(x) for x in all_closed_pnl_pct if x < 0]
        if wins and losses:
            payoff = (sum(wins) / len(wins)) / max(sum(losses) / len(losses), 0.01)
            insights.append(
                {
                    "level": "ok" if payoff >= 1.5 else "warn",
                    "title": f"历史盈亏比 {payoff:.2f} : 1",
                    "detail": (
                        "截断亏损让利润奔跑表现良好。"
                        if payoff >= 1.5
                        else "盈利单拿不住或亏损单扛单偏重，建议严格执行 2×ATR 追踪止盈。"
                    ),
                }
            )
    if not insights:
        if execs:
            insights.append(
                {
                    "level": "info",
                    "title": f"已记录 {len(execs)} 笔交易流水，暂无已平仓闭环样本",
                    "detail": "当前持仓尚未卖出结转；完成首笔卖出闭环后将自动激活胜率、盈亏比与交易习惯诊断。",
                }
            )
        else:
            insights.append(
                {
                    "level": "info",
                    "title": "记录首笔交易流水即可激活个人纪律体检",
                    "detail": "支持券商交割单 CSV 一键导入或在个股决策舱点击「采纳为交易计划」自动沉淀记录。",
                }
            )

    return {
        "year": yr,
        "month": mo,
        "first_weekday": datetime(yr, mo, 1).weekday(),
        "summary": {
            "month_pnl_yuan": round(month_pnl_yuan, 2),
            "win_days": win_days,
            "loss_days": loss_days,
            "total_trades": total_month_trades,
            "snapshot_days": len(snap_dates),
        },
        "days": days,
        "insights": insights[:3],
    }


async def build_stock_workspace(
    container: AppContainer,
    symbol: str,
    *,
    period: str = "day",
    limit: int = 240,
    adjust: str = "qfq",
    force_refresh: bool = False,
) -> dict[str, Any]:
    """个股一站式决策舱聚合 BFF：单次调用返回 K线+技术指标+共振+作战卡+基本面+真实账户本金+关联概念。"""
    resolved_sym, _ = await resolve_symbol_or_name(container, symbol)
    norm = normalize_symbol(
        resolved_sym, is_index=(resolved_sym in CORE_INDICES or resolved_sym.startswith("399"))
    )

    async def _safe_fund() -> dict[str, Any] | None:
        try:
            return await asyncio.wait_for(
                query_stock_fundamentals(container, norm.standard), timeout=4.5
            )
        except Exception:  # noqa: BLE001
            return None

    async def _safe_resonance() -> dict[str, Any] | None:
        try:
            return await asyncio.wait_for(
                query_multi_period_resonance(container, norm.standard), timeout=4.5
            )
        except Exception:  # noqa: BLE001
            return None

    async def _safe_plan() -> dict[str, Any] | None:
        try:
            return await asyncio.wait_for(
                container.trade_advisor.build_stock_trade_plan(norm.standard), timeout=4.5
            )
        except Exception:  # noqa: BLE001
            return None

    async def _safe_capital_and_pos() -> dict[str, Any]:
        try:
            cap = await container.risk_engine.get_total_capital()
            async with container.db.read_session() as sess:
                pos = await sess.scalar(
                    select(PortfolioPosition).where(PortfolioPosition.symbol == norm.standard)
                )
            return {
                "total_capital": float(cap),
                "position": (
                    {
                        "shares": pos.shares,
                        "avg_cost": pos.avg_cost,
                        "stop_loss": pos.stop_loss,
                        "target_price": pos.target_price,
                    }
                    if pos is not None and pos.shares > 0
                    else None
                ),
            }
        except Exception:  # noqa: BLE001
            return {"total_capital": 500_000.0, "position": None}

    async def _safe_hologram() -> dict[str, Any] | None:
        fusion = getattr(container, "fusion_engine", None)
        if fusion is None:
            return None
        try:
            return await asyncio.wait_for(
                fusion.build_stock_hologram(norm.standard),
                timeout=4.5,
            )
        except Exception:  # noqa: BLE001
            return None

    kline, fundamentals, resonance, trade_plan, account_ctx, hologram = await asyncio.gather(
        query_kline_with_indicators(
            container,
            symbol=norm.standard,
            period=period,
            limit=limit,
            adjust=adjust,
            force_refresh=force_refresh,
        ),
        _safe_fund(),
        _safe_resonance(),
        _safe_plan(),
        _safe_capital_and_pos(),
        _safe_hologram(),
    )

    return {
        "symbol": norm.standard,
        "kline": kline,
        "fundamentals": fundamentals,
        "resonance": resonance,
        "trade_plan": trade_plan,
        "account": account_ctx,
        "hologram": hologram,
    }
