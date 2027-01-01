from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.core.calendar import trading_calendar
from app.core.symbol import (
    CORE_INDICES,
    NormalizedSymbol,
    calc_limit_prices,
    normalize_symbol,
    normalize_theme_name,
)
from app.providers.router import AllProvidersFailedError
from app.storage.models import Security, SecurityConcept

if TYPE_CHECKING:
    from app.container import AppContainer

from .security_search import _CODE_HINT_RE as _CODE_HINT_RE
from .security_search import _ETF_NAME_TO_SYM as _ETF_NAME_TO_SYM
from .security_search import _INDEX_ALIASES as _INDEX_ALIASES
from .security_search import _INDEX_NAME_TO_SYM as _INDEX_NAME_TO_SYM
from .security_search import _get_universe_maps as _get_universe_maps
from .security_search import _match_full_pinyin as _match_full_pinyin
from .security_search import _security_full_pinyin as _security_full_pinyin
from .security_search import query_core_indices as query_core_indices
from .security_search import query_search_securities as query_search_securities
from .security_search import resolve_symbol_or_name as resolve_symbol_or_name


async def query_kline_with_indicators(
    container: AppContainer,
    symbol: str,
    period: str = "day",
    limit: int = 240,
    adjust: str = "qfq",
    force_refresh: bool = False,
) -> dict[str, Any]:
    """获取指定标的多周期 K 线（含分时 VWAP）、全套技术指标、五档盘口、公告排雷与事件打点。"""
    resolved_sym, _ = await resolve_symbol_or_name(container, symbol)
    upper_sym = resolved_sym.strip().upper()
    is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
    norm = normalize_symbol(resolved_sym, is_index=is_index)

    async def _fetch_quote_safe() -> Any:
        try:
            quotes, _ = await container.data_router.fetch_spot_quotes(
                [norm.standard], require_orderbook=not norm.is_index
            )
            return quotes[0] if quotes else None
        except Exception:  # noqa: BLE001
            return None

    async def _load_sec_meta() -> Security | None:
        if getattr(container, "db", None) is None:
            return None
        async with container.db.session() as sess:
            return await sess.scalar(select(Security).where(Security.symbol == norm.standard))

    async def _load_day_df_for_intraday() -> Any:
        if period == "day":
            return None
        try:
            d_df, _ = await asyncio.wait_for(
                container.market_sync.ensure_daily_bars(
                    norm.standard, limit=180, adjust="qfq", force_refresh=False
                ),
                timeout=3.5,
            )
            return d_df
        except Exception:  # noqa: BLE001
            return None

    kline_task = container.market_sync.ensure_period_bars(
        norm.standard,
        period=period,
        limit=limit,
        adjust=adjust,
        force_refresh=force_refresh,
    )
    (df, bar_source), quote_obj, sec, prefetched_day_df, prefetched_risk = await asyncio.gather(
        kline_task,
        _fetch_quote_safe(),
        _load_sec_meta(),
        _load_day_df_for_intraday(),
        _scan_quote_risk(norm, container),
    )

    if period == "day" and quote_obj is not None and adjust == "qfq":
        df = await container.lake.run_async(
            container.market_sync.fuse_live_quote_into_df,
            df,
            quote_obj,
            is_index=norm.is_index,
            persist_post_market=True,
        )

    elif period == "day" and quote_obj is not None:
        # 原始/后复权价格不覆盖历史。只补同日、价格成交量完全吻合的缺失额（卸载至数据湖线程池）。
        if getattr(container, "lake", None) is not None and hasattr(container.lake, "run_async"):
            df = await container.lake.run_async(
                container.market_sync.fill_missing_settled_amount,
                df,
                quote_obj,
                is_index=norm.is_index,
            )
        else:
            df = container.market_sync.fill_missing_settled_amount(
                df, quote_obj, is_index=norm.is_index
            )

    quote_dict: dict[str, Any] | None = (
        quote_obj.model_dump(mode="json") if quote_obj is not None else None
    )
    q_name_pre = (quote_dict.get("name") or "").strip() if quote_dict else ""
    if q_name_pre.isdigit():
        q_name_pre = ""
    universe_name_map, universe_theme_map = _get_universe_maps()
    resolved_name = (
        q_name_pre
        or (sec.name if sec and sec.name else "")
        or universe_name_map.get(norm.standard, "")
        or CORE_INDICES.get(norm.standard, "")
        or norm.standard
    )

    # 若为日线且非指数，加载对应宽基指数计算 RS 相对强弱线（本地缺失或不足时自动补拉并落湖）
    bench_symbol = "000300.SH"
    if norm.board.value == "star":
        bench_symbol = "000688.SH"
    elif norm.board.value == "chinext":
        bench_symbol = "399006.SZ"
    bench_df = None
    if period == "day" and not norm.is_index and getattr(container, "lake", None) is not None:
        try:
            need_lim = max(limit, 180)
            b_df = await container.lake.run_async(
                container.lake.get_daily_bars, bench_symbol, limit=need_lim, is_index=True
            )
            if (b_df.is_empty() or len(b_df) < 60) and getattr(container, "market_sync", None) is not None:
                b_df, _ = await asyncio.wait_for(
                    container.market_sync.ensure_daily_bars(
                        bench_symbol, limit=need_lim, adjust="none", force_refresh=False
                    ),
                    timeout=4.0,
                )
            if not b_df.is_empty():
                bench_df = b_df
        except Exception:  # noqa: BLE001
            bench_df = None

    analysis = container.technical_engine.analyze(
        df,
        symbol=norm.standard,
        name=resolved_name,
        benchmark_df=bench_df,
        benchmark_symbol=bench_symbol,
    )

    fallback_prev_close = 0.0
    fallback_prev_close = await _apply_intraday_quote(
        analysis,
        container,
        norm,
        period,
        prefetched_day_df,
        quote_obj,
        resolved_name,
        fallback_prev_close,
    )

    norm_industry = normalize_theme_name(sec.industry if sec and sec.industry else "")

    risk_radar = prefetched_risk
    events, concepts = await asyncio.gather(
        _load_recent_events(period, container, norm, analysis),
        _load_stock_concepts(norm, container, universe_theme_map, norm_industry),
    )

    eff_prev_close = (
        float(quote_obj.prev_close)
        if quote_obj is not None and quote_obj.prev_close > 0
        else fallback_prev_close
    )
    up_limit = 0.0
    down_limit = 0.0
    amplitude_pct: float | None = None
    vwap_est: float | None = None
    if eff_prev_close > 0 and not norm.is_index:
        up_limit, down_limit = calc_limit_prices(
            eff_prev_close, norm.standard, resolved_name
        )
    if quote_obj and quote_obj.prev_close > 0:
        if quote_obj.high > 0 and quote_obj.low > 0:
            amplitude_pct = round(
                (quote_obj.high - quote_obj.low) / quote_obj.prev_close * 100.0, 2
            )
        if not norm.is_index and quote_obj.volume > 0 and quote_obj.amount > 0:
            raw_vwap = quote_obj.amount / quote_obj.volume
            if quote_obj.low > 0 and quote_obj.high > 0:
                if quote_obj.low * 0.95 <= raw_vwap <= quote_obj.high * 1.05:
                    vwap_est = round(raw_vwap, 3)
                elif quote_obj.low * 0.95 <= (raw_vwap / 100.0) <= quote_obj.high * 1.05:
                    vwap_est = round(raw_vwap / 100.0, 3)
            else:
                vwap_est = round(raw_vwap, 3)

    return {
        "symbol": norm.standard,
        "name": resolved_name,
        "board": norm.board.value,
        "industry": norm_industry,
        "concepts": concepts,
        "period": period,
        "adjust": adjust,
        "bar_source": bar_source,
        "prev_close": eff_prev_close if eff_prev_close > 0 else None,
        "up_limit": up_limit,
        "down_limit": down_limit,
        "amplitude_pct": amplitude_pct,
        "vwap": vwap_est,
        "quote": quote_dict,
        "risk_radar": risk_radar,
        "news_events": events,
        **analysis,
    }


