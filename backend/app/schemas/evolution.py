"""evolution 业务域响应契约。"""

from typing import Any

from app.schemas.common import PageMeta
from app.schemas.lhb import DynamicSeatProfile, SeatForecast, SeatRelationship, SeatTrajectory
from app.schemas.response import CategoryKey, ResponsePayload


class ReplayMetrics(ResponsePayload):
    sample_count: int
    risk_adjusted_score: float
    avg_t1_close_pct: float | None = None
    trading_days: int | None = None


class ProposalEvidence(ResponsePayload):
    as_of: str | None = None
    domain: str | None = None
    regime: str | None = None
    baseline_version: str | None = None
    evidence_mode: str | None = None
    gate1_passed: bool | None = None
    gate2_passed: bool | None = None
    evidence_passed: bool | None = None
    paired_shadow_required: bool | None = None
    requires_manual_approval: bool | None = None
    requires_shadow: bool | None = None
    unsupported_fields: list[str] | None = None
    sample_count: int | None = None
    changed_samples: int | None = None
    champion: ReplayMetrics | None = None
    candidate: ReplayMetrics | None = None
    oos_sign_p: float | None = None
    horizon_counts: dict[CategoryKey, int] | None = None
    diff: dict[str, Any] | None = None
    oos_folds: list[dict[str, Any]] | None = None
    verdict: str | None = None


class ProposalItem(ResponsePayload):
    proposal_id: str
    domain: str
    regime: str
    status: str
    trigger_source: str | None = None
    domain_label: str | None = None
    regime_label: str | None = None
    title: str | None = None
    tier: str | None = None
    risk_level: str | None = None
    candidate_patch: dict[str, Any] | None = None
    guardrail_report: dict[str, Any] | None = None
    backtest_evidence: ProposalEvidence | None = None
    shadow_metrics: dict[str, Any] | None = None
    shadow_start_date: str | None = None
    shadow_target_days: int | None = None
    activated_version_id: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class VersionItem(ResponsePayload):
    version_id: str
    domain: str
    regime: str


class AuditMetadata(ResponsePayload):
    candidate_backfilled: int | None = None
    shadow_evaluated: int | None = None
    watchdog_rolled_back: list[dict[str, Any]] | None = None
    gate1_passed: bool | None = None
    gate2_passed: bool | None = None


class AuditItem(ResponsePayload):
    id: int
    action_type: str
    actor: str
    domain: str | None = None
    regime: str | None = None
    from_version: str | None = None
    to_version: str | None = None
    proposal_id: str | None = None
    summary: str | None = None
    metadata: AuditMetadata | None = None
    created_at: str | None = None


class GetMarketCycleRegimeResponse(ResponsePayload):
    as_of: str | None = None
    trade_date: str | None = None
    regime: str | None = None
    regime_label: str | None = None
    confidence: int | float | None = None
    index_trend_score: int | float | None = None
    breadth_ma20_pct: int | float | None = None
    breadth_ma60_pct: int | float | None = None
    sentiment_score: int | float | None = None
    broken_board_rate: int | float | None = None
    volume_ratio_ma5: int | float | None = None
    max_continuous_board: int | float | None = None
    reasons: list[str] | None = None
    summary: str | None = None
    index_details: list[dict[str, Any]] | None = None
    aligned_decision: dict[str, Any] | None = None
    recent_history: list[dict[str, Any]] | None = None
    market_pulse: dict[str, Any] | None = None


class GetLhbDriftRadarResponse(ResponsePayload):
    as_of: str | None = None
    total_profiled_branches: int | float | None = None
    drift_alerts: list[DynamicSeatProfile] | None = None
    darkhorse_branches: list[DynamicSeatProfile] | None = None
    graph_highlights: list[SeatRelationship] | None = None


class GetEvolutionOverviewResponse(ResponsePayload):
    as_of: str | None = None
    governance: dict[str, Any] | None = None
    summary_counts: dict[str, Any] | None = None
    regime: GetMarketCycleRegimeResponse | None = None
    health: dict[str, Any] | None = None
    timing_gate: None | dict[str, Any] = None
    decision_summary: None | dict[str, Any] = None
    domains: list[dict[str, Any]] | None = None
    proposals: list[ProposalItem] | None = None
    versions: list[VersionItem] | None = None
    audit_events: list[AuditItem] | None = None
    lhb_radar: GetLhbDriftRadarResponse | None = None


