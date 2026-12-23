"""AlphaPulse 全量内置数据工具集注册（覆盖全部 14 个工作台页面、个股/行情/连板/消息/持仓/复盘与远端扶摇 MCP 桥接）。

所有工具注册至 `AlphaPulseToolRegistry` 后，自动同步暴露给：
1. 内部 AI 助手（Function Calling / ReAct 降级）；
2. AlphaPulse MCP Server（Streamable HTTP + stdio）；
3. Open REST Tool Gateway（`/api/v1/tools/*`）。
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from app import __version__
from app.core.calendar import trading_calendar
from app.engines.market_insight import build_deep_market_insight
from app.tools.base import ToolDefinition
from app.tools.facade import (
    query_core_indices,
    query_enriched_portfolio,
    query_intraday_ticks,
    query_kline_with_indicators,
    query_multi_period_resonance,
    query_search_securities,
    query_stock_fundamentals,
    query_watchlist,
    resolve_symbol_or_name,
)
from app.tools.registry import PAGE_TOOL_MAPPING, AlphaPulseToolRegistry, resolve_page_id

if TYPE_CHECKING:
    from app.container import AppContainer


def _last_non_null(values: Any) -> Any:
    if not isinstance(values, list):
        return values
    for item in reversed(values):
        if item is not None:
            return item
    return None


def _compact_pool_item(item: dict[str, Any]) -> dict[str, Any]:
    """提炼涨停/炸板/跌停/昨日涨停池中单只股票的高价值决策字段。"""
    keys = (
        "symbol",
        "name",
        "price",
        "pct_chg",
        "continuous_boards",
        "theme",
        "industry",
        "seal_amount",
        "amount",
        "turnover_rate",
        "first_seal_time",
        "last_seal_time",
        "open_times",
        "broken_count",
        "board_label",
        "board_type",
        "reg_status",
        "prev_boards",
        "open_pct",
        "high_pct",
        "pullback_pct",
        "open_premium_pct",
        "current_pct",
        "dev_10d_pct",
    )
    return {k: item[k] for k in keys if k in item and item[k] is not None and item[k] != ""}


def _compact_quote(q: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(q, dict):
        return None
    return {
        k: v
        for k, v in q.items()
        if k != "sparkline" and v is not None
    }


def register_builtin_tools(registry: AlphaPulseToolRegistry) -> None:
    """向统一工具注册表注入 AlphaPulse 全维度内置数据工具。"""

    # =========================================================================
    # 1. 全局证券检索 & 实时行情 & 市场全景
    # =========================================================================
    async def _search_securities(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        q = str(args.get("query") or args.get("q") or "").strip()
        limit = max(1, min(int(args.get("limit") or 15), 50))
        return await query_search_securities(c, q=q, limit=limit)

    registry.register(
        ToolDefinition(
            name="search_securities",
            label="全市场证券检索",
            category="market",
            description=(
                "按中文简称、拼音首字母或数字代码搜索 A 股、场内 ETF 与核心指数，返回标准证券代码（如 600519.SH）、行业与板块。"
                "当用户提到股票/ETF中文名称而未知标准代码时优先调用。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词，如 贵州茅台 / gzmt / 寒武纪 / 600519 / 沪深300"},
                    "limit": {"type": "integer", "default": 15, "minimum": 1, "maximum": 50},
                },
                "required": ["query"],
            },
            handler=_search_securities,
            pages=("overview", "technical"),
            tags=("search", "symbol", "directory"),
            timeout_sec=10.0,
            summarizer=lambda d: f"检索「{d.get('query', '')}」命中 {len(d.get('items') or [])} 条标的",
        )
    )

    async def _get_spot_quote(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        raw_symbols = args.get("symbols") or args.get("symbol") or ["000001.SH", "600519.SH"]
        if isinstance(raw_symbols, str):
            raw_list = [s.strip() for s in raw_symbols.replace("，", ",").split(",") if s.strip()]
        else:
            raw_list = [str(s).strip() for s in raw_symbols if str(s).strip()]

        resolved_syms: list[str] = []
        resolve_errors: list[dict[str, str]] = []
        for raw in raw_list[:60]:
            try:
                sym, _ = await resolve_symbol_or_name(c, raw)
                if sym not in resolved_syms:
                    resolved_syms.append(sym)
            except Exception as exc:  # noqa: BLE001
                resolve_errors.append({"input": raw, "error": str(exc)})

        if not resolved_syms:
            raise ValueError(f"无法识别有效证券代码或名称: {raw_list}")

        quotes, src = await c.data_router.fetch_spot_quotes(resolved_syms)
        out: dict[str, Any] = {
            "source": src,
            "session": trading_calendar.get_session().value,
            "items": [q.model_dump(mode="json") for q in quotes],
        }
        if resolve_errors:
            out["unresolved"] = resolve_errors
        return out

    registry.register(
        ToolDefinition(
            name="get_spot_quote",
            label="实时盘口行情",
            category="market",
            description=(
                "获取一只或多只 A 股、场内 ETF 或核心指数的实时盘口快照（最新价、涨跌幅、成交额、换手率、量比、五档买卖盘、PE/PB、市值等）。"
                "支持标准代码、6位代码或中文简称（如 ['600519.SH', '宁德时代', '510300']）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "证券代码或中文名称列表，如 ['600519.SH', '300750.SZ'] 或 ['贵州茅台', '寒武纪']",
                    }
                },
                "required": ["symbols"],
            },
            handler=_get_spot_quote,
            pages=("overview", "technical"),
            tags=("quote", "realtime", "spot"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                " · ".join(
                    f"{x.get('name') or x.get('symbol')} {x.get('price')}({float(x.get('pct_chg') or 0):+.2f}%)"
                    for x in (d.get("items") or [])[:3]
                )
                or f"返回 {len(d.get('items') or [])} 条实时行情"
            ),
        )
    )

    async def _get_market_overview(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        exclude_st = bool(args.get("exclude_st", True))
        refresh = bool(args.get("refresh", False))
        idx_task = query_core_indices(c)
        breadth_task = (
            c.universe_engine.get_market_breadth_distribution(
                exclude_st=exclude_st, force_refresh=refresh
            )
            if getattr(c, "universe_engine", None) is not None
            else asyncio.sleep(0, result=None)
        )
        idx_res, breadth_res = await asyncio.gather(idx_task, breadth_task, return_exceptions=True)

        indices_items: list[dict[str, Any]] = []
        session = trading_calendar.get_session().value
        is_live = trading_calendar.is_market_live()
        idx_source = "unavailable"
        if isinstance(idx_res, dict):
            session = idx_res.get("session", session)
            is_live = bool(idx_res.get("is_live", is_live))
            idx_source = str(idx_res.get("source") or "live")
            indices_items = [_compact_quote(it) for it in (idx_res.get("items") or []) if it]

        return {
            "session": session,
            "is_live": is_live,
            "indices_source": idx_source,
            "core_indices": indices_items,
            "breadth_distribution": breadth_res if isinstance(breadth_res, dict) else None,
        }

    registry.register(
        ToolDefinition(
            name="get_market_overview",
            label="市场全景与涨跌分布",
            category="market",
            description=(
                "获取市场全景页核心数据：10 大核心大盘/宽基指数实时点位与涨跌幅，以及全市场 5300+ A 股 11 档涨跌分布直方图、"
                "涨跌家数、涨跌幅中位数、黄白线剪刀差（大盘 vs 微盘）与主线成交额拥挤度。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "exclude_st": {"type": "boolean", "default": True, "description": "涨跌统计是否剔除 ST/*ST"},
                    "refresh": {"type": "boolean", "default": False, "description": "是否强制刷新全市场横截面快照"},
                },
            },
            handler=_get_market_overview,
            pages=("overview",),
            tags=("market", "indices", "breadth", "overview"),
            timeout_sec=25.0,
            summarizer=lambda d: (
                f"核心指数 {len(d.get('core_indices') or [])} 只"
                + (
                    f" · 上涨 {d['breadth_distribution'].get('up_count', 0)} / 下跌 {d['breadth_distribution'].get('down_count', 0)}"
                    f" · 中位数 {d['breadth_distribution'].get('median_pct', 0):+.2f}%"
                    if isinstance(d.get("breadth_distribution"), dict)
                    else ""
                )
            ),
        )
    )

    async def _get_deep_market_insight(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        td = str(args.get("trade_date") or "").strip() or None
        lookback = max(10, min(int(args.get("lookback_days") or 25), 60))
        res = await build_deep_market_insight(c, trade_date=td, lookback_days=lookback)
        # 压缩 series 保留近 15 日给大模型，兼顾上下文精炼与趋势完整性
        return {
            **res,
            "series": (res.get("series") or [])[-15:],
        }

    registry.register(
        ToolDefinition(
            name="get_deep_market_insight",
            label="跨日大盘与情绪深度研判",
            category="market",
            description=(
                "结合近 5/10/20/60 个交易日历史数据深度分析大盘与短线生态：包含主要指数多周期趋势均线结构、量价异象"
                "（放量滞涨/缩量反抽/缩量洗盘/地量磨底）、大小盘风格切换、情绪温度近3/5日变化斜率与30日分位、"
                "连板高度扩张或断层、独家「指数 vs 情绪」顶底背离诊断、近5日题材主线延续性（真主线 vs 快速轮动）、"
                "宽基 ETF 与期权市场宽度暗线印证，以及明日转强/走弱双条件执行剧本。分析大盘走势和情绪周期时应优先调用。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "trade_date": {"type": "string", "description": "可选历史交易日 YYYY-MM-DD，留空默认最新"},
                    "lookback_days": {"type": "integer", "default": 25, "minimum": 10, "maximum": 60},
                },
            },
            handler=_get_deep_market_insight,
            pages=("overview", "sentiment", "trend", "review"),
            tags=("market", "deep_insight", "divergence", "sentiment_cycle", "theme_continuity"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"[{d.get('stance_tag', '-')}] {str(d.get('headline') or '')[:64]}"
            ),
        )
    )

    # =========================================================================
    # 2. 个股深度分析全套工具（K线指标/多周期共振/分笔大单/基本面排雷/交易作战卡/左右侧）
    # =========================================================================
    async def _get_stock_kline_analysis(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "").strip()
        if not symbol:
            raise ValueError("必须提供 symbol 参数（代码或股票名称）")
        period = str(args.get("period") or "day").strip()
        if period not in ("1m", "5m", "15m", "30m", "60m", "day", "week", "month"):
            period = "day"
        adjust = str(args.get("adjust") or "qfq").strip()
        if adjust not in ("qfq", "hfq", "none"):
            adjust = "qfq"
        limit = max(30, min(int(args.get("limit") or 180), 500))
        recent_bars = max(5, min(int(args.get("recent_bars") or 15), 60))
        force_refresh = bool(args.get("force_refresh", False))

        raw = await query_kline_with_indicators(
            c, symbol=symbol, period=period, limit=limit, adjust=adjust, force_refresh=force_refresh
        )
        bars = raw.get("bars") or []
        ind = raw.get("indicators") or {}
        latest_indicators = {k: _last_non_null(v) for k, v in ind.items()}
        risk = raw.get("risk_radar")
        compact_risk = (
            {
                "risk_level": risk.get("risk_level"),
                "label": risk.get("label"),
                "summary": risk.get("summary"),
                "red_flags": risk.get("red_flags"),
                "yellow_flags": risk.get("yellow_flags"),
                "positive_catalysts": risk.get("positive_catalysts"),
            }
            if isinstance(risk, dict)
            else None
        )
        return {
            "symbol": raw.get("symbol"),
            "name": raw.get("name"),
            "board": raw.get("board"),
            "industry": raw.get("industry"),
            "concepts": raw.get("concepts"),
            "period": raw.get("period"),
            "adjust": raw.get("adjust"),
            "bar_source": raw.get("bar_source"),
            "up_limit": raw.get("up_limit"),
            "down_limit": raw.get("down_limit"),
            "amplitude_pct": raw.get("amplitude_pct"),
            "vwap": raw.get("vwap"),
            "quote": _compact_quote(raw.get("quote")),
            "total_bars_loaded": len(bars),
            "recent_bars": bars[-recent_bars:],
            "latest_indicators": latest_indicators,
            "chip_summary": raw.get("chip_summary"),
            "support_resistance_levels": raw.get("levels"),
            "vcp_analysis": raw.get("vcp_analysis"),
            "rs_summary": raw.get("rs_summary"),
            "wyckoff_flags": raw.get("wyckoff_flags"),
            "detected_signals": (raw.get("signals") or [])[-12:],
            "risk_radar": compact_risk,
            "news_events": raw.get("news_events"),
        }

    registry.register(
        ToolDefinition(
            name="get_stock_kline_analysis",
            label="个股 K 线与技术指标",
            category="stock",
            description=(
                "获取单只 A 股/ETF/指数的多周期 K 线走势、实时盘口与五档委买委卖、全套技术指标最新值"
                "（MA/MACD/KDJ/RSI/BOLL/ATR/BIAS/VWAP）、筹码获利盘与成本分布、支撑压力位、技术形态信号、所属行业概念、公告排雷与事件打点。"
                "支持代码或中文名称。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "股票代码或中文名称，如 600519.SH / 贵州茅台 / 510300"},
                    "period": {
                        "type": "string",
                        "enum": ["1m", "5m", "15m", "30m", "60m", "day", "week", "month"],
                        "default": "day",
                        "description": "K 线周期",
                    },
                    "adjust": {
                        "type": "string",
                        "enum": ["qfq", "hfq", "none"],
                        "default": "qfq",
                        "description": "复权方式",
                    },
                    "recent_bars": {
                        "type": "integer",
                        "default": 15,
                        "minimum": 5,
                        "maximum": 60,
                        "description": "返回最近 N 根 K 线明细",
                    },
                    "force_refresh": {"type": "boolean", "default": False},
                },
                "required": ["symbol"],
            },
            handler=_get_stock_kline_analysis,
            pages=("technical",),
            tags=("stock", "kline", "technical", "chip", "indicators"),
            timeout_sec=25.0,
            summarizer=lambda d: (
                f"{d.get('name') or d.get('symbol')}({d.get('symbol')}) "
                + (
                    f"{d['quote'].get('price')} ({float(d['quote'].get('pct_chg') or 0):+.2f}%)"
                    if isinstance(d.get("quote"), dict)
                    else f"{d.get('period')} K线 {d.get('total_bars_loaded', 0)}根"
                )
            ),
        )
    )

    async def _get_stock_intraday_detail(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "").strip()
        if not symbol:
            raise ValueError("必须提供 symbol 参数")
        tick_limit = max(10, min(int(args.get("tick_limit") or 50), 100))
        res_task = query_multi_period_resonance(c, symbol)
        tick_task = query_intraday_ticks(c, symbol, limit=tick_limit)
        res_data, tick_data = await asyncio.gather(res_task, tick_task, return_exceptions=True)

        ticks_clean = None
        if isinstance(tick_data, dict):
            raw_items = tick_data.get("items") or []
            large_items = [t for t in raw_items if t.get("is_large")][-15:]
            ticks_clean = {
                "source": tick_data.get("source"),
                "session": tick_data.get("session"),
                "sample_ticks_count": len(raw_items),
                "large_buy_amount": tick_data.get("large_buy_amount"),
                "large_sell_amount": tick_data.get("large_sell_amount"),
                "large_net_amount": tick_data.get("large_net_amount"),
                "recent_large_ticks": large_items,
                "latest_ticks": raw_items[-10:],
            }
        return {
            "symbol": res_data.get("symbol") if isinstance(res_data, dict) else symbol,
            "multi_period_resonance": res_data if isinstance(res_data, dict) else None,
            "intraday_ticks": ticks_clean,
        }

    registry.register(
        ToolDefinition(
            name="get_stock_intraday_detail",
            label="多周期共振与逐笔大单",
            category="stock",
            description="获取个股五重多周期共振状态（周线/日线/60m MACD/15m 动能/分时 VWAP 相对位置）与当日逐笔成交主力大单买卖净额。",
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "股票代码或中文名称"},
                    "tick_limit": {"type": "integer", "default": 50, "minimum": 10, "maximum": 100},
                },
                "required": ["symbol"],
            },
            handler=_get_stock_intraday_detail,
            pages=("technical",),
            tags=("stock", "resonance", "ticks", "vwap"),
            timeout_sec=18.0,
            summarizer=lambda d: (
                f"{d.get('symbol')} · "
                f"{(d.get('multi_period_resonance') or {}).get('summary', '多周期')} · "
                f"大单净额 {(d.get('intraday_ticks') or {}).get('large_net_amount', 0)}"
            ),
        )
    )

    async def _get_stock_fundamentals_and_risk(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "").strip()
        if not symbol:
            raise ValueError("必须提供 symbol 参数")
        resolved_sym, resolved_name = await resolve_symbol_or_name(c, symbol)
        fund_task = query_stock_fundamentals(c, resolved_sym)
        risk_task = (
            c.risk_engine.scan_stock_risk(resolved_sym)
            if getattr(c, "risk_engine", None) is not None
            else asyncio.sleep(0, result=None)
        )
        fund, risk = await asyncio.gather(fund_task, risk_task, return_exceptions=True)
        return {
            "symbol": resolved_sym,
            "name": (risk.get("name") if isinstance(risk, dict) and risk.get("name") else resolved_name),
            "fundamentals": fund if isinstance(fund, dict) else None,
            "risk_radar": risk if isinstance(risk, dict) else None,
        }

    registry.register(
        ToolDefinition(
            name="get_stock_fundamentals_and_risk",
            label="基本面估值与公告排雷",
            category="stock",
            description=(
                "获取个股实时估值（PE_TTM/PB/PS/PCF/总市值/流通市值）、最新定期财报指标（ROE/毛利率/净利率/营收与净利同比/资产负债率），"
                "以及巨潮资讯（CNINFO）正式公告列表与红/黄/绿三级排雷风控诊断。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "股票代码或中文名称"},
                },
                "required": ["symbol"],
            },
            handler=_get_stock_fundamentals_and_risk,
            pages=("technical",),
            tags=("stock", "fundamentals", "valuation", "risk", "announcements"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"{d.get('name') or d.get('symbol')} · "
                f"{(d.get('risk_radar') or {}).get('label', '估值与排雷已加载')}"
            ),
        )
    )

    async def _get_stock_trade_plan(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "").strip()
        if not symbol:
            raise ValueError("必须提供 symbol 参数")
        resolved_sym, _ = await resolve_symbol_or_name(c, symbol)
        if getattr(c, "trade_advisor", None) is None:
            raise RuntimeError("TradeAdvisorEngine 不可用")
        return await c.trade_advisor.build_stock_trade_plan(resolved_sym)

    registry.register(
        ToolDefinition(
            name="get_stock_trade_plan",
            label="个股交易作战卡",
            category="stock",
            description=(
                "获取个股一站式结构化交易作战卡：融合当前大盘闸门、所属主线题材身位、三档量化介入/止损/目标价位带、盈亏比测算与 T+1 隔夜风险提示。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "股票代码或中文名称"},
                },
                "required": ["symbol"],
            },
            handler=_get_stock_trade_plan,
            pages=("technical",),
            tags=("stock", "trade_plan", "advisor"),
            timeout_sec=22.0,
            summarizer=lambda d: (
                f"{d.get('name') or d.get('symbol')} 作战卡 · {d.get('verdict_label') or d.get('verdict_code') or '已生成'}"
            ),
        )
    )

    async def _analyze_left_right(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "688981.SH").strip()
        resolved_sym, _ = await resolve_symbol_or_name(c, symbol)
        return await c.trend_sides_engine.analyze_left_right(resolved_sym)

    registry.register(
        ToolDefinition(
            name="analyze_left_right",
            label="左右侧双视角评测",
            category="stock",
            description=(
                "对单只 A 股或场内 ETF 执行左侧安全边际（含防接飞刀硬熔断）与右侧趋势动量（含 ATR 止损位、目标位、盈亏比）双视角深度量化评测。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "证券代码或中文名称，如 688981.SH / 贵州茅台"},
                },
                "required": ["symbol"],
            },
            handler=_analyze_left_right,
            pages=("trend", "technical"),
            tags=("stock", "left_right", "trend", "atr"),
            timeout_sec=25.0,
            summarizer=lambda d: (
                f"{d.get('name') or d.get('symbol')} · {d.get('verdict', '')} "
                f"(左 {(d.get('left_side') or {}).get('score', '-')} / 右 {(d.get('right_side') or {}).get('score', '-')})"
            ),
        )
    )

    # =========================================================================
    # 3. 短线核心：连板与情绪、集合竞价、异动与主力资金、盘前作战图、每日复盘
    # =========================================================================
    async def _get_sentiment_cycle(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        exclude_st = bool(args.get("exclude_st", True))
        include_pools = bool(args.get("include_pools", True))
        pool_limit = max(5, min(int(args.get("pool_limit") or 30), 100))
        theme_filter = str(args.get("theme") or "").strip().lower()
        min_boards = max(0, int(args.get("min_boards") or 0))

        data = await c.short_term_engine.get_sentiment_and_ladder(exclude_st=exclude_st)
        pools = data.get("pools") or {}
        lu_all = pools.get("limit_up") or []
        zb_all = pools.get("broken") or []
        dt_all = pools.get("limit_down") or []
        prev_all = pools.get("prev_limit_up") or []

        def _filter_rows(rows: list[dict[str, Any]], check_boards: bool = False) -> list[dict[str, Any]]:
            out_rows: list[dict[str, Any]] = []
            for r in rows:
                if theme_filter:
                    hay = f"{r.get('theme', '')} {r.get('industry', '')} {r.get('name', '')}".lower()
                    if theme_filter not in hay:
                        continue
                if check_boards and min_boards > 0:
                    if int(r.get("continuous_boards") or 1) < min_boards:
                        continue
                out_rows.append(_compact_pool_item(r))
            return out_rows

        lu_filtered = _filter_rows(lu_all, check_boards=True)
        zb_filtered = _filter_rows(zb_all)
        dt_filtered = _filter_rows(dt_all)
        prev_filtered = _filter_rows(prev_all)

        # 完整保留所有连板高度梯队（按连板高度降序），每个梯队保留完整/前 20 只真实连板个股
        raw_ladder = data.get("ladder") or []
        ladder_clean: list[dict[str, Any]] = []
        for grp in raw_ladder:
            lvl = int(grp.get("board_level") or grp.get("boards") or 0)
            stocks_in_grp = grp.get("stocks") or []
            if theme_filter:
                stocks_in_grp = [
                    s
                    for s in stocks_in_grp
                    if theme_filter in f"{s.get('theme', '')} {s.get('name', '')}".lower()
                ]
            if min_boards > 0 and lvl < min_boards:
                continue
            if theme_filter and not stocks_in_grp:
                continue
            ladder_clean.append(
                {
                    "board_level": lvl,
                    "boards": lvl,
                    "label": grp.get("label"),
                    "count": grp.get("count", len(stocks_in_grp)),
                    "promotion_rate": grp.get("promotion_rate"),
                    "stocks": [_compact_pool_item(s) for s in stocks_in_grp[:20]],
                }
            )

        result: dict[str, Any] = {
            "data_status": data.get("data_status"),
            "session": data.get("session"),
            "source": data.get("source"),
            "exclude_st": data.get("exclude_st", exclude_st),
            "lhb_trade_date": data.get("lhb_trade_date"),
            "sentiment": data.get("sentiment"),
            "theme_lifecycles": data.get("theme_lifecycles") or [],
            "regulatory_watch": data.get("regulatory_watch") or [],
            "ladder": ladder_clean,
            "ladder_top": ladder_clean[:5],  # 保持与历史 MCP 字段名兼容
            "limit_up_count": len(lu_all),
            "broken_count": len(zb_all),
            "limit_down_count": len(dt_all),
            "prev_limit_up_count": len(prev_all),
            "dragon_tiger": (data.get("dragon_tiger") or [])[:20],
            "sentiment_history_recent": (data.get("history") or [])[-10:],
        }
        if include_pools:
            result["pools"] = {
                "limit_up": lu_filtered[:pool_limit],
                "broken": zb_filtered[: min(pool_limit, 25)],
                "limit_down": dt_filtered[: min(pool_limit, 25)],
                "prev_limit_up": prev_filtered[: min(pool_limit, 20)],
            }
        return result

    registry.register(
        ToolDefinition(
            name="get_sentiment_cycle",
            label="连板天梯与情绪全景",
            category="short_term",
            description=(
                "获取「连板与情绪」页面全部真实数据：0-100 短线情绪周期温度、六阶段定性、仓位纪律与策略建议；"
                "完整连板天梯各高度全部真实个股与分层晋级率；涨停池、炸板池、跌停池、昨日涨停池真实股票明细；"
                "主线题材生命周期、连板异动监管红线监控、龙虎榜焦点与近期情绪历史曲线。支持按题材关键词和最低连板数过滤。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "exclude_st": {"type": "boolean", "default": True, "description": "是否剔除 ST/*ST 股"},
                    "include_pools": {"type": "boolean", "default": True, "description": "是否返回涨停/炸板/跌停/昨日涨停四池真实明细"},
                    "pool_limit": {"type": "integer", "default": 30, "minimum": 5, "maximum": 100, "description": "单池最多返回个股数量"},
                    "theme": {"type": "string", "default": "", "description": "可选：按题材或行业关键词筛选连板与涨停股"},
                    "min_boards": {"type": "integer", "default": 0, "minimum": 0, "description": "可选：最低连板数过滤（例如 2 表示仅看 2 板及以上连板股）"},
                },
            },
            handler=_get_sentiment_cycle,
            pages=("sentiment", "review"),
            tags=("sentiment", "ladder", "limit_up", "dragon_tiger", "short_term"),
            timeout_sec=30.0,
            summarizer=lambda d: (
                f"情绪 {(d.get('sentiment') or {}).get('score', '-')}分"
                f"({(d.get('sentiment') or {}).get('stage', '-')}) · "
                f"涨停 {d.get('limit_up_count', 0)} / 炸板 {d.get('broken_count', 0)} / "
                f"最高 {(d.get('sentiment') or {}).get('max_continuous_board', 0)}板"
            ),
        )
    )

    async def _get_auction_radar(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        tab = str(args.get("tab") or "all").strip().lower()
        limit = max(5, min(int(args.get("limit") or 20), 60))
        data = await c.short_term_engine.get_auction_analysis()
        tabs = data.get("tabs") or {}
        if tab in ("volume_burst", "weak_to_strong", "rush_buy", "nuclear_drop"):
            selected_tabs = {tab: (tabs.get(tab) or [])[:limit]}
        else:
            selected_tabs = {
                k: (v or [])[:limit] for k, v in tabs.items() if isinstance(v, list)
            }
        return {
            "data_status": data.get("data_status"),
            "status_note": data.get("status_note"),
            "as_of": data.get("as_of"),
            "trade_date": data.get("trade_date"),
            "session": data.get("session"),
            "source": data.get("source"),
            "sample_count": data.get("sample_count"),
            "benchmark": data.get("benchmark"),
            "tabs": selected_tabs,
            "sectors": (data.get("sectors") or [])[:15],
        }

    registry.register(
        ToolDefinition(
            name="get_auction_radar",
            label="集合竞价雷达",
            category="short_term",
            description=(
                "获取「集合竞价」页面全部真实数据：09:15试盘 vs 09:25定盘风向标、爆量抢筹(volume_burst)、"
                "真弱转强(weak_to_strong)、抢筹(rush_buy)、核按钮预警(nuclear_drop)四大榜单真实标的及竞价强势板块排行。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "tab": {
                        "type": "string",
                        "enum": ["all", "volume_burst", "weak_to_strong", "rush_buy", "nuclear_drop"],
                        "default": "all",
                        "description": "可选：只看特定竞价分榜或全部",
                    },
                    "limit": {"type": "integer", "default": 20, "minimum": 5, "maximum": 60},
                },
            },
            handler=_get_auction_radar,
            pages=("auction",),
            tags=("auction", "weak_to_strong", "nuclear", "short_term"),
            timeout_sec=25.0,
            summarizer=lambda d: (
                f"{(d.get('benchmark') or {}).get('verdict', '竞价雷达')} · "
                f"弱转强 {(d.get('benchmark') or {}).get('weak_to_strong_count', 0)}只 · "
                f"核按钮 {(d.get('benchmark') or {}).get('nuclear_count', 0)}只"
            ),
        )
    )

    async def _get_anomaly_and_capital(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        limit = max(5, min(int(args.get("limit") or 20), 40))
        theme_kw = str(args.get("theme") or "").strip().lower()
        data = await c.short_term_engine.get_anomaly_and_capital_flow()
        anomalies = data.get("anomalies") or []
        sector_flows = data.get("sector_flows") or []
        inflow_top = data.get("stock_inflow_top") or []
        outflow_top = data.get("stock_outflow_top") or []

        if theme_kw:
            anomalies = [
                a for a in anomalies
                if theme_kw in f"{a.get('theme', '')} {a.get('name', '')} {a.get('type') or a.get('event_type', '')}".lower()
            ]
            sector_flows = [
                s for s in sector_flows
                if theme_kw in f"{s.get('theme', '')} {s.get('leader_name', '')}".lower()
            ]
            inflow_top = [
                s for s in inflow_top
                if theme_kw in f"{s.get('theme', '')} {s.get('name', '')}".lower()
            ]
            outflow_top = [
                s for s in outflow_top
                if theme_kw in f"{s.get('theme', '')} {s.get('name', '')}".lower()
            ]

        return {
            "data_status": data.get("data_status"),
            "flow_source": data.get("flow_source"),
            "session": data.get("session"),
            "liquidity_overview": data.get("liquidity_overview"),
            "post_northbound_macro": data.get("post_northbound_macro"),
            "sector_resonances": data.get("sector_resonances") or [],
            "anomalies": anomalies[:limit],
            "sector_flows": sector_flows[:limit],
            "stock_inflow_top": inflow_top[:limit],
            "stock_outflow_top": outflow_top[:limit],
            "capital_divergences": (data.get("capital_divergences") or [])[:12],
        }

    registry.register(
        ToolDefinition(
            name="get_anomaly_and_capital",
            label="异动流与主力资金",
            category="short_term",
            description=(
                "获取「异动与资金」页面全部真实数据：两市成交额与全天量能预测、后北向时代两融/陆股通占比/离岸人民币汇率、"
                "盘中板块共振事件、实时个股异动流、行业板块主力资金流向排行、个股主力净流入与净流出 TOP 榜及量价资金背离警示。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "default": 20, "minimum": 5, "maximum": 40},
                    "theme": {"type": "string", "default": "", "description": "可选：按行业或题材关键词过滤"},
                },
            },
            handler=_get_anomaly_and_capital,
            pages=("anomaly", "review"),
            tags=("anomaly", "capital_flow", "liquidity", "sectors"),
            timeout_sec=25.0,
            summarizer=lambda d: (
                f"板块共振 {len(d.get('sector_resonances') or [])}个 · "
                f"异动 {len(d.get('anomalies') or [])}条 · "
                f"主力净入榜 {len(d.get('stock_inflow_top') or [])}只"
            ),
        )
    )

    async def _get_pre_market_plan(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        td = str(args.get("trade_date") or "").strip() or None
        return await c.short_term_engine.get_pre_market_plan(td)

    registry.register(
        ToolDefinition(
            name="get_pre_market_plan",
            label="盘前作战图",
            category="short_term",
            description="获取 08:45–09:25 盘前作战图：外盘跨市场映射、自选与持仓股隔夜重要公告扫雷、昨日复盘观察池实时竞价兑现统计及开盘基调建议。",
            input_schema={
                "type": "object",
                "properties": {
                    "trade_date": {"type": "string", "description": "可选交易日 YYYY-MM-DD，默认当前有效交易日"},
                },
            },
            handler=_get_pre_market_plan,
            pages=("auction", "intraday"),
            tags=("pre_market", "overnight", "battle_plan"),
            timeout_sec=25.0,
            summarizer=lambda d: (
                f"{(d.get('opening_tone') or {}).get('label', '盘前作战图')} · "
                f"隔夜红灯 {(d.get('overnight_announcements') or {}).get('red_count', 0)}条"
            ),
        )
    )

    # =========================================================================
    # 4. 盘中实战策略台（红绿灯总闸门 / 七大策略 / 封单雷达 / 持仓做T / 历史胜率）
    # =========================================================================
    async def _get_intraday_strategies(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        if getattr(c, "intraday_strategy_engine", None) is None:
            raise RuntimeError("IntradayStrategyEngine 不可用")
        strategy_id = str(args.get("strategy_id") or "").strip() or None
        exclude_st = bool(args.get("exclude_st", True))
        only_watch_and_held = bool(args.get("only_watch_and_held", False))
        limit = max(5, min(int(args.get("limit") or 25), 80))

        overview = await c.intraday_strategy_engine.get_overview(
            strategy_id=strategy_id, exclude_st=exclude_st
        )
        seal_radar = None
        if only_watch_and_held:
            try:
                seal_radar = await c.intraday_strategy_engine.get_seal_radar(
                    only_watch_and_held=True
                )
            except Exception:  # noqa: BLE001
                seal_radar = None

        return {
            "data_status": overview.get("data_status"),
            "as_of": overview.get("as_of"),
            "trade_date": overview.get("trade_date"),
            "replay_mode": overview.get("replay_mode"),
            "gate": overview.get("gate"),
            "tilt_alert": overview.get("tilt_alert"),
            "strategy_tabs": overview.get("strategy_tabs"),
            "signals": (overview.get("signals") or [])[:limit],
            "theme_matrix": overview.get("theme_matrix") or [],
            "seal_decay_radar": overview.get("seal_decay_radar") or [],
            "holding_t_signals": overview.get("holding_t_signals") or [],
            "tail_t1_stats": overview.get("tail_t1_stats"),
            "tail_t1_window_active": overview.get("tail_t1_window_active"),
            "filtered_seal_radar": seal_radar,
        }

    registry.register(
        ToolDefinition(
            name="get_intraday_strategies",
            label="盘中实战策略与总闸门",
            category="intraday",
            description=(
                "获取「盘中实战策略」页面全部真实数据：大盘红绿灯总闸门(GATE-01)、Tilt 情绪熔断提醒、"
                "7 大盘中实战策略实时命中信号、题材五维共振矩阵、冲板封单与炸板衰减雷达(STRAT-06)及持仓盘中做T信号(STRAT-07)。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "strategy_id": {
                        "type": "string",
                        "description": "可选：按具体策略 ID 过滤（如 strat_01_auction_rts / strat_05_tail_t1 / strat_06_seal_quality）",
                    },
                    "exclude_st": {"type": "boolean", "default": True},
                    "only_watch_and_held": {"type": "boolean", "default": False, "description": "是否额外返回仅限自选与持仓的封单雷达"},
                    "limit": {"type": "integer", "default": 25, "minimum": 5, "maximum": 80},
                },
            },
            handler=_get_intraday_strategies,
            pages=("intraday", "anomaly"),
            tags=("intraday", "gate", "signals", "seal_radar", "t0"),
            timeout_sec=28.0,
            summarizer=lambda d: (
                f"闸门 {(d.get('gate') or {}).get('label') or (d.get('gate') or {}).get('mode', '-')} · "
                f"命中信号 {len(d.get('signals') or [])}条 · 做T {len(d.get('holding_t_signals') or [])}条"
            ),
        )
    )

    async def _get_intraday_signal_history(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        if getattr(c, "intraday_strategy_engine", None) is None:
            raise RuntimeError("IntradayStrategyEngine 不可用")
        strategy_id = str(args.get("strategy_id") or "").strip() or None
        days = max(1, min(int(args.get("days") or 20), 90))
        return await c.intraday_strategy_engine.get_signal_history(
            strategy_id=strategy_id, days=days
        )

    registry.register(
        ToolDefinition(
            name="get_intraday_signal_history",
            label="盘中策略历史胜率",
            category="intraday",
            description="查询盘中七大实战策略近期历史信号触发记录以及 T+1 真实开盘、最高、收盘兑现胜率与盈亏统计。",
            input_schema={
                "type": "object",
                "properties": {
                    "strategy_id": {"type": "string", "description": "可选策略 ID 过滤"},
                    "days": {"type": "integer", "default": 20, "minimum": 1, "maximum": 90},
                },
            },
            handler=_get_intraday_signal_history,
            pages=("intraday",),
            tags=("intraday", "backtest", "win_rate"),
            timeout_sec=15.0,
            summarizer=lambda d: f"近 {d.get('days', 20)} 日历史信号 {len(d.get('items') or [])} 条",
        )
    )

    # =========================================================================
    # 5. 深度投研：趋势与轮动 / 宏观择时 / 国家队与宽基 ETF / 三源消息面催化剂
    # =========================================================================
    async def _get_trend_and_rotation(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        data = await c.trend_sides_engine.get_trend_overview()
        return {
            "as_of": data.get("as_of"),
            "market_regime": data.get("market_regime"),
            "leading_style": data.get("leading_style"),
            "sh_phase": data.get("sh_phase"),
            "breadth": data.get("breadth"),
            "breadth_history_recent": (data.get("breadth_history") or [])[-12:],
            "index_trends": data.get("index_trends") or [],
            "style_matrix": data.get("style_matrix") or [],
            "industry_rrg": data.get("industry_rrg") or [],
            "crowding_overview": data.get("crowding_overview"),
            "lake_hydration": data.get("lake_hydration"),
        }

    registry.register(
        ToolDefinition(
            name="get_trend_and_rotation",
            label="趋势周期与行业轮动",
            category="research",
            description=(
                "获取「趋势与左右侧」页面宏观趋势数据：大盘趋势定调、多指数趋势阶段、市场宽度（站上 MA20/MA60 比例）、"
                "大小盘/成长价值风格轮动矩阵、申万行业 RRG 相对强弱象限（领先/走弱/滞后/改善）及拥挤度。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_trend_and_rotation,
            pages=("trend",),
            tags=("trend", "breadth", "style", "rrg", "rotation"),
            timeout_sec=28.0,
            summarizer=lambda d: f"{d.get('market_regime', '-')} · 占优风格 {d.get('leading_style', '-')}",
        )
    )

    async def _get_macro_timing(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        if getattr(c, "macro_engine", None) is None:
            raise RuntimeError("MacroTimingEngine 不可用")
        return await c.macro_engine.get_macro_overview()

    registry.register(
        ToolDefinition(
            name="get_macro_timing",
            label="宏观择时与外盘映射",
            category="research",
            description=(
                "获取全球跨市场隔夜外盘映射（纳指/标普/中概/富时A50/恒生/黄金/原油/美债）、沪深 300 股债性价比(ERP)估值分位、"
                "IF/IH/IC/IM 股指期货年化基差与贴水警示，以及实时股债跷跷板状态。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_macro_timing,
            pages=("overview", "trend"),
            tags=("macro", "erp", "futures_basis", "global", "bond"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"{(d.get('stock_bond_seesaw') or {}).get('regime', '宏观择时')} · "
                f"外盘锚点 {len(d.get('global_anchors') or [])}项"
            ),
        )
    )

    async def _get_national_etf_flow(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        focus = str(args.get("focus_symbol") or "510300.SH").strip()
        try:
            focus, _ = await resolve_symbol_or_name(c, focus)
        except Exception:  # noqa: BLE001
            pass
        holder_category = str(args.get("holder_category") or "ALL").strip()
        window_days = max(20, min(int(args.get("window_days") or 120), 600))
        report_period = str(args.get("report_period") or "LATEST").strip()
        refresh = bool(args.get("refresh", False))

        data = await c.national_etf_engine.get_overview(
            focus_symbol=focus,
            holder_category=holder_category,
            window_days=window_days,
            report_period=report_period,
            force_refresh=refresh,
        )
        return {
            "data_status": data.get("data_status"),
            "holdings_status": data.get("holdings_status"),
            "as_of": data.get("as_of"),
            "shares_as_of": data.get("shares_as_of"),
            "focus_symbol": data.get("focus_symbol"),
            "focus_index_name": data.get("focus_index_name"),
            "window_days": data.get("window_days"),
            "active_report_period": data.get("active_report_period"),
            "summary": data.get("summary"),
            "index_aggregates": data.get("index_aggregates") or [],
            "intervention_monitor": data.get("intervention_monitor"),
            "deep_analysis": data.get("deep_analysis"),
            "etf_matrix": data.get("etf_matrix") or [],
            "focus_series_recent": (data.get("focus_series") or [])[-10:],
            "national_holdings": (data.get("national_holdings") or [])[:25],
        }

    registry.register(
        ToolDefinition(
            name="get_national_etf_flow",
            label="国家队与宽基 ETF 资金流",
            category="research",
            description=(
                "获取「国家队与宽基」页面全部真实数据：18 大宽基 ETF 严格份额净申购资金流（1D/5D/20D/60D）、"
                "大小盘/成长资金分流、国家队三因子疑似护盘监测评分与核心 ETF 拆解，以及中央汇金/中国证金/社保/养老金/国新诚通多季度持仓穿透。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "focus_symbol": {"type": "string", "default": "510300.SH", "description": "焦点宽基 ETF 代码，如 510300.SH / 510500.SH / 512100.SH"},
                    "holder_category": {
                        "type": "string",
                        "default": "ALL",
                        "enum": ["ALL", "中央汇金", "中国证金", "社保基金", "养老金", "国新/诚通"],
                    },
                    "window_days": {"type": "integer", "default": 120, "minimum": 20, "maximum": 600},
                    "report_period": {"type": "string", "default": "LATEST"},
                    "refresh": {"type": "boolean", "default": False},
                },
            },
            handler=_get_national_etf_flow,
            pages=("national",),
            tags=("etf", "national_team", "huijin", "fund_flow"),
            timeout_sec=30.0,
            summarizer=lambda d: (
                f"5日净流 {((d.get('summary') or {}).get('total_net_flow_5d') or 0) / 1e8:+.2f}亿 · "
                f"护盘分 {(d.get('intervention_monitor') or {}).get('overall_score', '-')}"
                f"({(d.get('intervention_monitor') or {}).get('alert_level', '-')})"
            ),
        )
    )

    async def _get_news_catalyst(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        importance = str(args.get("importance") or "ALL").strip()
        sentiment = str(args.get("sentiment") or "ALL").strip()
        source = str(args.get("source") or "ALL").strip()
        category = str(args.get("category") or "ALL").strip()
        raw_hide_noise = args.get("hide_noise")
        hide_noise = True if raw_hide_noise is None else bool(raw_hide_noise)
        keyword = str(args.get("keyword") or "").strip()
        raw_sym = str(args.get("symbol") or "").strip()
        std_sym = ""
        if raw_sym:
            try:
                std_sym, resolved_name = await resolve_symbol_or_name(c, raw_sym)
                # 若用户传入中文名且无 keyword，按标的代码查不到时可回退用名称做关键词
                if not keyword and resolved_name and resolved_name != std_sym:
                    pass
            except Exception:  # noqa: BLE001
                std_sym = raw_sym
        limit = max(5, min(int(args.get("limit") or 30), 100))
        refresh = bool(args.get("refresh", False))

        res = await c.news_engine.get_news_feed(
            importance=importance,
            sentiment=sentiment,
            source_filter=source,
            category=category,
            hide_noise=hide_noise,
            keyword=keyword,
            symbol=std_sym,
            limit=limit,
            force_refresh=refresh,
        )
        # 若指定了个股代码但精确代码关联为空，尝试按股票中文名再补查一次关键词电报
        if std_sym and not res.get("items") and not keyword:
            try:
                _, stock_name = await resolve_symbol_or_name(c, std_sym)
                if stock_name and stock_name != std_sym:
                    fallback_res = await c.news_engine.get_news_feed(
                        importance=importance,
                        sentiment=sentiment,
                        source_filter=source,
                        category=category,
                        hide_noise=hide_noise,
                        keyword=stock_name,
                        limit=limit,
                        force_refresh=False,
                    )
                    if fallback_res.get("items"):
                        fallback_res["matched_by"] = f"keyword:{stock_name}"
                        return fallback_res
            except Exception:  # noqa: BLE001
                pass
        return res

    registry.register(
        ToolDefinition(
            name="get_news_catalyst",
            label="四源财经快讯与公告催化",
            category="news",
            description=(
                "获取「资讯与公告」页面全部真实消息面数据：财联社电报 + 金十数据 + 上市公司公告 + 同花顺扶摇四源去重实时财经快讯与题材催化剂，"
                "含 S/A/B/C 重要度分级、多空情绪标注、共振来源、关联个股与题材标签。支持按个股、关键词/题材、重要度、情绪、来源与业务分类过滤。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "default": "", "description": "可选：关联个股代码或中文名，如 688981.SH / 中芯国际"},
                    "keyword": {"type": "string", "default": "", "description": "可选：全文、行业或题材关键词，如 算力 / 降息 / 机器人 / 固态电池"},
                    "importance": {"type": "string", "enum": ["ALL", "S", "A", "B", "C"], "default": "ALL"},
                    "sentiment": {"type": "string", "enum": ["ALL", "bullish", "neutral", "bearish"], "default": "ALL"},
                    "source": {"type": "string", "enum": ["ALL", "财联社电报", "金十数据", "上市公司公告", "同花顺扶摇"], "default": "ALL"},
                    "category": {
                        "type": "string",
                        "enum": ["ALL", "宏观政策", "公司公告", "产业题材", "外盘映射", "市场快讯", "盘面热度"],
                        "default": "ALL",
                        "description": "可选：业务分类过滤（默认 ALL）",
                    },
                    "hide_noise": {
                        "type": "boolean",
                        "default": True,
                        "description": "是否默认屏蔽纯盘面人气榜单噪音播报",
                    },
                    "limit": {"type": "integer", "default": 30, "minimum": 5, "maximum": 100},
                    "refresh": {"type": "boolean", "default": False, "description": "是否强制拉取最新外网快讯与公告"},
                },
            },
            handler=_get_news_catalyst,
            pages=("news", "technical", "overview"),
            tags=("news", "catalyst", "cls", "jin10", "sentiment"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"命中快讯 {len(d.get('items') or [])}条 · "
                f"S级 {(d.get('stats') or {}).get('S', (d.get('stats') or {}).get('s_count', 0))} / "
                f"利好 {(d.get('stats') or {}).get('bullish', 0)}"
            ),
        )
    )

    # =========================================================================
    # 6. 策略选股工厂
    # =========================================================================
    async def _list_screener_strategies(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        return await c.screener_engine.list_strategies()

    registry.register(
        ToolDefinition(
            name="list_screener_strategies",
            label="选股策略库与因子字典",
            category="screener",
            description="列出「策略选股工厂」中所有内置经典策略、用户自定义策略、外部 Python 策略插件 ID 及支持的量化 DSL 因子字段字典。",
            input_schema={"type": "object", "properties": {}},
            handler=_list_screener_strategies,
            pages=("screener",),
            tags=("screener", "strategies", "dsl"),
            timeout_sec=12.0,
            summarizer=lambda d: f"可用策略 {len(d.get('strategies') or d.get('items') or [])} 套",
        )
    )

    async def _run_strategy_screener(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        nl = str(args.get("natural_query") or "").strip()
        sid = str(args.get("strategy_id") or "").strip()
        custom_dsl = args.get("dsl") if isinstance(args.get("dsl"), dict) else None
        run_backtest = bool(args.get("run_backtest", True))
        universe_scope = str(args.get("universe_scope") or "core").strip()
        if universe_scope not in ("core", "watchlist", "lake"):
            universe_scope = "core"
        exclude_st = bool(args.get("exclude_st", True))
        exclude_bse = bool(args.get("exclude_bse", False))

        if custom_dsl is not None:
            return await c.screener_engine.run_screen(
                custom_dsl=custom_dsl,
                run_backtest=run_backtest,
                universe_scope=universe_scope,
                exclude_st=exclude_st,
                exclude_bse=exclude_bse,
            )
        if nl:
            parsed = await c.agent_service.parse_natural_language_to_dsl(nl, use_llm=False)
            res = await c.screener_engine.run_screen(
                custom_dsl=parsed["dsl"],
                run_backtest=run_backtest,
                universe_scope=universe_scope,
                exclude_st=exclude_st,
                exclude_bse=exclude_bse,
            )
            res["nl_explanation"] = parsed["explanation"]
            res["compiled_dsl"] = parsed["dsl"]
            return res
        return await c.screener_engine.run_screen(
            strategy_id=sid or "builtin_balanced_golden",
            run_backtest=run_backtest,
            universe_scope=universe_scope,
            exclude_st=exclude_st,
            exclude_bse=exclude_bse,
        )

    registry.register(
        ToolDefinition(
            name="run_strategy_screener",
            label="多策略量化选股扫描",
            category="screener",
            description=(
                "按内置/自定义策略 ID、透明 JSON DSL 或中文自然语言条件运行量化选股扫描，"
                "返回真实命中个股列表、因子打分与 T+1/3/5/10 真实摩擦成本历史胜率验证。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "strategy_id": {
                        "type": "string",
                        "description": "可选策略 ID（如 builtin_right_ma_bull / builtin_left_oversold_shrink / builtin_balanced_golden）",
                    },
                    "natural_query": {
                        "type": "string",
                        "description": "可选中文自然语言选股条件，如：站上20日线且均线多头、成交额大于20亿、放量",
                    },
                    "dsl": {"type": "object", "description": "可选：直接传入标准 ScreenerEngine JSON DSL 条件树"},
                    "universe_scope": {"type": "string", "enum": ["core", "watchlist", "lake"], "default": "core"},
                    "run_backtest": {"type": "boolean", "default": True},
                    "exclude_st": {"type": "boolean", "default": True},
                    "exclude_bse": {"type": "boolean", "default": False},
                },
            },
            handler=_run_strategy_screener,
            pages=("screener",),
            tags=("screener", "quant", "backtest"),
            timeout_sec=45.0,
            summarizer=lambda d: (
                f"扫描 {d.get('scanned_count', '-')} 只，命中 {len(d.get('matches') or d.get('items') or [])} 只标的"
            ),
        )
    )

    # =========================================================================
    # 7. 用户自选监控池、模拟持仓体检与以损定仓
    # =========================================================================
    async def _get_watchlist(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        group_name = str(args.get("group_name") or "").strip()
        return await query_watchlist(c, group_name=group_name)

    registry.register(
        ToolDefinition(
            name="get_watchlist",
            label="自选监控池与预警线",
            category="portfolio",
            description="获取用户全部自选股（或指定分组）的实时盘口快照、自选备注及设置的盘中上下界价格预警线。",
            input_schema={
                "type": "object",
                "properties": {
                    "group_name": {"type": "string", "default": "", "description": "可选：按自选分组名过滤"},
                },
            },
            handler=_get_watchlist,
            pages=("overview", "technical"),
            tags=("watchlist", "alerts", "user"),
            timeout_sec=15.0,
            summarizer=lambda d: f"自选股共 {len(d.get('items') or [])} 只",
        )
    )

    async def _get_portfolio_overview(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        if getattr(c, "risk_engine", None) is None:
            raise RuntimeError("RiskRadarEngine 不可用")
        return await query_enriched_portfolio(c)

    registry.register(
        ToolDefinition(
            name="get_portfolio_overview",
            label="模拟持仓与止盈风控体检",
            category="portfolio",
            description=(
                "获取用户本地模拟持仓账本：总本金、总市值、可用现金、仓位暴露与情绪周期仓位上限对比、逐票实时浮动盈亏、"
                "四维移动止盈/保本教练(exit_coach)、隐性赛道集中度体检(concentration_report)及风控纪律警示。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_portfolio_overview,
            pages=("overview", "intraday"),
            tags=("portfolio", "positions", "exit_coach", "risk"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"持仓 {d.get('position_count', 0)}只 · 仓位 {d.get('total_exposure_pct', 0):.1f}% · "
                f"浮盈 {float(d.get('total_unrealized_pnl') or 0):+.0f}元"
            ),
        )
    )

    async def _calculate_position_size(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        if getattr(c, "risk_engine", None) is None:
            raise RuntimeError("RiskRadarEngine 不可用")
        raw_sym = str(args.get("symbol") or "").strip()
        resolved_sym, _ = await resolve_symbol_or_name(c, raw_sym)
        return c.risk_engine.calculate_position_size(
            capital=float(args.get("capital") or 500_000.0),
            risk_pct=float(args.get("risk_pct") or 1.5),
            raw_symbol=resolved_sym,
            entry_price=float(args["entry_price"]),
            stop_loss_price=float(args["stop_loss_price"]),
            target_price=float(args["target_price"]) if args.get("target_price") is not None else None,
            max_single_weight_pct=float(args.get("max_single_weight_pct") or 35.0),
        )

    registry.register(
        ToolDefinition(
            name="calculate_position_size",
            label="以损定仓头寸测算",
            category="portfolio",
            description="按账户本金、单笔最大风险比例、计划买入价与止损价执行「以损定仓」测算，输出建议股数（适配主板百股/科创板200股起购）、仓位占比与扣费后净盈亏比。",
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "股票代码或名称"},
                    "entry_price": {"type": "number", "description": "计划买入价"},
                    "stop_loss_price": {"type": "number", "description": "计划止损价"},
                    "target_price": {"type": "number", "description": "可选：预期目标价"},
                    "capital": {"type": "number", "default": 500000, "description": "账户总资金（元）"},
                    "risk_pct": {"type": "number", "default": 1.5, "description": "单笔最大亏损占总本金比例(%)"},
                    "max_single_weight_pct": {"type": "number", "default": 35.0, "description": "单票最大仓位上限(%)"},
                },
                "required": ["symbol", "entry_price", "stop_loss_price"],
            },
            handler=_calculate_position_size,
            pages=("technical", "intraday"),
            tags=("position_sizer", "risk", "kelly"),
            timeout_sec=10.0,
            summarizer=lambda d: f"建议股数 {d.get('suggested_shares', 0)}股 · 仓位 {d.get('position_weight_pct', 0):.1f}%",
        )
    )

    # =========================================================================
    # 8. 每日复盘与历史多角色 AI 研报
    # =========================================================================
    async def _get_daily_review(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        td = str(args.get("trade_date") or "").strip() or None
        rev = await c.short_term_engine.get_daily_review(td)
        return {
            "trade_date": rev.get("trade_date"),
            "is_historical_replay": rev.get("is_historical_replay"),
            "is_intraday_preview": rev.get("is_intraday_preview"),
            "available_dates": (rev.get("available_dates") or [])[:15],
            "session": rev.get("session"),
            "indices": [_compact_quote(i) for i in (rev.get("indices") or [])],
            "liquidity": rev.get("liquidity"),
            "post_northbound": rev.get("post_northbound"),
            "sentiment": rev.get("sentiment"),
            "auction_benchmark": rev.get("auction_benchmark"),
            "top_sectors": (rev.get("top_sectors") or [])[:8],
            "ladder_summary": rev.get("ladder_summary") or [],
            "dragon_tiger": (rev.get("dragon_tiger") or [])[:10],
            "next_day_watch_pool": rev.get("next_day_watch_pool") or [],
            "prev_watch_pool_realization": rev.get("prev_watch_pool_realization"),
            "user_note": rev.get("user_note", ""),
            "ai_summary": (rev.get("ai_summary") or "")[:2000],
            "journals": (rev.get("journals") or [])[:15],
            "journal_attribution": rev.get("journal_attribution"),
        }

    registry.register(
        ToolDefinition(
            name="get_daily_review",
            label="每日全景复盘与日志",
            category="review",
            description=(
                "获取「每日复盘」页面完整数据（支持指定历史交易日）：大盘指数、量能、0-100情绪定位、主线板块资金、"
                "连板梯队总结、龙虎榜、次日竞价锚定观察池、昨日观察池今日兑现统计、个人复盘笔记、AI 复盘综述以及个人交易日志与错题归因。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "trade_date": {"type": "string", "description": "可选交易日 YYYY-MM-DD，留空返回最近交易日"},
                },
            },
            handler=_get_daily_review,
            pages=("review",),
            tags=("review", "journal", "watch_pool"),
            timeout_sec=30.0,
            summarizer=lambda d: (
                f"{d.get('trade_date', '')} 复盘 · 情绪 {(d.get('sentiment') or {}).get('stage', '-')}"
                f"({(d.get('sentiment') or {}).get('score', '-')}分) · 次日池 {len(d.get('next_day_watch_pool') or [])}只"
            ),
        )
    )

    async def _get_archived_research_reports(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        raw_sym = str(args.get("symbol") or "").strip()
        std_sym = ""
        if raw_sym:
            try:
                std_sym, _ = await resolve_symbol_or_name(c, raw_sym)
            except Exception:  # noqa: BLE001
                std_sym = raw_sym
        limit = max(1, min(int(args.get("limit") or 12), 40))
        items = await c.agent_service.list_research_reports(symbol=std_sym, limit=limit)
        return {"symbol": std_sym, "items": items}

    registry.register(
        ToolDefinition(
            name="get_archived_research_reports",
            label="历史多角色投研报告",
            category="review",
            description="获取「多角色投研」页面已归档的 AI 多空辩论历史研报及发布后 T+N 真实收益回溯表现，支持按证券代码或名称过滤。",
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "default": "", "description": "可选：按证券代码或名称过滤"},
                    "limit": {"type": "integer", "default": 12, "minimum": 1, "maximum": 40},
                },
            },
            handler=_get_archived_research_reports,
            pages=("agents",),
            tags=("reports", "agents", "debate"),
            timeout_sec=15.0,
            summarizer=lambda d: f"已归档研报 {len(d.get('items') or [])} 篇",
        )
    )

    # =========================================================================
    # 9. 页面全景聚合快照工具（让 AI 一键拉取当前页面展示的全部数据）
    # =========================================================================
    async def _get_page_snapshot(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        raw_page = str(args.get("page") or "overview").strip()
        pid = resolve_page_id(raw_page)
        focus_symbol = str(args.get("focus_symbol") or "").strip()
        trade_date = str(args.get("trade_date") or "").strip()
        keyword = str(args.get("keyword") or "").strip()
        period = str(args.get("period") or "day").strip()
        meta = PAGE_TOOL_MAPPING.get(pid, PAGE_TOOL_MAPPING["overview"])

        calls: list[dict[str, Any]] = []
        if pid == "overview":
            calls = [
                {"tool": "get_market_overview", "arguments": {}},
                {"tool": "get_macro_timing", "arguments": {}},
                {"tool": "get_watchlist", "arguments": {}},
                {"tool": "get_portfolio_overview", "arguments": {}},
            ]
        elif pid == "sentiment":
            calls = [{"tool": "get_sentiment_cycle", "arguments": {"include_pools": True, "pool_limit": 30}}]
        elif pid == "auction":
            calls = [
                {"tool": "get_auction_radar", "arguments": {"tab": "all", "limit": 20}},
                {"tool": "get_pre_market_plan", "arguments": {}},
            ]
        elif pid == "anomaly":
            calls = [{"tool": "get_anomaly_and_capital", "arguments": {"limit": 20}}]
        elif pid == "intraday":
            calls = [{"tool": "get_intraday_strategies", "arguments": {"limit": 25}}]
        elif pid == "trend":
            calls = [{"tool": "get_trend_and_rotation", "arguments": {}}]
            if focus_symbol:
                calls.append({"tool": "analyze_left_right", "arguments": {"symbol": focus_symbol}})
        elif pid == "national":
            calls = [
                {
                    "tool": "get_national_etf_flow",
                    "arguments": {"focus_symbol": focus_symbol or "510300.SH"},
                }
            ]
        elif pid == "news":
            calls = [
                {
                    "tool": "get_news_catalyst",
                    "arguments": {"keyword": keyword, "symbol": focus_symbol, "limit": 30},
                }
            ]
        elif pid == "options":
            calls = [
                {
                    "tool": "get_options_market_overview",
                    "arguments": {"underlying": focus_symbol or "510300.SH"},
                },
                {
                    "tool": "get_cffex_institution_positions",
                    "arguments": {"product": "IF"},
                },
            ]
        elif pid == "technical":
            sym = focus_symbol or "600519.SH"
            calls = [
                {"tool": "get_stock_kline_analysis", "arguments": {"symbol": sym, "period": period}},
                {"tool": "get_stock_intraday_detail", "arguments": {"symbol": sym}},
                {"tool": "get_stock_fundamentals_and_risk", "arguments": {"symbol": sym}},
                {"tool": "get_stock_trade_plan", "arguments": {"symbol": sym}},
                {"tool": "get_stock_options_fusion", "arguments": {"symbol": sym}},
                {"tool": "analyze_left_right", "arguments": {"symbol": sym}},
                {"tool": "get_news_catalyst", "arguments": {"symbol": sym, "limit": 10}},
            ]
        elif pid == "screener":
            calls = [{"tool": "list_screener_strategies", "arguments": {}}]
        elif pid == "agents":
            calls = [
                {"tool": "get_archived_research_reports", "arguments": {"symbol": focus_symbol, "limit": 12}},
                {"tool": "get_system_overview", "arguments": {}},
            ]
        elif pid == "review":
            calls = [
                {"tool": "get_daily_review", "arguments": {"trade_date": trade_date} if trade_date else {}}
            ]
        else:
            calls = [{"tool": "get_system_overview", "arguments": {}}]

        results = await registry.execute_batch(calls, max_concurrency=6)
        sections: dict[str, Any] = {}
        errors: dict[str, str] = {}
        for r in results:
            if r.ok:
                sections[r.tool] = r.data
            else:
                errors[r.tool] = r.error or "获取失败"

        return {
            "page_id": pid,
            "page_label": meta["label"],
            "focus_symbol": focus_symbol,
            "sections": sections,
            "errors": errors or None,
        }

    registry.register(
        ToolDefinition(
            name="get_page_snapshot",
            label="当前页面全景数据",
            category="market",
            description=(
                "一键聚合拉取 AlphaPulse 指定页面当前展示的全部核心真实数据。"
                "当用户要求“分析当前页面数据/结合我当前看的页面给出建议”时，直接传入当前页面名（如 连板与情绪 / 集合竞价 / 个股分析 / 市场全景 / 消息与公告 / 盘中实战策略 / 国家队与宽基 / 趋势与左右侧 / 每日复盘）与焦点标的即可。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "page": {"type": "string", "description": "页面 ID 或中文名称，如 连板与情绪 / sentiment / 个股分析 / technical / 市场全景"},
                    "focus_symbol": {"type": "string", "default": "", "description": "可选：当前页面焦点证券代码或名称"},
                    "trade_date": {"type": "string", "default": "", "description": "可选：复盘页选定交易日 YYYY-MM-DD"},
                    "keyword": {"type": "string", "default": "", "description": "可选：消息页搜索关键词"},
                    "period": {"type": "string", "default": "day", "description": "可选：个股分析页 K 线周期"},
                },
                "required": ["page"],
            },
            handler=_get_page_snapshot,
            pages=tuple(PAGE_TOOL_MAPPING.keys()),
            tags=("page", "snapshot", "context"),
            timeout_sec=35.0,
            summarizer=lambda d: (
                f"「{d.get('page_label', '')}」页面数据 ({len(d.get('sections') or {})} 个模块)"
            ),
        )
    )

    # =========================================================================
    # 9.5 每日股票期权、中金所机构多空单与个股衍生品联合分析
    # =========================================================================
    async def _get_options_market_overview(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        underlying = str(args.get("underlying") or "510300.SH").strip()
        cffex_var = str(args.get("cffex_var") or "IF").strip().upper()
        expiry_month = str(args.get("expiry_month") or "").strip() or None
        data = await c.options_engine.get_options_overview(
            underlying=underlying,
            cffex_var=cffex_var,
            expiry_month=expiry_month,
            window_days=int(args.get("window_days") or 20),
        )
        chain = data.get("option_chain") or {}
        return {
            "as_of": data.get("as_of"),
            "stats_trade_date": data.get("stats_trade_date"),
            "disclosure": data.get("disclosure"),
            "market_summary": data.get("market_summary"),
            "etf_daily_stats": data.get("etf_daily_stats") or [],
            "focus_option_chain_summary": {
                "underlying": chain.get("underlying"),
                "name": chain.get("name"),
                "spot_price": chain.get("spot_price"),
                "selected_expiry_month": chain.get("selected_expiry_month"),
                "days_left": chain.get("days_left"),
                "volume_pcr": chain.get("volume_pcr"),
                "oi_pcr": chain.get("oi_pcr"),
                "max_pain": (chain.get("max_pain") or {}).get("max_pain_price"),
                "max_pain_distance_pct": (chain.get("max_pain") or {}).get("distance_pct"),
                "call_walls": chain.get("call_walls") or [],
                "put_walls": chain.get("put_walls") or [],
                "atm_iv_pct": chain.get("atm_iv_pct"),
                "iv_skew_pct": chain.get("iv_skew_pct"),
                "net_gex_yi": chain.get("net_gex_yi"),
                "gex_regime": chain.get("gex_regime"),
                "unusual_contracts": (chain.get("unusual_contracts") or [])[:6],
            },
            "cffex_summary": (data.get("cffex_institutions") or {}).get("summary"),
            "option_lhb": {
                "underlying": (data.get("option_lhb") or {}).get("underlying"),
                "trade_date": (data.get("option_lhb") or {}).get("trade_date"),
                "rows": ((data.get("option_lhb") or {}).get("rows") or [])[:16],
            },
        }

    registry.register(
        ToolDefinition(
            name="get_options_market_overview",
            label="A股股票期权与波动率全景",
            category="research",
            description=(
                "获取上交所/深交所全部 9 大场内股票期权（50ETF/300ETF/500ETF/科创50/创业板/深100ETF）每日认购/认沽成交与未平仓统计、"
                "PCR、QVIX 波动率恐慌指数、指定标的期权链 Max Pain 最大痛点、Call阻力墙/Put支撑墙、IV偏度、净Gamma敞口(Net GEX)及 ETF 期权机构龙虎榜。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "underlying": {
                        "type": "string",
                        "default": "510300.SH",
                        "description": "焦点 ETF 期权代码，如 510050.SH / 510300.SH / 510500.SH / 588000.SH / 159915.SZ",
                    },
                    "cffex_var": {
                        "type": "string",
                        "default": "IF",
                        "description": "联动中金所品种代码 IF/IH/IC/IM/IO/MO/HO",
                    },
                    "expiry_month": {
                        "type": "string",
                        "description": "可选到期月，如 2026-12",
                    },
                    "window_days": {"type": "integer", "default": 20, "minimum": 5, "maximum": 90},
                },
            },
            handler=_get_options_market_overview,
            pages=("options", "overview", "trend"),
            tags=("options", "pcr", "qvix", "max_pain", "gex", "期权"),
            timeout_sec=25.0,
            summarizer=lambda d: (
                f"期权持仓PCR {(d.get('market_summary') or {}).get('oi_pcr', '-')}% · "
                f"{(d.get('market_summary') or {}).get('sentiment_tag', '')}"
            ),
        )
    )

    async def _get_cffex_institution_positions(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        product = str(args.get("product") or "IF").strip().upper()
        trade_date = str(args.get("trade_date") or "").strip() or None
        focus_broker = str(args.get("focus_broker") or "中信期货").strip()
        data = await c.options_engine.get_institution_positions(
            product=product,
            trade_date=trade_date,
            window_days=int(args.get("window_days") or 20),
            focus_broker=focus_broker,
        )
        return {
            "as_of": data.get("as_of"),
            "product": data.get("product"),
            "product_meta": data.get("product_meta"),
            "trade_date": data.get("trade_date"),
            "summary": data.get("summary"),
            "key_brokers": data.get("key_brokers") or [],
            "top_brokers": (data.get("brokers") or [])[:15],
            "focus_broker": data.get("focus_broker"),
            "focus_broker_history": (data.get("focus_broker_history") or [])[-10:],
            "top20_history": (data.get("top20_history") or [])[-10:],
        }

    registry.register(
        ToolDefinition(
            name="get_cffex_institution_positions",
            label="中金所机构每日多空持仓榜",
            category="research",
            description=(
                "获取中金所每日盘后披露的股指期货(IF/IH/IC/IM)及股指期权(IO/MO/HO)前20名期货公司机构会员合并多单、空单、"
                "净多空持仓及当日加减仓变化，重点追踪中信期货、国泰君安、东证期货、海通期货等头部机构席位多空动向。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "product": {
                        "type": "string",
                        "enum": ["IF", "IH", "IC", "IM", "IO", "MO", "HO"],
                        "default": "IF",
                        "description": "中金所品种代码",
                    },
                    "trade_date": {"type": "string", "description": "可选交易日 YYYY-MM-DD"},
                    "focus_broker": {"type": "string", "default": "中信期货", "description": "重点追踪机构席位简称"},
                    "window_days": {"type": "integer", "default": 20, "minimum": 5, "maximum": 90},
                },
            },
            handler=_get_cffex_institution_positions,
            pages=("options", "overview", "trend"),
            tags=("cffex", "institutions", "long_short", "中信期货", "多空单"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"{d.get('product')}({d.get('trade_date') or '-'}) 前20净变 "
                f"{(d.get('summary') or {}).get('top20_net_chg', 0):+.0f}手 · "
                f"{(d.get('summary') or {}).get('signal_label', '')}"
            ),
        )
    )

    async def _get_stock_options_fusion(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        raw_sym = str(args.get("symbol") or "").strip()
        if not raw_sym:
            raise ValueError("必须提供股票或ETF代码/简称 symbol")
        resolved, _ = await resolve_symbol_or_name(c, raw_sym)
        data = await c.options_engine.get_stock_derivatives_fusion(resolved)
        margin = data.get("stock_margin") or {}
        return {
            "as_of": data.get("as_of"),
            "symbol": data.get("symbol"),
            "name": data.get("name"),
            "price": data.get("price"),
            "pct_chg": data.get("pct_chg"),
            "disclosure": data.get("disclosure"),
            "mapping": data.get("mapping"),
            "beta_linkage": data.get("beta_linkage"),
            "fusion": data.get("fusion"),
            "capital_profile": data.get("capital_profile"),
            "stock_margin_latest": margin.get("latest"),
            "stock_margin_recent_5d": (margin.get("history") or [])[-5:],
            "stock_org_lhb": data.get("stock_org_lhb"),
            "anchor_option": data.get("anchor_option"),
            "anchor_cffex_futures": data.get("anchor_cffex_futures"),
            "anchor_cffex_option": data.get("anchor_cffex_option"),
        }

    registry.register(
        ToolDefinition(
            name="get_stock_options_fusion",
            label="个股机构多空与期权联动分析",
            category="stock",
            description=(
                "结合单只 A 股个股每日融资融券多空单（融资净买入/融券净卖出）、近60日龙虎榜机构席位净买卖，"
                "以及自动锚定的场内 ETF 股票期权（PCR/Max Pain/持仓墙/QVIX/GEX）与中金所机构多空单变动、20/60日滚动Beta，"
                "给出个股与衍生品市场的多空共振或背离研判。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "个股或ETF代码/中文简称，如 600519.SH / 贵州茅台 / 510300.SH"},
                },
                "required": ["symbol"],
            },
            handler=_get_stock_options_fusion,
            pages=("technical", "options"),
            tags=("stock", "options", "margin", "institutions", "多空单", "融券"),
            timeout_sec=22.0,
            summarizer=lambda d: (
                f"{d.get('name', d.get('symbol'))} 多空联动 {(d.get('fusion') or {}).get('score', '-')}分 · "
                f"{(d.get('fusion') or {}).get('regime', '')}"
            ),
        )
    )

    # =========================================================================
    # 9B. V4 散户实战增强工具（五维顶底共振灯/买前风控体检/账户净值MAE-MFE/组合回测/数据湖体检）
    # =========================================================================
    async def _get_market_cycle_resonance(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        return await c.macro_engine.get_five_dim_cycle_resonance(options_engine=c.options_engine)

    registry.register(
        ToolDefinition(
            name="get_market_cycle_resonance",
            label="五维市场顶底周期共振灯",
            category="macro",
            description=(
                "融合情绪与市场宽度、ETF期权持仓PCR/QVIX、中金所机构净多空、国家队宽基ETF净申购与沪深300股债ERP五大维度，"
                "输出 0-100 市场顶底周期温度、状态标签、仓位上限建议与共振警示。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_market_cycle_resonance,
            pages=("overview", "trend", "options"),
            tags=("cycle", "resonance", "temperature", "顶底", "共振"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"周期温度 {d.get('temperature_score', '-')}/100 · {d.get('regime_label', '')} · {d.get('position_advice', '')}"
            ),
        )
    )

    async def _run_pre_trade_checklist(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        raw_sym = str(args.get("symbol") or "").strip()
        if not raw_sym:
            raise ValueError("必须提供 symbol 参数")
        resolved, _ = await resolve_symbol_or_name(c, raw_sym)
        return await c.trade_advisor.run_pre_trade_checklist(
            raw_symbol=resolved,
            entry_price=args.get("entry_price"),
            stop_loss=args.get("stop_loss"),
            target_price=args.get("target_price"),
            planned_amount=args.get("planned_amount"),
        )

    registry.register(
        ToolDefinition(
            name="run_pre_trade_checklist",
            label="买前六项反冲动风控体检",
            category="stock",
            description=(
                "对拟买入标的执行 6 项买前强制风控体检：1.大盘红绿灯闸门、2.基本面/公告排雷、3.盈亏比与上方套牢盘/SuperTrend、4.组合集中度、5.四维资金画像与衍生品风险、6.个人回撤上头守护。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "股票或ETF代码/中文简称"},
                    "entry_price": {"type": "number", "description": "可选：计划买入价"},
                    "stop_loss": {"type": "number", "description": "可选：计划止损价"},
                    "target_price": {"type": "number", "description": "可选：计划目标价"},
                    "planned_amount": {"type": "number", "description": "可选：计划买入金额(元)"},
                },
                "required": ["symbol"],
            },
            handler=_run_pre_trade_checklist,
            pages=("technical",),
            tags=("checklist", "risk", "pre_trade", "买前体检", "风控"),
            timeout_sec=22.0,
            summarizer=lambda d: (
                f"{d.get('name', d.get('symbol'))} 体检 {d.get('readiness_score', '-')}分 · {d.get('verdict', '')}"
            ),
        )
    )

    async def _get_portfolio_performance_analytics(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        window_days = max(20, min(int(args.get("window_days") or 180), 750))
        data = await c.portfolio_analytics.get_performance_analytics(window_days=window_days)
        return {
            "as_of": data.get("as_of"),
            "summary": data.get("summary"),
            "behavior_diagnostics": data.get("behavior_diagnostics"),
            "strategy_attribution": data.get("strategy_attribution"),
            "stage_attribution": data.get("stage_attribution"),
            "closed_trades_recent": (data.get("closed_trade_diagnostics") or [])[-15:],
            "equity_curve_points": len(data.get("equity_curve") or []),
        }

    registry.register(
        ToolDefinition(
            name="get_portfolio_performance_analytics",
            label="模拟账户净值与MAE/MFE行为诊断",
            category="portfolio",
            description=(
                "分析用户本地模拟买卖流水账本，返回账户净值收益率 vs 沪深300、最大回撤、夏普比率、胜率盈亏比、逐笔 MAE/MFE 偏移、策略/情绪阶段归因及个人交易行为毒瘤诊断。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "window_days": {"type": "integer", "default": 180, "minimum": 20, "maximum": 750},
                },
            },
            handler=_get_portfolio_performance_analytics,
            pages=("review", "overview"),
            tags=("portfolio", "equity", "mae", "mfe", "行为诊断", "净值"),
            timeout_sec=18.0,
            summarizer=lambda d: (
                f"账户收益 {(d.get('summary') or {}).get('total_return_pct', 0):+.2f}% · "
                f"最大回撤 {(d.get('summary') or {}).get('max_drawdown_pct', 0):.2f}% · "
                f"胜率 {(d.get('summary') or {}).get('win_rate_pct', 0):.1f}%"
            ),
        )
    )

    async def _run_strategy_backtest(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        res = await c.backtest_engine.run_backtest(
            strategy_id=args.get("strategy_id") or "builtin_vcp_squeeze_breakout",
            custom_dsl=args.get("dsl") if isinstance(args.get("dsl"), dict) else None,
            days=int(args.get("days") or 180),
            max_positions=int(args.get("max_positions") or 5),
            stop_loss_pct=float(args.get("stop_loss_pct") if args.get("stop_loss_pct") is not None else -6.0),
            trailing_trigger_pct=float(args.get("trailing_trigger_pct") or 8.0),
            trailing_drawdown_pct=float(args.get("trailing_drawdown_pct") or 5.0),
            max_hold_days=int(args.get("max_hold_days") or 10),
            use_market_gate=bool(args.get("use_market_gate", True)),
            universe_limit=int(args.get("universe_limit") or 140),
        )
        return {
            "as_of": res.get("as_of"),
            "strategy_name": res.get("strategy_name"),
            "status": res.get("status"),
            "summary": res.get("summary"),
            "regime_breakdown": res.get("regime_breakdown"),
            "recent_trades": (res.get("trades") or [])[-12:],
        }

    registry.register(
        ToolDefinition(
            name="run_strategy_backtest",
            label="组合级事件驱动策略回测",
            category="screener",
            description=(
                "基于本地 DuckDB 历史日线运行严格 A 股 T+1 组合级事件回测（含涨跌停过滤、滑点佣金印花税、硬止损、移动止盈与沪深300 MA20 大盘闸门），输出夏普/卡玛/最大回撤与牛熊市胜率矩阵。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "strategy_id": {"type": "string", "default": "builtin_vcp_squeeze_breakout"},
                    "days": {"type": "integer", "default": 180, "minimum": 40, "maximum": 500},
                    "max_positions": {"type": "integer", "default": 5, "minimum": 1, "maximum": 12},
                    "stop_loss_pct": {"type": "number", "default": -6.0},
                    "use_market_gate": {"type": "boolean", "default": True},
                },
            },
            handler=_run_strategy_backtest,
            pages=("screener",),
            tags=("backtest", "strategy", "组合回测", "夏普"),
            timeout_sec=30.0,
            summarizer=lambda d: (
                f"{d.get('strategy_name', '策略回测')} · 收益 {(d.get('summary') or {}).get('total_return_pct', 0):+.2f}% · "
                f"回撤 {(d.get('summary') or {}).get('max_drawdown_pct', 0):.2f}%"
            ),
        )
    )

    async def _get_data_lake_health(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        return await c.lake.run_async(c.lake.get_health_dashboard)

    registry.register(
        ToolDefinition(
            name="get_data_lake_health",
            label="本地数据湖健康体检",
            category="system",
            description="检查 DuckDB 本地数据湖 12 张核心表的行数、标的数量、覆盖日期范围、120日成熟日线池覆盖率与断档缺失告警。",
            input_schema={"type": "object", "properties": {}},
            handler=_get_data_lake_health,
            pages=("settings",),
            tags=("lake", "health", "duckdb", "数据湖"),
            timeout_sec=10.0,
            summarizer=lambda d: (
                f"成熟日线池 {d.get('mature_symbols_120d', 0)}/{d.get('total_symbols', 0)} ({d.get('mature_ratio_pct', 0)}%) · "
                f"缺失提示 {len(d.get('gaps') or [])}条"
            ),
        )
    )

    # =========================================================================
    # 10. 系统健康、推送自动化与同花顺扶摇远端 MCP 桥接
    # =========================================================================
    async def _get_system_overview(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        auto_status = None
        if getattr(c, "automation_engine", None) is not None:
            try:
                auto_status = await c.automation_engine.get_status()
            except Exception:  # noqa: BLE001
                auto_status = None
        lake_obj = getattr(c, "lake", None)
        lake_stats = (
            await lake_obj.run_async(lake_obj.get_stats_cached)
            if lake_obj is not None
            else None
        )
        return {
            "app": c.settings.app_name if getattr(c, "settings", None) else "AlphaPulse",
            "version": __version__,
            "session": trading_calendar.get_session().value,
            "is_trading_day": trading_calendar.is_trading_day(),
            "is_market_live": trading_calendar.is_market_live(),
            "lake_stats": lake_stats,
            "llm_mode": (
                c.llm_config_mgr.current.gateway_mode
                if getattr(c, "llm_config_mgr", None)
                else "unknown"
            ),
            "llm_default_model": (
                c.llm_config_mgr.current.default_model
                if getattr(c, "llm_config_mgr", None)
                else "unknown"
            ),
            "fuyao_mcp_configured": bool(
                getattr(c, "fuyao_mcp", None) and c.fuyao_mcp.is_configured
            ),
            "providers": (
                c.data_router.get_health_snapshot()
                if hasattr(c.data_router, "get_health_snapshot")
                else []
            ),
            "plugins": (
                c.plugin_manager.list_all()
                if getattr(c, "plugin_manager", None) is not None
                else []
            ),
            "automation": auto_status,
            "registered_tools_count": len(registry.list_definitions()),
        }

    registry.register(
        ToolDefinition(
            name="get_system_overview",
            label="系统健康与数据源状态",
            category="system",
            description="获取 AlphaPulse 系统健康、当前 A 股交易时段、DuckDB 数据湖统计、数据源熔断状态、已注册插件、定时推送自动化配置及扶摇 MCP 状态。",
            input_schema={"type": "object", "properties": {}},
            handler=_get_system_overview,
            pages=("settings", "notifications", "agents"),
            tags=("system", "health", "providers", "automation"),
            timeout_sec=12.0,
            summarizer=lambda d: (
                f"时段 {d.get('session', '-')} · 已注册工具 {d.get('registered_tools_count', 0)}项"
            ),
        )
    )

    async def _query_fuyao_mcp(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        fuyao = getattr(c, "fuyao_mcp", None)
        if fuyao is None or not fuyao.is_configured:
            return {
                "configured": False,
                "message": "尚未配置同花顺·扶摇免费 API Key，无法调用远端扶摇 MCP 工具。请使用本地免费工具集，或在「系统配置」中填入扶摇 Key。",
            }
        action = str(args.get("action") or "list").strip().lower()
        if action == "list":
            return await fuyao.probe()
        domain = str(args.get("domain") or "a-share").strip()
        tool_name = str(args.get("tool_name") or "").strip()
        if not tool_name:
            raise ValueError("action='call' 时必须提供 tool_name 参数")
        tool_args = args.get("arguments") if isinstance(args.get("arguments"), dict) else {}
        data = await fuyao.call_tool(domain=domain, tool_name=tool_name, arguments=tool_args, timeout=10.0)
        return {"domain": domain, "tool_name": tool_name, "result": data}

    registry.register(
        ToolDefinition(
            name="query_fuyao_mcp",
            label="同花顺扶摇 MCP 桥接",
            category="external",
            description=(
                "桥接调用同花顺·扶摇远端官方 60+ 项金融 MCP 工具（分域：a-share / a-share-index / fund / meta）。"
                "当本地工具无法满足某些专项财务/成分股/基金深度查询且用户已配置扶摇 Key 时，可先 action='list' 查看可用工具，再 action='call' 调用。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "call"], "default": "list"},
                    "domain": {
                        "type": "string",
                        "enum": ["a-share", "a-share-index", "fund", "meta"],
                        "default": "a-share",
                    },
                    "tool_name": {"type": "string", "description": "action='call' 时目标扶摇工具名"},
                    "arguments": {"type": "object", "description": "action='call' 时传给扶摇工具的参数字典"},
                },
            },
            handler=_query_fuyao_mcp,
            pages=("agents", "settings"),
            tags=("fuyao", "mcp", "remote", "bridge"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"扶摇工具 {d.get('tool_name')} 调用完成"
                if d.get("tool_name")
                else str(d.get("message") or "扶摇 MCP 状态已查询")
            ),
        )
    )

    # =========================================================================
    # 10. 华尔街全球宏观经济与资金流向分析工具集（Copilot + MCP + REST Gateway 共享）
    # =========================================================================
    async def _get_global_macro_regime(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        ov = await c.global_macro_engine.get_overview(include_live_anchors=True, auto_bootstrap=True)
        cr = ov.get("cycle_risk") or {}
        return {
            "as_of": ov.get("as_of"),
            "data_mode": ov.get("data_mode"),
            "data_mode_label": ov.get("data_mode_label"),
            "banner": ov.get("banner"),
            "quadrant": {k: v for k, v in (cr.get("quadrant") or {}).items() if k != "trajectory"},
            "dollar_smile": cr.get("dollar_smile"),
            "recession_credit_radar": cr.get("recession_credit_radar"),
            "black_swan_alerts": ov.get("black_swan_alerts") or [],
        }

    registry.register(
        ToolDefinition(
            name="get_global_macro_regime",
            label="全球宏观周期四象限与风险雷达",
            category="macro",
            description=(
                "获取当前华尔街全球宏观状态总控台：桥水增长-通胀四象限定位、美元微笑曲线位置、"
                "萨姆规则/SLOOS银行信贷/高收益债HY OAS/NFCI风险温度计、以及活跃的全球宏观黑天鹅预警。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_global_macro_regime,
            pages=("global_macro", "overview", "trend", "agents"),
            tags=("global_macro", "cycle", "quadrant", "dollar_smile", "recession", "全球宏观"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"{(d.get('banner') or {}).get('cycle_quadrant_label', '')} · "
                f"{(d.get('banner') or {}).get('dollar_smile_label', '')} · "
                f"风险温度 {(d.get('banner') or {}).get('risk_temperature', '-')}/100"
            ),
        )
    )

    async def _get_global_liquidity_pulse(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        ov = await c.global_macro_engine.get_overview(include_live_anchors=False, auto_bootstrap=True)
        liq = dict(ov.get("liquidity") or {})
        if isinstance(liq.get("usd_net_liquidity"), dict):
            liq["usd_net_liquidity"] = {k: v for k, v in liq["usd_net_liquidity"].items() if k != "history"}
        if isinstance(liq.get("china_credit_pulse"), dict):
            liq["china_credit_pulse"] = {k: v for k, v in liq["china_credit_pulse"].items() if k != "history"}
        return {"as_of": ov.get("as_of"), "data_mode": ov.get("data_mode"), "liquidity": liq}

    registry.register(
        ToolDefinition(
            name="get_global_liquidity_pulse",
            label="全球流动性与美元管道脉冲",
            category="macro",
            description=(
                "获取美元净流动性精确拆解(WALCL - WDTGAL - RRPONTSYD)、商业银行准备金与贴现窗口/SRF管道压力、"
                "G4央行扩表扩散度、以及中国M1-M2剪刀差、社融增量、LPR与存准率脉冲。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_global_liquidity_pulse,
            pages=("global_macro", "overview", "national"),
            tags=("liquidity", "fed", "walcl", "tga", "rrp", "m2", "社融", "全球流动性"),
            timeout_sec=20.0,
            summarizer=lambda d: f"{(d.get('liquidity') or {}).get('signal', '待同步')}",
        )
    )

    async def _get_central_bank_rates_and_curves(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        ov = await c.global_macro_engine.get_overview(include_live_anchors=False, auto_bootstrap=True)
        rates = dict(ov.get("rates") or {})
        if isinstance(rates.get("us10y_decomposition"), dict):
            rates["us10y_decomposition"] = {k: v for k, v in rates["us10y_decomposition"].items() if k != "history"}
        return {"as_of": ov.get("as_of"), "rates": rates}

    registry.register(
        ToolDefinition(
            name="get_central_bank_rates_and_curves",
            label="全球央行利率矩阵与美债三因子拆解",
            category="macro",
            description=(
                "获取全球11大主要央行政策利率与加降息扩散指数、美中2Y/5Y/10Y/30Y国债收益率曲线与20日形态(牛陡/熊陡/牛平/熊平)，"
                "以及美债10Y三因子拆解(TIPS实际利率 + 盈亏平衡通胀 + Kim-Wright期限溢价)。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_central_bank_rates_and_curves,
            pages=("global_macro", "trend"),
            tags=("rates", "yield_curve", "central_bank", "tips", "term_premium", "央行利率"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"{((d.get('rates') or {}).get('cb_diffusion') or {}).get('label', '')} · "
                f"曲线 {((d.get('rates') or {}).get('curve_regime') or {}).get('label', '')}"
            ),
        )
    )

    async def _get_global_macro_equity_playbook(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        ov = await c.global_macro_engine.get_overview(include_live_anchors=True, auto_bootstrap=True)
        return {
            "as_of": ov.get("as_of"),
            "data_mode": ov.get("data_mode"),
            "banner": ov.get("banner"),
            "playbook": ov.get("playbook"),
            "cross_asset_anchors": ov.get("cross_asset_anchors") or [],
            "upcoming_calendar": (ov.get("calendar") or [])[:15],
        }

    registry.register(
        ToolDefinition(
            name="get_global_macro_equity_playbook",
            label="全球股市资金流向传导与大类配置剧本",
            category="macro",
            description=(
                "基于全球流动性、实际利率、增长-通胀周期与美元微笑，输出美股科技/标普/欧日/新兴市场/港股/A股/黄金/美债/中债/商品"
                "10大资产客观顺逆风打分，并映射至A股风格倾斜、国内全天候ETF与A股五维晴雨表内外共振诊断，附Top3机会与风险证伪红线。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_global_macro_equity_playbook,
            pages=("global_macro", "overview", "national", "agents"),
            tags=("playbook", "equity_allocation", "capital_flow", "资产配置", "股市传导"),
            timeout_sec=20.0,
            summarizer=lambda d: str((d.get("playbook") or {}).get("cio_headline") or "全球股市传导剧本已生成"),
        )
    )

    async def _get_global_capital_flows_cot(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        ov = await c.global_macro_engine.get_overview(include_live_anchors=True, auto_bootstrap=True)
        fp = ov.get("flows_positioning") or {}
        rai = dict((ov.get("cycle_risk") or {}).get("open_rai") or {})
        rai.pop("history", None)
        return {
            "as_of": ov.get("as_of"),
            "open_rai": rai,
            "dollar_smile": (ov.get("cycle_risk") or {}).get("dollar_smile"),
            "yen_carry_fragility": fp.get("yen_carry_fragility"),
            "cot_as_of": fp.get("cot_as_of"),
            "cot_positioning": fp.get("cot_positioning") or [],
            "global_etf_flows": fp.get("global_etf_flows") or [],
            "cross_asset_ratios": fp.get("cross_asset_ratios") or [],
        }

    registry.register(
        ToolDefinition(
            name="get_global_capital_flows_cot",
            label="华尔街聪明钱持仓(COT)、日元套息与跨境ETF流向",
            category="macro",
            description=(
                "获取 11 大期货品种 CFTC COT 周度机构持仓（Asset Manager / Leveraged Funds / Managed Money 52W分位与156W Z-Score）、"
                "日元套息交易脆弱度仪表盘、Open-RAI 风险偏好指数、全球 13 只核心 ETF 5D/20D/60D 动量及 5 大跨资产资金流比率。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_global_capital_flows_cot,
            pages=("global_macro", "overview", "national", "agents"),
            tags=("cot", "cftc", "yen_carry", "open_rai", "etf_flows", "聪明钱", "资金流向"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"Open-RAI {(d.get('open_rai') or {}).get('score', '-')} · "
                f"日元套息脆弱度 {(d.get('yen_carry_fragility') or {}).get('score', '-')}/100 · "
                f"COT {len(d.get('cot_positioning') or [])} 品种"
            ),
        )
    )

    async def _get_global_macro_calendar(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        ov = await c.global_macro_engine.get_overview(include_live_anchors=False, auto_bootstrap=True)
        cr = ov.get("cycle_risk") or {}
        oecd = dict(cr.get("oecd_cli") or {})
        oecd.pop("history", None)
        return {
            "as_of": ov.get("as_of"),
            "calendar_count": len(ov.get("calendar") or []),
            "calendar": (ov.get("calendar") or [])[:30],
            "oecd_cli": oecd,
            "imf_weo": cr.get("imf_weo"),
            "bis_debt_radar": cr.get("bis_debt_radar") or [],
        }

    registry.register(
        ToolDefinition(
            name="get_global_macro_calendar",
            label="全球重磅宏观日历与 OECD/IMF/BIS 前瞻周期",
            category="macro",
            description=(
                "获取前 2 日至未来 7 日全球 S/A/B 级重磅宏观事件日历与预期差 Surprise，"
                "以及 OECD CLI 综合领先指标、IMF WEO 中长期增长/通胀/债务预测和 BIS 私营信贷缺口/偿债率雷达。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_global_macro_calendar,
            pages=("global_macro", "overview", "agents"),
            tags=("calendar", "oecd_cli", "imf_weo", "bis_debt", "宏观日历", "前瞻预测"),
            timeout_sec=20.0,
            summarizer=lambda d: f"全球重点宏观事件 {d.get('calendar_count', 0)} 条 · OECD/IMF 前瞻底座已加载",
        )
    )

    async def _get_cross_layer_resonance(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        return await c.fusion_engine.get_cross_layer_resonance(
            force_refresh=bool(args.get("force_refresh", False))
        )

    registry.register(
        ToolDefinition(
            name="get_cross_layer_resonance",
            label="全市场六层资金流向共振雷达与事件风险护栏",
            category="macro",
            description=(
                "统一量化融合 L1 全球宏观与跨境外资、L2 国家队宽基 ETF、L3 期权与中金所机构、"
                "L4 国内 5 维周期与宽度、L5 行业 RRG 轮动、L6 短线情绪六层动能（-100~+100），"
                "自动识别机构左侧托底共振、高位派发背离、内外资分裂及未来 72h 重大宏观/交割/持仓事件护栏。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "force_refresh": {"type": "boolean", "description": "是否跳过热缓存实时重算"},
                },
            },
            handler=_get_cross_layer_resonance,
            pages=("overview", "global_macro", "intraday", "options", "national", "review", "agents"),
            tags=("cross_layer", "resonance", "divergence", "event_guard", "六层资金", "共振雷达"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"六层资金共振：{d.get('regime_label', '-')} ({float(d.get('composite_score') or 0):+.1f}) · "
                f"背离/共振信号 {len(d.get('divergences') or [])} 项"
            ),
        )
    )

    async def _get_stock_hologram(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        sym = str(args.get("symbol") or "").strip()
        if not sym:
            raise ValueError("缺少必填参数 symbol")
        raw_amt = args.get("planned_amount_yuan")
        planned = float(raw_amt) if raw_amt is not None else 50_000.0
        planned = max(0.0, min(planned, 100_000_000.0))
        return await c.fusion_engine.build_stock_hologram(sym, planned_amount_yuan=planned)

    registry.register(
        ToolDefinition(
            name="get_stock_hologram",
            label="个股八维全息评分雷达与买前组合边际体检",
            category="stock",
            description=(
                "打通全球宏观顺逆风、行业RRG轮动、72h新闻催化、短线情绪身位、技术筹码、排雷基本面、"
                "宽基衍生品风向与现有持仓60D边际相关性/行业集中度，给出0~100八维共振体检与买前组合压力评估。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "股票或ETF代码，如 600519.SH"},
                    "planned_amount_yuan": {"type": "number", "description": "拟买入金额（元），默认 50000"},
                },
                "required": ["symbol"],
            },
            handler=_get_stock_hologram,
            pages=("technical", "agents", "overview", "screener"),
            tags=("hologram", "pre_trade", "stock_score", "portfolio_fit", "八维全息", "组合体检"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"{d.get('name', d.get('symbol', ''))} 八维全息 {d.get('composite_score', '-')}/100 · {d.get('verdict', '')}"
            ),
        )
    )

    async def _get_macro_market_analogues(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        raw_k = args.get("top_k")
        raw_fwd = args.get("forward_days")
        top_k = max(1, min(int(raw_k) if raw_k is not None else 5, 10))
        fwd = max(5, min(int(raw_fwd) if raw_fwd is not None else 20, 60))
        return await c.fusion_engine.find_macro_market_analogues(top_k=top_k, forward_days=fwd)

    registry.register(
        ToolDefinition(
            name="get_macro_market_analogues",
            label="多维跨市场历史相似状态检索（20D后验大类胜率）",
            category="macro",
            description=(
                "联合当前全球 VIX、美债 10Y 实际利率、铜金比代理、沪深 300 股债性价比 ERP、"
                "A股 MA20 市场宽度与短线情绪特征向量，在 DuckDB 历史时间轴中检索最相似窗口，"
                "返回真实 20 日后验沪深 300/创业板/黄金胜率与中位数收益统计。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "top_k": {"type": "integer", "description": "最相似窗口数量，默认 5"},
                    "forward_days": {"type": "integer", "description": "后验统计交易日数，默认 20"},
                },
            },
            handler=_get_macro_market_analogues,
            pages=("global_macro", "overview", "screener", "agents"),
            tags=("analogues", "history_rhymes", "macro_regime", "历史相似", "后验统计"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"历史相似跨市场窗口 {len(d.get('matches') or [])} 个（对齐 {len(d.get('active_features') or [])} 维特征）"
            ),
        )
    )

    async def _get_sector_linkage_compare(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        res = await c.sector_linkage_engine.get_sector_compare_cockpit(
            concept=str(args.get("concept") or ""),
            symbol=str(args.get("symbol") or ""),
            trade_date=args.get("trade_date"),
            include_bars=False,
        )
        return {
            "concept": res.get("concept"),
            "trade_date": res.get("trade_date"),
            "sector_summary": res.get("sector_summary"),
            "drive_assessment": res.get("drive_assessment"),
            "trap_diagnosis": res.get("trap_diagnosis"),
            "roles": {
                k: [
                    {
                        "symbol": x["symbol"],
                        "name": x["name"],
                        "pct_chg": x["pct_chg"],
                        "ret_3m": x["ret_3m"],
                        "dist_vwap_pct": x["dist_vwap_pct"],
                        "main_net_inflow": x["main_net_inflow"],
                        "seal_amount_yi": x["seal_amount_yi"],
                        "hot_rank": x["hot_rank"],
                    }
                    for x in v
                ]
                for k, v in (res.get("roles") or {}).items()
            },
        }

    registry.register(
        ToolDefinition(
            name="get_sector_linkage_compare",
            label="板块五类角色联动对比与防拉高诱多诊断",
            category="short_term",
            description=(
                "分析指定板块或个股所在主线的五类核心角色（前排情绪龙 / 百亿容量中军 / 20cm 弹性套利 / "
                "低位补涨 / 负反馈拖累锚），量化板块整体带动性（0-100）并执行 5 项拉高诱多/主力出货红灯诊断。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "concept": {"type": "string", "description": "细分概念或行业板块名，如 华为算力 / 半导体"},
                    "symbol": {"type": "string", "description": "焦点个股代码或简称，如 000158.SZ"},
                    "trade_date": {"type": "string", "description": "可选交易日 YYYY-MM-DD"},
                },
            },
            handler=_get_sector_linkage_compare,
            pages=("linkage", "anomaly", "intraday", "technical", "sentiment"),
            tags=("linkage", "anti_trap", "sector_drive", "前排", "中军", "20cm", "低位补涨", "诱多出货"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"【{d.get('concept', '')}】带动性 {(d.get('drive_assessment') or {}).get('score', '-')} 分 · "
                f"{(d.get('trap_diagnosis') or {}).get('verdict', '')}"
            ),
        )
    )

    async def _get_intraday_sector_radar(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        res = await c.sector_linkage_engine.get_intraday_radar(trade_date=args.get("trade_date"))
        return {
            "trade_date": res.get("trade_date"),
            "session": res.get("session"),
            "decision_playbook": res.get("decision_playbook"),
            "fan_rotation": res.get("fan_rotation"),
            "seesaw_pairs": res.get("seesaw_pairs"),
            "attack_sectors": (res.get("attack_sectors") or [])[:6],
            "retreat_sectors": (res.get("retreat_sectors") or [])[:5],
            "negative_feedback_wall": {
                k: v
                for k, v in (res.get("negative_feedback_wall") or {}).items()
                if k != "items"
            },
            "hot_rank_surges": (res.get("hot_rank_surges") or [])[:8],
        }

    registry.register(
        ToolDefinition(
            name="get_intraday_sector_radar",
            label="盘中板块资金进攻/退潮双翼、跷跷板与实时决策指引",
            category="short_term",
            description=(
                "获取盘中资金进攻方向与退潮方向双翼排行、电风扇轮动强度、板块资金跷跷板、"
                "市场负反馈监控墙、全网人气飙升榜及场景化盘中操作指引。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "trade_date": {"type": "string", "description": "可选交易日 YYYY-MM-DD"},
                },
            },
            handler=_get_intraday_sector_radar,
            pages=("linkage", "anomaly", "intraday", "overview"),
            tags=("sector_radar", "attack_retreat", "seesaw", "进攻方向", "退潮方向", "电风扇", "人气飙升"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"盘中定调：{(d.get('decision_playbook') or {}).get('stance', '')} · "
                f"轮动：{(d.get('fan_rotation') or {}).get('regime', '')}"
            ),
        )
    )

    async def _get_post_market_sentiment_replay(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        res = await c.sentiment_replay_engine.get_post_market_replay(
            trade_date=args.get("trade_date"),
            concept=str(args.get("concept") or ""),
        )
        return {
            "trade_date": res.get("trade_date"),
            "replay_theme": res.get("replay_theme"),
            "sector_evolution": (res.get("sector_evolution") or [])[:8],
            "takeover_events": (res.get("takeover_events") or [])[:5],
            "resonance_events": (res.get("resonance_events") or [])[:6],
            "panic_reversals": (res.get("panic_reversals") or [])[:5],
            "abnormal_suppress_radar": (res.get("abnormal_suppress_radar") or [])[:8],
            "lhb_seat_profiles": [
                {
                    "symbol": p["symbol"],
                    "name": p["name"],
                    "profile_tag": p["profile_tag"],
                    "inst_net_yi": p["inst_net_yi"],
                    "hot_money_net_yi": p["hot_money_net_yi"],
                    "quant_buy_ratio_pct": p["quant_buy_ratio_pct"],
                    "lhasa_buy_ratio_pct": p["lhasa_buy_ratio_pct"],
                    "risk_flags": p["risk_flags"],
                }
                for p in (res.get("lhb_seat_profiles") or [])[:8]
            ],
            "high_recognition_watch_pool": (res.get("high_recognition_watch_pool") or [])[:6],
        }

    registry.register(
        ToolDefinition(
            name="get_post_market_sentiment_replay",
            label="盘后分时联动复盘、卡位共振、席位画像与次日三情景剧本",
            category="short_term",
            description=(
                "复盘指定交易日板块全天四时段强弱（主升/分歧回流/一日游/退潮）、个股卡位、共振带动、"
                "恐慌反核大长腿、3/10/30日压异动控盘、龙虎榜席位画像（游资/机构/量化/拉萨占比）"
                "以及六维高辨识度重点观察股与次日强/分歧/弱三情景推演剧本。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "trade_date": {"type": "string", "description": "交易日 YYYY-MM-DD，默认最近有效交易日"},
                    "concept": {"type": "string", "description": "可选指定主线题材名称"},
                },
            },
            handler=_get_post_market_sentiment_replay,
            pages=("review", "sentiment", "linkage"),
            tags=("post_replay", "takeover", "卡位", "共振", "压异动", "席位画像", "辨识度", "次日剧本"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"{d.get('trade_date', '')} 盘后复盘：卡位 {len(d.get('takeover_events') or [])} 起 · "
                f"核心观察池 {len(d.get('high_recognition_watch_pool') or [])} 只"
            ),
        )
    )
