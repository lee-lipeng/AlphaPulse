"""market 业务域响应契约。"""

from typing import Any, Literal

from pydantic import Field

from app.providers.base import EquityTurnover, IntradayTick, QuoteSnapshot
from app.schemas.intraday import IntradayGate
from app.schemas.response import CategoryKey, ResponsePayload


class LayerMetrics(ResponsePayload):
    quadrant: str | None = None
    open_rai: float | None = None
    real_10y_tips: float | None = None
    vix: float | None = None
    yen_carry_score: float | None = None
    fxi_20d_pct: float | None = None
    kweb_20d_pct: float | None = None
    black_swan_count: int | None = None
    etf_5d_flow_yi: float | None = None
    signal: str | None = None
    oi_pcr: float | None = None
    net_gex_yi: float | None = None
    cffex_im_net_chg: float | None = None
    cffex_if_net_chg: float | None = None
    im_basis_annualized_pct: float | None = None
    composite_temperature: float | None = None
    zone_label: str | None = None
    total_industries: int | None = None
    leading_count: int | None = None
    improving_count: int | None = None
    lagging_count: int | None = None
    crowded_count: int | None = None
    style_scissors_diff: float | None = None
    sentiment_score: float | None = None
    stage: str | None = None
    limit_up_count: int | None = None
    limit_down_count: int | None = None
    broken_board_rate: float | None = None
    max_board: int | None = None


class CrossMarketLayer(ResponsePayload):
    rank: int | None = None
    name: str
    available: bool | None = None
    score: float | None = None
    stance: str | None = None
    summary: str | None = None
    raw: LayerMetrics | None = None


class IndexQuote(QuoteSnapshot):
    sparkline: list[float] = Field(default_factory=list, json_schema_extra={"chronological": True})


class DeckSentiment(ResponsePayload):
    """独立的短线情绪指标，口径固定，不复用涨跌样本计数。"""

    exclude_st: bool
    max_board: int | None = None
    broken_board_rate: float | None = None
    prev_zt_premium: float | None = None
    sentiment_score: float | None = None
    sentiment_stage: str | None = None


class GetCoreIndicesResponse(ResponsePayload):
    sparklines_pending: bool = False
    quotes_pending: bool = False
    session: str | None = None
    is_live: bool | None = None
    source: str | None = None
    items: list[IndexQuote]


class GetMarketBreadthDistributionResponse(ResponsePayload):
    st_scope: Literal["含 ST", "剔除 ST"] = Field(description="本次涨跌统计的 ST 筛选口径，与实际剔除数量无关")
    median_pct_chg: float | None = None
    white_line_pct: float | None = None
    yellow_line_pct: float | None = None
    scissors_diff: float | None = None
    structure_label: str | None = None
    nuclear_drop_count: int | None = None
    sky_to_floor_count: int | None = None
    top5_pct_turnover_share: float | None = None
    crowding_warning: str | None = None
    as_of: str | None = Field(default=None, description="样本中最新的已核实行情时间，北京时间")
    source: str | None = None
    data_status: str | None = None
    snapshot_count: int = Field(ge=0, description="本次收到的股票快照数，不含指数和 ETF，不代表在市总数")
    limit_pool_matched_count: int = Field(ge=0, description="按代码、时间、现价与状态核对成功的东财专题池证券数，分布按本次快照计算")
    excluded_st_count: int = Field(ge=0, description="按当前筛选剔除的 ST 和 *ST 数")
    exclude_bse: bool
    excluded_bse_count: int = Field(ge=0, description="剔除 ST 后再按北交所筛选排除的数量")
    sample_count: int = Field(ge=0, description="纳入涨跌统计的数量，等于上涨、平盘、下跌之和")
    market_counts: dict[CategoryKey, int] | None = None
    source_counts: dict[CategoryKey, int] | None = None
    total_amount_yi: float | None = None
    invalid_quote_count: int = Field(ge=0, description="筛选后因价格、昨收、涨跌幅或量额无效排除的股票数")
    no_trade_count: int = Field(ge=0, description="筛选后按量额排除的无成交数，与其他剔除项互斥")
    no_trade_note: str = Field(description="无成交的认定条件和证据范围")
    up_count: int | float | None = None
    flat_count: int | float | None = None
    down_count: int | float | None = None
    up_ratio: int | float | None = None
    median_pct: int | float | None = None
    equal_weight_pct: int | float | None = None
    exclude_st: bool
    st_limit_up_count: None | int | float = None
    limit_up_count: int | float | None = None
    broken_board_count: int | float | None = Field(
        default=None, description="日内最高价触及涨停但当前未封住的样本数，不能推定曾有封单"
    )
    limit_down_count: int | float | None = None
    big_drawdown_count: int | float | None = None
    yellow_white_scissors: dict[str, Any] | None = None
    crowding: dict[str, Any] | None = None
    buckets: list[dict[str, Any]] | None = None


