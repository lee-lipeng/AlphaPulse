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

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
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
    query_core_indices,
    query_kline_with_indicators,
    query_multi_period_resonance,
    query_stock_fundamentals,
    resolve_symbol_or_name,
)

if TYPE_CHECKING:
    from app.container import AppContainer


def _resolve_deck_mode(session: MarketSession) -> dict[str, Any]:
    """根据当前北京时间盘面阶段返回主控台推荐作战模式与快捷入口。"""
    now_t = datetime.now(CN_TZ).time()
    if session == MarketSession.PRE_MARKET:
        return {
            "mode": "pre_market",
            "title": "盘前准备",
            "subtitle": "查看隔夜外盘涨跌、自选公告提醒与昨日关注股的开盘预期",
            "primary_route": "/auction",
            "primary_label": "看集合竞价",
            "secondary_route": "/news",
            "secondary_label": "看隔夜资讯",
        }
    if session in (
        MarketSession.AUCTION_CANCEL,
        MarketSession.AUCTION_LOCKED,
        MarketSession.AUCTION_MATCH,
    ):
        return {
            "mode": "auction",
            "title": "集合竞价盯盘",
            "subtitle": "重点观察 09:20 后真实挂单与高开抢筹强股，不盲目追弱势跟风股",
            "primary_route": "/auction",
            "primary_label": "看集合竞价",
            "secondary_route": "/intraday",
            "secondary_label": "看盘中机会",
        }
    if session in (MarketSession.AFTERNOON, MarketSession.CLOSING_AUCTION) and (
        now_t.hour > 14 or (now_t.hour == 14 and now_t.minute >= 25)
    ):
        return {
            "mode": "tail_window",
            "title": "尾盘机会提醒",
            "subtitle": "关注 14:25 后尾盘低吸信号、全天领涨板块及宽基 ETF 尾盘资金动向",
            "primary_route": "/intraday",
            "primary_label": "看尾盘信号",
            "secondary_route": "/national-etf",
            "secondary_label": "看 ETF 资金",
        }
    if session in (MarketSession.MORNING, MarketSession.AFTERNOON, MarketSession.LUNCH_BREAK):
        return {
            "mode": "live_intraday",
            "title": "盘中实时看板" if session != MarketSession.LUNCH_BREAK else "午间休市概览",
            "subtitle": "先看今日涨跌与建议仓位，再盯紧持仓止损价和领涨板块龙头",
            "primary_route": "/intraday",
            "primary_label": "看盘中机会",
            "secondary_route": "/anomaly",
            "secondary_label": "看主力资金",
        }
    return {
        "mode": "post_market",
        "title": "盘后复盘总结",
        "subtitle": "归档今日行情记录、整理盈亏笔记，提前筛选明日重点关注股票",
        "primary_route": "/review",
        "primary_label": "去每日复盘",
        "secondary_route": "/screener",
        "secondary_label": "去条件选股",
    }


