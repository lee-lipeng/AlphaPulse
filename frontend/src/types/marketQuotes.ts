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
  exchange_timestamp?: string | null;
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

export interface DynamicWatchlistGroup {
  group_id: string;
  name: string;
  is_dynamic: true;
  strategy_id: string;
  strategy_name: string;
  strategy_source: "builtin" | "custom" | "plugin" | string;
  library_type: "custom" | "module";
  origin?: "manual" | "nl_screener" | "ai_assistant" | null;
  origin_label?: string | null;
  strategy_exists: boolean;
  universe_scope: "core" | "watchlist" | "lake";
  universe_scope_label: string;
  exclude_st: boolean;
  exclude_bse: boolean;
  max_items: number;
  refresh_interval_sec: number;
  last_matched_count: number;
  last_scanned_count: number;
  last_refreshed_at: string;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface DynamicWatchlistItem extends WatchlistEntry {
  is_dynamic: true;
  in_static_watchlist: boolean;
  theme: string;
  score: number | null;
  reasons: string[];
  ret_5d?: number | null;
  ret_20d?: number | null;
  rps20?: number | null;
  volume_ratio?: number | null;
  rsi14?: number | null;
  bias20?: number | null;
}

export interface DynamicWatchlistGroupDetailResponse {
  group: DynamicWatchlistGroup;
  quote_source?: string;
  refreshed?: boolean;
  strategy_exists?: boolean;
  items: DynamicWatchlistItem[];
}

export interface CopilotDynamicGroupSavedCardData extends DynamicWatchlistGroup {
  top_items?: Array<{
    symbol: string;
    name: string;
    price?: number | null;
    pct_chg?: number | null;
    score?: number | null;
  }>;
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
  seal_history?: Array<{
    time: string;
    seal_amount: number;
    is_sealed: boolean;
    price: number;
  }>;
  large_flow_curve?: Array<{
    time: string;
    cum_net_wan: number;
    is_big: boolean;
  }>;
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

export interface OfficialAbnormalMonitorItem {
  symbol: string;
  name: string;
  monitor_type: number;
  monitor_label: string;
  is_severe: boolean;
  start_date: string;
  end_date: string;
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
  abnormal_monitor?: OfficialAbnormalMonitorItem | null;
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
  unmatched_bid_wan?: number;
  unmatched_ask_wan?: number;
  cancel_rate_pct?: number | null;
  signal: string;
  signal_type: "bullish" | "bearish" | "warning" | "neutral";
  has_prev_divergence?: boolean;
  fuyao_tags?: string[];
  fuyao_opportunities?: string[];
}

export interface FuyaoAuctionBenchmarkItem {
  symbol: string;
  name: string;
  auction_pct: number;
  tags: string[];
}

export interface FuyaoAuctionOpportunityItem {
  symbol: string;
  name: string;
  warn_type: string;
  warn_name: string;
  warn_time: string;
  bid_price: number;
  bid_change_pct: number | null;
  bid_amount: number;
  grade?: string | null;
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
  fuyao_benchmark?: FuyaoAuctionBenchmarkItem[];
  fuyao_opportunities?: FuyaoAuctionOpportunityItem[];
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
  analysis_reason?: string;
  keywords?: string[];
}

export interface OfficialAnomalyExplanationItem {
  symbol: string;
  name: string;
  tag_name: string;
  analysis_content: string;
  keywords: string[];
}
