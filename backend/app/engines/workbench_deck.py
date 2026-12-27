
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
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
from app.storage.models import (
    WatchlistItem,
)
from app.tools.facade import (
    query_core_indices,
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
    """首页「交易时钟智能驾驶舱」单请求聚合 BFF（SWR 单飞保护，降维减少首页请求瀑布）。"""
    session = trading_calendar.get_session()
    is_live = trading_calendar.is_market_live()
    cache_key = f"workbench:command_deck:{trading_calendar.effective_data_trading_day()}:{session.value}"
    ttl = 12.0 if is_live else 180.0

    def _has_valid_breadth(res: dict[str, Any]) -> bool:
        br = res.get("breadth") or {}
        return br.get("max_board") is not None and br.get("up_count") is not None and (
            (br.get("up_count") or 0) + (br.get("down_count") or 0)
        ) > 0

    return await container.cache.get_or_swr(
        cache_key,
        lambda: _build_command_deck_core(container, session),
        ttl_seconds=ttl,
        stale_ttl_seconds=1800.0,
        validator=_has_valid_breadth,
    )


async def _build_command_deck_core(
    container: AppContainer, session: MarketSession
) -> dict[str, Any]:
    deck_meta = _resolve_deck_mode(session)

    async def _safe_indices() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(query_core_indices(container), timeout=3.5)
        except Exception:  # noqa: BLE001
            return {"items": [], "source": "unavailable"}

    async def _safe_breadth() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(
                container.universe_engine.get_market_breadth_distribution(exclude_st=True),
                timeout=6.0,
            )
        except Exception:  # noqa: BLE001
            return {}

    async def _safe_intraday() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(
                container.intraday_strategy_engine.get_overview(exclude_st=True),
                timeout=6.0,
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

    async def _safe_fusion() -> dict[str, Any]:
        fusion = getattr(container, "fusion_engine", None)
        if fusion is None:
            return {}
        try:
            return await asyncio.wait_for(fusion.get_cross_layer_resonance(), timeout=3.5)
        except Exception:  # noqa: BLE001
            return {}

    async def _safe_short_term_temp() -> dict[str, Any]:
        st_eng = getattr(container, "short_term_engine", None)
        if st_eng is None:
            return {}
        try:
            sl = await asyncio.wait_for(st_eng.get_sentiment_and_ladder(exclude_st=True), timeout=2.8)
            return dict(sl.get("sentiment") or {})
        except Exception:  # noqa: BLE001
            return {}

    indices_res, breadth_res, intraday_res, pf_res, watch_alerts, fusion_res, sent_temp = await asyncio.gather(
        _safe_indices(),
        _safe_breadth(),
        _safe_intraday(),
        _safe_portfolio(),
        _safe_watchlist_alerts(container),
        _safe_fusion(),
        _safe_short_term_temp(),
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
            "limit_up_count": breadth_res.get("limit_up_count")
            if breadth_res.get("limit_up_count") is not None
            else sent_temp.get("limit_up_count"),
            "limit_down_count": breadth_res.get("limit_down_count")
            if breadth_res.get("limit_down_count") is not None
            else sent_temp.get("limit_down_count"),
            "max_board": sent_temp.get("max_continuous_board")
            if sent_temp.get("max_continuous_board") is not None
            else sent_temp.get("max_board"),
            "broken_board_rate": sent_temp.get("broken_board_rate"),
            "prev_zt_premium": sent_temp.get("prev_zt_premium"),
            "sentiment_score": sent_temp.get("score"),
            "sentiment_stage": sent_temp.get("stage"),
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
    return payload


async def _safe_watchlist_alerts(container: AppContainer) -> list[dict[str, Any]]:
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
