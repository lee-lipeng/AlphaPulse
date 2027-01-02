import type { MarketBreadthPoint, IndexTrendItem, StyleRotationItem } from "./marketCapitalFlows";
import type { StockRiskRadar, OrderBookLevel } from "./marketQuotes";
import type { MultiFactorPreset } from "./marketAnalytics";

export interface GlobalAnchorItem {
  code: string;
  name: string;
  category: string;
  price: number;
  close_price?: number;
  post_trigger_pnl_pct?: number | null;
  pct_chg: number;
  updated_at?: string;
}

export interface FuturesBasisItem {
  contract: string;
  name: string;
  spot_symbol: string;
  spot_price: number;
  futures_price: number;
  basis_points: number;
  basis_pct: number;
  annualized_basis_pct: number;
  status: string;
  role: string;
}

export interface MacroOverviewResponse {
  as_of: string;
  data_status: string;
  global_anchors: GlobalAnchorItem[];
  mapping_hints: string[];
  erp: {
    data_status: string;
    hs300_pe?: number;
    cn10y_yield_pct?: number;
    us10y_yield_pct?: number | null;
    erp_pct?: number;
    percentile_5y?: number;
    regime?: string;
    as_of?: string;
  };
  futures_basis: FuturesBasisItem[];
  im_basis_warning: string;
  stock_bond_seesaw: {
    regime: string;
    sh_index_pct: number;
    bond_30y_etf_price: number | null;
    bond_30y_etf_pct: number | null;
    bond_10y_etf_pct: number | null;
  };
}

export interface MarketBreadthDistributionResponse {
  st_scope: "含 ST" | "剔除 ST";
  as_of: string;
  source: string;
  data_status: string;
  snapshot_count: number;
  limit_pool_matched_count: number;
  excluded_st_count: number;
  exclude_bse: boolean;
  excluded_bse_count: number;
  sample_count: number;
  market_counts?: Record<string, number>;
  source_counts?: Record<string, number>;
  total_amount_yi?: number | null;
  invalid_quote_count: number;
  no_trade_count: number;
  no_trade_note: string;
  up_count: number;
  flat_count: number;
  down_count: number;
  up_ratio: number | null;
  median_pct: number | null;
  equal_weight_pct: number | null;
  exclude_st: boolean;
  st_limit_up_count?: number;
  limit_up_count: number;
  broken_board_count: number;
  limit_down_count: number;
  big_drawdown_count: number;
  yellow_white_scissors: {
    white_line_pct: number | null;
    yellow_line_pct: number | null;
    scissors_diff: number | null;
    structure_label: string;
  };
  crowding: {
    top5_pct_turnover_share: number | null;
    crowding_warning: string;
  };
  buckets: Array<{ label: string; count: number }>;
}

export interface IndustryRrgPoint {
  trade_date: string;
  rs_ratio: number;
  rs_momentum: number;
}

export interface IndustryRrgItem {
  industry: string;
  stock_count: number;
  pct_above_ma20: number;
  turnover_share_pct: number;
  turnover_share_pct_rank_60d: number;
  crowding_alert: boolean;
  crowding_label: string;
  ret_20d: number;
  rs_ratio: number;
  rs_momentum: number;
  quadrant: "Leading" | "Weakening" | "Lagging" | "Improving";
  is_entering_leading: boolean;
  trail: IndustryRrgPoint[];
}

export interface TrendOverviewResponse {
  as_of: string;
  market_regime: string;
  leading_style: string;
  sh_phase: string;
  breadth: MarketBreadthPoint;
  breadth_history: MarketBreadthPoint[];
  index_trends: IndexTrendItem[];
  style_matrix: StyleRotationItem[];
  industry_rrg?: IndustryRrgItem[];
  macro_overview?: MacroOverviewResponse | null;
  crowding_overview?: {
    sample_count: number;
    median_pct: number;
    yellow_white_scissors?: MarketBreadthDistributionResponse["yellow_white_scissors"];
    crowding?: MarketBreadthDistributionResponse["crowding"];
  } | null;
  lake_hydration?: {
    mature_count: number;
    covered_count: number;
    progress_pct: number;
  };
}

