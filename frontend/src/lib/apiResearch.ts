import { operations } from "./operations.generated";
import type { BacktestExitRule } from "../types/market";
import { buildApiUrl } from "./env";
import type { AnomalyCapitalResponse, ArchivedResearchReportItem, AuctionAnalysisResponse, AuctionCurveResponse, BacktestHeatmapResponse, BacktestWalkForwardResponse, BattlePlanStatus, DailyBattlePlanItem, DailyReviewResponse, DataLakeHealthResponse, LeftRightAnalysisResponse, MacroAdaptiveScreenerProfile, MacroOverviewResponse, MarketCycleResonanceResponse, MultiFactorScoreResponse, MultiFactorWeightItem, NationalEtfOverviewResponse, NaturalLanguageScreenResponse, NewsFeedResponse, PortfolioAnalyticsResponse, PositionSizeResult, RedlineSandboxResponse, ResearchCalibrationStats, ScreenerRunResponse, ScreenerStrategiesResponse, SentimentLadderResponse, SimulatedPortfolioResponse, StrategyBacktestResponse, StrategyDsl, TradeExecutionImportResponse, TradeExecutionItem, TrendOverviewResponse } from "../types/market";
import { requestJson, type RequestOptions } from "./apiClient";

export const researchApi = {

  getLakeHealth: (opts?: RequestOptions) =>
    operations.system_data_lake_health<DataLakeHealthResponse>({}, opts),

  triggerLakeHydrate: (batchSize = 80) =>
    operations.system_trigger_lake_hydrate<{ ok: boolean; result: Record<string, unknown>; health: DataLakeHealthResponse }>({ batch_size: batchSize }, { timeoutMs: 120_000 }),

  triggerLakeSyncEod: () =>
    operations.system_trigger_lake_sync_eod({}, { timeoutMs: 120_000 }),

  exportEncryptedBackup: (passphrase: string) =>
    requestJson<{ filename: string; counts: Record<string, number>; content: string }>(
      "/api/v1/system/backup/export",
      {
        method: "POST",
        body: JSON.stringify({ passphrase }),
      }
    ),

  restoreEncryptedBackup: (payload: {
    raw_text: string;
    passphrase: string;
    mode: "merge" | "replace";
  }) =>
    requestJson<{
      restored: boolean;
      mode: string;
      counts: Record<string, number>;
      total_records_added: number;
    }>("/api/v1/system/backup/restore", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // === Phase 2: 集合竞价、盘中异动资金、连板情绪与每日复盘 ===
  getAuctionAnalysis: (opts?: RequestOptions) =>
    operations.short_term_auction_radar<AuctionAnalysisResponse>({}, opts),

  getAnomalyCapital: (opts?: RequestOptions) =>
    operations.short_term_anomaly_and_capital<AnomalyCapitalResponse>({}, opts),

  getSentimentLadder: (opts?: RequestOptions, excludeSt?: boolean, refresh = false) =>
    (refresh ? operations.short_term_refresh_sentiment_and_ladder : operations.short_term_sentiment_and_ladder)<SentimentLadderResponse>({ exclude_st: excludeSt }, { timeoutMs: 30_000, ...opts }),

  getDailyReview: (tradeDate?: string, opts?: RequestOptions) =>
    operations.short_term_daily_review<DailyReviewResponse>({ trade_date: tradeDate || undefined }, opts),

  captureDailyReviewSnapshot: () =>
    operations.short_term_capture_daily_review_snapshot<{
      ok: boolean;
      trade_date: string;
      archived_focus_symbols: number;
      watch_pool_count: number;
    }>({}, { timeoutMs: 45_000 }),

  saveReviewNote: (payload: { trade_date: string; user_note: string; ai_summary?: string }) =>
    operations.short_term_save_daily_review_note<{ saved: boolean; trade_date: string }>(payload),

  pushDailyReview: (tradeDate: string) =>
    requestJson<{ results: Array<{ channel_id: number; status: string; error: string }> }>(
      "/api/v1/short-term/review/push",
      { method: "POST", body: JSON.stringify({ trade_date: tradeDate }) }
    ),

  createJournalEntry: (payload: Parameters<typeof operations.short_term_create_journal_entry>[0]) =>
    operations.short_term_create_journal_entry<{ id: number; trade_date: string; symbol: string }>(payload),

  updateJournalEntry: (id: number, payload: Omit<Parameters<typeof operations.short_term_update_journal_entry>[0], "entry_id">) =>
    operations.short_term_update_journal_entry<{ updated: boolean; id: number }>({ ...payload, entry_id: id }),

  deleteJournalEntry: (id: number) =>
    requestJson<{ deleted: boolean; id: number }>(`/api/v1/short-term/journal/${id}`, {
      method: "DELETE",
    }),

  // === v5.0 可交互作战计划单、压异动 5 日滚动沙盘、竞价微结构曲线 ===
  getBattlePlan: (tradeDate?: string, opts?: RequestOptions) =>
    operations.short_term_list_daily_battle_plan<{ trade_date: string; count: number; items: DailyBattlePlanItem[] }>({ trade_date: tradeDate || undefined }, opts),

  upsertBattlePlan: (payload: {
    trade_date?: string;
    symbol: string;
    name?: string;
    theme?: string;
    role?: string;
    auction_open_min_pct?: number | null;
    auction_open_max_pct?: number | null;
    auction_min_amount_wan?: number | null;
    entry_trigger?: string;
    entry_price?: number | null;
    stop_loss?: number | null;
    target_price?: number | null;
    position_pct?: number | null;
    invalidation_rule?: string;
    status?: BattlePlanStatus;
    notes?: string;
  }) =>
    operations.short_term_upsert_daily_battle_plan<{ id: number; trade_date: string; symbol: string; status: string }>(payload),

  patchBattlePlan: (id: number, payload: Partial<DailyBattlePlanItem>) =>
    operations.short_term_patch_daily_battle_plan<{ updated: boolean; id: number; status: string }>({ ...payload, item_id: id }),

  deleteBattlePlan: (id: number) =>
    requestJson<{ deleted: boolean; id: number }>(`/api/v1/short-term/battle-plan/${id}`, {
      method: "DELETE",
    }),

  getRedlineSandbox: (symbol: string, hypotheticalBenchPct = 0, opts?: RequestOptions) =>
    operations.short_term_abnormal_redline_sandbox<RedlineSandboxResponse>({ symbol, hypothetical_bench_pct: hypotheticalBenchPct }, { timeoutMs: 25_000, ...opts }),

  getAuctionCurve: (symbol: string, tradeDate?: string, opts?: RequestOptions) =>
    operations.short_term_stock_auction_curve<AuctionCurveResponse>({ symbol, trade_date: tradeDate || undefined }, opts),

  // === Phase 3: 趋势周期、左右侧分析、国家队与宽基ETF、消息面、多策略选股 ===
  getTrendOverview: (opts?: RequestOptions) =>
    operations.research_trend_overview<TrendOverviewResponse>({}, { timeoutMs: 30_000, ...opts }),

  getMacroOverview: (opts?: RequestOptions) =>
    operations.research_macro_timing_overview<MacroOverviewResponse>({}, opts),

  getMarketCycleResonance: (opts?: RequestOptions) =>
    operations.research_market_cycle_resonance<MarketCycleResonanceResponse>({}, { timeoutMs: 25_000, ...opts }),

  getLeftRightAnalysis: (symbol: string, opts?: RequestOptions) =>
    operations.research_left_right_analysis<LeftRightAnalysisResponse>({ symbol }, { timeoutMs: 30_000, ...opts }),

  getNationalEtfOverview: (
    focusSymbol = "510300.SH",
    holderCategory = "ALL",
    opts?: RequestOptions & {
      windowDays?: number;
      reportPeriod?: string;
      refresh?: boolean;
    }
  ) =>
    (opts?.refresh ? operations.research_refresh_national_etf_overview : operations.research_national_etf_overview)<NationalEtfOverviewResponse>({
      focus_symbol: focusSymbol,
      holder_category: holderCategory,
      window_days: opts?.windowDays || undefined,
      report_period: opts?.reportPeriod || undefined,
    }, { timeoutMs: 35_000, signal: opts?.signal }),

  getNewsFeed: (
    params?: {
      importance?: string;
      sentiment?: string;
      source?: string;
      category?: string;
      hide_noise?: boolean;
      keyword?: string;
      symbol?: string;
      refresh?: boolean;
    },
    opts?: RequestOptions
  ) =>
    (params?.refresh ? operations.research_refresh_news_feed : operations.research_news_feed)<NewsFeedResponse>({
      importance: params?.importance || undefined,
      sentiment: params?.sentiment || undefined,
      source: params?.source || undefined,
      category: params?.category || undefined,
      hide_noise: params?.hide_noise,
      keyword: params?.keyword || undefined,
      symbol: params?.symbol || undefined,
    }, opts),

  getScreenerStrategies: (opts?: RequestOptions) =>
    operations.research_list_screener_strategies<ScreenerStrategiesResponse>({}, opts),

  runScreener: (
    payload: {
      strategy_id?: string;
      dsl?: StrategyDsl;
      run_backtest?: boolean;
      universe_scope?: "core" | "watchlist" | "lake";
      exclude_st?: boolean;
      exclude_bse?: boolean;
    },
    opts?: RequestOptions
  ) =>
    operations.research_run_screener<ScreenerRunResponse>(payload, { timeoutMs: 90_000, ...opts }),

  getMacroAdaptiveScreenerProfile: (opts?: RequestOptions) =>
    operations.research_macro_adaptive_screener_profile<MacroAdaptiveScreenerProfile>({}, opts),

  runMultiFactorScreen: (
    payload: {
      preset_name?: string;
      factors: MultiFactorWeightItem[];
      standardize?: "rank" | "zscore";
      industry_neutral?: boolean;
      universe_scope?: "core" | "watchlist" | "lake";
      exclude_st?: boolean;
      exclude_bse?: boolean;
      min_amount_yi?: number;
      top_n?: number;
      exclude_red_risk?: boolean;
      only_rrg_strong?: boolean;
      macro_tailwind_boost?: boolean;
    },
    opts?: RequestOptions
  ) =>
    operations.research_run_multifactor_screener<MultiFactorScoreResponse>(payload, { timeoutMs: 90_000, ...opts }),

  calculatePositionSize: (payload: {
    capital: number;
    risk_pct: number;
    symbol: string;
    entry_price: number;
    stop_loss_price: number;
    target_price?: number | null;
    max_single_weight_pct?: number;
  }, opts?: RequestOptions) =>
    operations.research_calculate_position_size<PositionSizeResult>(payload, opts),

  getPortfolio: (opts?: RequestOptions) =>
    operations.research_simulated_portfolio<SimulatedPortfolioResponse>({}, opts),

  upsertPortfolioPosition: (payload: {
    symbol: string;
    shares: number;
    avg_cost: number;
    stop_loss?: number | null;
    target_price?: number | null;
    theme?: string;
    thesis?: string;
  }) =>
    requestJson<SimulatedPortfolioResponse>("/api/v1/research/portfolio", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  patchPortfolioPosition: (
    symbol: string,
    payload: {
      shares?: number;
      avg_cost?: number;
      stop_loss?: number | null;
      clear_stop_loss?: boolean;
      target_price?: number | null;
      clear_target_price?: boolean;
      theme?: string;
      thesis?: string;
    }
  ) =>
    requestJson<SimulatedPortfolioResponse>(
      `/api/v1/research/portfolio/${encodeURIComponent(symbol)}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    ),

  patchTradeExecution: (
    execId: number,
    payload: {
      price?: number;
      shares?: number;
      strategy_tag?: string;
      market_stage?: string;
      thesis?: string;
    }
  ) =>
    requestJson<{ updated: boolean; id: number }>(
      `/api/v1/research/portfolio/executions/${execId}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    ),

  deletePortfolioPosition: (symbol: string, opts?: RequestOptions) =>
    requestJson<SimulatedPortfolioResponse>(
      `/api/v1/research/portfolio/${encodeURIComponent(symbol)}`,
      { method: "DELETE", ...opts }
    ),

  updatePortfolioCapital: (total_capital: number) =>
    requestJson<SimulatedPortfolioResponse>("/api/v1/research/portfolio/capital", {
      method: "PUT",
      body: JSON.stringify({ total_capital }),
    }),

  listTradeExecutions: (limit = 120, symbol?: string, opts?: RequestOptions) =>
    operations.research_list_trade_executions<{ items: TradeExecutionItem[]; count: number }>({ limit, symbol: symbol || undefined }, opts),

  recordTradeExecution: (payload: {
    symbol: string;
    side: "buy" | "sell" | "t_buy" | "t_sell";
    price: number;
    shares: number;
    trade_date?: string;
    strategy_tag?: string;
    market_stage?: string;
    thesis?: string;
    stop_loss?: number | null;
    target_price?: number | null;
    sync_position?: boolean;
  }) =>
    requestJson<{ recorded: boolean; execution: Record<string, unknown> }>(
      "/api/v1/research/portfolio/executions",
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  deleteTradeExecution: (execId: number) =>
    requestJson<{ deleted: boolean; id: number }>(
      `/api/v1/research/portfolio/executions/${execId}`,
      { method: "DELETE" }
    ),

  importTradeExecutionsCsv: (payload: {
    raw_text?: string;
    content_base64?: string;
    default_strategy_tag?: string;
    sync_position?: boolean;
    deduplicate?: boolean;
  }) =>
    requestJson<TradeExecutionImportResponse>("/api/v1/research/portfolio/executions/import", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getTradeExecutionsExportUrl: () => buildApiUrl("/api/v1/research/portfolio/executions/export"),

  getPortfolioAnalytics: (windowDays = 180, opts?: RequestOptions) =>
    operations.research_portfolio_performance_analytics<PortfolioAnalyticsResponse>({ window_days: windowDays }, { timeoutMs: 25_000, ...opts }),

  runStrategyBacktest: (
    payload: {
      strategy_id?: string | null;
      custom_dsl?: StrategyDsl | null;
      custom_name?: string | null;
      days?: number;
      max_positions?: number;
      stop_loss_pct?: number;
      trailing_trigger_pct?: number;
      trailing_drawdown_pct?: number;
      max_hold_days?: number;
      fixed_horizon_only?: boolean;
      use_market_gate?: boolean;
      use_macro_vix_gate?: boolean;
      exit_indicator_rule?: BacktestExitRule;
      initial_capital?: number;
      universe_limit?: number;
      slippage_bps?: number;
    },
    opts?: RequestOptions
  ) =>
    operations.research_run_strategy_portfolio_backtest<StrategyBacktestResponse>(payload, { timeoutMs: 60_000, ...opts }),

  runBacktestHeatmap: (
    payload: {
      strategy_id?: string | null;
      custom_dsl?: StrategyDsl | null;
      custom_name?: string | null;
      days?: number;
      max_positions?: number;
      trailing_trigger_pct?: number;
      trailing_drawdown_pct?: number;
      use_market_gate?: boolean;
      use_macro_vix_gate?: boolean;
      exit_indicator_rule?: BacktestExitRule;
      stop_loss_values?: number[];
      hold_days_values?: number[];
    },
    opts?: RequestOptions
  ) =>
    operations.research_run_strategy_parameter_heatmap<BacktestHeatmapResponse>(payload, { timeoutMs: 60_000, ...opts }),

  runBacktestWalkForward: (
    payload: {
      strategy_id?: string | null;
      custom_dsl?: StrategyDsl | null;
      custom_name?: string | null;
      days?: number;
      folds?: number;
      max_positions?: number;
      trailing_trigger_pct?: number;
      trailing_drawdown_pct?: number;
      use_market_gate?: boolean;
      use_macro_vix_gate?: boolean;
      exit_indicator_rule?: BacktestExitRule;
    },
    opts?: RequestOptions
  ) =>
    operations.research_run_strategy_walk_forward<BacktestWalkForwardResponse>(payload, { timeoutMs: 60_000, ...opts }),

  saveCustomStrategy: (payload: {
    strategy_id?: string;
    name: string;
    category: string;
    description: string;
    dsl: StrategyDsl;
    origin?: "manual" | "nl_screener" | "ai_assistant";
    nl_prompt?: string;
    backtest_summary?: Record<string, unknown> | null;
  }) =>
    operations.research_save_custom_strategy<{
      strategy_id: string;
      name: string;
      category?: string;
      description?: string;
      source?: "custom";
      library_type?: "custom";
      origin?: "manual" | "nl_screener" | "ai_assistant";
      origin_label?: string;
      saved: boolean;
      updated?: boolean;
    }>(payload),

  deleteCustomStrategy: (strategyId: string) =>
    requestJson<{ deleted: boolean; strategy_id: string }>(
      `/api/v1/research/screener/strategies/${encodeURIComponent(strategyId)}`,
      { method: "DELETE" }
    ),

  // === Phase 4: 自然语言转 DSL 选股与双向 MCP 协议 ===
  parseNaturalLanguageScreen: (prompt: string, useLlm = true) =>
    operations.agents_parse_nl_screen<NaturalLanguageScreenResponse>({ prompt, use_llm: useLlm }, { timeoutMs: 45_000 }),

  getArchivedReports: (symbol = "", limit = 20, opts?: RequestOptions) =>
    operations.agents_list_archived_reports<{
      items: ArchivedResearchReportItem[];
      calibration?: ResearchCalibrationStats;
    }>({ symbol, limit }, opts),
  backfillResearchReports: () =>
    operations.agents_trigger_reports_backfill<{
      ok: boolean;
      checked: number;
      updated: number;
      calibration?: ResearchCalibrationStats;
    }>({}),

  steerCopilotRun: (runId: string, message: string) =>
    requestJson<{ accepted: boolean; run_id: string; queued_count: number }>(
      `/api/v1/agents/copilot/runs/${encodeURIComponent(runId)}/steer`,
      {
        method: "POST",
        body: JSON.stringify({ message }),
        timeoutMs: 10_000,
      }
    ),

  stopCopilotRun: (runId: string) =>
    requestJson<{ stopped: boolean; run_id: string }>(
      `/api/v1/agents/copilot/runs/${encodeURIComponent(runId)}/stop`,
      {
        method: "POST",
        timeoutMs: 5_000,
      }
    ),
};
