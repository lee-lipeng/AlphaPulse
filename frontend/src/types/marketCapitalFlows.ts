import type { AnomalyEventItem, OfficialAnomalyExplanationItem, OfficialAbnormalMonitorItem, QuoteSnapshot, AuctionAnalysisResponse } from "./marketQuotes";
import type { ThemeLifecycleItem } from "./marketPortfolio";
import type { ThemeHeightMatrix, ReboundDragonItem, BigNoodleItem } from "./marketSectorLinkage";
import type { GlobalAnchorItem, MacroOverviewResponse } from "./marketMacroIndicators";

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
  official_anomaly_explanations?: OfficialAnomalyExplanationItem[];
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
  seal_to_amount_pct?: number;
  seal_to_circ_pct?: number;
  circ_mv_yi?: number | null;
  n_day_m_board?: string;
  continue_day_text?: string;
  official_monitor_label?: string;
  official_monitor_range?: string;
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
  limit_reason?: string;
  buy_amount: number;
  sell_amount: number;
  net_amount: number;
  org_net_amount?: number;
  org_buy_num?: number;
  org_sell_num?: number;
  hot_money_net_amount?: number;
  hot_rank?: number | null;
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
  nuclear_drop_count?: number;
  sky_to_floor_count?: number;
  prev_zt_red_ratio?: number;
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
  exclude_st?: boolean;
  theme_lifecycles?: ThemeLifecycleItem[];
  theme_height_matrix?: ThemeHeightMatrix;
  rebound_dragons?: ReboundDragonItem[];
  sentiment: SentimentSummary;
  regulatory_watch?: RegulatoryWatchItem[];
  official_limit_up_stats?: {
    trade_date: string;
    seal_rate_pct: number | null;
    open_stock_count: number;
    limit_up_stock_count: number;
    touched_limit_up_stock_count: number;
    page_boards: Array<{
      board_level: string;
      stock_count: number;
      promotion_rate: number | null;
    }>;
    exact_boards: Array<{
      board_num: number;
      stock_count: number;
    }>;
  } | null;
  official_abnormal_monitors?: OfficialAbnormalMonitorItem[];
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
      first_seal_time?: string;
      broken_count?: number;
      turnover_rate: number;
      amount: number;
    }>;
    limit_down: Array<{
      symbol: string;
      name: string;
      theme: string;
      price: number;
      pct_chg: number;
      pullback_pct: number | null;
      seal_amount?: number;
      continuous_down?: number;
      first_seal_time?: string;
      broken_count?: number;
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
      prev_boards?: number;
    }>;
    big_noodle?: BigNoodleItem[];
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
  entry_pattern?: string;
  market_stage?: string;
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