export interface PositionSizeResult {
  symbol: string;
  capital: number;
  risk_pct: number;
  entry_price: number;
  stop_loss_price: number;
  target_price: number | null;
  stop_distance_pct: number;
  friction_rate_pct: number;
  suggested_shares: number;
  suggested_lots: number;
  position_value: number;
  position_weight_pct: number;
  max_risk_budget_yuan: number;
  actual_max_loss_yuan: number;
  actual_risk_pct: number;
  risk_reward_ratio: number | null;
  expected_profit_yuan: number | null;
  capped_by_weight: boolean;
  lot_rule: string;
  warnings: string[];
}

export interface LeftRightFactor {
  name: string;
  value: string;
  score: number;
  status: string;
}

export interface LeftRightAnalysisResponse {
  symbol: string;
  name: string;
  theme: string;
  source: string;
  price: number;
  close_price?: number;
  post_trigger_pnl_pct?: number | null;
  pct_chg: number;
  verdict: string;
  verdict_detail: string;
  left_side: {
    score: number;
    safety_level: string;
    knife_risk_triggered: boolean;
    knife_warnings: string[];
    key_support: number;
    action_plan: string;
    factors: LeftRightFactor[];
  };
  right_side: {
    score: number;
    trend_stage: string;
    breakout_level: number;
    atr14: number;
    stop_loss_price: number;
    target_price: number;
    risk_reward_ratio: number;
    action_plan: string;
    factors: LeftRightFactor[];
  };
  metrics: {
    ma5: number;
    ma20: number;
    ma60: number;
    ma120: number;
    rsi14: number;
    bias20: number;
    ret_5d: number;
    ret_20d: number;
    drawdown_60d: number;
    rel_strength_20d: number;
  };
  radar: Array<{ axis: string; value: number; side: "left" | "right" }>;
  risk_radar?: StockRiskRadar | null;
  position_sizing?: PositionSizeResult | null;
  order_book?: {
    bids: OrderBookLevel[];
    asks: OrderBookLevel[];
    committee_ratio?: number | null;
    outer_vol?: number | null;
    inner_vol?: number | null;
  } | null;
}

export interface BroadEtfItem {
  symbol: string;
  name: string;
  index_name: string;
  style: string;
  national_core: boolean;
  price: number;
  nav?: number;
  close_price?: number;
  post_trigger_pnl_pct?: number | null;
  pct_chg: number;
  volume?: number;
  projected_volume?: number;
  avg_volume_20d?: number;
  volume_delta_20d?: number;
  volume_ratio_actual_20d?: number;
  volume_surge_ratio_20d?: number;
  volume_surge_pct_20d?: number;
  volume_baseline_days?: number;
  surge_level?: string;
  volume_price_signal?: string;
  amount: number;
  projected_amount?: number;
  avg_amount_20d?: number | null;
  amount_ratio_actual_20d?: number | null;
  amount_surge_ratio_20d?: number | null;
  vol_multiple_20d: number;
  tail_surge_multiple?: number;
  iopv?: number | null;
  premium_rate_pct?: number | null;
  iopv_premium_pct?: number | null;
  shares_yi: number;
  shares_change_1d_yi?: number;
  shares_change_5d_yi?: number;
  shares_change_20d_yi?: number;
  shares_as_of?: string;
  aum_yi: number;
  net_flow_1d: number;
  net_flow_5d: number;
  net_flow_20d: number;
  net_flow_60d?: number;
  share_source?: string;
}

export interface BroadEtfVolumeSurgeItem {
  surge_rank: number;
  symbol: string;
  name: string;
  index_name: string;
  style: string;
  national_core: boolean;
  price: number;
  pct_chg: number;
  volume: number;
  projected_volume: number;
  avg_volume_20d: number;
  volume_delta_20d: number;
  volume_ratio_actual_20d: number;
  volume_surge_ratio_20d: number;
  volume_surge_pct_20d: number;
  amount: number;
  projected_amount: number;
  avg_amount_20d: number | null;
  amount_ratio_actual_20d: number | null;
  amount_surge_ratio_20d: number | null;
  volume_baseline_days: number;
  surge_level: string;
  volume_price_signal: string;
  tail_surge_multiple?: number | null;
}