class GetStrategyHealthResponse(ResponsePayload):
    scored_samples: int | None = None
    lookback_days: int | None = None
    as_of: str | None = None
    current_regime_label: str | None = None
    degraded_count: int | None = None
    health_score: int | float | None = None
    current_regime: str | None = None
    strategies: list[dict[str, Any]] | None = None
    portfolio_feedback: dict[str, Any] | None = None
    ai_research_calibration: dict[str, Any] | None = None


class ListPolicyDomainsResponse(ResponsePayload):
    regime: str | None = None
    autonomy_level: str | None = None
    items: list[dict[str, Any]]


class SimulatePolicyPatchResponse(ResponsePayload):
    gate1_passed: bool
    gate2_passed: bool
    paired_shadow_required: bool | None = None
    evidence_passed: bool | None = None
    oos_sign_p: float | None = None
    horizon_counts: dict[CategoryKey, int] | None = None
    champion: ReplayMetrics | None = None
    candidate: ReplayMetrics | None = None
    domain: str | None = None
    verdict: str | None = None
    portfolio: dict[str, Any] | None = None
    diff: dict[str, Any] | None = None


class RollbackPolicyDomainResponse(ResponsePayload):
    version_id: str | None = None
    domain: str | None = None
    regime: str | None = None


class ListEvolutionProposalsResponse(ResponsePayload):
    count: int
    items: list[ProposalItem]


class CreateEvolutionProposalResponse(ResponsePayload):
    simulation: SimulatePolicyPatchResponse | None = None
    proposal_id: str | None = None
    trigger_source: str | None = None
    domain: str | None = None
    domain_label: str | None = None
    regime: str | None = None
    regime_label: str | None = None
    tier: str | None = None
    risk_level: str | None = None
    title: str | None = None
    diagnosis_md: str | None = None
    candidate_patch: dict[str, Any] | None = None
    guardrail_report: dict[str, Any] | None = None
    backtest_evidence: ProposalEvidence | None = None
    shadow_metrics: dict[str, Any] | None = None
    status: str | None = None
    shadow_start_date: None | str = None
    shadow_target_days: int | float | None = None
    activated_version_id: None | str = None
    user_feedback: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class DecideEvolutionProposalResponse(ResponsePayload):
    proposal_id: str | None = None
    status: str | None = None
    activated_version: Any = None
    feedback: str | None = None


class ListProposalShadowLogsResponse(ResponsePayload):
    proposal_id: str | None = None
    count: int | float
    champion_count: int | float | None = None
    shadow_count: int | float | None = None
    items: list[dict[str, Any]]
    pagination: PageMeta


class ListPolicyVersionsResponse(ResponsePayload):
    count: int | float
    items: list[VersionItem]


class ListEvolutionAuditResponse(ResponsePayload):
    count: int
    items: list[AuditItem]


class UpdateGovernanceSettingsResponse(ResponsePayload):
    autonomy_level: str | None = None
    daily_token_budget: int | float | None = None
    current_regime: str | None = None
    adaptation: dict[str, bool | int | float] | None = None


class TriggerFastAdaptationCycleResponse(ResponsePayload):
    health_score: float | None = None
    applied_defensive_version: str | None = None
    skipped_by_causal_guard: list[dict[str, str]] | None = None
    as_of: str | None = None
    created_proposals: list[str] | None = None
    watchdog: dict[str, Any] | None = None


class DecisionReplayContext(ResponsePayload):
    """各策略在信号触发时实际记录的指标，未产生的指标保持缺失。"""

    dist_vwap_pct: float | None = None
    vwap: float | None = None
    gate_score: float | None = None
    lhb_p_dump: float | None = None
    lhb_p_lock: float | None = None
    breakout_price: float | None = None
    risk_reward_ratio: float | None = None
    pnl_pct: float | None = None
    max_pnl_pct: float | None = None
    bias5: float | None = None
    left_score: float | None = None
    right_score: float | None = None
    bias20: float | None = None
    rsi14: float | None = None
    rr_ratio: float | None = None
    above_vwap_ratio: float | None = None
    entry_zone: str | None = None
    stop_rule: str | None = None
    role: str | None = None
    status: str | None = None
    stance: str | None = None
    engine_mode: str | None = None
    gate_mode: str | None = None
    t1_risk: str | None = None
    stop_mode: str | None = None
    trend_stage: str | None = None
    safety_level: str | None = None
    theme_position: str | None = None
    priority: str | None = None


