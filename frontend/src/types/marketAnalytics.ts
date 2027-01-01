import type { PortfolioExecutionBasis } from "./marketMacroIndicators";
import type { OptionWallItem, CffexInstitutionsSummary, CffexBrokerPositionItem } from "./marketIntraday";

export interface StockMarginDailyItem {
  trade_date: string;
  close: number | null;
  pct_chg: number | null;
  rz_balance_yi: number;
  rz_buy_wan: number;
  rz_repay_wan: number;
  rz_net_buy_wan: number;
  rz_net_buy_3d_wan: number;
  rz_net_buy_5d_wan: number;
  rz_net_buy_10d_wan: number;
  rz_balance_ratio_pct: number;
  rq_balance_wan: number;
  rq_remain_shares: number;
  rq_sell_shares: number;
  rq_repay_shares: number;
  rq_net_sell_shares: number;
  rq_net_sell_5d_shares: number;
  rz_rq_diff_yi: number;
}

export interface StockOrgLhbRecord {
  trade_date: string;
  close: number | null;
  pct_chg: number | null;
  buy_count: number;
  sell_count: number;
  buy_amt_wan: number;
  sell_amt_wan: number;
  net_buy_wan: number;
  net_ratio_pct: number;
  reason: string;
}

export interface StockCapitalProfile {
  profile_code: string;
  label: string;
  tone: "ok" | "warn" | "danger" | "muted" | string;
  risk_warning: string;
  evidences: string[];
}

export interface StockDerivativesFusionResponse {
  as_of: string;
  symbol: string;
  name: string;
  board: string;
  price: number;
  pct_chg: number;
  circ_mv_yi: number | null;
  disclosure: string;
  mapping: {
    match_mode: string;
    match_reason: string;
    anchor_etf: string;
    anchor_etf_name: string;
    anchor_index: string;
    cffex_futures: string;
    cffex_option: string;
    style: string;
  };
  beta_linkage: {
    beta_20d: number | null;
    corr_20d: number | null;
    beta_60d: number | null;
    corr_60d: number | null;
    sample_days_60d: number;
  };
  fusion: {
    score: number;
    regime: string;
    stance: "bullish" | "mild_bull" | "neutral" | "mild_bear" | "bearish";
    bull_factors: string[];
    bear_factors: string[];
    divergence_alerts: string[];
  };
  capital_profile?: StockCapitalProfile | null;
  stock_margin: {
    is_margin_eligible: boolean;
    latest: StockMarginDailyItem | null;
    history: StockMarginDailyItem[];
  };
  stock_org_lhb: {
    summary: {
      appearances: number;
      total_buy_yi: number;
      total_sell_yi: number;
      total_net_buy_yi: number;
      latest_date: string | null;
    };
    records: StockOrgLhbRecord[];
  };
  anchor_option: {
    underlying: string;
    name: string;
    spot_price: number | null;
    spot_pct_chg: number | null;
    selected_expiry_month: string | null;
    days_left: number | null;
    volume_pcr: number | null;
    oi_pcr: number | null;
    total_oi: number | null;
    atm_iv_pct: number | null;
    iv_skew_pct: number | null;
    qvix: number | null;
    max_pain: number | null;
    max_pain_distance_pct: number | null;
    call_walls: OptionWallItem[];
    put_walls: OptionWallItem[];
    net_gex_yi: number | null;
    gex_regime: string | null;
  };
  anchor_cffex_futures: {
    product: string;
    trade_date: string | null;
    summary: CffexInstitutionsSummary | null;
    key_brokers: CffexBrokerPositionItem[];
  };
  anchor_cffex_option: {
    product: string;
    trade_date: string | null;
    summary: CffexInstitutionsSummary | null;
    key_brokers: CffexBrokerPositionItem[];
  };
}

// === V4 散户交易策略工作台增强类型（五维共振灯 / 买前体检 / 净值MAE-MFE / 组合回测 / 数据湖体检 / 专属简报） ===

export interface MarketCycleDimension {
  id: string;
  name: string;
  weight_pct: number;
  temperature: number;
  signal: string;
  detail: string;
}

export interface MarketCycleResonanceResponse {
  as_of: string;
  temperature_score: number;
  regime_code: "golden_pit" | "accumulation" | "neutral" | "crowded" | "overheated_top" | string;
  regime_label: string;
  position_advice: string;
  resonance_alerts: string[];
  dimensions: MarketCycleDimension[];
}

export interface PreTradeCheckItem {
  id: string;
  title: string;
  status: "pass" | "warn" | "block";
  summary: string;
}

export interface PreTradeChecklistResponse {
  as_of: string;
  symbol: string;
  name: string;
  entry_price: number;
  stop_loss: number;
  target_price: number;
  risk_reward_ratio: number;
  overhead_supply_pct: number;
  supertrend_price: number | null;
  supertrend_dir: number | null;
  readiness_score: number;
  block_count: number;
  warn_count: number;
  pass_count: number;
  verdict: string;
  verdict_tone: "ok" | "accent" | "warn" | "danger" | string;
  checks: PreTradeCheckItem[];
}