async def _scan_quote_risk(norm, container: AppContainer) -> dict[str, Any] | None:
    if norm.is_index or getattr(container, "risk_engine", None) is None:
        return None
    try:
        return await asyncio.wait_for(
            container.risk_engine.scan_stock_risk(norm.standard),
            timeout=1.6,
        )
    except Exception:  # noqa: BLE001
        return None


async def _apply_intraday_quote(
    analysis,
    container: AppContainer,
    norm,
    period: str,
    prefetched_day_df,
    quote_obj,
    resolved_name,
    fallback_prev_close,
):
    if period != "day":
        try:
            day_df = prefetched_day_df
            if day_df is None:
                day_df, _ = await container.market_sync.ensure_daily_bars(
                    norm.standard, limit=180, adjust="qfq", force_refresh=False
                )
            if (
                not day_df.is_empty()
                and "trade_date" in day_df.columns
                and "close" in day_df.columns
            ):
                session_date_str = ""
                if analysis.get("bars"):
                    session_date_str = str(analysis["bars"][-1].get("time") or "")[:10]
                if not session_date_str:
                    session_date_str = trading_calendar.effective_data_trading_day().isoformat()
                day_dates = [str(d)[:10] for d in day_df["trade_date"].to_list()]
                day_closes = day_df["close"].to_list()
                for d_str, c_val in zip(reversed(day_dates), reversed(day_closes), strict=False):
                    if d_str < session_date_str and c_val is not None and float(c_val) > 0:
                        fallback_prev_close = round(float(c_val), 4)
                        break
            if quote_obj is not None and not day_df.is_empty():
                day_df = container.market_sync.fuse_live_quote_into_df(
                    day_df, quote_obj, is_index=norm.is_index, persist_post_market=False
                )
            if not day_df.is_empty():
                day_analysis = container.technical_engine.analyze(
                    day_df, symbol=norm.standard, name=resolved_name
                )
                analysis["chip_summary"] = day_analysis.get("chip_summary")
                analysis["levels"] = day_analysis.get("levels")
                if period == "1m":
                    analysis["signals"] = day_analysis.get("signals", [])
                if period in ("1m", "5m", "15m", "30m", "60m"):
                    for d_key in ("bias20", "atr14"):
                        d_arr = (day_analysis.get("indicators") or {}).get(d_key)
                        if d_arr and analysis.get("bars"):
                            last_d = d_arr[-1]
                            analysis["indicators"][d_key] = [last_d] * len(analysis["bars"])
        except Exception:  # noqa: BLE001
            pass
    return fallback_prev_close


