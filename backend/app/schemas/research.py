"""research 业务域响应契约。"""

from typing import Any

from app.schemas.response import ResponsePayload


class GetTrendOverviewResponse(ResponsePayload):
    as_of: str | None = None
    market_regime: str | None = None
    leading_style: str | None = None
    sh_phase: str | None = None
    breadth: dict[str, Any] | None = None
    breadth_history: list[dict[str, Any]] | None = None
    index_trends: list[dict[str, Any]] | None = None
    style_matrix: list[dict[str, Any]] | None = None
    industry_rrg: None | list[dict[str, Any]] = None
    macro_overview: None | dict[str, Any] = None
    crowding_overview: None | dict[str, Any] = None
    lake_hydration: None | dict[str, Any] = None


class GetMacroTimingOverviewResponse(ResponsePayload):
    as_of: str | None = None
    data_status: str | None = None
    global_anchors: list[dict[str, Any]] | None = None
    mapping_hints: list[str] | None = None
    erp: dict[str, Any] | None = None
    futures_basis: list[dict[str, Any]] | None = None
    im_basis_warning: str | None = None
    stock_bond_seesaw: dict[str, Any] | None = None


class GetMarketCycleResonanceResponse(ResponsePayload):
    as_of: str | None = None
    temperature_score: int | float | None = None
    regime_code: str | None = None
    regime_label: str | None = None
    position_advice: str | None = None
    resonance_alerts: list[str] | None = None
    dimensions: list[dict[str, Any]] | None = None


class GetLeftRightAnalysisResponse(ResponsePayload):
    symbol: str | None = None
    name: str | None = None
    theme: str | None = None
    source: str | None = None
    price: int | float | None = None
    close_price: None | int | float = None
    post_trigger_pnl_pct: None | int | float = None
    pct_chg: int | float | None = None
    verdict: str | None = None
    verdict_detail: str | None = None
    left_side: dict[str, Any] | None = None
    right_side: dict[str, Any] | None = None
    metrics: dict[str, Any] | None = None
    radar: list[dict[str, Any]] | None = None
    risk_radar: None | dict[str, Any] = None
    position_sizing: None | dict[str, Any] = None
    order_book: None | dict[str, Any] = None


class GetNationalEtfOverviewResponse(ResponsePayload):
    data_status: None | str = None
    holdings_status: None | str = None
    as_of: str | None = None
    shares_as_of: None | str = None
    source: str | None = None
    focus_symbol: str | None = None
    focus_index_name: None | str = None
    window_days: None | int | float = None
    history_coverage: None | dict[str, Any] = None
    formula_note: str | None = None
    summary: dict[str, Any] | None = None
    volume_analysis: None | dict[str, Any] = None
    index_aggregates: None | list[dict[str, Any]] = None
    etf_matrix: list[dict[str, Any]] | None = None
    focus_series: list[dict[str, Any]] | None = None
    focus_index_series: None | list[dict[str, Any]] = None
    all_broad_series: None | list[dict[str, Any]] = None
    intervention_monitor: dict[str, Any] | None = None
    deep_analysis: None | dict[str, Any] = None
    national_holdings: list[dict[str, Any]] | None = None
    report_periods: None | list[str] = None
    active_report_period: None | str = None
    holdings_timeline: None | list[dict[str, Any]] = None
    holder_categories: list[str] | None = None


class GetNewsFeedResponse(ResponsePayload):
    stats: dict[str, Any] | None = None
    source_counts: None | dict[str, Any] = None
    category_counts: None | dict[str, Any] = None
    available_sources: None | list[str] = None
    available_categories: None | list[str] = None
    items: list[dict[str, Any]]
    updated_at: str | None = None


class ListScreenerStrategiesResponse(ResponsePayload):
    strategies: list[dict[str, Any]] | None = None
    counts: dict[str, int] | None = None
    field_catalog: list[dict[str, Any]] | None = None
    universe_size: int | float | None = None
    lake_hydration: None | dict[str, Any] = None
    multifactor_presets: None | list[dict[str, Any]] = None


class RunScreenerResponse(ResponsePayload):
    as_of: str | None = None
    source: str | None = None
    strategy_id: str | None = None
    strategy_name: str | None = None
    strategy_description: str | None = None
    dsl: None | dict[str, Any] = None
    scanned_count: int | float | None = None
    matched_count: int | float | None = None
    matches: list[dict[str, Any]] | None = None
    validation: None | dict[str, Any] = None