export interface TradeExecutionItem {
  id: number;
  trade_date: string;
  symbol: string;
  name: string;
  side: "buy" | "sell" | "t_buy" | "t_sell";
  price: number;
  shares: number;
  amount_yuan: number;
  fee_yuan: number;
  strategy_tag: string;
  market_stage: string;
  thesis: string;
  cost_basis_before: number | null;
  initial_stop_loss?: number | null;
  realized_pnl_yuan: number | null;
  realized_pnl_pct: number | null;
}

export interface TradeExecutionImportResponse {
  imported: number;
  parsed_total: number;
  skipped_duplicates: number;
  skipped_non_trade: number;
  skipped_invalid: number;
  detected_columns: Record<string, string>;
  errors: string[];
}

export interface WatchlistImportResponse {
  group_name: string;
  parsed_count: number;
  added_count: number;
  skipped_count: number;
  added: Array<{ symbol: string; name: string }>;
}

export interface PortfolioEquityPoint {
  trade_date: string;
  equity: number;
  return_pct: number;
  benchmark_return_pct: number | null;
  drawdown_pct: number;
}

export interface ClosedTradeDiagnostic {
  symbol: string;
  name: string;
  open_date: string;
  close_date: string;
  entry_price: number;
  exit_price: number;
  initial_stop_loss?: number | null;
  shares: number;
  pnl_yuan: number;
  pnl_pct: number;
  r_multiple?: number | null;
  mae_pct: number;
  mfe_pct: number;
  post5_rebound_pct: number | null;
  strategy_tag: string;
  market_stage: string;
}

export interface PortfolioAttributionRow {
  label: string;
  trades: number;
  win_rate_pct: number;
  avg_pnl_pct: number;
  expectancy_pct?: number;
  profit_factor?: number | null;
  avg_r_multiple?: number | null;
  avg_mae_pct?: number;
  avg_mfe_pct?: number;
  total_pnl_yuan: number;
}

export interface PortfolioAnalyticsResponse {
  as_of: string;
  initial_capital: number;
  has_executions: boolean;
  summary: {
    execution_count: number;
    closed_trades: number;
    win_rate_pct: number;
    profit_loss_ratio: number | null;
    profit_factor?: number | null;
    expectancy_pct?: number;
    avg_r_multiple?: number | null;
    r_sample_count?: number;
    avg_win_pct: number;
    avg_loss_pct: number;
    total_realized_pnl_yuan: number;
    total_return_pct: number;
    max_drawdown_pct: number;
    sharpe_ratio: number | null;
    avg_mae_pct: number;
    avg_mfe_pct: number;
  };
  equity_curve: PortfolioEquityPoint[];
  closed_trade_diagnostics: ClosedTradeDiagnostic[];
  strategy_attribution: PortfolioAttributionRow[];
  stage_attribution: PortfolioAttributionRow[];
  environment_attribution?: {
    sentiment_regime: PortfolioAttributionRow[];
    breadth_regime: PortfolioAttributionRow[];
    global_vix_regime: PortfolioAttributionRow[];
  };
  behavior_diagnostics: string[];
}

export interface StrategyBacktestTrade {
  symbol: string;
  entry_date: string;
  exit_date: string;
  entry_price: number;
  exit_price: number;
  shares: number;
  hold_days: number;
  pnl_yuan: number;
  pnl_pct: number;
  exit_reason: string;
  entry_regime: string;
}

export interface MultiFactorWeightItem {
  field: string;
  weight: number;
  direction: "asc" | "desc";
}

export interface MultiFactorPreset {
  preset_id: string;
  name: string;
  description: string;
  standardize: "rank" | "zscore";
  industry_neutral: boolean;
  factors: MultiFactorWeightItem[];
}

export interface MultiFactorMatchItem {
  symbol: string;
  name: string;
  theme: string;
  price: number;
  pct_chg: number;
  ret_5d: number;
  ret_20d: number;
  rps20: number;
  rps60: number | null;
  drawdown_60d: number | null;
  volume_ratio: number;
  turnover_rate: number;
  rsi14: number;
  bias20: number;
  amount_yi: number;
  pe_ttm: number | null;
  pb: number | null;
  score: number;
  reasons: string[];
  macro_alignment?: string;
  rrg_quadrant?: string;
  factor_contributions: Array<{
    field: string;
    label: string;
    raw_value: number | null;
    std_score: number;
    weight_pct: number;
  }>;
}

export interface MacroAdaptiveScreenerProfile {
  regime_style: string;
  preset_name: string;
  global_quadrant: string;
  real_10y_tips: number | null;
  open_rai_score: number | null;
  domestic_cycle_temp: number | null;
  rationale: string;
  standardize: "rank" | "zscore";
  industry_neutral: boolean;
  factors: MultiFactorWeightItem[];
  recommended_filters: {
    exclude_red_risk: boolean;
    only_rrg_strong: boolean;
    macro_tailwind_boost: boolean;
  };
  strong_rrg_industries: string[];
}

