import type { StrategyDsl } from "./marketMacroIndicators";

export interface SimulatedPositionItem {
  symbol: string;
  name: string;
  theme: string;
  shares: number;
  available_shares?: number;
  frozen_shares?: number;
  is_t0_eligible?: boolean;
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
  suggested_stop_loss?: number | null;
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
  anchor_trade_date?: string;
  base_price: number;
  current_price: number | null;
  ret_since_report_pct: number | null;
  ret_t3?: number | null;
  ret_t5?: number | null;
  ret_t10?: number | null;
  t3_date?: string | null;
  t5_date?: string | null;
  t10_date?: string | null;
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

export interface McpToolRuntimeMetric {
  calls: number;
  ok_count: number;
  error_count: number;
  coalesced_count: number;
  avg_duration_ms: number;
  last_duration_ms: number;
  last_ok: boolean;
  last_called_at: string;
}

export interface McpToolCatalogItem {
  name: string;
  label?: string;
  category?: string;
  description: string;
  pages?: string[];
  tags?: string[];
  read_only?: boolean;
  access_level?: string;
  builtin?: boolean;
  version?: string;
  mcp_exposed: boolean;
  rest_exposed?: boolean;
  runtime?: McpToolRuntimeMetric | null;
  inputSchema: Record<string, unknown>;
}

export interface McpDataSourceCard {
  short_name?: string;
  description?: string;
  scan_markets?: string[];
  provider_id: string;
  name: string;
  priority: number;
  enabled: boolean;
  available: boolean;
  circuit_state: string;
  total_calls: number;
  total_failures: number;
  success_rate: number;
  avg_latency_ms: number;
  capabilities: string[];
  last_error: string;
}

export interface McpDataSourcesSummary {
  healthy_count: number;
  total_count: number;
  push2_cooldown: {
    cooling: boolean;
    remaining_sec: number;
    consecutive_trips: number;
    last_reason: string;
  };
  providers: McpDataSourceCard[];
}

export interface McpGatewayRuntimeSummary {
  total_calls: number;
  ok_calls: number;
  error_calls: number;
  coalesced_calls: number;
  avg_duration_ms: number;
}

export interface McpFuyaoLocalStatus {
  configured: boolean;
  daily_limited: boolean;
  endpoint: string;
  cached_online: boolean | null;
  cached_tool_count: number;
  cached_domains: Record<string, number>;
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
  auth_required?: boolean;
  data_sources_summary?: McpDataSourcesSummary;
  tool_runtime?: McpGatewayRuntimeSummary;
  fuyao_mcp?: McpFuyaoLocalStatus;
  tools: McpToolCatalogItem[];
  extension_access: boolean;
  extension_tools: McpToolCatalogItem[];
  local_tools?: McpToolCatalogItem[];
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
  rest_examples?: {
    directory?: { method: string; url: string; fields: string[] };
    read?: { method: string; url: string; body: { arguments: Record<string, unknown> } };
    batch?: { method: string; url: string; body: { calls: Array<{ tool: string; arguments: Record<string, unknown> }> } };
  };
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

export interface DataToolBatchInvokeResponse {
  total: number;
  ok_count: number;
  failed_count: number;
  results: DataToolInvokeResponse[];
}

export interface McpJsonRpcResponse {
  jsonrpc: string;
  id?: string | number | null;
  result?: Record<string, unknown>;
  error?: { code: number; message: string };
}

export type CopilotMessageStatus = "streaming" | "done" | "stopped" | "error";

export interface CopilotSteerNote {
  id: string;
  message: string;
  status: "pending" | "applied";
  createdAt: number;
}

export interface CopilotQueuedMessage {
  id: string;
  text: string;
  createdAt: number;
}

export interface CopilotToolTrace {
  call_id: string;
  tool: string;
  label: string;
  arguments?: Record<string, unknown>;
  status: "running" | "done" | "error" | "stopped";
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
  domain_latencies_ms?: Record<string, number>;
  total_duration_ms?: number;
  message: string;
}

export interface StockFundamentalsResponse {
  symbol: string;
  is_equity: boolean;
  source: string;
  financials_source?: string;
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
    roe_deduct?: number | null;
    roa?: number | null;
    gross_margin?: number | null;
    net_margin?: number | null;
    revenue_yoy?: number | null;
    net_profit_yoy?: number | null;
    operating_profit_yoy?: number | null;
    debt_to_asset?: number | null;
    current_ratio?: number | null;
    quick_ratio?: number | null;
    cash_operating_index?: number | null;
    net_profit_cash_content?: number | null;
    eps?: number | null;
    operating_cf_per_share?: number | null;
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