async def build_command_deck(container: AppContainer) -> dict[str, Any]:
    """首页「交易时钟智能驾驶舱」单请求聚合 BFF（10s 热缓存保护，降维减少首页请求瀑布）。"""
    session = trading_calendar.get_session()
    cache_key = f"workbench:command_deck:{session.value}"
    cached = await container.cache.get(cache_key)
    if cached is not None:
        return cached

    deck_meta = _resolve_deck_mode(session)

    async def _safe_indices() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(query_core_indices(container), timeout=4.5)
        except Exception:  # noqa: BLE001
            return {"items": [], "source": "unavailable"}

    async def _safe_breadth() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(
                container.universe_engine.get_market_breadth_distribution(exclude_st=True),
                timeout=4.5,
            )
        except Exception:  # noqa: BLE001
            return {}

    async def _safe_intraday() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(
                container.intraday_strategy_engine.get_overview(exclude_st=True),
                timeout=5.0,
            )
        except Exception:  # noqa: BLE001
            return {}

    async def _safe_portfolio() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(
                container.risk_engine.get_portfolio_overview(),
                timeout=4.0,
            )
        except Exception:  # noqa: BLE001
            return {}

    async def _safe_watchlist_alerts() -> list[dict[str, Any]]:
        try:
            async with container.db.read_session() as sess:
                rows = (await sess.execute(select(WatchlistItem))).scalars().all()
            q_map = container.universe_engine.get_latest_quotes_map()
            alerts: list[dict[str, Any]] = []
            for w in rows:
                q = q_map.get(w.symbol)
                px = float(getattr(q, "price", 0.0) or 0.0) if q else 0.0
                if px <= 0:
                    continue
                if w.alert_above is not None and px >= w.alert_above:
                    alerts.append(
                        {
                            "symbol": w.symbol,
                            "name": w.name or w.symbol,
                            "type": "above",
                            "price": px,
                            "threshold": w.alert_above,
                            "label": f"上破预警 {w.alert_above:.2f}",
                        }
                    )
                elif w.alert_below is not None and px <= w.alert_below:
                    alerts.append(
                        {
                            "symbol": w.symbol,
                            "name": w.name or w.symbol,
                            "type": "below",
                            "price": px,
                            "threshold": w.alert_below,
                            "label": f"下穿预警 {w.alert_below:.2f}",
                        }
                    )
            return alerts[:8]
        except Exception:  # noqa: BLE001
            return []

    async def _safe_fusion() -> dict[str, Any]:
        fusion = getattr(container, "fusion_engine", None)
        if fusion is None:
            return {}
        try:
            return await asyncio.wait_for(fusion.get_cross_layer_resonance(), timeout=3.5)
        except Exception:  # noqa: BLE001
            return {}

    indices_res, breadth_res, intraday_res, pf_res, watch_alerts, fusion_res = await asyncio.gather(
        _safe_indices(),
        _safe_breadth(),
        _safe_intraday(),
        _safe_portfolio(),
        _safe_watchlist_alerts(),
        _safe_fusion(),
    )

    # 提取最高置信度盘中实战信号 Top 5（跨策略汇总）
    top_signals: list[dict[str, Any]] = []
    sig_map = intraday_res.get("signals_by_strategy") or {}
    if isinstance(sig_map, dict):
        all_sigs: list[dict[str, Any]] = []
        for s_list in sig_map.values():
            if isinstance(s_list, list):
                all_sigs.extend(s_list)
        all_sigs.sort(key=lambda x: float(x.get("confidence_score") or 0.0), reverse=True)
        seen_s: set[str] = set()
        for sig in all_sigs:
            sym = str(sig.get("symbol") or "")
            if sym and sym not in seen_s:
                seen_s.add(sym)
                top_signals.append(
                    {
                        "symbol": sym,
                        "name": sig.get("name") or sym,
                        "strategy_name": sig.get("strategy_name") or "",
                        "sub_tag": sig.get("sub_tag") or "",
                        "price": sig.get("price"),
                        "pct_chg": sig.get("pct_chg"),
                        "confidence_score": sig.get("confidence_score"),
                        "stop_loss_price": sig.get("stop_loss_price"),
                    }
                )
            if len(top_signals) >= 5:
                break

    # 提炼模拟持仓实时摘要与危险止损距离警告
    positions = pf_res.get("positions") or []
    stop_warnings: list[dict[str, Any]] = []
    for p in positions:
        px = float(p.get("market_price") or 0.0)
        sl = p.get("stop_loss")
        if sl is not None and px > 0:
            dist = round((px - float(sl)) / px * 100.0, 2)
            if dist <= 3.0:
                stop_warnings.append(
                    {
                        "symbol": p.get("symbol"),
                        "name": p.get("name"),
                        "price": px,
                        "stop_loss": float(sl),
                        "dist_pct": dist,
                        "breached": dist <= 0,
                    }
                )
    stop_warnings.sort(key=lambda x: x["dist_pct"])

    is_live_now = trading_calendar.is_market_live()
    payload = {
        "as_of": (
            datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
            if is_live_now
            else f"{trading_calendar.effective_data_trading_day().isoformat()} 收盘"
        ),
        "session": session.value,
        "is_live": is_live_now,
        "deck": deck_meta,
        "gate": intraday_res.get("gate"),
        "tilt_alert": intraday_res.get("tilt_alert"),
        "indices": (indices_res.get("items") or [])[:4],
        "breadth": {
            "up_count": breadth_res.get("up_count"),
            "down_count": breadth_res.get("down_count"),
            "flat_count": breadth_res.get("flat_count"),
            "median_pct_chg": breadth_res.get("median_pct_chg"),
            "total_amount_yi": breadth_res.get("total_amount_yi"),
            "limit_up_count": breadth_res.get("limit_up_count"),
            "limit_down_count": breadth_res.get("limit_down_count"),
        },
        "portfolio_summary": {
            "total_capital": float(pf_res.get("total_capital") or 500_000.0),
            "position_count": len(positions),
            "position_ratio_pct": float(
                pf_res.get("total_exposure_pct")
                if pf_res.get("total_exposure_pct") is not None
                else (pf_res.get("position_ratio_pct") or 0.0)
            ),
            "total_unrealized_pnl": float(pf_res.get("total_unrealized_pnl") or 0.0),
            "total_unrealized_pnl_pct": float(
                pf_res.get("total_return_on_capital_pct")
                if pf_res.get("total_return_on_capital_pct") is not None
                else (pf_res.get("total_unrealized_pnl_pct") or 0.0)
            ),
            "stop_warnings": stop_warnings[:4],
        },
        "top_signals": top_signals,
        "watchlist_alerts": watch_alerts,
        "event_risk_guard": fusion_res.get("event_risk_guard") if fusion_res else None,
        "cross_layer_summary": (
            {
                "composite_score": fusion_res.get("composite_score"),
                "regime_code": fusion_res.get("regime_code"),
                "regime_label": fusion_res.get("regime_label"),
                "bull_layer_count": fusion_res.get("bull_layer_count"),
                "bear_layer_count": fusion_res.get("bear_layer_count"),
                "headline": fusion_res.get("headline"),
                "divergence_count": len(fusion_res.get("divergences") or []),
            }
            if fusion_res
            else None
        ),
    }
    ttl = 8.0 if trading_calendar.is_market_live() else 25.0
    await container.cache.set(cache_key, payload, ttl_seconds=ttl)
    return payload


