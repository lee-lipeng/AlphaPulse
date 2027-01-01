"""short_term 业务域响应契约。"""

from typing import Any

from pydantic import Field

from app.providers.base import QuoteSnapshot
from app.schemas.intraday import GetSectorLinkageCompareResponse
from app.schemas.lhb import StockSeatProfile
from app.schemas.response import CategoryKey, ResponsePayload


class SentimentPoint(ResponsePayload):
    trade_date: str | None = None
    source: str | None = None
    stage: str | None = None
    score: float | None = None
    up_ratio: float | None = Field(None, description="红盘率百分比，-1 表示缺测")
    limit_up_count: int | None = None
    limit_down_count: int | None = None
    broken_board_rate: float | None = None
    max_continuous: int | None = None
    prev_zt_premium: float | None = None
    promotion_rate: float | None = None
    total_amount_yi: float | None = None
    index_pct_chg: float | None = None


class SentimentMetrics(SentimentPoint):
    st_limit_up_count: int | None = None
    big_drawdown_count: int | None = None
    nuclear_drop_count: int | None = None
    sky_to_floor_count: int | None = None
    prev_zt_red_ratio: float | None = None
    max_continuous_board: int | None = None
    prev_multi_board_premium: float | None = None
    prev_first_board_premium: float | None = None
    limit_down_seal_amount_yi: float | None = None
    has_ladder_gap: bool | None = None
    gap_levels: list[int] | None = None
    position_advice: str | None = None
    strategy_hint: str | None = None


class PoolStock(ResponsePayload):
    symbol: str | None = None
    name: str | None = None
    theme: str | None = None
    price: float | None = None
    pct_chg: float | None = None
    continuous_boards: int | None = None
    first_seal_time: str | None = None
    last_seal_time: str | None = None
    broken_count: int | None = None
    seal_amount: float | None = None
    circ_mv_yi: float | None = None
    turnover_rate: float | None = None
    amount: float | None = None
    circ_mv: float | None = None
    board_type: str | None = None
    dev_10d_pct: float | None = None
    dev_30d_pct: float | None = None
    reg_trigger_price: float | None = None
    reg_status: str | None = None
    seal_to_amount_pct: float | None = None
    seal_to_circ_pct: float | None = None
    n_day_m_board: str | None = None
    high_pct: float | None = None
    pullback_pct: float | None = None
    continuous_down: int | None = None
    open_premium_pct: float | None = None
    current_pct: float | None = None
    prev_boards: int | None = None
    drawdown_from_high_pct: float | None = None
    noodle_tag: str | None = None


class BoardLevel(ResponsePayload):
    board_level: int | None = None
    label: str | None = None
    count: int | None = None
    prev_base_count: int | None = None
    promotion_rate: float | None = None
    stocks: list[PoolStock] | None = None


class ThemeHeightRow(ResponsePayload):
    row_key: str | None = None
    label: str | None = None
    cells: dict[CategoryKey, list[dict[str, Any]]] | None = None


class ThemeHeightMatrix(ResponsePayload):
    themes: list[str] | None = None
    rows: list[ThemeHeightRow] | None = None


class DailyLimitPools(ResponsePayload):
    limit_up: list[PoolStock] | None = None
    broken: list[PoolStock] | None = None
    limit_down: list[PoolStock] | None = None
    prev_limit_up: list[PoolStock] | None = None
    big_noodle: list[PoolStock] | None = None


class AuctionBenchmark(ResponsePayload):
    avg_open_pct: float | None = None
    high_open_ratio: float | None = None
    burst_count: int | None = None
    weak_to_strong_count: int | None = None
    nuclear_count: int | None = None
    verdict: str | None = None


class AuctionSector(ResponsePayload):
    theme: str
    stock_count: int
    avg_open_pct: float
    high_open_ratio: float
    total_auction_amount: float
    leader_symbol: str
    leader_name: str
    leader_open_pct: float


