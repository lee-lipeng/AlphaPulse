/**
 * AlphaPulse v4.0 自主进化智能体与龙虎榜席位动力学强类型契约。
 */

import type { OperationResults } from "../lib/operations.generated";

export type EvolutionRegimeCode =
  | "ALL"
  | "HOT_SPECULATION"
  | "TREND_BULL"
  | "ROTATION_FAN"
  | "BEAR_DEFENSIVE";

export type EvolutionAutonomyLevel =
  | "lv1_advisory"
  | "lv2_guarded_semi"
  | "lv3_bounded_auto";

export interface LhbActionProbs {
  dump_open: number;
  sell_on_strength: number;
  lock_hold: number;
  add_position: number;
  intraday_t0: number;
}

export interface LhbDynamicSeatProfile {
  branch_name: string;
  as_of: string;
  regime_scope: string;
  effective_samples: number;
  observed_samples: number;
  confidence: number;
  avg_buy_wan: number;
  pref_20cm_ratio: number;
  pref_cap_mv_yi: number;
  action_probs: LhbActionProbs;
  dominant_action?: string;
  dominant_label?: string;
  exp_t1_open_pct: number | null;
  exp_t1_high_pct: number | null;
  exp_t1_fade_pct: number | null;
  exp_t1_seal_rate: number | null;
  exp_t3_ret_pct: number | null;
  drift_js_divergence: number;
  drift_alert_flag: boolean;
  inferred_archetype: string;
  suggested_category?: string;
  suggested_label?: string;
}

export interface LhbGraphEdge {
  branch_a?: string;
  branch_b?: string;
  partner_branch?: string;
  co_buy_count: number;
  pmi_score: number;
  same_exit_ratio: number;
  co_t1_open_avg?: number | null;
  co_t1_close_avg?: number | null;
  synergy_alpha_pct: number | null;
  relation_tag: string;
}

export interface LhbBranchDeepProfileResponse {
  branch_name: string;
  profile: Omit<LhbDynamicSeatProfile, "branch_name">;
  by_regime: Record<string, Omit<LhbDynamicSeatProfile, "branch_name">>;
  partners: LhbGraphEdge[];
  recent_trajectories: Array<{
    entry_date: string;
    symbol: string;
    entry_buy_wan: number;
    entry_net_wan: number;
    board_type: string;
    regime: string;
    t1_listed: boolean;
    t1_buy_wan: number;
    t1_sell_wan: number;
    t1_open_ret_pct: number | null;
    t1_high_ret_pct: number | null;
    t1_close_ret_pct: number | null;
    t1_intraday_fade: number | null;
    t3_close_ret_pct: number | null;
    observed_action: string;
  }>;
}

export interface LhbStockForecast {
  symbol: string;
  trade_date: string;
  regime: string;
  has_lhb_data: boolean;
  action_probs: LhbActionProbs | null;
  sell_pressure_prob?: number;
  hold_support_prob?: number;
  dominant_action: string | null;
  dominant_label: string;
  risk_level: "bullish" | "neutral" | "warn" | "danger";
  dynamics_score_adj: number;
  expected_t1_open_pct?: number | null;
  expected_t1_high_pct?: number | null;
  expected_t1_fade_pct?: number | null;
  alliances: LhbGraphEdge[];
  toxic_pairs: LhbGraphEdge[];
  golden_pairs: LhbGraphEdge[];
  drift_warnings?: string[];
  seat_breakdowns: Array<{
    branch_name: string;
    buy_wan: number;
    sell_wan: number;
    net_wan: number;
    confidence: number;
    archetype: string;
    drift_alert: boolean;
    dominant_action: string;
    dominant_label: string;
    action_probs: LhbActionProbs;
  }>;
  tactical_counterplay: string;
}

export interface LhbDriftRadarResponse {
  as_of: string;
  total_profiled_branches: number;
  drift_alerts: LhbDynamicSeatProfile[];
  darkhorse_branches: LhbDynamicSeatProfile[];
  graph_highlights: LhbGraphEdge[];
}

