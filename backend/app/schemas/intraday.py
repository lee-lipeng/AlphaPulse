"""intraday 业务域响应契约。"""

from typing import Annotated, Any, Literal

from pydantic import Field

from app.schemas.lhb import SeatForecast
from app.schemas.response import CategoryKey, ResponsePayload


class IntradayGate(ResponsePayload):
    as_of: str | None = None
    session: str | None = None
    mode: str | None = None
    gate_score: float | None = None
    unadjusted_gate_score: float | None = None
    index_adjustment: float | None = None
    index_quote_as_of: str | None = None
    index_expires_at: float | None = None
    effective_gate_score: float | None = None
    position_cap_pct: float | None = None
    effective_position_cap_pct: float | None = None
    allowed_strategies: list[str] | None = None
    market_inputs_available: bool | None = None
    action_headline: str | None = None
    broken_board_rate: float | None = None
    up_ratio: float | None = None
    median_pct: float | None = None
    factors: dict[str, Any] | None = None
    derivatives_context: dict[str, Any] | None = None
    global_macro_context: dict[str, Any] | None = None
    event_guard: dict[str, Any] | None = None
    model_mode: str | None = None
    base_position_cap_pct: float | None = None
    im_basis_annualized_pct: float | None = None
    volume_vs_ma5_pct: float | None = None



class IntradaySignal(ResponsePayload):
    signal_id: str | None = None
    strategy_id: str | None = None
    strategy_name: str | None = None
    symbol: str | None = None
    name: str | None = None
    theme: str | None = None
    sub_tag: str | None = None
    trade_date: str | None = None
    triggered_at: str | None = None
    trigger_price: float | None = None
    close_price: float | None = None
    price: float | None = None
    pct_chg: float | None = None
    post_trigger_pnl_pct: float | None = None
    confidence_score: float | None = None
    vwap: float | None = None
    dist_vwap_pct: float | None = None
    ret_3m: float | None = None
    vol_burst_3m: float | None = None
    turnover_rate: float | None = None
    amount_yi: float | None = None
    linked_leader: str | None = None
    entry_zone: str | None = None
    stop_rule: str | None = None
    lhb_next_day_forecast: SeatForecast | None = None
    user_action: str | None = None
    risk_level: str | None = None
    reasons: list[str] | None = None
    t1_high_ret_pct: float | None = None
    t1_close_ret_pct: float | None = None
    stop_loss_price: float | None = None
    t1_open_ret_pct: float | None = None



class SignalStatistics(ResponsePayload):
    total_signals: int
    realized_count: int
    t1_close_win_rate: float | None = None
    t1_high_1_5_win_rate: float | None = None
    avg_t1_high_ret_pct: float | None = None
    avg_t1_close_ret_pct: float | None = None


StrategyKey = Annotated[str, Field(pattern=r"^strat_[a-zA-Z0-9_]+$")]


class GetIntradayOverviewResponse(ResponsePayload):
    data_status: str | None = None
    as_of: str | None = None
    trade_date: str | None = None
    source: str | None = None
    ring_buffer_depth: int | float | None = None
    replay_mode: None | bool = None
    eod_review_only: None | bool = None
    replay_trade_date: None | str = None
    replay_timeline: list[IntradaySignal] | None = None
    gate: IntradayGate | None = None
    shadow_blocked_total: None | int | float = None
    live_override: None | dict[str, Any] = None
    blacklist_count: None | int | float = None
    tilt_alert: dict[str, Any] | None = None
    strategy_tabs: list[dict[str, Any]] | None = None
    signals_by_strategy: dict[StrategyKey, list[IntradaySignal]] | None = None
    signals: list[IntradaySignal] | None = None
    theme_matrix: list[dict[str, Any]] | None = None
    seal_decay_radar: list[dict[str, Any]] | None = None
    holding_t_signals: list[IntradaySignal] | None = None
    tail_t1_stats: SignalStatistics | None = None
    tail_t1_window_active: bool | None = None


class GetHoldingTSignalsResponse(ResponsePayload):
    as_of: str | None = None
    gate_mode: None | str = None
    positions_count: int | float | None = None
    signals: list[IntradaySignal] | None = None
    note: None | str = None


