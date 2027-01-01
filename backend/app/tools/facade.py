"""共享业务数据查询门面（Data Facade）。

将原本散落在 `api/v1/market.py`、`api/v1/watchlist.py`、`api/v1/research.py` 路由函数内的
聚合查询逻辑抽离为可复用的纯异步服务函数，实现：
1. Web 页面接口、内部 AI Function Calling、外部 MCP Server 与 Open REST Tool API 100% 共享同一套数据口径与热缓存；
2. 统一支持中文证券简称/拼音首字母/任意格式代码到标准证券代码 (`000001.SZ`) 的智能解析。
"""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

import httpx
from sqlalchemy import select

from app.core.calendar import CN_TZ
from app.core.calendar import trading_calendar as trading_calendar
from app.core.http import shared_http_pool
from app.core.symbol import (
    CORE_INDICES,
    NormalizedSymbol,
    normalize_symbol,
)
from app.providers.router import AllProvidersFailedError
from app.storage.models import WATCHLIST_GROUPS_SETTING_KEY as WATCHLIST_GROUPS_SETTING_KEY
from app.storage.models import SystemSetting, WatchlistItem

from .price_queries import _compute_multi_period_resonance as _compute_multi_period_resonance
from .price_queries import query_intraday_ticks as query_intraday_ticks
from .price_queries import query_kline_with_indicators as query_kline_with_indicators
from .price_queries import query_multi_period_resonance as query_multi_period_resonance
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

if TYPE_CHECKING:
    from app.container import AppContainer

DEFAULT_WATCHLIST_GROUP = "自选股"


async def load_custom_watchlist_groups(sess: Any) -> list[str]:
    """读取用户自定义的静态自选分组名称清单（不含默认「自选股」）。"""
    row = await sess.get(SystemSetting, WATCHLIST_GROUPS_SETTING_KEY)
    if not row or not row.value:
        return []
    try:
        parsed = json.loads(row.value)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    out: list[str] = []
    seen: set[str] = {DEFAULT_WATCHLIST_GROUP}
    for item in parsed:
        name = str(item or "").strip()
        if not name or name in ("ALL", "全部") or name in seen:
            continue
        seen.add(name)
        out.append(name[:24])
    return out


async def save_custom_watchlist_groups(sess: Any, groups: list[str]) -> list[str]:
    """持久化用户自定义自选分组列表（自动去重并排除默认组与保留词）。"""
    cleaned: list[str] = []
    seen: set[str] = {DEFAULT_WATCHLIST_GROUP}
    for item in groups:
        name = str(item or "").strip()[:24]
        if not name or name in ("ALL", "全部") or name in seen:
            continue
        seen.add(name)
        cleaned.append(name)
    payload = json.dumps(cleaned, ensure_ascii=False)
    row = await sess.get(SystemSetting, WATCHLIST_GROUPS_SETTING_KEY)
    if row is None:
        sess.add(
            SystemSetting(
                key=WATCHLIST_GROUPS_SETTING_KEY,
                value=payload,
                updated_at=datetime.now(UTC),
            )
        )
    else:
        row.value = payload
        row.updated_at = datetime.now(UTC)
    return cleaned


def compose_watchlist_groups(custom_groups: list[str], item_groups: list[str]) -> list[str]:
    """合并输出有序自选分组列表：始终以默认「自选股」打头，其次用户自定义组，再补齐已有标的分属组。"""
    ordered: list[str] = [DEFAULT_WATCHLIST_GROUP]
    seen: set[str] = {DEFAULT_WATCHLIST_GROUP}
    for name in (*custom_groups, *item_groups):
        clean = str(name or "").strip()
        if not clean or clean in ("ALL", "全部") or clean in seen:
            continue
        seen.add(clean)
        ordered.append(clean)
    return ordered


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
            timeout=httpx.Timeout(2.5, connect=1.2),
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
            timeout=httpx.Timeout(2.5, connect=1.2),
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
        return await cache_obj.get_or_swr(
            cache_key,
            lambda: _compute_stock_fundamentals(container, norm),
            ttl_seconds=21600.0,
            stale_ttl_seconds=86400.0,
            validator=lambda d: bool(d.get("valuation") or d.get("financials")),
        )
    return await _compute_stock_fundamentals(container, norm)