def _zscore_vec(arr: np.ndarray) -> np.ndarray | None:
    std = float(np.std(arr))
    if not np.isfinite(std) or std < 1e-8:
        return None
    return (arr - float(np.mean(arr))) / std


async def match_history_rhymes(
    container: AppContainer,
    raw_symbol: str,
    *,
    window: int = 20,
    forward_days: int = 10,
    top_k: int = 5,
) -> dict[str, Any]:
    """本地 DuckDB「历史相似 K 线与量价形态匹配器（History Rhymes）」。

    100% 离线运行于本地 DuckDB + NumPy 向量化检索，毫秒级返回历史上最相似的 Top-K 真实走势样本
    及其后续 T+3 / T+5 / T+10 真实收益分布，零外部付费接口。
    """
    resolved_sym, resolved_name = await resolve_symbol_or_name(container, raw_symbol)
    norm = normalize_symbol(
        resolved_sym, is_index=(resolved_sym in CORE_INDICES or resolved_sym.startswith("399"))
    )
    win = max(10, min(int(window), 40))
    fwd = max(5, min(int(forward_days), 20))
    k_lim = max(3, min(int(top_k), 8))

    cache_key = f"workbench:history_rhymes:{norm.standard}:{win}:{fwd}:{k_lim}"
    cached = await container.cache.get(cache_key)
    if cached is not None:
        return cached

    # 确保目标标的日线已在本地数据湖就绪
    target_df, _ = await container.market_sync.ensure_daily_bars(
        norm.standard, limit=max(260, win + fwd + 60), adjust="qfq"
    )
    if target_df is None or target_df.is_empty() or len(target_df) < win + 2:
        return {
            "symbol": norm.standard,
            "name": resolved_name,
            "available": False,
            "window": win,
            "message": f"标的 {norm.standard} 有效日线不足 {win} 根，暂无法进行相似形态检索。",
            "current_path": [],
            "matches": [],
            "stats": {},
        }

    # 读取名称映射
    name_map: dict[str, str] = {norm.standard: resolved_name}
    async with container.db.read_session() as sess:
        sec_rows = (await sess.execute(select(Security.symbol, Security.name))).all()
        for s_code, s_name in sec_rows:
            if s_name:
                name_map[str(s_code)] = str(s_name)

    def _compute_rhymes_sync() -> dict[str, Any]:
        t_closes = target_df["close"].to_numpy().astype(np.float64)
        t_vols = target_df["volume"].to_numpy().astype(np.float64)
        t_dates = [str(d)[:10] for d in target_df["trade_date"].to_list()]

        cur_c = t_closes[-win:]
        cur_v = np.log1p(np.maximum(0.0, t_vols[-win:]))
        base_c = float(cur_c[0])
        if base_c <= 0:
            return {"available": False, "message": "目标标的近期基准价异常"}

        cur_ret_path = ((cur_c / base_c) - 1.0) * 100.0
        zc = _zscore_vec(cur_c)
        zv = _zscore_vec(cur_v)
        if zc is None:
            return {"available": False, "message": "目标标的近期价格波动为零，无法匹配"}

        # 从 DuckDB 抽取最多 100 只高成熟度历史池 + 目标自身全历史
        peer_syms = container.lake.list_mature_symbols(min_bars=win + fwd + 40, limit=100)
        scan_syms = list(dict.fromkeys([norm.standard, *peer_syms]))
        bars_map = container.lake.get_daily_bars_batch(scan_syms, limit_per_symbol=360)
        if norm.standard not in bars_map and not norm.is_index:
            bars_map[norm.standard] = target_df
        elif norm.is_index:
            bars_map[norm.standard] = target_df

        candidates: list[dict[str, Any]] = []
        total_windows_scanned = 0

        for sym, df in bars_map.items():
            if df is None or df.is_empty() or len(df) < win + fwd + 5:
                continue
            closes = df["close"].to_numpy().astype(np.float64)
            vols = np.log1p(np.maximum(0.0, df["volume"].to_numpy().astype(np.float64)))
            dates = [str(d)[:10] for d in df["trade_date"].to_list()]
            n = len(closes)
            # 自身排除最近 win+10 根以防与当前窗口重叠
            max_start = n - win - fwd - (win + 10 if sym == norm.standard else 0)
            if max_start <= 0:
                continue

            # 利用 stride_tricks 构造 (M, win) 矩阵做纯 NumPy 批量余弦/相关系数计算
            starts = np.arange(0, max_start + 1, 2)  # 步长 2 兼顾覆盖与毫秒速度
            if len(starts) == 0:
                continue
            total_windows_scanned += len(starts)

            idx_mat = starts[:, None] + np.arange(win)[None, :]
            c_mat = closes[idx_mat]
            c_mean = c_mat.mean(axis=1, keepdims=True)
            c_std = c_mat.std(axis=1, keepdims=True)
            valid_mask = (c_std[:, 0] > 1e-8) & (c_mat[:, 0] > 0)
            if not np.any(valid_mask):
                continue

            c_norm = np.zeros_like(c_mat)
            c_norm[valid_mask] = (c_mat[valid_mask] - c_mean[valid_mask]) / c_std[valid_mask]
            price_corr = (c_norm @ zc) / win

            if zv is not None:
                v_mat = vols[idx_mat]
                v_mean = v_mat.mean(axis=1, keepdims=True)
                v_std = v_mat.std(axis=1, keepdims=True)
                v_valid = valid_mask & (v_std[:, 0] > 1e-8)
                v_norm = np.zeros_like(v_mat)
                v_norm[v_valid] = (v_mat[v_valid] - v_mean[v_valid]) / v_std[v_valid]
                vol_corr = (v_norm @ zv) / win
                score_vec = np.where(v_valid, 0.78 * price_corr + 0.22 * vol_corr, price_corr)
            else:
                score_vec = price_corr

            score_vec = np.where(valid_mask, score_vec, -2.0)
            # 取该标的最优的 1~2 个非重叠窗口
            order = np.argsort(score_vec)[::-1]
            picked_starts: list[int] = []
            for pos in order[:12]:
                sc = float(score_vec[pos])
                if sc < 0.65:
                    break
                st = int(starts[pos])
                if any(abs(st - prev_s) < win for prev_s in picked_starts):
                    continue
                picked_starts.append(st)
                seg_c = closes[st : st + win]
                fwd_c = closes[st + win : st + win + fwd]
                anchor_end = float(seg_c[-1])
                anchor_start = float(seg_c[0])
                if anchor_end <= 0 or anchor_start <= 0:
                    continue
                pat_path = [round(float((x / anchor_start - 1.0) * 100.0), 2) for x in seg_c]
                fwd_path = [round(float((x / anchor_end - 1.0) * 100.0), 2) for x in fwd_c]
                ret_t3 = fwd_path[2] if len(fwd_path) >= 3 else None
                ret_t5 = fwd_path[4] if len(fwd_path) >= 5 else None
                ret_t10 = fwd_path[9] if len(fwd_path) >= 10 else None
                candidates.append(
                    {
                        "symbol": sym,
                        "name": name_map.get(sym, sym),
                        "same_stock": sym == norm.standard,
                        "start_date": dates[st],
                        "end_date": dates[st + win - 1],
                        "similarity_pct": round(min(99.9, max(0.0, sc * 100.0)), 1),
                        "pattern_path": pat_path,
                        "forward_path": fwd_path,
                        "ret_t3": ret_t3,
                        "ret_t5": ret_t5,
                        "ret_t10": ret_t10,
                    }
                )
                if len(picked_starts) >= (2 if sym == norm.standard else 1):
                    break

        # 轻微加权同股历史（+2% 亲和分），保留跨股共性
        candidates.sort(
            key=lambda item: item["similarity_pct"] + (2.0 if item["same_stock"] else 0.0),
            reverse=True,
        )
        top_matches = candidates[:k_lim]

        if not top_matches:
            return {
                "available": False,
                "message": "本地数据湖历史样本量不足以匹配高相似度形态（可在系统配置一键水合更多历史日线）",
                "scanned_windows": total_windows_scanned,
                "current_path": [round(float(x), 2) for x in cur_ret_path],
                "current_dates": t_dates[-win:],
                "matches": [],
                "stats": {},
            }

        def _win_rate_and_median(key: str) -> tuple[float | None, float | None]:
            vals = [float(m[key]) for m in top_matches if m.get(key) is not None]
            if not vals:
                return None, None
            arr = np.asarray(vals, dtype=np.float64)
            return (
                round(float(np.mean(arr > 0) * 100.0), 1),
                round(float(np.median(arr)), 2),
            )

        win_t3, med_t3 = _win_rate_and_median("ret_t3")
        win_t5, med_t5 = _win_rate_and_median("ret_t5")
        win_t10, med_t10 = _win_rate_and_median("ret_t10")
        fwd_matrix = np.array([m["forward_path"] for m in top_matches], dtype=np.float64)
        mean_fwd = [round(float(x), 2) for x in np.mean(fwd_matrix, axis=0)]
        p25_fwd = [round(float(x), 2) for x in np.percentile(fwd_matrix, 25, axis=0)]
        p75_fwd = [round(float(x), 2) for x in np.percentile(fwd_matrix, 75, axis=0)]

        return {
            "available": True,
            "scanned_symbols": len(bars_map),
            "scanned_windows": total_windows_scanned,
            "current_dates": t_dates[-win:],
            "current_path": [round(float(x), 2) for x in cur_ret_path],
            "matches": top_matches,
            "stats": {
                "sample_count": len(top_matches),
                "win_rate_t3_pct": win_t3,
                "win_rate_t5_pct": win_t5,
                "win_rate_t10_pct": win_t10,
                "median_t3_pct": med_t3,
                "median_t5_pct": med_t5,
                "median_t10_pct": med_t10,
                "mean_forward_path": mean_fwd,
                "p25_forward_path": p25_fwd,
                "p75_forward_path": p75_fwd,
            },
        }

    computed = await container.lake.run_async(_compute_rhymes_sync)
    result = {
        "symbol": norm.standard,
        "name": resolved_name,
        "window": win,
        "forward_days": fwd,
        "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        **computed,
    }
    await container.cache.set(cache_key, result, ttl_seconds=600.0)
    return result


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
                        .where(Security.industry == clean_concept, Security.is_index.is_(False))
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

    for j in journals:
        if j.trade_date.startswith(ym_prefix) and (j.mistake_tag or "").strip():
            day_mistakes[j.trade_date] += 1
        tag = (j.mistake_tag or "").strip()
        if tag and j.direction != "plan":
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
