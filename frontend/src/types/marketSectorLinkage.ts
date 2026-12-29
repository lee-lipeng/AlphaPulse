import type { IntradayGateStatus, IntradayRegimeMode } from "./marketIntraday";
import type { LhbSeatProfile, HighRecognitionWatchItem } from "./marketSectorReplay";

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

export interface BatchIntraday1mItem {
  symbol: string;
  name: string;
  price: number;
  prev_close: number;
  pct_chg: number;
  dist_vwap_pct: number;
  points: SectorOverlayPoint[];
  events: SectorOverlayEvent[];
}

export interface BatchIntraday1mResponse {
  trade_date: string;
  is_historical: boolean;
  session: string;
  index_curve: Array<{ hhmm: string; pct: number; price?: number }>;
  series: Record<string, BatchIntraday1mItem>;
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

export type {
  LhbSeatRow,
  LhbBranchStatItem,
  LhbBranchLabelItem,
  LhbSeatProfile,
  HighRecognitionWatchItem,
} from "./marketSectorReplay";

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

// === v5.0 超短线实时决策修改、作战计划单、压异动沙盘、二维天梯与联盯预设 ===

export type BattlePlanStatus =
  | "pending"
  | "auction_pass"
  | "auction_fail"
  | "triggered"
  | "entered"
  | "stopped"
  | "abandoned";

export interface DailyBattlePlanItem {
  id: number;
  trade_date: string;
  symbol: string;
  name: string;
  theme: string;
  role: string;
  auction_open_min_pct: number | null;
  auction_open_max_pct: number | null;
  auction_min_amount_wan: number | null;
  entry_trigger: string;
  entry_price: number | null;
  stop_loss: number | null;
  target_price: number | null;
  position_pct: number | null;
  invalidation_rule: string;
  status: BattlePlanStatus;
  notes: string;
  sort_order: number;
  live_price?: number | null;
  live_pct_chg?: number | null;
  open_pct?: number | null;
  auto_hint?: string;
}

export interface IntradayLiveOverride {
  active: boolean;
  trade_date: string;
  gate_mode_override: "auto" | IntradayRegimeMode;
  ignore_vix_discount: boolean;
  unlock_strategies: boolean;
  max_dist_vwap_override: number | null;
  min_confidence_override: number | null;
  note: string;
  updated_at: string;
}

export interface BlacklistItem {
  id: number;
  symbol: string;
  name: string;
  reason: string;
  expires_date: string | null;
  created_at: string;
}

export interface CompareGroupPreset {
  id: string;
  name: string;
  symbols: string[];
}

export interface RedlineProjectionRow {
  offset_label: string;
  trade_date: string;
  binding_base_date_10d: string;
  binding_base_close_10d: number;
  trigger_price_10d: number;
  trigger_price_30d: number;
  binding_trigger_price: number;
  safe_max_close: number;
  safe_gain_from_now_pct: number;
  would_trigger_on_limit_up: boolean;
}

export interface RedlineSandboxResponse {
  symbol: string;
  name: string;
  benchmark: string;
  actual_benchmark: string;
  limit_pct?: number;
  current_price?: number;
  current_dev_3d_pct?: number;
  three_day_threshold_pct?: number;
  abnormal_3d_count_in_10d?: number;
  current_dev_10d_pct?: number;
  current_dev_30d_pct?: number;
  hypothetical_bench_pct?: number;
  data_status: string;
  message?: string;
  projections: RedlineProjectionRow[];
}

export interface AuctionCurvePoint {
  symbol: string;
  trade_date: string;
  tick_time: string;
  price: number;
  prev_close: number;
  open_pct: number;
  bid1_vol: number;
  ask1_vol: number;
  unmatched_bid_vol: number;
  unmatched_ask_vol: number;
}

export interface AuctionCurveResponse {
  symbol: string;
  trade_date: string;
  points: AuctionCurvePoint[];
  cancel_rate_pct: number | null;
  last_30s_delta_pct: number | null;
  has_fine_curve: boolean;
}

export interface ThemeHeightMatrixCell {
  symbol: string;
  name: string;
  board_type: string;
  first_seal_time: string;
  seal_amount: number;
  n_day_m_board: string;
}

export interface ThemeHeightMatrix {
  themes: string[];
  rows: Array<{
    row_key: string;
    label: string;
    cells: Record<string, ThemeHeightMatrixCell[]>;
  }>;
}

export interface ReboundDragonItem {
  symbol: string;
  name: string;
  theme: string;
  n_day_m_board: string;
  board_hits: number;
  span_days: number;
  status: string;
  price: number;
  pct_chg: number;
  amount_yi: number;
}

export interface BigNoodleItem {
  symbol: string;
  name: string;
  theme: string;
  price: number;
  pct_chg: number;
  drawdown_from_high_pct: number;
  amount: number;
  turnover_rate: number;
  noodle_tag: string;
}

export interface CopilotSavedStrategyCardData {
  strategy_id: string;
  name: string;
  category: string;
  description: string;
  dsl: {
    logic: "AND" | "OR";
    rules: Array<{ field: string; op: string; value: number }>;
  };
  source: "custom";
  library_type?: "custom";
  library_label?: string;
  origin?: "manual" | "nl_screener" | "ai_assistant";
  origin_label?: string;
  nl_prompt?: string;
  readable_rules?: string;
  backtest_summary?: {
    total_return_pct?: number | null;
    excess_return_pct?: number | null;
    max_drawdown_pct?: number | null;
    sharpe_ratio?: number | null;
    win_rate_pct?: number | null;
    total_trades?: number | null;
    days?: number | null;
  } | null;
  updated?: boolean;
}

export interface CopilotActionCardData {
  card_id: string;
  action_type:
    | "set_watchlist_alert"
    | "update_position_stop_target"
    | "add_battle_plan"
    | "set_gate_override"
    | "add_blacklist"
    | "update_lhb_branch_label"
    | "rollback_policy_version"
    | "batch_add_watchlist"
    | "adopt_trade_plan"
    | "upsert_simulated_position"
    | "record_trade_journal"
    | "save_daily_review_note"
    | "delete_custom_strategy";
  symbol: string;
  name: string;
  live_price: number | null;
  title: string;
  summary: string;
  payload: Record<string, unknown>;
}

export interface ShadowLogItem {
  id: number;
  trade_date: string;
  track: "champion" | "shadow" | string;
  strategy_id: string;
  symbol: string;
  name: string;
  trigger_price: number;
  confidence_score: number;
  t1_open_ret_pct: number | null;
  t1_high_ret_pct: number | null;
  t1_close_ret_pct: number | null;
}
