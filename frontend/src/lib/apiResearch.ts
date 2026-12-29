import { buildApiUrl } from "./env";
import type { AnomalyCapitalResponse, ArchivedResearchReportItem, AuctionAnalysisResponse, AuctionCurveResponse, BacktestHeatmapResponse, BacktestWalkForwardResponse, BattlePlanStatus, DailyBattlePlanItem, DailyReviewResponse, DataLakeHealthResponse, LeftRightAnalysisResponse, MacroAdaptiveScreenerProfile, MacroOverviewResponse, MarketCycleResonanceResponse, MultiFactorScoreResponse, MultiFactorWeightItem, NationalEtfOverviewResponse, NaturalLanguageScreenResponse, NewsFeedResponse, PortfolioAnalyticsResponse, PositionSizeResult, RedlineSandboxResponse, ResearchCalibrationStats, ScreenerRunResponse, ScreenerStrategiesResponse, SentimentLadderResponse, SimulatedPortfolioResponse, StrategyBacktestResponse, StrategyDsl, TradeExecutionImportResponse, TradeExecutionItem, TrendOverviewResponse } from "../types/market";
import { requestJson, type RequestOptions } from "./apiClient";

export const researchApi = {

  getLakeHealth: (opts?: RequestOptions) =>
    requestJson<DataLakeHealthResponse>("/api/v1/system/lake-health", opts),

  triggerLakeHydrate: (batchSize = 80) =>
    requestJson<{ ok: boolean; result: Record<string, unknown>; health: DataLakeHealthResponse }>(
      `/api/v1/system/lake-hydrate?batch_size=${batchSize}`,
      { method: "POST", timeoutMs: 120_000 }
    ),

  triggerLakeSyncEod: () =>
    requestJson<{ ok: boolean; result: Record<string, unknown>; health: DataLakeHealthResponse }>(
      "/api/v1/system/lake-sync-eod",
      { method: "POST", timeoutMs: 120_000 }
    ),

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
    requestJson<AuctionAnalysisResponse>("/api/v1/short-term/auction", opts),

  getAnomalyCapital: (opts?: RequestOptions) =>
    requestJson<AnomalyCapitalResponse>("/api/v1/short-term/anomaly-capital", opts),

  getSentimentLadder: (opts?: RequestOptions, excludeSt?: boolean) =>
    requestJson<SentimentLadderResponse>(
      `/api/v1/short-term/sentiment-ladder${excludeSt !== undefined ? `?exclude_st=${excludeSt}` : ""}`,
      {
        timeoutMs: 30_000,
        ...opts,
      }
    ),

  getDailyReview: (tradeDate?: string, opts?: RequestOptions) =>
    requestJson<DailyReviewResponse>(
      `/api/v1/short-term/review${tradeDate ? `?trade_date=${encodeURIComponent(tradeDate)}` : ""}`,
      opts
    ),

  captureDailyReviewSnapshot: () =>
    requestJson<{
      ok: boolean;
      trade_date: string;
      archived_focus_symbols: number;
      watch_pool_count: number;
    }>("/api/v1/short-term/review/snapshot", { method: "POST", timeoutMs: 45_000 }),

  saveReviewNote: (payload: { trade_date: string; user_note: string; ai_summary?: string }) =>
    requestJson<{ saved: boolean; trade_date: string }>("/api/v1/short-term/review/note", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  pushDailyReview: (tradeDate: string) =>
    requestJson<{ results: Array<{ channel_id: number; status: string; error: string }> }>(
      "/api/v1/short-term/review/push",
      { method: "POST", body: JSON.stringify({ trade_date: tradeDate }) }
    ),

  createJournalEntry: (payload: Record<string, unknown>) =>
    requestJson<{ id: number; trade_date: string; symbol: string }>("/api/v1/short-term/journal", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateJournalEntry: (id: number, payload: Record<string, unknown>) =>
    requestJson<{ updated: boolean; id: number }>(`/api/v1/short-term/journal/${id}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  deleteJournalEntry: (id: number) =>
    requestJson<{ deleted: boolean; id: number }>(`/api/v1/short-term/journal/${id}`, {
      method: "DELETE",
    }),

  // === v5.0 可交互作战计划单、压异动 5 日滚动沙盘、竞价微结构曲线 ===
  getBattlePlan: (tradeDate?: string, opts?: RequestOptions) => {
    const qs = tradeDate ? `?trade_date=${encodeURIComponent(tradeDate)}` : "";
    return requestJson<{ trade_date: string; count: number; items: DailyBattlePlanItem[] }>(
      `/api/v1/short-term/battle-plan${qs}`,
      opts
    );
  },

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
    requestJson<{ id: number; trade_date: string; symbol: string; status: string }>(
      "/api/v1/short-term/battle-plan",
      { method: "POST", body: JSON.stringify(payload) }
    ),

  patchBattlePlan: (id: number, payload: Partial<DailyBattlePlanItem>) =>
    requestJson<{ updated: boolean; id: number; status: string }>(
      `/api/v1/short-term/battle-plan/${id}`,
      { method: "PATCH", body: JSON.stringify(payload) }
    ),

  deleteBattlePlan: (id: number) =>
    requestJson<{ deleted: boolean; id: number }>(`/api/v1/short-term/battle-plan/${id}`, {
      method: "DELETE",
    }),

  getRedlineSandbox: (symbol: string, hypotheticalBenchPct = 0, opts?: RequestOptions) =>
    requestJson<RedlineSandboxResponse>(
      `/api/v1/short-term/redline-sandbox/${encodeURIComponent(symbol)}?hypothetical_bench_pct=${encodeURIComponent(String(hypotheticalBenchPct))}`,
      { timeoutMs: 25_000, ...opts }
    ),

  getAuctionCurve: (symbol: string, tradeDate?: string, opts?: RequestOptions) => {
    const qs = tradeDate ? `?trade_date=${encodeURIComponent(tradeDate)}` : "";
    return requestJson<AuctionCurveResponse>(
      `/api/v1/short-term/auction-curve/${encodeURIComponent(symbol)}${qs}`,
      opts
    );
  },

  // === Phase 3: 趋势周期、左右侧分析、国家队与宽基ETF、消息面、多策略选股 ===
  getTrendOverview: (opts?: RequestOptions) =>
    requestJson<TrendOverviewResponse>("/api/v1/research/trend", { timeoutMs: 30_000, ...opts }),

  getMacroOverview: (opts?: RequestOptions) =>
    requestJson<MacroOverviewResponse>("/api/v1/research/macro", opts),

  getMarketCycleResonance: (opts?: RequestOptions) =>
    requestJson<MarketCycleResonanceResponse>("/api/v1/research/cycle-resonance", {
      timeoutMs: 25_000,
      ...opts,
    }),

  getLeftRightAnalysis: (symbol: string, opts?: RequestOptions) =>
    requestJson<LeftRightAnalysisResponse>(
      `/api/v1/research/left-right/${encodeURIComponent(symbol)}`,
      { timeoutMs: 30_000, ...opts }
    ),

  getNationalEtfOverview: (
    focusSymbol = "510300.SH",
    holderCategory = "ALL",
    opts?: RequestOptions & {
      windowDays?: number;
      reportPeriod?: string;
      refresh?: boolean;
    }
  ) => {
    const qs = new URLSearchParams({
      focus_symbol: focusSymbol,
      holder_category: holderCategory,
    });
    if (opts?.windowDays) qs.set("window_days", String(opts.windowDays));
    if (opts?.reportPeriod) qs.set("report_period", opts.reportPeriod);
    if (opts?.refresh) qs.set("refresh", "true");
    return requestJson<NationalEtfOverviewResponse>(
      `/api/v1/research/national-etf?${qs.toString()}`,
      { timeoutMs: 35_000, signal: opts?.signal }
    );
  },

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
  ) => {
    const qs = new URLSearchParams();
    if (params?.importance) qs.set("importance", params.importance);
    if (params?.sentiment) qs.set("sentiment", params.sentiment);
    if (params?.source) qs.set("source", params.source);
    if (params?.category) qs.set("category", params.category);
    if (params?.hide_noise !== undefined) qs.set("hide_noise", String(params.hide_noise));
    if (params?.keyword) qs.set("keyword", params.keyword);
    if (params?.symbol) qs.set("symbol", params.symbol);
    if (params?.refresh) qs.set("refresh", "true");
    return requestJson<NewsFeedResponse>(`/api/v1/research/news?${qs.toString()}`, opts);
  },

  getScreenerStrategies: (opts?: RequestOptions) =>
    requestJson<ScreenerStrategiesResponse>("/api/v1/research/screener/strategies", opts),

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
    requestJson<ScreenerRunResponse>("/api/v1/research/screener/run", {
      method: "POST",
      body: JSON.stringify(payload),
      timeoutMs: 90_000,
      ...opts,
    }),

  getMacroAdaptiveScreenerProfile: (opts?: RequestOptions) =>
    requestJson<MacroAdaptiveScreenerProfile>(
      "/api/v1/research/screener/macro-adaptive-profile",
      opts
    ),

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
    requestJson<MultiFactorScoreResponse>("/api/v1/research/screener/multifactor", {
      method: "POST",
      body: JSON.stringify(payload),
      timeoutMs: 90_000,
      ...opts,
    }),

  calculatePositionSize: (payload: {
    capital: number;
    risk_pct: number;
    symbol: string;
    entry_price: number;
    stop_loss_price: number;
    target_price?: number | null;
    max_single_weight_pct?: number;
  }, opts?: RequestOptions) =>
    requestJson<PositionSizeResult>("/api/v1/research/position-sizer", {
      ...opts,
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getPortfolio: (opts?: RequestOptions) =>
    requestJson<SimulatedPortfolioResponse>("/api/v1/research/portfolio", opts),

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

  listTradeExecutions: (limit = 120, symbol?: string, opts?: RequestOptions) => {
    const qs = new URLSearchParams({ limit: String(limit) });
    if (symbol) qs.set("symbol", symbol);
    return requestJson<{ items: TradeExecutionItem[]; count: number }>(
      `/api/v1/research/portfolio/executions?${qs.toString()}`,
      opts
    );
  },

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
    requestJson<PortfolioAnalyticsResponse>(
      `/api/v1/research/portfolio/analytics?window_days=${windowDays}`,
      { timeoutMs: 25_000, ...opts }
    ),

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
      use_market_gate?: boolean;
      use_macro_vix_gate?: boolean;
      exit_indicator_rule?: "none" | "close_below_ma20" | "close_below_ma10" | "rsi_overbought_80";
      initial_capital?: number;
      universe_limit?: number;
      slippage_bps?: number;
    },
    opts?: RequestOptions
  ) =>
    requestJson<StrategyBacktestResponse>("/api/v1/research/backtest/run", {
      method: "POST",
      body: JSON.stringify(payload),
      timeoutMs: 60_000,
      ...opts,
    }),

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
      exit_indicator_rule?: "none" | "close_below_ma20" | "close_below_ma10" | "rsi_overbought_80";
      stop_loss_values?: number[];
      hold_days_values?: number[];
    },
    opts?: RequestOptions
  ) =>
    requestJson<BacktestHeatmapResponse>("/api/v1/research/backtest/heatmap", {
      method: "POST",
      body: JSON.stringify(payload),
      timeoutMs: 60_000,
      ...opts,
    }),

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
      exit_indicator_rule?: "none" | "close_below_ma20" | "close_below_ma10" | "rsi_overbought_80";
    },
    opts?: RequestOptions
  ) =>
    requestJson<BacktestWalkForwardResponse>("/api/v1/research/backtest/walk-forward", {
      method: "POST",
      body: JSON.stringify(payload),
      timeoutMs: 60_000,
      ...opts,
    }),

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
    requestJson<{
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
    }>("/api/v1/research/screener/strategies", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  deleteCustomStrategy: (strategyId: string) =>
    requestJson<{ deleted: boolean; strategy_id: string }>(
      `/api/v1/research/screener/strategies/${encodeURIComponent(strategyId)}`,
      { method: "DELETE" }
    ),

  // === Phase 4: 自然语言转 DSL 选股与双向 MCP 协议 ===
  parseNaturalLanguageScreen: (prompt: string, useLlm = true) =>
    requestJson<NaturalLanguageScreenResponse>("/api/v1/agents/nl-screen", {
      method: "POST",
      body: JSON.stringify({ prompt, use_llm: useLlm }),
      timeoutMs: 45_000,
    }),

  getArchivedReports: (symbol = "", limit = 20, opts?: RequestOptions) =>
    requestJson<{
      items: ArchivedResearchReportItem[];
      calibration?: ResearchCalibrationStats;
    }>(
      `/api/v1/agents/reports?symbol=${encodeURIComponent(symbol)}&limit=${limit}`,
      opts
    ),
  backfillResearchReports: () =>
    requestJson<{
      ok: boolean;
      checked: number;
      updated: number;
      calibration?: ResearchCalibrationStats;
    }>("/api/v1/agents/reports/backfill", { method: "POST" }),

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