class GetSealRadarResponse(ResponsePayload):
    as_of: str | None = None
    gate_mode: str | None = None
    only_watch_and_held: bool | None = None
    quality_pool: list[dict[str, Any]] | None = None
    decay_alerts: list[dict[str, Any]] | None = None


class GetSignalHistoryResponse(ResponsePayload):
    strategy_id: str | None = None
    days: int | float | None = None
    stats: SignalStatistics | None = None
    items: list[IntradaySignal]


class IntradayPoint(ResponsePayload):
    hhmm: str
    price: float
    pct: float
    vwap: float | None = None
    vwap_pct: float | None = None
    volume: float | None = None
    amount: float | None = None


class IntradayEvent(ResponsePayload):
    hhmm: str
    type: str
    label: str
    pct: float


class SectorMember(ResponsePayload):
    symbol: str
    name: str
    board: str | None = None
    is_20cm: bool | None = None
    price: float | None = None
    prev_close: float | None = None
    pct_chg: float | None = None
    amount: float | None = None
    circ_mv_yi: float | None = None
    turnover_rate: float | None = None
    vwap: float | None = None
    dist_vwap_pct: float | None = None
    above_vwap_ratio: float | None = None
    ret_3m: float | None = None
    vol_burst_3m: float | None = None
    drawdown_from_high_pct: float | None = None
    is_limit_up: bool | None = None
    is_broken: bool | None = None
    is_limit_down: bool | None = None
    continuous_boards: int | None = None
    first_seal_time: str | None = None
    seal_amount_yi: float | None = None
    seal_delta_1m_pct: float | None = None
    broken_count: int | None = None
    main_net_inflow: float | None = None
    main_net_ratio: float | None = None
    super_large_net: float | None = None
    ask_bid_ratio: float | None = None
    hot_rank: int | None = None
    hot_rank_change: int | None = None
    ret_20d: float | None = None
    gene_tag: str | None = None
    lu_count_60d: int | None = None
    is_focus: bool | None = None
    role_key: str | None = None
    role_label: str | None = None


class SectorOverlay(ResponsePayload):
    symbol: str
    name: str
    role_key: str
    role_label: str
    is_focus: bool
    pct_chg: float
    dist_vwap_pct: float | None = None
    points: list[IntradayPoint] = Field(json_schema_extra={"chronological": True})
    events: list[IntradayEvent]


class SectorCurvePoint(ResponsePayload):
    hhmm: str
    pct: float


class SectorSummary(ResponsePayload):
    total_peers: int | None = None
    up_ratio_pct: float | None = None
    gt3_ratio_pct: float | None = None
    avg_pct_chg: float | None = None
    avg_ret_3m: float | None = None
    limit_up_count: int | None = None
    broken_count: int | None = None
    limit_down_count: int | None = None
    main_net_inflow: float | None = None


class GetSectorLinkageCompareResponse(ResponsePayload):
    as_of: str | None = None
    trade_date: str | None = None
    session: str | None = None
    is_historical: bool | None = None
    flow_source: str | None = None
    concept: str | None = None
    focus_symbol: str | None = None
    related_concepts: list[str] | None = None
    sector_summary: SectorSummary | None = None
    drive_assessment: dict[str, Any] | None = None
    trap_diagnosis: dict[str, Any] | None = None
    roles: dict[CategoryKey, list[SectorMember]] | None = None
    overlay_series: list[SectorOverlay] | None = None
    sector_composite_curve: list[SectorCurvePoint] | None = Field(
        None, json_schema_extra={"chronological": True}
    )
    sector_timeline: list[dict[str, Any]] | None = None
    members: list[SectorMember] | None = None


class SectorRotationPair(ResponsePayload):
    from_sector: str
    to_sector: str
    correlation: float | None = None
    from_pct: float
    to_pct: float
    from_net_yi: float
    to_net_yi: float
    note: str


