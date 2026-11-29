/**
 * AlphaPulse 核心前端领域类型定义（严格对齐 Python 3.12 后端 DTO）。
 */

export interface OrderBookLevel {
  price: number;
  volume_lots: number;
}

export interface QuoteSnapshot {
  symbol: string;
  name: string;
  price: number;
  prev_close: number;
  open: number;
  high: number;
  low: number;
  change: number;
  pct_chg: number;
  volume: number;
  amount: number;
  turnover_rate?: number | null;
  volume_ratio?: number | null;
  pe_ttm?: number | null;
  pb?: number | null;
  total_mv?: number | null;
  circ_mv?: number | null;
  bids?: OrderBookLevel[];
  asks?: OrderBookLevel[];
  outer_vol?: number | null;
  inner_vol?: number | null;
  committee_ratio?: number | null;
  sparkline?: number[];
  source: string;
  updated_at: string;
}

export interface SecuritySearchItem {
  symbol: string;
  code: string;
  name: string;
  pinyin_abbr: string;
  exchange: string;
  board: string;
  industry: string;
  is_index: boolean;
}

export interface WatchlistEntry {
  id: number;
  symbol: string;
  name: string;
  group_name: string;
  note: string;
  alert_above: number | null;
  alert_below: number | null;
  quote: QuoteSnapshot | null;
}

export interface KlineBar {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  amount: number;
}

export interface ChipSummary {
  avg_cost: number;
  profit_ratio: number;
  concentration_90: number;
  peak_price: number;
  cost_range_90?: [number, number];
  current_price?: number;
  bins_price?: number[];
  bins_prob?: number[];
  bins_profit?: boolean[];
}

export interface UnfilledGapZone {
  direction: "up" | "down";
  start_time: string;
  low: number;
  high: number;
}

export interface TechnicalDivergence {
  indicator: "macd" | "rsi";
  kind: "bottom" | "top";
  label: string;
  start_time: string;
  end_time: string;
  start_price: number;
  end_price: number;
  start_ind: number;
  end_ind: number;
}

export interface IntradayTickItem {
  time: string;
  price: number;
  volume_lots: number;
  amount: number;
  side: "B" | "S" | "N";
  is_large: boolean;
  is_super_large: boolean;
}

export interface IntradayTicksResponse {
  symbol: string;
  source: string;
  session: string;
  items: IntradayTickItem[];
  large_buy_amount: number;
  large_sell_amount: number;
  large_net_amount: number;
}

export interface SupportResistanceLevels {
  support_20d: number;
  resistance_20d: number;
  support_60d: number;
  resistance_60d: number;
  latest_close: number;
}

export interface TechnicalSignal {
  type: "bullish" | "bearish" | "warning";
  label: string;
  detail: string;
}

export interface KlineNewsEvent {
  time: string;
  importance: "S" | "A" | "B" | "C";
  sentiment: "bullish" | "neutral" | "bearish";
  source: string;
  title: string;
}

export type KlinePeriod = "1m" | "5m" | "15m" | "30m" | "60m" | "day" | "week" | "month";

export interface CorporateAnnouncementItem {
  ann_id: string;
  symbol: string;
  name: string;
  title: string;
  category: string;
  risk_level: "red" | "yellow" | "green";
  publish_date: string;
  url: string;
}

export interface StockRiskRadar {
  symbol: string;
  name: string;
  risk_level: "red" | "yellow" | "green";
  label: string;
  summary: string;
  red_flags: string[];
  yellow_flags: string[];
  positive_catalysts: string[];
  valuation: {
    pe_ttm: number | null;
    pb: number | null;
    total_mv_yi: number | null;
  };
  announcements: CorporateAnnouncementItem[];
  data_status: string;
}

export interface MultiPeriodResonanceItem {
  period: string;
  signal: string;
  tone: "up" | "down" | "neutral";
}

export interface MultiPeriodResonanceResponse {
  symbol: string;
  summary: string;
  items: MultiPeriodResonanceItem[];
}

