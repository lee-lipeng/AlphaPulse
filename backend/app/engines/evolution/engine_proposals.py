from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import desc, func, select

from app.core.calendar import CN_TZ
from app.core.event_bus import DomainEvent
from app.core.evolution_config import MIN_PAIRED_DAYS, PAIRED_CANARY_DAYS
from app.core.policy_registry import (
    POLICY_SCHEMAS,
    REGIME_LABELS,
)
from app.storage.evolution_state import (
    EvolutionConflict,
    advance_fast_progress,
    update_pending_proposal,
)
from app.storage.models import (
    EvolutionAuditEvent,
    EvolutionProposal,
    PolicyVersion,
    TradeJournalEntry,
)

from .engine_common import _fmt_cn_dt


class EvolutionEngineProposalsMixin:
    # =========================================================================
    # 5. 提案创建、审批、Shadow 启动与驳回反写反思记忆
    # =========================================================================
    async def create_proposal(
        self,
        *,
        domain: str,
        regime: str,
        patch: dict[str, Any],
        title: str,
        diagnosis_md: str,
        trigger_source: str = "manual",
        risk_level: Literal["low", "medium", "high"] = "medium",
        allow_large_step: bool = False,
        precomputed_sim: dict[str, Any] | None = None,
        processed_samples: dict[str, str] | None = None,
        expected_version_id: str | None = None,
    ) -> dict[str, Any]:
        """统一创建进化提案：强制先执行 Gate 1 红线审计 + Gate 2 沙箱盲测，落 SQLite 持久化。"""
        if domain not in POLICY_SCHEMAS:
            raise ValueError(f"未知策略域: {domain}")
        reg = str(regime or self._policy.current_regime or "ALL").strip().upper()
        sim = precomputed_sim or await self._replay.simulate_policy_patch(
            domain=domain,
            regime=reg,
            patch=patch,
            days=90 if trigger_source == "synergy_paired_replay" else 60,
            allow_large_step=allow_large_step,
        )

        prop_id = f"prop_{datetime.now(CN_TZ).strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
        tier = str(POLICY_SCHEMAS[domain]["tier"])
        g1_ok = bool(sim.get("gate1_passed"))
        g2_ok = bool(sim.get("gate2_passed"))
        # 所有域的回放证据只对产生它的基准版本有效。
        current = self._policy.get_policy_meta(domain, reg)["version_id"]
        baseline = sim.get("baseline_version") or current
        if current != baseline or (expected_version_id is not None and expected_version_id != baseline):
            raise EvolutionConflict("生效版本已变更，请基于最新参数重新提案")

        if not g1_ok or not g2_ok:
            status = "rejected"
        else:
            status = "awaiting_approval"

        now_utc = datetime.now(UTC)
        async with self._db.session() as sess:
            await advance_fast_progress(sess, reg, processed_samples)
            sess.add(
                EvolutionProposal(
                    proposal_id=prop_id,
                    trigger_source=trigger_source,
                    domain=domain,
                    regime=reg,
                    tier=tier,
                    risk_level=risk_level,
                    title=title[:200],
                    diagnosis_md=diagnosis_md,
                    candidate_patch_json=json.dumps(patch, ensure_ascii=False),
                    guardrail_report_json=json.dumps(
                        {
                            "gate1_passed": g1_ok,
                            "proposal_base_version": baseline,
                            "violations": sim.get("violations") or [],
                            "diff": sim.get("diff") or {},
                        },
                        ensure_ascii=False,
                    ),
                    backtest_evidence_json=json.dumps(sim, ensure_ascii=False, default=str),
                    shadow_metrics_json="{}",
                    status=status,
                    shadow_target_days=MIN_PAIRED_DAYS if sim.get("paired_shadow_required") or domain == "lhb.seat_dynamics" else 5,
                    created_at=now_utc,
                    updated_at=now_utc,
                )
            )

        await self._log_audit(
            actor=trigger_source,
            action_type="proposal_created",
            domain=domain,
            regime=reg,
            proposal_id=prop_id,
            summary=f"创建进化提案 [{prop_id}] ({status})：{title[:160]}",
            metadata={"gate1_passed": g1_ok, "gate2_passed": g2_ok},
        )

        if self._event_bus is not None:
            await self._event_bus.publish(
                DomainEvent(
                    topic="evolution.proposal_created",
                    payload={
                        "proposal_id": prop_id,
                        "domain": domain,
                        "regime": reg,
                        "status": status,
                        "title": title,
                    },
                    source="evolution_engine",
                )
            )

        return {
            "proposal_id": prop_id,
            "domain": domain,
            "domain_label": POLICY_SCHEMAS[domain]["label"],
            "regime": reg,
            "regime_label": REGIME_LABELS.get(reg, reg),
            "tier": tier,
            "risk_level": risk_level,
            "title": title,
            "diagnosis_md": diagnosis_md,
            "status": status,
            "diff": sim.get("diff") or {},
            "simulation": sim,
        }

    async def decide_proposal(
        self,
        *,
        proposal_id: str,
        decision: Literal["approve", "start_shadow", "reject"],
        feedback: str = "",
        actor: str = "user",
        shadow_days: int = 5,
    ) -> dict[str, Any]:
        """用户或治理流程对提案执行审批、送入 Shadow 影子赛马或驳回（含驳回理由写入反思记忆）。"""
        async with self._db.read_session() as sess:
            prop = await sess.get(EvolutionProposal, proposal_id)
        if prop is None:
            raise ValueError(f"未找到进化提案: {proposal_id}")

        patch = json.loads(prop.candidate_patch_json or "{}")
        guardrail = json.loads(prop.guardrail_report_json or "{}")
        if prop.status not in ("awaiting_approval", "shadow_running") or prop.activated_version_id:
            raise EvolutionConflict("提案已处理，不能重复审批或驳回")
        if decision == "start_shadow" and prop.status != "awaiting_approval":
            raise EvolutionConflict("提案已启动影子观察，请勿重复启动")
        if decision in ("approve", "start_shadow") and not guardrail.get("gate1_passed", False):
            raise ValueError("该提案未通过 Gate 1 L0 安全红线审计，禁止批准或启动 Shadow")
        evidence = json.loads(prop.backtest_evidence_json or "{}")
        baseline = guardrail.get("proposal_base_version") or evidence.get("baseline_version")
        if decision in ("approve", "start_shadow"):
            if self._policy.get_policy_meta(prop.domain, prop.regime)["version_id"] != baseline:
                raise EvolutionConflict("生效版本已变更，请基于最新参数重新提案")

        activated_version: dict[str, Any] | None = None
        new_status = prop.status

        paired = bool(evidence.get("paired_shadow_required"))
        if decision == "approve":
            if paired:
                shadow = json.loads(prop.shadow_metrics_json or "{}")
                validation = shadow.get("evidence") or {}
                if prop.status != "awaiting_approval" or not validation.get("evidence_passed"):
                    raise ValueError("需要完成独立影子观察并通过样本外验证后才能批准")
                current = self._policy.get_policy_meta(prop.domain, prop.regime)["version_id"]
                if validation.get("baseline_version") != current:
                    raise ValueError("生效版本已变更，请重新启动影子观察")

        if decision == "start_shadow":
            new_status = "shadow_running"
            start_d = datetime.now(CN_TZ).date().isoformat()
            minimum = MIN_PAIRED_DAYS if paired or prop.domain == "lhb.seat_dynamics" else 2
            shadow_days = max(minimum, min(20, int(shadow_days)))
            async with self._db.session() as sess:
                await update_pending_proposal(
                    sess, prop, status=new_status, shadow_metrics_json="{}", shadow_start_date=start_d,
                    shadow_target_days=shadow_days, user_feedback=feedback[:400],
                )
            await self._log_audit(
                actor=actor,
                action_type="proposal_shadow_started",
                domain=prop.domain,
                regime=prop.regime,
                proposal_id=proposal_id,
                summary=f"提案 [{proposal_id}] 启动 {shadow_days} 日 Shadow 双轨影子赛马",
            )
        elif decision == "approve":
            activated_version = await self._policy.activate_patch(
                domain=prop.domain,
                regime=prop.regime,
                patch=patch,
                actor=actor,
                reason=f"审批生效 [{proposal_id}]：{prop.title}" + (f" ({feedback})" if feedback else ""),
                proposal_id=proposal_id,
                metrics=evidence,
                canary_days=PAIRED_CANARY_DAYS if paired else 5,
                proposal_revision=prop.updated_at,
                feedback=feedback,
                allow_large_step=(actor == "user"),
                expected_version_id=baseline,
            )
            new_status = "canary_active"
        elif decision == "reject":
            new_status = "rejected"
            async with self._db.session() as sess:
                await update_pending_proposal(sess, prop, status=new_status, user_feedback=feedback[:400])
                # 将用户的驳回原因反写进个人反思日志库，防止 AI 重复犯错
                if actor == "user" and feedback.strip():
                    sess.add(
                        TradeJournalEntry(
                            trade_date=datetime.now(CN_TZ).date().isoformat(),
                            symbol="",
                            name=f"策略治理[{prop.domain}]",
                            direction="observe",
                            mistake_tag="AI提案驳回反馈",
                            pnl_pct=None,
                            reflection=f"驳回提案「{prop.title}」({prop.regime})：{feedback.strip()[:260]}",
                            next_plan="后续慢环进化与辩论应遵守此人工治理约束",
                        )
                    )
            await self._log_audit(
                actor=actor,
                action_type="proposal_rejected",
                domain=prop.domain,
                regime=prop.regime,
                proposal_id=proposal_id,
                summary=f"驳回提案 [{proposal_id}]：{feedback[:180] or '人工否决'}",
            )

        return {
            "proposal_id": proposal_id,
            "status": new_status,
            "activated_version": activated_version,
            "feedback": feedback,
        }

    async def list_proposals(self, *, status: str | None = None, limit: int = 40, page: int = 1) -> list[dict[str, Any]]:
        """列出进化提案全生命周期清单。"""
        async with self._db.read_session() as sess:
            stmt = (
                select(EvolutionProposal, PolicyVersion.metrics_json)
                .outerjoin(PolicyVersion, PolicyVersion.version_id == EvolutionProposal.activated_version_id)
                .order_by(desc(EvolutionProposal.created_at), desc(EvolutionProposal.proposal_id))
                .offset((page - 1) * limit).limit(max(1, min(limit, 100)))
            )
            if status and status != "all":
                stmt = stmt.where(EvolutionProposal.status == status)
            rows = (await sess.execute(stmt)).all()
        proposals = []
        for r, raw in rows:
            metrics = json.loads(raw or "{}")
            proposals.append({
                "proposal_id": r.proposal_id,
                "trigger_source": r.trigger_source,
                "domain": r.domain,
                "domain_label": (POLICY_SCHEMAS.get(r.domain) or {}).get("label", r.domain),
                "regime": r.regime,
                "regime_label": REGIME_LABELS.get(r.regime, r.regime),
                "tier": r.tier,
                "risk_level": r.risk_level,
                "title": r.title,
                "diagnosis_md": r.diagnosis_md,
                "candidate_patch": json.loads(r.candidate_patch_json or "{}"),
                "guardrail_report": json.loads(r.guardrail_report_json or "{}"),
                "backtest_evidence": json.loads(r.backtest_evidence_json or "{}"),
                "shadow_metrics": json.loads(r.shadow_metrics_json or "{}"),
                "status": r.status,
                "shadow_start_date": r.shadow_start_date,
                "shadow_target_days": r.shadow_target_days,
                "activated_version_id": r.activated_version_id,
                "watchdog_outcome": metrics.get("watchdog_outcome"),
                "watchdog_reason": metrics.get("watchdog_reason"),
                "user_feedback": r.user_feedback,
                "created_at": _fmt_cn_dt(r.created_at),
                "updated_at": _fmt_cn_dt(r.updated_at),
            })
        return proposals

    async def list_audit_events(self, limit: int = 50, page: int = 1) -> list[dict[str, Any]]:
        """列出近期自进化审计日志流。"""
        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(
                    select(EvolutionAuditEvent)
                    .order_by(desc(EvolutionAuditEvent.created_at), desc(EvolutionAuditEvent.id)).offset((page - 1) * limit)
                    .limit(max(1, min(limit, 150)))
                )
            ).scalars().all()
        return [
            {
                "id": r.id,
                "actor": r.actor,
                "action_type": r.action_type,
                "domain": r.domain,
                "regime": r.regime,
                "from_version": r.from_version,
                "to_version": r.to_version,
                "proposal_id": r.proposal_id,
                "summary": r.summary,
                "metadata": json.loads(r.metadata_json or "{}"),
                "created_at": _fmt_cn_dt(r.created_at),
            }
            for r in rows
        ]

    async def get_evolution_overview(self) -> dict[str, Any]:
        """聚合 AI 进化控制中心首屏全景数据。"""
        regime_info = await self._regime.detect_and_sync(persist=False, include_live=True)
        days = self._policy.adaptation.lookback_days
        health = await self.get_strategy_health_attribution(days=days)
        proposals = await self.list_proposals(limit=30)
        versions = await self._policy.list_versions(limit=25)
        audits = await self.list_audit_events(limit=25)
        lhb_radar = await self._lhb.get_drift_and_darkhorse_alerts(limit=12)
        timing_gate = await self._postmortem.evaluate_evolution_timing_gate(
            days=days, regime_info=regime_info, auto_sync=True
        )
        decision_replay = await self._postmortem.list_decisions_replay(
            days=21, limit=20, auto_sync=False
        )

        # 统计不受首页历史记录条数限制，旧版本仍可能处于观察或复核中。
        async with self._db.read_session() as sess:
            counts = dict((await sess.execute(
                select(EvolutionProposal.status, func.count()).where(
                    EvolutionProposal.status.in_(("awaiting_approval", "shadow_running"))
                ).group_by(EvolutionProposal.status)
            )).all())
            canaries = (await sess.scalars(
                select(PolicyVersion.metrics_json).where(PolicyVersion.status == "canary")
            )).all()
        review_count = sum(json.loads(raw or "{}").get("watchdog_outcome") == "needs_review" for raw in canaries)

        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "governance": {
                "autonomy_level": self._policy.autonomy_level,
                "daily_token_budget": self._policy.daily_token_budget,
                "current_regime": self._policy.current_regime,
                "current_regime_label": REGIME_LABELS[self._policy.current_regime],
                "adaptation": self._policy.adaptation.model_dump(),
                "adaptation_fields": self._policy.adaptation.fields_catalog(),
            },
            "summary_counts": {
                "health_score": health["health_score"],
                "degraded_strategies": health["degraded_count"],
                "pending_proposals": counts.get("awaiting_approval", 0),
                "shadow_running": counts.get("shadow_running", 0),
                "canary_versions": len(canaries),
                "review_required_versions": review_count,
                "lhb_drift_alerts": len(lhb_radar["drift_alerts"]),
                "lhb_darkhorses": len(lhb_radar["darkhorse_branches"]),
                "profiled_lhb_branches": lhb_radar["total_profiled_branches"],
                "closed_decisions": decision_replay["summary"]["closed_records"],
                "decision_win_rate_pct": decision_replay["summary"]["win_rate_pct"],
            },
            "regime": regime_info,
            "health": health,
            "timing_gate": timing_gate,
            "decision_summary": decision_replay["summary"],
            "domains": self._policy.list_domains_catalog(),
            "proposals": proposals,
            "versions": versions,
            "audit_events": audits,
            "lhb_radar": lhb_radar,
        }
