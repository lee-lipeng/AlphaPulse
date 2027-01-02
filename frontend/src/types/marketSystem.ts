import type { IntradayRegimeMode } from "./marketIntraday";
import type { QuoteSnapshot, KlineResponse, MultiPeriodResonanceResponse } from "./marketQuotes";
import type { EventRiskGuard } from "./marketCapitalFlows";
import type { StockFundamentalsResponse, StockTradePlanResponse } from "./marketPortfolio";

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
    headline?: string;
    action_headline?: string;
    action_rule?: string;
    score?: number;
    overridden?: boolean;
  } | null;
  tilt_alert?: {
    active: boolean;
    level: string;
    headline: string;
    detail: string;
  } | null;
  indices: QuoteSnapshot[];
  sentiment: {
    exclude_st: boolean;
    max_board?: number | null;
    broken_board_rate?: number | null;
    prev_zt_premium?: number | null;
    sentiment_score?: number | null;
    sentiment_stage?: string | null;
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
    description?: string;
    interval_seconds?: number | null;
    cron_expr?: string | null;
    last_run_at?: string | null;
    last_status?: "ok" | "error" | null;
    last_duration_ms?: number | null;
    last_error?: string | null;
    run_count?: number;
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
    missing_indices: string[];
    daily_bars_full_date: string;
    daily_bars_target_count: number;
    breadth_date: string;
    breadth_sample_count: number;
    breadth_required_count: number;
    breadth_min_bars: number;
    sentiment_date: string;
    etf_date: string;
    options_date: string;
    macro_date: string;
  };
}
