"""AlphaPulse 双环自进化智能体总控引擎（EvolutionEngine · AEE v4.0）。

统筹快慢双环与四关防过拟合安全门禁：
1. **快环在线自适应（run_fast_adaptation_cycle）**：
   - 自动刷新顺指数大周期 Regime，回填盘中信号与反事实候选真实 T+1 收益；
   - 按配置窗口内各策略已兑现收益运行在线专家加权（MWU + 均值回归），计算动态可靠度倍率；
   - 对显著逆风策略触发保护性降权与冷却（Lv2/Lv3 防御性降权自动执行并记审计，绝不放宽风险）；
   - 推进所有 Shadow 影子赛马提案的 Champion vs Shadow 记分与到期裁决；
   - 巡检观察期版本，依据激活后的成熟样本执行回滚或转正。
2. **慢环深度认知进化（run_slow_evolution_cycle）**：
   - 轨道 A：在反事实重放沙箱内对退化盘中策略执行 Trust-Region 局部寻优，仅放行样本外与参数高原双通过候选；
   - 轨道 B：消费龙虎榜席位动力学引擎发现的风格漂移与新晋黑马，自动沉淀席位生态优化建议；
   - 轨道 C：消费历史 AI 研报 T+5 误判与个人错题本，提炼新的 Text-Policy 审校铁律注入多智能体辩论（支持 LLM 增强与 100% 离线确定性兜底）。
3. **四关门禁与全栈治理（create_proposal / decide_proposal）**：
   - 严守 L0 红线、Walk-Forward 盲测、Shadow 双轨赛马与三档自治权限；
   - 将用户的驳回意见反写进个人错题/治理记忆，防止 Agent 反复提出同类被否决建议。
"""
from __future__ import annotations

import asyncio
import json
import math
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from loguru import logger
from sqlalchemy import desc, func, select

from app.core.calendar import CN_TZ, trading_calendar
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
from app.storage.evolution_state import EvolutionConflict, load_fast_progress
from app.storage.lake import MarketDataLake
from app.storage.models import (
    DecisionSignalRecord,
    EvolutionAuditEvent,
    IntradaySignalLog,
    TradeExecution,
    TradeJournalEntry,
)

