"""AlphaPulse 全量内置数据工具集注册（覆盖全部 14 个工作台页面、个股/行情/连板/消息/持仓/复盘与远端扶摇 MCP 桥接）。

所有工具注册至 `AlphaPulseToolRegistry` 后，自动同步暴露给：
1. 内部 AI 助手（Function Calling / ReAct 降级）；
2. AlphaPulse MCP Server（Streamable HTTP + stdio）；
3. Open REST Tool Gateway（`/api/v1/tools/*`）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app import __version__
from app.core.calendar import trading_calendar
from app.tools.base import ToolDefinition
from app.tools.facade import (
    resolve_symbol_or_name,
)
from app.tools.registry import AlphaPulseToolRegistry

if TYPE_CHECKING:
    from app.container import AppContainer




def register_derivatives_tools(registry: AlphaPulseToolRegistry) -> None:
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
        custom_dsl = args.get("dsl") if isinstance(args.get("dsl"), dict) else None
        custom_name = str(args.get("strategy_name") or "").strip() or None
        nl_query = str(args.get("natural_query") or "").strip()
        compiled_explanation = ""
        if custom_dsl is None and nl_query:
            parsed = await c.agent_service.parse_natural_language_to_dsl(nl_query, use_llm=True)
            custom_dsl = parsed["dsl"]
            custom_name = custom_name or parsed["name"]
            compiled_explanation = str(parsed.get("explanation") or "")

        sid = None if custom_dsl is not None else (str(args.get("strategy_id") or "").strip() or "builtin_vcp_squeeze_breakout")
        res = await c.backtest_engine.run_backtest(
            strategy_id=sid,
            custom_dsl=custom_dsl,
            custom_name=custom_name,
            days=int(args.get("days") or 180),
            max_positions=int(args.get("max_positions") or 5),
            stop_loss_pct=float(args.get("stop_loss_pct") if args.get("stop_loss_pct") is not None else -6.0),
            trailing_trigger_pct=float(args.get("trailing_trigger_pct") or 8.0),
            trailing_drawdown_pct=float(args.get("trailing_drawdown_pct") or 5.0),
            max_hold_days=int(args.get("max_hold_days") or 10),
            use_market_gate=bool(args.get("use_market_gate", True)),
            use_macro_vix_gate=bool(args.get("use_macro_vix_gate", False)),
            exit_indicator_rule=str(args.get("exit_indicator_rule") or "none"),
            universe_limit=int(args.get("universe_limit") or 140),
        )
        out: dict[str, Any] = {
            "as_of": res.get("as_of"),
            "strategy_id": res.get("strategy_id"),
            "strategy_name": res.get("strategy_name"),
            "strategy_source": res.get("strategy_source"),
            "status": res.get("status"),
            "message": res.get("message"),
            "params": res.get("params"),
            "summary": res.get("summary"),
            "regime_breakdown": res.get("regime_breakdown"),
            "multi_regime_breakdown": res.get("multi_regime_breakdown"),
            "recent_trades": (res.get("trades") or [])[-12:],
        }
        if custom_dsl is not None:
            out["dsl"] = custom_dsl
        if compiled_explanation:
            out["nl_explanation"] = compiled_explanation
        return out

    registry.register(
        ToolDefinition(
            name="run_strategy_backtest",
            label="组合级事件驱动策略回测",
            category="screener",
            description=(
                "基于本地 DuckDB 历史日线运行严格 A 股 T+1 组合级事件回测（含涨跌停过滤、滑点佣金印花税、硬止损、移动追踪止盈、"
                "指标退出条件、沪深300 MA20 大盘闸门与全球VIX/情绪闸门），输出累计/年化/超额收益、夏普/卡玛/最大回撤、胜率盈亏比、多维行情胜率矩阵与逐笔模拟成交。\n"
                "支持三种输入方式：传入内置或自定义策略 `strategy_id`（或精确中文名）、直接传入标准 JSON `dsl`、或传入中文 `natural_query` 自动编译并回测。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "strategy_id": {
                        "type": "string",
                        "description": "可选：内置或自定义策略 ID（或精确策略名），与 dsl / natural_query 三选一",
                    },
                    "dsl": {
                        "type": "object",
                        "description": "可选：直接传入透明 JSON DSL 条件树 {logic: 'AND'|'OR', rules: [{field, op, value}]} 进行回测",
                    },
                    "natural_query": {
                        "type": "string",
                        "description": "可选：直接传中文自然语言选股策略描述，自动编译为 DSL 并执行组合回测",
                    },
                    "strategy_name": {
                        "type": "string",
                        "description": "可选：使用 dsl 或 natural_query 时的自定义策略展示名",
                    },
                    "days": {"type": "integer", "default": 180, "minimum": 40, "maximum": 500},
                    "max_positions": {"type": "integer", "default": 5, "minimum": 1, "maximum": 12},
                    "stop_loss_pct": {"type": "number", "default": -6.0, "description": "硬止损阈值(%)，如 -6"},
                    "trailing_trigger_pct": {"type": "number", "default": 8.0, "description": "移动止盈触发涨幅(%)"},
                    "trailing_drawdown_pct": {"type": "number", "default": 5.0, "description": "触发后从高点回撤止盈(%)"},
                    "max_hold_days": {"type": "integer", "default": 10, "minimum": 2, "maximum": 60, "description": "最长持有交易日数"},
                    "use_market_gate": {"type": "boolean", "default": True, "description": "沪深300跌破MA20是否禁止开新仓"},
                    "use_macro_vix_gate": {"type": "boolean", "default": False, "description": "全球VIX>=26或国内情绪<25是否禁止开新仓"},
                    "exit_indicator_rule": {
                        "type": "string",
                        "enum": ["none", "close_below_ma20", "close_below_ma10", "rsi_overbought_80"],
                        "default": "none",
                        "description": "可选技术指标离场规则",
                    },
                    "universe_limit": {"type": "integer", "default": 140, "minimum": 30, "maximum": 260},
                },
            },
            handler=_run_strategy_backtest,
            pages=("screener",),
            tags=("backtest", "strategy", "dsl", "组合回测", "夏普", "最大回撤"),
            timeout_sec=65.0,
            summarizer=lambda d: (
                f"{d.get('strategy_name', '策略回测')} · 收益 {(d.get('summary') or {}).get('total_return_pct', 0):+.2f}% · "
                f"回撤 {(d.get('summary') or {}).get('max_drawdown_pct', 0):.2f}%"
                if d.get("status") == "ok" and d.get("summary")
                else f"{d.get('strategy_name', '策略回测')} · {d.get('message') or d.get('status', '完成')}"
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
            description="检查 DuckDB 本地数据湖全量核心表的行数、标的数量、覆盖日期范围、120日成熟日线池覆盖率与断档缺失告警。",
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
        from app.core.http import push2_cooldown_guard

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
        providers = (
            c.data_router.get_health_snapshot()
            if hasattr(c.data_router, "get_health_snapshot")
            else []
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
            "providers": providers,
            "push2_cooldown": push2_cooldown_guard.status_dict(),
            "tool_runtime": registry.get_runtime_stats(),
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
            description="获取 AlphaPulse 系统健康、当前 A 股交易时段、DuckDB 数据湖统计、数据源熔断状态及整板扫描范围（providers[].scan_markets 为空表示不支持整板扫描）、已注册插件、定时推送自动化配置及扶摇 MCP 状态。",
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
