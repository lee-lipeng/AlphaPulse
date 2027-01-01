/** 全球宏观经济分析、资金流向传导与 AI 投委会类型定义。 */

export interface GlobalMacroNetworkConfig {
  direct_first: boolean;
  has_proxy: boolean;
  proxy_url_masked: string;
  has_fred_api_key: boolean;
  fred_api_key_masked: string;
  last_sync_at: string;
  source_health: Record<string, unknown>;
}

export interface GlobalMacroBanner {
  liquidity_regime: string;
  liquidity_signal: string;
  cycle_quadrant: string;
  cycle_quadrant_label: string;
  dollar_smile_zone: string;
  dollar_smile_label: string;
  risk_temperature: number;
  risk_regime_label: string;
  open_rai_score?: number | null;
  open_rai_label?: string;
  fedwatch_12m_bp?: number | null;
  yen_carry_score?: number | null;
  cio_headline: string;
}

export interface UsdNetLiquidityPoint {
  date: string;
  net_liquidity_b: number;
  fed_assets_b: number;
  tga_b: number;
  rrp_b: number;
}

export interface ChinaMoneyHistoryPoint {
  date: string;
  m2_yoy: number;
  m1_yoy: number | null;
  scissors: number | null;
}

export interface GlobalMacroLiquidityPanel {
  regime: string;
  signal: string;
  usd_net_liquidity: {
    available: boolean;
    as_of: string | null;
    fed_assets_source?: string;
    net_liquidity_b: number | null;
    fed_assets_b: number | null;
    tga_b: number | null;
    rrp_b: number | null;
    bank_reserves_b: number | null;
    bank_reserves_date: string | null;
    srf_usage_b: number | null;
    discount_window_b: number | null;
    delta_4w_b: number | null;
    delta_13w_b: number | null;
    yoy_pct: number | null;
    plumbing_stress_level: "normal" | "elevated" | "critical";
    plumbing_flags: string[];
    history: UsdNetLiquidityPoint[];
  };
  cb_balance_pulses: Array<{
    series_id: string;
    label: string;
    value: number;
    unit: string;
    obs_date: string | null;
    momentum_3m: number | null;
    stance: string;
  }>;
  cb_expanding_count: number;
  cb_tracked_count: number;
  bis_cross_border_usd?: {
    available: boolean;
    usd_nonus_credit_b: number | null;
    as_of: string | null;
    yoy_pct: number | null;
    history: Array<{ date: string; value_b: number }>;
  };
  china_credit_pulse: {
    as_of: string | null;
    m2_yoy: number | null;
    m1_yoy: number | null;
    m1_m2_scissors: number | null;
    social_fin_latest_yi: number | null;
    social_fin_3m_yi: number | null;
    lpr_1y: number | null;
    lpr_5y: number | null;
    rrr_large: number | null;
    fx_reserves_usd_yi: number | null;
    gold_reserves_wan_oz: number | null;
    history: ChinaMoneyHistoryPoint[];
  };
}

export interface CentralBankRateRow {
  series_id: string;
  name: string;
  region: string;
  rate_pct: number;
  obs_date: string;
  chg_6m_bp: number;
  stance: string;
  cpi_yoy: number | null;
  real_policy_rate: number | null;
}

export interface Us10yDecompPoint {
  date: string;
  us10y: number;
  real_tips: number | null;
  breakeven: number | null;
  term_premium: number | null;
  cn10y: number | null;
}

export interface FedWatchMeetingRow {
  meeting_date: string;
  implied_rate: number | null;
  implied_7d: number | null;
  implied_30d: number | null;
  repricing_7d_bp: number | null;
  repricing_30d_bp: number | null;
  prob_cut_50bp: number;
  prob_cut_25bp: number;
  prob_hold: number;
  prob_hike_25bp: number;
  cum_change_bp: number;
}

export interface FedWatchPanel {
  available: boolean;
  source: string;
  snapshot_date: string | null;
  date_7d: string | null;
  date_30d: string | null;
  current_rate: number | null;
  terminal_rate: number | null;
  cum_12m_change_bp: number | null;
  repricing_7d_bp: number | null;
  repricing_30d_bp: number | null;
  repricing_label: string;
  next_meeting: FedWatchMeetingRow | null;
  meetings: FedWatchMeetingRow[];
}

