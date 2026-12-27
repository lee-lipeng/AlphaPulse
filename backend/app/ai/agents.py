"""Phase 4 多智能体多空辩论投研、AI 自然语言选股（NL→DSL）与全局上下文 Copilot 引擎（FR-14）。

核心架构原则：
1. **确定性事实先行（Grounded-First）**：所有智能体推理均建立在本地量化引擎实时产出的精确数据底座之上，严禁编造价位与指标；
2. **7 节点 DAG 多角色编排**：
   - 第一阶段（四维并行分析）：技术与左右侧分析师、资金与流动性分析师、情绪周期分析师、消息面催化分析师；
   - 第二阶段（多空对抗辩论）：多头研究员（Bull）vs 空头风控辩手（Bear）；
   - 第三阶段（终审裁决）：首席策略风控官（综合仓位、关键位、证伪条件与合规免责）；
3. **韧性降级机制**：优先调用 `LLMGatewayService`（Magpie 本地网关 / LiteLLM 100+ 模型），若用户未配置 Key 或选用极速模式，
   自动无缝降级为确定性量化规则专家合成，确保 100% 可用且输出结构一致；
4. **透明可编辑 NL→DSL**：自然语言选股必须先转为标准 `ScreenerEngine` JSON DSL 并经严格 Schema 校验，拒绝黑盒推荐。
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from loguru import logger
from sqlalchemy import desc, or_, select

from app.ai.base_agent import BaseAnalystAgent
from app.ai.gateway import LLMGatewayService
from app.core.calendar import trading_calendar
from app.core.config_center import RuntimeConfigCenter, runtime_config_center
from app.core.plugin_manager import PluginCategory, PluginManager
from app.core.policy_bindings import typed_policy
from app.core.policy_models import AiDebateTextPolicy
from app.core.symbol import normalize_symbol
from app.engines.etf_national import NationalEtfEngine
from app.engines.news_catalyst import NewsCatalystEngine
from app.engines.screener import ScreenerEngine
from app.engines.short_term import ShortTermEngine
from app.engines.trend_sides import TrendAndSidesEngine
from app.providers.router import DataRouter
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import AiResearchReport

if TYPE_CHECKING:
    from app.core.policy_registry import PolicyRegistry
    from app.engines.lhb_dynamics import LhbDynamicsEngine

from .agents_calibration import MultiAgentResearchServiceCalibrationMixin
from .agents_common import _VERDICT_TAG_RE as _VERDICT_TAG_RE
from .agents_common import DISCLAIMER as DISCLAIMER
from .agents_common import classify_verdict_stance as classify_verdict_stance
from .agents_common import extract_structured_verdict as extract_structured_verdict
from .agents_llm import MultiAgentResearchServiceLlmMixin


class MultiAgentResearchService(
    MultiAgentResearchServiceCalibrationMixin,
    MultiAgentResearchServiceLlmMixin,
):
    """多角色投研、多空辩论、自然语言选股与全局 Copilot 统一编排服务。"""

    def __init__(
        self,
        llm_gateway: LLMGatewayService,
        short_term: ShortTermEngine,
        trend_sides: TrendAndSidesEngine,
        national_etf: NationalEtfEngine,
        news_engine: NewsCatalystEngine,
        screener: ScreenerEngine,
        db: DatabaseManager | None = None,
        router: DataRouter | None = None,
        options_engine: Any | None = None,
        plugin_manager: PluginManager | None = None,
        lake: MarketDataLake | None = None,
        fundamentals_fetcher: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
        memory_service: Any | None = None,
        global_macro_engine: Any | None = None,
        policy_registry: PolicyRegistry | None = None,
        lhb_dynamics_engine: LhbDynamicsEngine | None = None,
        runtime_config: RuntimeConfigCenter | None = None,
    ) -> None:
        self._runtime_config = runtime_config or runtime_config_center
        self._policy = policy_registry
        self._lhb_dynamics = lhb_dynamics_engine
        self._llm = llm_gateway
        self._short_term = short_term
        self._trend_sides = trend_sides
        self._national_etf = national_etf
        self._news = news_engine
        self._screener = screener
        self._db = db
        self._router = router
        self._options = options_engine
        self._plugins = plugin_manager
        self._lake = lake
        self._fundamentals_fetcher = fundamentals_fetcher
        self._memory = memory_service
        self._global_macro = global_macro_engine

    # =========================================================================
    # 1. 多智能体 7 节点多空辩论研判流（SSE）
    # =========================================================================
    async def stream_multi_agent_debate(
        self,
        raw_symbol: str,
        tier: Literal["default", "fast", "reasoning"] = "default",
        use_llm: bool = True,
    ) -> AsyncIterator[dict[str, Any]]:
        """按 DAG 顺序流式输出四维专家报告、多空辩论与首席策略官终审结论。"""
        sym_info = normalize_symbol(raw_symbol)
        symbol = sym_info.standard

        yield {
            "type": "stage",
            "stage": "gathering",
            "message": f"正在聚合 {symbol} 的量价、左右侧结构、大盘情绪、宽基资金与消息面事实底座...",
        }

        dossier = await self._build_grounded_dossier(symbol)

        # 发现并挂载已启用的自定义 AI 分析师插件（PluginCategory.AGENT）
        ext_agents: list[BaseAnalystAgent] = []
        if self._plugins is not None:
            for desc in self._plugins.list_by_category(PluginCategory.AGENT, enabled_only=True):
                if isinstance(desc.instance, BaseAnalystAgent):
                    ext_agents.append(desc.instance)

        yield {
            "type": "dossier",
            "symbol": symbol,
            "name": dossier["name"],
            "price": dossier["price"],
            "pct_chg": dossier["pct_chg"],
            "left_score": dossier["left_right"]["left_side"]["score"],
            "right_score": dossier["left_right"]["right_side"]["score"],
            "sentiment_stage": dossier["sentiment"]["stage"],
            "sentiment_score": dossier["sentiment"]["score"],
            "total_nodes": 7 + len(ext_agents),
            "plugin_agents": [
                {"role_id": a.agent_id, "role_name": a.name} for a in ext_agents
            ],
        }

        # 定义 4 位内置领域专家角色
        specialists = [
            ("technical_analyst", "技术与左右侧分析师", "评估均线趋势、左右侧评分、防飞刀风险与 ATR 关键支撑压力"),
            ("capital_analyst", "资金与流动性分析师", "评估核心池主力流向、宽基 ETF 资金态度与市场整体量能"),
            ("sentiment_analyst", "情绪周期与主线分析师", "评估当前 0–100 情绪阶段、连板空间与所处题材主线地位"),
            ("news_analyst", "消息面与催化剂分析师", "评估近期关联电报、题材催化级别（S/A/B/C）与舆情多空倾向"),
        ]

        analyst_total = len(specialists) + len(ext_agents)
        yield {
            "type": "stage",
            "stage": "analysts",
            "message": f"{analyst_total} 位领域分析师（含 {len(ext_agents)} 位插件专家）正在并发拆解确定性数据...",
        }

        analyst_reports: dict[str, str] = {}
        async def _run_one(
            role_id: str, role_name: str, mandate: str
        ) -> tuple[str, str, str, str, bool]:
            fallback_text = self._deterministic_specialist_report(role_id, dossier)
            if not use_llm:
                return role_id, role_name, fallback_text, "quant", False
            text, used_mode = await self._call_llm_with_fallback(
                node_id=f"stock.{role_id}",
                system_prompt=(
                    f"你是 AlphaPulse 投研团队的【{role_name}】，职责：{mandate}。\n"
                    "要求：严格只使用给定 JSON 数据，禁止编造任何价格或指标；用 3-4 条简洁中文要点输出，控制在 180 字以内。"
                ),
                user_content=json.dumps(self._slice_dossier_for_role(role_id, dossier), ensure_ascii=False),
                fallback=fallback_text,
                tier="fast" if tier == "default" else tier,
            )
            return role_id, role_name, text, used_mode, False

        async def _run_plugin_agent(
            agent: BaseAnalystAgent,
        ) -> tuple[str, str, str, str, bool]:
            try:
                fallback_text = agent.deterministic_report(dossier)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"AI 分析师插件确定性回退异常 [{agent.agent_id}]: {exc}")
                fallback_text = f"- 插件 [{agent.name}] 执行异常：{exc}"
            if not use_llm:
                return agent.agent_id, agent.name, fallback_text, "quant", True
            try:
                sliced = agent.slice_dossier(dossier)
                sys_p = agent.build_system_prompt(dossier)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"AI 分析师插件切片异常 [{agent.agent_id}]: {exc}")
                return agent.agent_id, agent.name, fallback_text, "quant_fallback", True
            text, used_mode = await self._call_llm_with_fallback(
                node_id=f"stock.{agent.agent_id}",
                system_prompt=sys_p,
                user_content=json.dumps(sliced, ensure_ascii=False),
                fallback=fallback_text,
                tier="fast" if tier == "default" else tier,
            )
            return agent.agent_id, agent.name, text, used_mode, True

        tasks = [
            *[_run_one(rid, rname, m) for rid, rname, m in specialists],
            *[_run_plugin_agent(ag) for ag in ext_agents],
        ]
        for coro in asyncio.as_completed(tasks):
            role_id, role_name, content, used_mode, is_plugin = await coro
            analyst_reports[role_id] = content
            yield {
                "type": "agent_report",
                "phase": "analyst",
                "role_id": role_id,
                "role_name": role_name,
                "mode": used_mode,
                "plugin": is_plugin,
                "content": content,
            }

        # 第二阶段：多头研究员 (Bull) vs 空头风控辩手 (Bear) 并发对抗辩论
        yield {"type": "stage", "stage": "debate", "message": "多头研究员与空头风控辩手正在展开观点交锋..."}

        debate_brief = {
            "symbol": dossier["symbol"],
            "name": dossier["name"],
            "price": dossier["price"],
            "pct_chg": dossier["pct_chg"],
            "verdict": dossier["left_right"]["verdict"],
            "fundamentals": dossier.get("fundamentals"),
            "risk_radar": dossier.get("risk_radar"),
            "lhb_next_day_forecast": dossier.get("lhb_next_day_forecast"),
            "reflective_memory": dossier.get("reflective_memory"),
            "analyst_reports": analyst_reports,
        }
        bull_fallback = self._deterministic_debate_report("bull", dossier)
        bear_fallback = self._deterministic_debate_report("bear", dossier)

        # v5.0 注入动态 Text-Policy 审校准则、顺指数周期纲领与 5 角色真实权重
        from app.ai.runtime import DeterministicFactCritic, PromptRegistry, SharedBlackboard

        pol_reg = getattr(self, "_policy", None)
        debate_pol = pol_reg.get_policy("ai.debate_policy") if pol_reg is not None else None
        debate_pol_cfg = typed_policy(debate_pol, AiDebateTextPolicy)
        role_weights = {
            "技术结构": float(debate_pol_cfg.w_technical),
            "资金与龙虎榜": float(debate_pol_cfg.w_capital_lhb),
            "基本面估值": float(debate_pol_cfg.w_fundamental),
            "宏观与周期": float(debate_pol_cfg.w_macro_cycle),
            "空头风控审计": float(debate_pol_cfg.w_bear_risk_audit),
        }
        blackboard = SharedBlackboard(
            topic=f"{dossier['symbol']} {dossier['name']}",
            facts=dossier,
            claims=dict(analyst_reports),
            role_weights=role_weights,
            risk_flags=list((dossier.get("risk_radar") or {}).get("red_flags") or []),
        )
        playbook_hint = str((debate_pol.regime_playbook_hint if debate_pol is not None else "") or "")
        evo_rules = list((debate_pol.evolution_guidelines if debate_pol is not None else []) or [])
        policy_injection = ""
        if playbook_hint or evo_rules:
            rules_txt = "\n".join(f"  - {g}" for g in evo_rules[:6])
            policy_injection = (
                f"\n【当前周期行动纲领】{playbook_hint}\n"
                + (f"【历史误判演化审校铁律】\n{rules_txt}\n" if rules_txt else "")
            )

        async def _run_debater(side: str, title: str, instruction: str, fb: str) -> tuple[str, str, str, str]:
            if not use_llm:
                return side, title, fb, "quant"
            txt, mode = await self._call_llm_with_fallback(
                node_id=f"stock.{side}",
                system_prompt=(
                    f"你是 AlphaPulse 投研辩论席的【{title}】。\n"
                    f"任务：{instruction}{policy_injection}\n"
                    "严禁编造数据，用 3 条极具说服力的结构化论点作答（总计 180 字以内）。"
                ),
                user_content=json.dumps(debate_brief, ensure_ascii=False),
                fallback=fb,
                tier=tier,
            )
            return side, title, txt, mode

        bull_res, bear_res = await asyncio.gather(
            _run_debater(
                "bull_advocate",
                "多头研究员 (Bull)",
                "立足技术动能、资金承接、赔率优势与潜在催化，提炼最核心的看多逻辑与上行空间依据。",
                bull_fallback,
            ),
            _run_debater(
                "bear_advocate",
                "空头风控辩手 (Bear)",
                "专门挑刺与压力测试：指出趋势隐患、超买/飞刀风险、龙虎榜砸盘概率、大盘情绪制约及核心逻辑证伪触发位。",
                bear_fallback,
            ),
        )
        for role_id, role_name, content, used_mode in (bull_res, bear_res):
            analyst_reports[role_id] = content
            blackboard.post_claim(role_id, content)
            yield {
                "type": "agent_report",
                "phase": "debate",
                "role_id": role_id,
                "role_name": role_name,
                "mode": used_mode,
                "content": content,
            }

        # 第二轮交叉质询（Cross-Rebuttal）：多空双方互读对方论据并给出针对性反驳与防线
        if use_llm and bull_res[3] == "llm" and bear_res[3] == "llm":
            yield {"type": "stage", "stage": "rebuttal", "message": "多空辩手正在互读论据展开第二轮交叉质询..."}
            rebuttal_ctx = {
                "symbol": dossier["symbol"],
                "price": dossier["price"],
                "bull_round1": bull_res[2],
                "bear_round1": bear_res[2],
                "risk_radar": dossier.get("risk_radar"),
                "lhb_next_day_forecast": dossier.get("lhb_next_day_forecast"),
            }
            bull_reb, bear_reb = await asyncio.gather(
                self._call_llm_with_fallback(
                    node_id="stock.bull.rebuttal",
                    system_prompt=PromptRegistry.build_rebuttal_prompt(
                        title="多头研究员 (Bull)",
                        opponent_title="空头风控辩手 (Bear)",
                        policy_injection=policy_injection,
                    ),
                    user_content=json.dumps(rebuttal_ctx, ensure_ascii=False),
                    fallback="",
                    tier="fast" if tier == "default" else tier,
                ),
                self._call_llm_with_fallback(
                    node_id="stock.bear.rebuttal",
                    system_prompt=PromptRegistry.build_rebuttal_prompt(
                        title="空头风控辩手 (Bear)",
                        opponent_title="多头研究员 (Bull)",
                        policy_injection=policy_injection,
                    ),
                    user_content=json.dumps(rebuttal_ctx, ensure_ascii=False),
                    fallback="",
                    tier="fast" if tier == "default" else tier,
                ),
            )
            if bull_reb[0]:
                analyst_reports["bull_rebuttal"] = bull_reb[0]
                blackboard.post_rebuttal("bull_advocate", bull_reb[0])
            if bear_reb[0]:
                analyst_reports["bear_rebuttal"] = bear_reb[0]
                blackboard.post_rebuttal("bear_advocate", bear_reb[0])

        # 第三阶段：首席策略风控官终审裁决（注入 5 角色权重、LHB 五态推演与演化审校铁律）
        yield {"type": "stage", "stage": "verdict", "message": "首席策略风控官正在综合多空证据与角色权重出具终审策略..."}

        chief_fallback = self._deterministic_chief_verdict(dossier)
        risk_block = (dossier.get("risk_radar") or {}).get("risk_level") == "red"
        if use_llm and not risk_block:
            chief_text_raw, chief_mode = await self._call_llm_with_fallback(
                node_id="stock.chief",
                system_prompt=PromptRegistry.build_chief_verdict_prompt(
                    role_weights=role_weights,
                    policy_injection=policy_injection,
                ),
                user_content=json.dumps(
                    {
                        "symbol": dossier["symbol"],
                        "name": dossier["name"],
                        "price": dossier["price"],
                        "role_weights": role_weights,
                        "fundamentals": dossier.get("fundamentals"),
                        "risk_radar": dossier.get("risk_radar"),
                        "lhb_next_day_forecast": dossier.get("lhb_next_day_forecast"),
                        "reflective_memory": dossier.get("reflective_memory"),
                        "left_right_summary": {
                            "verdict": dossier["left_right"]["verdict"],
                            "left_score": dossier["left_right"]["left_side"]["score"],
                            "right_score": dossier["left_right"]["right_side"]["score"],
                            "knife_risk": dossier["left_right"]["left_side"]["knife_risk_triggered"],
                            "support": dossier["left_right"]["left_side"]["key_support"],
                            "stop_loss": dossier["left_right"]["right_side"]["stop_loss_price"],
                            "target": dossier["left_right"]["right_side"]["target_price"],
                            "rr_ratio": dossier["left_right"]["right_side"]["risk_reward_ratio"],
                        },
                        "sentiment": dossier["sentiment"],
                        "reports": analyst_reports,
                    },
                    ensure_ascii=False,
                ),
                fallback=chief_fallback,
                tier="reasoning" if tier == "reasoning" else tier,
            )
        else:
            chief_text_raw, chief_mode = chief_fallback, "quant_fallback" if use_llm else "quant"

        chief_text, parsed_verdict = extract_structured_verdict(
            chief_text_raw,
            fallback_verdict=str(dossier["left_right"]["verdict"]),
        )
        # 确定性 Fact-Critic 事实验证（阻断红灯看多与显著价格幻觉）
        fact_audit = DeterministicFactCritic.audit_verdict(
            verdict_text=chief_text,
            parsed_verdict=parsed_verdict,
            dossier=dossier,
        )
        if fact_audit["warnings"]:
            audit_md = "\n\n> **[Fact-Critic 事实核验提醒]** " + "；".join(fact_audit["warnings"])
            chief_text = f"{chief_text}{audit_md}"
        parsed_verdict["fact_audit"] = fact_audit
        parsed_verdict["role_weights"] = role_weights
        parsed_verdict["blackboard_summary"] = blackboard.to_summary_dict()

        if risk_block:
            parsed_verdict.update(verdict="红灯风险回避", stance="avoid", confidence=None)
        anchors = dossier.get("data_anchors") or {}
        if anchors:
            lines = [
                f"- {label}：{item.get('source') or '来源未提供'}；{item.get('date') or '时间/报告期未提供'}"
                for label, item in anchors.items()
            ]
            chief_text = "### 数据锚定清单\n" + "\n".join(lines) + "\n\n" + chief_text
        if not chief_text.rstrip().endswith(DISCLAIMER):
            chief_text = f"{chief_text}\n\n> {DISCLAIMER}"

        yield {
            "type": "agent_report",
            "phase": "verdict",
            "role_id": "chief_strategist",
            "role_name": "首席策略风控官 (终审裁决)",
            "mode": chief_mode,
            "content": chief_text,
        }
        final_mode = chief_mode
        report_id = await self._archive_research_report(
            dossier, chief_text, final_mode, parsed_verdict=parsed_verdict
        )
        yield {
            "type": "done",
            "engine_mode": final_mode,
            "report_id": report_id,
            "verdict": parsed_verdict["verdict"],
            "stance": parsed_verdict["stance"],
            "confidence": parsed_verdict["confidence"],
            "disclaimer": DISCLAIMER,
        }

    async def _archive_research_report(
        self,
        dossier: dict[str, Any],
        report_md: str,
        engine_mode: str,
        *,
        parsed_verdict: dict[str, Any] | None = None,
    ) -> int | None:
        """将完成的多智能体辩论研报归档至本地 SQLite，持久化结构化裁决以支撑 T+N 胜率闭环回溯（OPT-22）。"""
        if self._db is None:
            return None
        try:
            price_session = dossier.get("price_session")
            anchor_d = self._resolve_anchor_trading_day(str(price_session or ""))
            today_str = (
                anchor_d.isoformat()
                if anchor_d is not None
                else trading_calendar.effective_data_trading_day().isoformat()
            )
            quant_verdict = str(dossier["left_right"]["verdict"])[:64]
            final_verdict = str((parsed_verdict or {}).get("verdict") or quant_verdict)[:64]
            stance = str(
                (parsed_verdict or {}).get("stance") or classify_verdict_stance(final_verdict)
            )
            confidence = (parsed_verdict or {}).get("confidence")
            summary_dossier = {
                "price": dossier["price"],
                "pct_chg": dossier["pct_chg"],
                "left_score": dossier["left_right"]["left_side"]["score"],
                "right_score": dossier["left_right"]["right_side"]["score"],
                "sentiment_stage": dossier["sentiment"]["stage"],
                "risk_level": (dossier.get("risk_radar") or {}).get("risk_level", "green"),
                "quant_verdict": quant_verdict,
                "stance": stance,
                "confidence": confidence,
                "price_basis": dossier.get("price_basis", "unknown"),
                "data_anchors": dossier.get("data_anchors") or {},
            }
            md_to_store = report_md if len(report_md) <= 6000 else f"{report_md[:5900]}\n\n> {DISCLAIMER}"
            async with self._db.session() as sess:
                # DATA-FIX-09：同标的/交易日/引擎 60 秒内幂等 Upsert，避免重复归档
                recent_row = await sess.scalar(
                    select(AiResearchReport)
                    .where(
                        AiResearchReport.symbol == dossier["symbol"],
                        AiResearchReport.trade_date == today_str,
                        AiResearchReport.engine_mode == engine_mode,
                    )
                    .order_by(desc(AiResearchReport.id))
                    .limit(1)
                )
                now_utc = datetime.now(UTC)
                if recent_row is not None and recent_row.created_at is not None:
                    prev_utc = (
                        recent_row.created_at.replace(tzinfo=UTC)
                        if recent_row.created_at.tzinfo is None
                        else recent_row.created_at.astimezone(UTC)
                    )
                    if (now_utc - prev_utc).total_seconds() <= 60.0:
                        recent_row.base_price = float(dossier["price"] or 0.0)
                        recent_row.verdict = final_verdict
                        recent_row.dossier_json = json.dumps(summary_dossier, ensure_ascii=False)
                        recent_row.report_md = md_to_store
                        recent_row.created_at = now_utc
                        await sess.flush()
                        return recent_row.id

                rec = AiResearchReport(
                    symbol=dossier["symbol"],
                    name=str(dossier["name"])[:64],
                    trade_date=today_str,
                    base_price=float(dossier["price"] or 0.0),
                    verdict=final_verdict,
                    engine_mode=engine_mode,
                    dossier_json=json.dumps(summary_dossier, ensure_ascii=False),
                    report_md=md_to_store,
                    created_at=now_utc,
                )
                sess.add(rec)
                await sess.flush()
                return rec.id
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"归档 AI 研报记录跳过: {exc}")
            return None

    @staticmethod
    def _resolve_anchor_trading_day(raw_td: str) -> date | None:
        """将研报归档日期规范化为真实锚定交易日（周末/节假日归档自动回落至最近已收盘交易日）。"""
        clean = str(raw_td or "").strip()[:10]
        if not clean:
            return None
        try:
            d = date.fromisoformat(clean)
        except ValueError:
            return None
        if not trading_calendar.is_trading_day(d):
            return trading_calendar.last_trading_day(d)
        return d

    @staticmethod
    def _compute_horizon_dates(anchor_day: date, completed: date) -> dict[int, str]:
        """计算锚定交易日之后截至 completed 的精确 T+3 / T+5 / T+10 交易日日期。"""
        if anchor_day >= completed:
            return {}
        dates: dict[int, str] = {}
        cursor = anchor_day
        sessions = 0
        for _ in range(45):
            cursor += timedelta(days=1)
            if cursor > completed:
                break
            if trading_calendar.is_trading_day(cursor):
                sessions += 1
                if sessions in (3, 5, 10):
                    dates[sessions] = cursor.isoformat()
                if sessions == 10:
                    break
        return dates

    async def backfill_research_report_returns(
        self, limit: int = 200, *, force_recalculate: bool = False
    ) -> dict[str, int]:
        """利用 DuckDB 复权日线自动回填（或按统一复权口径重算校准）已归档 AI 研报的 T+3 / T+5 / T+10 真实涨跌幅。"""
        if self._db is None or self._lake is None:
            return {"checked": 0, "updated": 0}

        async with self._db.read_session() as sess:
            stmt = select(AiResearchReport).order_by(desc(AiResearchReport.id)).limit(
                max(1, min(int(limit), 500))
            )
            if not force_recalculate:
                stmt = (
                    select(AiResearchReport)
                    .where(
                        or_(
                            AiResearchReport.ret_t3.is_(None),
                            AiResearchReport.ret_t5.is_(None),
                            AiResearchReport.ret_t10.is_(None),
                        )
                    )
                    .order_by(desc(AiResearchReport.id))
                    .limit(max(1, min(int(limit), 500)))
                )
            pending = (await sess.execute(stmt)).scalars().all()
        if not pending:
            return {"checked": 0, "updated": 0}

        completed = trading_calendar.latest_completed_trading_day()
        reference: dict[int, tuple[str, str, dict[int, str]]] = {}
        session_keys: list[tuple[str, str]] = []
        legacy: list[tuple[AiResearchReport, str]] = []
        for row in pending:
            try:
                dossier = json.loads(row.dossier_json or "{}")
            except json.JSONDecodeError:
                dossier = {}
            basis = (dossier if isinstance(dossier, dict) else {}).get("price_basis")
            anchor_day = self._resolve_anchor_trading_day(row.trade_date)
            if anchor_day is None or anchor_day >= completed:
                continue
            anchor_td = anchor_day.isoformat()
            if not basis:
                legacy.append((row, anchor_td))
                continue
            if basis not in ("raw_quote", "qfq_close"):
                continue  # a quote without a verified exchange date cannot anchor a return
            all_h_dates = self._compute_horizon_dates(anchor_day, completed)
            dates = {
                h: d
                for h, d in all_h_dates.items()
                if force_recalculate or getattr(row, f"ret_t{h}") is None
            }
            if dates:
                reference[row.id] = basis, anchor_td, dates
                session_keys.extend((row.symbol, d) for d in [anchor_td, *dates.values()])

        # 在释放 SQLite 会话后再执行 DuckDB 查询，杜绝连接池长时间占用
        exact = await self._lake.run_async(self._lake.get_session_prices, session_keys) if session_keys else {}
        patches: dict[int, dict[str, float]] = {}
        for row in pending:
            if row.id not in reference:
                continue
            basis, anchor_td, dates = reference[row.id]
            base_bar = exact.get((row.symbol, anchor_td))
            if base_bar is None or not base_bar[3] or base_bar[3] <= 0:
                continue
            reference_price = (row.base_price if basis == "raw_quote" else base_bar[2]) * base_bar[3]
            if reference_price <= 0:
                continue
            row_patch: dict[str, float] = {}
            for horizon, target in dates.items():
                bar = exact.get((row.symbol, target))
                if bar and bar[3] and bar[3] > 0:
                    val = round((bar[2] * bar[3] / reference_price - 1.0) * 100.0, 2)
                    if force_recalculate or getattr(row, f"ret_t{horizon}") is None:
                        if getattr(row, f"ret_t{horizon}") != val:
                            row_patch[f"ret_t{horizon}"] = val
            if row_patch:
                patches[row.id] = row_patch

        series_map: dict[str, list[tuple[str, float]]] = {}
        if legacy:
            symbols = sorted({r.symbol for r, _ in legacy})
            earliest = min(anchor_td for _, anchor_td in legacy)
            series_map = await self._lake.run_async(
                self._lake.get_qfq_closes_from_date, symbols, earliest
            )
        _backfill_legacy_returns(completed, force_recalculate, legacy, patches, series_map)

        updated = 0
        if patches:
            async with self._db.session() as sess:
                rows_to_update = (
                    await sess.execute(
                        select(AiResearchReport).where(
                            AiResearchReport.id.in_(list(patches.keys()))
                        )
                    )
                ).scalars().all()
                for row in rows_to_update:
                    p = patches.get(row.id)
                    if not p:
                        continue
                    for k, v in p.items():
                        setattr(row, k, v)
                    updated += 1

        return {"checked": len(pending), "updated": updated}


def _backfill_legacy_returns(
    completed,
    force_recalculate: bool,
    legacy: list[tuple[AiResearchReport, str]],
    patches: dict[int, dict[str, float]],
    series_map: dict[str, list[tuple[str, float]]],
) -> None:
    for r, anchor_td in legacy:
        series = series_map.get(r.symbol)
        if not series:
            continue
        # 优先使用锚定交易日的前复权收盘作为基价（解决周末归档无 K 线与分红除息跨期错算）
        same_day_px = next((px for d, px in series if d == anchor_td), None)
        ref_px = same_day_px if (same_day_px and same_day_px > 0) else 0.0
        if ref_px <= 0:
            continue
        after_closes = [px for d, px in series if anchor_td < d <= completed.isoformat()]
        row_patch = patches.get(r.id, {})
        for horizon, idx in ((3, 2), (5, 4), (10, 9)):
            if len(after_closes) > idx:
                val = round((after_closes[idx] / ref_px - 1.0) * 100.0, 2)
                cur_v = getattr(r, f"ret_t{horizon}")
                if (force_recalculate and cur_v != val) or cur_v is None:
                    row_patch[f"ret_t{horizon}"] = val
        if row_patch:
            patches[r.id] = row_patch
