"""AI 自进化控制中心与龙虎榜席位动力学 REST API（/api/v1/evolution）。"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import Query
from pydantic import BaseModel, Field

from app.container import get_container
from app.core.cache_keys import CacheKeys
from app.core.evolution_config import EvolutionAdaptationConfig
from app.core.policy_models import DEFAULT_INTRADAY_STRATEGY_IDS, POLICY_SCHEMAS
from app.core.policy_registry import AutonomyLevel
from app.domains import changes
from app.domains.fields import EVOLUTION_COLUMNS
from app.operations import QueryRouter
from app.operations.scope import assistant_job
from app.schemas import evolution as responses

router = QueryRouter(prefix="/evolution", tags=["AI自进化与席位动力学"])
# 策略参数名来自业务模型，新增参数在目录、试算、提案与回放中共享同一口径。
POLICY_COLUMNS = EVOLUTION_COLUMNS | frozenset(EvolutionAdaptationConfig.model_fields) | frozenset(DEFAULT_INTRADAY_STRATEGY_IDS) | frozenset(
    key for entry in POLICY_SCHEMAS.values() for key, field in entry["model"].model_fields.items()
    if not (isinstance(field.json_schema_extra, dict) and field.json_schema_extra.get("private"))
)


class GovernanceUpdateRequest(BaseModel):
    """全局自治等级与治理设置更新请求。"""

    autonomy_level: AutonomyLevel | None = None
    daily_token_budget: int | None = Field(default=None, ge=10_000, le=2_000_000)
    current_regime: str | None = None
    adaptation: dict[str, Any] | None = Field(None, description="仅传需要更改的盘中修正和快慢环反馈参数")


class PolicySimulateRequest(BaseModel):
    """策略补丁沙箱反事实盲测请求。"""

    regime: str = Field(default="ALL")
    patch: dict[str, Any] = Field(default_factory=dict)
    days: int = Field(default=60, ge=15, le=240)
    allow_large_step: bool = Field(default=False)


class ProposalCreateRequest(BaseModel):
    """手动或交互发起策略进化提案请求。"""

    domain: str = Field(..., min_length=1, max_length=64)
    regime: str = Field(default="ALL", max_length=32)
    patch: dict[str, Any] = Field(default_factory=dict)
    title: str = Field(..., min_length=2, max_length=200)
    diagnosis_md: str = Field(default="", max_length=4000)
    risk_level: Literal["low", "medium", "high"] = Field(default="medium")
    allow_large_step: bool = Field(default=False)


class ProposalDecisionRequest(BaseModel):
    """进化提案审批/启动影子赛马/驳回决策请求。"""

    decision: Literal["approve", "start_shadow", "reject"]
    feedback: str = Field(default="", max_length=400)
    shadow_days: int = Field(default=5, ge=2, le=20)


class PolicyRollbackRequest(BaseModel):
    """策略域版本一键回滚请求。"""

    regime: str = Field(default="ALL", max_length=32)
    target_version_id: str | None = Field(default=None, max_length=64)
    reason: str = Field(default="用户手动一键回滚", max_length=300)


class SlowCycleRequest(BaseModel):
    """慢环深度进化执行请求。"""

    use_llm: bool = Field(default=True)
    force: bool = Field(default=False, description="是否忽略时机门控强制执行靶向寻优（默认 False 严守防滞后门控）")


class DecisionSyncRequest(BaseModel):
    """推荐买卖点台账同步与走势回填请求。"""

    days: int = Field(default=45, ge=7, le=180)


class LhbSyncRebuildRequest(BaseModel):
    """龙虎榜全量同步与五态席位动力学重算请求。"""

    trade_date: date | None = None
    hydrate_history_days: int = Field(default=0, ge=0, le=5)


@router.query(
    "/overview",
    columns=POLICY_COLUMNS,
    response_model=responses.GetEvolutionOverviewResponse,
    response_model_exclude_unset=True,
)
async def get_evolution_overview() -> dict[str, Any]:
    """获取 AI 进化中心首屏全景（周期感知、策略健康矩阵、策略域参数、提案收件箱、版本与席位雷达）。"""
    c = get_container()
    return await c.evolution_engine.get_evolution_overview()


@router.query(
    "/regime",
    columns=POLICY_COLUMNS,
    response_model=responses.GetMarketCycleRegimeResponse,
    response_model_exclude_unset=True,
)
async def get_market_cycle_regime(persist: bool = Query(False)) -> dict[str, Any]:
    """实时评估当前顺指数大周期 Regime 与顺周期决策建议。"""
    c = get_container()
    return await c.regime_detector.detect_and_sync(persist=persist, include_live=True)


@router.query(
    "/health",
    columns=POLICY_COLUMNS,
    response_model=responses.GetStrategyHealthResponse,
    response_model_exclude_unset=True,
)
async def get_strategy_health(days: int | None = Query(None, ge=7, le=180)) -> dict[str, Any]:
    """获取盘中七大策略 T+1 实盘胜率归因、AI 研报校准与个人账本错题反馈。"""
    c = get_container()
    return await c.evolution_engine.get_strategy_health_attribution(days=days)


@router.query(
    "/policies",
    columns=POLICY_COLUMNS,
    response_model=responses.ListPolicyDomainsResponse,
    response_model_exclude_unset=True,
)
async def list_policy_domains(regime: str | None = Query(None)) -> dict[str, Any]:
    """返回全部已注册策略域的 L0 护栏上下界与当前生效参数。"""
    c = get_container()
    reg = regime or c.policy_registry.current_regime
    return {
        "regime": reg,
        "autonomy_level": c.policy_registry.autonomy_level,
        "items": c.policy_registry.list_domains_catalog(regime=reg),
    }


@router.job(
    "/policies/{domain}/simulate",
    preview=changes.policy_job,
    budget=lambda req: not req.allow_large_step,
    invalidates=["operation-jobs"],
    columns=POLICY_COLUMNS,
    response_model=responses.SimulatePolicyPatchResponse,
    response_model_exclude_unset=True,
)
async def simulate_policy_patch(domain: str, req: PolicySimulateRequest) -> dict[str, Any]:
    """对指定策略域补丁执行 Gate 1 L0 护栏 + Gate 2 反事实重放与参数高原检定。"""
    c = get_container()
    return await c.replay_evaluator.simulate_policy_patch(
        domain=domain,
        regime=req.regime,
        patch=req.patch,
        days=req.days,
        allow_large_step=req.allow_large_step,
    )


@router.post("/policies/{domain}/rollback", response_model=responses.RollbackPolicyDomainResponse, response_model_exclude_unset=True)
async def rollback_policy_domain(domain: str, req: PolicyRollbackRequest) -> dict[str, Any]:
    """将指定策略域在指定周期下秒级回滚至历史版本或默认基线。"""
    c = get_container()
    return await c.policy_registry.rollback_to_version(
        domain=domain,
        regime=req.regime,
        target_version_id=req.target_version_id,
        actor="user",
        reason=req.reason,
    )


@router.query(
    "/proposals",
    columns=POLICY_COLUMNS,
    response_model=responses.ListEvolutionProposalsResponse,
    response_model_exclude_unset=True,
)
async def list_evolution_proposals(
    status: str | None = Query(None),
    limit: int = Query(40, ge=1, le=100),
    page: int = Query(1, ge=1),
) -> dict[str, Any]:
    """查询进化提案列表。"""
    c = get_container()
    items = await c.evolution_engine.list_proposals(status=status, limit=limit, page=page)
    return {"count": len(items), "items": items}


@router.job(
    "/proposals",
    preview=changes.policy_job,
    budget=lambda req: not req.allow_large_step,
    invalidates=["evolution-policy-domains", "evolution-overview"],
    columns=POLICY_COLUMNS,
    response_model=responses.CreateEvolutionProposalResponse,
    response_model_exclude_unset=True,
)
async def create_evolution_proposal(req: ProposalCreateRequest) -> dict[str, Any]:
    """发起新的策略进化提案（自动经过 Gate 1 与 Gate 2 校验）。"""
    c = get_container()
    return await c.evolution_engine.create_proposal(
        domain=req.domain,
        regime=req.regime,
        patch=req.patch,
        title=req.title,
        diagnosis_md=req.diagnosis_md,
        trigger_source="assistant" if assistant_job.get() else "manual",
        risk_level=req.risk_level,
        allow_large_step=req.allow_large_step,
    )


@router.post("/proposals/{proposal_id}/decision", response_model=responses.DecideEvolutionProposalResponse, response_model_exclude_unset=True)
async def decide_evolution_proposal(
    proposal_id: str, req: ProposalDecisionRequest
) -> dict[str, Any]:
    """对进化提案执行批准生效、启动 Shadow 双轨影子赛马或驳回。"""
    c = get_container()
    return await c.evolution_engine.decide_proposal(
        proposal_id=proposal_id,
        decision=req.decision,
        feedback=req.feedback,
        actor="user",
        shadow_days=req.shadow_days,
    )


@router.query(
    "/proposals/{proposal_id}/shadow-logs",
    response_model=responses.ListProposalShadowLogsResponse,
    response_model_exclude_unset=True,
)
async def list_proposal_shadow_logs(
    proposal_id: str,
    limit: int = Query(120, ge=10, le=300),
    page: int = Query(1, ge=1, le=1000000),
    page_size: int | None = Query(None, ge=1, le=300),
) -> dict[str, Any]:
    """查询指定提案影子赛马期间 Champion vs Shadow 逐票信号对比明细账本。"""
    from sqlalchemy import desc, func, select

    from app.storage.models import ShadowEvaluationLog
    c = get_container()
    async with c.db.read_session() as sess:
        size = page_size or limit
        total = await sess.scalar(select(func.count()).select_from(ShadowEvaluationLog).where(
            ShadowEvaluationLog.proposal_id == proposal_id
        )) or 0
        rows = (
            await sess.execute(
                select(ShadowEvaluationLog)
                .where(ShadowEvaluationLog.proposal_id == proposal_id)
                .order_by(desc(ShadowEvaluationLog.trade_date), desc(ShadowEvaluationLog.id))
                .offset((page - 1) * size).limit(size)
            )
        ).scalars().all()
    items = [
        {
            "id": r.id,
            "trade_date": r.trade_date,
            "track": r.track,
            "strategy_id": r.strategy_id,
            "symbol": r.symbol,
            "name": r.name,
            "trigger_price": r.trigger_price,
            "confidence_score": r.confidence_score,
            "t1_open_ret_pct": r.t1_open_ret_pct,
            "t1_high_ret_pct": r.t1_high_ret_pct,
            "t1_close_ret_pct": r.t1_close_ret_pct,
        }
        for r in rows
    ]
    champ_items = [x for x in items if x["track"] == "champion"]
    shad_items = [x for x in items if x["track"] == "shadow"]
    return {
        "proposal_id": proposal_id,
        "count": len(items),
        "pagination": {"page": page, "page_size": size, "total": total, "has_more": page * size < total},
        "champion_count": len(champ_items),
        "shadow_count": len(shad_items),
        "items": items,
    }


@router.query(
    "/versions",
    response_model=responses.ListPolicyVersionsResponse,
    response_model_exclude_unset=True,
)
async def list_policy_versions(
    domain: str | None = Query(None),
    regime: str | None = Query(None),
    limit: int = Query(40, ge=1, le=100),
    page: int = Query(1, ge=1),
) -> dict[str, Any]:
    """返回策略版本不可变演进树（Git-like Timeline）。"""
    c = get_container()
    items = await c.policy_registry.list_versions(domain=domain, regime=regime, limit=limit, page=page)
    return {"count": len(items), "items": items}


@router.query(
    "/audit",
    columns=POLICY_COLUMNS,
    response_model=responses.ListEvolutionAuditResponse,
    response_model_exclude_unset=True,
)
async def list_evolution_audit(limit: int = Query(50, ge=1, le=150), page: int = Query(1, ge=1)) -> dict[str, Any]:
    """查询自进化系统全链路审计日志。"""
    c = get_container()
    items = await c.evolution_engine.list_audit_events(limit=limit, page=page)
    return {"count": len(items), "items": items}


@router.put("/governance", response_model=responses.UpdateGovernanceSettingsResponse, response_model_exclude_unset=True)
async def update_governance_settings(req: GovernanceUpdateRequest) -> dict[str, Any]:
    """更新自治等级、当前周期、Token 预算或自适应参数。"""
    c = get_container()
    res = await c.policy_registry.set_governance_settings(
        autonomy_level=req.autonomy_level,
        daily_token_budget=req.daily_token_budget,
        current_regime=req.current_regime,
        adaptation=req.adaptation,
    )
    if req.adaptation or req.current_regime is not None or req.autonomy_level is not None:
        await CacheKeys.invalidate_policy_domains(c.cache)
    await c.evolution_engine._log_audit(
        actor="user",
        action_type="governance_updated",
        domain="ALL",
        regime=res["current_regime"],
        summary=(f"更新自进化治理设置：自治等级={res['autonomy_level']} · Token预算={res['daily_token_budget']}"
                 + (f" · 调整 {len(req.adaptation)} 项自适应参数" if req.adaptation else "")),
        metadata=res,
    )
    return res


@router.post("/cycles/fast", response_model=responses.TriggerFastAdaptationCycleResponse, response_model_exclude_unset=True)
async def trigger_fast_adaptation_cycle() -> dict[str, Any]:
    """手动触发一次快环在线自适应（T+1 回填、周期同步、MWU 防御降权、Shadow 计分与 Watchdog 巡检）。"""
    c = get_container()
    return await c.evolution_engine.run_fast_adaptation_cycle(actor="user_manual")


@router.query(
    "/decisions",
    columns=POLICY_COLUMNS,
    response_model=responses.ListDecisionSignalsReplayResponse,
    response_model_exclude_unset=True,
)
async def list_decision_signals_replay(
    trade_date: str | None = Query(None, description="可选：限定单一复盘交易日 YYYY-MM-DD"),
    days: int = Query(21, ge=5, le=120),
    source_engine: str | None = Query(None),
    outcome_status: str | None = Query(None),
    root_cause: str | None = Query(None),
    limit: int = Query(80, ge=10, le=200),
    auto_sync: bool = Query(True),
) -> dict[str, Any]:
    """查询全系统推荐买卖点复盘台账（含触发依据、真实 T+1/T+3/T+5 走势、MFE/MAE、超额 Alpha 与深度错因归因）。"""
    c = get_container()
    return await c.postmortem_engine.list_decisions_replay(
        trade_date=trade_date,
        days=days,
        source_engine=source_engine,
        outcome_status=outcome_status,
        root_cause=root_cause,
        limit=limit,
        auto_sync=auto_sync,
    )


@router.job(
    "/decisions/sync",
    columns=POLICY_COLUMNS,
    invalidates=["evolution-decisions-replay", "evolution-timing-gate-compact"],
    response_model=responses.SyncAndBackfillDecisionsResponse,
    response_model_exclude_unset=True,
)
async def sync_and_backfill_decisions(req: DecisionSyncRequest) -> dict[str, Any]:
    """手动同步全站推荐买卖点并从 DuckDB 日线回填走势路径与 7 类深度错因。"""
    c = get_container()
    res = await c.postmortem_engine.sync_and_backfill_decisions(days=req.days, force=True)
    gate = await c.postmortem_engine.evaluate_evolution_timing_gate(days=req.days, auto_sync=False)
    return {**res, "timing_gate": gate}


@router.query(
    "/timing-gate",
    columns=POLICY_COLUMNS,
    response_model=responses.GetEvolutionTimingGateResponse,
    response_model_exclude_unset=True,
)
async def get_evolution_timing_gate(days: int | None = Query(None, ge=7, le=120)) -> dict[str, Any]:
    """获取五维进化必要度、反滞后性评估与主导错因靶向诊断。"""
    c = get_container()
    return await c.postmortem_engine.evaluate_evolution_timing_gate(
        days=days or c.policy_registry.adaptation.lookback_days, auto_sync=True
    )


@router.post("/cycles/slow", response_model=responses.TriggerSlowEvolutionCycleResponse, response_model_exclude_unset=True)
async def trigger_slow_evolution_cycle(req: SlowCycleRequest) -> dict[str, Any]:
    """手动触发一次慢环深度认知进化（先经 5 维反滞后时机门控，满足必要时机再启动靶向进化）。"""
    c = get_container()
    return await c.evolution_engine.run_slow_evolution_cycle(
        use_llm=req.use_llm, actor="user_manual", force=req.force
    )


@router.query(
    "/lhb/profiles",
    columns=POLICY_COLUMNS,
    response_model=responses.ListLhbSeatDynamicsProfilesResponse,
    response_model_exclude_unset=True,
)
async def list_lhb_seat_dynamics_profiles(
    regime: str = Query("ALL"),
    only_drifted: bool = Query(False),
    keyword: str = Query(""),
    limit: int = Query(80, ge=1, le=300),
) -> dict[str, Any]:
    """查询全市场龙虎榜活跃席位五态概率画像列表（砸盘/冲高兑现/格局锁仓/分歧加仓/高频做T）。"""
    c = get_container()
    items = await c.lhb_dynamics_engine.list_dynamic_seat_profiles(
        regime=regime, only_drifted=only_drifted, keyword=keyword, limit=limit
    )
    return {"count": len(items), "regime": regime, "items": items}


@router.query(
    "/synergy-report",
    columns=POLICY_COLUMNS,
    response_model=responses.GetEvolutionSynergyReportResponse,
    response_model_exclude_unset=True,
)
async def get_evolution_synergy_report(days: int | None = Query(None, ge=7, le=180)) -> dict[str, Any]:
    """获取 AEE v5.0 全站多模块协同观测报告（交割单行为/因子IC/席位漂移/AI辩论/催化降噪）及复合进化假设。"""
    c = get_container()
    return await c.evolution_engine.get_cross_module_synergy_report(days=days or c.policy_registry.adaptation.lookback_days)


@router.query(
    "/lhb/branch",
    columns=POLICY_COLUMNS,
    response_model=responses.GetLhbBranchDeepProfileResponse,
    response_model_exclude_unset=True,
)
async def get_lhb_branch_deep_profile(
    branch_name: str = Query(..., min_length=1),
    limit: int = Query(30, ge=5, le=80),
) -> dict[str, Any]:
    """深度穿透单个营业部的跨日战役轨迹、分周期习惯与协同/马甲图谱。"""
    c = get_container()
    return await c.lhb_dynamics_engine.get_branch_deep_profile(branch_name, limit=limit)


@router.query(
    "/lhb/forecast/{symbol}",
    columns=POLICY_COLUMNS,
    response_model=responses.GetStockLhbForecastResponse,
    response_model_exclude_unset=True,
)
async def get_stock_lhb_forecast(
    symbol: str,
    trade_date: str | None = Query(None),
    regime: str | None = Query(None),
) -> dict[str, Any]:
    """获取单只个股龙虎榜多席位次日五态行为博弈预测与具名反制剧本。"""
    c = get_container()
    return await c.lhb_dynamics_engine.forecast_stock_next_day(
        symbol, trade_date=trade_date, regime=regime
    )


@router.query(
    "/lhb/radar",
    columns=POLICY_COLUMNS,
    response_model=responses.GetLhbDriftRadarResponse,
    response_model_exclude_unset=True,
)
async def get_lhb_drift_radar(limit: int = Query(20, ge=1, le=50)) -> dict[str, Any]:
    """获取全市场席位风格漂移告警、新晋高胜率黑马席位与协同/毒药图谱高亮。"""
    c = get_container()
    return await c.lhb_dynamics_engine.get_drift_and_darkhorse_alerts(limit=limit)


@router.job(
    "/lhb/sync-rebuild",
    columns=POLICY_COLUMNS,
    invalidates=["evolution-lhb-profiles", "evolution-lhb-branch", "evolution-overview"],
    response_model=responses.SyncAndRebuildLhbDynamicsResponse,
    response_model_exclude_unset=True,
)
async def sync_and_rebuild_lhb_dynamics(req: LhbSyncRebuildRequest) -> dict[str, Any]:
    """一键同步全市场龙虎榜明细（可选额外水合近 N 个交易日）并重算五态概率与协同图谱。"""
    c = get_container()
    sync_res = await c.lhb_dynamics_engine.sync_daily_lhb_full(req.trade_date.isoformat() if req.trade_date else None)
    hyd_res = None
    if req.hydrate_history_days > 0:
        hyd_res = await c.lhb_dynamics_engine.hydrate_history_batch(
            target_days=90, batch_days=req.hydrate_history_days
        )
    rebuild_res = await c.lhb_dynamics_engine.rebuild_trajectories_and_profiles()
    return {"sync": sync_res, "hydrate": hyd_res, "rebuild": rebuild_res}