export interface BroadEtfIndexVolumeItem {
  surge_rank: number;
  index_name: string;
  style: string;
  etf_count: number;
  lead_symbol: string;
  lead_name: string;
  avg_pct_chg: number;
  volume: number;
  projected_volume: number;
  avg_volume_20d: number;
  volume_delta_20d: number;
  volume_ratio_actual_20d: number;
  volume_surge_ratio_20d: number;
  volume_surge_pct_20d: number;
  amount: number;
  projected_amount: number;
  avg_amount_20d: number | null;
  amount_surge_ratio_20d: number | null;
  surge_level: string;
  volume_price_signal: string;
}

export interface BroadEtfVolumeAnalysis {
  as_of: string;
  updated_at: string;
  session: string;
  elapsed_minutes: number;
  total_minutes: number;
  intraday_progress_pct: number;
  is_intraday_projected: boolean;
  projection_factor: number;
  baseline_days: number;
  sort_by: string;
  summary: {
    total_volume: number;
    total_projected_volume: number;
    total_avg_volume_20d: number;
    overall_volume_ratio_actual_20d: number;
    overall_volume_surge_ratio_20d: number;
    overall_volume_surge_pct_20d: number;
    total_amount: number;
    total_projected_amount: number;
    total_avg_amount_20d: number | null;
    overall_amount_surge_ratio_20d: number | null;
    extreme_surge_count: number;
    significant_surge_count: number;
    expand_count: number;
    shrink_count: number;
    top_surge_symbol: string;
    top_surge_name: string;
    top_surge_ratio: number;
  };
  items: BroadEtfVolumeSurgeItem[];
  by_index: BroadEtfIndexVolumeItem[];
}

export interface EtfIndexAggregateItem {
  index_name: string;
  style: string;
  etf_count: number;
  total_shares_yi?: number;
  shares_change_1d_yi?: number;
  total_aum_yi: number;
  total_amount: number;
  total_volume?: number;
  total_projected_volume?: number;
  total_avg_volume_20d?: number;
  volume_surge_ratio_20d?: number;
  net_flow_1d: number;
  net_flow_5d: number;
  net_flow_20d: number;
  net_flow_60d?: number;
  lead_symbol: string;
}

export interface EtfShareSeriesPoint {
  trade_date: string;
  close: number;
  nav?: number;
  shares_yi: number;
  shares_change_yi?: number;
  net_flow_yi: number;
  cum_net_flow_yi?: number;
  aum_yi?: number;
  amount_yi: number;
}

export interface NationalInterventionCoreItem {
  symbol: string;
  name: string;
  index_name: string;
  vol_multiple_20d: number;
  tail_surge_multiple?: number;
  premium_rate_pct?: number | null;
  iopv_premium_pct?: number | null;
  pct_chg: number;
  net_flow_1d: number;
  volume_factor: number;
  direction_factor: number;
  share_factor: number;
  composite_score: number;
}

export interface NationalTeamCostAnchorItem {
  symbol: string;
  name: string;
  index_name: string;
  current_shares_yi: number;
  min_shares_yi: number;
  max_shares_yi: number;
  min_date: string;
  max_date: string;
  position_pct: number;
  rebound_from_low_yi: number;
  drawdown_from_high_yi: number;
  wave_net_flow_yi: number;
  current_nav: number;
  est_cost_nav: number;
  floating_pnl_pct: number;
  action_tag: string;
}

export interface NationalTeamStylePreferenceItem {
  group: string;
  aum_yi: number;
  flow_1d_yi: number;
  flow_5d_yi: number;
  flow_20d_yi: number;
  flow_60d_yi: number;
}

