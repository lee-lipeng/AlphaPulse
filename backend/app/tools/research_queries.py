"""资讯与宽基 ETF 的共享查询。页面和助手只在输出范围、展示单位上区分。"""

from typing import Any

from app.core.symbol import CHINEXT_PREFIX, STAR_PREFIXES
from app.tools.security_search import resolve_symbol_or_name


async def _resolve(c: Any, raw: str) -> tuple[str, str]:
    symbol = raw.strip()
    if not symbol:
        return "", ""
    try:
        return await resolve_symbol_or_name(c, symbol)
    except (ValueError, LookupError):
        return symbol, ""


async def query_national_etf(
    c: Any,
    *,
    focus_symbol: str,
    holder_category: str,
    window_days: int,
    report_period: str,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """标的统一解析，汇总按元提供。没有任何份额证据时，不把占位零当作实际净流量。"""
    focus, _ = await _resolve(c, focus_symbol or "510300.SH")
    data = await c.national_etf_engine.get_overview(
        focus_symbol=focus,
        holder_category=holder_category,
        window_days=window_days,
        report_period=report_period,
        force_refresh=force_refresh,
    )
    summary = dict(data.get("summary") or {})
    has_shares = (
        data.get("focus_series")
        or data.get("shares_as_of")
        or any(
            row.get("shares_as_of") or row.get("shares_yi") for row in data.get("etf_matrix") or []
        )
    )
    if not has_shares:
        for key in (
            "total_net_flow_1d",
            "total_net_flow_5d",
            "total_net_flow_20d",
            "total_net_flow_60d",
            "large_cap_5d",
            "mid_small_5d",
            "growth_5d",
        ):
            if summary.get(key) == 0:
                summary[key] = None
    flow = summary.get("total_net_flow_5d")
    summary["total_net_flow_5d_yi"] = flow / 1e8 if flow is not None else None
    return {**data, "summary": summary, "focus_symbol": data.get("focus_symbol") or focus}


async def query_news_feed(
    c: Any,
    *,
    importance: str,
    sentiment: str,
    source: str,
    category: str,
    hide_noise: bool,
    keyword: str,
    symbol: str,
    limit: int,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """精确代码无结果时再按已解析的证券名称检索，并明确标注匹配方式。"""
    code, name = await _resolve(c, symbol)
    filters = dict(
        importance=importance,
        sentiment=sentiment,
        source_filter=source,
        category=category,
        hide_noise=hide_noise,
        limit=limit,
    )
    feed = await c.news_engine.get_news_feed(
        **filters,
        keyword=keyword.strip(),
        symbol=code,
        force_refresh=force_refresh,
    )
    if code and name and name != code and not feed.get("items") and not keyword.strip():
        fallback = await c.news_engine.get_news_feed(**filters, keyword=name, force_refresh=False)
        if fallback.get("items"):
            feed = {**fallback, "matched_by": f"keyword:{name}"}
    if not feed.get("items"):
        return feed
    # 行情映射属于本次读取的快照，不修改新闻引擎的原始缓存。
    feed = {**feed, "items": [dict(row) for row in feed["items"]]}
    # 零额外外网请求：直接利用 MarketUniverseEngine 实时截面为每条资讯的关联股与题材挂载最新涨跌幅和异动前排股
    try:
        q_map = c.universe_engine.get_latest_quotes_map()
        micro_map = c.universe_engine.get_microstructure_map()
        _, ind_map = await c.universe_engine.get_name_and_industry_maps()
        if q_map:
            theme_hot_cache: dict[str, list[dict[str, Any]]] = {}
            for it in feed.get("items") or []:
                live_syms: list[dict[str, Any]] = []
                for sym_s in (it.get("symbols") or [])[:6]:
                    q = q_map.get(sym_s)
                    if q and q.price > 0:
                        m = micro_map.get(sym_s)
                        live_syms.append(
                            {
                                "symbol": sym_s,
                                "name": q.name,
                                "price": round(float(q.price), 2),
                                "pct_chg": round(float(q.pct_chg), 2),
                                "ret_3m": round(float(m.ret_3m), 2) if m else 0.0,
                                "is_limit_up": bool(m.is_at_limit_up) if m else False,
                            }
                        )
                it["live_symbols"] = live_syms
                # 针对 S/A 级催化，自动交叉映射该题材当前 3m 涨速最快/已涨停的 3 只前排股 + 1 只 20cm 弹性股
                hot_mapped: list[dict[str, Any]] = []
                if str(it.get("importance") or "") in ("S", "A"):
                    for th in (it.get("themes") or [])[:2]:
                        if th not in theme_hot_cache:
                            cands = []
                            for s_k, q_k in q_map.items():
                                if q_k.price <= 0 or "ST" in q_k.name.upper():
                                    continue
                                ind_k = ind_map.get(s_k, "")
                                if th in ind_k or (len(th) >= 2 and ind_k and ind_k in th):
                                    m_k = micro_map.get(s_k)
                                    cands.append(
                                        {
                                            "symbol": s_k,
                                            "name": q_k.name,
                                            "theme": th,
                                            "price": round(float(q_k.price), 2),
                                            "pct_chg": round(float(q_k.pct_chg), 2),
                                            "ret_3m": round(float(m_k.ret_3m), 2) if m_k else 0.0,
                                            "is_limit_up": bool(m_k.is_at_limit_up)
                                            if m_k
                                            else False,
                                            "is_20cm": s_k.startswith(
                                                (CHINEXT_PREFIX, *STAR_PREFIXES)
                                            ),
                                        }
                                    )
                            cands.sort(
                                key=lambda x: (x["is_limit_up"], x["ret_3m"], x["pct_chg"]),
                                reverse=True,
                            )
                            top3 = cands[:3]
                            p20 = next((x for x in cands if x["is_20cm"] and x not in top3), None)
                            theme_hot_cache[th] = [*top3, *([p20] if p20 else [])]
                        for hm in theme_hot_cache.get(th, []):
                            if all(x["symbol"] != hm["symbol"] for x in hot_mapped):
                                hot_mapped.append(hm)
                it["hot_mapped_stocks"] = hot_mapped[:4]
    except Exception:  # noqa: BLE001
        pass
    return feed