async def _load_stock_concepts(
    norm, container: AppContainer, universe_theme_map, norm_industry
) -> list[str]:
    if norm.is_index:
        return []
    try:
        if getattr(container, "db", None) is not None:
            async with container.db.session() as sess:
                rows = (
                    (
                        await sess.execute(
                            select(SecurityConcept.concept_name)
                            .where(SecurityConcept.symbol == norm.standard)
                            .limit(10)
                        )
                    )
                    .scalars()
                    .all()
                )
            cleaned = [normalize_theme_name(str(r).strip()) for r in rows if str(r).strip()]
            deduped = [
                c_name for c_name in dict.fromkeys(cleaned) if c_name and c_name != norm_industry
            ]
            if deduped:
                return deduped[:4]
    except Exception:  # noqa: BLE001
        pass
    fallback: list[str] = []
    if norm.standard in universe_theme_map:
        th_fb = normalize_theme_name(universe_theme_map[norm.standard])
        if th_fb and th_fb != norm_industry:
            fallback.append(th_fb)
    return fallback[:4]


async def _load_recent_events(
    period: str, container: AppContainer, norm, analysis
) -> list[dict[str, Any]]:
    if period not in ("day", "week", "month") or getattr(container, "news_engine", None) is None:
        return []
    try:
        news_res = await container.news_engine.get_news_feed(
            symbol=norm.standard, limit=15, local_only=True
        )
        bar_dates = {b["time"] for b in analysis.get("bars", [])}
        seen_dates: set[str] = set()
        ev_out: list[dict[str, Any]] = []
        for item in news_res.get("items", []):
            ev_date = str(item.get("published_at") or "")[:10]
            if not ev_date or ev_date not in bar_dates or ev_date in seen_dates:
                continue
            seen_dates.add(ev_date)
            ev_out.append(
                {
                    "time": ev_date,
                    "importance": item["importance"],
                    "sentiment": item["sentiment"],
                    "source": item["source"],
                    "title": item["title"][:48],
                }
            )
        return ev_out
    except Exception:  # noqa: BLE001
        return []