export interface EvolutionAdaptation {
  live_enabled: boolean;
  max_quote_age_seconds: number;
  min_live_indices: number;
  neutral_move_pct: number;
  full_move_pct: number;
  max_gate_adjustment: number;
  max_risk_shift_pct: number;
  lookback_days: number;
  min_samples: number;
  learning_rate: number;
  mean_reversion: number;
  max_multiplier_step: number;
  market_return_weight: number;
  bull_miss_pct: number;
  ai_min_samples: number;
  ai_mean_floor_pct: number;
  ai_risk_step_pct: number;
}

export interface EvolutionMarketPulse {
  expires_at?: number | null;
  status: string;
  reason: string;
  source: string;
  as_of?: string | null;
  weighted_change_pct?: number | null;
  indices: Array<{ symbol: string; name: string; pct_chg: number; as_of: string }>;
  gate_adjustment: number;
  risk_shift_pct: number;
}

export interface MarketCycleRegimeResponse {
  as_of: string;
  trade_date: string;
  regime: EvolutionRegimeCode;
  regime_label: string;
  confidence: number;
  index_trend_score: number | null;
  breadth_ma20_pct: number | null;
  breadth_ma60_pct: number | null;
  sentiment_score: number | null;
  broken_board_rate: number | null;
  volume_ratio_ma5: number | null;
  max_continuous_board: number | null;
  market_pulse?: EvolutionMarketPulse;
  reasons: string[];
  summary: string;
  index_details: Array<{
    symbol: string;
    name: string;
    score: number;
    above_ma20: boolean;
    ma20_slope_pct: number;
    ret_20d: number;
  }>;
  aligned_decision: {
    preferred_style: string;
    position_multiplier: number;
    preferred_strategies: string[];
  };
  recent_history: Array<{
    trade_date: string;
    regime: string;
    confidence: number;
    index_trend_score: number;
    breadth_score: number | null;
    sentiment_score: number | null;
    volume_ratio_ma5: number | null;
    broken_board_rate: number | null;
    summary: string;
  }>;
}

export interface StrategyHealthCard {
  strategy_id: string;
  strategy_name: string;
  sample_count: number;
  win_rate_pct: number | null;
  avg_t1_open_pct: number | null;
  avg_t1_high_pct: number | null;
  avg_t1_close_pct: number | null;
  benchmark_samples: number;
  avg_excess_pct: number | null;
  learning_return_pct: number | null;
  consecutive_losses: number;
  current_multiplier: number;
  is_cooled: boolean;
  health_status: "strong" | "healthy" | "warning" | "degraded" | "insufficient_data";
  diagnosis: string;
}

export interface EvolutionHealthResponse {
  as_of: string;
  current_regime: string;
  current_regime_label: string;
  health_score: number | null;
  scored_samples: number;
  lookback_days: number;
  degraded_count: number;
  strategies: StrategyHealthCard[];
  degraded_strategies: StrategyHealthCard[];
  ai_research_calibration: {
    bullish_samples: number;
    bullish_t5_hit_rate_pct: number | null;
    benchmark_samples: number;
    paired_avg_ret_t5: number | null;
    untagged_samples: number;
    avg_excess_pct: number | null;
    market_misses: number;
    bull_miss_count: number;
    recent_bull_misses: Array<{
      trade_date: string;
      symbol: string;
      name: string;
      verdict: string;
      ret_t5: number;
    }>;
  };
  portfolio_feedback: {
    closed_trades: number;
    win_rate_pct: number | null;
    avg_pnl_pct: number | null;
    top_mistake_tags: Array<{ tag: string; count: number }>;
  };
}

export interface PolicyFieldMeta {
  name: string;
  type: string;
  description: string;
  minimum: number | null;
  maximum: number | null;
  default: unknown;
  current: unknown;
}

export interface PolicyDomainCatalogItem {
  domain: string;
  label: string;
  tier: string;
  description: string;
  regime: string;
  regime_label: string;
  version_id: string;
  status: string;
  payload: Record<string, unknown>;
  default_payload: Record<string, unknown>;
  fields: PolicyFieldMeta[];
}