async def _compute_stock_fundamentals(
    container: AppContainer, norm: NormalizedSymbol
) -> dict[str, Any]:
    valuation: dict[str, Any] = {}
    financials: dict[str, Any] = {}
    source = "spot_fallback"
    financials_source = "unavailable"

    fuyao_prov = (
        container.data_router.get_provider("fuyao")
        if getattr(container, "data_router", None) is not None
        else None
    )
    fuyao_mcp = getattr(container, "fuyao_mcp", None)

    financials, financials_source, source, valuation = await _load_fuyao_fundamentals(
        fuyao_mcp, fuyao_prov, norm, financials, financials_source, source, valuation
    )

    # 免密零配置兜底 / 补全：若财务整体缺失或扶摇未返回营收/净利同比，用东财 F10 轻量补齐缺失项
    if not financials:
        em_fin = await _fetch_eastmoney_f10_financials(norm)
        if em_fin:
            financials = em_fin
            financials_source = "eastmoney_f10"
    elif financials.get("revenue_yoy") is None or financials.get("net_profit_yoy") is None:
        try:
            em_patch = await asyncio.wait_for(_fetch_eastmoney_f10_financials(norm), timeout=1.8)
            if em_patch:
                for k in ("revenue_yoy", "net_profit_yoy", "eps", "operating_cf_per_share"):
                    if financials.get(k) is None and em_patch.get(k) is not None:
                        financials[k] = em_patch[k]
        except Exception:  # noqa: BLE001
            pass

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

    return {
        "symbol": norm.standard,
        "is_equity": True,
        "source": source,
        "financials_source": financials_source,
        "valuation": valuation or None,
        "financials": financials or None,
    }


async def _load_fuyao_fundamentals(
    fuyao_mcp,
    fuyao_prov,
    norm: NormalizedSymbol,
    financials: dict[str, Any],
    financials_source,
    source,
    valuation: dict[str, Any],
):
    if (fuyao_prov is not None and fuyao_prov.is_available()) or (
        fuyao_mcp is not None and fuyao_mcp.is_configured
    ):
        from app.providers.builtin.fuyao import parse_fuyao_financial_indicators

        periods_all = recent_quarterly_report_periods(count=5)

        async def _load_fuyao_valuation() -> dict[str, Any]:
            try:
                if (
                    fuyao_prov is not None
                    and fuyao_prov.is_available()
                    and hasattr(fuyao_prov, "fetch_valuations_snapshot")
                ):
                    v_map = await fuyao_prov.fetch_valuations_snapshot([norm.standard])
                    v0 = v_map.get(norm.standard)
                    if v0:
                        return {
                            "pe_ttm": _safe_round_float(v0.get("pe_ttm"), 2),
                            "pe_mrq": _safe_round_float(v0.get("pe_mrq"), 2),
                            "pb_mrq": _safe_round_float(v0.get("pb_mrq"), 2),
                            "ps_ttm": _safe_round_float(v0.get("ps_ttm"), 2),
                            "pcf_ttm": _safe_round_float(v0.get("pcf_ttm"), 2),
                        }
                if fuyao_mcp is not None and fuyao_mcp.is_configured:
                    v_res = await fuyao_mcp.call_tool(
                        "a-share",
                        "get_a_share_valuations_snapshot",
                        {"thscodes": norm.standard},
                        timeout=5.0,
                    )
                    v_items = ((v_res.get("data") or {}).get("item")) or []
                    if v_items:
                        v0 = v_items[0]
                        return {
                            "pe_ttm": _safe_round_float(v0.get("pe_ttm"), 2),
                            "pe_mrq": _safe_round_float(v0.get("pe_mrq"), 2),
                            "pb_mrq": _safe_round_float(v0.get("pb_mrq"), 2),
                            "ps_ttm": _safe_round_float(v0.get("ps_ttm"), 2),
                            "pcf_ttm": _safe_round_float(v0.get("pcf_ttm"), 2),
                        }
            except Exception:  # noqa: BLE001
                pass
            return {}

        async def _load_fuyao_fin_quarter(rep: str) -> dict[str, Any] | None:
            try:
                if (
                    fuyao_prov is not None
                    and fuyao_prov.is_available()
                    and hasattr(fuyao_prov, "fetch_financial_indicators")
                ):
                    parsed = await fuyao_prov.fetch_financial_indicators(norm.standard, rep)
                    if parsed:
                        return parsed
                if fuyao_mcp is not None and fuyao_mcp.is_configured:
                    f_res = await fuyao_mcp.call_tool(
                        "a-share",
                        "get_a_share_financials_indicators",
                        {"thscode": norm.standard, "report": rep},
                        timeout=4.5,
                    )
                    parsed = parse_fuyao_financial_indicators(f_res.get("data") or {}, report=rep)
                    if parsed:
                        return parsed
            except Exception:  # noqa: BLE001
                pass
            return None

        # 优先跳过尚未结束的当季财报（减少无效等待），首轮仅并发拉取估值 + 最近已结束报告期（~300ms）
        periods_closed = periods_all[1:] if len(periods_all) > 1 else periods_all
        val_res, first_fin = await asyncio.gather(
            _load_fuyao_valuation(),
            _load_fuyao_fin_quarter(periods_closed[0]),
        )
        if val_res:
            valuation = val_res
            source = "fuyao_official"
        if first_fin:
            financials = first_fin
            financials_source = "fuyao_official"
        elif len(periods_closed) > 1:
            fin_wave2 = await asyncio.gather(
                *(_load_fuyao_fin_quarter(rep) for rep in periods_closed[1:3])
            )
            for fin_cand in fin_wave2:
                if fin_cand:
                    financials = fin_cand
                    financials_source = "fuyao_official"
                    break
    return financials, financials_source, source, valuation