export interface GlobalMacroRatesPanel {
  us_curve: {
    "3M": number | null;
    "2Y": number | null;
    "5Y": number | null;
    "10Y": number | null;
    "30Y": number | null;
    as_of: string | null;
  };
  cn_curve: {
    "2Y": number | null;
    "5Y": number | null;
    "10Y": number | null;
    "30Y": number | null;
    as_of: string | null;
  };
  spreads: {
    us_2s10s_bp: number | null;
    us_3m10y_bp: number | null;
    cn_2s10s_bp: number | null;
    cn_us_10y_spread_bp: number | null;
    eu_10y?: number | null;
    us_effr: number | null;
    us_sofr: number | null;
  };
  curve_regime: {
    code: string;
    label: string;
    us2y_chg_20d_bp: number | null;
    us10y_chg_20d_bp: number | null;
    implication: string;
  };
  us10y_decomposition: {
    nominal_10y: number | null;
    real_10y_tips: number | null;
    breakeven_10y: number | null;
    forward_5y5y: number | null;
    term_premium_10y: number | null;
    real_chg_20d_bp: number | null;
    breakeven_chg_20d_bp: number | null;
    history: Us10yDecompPoint[];
  };
  fedwatch?: FedWatchPanel;
  central_banks: CentralBankRateRow[];
  cb_diffusion: {
    cut_count: number;
    hike_count: number;
    hold_count: number;
    net_cutting: number;
    label: string;
  };
}

export interface OpenRaiPanel {
  available: boolean;
  score: number | null;
  momentum_20d: number | null;
  regime_label: string;
  as_of: string | null;
  components: Array<{ key: string; name: string; zscore: number; as_of: string }>;
  history: Array<{ date: string; score: number }>;
}

export interface OecdCliPanel {
  available: boolean;
  summary: Array<{
    region: string;
    name: string;
    value: number;
    chg_3m: number | null;
    obs_date: string | null;
    stance: string;
  }>;
  history: Array<Record<string, string | number | undefined>>;
}

export interface ImfWeoPanel {
  available: boolean;
  years: number[];
  us_minus_row_gdp_y0: number | null;
  rows: Array<{
    region: string;
    name: string;
    gdp_y0: number | null;
    gdp_y1: number | null;
    gdp_y2: number | null;
    cpi_y0: number | null;
    cpi_y1: number | null;
    debt_gdp_y0: number | null;
    debt_gdp_y1: number | null;
  }>;
}

export interface BisDebtRadarRow {
  region: string;
  name: string;
  credit_gap_pct: number | null;
  dsr_pct: number | null;
  as_of: string | null;
  status: string;
}

export interface GlobalMacroCycleRiskPanel {
  quadrant: {
    code: string;
    label: string;
    description: string;
    growth_score: number;
    inflation_score: number;
    growth_signals: Array<{ name: string; value: number; score: number }>;
    inflation_signals: Array<{ name: string; value: number; score: number }>;
    favored_assets: string[];
    trajectory: Array<{ month: string; growth: number; inflation: number }>;
  };
  risk_temperature: number;
  risk_regime_label: string;
  open_rai?: OpenRaiPanel;
  oecd_cli?: OecdCliPanel;
  imf_weo?: ImfWeoPanel;
  bis_debt_radar?: BisDebtRadarRow[];
  recession_credit_radar: {
    sahm_rule: number | null;
    sloos_ci_tightening: number | null;
    hy_oas_pct: number | null;
    hy_oas_pctile: number | null;
    hy_oas_5d_chg_bp: number | null;
    ig_oas_pct: number | null;
    ccc_oas_pct: number | null;
    nfci: number | null;
    stlfsi: number | null;
    vix: number | null;
    initial_claims_4w_k: number | null;
    us_debt_trillions: number | null;
    us_debt_avg_rate_pct: number | null;
    cn_gdp_yoy: number | null;
    cn_pmi_mfg: number | null;
    cn_cpi_yoy: number | null;
    cn_ppi_yoy: number | null;
    us_cpi_yoy: number | null;
    us_core_pce_yoy: number | null;
    us_unrate: number | null;
    de_ifo: number | null;
    jp_cpi_yoy: number | null;
  };
  dollar_smile: {
    zone: string;
    label: string;
    description: string;
    dxy_price: number | null;
    dxy_pct_chg: number | null;
    usd_broad_20d_chg_pct: number | null;
  };
}

export interface CrossAssetAnchorItem {
  code: string;
  name: string;
  category: string;
  region: string;
  price: number;
  pct_chg: number;
  source: string;
}

export interface GlobalMacroPlaybook {
  cio_headline: string;
  tier1_global_matrix: Array<{
    asset_id: string;
    name: string;
    group: string;
    score: number;
    stance: string;
    etf_proxy: string;
    driver: string;
  }>;
  tier2_a_share_styles: Array<{
    style: string;
    etf: string;
    bias: string;
    rationale: string;
  }>;
  a_share_cross_verification: {
    a_share_temperature: number | null;
    a_share_regime: string | null;
    diagnosis: string;
  };
  opportunities: Array<{ title: string; logic: string; falsification: string }>;
  risks: Array<{ title: string; logic: string; falsification: string }>;
}

export interface GlobalCalendarEvent {
  event_id: string;
  event_time: string;
  country: string;
  event_name: string;
  importance: string;
  previous: number | null;
  consensus: number | null;
  actual: number | null;
  surprise_z: number | null;
  source: string;
}