export interface MacroMarketAnaloguesResponse {
  available: boolean;
  reason?: string;
  current_date: string | null;
  forward_days: number;
  active_features: string[];
  current_snapshot?: Record<string, number>;
  matches: Array<{
    match_date: string;
    similarity_pct: number;
    snapshot: Record<string, number>;
    forward_returns_pct: Record<string, number | null>;
  }>;
  forward_summary: Record<
    string,
    {
      samples: number;
      win_rate_pct: number;
      median_ret_pct: number;
      avg_ret_pct: number;
    }
  >;
}

export interface MultiFactorScoreResponse {
  as_of: string;
  source: string;
  preset_name: string;
  standardize: "rank" | "zscore";
  industry_neutral: boolean;
  universe_scope?: string;
  scanned_count: number;
  matched_count: number;
  cross_module_filters?: {
    exclude_red_risk: boolean;
    red_risk_excluded_count: number;
    only_rrg_strong: boolean;
    rrg_filtered_count: number;
    macro_tailwind_boost: boolean;
    global_quadrant: string;
  };
  matches: MultiFactorMatchItem[];
}

export interface StrategyBacktestResponse {
  as_of: string;
  strategy_id?: string;
  strategy_name: string;
  strategy_source?: "builtin" | "plugin" | "custom" | "custom_dsl" | string;
  status: "ok" | "insufficient_data" | string;
  message?: string;
  params?: PortfolioExecutionBasis & {
    days: number;
    universe_tested: number;
    valuation_covered_symbols?: number;
    capital_flow_covered_symbols?: number;
    cross_sectional_rps?: boolean;
    board_aware_limits?: boolean;
    max_positions: number;
    stop_loss_pct: number;
    trailing_trigger_pct: number;
    trailing_drawdown_pct: number;
    max_hold_days: number;
    fixed_horizon_only?: boolean;
    use_market_gate: boolean;
    use_macro_vix_gate?: boolean;
    initial_capital: number;
  };
  summary: {
    total_return_pct: number;
    benchmark_return_pct: number | null;
    excess_return_pct: number | null;
    annualized_return_pct: number;
    max_drawdown_pct: number;
    sharpe_ratio: number | null;
    calmar_ratio: number | null;
    total_trades: number;
    open_positions?: number;
    skipped_open_limit?: number;
    win_rate_pct: number;
    profit_loss_ratio: number | null;
    avg_win_pct: number;
    avg_loss_pct: number;
    final_equity: number;
  } | null;
  equity_curve: PortfolioEquityPoint[];
  regime_breakdown: Array<{
    regime: string;
    trades: number;
    win_rate_pct: number;
    avg_pnl_pct: number;
  }>;
  multi_regime_breakdown?: {
    breadth: Array<{ regime: string; trades: number; win_rate_pct: number; avg_pnl_pct: number }>;
    sentiment: Array<{ regime: string; trades: number; win_rate_pct: number; avg_pnl_pct: number }>;
    global_vix: Array<{ regime: string; trades: number; win_rate_pct: number; avg_pnl_pct: number }>;
  };
  trades: StrategyBacktestTrade[];
}

export interface BacktestHeatmapCell {
  stop_loss_pct: number;
  max_hold_days: number;
  total_return_pct: number;
  excess_return_pct: number | null;
  max_drawdown_pct: number;
  sharpe_ratio: number | null;
  win_rate_pct: number;
  total_trades: number;
}

export interface BacktestHeatmapResponse {
  as_of: string;
  strategy_id?: string;
  strategy_name: string;
  status: string;
  message?: string;
  stop_loss_values: number[];
  hold_days_values: number[];
  positive_cell_ratio_pct?: number;
  avg_return_pct?: number;
  best_cell?: BacktestHeatmapCell;
  robustness?: "high" | "medium" | "low" | "insufficient_evidence";
  diagnosis?: string;
  cells: BacktestHeatmapCell[];
}

export interface BacktestWalkForwardFold {
  fold: number;
  is_range: string;
  oos_range: string;
  best_stop_loss_pct: number;
  best_max_hold_days: number;
  is_return_pct: number;
  oos_return_pct: number;
  is_sharpe: number | null;
  oos_sharpe: number | null;
  oos_max_drawdown_pct: number;
  oos_win_rate_pct: number;
  oos_trades: number;
}

export interface BacktestWalkForwardResponse {
  as_of: string;
  strategy_id?: string;
  strategy_name: string;
  status: string;
  message?: string;
  summary?: {
    folds_completed: number;
    avg_is_return_pct: number;
    avg_oos_return_pct: number;
    oos_compounded_return_pct: number;
    oos_max_drawdown_pct: number;
    overfit_risk: "low" | "medium" | "high" | "insufficient_evidence";
    verdict: string;
  };
  folds: BacktestWalkForwardFold[];
  oos_equity_curve: PortfolioEquityPoint[];
}