class DecisionReplayItem(ResponsePayload):
    id: int
    decision_id: str
    trade_date: str
    triggered_at: str
    source_engine: str
    source_label: str
    strategy_code: str
    strategy_name: str
    symbol: str
    name: str
    theme: str
    direction: str
    verdict_label: str
    confidence_score: float
    ref_price: float
    entry_low: float | None
    entry_high: float | None
    stop_loss_price: float | None
    target_price: float | None
    regime_at_trigger: str
    regime_label: str
    policy_version_id: str
    reasons: list[str]
    context_snapshot: DecisionReplayContext
    ret_t1_open: float | None
    ret_t1_high: float | None
    ret_t1_low: float | None
    ret_t1_close: float | None
    ret_t3_close: float | None
    ret_t5_close: float | None
    mfe_pct: float | None
    mae_pct: float | None
    hit_stop_loss: bool
    hit_target: bool
    stop_then_rebound: bool
    index_ret_t1: float | None
    index_ret_t3: float | None
    excess_alpha_t1: float | None
    excess_alpha_t3: float | None
    outcome_status: str
    outcome_label: str
    root_cause_code: str | None
    root_cause_label: str
    is_structural_flaw: bool
    postmortem_md: str
    eval_horizon_days: int
    created_at: str


class ListDecisionSignalsReplayResponse(ResponsePayload):
    as_of: str | None = None
    filter_trade_date: None | str = None
    summary: dict[str, Any] | None = None
    by_source: list[dict[str, Any]] | None = None
    root_cause_counts: list[dict[str, Any]] | None = None
    items: list[DecisionReplayItem]


class SyncAndBackfillDecisionsResponse(ResponsePayload):
    synced_new: int | float | None = None
    backfilled: int | float | None = None
    timing_gate: dict[str, Any] | None = None


class GetEvolutionTimingGateResponse(ResponsePayload):
    as_of: str | None = None
    verdict: str | None = None
    verdict_label: str | None = None
    verdict_tone: str | None = None
    should_evolve: bool | None = None
    necessity_score: int | float | None = None
    headline: str | None = None
    rationale_md: str | None = None
    current_regime: str | None = None
    current_regime_label: str | None = None
    sample_stats: dict[str, Any] | None = None
    lag_assessment: dict[str, Any] | None = None
    checks: list[dict[str, Any]] | None = None
    dominant_root_cause: None | dict[str, Any] = None
    root_cause_breakdown: list[dict[str, Any]] | None = None
    targeted_domains: list[str] | None = None
    targeted_actions: list[dict[str, Any]] | None = None


class TriggerSlowEvolutionCycleResponse(ResponsePayload):
    as_of: str | None = None
    skipped: bool | None = None
    reason: str | None = None


class ListLhbSeatDynamicsProfilesResponse(ResponsePayload):
    count: int | float
    regime: str | None = None
    items: list[DynamicSeatProfile]


class GetEvolutionSynergyReportResponse(ResponsePayload):
    as_of: str | None = None
    version: str | None = None
    active_regime: str | None = None
    connected_modules: list[dict[str, Any]] | None = None
    telemetry: dict[str, Any] | None = None
    hypotheses: list[dict[str, Any]] | None = None


class GetLhbBranchDeepProfileResponse(ResponsePayload):
    branch_name: str | None = None
    profile: DynamicSeatProfile | None = None
    by_regime: dict[CategoryKey, DynamicSeatProfile] | None = None
    partners: list[SeatRelationship] | None = None
    recent_trajectories: list[SeatTrajectory] | None = None


class GetStockLhbForecastResponse(SeatForecast):
    """个股次日走势预测，与分时和短线接口共用席位契约。"""


class LhbSyncResult(ResponsePayload):
    trade_date: str
    status: str
    stocks: int
    rows: int
    expected_stocks: int | None = None
    missing_symbols: list[str] | None = None
    summary_only: dict[str, str] | None = None
    listing_source: str | None = None
    seat_sources: dict[str, str] | None = None


class LhbHistoryResult(ResponsePayload):
    checked_missing: int
    synced_dates: list[str]
    incomplete_dates: list[str]
    rows_inserted: int


class SyncAndRebuildLhbDynamicsResponse(ResponsePayload):
    sync: LhbSyncResult
    hydrate: LhbHistoryResult | None = None
    rebuild: dict[str, Any] | None = None
