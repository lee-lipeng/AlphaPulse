"""行情、标的检索与技术分析 K 线接口（/api/v1/market）。"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import or_, select

from app.container import get_container
from app.core.calendar import trading_calendar
from app.core.symbol import CORE_INDICES, calc_limit_prices, normalize_symbol, normalize_theme_name
from app.engines.short_term import UNIVERSE_NAME_MAP, UNIVERSE_THEME_MAP
from app.providers.router import AllProvidersFailedError
from app.storage.models import Security, SecurityConcept

router = APIRouter(prefix="/market", tags=["行情与技术分析"])


@router.get("/indices")
async def get_core_indices() -> dict[str, Any]:
    """获取 A 股核心大盘与宽基指数实时快照（带 5 秒热缓存保护）。"""
    c = get_container()
    cache_key = "market:core_indices"
    cached = await c.cache.get(cache_key)
    if cached is not None:
        return cached

    index_symbols = list(CORE_INDICES.keys())
    try:
        quotes, source = await c.data_router.fetch_spot_quotes(index_symbols)
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    quote_map = {q.symbol: q.model_dump(mode="json") for q in quotes}

    # DATA-COMP-04：并发拉取 10 大指数日内分时微缩曲线（30s 缓存 + 2s 超时保护，绝不拖慢首页）
    spark_cache_key = "market:core_indices:sparklines"
    spark_map: dict[str, list[float]] | None = await c.cache.get(spark_cache_key)
    if spark_map is None:
        spark_map = {}

        async def _pull_spark(sym: str) -> tuple[str, list[float]]:
            try:
                bars, _ = await asyncio.wait_for(
                    c.data_router.fetch_period_bars(sym, period="1m", count=240, is_index=True),
                    timeout=2.8,
                )
                if not bars:
                    return sym, []
                step = max(1, len(bars) // 40)
                pts = [round(float(b["close"]), 2) for b in bars[::step] if float(b.get("close") or 0) > 0]
                last_c = round(float(bars[-1]["close"]), 2)
                if pts and pts[-1] != last_c:
                    pts.append(last_c)
                return sym, pts
            except Exception:  # noqa: BLE001
                return sym, []

        try:
            spark_pairs = await asyncio.wait_for(
                asyncio.gather(*[_pull_spark(sym) for sym in index_symbols]),
                timeout=3.5,
            )
            spark_map = {sym: pts for sym, pts in spark_pairs if len(pts) >= 3}
        except Exception:  # noqa: BLE001
            spark_map = {}
        await c.cache.set(
            spark_cache_key, spark_map, ttl_seconds=45.0 if spark_map else 5.0
        )

    ordered: list[dict[str, Any]] = []
    for sym in index_symbols:
        if sym in quote_map:
            row = dict(quote_map[sym])
            row["sparkline"] = spark_map.get(sym, [])
            ordered.append(row)
    payload = {
        "session": trading_calendar.get_session().value,
        "is_live": trading_calendar.is_market_live(),
        "source": source,
        "items": ordered,
    }
    ttl = 4.0 if trading_calendar.is_market_live() else 30.0
    await c.cache.set(cache_key, payload, ttl_seconds=ttl)
    return payload


@router.get("/breadth-distribution")
async def get_market_breadth_distribution(
    refresh: bool = Query(False, description="是否强制刷新全市场 5300+ 横截面快照"),
    exclude_st: bool = Query(True, description="是否默认剔除 ST/*ST（与连板情绪及复盘保持口径一致）"),
) -> dict[str, Any]:
    """获取全市场 5300+ A 股 11 档涨跌分布直方图、涨跌幅中位数、黄白线剪刀差与主线拥挤度（OPT-01 & OPT-09 & OPT-10）。"""
    c = get_container()
    return await c.universe_engine.get_market_breadth_distribution(
        exclude_st=exclude_st, force_refresh=refresh
    )


@router.post("/sync-eod")
async def trigger_eod_lake_sync() -> dict[str, Any]:
    """手动触发全市场 5300+ A 股当日 OHLCV 与估值市值批量落湖（OPT-01）。"""
    c = get_container()
    return await c.universe_engine.persist_eod_snapshot_to_lake()


@router.get("/risk-radar/{symbol}")
async def get_stock_risk_radar(symbol: str) -> dict[str, Any]:
    """获取单只标的巨潮资讯（CNINFO）正式公告与红/黄/绿三级排雷诊断（OPT-15）。"""
    c = get_container()
    try:
        return await c.risk_engine.scan_stock_risk(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/quotes")
async def get_batch_quotes(
    symbols: str = Query(..., description="逗号分隔的证券代码列表，例如 600519.SH,300750.SZ"),
) -> dict[str, Any]:
    """批量获取指定证券实时盘口快照。"""
    c = get_container()
    raw_list = [s.strip() for s in symbols.split(",") if s.strip()]
    if not raw_list:
        return {"source": "none", "items": []}
    if len(raw_list) > 120:
        raise HTTPException(status_code=400, detail="单次批量查询上限为 120 只标的")

    try:
        std_list = [normalize_symbol(s).standard for s in raw_list]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        quotes, source = await c.data_router.fetch_spot_quotes(std_list)
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {
        "source": source,
        "session": trading_calendar.get_session().value,
        "items": [q.model_dump(mode="json") for q in quotes],
    }


@router.get("/search")
async def search_securities(
    q: str = Query("", description="支持代码、中文名称或拼音首字母缩写，如 gzmt / 600519 / 茅台"),
    limit: int = Query(20, ge=1, le=50),
) -> dict[str, Any]:
    """全局极速证券搜索接口（服务于 Ctrl+K 命令面板与自选添加）。"""
    c = get_container()
    keyword = q.strip()
    async with c.db.session() as sess:
        stmt = select(Security)
        if keyword:
            like_pat = f"%{keyword}%"
            lower_pat = f"%{keyword.lower()}%"
            stmt = stmt.where(
                or_(
                    Security.symbol.ilike(like_pat),
                    Security.code.ilike(like_pat),
                    Security.name.ilike(like_pat),
                    Security.pinyin_abbr.ilike(lower_pat),
                )
            )
        stmt = stmt.order_by(Security.is_index.desc(), Security.code.asc()).limit(limit)
        rows = (await sess.execute(stmt)).scalars().all()

    return {
        "items": [
            {
                "symbol": r.symbol,
                "code": r.code,
                "name": r.name,
                "pinyin_abbr": r.pinyin_abbr,
                "exchange": r.exchange,
                "board": r.board,
                "industry": r.industry,
                "is_index": r.is_index,
            }
            for r in rows
        ]
    }


@router.get("/kline/{symbol}")
async def get_kline_with_indicators(
    symbol: str,
    period: str = Query(
        "day",
        pattern="^(1m|5m|15m|30m|60m|day|week|month)$",
        description="K线周期: 1m(分时含VWAP)/5m/15m/30m/60m/day/week/month",
    ),
    limit: int = Query(240, ge=30, le=1000, description="返回 K 线根数"),
    adjust: str = Query("qfq", pattern="^(qfq|hfq|none)$", description="复权方式: qfq/hfq/none"),
    force_refresh: bool = Query(False, description="是否强制向免费数据源刷新历史K线"),
) -> dict[str, Any]:
    """获取指定标的多周期 K 线（含分时 VWAP）、全套技术指标、五档盘口、公告排雷与事件打点（OPT-13/14/15）。"""
    c = get_container()
    upper_sym = symbol.strip().upper()
    is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
    try:
        norm = normalize_symbol(symbol, is_index=is_index)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def _fetch_quote_safe() -> Any:
        try:
            quotes, _ = await c.data_router.fetch_spot_quotes([norm.standard])
            return quotes[0] if quotes else None
        except Exception:  # noqa: BLE001
            return None

    async def _load_sec_meta() -> Security | None:
        async with c.db.session() as sess:
            return await sess.scalar(select(Security).where(Security.symbol == norm.standard))

    # 全并行拉取 K 线主序列、实时五档盘口与本地证券元数据，消除串行等待开销
    kline_task = c.market_sync.ensure_period_bars(
        norm.standard,
        period=period,
        limit=limit,
        adjust=adjust,
        force_refresh=force_refresh,
    )
    try:
        (df, bar_source), quote_obj, sec = await asyncio.gather(
            kline_task,
            _fetch_quote_safe(),
            _load_sec_meta(),
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"K 线数据获取失败 ({period}): {exc}") from exc

    # DATA-FIX-02：日线模式下将实时/收盘报价无缝融合至当日最后一根 K 线，确保报价头、K线、均线与筹码获利盘 100% 一致
    if period == "day" and quote_obj is not None and adjust == "qfq":
        df = c.market_sync.fuse_live_quote_into_df(
            df,
            quote_obj,
            is_index=norm.is_index,
            persist_post_market=True,
        )

    quote_dict: dict[str, Any] | None = (
        quote_obj.model_dump(mode="json") if quote_obj is not None else None
    )
    q_name_pre = (quote_dict.get("name") or "").strip() if quote_dict else ""
    if q_name_pre.isdigit():
        q_name_pre = ""
    resolved_name = (
        q_name_pre
        or (sec.name if sec and sec.name else "")
        or UNIVERSE_NAME_MAP.get(norm.standard, "")
        or CORE_INDICES.get(norm.standard, "")
        or norm.standard
    )

    analysis = c.technical_engine.analyze(df, symbol=norm.standard, name=resolved_name)

    # 非日线周期（如分时 1m / 5m / 15m / 30m / 60m）始终保留日线级『筹码分布』与『20/60日关键支撑压力位』，消除跨周期串位失真
    if period != "day":
        try:
            day_df, _ = await c.market_sync.ensure_daily_bars(
                norm.standard, limit=180, adjust="qfq", force_refresh=False
            )
            if quote_obj is not None and not day_df.is_empty():
                day_df = c.market_sync.fuse_live_quote_into_df(
                    day_df, quote_obj, is_index=norm.is_index, persist_post_market=False
                )
            if not day_df.is_empty():
                day_analysis = c.technical_engine.analyze(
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

    norm_industry = normalize_theme_name(sec.industry if sec and sec.industry else "")

    async def _load_concepts_fast() -> list[str]:
        if norm.is_index:
            return []
        try:
            async with c.db.session() as sess:
                rows = (
                    await sess.execute(
                        select(SecurityConcept.concept_name)
                        .where(SecurityConcept.symbol == norm.standard)
                        .limit(10)
                    )
                ).scalars().all()
            cleaned = [
                normalize_theme_name(str(r).strip())
                for r in rows
                if str(r).strip()
            ]
            deduped = [
                c_name
                for c_name in dict.fromkeys(cleaned)
                if c_name and c_name != norm_industry
            ]
            if deduped:
                return deduped[:4]
        except Exception:  # noqa: BLE001
            pass
        fallback: list[str] = []
        if norm.standard in UNIVERSE_THEME_MAP:
            th_fb = normalize_theme_name(UNIVERSE_THEME_MAP[norm.standard])
            if th_fb and th_fb != norm_industry:
                fallback.append(th_fb)
        return fallback[:4]

    async def _scan_risk_fast() -> dict[str, Any] | None:
        if norm.is_index:
            return None
        try:
            return await asyncio.wait_for(
                c.risk_engine.scan_stock_risk(norm.standard, spot=quote_obj),
                timeout=1.8,
            )
        except Exception:  # noqa: BLE001
            return None

    async def _load_events_fast() -> list[dict[str, Any]]:
        if period not in ("day", "week", "month"):
            return []
        try:
            # 仅查询本地已入库快讯关联打点（local_only=True），绝不在 K 线请求内阻塞抓取外网新闻
            news_res = await c.news_engine.get_news_feed(
                symbol=norm.standard, limit=15, local_only=True
            )
            bar_dates = {b["time"] for b in analysis.get("bars", [])}
            last_bar_date = analysis["bars"][-1]["time"] if analysis.get("bars") else ""
            seen_dates: set[str] = set()
            ev_out: list[dict[str, Any]] = []
            for item in news_res.get("items", []):
                ev_date = str(item.get("published_at") or "")[:10]
                if ev_date not in bar_dates:
                    ev_date = last_bar_date
                if not ev_date or ev_date in seen_dates:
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

    risk_radar, events, concepts = await asyncio.gather(
        _scan_risk_fast(), _load_events_fast(), _load_concepts_fast()
    )

    up_limit = 0.0
    down_limit = 0.0
    amplitude_pct: float | None = None
    vwap_est: float | None = None
    if quote_obj and quote_obj.prev_close > 0:
        if not norm.is_index:
            up_limit, down_limit = calc_limit_prices(
                quote_obj.prev_close, norm.standard, resolved_name
            )
        if quote_obj.high > 0 and quote_obj.low > 0:
            amplitude_pct = round(
                (quote_obj.high - quote_obj.low) / quote_obj.prev_close * 100.0, 2
            )
        if quote_obj.volume > 0 and quote_obj.amount > 0:
            raw_vwap = quote_obj.amount / quote_obj.volume
            # 防御性校验：确认 vwap 落在 [low*0.95, high*1.05] 真实合理带内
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
        "up_limit": up_limit,
        "down_limit": down_limit,
        "amplitude_pct": amplitude_pct,
        "vwap": vwap_est,
        "quote": quote_dict,
        "risk_radar": risk_radar,
        "news_events": events,
        **analysis,
    }


@router.get("/ticks/{symbol}")
async def get_intraday_ticks(
    symbol: str,
    limit: int = Query(50, ge=10, le=100, description="返回最新分笔成交条数"),
) -> dict[str, Any]:
    """获取个股当日最新逐笔成交与主力大单流（DATA-COMP-02，免 Key 公开源，无数据返回空列表绝不伪造）。"""
    c = get_container()
    upper_sym = symbol.strip().upper()
    is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
    try:
        norm = normalize_symbol(symbol, is_index=is_index)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    cache_key = f"market:ticks:{norm.standard}:{limit}"
    cached = await c.cache.get(cache_key)
    if cached is not None:
        return cached

    items: list[dict[str, Any]] = []
    source = "unavailable"
    tencent_provider = c.data_router.get_provider("tencent")
    if tencent_provider is not None and hasattr(tencent_provider, "fetch_intraday_ticks"):
        items, source = await tencent_provider.fetch_intraday_ticks(norm.standard, limit=limit)

    large_buy = round(sum(t["amount"] for t in items if t["is_large"] and t["side"] == "B"), 2)
    large_sell = round(sum(t["amount"] for t in items if t["is_large"] and t["side"] == "S"), 2)
    payload = {
        "symbol": norm.standard,
        "source": source,
        "session": trading_calendar.get_session().value,
        "items": items,
        "large_buy_amount": large_buy,
        "large_sell_amount": large_sell,
        "large_net_amount": round(large_buy - large_sell, 2),
    }
    ttl = 3.0 if trading_calendar.is_market_live() else 30.0
    await c.cache.set(cache_key, payload, ttl_seconds=ttl)
    return payload


@router.get("/trade-plan/{symbol}")
async def get_stock_trade_plan(symbol: str) -> dict[str, Any]:
    """获取个股一站式结构化交易作战卡（ADVICE-01：融合大盘闸门+主线身位+三档量化价位带+T+1风险）。"""
    c = get_container()
    try:
        return await c.trade_advisor.build_stock_trade_plan(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/resonance/{symbol}")
async def get_multi_period_resonance(symbol: str) -> dict[str, Any]:
    """并发轻量汇总标的五重多周期共振状态条（周线 / 日线 / 60m MACD / 15m 动能 / 分时相对 VWAP，FIX-08）。"""
    c = get_container()
    upper_sym = symbol.strip().upper()
    is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
    try:
        norm = normalize_symbol(symbol, is_index=is_index)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    cache_key = f"market:resonance:{norm.standard}"
    cached = await c.cache.get(cache_key)
    if cached is not None:
        return cached

    async def _safe_period(period_name: str, lim: int) -> Any:
        try:
            df, _ = await asyncio.wait_for(
                c.market_sync.ensure_period_bars(norm.standard, period=period_name, limit=lim),
                timeout=2.8,
            )
            return df
        except Exception:  # noqa: BLE001
            return None

    async def _safe_quote() -> Any:
        try:
            qs, _ = await asyncio.wait_for(c.data_router.fetch_spot_quotes([norm.standard]), timeout=2.0)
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

    # 1. 周线趋势（基于日线快速重采样，零额外请求）
    if daily_df is not None and not daily_df.is_empty() and len(daily_df) >= 20:
        w_df = c.market_sync._resample_daily_to_period(daily_df, period="week", limit=40)
        w_ana = c.technical_engine.analyze(w_df)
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

    # 2. 日线结构
    if daily_df is not None and not daily_df.is_empty() and len(daily_df) >= 15:
        d_ana = c.technical_engine.analyze(daily_df)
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

    # 3. 60m MACD
    if df_60m is not None and not df_60m.is_empty() and len(df_60m) >= 26:
        a60 = c.technical_engine.analyze(df_60m)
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

    # 4. 15m 动能
    if df_15m is not None and not df_15m.is_empty() and len(df_15m) >= 12:
        a15 = c.technical_engine.analyze(df_15m)
        rsi15 = _last_non_null(a15["indicators"].get("rsi6") or [])
        c15 = float(df_15m["close"][-1])
        ma15 = _last_non_null(a15["indicators"].get("ma10") or [])
        if rsi15 is not None and rsi15 >= 62 and (ma15 is None or c15 >= ma15):
            items.append({"period": "15m 动能", "signal": f"强势上攻({rsi15:.0f})", "tone": "up"})
        elif rsi15 is not None and rsi15 <= 38:
            items.append({"period": "15m 动能", "signal": f"短线偏弱({rsi15:.0f})", "tone": "down"})
        else:
            items.append({"period": "15m 动能", "signal": f"温和均衡({(rsi15 or 50):.0f})", "tone": "neutral"})
    else:
        items.append({"period": "15m 动能", "signal": "—", "tone": "neutral"})

    # 5. 分时相对 VWAP 位置（优先复用环形微结构，零额外请求）
    micro_map = c.universe_engine.get_microstructure_map()
    micro = micro_map.get(norm.standard)
    if micro is not None and micro.vwap > 0:
        dv = micro.dist_vwap_pct
        sig_txt = f"均线上 {dv:+.2f}%" if dv >= 0 else f"均线下 {dv:+.2f}%"
        items.append({"period": "分时 VWAP", "signal": sig_txt, "tone": "up" if dv >= 0 else "down"})
    elif quote and quote.price > 0 and quote.volume > 0 and quote.amount > 0:
        from app.engines.universe import compute_adaptive_vwap

        vw = compute_adaptive_vwap(quote.price, quote.volume, quote.amount, quote.low, quote.high)
        dv = round((quote.price - vw) / vw * 100.0, 2) if vw > 0 else 0.0
        sig_txt = f"均线上 {dv:+.2f}%" if dv >= 0 else f"均线下 {dv:+.2f}%"
        items.append({"period": "分时 VWAP", "signal": sig_txt, "tone": "up" if dv >= 0 else "down"})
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
    payload = {"symbol": norm.standard, "summary": summary, "items": items}
    ttl = 18.0 if trading_calendar.is_market_live() else 120.0
    await c.cache.set(cache_key, payload, ttl_seconds=ttl)
    return payload


@router.get("/fundamentals/{symbol}")
async def get_stock_fundamentals(symbol: str) -> dict[str, Any]:
    """获取个股实时估值（PE/PB/PS/PCF）与最新财报核心指标（优先同花顺扶摇官方估值与财报接口）。"""
    c = get_container()
    upper_sym = symbol.strip().upper()
    is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
    try:
        norm = normalize_symbol(symbol, is_index=is_index)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if norm.is_index or norm.board.value in ("index", "etf"):
        return {
            "symbol": norm.standard,
            "is_equity": False,
            "source": "none",
            "valuation": None,
            "financials": None,
        }

    valuation: dict[str, Any] = {}
    financials: dict[str, Any] = {}
    source = "spot_fallback"

    if c.fuyao_mcp.is_configured:
        try:
            v_res = await c.fuyao_mcp.call_tool(
                "a-share",
                "get_a_share_valuations_snapshot",
                {"thscodes": norm.standard},
                timeout=5.0,
            )
            v_items = ((v_res.get("data") or {}).get("item")) or []
            if v_items:
                v0 = v_items[0]
                valuation = {
                    "pe_ttm": round(float(v0["pe_ttm"]), 2) if v0.get("pe_ttm") is not None else None,
                    "pe_mrq": round(float(v0["pe_mrq"]), 2) if v0.get("pe_mrq") is not None else None,
                    "pb_mrq": round(float(v0["pb_mrq"]), 2) if v0.get("pb_mrq") is not None else None,
                    "ps_ttm": round(float(v0["ps_ttm"]), 2) if v0.get("ps_ttm") is not None else None,
                    "pcf_ttm": round(float(v0["pcf_ttm"]), 2) if v0.get("pcf_ttm") is not None else None,
                }
                source = "fuyao_official"
        except Exception:  # noqa: BLE001
            pass

        # 依次探测最近可用定期报告（2026三季报 -> 2026中报 -> 2025年报）
        for rep in ("2026-3", "2026-2", "2025-4", "2025-3"):
            try:
                f_res = await c.fuyao_mcp.call_tool(
                    "a-share",
                    "get_a_share_financials_indicators",
                    {"thscode": norm.standard, "report": rep},
                    timeout=4.5,
                )
                f_data = f_res.get("data") or {}
                f_items = f_data.get("item") or ([] if not isinstance(f_data, list) else f_data)
                if f_items:
                    f0 = f_items[0] if isinstance(f_items, list) else f_items
                    financials = {
                        "report_period": rep,
                        "roe": f0.get("roe") or f0.get("roe_diluted") or f0.get("weighted_roe"),
                        "gross_margin": f0.get("gross_profit_margin") or f0.get("gross_margin"),
                        "net_margin": f0.get("net_profit_margin") or f0.get("net_margin"),
                        "revenue_yoy": f0.get("revenue_yoy") or f0.get("operating_revenue_yoy"),
                        "net_profit_yoy": f0.get("net_profit_yoy") or f0.get("net_income_yoy"),
                        "debt_to_asset": f0.get("debt_to_asset_ratio") or f0.get("asset_liability_ratio"),
                    }
                    if any(v is not None for k, v in financials.items() if k != "report_period"):
                        break
                    financials = {}
            except Exception:  # noqa: BLE001
                continue

    # 若未拿到扶摇估值，回退腾讯盘口快照中的 PE_TTM / PB / 市值
    if not valuation:
        try:
            quotes, q_src = await c.data_router.fetch_spot_quotes([norm.standard])
            if quotes:
                q0 = quotes[0]
                valuation = {
                    "pe_ttm": q0.pe_ttm,
                    "pb_mrq": q0.pb,
                    "total_mv_yi": q0.total_mv,
                    "circ_mv_yi": q0.circ_mv,
                }
                source = q_src
        except Exception:  # noqa: BLE001
            pass

    return {
        "symbol": norm.standard,
        "is_equity": True,
        "source": source,
        "valuation": valuation or None,
        "financials": financials or None,
    }