export interface KlineResponse {
  symbol: string;
  name: string;
  board: string;
  industry: string;
  concepts?: string[];
  period?: KlinePeriod;
  adjust: "qfq" | "hfq" | "none";
  bar_source: string;
  up_limit?: number;
  down_limit?: number;
  amplitude_pct?: number | null;
  vwap?: number | null;
  quote: QuoteSnapshot | null;
  risk_radar?: StockRiskRadar | null;
  news_events?: KlineNewsEvent[];
  bars: KlineBar[];
  indicators: Record<string, Array<number | null>>;
  vol_flags?: Array<"double_vol" | "ground_vol" | null>;
  candle_tags?: Array<"limit_up" | "broken_board" | "limit_down" | null>;
  td_seq?: Array<number | null>;
  unfilled_gaps?: UnfilledGapZone[];
  divergences?: TechnicalDivergence[];
  chip_summary: ChipSummary | null;
  levels: SupportResistanceLevels | null;
  signals: TechnicalSignal[];
}

export interface ProviderHealthItem {
  provider_id: string;
  name: string;
  description: string;
  priority: number;
  enabled: boolean;
  available: boolean;
  requires_api_key: boolean;
  capabilities: string[];
  health: {
    state: "closed" | "open" | "half_open";
    total_calls: number;
    success_calls: number;
    failure_calls: number;
    success_rate: number;
    avg_latency_ms: number;
    last_error: string;
  };
}

export interface SystemHealth {
  status: string;
  app: string;
  version: string;
  session: string;
  is_trading_day: boolean;
  is_market_live: boolean;
  lake_stats: {
    daily_bar_rows: number;
    covered_symbols: number;
    index_bar_rows: number;
  };
  llm_mode: "magpie" | "litellm_direct";
  llm_default_model: string;
  providers: ProviderHealthItem[];
}

export interface LLMConfigPublic {
  config_path: string;
  gateway_mode: "magpie" | "litellm_direct";
  api_base: string;
  has_api_key: boolean;
  api_key_masked: string;
  magpie_gateway_url: string;
  default_model: string;
  fast_model: string;
  reasoning_model: string;
  direct_providers: Record<
    string,
    {
      api_base: string;
      has_api_key: boolean;
      api_key_masked: string;
    }
  >;
  available_models_snapshot: string[];
  daily_token_budget: number;
}

export interface LLMProviderPreset {
  id: string;
  name: string;
  example_models: string[];
}

export interface NotifyChannelType {
  channel_type: string;
  display_name: string;
  description: string;
}

export interface NotifyChannelItem {
  id: number;
  name: string;
  channel_type: string;
  enabled: boolean;
  config: Record<string, unknown>;
  topics: string[];
  min_priority: string;
  updated_at: string;
}

export interface NotifyLogItem {
  id: number;
  channel_name: string;
  channel_type: string;
  topic: string;
  priority: string;
  title: string;
  status: string;
  error_message: string;
  created_at: string;
}

export interface PluginItem {
  plugin_id: string;
  name: string;
  category: string;
  version: string;
  builtin: boolean;
  enabled: boolean;
  description: string;
  author: string;
}

// === Phase 2: 集合竞价、异动资金、连板情绪与每日复盘 ===

export interface AuctionStockItem {
  symbol: string;
  name: string;
  theme: string;
  prev_close: number;
  trial_pct_0919: number | null;
  open_price_0925: number;
  open_pct_0925: number;
  phase2_slope: number | null;
  current_price: number;
  current_pct: number;
  auction_ratio_prev: number | null;
  auction_amount: number | null;
  volume_ratio: number;
  signal: string;
  signal_type: "bullish" | "bearish" | "warning" | "neutral";
  has_prev_divergence?: boolean;
}

export interface AuctionSectorItem {
  theme: string;
  stock_count: number;
  avg_open_pct: number;
  high_open_ratio: number;
  total_auction_amount: number;
  leader_symbol: string;
  leader_name: string;
  leader_open_pct: number;
}