class GetAuctionRadarResponse(ResponsePayload):
    sample_count: int | None = None
    data_status: None | str = None
    status_note: None | str = None
    as_of: None | str = None
    trade_date: None | str = None
    session: str | None = None
    source: str | None = None
    benchmark: AuctionBenchmark | None = None
    tabs: dict[CategoryKey, list[dict[str, Any]]] | None = None
    sectors: list[AuctionSector] | None = None
    fuyao_benchmark: None | list[dict[str, Any]] = None
    fuyao_opportunities: None | list[dict[str, Any]] = None


class AnomalyEvent(ResponsePayload):
    time: str | None = None
    symbol: str | None = None
    name: str | None = None
    theme: str | None = None
    type: str | None = None
    event_type: str | None = None
    direction: str | None = None
    level: str | int | None = None
    price: float | None = None
    close_price: float | None = None
    post_trigger_pnl_pct: float | None = None
    pct_chg: float | None = None
    amount: float | None = None
    ret_3m: float | None = None
    vol_burst_3m: float | None = None
    detail: str | None = None
    analysis_reason: str | None = None
    keywords: list[str] | None = None


class OfficialAnomalyExplanation(ResponsePayload):
    symbol: str | None = None
    name: str | None = None
    tag_name: str | None = None
    analysis_content: str | None = None
    keywords: list[str] | None = None


class SectorResonance(ResponsePayload):
    theme: str | None = None
    hit_count: int | None = None
    avg_pct_chg: float | None = None
    leader_symbol: str | None = None
    leader_name: str | None = None
    leader_pct: float | None = None
    followers: list[str] | None = None


class SectorFlow(ResponsePayload):
    theme: str | None = None
    avg_pct_chg: float | None = None
    main_net_inflow: float | None = None
    main_net_ratio: float | None = None
    total_amount: float | None = None
    leader_name: str | None = None
    leader_pct: float | None = None


class StockFlow(ResponsePayload):
    symbol: str | None = None
    name: str | None = None
    theme: str | None = None
    price: float | None = None
    close_price: float | None = None
    post_trigger_pnl_pct: float | None = None
    pct_chg: float | None = None
    amount: float | None = None
    main_net_inflow: float | None = None
    main_net_ratio: float | None = None
    super_large_net: float | None = None
    large_net: float | None = None
    retail_net: float | None = None
    divergence_tag: str | None = None


class LiquidityOverview(ResponsePayload):
    current_total_amount: float | None = None
    predicted_full_day_amount: float | None = None
    prev_day_total_amount: float | None = None
    ma5_total_amount: float | None = None
    vs_baseline_pct: float | None = None
    vs_prev_day_pct: float | None = None
    sh_amount: float | None = None
    sz_amount: float | None = None
    bj_amount: float | None = None
    core_main_net_inflow: float | None = None


class CrossMarketFlows(ResponsePayload):
    policy_note: str | None = None
    broad_etf_turnover: float | None = None
    margin_balance_est_yi: float | None = None
    margin_net_buy_est_yi: float | None = None
    margin_as_of: str | None = None
    northbound_turnover_share_est_pct: float | None = None
    # 业务层返回四位小数或缺数标识，保留展示精度及缺数语义。
    offshore_rmb_ref: str | None = None
    macro_status: str | None = None


class GetAnomalyAndCapitalResponse(ResponsePayload):
    data_status: str | None = None
    flow_source: str | None = None
    session: str | None = None
    source: str | None = None
    liquidity_overview: LiquidityOverview | None = None
    post_northbound_macro: CrossMarketFlows | None = None
    sector_resonances: list[SectorResonance] | None = None
    anomalies: list[AnomalyEvent] | None = None
    official_anomaly_explanations: list[OfficialAnomalyExplanation] | None = None
    sector_flows: list[SectorFlow] | None = None
    stock_inflow_top: list[StockFlow] | None = None
    stock_outflow_top: list[StockFlow] | None = None
    capital_divergences: list[StockFlow] | None = None