export interface NationalTeamInterventionEventItem {
  trade_date: string;
  core_net_flow_yi: number;
  direction: "inflow" | "outflow";
  sync_etf_count: number;
  total_core_count: number;
  avg_etf_pct: number;
  lead_etf: string;
  lead_symbol?: string;
  lead_flow_yi: number;
  event_type: string;
}

export interface NationalTeamDeepAnalysis {
  regime_phase: string;
  regime_tone: "bullish" | "bearish" | "neutral";
  regime_desc: string;
  style_verdict: string;
  core_aum_yi: number;
  core_flow_5d_yi: number;
  core_flow_20d_yi: number;
  core_flow_60d_yi: number;
  avg_position_pct: number;
  avg_floating_pnl_pct: number;
  insights: string[];
  cost_anchors: NationalTeamCostAnchorItem[];
  style_preference: NationalTeamStylePreferenceItem[];
  intervention_events: NationalTeamInterventionEventItem[];
  methodology_note: string;
}

export interface NationalHoldingItem {
  symbol: string;
  name: string;
  holder_name: string;
  holder_category: string;
  report_period: string;
  announce_date?: string;
  holding_shares_wan?: number;
  holding_ratio_pct: number;
  est_market_value_yi: number;
  change_type: string;
  change_desc: string;
}

export interface NationalHoldingsTimelinePoint {
  report_period: string;
  period_short: string;
  announce_date: string;
  total_mv_yi: number;
  record_count: number;
  stock_count: number;
  increase_count: number;
  decrease_count: number;
  new_count: number;
  unchanged_count: number;
  by_category_mv_yi: Record<string, number>;
}

export interface NationalEtfOverviewResponse {
  data_status?: string;
  holdings_status?: string;
  as_of: string;
  shares_as_of?: string;
  source: string;
  focus_symbol: string;
  focus_index_name?: string;
  window_days?: number;
  history_coverage?: {
    available_days: number;
    requested_days: number;
    earliest_date: string;
    latest_date: string;
    backfill_in_progress: boolean;
  };
  formula_note: string;
  summary: {
    total_aum_yi?: number;
    total_net_flow_1d: number | null;
    total_net_flow_5d: number | null;
    total_net_flow_20d?: number | null;
    total_net_flow_60d?: number | null;
    large_cap_5d: number | null;
    mid_small_5d: number | null;
    growth_5d: number | null;
  };
  volume_analysis?: BroadEtfVolumeAnalysis;
  index_aggregates?: EtfIndexAggregateItem[];
  etf_matrix: BroadEtfItem[];
  focus_series: EtfShareSeriesPoint[];
  focus_index_series?: EtfShareSeriesPoint[];
  all_broad_series?: EtfShareSeriesPoint[];
  intervention_monitor: {
    overall_score: number;
    alert_level: string;
    summary: string;
    weights: Record<string, number>;
    disclaimer: string;
    core_etfs: NationalInterventionCoreItem[];
  };
  deep_analysis?: NationalTeamDeepAnalysis;
  national_holdings: NationalHoldingItem[];
  report_periods?: string[];
  active_report_period?: string;
  holdings_timeline?: NationalHoldingsTimelinePoint[];
  holder_categories: string[];
}

export interface NewsArticleItem {
  id: number;
  source: string;
  category?: string;
  is_noise?: boolean;
  impact_hint?: string;
  title: string;
  content: string;
  importance: "S" | "A" | "B" | "C";
  sentiment: "bullish" | "neutral" | "bearish";
  sentiment_score: number;
  symbols: string[];
  themes: string[];
  published_at: string;
  live_symbols?: Array<{
    symbol: string;
    name: string;
    price: number;
    pct_chg: number;
    ret_3m: number;
    is_limit_up: boolean;
  }>;
  hot_mapped_stocks?: Array<{
    symbol: string;
    name: string;
    theme: string;
    price: number;
    pct_chg: number;
    ret_3m: number;
    is_limit_up: boolean;
    is_20cm: boolean;
  }>;
}