export interface AuctionAnalysisResponse {
  data_status?: string;
  status_note?: string;
  as_of?: string;
  trade_date?: string;
  session: string;
  source: string;
  benchmark: {
    avg_open_pct: number;
    high_open_ratio: number;
    burst_count: number;
    weak_to_strong_count: number;
    nuclear_count: number;
    verdict: string;
  };
  tabs: {
    volume_burst: AuctionStockItem[];
    weak_to_strong: AuctionStockItem[];
    rush_buy: AuctionStockItem[];
    nuclear_drop: AuctionStockItem[];
  };
  sectors: AuctionSectorItem[];
}

export interface AnomalyEventItem {
  time: string;
  symbol: string;
  name: string;
  theme: string;
  type: string;
  direction: "bullish" | "bearish";
  price: number;
  close_price?: number;
  post_trigger_pnl_pct?: number | null;
  pct_chg: number;
  amount: number;
  detail: string;
}

export interface SectorResonanceItem {
  theme: string;
  hit_count: number;
  avg_pct_chg: number;
  leader_symbol: string;
  leader_name: string;
  leader_pct: number;
  followers: string[];
}

export interface SectorFlowItem {
  theme: string;
  avg_pct_chg: number;
  main_net_inflow: number;
  main_net_ratio: number;
  total_amount: number;
  leader_name: string;
  leader_pct: number;
}

export interface StockFlowItem {
  symbol: string;
  name: string;
  theme: string;
  price: number;
  close_price?: number;
  post_trigger_pnl_pct?: number | null;
  pct_chg: number;
  amount: number;
  main_net_inflow: number;
  main_net_ratio: number;
  super_large_net: number;
  large_net: number;
  retail_net: number;
  divergence_tag?: string;
}

export interface AnomalyCapitalResponse {
  data_status?: string;
  flow_source?: string;
  session: string;
  source: string;
  liquidity_overview: {
    current_total_amount: number;
    predicted_full_day_amount: number;
    prev_day_total_amount?: number;
    ma5_total_amount?: number;
    vs_baseline_pct: number;
    vs_prev_day_pct?: number;
    sh_amount: number;
    sz_amount: number;
    bj_amount: number;
    core_main_net_inflow: number;
  };
  post_northbound_macro: {
    policy_note: string;
    broad_etf_turnover: number;
    margin_balance_est_yi: number | null;
    margin_net_buy_est_yi: number | null;
    margin_as_of?: string;
    northbound_turnover_share_est_pct: number | null;
    offshore_rmb_ref: string;
    macro_status?: string;
  };
  sector_resonances: SectorResonanceItem[];
  anomalies: AnomalyEventItem[];
  sector_flows: SectorFlowItem[];
  stock_inflow_top: StockFlowItem[];
  stock_outflow_top: StockFlowItem[];
  capital_divergences?: StockFlowItem[];
}

export interface LimitUpStockItem {
  symbol: string;
  name: string;
  theme: string;
  price: number;
  close_price?: number;
  post_trigger_pnl_pct?: number | null;
  pct_chg: number;
  continuous_boards: number;
  board_type?: string;
  first_seal_time: string;
  last_seal_time: string;
  broken_count: number;
  seal_amount: number;
  turnover_rate: number;
  amount: number;
}

export interface LadderLevelGroup {
  board_level: number;
  label: string;
  count: number;
  promotion_rate: number;
  stocks: LimitUpStockItem[];
}

export interface DragonTigerItem {
  symbol: string;
  name: string;
  theme: string;
  price: number;
  close_price?: number;
  post_trigger_pnl_pct?: number | null;
  pct_chg: number;
  reason: string;
  buy_amount: number;
  sell_amount: number;
  net_amount: number;
  top_seats: string[];
  seat_tag: string;
  summary: string;
}

export interface SentimentHistoryPoint {
  trade_date: string;
  score: number;
  stage: string;
  limit_up_count: number;
  limit_down_count: number;
  broken_board_rate: number;
  max_continuous: number;
  prev_zt_premium: number;
  promotion_rate: number;
  up_ratio: number;
  total_amount_yi: number;
  index_pct_chg: number;
}

export interface RegulatoryWatchItem {
  symbol: string;
  name: string;
  continuous_boards: number;
  price: number;
  benchmark: string;
  dev_10d_pct: number;
  dev_30d_pct: number;
  room_to_100_pct: number;
  trigger_price_10d: number;
  alert_label: string;
  severity: "red" | "yellow" | "green";
}