class GetSentimentAndLadderResponse(ResponsePayload):
    data_status: None | str = None
    trade_date: None | str = None
    session: str | None = None
    source: str | None = None
    lhb_trade_date: None | str = None
    prev_zt_status: None | str = None
    exclude_st: None | bool = None
    theme_lifecycles: None | list[dict[str, Any]] = None
    theme_height_matrix: ThemeHeightMatrix | None = None
    rebound_dragons: None | list[dict[str, Any]] = None
    sentiment: SentimentMetrics | None = None
    regulatory_watch: None | list[dict[str, Any]] = None
    official_limit_up_stats: None | dict[str, Any] = None
    official_abnormal_monitors: None | list[dict[str, Any]] = None
    ladder: list[BoardLevel] | None = None
    pools: DailyLimitPools | None = None
    dragon_tiger: list[dict[str, Any]] | None = None
    history: list[SentimentPoint] | None = Field(None, json_schema_extra={"chronological": True})


class GetDailyReviewResponse(ResponsePayload):
    trade_date: str | None = None
    is_historical_replay: None | bool = None
    is_intraday_preview: None | bool = None
    available_dates: None | list[str] = None
    session: str | None = None
    indices: list[dict[str, Any]] | None = None
    liquidity: dict[str, Any] | None = None
    post_northbound: dict[str, Any] | None = None
    sentiment: SentimentMetrics | None = None
    top_sectors: list[dict[str, Any]] | None = None
    ladder_summary: list[dict[str, Any]] | None = None
    dragon_tiger: list[dict[str, Any]] | None = None
    broad_etfs: list[QuoteSnapshot] | None = None
    next_day_watch_pool: list[dict[str, Any]] | None = None
    prev_watch_pool_realization: None | dict[str, Any] = None
    auction_benchmark: AuctionBenchmark | None = None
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


class AuctionCurvePoint(ResponsePayload):
    symbol: str
    trade_date: str
    tick_time: str
    price: float
    prev_close: float
    open_pct: float
    bid1_vol: float | None = None
    ask1_vol: float | None = None
    unmatched_bid_vol: float | None = None
    unmatched_ask_vol: float | None = None


class GetStockAuctionCurveResponse(ResponsePayload):
    symbol: str | None = None
    trade_date: str | None = None
    points: list[AuctionCurvePoint] | None = Field(None, json_schema_extra={"chronological": True})
    cancel_rate_pct: None | int | float = None
    last_30s_delta_pct: None | int | float = None
    has_fine_curve: bool | None = None


class GetPostMarketReplayResponse(ResponsePayload):
    as_of: str | None = None
    trade_date: str | None = None
    lhb_trade_date: None | str = None
    is_historical: bool | None = None
    available_replay_dates: list[str] | None = None
    sentiment: SentimentMetrics | None = None
    sentiment_intraday_curve: list[dict[str, Any]] | None = None
    replay_theme: str | None = None
    sector_evolution: list[dict[str, Any]] | None = None
    takeover_events: list[dict[str, Any]] | None = None
    resonance_events: list[dict[str, Any]] | None = None
    panic_reversals: list[dict[str, Any]] | None = None
    abnormal_suppress_radar: list[dict[str, Any]] | None = None
    lhb_seat_profiles: list[StockSeatProfile] | None = None
    replay_cockpit: GetSectorLinkageCompareResponse | None = None
    index_benchmark_curve: list[dict[str, Any]] | None = None
    high_recognition_watch_pool: list[dict[str, Any]] | None = None


class FocusMinuteArchive(ResponsePayload):
    trade_date: str
    symbols: int
    archived_symbols: int
    missing_symbols: list[str]
    bars_written: int


class TriggerEodFocus1MArchiveResponse(ResponsePayload):
    archive: FocusMinuteArchive
    genes: dict[str, Any] | None = None


class GetHotRankSnapshotResponse(ResponsePayload):
    items: list[dict[str, Any]]
    surges: list[dict[str, Any]] | None = None
    count: int | float


class GetLhbSeatProfilesResponse(ResponsePayload):
    trade_date: str | None = None
    count: int | float
    profiles: list[StockSeatProfile] | None = None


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
