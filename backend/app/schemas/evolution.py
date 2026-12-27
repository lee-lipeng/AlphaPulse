"""evolution 业务域响应契约。"""

from typing import Any

from app.schemas.common import PageMeta
from app.schemas.response import ResponsePayload


class ReplayMetrics(ResponsePayload):
    sample_count: int
    risk_adjusted_score: float
    avg_t1_close_pct: float | None = None
    trading_days: int | None = None


class ProposalItem(ResponsePayload):
    proposal_id: str
    domain: str
    regime: str
    status: str


class VersionItem(ResponsePayload):
    version_id: str
    domain: str
    regime: str


class AuditItem(ResponsePayload):
    id: int
    action_type: str
    actor: str


class GetEvolutionOverviewResponse(ResponsePayload):
    as_of: str | None = None
    governance: dict[str, Any] | None = None
    summary_counts: dict[str, Any] | None = None
    regime: dict[str, Any] | None = None
    health: dict[str, Any] | None = None
    timing_gate: None | dict[str, Any] = None
    decision_summary: None | dict[str, Any] = None
    domains: list[dict[str, Any]] | None = None
    proposals: list[ProposalItem] | None = None
    versions: list[VersionItem] | None = None
    audit_events: list[AuditItem] | None = None
    lhb_radar: dict[str, Any] | None = None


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


class GetStrategyHealthResponse(ResponsePayload):
    health_score: int | float | None = None
    current_regime: str | None = None
    strategies: list[dict[str, Any]] | None = None
    portfolio_feedback: dict[str, Any] | None = None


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
    horizon_counts: dict[str, int] | None = None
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
    backtest_evidence: dict[str, Any] | None = None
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


class TriggerFastAdaptationCycleResponse(ResponsePayload):
    as_of: str | None = None
    created_proposals: list[str] | None = None
    watchdog: dict[str, Any] | None = None


class ListDecisionSignalsReplayResponse(ResponsePayload):
    as_of: str | None = None
    filter_trade_date: None | str = None
    summary: dict[str, Any] | None = None
    by_source: list[dict[str, Any]] | None = None
    root_cause_counts: list[dict[str, Any]] | None = None
    items: list[dict[str, Any]]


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
    items: list[dict[str, Any]]


class GetEvolutionSynergyReportResponse(ResponsePayload):
    as_of: str | None = None
    version: str | None = None
    active_regime: str | None = None
    connected_modules: list[dict[str, Any]] | None = None
    telemetry: dict[str, Any] | None = None
    hypotheses: list[dict[str, Any]] | None = None


class GetLhbBranchDeepProfileResponse(ResponsePayload):
    branch_name: str | None = None
    profile: dict[str, Any] | None = None
    by_regime: dict[str, Any] | None = None
    partners: list[dict[str, Any]] | None = None
    recent_trajectories: list[dict[str, Any]] | None = None


class GetStockLhbForecastResponse(ResponsePayload):
    symbol: str | None = None
    trade_date: str | None = None
    regime: str | None = None
    has_lhb_data: bool | None = None
    action_probs: None | dict[str, Any] = None
    sell_pressure_prob: None | int | float = None
    hold_support_prob: None | int | float = None
    dominant_action: None | str = None
    dominant_label: str | None = None
    risk_level: str | None = None
    dynamics_score_adj: int | float | None = None
    expected_t1_open_pct: None | int | float = None
    expected_t1_high_pct: None | int | float = None
    expected_t1_fade_pct: None | int | float = None
    alliances: list[dict[str, Any]] | None = None
    toxic_pairs: list[dict[str, Any]] | None = None
    golden_pairs: list[dict[str, Any]] | None = None
    drift_warnings: None | list[str] = None
    seat_breakdowns: list[dict[str, Any]] | None = None
    tactical_counterplay: str | None = None


class GetLhbDriftRadarResponse(ResponsePayload):
    as_of: str | None = None
    total_profiled_branches: int | float | None = None
    drift_alerts: list[dict[str, Any]] | None = None
    darkhorse_branches: list[dict[str, Any]] | None = None
    graph_highlights: list[dict[str, Any]] | None = None


class SyncAndRebuildLhbDynamicsResponse(ResponsePayload):
    sync: dict[str, Any] | None = None
    hydrate: dict[str, Any] | None = None
    rebuild: dict[str, Any] | None = None