class GetSectorIntradayRadarResponse(ResponsePayload):
    as_of: str | None = None
    trade_date: str | None = None
    session: str | None = None
    flow_source: str | None = None
    timeline_points_count: int | float | None = None
    gate: IntradayGate | None = Field(None, json_schema_extra={"local_only": True})
    decision_playbook: dict[str, Any] | None = Field(None, json_schema_extra={"local_only": True})
    fan_rotation: dict[str, Any] | None = None
    seesaw_pairs: list[SectorRotationPair] | None = None
    sector_race_series: list[dict[str, Any]] | None = None
    attack_sectors: list[dict[str, Any]] | None = None
    retreat_sectors: list[dict[str, Any]] | None = None
    sentiment_intraday_curve: list[dict[str, Any]] | None = None
    negative_feedback_wall: dict[str, Any] | None = None
    hot_rank_top: list[dict[str, Any]] | None = None
    hot_rank_surges: list[dict[str, Any]] | None = None
    auction_sector_matrix: list[dict[str, Any]] | None = None


class SectorSampleMinute(ResponsePayload):
    tick_time: str
    avg_pct: float


class SectorSampleCurve(ResponsePayload):
    theme: str
    source: Literal["index", "members"]
    symbols: list[str]
    points: list[SectorSampleMinute] = Field(json_schema_extra={"chronological": True})


class SampleBreadthMinute(ResponsePayload):
    tick_time: str
    up_ratio: float
    median_pct: float
    count: int


class SectorMinuteSamples(ResponsePayload):
    trade_date: str
    sectors: list[SectorSampleCurve]
    breadth: list[SampleBreadthMinute] = Field(json_schema_extra={"chronological": True})


class TriggerIntradayTimelineCaptureResponse(ResponsePayload):
    captured: bool | None = None
    trade_date: None | str = None
    tick_time: None | str = None
    sectors_written: None | int | float = None
    signals_recorded: int | None = None
    reason: str | None = None


class IntradaySeries(ResponsePayload):
    symbol: str
    name: str
    price: float
    prev_close: float
    pct_chg: float
    dist_vwap_pct: float
    points: list[IntradayPoint] = Field(json_schema_extra={"chronological": True})
    events: list[IntradayEvent]


SymbolKey = Annotated[str, Field(pattern=r"^[0-9]{6}\.(SH|SZ|BJ)$")]


class GetBatchIntraday1MResponse(ResponsePayload):
    trade_date: str | None = None
    is_historical: bool | None = None
    session: str | None = None
    index_curve: list[IntradayPoint] = Field(json_schema_extra={"chronological": True})
    series: dict[SymbolKey, IntradaySeries]


class GetIntradayLiveOverrideResponse(ResponsePayload):
    active: bool | None = None
    trade_date: str | None = None
    gate_mode_override: str | None = None
    ignore_vix_discount: bool | None = None
    unlock_strategies: bool | None = None
    max_dist_vwap_override: None | int | float = None
    min_confidence_override: None | int | float = None
    note: str | None = None
    updated_at: str | None = None


class UpdateIntradayLiveOverrideResponse(ResponsePayload):
    active: bool | None = None
    trade_date: str | None = None
    gate_mode_override: str | None = None
    ignore_vix_discount: bool | None = None
    unlock_strategies: bool | None = None
    max_dist_vwap_override: None | int | float = None
    min_confidence_override: None | int | float = None
    note: str | None = None
    updated_at: str | None = None


class ResetIntradayLiveOverrideResponse(ResponsePayload):
    active: bool | None = None
    trade_date: str | None = None
    gate_mode_override: str | None = None
    ignore_vix_discount: bool | None = None
    unlock_strategies: bool | None = None
    max_dist_vwap_override: None | int | float = None
    min_confidence_override: None | int | float = None
    note: str | None = None
    updated_at: str | None = None


class ActOnIntradaySignalResponse(ResponsePayload):
    signal_id: str | None = None
    action: str | None = None
    symbol: str | None = None


class ListIntradayBlacklistResponse(ResponsePayload):
    count: int | float
    items: list[dict[str, Any]]


class AddIntradayBlacklistResponse(ResponsePayload):
    saved: bool | None = None
    item: dict[str, Any] | None = None


class RemoveIntradayBlacklistResponse(ResponsePayload):
    deleted: bool | None = None
    symbol: str | None = None


class CompareGroup(ResponsePayload):
    id: str
    name: str
    symbols: list[str]


class GetIntradayCompareGroupsResponse(ResponsePayload):
    groups: list[CompareGroup] | None = None


class SaveIntradayCompareGroupsResponse(ResponsePayload):
    saved: bool | None = None
    groups: list[CompareGroup] | None = None