class GetMacroAdaptiveScreenerProfileResponse(ResponsePayload):
    regime_style: str | None = None
    preset_name: str | None = None
    global_quadrant: str | None = None
    real_10y_tips: None | int | float = None
    open_rai_score: None | int | float = None
    domestic_cycle_temp: None | int | float = None
    rationale: str | None = None
    standardize: str | None = None
    industry_neutral: bool | None = None
    factors: list[dict[str, Any]] | None = None
    recommended_filters: dict[str, Any] | None = None
    strong_rrg_industries: list[str] | None = None


class RunMultifactorScreenerResponse(ResponsePayload):
    as_of: str | None = None
    source: str | None = None
    preset_name: str | None = None
    standardize: str | None = None
    industry_neutral: bool | None = None
    universe_scope: None | str = None
    scanned_count: int | float | None = None
    matched_count: int | float | None = None
    cross_module_filters: None | dict[str, Any] = None
    matches: list[dict[str, Any]] | None = None


class SaveCustomStrategyResponse(ResponsePayload):
    strategy_id: str | None = None
    name: str | None = None
    category: str | None = None
    description: str | None = None
    dsl: dict[str, Any] | None = None
    source: str | None = None
    library_type: str | None = None
    library_label: str | None = None
    origin: str | None = None
    origin_label: str | None = None
    nl_prompt: str | None = None
    backtest_summary: dict[str, Any] | None = None
    saved: bool | None = None
    updated: bool | None = None


class DeleteCustomStrategyResponse(ResponsePayload):
    deleted: bool | None = None
    strategy_id: str | None = None


class CalculatePositionSizeResponse(ResponsePayload):
    symbol: str | None = None
    capital: int | float | None = None
    risk_pct: int | float | None = None
    entry_price: int | float | None = None
    stop_loss_price: int | float | None = None
    target_price: None | int | float = None
    stop_distance_pct: int | float | None = None
    friction_rate_pct: int | float | None = None
    suggested_shares: int | float | None = None
    suggested_lots: int | float | None = None
    position_value: int | float | None = None
    position_weight_pct: int | float | None = None
    max_risk_budget_yuan: int | float | None = None
    actual_max_loss_yuan: int | float | None = None
    actual_risk_pct: int | float | None = None
    risk_reward_ratio: None | int | float = None
    expected_profit_yuan: None | int | float = None
    capped_by_weight: bool | None = None
    lot_rule: str | None = None
    warnings: list[str] | None = None


class GetSimulatedPortfolioResponse(ResponsePayload):
    total_capital: int | float | None = None
    total_market_value: int | float | None = None
    cash_available: int | float | None = None
    total_exposure_pct: int | float | None = None
    regime_cap_pct: int | float | None = None
    total_unrealized_pnl: int | float | None = None
    total_return_on_capital_pct: int | float | None = None
    position_count: int | float | None = None
    positions: list[dict[str, Any]] | None = None
    theme_exposure: list[dict[str, Any]] | None = None
    discipline_warnings: list[str] | None = None
    exit_coach: None | list[dict[str, Any]] = None
    concentration_report: None | dict[str, Any] = None
    quant_risk: None | dict[str, Any] = None
    compliance_note: str | None = None


class GetPortfolioExitCoachResponse(ResponsePayload):
    count: int
    items: list[dict[str, Any]]


class UpsertSimulatedPositionResponse(ResponsePayload):
    total_capital: int | float | None = None
    total_market_value: int | float | None = None
    cash_available: int | float | None = None
    total_exposure_pct: int | float | None = None
    regime_cap_pct: int | float | None = None
    total_unrealized_pnl: int | float | None = None
    total_return_on_capital_pct: int | float | None = None
    position_count: int | float | None = None
    positions: list[dict[str, Any]] | None = None
    theme_exposure: list[dict[str, Any]] | None = None
    discipline_warnings: list[str] | None = None
    exit_coach: None | list[dict[str, Any]] = None
    concentration_report: None | dict[str, Any] = None
    quant_risk: None | dict[str, Any] = None
    compliance_note: str | None = None


class PatchSimulatedPositionResponse(ResponsePayload):
    total_capital: int | float | None = None
    total_market_value: int | float | None = None
    cash_available: int | float | None = None
    total_exposure_pct: int | float | None = None
    regime_cap_pct: int | float | None = None
    total_unrealized_pnl: int | float | None = None
    total_return_on_capital_pct: int | float | None = None
    position_count: int | float | None = None
    positions: list[dict[str, Any]] | None = None
    theme_exposure: list[dict[str, Any]] | None = None
    discipline_warnings: list[str] | None = None
    exit_coach: None | list[dict[str, Any]] = None
    concentration_report: None | dict[str, Any] = None
    quant_risk: None | dict[str, Any] = None
    compliance_note: str | None = None