async def query_intraday_ticks(
    container: AppContainer, symbol: str, limit: int = 50
) -> dict[str, Any]:
    """按有效交易日缓存完整分笔批次，大单统计只使用来源直接披露的金额。"""
    resolved_sym, _ = await resolve_symbol_or_name(container, symbol)
    norm = normalize_symbol(resolved_sym, is_index=resolved_sym.upper() in CORE_INDICES)
    lim = max(10, min(int(limit), 100))
    day = trading_calendar.effective_quote_datetime().date()
    cache_key = f"market:ticks:{norm.standard}:{day}:{lim}"

    async def load() -> dict[str, Any]:
        source, status, note = "unavailable", "unavailable", "当前未能取得分笔成交。"
        items, reported_day = [], None
        if norm.is_index:
            source, status, note = "index_no_ticks", "unsupported", "指数不提供分笔成交。"
        else:
            try:
                tape, source = await container.data_router.fetch_intraday_ticks(norm.standard, lim, day)
            except AllProvidersFailedError:
                pass
            else:
                items = tape.items
                if tape.trade_date is None:
                    status = "price_volume_only"
                    note = (
                        "备源未披露交易日和成交额，仅供参考。分笔末价可能偏离合并成交的均价，手数也可能取整。"
                        "无法由末价和手数推算成交额，不提供估值，不计算大单净额。"
                    )
                else:
                    reported_day = tape.trade_date.isoformat()
                    if items:
                        status = "reported"
                        note = "大单统计仅覆盖返回的成交明细，按来源买卖方向统计单条金额不低于100万元的记录，中性方向不计净额。"
                    else:
                        status, note = "empty", "来源当日暂无成交明细。"

        if items:
            note += (
                "items 为时间倒序，第一条最新。有净额时 large_flow_curve 为时间正序，末点为本批净额（万元）。"
                "is_after_hours 仅标记盘后时段，分笔源未披露交易方式。"
                "盘后定价、大宗交易须查独立成交分项，不能根据时刻、手数或末价判定。"
                "手数按源端精度披露，0 手可能为零股取整。分笔可能合并成交，不代表委托笔数。"
            )
        # 从同一批由旧到新的成交同时构造曲线与汇总，防止把小单计入大单曲线。
        buy = sell = None
        flow = []
        if status == "reported":
            buy = sell = 0.0
            for tick in reversed(items):
                if tick.is_large and tick.amount is not None:
                    if tick.side == "B":
                        buy += tick.amount
                    elif tick.side == "S":
                        sell += tick.amount
                flow.append({
                    "time": tick.time, "cum_net_wan": round((buy - sell) / 1e4, 4), "is_big": tick.is_large,
                })
        return {
            "symbol": norm.standard, "source": source, "trade_date": reported_day, "data_status": status,
            "note": note,
            "items": [tick.model_dump() for tick in items], "large_flow_curve": flow,
            "large_buy_amount": buy, "large_sell_amount": sell,
            "large_net_amount": round(buy - sell, 2) if buy is not None and sell is not None else None,
        }

    is_live = trading_calendar.is_market_live()
    result = await container.cache.get_or_swr(
        cache_key, load, ttl_seconds=3.0 if is_live else 60.0, stale_ttl_seconds=0,
        validator=lambda result: result["data_status"] in {"reported", "empty", "unsupported"},
    )
    return {**result, "session": trading_calendar.get_session().value}