export interface SentimentSummary {
  score: number;
  stage: string;
  up_ratio: number;
  limit_up_count: number;
  st_limit_up_count?: number;
  limit_down_count: number;
  broken_board_rate: number;
  big_drawdown_count?: number;
  max_continuous_board: number;
  prev_zt_premium: number;
  prev_multi_board_premium?: number | null;
  prev_first_board_premium?: number | null;
  limit_down_seal_amount_yi?: number;
  promotion_rate: number;
  has_ladder_gap: boolean;
  gap_levels: number[];
  position_advice: string;
  strategy_hint: string;
}

export interface SentimentLadderResponse {
  data_status?: string;
  session: string;
  source: string;
  lhb_trade_date?: string;
  prev_zt_status?: string;
  theme_lifecycles?: ThemeLifecycleItem[];
  sentiment: SentimentSummary;
  regulatory_watch?: RegulatoryWatchItem[];
  ladder: LadderLevelGroup[];
  pools: {
    limit_up: LimitUpStockItem[];
    broken: Array<{
      symbol: string;
      name: string;
      theme: string;
      price: number;
      pct_chg: number;
      high_pct: number;
      pullback_pct: number;
      turnover_rate: number;
      amount: number;
    }>;
    limit_down: Array<{
      symbol: string;
      name: string;
      theme: string;
      price: number;
      pct_chg: number;
      pullback_pct: number;
      turnover_rate: number;
      amount: number;
    }>;
    prev_limit_up: Array<{
      symbol: string;
      name: string;
      theme: string;
      open_premium_pct: number;
      current_pct: number;
      price: number;
      amount: number;
    }>;
  };
  dragon_tiger: DragonTigerItem[];
  history: SentimentHistoryPoint[];
}

export interface TradeJournalItem {
  id: number;
  trade_date: string;
  symbol: string;
  name: string;
  direction: "buy" | "sell" | "observe";
  mistake_tag: string;
  pnl_pct: number | null;
  reflection: string;
  next_plan: string;
  created_at: string;
}

export interface JournalAttribution {
  total_records: number;
  closed_trades: number;
  win_rate: number;
  avg_pnl_pct: number;
  by_tag: Array<{
    tag: string;
    count: number;
    win_rate: number;
    avg_pnl_pct: number;
    cum_pnl_pct: number;
  }>;
}

export interface DailyReviewResponse {
  trade_date: string;
  is_historical_replay?: boolean;
  is_intraday_preview?: boolean;
  available_dates?: string[];
  session: string;
  indices: QuoteSnapshot[];
  liquidity: AnomalyCapitalResponse["liquidity_overview"];
  post_northbound: AnomalyCapitalResponse["post_northbound_macro"];
  sentiment: SentimentSummary;
  top_sectors: SectorFlowItem[];
  ladder_summary: LadderLevelGroup[];
  dragon_tiger: DragonTigerItem[];
  broad_etfs: QuoteSnapshot[];
  next_day_watch_pool: Array<{
    symbol: string;
    name: string;
    theme: string;
    role: string;
    price: number;
    pct_chg: number;
    anchor_rule: string;
  }>;
  prev_watch_pool_realization?: PrevWatchPoolRealization;
  auction_benchmark: AuctionAnalysisResponse["benchmark"];
  user_note: string;
  ai_summary: string;
  journals: TradeJournalItem[];
  journal_attribution?: JournalAttribution;
}

export interface PrevWatchPoolRealizationItem {
  symbol: string;
  name: string;
  theme: string;
  role: string;
  prev_close: number;
  prev_pct_chg: number;
  anchor_rule: string;
  open_pct: number | null;
  auction_0925_pct: number | null;
  high_pct: number | null;
  current_price: number | null;
  current_pct: number | null;
  vwap: number | null;
  rule_matched: boolean | null;
  verdict_tag: string;
}

export interface PrevWatchPoolRealization {
  source_trade_date: string | null;
  total_count: number;
  tracked_count: number;
  matched_count: number;
  win_rate_pct: number;
  avg_open_pct: number;
  avg_high_pct: number;
  avg_current_pct: number;
  items: PrevWatchPoolRealizationItem[];
}