export interface PolicyVersionItem {
  version_id: string;
  domain: string;
  domain_label: string;
  regime: string;
  regime_label: string;
  parent_version_id: string | null;
  status: string;
  diff: Record<string, { before: unknown; after: unknown }>;
  payload: Record<string, unknown>;
  metrics: Record<string, unknown>;
  created_by: string;
  reason: string;
  proposal_id: string | null;
  canary_until_date: string | null;
  activated_at: string | null;
  created_at: string;
}

export interface EvolutionProposalItem {
  proposal_id: string;
  trigger_source: string;
  domain: string;
  domain_label: string;
  regime: string;
  regime_label: string;
  tier: string;
  risk_level: "low" | "medium" | "high";
  title: string;
  diagnosis_md: string;
  candidate_patch: Record<string, unknown>;
  guardrail_report: {
    gate1_passed?: boolean;
    violations?: string[];
    diff?: Record<string, { before: unknown; after: unknown }>;
  };
  backtest_evidence: Record<string, unknown>;
  shadow_metrics: Record<string, unknown>;
  status: string;
  shadow_start_date: string | null;
  shadow_target_days: number;
  activated_version_id: string | null;
  watchdog_outcome?: string | null;
  watchdog_reason?: string | null;
  user_feedback: string;
  created_at: string;
  updated_at: string;
}

