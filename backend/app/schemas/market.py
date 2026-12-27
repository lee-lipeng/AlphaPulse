"""market 业务域响应契约。"""

from typing import Any

from pydantic import Field

from app.schemas.response import ResponsePayload


class GetCoreIndicesResponse(ResponsePayload):
    sparklines_pending: bool = False
    quotes_pending: bool = False
    session: str | None = None
    is_live: bool | None = None
    source: str | None = None
    items: list[dict[str, Any]]


class GetMarketBreadthDistributionResponse(ResponsePayload):
    as_of: str | None = None
    source: str | None = None
    data_status: str | None = None
    sample_count: int | float | None = None
    market_counts: dict[str, int] | None = None
    source_counts: dict[str, int] | None = None
    total_amount_yi: float | None = None
    suspended_count: int | float | None = None
    up_count: int | float | None = None
    flat_count: int | float | None = None
    down_count: int | float | None = None
    up_ratio: int | float | None = None
    median_pct: int | float | None = None
    equal_weight_pct: int | float | None = None
    exclude_st: None | bool = None
    st_limit_up_count: None | int | float = None
    limit_up_count: int | float | None = None
    broken_board_count: int | float | None = None
    limit_down_count: int | float | None = None
    big_drawdown_count: int | float | None = None
    yellow_white_scissors: dict[str, Any] | None = None
    crowding: dict[str, Any] | None = None
    buckets: list[dict[str, Any]] | None = None


class TriggerEodLakeSyncResponse(ResponsePayload):
    synced_bars: int | float | None = None
    synced_valuations: int | float | None = None
    trade_date: str | None = None


class GetAutoSyncStatusResponse(ResponsePayload):
    state: str | None = None
    current_step: str | None = None
    last_sync_at: str | None = None
    last_reason: str | None = None
    last_error: str | None = None
    last_actions: list[str] | None = None
    latest_closed_day: str | None = None
    all_fresh: bool | None = None
    coverage: dict[str, Any] | None = None


class TriggerAutoSyncNowResponse(ResponsePayload):
    state: str | None = None
    current_step: str | None = None
    last_sync_at: str | None = None
    last_reason: str | None = None
    last_error: str | None = None
    last_actions: list[str] | None = None
    latest_closed_day: str | None = None
    all_fresh: bool | None = None
    coverage: dict[str, Any] | None = None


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


class GetBatchQuotesResponse(ResponsePayload):
    source: str | None = None
    session: str | None = None
    items: list[dict[str, Any]]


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
    quote: None | dict[str, Any] = None
    risk_radar: None | dict[str, Any] = None
    news_events: None | list[dict[str, Any]] = None
    bars: list[dict[str, Any]] | None = None
    indicators: dict[str, Any] | None = None
    plugin_indicators: None | list[dict[str, Any]] = None
    vol_flags: None | list[None | str] = None
    candle_tags: None | list[None | str] = None
    td_seq: None | list[None | int | float] = None
    unfilled_gaps: None | list[dict[str, Any]] = None
    divergences: None | list[dict[str, Any]] = None
    chip_summary: None | dict[str, Any] = None
    levels: None | dict[str, Any] = None
    vcp_analysis: None | dict[str, Any] = None
    wyckoff_flags: None | list[dict[str, Any]] = None
    rs_summary: None | dict[str, Any] = None
    signals: list[dict[str, Any]] | None = None


class GetIntradayTicksResponse(ResponsePayload):
    symbol: str | None = None
    source: str | None = None
    session: str | None = None
    items: list[dict[str, Any]]
    large_buy_amount: int | float | None = None
    large_sell_amount: int | float | None = None
    large_net_amount: int | float | None = None
    seal_history: None | list[dict[str, Any]] = None
    large_flow_curve: None | list[dict[str, Any]] = None


class GetStockTradePlanResponse(ResponsePayload):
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
    gate: None | dict[str, Any] = None
    tilt_alert: None | dict[str, Any] = None
    indices: list[dict[str, Any]] | None = None
    breadth: dict[str, Any] | None = None
    portfolio_summary: dict[str, Any] | None = None
    top_signals: list[dict[str, Any]] | None = None
    watchlist_alerts: list[dict[str, Any]] | None = None
    event_risk_guard: None | dict[str, Any] = None
    cross_layer_summary: None | dict[str, Any] = None


class GetStockWorkspaceResponse(ResponsePayload):
    symbol: str | None = None
    kline: dict[str, Any] | None = None
    fundamentals: None | dict[str, Any] = None
    resonance: None | dict[str, Any] = None
    trade_plan: None | dict[str, Any] = None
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
    layers: list[dict[str, Any]] | None = None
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


class GetMacroMarketAnaloguesResponse(ResponsePayload):
    available: bool | None = None
    reason: None | str = None
    current_date: None | str = None
    forward_days: None | int | float = None
    active_features: list[str] | None = None
    current_snapshot: None | dict[str, Any] = None
    matches: list[dict[str, Any]] | None = None
    forward_summary: dict[str, Any] | None = None