export interface NewsFeedResponse {
  stats: {
    total: number;
    S: number;
    A: number;
    B?: number;
    C?: number;
    bullish: number;
    bearish: number;
    neutral: number;
    matched?: number;
    hidden_noise?: number;
    all_dedup_total?: number;
  };
  source_counts?: Record<string, number>;
  category_counts?: Record<string, number>;
  available_sources?: string[];
  available_categories?: string[];
  items: NewsArticleItem[];
  updated_at: string;
}

export interface DslRule {
  field: string;
  op: ">" | ">=" | "<" | "<=" | "==" | "!=";
  value: number;
}

export type BacktestExitRule =
  | "none"
  | "close_below_ma20"
  | "close_below_ma10"
  | "rsi_overbought_80"
  | "boll_v2_sell";

export type StrategyDsl = {
  logic: "AND" | "OR";
  rules: DslRule[];
};

export interface PortfolioExecutionBasis {
  signal_price_basis?: string;
  execution_price_basis?: string;
  corporate_action_basis?: string;
  cost_basis?: string;
  stamp_tax_rate?: number;
  commission_rate?: number;
  min_commission_yuan?: number;
  slippage_bps?: number;
}

export interface StrategyBacktestSnapshot extends PortfolioExecutionBasis {
  kind?: "portfolio" | "t_plus_n";
  as_of?: string;
  days?: number;
  total_return_pct?: number | null;
  annualized_return_pct?: number | null;
  excess_return_pct?: number | null;
  max_drawdown_pct?: number | null;
  sharpe_ratio?: number | null;
  win_rate_pct?: number | null;
  profit_loss_ratio?: number | null;
  total_trades?: number | null;
}

export interface StrategyDefinition {
  strategy_id: string;
  name: string;
  category: string;
  description: string;
  dsl: StrategyDsl | null;
  source: "builtin" | "custom" | "plugin";
  library_type?: "custom" | "module";
  library_label?: string;
  origin?: "manual" | "nl_screener" | "ai_assistant";
  origin_label?: string;
  nl_prompt?: string;
  backtest_summary?: StrategyBacktestSnapshot | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface ScreenerStrategiesResponse {
  strategies: StrategyDefinition[];
  counts?: {
    custom: number;
    builtin: number;
    plugin: number;
    module: number;
    total: number;
  };
  field_catalog: Array<{ field: string; label: string; unit: string; group?: string; binary?: boolean }>;
  universe_size: number;
  lake_hydration?: {
    mature_count: number;
    covered_count: number;
    progress_pct: number;
  };
  multifactor_presets?: MultiFactorPreset[];
}

export interface ScreenerMatchItem {
  symbol: string;
  name: string;
  theme: string;
  price: number;
  close_price?: number;
  post_trigger_pnl_pct?: number | null;
  pct_chg: number;
  ret_5d: number;
  ret_20d: number;
  rps20?: number;
  rps60?: number | null;
  turnover_rate?: number | null;
  pocket_pivot?: number;
  pe_ttm?: number | null;
  pb?: number | null;
  total_mv_yi?: number | null;
  drawdown_60d: number | null;
  volume_ratio: number;
  rsi14: number;
  bias20: number;
  amount_yi: number;
  score: number;
  reasons: string[];
}

export interface ScreenerRunResponse {
  as_of: string;
  source: string;
  strategy_id: string;
  strategy_name: string;
  strategy_description: string;
  dsl: StrategyDsl | null;
  scanned_count: number;
  matched_count: number;
  matches: ScreenerMatchItem[];
  validation: {
    lookback_window: string;
    total_signals: number;
    skipped_unbuyable_limit_up?: number;
    horizons: Array<{
      horizon: string;
      days: number;
      samples: number;
      win_rate: number;
      avg_return: number;
      gross_return?: number;
      alpha_vs_hs300?: number | null;
      benchmark_samples?: number;
      unclosed_samples?: number;
      profit_loss_ratio?: number | null;
      max_drawdown: number;
    }>;
    regime_slices?: Array<{
      regime: string;
      samples: number;
      win_rate: number;
      avg_net_return_t5: number;
    }>;
    note: string;
  } | null;
}
