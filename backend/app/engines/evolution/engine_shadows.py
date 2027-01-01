from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger
from sqlalchemy import desc, select

from app.ai.runtime import AgentRuntime
from app.core.calendar import CN_TZ, trading_calendar
from app.core.evolution_config import MIN_PAIRED_DAYS, PAIRED_CANARY_DAYS
from app.core.policy_registry import (
    AiDebateTextPolicy,
    IntradayRegimeGatePolicy,
    IntradayStrategyMatrixPolicy,
    TradeAdvisorPolicy,
    _deep_merge,
)
from app.engines.evolution.replay_evaluator import (
    _filter_candidates_under_policy,
)
from app.storage.evolution_state import EvolutionConflict, update_pending_proposal
from app.storage.models import (
    DecisionSignalRecord,
    EvolutionProposal,
    IntradaySignalLog,
    PolicyVersion,
    ShadowEvaluationLog,
    TradeJournalEntry,
)

from .analyst import EvolutionAnalystAgent
from .domain_replay import DOMAINS
from .feedback import changed_strategy_ids, mature_signals, unverified_matrix_fields


class EvolutionEngineShadowsMixin:
    # =========================================================================
    # 3. Shadow Mode 影子双轨赛马评估 & CanaryRollbackWatchdog 自动回滚
    # =========================================================================
    async def evaluate_running_shadows(self) -> dict[str, Any]:
        """对所有处于 `shadow_running` 的提案运行 Champion vs Shadow 对比计分与到期晋升裁决。"""
        today_str = trading_calendar.latest_completed_trading_day().isoformat()
        evaluated = 0
        promoted_to_approval: list[str] = []
        auto_activated: list[str] = []
        rejected: list[str] = []

        async with self._db.read_session() as sess:
            running = (
                await sess.execute(
                    select(EvolutionProposal).where(EvolutionProposal.status == "shadow_running")
                )
            ).scalars().all()

        for prop in running:
            evaluated += 1
            initial = json.loads(prop.backtest_evidence_json or "{}")
            baseline = json.loads(prop.guardrail_report_json or "{}").get("proposal_base_version") or initial.get("baseline_version")
            if self._policy.get_policy_meta(prop.domain, prop.regime)["version_id"] != baseline:
                reason = "观察期间生效版本已变更或原始基准缺失，停止旧版本对比，请基于最新参数重新提案"
                try:
                    async with self._db.session() as sess:
                        await update_pending_proposal(sess, prop, status="rejected", user_feedback=reason)
                except EvolutionConflict:
                    continue
                await self._log_audit(
                    actor="shadow_promoter", action_type="proposal_rejected", domain=prop.domain, regime=prop.regime,
                    proposal_id=prop.proposal_id, summary=reason,
                )
                rejected.append(prop.proposal_id)
                continue
            patch = json.loads(prop.candidate_patch_json or "{}")
            start_d = prop.shadow_start_date or today_str
            evidence = {}
            portfolio = {"status": "unavailable", "passed": False}
            # 对盘中策略矩阵记录逐日 Shadow 账本
            if prop.domain == "intraday.strategy_matrix":
                dataset = await self._replay.load_replay_dataset(regime=prop.regime, days=30)
                champ_pol = self._policy.get_policy(prop.domain, prop.regime).model_dump()
                cand_pol = _deep_merge(champ_pol, patch)
                diff = initial.get("diff") or json.loads(prop.guardrail_report_json or "{}").get("diff") or {}
                affected = changed_strategy_ids(diff, cooled=cand_pol.get("cooled_strategies"))
                window_rows = [
                    r for r in dataset if start_d < r["trade_date"] < today_str
                    and (affected is None or r["strategy_id"] in affected)
                ]
                evidence["unsupported_fields"] = unverified_matrix_fields(diff)
                champ_hits = _filter_candidates_under_policy(window_rows, champ_pol)
                shad_hits = _filter_candidates_under_policy(window_rows, cand_pol)
                champ_m = self._replay.compute_metrics(champ_hits)
                shad_m = self._replay.compute_metrics(shad_hits)
                portfolio = await self._replay.portfolio_evidence(champ_hits, shad_hits)

                # 写入逐信号赛马账本（幂等去重）
                async with self._db.session() as sess:
                    existing_keys = {
                        (r.trade_date, r.track, r.strategy_id, r.symbol)
                        for r in (
                            await sess.execute(
                                select(ShadowEvaluationLog).where(ShadowEvaluationLog.proposal_id == prop.proposal_id)
                            )
                        ).scalars().all()
                    }
                    for track_name, hits in (("champion", champ_hits), ("shadow", shad_hits)):
                        for h in hits:
                            k = (h["trade_date"], track_name, h["strategy_id"], h["symbol"])
                            if k in existing_keys:
                                continue
                            sess.add(
                                ShadowEvaluationLog(
                                    proposal_id=prop.proposal_id,
                                    trade_date=h["trade_date"],
                                    track=track_name,
                                    strategy_id=h["strategy_id"],
                                    symbol=h["symbol"],
                                    name=str(h.get("name") or h["symbol"]),
                                    trigger_price=float(h.get("price") or 0.0),
                                    confidence_score=float(h.get("replayed_confidence") or h.get("base_confidence") or 60.0),
                                    t1_open_ret_pct=h.get("t1_open_ret_pct"),
                                    t1_high_ret_pct=h.get("t1_high_ret_pct"),
                                    t1_close_ret_pct=h.get("t1_close_ret_pct"),
                                )
                            )
                            existing_keys.add(k)
            else:
                sim = await self._replay.simulate_policy_patch(
                    domain=prop.domain,
                    regime=prop.regime,
                    patch=patch,
                    days=90,
                    since=(datetime.fromisoformat(start_d).date() + timedelta(days=1)).isoformat(),
                    allow_large_step=True,
                )
                evidence = {k: sim[k] for k in ("baseline_version", "evidence_mode", "evidence_passed", "oos_sign_p",
                            "oos_folds", "horizon_counts", "unsupported_fields", "verdict") if k in sim}
                if sim.get("evidence_mode") == "lhb_trajectory_ic_replay" and sim.get("champion_ic") is None:
                    evidence["evidence_mode"] = "cold_start_shadow_required"
                champ_m = sim.get("champion") or {"sample_count": 0, "risk_adjusted_score": 0.0, "avg_t1_close_pct": 0.0}
                shad_m = sim.get("candidate") or {"sample_count": 0, "risk_adjusted_score": 0.0, "avg_t1_close_pct": 0.0}

            # 按真实 A 股交易日统计影子赛马天数，消除周末/长假 0 交易日空转晋升
            start_dt_obj = datetime.fromisoformat(start_d).date()
            end_dt_obj = datetime.fromisoformat(today_str).date()
            elapsed_days = 0
            cur_d = start_dt_obj
            while cur_d < end_dt_obj:
                cur_d += timedelta(days=1)
                if trading_calendar.is_trading_day(cur_d):
                    elapsed_days += 1

            target_days = max(
                prop.shadow_target_days, MIN_PAIRED_DAYS if initial.get("paired_shadow_required") else 2
            )
            shadow_samples = int(shad_m.get("sample_count") or 0)
            shadow_metrics = {
                "evaluated_at": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "elapsed_days": elapsed_days,
                "target_days": target_days,
                "champion": champ_m,
                "shadow": shad_m,
                "portfolio": portfolio,
                "evidence": evidence,
                "sample_count": shadow_samples,
                "delta_score": round(
                    float(shad_m.get("risk_adjusted_score") or 0.0)
                    - float(champ_m.get("risk_adjusted_score") or 0.0),
                    6,
                ),
            }

            new_status = "shadow_running"
            mode = evidence.get("evidence_mode")
            if elapsed_days >= target_days and mode != "cold_start_shadow_required":
                if mode in ("paired_daily_replay", "lhb_trajectory_ic_replay") and not evidence["evidence_passed"]:
                    new_status = "rejected"
                elif shadow_samples > 0 and shadow_metrics["delta_score"] < 0:
                    new_status = "rejected"
                elif (
                    shadow_samples >= 3 and shadow_metrics["delta_score"] > 0
                    and portfolio["passed"] and not evidence.get("unsupported_fields")
                    and self._policy.autonomy_level == "lv3_bounded_auto"
                    and prop.tier == "L1" and prop.risk_level != "high"
                ):
                    new_status = "canary_active"
                else:
                    new_status = "awaiting_approval"

            # 统计结果只能在对应状态真正提交后计数。旧请求不能覆盖人工驳回或后来的影子评估。
            try:
                if new_status == "canary_active":
                    await self._policy.activate_patch(
                        domain=prop.domain, regime=prop.regime, patch=patch, actor="shadow_promoter",
                        reason=f"Shadow 赛马胜出自动灰度生效（delta={shadow_metrics['delta_score']:+.2f}）：{prop.title}",
                        proposal_id=prop.proposal_id, proposal_revision=prop.updated_at,
                        metrics=shadow_metrics, expected_version_id=baseline,
                        canary_days=PAIRED_CANARY_DAYS if initial.get("paired_shadow_required") else 5,
                    )
                    auto_activated.append(prop.proposal_id)
                    continue
                async with self._db.session() as sess:
                    await update_pending_proposal(
                        sess, prop, status=new_status, shadow_metrics_json=json.dumps(shadow_metrics, ensure_ascii=False),
                        shadow_target_days=target_days,
                    )
            except EvolutionConflict:
                continue
            if new_status == "awaiting_approval":
                promoted_to_approval.append(prop.proposal_id)
            elif new_status == "rejected":
                rejected.append(prop.proposal_id)

        return {
            "evaluated": evaluated,
            "promoted_to_approval": promoted_to_approval,
            "auto_activated": auto_activated,
            "rejected": rejected,
        }

    async def run_canary_watchdog(self) -> dict[str, Any]:
        """快环巡检灰度版本，按激活后的反馈决定回滚、继续观察或转正。"""
        completed = trading_calendar.latest_completed_trading_day()
        today_str = completed.isoformat()
        rolled_back: list[dict[str, Any]] = []
        graduated: list[str] = []

        async with self._db.read_session() as sess:
            canaries = (
                await sess.execute(select(PolicyVersion).where(PolicyVersion.status == "canary"))
            ).scalars().all()

        for cv in canaries:
            if cv.activated_at is None:
                continue
            act_utc = cv.activated_at
            activated = act_utc.replace(tzinfo=UTC).astimezone(CN_TZ)
            expired = bool(cv.canary_until_date and today_str >= cv.canary_until_date)
            outcome = "needs_review"
            uncovered = []
            reason = "观察期已满，激活后独立证据不足，保留灰度待复核"
            if cv.domain in DOMAINS and self._policy.ledger is not None:
                start = activated.date() + timedelta(days=1)
                rows = await self._policy.ledger.load(cv.domain, cv.regime, 90, start.isoformat())
                parent = self._policy.default_payload(cv.domain, cv.regime)
                if cv.parent_version_id and not cv.parent_version_id.startswith("default:"):
                    async with self._db.read_session() as sess:
                        previous = await sess.get(PolicyVersion, cv.parent_version_id)
                    if previous is None or previous.domain != cv.domain or previous.regime != cv.regime:
                        logger.warning(f"灰度版本 {cv.version_id} 无匹配父版本，暂停自动裁决")
                        continue
                    parent.update(json.loads(previous.payload_json))
                trial = parent | json.loads(cv.payload_json)
                comparison = await self._replay.compare_observations(cv.domain, rows, parent, trial, independent=True)
                mode = comparison["evidence_mode"]
                if mode == "manual_only" and cv.created_by == "user":
                    outcome = "manual_only"
                elif mode == "paired_daily_replay":
                    if comparison["evidence_passed"]:
                        outcome, reason = "supported", "激活后独立观察期按日配对验证通过"
                    else:
                        reverse = await self._replay.compare_observations(cv.domain, rows, trial, parent, independent=True)
                        if reverse["evidence_passed"]:
                            outcome, reason = "rollback", "激活后按日配对验证显著劣于父版本，触发自动回滚"
                        else:
                            outcome, reason = "no_degradation", "独立观察样本达标，未检出显著劣化，未证明优于父版本"
            elif cv.domain in ("intraday.strategy_matrix", "intraday.regime_gate"):
                start = activated.date()
                if activated.hour >= 15:
                    start = trading_calendar.add_trading_days(start, 1)
                query = mature_signals(start.isoformat(), completed, cv.regime, only_version_regime=True).where(
                    IntradaySignalLog.created_at > act_utc,
                    IntradaySignalLog.created_at <= datetime.now(UTC),
                )
                if cv.domain == "intraday.strategy_matrix":
                    # 旧记录仅能按激活时间隔离。新记录需匹配实际触发版本，防止延迟入库串样。
                    query = query.where(
                        DecisionSignalRecord.policy_version_id.is_(None)
                        | (DecisionSignalRecord.policy_version_id == "")
                        | (DecisionSignalRecord.policy_version_id == cv.version_id)
                    )
                    diff = json.loads(cv.diff_json or "{}")
                    uncovered = unverified_matrix_fields(diff)
                    affected = changed_strategy_ids(diff, cooled=json.loads(cv.payload_json).get("cooled_strategies"))
                    if affected is not None:
                        query = query.where(IntradaySignalLog.strategy_id.in_(affected))
                        if not affected and uncovered and cv.created_by == "user":
                            outcome = "manual_only"
                async with self._db.read_session() as sess:
                    returns = (await sess.scalars(
                        query.with_only_columns(IntradaySignalLog.t1_close_ret_pct)
                        .order_by(desc(IntradaySignalLog.trade_date), desc(IntradaySignalLog.triggered_at),
                                  desc(IntradaySignalLog.id))
                        .limit(30)
                    )).all()
                if len(returns) >= self._policy.adaptation.min_samples:
                    avg_ret = sum(returns) / len(returns)
                    wr = sum(value > 0 for value in returns) / len(returns) * 100.0
                    if avg_ret <= -2.5 or (wr < 28.0 and avg_ret <= -1.2):
                        outcome = "rollback"
                        reason = f"观察期劣化（近 {len(returns)} 笔均收 {avg_ret:+.2f}% / 胜率 {wr:.0f}%），触发自动回滚"
                    else:
                        outcome, reason = "no_degradation", f"激活后 {len(returns)} 笔已兑现信号未触发回滚线"
            elif cv.created_by == "user":
                outcome = "manual_only"

            if uncovered and outcome != "manual_only":
                reason += "。持仓做 T 或撤单提醒未经开仓收益验证，需人工核对"
            if outcome == "rollback":
                try:
                    rb = await self._policy.rollback_to_version(
                        domain=cv.domain, regime=cv.regime, target_version_id=cv.parent_version_id,
                        actor="canary_watchdog", reason=reason, expected_version_id=cv.version_id,
                        expected_activated_at=cv.activated_at,
                    )
                except EvolutionConflict:
                    continue
                rolled_back.append(rb)
            elif expired:
                if outcome == "manual_only":
                    reason = "人工批准的观察期结束，当前参数缺少可用的自动对照，效果未经实证"
                changed = await self._policy.settle_canary(cv, outcome=outcome, reason=reason)
                if changed and outcome != "needs_review":
                    graduated.append(cv.version_id)

        return {"checked": len(canaries), "rolled_back": rolled_back, "graduated": graduated}

    # =========================================================================
    # 4. 慢环深度进化（Trust-Region 数值寻优 + 龙虎榜生态进化 + Text-Policy 反思演化）
    # =========================================================================
    async def run_slow_evolution_cycle(
        self,
        *,
        use_llm: bool = True,
        actor: str = "slow_agent",
        force: bool = False,
    ) -> dict[str, Any]:
        """执行慢环深度进化周期：因果复盘时机门控 → 靶向反事实寻优 + 席位生态进化 + Text-Policy 迭代。"""
        # 收盘落湖可能晚于定时回填。先补齐当天成熟研报，再生成复盘台账和慢环归因。
        if self._agents is not None:
            try:
                await self._agents.backfill_research_report_returns(limit=200)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"慢环研报回填失败，仅使用已兑现研报: {exc}")
        regime_info = await self._regime.detect_and_sync(persist=True)
        active_regime = str(regime_info["regime"])
        config = self._policy.adaptation
        lhb_radar = await self._lhb.get_drift_and_darkhorse_alerts(limit=10)
        timing_gate = await self._postmortem.evaluate_evolution_timing_gate(
            days=config.lookback_days, regime_info=regime_info, auto_sync=True
        )
        health = await self.get_strategy_health_attribution(days=config.lookback_days)
        drifted_seats = lhb_radar.get("drift_alerts") or []
        darkhorses = lhb_radar.get("darkhorse_branches") or []
        lhb_suggestions = [
            {
                "branch_name": dh["branch_name"],
                "suggested_category": dh["suggested_category"],
                "suggested_label": dh["suggested_label"],
                "effective_samples": dh["effective_samples"],
                "exp_t1_open_pct": dh.get("exp_t1_open_pct"),
            }
            for dh in darkhorses[:5]
        ]

        # 反滞后与进化必要度门控：非必要时机 / 高滞后风险 / 大盘外因突杀 / 冷却期内主动克制不改方案
        if not force and not timing_gate.get("should_evolve"):
            await self._log_audit(
                actor=actor,
                action_type="slow_evolution_deferred",
                domain="ALL",
                regime=active_regime,
                summary=(
                    f"慢环复盘选择暂不进化 [{timing_gate['verdict_label']}]：{timing_gate['headline']}"
                ),
                metadata={
                    "verdict": timing_gate["verdict"],
                    "necessity_score": timing_gate["necessity_score"],
                    "lag_risk_score": (timing_gate.get("lag_assessment") or {}).get("lag_risk_score"),
                },
            )
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "evolved": False,
                "deferred_reason": timing_gate["headline"],
                "timing_gate": timing_gate,
                "regime": regime_info,
                "health_score": health["health_score"],
                "created_proposals": [],
                "lhb_drift_count": len(drifted_seats),
                "lhb_darkhorse_suggestions": lhb_suggestions,
            }

        created_proposals: list[dict[str, Any]] = []
        # 所有轨道共用待处理列表。以实际灰度版本为准，避免已被替换的旧提案长期阻塞。
        async with self._db.read_session() as sess:
            pending = set((await sess.execute(
                select(EvolutionProposal.domain, EvolutionProposal.regime)
                .where(EvolutionProposal.status.in_(("shadow_running", "awaiting_approval")))
            )).all())
            canaries = await sess.execute(
                select(PolicyVersion.domain, PolicyVersion.regime, PolicyVersion.metrics_json)
                .where(PolicyVersion.status == "canary")
            )
            # 证据不足的过期灰度仍生效并继续巡检，但不再无限阻止恢复或替代提案。
            pending.update((domain, reg) for domain, reg, metrics in canaries
                           if json.loads(metrics or "{}").get("watchdog_outcome") != "needs_review")
        dom_cause = (timing_gate.get("dominant_root_cause") or {}).get("code")
        postmortem_banner = (
            f"\n\n---\n**深度因果与反滞后校验**：{timing_gate['headline']}（滞后风险分 "
            f"{(timing_gate.get('lag_assessment') or {}).get('lag_risk_score', 0)}/100）"
        )

        # --- 轨道 A：基于深度错因的靶向局部寻优（对症修改，严禁盲目乱改） ---
        strat_pol = self._policy.get_policy("intraday.strategy_matrix", regime=active_regime)
        assert isinstance(strat_pol, IntradayStrategyMatrixPolicy)

        target_domain = "intraday.regime_gate" if dom_cause == "REGIME_MISMATCH" else "advisor.trade_plan"
        if (target_domain, active_regime) not in pending:
            await self._propose_stop_adjustment(
                active_regime, created_proposals, dom_cause, postmortem_banner
            )

        # 对追高/席位陷阱或通用场景：运行盘中策略矩阵反事实 OOS + 参数高原筛选
        candidate_patches: list[tuple[str, dict[str, Any], str]] = []
        if dom_cause in (None, "ENTRY_TIMING_CHASE", "REGIME_MISMATCH"):
            candidate_patches.append(
                (
                    "收紧盘中追高偏离 VWAP 门槛以压缩次日回撤",
                    {"max_dist_vwap_pct": round(max(1.8, strat_pol.max_dist_vwap_pct - 0.4), 2)},
                    "深度复盘显示追高偏离 VWAP 为核心失血点，验证收紧 `max_dist_vwap_pct` 是否改善 OOS 盈亏比。",
                )
            )
            candidate_patches.append(
                (
                    "强化尾盘 T+1 全天站稳 VWAP 过滤纯度",
                    {"tail_min_above_vwap_ratio": round(min(0.92, strat_pol.tail_min_above_vwap_ratio + 0.04), 2)},
                    "过滤全天承接不足的尾盘偷袭票，检验提高 `tail_min_above_vwap_ratio` 的样本外收益提升。",
                )
            )
        if dom_cause in (None, "LHB_SEAT_TRAP"):
            candidate_patches.append(
                (
                    "强化龙虎榜高砸盘席位惩罚权重防早盘核按钮",
                    {"lhb_dump_penalty_weight": round(min(32.0, strat_pol.lhb_dump_penalty_weight + 3.0), 1)},
                    "深度复盘显示龙虎榜砸盘/量化做T席位造成显著次日低开回撤，检验提高防砸扣分系数的样本外改善。",
                )
            )

        best_sim: dict[str, Any] | None = None
        best_tuple: tuple[str, dict[str, Any], str] | None = None
        best_delta = 0.4
        if ("intraday.strategy_matrix", active_regime) in pending:
            candidate_patches.clear()
        for title, patch, rationale in candidate_patches:
            sim = await self._replay.simulate_policy_patch(
                domain="intraday.strategy_matrix",
                regime=active_regime,
                patch=patch,
                days=60,
            )
            delta = float(sim.get("delta_risk_adjusted_score") or 0.0)
            if sim.get("gate1_passed") and sim.get("gate2_passed") and delta > best_delta:
                best_delta = delta
                best_sim = sim
                best_tuple = (title, patch, rationale)

        if best_tuple is not None and best_sim is not None:
            title, patch, rationale = best_tuple
            prop = await self.create_proposal(
                domain="intraday.strategy_matrix",
                regime=active_regime,
                patch=patch,
                title=f"[靶向数值进化] {title} ({active_regime})",
                diagnosis_md=f"{rationale}\n\n**反事实检验结论**：{best_sim.get('verdict')}" + postmortem_banner,
                trigger_source="slow_schedule",
                risk_level="medium",
                precomputed_sim=best_sim,
            )
            created_proposals.append(prop)

        # --- 轨道 B：AI 辩论 Text-Policy 反思演化（从历史 T+5 误判与高频错题自动提炼新铁律） ---
        ai_cal = health["ai_research_calibration"]
        pf_fb = health["portfolio_feedback"]
        debate_pol = self._policy.get_policy("ai.debate_policy", regime=active_regime)
        assert isinstance(debate_pol, AiDebateTextPolicy)

        new_guideline = ""
        misses = ai_cal.get("recent_bull_misses") or []
        mistakes = pf_fb.get("top_mistake_tags") or []
        drifted_seats = lhb_radar.get("drift_alerts") or []

        if (misses or mistakes or drifted_seats) and ("ai.debate_policy", active_regime) not in pending:
            rejected_notes: list[str] = []
            try:
                async with self._db.read_session() as sess:
                    rej_rows = (
                        await sess.execute(
                            select(TradeJournalEntry)
                            .where(TradeJournalEntry.mistake_tag == "AI提案驳回反馈")
                            .order_by(desc(TradeJournalEntry.id))
                            .limit(6)
                        )
                    ).scalars().all()
                    rejected_notes = [str(r.reflection or "")[:140] for r in rej_rows if r.reflection]
            except Exception:  # noqa: BLE001
                rejected_notes = []

            evo_budget = int(self._policy.daily_token_budget or 120_000)
            used_today = int(getattr(self._llm, "daily_tokens_used", getattr(self._llm, "_daily_tokens_used", 0)) or 0) if self._llm is not None else 0
            if use_llm and self._llm is not None and used_today < evo_budget:
                try:
                    llm_prompt = (
                        "你是 AlphaPulse 投研系统的【元策略反思工程师】。\n"
                        "请基于近期 AI 研报看多 T+5 回撤误判案例、交易员错题标签、龙虎榜风格漂移、人工驳回约束与当前顺指数周期，"
                        "提炼 1 条极具可执行性、可量化核验的审校铁律（纯中文 1 句话，不超过 65 字，不要序号和引号）。"
                    )
                    ctx = {
                        "regime": regime_info["regime_label"],
                        "bull_misses": misses[:4],
                        "bull_miss_pct": config.bull_miss_pct,
                        "market_misses_excluded": ai_cal["market_misses"],
                        "top_mistakes": mistakes[:3],
                        "drifted_seats": [
                            {"branch": d["branch_name"], "archetype": d["inferred_archetype"], "js": d["drift_js_divergence"]}
                            for d in drifted_seats[:3]
                        ],
                        "existing_guidelines": debate_pol.evolution_guidelines[-4:],
                        "user_rejected_constraints": rejected_notes,
                    }
                    raw_resp = await self._llm.complete_text(
                        **({"node_id": "evolution.reflection"} if isinstance(self._llm, AgentRuntime) else {}),
                        messages=[
                            {"role": "system", "content": llm_prompt},
                            {"role": "user", "content": json.dumps(ctx, ensure_ascii=False)},
                        ],
                        tier="fast",
                        temperature=0.2,
                        max_tokens=200,
                    )
                    raw_content = (
                        raw_resp.get("content", "")
                        if isinstance(raw_resp, dict)
                        else str(raw_resp or "")
                    )
                    lines = [ln.strip(" -•\"'“”") for ln in raw_content.strip().splitlines() if ln.strip()]
                    cand_line = lines[0] if lines else ""
                    if 12 <= len(cand_line) <= 120:
                        new_guideline = cand_line
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"慢环 LLM Text-Policy 提炼降级为确定性模板: {exc}")
                    new_guideline = ""

            # 100% 确定性离线兜底提炼规则
            if not new_guideline:
                if drifted_seats:
                    d0 = drifted_seats[0]
                    new_guideline = (
                        f"近期活跃席位「{d0['branch_name'][:14]}」操盘风格显著漂移（JS={d0['drift_js_divergence']:.2f}，转为{d0['inferred_archetype']}），"
                        "分析涉及该席位标的时须重新核验次日兑现抛压。"
                    )
                elif mistakes:
                    m0 = mistakes[0]
                    new_guideline = (
                        f"近期高频失血错题为【{m0['tag']}】（{m0['count']}次），在 {regime_info['regime_label']} 下多头结论必须显式核验该项风控红线。"
                    )
                elif misses:
                    new_guideline = (
                        f"近期 {ai_cal['bull_miss_count']} 例看多研报 T+5 收益不高于 {config.bull_miss_pct:g}%，"
                        "当前周期须强化量价背离与空头证伪位审计。"
                    )

        synergy_report = await self._synergy_hub.build_full_synergy_report(
            lhb_drift_count=len(drifted_seats),
            regime=active_regime,
            days=config.lookback_days,
            calibration=ai_cal,
        )
        if new_guideline and new_guideline not in debate_pol.evolution_guidelines:
            updated_rules = [*debate_pol.evolution_guidelines[-11:], new_guideline]
            # 每个策略域同轮仅出一份提案。合并有配对证据的权重建议，避免被文字准则遮蔽。
            weight_hypothesis = next(
                (h for h in synergy_report["hypotheses"] if h["domain"] == "ai.debate_policy"), {}
            )
            prop_tp = await self.create_proposal(
                domain="ai.debate_policy",
                regime=active_regime,
                patch={"evolution_guidelines": updated_rules, **weight_hypothesis.get("patch", {})},
                title=f"[认知进化] 新增多智能体辩论反思铁律 ({active_regime})",
                diagnosis_md=(
                    f"基于近期 {ai_cal['bull_miss_count']} 例研报误判、{len(mistakes)} 类高频错题与 {len(drifted_seats)} 个席位漂移告警，"
                    f"提炼新审校准则：\n\n> {new_guideline}\n\n{weight_hypothesis.get('rationale', '')}"
                ),
                trigger_source="slow_schedule",
                risk_level="low",
            )
            created_proposals.append(prop_tp)

        # --- 轨道 C（AEE v5.0）：跨模块协同假设自动提案（交割单MAE/因子IC/席位漂移/AI权重） ---
        reports, candidates = await EvolutionAnalystAgent(self._policy, self._replay, self._llm).analyze(active_regime)
        synergy_report["domain_replay"] = reports
        synergy_report["hypotheses"] = candidates + (synergy_report.get("hypotheses") or [])
        existing_domains = {p.get("domain") for p in created_proposals}
        for hyp in synergy_report.get("hypotheses") or []:
            if (hyp["domain"], hyp["regime"]) in pending:
                continue
            if hyp["domain"] in existing_domains:
                continue
            try:
                prop_syn = await self.create_proposal(
                    domain=hyp["domain"],
                    regime=hyp["regime"],
                    patch=hyp["patch"],
                    title=hyp["title"],
                    diagnosis_md=f"{hyp['rationale']}{postmortem_banner}",
                    trigger_source=f"synergy_{hyp['source_module']}",
                    risk_level=hyp.get("risk_level") or "low",
                )
                if (hyp["source_module"] == "paired_replay" and prop_syn["status"] == "awaiting_approval"
                        and self._policy.autonomy_level != "lv1_advisory"):
                    await self.decide_proposal(proposal_id=prop_syn["proposal_id"], decision="start_shadow",
                                               actor="slow_agent", shadow_days=12)
                    prop_syn["status"] = "shadow_running"
                created_proposals.append(prop_syn)
                existing_domains.add(hyp["domain"])
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"跳过跨模块协同提案 [{hyp['domain']}]: {exc}")

        # --- 轨道 D：汇总慢环结果与审计 ---
        await self._log_audit(
            actor=actor,
            action_type="slow_evolution_cycle",
            domain="ALL",
            regime=active_regime,
            summary=(
                f"慢环深度进化完成（{regime_info['regime_label']} · 主导错因={dom_cause or '综合'}）："
                f"生成策略提案 {len(created_proposals)} 条 · 席位漂移 {len(drifted_seats)} 个 · 新晋黑马 {len(lhb_suggestions)} 个"
            ),
            metadata={"proposals": [p.get("proposal_id") for p in created_proposals], "verdict": timing_gate["verdict"]},
        )

        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "evolved": True,
            "deferred_reason": None,
            "timing_gate": timing_gate,
            "regime": regime_info,
            "health_score": health["health_score"],
            "created_proposals": created_proposals,
            "lhb_drift_count": len(drifted_seats),
            "lhb_darkhorse_suggestions": lhb_suggestions,
            "synergy_report": synergy_report,
        }

    async def _propose_stop_adjustment(
        self, active_regime, created_proposals: list[dict[str, Any]], dom_cause, postmortem_banner
    ) -> None:
        if dom_cause == "STOP_LOSS_WHIPSAW":
            # 止损过窄洗盘打损 → 靶向放宽 advisor.trade_plan 止损缓冲（绝不误杀买点策略）
            adv_pol = self._policy.get_policy("advisor.trade_plan", regime=active_regime)
            assert isinstance(adv_pol, TradeAdvisorPolicy)
            new_sl = round(max(-8.5, adv_pol.default_stop_loss_pct - 0.8), 1)
            if abs(new_sl - adv_pol.default_stop_loss_pct) >= 0.3:
                prop_sl = await self.create_proposal(
                    domain="advisor.trade_plan",
                    regime=active_regime,
                    patch={"default_stop_loss_pct": new_sl},
                    title=f"[靶向进化] 适度放宽硬止损缓冲减少洗盘误出局 ({active_regime})",
                    diagnosis_md=(
                        f"深度复盘归因显示近期主导偏差为「止损过窄/洗盘打损后反包」，买点方向本身有效；"
                        f"建议将默认结构止损上限由 {adv_pol.default_stop_loss_pct}% 温和调整至 {new_sl}%，并进入影子观察验证。"
                        + postmortem_banner
                    ),
                    trigger_source="slow_schedule",
                    risk_level="medium",
                )
                if prop_sl.get("status") != "rejected":
                    created_proposals.append(prop_sl)
        elif dom_cause == "EXIT_OR_FADE_MISS":
            # 冲高未兑现 / 卖点滞后 → 靶向优化移动止盈触发与回撤线（绝不降权优质买点）
            adv_pol = self._policy.get_policy("advisor.trade_plan", regime=active_regime)
            assert isinstance(adv_pol, TradeAdvisorPolicy)
            new_trig = round(max(4.5, adv_pol.trailing_trigger_pct - 1.2), 1)
            if abs(new_trig - adv_pol.trailing_trigger_pct) >= 0.5:
                prop_ex = await self.create_proposal(
                    domain="advisor.trade_plan",
                    regime=active_regime,
                    patch={"trailing_trigger_pct": new_trig},
                    title=f"[靶向进化] 下移移动止盈启动门槛防冲高回落 ({active_regime})",
                    diagnosis_md=(
                        f"深度复盘归因显示近期主导偏差为「买点冲高后未及时兑现转亏」，买点本身具备正 MFE；"
                        f"建议将移动止盈触发线由 {adv_pol.trailing_trigger_pct}% 优化至 {new_trig}% 保护浮盈。"
                        + postmortem_banner
                    ),
                    trigger_source="slow_schedule",
                    risk_level="low",
                )
                if prop_ex.get("status") != "rejected":
                    created_proposals.append(prop_ex)
        elif dom_cause == "REGIME_MISMATCH":
            # 周期错配 → 靶向收紧当前周期槽的盘中总闸门进攻门槛（不污染 ALL 全局基准）
            gate_pol = self._policy.get_policy("intraday.regime_gate", regime=active_regime)
            assert isinstance(gate_pol, IntradayRegimeGatePolicy)
            new_off = round(min(72.0, gate_pol.offensive_score_min + 3.0), 1)
            if abs(new_off - gate_pol.offensive_score_min) >= 1.0:
                prop_g = await self.create_proposal(
                    domain="intraday.regime_gate",
                    regime=active_regime,
                    patch={"offensive_score_min": new_off},
                    title=f"[靶向进化] 收紧 {active_regime} 周期总闸门进攻许可线",
                    diagnosis_md=(
                        f"深度复盘归因显示近期主导偏差为「顺指数周期错配/逆周期开仓」；"
                        f"建议仅针对 {active_regime} 周期槽将进攻门槛由 {gate_pol.offensive_score_min} 提高至 {new_off}。"
                        + postmortem_banner
                    ),
                    trigger_source="slow_schedule",
                    risk_level="low",
                )
                if prop_g.get("status") != "rejected":
                    created_proposals.append(prop_g)