class TurnoverCounts(ResponsePayload):
    auction: int = 0
    after_hours: int = 0
    block: int = 0
    daily_total: int = 0


class TriggerEodLakeSyncResponse(ResponsePayload):
    source: str
    persisted_bars: int
    persisted_valuations: int
    existing_bars: int = Field(description="同日已有日线且未覆盖复权价格的标的数")
    corrected_turnovers: int = Field(description="已有日线中按同价收盘快照校准成交量额的标的数")
    turnover_changes: int = Field(default=0, description="本次新增或修订的成交分项行数")
    turnover_counts: TurnoverCounts | None = Field(default=None, description="本次各成交口径核验的证券数")
    no_trade_count: int = Field(ge=0, description="终盘股票快照中量额均未报正值的数量")
    no_trade_note: str = Field(description="无成交的认定条件和证据范围")
    invalid_bar_count: int
    rebased_count: int = Field(description="以完整前复权序列核验现金分红并补入收盘的标的数")
    rebased_symbols: list[str] = Field(description="完成前复权核验的标的代码，最多列出前 20 只")
    reference_mismatch_count: int = Field(description="行情昨收与本地基准不匹配，待核验复权数据的标的数")
    reference_mismatch_symbols: list[str] = Field(description="昨收基准不匹配的标的代码，最多列出前 20 只")
    synced_bars: int | float | None = None
    synced_valuations: int | float | None = None
    trade_date: str | None = None


class LakeCoverage(ResponsePayload):
    """行情各表覆盖日期。空串表示对应表尚无可核验记录。"""

    target_date: str
    indices_date: str
    missing_indices: list[str] = Field(description="目标交易日缺失的核心指数代码")
    daily_bars_full_date: str
    daily_bars_target_count: int
    turnover_target_count: int = Field(default=0, description="目标日有独立成交记录的证券数")
    szse_total_count: int = Field(default=0, description="深交所全天统计覆盖的股票数")
    szse_missing_total_count: int = Field(default=0, description="有分项但缺深交所全天统计的证券数")
    block_market_count: int = Field(default=0, description="有大宗成交披露的交易所数量，无记录不等于源故障")
    breadth_date: str
    breadth_sample_count: int = Field(default=0, description="目标日已满足市场宽度历史要求的 A 股数")
    breadth_required_count: int = Field(default=0, description="计算市场宽度所需最少有效样本数")
    breadth_min_bars: int = Field(default=0, description="每只股票至少需要的有效日线根数")
    sentiment_date: str
    etf_date: str
    options_date: str
    macro_date: str


class GetAutoSyncStatusResponse(ResponsePayload):
    state: str | None = None
    current_step: str | None = None
    last_sync_at: str | None = None
    last_reason: str | None = None
    last_error: str | None = None
    last_actions: list[str] | None = None
    latest_closed_day: str
    all_fresh: bool = Field(
        description="指数、全市场日线、宽度、情绪均覆盖目标日。ETF、期权、宏观以各自覆盖日期为准"
    )
    coverage: LakeCoverage


class GetStockRiskRadarResponse(ResponsePayload):
    symbol: str | None = None
    name: str | None = None
    risk_level: str | None = None
    label: str | None = None
    summary: str | None = None
    red_flags: list[str] | None = None
    yellow_flags: list[str] | None = None
    positive_catalysts: list[str] | None = None
    valuation: dict[str, Any] | None = None
    abnormal_monitor: None | dict[str, Any] = None
    announcements: list[dict[str, Any]] | None = None
    data_status: str | None = None
    structural_risks: dict[str, Any] | None = None



class EquityTurnoversResponse(ResponsePayload):
    trade_date: str
    items: list[EquityTurnover]
    missing_symbols: list[str]
    note: str


class GetBatchQuotesResponse(ResponsePayload):
    source: str | None = None
    session: str | None = None
    items: list[QuoteSnapshot]


class SearchSecuritiesResponse(ResponsePayload):
    items: list[dict[str, Any]]


