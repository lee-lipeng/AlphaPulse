"""short_term 业务域响应契约。"""

from typing import Any

from app.schemas.response import ResponsePayload


class GetAuctionRadarResponse(ResponsePayload):
    data_status: None | str = None
    status_note: None | str = None
    as_of: None | str = None
    trade_date: None | str = None
    session: str | None = None
    source: str | None = None
    benchmark: dict[str, Any] | None = None
    tabs: dict[str, Any] | None = None
    sectors: list[dict[str, Any]] | None = None
    fuyao_benchmark: None | list[dict[str, Any]] = None
    fuyao_opportunities: None | list[dict[str, Any]] = None


class GetAnomalyAndCapitalResponse(ResponsePayload):
    data_status: None | str = None
    flow_source: None | str = None
    session: str | None = None
    source: str | None = None
    liquidity_overview: dict[str, Any] | None = None
    post_northbound_macro: dict[str, Any] | None = None
    sector_resonances: list[dict[str, Any]] | None = None
    anomalies: list[dict[str, Any]] | None = None
    official_anomaly_explanations: None | list[dict[str, Any]] = None
    sector_flows: list[dict[str, Any]] | None = None
    stock_inflow_top: list[dict[str, Any]] | None = None
    stock_outflow_top: list[dict[str, Any]] | None = None
    capital_divergences: None | list[dict[str, Any]] = None


class GetSentimentAndLadderResponse(ResponsePayload):
    data_status: None | str = None
    trade_date: None | str = None
    session: str | None = None
    source: str | None = None
    lhb_trade_date: None | str = None
    prev_zt_status: None | str = None
    exclude_st: None | bool = None
    theme_lifecycles: None | list[dict[str, Any]] = None
    theme_height_matrix: None | dict[str, Any] = None
    rebound_dragons: None | list[dict[str, Any]] = None
    sentiment: dict[str, Any] | None = None
    regulatory_watch: None | list[dict[str, Any]] = None
    official_limit_up_stats: None | dict[str, Any] = None
    official_abnormal_monitors: None | list[dict[str, Any]] = None
    ladder: list[dict[str, Any]] | None = None
    pools: dict[str, Any] | None = None
    dragon_tiger: list[dict[str, Any]] | None = None
    history: list[dict[str, Any]] | None = None


class GetDailyReviewResponse(ResponsePayload):
    trade_date: str | None = None
    is_historical_replay: None | bool = None
    is_intraday_preview: None | bool = None
    available_dates: None | list[str] = None
    session: str | None = None
    indices: list[dict[str, Any]] | None = None
    liquidity: dict[str, Any] | None = None
    post_northbound: dict[str, Any] | None = None
    sentiment: dict[str, Any] | None = None
    top_sectors: list[dict[str, Any]] | None = None
    ladder_summary: list[dict[str, Any]] | None = None
    dragon_tiger: list[dict[str, Any]] | None = None
    broad_etfs: list[dict[str, Any]] | None = None
    next_day_watch_pool: list[dict[str, Any]] | None = None
    prev_watch_pool_realization: None | dict[str, Any] = None
    auction_benchmark: dict[str, Any] | None = None
    user_note: str | None = None
    ai_summary: str | None = None
    journals: list[dict[str, Any]] | None = None
    journal_attribution: None | dict[str, Any] = None


class CaptureDailyReviewSnapshotResponse(ResponsePayload):
    ok: bool | None = None
    trade_date: str | None = None
    archived_focus_symbols: int | float | None = None
    watch_pool_count: int | float | None = None


class GetPreMarketPlanResponse(ResponsePayload):
    data_status: str | None = None
    as_of: str | None = None
    trade_date: str | None = None
    session: str | None = None
    is_pre_market_window: bool | None = None
    global_mapping: dict[str, Any] | None = None
    overnight_announcements: dict[str, Any] | None = None
    prev_watch_pool: dict[str, Any] | None = None
    opening_tone: dict[str, Any] | None = None
    institutional_brief: None | dict[str, Any] = None


class SaveDailyReviewNoteResponse(ResponsePayload):
    saved: bool | None = None
    trade_date: str | None = None


class PushDailyReviewResponse(ResponsePayload):
    results: list[dict[str, Any]] | None = None


