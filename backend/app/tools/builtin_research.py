"""AlphaPulse 全量内置数据工具集注册（覆盖全部 14 个工作台页面、个股/行情/连板/消息/持仓/复盘与远端扶摇 MCP 桥接）。

所有工具注册至 `AlphaPulseToolRegistry` 后，自动同步暴露给：
1. 内部 AI 助手（Function Calling / ReAct 降级）；
2. AlphaPulse MCP Server（Streamable HTTP + stdio）；
3. Open REST Tool Gateway（`/api/v1/tools/*`）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.tools.base import ToolDefinition
from app.tools.facade import (
    query_enriched_portfolio,
    query_watchlist,
    resolve_symbol_or_name,
)
from app.tools.registry import PAGE_TOOL_MAPPING, AlphaPulseToolRegistry, resolve_page_id

if TYPE_CHECKING:
    from app.container import AppContainer


from .tool_payloads import _compact_quote


def register_research_tools(registry: AlphaPulseToolRegistry) -> None:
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
            "volume_analysis": data.get("volume_analysis"),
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
                "获取「国家队与宽基」页面全部真实数据：18 大宽基 ETF 当日成交量与过去 20 日均量爆量实时排行、"
                "交易所官方份额净申购资金流（1D/5D/20D/60D）、大小盘/成长资金分流、"
                "国家队三因子疑似护盘监测评分与核心 ETF 拆解，以及中央汇金/中国证金/社保/养老金/国新诚通多季度持仓穿透。"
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
            description=(
                "列出「选股与回测」中的全部策略，明确区分「我的自定义策略库」(source='custom', 含 origin 来源与历史回测摘要)"
                "与「系统模块策略库」(source='builtin' 内置模板 / source='plugin' 外部插件)，并返回全部 28 项 DSL 因子字段字典与多因子预设。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_list_screener_strategies,
            pages=("screener",),
            tags=("screener", "strategies", "dsl", "自定义策略库", "模块策略库"),
            timeout_sec=12.0,
            summarizer=lambda d: (
                f"自定义策略 {(d.get('counts') or {}).get('custom', 0)} 套 · "
                f"系统模块 {(d.get('counts') or {}).get('module', len(d.get('strategies') or []))} 套"
            ),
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
            parsed = await c.agent_service.parse_natural_language_to_dsl(nl, use_llm=True)
            res = await c.screener_engine.run_screen(
                custom_dsl=parsed["dsl"],
                run_backtest=run_backtest,
                universe_scope=universe_scope,
                exclude_st=exclude_st,
                exclude_bse=exclude_bse,
            )
            res["nl_explanation"] = parsed["explanation"]
            res["compiled_name"] = parsed["name"]
            res["compiled_dsl"] = parsed["dsl"]
            return res

        resolved_sid = sid or "builtin_right_ma_bull"
        if sid:
            listed = await c.screener_engine.list_strategies()
            matched = next(
                (
                    s
                    for s in listed.get("strategies", [])
                    if s.get("strategy_id") == sid or s.get("name") == sid
                ),
                None,
            )
            if matched is not None:
                resolved_sid = str(matched["strategy_id"])
        return await c.screener_engine.run_screen(
            strategy_id=resolved_sid,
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
        from app.engines.dynamic_watchlist import list_dynamic_groups

        group_name = str(args.get("group_name") or "").strip()
        wl = await query_watchlist(c, group_name=group_name)
        dyn = await list_dynamic_groups(c)
        return {**wl, "dynamic_groups": dyn.get("items") or []}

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
        return await _execute_page_snapshot(registry, c, args)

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


async def _execute_page_snapshot(
    registry: AlphaPulseToolRegistry, c: AppContainer, args: dict[str, Any]
) -> dict[str, Any]:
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
        calls = [
            {"tool": "get_sentiment_cycle", "arguments": {"include_pools": True, "pool_limit": 30}}
        ]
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
            {
                "tool": "get_archived_research_reports",
                "arguments": {"symbol": focus_symbol, "limit": 12},
            },
            {"tool": "get_system_overview", "arguments": {}},
        ]
    elif pid == "review":
        calls = [
            {
                "tool": "get_daily_review",
                "arguments": {"trade_date": trade_date} if trade_date else {},
            }
        ]
    elif pid == "global_macro":
        calls = [
            {"tool": "get_global_macro_regime", "arguments": {}},
            {"tool": "get_global_liquidity_pulse", "arguments": {}},
            {"tool": "get_global_macro_equity_playbook", "arguments": {}},
            {"tool": "get_global_macro_calendar", "arguments": {"days_ahead": 7}},
        ]
    elif pid == "evolution":
        calls = [
            {"tool": "get_market_cycle_regime_diagnosis", "arguments": {}},
            {"tool": "get_evolution_health_report", "arguments": {"days": 45}},
            {"tool": "get_lhb_seat_drift_alerts", "arguments": {}},
        ]
    elif pid == "linkage":
        calls = [
            {"tool": "get_intraday_sector_radar", "arguments": {}},
            {"tool": "get_sector_linkage_compare", "arguments": {}},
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

    # =========================================================================
    # 9.5 每日股票期权、中金所机构多空单与个股衍生品联合分析
    # =========================================================================