class GetKlineWithIndicatorsResponse(ResponsePayload):
    symbol: str | None = None
    name: str | None = None
    board: str | None = None
    industry: str | None = None
    concepts: None | list[str] = None
    period: None | str = None
    adjust: str | None = None
    bar_source: str | None = None
    prev_close: None | int | float = None
    up_limit: None | int | float = None
    down_limit: None | int | float = None
    amplitude_pct: None | int | float = None
    vwap: None | int | float = None
    quote: QuoteSnapshot | None = None
    risk_radar: GetStockRiskRadarResponse | None = None
    news_events: None | list[dict[str, Any]] = None
    bars: list[dict[str, Any]] | None = Field(None, json_schema_extra={"chronological": True})
    indicators: dict[CategoryKey, list[float | None]] | None = Field(None, json_schema_extra={"chronological": True})
    plugin_indicators: None | list[dict[str, Any]] = Field(None, json_schema_extra={"local_only": True})
    vol_flags: None | list[None | str] = Field(None, json_schema_extra={"chronological": True})
    candle_tags: None | list[None | str] = Field(None, json_schema_extra={"chronological": True})
    td_seq: None | list[None | int | float] = Field(None, json_schema_extra={"chronological": True})
    unfilled_gaps: None | list[dict[str, Any]] = None
    divergences: None | list[dict[str, Any]] = None
    chip_summary: None | dict[str, Any] = None
    levels: None | dict[str, Any] = None
    vcp_analysis: None | dict[str, Any] = None
    wyckoff_flags: None | list[dict[str, Any]] = None
    rs_summary: None | dict[str, Any] = None
    signals: list[dict[str, Any]] | None = None


class SealPoint(ResponsePayload):
    time: str
    seal_amount: float
    is_sealed: bool
    price: float


class LargeOrderFlowPoint(ResponsePayload):
    time: str
    cum_net_wan: float
    is_big: bool


class GetIntradayTicksResponse(ResponsePayload):
    symbol: str
    source: str
    session: str
    trade_date: str | None
    data_status: Literal["reported", "price_volume_only", "empty", "unavailable", "unsupported"]
    note: str
    items: list[IntradayTick]
    large_buy_amount: float | None
    large_sell_amount: float | None
    large_net_amount: float | None
    seal_history: list[SealPoint]
    large_flow_curve: list[LargeOrderFlowPoint]


class GetStockTradePlanResponse(ResponsePayload):
    theme: str | None = None
    risk_level: str | None = None
    symbol: str | None = None
    name: str | None = None
    as_of: str | None = None
    current_price: int | float | None = None
    pct_chg: int | float | None = None
    verdict_code: str | None = None
    verdict_label: str | None = None
    verdict_tone: str | None = None
    gate_mode: str | None = None
    gate_score: int | float | None = None
    theme_position: str | None = None
    pullback_zone: list[float] = Field(min_length=2, max_length=2)
    pullback_basis: str | None = None
    breakout_trigger: dict[str, Any] | None = None
    stop_loss_price: int | float | None = None
    target_price_1: int | float | None = None
    risk_reward_ratio: int | float | None = None
    rr_warning: str | None = None
    t1_overnight_risk: dict[str, Any] | None = None
    reasons: list[str] | None = None


class RunPreTradeChecklistResponse(ResponsePayload):
    as_of: str | None = None
    symbol: str | None = None
    name: str | None = None
    entry_price: int | float | None = None
    stop_loss: int | float | None = None
    target_price: int | float | None = None
    risk_reward_ratio: int | float | None = None
    overhead_supply_pct: int | float | None = None
    supertrend_price: None | int | float = None
    supertrend_dir: None | int | float = None
    readiness_score: int | float | None = None
    block_count: int | float | None = None
    warn_count: int | float | None = None
    pass_count: int | float | None = None
    verdict: str | None = None
    verdict_tone: str | None = None
    checks: list[dict[str, Any]] | None = None


class GetMultiPeriodResonanceResponse(ResponsePayload):
    symbol: str | None = None
    summary: str | None = None
    items: list[dict[str, Any]]


class GetStockFundamentalsResponse(ResponsePayload):
    symbol: str | None = None
    is_equity: bool | None = None
    source: str | None = None
    financials_source: None | str = None
    valuation: None | dict[str, Any] = None
    financials: None | dict[str, Any] = None