async def query_watchlist(container: AppContainer, group_name: str = "") -> dict[str, Any]:
    """获取自选股列表、分组清单并自动聚合最新实时盘口快照。"""
    async with container.db.session() as sess:
        custom_groups = await load_custom_watchlist_groups(sess)
        all_item_groups = [
            str(g)
            for g in (await sess.execute(select(WatchlistItem.group_name).distinct())).scalars().all()
            if g
        ]
        stmt = select(WatchlistItem).order_by(
            WatchlistItem.group_name, WatchlistItem.sort_order, WatchlistItem.id
        )
        if group_name.strip():
            stmt = stmt.where(WatchlistItem.group_name == group_name.strip())
        rows = (await sess.execute(stmt)).scalars().all()
    groups = compose_watchlist_groups(custom_groups, all_item_groups)

    symbols = list({r.symbol for r in rows})
    quote_map: dict[str, dict[str, Any]] = {}
    quote_source = "none"
    if symbols:
        try:
            # 行情是附加信息。为首屏聚合的 3 秒预算留出查询、序列化时间，
            # 慢源时仍返回本地分组及标的，页面可继续用行情流补齐报价。
            async with asyncio.timeout(2.0):
                quotes, quote_source = await container.data_router.fetch_spot_quotes(symbols)
            quote_map = {q.symbol: q.model_dump(mode="json") for q in quotes}
        except (AllProvidersFailedError, TimeoutError):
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
    return {"quote_source": quote_source, "items": items, "groups": groups}


async def enrich_portfolio_payload(container: AppContainer, pf: dict[str, Any]) -> dict[str, Any]:
    """统一为模拟持仓响应并行挂载移动止盈教练、隐性赛道集中度与组合量化风控评估。"""
    positions = pf.get("positions") or []
    q_map: dict[str, Any] = {}
    if positions:
        try:
            qs, _ = await container.data_router.fetch_spot_quotes([p["symbol"] for p in positions])
            q_map = {q.symbol: q for q in qs}
        except Exception:  # noqa: BLE001
            q_map = {}
    total_cap = float(pf.get("total_capital") or 0.0)
    regime_cap = float(pf.get("regime_cap_pct") or 70.0)
    exit_coach, conc_report, quant_risk = await asyncio.gather(
        container.trade_advisor.evaluate_portfolio_exits(positions, q_map),
        container.trade_advisor.evaluate_hidden_sector_concentration(positions, total_cap),
        container.trade_advisor.evaluate_portfolio_quant_risk(
            positions, total_cap, regime_cap_pct=regime_cap
        ),
    )
    pf["exit_coach"] = exit_coach
    pf["concentration_report"] = conc_report
    pf["quant_risk"] = quant_risk
    return pf


async def query_enriched_portfolio(container: AppContainer) -> dict[str, Any]:
    """获取包含实时盈亏、移动止盈教练、情绪与总闸门仓位体检及隐性赛道集中度的完整模拟持仓账本。"""
    sent_score: float | None = None
    sent_stage = ""
    gate_cap_pct: float | None = None
    gate_mode = ""
    try:
        cached_sent = await container.cache.get("short_term:sentiment_ladder")
        if cached_sent and isinstance(cached_sent, dict):
            s = cached_sent.get("sentiment") or {}
            sent_score = float(s.get("score")) if s.get("score") is not None else None
            sent_stage = str(s.get("stage") or "")
    except Exception:  # noqa: BLE001
        pass
    try:
        cached_intraday = await container.cache.get("intraday:overview:v2:ALL:1")
        if not cached_intraday:
            cached_intraday = await container.cache.get("intraday:gate:last")
        if not cached_intraday:
            intraday_eng = getattr(container, "intraday_strategy_engine", None)
            if intraday_eng is not None and callable(getattr(intraday_eng, "get_overview", None)):
                # 冷启动缓存未预热时主动复用单飞锁计算实时总闸门，避免首页持仓卡回退默认 70% 与顶部总闸门冲突
                cached_intraday = await asyncio.wait_for(
                    intraday_eng.get_overview(exclude_st=True),
                    timeout=6.0,
                )
        if isinstance(cached_intraday, dict):
            gate = cached_intraday.get("gate") or {}
            if gate.get("position_cap_pct") is not None:
                gate_cap_pct = float(gate["position_cap_pct"])
            gate_mode = str(gate.get("mode") or "")
    except Exception:  # noqa: BLE001
        pass
    pf = await container.risk_engine.get_portfolio_overview(
        sentiment_score=sent_score,
        sentiment_stage=sent_stage,
        gate_cap_pct=gate_cap_pct,
        gate_mode=gate_mode,
    )
    return await enrich_portfolio_payload(container, pf)
