"""intraday 业务域响应契约。"""

from typing import Any

from app.schemas.response import ResponsePayload


class GetIntradayOverviewResponse(ResponsePayload):
    data_status: str | None = None
    as_of: str | None = None
    trade_date: str | None = None
    source: str | None = None
    ring_buffer_depth: int | float | None = None
    replay_mode: None | bool = None
    eod_review_only: None | bool = None
    replay_trade_date: None | str = None
    replay_timeline: None | list[dict[str, Any]] = None
    gate: Any = None
    shadow_blocked_total: None | int | float = None
    live_override: None | dict[str, Any] = None
    blacklist_count: None | int | float = None
    tilt_alert: dict[str, Any] | None = None
    strategy_tabs: list[dict[str, Any]] | None = None
    signals_by_strategy: dict[str, Any] | None = None
    signals: list[dict[str, Any]] | None = None
    theme_matrix: list[dict[str, Any]] | None = None
    seal_decay_radar: list[dict[str, Any]] | None = None
    holding_t_signals: list[dict[str, Any]] | None = None
    tail_t1_stats: dict[str, Any] | None = None


class GetHoldingTSignalsResponse(ResponsePayload):
    as_of: str | None = None
    gate_mode: None | str = None
    positions_count: int | float | None = None
    signals: list[dict[str, Any]] | None = None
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
    stats: dict[str, Any] | None = None
    items: list[dict[str, Any]]


class GetSectorLinkageCompareResponse(ResponsePayload):
    as_of: str | None = None
    trade_date: str | None = None
    session: str | None = None
    is_historical: bool | None = None
    flow_source: str | None = None
    concept: str | None = None
    focus_symbol: str | None = None
    related_concepts: list[str] | None = None
    sector_summary: dict[str, Any] | None = None
    drive_assessment: dict[str, Any] | None = None
    trap_diagnosis: dict[str, Any] | None = None
    roles: dict[str, Any] | None = None
    overlay_series: list[dict[str, Any]] | None = None
    sector_composite_curve: list[dict[str, Any]] | None = None
    sector_timeline: list[dict[str, Any]] | None = None
    members: list[dict[str, Any]] | None = None


class GetSectorIntradayRadarResponse(ResponsePayload):
    as_of: str | None = None
    trade_date: str | None = None
    session: str | None = None
    flow_source: str | None = None
    timeline_points_count: int | float | None = None
    gate: None | dict[str, Any] = None
    decision_playbook: dict[str, Any] | None = None
    fan_rotation: dict[str, Any] | None = None
    seesaw_pairs: list[dict[str, Any]] | None = None
    sector_race_series: list[dict[str, Any]] | None = None
    attack_sectors: list[dict[str, Any]] | None = None
    retreat_sectors: list[dict[str, Any]] | None = None
    sentiment_intraday_curve: list[dict[str, Any]] | None = None
    negative_feedback_wall: dict[str, Any] | None = None
    hot_rank_top: list[dict[str, Any]] | None = None
    hot_rank_surges: list[dict[str, Any]] | None = None
    auction_sector_matrix: list[dict[str, Any]] | None = None


class TriggerIntradayTimelineCaptureResponse(ResponsePayload):
    captured: bool | None = None
    trade_date: None | str = None
    tick_time: None | str = None
    sectors_written: None | int | float = None


class GetBatchIntraday1MResponse(ResponsePayload):
    trade_date: str | None = None
    is_historical: bool | None = None
    session: str | None = None
    index_curve: list[dict[str, Any]] | None = None
    series: dict[str, Any] | None = None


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


class GetIntradayCompareGroupsResponse(ResponsePayload):
    groups: list[dict[str, Any]] | None = None


class SaveIntradayCompareGroupsResponse(ResponsePayload):
    saved: bool | None = None
    groups: list[dict[str, Any]] | None = None