from .engine_common import STRATEGY_DISPLAY_NAMES as STRATEGY_DISPLAY_NAMES
from .engine_common import _fmt_cn_dt as _fmt_cn_dt
from .engine_proposals import EvolutionEngineProposalsMixin
from .engine_shadows import EvolutionEngineShadowsMixin
from .feedback import (
    calibrate_reports,
    load_benchmark_closes,
    mature_reports,
    mature_signals,
    next_multiplier,
    strategy_card,
)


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
        self._fast_lock = asyncio.Lock()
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
    async def get_strategy_health_attribution(
        self, days: int | None = None, *, regime: str | None = None
    ) -> dict[str, Any]:
        """在同一交易日窗口内统计当前周期各策略最近 30 笔兑现及成熟研报。"""
        config = self._policy.adaptation
        days = days or config.lookback_days
        end = trading_calendar.latest_completed_trading_day()
        cutoff = trading_calendar.add_trading_days(end, 1 - days).isoformat()
        current_regime = regime or self._policy.current_regime
        strat_pol = self._policy.get_policy("intraday.strategy_matrix", regime=current_regime)
        assert isinstance(strat_pol, IntradayStrategyMatrixPolicy)

        # 各策略分别取样，避免成交密集的策略挤掉低频策略。未明确归属的信号仅供全局统计。
        signal = IntradaySignalLog
        order = (signal.trade_date.desc(), signal.triggered_at.desc(), signal.id.desc())
        recent = mature_signals(cutoff, end, current_regime, only_version_regime=regime is not None).with_only_columns(
            signal.id,
            func.row_number().over(partition_by=signal.strategy_id, order_by=order).label("rn"),
        )
        ranked = recent.subquery()
        async with self._db.read_session() as sess:
            sig_rows = (await sess.scalars(
                select(signal).join(ranked, ranked.c.id == signal.id).where(ranked.c.rn <= 30)
                .order_by(*order)
            )).all()
            rep_rows = (await sess.scalars(mature_reports(cutoff, end))).all()

            exec_rows = (
                await sess.execute(
                    select(TradeExecution)
                    .where(TradeExecution.realized_pnl_pct.is_not(None), TradeExecution.trade_date.between(cutoff, end.isoformat()))
                    .order_by(desc(TradeExecution.trade_date), desc(TradeExecution.id))
                    .limit(120)
                )
            ).scalars().all()

            journal_rows = (
                await sess.execute(
                    select(TradeJournalEntry)
                    .where(TradeJournalEntry.trade_date.between(cutoff, end.isoformat()))
                    .order_by(desc(TradeJournalEntry.trade_date), desc(TradeJournalEntry.id))
                    .limit(80)
                )
            ).scalars().all()

        benchmarks = await self._lake.run_read_async(
            load_benchmark_closes, self._lake, cutoff, end.isoformat(), [s.symbol for s in (*sig_rows, *rep_rows)],
        )
        by_sid: dict[str, list[IntradaySignalLog]] = defaultdict(list)
        for s in sig_rows:
            if math.isfinite(s.t1_close_ret_pct):
                by_sid[s.strategy_id].append(s)
        strategy_cards = [
            strategy_card(sid, by_sid[sid], strat_pol.multipliers[sid], sid in strat_pol.cooled_strategies,
                          benchmarks, config)
            for sid in DEFAULT_INTRADAY_STRATEGY_IDS
        ]
        degraded_strategies = [c for c in strategy_cards if c["health_status"] == "degraded"]
        ai_calibration = calibrate_reports(rep_rows, benchmarks, current_regime, config.bull_miss_pct)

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

        # 健康分为已达样本门槛策略的合并胜率，空库保持未评估。
        scored = [c for c in strategy_cards if c["sample_count"] >= config.min_samples]
        sample_count = sum(c["sample_count"] for c in scored)
        health_score = round(sum(c["win_count"] for c in scored) * 100 / sample_count, 1) if sample_count else None

        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "current_regime": current_regime,
            "current_regime_label": REGIME_LABELS[current_regime],
            "health_score": health_score,
            "scored_samples": sample_count,
            "lookback_days": days,
            "degraded_count": len(degraded_strategies),
            "strategies": strategy_cards,
            "degraded_strategies": degraded_strategies,
            "ai_research_calibration": ai_calibration,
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
        """串行处理定时与手动巡检，防止同一批兑现结果被重复学习。"""
        async with self._fast_lock:
            return await self._run_fast_cycle(actor)

    async def _run_fast_cycle(self, actor: str) -> dict[str, Any]:
        config = self._policy.adaptation
        # 1) 回填盘中信号与反事实候选收益
        if self._intraday is not None and hasattr(self._intraday, "backfill_signal_realizations"):
            try:
                await self._intraday.backfill_signal_realizations()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"本轮信号兑现回填失败，保留已有有效证据：{exc}")
        cand_backfilled = await self._replay.backfill_candidate_returns()
        decision_sync = await self._postmortem.sync_and_backfill_decisions(days=config.lookback_days, force=True)

        # 2) 更新顺指数同周期 Regime 并执行深度错因与反滞后因果核验
        regime_info = await self._regime.detect_and_sync(persist=True)
        active_regime = str(regime_info["regime"])
        timing_gate = await self._postmortem.evaluate_evolution_timing_gate(
            days=config.lookback_days, regime_info=regime_info, auto_sync=False
        )
        # 先锁定基准版本，再取证据。计算期间若人工改变名单，发布时必须拒绝旧结果。
        domain = "intraday.strategy_matrix"
        baseline = self._policy.get_policy_meta(domain, active_regime)["version_id"]
        health = await self.get_strategy_health_attribution(days=config.lookback_days, regime=active_regime)
        applied_defensive_version, applied_count, created_proposals, skipped_by_causal_guard, processed = (
            await self._adapt_strategy_slot(actor, health, timing_gate, baseline)
        )

        # 收盘可能刚好换周期。当天兑现的其他周期只生成建议，绝不在后台改动非生效槽。
        end = trading_calendar.latest_completed_trading_day()
        due = trading_calendar.previous_trading_day(end).isoformat()
        async with self._db.read_session() as sess:
            other_slots = (await sess.scalars(
                select(DecisionSignalRecord.regime_at_trigger)
                .join(IntradaySignalLog, DecisionSignalRecord.decision_id == "intraday:" + IntradaySignalLog.signal_id)
                .where(
                    IntradaySignalLog.trade_date == due, IntradaySignalLog.t1_calculation_version >= 1,
                    IntradaySignalLog.t1_close_ret_pct.is_not(None),
                    DecisionSignalRecord.regime_at_trigger.not_in(("ALL", active_regime)),
                ).distinct()
            )).all()
        for slot in other_slots:
            if slot not in REGIME_LABELS:
                continue
            prior_version = self._policy.get_policy_meta(domain, slot)["version_id"]
            prior = await self.get_strategy_health_attribution(days=config.lookback_days, regime=slot)
            if not prior["scored_samples"]:
                continue
            gate = await self._postmortem.evaluate_evolution_timing_gate(
                days=config.lookback_days, regime_info={"regime": slot, "regime_label": REGIME_LABELS[slot]},
                auto_sync=False,
            )
            _, _, suggestions, _, _ = await self._adapt_strategy_slot(actor, prior, gate, prior_version, advisory_day=due)
            created_proposals.extend(suggestions)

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
                f"快环巡检完成：当前周期 {regime_info['regime_label']} · 计分样本 {health['scored_samples']} 笔 · "
                f"已降权 {applied_count} 项 · 提案 {len(created_proposals)} 条 · Watchdog 回滚 {len(watchdog_summary['rolled_back'])} 项"
            ),
            metadata={
                "processed_through": processed,
                "adaptation": config.model_dump(),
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

    async def _adapt_strategy_slot(
        self, actor: str, health: dict[str, Any], timing_gate: dict[str, Any], baseline: str,
        *, advisory_day: str | None = None,
    ) -> tuple[str | None, int, list[str], list[dict[str, str]], dict[str, str]]:
        """按触发周期调权，同一策略的处理进度和版本或提案在同一事务提交。"""
        config = self._policy.adaptation
        active_regime = health["current_regime"]
        strat_guards = timing_gate.get("strategy_causal_guards") or {}
        strat_pol = self._policy.get_policy("intraday.strategy_matrix", regime=active_regime)
        assert isinstance(strat_pol, IntradayStrategyMatrixPolicy)

        cooldowns: set[str] = set()
        recoveries: set[str] = set()
        defensive_changes: dict[str, Any] = {}
        offensive_changes: dict[str, Any] = {}
        skipped_by_causal_guard: list[dict[str, str]] = []

        async with self._db.read_session() as sess:
            processed = await load_fast_progress(sess, active_regime)
        latest: dict[str, str] = {}
        for card in health["strategies"]:
            sid = card["strategy_id"]
            if card["sample_count"] < config.min_samples or card["avg_t1_close_pct"] is None:
                continue
            if advisory_day and card["latest_trade_date"] != advisory_day:
                continue
            latest[sid] = card["latest_trade_date"]
            if latest[sid] <= processed.get(sid, ""):
                skipped_by_causal_guard.append({"strategy_id": sid, "reason": "尚无新交易日的兑现样本，避免重复调参"})
                continue
            old_m = card["current_multiplier"]
            updated = next_multiplier(card, config)

            sg = strat_guards.get(sid) or {}
            wants_downgrade = card["health_status"] == "degraded" or updated < old_m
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
                if not card["is_cooled"]:
                    cooldowns.add(sid)
            elif card["is_cooled"] and card["win_rate_pct"] >= 52 and card["learning_return_pct"] > 0 and card["avg_t1_close_pct"] > 0 and updated >= old_m:
                recoveries.add(sid)

            # 低学习率也应允许有效更新，同时保留最小噪声过滤和原有 0.03 上限。
            threshold = min(0.03, max(0.005, old_m * config.learning_rate / 2))
            if abs(updated - old_m) >= threshold - 1e-9:
                if updated < old_m:
                    defensive_changes[sid] = updated
                else:
                    offensive_changes[sid] = updated

        applied_defensive_version = None
        created_proposals: list[str] = []

        def skip_conflict(exc: EvolutionConflict):
            # 本槽基准已失效，保留此前已提交的结果，让其余周期和巡检正常运行。
            logger.warning(f"快环 {active_regime} 放弃旧基准变更：{exc}")
            for sid in latest:
                if latest[sid] > processed.get(sid, ""):
                    skipped_by_causal_guard.append({"strategy_id": sid, "reason": str(exc)})
            count = len(defensive_changes) if applied_defensive_version else 0
            return applied_defensive_version, count, created_proposals, skipped_by_causal_guard, processed

        async def suggest(patch, samples, title, diagnosis, risk):
            prop = await self.create_proposal(
                domain="intraday.strategy_matrix", regime=active_regime, patch=patch,
                title=title, diagnosis_md=diagnosis, trigger_source="fast_drift", risk_level=risk,
                expected_version_id=baseline, processed_samples=samples,
            )
            if prop.get("proposal_id"):
                if prop["status"] != "rejected":
                    created_proposals.append(prop["proposal_id"])
                processed.update(samples)

        # 防御性降权/冷却（只降不升风险）：在 Lv2/Lv3 下自动生效并记审计；在 Lv1 下形成提案
        cooled_added = sorted(cooldowns)
        if defensive_changes or cooled_added:
            def_patch = {
                "multipliers": defensive_changes,
                "cooled_strategies": sorted(set(strat_pol.cooled_strategies) | set(cooled_added)),
            }
            def_samples = {sid: latest[sid] for sid in set(defensive_changes) | cooldowns}
            reason = (
                f"快环 MWU 检测到 {active_regime} 周期逆风策略退化"
                f"（降权 {list(defensive_changes.keys())} / 冷却 {cooled_added}），建议保护性收敛"
            )
            if (
                not advisory_day and self._policy.current_regime == active_regime
                and self._policy.autonomy_level in ("lv2_guarded_semi", "lv3_bounded_auto")
            ):
                try:
                    act = await self._policy.activate_patch(
                        domain="intraday.strategy_matrix",
                        regime=active_regime,
                        patch=def_patch,
                        actor=actor,
                        reason=reason,
                        metrics={"health_score": health["health_score"], "defensive_only": True},
                        canary_days=5,
                        expected_version_id=baseline,
                        processed_samples=def_samples,
                    )
                    applied_defensive_version = act["version_id"]
                    processed.update(def_samples)
                    baseline = applied_defensive_version
                except EvolutionConflict as exc:
                    return skip_conflict(exc)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"快环防御性降权激活跳过: {exc}")
            else:
                try:
                    await suggest(def_patch, def_samples, f"快环风控建议：下调 {active_regime} 周期逆风盘中策略权重", reason, "low")
                except EvolutionConflict as exc:
                    return skip_conflict(exc)


        # 正向加权提案（提升风险偏好，绝不在快环跳过 Shadow 直接生效）
        if offensive_changes or recoveries:
            cur_after = self._policy.get_policy("intraday.strategy_matrix", regime=active_regime)
            assert isinstance(cur_after, IntradayStrategyMatrixPolicy)
            off_samples = {sid: latest[sid] for sid in set(offensive_changes) | recoveries}
            off_patch: dict[str, Any] = {"multipliers": offensive_changes}
            if recoveries:
                off_patch["cooled_strategies"] = sorted(set(cur_after.cooled_strategies) - recoveries)
            try:
                await suggest(
                    off_patch, off_samples, f"快环顺势建议：{active_regime} 周期策略恢复与调权",
                    (f"基于近 {config.lookback_days} 个交易日 T+1 兑现，建议提高倍率 {sorted(offensive_changes)}，"
                     f"解除冷却 {sorted(recoveries)}，等待验证。"),
                    "medium",
                )
            except EvolutionConflict as exc:
                return skip_conflict(exc)
        count = len(defensive_changes) if applied_defensive_version else 0
        return applied_defensive_version, count, created_proposals, skipped_by_causal_guard, processed
