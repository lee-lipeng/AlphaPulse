"""共享业务数据查询门面（Data Facade）。

将原本散落在 `api/v1/market.py`、`api/v1/watchlist.py`、`api/v1/research.py` 路由函数内的
聚合查询逻辑抽离为可复用的纯异步服务函数，实现：
1. Web 页面接口、内部 AI Function Calling、外部 MCP Server 与 Open REST Tool API 100% 共享同一套数据口径与热缓存；
2. 统一支持中文证券简称/拼音首字母/任意格式代码到标准证券代码 (`000001.SZ`) 的智能解析。
"""

from __future__ import annotations

import asyncio
import re
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

import httpx
from sqlalchemy import or_, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.http import shared_http_pool
from app.core.symbol import (
    CORE_INDICES,
    NormalizedSymbol,
    calc_limit_prices,
    normalize_symbol,
    normalize_theme_name,
)
from app.engines.market_sync import MAINSTREAM_ETFS
from app.providers.router import AllProvidersFailedError
from app.storage.models import Security, SecurityConcept, WatchlistItem

if TYPE_CHECKING:
    from app.container import AppContainer

_ETF_NAME_TO_SYM: dict[str, str] = {name: sym for sym, name, _ in MAINSTREAM_ETFS}
_INDEX_NAME_TO_SYM: dict[str, str] = {name: sym for sym, name in CORE_INDICES.items()}


def _get_universe_maps() -> tuple[dict[str, str], dict[str, str]]:
    """延迟加载短线核心池映射，彻底避免与 `engines.short_term` 发生循环导入。"""
    from app.engines.short_term import UNIVERSE_NAME_MAP, UNIVERSE_THEME_MAP

    return UNIVERSE_NAME_MAP, UNIVERSE_THEME_MAP
_INDEX_ALIASES: dict[str, str] = {
    "大盘": "000001.SH",
    "沪指": "000001.SH",
    "上证": "000001.SH",
    "深指": "399001.SZ",
    "深成指": "399001.SZ",
    "创业板": "399006.SZ",
    "科创50": "000688.SH",
    "沪深300": "000300.SH",
    "中证500": "000905.SH",
    "中证1000": "000852.SH",
    "中证2000": "563300.SH",
    "北证50": "899050.BJ",
    "微盘股": "399303.SZ",
}
_CODE_HINT_RE = re.compile(r"^(?:SH|SZ|BJ)?\d{6}(?:\.(?:SH|SZ|BJ))?$", re.IGNORECASE)