export interface PreMarketAnnouncementItem {
  ann_id: string;
  symbol: string;
  name: string;
  source_tag: "持仓" | "自选";
  title: string;
  category: string;
  risk_level: "red" | "yellow" | "green";
  publish_date: string;
  url: string;
}

export interface PreMarketPlanResponse {
  data_status: string;
  as_of: string;
  trade_date: string;
  session: string;
  is_pre_market_window: boolean;
  global_mapping: {
    global_anchors: GlobalAnchorItem[];
    mapping_hints: string[];
    stock_bond_seesaw: MacroOverviewResponse["stock_bond_seesaw"] | null;
    im_basis_warning: string;
  };
  overnight_announcements: {
    scanned_symbols: number;
    red_count: number;
    yellow_count: number;
    items: PreMarketAnnouncementItem[];
  };
  prev_watch_pool: PrevWatchPoolRealization;
  opening_tone: {
    level: "offensive" | "neutral" | "cautious";
    label: string;
    headline: string;
    bullets: string[];
  };
}

// === Phase 3: 趋势周期、左右侧分析、国家队与宽基ETF、消息面、多策略选股 ===

export interface IndexTrendItem {
  symbol: string;
  name: string;
  close: number;
  pct_chg: number;
  ret_5d: number;
  ret_20d: number;
  ma20: number;
  ma60: number;
  ma120: number;
  ma250: number;
  above_ma20: boolean;
  above_ma60: boolean;
  above_ma250: boolean;
  phase: string;
  bias20: number;
}

export interface StyleRotationItem {
  symbol: string;
  style: string;
  name: string;
  price: number;
  ret_5d: number;
  ret_20d: number;
  ret_60d: number;
  rel_vs_hs300_20d: number;
  momentum_tag: string;
}

export interface MarketBreadthPoint {
  trade_date: string;
  pct_above_ma20: number;
  pct_above_ma60: number;
  pct_above_ma120: number;
  pct_above_ma250: number;
  nh_count: number;
  nl_count: number;
  nh_nl_diff: number;
  regime: string;
  sample_count?: number;
  scope_label?: string;
}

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
  as_of: string;
  source: string;
  data_status: string;
  sample_count: number;
  suspended_count: number;
  up_count: number;
  flat_count: number;
  down_count: number;
  up_ratio: number;
  median_pct: number;
  equal_weight_pct: number;
  exclude_st?: boolean;
  st_limit_up_count?: number;
  limit_up_count: number;
  broken_board_count: number;
  limit_down_count: number;
  big_drawdown_count: number;
  yellow_white_scissors: {
    white_line_pct: number;
    yellow_line_pct: number;
    scissors_diff: number;
    structure_label: string;
  };
  crowding: {
    top5_pct_turnover_share: number;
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
  amount: number;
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

export interface EtfIndexAggregateItem {
  index_name: string;
  style: string;
  etf_count: number;
  total_shares_yi?: number;
  shares_change_1d_yi?: number;
  total_aum_yi: number;
  total_amount: number;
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
    total_net_flow_1d: number;
    total_net_flow_5d: number;
    total_net_flow_20d?: number;
    total_net_flow_60d?: number;
    large_cap_5d: number;
    mid_small_5d: number;
    growth_5d: number;
  };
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
  title: string;
  content: string;
  importance: "S" | "A" | "B" | "C";
  sentiment: "bullish" | "neutral" | "bearish";
  sentiment_score: number;
  symbols: string[];
  themes: string[];
  published_at: string;
}

export interface NewsFeedResponse {
  stats: {
    total: number;
    S: number;
    A: number;
    bullish: number;
    bearish: number;
    neutral: number;
  };
  source_counts?: Record<string, number>;
  available_sources?: string[];
  items: NewsArticleItem[];
  updated_at: string;
}

export interface DslRule {
  field: string;
  op: ">" | ">=" | "<" | "<=" | "==" | "!=";
  value: number;
}

export interface StrategyDsl {
  logic: "AND" | "OR";
  rules: DslRule[];
}

