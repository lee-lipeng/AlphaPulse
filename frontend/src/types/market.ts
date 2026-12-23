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
  amount: number | null;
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
  overhead_supply_pct?: number;
  max_overhead_peak_price?: number | null;
  overhead_pressure_level?: "low" | "medium" | "high" | string;
}

export interface VcpAnalysis {
  detected: boolean;
  score: number;
  contractions: number[];
  vol_dry_ratio: number;
  pivot_price: number | null;
  summary: string;
}

export interface WyckoffFlag {
  time: string;
  code: string;
  bias: "bullish" | "bearish" | "warning" | string;
  label: string;
  detail: string;
}

export interface RsRelativeSummary {
  benchmark_symbol: string;
  latest_rs: number;
  excess_20d_pct: number;
  excess_60d_pct: number;
  rs_60d_new_high: boolean;
  above_rs_ma20: boolean;
  label: string;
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
  is_after_hours?: boolean;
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

export interface PluginIndicatorMeta {
  plugin_id: string;
  name: string;
  overlay: boolean;
  series_keys: string[];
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
  prev_close?: number | null;
  up_limit?: number;
  down_limit?: number;
  amplitude_pct?: number | null;
  vwap?: number | null;
  quote: QuoteSnapshot | null;
  risk_radar?: StockRiskRadar | null;
  news_events?: KlineNewsEvent[];
  bars: KlineBar[];
  indicators: Record<string, Array<number | null>>;
  plugin_indicators?: PluginIndicatorMeta[];
  vol_flags?: Array<"double_vol" | "ground_vol" | null>;
  candle_tags?: Array<"limit_up" | "broken_board" | "limit_down" | null>;
  td_seq?: Array<number | null>;
  unfilled_gaps?: UnfilledGapZone[];
  divergences?: TechnicalDivergence[];
  chip_summary: ChipSummary | null;
  levels: SupportResistanceLevels | null;
  vcp_analysis?: VcpAnalysis | null;
  wyckoff_flags?: WyckoffFlag[];
  rs_summary?: RsRelativeSummary | null;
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

export interface NotifierConfigFieldSchema {
  key: string;
  label: string;
  type: "text" | "url" | "password" | "number" | "select";
  required?: boolean;
  secret?: boolean;
  default?: string | number;
  placeholder?: string;
  when?: Record<string, string | string[]>;
  options?: Array<{ value: string; label: string }>;
}

export interface NotifyChannelType {
  channel_type: string;
  display_name: string;
  description: string;
  builtin?: boolean;
  config_schema?: NotifierConfigFieldSchema[];
  secret_fields?: string[];
}

export interface NotifyChannelItem {
  id: number;
  name: string;
  channel_type: string;
  enabled: boolean;
  config: Record<string, unknown>;
  configured_secrets?: string[];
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
  avg_pct_chg: number | null;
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
  super_large_net: number | null;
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
  trade_date?: string;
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

export interface EventRiskGuard {
  level: "normal" | "elevated" | "high_alert";
  level_label: string;
  position_penalty_pct: number;
  imminent_24h_macro_count: number;
  upcoming_macro_events: Array<{
    event_id: string;
    event_time: string;
    country: string;
    event_name: string;
    importance: string;
    hours_away: number;
  }>;
  cffex_settlement: {
    date: string;
    days_remaining: number;
    is_delivery_window: boolean;
  };
  holding_risk_announcements: {
    red_count: number;
    yellow_count: number;
    items: Array<{
      symbol: string;
      name: string;
      title: string;
      category: string;
      risk_level: string;
      publish_date: string;
    }>;
  };
  reasons: string[];
}

export interface CrossLayerResonanceLayer {
  layer_id: string;
  rank: number;
  name: string;
  short_name: string;
  route: string;
  available: boolean;
  score: number;
  stance: "bullish" | "mild_bull" | "neutral" | "mild_bear" | "bearish";
  stance_label: string;
  summary: string;
  key_value: string;
  raw?: Record<string, unknown>;
}

export interface CrossLayerDivergenceSignal {
  code: string;
  severity: "opportunity" | "caution" | "warning" | "critical";
  title: string;
  detail: string;
  action: string;
}

export interface CrossLayerResonanceResponse {
  as_of: string;
  composite_score: number;
  regime_code: string;
  regime_label: string;
  bull_layer_count: number;
  bear_layer_count: number;
  available_layer_count: number;
  headline: string;
  layers: CrossLayerResonanceLayer[];
  divergences: CrossLayerDivergenceSignal[];
  event_risk_guard: EventRiskGuard | null;
}

export interface PreMarketInstitutionalBrief {
  global_macro: {
    quadrant: string;
    dollar_smile: string;
    open_rai_score: number | null;
    real_10y_tips: number | null;
    vix: number | null;
    yen_carry_score: number | null;
    black_swan_count: number;
  };
  latest_macro_ic: {
    report_id: number;
    created_at: string;
    regime_label: string;
    focus_topic: string;
    verdict: string;
    confidence: number | null;
    summary: string;
  } | null;
  event_risk_guard: EventRiskGuard | null;
  cross_layer_resonance: {
    composite_score: number;
    regime_label: string;
    headline: string;
    divergences: CrossLayerDivergenceSignal[];
    layers: Array<{
      short_name: string;
      score: number;
      stance: string;
      key_value: string;
      available: boolean;
    }>;
  };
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
  institutional_brief?: PreMarketInstitutionalBrief | null;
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
  pct_above_ma20: number | null;
  pct_above_ma60: number | null;
  pct_above_ma120: number | null;
  pct_above_ma250: number | null;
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

export interface PortfolioMacroFactorExposure {
  series_id: string;
  label: string;
  sample_days: number;
  corr: number;
  unit_label: string;
  impact_pct_per_unit: number;
  direction: string;
}

export interface PortfolioMacroStressScenario {
  scenario_id: string;
  name: string;
  est_pnl_pct: number;
  est_pnl_yuan: number;
  severity: "ok" | "warn" | "danger" | string;
  description: string;
}

export interface PortfolioMacroStressTest {
  available: boolean;
  reason: string;
  factor_exposures: PortfolioMacroFactorExposure[];
  stress_scenarios: PortfolioMacroStressScenario[];
  dominant_bet: string;
  hedge_suggestions: string[];
}

export interface PortfolioQuantRiskReport {
  method: "duckdb_realized" | "insufficient_history" | string;
  window_days: number;
  history_coverage_pct?: number;
  portfolio_heat_pct: number;
  total_risk_yuan: number;
  heat_level: "green" | "yellow" | "red";
  stop_missing_count: number;
  per_position_heat: Array<{
    symbol: string;
    name: string;
    risk_yuan: number;
    risk_pct_of_capital: number;
    stop_missing: boolean;
  }>;
  daily_vol_pct: number | null;
  var_95_pct: number | null;
  portfolio_beta: number | null;
  correlation_matrix: {
    symbols: string[];
    names: string[];
    matrix: Array<Array<number | null>>;
  };
  high_corr_pairs: Array<{
    sym_a: string;
    name_a: string;
    sym_b: string;
    name_b: string;
    corr: number;
  }>;
  progressive_exposure: {
    invested_pct: number;
    profit_cushion_pct: number;
    gate_cap_pct: number;
    recommended_max_exposure_pct: number;
    incremental_budget_pct: number;
    stage_label: string;
    tone: "ok" | "accent" | "warn" | "danger" | string;
    guidance: string;
  };
  macro_stress_test?: PortfolioMacroStressTest;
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
  quant_risk?: PortfolioQuantRiskReport;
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
  ret_t3?: number | null;
  ret_t5?: number | null;
  ret_t10?: number | null;
  verdict: string;
  stance?: "bullish" | "avoid" | "neutral" | string;
  confidence?: number | null;
  engine_mode: string;
  report_md: string;
  created_at: string;
}

export interface ResearchCalibrationStats {
  total_reports: number;
  evaluated_t3: number;
  evaluated_t5: number;
  evaluated_t10: number;
  bullish_hit_rate_t3: number | null;
  bullish_hit_rate_t5: number | null;
  bullish_hit_rate_t10: number | null;
  bullish_avg_ret_t5: number | null;
  avoid_dodge_rate_t5: number | null;
  by_engine: Array<{
    engine: string;
    label: string;
    count: number;
    evaluated_t5: number;
    bullish_hit_rate_t5: number | null;
    avg_ret_t5: number | null;
  }>;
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
  total_nodes?: number;
  plugin_agents?: Array<{ role_id: string; role_name: string }>;
}

export interface AgentReportEvent {
  phase: "analyst" | "debate" | "verdict";
  role_id: string;
  role_name: string;
  mode: string;
  plugin?: boolean;
  content: string;
}

export interface NaturalLanguageScreenResponse {
  name: string;
  explanation: string;
  dsl: StrategyDsl;
  parser_mode: "llm" | "rule_compiler";
}

export interface McpToolCatalogItem {
  name: string;
  label?: string;
  category?: string;
  description: string;
  pages?: string[];
  tags?: string[];
  read_only?: boolean;
  builtin?: boolean;
  inputSchema: Record<string, unknown>;
}

export interface McpResourceItem {
  uri: string;
  name: string;
  description: string;
  mimeType: string;
}

export interface McpResourceTemplateItem {
  uriTemplate: string;
  name: string;
  description: string;
  mimeType: string;
}

export interface McpPromptItem {
  name: string;
  description: string;
  arguments: Array<{ name: string; description: string; required?: boolean }>;
}

export interface McpStatusResponse {
  server_name: string;
  protocol_version: string;
  supported_protocol_versions?: string[];
  rpc_endpoint: string;
  tools_rest_endpoint?: string;
  openai_schema_endpoint?: string;
  auth_required?: boolean;
  tools: McpToolCatalogItem[];
  resources?: McpResourceItem[];
  resource_templates?: McpResourceTemplateItem[];
  prompts?: McpPromptItem[];
  pages?: Array<{
    page_id: string;
    label: string;
    route: string;
    tools: string[];
    description: string;
  }>;
  client_snippet: Record<string, unknown>;
  stdio_snippet?: Record<string, unknown>;
  rest_examples?: Record<string, unknown>;
}

export interface DataToolInvokeResponse {
  tool: string;
  label: string;
  ok: boolean;
  duration_ms: number;
  summary: string;
  data?: Record<string, unknown> | null;
  error?: string | null;
}

export interface CopilotToolTrace {
  call_id: string;
  tool: string;
  label: string;
  arguments?: Record<string, unknown>;
  status: "running" | "done" | "error";
  duration_ms?: number;
  summary?: string;
  error?: string;
}

export interface CopilotHistoryItem {
  role: "user" | "assistant";
  content: string;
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

export interface StructuralAlertRuleItem {
  id: number;
  symbol: string;
  rule_type: string;
  threshold: number;
  enabled: boolean;
  cooldown_minutes: number;
  last_triggered_at: string | null;
  note: string;
}

export interface AutomationStatusResponse {
  config: {
    auction_brief_enabled: boolean;
    auction_brief_time: string;
    personal_brief_enabled?: boolean;
    personal_brief_time?: string;
    intraday_alert_enabled: boolean;
    intervention_threshold: number;
    daily_review_enabled: boolean;
    daily_review_time: string;
    macro_black_swan_enabled?: boolean;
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
  structural_alert_rules?: StructuralAlertRuleItem[];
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
  base_position_cap_pct?: number;
  effective_position_cap_pct?: number;
  effective_gate_score?: number;
  allowed_strategies: IntradayStrategyId[];
  action_headline: string;
  factors?: {
    sentiment_score: number;
    broken_score: number;
    breadth_score: number;
    basis_score: number;
    volume_score: number;
    derivatives_adj?: number;
    global_macro_adj?: number;
    event_penalty_pct?: number;
  };
  derivatives_context?: {
    option_oi_pcr: number | null;
    option_net_gex_yi: number | null;
    cffex_im_net_chg: number | null;
    notes: string[];
  };
  global_macro_context?: {
    quadrant: string;
    open_rai_score: number | null;
    real_10y_tips: number | null;
    vix: number | null;
    yen_carry_score: number | null;
    black_swan_count: number;
    global_macro_adj: number;
    position_penalty_pct: number;
    notes: string[];
  };
  event_guard?: EventRiskGuard | null;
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
  trigger_price?: number | null;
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
  eod_review_only?: boolean;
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

// === 每日股票期权、中金所机构多空单与个股衍生品联合分析 ===
export interface EtfOptionDailyStatItem {
  underlying: string;
  trade_date: string;
  name: string;
  exchange: string;
  contract_count: number;
  total_volume: number;
  call_volume: number;
  put_volume: number;
  volume_pcr: number;
  total_oi: number;
  call_oi: number;
  put_oi: number;
  oi_pcr: number;
  total_amount_wan: number;
  style?: string;
  cffex_futures?: string;
  cffex_option?: string;
  spot_price?: number | null;
  spot_pct_chg?: number | null;
  qvix?: number | null;
  qvix_chg?: number | null;
  qvix_percentile_1y?: number | null;
}

export interface OptionContractQuote {
  code: string;
  name: string;
  side: "call" | "put";
  strike: number;
  is_adjusted: boolean;
  price: number;
  bid: number;
  ask: number;
  prev_close: number;
  pct_chg: number;
  volume: number;
  amount: number;
  oi: number;
  delta: number | null;
  gamma: number | null;
  theta: number | null;
  vega: number | null;
  iv_pct: number | null;
  expiry_date: string;
  days_left: number | null;
}

export interface OptionTChainRow {
  strike: number;
  call: OptionContractQuote | null;
  put: OptionContractQuote | null;
  call_oi: number;
  put_oi: number;
  call_vol: number;
  put_vol: number;
  call_iv: number | null;
  put_iv: number | null;
  net_gex_wan: number;
}

export interface OptionWallItem {
  strike: number;
  oi: number;
  volume: number;
  distance_pct: number;
}

export interface OptionUnusualContract {
  code: string;
  name: string;
  side: "call" | "put";
  strike: number;
  price: number;
  pct_chg: number;
  volume: number;
  oi: number;
  vol_oi_ratio: number;
  iv_pct: number | null;
  moneyness_pct: number;
  tag: string;
}

export interface OptionChainResponse {
  as_of: string;
  data_status: string;
  underlying: string;
  name: string;
  exchange: string;
  style: string;
  spot_price: number;
  spot_pct_chg: number;
  expiry_months: string[];
  selected_expiry_month: string;
  expiry_date: string;
  days_left: number | null;
  contract_count: number;
  total_call_vol: number;
  total_put_vol: number;
  total_call_oi: number;
  total_put_oi: number;
  volume_pcr: number;
  oi_pcr: number;
  max_pain: {
    max_pain_price: number | null;
    distance_pct: number | null;
    min_payout_yi: number | null;
    payout_curve: Array<{ strike: number; payout_yi: number }>;
  };
  call_walls: OptionWallItem[];
  put_walls: OptionWallItem[];
  atm_iv_pct: number | null;
  iv_skew_pct: number | null;
  net_gex_yi: number;
  gex_regime: string;
  gex_note: string;
  t_chain: OptionTChainRow[];
  unusual_contracts: OptionUnusualContract[];
}

export interface CffexBrokerPositionItem {
  product: string;
  trade_date: string;
  broker: string;
  volume: number;
  volume_chg: number;
  long_oi: number;
  long_chg: number;
  short_oi: number;
  short_chg: number;
  net_oi: number;
  net_chg: number;
}

export interface CffexNetHistoryPoint {
  trade_date: string;
  long_oi: number;
  long_chg: number;
  short_oi: number;
  short_chg: number;
  net_oi: number;
  net_chg: number;
  volume: number;
  index_close?: number | null;
}

export interface CffexProductMeta {
  product: string;
  name: string;
  kind: "futures" | "option";
  index_symbol: string;
  etf_symbol: string;
  multiplier: number;
  style: string;
}

export interface CffexInstitutionsSummary {
  product: string;
  broker_count: number;
  top20_long_oi: number;
  top20_short_oi: number;
  top20_long_chg: number;
  top20_short_chg: number;
  top20_net_oi: number;
  top20_net_chg: number;
  long_short_ratio: number | null;
  signal_label: string;
  citic_net_oi: number | null;
  citic_net_chg: number | null;
  gtja_net_oi: number | null;
  gtja_net_chg: number | null;
}

export interface CffexInstitutionsResponse {
  as_of: string;
  data_status: string;
  product: string;
  product_meta: CffexProductMeta;
  trade_date: string | null;
  summary: CffexInstitutionsSummary;
  key_brokers: CffexBrokerPositionItem[];
  brokers: CffexBrokerPositionItem[];
  focus_broker: string;
  top20_history: CffexNetHistoryPoint[];
  focus_broker_history: CffexNetHistoryPoint[];
  available_products: CffexProductMeta[];
}

export interface OptionLhbRow {
  underlying: string;
  trade_date: string;
  trade_type: string;
  broker: string;
  rank: number;
  qty: number;
  qty_change: number;
  net_qty: number;
  ratio: number;
}

export interface OptionsOverviewResponse {
  as_of: string;
  data_status: string;
  disclosure: string;
  focus_underlying: string;
  focus_cffex_var: string;
  stats_trade_date: string | null;
  market_summary: {
    etf_option_count: number;
    total_volume: number;
    call_volume: number;
    put_volume: number;
    total_oi: number;
    call_oi: number;
    put_oi: number;
    volume_pcr: number;
    oi_pcr: number;
    sentiment_tag: string;
  };
  etf_daily_stats: EtfOptionDailyStatItem[];
  focus_pcr_history: EtfOptionDailyStatItem[];
  focus_qvix_history: Array<{
    trade_date: string;
    open: number;
    high: number;
    low: number;
    close: number;
  }>;
  option_chain: OptionChainResponse;
  cffex_institutions: CffexInstitutionsResponse;
  option_lhb: {
    underlying: string;
    underlying_name: string;
    trade_date: string | null;
    rows: OptionLhbRow[];
  };
  catalog: {
    etf_options: Array<{
      symbol: string;
      code: string;
      name: string;
      exchange: string;
      style: string;
      cffex_futures: string;
      cffex_option: string;
    }>;
    cffex_products: CffexProductMeta[];
    key_institutions: string[];
  };
}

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
  rps60: number;
  drawdown_60d: number;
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
  forward_days?: number;
  active_features: string[];
  current_snapshot?: Record<string, number>;
  matches: Array<{
    match_date: string;
    similarity_pct: number;
    snapshot: Record<string, number>;
    forward_returns_20d: Record<string, number | null>;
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
  params?: {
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

export interface DataLakeTableHealth {
  table: string;
  label: string;
  row_count: number;
  entity_count: number;
  earliest_date: string | null;
  latest_date: string | null;
  status: "healthy" | "empty" | string;
}

export interface DataLakeHealthResponse {
  db_path: string;
  total_symbols: number;
  mature_symbols_120d: number;
  mature_ratio_pct: number;
  tables: DataLakeTableHealth[];
  gaps: string[];
}

export interface PersonalBriefResponse {
  job: string;
  as_of: string;
  market_tone: {
    temperature_score: number | null;
    regime_label: string;
    position_advice: string;
    resonance_alerts: string[];
  };
  holdings_brief: Array<{
    symbol: string;
    name: string;
    price: number;
    pct_chg: number;
    avg_cost: number;
    pnl_pct: number;
    stop_loss: number | null;
    target_price: number | null;
    supertrend: number | null;
    action: string;
  }>;
  watchlist_brief: Array<{
    symbol: string;
    name: string;
    price: number;
    pct_chg: number;
    high_20d: number | null;
    supertrend: number | null;
    hint: string;
  }>;
  risk_warnings: string[];
  markdown_body: string;
  pushed: boolean;
}

// === v4.0 交易时钟驾驶舱、历史相似形态、同题材身位、一键采纳计划、月度盈亏日历与系统诊断 ===

export interface PluginLoadError {
  category: string;
  file: string;
  error: string;
}

export interface CommandDeckResponse {
  as_of: string;
  session: string;
  is_live: boolean;
  deck: {
    mode: "pre_market" | "auction" | "live_intraday" | "tail_window" | "post_market";
    title: string;
    subtitle: string;
    primary_route: string;
    primary_label: string;
    secondary_route: string;
    secondary_label: string;
  };
  gate?: {
    mode: IntradayRegimeMode;
    position_cap_pct: number;
    headline: string;
    action_rule: string;
    score?: number;
  } | null;
  tilt_alert?: {
    active: boolean;
    level: string;
    headline: string;
    detail: string;
  } | null;
  indices: QuoteSnapshot[];
  breadth: {
    up_count?: number;
    down_count?: number;
    flat_count?: number;
    median_pct_chg?: number;
    total_amount_yi?: number;
    limit_up_count?: number;
    limit_down_count?: number;
  };
  portfolio_summary: {
    total_capital: number;
    position_count: number;
    position_ratio_pct: number;
    total_unrealized_pnl: number;
    total_unrealized_pnl_pct: number;
    stop_warnings: Array<{
      symbol: string;
      name: string;
      price: number;
      stop_loss: number;
      dist_pct: number;
      breached: boolean;
    }>;
  };
  top_signals: Array<{
    symbol: string;
    name: string;
    strategy_name: string;
    sub_tag: string;
    price: number;
    pct_chg: number;
    confidence_score: number;
    stop_loss_price?: number | null;
  }>;
  watchlist_alerts: Array<{
    symbol: string;
    name: string;
    type: "above" | "below";
    price: number;
    threshold: number;
    label: string;
  }>;
  event_risk_guard?: EventRiskGuard | null;
  cross_layer_summary?: {
    composite_score: number;
    regime_code: string;
    regime_label: string;
    bull_layer_count: number;
    bear_layer_count: number;
    headline: string;
    divergence_count: number;
  } | null;
}

export interface HistoryRhymeMatchItem {
  symbol: string;
  name: string;
  same_stock: boolean;
  start_date: string;
  end_date: string;
  similarity_pct: number;
  pattern_path: number[];
  forward_path: number[];
  ret_t3: number;
  ret_t5: number;
  ret_t10: number;
}

export interface HistoryRhymesResponse {
  symbol: string;
  name: string;
  window: number;
  forward_days?: number;
  as_of?: string;
  available: boolean;
  message?: string;
  scanned_symbols?: number;
  scanned_windows?: number;
  current_dates?: string[];
  current_path: number[];
  matches: HistoryRhymeMatchItem[];
  stats: {
    sample_count?: number;
    win_rate_t3_pct?: number;
    win_rate_t5_pct?: number;
    win_rate_t10_pct?: number;
    median_t3_pct?: number;
    median_t5_pct?: number;
    median_t10_pct?: number;
    mean_forward_path?: number[];
    p25_forward_path?: number[];
    p75_forward_path?: number[];
  };
}

export interface ThemeLeaderItem {
  symbol: string;
  name: string;
  board: string;
  price: number;
  pct_chg: number;
  amount: number;
  total_mv: number | null;
  turnover_rate: number | null;
  is_limit_up: boolean;
  role: string;
  rank: number;
  gap_to_leader_pct: number;
  is_focus: boolean;
}

export interface ThemeLeadersResponse {
  concept: string;
  focus_symbol: string;
  focus_rank?: number | null;
  related_concepts: string[];
  total_peers: number;
  up_ratio_pct: number;
  leader: ThemeLeaderItem | null;
  items: ThemeLeaderItem[];
}

export interface TradePlanAdoptResponse {
  adopted: boolean;
  symbol: string;
  name: string;
  actions: string[];
}

export interface ReviewCalendarDay {
  date: string;
  day: number;
  weekday: number;
  realized_pnl_yuan: number;
  trade_count: number;
  win_count: number;
  has_snapshot: boolean;
  has_note: boolean;
  mistake_count: number;
  status: "win" | "loss" | "flat" | "note_only" | "empty";
}

export interface ReviewCalendarResponse {
  year: number;
  month: number;
  first_weekday: number;
  summary: {
    month_pnl_yuan: number;
    win_days: number;
    loss_days: number;
    total_trades: number;
    snapshot_days: number;
  };
  days: ReviewCalendarDay[];
  insights: Array<{
    level: "ok" | "warn" | "danger" | "info";
    title: string;
    detail: string;
  }>;
}

export interface StockHologramDimension {
  key: string;
  label: string;
  score: number;
  status: string;
  detail: string;
}

export interface StockHologramResponse {
  symbol: string;
  name: string;
  industry: string;
  macro_profile: {
    bucket: string;
    label: string;
  };
  global_quadrant: string;
  composite_score: number;
  bull_dim_count: number;
  bear_dim_count: number;
  verdict: string;
  verdict_tone: "ok" | "accent" | "warn" | "danger" | string;
  action_note: string;
  dimensions: StockHologramDimension[];
  portfolio_impact: {
    planned_amount_yuan: number;
    planned_weight_pct: number;
    estimated_heat_delta_pct: number;
    existing_position_count: number;
    already_held: boolean;
    avg_corr_with_portfolio: number | null;
    max_corr_position: {
      symbol: string;
      name: string;
      corr: number;
    } | null;
    post_same_industry_pct: number;
  };
}

export interface StockWorkspaceResponse {
  symbol: string;
  kline: KlineResponse;
  fundamentals: StockFundamentalsResponse | null;
  resonance: MultiPeriodResonanceResponse | null;
  trade_plan: StockTradePlanResponse | null;
  account: {
    total_capital: number;
    position: {
      shares: number;
      avg_cost: number;
      stop_loss: number | null;
      target_price: number | null;
    } | null;
  };
  hologram?: StockHologramResponse | null;
}

export interface SystemDiagnosticsResponse {
  status: string;
  version: string;
  session: string;
  today_cn: string;
  is_trading_day: boolean;
  cache: {
    entries: number;
    max_items: number;
    inflight: number;
    bg_tasks: number;
    hits: number;
    misses: number;
    hit_rate_pct: number;
  };
  websocket_hub: {
    active_connections: number;
    max_connections: number;
    unique_subscribed_symbols: number;
    last_source: string;
    broadcast_ticks: number;
  };
  llm_usage: {
    date: string;
    tokens_used: number;
    requests: number;
    daily_token_budget: number;
    utilization_pct: number;
  };
  lake_stats: {
    daily_bar_rows: number;
    covered_symbols: number;
    index_bar_rows: number;
  };
  scheduler_running: boolean;
  scheduler_jobs: Array<{
    id: string;
    next_run_time: string | null;
    trigger: string;
  }>;
  plugin_load_errors: PluginLoadError[];
}

export interface DeepIndexTrendMetric {
  as_of: string;
  close: number;
  ret_1d: number;
  ret_3d: number;
  ret_5d: number;
  ret_10d: number;
  ret_20d: number;
  ma5: number;
  ma10: number;
  ma20: number;
  ma60: number;
  dist_ma20_pct: number;
  dd_from_20d_high_pct: number;
  streak_days: number;
  vol_vs_ma5_pct: number;
  vol_vs_ma20_pct: number;
  vol_streak_days: number;
  trend_phase: string;
  vol_price_label: string;
  vol_price_note: string;
}

export interface DeepInsightItem {
  category: string;
  title: string;
  verdict: string;
  evidence: string;
  action_hint: string;
  tone: "up" | "warn" | "danger" | "accent" | "info";
}

export interface DeepInsightSeriesPoint {
  trade_date: string;
  sh_close: number | null;
  sh_pct_chg: number | null;
  sh_amount_yi: number | null;
  sentiment_score: number | null;
  sentiment_stage: string;
  sentiment_source?: string;
  max_board: number | null;
  limit_up: number | null;
  limit_down: number | null;
  broken_rate: number | null;
  up_ratio?: number | null;
  pct_above_ma20: number | null;
}

export interface DeepMarketInsightResponse {
  as_of: string;
  trade_date: string;
  lookback_days: number;
  stance_tag: string;
  stance_tone: "up" | "warn" | "danger" | "accent";
  headline: string;
  divergence: {
    type:
      | "bullish_divergence"
      | "bearish_divergence"
      | "bullish_resonance"
      | "bearish_resonance"
      | "neutral";
    label: string;
    tone: "up" | "warn" | "danger" | "info" | "accent";
    detail: string;
  };
  index_trend: {
    sh: DeepIndexTrendMetric | null;
    cyb: DeepIndexTrendMetric | null;
    hs300: DeepIndexTrendMetric | null;
    zz1000: DeepIndexTrendMetric | null;
    kc50: DeepIndexTrendMetric | null;
    style_rotation: {
      label: string;
      small_vs_large_5d: number;
      small_vs_large_20d: number;
      growth_vs_main_5d: number;
      switch_signal: string;
    };
  };
  sentiment_cycle: {
    available: boolean;
    days_count: number;
    latest_date: string;
    score: number;
    stage: string;
    score_delta_1d: number;
    score_delta_3d: number;
    score_delta_5d: number;
    score_percentile_30d: number;
    score_streak_days: number;
    max_board_latest: number;
    max_board_5d_peak: number;
    ladder_trend_label: string;
    cycle_inflection: string;
    prev_zt_premium_3d_avg: number;
    broken_rate_3d_avg: number;
    limit_up_3d_avg: number;
    limit_down_3d_avg: number;
  };
  theme_continuity: {
    window_days: number;
    rotation_label: string;
    persistent: Array<{ theme: string; days: number; in_latest: boolean; last_date: string }>;
    emerging: Array<{ theme: string; days: number; in_latest: boolean; last_date: string }>;
    fading: Array<{ theme: string; days: number; in_latest: boolean; last_date: string }>;
  };
  smart_money: {
    etf_net_5d_yi: number;
    etf_net_10d_yi: number;
    etf_inflow_days_5d: number;
    pct_above_ma20: number | null;
    pct_above_ma20_as_of?: string;
    breadth_is_stale?: boolean;
    pct_above_ma20_delta_5d: number;
    nh_nl_diff: number;
    option_volume_pcr?: number | null;
    option_qvix?: number | null;
    option_qvix_delta_5d?: number | null;
    summary: string;
  };
  insights: DeepInsightItem[];
  playbook: {
    bull_case: { title: string; trigger: string; action: string };
    bear_case: { title: string; trigger: string; action: string };
  };
  series: DeepInsightSeriesPoint[];
  data_quality?: {
    verified_sentiment_days: number;
    window_trading_days: number;
    missing_sentiment_dates: string[];
    source_breakdown: Record<string, number>;
    breadth_as_of: string;
    breadth_is_stale: boolean;
  };
}

export interface AutoSyncStatusResponse {
  state: "idle" | "syncing" | "up_to_date" | "degraded";
  current_step: string;
  last_sync_at: string;
  last_reason: string;
  last_error: string;
  last_actions: string[];
  latest_closed_day: string;
  all_fresh: boolean;
  coverage: {
    target_date: string;
    indices_date: string;
    daily_bars_full_date: string;
    daily_bars_target_count: number;
    breadth_date: string;
    sentiment_date: string;
    etf_date: string;
    options_date: string;
  };
}

// === 短线情绪周期与盘中联动分时升级类型定义 ===

export type SectorRoleKey =
  | "front_leader"
  | "capacity_core"
  | "pioneer_20cm"
  | "low_catchup"
  | "drag_anchor"
  | "follower";

export interface SectorRoleStock {
  symbol: string;
  name: string;
  board: string;
  is_20cm: boolean;
  price: number;
  prev_close: number;
  pct_chg: number;
  amount: number;
  circ_mv_yi: number;
  turnover_rate: number;
  vwap: number;
  dist_vwap_pct: number;
  above_vwap_ratio: number;
  ret_3m: number;
  vol_burst_3m: number;
  drawdown_from_high_pct: number;
  is_limit_up: boolean;
  is_broken: boolean;
  is_limit_down: boolean;
  continuous_boards: number;
  first_seal_time: string;
  seal_amount_yi: number;
  seal_delta_1m_pct: number;
  broken_count: number;
  main_net_inflow: number;
  main_net_ratio: number;
  super_large_net: number;
  ask_bid_ratio: number;
  hot_rank: number | null;
  hot_rank_change: number | null;
  ret_20d: number | null;
  gene_tag: string;
  lu_count_60d: number;
  is_focus: boolean;
  role_key: SectorRoleKey;
  role_label: string;
}

export interface SectorOverlayPoint {
  hhmm: string;
  price: number;
  pct: number;
  vwap: number | null;
  vwap_pct: number | null;
  volume: number;
  amount: number;
}

export interface SectorOverlayEvent {
  hhmm: string;
  type: "first_seal" | "broken" | "ignition" | "break_vwap" | string;
  label: string;
  pct: number;
}

export interface SectorOverlaySeries {
  symbol: string;
  name: string;
  role_key: SectorRoleKey;
  role_label: string;
  is_focus: boolean;
  pct_chg: number;
  dist_vwap_pct: number;
  points: SectorOverlayPoint[];
  events: SectorOverlayEvent[];
}

export interface TrapFlagItem {
  code: string;
  severity: "danger" | "warn" | "info";
  title: string;
  detail: string;
}

export interface SectorLinkageCompareResponse {
  as_of: string;
  trade_date: string;
  session: string;
  is_historical: boolean;
  flow_source: string;
  concept: string;
  focus_symbol: string;
  related_concepts: string[];
  sector_summary: {
    total_peers: number;
    up_ratio_pct: number;
    gt3_ratio_pct: number;
    avg_pct_chg: number;
    avg_ret_3m: number;
    limit_up_count: number;
    broken_count: number;
    limit_down_count: number;
    main_net_inflow: number;
  };
  drive_assessment: {
    score: number | null;
    grade: string;
    sub_scores: {
      diffusion: number;
      sync_pulse: number;
      echelon: number;
      seal_stability: number;
      capital_resonance: number;
    };
  };
  trap_diagnosis: {
    target_symbol: string;
    target_name: string;
    risk_level: "safe" | "caution" | "danger";
    verdict: string;
    flags: TrapFlagItem[];
    action_guidance: string;
  };
  roles: {
    front_leader: SectorRoleStock[];
    capacity_core: SectorRoleStock[];
    pioneer_20cm: SectorRoleStock[];
    low_catchup: SectorRoleStock[];
    drag_anchor: SectorRoleStock[];
  };
  overlay_series: SectorOverlaySeries[];
  sector_composite_curve: Array<{ hhmm: string; pct: number }>;
  sector_timeline: Array<{
    tick_time: string;
    avg_pct: number;
    main_net_inflow: number;
    limit_up_count: number;
  }>;
  members: SectorRoleStock[];
}

export interface SectorRadarCard {
  theme: string;
  sector_type: string;
  avg_pct_chg: number;
  ret_3m: number;
  pct_delta_15m: number;
  main_net_inflow: number;
  main_net_ratio: number;
  net_delta_15m: number;
  amount_share_pct: number;
  limit_up_count: number;
  broken_count: number;
  limit_down_count: number;
  up_ratio_pct: number;
  leader_symbol: string;
  leader_name: string;
  leader_pct: number;
  attack_score: number;
  retreat_score: number;
  phase_tag: string;
}

export interface SectorRaceSeries {
  theme: string;
  side: "attack" | "retreat";
  latest_pct: number;
  latest_net_yi: number;
  points: Array<{
    tick_time: string;
    avg_pct: number;
    main_net_yi: number;
    limit_up_count: number;
  }>;
}

export interface SeesawPair {
  from_sector: string;
  to_sector: string;
  correlation: number | null;
  from_pct: number;
  to_pct: number;
  from_net_yi: number;
  to_net_yi: number;
  note: string;
}

export interface IntradaySentimentPoint {
  trade_date: string;
  tick_time: string;
  score: number;
  stage: string;
  limit_up_count: number;
  broken_count: number;
  limit_down_count: number;
  broken_rate: number;
  up_ratio: number;
  median_pct: number;
  prev_zt_premium: number;
  big_drawdown_count: number;
  yellow_white_diff: number;
  total_amount_yi: number;
}

export interface HotRankItem {
  trade_date: string;
  symbol: string;
  name: string;
  theme?: string;
  rank: number;
  prev_rank: number | null;
  rank_change: number;
  price: number;
  pct_chg: number;
  source: string;
}

export interface AuctionSectorMatrixItem {
  theme: string;
  avg_open_pct: number;
  high_open_count: number;
  limit_lock_count: number;
  nuke_count: number;
  cancel_trap_count: number;
  matched_amount_yi: number;
  leader_symbol: string;
  leader_name: string;
  leader_open_pct: number;
  stance: string;
}

export interface IntradaySectorRadarResponse {
  as_of: string;
  trade_date: string;
  session: string;
  flow_source: string;
  timeline_points_count: number;
  gate: IntradayGateStatus | null;
  decision_playbook: {
    window_label: string;
    stance: string;
    stance_level: "ok" | "warn" | "danger";
    position_cap_pct: number;
    actions: Array<{ tag: string; level: string; text: string }>;
  };
  fan_rotation: {
    regime: string;
    level: "ok" | "warn" | "danger";
    leader_switches: number;
    unique_leaders_count: number;
    unique_leaders: string[];
    sampled_ticks: number;
    top3_amount_share_pct: number;
    advice: string;
  };
  seesaw_pairs: SeesawPair[];
  sector_race_series: SectorRaceSeries[];
  attack_sectors: SectorRadarCard[];
  retreat_sectors: SectorRadarCard[];
  sentiment_intraday_curve: IntradaySentimentPoint[];
  negative_feedback_wall: {
    alert_level: "ok" | "warn" | "danger";
    summary: string;
    limit_down_count: number;
    limit_down_seal_yi: number;
    big_drawdown_count: number;
    broken_count: number;
    prev_multi_board_premium: number | null;
    items: Array<{
      symbol: string;
      name: string;
      theme: string;
      price: number;
      pct_chg: number;
      drawdown_pct: number;
      amount: number;
      prev_boards: number;
      tag: string;
      severity: number;
    }>;
  };
  hot_rank_top: HotRankItem[];
  hot_rank_surges: HotRankItem[];
  auction_sector_matrix: AuctionSectorMatrixItem[];
}

export interface LhbSeatRow {
  rank: number;
  branch_name: string;
  seat_category: string;
  seat_label: string;
  classify_source?: string;
  buy_wan: number;
  sell_wan: number;
  net_wan: number;
  month_buy_count?: number | null;
  win_rate_3d?: number | null;
}

export interface LhbBranchStatItem {
  branch_name: string;
  stat_period: string;
  buy_count: number;
  sell_count: number;
  total_buy_yi: number;
  avg_buy_wan: number;
  win_rate_1d: number | null;
  win_rate_3d: number | null;
  avg_ret_3d: number | null;
  style_inferred: string;
  updated_at: string;
}

export interface LhbBranchLabelItem {
  id: number;
  branch_keyword: string;
  seat_category:
    | "locked_hot_money"
    | "pioneer_hot_money"
    | "quant_hf"
    | "lhasa_retail"
    | "institution"
    | "normal_branch";
  seat_label: string;
  note: string;
  source: string;
  updated_at?: string;
}

export interface LhbSeatProfile {
  symbol: string;
  name: string;
  trade_date: string;
  reason?: string;
  profile_tag: string;
  profile_level: "bullish" | "neutral" | "warn" | "danger";
  score_adj: number;
  inst_net_yi: number;
  hot_money_net_yi: number;
  quant_net_yi: number;
  northbound_net_yi: number;
  quant_buy_ratio_pct: number;
  lhasa_buy_ratio_pct: number;
  lhasa_seat_count: number;
  highlight_seats: string[];
  risk_flags: string[];
  buy_seats: LhbSeatRow[];
  sell_seats: LhbSeatRow[];
}

export interface HighRecognitionWatchItem {
  symbol: string;
  name: string;
  theme: string;
  tactical_role: string;
  recognition_score: number;
  price: number;
  pct_chg: number;
  continuous_boards: number;
  amount_yi: number;
  main_net_yi: number;
  hot_rank: number | null;
  hot_rank_change: number | null;
  lhb_tag: string | null;
  badges: string[];
  dimension_scores: {
    echelon_cycle: number;
    capital_strength: number;
    lhb_seat: number;
    popularity_gene: number;
    sector_drive: number;
    catalyst_risk: number;
  };
  news_catalysts: string[];
  scenarios: {
    position_hint: string;
    strong: { label: string; trigger: string; action: string };
    divergence: { label: string; trigger: string; action: string };
    weak: { label: string; trigger: string; action: string };
  };
}

export interface PostMarketReplayResponse {
  as_of: string;
  trade_date: string;
  lhb_trade_date?: string;
  is_historical: boolean;
  available_replay_dates: string[];
  sentiment: Record<string, unknown>;
  sentiment_intraday_curve: IntradaySentimentPoint[];
  replay_theme: string;
  sector_evolution: Array<{
    theme: string;
    pattern: string;
    cycle_tag: string;
    limit_up_count: number;
    broken_count: number;
    limit_down_count: number;
    max_board: number;
    main_net_yi: number;
    end_pct: number;
    phase_open_pct: number | null;
    phase_mid_pct: number | null;
    phase_pm_pct: number | null;
    phase_tail_pct: number | null;
    leader_symbol: string;
    leader_name: string;
    leader_boards: number;
    points_count: number;
  }>;
  takeover_events: Array<{
    theme: string;
    type: string;
    challenger_symbol: string;
    challenger_name: string;
    challenger_boards: number;
    challenger_seal_time: string;
    old_leader_symbol: string;
    old_leader_name: string;
    old_leader_status: string;
    evidence: string;
  }>;
  resonance_events: Array<{
    theme: string;
    symbol: string;
    name: string;
    continuous_boards: number;
    first_seal_time: string;
    followers_20m_count: number;
    followers_names: string[];
    total_theme_lu: number;
    sector_delta_15m_pct: number | null;
    verdict: string;
    summary: string;
  }>;
  panic_reversals: Array<{
    symbol: string;
    name: string;
    theme: string;
    low_pct: number;
    pct_chg: number;
    rebound_amplitude_pct: number;
    amount_yi: number;
    tag: string;
    is_limit_up: boolean;
  }>;
  abnormal_suppress_radar: Array<{
    symbol: string;
    name: string;
    theme: string;
    continuous_boards: number;
    pct_chg: number;
    turnover_rate: number;
    dev_3d_pct: number | null;
    dev_10d_pct: number | null;
    dev_30d_pct: number | null;
    bench_aligned?: boolean;
    gap_to_severe_pct: number | null;
    is_suppressing: boolean;
    risk_level: "danger" | "warn" | "info" | "ok";
    status_tag: string;
  }>;
  lhb_seat_profiles: LhbSeatProfile[];
  replay_cockpit: SectorLinkageCompareResponse;
  index_benchmark_curve: Array<{ hhmm: string; pct: number; price: number }>;
  high_recognition_watch_pool: HighRecognitionWatchItem[];
}