async def resolve_symbol_or_name(container: AppContainer, raw: str) -> tuple[str, str]:
    """将任意证券代码、中文名称或拼音缩写解析为 (标准代码, 证券名称)。

    支持输入示例：
    - 标准/非标准代码：`600519.SH`、`600519`、`sh600519`、`000001.SH`
    - 中文简称：`贵州茅台`、`茅台`、`宁德时代`、`沪深300`、`上证指数`、`沪深300ETF`
    - 拼音缩写：`gzmt`、`ndsd`
    """
    text = (raw or "").strip()
    if not text:
        raise ValueError("证券代码或名称不能为空")

    upper = text.upper()
    # 1. 直接命中常见指数别名或标准代码格式
    if upper in CORE_INDICES:
        return upper, CORE_INDICES[upper]
    if text in _INDEX_ALIASES:
        sym = _INDEX_ALIASES[text]
        return sym, CORE_INDICES.get(sym, text)
    if text in _INDEX_NAME_TO_SYM:
        sym = _INDEX_NAME_TO_SYM[text]
        return sym, text

    universe_name_map, _ = _get_universe_maps()
    universe_name_to_sym = {name: sym for sym, name in universe_name_map.items()}

    if _CODE_HINT_RE.match(upper):
        is_index = upper in CORE_INDICES or upper.startswith("399")
        norm = normalize_symbol(text, is_index=is_index)
        return norm.standard, (
            CORE_INDICES.get(norm.standard)
            or universe_name_map.get(norm.standard)
            or norm.standard
        )

    # 2. 精确匹配内置 ETF / 核心池名称
    if text in _ETF_NAME_TO_SYM:
        return _ETF_NAME_TO_SYM[text], text
    if text in universe_name_to_sym:
        return universe_name_to_sym[text], text

    # 3. 查询本地 SQLite 全市场证券目录（精确名称优先，再模糊名称/拼音）
    db = getattr(container, "db", None)
    if db is not None:
        async with db.session() as sess:
            exact = await sess.scalar(select(Security).where(Security.name == text).limit(1))
            if exact is not None:
                return exact.symbol, exact.name

            like_pat = f"%{text}%"
            lower_pat = f"%{text.lower()}%"
            rows = (
                await sess.execute(
                    select(Security)
                    .where(
                        or_(
                            Security.name.ilike(like_pat),
                            Security.pinyin_abbr.ilike(lower_pat),
                            Security.code.ilike(like_pat),
                            Security.symbol.ilike(like_pat),
                        )
                    )
                    .order_by(Security.is_index.desc(), Security.code.asc())
                    .limit(10)
                )
            ).scalars().all()
            if rows:
                # 优先选择名称最短且包含关键词的精确匹配（如“茅台”优先匹配“贵州茅台”）
                best = sorted(
                    rows,
                    key=lambda r: (
                        0 if r.name == text else 1,
                        0 if text in r.name else 1,
                        len(r.name),
                    ),
                )[0]
                return best.symbol, best.name

    # 4. 内存兜底模糊匹配内置池与 ETF 名称
    for name_map in (_INDEX_NAME_TO_SYM, _ETF_NAME_TO_SYM, universe_name_to_sym):
        for name, sym in name_map.items():
            if text in name:
                return sym, name

    # 5. 最后尝试直接按标准代码规则规范化（无效则抛出清晰 ValueError）
    norm = normalize_symbol(text, is_index=upper.startswith("399"))
    return norm.standard, norm.standard