class CreateJournalEntryResponse(ResponsePayload):
    id: int | float | None = None
    trade_date: str | None = None
    symbol: str | None = None


class UpdateJournalEntryResponse(ResponsePayload):
    updated: bool | None = None
    id: int | float | None = None


class RemoveJournalEntryResponse(ResponsePayload):
    deleted: bool | None = None
    id: int | float | None = None


class ListDailyBattlePlanResponse(ResponsePayload):
    trade_date: str | None = None
    count: int | float
    items: list[dict[str, Any]]


class UpsertDailyBattlePlanResponse(ResponsePayload):
    id: int | float | None = None
    trade_date: str | None = None
    symbol: str | None = None
    status: str | None = None


class PatchDailyBattlePlanResponse(ResponsePayload):
    updated: bool | None = None
    id: int | float | None = None
    status: str | None = None


class DeleteDailyBattlePlanResponse(ResponsePayload):
    deleted: bool | None = None
    id: int | float | None = None


class GetAbnormalRedlineSandboxResponse(ResponsePayload):
    symbol: str | None = None
    name: str | None = None
    benchmark: str | None = None
    actual_benchmark: str | None = None
    limit_pct: None | int | float = None
    current_price: None | int | float = None
    current_dev_3d_pct: None | int | float = None
    three_day_threshold_pct: None | int | float = None
    abnormal_3d_count_in_10d: None | int | float = None
    current_dev_10d_pct: None | int | float = None
    current_dev_30d_pct: None | int | float = None
    hypothetical_bench_pct: None | int | float = None
    data_status: str | None = None
    message: None | str = None
    projections: list[dict[str, Any]] | None = None


class GetStockAuctionCurveResponse(ResponsePayload):
    symbol: str | None = None
    trade_date: str | None = None
    points: list[dict[str, Any]] | None = None
    cancel_rate_pct: None | int | float = None
    last_30s_delta_pct: None | int | float = None
    has_fine_curve: bool | None = None


class GetPostMarketReplayResponse(ResponsePayload):
    as_of: str | None = None
    trade_date: str | None = None
    lhb_trade_date: None | str = None
    is_historical: bool | None = None
    available_replay_dates: list[str] | None = None
    sentiment: dict[str, Any] | None = None
    sentiment_intraday_curve: list[dict[str, Any]] | None = None
    replay_theme: str | None = None
    sector_evolution: list[dict[str, Any]] | None = None
    takeover_events: list[dict[str, Any]] | None = None
    resonance_events: list[dict[str, Any]] | None = None
    panic_reversals: list[dict[str, Any]] | None = None
    abnormal_suppress_radar: list[dict[str, Any]] | None = None
    lhb_seat_profiles: list[dict[str, Any]] | None = None
    replay_cockpit: dict[str, Any] | None = None
    index_benchmark_curve: list[dict[str, Any]] | None = None
    high_recognition_watch_pool: list[dict[str, Any]] | None = None


class TriggerEodFocus1MArchiveResponse(ResponsePayload):
    archive: dict[str, Any] | None = None
    genes: dict[str, Any] | None = None


class GetHotRankSnapshotResponse(ResponsePayload):
    items: list[dict[str, Any]]
    surges: list[dict[str, Any]] | None = None
    count: int | float


class GetLhbSeatProfilesResponse(ResponsePayload):
    trade_date: str | None = None
    count: int | float
    profiles: list[dict[str, Any]] | None = None


class GetLhbBranchStatsResponse(ResponsePayload):
    count: int | float
    items: list[dict[str, Any]]


class SyncLhbBranchStatsResponse(ResponsePayload):
    period: str | None = None
    synced: int | float | None = None
    source: str | None = None


class ListLhbBranchLabelsResponse(ResponsePayload):
    count: int | float
    items: list[dict[str, Any]]


class UpsertLhbBranchLabelResponse(ResponsePayload):
    id: int | float | None = None
    branch_keyword: str | None = None
    seat_category: str | None = None
    seat_label: str | None = None
    note: str | None = None
    source: str | None = None
    updated_at: None | str = None


class DeleteLhbBranchLabelResponse(ResponsePayload):
    deleted: bool | None = None
    id: int | float | None = None