export interface MacroBlackSwanAlert {
  rule_type: string;
  severity: "P0" | "P1" | string;
  title: string;
  metric: string;
  threshold: string;
  impact: string;
}

export interface CotPositionRow {
  report_type: string;
  market_code: string;
  market_name: string;
  asset_class: string;
  report_date: string;
  open_interest: number;
  asset_mgr_net: number | null;
  lev_funds_net: number | null;
  dealer_net: number | null;
  managed_money_net: number | null;
  primary_net: number | null;
  net_chg_1w: number | null;
  cot_pctile_52w: number | null;
  cot_zscore_156w: number | null;
  crowding_tag: string;
  divergence_flag: boolean;
}

export interface YenCarryFragility {
  score: number;
  level: "low" | "elevated" | "high" | "critical" | string;
  label: string;
  usdjpy_price: number | null;
  usdjpy_pct_chg: number | null;
  jpy_cot_pctile_52w: number | null;
  jpy_lev_net: number | null;
  us_jp_policy_spread_bp: number | null;
  vix: number | null;
  factors: string[];
  diagnosis: string;
}

export interface GlobalEtfFlowRow {
  symbol: string;
  name: string;
  group: string;
  close: number;
  as_of: string | null;
  ret_5d: number | null;
  ret_20d: number | null;
  ret_60d: number | null;
  trend_label: string;
}

export interface CrossAssetRatioRow {
  pair: string;
  label: string;
  latest_ratio: number;
  chg_20d_pct: number;
  chg_60d_pct: number | null;
  zscore_252d: number;
  signal: string;
}

export interface GlobalMacroFlowsPositioningPanel {
  cot_available: boolean;
  cot_as_of: string | null;
  cot_positioning: CotPositionRow[];
  yen_carry_fragility: YenCarryFragility;
  global_etf_flows: GlobalEtfFlowRow[];
  cross_asset_ratios: CrossAssetRatioRow[];
}

export interface CotHistoryResponse {
  market_code: string;
  market_name: string;
  count: number;
  history: Array<{
    report_type: string;
    market_code: string;
    report_date: string;
    market_name: string;
    open_interest: number;
    asset_mgr_net: number | null;
    lev_funds_net: number | null;
    managed_money_net: number | null;
    cot_pctile_52w: number | null;
    cot_zscore_156w: number | null;
  }>;
}

export interface GlobalMacroOverviewResponse {
  as_of: string;
  data_mode: "full_global" | "hybrid_direct" | "domestic_direct" | "overseas_only" | "empty";
  data_mode_label: string;
  sync_in_progress: boolean;
  last_sync_at: string;
  lake_stats: {
    row_count: number;
    series_count: number;
    earliest_date: string | null;
    latest_date: string | null;
    calendar_events: number;
    cot_rows?: number;
    cot_markets?: number;
    cot_latest_date?: string | null;
    rate_path_snapshots?: number;
    rate_path_latest_date?: string | null;
    sources: Array<{ source: string; series_count: number; latest_date: string | null }>;
  };
  network: GlobalMacroNetworkConfig;
  banner: GlobalMacroBanner;
  liquidity: GlobalMacroLiquidityPanel;
  rates: GlobalMacroRatesPanel;
  cycle_risk: GlobalMacroCycleRiskPanel;
  flows_positioning?: GlobalMacroFlowsPositioningPanel;
  cross_asset_anchors: CrossAssetAnchorItem[];
  playbook: GlobalMacroPlaybook;
  calendar: GlobalCalendarEvent[];
  black_swan_alerts: MacroBlackSwanAlert[];
}

export interface GlobalMacroSyncResponse {
  unavailable_sources: string[];
  ok: boolean;
  scope: string;
  synced_at: string;
  written_series_rows: number;
  written_calendar_events: number;
  written_cot_rows?: number;
  written_rate_path_rows?: number;
  lake_stats: GlobalMacroOverviewResponse["lake_stats"];
  source_health: Record<string, unknown>;
}

export interface MacroICAgentReport {
  phase: "analyst" | "debate" | "verdict";
  role_id: string;
  role_name: string;
  mode: string;
  content: string;
  structured_verdict?: {
    verdict: string;
    stance: "bullish" | "neutral" | "avoid";
    confidence: number | null;
  };
}

export interface MacroICArchivedSummary {
  id: number;
  as_of: string;
  focus_question: string;
  verdict: string;
  stance: string;
  confidence: number | null;
  engine_mode: string;
  data_mode: string;
  quadrant_label: string;
  open_rai_score: number | null;
  risk_temperature: number | null;
  created_at: string;
}

export interface MacroICArchivedDetail extends MacroICArchivedSummary {
  report_md: string;
  nodes: MacroICAgentReport[];
}
