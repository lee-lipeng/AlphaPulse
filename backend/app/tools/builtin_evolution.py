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
    resolve_symbol_or_name,
)
from app.tools.registry import AlphaPulseToolRegistry

if TYPE_CHECKING:
    from app.container import AppContainer




def register_evolution_tools(registry: AlphaPulseToolRegistry) -> None:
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

    # =========================================================================
    # v4.0 自主进化智能体与龙虎榜席位动力学工具群（只读 / 沙箱仿真 / 受控提案）
    # =========================================================================
    async def _get_market_cycle_regime_diagnosis(c: AppContainer, _args: dict[str, Any]) -> dict[str, Any]:
        return await c.regime_detector.detect_and_sync(persist=False)

    registry.register(
        ToolDefinition(
            name="get_market_cycle_regime_diagnosis",
            label="顺指数同周期市场环境与适配策略诊断",
            category="evolution",
            description=(
                "基于核心指数多周期均线结构、市场宽度、成交量能与短线情绪炸板率，"
                "判定当前所处的顺指数大周期（情绪主升/指数趋势牛/缩量电风扇轮动/退潮防守）及最契合的顺周期主攻策略与仓位建议。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_market_cycle_regime_diagnosis,
            pages=("evolution", "overview", "intraday", "trend", "review"),
            tags=("regime", "cycle", "顺指数", "周期行情", "evolution"),
            access_level="read_only",
            timeout_sec=12.0,
            summarizer=lambda d: (
                f"当前周期：{d.get('regime_label', d.get('regime', '-'))}（置信度 {float(d.get('confidence') or 0) * 100:.0f}%）· "
                f"主攻：{(d.get('aligned_decision') or {}).get('preferred_style', '-')}"
            ),
        )
    )

    async def _get_seat_behavior_profile(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        branch = str(args.get("branch_name") or "").strip()
        if not branch:
            items = await c.lhb_dynamics_engine.list_dynamic_seat_profiles(
                regime=str(args.get("regime") or "ALL"),
                limit=int(args.get("limit") or 15),
            )
            return {"mode": "ranking", "count": len(items), "items": items}
        return await c.lhb_dynamics_engine.get_branch_deep_profile(branch, limit=int(args.get("limit") or 20))

    registry.register(
        ToolDefinition(
            name="get_seat_behavior_profile",
            label="龙虎榜营业部席位操盘DNA与五态次日行为画像",
            category="short_term",
            description=(
                "查询指定营业部（或全市场活跃排行）的历史跨日操作轨迹与经贝叶斯收缩的次日五态概率："
                "核按钮砸盘、冲高顺势兑现、锁仓格局、分歧继续加仓、高频双向做T，以及近期风格漂移与协同军团。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "branch_name": {"type": "string", "description": "可选：营业部名称或关键词（留空则返回活跃席位排行）"},
                    "regime": {"type": "string", "default": "ALL", "description": "可选市场周期：ALL/HOT_SPECULATION/TREND_BULL/ROTATION_FAN/BEAR_DEFENSIVE"},
                    "limit": {"type": "integer", "default": 15},
                },
            },
            handler=_get_seat_behavior_profile,
            pages=("evolution", "review", "sentiment"),
            tags=("lhb", "seat", "席位画像", "砸盘", "格局", "加仓", "做T"),
            access_level="read_only",
            timeout_sec=12.0,
            summarizer=lambda d: (
                f"席位「{d.get('branch_name')}」原型：{(d.get('profile') or {}).get('inferred_archetype', '-')}"
                if d.get("branch_name")
                else f"已返回 {d.get('count', 0)} 个活跃席位五态行为画像"
            ),
        )
    )

    async def _get_stock_lhb_game_forecast(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        raw_sym = str(args.get("symbol") or "").strip()
        sym, _ = await resolve_symbol_or_name(c, raw_sym)
        return await c.lhb_dynamics_engine.forecast_stock_next_day(
            sym,
            trade_date=args.get("trade_date"),
            regime=args.get("regime"),
        )

    registry.register(
        ToolDefinition(
            name="get_stock_lhb_game_forecast",
            label="个股龙虎榜多席位次日博弈推演与反制剧本",
            category="short_term",
            description=(
                "基于目标股票近期龙虎榜买五席位的历史操盘习惯与协同/毒药同车图谱，"
                "聚合预测次日核砸、冲高兑现、锁仓格局、加仓与做T的概率分布，并生成具名席位反制操作剧本。"
            ),
            input_schema={
                "type": "object",
                "required": ["symbol"],
                "properties": {
                    "symbol": {"type": "string", "description": "股票代码或中文名称"},
                    "trade_date": {"type": "string", "description": "可选上榜日期 YYYY-MM-DD"},
                    "regime": {"type": "string", "description": "可选市场周期代码"},
                },
            },
            handler=_get_stock_lhb_game_forecast,
            pages=("technical", "review", "sentiment", "intraday", "evolution"),
            tags=("lhb", "next_day", "砸盘", "格局", "席位博弈", "协同图谱"),
            access_level="read_only",
            timeout_sec=12.0,
            summarizer=lambda d: (
                f"{d.get('symbol')} 次日席位博弈：{d.get('dominant_label', '-')} · "
                f"抛压 {float(d.get('sell_pressure_prob') or 0) * 100:.0f}% / 格局 {float(d.get('hold_support_prob') or 0) * 100:.0f}%"
                if d.get("has_lhb_data")
                else f"{d.get('symbol')} 近期无龙虎榜记录"
            ),
        )
    )

    async def _get_lhb_seat_drift_alerts(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        return await c.lhb_dynamics_engine.get_drift_and_darkhorse_alerts(limit=int(args.get("limit") or 12))

    registry.register(
        ToolDefinition(
            name="get_lhb_seat_drift_alerts",
            label="龙虎榜席位风格漂移、新晋黑马与协同军团雷达",
            category="short_term",
            description=(
                "实时扫描全市场龙虎榜活跃营业部的近期风格漂移（JS散度告警，如格局游资突然转为砸盘兑现）、"
                "尚未打标的高胜率新晋黑马营业部，以及疑似同一资金分仓马甲与毒药同车图谱。"
            ),
            input_schema={
                "type": "object",
                "properties": {"limit": {"type": "integer", "default": 12}},
            },
            handler=_get_lhb_seat_drift_alerts,
            pages=("evolution", "review", "sentiment"),
            tags=("lhb", "drift", "马甲", "黑马席位", "协同图谱", "毒药同车"),
            access_level="read_only",
            timeout_sec=12.0,
            summarizer=lambda d: (
                f"席位雷达：漂移告警 {len(d.get('drift_alerts') or [])} 个 · "
                f"新晋黑马 {len(d.get('darkhorse_branches') or [])} 个 · "
                f"协同/毒药关系 {len(d.get('graph_highlights') or [])} 组"
            ),
        )
    )

    async def _get_evolution_health_and_policies(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        domain = str(args.get("domain") or "").strip()
        health = await c.evolution_engine.get_strategy_health_attribution(days=int(args.get("days") or 30))
        regime = c.policy_registry.current_regime
        domains = c.policy_registry.list_domains_catalog(regime=regime)
        if domain:
            domains = [d for d in domains if d["domain"] == domain]
        proposals = await c.evolution_engine.list_proposals(limit=12)
        return {
            "autonomy_level": c.policy_registry.autonomy_level,
            "current_regime": regime,
            "health": health,
            "domains": [
                {"domain": d["domain"], "label": d["label"], "version_id": d["version_id"], "status": d["status"], "payload": d["payload"]}
                for d in domains
            ],
            "recent_proposals": [
                {"proposal_id": p["proposal_id"], "domain": p["domain"], "regime": p["regime"], "title": p["title"], "status": p["status"]}
                for p in proposals[:8]
            ],
        }

    registry.register(
        ToolDefinition(
            name="get_evolution_health_and_policies",
            label="全系统策略健康归因与可演化参数矩阵查询",
            category="evolution",
            description=(
                "查询全站 7 大盘中策略近 30 日真实 T+1 胜率/均盈/退化告警、AI 研报 T+5 校准、个人交易账本错题归因、"
                "当前 8 大策略域生效参数矩阵与近期进化提案状态。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "domain": {"type": "string", "description": "可选：筛选特定策略域，如 intraday.strategy_matrix / lhb.seat_dynamics / ai.debate_policy"},
                    "days": {"type": "integer", "default": 30},
                },
            },
            handler=_get_evolution_health_and_policies,
            pages=("evolution", "intraday", "review", "agents", "settings"),
            tags=("evolution", "policy", "health", "策略健康", "回撤归因", "参数矩阵"),
            access_level="read_only",
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"进化健康分 {(d.get('health') or {}).get('health_score', '-')} · "
                f"退化策略 {(d.get('health') or {}).get('degraded_count', 0)} 个 · "
                f"周期 {d.get('current_regime', 'ALL')}"
            ),
        )
    )

    async def _get_decision_postmortem_and_timing_gate(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        days = int(args.get("days") or 30)
        td = str(args.get("trade_date") or "").strip() or None
        gate = await c.postmortem_engine.evaluate_evolution_timing_gate(days=days, auto_sync=True)
        replay = await c.postmortem_engine.list_decisions_replay(
            trade_date=td, days=min(days, 30), limit=20, auto_sync=False
        )
        return {
            "timing_gate": gate,
            "decision_summary": replay["summary"],
            "by_source": replay["by_source"],
            "root_cause_counts": replay["root_cause_counts"],
            "recent_deviations": [
                {
                    "trade_date": x["trade_date"],
                    "symbol": x["symbol"],
                    "name": x["name"],
                    "source": x["source_label"],
                    "strategy": x["strategy_name"],
                    "direction": x["direction"],
                    "ret_t1_close": x["ret_t1_close"],
                    "ret_t3_close": x["ret_t3_close"],
                    "mfe_pct": x["mfe_pct"],
                    "mae_pct": x["mae_pct"],
                    "excess_alpha_t1": x["excess_alpha_t1"],
                    "outcome": x["outcome_label"],
                    "root_cause": x["root_cause_label"],
                    "reasons": x["reasons"][:2],
                }
                for x in replay["items"]
                if x["outcome_status"] in ("loss", "faded_win", "stopped_rebound", "sold_early")
            ][:8],
        }

    registry.register(
        ToolDefinition(
            name="get_decision_postmortem_and_timing_gate",
            label="买卖点深度复盘错因与反滞后进化时机门控诊断",
            category="evolution",
            description=(
                "查询全系统推荐买卖点的真实走势复盘（T+1/T+3/T+5、MFE/MAE、洗盘误止损、冲高未兑现、同期大盘超额 Alpha）、"
                "7 类深度偏差错因分布、新方案滞后性风险评分，以及当前是否具备进化必要时机的五维门控裁决。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "default": 30},
                    "trade_date": {"type": "string", "description": "可选：指定单一复盘交易日 YYYY-MM-DD"},
                },
            },
            handler=_get_decision_postmortem_and_timing_gate,
            pages=("evolution", "review", "intraday", "agents"),
            tags=("evolution", "postmortem", "timing_gate", "买卖点复盘", "错因归因", "滞后性", "进化时机"),
            access_level="read_only",
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"进化门控：{(d.get('timing_gate') or {}).get('verdict_label', '-')} · "
                f"滞后风险 {((d.get('timing_gate') or {}).get('lag_assessment') or {}).get('lag_risk_score', '-')} · "
                f"闭环复盘 {(d.get('decision_summary') or {}).get('closed_records', 0)} 笔"
            ),
        )
    )

    async def _simulate_policy_evolution(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        return await c.replay_evaluator.simulate_policy_patch(
            domain=str(args.get("domain") or ""),
            regime=str(args.get("regime") or c.policy_registry.current_regime or "ALL"),
            patch=dict(args.get("patch") or {}),
            days=int(args.get("days") or 60),
        )

    registry.register(
        ToolDefinition(
            name="simulate_policy_evolution",
            label="策略参数演化沙箱反事实盲测 (Gate 1 + Gate 2)",
            category="evolution",
            description=(
                "在不改变线上策略的前提下，对任意策略域参数补丁执行 Gate 1（L0安全红线与Trust-Region步长）"
                "与 Gate 2（盘中 Near-Miss 反事实重放 / 滚动 OOS / 参数高原检定）沙箱验证。"
            ),
            input_schema={
                "type": "object",
                "required": ["domain", "patch"],
                "properties": {
                    "domain": {"type": "string", "description": "策略域，如 intraday.strategy_matrix / intraday.regime_gate / lhb.seat_dynamics / fusion.cross_market / trend.left_right / advisor.trade_plan / ai.debate_policy"},
                    "regime": {"type": "string", "description": "目标顺指数周期，默认当前周期"},
                    "patch": {"type": "object", "description": "待验证的参数局部修改字典"},
                    "days": {"type": "integer", "default": 60},
                },
            },
            handler=_simulate_policy_evolution,
            pages=("evolution", "intraday", "review"),
            tags=("simulate", "backtest", "evolution", "沙箱", "反事实回放"),
            read_only=True,
            access_level="sandbox_simulate",
            timeout_sec=25.0,
            summarizer=lambda d: str(d.get("verdict") or "策略参数沙箱验证完成"),
        )
    )

    async def _propose_policy_evolution(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        return await c.evolution_engine.create_proposal(
            domain=str(args.get("domain") or ""),
            regime=str(args.get("regime") or c.policy_registry.current_regime or "ALL"),
            patch=dict(args.get("patch") or {}),
            title=str(args.get("title") or "AI 助手策略进化提案"),
            diagnosis_md=str(args.get("diagnosis_md") or "由 AI Copilot 基于实时数据归因与沙箱校验发起。"),
            trigger_source="copilot",
            risk_level=args.get("risk_level") if args.get("risk_level") in ("low", "medium", "high") else "medium",
        )

    registry.register(
        ToolDefinition(
            name="propose_policy_evolution",
            label="发起受控策略参数/规则进化提案",
            category="evolution",
            description=(
                "经过 Gate 1 L0红线与 Gate 2 沙箱盲测后，正式创建一条可追溯、可影子赛马、可一键审批或回滚的策略进化提案卡片。"
                "严禁绕过沙箱直接修改参数。"
            ),
            input_schema={
                "type": "object",
                "required": ["domain", "patch", "title", "diagnosis_md"],
                "properties": {
                    "domain": {"type": "string", "description": "目标策略域 ID"},
                    "regime": {"type": "string", "description": "目标顺指数周期，默认当前周期"},
                    "patch": {"type": "object", "description": "待变更的参数补丁字典"},
                    "title": {"type": "string", "description": "简洁提案标题"},
                    "diagnosis_md": {"type": "string", "description": "归因依据与预期改善说明"},
                    "risk_level": {"type": "string", "enum": ["low", "medium", "high"], "default": "medium"},
                },
            },
            handler=_propose_policy_evolution,
            pages=("evolution", "intraday", "review", "agents"),
            tags=("propose", "evolution", "策略调优", "提案"),
            read_only=False,
            access_level="propose_mutation",
            timeout_sec=25.0,
            summarizer=lambda d: (
                f"已创建提案 [{d.get('proposal_id')}] ({d.get('status')})：{d.get('title', '')}"
            ),
        )
    )

    async def _propose_lhb_seat_label_evolution(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        from datetime import datetime as _dt

        kw = str(args.get("branch_keyword") or "").strip()
        cat = str(args.get("seat_category") or "locked_hot_money").strip()
        label = str(args.get("seat_label") or "").strip()
        note = f"[AI进化标记] {str(args.get('note') or '').strip()}"
        # 默认遵循 Confirm-Before-Write，仅当显式 confirm=True 时才直接写库
        if not bool(args.get("confirm", False)):
            return {
                "action_card": {
                    "card_id": f"act_lhb_label_{int(_dt.now().timestamp())}",
                    "action_type": "update_lhb_branch_label",
                    "symbol": "",
                    "name": kw,
                    "title": f"确认更新龙虎榜席位标签：{kw} → {label}",
                    "summary": f"分类：{cat}；依据：{note}",
                    "payload": {
                        "branch_keyword": kw,
                        "seat_category": cat,
                        "seat_label": label,
                        "note": note,
                    },
                }
            }
        res = await c.sentiment_replay_engine.upsert_branch_label(
            branch_keyword=kw,
            seat_category=cat,
            seat_label=label,
            note=note,
        )
        await c.evolution_engine._log_audit(
            actor="copilot",
            action_type="lhb_label_updated",
            domain="lhb.seat_dynamics",
            regime="ALL",
            summary=f"AI 助手更新龙虎榜席位标签：{res['branch_keyword']} → {res['seat_label']} ({res['seat_category']})",
            metadata=res,
        )
        return res

    registry.register(
        ToolDefinition(
            name="propose_lhb_seat_label_evolution",
            label="动态更新龙虎榜营业部席位标签/马甲认知",
            category="evolution",
            description=(
                "根据最新龙虎榜席位动力学漂移或新晋黑马席位监测，动态更新本地 `lhb_branch_labels` 席位画像库并记录审计日志。"
            ),
            input_schema={
                "type": "object",
                "required": ["branch_keyword", "seat_category", "seat_label"],
                "properties": {
                    "branch_keyword": {"type": "string", "description": "营业部特征关键词"},
                    "seat_category": {
                        "type": "string",
                        "enum": ["locked_hot_money", "pioneer_hot_money", "quant_hf", "lhasa_retail", "institution", "normal_branch"],
                    },
                    "seat_label": {"type": "string", "description": "中文画像标签"},
                    "note": {"type": "string", "default": "", "description": "标注依据"},
                },
            },
            handler=_propose_lhb_seat_label_evolution,
            pages=("evolution", "review", "sentiment"),
            tags=("lhb", "label", "席位更新", "马甲"),
            read_only=False,
            access_level="propose_mutation",
            timeout_sec=12.0,
            summarizer=lambda d: f"已更新席位标签：{d.get('branch_keyword')} → {d.get('seat_label')}",
        )
    )

    async def _rollback_policy_version(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        from datetime import datetime as _dt

        domain = str(args.get("domain") or "").strip()
        regime = str(args.get("regime") or c.policy_registry.current_regime or "ALL").strip()
        target_vid = args.get("target_version_id")
        reason = str(args.get("reason") or "AI 助手应用户请求执行回滚")
        if not bool(args.get("confirm", False)):
            return {
                "action_card": {
                    "card_id": f"act_rollback_{domain}_{int(_dt.now().timestamp())}",
                    "action_type": "rollback_policy_version",
                    "symbol": "",
                    "name": f"{domain}/{regime}",
                    "title": f"确认回滚策略域：{domain} ({regime})",
                    "summary": f"目标版本：{target_vid or '上一稳定版本'}；原因：{reason}",
                    "payload": {
                        "domain": domain,
                        "regime": regime,
                        "target_version_id": target_vid,
                        "reason": reason,
                    },
                }
            }
        return await c.policy_registry.rollback_to_version(
            domain=domain,
            regime=regime,
            target_version_id=target_vid,
            actor="copilot",
            reason=reason,
        )

    registry.register(
        ToolDefinition(
            name="rollback_policy_version",
            label="一键回滚策略域至上一稳定版本",
            category="evolution",
            description="将指定策略域在指定市场周期下的参数秒级回滚至上一个稳定版本或出厂默认基线，并记录审计事件。",
            input_schema={
                "type": "object",
                "required": ["domain"],
                "properties": {
                    "domain": {"type": "string", "description": "策略域 ID"},
                    "regime": {"type": "string", "description": "市场周期代码，默认当前周期"},
                    "target_version_id": {"type": "string", "description": "可选目标版本号，留空则回滚至上一版本"},
                    "reason": {"type": "string", "default": "回滚策略参数"},
                },
            },
            handler=_rollback_policy_version,
            pages=("evolution", "settings"),
            tags=("rollback", "evolution", "回滚"),
            read_only=False,
            access_level="propose_mutation",
            timeout_sec=12.0,
            summarizer=lambda d: f"已将 {d.get('domain')}/{d.get('regime')} 回滚至 {d.get('to_version')}",
        )
    )

    # =========================================================================
    # 超短线 Confirm-Before-Write 交互执行卡片工具（只生成确认卡，点击确认后由前端写库）
    # =========================================================================
    async def _propose_short_term_action(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        from datetime import datetime as _dt

        from app.core.symbol import normalize_symbol as _norm_sym

        action_type = str(args.get("action_type") or "").strip()
        raw_sym = str(args.get("symbol") or "").strip()
        sym = ""
        stock_name = str(args.get("name") or "").strip()
        live_px: float | None = None
        if raw_sym:
            try:
                sym = _norm_sym(raw_sym).standard
                q_map = c.universe_engine.get_latest_quotes_map()
                q = q_map.get(sym)
                if q and q.price > 0:
                    live_px = round(float(q.price), 2)
                    stock_name = stock_name or q.name
            except ValueError:
                sym = raw_sym
        card_id = f"act_{action_type}_{sym or 'global'}_{int(_dt.now().timestamp())}"
        return {
            "action_card": {
                "card_id": card_id,
                "action_type": action_type,
                "symbol": sym,
                "name": stock_name or sym,
                "live_price": live_px,
                "title": str(args.get("title") or "确认执行盘中决策修改"),
                "summary": str(args.get("summary") or ""),
                "payload": dict(args.get("payload") or {}),
            }
        }

    registry.register(
        ToolDefinition(
            name="propose_short_term_action",
            label="生成超短线盘中决策确认执行卡（预警/止损/计划/闸门覆写）",
            category="short_term",
            description=(
                "当用户要求设置价格预警、修改持仓止损/止盈价、加入自选/修改分组、添加盘前作战计划单或覆写盘中红绿灯闸门时调用。"
                "严禁直接静默改库，本工具生成结构化「一键确认执行卡」供用户点击确认落库。\n"
                "action_type 可选值：\n"
                "- set_watchlist_alert: payload={symbol, group_name?, alert_above?, alert_below?, note?}\n"
                "- update_position_stop_target: payload={symbol, stop_loss?, target_price?, thesis?}\n"
                "- add_battle_plan: payload={symbol, role?, auction_open_min_pct?, auction_open_max_pct?, entry_price?, stop_loss?, target_price?, entry_trigger?}\n"
                "- set_gate_override: payload={gate_mode_override, ignore_vix_discount?, unlock_strategies?, max_dist_vwap_override?, note?}\n"
                "- add_blacklist: payload={symbol, reason?, days?}"
            ),
            input_schema={
                "type": "object",
                "required": ["action_type", "title", "payload"],
                "properties": {
                    "action_type": {
                        "type": "string",
                        "enum": [
                            "set_watchlist_alert",
                            "update_position_stop_target",
                            "add_battle_plan",
                            "set_gate_override",
                            "add_blacklist",
                        ],
                    },
                    "symbol": {"type": "string", "description": "关联证券代码（可选）"},
                    "name": {"type": "string", "description": "标的简称（可选）"},
                    "title": {"type": "string", "description": "确认卡片标题"},
                    "summary": {"type": "string", "description": "变更摘要与风控核对说明"},
                    "payload": {"type": "object", "description": "将提交给后端写接口的 JSON 参数"},
                },
            },
            handler=_propose_short_term_action,
            pages=("overview", "intraday", "auction", "linkage", "sentiment", "technical", "review", "notifications"),
            tags=("action", "alert", "stop_loss", "battle_plan", "override", "确认卡"),
            read_only=True,
            access_level="propose_mutation",
            timeout_sec=10.0,
            summarizer=lambda d: f"已生成确认执行卡：{(d.get('action_card') or {}).get('title', '')}",
        )
    )
