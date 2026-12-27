"""AlphaPulse 双环自进化智能体总控引擎（EvolutionEngine · AEE v4.0）。

统筹快慢双环与四关防过拟合安全门禁：
1. **快环在线自适应（run_fast_adaptation_cycle）**：
   - 自动刷新顺指数大周期 Regime，回填盘中信号与反事实候选真实 T+1 收益；
   - 按各策略近 20 日已兑现收益运行在线专家加权（MWU + 均值回归），计算动态可靠度倍率；
   - 对显著逆风策略触发保护性降权与冷却（Lv2/Lv3 防御性降权自动执行并记审计，绝不放宽风险）；
   - 推进所有 Shadow 影子赛马提案的 Champion vs Shadow 记分与到期裁决；
   - 执行 CanaryRollbackWatchdog：若观察期新版本实盘胜率/回撤显著劣化，秒级自动回滚！
2. **慢环深度认知进化（run_slow_evolution_cycle）**：
   - 轨道 A：在反事实重放沙箱内对退化盘中策略执行 Trust-Region 局部寻优，仅放行样本外与参数高原双通过候选；
   - 轨道 B：消费龙虎榜席位动力学引擎发现的风格漂移与新晋黑马，自动沉淀席位生态优化建议；
   - 轨道 C：消费历史 AI 研报 T+5 误判与个人错题本，提炼新的 Text-Policy 审校铁律注入多智能体辩论（支持 LLM 增强与 100% 离线确定性兜底）。
3. **四关门禁与全栈治理（create_proposal / decide_proposal）**：
   - 严守 L0 红线、Walk-Forward 盲测、Shadow 双轨赛马与三档自治权限；
   - 将用户的驳回意见反写进个人错题/治理记忆，防止 Agent 反复提出同类被否决建议。
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger
from sqlalchemy import desc, select

from app.core.calendar import CN_TZ
from app.core.event_bus import DomainEvent, EventBus
from app.core.policy_registry import (
    DEFAULT_INTRADAY_STRATEGY_IDS,
    REGIME_LABELS,
    IntradayStrategyMatrixPolicy,
    PolicyRegistry,
)
from app.engines.evolution.postmortem import DecisionPostMortemEngine
from app.engines.evolution.regime_detector import MarketCycleRegimeDetector
from app.engines.evolution.replay_evaluator import (
    IntradayReplayEvaluator,
)
from app.engines.evolution.synergy_hub import CrossModuleEvolutionHub
from app.engines.lhb_dynamics import LhbDynamicsEngine
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import (
    AiResearchReport,
    EvolutionAuditEvent,
    IntradaySignalLog,
    TradeExecution,
    TradeJournalEntry,
)

from .engine_common import STRATEGY_DISPLAY_NAMES as STRATEGY_DISPLAY_NAMES
from .engine_common import _fmt_cn_dt as _fmt_cn_dt
from .engine_proposals import EvolutionEngineProposalsMixin
from .engine_shadows import EvolutionEngineShadowsMixin


class EvolutionEngine(
    EvolutionEngineShadowsMixin,
    EvolutionEngineProposalsMixin,
):
    """AlphaPulse 双环受控自进化智能体总控引擎。"""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        lake: MarketDataLake,
        policy_registry: PolicyRegistry,
        regime_detector: MarketCycleRegimeDetector,
        replay_evaluator: IntradayReplayEvaluator,
        lhb_dynamics: LhbDynamicsEngine,
        postmortem_engine: DecisionPostMortemEngine | None = None,
        intraday_engine: Any | None = None,
        sentiment_replay_engine: Any | None = None,
        agent_service: Any | None = None,
        llm_gateway: Any | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        self._db = db
        self._lake = lake
        self._policy = policy_registry
        self._regime = regime_detector
        self._replay = replay_evaluator
        self._lhb = lhb_dynamics
        self._postmortem = postmortem_engine or DecisionPostMortemEngine(
            db=db,
            lake=lake,
            policy_registry=policy_registry,
            regime_detector=regime_detector,
        )
        self._intraday = intraday_engine
        self._sentiment_replay = sentiment_replay_engine
        self._agents = agent_service
        self._llm = llm_gateway
        self._event_bus = event_bus
        self._synergy_hub = CrossModuleEvolutionHub(
            db=db,
            lake=lake,
            policy_registry=policy_registry,
        )

    async def get_cross_module_synergy_report(self, *, days: int = 45) -> dict[str, Any]:
        """返回 AEE v5.0 全站多模块协同观测报告与跨模块复合进化假设。"""
        lhb_radar = await self._lhb.get_drift_and_darkhorse_alerts(limit=15)
        return await self._synergy_hub.build_full_synergy_report(
            lhb_drift_count=len(lhb_radar.get("drift_alerts") or []),
            regime=self._policy.current_regime,
            days=days,
        )

    async def _log_audit(
        self,
        *,
        actor: str,
        action_type: str,
        summary: str,
        domain: str = "",
        regime: str = "ALL",
        from_version: str | None = None,
        to_version: str | None = None,
        proposal_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        try:
            async with self._db.session() as sess:
                sess.add(
                    EvolutionAuditEvent(
                        actor=actor,
                        action_type=action_type,
                        domain=domain,
                        regime=regime,
                        from_version=from_version,
                        to_version=to_version,
                        proposal_id=proposal_id,
                        summary=summary[:360],
                        metadata_json=json.dumps(metadata or {}, ensure_ascii=False, default=str),
                        created_at=datetime.now(UTC),
                    )
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"写入进化审计日志跳过: {exc}")

    # =========================================================================
    # 1. 全系统策略健康度与绩效退化归因诊断
    # =========================================================================
    async def get_strategy_health_attribution(self, days: int = 30) -> dict[str, Any]:
        """聚合盘中七大策略 T+1 实盘兑现、AI 研报 T+5 校准与个人交易账本回撤，输出定量退化诊断。"""
        cutoff = (datetime.now(CN_TZ).date() - timedelta(days=max(10, int(days)) * 2)).isoformat()
        current_regime = self._policy.current_regime
        strat_pol = self._policy.get_policy("intraday.strategy_matrix", regime=current_regime)
        assert isinstance(strat_pol, IntradayStrategyMatrixPolicy)

        async with self._db.read_session() as sess:
            sig_rows = (
                await sess.execute(
                    select(IntradaySignalLog)
                    .where(
                        IntradaySignalLog.trade_date >= cutoff,
                        IntradaySignalLog.t1_close_ret_pct.is_not(None),
                    )
                    .order_by(desc(IntradaySignalLog.trade_date), desc(IntradaySignalLog.id))
                    .limit(600)
                )
            ).scalars().all()

            rep_rows = (
                await sess.execute(
                    select(AiResearchReport)
                    .where(AiResearchReport.ret_t5.is_not(None))
                    .order_by(desc(AiResearchReport.id))
                    .limit(120)
                )
            ).scalars().all()

            exec_rows = (
                await sess.execute(
                    select(TradeExecution)
                    .where(TradeExecution.realized_pnl_pct.is_not(None))
                    .order_by(desc(TradeExecution.trade_date), desc(TradeExecution.id))
                    .limit(120)
                )
            ).scalars().all()

            journal_rows = (
                await sess.execute(
                    select(TradeJournalEntry)
                    .order_by(desc(TradeJournalEntry.trade_date), desc(TradeJournalEntry.id))
                    .limit(80)
                )
            ).scalars().all()

        by_sid: dict[str, list[IntradaySignalLog]] = defaultdict(list)
        for s in sig_rows:
            by_sid[str(s.strategy_id)].append(s)

        strategy_cards: list[dict[str, Any]] = []
        degraded_strategies: list[dict[str, Any]] = []
        for sid in DEFAULT_INTRADAY_STRATEGY_IDS:
            items = by_sid.get(sid) or []
            recent = items[:30]
            n = len(recent)
            cur_mult = float(strat_pol.multipliers.get(sid, 1.0))
            is_cooled = sid in strat_pol.cooled_strategies
            if n == 0:
                prior_note = (
                    f"样本积累中，沿用当前周期先验权重 ({cur_mult:.2f}x)"
                    if abs(cur_mult - 1.0) > 1e-3
                    else "样本积累中，暂保持基准权重"
                )
                strategy_cards.append(
                    {
                        "strategy_id": sid,
                        "strategy_name": STRATEGY_DISPLAY_NAMES.get(sid, sid),
                        "sample_count": 0,
                        "win_rate_pct": None,
                        "avg_t1_open_pct": None,
                        "avg_t1_high_pct": None,
                        "avg_t1_close_pct": None,
                        "consecutive_losses": 0,
                        "current_multiplier": cur_mult,
                        "is_cooled": is_cooled,
                        "health_status": "insufficient_data",
                        "diagnosis": prior_note,
                    }
                )
                continue

            closes = [float(x.t1_close_ret_pct or 0.0) for x in recent]
            opens = [float(x.t1_open_ret_pct) for x in recent if x.t1_open_ret_pct is not None]
            highs = [float(x.t1_high_ret_pct) for x in recent if x.t1_high_ret_pct is not None]
            wins = sum(1 for c in closes if c > 0)
            win_rate = round(wins / n * 100.0, 1)
            avg_c = round(sum(closes) / n, 2)
            avg_o = round(sum(opens) / len(opens), 2) if opens else 0.0
            avg_h = round(sum(highs) / len(highs), 2) if highs else 0.0

            consec_loss = 0
            for c in closes:
                if c < 0:
                    consec_loss += 1
                else:
                    break

            if (n >= 6 and win_rate < 36.0 and avg_c <= -1.0) or (consec_loss >= 4 and avg_c < 0):
                h_status = "degraded"
                diag = f"显著逆风退化：近 {n} 笔胜率仅 {win_rate}%（均收 {avg_c:+.2f}% / 连亏 {consec_loss} 笔），建议降权冷却或收紧过滤门槛"
            elif n >= 5 and win_rate < 48.0 and avg_c < 0:
                h_status = "warning"
                diag = f"温和走弱：胜率 {win_rate}% / 均收 {avg_c:+.2f}%，建议缩小偏离度与仓位"
            elif win_rate >= 58.0 and avg_c >= 0.8:
                h_status = "strong"
                prior_hint = (
                    f"（当前受 {REGIME_LABELS.get(current_regime, current_regime)} 先验倍率 {cur_mult:.2f}x 约束，可触发快环提案上调）"
                    if cur_mult < 0.75
                    else ""
                )
                diag = f"顺周期强势：胜率 {win_rate}% / 均收 {avg_c:+.2f}%（次日冲高均值 {avg_h:+.2f}%）{prior_hint}"
            else:
                h_status = "healthy"
                diag = f"运行平稳：胜率 {win_rate}% / 均收 {avg_c:+.2f}%"

            card = {
                "strategy_id": sid,
                "strategy_name": STRATEGY_DISPLAY_NAMES.get(sid, sid),
                "sample_count": n,
                "win_rate_pct": win_rate,
                "avg_t1_open_pct": avg_o,
                "avg_t1_high_pct": avg_h,
                "avg_t1_close_pct": avg_c,
                "consecutive_losses": consec_loss,
                "current_multiplier": cur_mult,
                "is_cooled": is_cooled,
                "health_status": h_status,
                "diagnosis": diag,
            }
            strategy_cards.append(card)
            if h_status == "degraded":
                degraded_strategies.append(card)

        # AI 研报 T+5 误判归因统计（与 agents.py 保持一致：优先 dossier stance，否则按 verdict 文案归类）
        from app.ai.agents import classify_verdict_stance

        bull_total = bull_hits = 0
        bull_miss_cases: list[dict[str, Any]] = []
        for r in rep_rows:
            rt5 = float(r.ret_t5 or 0.0)
            stance = classify_verdict_stance(r.verdict or "")
            try:
                dj = json.loads(r.dossier_json or "{}")
                if isinstance(dj, dict) and dj.get("stance") in ("bullish", "avoid", "neutral"):
                    stance = str(dj["stance"])
            except json.JSONDecodeError:
                pass
            if stance == "bullish":
                bull_total += 1
                if rt5 > 0:
                    bull_hits += 1
                elif rt5 <= -3.0:
                    bull_miss_cases.append(
                        {
                            "trade_date": str(r.trade_date),
                            "symbol": r.symbol,
                            "name": r.name,
                            "verdict": r.verdict,
                            "ret_t5": round(rt5, 2),
                        }
                    )

        ai_bull_hit_rate = round(bull_hits / bull_total * 100.0, 1) if bull_total > 0 else None

        # 个人实盘/模拟账本近期错题归因
        mistake_counts: dict[str, int] = defaultdict(int)
        for j in journal_rows:
            tag = str(j.mistake_tag or "").strip()
            if tag and tag != "严守纪律" and (j.pnl_pct is None or float(j.pnl_pct) < 0):
                mistake_counts[tag] += 1
        top_mistakes = [
            {"tag": k, "count": v}
            for k, v in sorted(mistake_counts.items(), key=lambda x: x[1], reverse=True)[:5]
        ]

        exec_n = len(exec_rows)
        exec_wr = (
            round(sum(1 for e in exec_rows if float(e.realized_pnl_pct or 0.0) > 0) / exec_n * 100.0, 1)
            if exec_n > 0
            else None
        )
        exec_avg = (
            round(sum(float(e.realized_pnl_pct or 0.0) for e in exec_rows) / exec_n, 2)
            if exec_n > 0
            else None
        )

        # 全局健康度评分 (0~100)
        scored_strats = [c for c in strategy_cards if c["win_rate_pct"] is not None]
        if scored_strats:
            base_health = sum(float(c["win_rate_pct"]) for c in scored_strats) / len(scored_strats)
            health_score = round(max(15.0, min(98.0, base_health + 15.0 - len(degraded_strategies) * 10.0)), 1)
        else:
            health_score = 72.0

        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "current_regime": current_regime,
            "current_regime_label": REGIME_LABELS.get(current_regime, current_regime),
            "health_score": health_score,
            "degraded_count": len(degraded_strategies),
            "strategies": strategy_cards,
            "degraded_strategies": degraded_strategies,
            "ai_research_calibration": {
                "bullish_samples": bull_total,
                "bullish_t5_hit_rate_pct": ai_bull_hit_rate,
                "recent_bull_misses": bull_miss_cases[:6],
            },
            "portfolio_feedback": {
                "closed_trades": exec_n,
                "win_rate_pct": exec_wr,
                "avg_pnl_pct": exec_avg,
                "top_mistake_tags": top_mistakes,
            },
        }

    # =========================================================================
    # 2. 快环在线自适应（确定性 MWU 权重 + 自动防御降权 + Shadow 计分 + Watchdog 自动回滚）
    # =========================================================================
    async def run_fast_adaptation_cycle(self, *, actor: str = "fast_loop") -> dict[str, Any]:
        """执行每日/触发式快环自适应闭环（零 LLM 依赖，100% 本地确定性运行）。"""
        # 1) 回填盘中信号与反事实候选收益
        if self._intraday is not None and hasattr(self._intraday, "backfill_signal_realizations"):
            try:
                await self._intraday.backfill_signal_realizations()
            except Exception:  # noqa: BLE001
                pass
        cand_backfilled = await self._replay.backfill_candidate_returns()
        decision_sync = await self._postmortem.sync_and_backfill_decisions(days=30)

        # 2) 更新顺指数同周期 Regime 并执行深度错因与反滞后因果核验
        regime_info = await self._regime.detect_and_sync(persist=True)
        active_regime = str(regime_info["regime"])
        timing_gate = await self._postmortem.evaluate_evolution_timing_gate(
            days=30, regime_info=regime_info, auto_sync=False
        )
        strat_guards = timing_gate.get("strategy_causal_guards") or {}

        # 3) 计算健康度归因与 MWU 在线专家倍率建议（接入因果保护：不误杀自愈/止盈偏差/大盘突杀买点）
        health = await self.get_strategy_health_attribution(days=30)
        strat_pol = self._policy.get_policy("intraday.strategy_matrix", regime=active_regime)
        assert isinstance(strat_pol, IntradayStrategyMatrixPolicy)

        new_mults = dict(strat_pol.multipliers)
        new_cooled = set(strat_pol.cooled_strategies)
        defensive_changes: dict[str, Any] = {}
        offensive_changes: dict[str, Any] = {}
        skipped_by_causal_guard: list[dict[str, str]] = []

        eta = 0.12  # 保守学习率防震荡
        mean_rev = 0.03
        for card in health["strategies"]:
            sid = card["strategy_id"]
            n = int(card["sample_count"])
            if n < 5 or card["avg_t1_close_pct"] is None:
                continue
            avg_c = float(card["avg_t1_close_pct"])
            wr = float(card["win_rate_pct"] or 50.0)
            old_m = float(new_mults.get(sid, 1.0))

            # 标准化奖励信号 r in [-1, 1]
            r_signal = max(-1.0, min(1.0, avg_c / 3.0 + (wr - 50.0) / 80.0))
            updated = old_m * math.exp(eta * r_signal) * (1.0 - mean_rev) + 1.0 * mean_rev
            # 限制单次 Trust-Region 变动 <= 0.18
            updated = max(old_m - 0.18, min(old_m + 0.18, updated))
            updated = round(max(0.35, min(1.30, updated)), 3)

            sg = strat_guards.get(sid) or {}
            wants_downgrade = (card["health_status"] == "degraded") or (updated < old_m - 0.03)
            if wants_downgrade:
                if sg.get("is_self_healing"):
                    skipped_by_causal_guard.append(
                        {
                            "strategy_id": sid,
                            "reason": f"近 5 笔胜率已回暖至 {sg.get('recent5_win_rate_pct')}%（自然自愈中），拦截滞后性降权",
                        }
                    )
                    continue
                if float(sg.get("exit_or_stop_ratio_pct") or 0.0) >= 60.0:
                    skipped_by_causal_guard.append(
                        {
                            "strategy_id": sid,
                            "reason": f"偏差中 {sg.get('exit_or_stop_ratio_pct')}% 属冲高未兑现或洗盘误止损，买点本身有效，禁止误杀",
                        }
                    )
                    continue
                if float(sg.get("beta_shock_ratio_pct") or 0.0) >= 65.0:
                    skipped_by_causal_guard.append(
                        {
                            "strategy_id": sid,
                            "reason": f"偏差中 {sg.get('beta_shock_ratio_pct')}% 源于大盘系统性突杀，暂不降权该买点策略",
                        }
                    )
                    continue

            if card["health_status"] == "degraded":
                updated = min(updated, 0.55)
                new_cooled.add(sid)
            elif card["health_status"] in ("healthy", "strong") and sid in new_cooled and wr >= 52.0:
                new_cooled.discard(sid)

            if abs(updated - old_m) >= 0.03:
                if updated < old_m:
                    defensive_changes[sid] = updated
                else:
                    offensive_changes[sid] = updated

        applied_defensive_version = None
        created_proposals: list[str] = []

        # 防御性降权/冷却（只降不升风险）：在 Lv2/Lv3 下自动生效并记审计；在 Lv1 下形成提案
        cooled_added = sorted(new_cooled - set(strat_pol.cooled_strategies))
        if defensive_changes or cooled_added:
            def_mults = dict(strat_pol.multipliers)
            def_mults.update(defensive_changes)
            def_patch = {
                "multipliers": def_mults,
                "cooled_strategies": sorted(set(strat_pol.cooled_strategies) | set(cooled_added)),
            }
            reason = (
                f"快环 MWU 检测到 {active_regime} 周期逆风策略退化"
                f"（降权 {list(defensive_changes.keys())} / 冷却 {cooled_added}），自动执行保护性收敛"
            )
            if self._policy.autonomy_level in ("lv2_guarded_semi", "lv3_bounded_auto"):
                try:
                    act = await self._policy.activate_patch(
                        domain="intraday.strategy_matrix",
                        regime=active_regime,
                        patch=def_patch,
                        actor=actor,
                        reason=reason,
                        metrics={"health_score": health["health_score"], "defensive_only": True},
                        canary_days=5,
                    )
                    applied_defensive_version = act["version_id"]
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"快环防御性降权激活跳过: {exc}")
            else:
                prop = await self.create_proposal(
                    domain="intraday.strategy_matrix",
                    regime=active_regime,
                    patch=def_patch,
                    title=f"快环风控建议：下调 {active_regime} 周期逆风盘中策略权重",
                    diagnosis_md=reason,
                    trigger_source="fast_drift",
                    risk_level="low",
                )
                if prop.get("proposal_id"):
                    created_proposals.append(prop["proposal_id"])

        # 正向加权提案（提升风险偏好，绝不在快环跳过 Shadow 直接生效）
        if offensive_changes:
            cur_after = self._policy.get_policy("intraday.strategy_matrix", regime=active_regime)
            assert isinstance(cur_after, IntradayStrategyMatrixPolicy)
            off_mults = dict(cur_after.multipliers)
            off_mults.update(offensive_changes)
            prop = await self.create_proposal(
                domain="intraday.strategy_matrix",
                regime=active_regime,
                patch={"multipliers": off_mults},
                title=f"快环顺势建议：上调 {active_regime} 周期高胜率策略权重",
                diagnosis_md=f"基于近 30 日真实 T+1 兑现，策略 {list(offensive_changes.keys())} 持续胜率占优，建议平滑上调可靠度倍率。",
                trigger_source="fast_drift",
                risk_level="medium",
            )
            if prop.get("proposal_id"):
                created_proposals.append(prop["proposal_id"])

        # 4) 推进 Shadow 影子赛马评估 & Canary Watchdog 自动回滚检查
        shadow_summary = await self.evaluate_running_shadows()
        watchdog_summary = await self.run_canary_watchdog()

        # 若发现退化策略，广播领域事件通知慢环或推送系统
        if health["degraded_count"] > 0 and self._event_bus is not None:
            await self._event_bus.publish(
                DomainEvent(
                    topic="evolution.drift_detected",
                    payload={
                        "regime": active_regime,
                        "degraded_strategies": [c["strategy_id"] for c in health["degraded_strategies"]],
                        "health_score": health["health_score"],
                    },
                    source="evolution_fast_loop",
                )
            )

        await self._log_audit(
            actor=actor,
            action_type="fast_adaptation_cycle",
            domain="intraday.strategy_matrix",
            regime=active_regime,
            to_version=applied_defensive_version,
            summary=(
                f"快环巡检完成：当前周期 {regime_info['regime_label']} · 健康分 {health['health_score']} · "
                f"防御降权 {len(defensive_changes)} 项 · 提案 {len(created_proposals)} 条 · Watchdog 回滚 {len(watchdog_summary['rolled_back'])} 项"
            ),
            metadata={
                "candidate_backfilled": cand_backfilled,
                "shadow_evaluated": shadow_summary["evaluated"],
                "watchdog_rolled_back": watchdog_summary["rolled_back"],
            },
        )

        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "regime": regime_info,
            "health_score": health["health_score"],
            "candidate_backfilled": cand_backfilled,
            "decision_sync": decision_sync,
            "timing_gate": timing_gate,
            "skipped_by_causal_guard": skipped_by_causal_guard,
            "applied_defensive_version": applied_defensive_version,
            "created_proposals": created_proposals,
            "shadow_summary": shadow_summary,
            "watchdog_summary": watchdog_summary,
        }
