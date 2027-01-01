import type { EventRiskGuard } from "./marketCapitalFlows";
import type { IntradayLiveOverride } from "./marketSectorLinkage";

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
  unadjusted_gate_score?: number;
  index_adjustment?: number;
  index_quote_as_of?: string;
  index_expires_at?: number;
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
  overridden?: boolean;
  model_mode?: IntradayRegimeMode;
  model_position_cap_pct?: number;
  model_headline?: string;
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
  user_action?: "" | "ignored" | "entered" | "watching";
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
  blocked_candidate_count?: number;
  blocked_preview?: Array<{
    symbol: string;
    name: string;
    pct_chg?: number;
    confidence_score?: number;
  }>;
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
  gate: IntradayGateStatus & {
    model_mode?: IntradayRegimeMode;
    overridden?: boolean;
    vix_discount_ignored?: boolean;
  };
  shadow_blocked_total?: number;
  live_override?: IntradayLiveOverride;
  blacklist_count?: number;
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
