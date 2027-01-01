"""自进化的条件写入。处理进度、提案和生效版本使用调用方的同一事务。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.policy_models import HOLDING_T0_STRATEGY
from app.core.returns import valid_return
from app.storage.models import (
    DecisionSignalRecord,
    EvolutionAuditEvent,
    EvolutionProposal,
    IntradaySignalLog,
    SystemSetting,
)


def intraday_decision(signal: IntradaySignalLog, context: dict[str, Any]) -> DecisionSignalRecord:
    """首笔信号和旧日志补录统一固化触发上下文，不使用收盘后才知道的周期。"""
    now = datetime.now(UTC)
    settled = (signal.t1_calculation_version or 0) >= 1 and valid_return(signal.t1_close_ret_pct)
    snapshot = {
        "dist_vwap_pct": round(float(signal.dist_vwap_pct or 0.0), 2),
        "vwap": round(float(signal.vwap or 0.0), 3),
        "entry_zone": signal.entry_zone,
        "stop_rule": signal.stop_rule,
        "gate_score": context.get("gate_score"),
        "lhb_p_dump": context.get("lhb_p_dump"),
        "lhb_p_lock": context.get("lhb_p_lock"),
    }
    return DecisionSignalRecord(
        decision_id=f"intraday:{signal.signal_id}",
        trade_date=signal.trade_date, triggered_at=signal.triggered_at or "",
        source_engine="intraday_strategy", strategy_code=signal.strategy_id,
        strategy_name=signal.strategy_name or signal.strategy_id,
        symbol=signal.symbol, name=signal.name or "", theme=signal.theme or "",
        direction="t0" if signal.strategy_id == HOLDING_T0_STRATEGY else "buy",
        verdict_label=f"{signal.strategy_name}{(' · ' + signal.sub_tag) if signal.sub_tag else ''}"[:120],
        confidence_score=round(float(signal.confidence_score), 1),
        ref_price=round(float(signal.trigger_price), 3),
        stop_loss_price=float(signal.stop_loss_price) if signal.stop_loss_price else None,
        regime_at_trigger=context.get("regime") or "ALL",
        policy_version_id=context.get("version_id") or "",
        reasons_json=signal.reasons_json or "[]",
        context_snapshot_json=json.dumps(snapshot, ensure_ascii=False),
        ret_t1_open=signal.t1_open_ret_pct if settled and valid_return(signal.t1_open_ret_pct) else None,
        ret_t1_high=signal.t1_high_ret_pct if settled and valid_return(signal.t1_high_ret_pct) else None,
        ret_t1_close=signal.t1_close_ret_pct if settled else None,
        outcome_status="pending", created_at=signal.created_at or now, updated_at=now,
    )


class EvolutionConflict(ValueError):
    """版本或提案已被另一请求更新，调用方须丢弃过期结论。"""


async def load_fast_progress(session: AsyncSession, regime: str) -> dict[str, str]:
    """兼容早期只在巡检结束时写入审计的进度，升级后逐策略取已提交的最晚触发日。"""
    metadata = await session.scalar(
        select(EvolutionAuditEvent.metadata_json)
        .where(EvolutionAuditEvent.action_type == "fast_adaptation_cycle", EvolutionAuditEvent.regime == regime)
        .order_by(EvolutionAuditEvent.id.desc()).limit(1)
    )
    progress = json.loads(metadata or "{}").get("processed_through", {})
    prefix = f"evo.fast:{regime}:"
    rows = await session.execute(
        select(SystemSetting.key, SystemSetting.value).where(SystemSetting.key.startswith(prefix, autoescape=True))
    )
    for key, day in rows:
        sid = key.removeprefix(prefix)
        progress[sid] = max(day, progress.get(sid, ""))
    return progress


async def advance_fast_progress(session: AsyncSession, regime: str, samples: dict[str, str] | None) -> None:
    if not samples:
        return
    # 同日竞争只允许一次成功；有任一策略已处理时，整批变更随事务回滚。
    insert = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(SystemSetting).values([
        {"key": f"evo.fast:{regime}:{sid}", "value": day, "updated_at": datetime.now(UTC)}
        for sid, day in sorted(samples.items())
    ])
    statement = statement.on_conflict_do_update(
        index_elements=[SystemSetting.key],
        set_={"value": statement.excluded.value, "updated_at": statement.excluded.updated_at},
        where=SystemSetting.value < statement.excluded.value,
    )
    keys = (await session.scalars(statement.returning(SystemSetting.key))).all()
    if len(keys) != len(samples):
        raise EvolutionConflict("兑现样本已经处理，请刷新后重试")


async def update_pending_proposal(session: AsyncSession, proposal: EvolutionProposal, **values: Any) -> None:
    """影子评估可能跨越人工审批，按计算开始时的状态与更新时间校验。"""
    if proposal.status not in ("awaiting_approval", "shadow_running"):
        raise EvolutionConflict("提案已处理，不能重复审批或驳回")
    result = await session.execute(
        update(EvolutionProposal)
        .where(
            EvolutionProposal.proposal_id == proposal.proposal_id,
            EvolutionProposal.status == proposal.status,
            EvolutionProposal.updated_at == proposal.updated_at,
            EvolutionProposal.activated_version_id.is_(None),
        )
        .values(**values, updated_at=datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise EvolutionConflict("提案状态已变更，请刷新后重试")


async def sync_version_proposal(session: AsyncSession, version_id: str, status: str) -> None:
    """已发布提案仅跟随其绑定版本归档、回滚或转正。"""
    await session.execute(
        update(EvolutionProposal)
        .where(EvolutionProposal.activated_version_id == version_id)
        .values(status=status, updated_at=datetime.now(UTC))
    )