export interface EvolutionAuditItem {
  id: number;
  actor: string;
  action_type: string;
  domain: string;
  regime: string;
  from_version: string | null;
  to_version: string | null;
  proposal_id: string | null;
  summary: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface EvolutionOverviewResponse {
  as_of: string;
  governance: {
    autonomy_level: EvolutionAutonomyLevel;
    daily_token_budget: number;
    adaptation: EvolutionAdaptation;
    adaptation_fields: Array<Omit<PolicyFieldMeta, "current" | "name" | "default"> & {
      name: keyof EvolutionAdaptation;
      default: number | boolean;
    }>;
    current_regime: EvolutionRegimeCode;
    current_regime_label: string;
  };
  summary_counts: {
    health_score: number | null;
    degraded_strategies: number;
    pending_proposals: number;
    shadow_running: number;
    canary_versions: number;
    review_required_versions?: number;
    lhb_drift_alerts: number;
    lhb_darkhorses: number;
    profiled_lhb_branches: number;
    closed_decisions?: number;
    decision_win_rate_pct?: number | null;
  };
  regime: MarketCycleRegimeResponse;
  health: EvolutionHealthResponse;
  timing_gate?: EvolutionTimingGateResponse;
  decision_summary?: DecisionReplaySummary;
  domains: PolicyDomainCatalogItem[];
  proposals: EvolutionProposalItem[];
  versions: PolicyVersionItem[];
  audit_events: EvolutionAuditItem[];
  lhb_radar: LhbDriftRadarResponse;
}

export type DecisionSignalReplayItem = OperationResults["evolution_list_decision_signals_replay"]["items"][number];

export interface DecisionReplaySummary {
  total_records: number;
  closed_records: number;
  pending_records: number;
  win_count: number;
  deviation_count: number;
  win_rate_pct: number | null;
  avg_t1_ret_pct: number | null;
  avg_excess_alpha_t1: number | null;
  washout_stop_count: number;
  faded_win_count: number;
}

export interface DecisionReplayResponse {
  as_of: string;
  filter_trade_date: string | null;
  summary: DecisionReplaySummary;
  by_source: Array<{
    source_engine: string;
    source_label: string;
    total: number;
    closed: number;
    wins: number;
    win_rate_pct: number | null;
  }>;
  root_cause_counts: Array<{
    code: string;
    label: string;
    count: number;
    is_structural_flaw: boolean;
  }>;
  items: DecisionSignalReplayItem[];
}

export interface LagRiskAssessment {
  lag_risk_score: number;
  lag_risk_level: "low" | "medium" | "high";
  is_inflection_point: boolean;
  is_self_healing: boolean;
  distinct_eval_days: number;
  early_win_rate_pct: number | null;
  recent_win_rate_pct: number | null;
  early_avg_ret_pct: number | null;
  recent_avg_ret_pct: number | null;
  lag_reasons: string[];
}

export interface TimingGateCheckItem {
  key: string;
  name: string;
  passed: boolean;
  detail: string;
}

export interface RootCauseBreakdownItem {
  code: string;
  label: string;
  count: number;
  share_pct: number;
  is_structural_flaw: boolean;
  target_domains: string[];
  advice: string;
}

export interface EvolutionTimingGateResponse {
  as_of: string;
  verdict: "TRIGGER_EVOLVE" | "HOLD_OBSERVE" | "DEFER_LAG_RISK" | "DEFER_EXTERNAL_BETA" | "HOLD_COOLDOWN";
  verdict_label: string;
  verdict_tone: "accent" | "ok" | "warn" | "muted";
  should_evolve: boolean;
  necessity_score: number;
  headline: string;
  rationale_md: string;
  current_regime: string;
  current_regime_label: string;
  sample_stats: {
    total_closed: number;
    distinct_days: number;
    win_count: number;
    deviation_count: number;
    win_rate_pct: number | null;
    deviation_rate_pct: number;
    avg_t1_ret_pct: number | null;
    top1_loss_symbol_share_pct: number;
    structural_flaw_ratio_pct: number;
    external_beta_ratio_pct: number;
    days_since_last_evolution: number | null;
  };
  lag_assessment: LagRiskAssessment;
  checks: TimingGateCheckItem[];
  dominant_root_cause: RootCauseBreakdownItem | null;
  root_cause_breakdown: RootCauseBreakdownItem[];
  targeted_domains: string[];
  targeted_actions: Array<{
    root_cause_code: string;
    root_cause_label: string;
    share_pct: number;
    target_domains: string[];
    action_advice: string;
  }>;
}


export interface EvolutionSynergyModuleItem {
  id: string;
  label: string;
  status: "closed_loop" | "observed" | string;
  samples?: number;
  drift_count?: number;
  noise_pct?: number;
}

export interface EvolutionSynergyHypothesis {
  source_module: string;
  domain: string;
  regime: string;
  title: string;
  patch: Record<string, unknown>;
  rationale: string;
  risk_level: string;
  gate1_diff?: Record<string, unknown>;
}

export interface EvolutionSynergyReport {
  as_of: string;
  version: string;
  active_regime: string;
  connected_modules: EvolutionSynergyModuleItem[];
  telemetry: {
    portfolio_behavior: {
      sample_count: number;
      win_rate_pct: number | null;
      avg_loss_pct: number;
      avg_win_pct?: number;
      avg_r_multiple?: number | null;
      stop_out_noise_ratio_pct?: number;
      plan_compliance_pct: number | null;
    };
    factor_ic: {
      sample_pairs: number;
      factor_ics: Record<string, number | null>;
      window_days?: number;
    };
    ai_and_catalyst: {
      ai_bull_samples: number;
      ai_avoid_samples: number;
      ai_bull_avg_t5_pct?: number | null;
      ai_avoid_avg_t5_pct?: number | null;
      sa_catalyst_count: number;
      notify_duplicate_noise_pct: number;
    };
  };
  hypotheses: EvolutionSynergyHypothesis[];
}

export interface RuntimeSchedulerJobConfig {
  enabled: boolean;
  trigger: "cron" | "interval" | string;
  cron_expr?: string | null;
  interval_seconds?: number | null;
  description?: string;
}

export interface RuntimeConfigEffective {
  broad_etf_catalog: Array<Record<string, unknown>>;
  trading_cost: {
    commission_rate: number;
    stamp_tax_rate: number;
    min_commission_cny?: number;
    default_slippage_bps: number;
  };
  black_swan: {
    vix_warn: number;
    hy_oas_pct: number;
    real_10y_tips_pct: number;
    [key: string]: number;
  };
  risk_radar?: Record<string, number>;
  runtime_profiles?: Record<string, Record<string, number>>;
  scheduler_jobs: Record<string, RuntimeSchedulerJobConfig>;
}

export interface RuntimeConfigView {
  ok?: boolean;
  effective: RuntimeConfigEffective;
  overrides: Record<string, unknown>;
  override_keys: string[];
}