async def query_core_indices(container: AppContainer) -> dict[str, Any]:
    """获取 A 股核心大盘与宽基指数实时快照（带 4-30 秒热缓存与微缩分时曲线）。"""
    cache_key = "market:core_indices"
    cached = await container.cache.get(cache_key)
    if cached is not None:
        return cached

    index_symbols = list(CORE_INDICES.keys())
    quotes, source = await container.data_router.fetch_spot_quotes(index_symbols)
    quote_map = {q.symbol: q.model_dump(mode="json") for q in quotes}

    spark_cache_key = "market:core_indices:sparklines"
    spark_map: dict[str, list[float]] | None = await container.cache.get(spark_cache_key)
    if spark_map is None:
        spark_map = {}

        async def _pull_spark(sym: str) -> tuple[str, list[float]]:
            try:
                bars, _ = await asyncio.wait_for(
                    container.data_router.fetch_period_bars(sym, period="1m", count=240, is_index=True),
                    timeout=2.8,
                )
                if not bars:
                    return sym, []
                step = max(1, len(bars) // 40)
                pts = [
                    round(float(b["close"]), 2)
                    for b in bars[::step]
                    if float(b.get("close") or 0) > 0
                ]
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
        await container.cache.set(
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
    await container.cache.set(cache_key, payload, ttl_seconds=ttl)
    return payload


async def query_search_securities(
    container: AppContainer, q: str = "", limit: int = 20
) -> dict[str, Any]:
    """全局极速证券目录检索（支持代码、中文名称或拼音首字母缩写）。"""
    keyword = q.strip()
    lim = max(1, min(int(limit), 50))
    async with container.db.session() as sess:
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
        stmt = stmt.order_by(Security.is_index.desc(), Security.code.asc()).limit(lim)
        rows = (await sess.execute(stmt)).scalars().all()

    return {
        "query": keyword,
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
        ],
    }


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
            quotes, _ = await container.data_router.fetch_spot_quotes([norm.standard])
            return quotes[0] if quotes else None
        except Exception:  # noqa: BLE001
            return None

    async def _load_sec_meta() -> Security | None:
        if getattr(container, "db", None) is None:
            return None
        async with container.db.session() as sess:
            return await sess.scalar(select(Security).where(Security.symbol == norm.standard))

    kline_task = container.market_sync.ensure_period_bars(
        norm.standard,
        period=period,
        limit=limit,
        adjust=adjust,
        force_refresh=force_refresh,
    )
    (df, bar_source), quote_obj, sec = await asyncio.gather(
        kline_task,
        _fetch_quote_safe(),
        _load_sec_meta(),
    )

    if period == "day" and quote_obj is not None and adjust == "qfq":
        eff_td = trading_calendar.effective_data_trading_day()
        px = float(getattr(quote_obj, "price", 0.0) or 0.0)
        amt = float(getattr(quote_obj, "amount", 0.0) or 0.0)
        had_settled_eff_td = (
            not df.is_empty()
            and "trade_date" in df.columns
            and df["trade_date"][-1] == eff_td
            and abs(float(df["close"][-1]) - round(px, 4)) <= 1e-4
            and abs(float(df["amount"][-1]) - amt) <= 1.0
        )
        df = container.market_sync.fuse_live_quote_into_df(
            df,
            quote_obj,
            is_index=norm.is_index,
            persist_post_market=False,
        )
        sym = str(getattr(quote_obj, "symbol", "") or norm.standard)
        if (
            not had_settled_eff_td
            and getattr(container, "lake", None) is not None
            and trading_calendar.is_post_close_of_day()
            and px > 0
            and amt > 0
            and sym
        ):
            op = float(getattr(quote_obj, "open", 0.0) or 0.0) or px
            hi = max(float(getattr(quote_obj, "high", 0.0) or 0.0), op, px)
            lo_raw = float(getattr(quote_obj, "low", 0.0) or 0.0)
            lo = min(lo_raw, op, px) if lo_raw > 0 else min(op, px)
            vol = float(getattr(quote_obj, "volume", 0.0) or 0.0)
            pct = float(getattr(quote_obj, "pct_chg", 0.0) or 0.0)
            turn = getattr(quote_obj, "turnover_rate", None)
            row_dict: dict[str, Any] = {
                "symbol": sym,
                "trade_date": eff_td,
                "open": round(op, 4),
                "high": round(hi, 4),
                "low": round(lo, 4),
                "close": round(px, 4),
                "volume": vol,
                "amount": amt,
                "pct_chg": round(pct, 2),
            }
            if not norm.is_index:
                row_dict["turnover_rate"] = round(float(turn), 2) if turn is not None else None
                row_dict["adj_factor"] = 1.0
            try:
                await container.lake.run_async(
                    container.lake.upsert_daily_bars, [row_dict], is_index=norm.is_index
                )
            except Exception:  # noqa: BLE001
                pass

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
    if period != "day":
        try:
            day_df, _ = await container.market_sync.ensure_daily_bars(
                norm.standard, limit=180, adjust="qfq", force_refresh=False
            )
            if not day_df.is_empty() and "trade_date" in day_df.columns and "close" in day_df.columns:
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

    norm_industry = normalize_theme_name(sec.industry if sec and sec.industry else "")

    async def _load_concepts_fast() -> list[str]:
        if norm.is_index:
            return []
        try:
            if getattr(container, "db", None) is not None:
                async with container.db.session() as sess:
                    rows = (
                        await sess.execute(
                            select(SecurityConcept.concept_name)
                            .where(SecurityConcept.symbol == norm.standard)
                            .limit(10)
                        )
                    ).scalars().all()
                cleaned = [
                    normalize_theme_name(str(r).strip()) for r in rows if str(r).strip()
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
        if norm.standard in universe_theme_map:
            th_fb = normalize_theme_name(universe_theme_map[norm.standard])
            if th_fb and th_fb != norm_industry:
                fallback.append(th_fb)
        return fallback[:4]

    async def _scan_risk_fast() -> dict[str, Any] | None:
        if norm.is_index or getattr(container, "risk_engine", None) is None:
            return None
        try:
            return await asyncio.wait_for(
                container.risk_engine.scan_stock_risk(norm.standard, spot=quote_obj),
                timeout=1.8,
            )
        except Exception:  # noqa: BLE001
            return None

    async def _load_events_fast() -> list[dict[str, Any]]:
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

    risk_radar, events, concepts = await asyncio.gather(
        _scan_risk_fast(), _load_events_fast(), _load_concepts_fast()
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


async def query_intraday_ticks(
    container: AppContainer, symbol: str, limit: int = 50
) -> dict[str, Any]:
    """获取个股当日最新逐笔成交与主力大单流。"""
    resolved_sym, _ = await resolve_symbol_or_name(container, symbol)
    upper_sym = resolved_sym.strip().upper()
    is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
    norm = normalize_symbol(resolved_sym, is_index=is_index)
    lim = max(10, min(int(limit), 100))

    cache_key = f"market:ticks:{norm.standard}:{lim}"
    cached = await container.cache.get(cache_key)
    if cached is not None:
        return cached

    items: list[dict[str, Any]] = []
    source = "unavailable"
    get_prov = getattr(container.data_router, "get_provider", None)
    tencent_provider = get_prov("tencent") if callable(get_prov) else None
    if tencent_provider is not None and hasattr(tencent_provider, "fetch_intraday_ticks"):
        items, source = await tencent_provider.fetch_intraday_ticks(norm.standard, limit=lim)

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
    await container.cache.set(cache_key, payload, ttl_seconds=ttl)
    return payload


async def query_multi_period_resonance(container: AppContainer, symbol: str) -> dict[str, Any]:
    """并发轻量汇总标的五重多周期共振状态条（周线 / 日线 / 60m MACD / 15m 动能 / 分时 VWAP）。"""
    resolved_sym, _ = await resolve_symbol_or_name(container, symbol)
    upper_sym = resolved_sym.strip().upper()
    is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
    norm = normalize_symbol(resolved_sym, is_index=is_index)

    cache_key = f"market:resonance:{norm.standard}"
    cached = await container.cache.get(cache_key)
    if cached is not None:
        return cached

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
    payload = {"symbol": norm.standard, "summary": summary, "items": items}
    ttl = 18.0 if trading_calendar.is_market_live() else 120.0
    await container.cache.set(cache_key, payload, ttl_seconds=ttl)
    return payload


def recent_quarterly_report_periods(
    ref_date: date | None = None, count: int = 5
) -> list[str]:
    """按当前日期动态生成最近 N 个候选财报季（格式 YYYY-Q），避免硬编码年份过期。"""
    d = ref_date or datetime.now(CN_TZ).date()
    year = d.year
    quarter = min(4, max(1, (d.month - 1) // 3 + 1))
    out: list[str] = []
    for _ in range(max(1, int(count))):
        out.append(f"{year}-{quarter}")
        quarter -= 1
        if quarter < 1:
            quarter = 4
            year -= 1
    return out


def _safe_round_float(val: Any, digits: int = 2) -> float | None:
    if val is None or val == "" or val == "--":
        return None
    try:
        f = float(val)
        if f != f:  # NaN
            return None
        return round(f, digits)
    except (TypeError, ValueError):
        return None


def parse_eastmoney_zyzb_financials(row: dict[str, Any]) -> dict[str, Any]:
    """解析东方财富公开 F10 主要财务指标（ZYZBAjaxNew / RPT_F10_FINANCE_MAINFINADATA）为统一结构。"""
    period_raw = (
        row.get("REPORT_DATE_NAME")
        or row.get("REPORT_DATE")
        or row.get("REPORTDATE")
        or ""
    )
    period_str = str(period_raw).strip()[:16]
    fin = {
        "report_period": period_str,
        "roe": _safe_round_float(
            row.get("ROEJQ") if row.get("ROEJQ") is not None else row.get("ROE_DILUTED"), 2
        ),
        "gross_margin": _safe_round_float(row.get("XSMLL"), 2),
        "net_margin": _safe_round_float(row.get("XSJLL"), 2),
        "revenue_yoy": _safe_round_float(
            row.get("TOTALOPERATEREVETZ")
            if row.get("TOTALOPERATEREVETZ") is not None
            else row.get("YYSRTBZZ"),
            2,
        ),
        "net_profit_yoy": _safe_round_float(
            row.get("PARENTNETPROFITTZ")
            if row.get("PARENTNETPROFITTZ") is not None
            else row.get("GSJLRTBZZ"),
            2,
        ),
        "deduct_net_profit_yoy": _safe_round_float(row.get("KCFJCXSYJLRTZ"), 2),
        "debt_to_asset": _safe_round_float(row.get("ZCFZL"), 2),
        "eps": _safe_round_float(row.get("EPSJB"), 3),
        "operating_cf_per_share": _safe_round_float(row.get("MGJYXJJE"), 3),
    }
    if any(v is not None for k, v in fin.items() if k != "report_period"):
        return fin
    return {}


async def _fetch_eastmoney_f10_financials(norm: NormalizedSymbol) -> dict[str, Any]:
    """零 API Key 免密拉取东方财富 F10 最新季度核心财务指标（支持双公开接口兜底）。"""
    em_code = f"{norm.exchange.value}{norm.code}"
    client = shared_http_pool.get_client()
    headers = {"Referer": "https://emweb.securities.eastmoney.com/"}

    # 通道 1：东财 F10 主要指标 JSON 接口
    try:
        resp = await client.get(
            "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/ZYZBAjaxNew",
            params={"type": "0", "code": em_code},
            headers=headers,
            timeout=httpx.Timeout(4.0, connect=1.8),
        )
        if resp.status_code == 200:
            payload = resp.json()
            rows = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(rows, list) and rows:
                parsed = parse_eastmoney_zyzb_financials(rows[0])
                if parsed:
                    return parsed
    except Exception:  # noqa: BLE001
        pass

    # 通道 2：东财数据中心 RPT_F10_FINANCE_MAINFINADATA 公开备源
    try:
        resp2 = await client.get(
            "https://datacenter-web.eastmoney.com/api/data/v1/get",
            params={
                "reportName": "RPT_F10_FINANCE_MAINFINADATA",
                "columns": (
                    "REPORT_DATE_NAME,REPORT_DATE,ROEJQ,XSMLL,XSJLL,"
                    "TOTALOPERATEREVETZ,PARENTNETPROFITTZ,KCFJCXSYJLRTZ,ZCFZL,EPSJB,MGJYXJJE"
                ),
                "filter": f'(SECUCODE="{norm.standard}")',
                "pageNumber": "1",
                "pageSize": "1",
                "sortTypes": "-1",
                "sortColumns": "REPORT_DATE",
            },
            headers=headers,
            timeout=httpx.Timeout(4.0, connect=1.8),
        )
        if resp2.status_code == 200:
            payload2 = resp2.json()
            rows2 = ((payload2.get("result") or {}).get("data")) if isinstance(payload2, dict) else None
            if isinstance(rows2, list) and rows2:
                parsed2 = parse_eastmoney_zyzb_financials(rows2[0])
                if parsed2:
                    return parsed2
    except Exception:  # noqa: BLE001
        pass

    return {}


async def query_stock_fundamentals(container: AppContainer, symbol: str) -> dict[str, Any]:
    """获取个股实时估值（PE/PB/PS/PCF）与最新财报核心指标（扶摇可选优先 + 东财 F10 免密兜底）。"""
    resolved_sym, _ = await resolve_symbol_or_name(container, symbol)
    upper_sym = resolved_sym.strip().upper()
    is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
    norm = normalize_symbol(resolved_sym, is_index=is_index)

    if norm.is_index or norm.board.value in ("index", "etf"):
        return {
            "symbol": norm.standard,
            "is_equity": False,
            "source": "none",
            "financials_source": "none",
            "valuation": None,
            "financials": None,
        }

    cache_key = f"fundamentals:v2:{norm.standard}"
    cache_obj = getattr(container, "cache", None)
    if cache_obj is not None:
        cached = await cache_obj.get(cache_key)
        if cached is not None:
            return cached

    valuation: dict[str, Any] = {}
    financials: dict[str, Any] = {}
    source = "spot_fallback"
    financials_source = "unavailable"

    fuyao = getattr(container, "fuyao_mcp", None)
    if fuyao is not None and fuyao.is_configured:
        try:
            v_res = await fuyao.call_tool(
                "a-share",
                "get_a_share_valuations_snapshot",
                {"thscodes": norm.standard},
                timeout=5.0,
            )
            v_items = ((v_res.get("data") or {}).get("item")) or []
            if v_items:
                v0 = v_items[0]
                valuation = {
                    "pe_ttm": _safe_round_float(v0.get("pe_ttm"), 2),
                    "pe_mrq": _safe_round_float(v0.get("pe_mrq"), 2),
                    "pb_mrq": _safe_round_float(v0.get("pb_mrq"), 2),
                    "ps_ttm": _safe_round_float(v0.get("ps_ttm"), 2),
                    "pcf_ttm": _safe_round_float(v0.get("pcf_ttm"), 2),
                }
                source = "fuyao_official"
        except Exception:  # noqa: BLE001
            pass

        for rep in recent_quarterly_report_periods(count=5):
            try:
                f_res = await fuyao.call_tool(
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
                        "roe": _safe_round_float(
                            f0.get("roe") or f0.get("roe_diluted") or f0.get("weighted_roe"), 2
                        ),
                        "gross_margin": _safe_round_float(
                            f0.get("gross_profit_margin") or f0.get("gross_margin"), 2
                        ),
                        "net_margin": _safe_round_float(
                            f0.get("net_profit_margin") or f0.get("net_margin"), 2
                        ),
                        "revenue_yoy": _safe_round_float(
                            f0.get("revenue_yoy") or f0.get("operating_revenue_yoy"), 2
                        ),
                        "net_profit_yoy": _safe_round_float(
                            f0.get("net_profit_yoy") or f0.get("net_income_yoy"), 2
                        ),
                        "debt_to_asset": _safe_round_float(
                            f0.get("debt_to_asset_ratio") or f0.get("asset_liability_ratio"), 2
                        ),
                    }
                    if any(v is not None for k, v in financials.items() if k != "report_period"):
                        financials_source = "fuyao_official"
                        break
                    financials = {}
            except Exception:  # noqa: BLE001
                continue

    # 免密零配置兜底：优先从东财公开 F10 获取最新季度财报指标
    if not financials:
        em_fin = await _fetch_eastmoney_f10_financials(norm)
        if em_fin:
            financials = em_fin
            financials_source = "eastmoney_f10"

    if not valuation:
        try:
            quotes, q_src = await container.data_router.fetch_spot_quotes([norm.standard])
            if quotes:
                q0 = quotes[0]
                tot_mv = (
                    round(q0.total_mv / 1e8, 2)
                    if (q0.total_mv and q0.total_mv > 1e6)
                    else _safe_round_float(q0.total_mv, 2)
                )
                circ_mv = (
                    round(q0.circ_mv / 1e8, 2)
                    if (q0.circ_mv and q0.circ_mv > 1e6)
                    else _safe_round_float(q0.circ_mv, 2)
                )
                valuation = {
                    "pe_ttm": _safe_round_float(q0.pe_ttm, 2),
                    "pb_mrq": _safe_round_float(q0.pb, 2),
                    "total_mv_yi": tot_mv,
                    "circ_mv_yi": circ_mv,
                }
                source = q_src
        except Exception:  # noqa: BLE001
            pass

    # 若实时行情仍缺 PE/PB，从 DuckDB 最新估值横截面补齐
    lake = getattr(container, "lake", None)
    if lake is not None and (not valuation or valuation.get("pe_ttm") is None):
        try:
            val_map = await lake.run_async(lake.get_latest_valuations, [norm.standard])
            if norm.standard in val_map:
                lv = val_map[norm.standard]
                valuation.setdefault("pe_ttm", _safe_round_float(lv.get("pe_ttm"), 2))
                if valuation.get("pe_ttm") is None:
                    valuation["pe_ttm"] = _safe_round_float(lv.get("pe_ttm"), 2)
                if valuation.get("pb_mrq") is None:
                    valuation["pb_mrq"] = _safe_round_float(lv.get("pb"), 2)
                if valuation.get("total_mv_yi") is None and lv.get("total_mv"):
                    raw_mv = float(lv["total_mv"])
                    valuation["total_mv_yi"] = round(raw_mv / 1e8, 2) if raw_mv > 1e6 else round(raw_mv, 2)
                if source == "spot_fallback":
                    source = "duckdb_valuation"
        except Exception:  # noqa: BLE001
            pass

    result = {
        "symbol": norm.standard,
        "is_equity": True,
        "source": source,
        "financials_source": financials_source,
        "valuation": valuation or None,
        "financials": financials or None,
    }
    if cache_obj is not None:
        await cache_obj.set(cache_key, result, ttl_seconds=21600.0 if financials else 300.0)
    return result


async def query_watchlist(container: AppContainer, group_name: str = "") -> dict[str, Any]:
    """获取自选股列表并自动聚合最新实时盘口快照。"""
    async with container.db.session() as sess:
        stmt = select(WatchlistItem).order_by(
            WatchlistItem.group_name, WatchlistItem.sort_order, WatchlistItem.id
        )
        if group_name.strip():
            stmt = stmt.where(WatchlistItem.group_name == group_name.strip())
        rows = (await sess.execute(stmt)).scalars().all()

    symbols = list({r.symbol for r in rows})
    quote_map: dict[str, dict[str, Any]] = {}
    quote_source = "none"
    if symbols:
        try:
            quotes, quote_source = await container.data_router.fetch_spot_quotes(symbols)
            quote_map = {q.symbol: q.model_dump(mode="json") for q in quotes}
        except AllProvidersFailedError:
            quote_source = "unavailable"

    universe_name_map, _ = _get_universe_maps()
    items = []
    for r in rows:
        q = quote_map.get(r.symbol)
        q_name = (q.get("name") or "").strip() if q else ""
        if q_name.isdigit():
            q_name = ""
        resolved_name = (
            q_name
            or (r.name if r.name and not r.name.isdigit() else "")
            or universe_name_map.get(r.symbol)
            or CORE_INDICES.get(r.symbol)
            or r.symbol
        )
        items.append(
            {
                "id": r.id,
                "symbol": r.symbol,
                "name": resolved_name,
                "group_name": r.group_name,
                "note": r.note,
                "alert_above": r.alert_above,
                "alert_below": r.alert_below,
                "quote": q,
            }
        )
    return {"quote_source": quote_source, "items": items}


async def enrich_portfolio_payload(container: AppContainer, pf: dict[str, Any]) -> dict[str, Any]:
    """统一为模拟持仓响应挂载移动止盈教练与隐性赛道集中度评估。"""
    positions = pf.get("positions") or []
    q_map: dict[str, Any] = {}
    if positions:
        try:
            qs, _ = await container.data_router.fetch_spot_quotes([p["symbol"] for p in positions])
            q_map = {q.symbol: q for q in qs}
        except Exception:  # noqa: BLE001
            q_map = {}
    pf["exit_coach"] = await container.trade_advisor.evaluate_portfolio_exits(positions, q_map)
    pf["concentration_report"] = await container.trade_advisor.evaluate_hidden_sector_concentration(
        positions, float(pf.get("total_capital") or 0.0)
    )
    pf["quant_risk"] = await container.trade_advisor.evaluate_portfolio_quant_risk(
        positions,
        float(pf.get("total_capital") or 0.0),
        regime_cap_pct=float(pf.get("regime_cap_pct") or 70.0),
    )
    return pf


async def query_enriched_portfolio(container: AppContainer) -> dict[str, Any]:
    """获取包含实时盈亏、移动止盈教练、情绪仓位体检与隐性赛道集中度的完整模拟持仓账本。"""
    sent_score: float | None = None
    sent_stage = ""
    try:
        cached_sent = await container.cache.get("short_term:sentiment_ladder")
        if cached_sent and isinstance(cached_sent, dict):
            s = cached_sent.get("sentiment") or {}
            sent_score = float(s.get("score")) if s.get("score") is not None else None
            sent_stage = str(s.get("stage") or "")
    except Exception:  # noqa: BLE001
        pass
    pf = await container.risk_engine.get_portfolio_overview(
        sentiment_score=sent_score, sentiment_stage=sent_stage
    )
    return await enrich_portfolio_payload(container, pf)
