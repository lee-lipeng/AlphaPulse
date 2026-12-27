"""AlphaPulse 全量内置数据工具集注册（覆盖全部 14 个工作台页面、个股/行情/连板/消息/持仓/复盘与远端扶摇 MCP 桥接）。

所有工具注册至 `AlphaPulseToolRegistry` 后，自动同步暴露给：
1. 内部 AI 助手（Function Calling / ReAct 降级）；
2. AlphaPulse MCP Server（Streamable HTTP + stdio）；
3. Open REST Tool Gateway（`/api/v1/tools/*`）。
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from app.core.calendar import trading_calendar
from app.engines.market_insight import build_deep_market_insight
from app.tools.base import ToolDefinition
from app.tools.facade import (
    query_core_indices,
    query_intraday_ticks,
    query_kline_with_indicators,
    query_multi_period_resonance,
    query_search_securities,
    query_stock_fundamentals,
    resolve_symbol_or_name,
)
from app.tools.registry import AlphaPulseToolRegistry

if TYPE_CHECKING:
    from app.container import AppContainer


from .tool_payloads import _compact_quote, _last_non_null


def register_market_tools(registry: AlphaPulseToolRegistry) -> None:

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
                "获取市场全景页核心数据：10 大核心大盘/宽基指数实时点位与涨跌幅，以及沪深北 A 股 11 档涨跌分布、分市场样本数与实际来源、"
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
                "以及扶摇官方 / 东财免密直连 / 巨潮资讯三级正式公告列表与红/黄/绿排雷风控诊断。"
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