export interface StrategyDefinition {
  strategy_id: string;
  name: string;
  category: string;
  description: string;
  dsl: StrategyDsl | null;
  source: "builtin" | "custom" | "plugin";
}

export interface ScreenerStrategiesResponse {
  strategies: StrategyDefinition[];
  field_catalog: Array<{ field: string; label: string; unit: string }>;
  universe_size: number;
  lake_hydration?: {
    mature_count: number;
    covered_count: number;
    progress_pct: number;
  };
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
  rps60?: number;
  turnover_rate?: number;
  pocket_pivot?: number;
  pe_ttm?: number | null;
  pb?: number | null;
  total_mv_yi?: number | null;
  drawdown_60d: number;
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
      alpha_vs_hs300?: number;
      profit_loss_ratio?: number;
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

export interface SimulatedPositionItem {
  symbol: string;
  name: string;
  theme: string;
  shares: number;
  avg_cost: number;
  market_price: number;
  today_pct_chg: number;
  market_value: number;
  unrealized_pnl: number;
  unrealized_pnl_pct: number;
  weight_pct: number;
  stop_loss: number | null;
  target_price: number | null;
  dist_to_stop_pct: number | null;
  stop_breached: boolean;
  target_reached: boolean;
  thesis: string;
  opened_at: string;
}

export interface StockTradePlanResponse {
  symbol: string;
  name: string;
  as_of: string;
  current_price: number;
  pct_chg: number;
  verdict_code: "core_focus" | "pullback_only" | "watch_wait" | "forbidden";
  verdict_label: string;
  verdict_tone: "up" | "accent" | "warn" | "danger";
  gate_mode: string;
  gate_score: number;
  theme_position: string;
  pullback_zone: [number, number];
  pullback_basis: string;
  breakout_trigger: {
    price: number;
    volume_ratio_req: number;
    label: string;
  };
  stop_loss_price: number;
  target_price_1: number;
  risk_reward_ratio: number;
  rr_warning: string;
  t1_overnight_risk: {
    level: "low" | "medium" | "high";
    note: string;
  };
  reasons: string[];
}

export interface PortfolioExitCoachAlert {
  dimension: string;
  priority: "P0" | "P1" | "P2";
  label: string;
  detail: string;
}

export interface PortfolioExitCoachItem {
  symbol: string;
  name: string;
  avg_cost: number;
  market_price: number;
  peak_price: number;
  pnl_pct: number;
  max_pnl_pct: number;
  bias5: number;
  atr14: number;
  stop_mode: "initial" | "breakeven_lock" | "trailing_atr";
  stop_mode_label: string;
  recommended_stop: number | null;
  priority: "P0" | "P1" | "P2" | "HOLD";
  alerts: PortfolioExitCoachAlert[];
}

export interface PortfolioConcentrationReport {
  dominant_style: string;
  dominant_style_share_pct: number;
  dominant_style_weight_pct: number;
  stress_test_daily_swing_pct: number;
  risk_level: "green" | "yellow" | "red";
  warning: string;
  style_breakdown: Array<{
    style: string;
    market_value: number;
    weight_pct: number;
    share_of_invested_pct: number;
    members: string[];
  }>;
}

export interface ThemeLifecycleItem {
  theme: string;
  limit_up_count: number;
  broken_count: number;
  limit_down_count: number;
  max_board: number;
  leader_name: string;
  leader_symbol: string;
  lifecycle_code: "ignition" | "main_rise" | "climax" | "divergence" | "recede";
  lifecycle_stage: string;
  lifecycle_tone: "accent" | "up" | "warn" | "danger";
  lifecycle_action: string;
}

export interface SimulatedPortfolioResponse {
  total_capital: number;
  total_market_value: number;
  cash_available: number;
  total_exposure_pct: number;
  regime_cap_pct: number;
  total_unrealized_pnl: number;
  total_return_on_capital_pct: number;
  position_count: number;
  positions: SimulatedPositionItem[];
  theme_exposure: Array<{
    theme: string;
    market_value: number;
    weight_pct: number;
    share_of_invested_pct: number;
  }>;
  discipline_warnings: string[];
  exit_coach?: PortfolioExitCoachItem[];
  concentration_report?: PortfolioConcentrationReport;
  compliance_note: string;
}

export interface ArchivedResearchReportItem {
  id: number;
  symbol: string;
  name: string;
  trade_date: string;
  base_price: number;
  current_price: number | null;
  ret_since_report_pct: number | null;
  verdict: string;
  engine_mode: string;
  report_md: string;
  created_at: string;
}

// === Phase 4: 多角色多空辩论、自然语言选股、双向 MCP ===

export interface DebateDossierMeta {
  symbol: string;
  name: string;
  price: number;
  close_price?: number;
  post_trigger_pnl_pct?: number | null;
  pct_chg: number;
  left_score: number;
  right_score: number;
  sentiment_stage: string;
  sentiment_score: number;
}

export interface AgentReportEvent {
  phase: "analyst" | "debate" | "verdict";
  role_id: string;
  role_name: string;
  mode: string;
  content: string;
}

export interface NaturalLanguageScreenResponse {
  name: string;
  explanation: string;
  dsl: StrategyDsl;
  parser_mode: "llm" | "rule_compiler";
}

export interface McpStatusResponse {
  server_name: string;
  protocol_version: string;
  rpc_endpoint: string;
  tools: Array<{
    name: string;
    description: string;
    inputSchema: Record<string, unknown>;
  }>;
  client_snippet: Record<string, unknown>;
}

export interface FuyaoMcpProbeResponse {
  configured: boolean;
  online: boolean;
  endpoint: string;
  tools: Array<{ domain?: string; name?: string; description?: string }>;
  domains?: Record<string, number>;
  message: string;
}

export interface StockFundamentalsResponse {
  symbol: string;
  is_equity: boolean;
  source: string;
  valuation: {
    pe_ttm?: number | null;
    pe_mrq?: number | null;
    pb_mrq?: number | null;
    ps_ttm?: number | null;
    pcf_ttm?: number | null;
    total_mv_yi?: number | null;
    circ_mv_yi?: number | null;
  } | null;
  financials: {
    report_period?: string;
    roe?: number | null;
    gross_margin?: number | null;
    net_margin?: number | null;
    revenue_yoy?: number | null;
    net_profit_yoy?: number | null;
    debt_to_asset?: number | null;
  } | null;
}

export interface AutomationStatusResponse {
  config: {
    auction_brief_enabled: boolean;
    auction_brief_time: string;
    intraday_alert_enabled: boolean;
    intervention_threshold: number;
    daily_review_enabled: boolean;
    daily_review_time: string;
  };
  is_trading_day: boolean;
  is_market_live: boolean;
  last_runs: Record<string, string>;
  active_price_alerts: Array<{
    id: number;
    symbol: string;
    name: string;
    alert_above: number | null;
    alert_below: number | null;
  }>;
}

// === v2.2 盘中红绿灯总闸门与七大实战策略矩阵 ===

export type IntradayRegimeMode = "OFFENSIVE" | "STRUCTURAL_DIVERGENCE" | "DEFENSIVE_FREEZE";

export type IntradayStrategyId =
  | "strat_01_leader_arb"
  | "strat_02_weak_to_strong"
  | "strat_03_vwap_pullback"
  | "strat_04_first_yin_rebound"
  | "strat_05_tail_t1"
  | "strat_06_seal_quality"
  | "strat_07_holding_t0";

export interface IntradayGateStatus {
  as_of: string;
  session: string;
  mode: IntradayRegimeMode;
  gate_score: number;
  broken_board_rate: number;
  up_ratio: number;
  median_pct: number;
  yellow_white_diff: number;
  im_basis_annualized_pct: number | null;
  im_basis_intraday_shift?: number;
  volume_vs_ma5_pct: number;
  position_cap_pct: number;
  allowed_strategies: IntradayStrategyId[];
  action_headline: string;
  factors?: {
    sentiment_score: number;
    broken_score: number;
    breadth_score: number;
    basis_score: number;
    volume_score: number;
  };
}

export interface IntradayStrategySignal {
  signal_id: string;
  strategy_id: IntradayStrategyId;
  strategy_name: string;
  sub_tag: string;
  triggered_at: string;
  symbol: string;
  name: string;
  theme: string;
  price: number;
  close_price?: number;
  post_trigger_pnl_pct?: number | null;
  pct_chg: number;
  vwap: number;
  dist_vwap_pct: number;
  ret_3m: number;
  vol_burst_3m: number;
  turnover_rate: number;
  amount_yi: number;
  confidence_score: number;
  linked_leader?: string | null;
  entry_zone: string;
  stop_loss_price: number | null;
  stop_rule: string;
  risk_level: "green" | "yellow";
  reasons: string[];
}

export interface IntradayStrategyTabMeta {
  strategy_id: IntradayStrategyId;
  name: string;
  window: string;
  summary: string;
  allowed: boolean;
  lock_reason: string;
  signal_count: number;
}

export interface ThemeBattleMatrixRow {
  theme: string;
  heat_score: number;
  limit_up_count: number;
  main_net_inflow: number;
  max_board: number;
  lifecycle_code?: "ignition" | "main_rise" | "climax" | "divergence" | "recede";
  lifecycle_stage?: string;
  lifecycle_tone?: "accent" | "up" | "warn" | "danger";
  lifecycle_action?: string;
  space_leader: {
    symbol: string;
    name: string;
    boards: number;
    seal_amount_yi: number;
  };
  fast_leader: {
    symbol: string;
    name: string;
    first_seal_time: string;
    seal_amount_yi: number;
    locked: boolean;
  };
  pioneer_20cm: {
    symbol: string;
    name: string;
    pct_chg: number;
  } | null;
  capacity_core: {
    symbol: string;
    name: string;
    pct_chg: number;
    amount_yi: number;
  } | null;
}

export interface SealDecayAlertItem {
  symbol: string;
  name: string;
  theme: string;
  price: number;
  seal_amount: number;
  seal_to_amount_pct: number;
  seal_to_circ_pct: number;
  seal_delta_1m_pct: number;
  severity: "critical" | "warning";
  alert_label: string;
  is_held: boolean;
  is_watched: boolean;
  triggered_at: string;
}

export interface TiltCircuitBreakerStatus {
  triggered: boolean;
  intraday_drawdown_pct: number;
  consecutive_losses: number;
  broken_board_rate: number;
  message: string;
}

export interface IntradaySignalHistoryStats {
  total_signals: number;
  realized_count: number;
  t1_close_win_rate: number;
  t1_high_1_5_win_rate: number;
  avg_t1_high_ret_pct: number;
  avg_t1_close_ret_pct: number;
}

export interface IntradayOverviewResponse {
  data_status: string;
  as_of: string;
  trade_date: string;
  source: string;
  ring_buffer_depth: number;
  replay_mode?: boolean;
  replay_trade_date?: string;
  replay_timeline?: IntradayStrategySignal[];
  gate: IntradayGateStatus;
  tilt_alert: TiltCircuitBreakerStatus;
  strategy_tabs: IntradayStrategyTabMeta[];
  signals_by_strategy: Record<IntradayStrategyId, IntradayStrategySignal[]>;
  signals: IntradayStrategySignal[];
  theme_matrix: ThemeBattleMatrixRow[];
  seal_decay_radar: SealDecayAlertItem[];
  holding_t_signals: IntradayStrategySignal[];
  tail_t1_stats: IntradaySignalHistoryStats;
}

export interface IntradaySignalHistoryResponse {
  strategy_id: string;
  days: number;
  stats: IntradaySignalHistoryStats;
  items: Array<{
    signal_id: string;
    trade_date: string;
    strategy_id: IntradayStrategyId;
    strategy_name: string;
    sub_tag: string;
    triggered_at: string;
    symbol: string;
    name: string;
    theme: string;
    trigger_price: number;
    vwap: number;
    dist_vwap_pct: number;
    confidence_score: number;
    stop_loss_price: number | null;
    t1_open_ret_pct: number | null;
    t1_high_ret_pct: number | null;
    t1_close_ret_pct: number | null;
    reasons: string[];
  }>;
}