class DeleteSimulatedPositionResponse(ResponsePayload):
    total_capital: int | float | None = None
    total_market_value: int | float | None = None
    cash_available: int | float | None = None
    total_exposure_pct: int | float | None = None
    regime_cap_pct: int | float | None = None
    total_unrealized_pnl: int | float | None = None
    total_return_on_capital_pct: int | float | None = None
    position_count: int | float | None = None
    positions: list[dict[str, Any]] | None = None
    theme_exposure: list[dict[str, Any]] | None = None
    discipline_warnings: list[str] | None = None
    exit_coach: None | list[dict[str, Any]] = None
    concentration_report: None | dict[str, Any] = None
    quant_risk: None | dict[str, Any] = None
    compliance_note: str | None = None


class UpdatePortfolioCapitalResponse(ResponsePayload):
    total_capital: int | float | None = None
    total_market_value: int | float | None = None
    cash_available: int | float | None = None
    total_exposure_pct: int | float | None = None
    regime_cap_pct: int | float | None = None
    total_unrealized_pnl: int | float | None = None
    total_return_on_capital_pct: int | float | None = None
    position_count: int | float | None = None
    positions: list[dict[str, Any]] | None = None
    theme_exposure: list[dict[str, Any]] | None = None
    discipline_warnings: list[str] | None = None
    exit_coach: None | list[dict[str, Any]] = None
    concentration_report: None | dict[str, Any] = None
    quant_risk: None | dict[str, Any] = None
    compliance_note: str | None = None


class AdoptStockTradePlanResponse(ResponsePayload):
    adopted: bool | None = None
    symbol: str | None = None
    name: str | None = None
    actions: list[str] | None = None


class GetMonthlyReviewCalendarResponse(ResponsePayload):
    year: int | float | None = None
    month: int | float | None = None
    first_weekday: int | float | None = None
    summary: dict[str, Any] | None = None
    days: list[dict[str, Any]] | None = None
    insights: list[dict[str, Any]] | None = None


class ListTradeExecutionsResponse(ResponsePayload):
    items: list[dict[str, Any]]
    count: int | float


class RecordTradeExecutionResponse(ResponsePayload):
    recorded: bool | None = None
    execution: dict[str, Any] | None = None


class ImportTradeExecutionsCsvResponse(ResponsePayload):
    imported: int | float | None = None
    parsed_total: int | float | None = None
    skipped_duplicates: int | float | None = None
    skipped_non_trade: int | float | None = None
    skipped_invalid: int | float | None = None
    detected_columns: dict[str, Any] | None = None
    errors: list[str] | None = None


class PatchTradeExecutionResponse(ResponsePayload):
    updated: bool | None = None
    id: int | float | None = None


class DeleteTradeExecutionResponse(ResponsePayload):
    deleted: bool | None = None
    id: int | float | None = None


class GetPortfolioPerformanceAnalyticsResponse(ResponsePayload):
    as_of: str | None = None
    initial_capital: int | float | None = None
    has_executions: bool | None = None
    summary: dict[str, Any] | None = None
    equity_curve: list[dict[str, Any]] | None = None
    closed_trade_diagnostics: list[dict[str, Any]] | None = None
    strategy_attribution: list[dict[str, Any]] | None = None
    stage_attribution: list[dict[str, Any]] | None = None
    environment_attribution: None | dict[str, Any] = None
    behavior_diagnostics: list[str] | None = None


class RunStrategyPortfolioBacktestResponse(ResponsePayload):
    as_of: str | None = None
    strategy_id: None | str = None
    strategy_name: str | None = None
    strategy_source: None | str = None
    status: str | None = None
    message: None | str = None
    params: None | dict[str, Any] = None
    summary: None | dict[str, Any] = None
    equity_curve: list[dict[str, Any]] | None = None
    regime_breakdown: list[dict[str, Any]] | None = None
    multi_regime_breakdown: None | dict[str, Any] = None
    trades: list[dict[str, Any]] | None = None


class RunStrategyParameterHeatmapResponse(ResponsePayload):
    as_of: str | None = None
    strategy_id: None | str = None
    strategy_name: str | None = None
    status: str | None = None
    message: None | str = None
    stop_loss_values: list[int | float] | None = None
    hold_days_values: list[int | float] | None = None
    positive_cell_ratio_pct: None | int | float = None
    avg_return_pct: None | int | float = None
    best_cell: None | dict[str, Any] = None
    robustness: None | str = None
    diagnosis: None | str = None
    cells: list[dict[str, Any]] | None = None


class RunStrategyWalkForwardResponse(ResponsePayload):
    as_of: str | None = None
    strategy_id: None | str = None
    strategy_name: str | None = None
    status: str | None = None
    message: None | str = None
    summary: None | dict[str, Any] = None
    folds: list[dict[str, Any]] | None = None
    oos_equity_curve: list[dict[str, Any]] | None = None