class GetCommandDeckResponse(ResponsePayload):
    as_of: str | None = None
    session: str | None = None
    is_live: bool | None = None
    deck: dict[str, Any] | None = None
    gate: IntradayGate | None = None
    tilt_alert: None | dict[str, Any] = None
    indices: list[dict[str, Any]] | None = None
    sentiment: DeckSentiment | None = None
    portfolio_summary: dict[str, Any] | None = None
    top_signals: list[dict[str, Any]] | None = None
    watchlist_alerts: list[dict[str, Any]] | None = None
    event_risk_guard: None | dict[str, Any] = None
    cross_layer_summary: None | dict[str, Any] = None


class GetStockWorkspaceResponse(ResponsePayload):
    symbol: str | None = None
    kline: GetKlineWithIndicatorsResponse | None = None
    fundamentals: GetStockFundamentalsResponse | None = None
    resonance: GetMultiPeriodResonanceResponse | None = None
    trade_plan: GetStockTradePlanResponse | None = None
    account: dict[str, Any] | None = None
    hologram: None | dict[str, Any] = None


class GetHistoryRhymesResponse(ResponsePayload):
    symbol: str | None = None
    name: str | None = None
    window: int | float | None = None
    forward_days: None | int | float = None
    as_of: None | str = None
    available: bool | None = None
    message: None | str = None
    scanned_symbols: None | int | float = None
    scanned_windows: None | int | float = None
    current_dates: None | list[str] = None
    current_path: list[int | float] | None = None
    matches: list[dict[str, Any]] | None = None
    stats: dict[str, Any] | None = None


class GetSameThemeLeadersResponse(ResponsePayload):
    concept: str | None = None
    focus_symbol: str | None = None
    focus_rank: None | int | float = None
    related_concepts: list[str] | None = None
    total_peers: int | float | None = None
    up_ratio_pct: int | float | None = None
    leader: None | dict[str, Any] = None
    items: list[dict[str, Any]]


class GetDeepMarketInsightResponse(ResponsePayload):
    as_of: str | None = None
    trade_date: str | None = None
    lookback_days: int | float | None = None
    stance_tag: str | None = None
    stance_tone: str | None = None
    headline: str | None = None
    divergence: dict[str, Any] | None = None
    index_trend: dict[str, Any] | None = None
    sentiment_cycle: dict[str, Any] | None = None
    theme_continuity: dict[str, Any] | None = None
    smart_money: dict[str, Any] | None = None
    insights: list[dict[str, Any]] | None = None
    playbook: dict[str, Any] | None = None
    series: list[dict[str, Any]] | None = None
    data_quality: None | dict[str, Any] = None


class TriggerReconcileSentimentResponse(ResponsePayload):
    purged_corrupt: int | float | None = None
    reconciled_official: int | float | None = None
    reconciled_lake: int | float | None = None
    total_verified: int | float | None = None
    latest_date: str | None = None


class GetCrossLayerResonanceResponse(ResponsePayload):
    as_of: str | None = None
    composite_score: int | float | None = None
    regime_code: str | None = None
    regime_label: str | None = None
    bull_layer_count: int | float | None = None
    bear_layer_count: int | float | None = None
    available_layer_count: int | float | None = None
    headline: str | None = None
    layers: list[CrossMarketLayer] | None = None
    divergences: list[dict[str, Any]] | None = None
    event_risk_guard: None | dict[str, Any] = None


class GetStockHologramResponse(ResponsePayload):
    symbol: str | None = None
    name: str | None = None
    industry: str | None = None
    macro_profile: dict[str, Any] | None = None
    global_quadrant: str | None = None
    composite_score: int | float | None = None
    bull_dim_count: int | float | None = None
    bear_dim_count: int | float | None = None
    verdict: str | None = None
    verdict_tone: str | None = None
    action_note: str | None = None
    dimensions: list[dict[str, Any]] | None = None
    portfolio_impact: dict[str, Any] | None = None


class HistoricalAnalogue(ResponsePayload):
    match_date: str
    similarity_pct: float
    snapshot: dict[CategoryKey, float]
    forward_returns_pct: dict[CategoryKey, float | None] = Field(
        description="按资产记录匹配日后 forward_days 个交易日的收益率（%），缺少完整窗口时为空",
    )


class ForwardReturnStats(ResponsePayload):
    samples: int
    win_rate_pct: float
    median_ret_pct: float
    avg_ret_pct: float


class GetMacroMarketAnaloguesResponse(ResponsePayload):
    available: bool | None = None
    reason: None | str = None
    current_date: None | str = None
    forward_days: int
    active_features: list[str] | None = None
    current_snapshot: dict[CategoryKey, float] | None = None
    matches: list[HistoricalAnalogue]
    forward_summary: dict[CategoryKey, ForwardReturnStats]
