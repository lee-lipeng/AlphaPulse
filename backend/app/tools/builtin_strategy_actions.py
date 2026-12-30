"""AlphaPulse 自定义策略库管理、高级回测稳健性检验与全站工作台闭环操作工具集。

本模块聚焦两大增强方向：
1. 策略研究闭环：自然语言编译 DSL → 扫描/多因子打分 → 组合回测与参数热力图/Walk-Forward 防过拟合检验 →
   自动写入「我的自定义策略库」（与系统模块策略库清晰隔离标识）；
2. 系统操作赋能：历史相似 K 线形态、同题材四维身位比价、月度复盘日历，以及面向全站日常高频操作的
   Confirm-Before-Write 一键确认执行卡（批量加自选、采纳交易计划、写交易日志、登记持仓、写复盘笔记）。
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.core.calendar import CN_TZ, trading_calendar
from app.engines.dynamic_watchlist import create_or_update_dynamic_group
from app.engines.screener_common import DSL_FIELD_CATALOG, MULTIFACTOR_PRESETS
from app.engines.workbench_hub import (
    get_review_calendar,
    get_theme_leaders,
    match_history_rhymes,
)
from app.tools.base import ToolDefinition
from app.tools.facade import resolve_symbol_or_name
from app.tools.registry import AlphaPulseToolRegistry

if TYPE_CHECKING:
    from app.container import AppContainer


def _compact_backtest_snapshot(bt: dict[str, Any]) -> dict[str, Any] | None:
    """提炼组合回测核心绩效指标，用于持久化附着在自定义策略卡片上。"""
    sm = bt.get("summary")
    if not isinstance(sm, dict) or bt.get("status") != "ok":
        return None
    params = bt.get("params") or {}
    return {
        "kind": "portfolio",
        # Copy the recorded assumptions; never assign the current engine's defaults to an older result.
        **{k: params[k] for k in (
            "signal_price_basis", "execution_price_basis", "corporate_action_basis", "cost_basis",
            "commission_rate", "min_commission_yuan", "stamp_tax_rate", "slippage_bps",
        ) if params.get(k) is not None},
        "as_of": bt.get("as_of") or datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "days": params.get("days"),
        "total_return_pct": sm.get("total_return_pct"),
        "annualized_return_pct": sm.get("annualized_return_pct"),
        "excess_return_pct": sm.get("excess_return_pct"),
        "max_drawdown_pct": sm.get("max_drawdown_pct"),
        "sharpe_ratio": sm.get("sharpe_ratio"),
        "win_rate_pct": sm.get("win_rate_pct"),
        "profit_loss_ratio": sm.get("profit_loss_ratio"),
        "total_trades": sm.get("total_trades"),
    }


def _describe_dsl_rules(dsl: dict[str, Any]) -> str:
    field_map = {f["field"]: f["label"].split(" ")[0] for f in DSL_FIELD_CATALOG}
    rules = dsl.get("rules") or []
    parts = [
        f"{field_map.get(str(r.get('field') or ''), str(r.get('field') or ''))}{r.get('op', '')}{r.get('value', '')}"
        for r in rules[:6]
        if isinstance(r, dict)
    ]
    logic = str(dsl.get("logic") or "AND").upper()
    joiner = " 且 " if logic == "AND" else " 或 "
    return joiner.join(parts)


def register_strategy_and_workbench_tools(registry: AlphaPulseToolRegistry) -> None:
    """注册自定义策略管理、防过拟合回测、工作台分析与全站操作执行卡工具。"""

    # =========================================================================
    # 1. 自然语言选股 DSL 编译与自定义策略库 CRUD
    # =========================================================================
    async def _compile_natural_language_strategy(
        c: AppContainer, args: dict[str, Any]
    ) -> dict[str, Any]:
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("请提供中文自然语言选股策略描述 prompt")
        use_llm = bool(args.get("use_llm", True))
        parsed = await c.agent_service.parse_natural_language_to_dsl(prompt, use_llm=use_llm)
        dsl = parsed.get("dsl") or {}
        return {
            "name": parsed.get("name") or prompt[:20],
            "explanation": parsed.get("explanation") or "",
            "dsl": dsl,
            "parser_mode": parsed.get("parser_mode") or "rule_compiler",
            "rules_count": len(dsl.get("rules") or []),
            "readable_rules": _describe_dsl_rules(dsl),
            "valid": True,
        }

    registry.register(
        ToolDefinition(
            name="compile_natural_language_strategy",
            label="自然语言转量化选股 DSL",
            category="screener",
            description=(
                "将用户的中文选股思路编译为经 AlphaPulse 严格校验的标准透明 JSON DSL 条件树，"
                "便于后续直接执行选股扫描、历史组合回测或保存到「我的自定义策略库」。"
            ),
            input_schema={
                "type": "object",
                "required": ["prompt"],
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "中文自然语言选股需求，例如：站上60日线、RPS20大于80、上方套牢盘小于15%且放量",
                    },
                    "use_llm": {
                        "type": "boolean",
                        "default": True,
                        "description": "是否优先用大模型编译（失败自动回退量化规则编译器）",
                    },
                },
            },
            handler=_compile_natural_language_strategy,
            pages=("screener",),
            tags=("screener", "dsl", "nl", "自然语言选股", "策略生成"),
            timeout_sec=25.0,
            summarizer=lambda d: (
                f"已编译「{d.get('name', '策略')}」({d.get('rules_count', 0)} 条规则 · {d.get('parser_mode', '')})"
            ),
        )
    )

    async def _save_custom_strategy(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        raw_dsl = args.get("dsl") if isinstance(args.get("dsl"), dict) else None
        nl_query = str(args.get("natural_query") or args.get("nl_prompt") or "").strip()
        compiled_meta: dict[str, Any] | None = None

        if raw_dsl is None:
            if not nl_query:
                raise ValueError("请提供合法的 dsl 条件树或 natural_query 自然语言描述")
            compiled_meta = await c.agent_service.parse_natural_language_to_dsl(
                nl_query, use_llm=True
            )
            raw_dsl = compiled_meta["dsl"]

        name = str(args.get("name") or (compiled_meta or {}).get("name") or "").strip()
        if not name:
            raise ValueError("请为自定义策略提供简洁明确的中文名称 name")

        category = str(args.get("category") or "AI自定义").strip()[:32] or "AI自定义"
        description = str(args.get("description") or "").strip()
        if not description:
            readable = _describe_dsl_rules(raw_dsl)
            exp = str((compiled_meta or {}).get("explanation") or "").strip()
            description = exp or (f"AI 助手构建的自定义策略：{readable}" if readable else "AI 助手生成的自定义量化选股策略")

        bt_summary = args.get("backtest_summary")
        bt_result: dict[str, Any] | None = None
        if bool(args.get("run_backtest_after_save", False)) and not isinstance(bt_summary, dict):
            bt_result = await c.backtest_engine.run_backtest(
                custom_dsl=raw_dsl,
                custom_name=name,
                days=int(args.get("backtest_days") or 180),
                max_positions=int(args.get("max_positions") or 5),
                stop_loss_pct=float(
                    args.get("stop_loss_pct") if args.get("stop_loss_pct") is not None else -6.0
                ),
                max_hold_days=int(args.get("max_hold_days") or 10),
                use_market_gate=bool(args.get("use_market_gate", True)),
                universe_limit=int(args.get("universe_limit") or 140),
            )
            bt_summary = _compact_backtest_snapshot(bt_result)

        origin = str(args.get("origin") or "ai_assistant").strip().lower()
        if origin not in ("manual", "nl_screener", "ai_assistant"):
            origin = "ai_assistant"

        saved = await c.screener_engine.save_custom_strategy(
            {
                "strategy_id": args.get("strategy_id"),
                "name": name,
                "category": category,
                "description": description,
                "dsl": raw_dsl,
                "origin": origin,
                "nl_prompt": nl_query,
                "backtest_summary": bt_summary if isinstance(bt_summary, dict) else None,
            }
        )
        out: dict[str, Any] = {
            **saved,
            "readable_rules": _describe_dsl_rules(raw_dsl),
            "strategy_saved_card": {
                "strategy_id": saved["strategy_id"],
                "name": saved["name"],
                "category": saved["category"],
                "description": saved["description"],
                "dsl": saved["dsl"],
                "source": "custom",
                "library_type": "custom",
                "library_label": saved["library_label"],
                "origin": saved["origin"],
                "origin_label": saved["origin_label"],
                "nl_prompt": saved["nl_prompt"],
                "backtest_summary": saved.get("backtest_summary"),
                "readable_rules": _describe_dsl_rules(raw_dsl),
                "updated": bool(saved.get("updated", False)),
            },
        }
        if bt_result is not None:
            out["backtest_result"] = {
                "status": bt_result.get("status"),
                "summary": bt_result.get("summary"),
                "regime_breakdown": bt_result.get("regime_breakdown"),
            }
        return out

    registry.register(
        ToolDefinition(
            name="save_custom_strategy",
            label="保存策略至我的自定义策略库",
            category="screener",
            description=(
                "将 AI 助手设计或由自然语言编译的量化选股策略直接保存/更新到用户的「我的自定义策略库」（与系统模块策略库独立标识，自动标记 origin=ai_assistant）。\n"
                "支持两种方式：直接传入标准 JSON DSL (`dsl: {logic: 'AND'|'OR', rules: [{field, op, value}]}`)，"
                "或传入中文自然语言 `natural_query` 自动编译并入库；也支持附带回测绩效 `backtest_summary` 或设置 `run_backtest_after_save=true` 顺便完成 180 天回测并存档。"
            ),
            input_schema={
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string", "description": "自定义策略名称（简洁中文，如：低套牢VCP缩量启动）"},
                    "category": {
                        "type": "string",
                        "default": "AI自定义",
                        "description": "策略分类标签（如：AI自定义 / 右侧趋势 / 短线波段 / 左侧潜伏 / 资金动量）",
                    },
                    "description": {"type": "string", "description": "策略核心选股逻辑与适用环境说明"},
                    "dsl": {
                        "type": "object",
                        "description": "标准 ScreenerEngine JSON DSL：{logic: 'AND'|'OR', rules: [{field, op, value}]}",
                    },
                    "natural_query": {
                        "type": "string",
                        "description": "可选：若未手写 dsl，可直接传中文选股条件自动编译为 DSL 并保存",
                    },
                    "nl_prompt": {
                        "type": "string",
                        "description": "可选：保留用户的原始自然语言策略描述，便于在自定义策略库回溯查看",
                    },
                    "strategy_id": {
                        "type": "string",
                        "description": "可选：更新已有自定义策略时传入其 custom_xxx ID；新建请留空",
                    },
                    "backtest_summary": {
                        "type": "object",
                        "description": "可选：若此前已运行回测，可将 summary（如 total_return_pct/max_drawdown_pct/sharpe_ratio/win_rate_pct）一并存档",
                    },
                    "run_backtest_after_save": {
                        "type": "boolean",
                        "default": False,
                        "description": "保存同时是否自动运行一次组合回测并把核心成绩挂到该自定义策略上",
                    },
                    "backtest_days": {"type": "integer", "default": 180, "minimum": 40, "maximum": 500},
                },
            },
            handler=_save_custom_strategy,
            pages=("screener", "overview", "agents"),
            tags=("strategy", "custom_strategy", "save", "自定义策略库", "添加策略"),
            read_only=False,
            access_level="propose_mutation",
            timeout_sec=65.0,
            summarizer=lambda d: (
                f"已{'更新' if d.get('updated') else '添加'}自定义策略「{d.get('name', '')}」({d.get('strategy_id', '')})"
            ),
        )
    )

    async def _delete_custom_strategy(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        sid = str(args.get("strategy_id") or "").strip()
        if not sid:
            raise ValueError("请指定要删除的自定义策略 strategy_id")
        listed = await c.screener_engine.list_strategies()
        target = next(
            (
                s
                for s in listed.get("strategies", [])
                if s.get("strategy_id") == sid or s.get("name") == sid
            ),
            None,
        )
        if target is None:
            raise ValueError(f"未找到策略: {sid}")
        if target.get("source") != "custom":
            raise ValueError(f"「{target.get('name')}」属于系统模块策略库，不可删除")

        resolved_id = str(target["strategy_id"])
        target_name = str(target.get("name") or resolved_id)
        if not bool(args.get("confirm", False)):
            return {
                "action_card": {
                    "card_id": f"act_del_strat_{resolved_id}_{int(datetime.now(CN_TZ).timestamp())}",
                    "action_type": "delete_custom_strategy",
                    "symbol": "",
                    "name": target_name,
                    "live_price": None,
                    "title": f"确认删除自定义策略：{target_name}",
                    "summary": f"策略 ID：{resolved_id} · 分类：{target.get('category', '自定义策略')}。删除后无法恢复。",
                    "payload": {
                        "strategy_id": resolved_id,
                        "name": target_name,
                    },
                }
            }
        deleted = await c.screener_engine.delete_custom_strategy(resolved_id)
        return {"deleted": deleted, "strategy_id": resolved_id, "name": target_name}

    registry.register(
        ToolDefinition(
            name="delete_custom_strategy",
            label="删除我的自定义策略（确认卡）",
            category="screener",
            description="安全删除用户「我的自定义策略库」中的指定自定义策略（系统模块内置策略不可删除）；默认生成确认执行卡防误删。",
            input_schema={
                "type": "object",
                "required": ["strategy_id"],
                "properties": {
                    "strategy_id": {"type": "string", "description": "待删除的自定义策略 ID（或精确中文名）"},
                },
            },
            handler=_delete_custom_strategy,
            pages=("screener",),
            tags=("strategy", "custom_strategy", "delete", "删除策略"),
            read_only=False,
            access_level="propose_mutation",
            timeout_sec=12.0,
            summarizer=lambda d: (
                f"已生成删除确认卡：{(d.get('action_card') or {}).get('name', d.get('name', ''))}"
            ),
        )
    )

    async def _subscribe_dynamic_watchlist_group(
        c: AppContainer, args: dict[str, Any]
    ) -> dict[str, Any]:
        sid = str(args.get("strategy_id") or "").strip()
        if not sid:
            raise ValueError("请指定要添加到动态自选分组的 strategy_id（或精确策略名）")
        res = await create_or_update_dynamic_group(
            c,
            strategy_id=sid,
            name=str(args.get("name") or ""),
            universe_scope=str(args.get("universe_scope") or "core"),
            exclude_st=bool(args.get("exclude_st", True)),
            exclude_bse=bool(args.get("exclude_bse", False)),
            max_items=int(args.get("max_items") or 30),
            refresh_interval_sec=int(args.get("refresh_interval_sec") or 60),
            run_immediately=True,
        )
        grp = res["group"]
        top_items = [
            {
                "symbol": it["symbol"],
                "name": it["name"],
                "price": (it.get("quote") or {}).get("price"),
                "pct_chg": (it.get("quote") or {}).get("pct_chg"),
                "score": it.get("score"),
            }
            for it in (res.get("items") or [])[:10]
        ]
        return {
            "group": grp,
            "matched_count": grp.get("last_matched_count", len(res.get("items") or [])),
            "top_items": top_items,
            "dynamic_group_saved_card": {
                **grp,
                "top_items": top_items[:5],
            },
        }

    registry.register(
        ToolDefinition(
            name="subscribe_dynamic_watchlist_group",
            label="将策略添加为自选动态分组",
            category="portfolio",
            description=(
                "将指定的「我的自定义策略」或「系统模块策略」订阅为首页「自选观察」与右侧盯盘窄栏中的「动态策略分组」，"
                "分组会根据绑定策略自动实时刷新满足条件的最新个股，无需每次切回条件选股页查看。"
            ),
            input_schema={
                "type": "object",
                "required": ["strategy_id"],
                "properties": {
                    "strategy_id": {"type": "string", "description": "策略 ID（custom_xxx / builtin_xxx）或精确中文策略名"},
                    "name": {"type": "string", "default": "", "description": "可选：动态自选分组标题（留空默认使用策略名称）"},
                    "universe_scope": {
                        "type": "string",
                        "enum": ["core", "watchlist", "lake"],
                        "default": "core",
                        "description": "动态扫描股票池：core(核心龙头池) / watchlist(自选股池) / lake(全数据湖池)",
                    },
                    "exclude_st": {"type": "boolean", "default": True},
                    "exclude_bse": {"type": "boolean", "default": False},
                    "max_items": {"type": "integer", "default": 30, "minimum": 5, "maximum": 100},
                    "refresh_interval_sec": {"type": "integer", "default": 60, "minimum": 15, "maximum": 600},
                },
            },
            handler=_subscribe_dynamic_watchlist_group,
            pages=("screener", "overview"),
            tags=("watchlist", "dynamic_group", "strategy", "动态自选", "动态分组", "订阅策略"),
            read_only=False,
            access_level="propose_mutation",
            timeout_sec=45.0,
            summarizer=lambda d: (
                f"已订阅动态自选分组「{(d.get('group') or {}).get('name', '')}」· 实时命中 {d.get('matched_count', 0)} 只"
            ),
        )
    )

    # =========================================================================
    # 2. 多因子综合打分选股 & 参数热力图 / Walk-Forward 防过拟合检验
    # =========================================================================
    async def _run_multifactor_screener(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        use_macro_adaptive = bool(args.get("use_macro_adaptive", False))
        preset_id = str(args.get("preset_id") or "").strip()
        raw_factors = args.get("factors") if isinstance(args.get("factors"), list) else None
        standardize = "zscore" if str(args.get("standardize") or "rank").lower() == "zscore" else "rank"
        industry_neutral = bool(args.get("industry_neutral", False))
        preset_name = str(args.get("preset_name") or "").strip()
        exclude_red_risk = bool(args.get("exclude_red_risk", False))
        only_rrg_strong = bool(args.get("only_rrg_strong", False))
        macro_tailwind_boost = bool(args.get("macro_tailwind_boost", False))
        adaptive_profile: dict[str, Any] | None = None

        if use_macro_adaptive and raw_factors is None:
            adaptive_profile = await c.fusion_engine.build_macro_adaptive_screener_profile()
            raw_factors = adaptive_profile.get("factors") or []
            preset_name = preset_name or str(adaptive_profile.get("preset_name") or "宏观自适应多因子")
            standardize = "zscore" if adaptive_profile.get("standardize") == "zscore" else "rank"
            industry_neutral = bool(adaptive_profile.get("industry_neutral", False))
            rec = adaptive_profile.get("recommended_filters") or {}
            exclude_red_risk = bool(args.get("exclude_red_risk", rec.get("exclude_red_risk", True)))
            only_rrg_strong = bool(args.get("only_rrg_strong", rec.get("only_rrg_strong", False)))
            macro_tailwind_boost = bool(
                args.get("macro_tailwind_boost", rec.get("macro_tailwind_boost", True))
            )
        elif raw_factors is None:
            preset = next(
                (
                    p
                    for p in MULTIFACTOR_PRESETS
                    if p["preset_id"] == preset_id or p["name"] == preset_id
                ),
                MULTIFACTOR_PRESETS[0],
            )
            raw_factors = preset["factors"]
            preset_name = preset_name or preset["name"]
            standardize = "zscore" if preset.get("standardize") == "zscore" else "rank"
            industry_neutral = bool(args.get("industry_neutral", preset.get("industry_neutral", False)))

        universe_scope = str(args.get("universe_scope") or "core").strip()
        if universe_scope not in ("core", "watchlist", "lake"):
            universe_scope = "core"

        res = await c.screener_engine.run_multifactor_score(
            factors=raw_factors,
            standardize=standardize,
            industry_neutral=industry_neutral,
            universe_scope=universe_scope,
            exclude_st=bool(args.get("exclude_st", True)),
            exclude_bse=bool(args.get("exclude_bse", False)),
            min_amount_yi=float(args.get("min_amount_yi") if args.get("min_amount_yi") is not None else 1.0),
            top_n=max(5, min(int(args.get("top_n") or 20), 60)),
            preset_name=preset_name or "自定义多因子打分",
            exclude_red_risk=exclude_red_risk,
            only_rrg_strong=only_rrg_strong,
            macro_tailwind_boost=macro_tailwind_boost,
        )
        if adaptive_profile is not None:
            res["macro_adaptive_rationale"] = adaptive_profile.get("rationale")
            res["global_quadrant"] = adaptive_profile.get("global_quadrant")
        return res

    registry.register(
        ToolDefinition(
            name="run_multifactor_screener",
            label="横截面多因子综合打分选股",
            category="screener",
            description=(
                "运行 AlphaPulse 横截面多因子加权复合打分选股（Rank 百分位或去极值 Z-Score + 行业中性化），"
                "支持预设模型（mf_trend_balanced 全天候趋势成长 / mf_rs_low_resistance 强势轻阻力 / mf_left_value_margin 低估左侧）、"
                "一键全球宏观自适应权重 (`use_macro_adaptive=true`)、自定义因子权重，以及红灯排雷/RRG 强行业/宏观顺风过滤。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "preset_id": {
                        "type": "string",
                        "description": "预设模型 ID：mf_trend_balanced / mf_rs_low_resistance / mf_left_value_margin",
                    },
                    "use_macro_adaptive": {
                        "type": "boolean",
                        "default": False,
                        "description": "是否自动读取当前全球宏观四象限与国内周期共振，加载自适应多因子权重方案",
                    },
                    "factors": {
                        "type": "array",
                        "description": "可选：自定义多因子权重列表，每项 {field, weight, direction: 'desc'|'asc'}",
                        "items": {"type": "object"},
                    },
                    "standardize": {"type": "string", "enum": ["rank", "zscore"], "default": "rank"},
                    "industry_neutral": {"type": "boolean", "default": False},
                    "universe_scope": {"type": "string", "enum": ["core", "watchlist", "lake"], "default": "core"},
                    "exclude_red_risk": {"type": "boolean", "default": False, "description": "是否剔除近30日红灯排雷公告标的"},
                    "only_rrg_strong": {"type": "boolean", "default": False, "description": "是否仅保留行业 RRG 领先/改善象限标的"},
                    "macro_tailwind_boost": {"type": "boolean", "default": False},
                    "top_n": {"type": "integer", "default": 20, "minimum": 5, "maximum": 60},
                },
            },
            handler=_run_multifactor_screener,
            pages=("screener", "trend", "overview"),
            tags=("screener", "multifactor", "多因子", "打分选股", "宏观自适应"),
            timeout_sec=45.0,
            summarizer=lambda d: (
                f"{d.get('preset_name', '多因子打分')} · 扫描 {d.get('scanned_count', 0)} 只，输出前 {len(d.get('matches') or [])} 名"
            ),
        )
    )

    async def _run_strategy_robustness_check(
        c: AppContainer, args: dict[str, Any]
    ) -> dict[str, Any]:
        mode = str(args.get("mode") or "heatmap").strip().lower()
        if mode not in ("heatmap", "walk_forward", "both"):
            mode = "heatmap"

        custom_dsl = args.get("dsl") if isinstance(args.get("dsl"), dict) else None
        custom_name = str(args.get("strategy_name") or "").strip() or None
        nl = str(args.get("natural_query") or "").strip()
        if custom_dsl is None and nl:
            parsed = await c.agent_service.parse_natural_language_to_dsl(nl, use_llm=True)
            custom_dsl = parsed["dsl"]
            custom_name = custom_name or parsed["name"]

        sid = None if custom_dsl is not None else (str(args.get("strategy_id") or "").strip() or "builtin_vcp_squeeze_breakout")
        common_kwargs: dict[str, Any] = {
            "strategy_id": sid,
            "custom_dsl": custom_dsl,
            "custom_name": custom_name,
            "days": int(args.get("days") or (240 if mode in ("walk_forward", "both") else 180)),
            "max_positions": int(args.get("max_positions") or 5),
            "trailing_trigger_pct": float(args.get("trailing_trigger_pct") or 8.0),
            "trailing_drawdown_pct": float(args.get("trailing_drawdown_pct") or 5.0),
            "use_market_gate": bool(args.get("use_market_gate", True)),
            "exit_indicator_rule": str(args.get("exit_indicator_rule") or "none"),
            "universe_limit": int(args.get("universe_limit") or 120),
        }

        out: dict[str, Any] = {"mode": mode}
        if mode in ("heatmap", "both"):
            hm = await c.backtest_engine.run_parameter_heatmap(
                **common_kwargs,
                stop_loss_values=args.get("stop_loss_values"),
                hold_days_values=args.get("hold_days_values"),
            )
            out["strategy_id"] = hm.get("strategy_id")
            out["strategy_name"] = hm.get("strategy_name")
            out["heatmap"] = {
                "status": hm.get("status"),
                "message": hm.get("message"),
                "robustness": hm.get("robustness"),
                "diagnosis": hm.get("diagnosis"),
                "positive_cell_ratio_pct": hm.get("positive_cell_ratio_pct"),
                "avg_return_pct": hm.get("avg_return_pct"),
                "best_cell": hm.get("best_cell"),
                "cells": hm.get("cells") or [],
            }
        if mode in ("walk_forward", "both"):
            wf = await c.backtest_engine.run_walk_forward_validation(
                **common_kwargs,
                folds=int(args.get("folds") or 3),
            )
            out["strategy_id"] = out.get("strategy_id") or wf.get("strategy_id")
            out["strategy_name"] = out.get("strategy_name") or wf.get("strategy_name")
            out["walk_forward"] = {
                "status": wf.get("status"),
                "message": wf.get("message"),
                "summary": wf.get("summary"),
                "folds": wf.get("folds") or [],
            }
        return out

    registry.register(
        ToolDefinition(
            name="run_strategy_robustness_check",
            label="策略参数热力图与样本外防过拟合验证",
            category="screener",
            description=(
                "对指定策略（内置/自定义策略 ID、透明 JSON DSL 或自然语言策略）运行专业防过拟合检验：\n"
                "- mode='heatmap'：扫描止损阈值 × 最长持有周期二维网格，鉴别稳健参数高原 vs 过拟合孤岛，并给出最优稳健参数；\n"
                "- mode='walk_forward'：滚动样本内(IS)寻优 + 样本外(OOS)盲测，量化评估收益衰减与过拟合风险；\n"
                "- mode='both'：同时运行两项检验。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["heatmap", "walk_forward", "both"], "default": "heatmap"},
                    "strategy_id": {"type": "string", "description": "内置或自定义策略 ID（或精确中文策略名）"},
                    "dsl": {"type": "object", "description": "可选：直接传入 JSON DSL 条件树"},
                    "natural_query": {"type": "string", "description": "可选：自然语言策略描述"},
                    "strategy_name": {"type": "string", "description": "可选：临时 DSL 策略显示名"},
                    "days": {"type": "integer", "default": 180, "minimum": 60, "maximum": 500},
                    "folds": {"type": "integer", "default": 3, "minimum": 2, "maximum": 5},
                    "max_positions": {"type": "integer", "default": 5, "minimum": 1, "maximum": 12},
                    "use_market_gate": {"type": "boolean", "default": True},
                    "exit_indicator_rule": {
                        "type": "string",
                        "enum": ["none", "close_below_ma20", "close_below_ma10", "rsi_overbought_80"],
                        "default": "none",
                    },
                },
            },
            handler=_run_strategy_robustness_check,
            pages=("screener",),
            tags=("backtest", "heatmap", "walk_forward", "防过拟合", "参数稳健性", "参数优化"),
            timeout_sec=75.0,
            summarizer=lambda d: (
                f"{d.get('strategy_name', '策略检验')} · "
                + (
                    f"热力图稳健性 {(d.get('heatmap') or {}).get('robustness', '-')}"
                    if d.get("heatmap")
                    else ""
                )
                + (
                    f" OOS风险 {((d.get('walk_forward') or {}).get('summary') or {}).get('overfit_risk', '-')}"
                    if d.get("walk_forward")
                    else ""
                )
            ).strip(),
        )
    )

    # =========================================================================
    # 3. 历史相似形态、同题材四维身位比价与月度盈亏日历
    # =========================================================================
    async def _match_stock_history_rhymes(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        raw_sym = str(args.get("symbol") or "").strip()
        if not raw_sym:
            raise ValueError("请提供股票代码或中文名称 symbol")
        return await match_history_rhymes(
            c,
            raw_sym,
            window=int(args.get("window") or 20),
            forward_days=int(args.get("forward_days") or 10),
            top_k=int(args.get("top_k") or 5),
        )

    registry.register(
        ToolDefinition(
            name="match_stock_history_rhymes",
            label="历史相似 K 线形态匹配 (History Rhymes)",
            category="technical",
            description=(
                "基于本地 DuckDB 历史日线检索与当前标的近 N 日量价走势最相似的 Top-K 历史形态切片，"
                "输出后续 T+3 / T+5 / T+10 的真实上涨胜率与收益分位数分布，辅助判断当前形态胜率。"
            ),
            input_schema={
                "type": "object",
                "required": ["symbol"],
                "properties": {
                    "symbol": {"type": "string", "description": "股票代码或中文名称"},
                    "window": {"type": "integer", "default": 20, "minimum": 10, "maximum": 40},
                    "forward_days": {"type": "integer", "default": 10, "minimum": 5, "maximum": 20},
                    "top_k": {"type": "integer", "default": 5, "minimum": 3, "maximum": 8},
                },
            },
            handler=_match_stock_history_rhymes,
            pages=("technical", "trend"),
            tags=("rhymes", "pattern", "相似K线", "历史形态"),
            timeout_sec=18.0,
            summarizer=lambda d: (
                f"{d.get('name', d.get('symbol', ''))} 匹配 {len(d.get('matches') or [])} 段相似形态 · "
                f"T+5 胜率 {(d.get('stats') or {}).get('win_rate_t5_pct', '-')}%"
            ),
        )
    )

    async def _get_theme_leader_matrix(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        return await get_theme_leaders(
            c,
            concept=str(args.get("concept") or ""),
            symbol=str(args.get("symbol") or ""),
            limit=max(5, min(int(args.get("limit") or 16), 30)),
        )

    registry.register(
        ToolDefinition(
            name="get_theme_leader_matrix",
            label="同题材四维身位比价雷达",
            category="market",
            description=(
                "按概念题材名或指定个股自动定位其核心概念，输出同题材内的空间龙头、20cm 弹性先锋、百亿中军与跟风梯度实时比价排行。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "concept": {"type": "string", "default": "", "description": "概念/行业名，如 AI算力 / 固态电池 / 低空经济"},
                    "symbol": {"type": "string", "default": "", "description": "可选：传个股代码或名称自动反查其所属概念并标出身位"},
                    "limit": {"type": "integer", "default": 16, "minimum": 5, "maximum": 30},
                },
            },
            handler=_get_theme_leader_matrix,
            pages=("technical", "sentiment", "linkage", "anomaly"),
            tags=("theme", "leader", "同题材", "身位比价", "中军", "龙头"),
            timeout_sec=18.0,
            summarizer=lambda d: (
                f"题材「{d.get('concept', '-')}」共 {d.get('total_peers', 0)} 股 · 上涨率 {d.get('up_ratio_pct', 0):.0f}%"
            ),
        )
    )

    async def _get_monthly_review_calendar(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        year = int(args["year"]) if args.get("year") is not None else None
        month = int(args["month"]) if args.get("month") is not None else None
        return await get_review_calendar(c, year=year, month=month)

    registry.register(
        ToolDefinition(
            name="get_monthly_review_calendar",
            label="月度交易盈亏日历与纪律诊断",
            category="review",
            description="获取指定月份的每日交易盈亏日历热力图数据、月度胜率统计及个人交易纪律量化体检洞察。",
            input_schema={
                "type": "object",
                "properties": {
                    "year": {"type": "integer", "minimum": 2020, "maximum": 2035},
                    "month": {"type": "integer", "minimum": 1, "maximum": 12},
                },
            },
            handler=_get_monthly_review_calendar,
            pages=("review", "overview"),
            tags=("review", "calendar", "盈亏日历", "纪律体检"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"{d.get('year', '')}-{int(d.get('month') or 0):02d} 盈亏日历 · "
                f"洞察 {len(d.get('insights') or [])} 条"
            ),
        )
    )

    # =========================================================================
    # 4. 全站日常闭环 Confirm-Before-Write 一键确认执行卡工具
    # =========================================================================
    async def _propose_workbench_action(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        action_type = str(args.get("action_type") or "").strip()
        payload = dict(args.get("payload") or {})
        raw_sym = str(args.get("symbol") or payload.get("symbol") or "").strip()
        sym = ""
        stock_name = str(args.get("name") or payload.get("name") or "").strip()
        live_px: float | None = None

        q_map = c.universe_engine.get_latest_quotes_map() if getattr(c, "universe_engine", None) else {}
        if raw_sym:
            try:
                sym, resolved_name = await resolve_symbol_or_name(c, raw_sym)
                stock_name = stock_name or resolved_name
                payload["symbol"] = sym
                if stock_name and "name" in payload:
                    payload["name"] = stock_name
                q = q_map.get(sym)
                if q and q.price > 0:
                    live_px = round(float(q.price), 2)
                    stock_name = stock_name or q.name
            except Exception:  # noqa: BLE001
                sym = raw_sym

        if action_type == "batch_add_watchlist":
            raw_items = payload.get("items") or []
            norm_items: list[dict[str, Any]] = []
            for item in raw_items[:20]:
                if isinstance(item, str):
                    item = {"symbol": item}
                if not isinstance(item, dict) or not item.get("symbol"):
                    continue
                s_raw = str(item["symbol"]).strip()
                s_name = str(item.get("name") or "").strip()
                try:
                    s_std, r_nm = await resolve_symbol_or_name(c, s_raw)
                    s_name = s_name or r_nm
                except Exception:  # noqa: BLE001
                    s_std = s_raw
                entry: dict[str, Any] = {
                    "symbol": s_std,
                    "name": s_name or s_std,
                }
                if item.get("note"):
                    entry["note"] = str(item["note"])[:200]
                if item.get("alert_above") is not None:
                    entry["alert_above"] = float(item["alert_above"])
                if item.get("alert_below") is not None:
                    entry["alert_below"] = float(item["alert_below"])
                norm_items.append(entry)
            payload["items"] = norm_items
            payload["group_name"] = str(payload.get("group_name") or "AI精选").strip()[:32] or "AI精选"

        elif action_type == "record_trade_journal":
            payload["trade_date"] = str(
                payload.get("trade_date") or trading_calendar.effective_data_trading_day().isoformat()
            )
            if sym:
                payload["symbol"] = sym
            if stock_name:
                payload["name"] = stock_name

        elif action_type == "save_daily_review_note":
            payload["trade_date"] = str(
                payload.get("trade_date") or trading_calendar.effective_data_trading_day().isoformat()
            )

        card_id = f"act_wb_{action_type}_{sym or 'batch'}_{int(datetime.now(CN_TZ).timestamp())}"
        return {
            "action_card": {
                "card_id": card_id,
                "action_type": action_type,
                "symbol": sym,
                "name": stock_name or sym,
                "live_price": live_px,
                "title": str(args.get("title") or "确认执行工作台操作"),
                "summary": str(args.get("summary") or ""),
                "payload": payload,
            }
        }

    registry.register(
        ToolDefinition(
            name="propose_workbench_action",
            label="生成全站工作台一键确认执行卡（批量加自选/采纳计划/写日志/登记持仓/复盘笔记）",
            category="portfolio",
            description=(
                "当用户要求 AI 助手代为执行系统写操作时调用，生成带清晰参数的 Confirm-Before-Write 一键确认执行卡，用户点击即可安全落库。\n"
                "支持的 action_type 与 payload：\n"
                "- batch_add_watchlist: 批量添加股票到指定自选分组，payload={group_name?, items: [{symbol, name?, note?, alert_above?, alert_below?}]}\n"
                "- adopt_trade_plan: 个股一键采纳交易计划（同时写入自选预警/模拟持仓/买前计划日志），payload={symbol, entry_price, stop_loss, target_price?, shares?, thesis?, strategy_tag?, add_to_watchlist?, add_to_portfolio?, record_journal?}\n"
                "- upsert_simulated_position: 登记或更新一笔模拟持仓，payload={symbol, shares, avg_cost, stop_loss?, target_price?, theme?, thesis?}\n"
                "- record_trade_journal: 撰写并记录交易日志/错题复盘，payload={symbol?, name?, trade_date?, direction?('buy'|'sell'|'observe'), entry_pattern?, market_stage?, mistake_tag?, pnl_pct?, reflection, next_plan?}\n"
                "- save_daily_review_note: 保存指定交易日的个人复盘笔记，payload={trade_date?, user_note}"
            ),
            input_schema={
                "type": "object",
                "required": ["action_type", "title", "payload"],
                "properties": {
                    "action_type": {
                        "type": "string",
                        "enum": [
                            "batch_add_watchlist",
                            "adopt_trade_plan",
                            "upsert_simulated_position",
                            "record_trade_journal",
                            "save_daily_review_note",
                        ],
                    },
                    "symbol": {"type": "string", "description": "关联证券代码或名称（可选）"},
                    "name": {"type": "string", "description": "标的简称（可选）"},
                    "title": {"type": "string", "description": "确认卡片标题"},
                    "summary": {"type": "string", "description": "操作摘要与风控核对说明"},
                    "payload": {"type": "object", "description": "待落库的结构化参数"},
                },
            },
            handler=_propose_workbench_action,
            pages=("overview", "screener", "technical", "review", "intraday", "trend"),
            tags=("action", "watchlist", "trade_plan", "journal", "portfolio", "review_note", "执行卡"),
            read_only=True,
            access_level="propose_mutation",
            timeout_sec=12.0,
            summarizer=lambda d: f"已生成确认执行卡：{(d.get('action_card') or {}).get('title', '')}",
        )
    )