async def query_multi_period_resonance(container: AppContainer, symbol: str) -> dict[str, Any]:
    """并发轻量汇总标的五重多周期共振状态条（周线 / 日线 / 60m MACD / 15m 动能 / 分时 VWAP，SWR 单飞保护）。"""
    resolved_sym, _ = await resolve_symbol_or_name(container, symbol)
    upper_sym = resolved_sym.strip().upper()
    is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
    norm = normalize_symbol(resolved_sym, is_index=is_index)

    is_live = trading_calendar.is_market_live()
    cache_key = f"market:resonance:{norm.standard}"
    return await container.cache.get_or_swr(
        cache_key,
        lambda: _compute_multi_period_resonance(container, norm),
        ttl_seconds=15.0 if is_live else 300.0,
        stale_ttl_seconds=1800.0,
    )


async def _compute_multi_period_resonance(
    container: AppContainer, norm: NormalizedSymbol
) -> dict[str, Any]:

    async def _safe_period(period_name: str, lim: int) -> Any:
        try:
            df, _ = await asyncio.wait_for(
                container.market_sync.ensure_period_bars(
                    norm.standard, period=period_name, limit=lim
                ),
                timeout=2.8,
            )
            return df
        except Exception:  # noqa: BLE001
            return None

    async def _safe_quote() -> Any:
        try:
            qs, _ = await asyncio.wait_for(
                container.data_router.fetch_spot_quotes([norm.standard]), timeout=2.0
            )
            return qs[0] if qs else None
        except Exception:  # noqa: BLE001
            return None

    daily_df, df_60m, df_15m, quote = await asyncio.gather(
        _safe_period("day", 120),
        _safe_period("60m", 80),
        _safe_period("15m", 60),
        _safe_quote(),
    )

    items: list[dict[str, Any]] = []

    def _last_non_null(arr: list[float | None]) -> float | None:
        for v in reversed(arr):
            if v is not None:
                return float(v)
        return None

    if daily_df is not None and not daily_df.is_empty() and len(daily_df) >= 20:
        w_df = container.market_sync._resample_daily_to_period(daily_df, period="week", limit=40)
        w_ana = container.technical_engine.analyze(w_df)
        w_close = float(w_df["close"][-1])
        w_ma5 = _last_non_null(w_ana["indicators"].get("ma5") or [])
        w_ma20 = _last_non_null(w_ana["indicators"].get("ma20") or [])
        if w_ma5 and w_ma20 and w_close >= w_ma5 >= w_ma20:
            items.append({"period": "周线趋势", "signal": "多头排列", "tone": "up"})
        elif w_ma20 and w_close < w_ma20:
            items.append({"period": "周线趋势", "signal": "周线承压", "tone": "down"})
        else:
            items.append({"period": "周线趋势", "signal": "震荡整固", "tone": "neutral"})
    else:
        items.append({"period": "周线趋势", "signal": "—", "tone": "neutral"})

    if daily_df is not None and not daily_df.is_empty() and len(daily_df) >= 15:
        d_ana = container.technical_engine.analyze(daily_df)
        d_close = float(quote.price) if (quote and quote.price > 0) else float(daily_df["close"][-1])
        d_ma10 = _last_non_null(d_ana["indicators"].get("ma10") or [])
        d_ma20 = _last_non_null(d_ana["indicators"].get("ma20") or [])
        if d_ma10 and d_ma20 and d_close >= d_ma10 >= d_ma20:
            items.append({"period": "日线结构", "signal": "站稳MA10/20", "tone": "up"})
        elif d_ma20 and d_close >= d_ma20:
            items.append({"period": "日线结构", "signal": "MA20上方", "tone": "up"})
        elif d_ma20 and d_close < d_ma20:
            items.append({"period": "日线结构", "signal": "跌破MA20", "tone": "down"})
        else:
            items.append({"period": "日线结构", "signal": "箱体震荡", "tone": "neutral"})
    else:
        items.append({"period": "日线结构", "signal": "—", "tone": "neutral"})

    if df_60m is not None and not df_60m.is_empty() and len(df_60m) >= 26:
        a60 = container.technical_engine.analyze(df_60m)
        dif60 = _last_non_null(a60["indicators"].get("macd_dif") or []) or 0.0
        hist60 = _last_non_null(a60["indicators"].get("macd_hist") or []) or 0.0
        if dif60 > 0 and hist60 > 0:
            items.append({"period": "60m MACD", "signal": "零轴红柱", "tone": "up"})
        elif hist60 > 0:
            items.append({"period": "60m MACD", "signal": "金叉修复", "tone": "up"})
        elif dif60 < 0 and hist60 < 0:
            items.append({"period": "60m MACD", "signal": "水下绿柱", "tone": "down"})
        else:
            items.append({"period": "60m MACD", "signal": "死叉回落", "tone": "down"})
    else:
        items.append({"period": "60m MACD", "signal": "—", "tone": "neutral"})

    if df_15m is not None and not df_15m.is_empty() and len(df_15m) >= 12:
        a15 = container.technical_engine.analyze(df_15m)
        rsi15 = _last_non_null(a15["indicators"].get("rsi6") or [])
        c15 = float(df_15m["close"][-1])
        ma15 = _last_non_null(a15["indicators"].get("ma10") or [])
        if rsi15 is not None and rsi15 >= 62 and (ma15 is None or c15 >= ma15):
            items.append({"period": "15m 动能", "signal": f"强势上攻({rsi15:.0f})", "tone": "up"})
        elif rsi15 is not None and rsi15 <= 38:
            items.append({"period": "15m 动能", "signal": f"短线偏弱({rsi15:.0f})", "tone": "down"})
        else:
            items.append(
                {"period": "15m 动能", "signal": f"温和均衡({(rsi15 or 50):.0f})", "tone": "neutral"}
            )
    else:
        items.append({"period": "15m 动能", "signal": "—", "tone": "neutral"})

    # 优先基于最新 quote 快照现算精确 VWAP 偏离；指数无股数 VWAP，改显较今开强弱以免出现无意义横杠
    if norm.is_index:
        if quote and quote.price > 0 and quote.open > 0:
            dv_idx = round((quote.price - quote.open) / quote.open * 100.0, 2)
            idx_txt = f"今开上 {dv_idx:+.2f}%" if dv_idx >= 0 else f"今开下 {dv_idx:+.2f}%"
            items.append({"period": "日内强弱", "signal": idx_txt, "tone": "up" if dv_idx >= 0 else "down"})
        else:
            items.append({"period": "日内强弱", "signal": "指数无VWAP", "tone": "neutral"})
    elif quote and quote.price > 0 and quote.volume > 0 and quote.amount > 0:
        from app.engines.universe import compute_adaptive_vwap

        vw = compute_adaptive_vwap(quote.price, quote.volume, quote.amount, quote.low, quote.high)
        if vw > 0 and abs(vw - quote.price) / quote.price <= 0.35:
            dv = round((quote.price - vw) / vw * 100.0, 2)
            sig_txt = f"均线上 {dv:+.2f}%" if dv >= 0 else f"均线下 {dv:+.2f}%"
            items.append({"period": "分时 VWAP", "signal": sig_txt, "tone": "up" if dv >= 0 else "down"})
        else:
            items.append({"period": "分时 VWAP", "signal": "—", "tone": "neutral"})
    else:
        items.append({"period": "分时 VWAP", "signal": "—", "tone": "neutral"})

    up_cnt = sum(1 for it in items if it["tone"] == "up")
    down_cnt = sum(1 for it in items if it["tone"] == "down")
    summary = (
        f"多头共振 ({up_cnt}/5)"
        if up_cnt >= 4
        else f"偏多结构 ({up_cnt}/5)"
        if up_cnt >= 3
        else f"空头共振 ({down_cnt}/5)"
        if down_cnt >= 4
        else "周期分歧"
    )
    return {"symbol": norm.standard, "summary": summary, "items": items}
