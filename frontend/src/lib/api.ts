/**
 * 强类型 REST API 与流式 SSE 客户端（支持 AbortSignal 竞态取消、超时保护与状态码分层错误）。
 */

import { buildApiUrl, getExternalApiKey } from "./env";
import { consumeSSEStream } from "./sse";
import type {
  AgentReportEvent,
  AnomalyCapitalResponse,
  ArchivedResearchReportItem,
  AuctionAnalysisResponse,
  AutoSyncStatusResponse,
  AutomationStatusResponse,
  BacktestHeatmapResponse,
  BacktestWalkForwardResponse,
  CffexInstitutionsResponse,
  CommandDeckResponse,
  CrossLayerResonanceResponse,
  DailyReviewResponse,
  DataLakeHealthResponse,
  DebateDossierMeta,
  DeepMarketInsightResponse,
  FuyaoMcpProbeResponse,
  HistoryRhymesResponse,
  IntradayOverviewResponse,
  IntradaySignalHistoryResponse,
  IntradayStrategySignal,
  IntradayTicksResponse,
  KlinePeriod,
  KlineResponse,
  LeftRightAnalysisResponse,
  LLMConfigPublic,
  LLMProviderPreset,
  MacroAdaptiveScreenerProfile,
  MacroMarketAnaloguesResponse,
  MacroOverviewResponse,
  MarketBreadthDistributionResponse,
  MarketCycleResonanceResponse,
  McpStatusResponse,
  MultiFactorScoreResponse,
  MultiFactorWeightItem,
  MultiPeriodResonanceResponse,
  NationalEtfOverviewResponse,
  NaturalLanguageScreenResponse,
  NewsFeedResponse,
  NotifyChannelItem,
  NotifyChannelType,
  NotifyLogItem,
  OptionChainResponse,
  OptionsOverviewResponse,
  PersonalBriefResponse,
  PluginItem,
  PluginLoadError,
  PortfolioAnalyticsResponse,
  PositionSizeResult,
  PreMarketPlanResponse,
  PreTradeChecklistResponse,
  ProviderHealthItem,
  QuoteSnapshot,
  ResearchCalibrationStats,
  ReviewCalendarResponse,
  ScreenerRunResponse,
  ScreenerStrategiesResponse,
  SecuritySearchItem,
  SentimentLadderResponse,
  SimulatedPortfolioResponse,
  StockDerivativesFusionResponse,
  StockFundamentalsResponse,
  StockHologramResponse,
  StockRiskRadar,
  StockTradePlanResponse,
  StockWorkspaceResponse,
  StrategyBacktestResponse,
  StrategyDsl,
  StructuralAlertRuleItem,
  SystemDiagnosticsResponse,
  SystemHealth,
  ThemeLeadersResponse,
  TradeExecutionImportResponse,
  TradeExecutionItem,
  TradePlanAdoptResponse,
  SectorLinkageCompareResponse,
  IntradaySectorRadarResponse,
  PostMarketReplayResponse,
  HotRankItem,
  LhbSeatProfile,
  LhbBranchStatItem,
  LhbBranchLabelItem,
  TrendOverviewResponse,
  WatchlistEntry,
  WatchlistImportResponse,
} from "../types/market";
import type {
  CotHistoryResponse,
  GlobalMacroNetworkConfig,
  GlobalMacroOverviewResponse,
  GlobalMacroSyncResponse,
  MacroBlackSwanAlert,
  MacroICAgentReport,
  MacroICArchivedDetail,
  MacroICArchivedSummary,
} from "../types/globalMacro";

export interface RequestOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
  keepalive?: boolean;
}

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function createCombinedSignal(external?: AbortSignal, timeoutMs = 20_000): {
  signal: AbortSignal;
  cleanup: () => void;
} {
  const ctrl = new AbortController();
  let timedOut = false;

  const timer =
    timeoutMs > 0
      ? window.setTimeout(() => {
          timedOut = true;
          ctrl.abort(new ApiError("请求超时，请检查后端或数据源状态", 408));
        }, timeoutMs)
      : undefined;

  const onExternalAbort = () => {
    ctrl.abort(external?.reason);
  };

  if (external) {
    if (external.aborted) {
      ctrl.abort(external.reason);
    } else {
      external.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  return {
    signal: ctrl.signal,
    cleanup: () => {
      if (timer !== undefined) window.clearTimeout(timer);
      if (external && !timedOut) external.removeEventListener("abort", onExternalAbort);
    },
  };
}

async function requestJson<T>(
  path: string,
  init?: RequestInit & { timeoutMs?: number }
): Promise<T> {
  const { timeoutMs = 20_000, signal: extSignal, headers: extHeaders, ...restInit } = init || {};
  const { signal, cleanup } = createCombinedSignal(extSignal ?? undefined, timeoutMs);

  try {
    const apiKey = getExternalApiKey();
    const resp = await fetch(buildApiUrl(path), {
      ...restInit,
      headers: {
        "Content-Type": "application/json",
        ...(apiKey ? { "X-API-Key": apiKey } : {}),
        ...(extHeaders || {}),
      },
      signal,
    });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const errBody = (await resp.json()) as { detail?: string };
        if (errBody?.detail) detail = errBody.detail;
      } catch {
        // 忽略非 JSON 错误体
      }
      throw new ApiError(detail, resp.status);
    }
    return (await resp.json()) as T;
  } catch (err) {
    if (signal.aborted && signal.reason instanceof ApiError) {
      throw signal.reason;
    }
    throw err;
  } finally {
    cleanup();
  }
}

export const api = {
  // === 行情与技术分析 ===
  getCoreIndices: (opts?: RequestOptions) =>
    requestJson<{ session: string; is_live: boolean; source: string; items: QuoteSnapshot[] }>(
      "/api/v1/market/indices",
      opts
    ),

  searchSecurities: (q: string, limit = 20, opts?: RequestOptions) =>
    requestJson<{ items: SecuritySearchItem[] }>(
      `/api/v1/market/search?q=${encodeURIComponent(q)}&limit=${limit}`,
      opts
    ),

  getKline: (
    symbol: string,
    adjust: "qfq" | "hfq" | "none" = "qfq",
    limit = 240,
    forceRefresh = false,
    period: KlinePeriod = "day",
    opts?: RequestOptions
  ) =>
    requestJson<KlineResponse>(
      `/api/v1/market/kline/${encodeURIComponent(symbol)}?period=${period}&adjust=${adjust}&limit=${limit}&force_refresh=${forceRefresh}`,
      { timeoutMs: 30_000, ...opts }
    ),

  getResonance: (symbol: string, opts?: RequestOptions) =>
    requestJson<MultiPeriodResonanceResponse>(
      `/api/v1/market/resonance/${encodeURIComponent(symbol)}`,
      { timeoutMs: 12_000, ...opts }
    ),

  getIntradayTicks: (symbol: string, limit = 50, opts?: RequestOptions) =>
    requestJson<IntradayTicksResponse>(
      `/api/v1/market/ticks/${encodeURIComponent(symbol)}?limit=${limit}`,
      { timeoutMs: 8_000, ...opts }
    ),

  getStockTradePlan: (symbol: string, opts?: RequestOptions) =>
    requestJson<StockTradePlanResponse>(
      `/api/v1/market/trade-plan/${encodeURIComponent(symbol)}`,
      { timeoutMs: 15_000, ...opts }
    ),

  getPreTradeChecklist: (
    symbol: string,
    params?: {
      entry_price?: number;
      stop_loss?: number;
      target_price?: number;
      planned_amount?: number;
    },
    opts?: RequestOptions
  ) => {
    const qs = new URLSearchParams();
    if (params?.entry_price != null && params.entry_price > 0) qs.set("entry_price", String(params.entry_price));
    if (params?.stop_loss != null && params.stop_loss > 0) qs.set("stop_loss", String(params.stop_loss));
    if (params?.target_price != null && params.target_price > 0) qs.set("target_price", String(params.target_price));
    if (params?.planned_amount != null && params.planned_amount > 0) qs.set("planned_amount", String(params.planned_amount));
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return requestJson<PreTradeChecklistResponse>(
      `/api/v1/market/pre-trade-check/${encodeURIComponent(symbol)}${suffix}`,
      { timeoutMs: 20_000, ...opts }
    );
  },

  getBreadthDistribution: (refresh = false, opts?: RequestOptions, excludeSt = true) =>
    requestJson<MarketBreadthDistributionResponse>(
      `/api/v1/market/breadth-distribution?refresh=${refresh}&exclude_st=${excludeSt}`,
      { timeoutMs: 30_000, ...opts }
    ),

  triggerEodSync: (opts?: RequestOptions) =>
    requestJson<{ synced_bars: number; synced_valuations: number; trade_date: string }>(
      "/api/v1/market/sync-eod",
      { method: "POST", timeoutMs: 120_000, ...opts }
    ),

  getRiskRadar: (symbol: string, opts?: RequestOptions) =>
    requestJson<StockRiskRadar>(`/api/v1/market/risk-radar/${encodeURIComponent(symbol)}`, opts),

  getFundamentals: (symbol: string, opts?: RequestOptions) =>
    requestJson<StockFundamentalsResponse>(
      `/api/v1/market/fundamentals/${encodeURIComponent(symbol)}`,
      opts
    ),

  // === 自选监控池 ===
  getWatchlist: (opts?: RequestOptions) =>
    requestJson<{ quote_source: string; items: WatchlistEntry[] }>("/api/v1/watchlist", opts),

  addWatchlist: (payload: {
    symbol: string;
    name?: string;
    group_name?: string;
    note?: string;
    alert_above?: number | null;
    alert_below?: number | null;
  }) =>
    requestJson<{ id: number; symbol: string; name: string }>("/api/v1/watchlist", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateWatchlistAlerts: (
    id: number,
    payload: { alert_above: number | null; alert_below: number | null }
  ) =>
    requestJson<{ updated: boolean; id: number }>(`/api/v1/watchlist/${id}/alerts`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  deleteWatchlist: (id: number, opts?: RequestOptions) =>
    requestJson<{ deleted: boolean }>(`/api/v1/watchlist/${id}`, {
      method: "DELETE",
      ...opts,
    }),

  importWatchlistBatch: (payload: {
    raw_text?: string;
    content_base64?: string;
    group_name?: string;
  }) =>
    requestJson<WatchlistImportResponse>("/api/v1/watchlist/import", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getWatchlistExportUrl: (fmt: "ebk" | "ths" | "csv" = "ebk", groupName?: string) => {
    const qs = new URLSearchParams({ fmt });
    if (groupName && groupName !== "ALL") qs.set("group_name", groupName);
    return buildApiUrl(`/api/v1/watchlist/export?${qs.toString()}`);
  },

  // === AI 网关（LiteLLM + Magpie） ===
  getLLMConfig: (opts?: RequestOptions) =>
    requestJson<{ config: LLMConfigPublic; presets: LLMProviderPreset[] }>(
      "/api/v1/ai/config",
      opts
    ),

  updateLLMConfig: (payload: Record<string, unknown>) =>
    requestJson<{ saved: boolean; config: LLMConfigPublic }>("/api/v1/ai/config", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  probeMagpie: (gateway_url: string, auto_activate = false) =>
    requestJson<{
      online: boolean;
      gateway_url: string;
      v1_url: string;
      models: string[];
      message: string;
      activated?: boolean;
      config?: LLMConfigPublic;
    }>("/api/v1/ai/magpie/probe", {
      method: "POST",
      body: JSON.stringify({ gateway_url, auto_activate }),
    }),

  testLLMConnection: () =>
    requestJson<{ ok: boolean; model: string; gateway_mode: string; content: string }>(
      "/api/v1/ai/test",
      { method: "POST", timeoutMs: 45_000 }
    ),

  // === 社交推送中心（飞书优先） ===
  getNotifyTypes: (opts?: RequestOptions) =>
    requestJson<{ items: NotifyChannelType[] }>("/api/v1/notify/types", opts),
  getNotifyChannels: (opts?: RequestOptions) =>
    requestJson<{ items: NotifyChannelItem[] }>("/api/v1/notify/channels", opts),
  createNotifyChannel: (payload: Record<string, unknown>) =>
    requestJson<{ id: number }>("/api/v1/notify/channels", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateNotifyChannel: (id: number, payload: Record<string, unknown>) =>
    requestJson<{ updated: boolean; id: number }>(`/api/v1/notify/channels/${id}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteNotifyChannel: (id: number) =>
    requestJson<{ deleted: boolean }>(`/api/v1/notify/channels/${id}`, { method: "DELETE" }),
  testNotifyChannel: (id: number) =>
    requestJson<{ status: string; error: string }>(`/api/v1/notify/channels/${id}/test`, {
      method: "POST",
    }),
  getNotifyLogs: (limit = 50, opts?: RequestOptions) =>
    requestJson<{ items: NotifyLogItem[] }>(`/api/v1/notify/logs?limit=${limit}`, opts),

  // === 系统与数据源健康 ===
  getSystemHealth: (opts?: RequestOptions) =>
    requestJson<SystemHealth>("/api/v1/system/health", opts),
  updateProviderConfig: (providerId: string, payload: Record<string, unknown>) =>
    requestJson<{ saved: boolean; providers: ProviderHealthItem[] }>(
      `/api/v1/system/providers/${encodeURIComponent(providerId)}`,
      { method: "PUT", body: JSON.stringify(payload) }
    ),
  resetProviderBreaker: (providerId: string) =>
    requestJson<{ reset: boolean }>(
      `/api/v1/system/providers/${encodeURIComponent(providerId)}/reset-breaker`,
      { method: "POST" }
    ),
  getPlugins: (opts?: RequestOptions) =>
    requestJson<{ plugins_dir: string; items: PluginItem[]; load_errors?: PluginLoadError[] }>(
      "/api/v1/system/plugins",
      opts
    ),
  togglePlugin: (category: string, pluginId: string, enabled: boolean) =>
    requestJson<{ updated: boolean }>(
      `/api/v1/system/plugins/${encodeURIComponent(category)}/${encodeURIComponent(pluginId)}`,
      { method: "PATCH", body: JSON.stringify({ enabled }) }
    ),
  reloadPlugins: () =>
    requestJson<{
      reloaded: boolean;
      loaded: number;
      removed: number;
      total: number;
      plugins_dir: string;
      items: PluginItem[];
      load_errors?: PluginLoadError[];
    }>("/api/v1/system/plugins/reload", { method: "POST" }),
  syncSecurities: () =>
    requestJson<{ synced: number; source: string }>("/api/v1/system/sync/securities", {
      method: "POST",
      timeoutMs: 90_000,
    }),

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

  deleteJournalEntry: (id: number) =>
    requestJson<{ deleted: boolean; id: number }>(`/api/v1/short-term/journal/${id}`, {
      method: "DELETE",
    }),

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
  }) =>
    requestJson<{ strategy_id: string; name: string; saved: boolean }>(
      "/api/v1/research/screener/strategies",
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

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

  getMcpStatus: (opts?: RequestOptions) =>
    requestJson<McpStatusResponse>("/api/v1/mcp/status", opts),

  probeFuyaoMcp: (opts?: RequestOptions) =>
    requestJson<FuyaoMcpProbeResponse>("/api/v1/mcp/fuyao/probe", opts),

  listDataTools: (
    params?: { category?: string; page?: string; tag?: string },
    opts?: RequestOptions
  ) => {
    const qs = new URLSearchParams();
    if (params?.category) qs.set("category", params.category);
    if (params?.page) qs.set("page", params.page);
    if (params?.tag) qs.set("tag", params.tag);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return requestJson<{
      count: number;
      total_registered: number;
      categories: Record<string, number>;
      items: McpStatusResponse["tools"];
    }>(`/api/v1/tools${suffix}`, opts);
  },

  invokeDataTool: (
    toolName: string,
    args: Record<string, unknown> = {},
    opts?: RequestOptions
  ) =>
    requestJson<import("../types/market").DataToolInvokeResponse>(
      `/api/v1/tools/${encodeURIComponent(toolName)}/invoke`,
      {
        method: "POST",
        body: JSON.stringify({ arguments: args }),
        timeoutMs: 45_000,
        ...opts,
      }
    ),

  // === 定时自动推送与盘中价格预警调度 ===
  getAutomationStatus: (opts?: RequestOptions) =>
    requestJson<AutomationStatusResponse>("/api/v1/notify/automation", opts),

  updateAutomationConfig: (patch: Partial<AutomationStatusResponse["config"]>) =>
    requestJson<{ saved: boolean; config: AutomationStatusResponse["config"] }>(
      "/api/v1/notify/automation",
      {
        method: "PUT",
        body: JSON.stringify(patch),
      }
    ),

  triggerAutomationJob: (
    jobName:
      | "auction_brief"
      | "personal_brief"
      | "intraday_alerts"
      | "daily_review"
      | "global_macro_black_swan"
  ) =>
    requestJson<Record<string, unknown>>(
      `/api/v1/notify/automation/trigger/${encodeURIComponent(jobName)}`,
      { method: "POST", timeoutMs: 60_000 }
    ),

  listAlertRules: (opts?: RequestOptions) =>
    requestJson<{ items: StructuralAlertRuleItem[]; count: number }>(
      "/api/v1/notify/alert-rules",
      opts
    ),

  upsertAlertRule: (payload: {
    rule_type: string;
    symbol?: string;
    threshold: number;
    enabled: boolean;
    cooldown_minutes?: number;
    note?: string;
  }) =>
    requestJson<{ saved: boolean; rule: StructuralAlertRuleItem }>("/api/v1/notify/alert-rules", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  deleteAlertRule: (ruleId: number) =>
    requestJson<{ deleted: boolean; id: number }>(`/api/v1/notify/alert-rules/${ruleId}`, {
      method: "DELETE",
    }),

  previewPersonalBrief: (opts?: RequestOptions) =>
    requestJson<PersonalBriefResponse>("/api/v1/notify/personal-brief", {
      timeoutMs: 25_000,
      ...opts,
    }),

  // === v2.2 盘中红绿灯总闸门与七大实战策略台 ===
  getIntradayOverview: (strategyId?: string, excludeSt = true, opts?: RequestOptions) => {
    const qs = new URLSearchParams();
    if (strategyId) qs.set("strategy_id", strategyId);
    qs.set("exclude_st", String(excludeSt));
    return requestJson<IntradayOverviewResponse>(`/api/v1/intraday/overview?${qs.toString()}`, {
      timeoutMs: 30_000,
      ...opts,
    });
  },

  getHoldingTSignals: (opts?: RequestOptions) =>
    requestJson<{
      as_of: string;
      gate_mode?: string;
      positions_count: number;
      signals: IntradayStrategySignal[];
      note?: string;
    }>("/api/v1/intraday/holding-t-signals", opts),

  getSealRadar: (onlyWatchAndHeld = false, opts?: RequestOptions) =>
    requestJson<{
      as_of: string;
      gate_mode: string;
      only_watch_and_held: boolean;
      quality_pool: IntradayStrategySignal[];
      decay_alerts: IntradayOverviewResponse["seal_decay_radar"];
    }>(`/api/v1/intraday/seal-radar?only_watch_and_held=${onlyWatchAndHeld}`, opts),

  getIntradaySignalHistory: (strategyId?: string, days = 20, opts?: RequestOptions) => {
    const qs = new URLSearchParams({ days: String(days) });
    if (strategyId) qs.set("strategy_id", strategyId);
    return requestJson<IntradaySignalHistoryResponse>(
      `/api/v1/intraday/signal-history?${qs.toString()}`,
      opts
    );
  },

  // === OPT-25 盘前作战图（08:45–09:25） ===
  getPreMarketPlan: (tradeDate?: string, opts?: RequestOptions) => {
    const qs = tradeDate ? `?trade_date=${encodeURIComponent(tradeDate)}` : "";
    return requestJson<PreMarketPlanResponse>(`/api/v1/short-term/pre-market-plan${qs}`, {
      timeoutMs: 30_000,
      ...opts,
    });
  },

  // === 每日股票期权、中金所机构多空单与个股衍生品联合分析 ===
  getOptionsOverview: (
    params: {
      underlying?: string;
      cffexVar?: string;
      expiryMonth?: string;
      windowDays?: number;
      focusBroker?: string;
    } = {},
    opts?: RequestOptions
  ) => {
    const qs = new URLSearchParams();
    if (params.underlying) qs.set("underlying", params.underlying);
    if (params.cffexVar) qs.set("cffex_var", params.cffexVar);
    if (params.expiryMonth) qs.set("expiry_month", params.expiryMonth);
    if (params.windowDays != null) qs.set("window_days", String(params.windowDays));
    if (params.focusBroker) qs.set("focus_broker", params.focusBroker);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return requestJson<OptionsOverviewResponse>(`/api/v1/options/overview${suffix}`, {
      timeoutMs: 35_000,
      ...opts,
    });
  },

  getOptionChain: (underlying: string, expiryMonth?: string, opts?: RequestOptions) => {
    const qs = expiryMonth ? `?expiry_month=${encodeURIComponent(expiryMonth)}` : "";
    return requestJson<OptionChainResponse>(
      `/api/v1/options/chain/${encodeURIComponent(underlying)}${qs}`,
      { timeoutMs: 25_000, ...opts }
    );
  },

  getCffexInstitutions: (
    params: { product?: string; tradeDate?: string; windowDays?: number; focusBroker?: string } = {},
    opts?: RequestOptions
  ) => {
    const qs = new URLSearchParams();
    if (params.product) qs.set("product", params.product);
    if (params.tradeDate) qs.set("trade_date", params.tradeDate);
    if (params.windowDays != null) qs.set("window_days", String(params.windowDays));
    if (params.focusBroker) qs.set("focus_broker", params.focusBroker);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return requestJson<CffexInstitutionsResponse>(`/api/v1/options/institutions${suffix}`, {
      timeoutMs: 25_000,
      ...opts,
    });
  },

  getStockDerivativesFusion: (symbol: string, opts?: RequestOptions) =>
    requestJson<StockDerivativesFusionResponse>(
      `/api/v1/options/stock/${encodeURIComponent(symbol)}`,
      { timeoutMs: 25_000, ...opts }
    ),

  syncOptionsData: (backfillDays = 10, products?: string[]) =>
    requestJson<{
      synced: boolean;
      as_of: string;
      backfill_days: number;
      option_stats_rows: number;
      cffex_position_rows: number;
      option_lhb_rows: number;
      latest_option_date: string | null;
      latest_cffex_date: string | null;
    }>("/api/v1/options/sync", {
      method: "POST",
      body: JSON.stringify({ backfill_days: backfillDays, products: products ?? null }),
      timeoutMs: 60_000,
    }),

  // === v4.0 高价值聚合与实战新功能接口 ===
  getCommandDeck: (opts?: RequestOptions) =>
    requestJson<CommandDeckResponse>("/api/v1/market/command-deck", opts),

  getCrossLayerResonance: (forceRefresh = false, opts?: RequestOptions) =>
    requestJson<CrossLayerResonanceResponse>(
      `/api/v1/market/cross-layer-resonance?force_refresh=${forceRefresh}`,
      opts
    ),

  getStockHologram: (
    symbol: string,
    plannedAmountYuan = 50_000,
    opts?: RequestOptions
  ) =>
    requestJson<StockHologramResponse>(
      `/api/v1/market/stock-hologram/${encodeURIComponent(symbol)}?planned_amount_yuan=${encodeURIComponent(String(plannedAmountYuan))}`,
      opts
    ),

  getMacroMarketAnalogues: (topK = 5, forwardDays = 20, opts?: RequestOptions) =>
    requestJson<MacroMarketAnaloguesResponse>(
      `/api/v1/market/macro-analogues?top_k=${topK}&forward_days=${forwardDays}`,
      opts
    ),

  getDeepMarketInsight: (
    params?: { trade_date?: string; lookback_days?: number },
    opts?: RequestOptions
  ) => {
    const q = new URLSearchParams();
    if (params?.trade_date) q.set("trade_date", params.trade_date);
    if (params?.lookback_days) q.set("lookback_days", String(params.lookback_days));
    const qs = q.toString();
    return requestJson<DeepMarketInsightResponse>(
      `/api/v1/market/deep-insight${qs ? `?${qs}` : ""}`,
      opts
    );
  },

  reconcileSentimentHistory: (force = true, lookbackDays = 45, opts?: RequestOptions) =>
    requestJson<{
      purged_corrupt: number;
      reconciled_official: number;
      reconciled_lake: number;
      total_verified: number;
      latest_date: string;
    }>(
      `/api/v1/market/reconcile-sentiment?force=${force}&lookback_days=${lookbackDays}`,
      { method: "POST", timeoutMs: 45_000, ...opts }
    ),

  getAutoSyncStatus: (opts?: RequestOptions) =>
    requestJson<AutoSyncStatusResponse>("/api/v1/market/auto-sync-status", opts),

  triggerAutoSyncNow: (force = false, opts?: RequestOptions) =>
    requestJson<AutoSyncStatusResponse>(`/api/v1/market/auto-sync-now?force=${force}`, {
      method: "POST",
      timeoutMs: 60_000,
      ...opts,
    }),

  getStockWorkspace: (
    symbol: string,
    period: KlinePeriod = "day",
    limit = 240,
    adjust: "qfq" | "hfq" | "none" = "qfq",
    forceRefresh = false,
    opts?: RequestOptions
  ) =>
    requestJson<StockWorkspaceResponse>(
      `/api/v1/market/stock-workspace/${encodeURIComponent(symbol)}?period=${encodeURIComponent(period)}&limit=${limit}&adjust=${adjust}&force_refresh=${forceRefresh}`,
      opts
    ),

  getHistoryRhymes: (
    symbol: string,
    window = 20,
    forwardDays = 10,
    topK = 5,
    opts?: RequestOptions
  ) =>
    requestJson<HistoryRhymesResponse>(
      `/api/v1/market/history-rhymes/${encodeURIComponent(symbol)}?window=${window}&forward_days=${forwardDays}&top_k=${topK}`,
      opts
    ),

  getThemeLeaders: (
    params: { concept?: string; symbol?: string; limit?: number },
    opts?: RequestOptions
  ) => {
    const q = new URLSearchParams();
    if (params.concept) q.set("concept", params.concept);
    if (params.symbol) q.set("symbol", params.symbol);
    if (params.limit) q.set("limit", String(params.limit));
    return requestJson<ThemeLeadersResponse>(`/api/v1/market/theme-leaders?${q.toString()}`, opts);
  },

  // === 短线情绪周期：板块联动分时对比、资金进攻/退潮雷达与盘后分时复盘 ===
  getSectorLinkageCompare: (
    params: { concept?: string; symbol?: string; tradeDate?: string; includeBars?: boolean },
    opts?: RequestOptions
  ) => {
    const q = new URLSearchParams();
    if (params.concept) q.set("concept", params.concept);
    if (params.symbol) q.set("symbol", params.symbol);
    if (params.tradeDate) q.set("trade_date", params.tradeDate);
    if (params.includeBars === false) q.set("include_bars", "false");
    const qs = q.toString();
    return requestJson<SectorLinkageCompareResponse>(
      `/api/v1/intraday/linkage-compare${qs ? `?${qs}` : ""}`,
      { timeoutMs: 25_000, ...opts }
    );
  },

  getIntradaySectorRadar: (tradeDate?: string, opts?: RequestOptions) => {
    const qs = tradeDate ? `?trade_date=${encodeURIComponent(tradeDate)}` : "";
    return requestJson<IntradaySectorRadarResponse>(`/api/v1/intraday/sector-radar${qs}`, {
      timeoutMs: 25_000,
      ...opts,
    });
  },

  triggerIntradayFrameCapture: () =>
    requestJson<{ captured: boolean; trade_date?: string; tick_time?: string; sectors_written?: number }>(
      "/api/v1/intraday/capture-frame",
      { method: "POST" }
    ),

  getPostMarketReplay: (
    params: { tradeDate?: string; concept?: string } = {},
    opts?: RequestOptions
  ) => {
    const q = new URLSearchParams();
    if (params.tradeDate) q.set("trade_date", params.tradeDate);
    if (params.concept) q.set("concept", params.concept);
    const qs = q.toString();
    return requestJson<PostMarketReplayResponse>(
      `/api/v1/short-term/post-replay${qs ? `?${qs}` : ""}`,
      { timeoutMs: 30_000, ...opts }
    );
  },

  triggerPostReplayArchive1m: (tradeDate?: string) => {
    const qs = tradeDate ? `?trade_date=${encodeURIComponent(tradeDate)}` : "";
    return requestJson<{
      archive: { trade_date: string; symbols: number; bars_written: number };
      genes: { as_of: string; computed: number; written: number };
    }>(`/api/v1/short-term/post-replay/archive-1m${qs}`, {
      method: "POST",
      timeoutMs: 60_000,
    });
  },

  getHotRankSnapshot: (params: { tradeDate?: string; limit?: number } = {}, opts?: RequestOptions) => {
    const q = new URLSearchParams();
    if (params.tradeDate) q.set("trade_date", params.tradeDate);
    if (params.limit) q.set("limit", String(params.limit));
    const qs = q.toString();
    return requestJson<{ items: HotRankItem[]; surges: HotRankItem[]; count: number }>(
      `/api/v1/short-term/hot-rank${qs ? `?${qs}` : ""}`,
      opts
    );
  },

  getLhbSeatProfiles: (tradeDate?: string, opts?: RequestOptions) => {
    const qs = tradeDate ? `?trade_date=${encodeURIComponent(tradeDate)}` : "";
    return requestJson<{ trade_date: string; count: number; profiles: LhbSeatProfile[] }>(
      `/api/v1/short-term/lhb-seats${qs ? `?${qs}` : ""}`,
      { timeoutMs: 25_000, ...opts }
    );
  },

  getLhbBranchStats: (limit = 80, opts?: RequestOptions) =>
    requestJson<{ count: number; items: LhbBranchStatItem[] }>(
      `/api/v1/short-term/lhb-branches/stats?limit=${limit}`,
      opts
    ),

  syncLhbBranchStats: (period: "近一月" | "近三月" | "近六月" | "近一年" = "近一月") =>
    requestJson<{ period: string; synced: number; source: string }>(
      `/api/v1/short-term/lhb-branches/sync?period=${encodeURIComponent(period)}`,
      { method: "POST", timeoutMs: 35_000 }
    ),

  listLhbBranchLabels: (opts?: RequestOptions) =>
    requestJson<{ count: number; items: LhbBranchLabelItem[] }>(
      "/api/v1/short-term/lhb-branches/labels",
      opts
    ),

  upsertLhbBranchLabel: (payload: {
    branch_keyword: string;
    seat_category: LhbBranchLabelItem["seat_category"];
    seat_label: string;
    note?: string;
  }) =>
    requestJson<LhbBranchLabelItem>("/api/v1/short-term/lhb-branches/labels", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  deleteLhbBranchLabel: (labelId: number) =>
    requestJson<{ deleted: boolean; id: number }>(
      `/api/v1/short-term/lhb-branches/labels/${labelId}`,
      { method: "DELETE" }
    ),

  adoptTradePlan: (payload: {
    symbol: string;
    entry_price: number;
    stop_loss: number;
    target_price?: number | null;
    shares?: number;
    thesis?: string;
    strategy_tag?: string;
    add_to_watchlist?: boolean;
    add_to_portfolio?: boolean;
    record_journal?: boolean;
  }) =>
    requestJson<TradePlanAdoptResponse>("/api/v1/research/trade-plan/adopt", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getReviewCalendar: (year?: number, month?: number, opts?: RequestOptions) => {
    const q = new URLSearchParams();
    if (year) q.set("year", String(year));
    if (month) q.set("month", String(month));
    const qs = q.toString();
    return requestJson<ReviewCalendarResponse>(
      `/api/v1/research/review/calendar${qs ? `?${qs}` : ""}`,
      opts
    );
  },

  getSystemDiagnostics: (opts?: RequestOptions) =>
    requestJson<SystemDiagnosticsResponse>("/api/v1/system/diagnostics", opts),

  // === 全球宏观经济分析、独立代理配置与黑天鹅预警 ===
  getGlobalMacroOverview: (includeLiveAnchors = true, opts?: RequestOptions) =>
    requestJson<GlobalMacroOverviewResponse>(
      `/api/v1/global-macro/overview?include_live_anchors=${includeLiveAnchors ? "true" : "false"}`,
      { timeoutMs: 25_000, ...opts }
    ),

  syncGlobalMacro: (
    payload: { scope?: "all" | "domestic" | "overseas"; lookback_years?: number } = {},
    opts?: RequestOptions
  ) =>
    requestJson<GlobalMacroSyncResponse>("/api/v1/global-macro/sync", {
      method: "POST",
      body: JSON.stringify({ scope: payload.scope ?? "all", lookback_years: payload.lookback_years ?? 5 }),
      timeoutMs: 60_000,
      ...opts,
    }),

  getGlobalMacroNetworkConfig: (opts?: RequestOptions) =>
    requestJson<GlobalMacroNetworkConfig>("/api/v1/global-macro/network-config", opts),

  updateGlobalMacroNetworkConfig: (payload: {
    proxy_url?: string | null;
    fred_api_key?: string | null;
  }) =>
    requestJson<GlobalMacroNetworkConfig>("/api/v1/global-macro/network-config", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  checkGlobalMacroAlerts: (payload: { push?: boolean; force?: boolean } = {}) =>
    requestJson<{
      job: string;
      as_of?: string;
      skipped?: boolean;
      reason?: string;
      alert_count?: number;
      alerts: MacroBlackSwanAlert[];
      pushed_count?: number;
    }>("/api/v1/global-macro/alerts/check", {
      method: "POST",
      body: JSON.stringify({ push: Boolean(payload.push), force: Boolean(payload.force) }),
    }),

  getGlobalMacroCotHistory: (marketCode: string, limit = 156, opts?: RequestOptions) =>
    requestJson<CotHistoryResponse>(
      `/api/v1/global-macro/cot/${encodeURIComponent(marketCode)}?limit=${limit}`,
      opts
    ),

  listGlobalMacroICReports: (limit = 20, opts?: RequestOptions) =>
    requestJson<{ count: number; items: MacroICArchivedSummary[] }>(
      `/api/v1/global-macro/ic-debate/reports?limit=${limit}`,
      opts
    ),

  getGlobalMacroICReport: (reportId: number, opts?: RequestOptions) =>
    requestJson<MacroICArchivedDetail>(`/api/v1/global-macro/ic-debate/reports/${reportId}`, opts),

  deleteGlobalMacroICReport: (reportId: number) =>
    requestJson<{ ok: boolean; deleted_id: number }>(
      `/api/v1/global-macro/ic-debate/reports/${reportId}`,
      { method: "DELETE" }
    ),
};

/**
 * 消费 SSE 流式 AI 个股诊股事件（统一健壮 consumeSSEStream）。
 */
export async function streamStockDiagnosis(
  params: { symbol: string; question?: string; tier?: "default" | "fast" | "reasoning" },
  handlers: {
    onMeta?: (meta: { model: string; gateway_mode: string; provenance: Record<string, string> }) => void;
    onDelta: (chunk: string) => void;
    onDone?: () => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSEStream({
    path: "/api/v1/ai/diagnose/stream",
    body: params,
    signal,
    onError: handlers.onError,
    onUnexpectedClose: () => handlers.onError("AI 诊股流意外断开，输出可能未完整"),
    onEvent: (evt) => {
      const t = String(evt.type || "");
      if (t === "meta" && handlers.onMeta) {
        handlers.onMeta({
          model: String(evt.model || ""),
          gateway_mode: String(evt.gateway_mode || ""),
          provenance: (evt.provenance as Record<string, string>) || {},
        });
      } else if (t === "delta" && evt.content) {
        handlers.onDelta(String(evt.content));
      } else if (t === "error") {
        handlers.onError(String(evt.message || "AI 分析流中断"));
      } else if (t === "done" && handlers.onDone) {
        handlers.onDone();
      }
    },
  });
}

/**
 * 消费 SSE 流式每日 AI 复盘生成事件。
 */
export async function streamDailyReviewAI(
  params: { trade_date?: string; tier?: "default" | "fast" | "reasoning" },
  handlers: {
    onMeta?: (meta: { model: string; gateway_mode: string; trade_date: string }) => void;
    onDelta: (chunk: string) => void;
    onDone?: () => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSEStream({
    path: "/api/v1/short-term/review/ai-stream",
    body: params,
    signal,
    onError: handlers.onError,
    onUnexpectedClose: () => handlers.onError("AI 复盘流意外断开，输出可能未完整"),
    onEvent: (evt) => {
      const t = String(evt.type || "");
      if (t === "meta" && handlers.onMeta) {
        handlers.onMeta({
          model: String(evt.model || ""),
          gateway_mode: String(evt.gateway_mode || ""),
          trade_date: String(evt.trade_date || ""),
        });
      } else if (t === "delta" && evt.content) {
        handlers.onDelta(String(evt.content));
      } else if (t === "error") {
        handlers.onError(String(evt.message || "AI 复盘流中断"));
      } else if (t === "done" && handlers.onDone) {
        handlers.onDone();
      }
    },
  });
}

/**
 * 消费 Phase 4 多智能体 7 节点多空辩论 SSE 流。
 */
export async function streamMultiAgentDebate(
  params: { symbol: string; tier?: "default" | "fast" | "reasoning"; use_llm?: boolean },
  handlers: {
    onStage?: (stage: string, message: string) => void;
    onDossier?: (meta: DebateDossierMeta) => void;
    onReport: (report: AgentReportEvent) => void;
    onDone?: (engineMode: string) => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSEStream({
    path: "/api/v1/agents/debate/stream",
    body: params,
    signal,
    onError: handlers.onError,
    onUnexpectedClose: () => handlers.onError("多角色辩论流意外断开，部分节点报告未完成"),
    onEvent: (evt) => {
      const t = String(evt.type || "");
      if (t === "stage" && handlers.onStage) {
        handlers.onStage(String(evt.stage || ""), String(evt.message || ""));
      } else if (t === "dossier" && handlers.onDossier) {
        handlers.onDossier(evt as unknown as DebateDossierMeta);
      } else if (t === "agent_report") {
        handlers.onReport(evt as unknown as AgentReportEvent);
      } else if (t === "error") {
        handlers.onError(String(evt.message || "多角色辩论流中断"));
      } else if (t === "done" && handlers.onDone) {
        handlers.onDone(String(evt.engine_mode || "quant"));
      }
    },
  });
}

/**
 * 消费 Phase 4 全局上下文 + 全数据工具调用 AI Copilot 副驾驶 SSE 流。
 */
export async function streamCopilotChat(
  params: {
    question: string;
    page_context: string;
    focus_symbol?: string;
    tier?: "default" | "fast" | "reasoning";
    history?: Array<{ role: "user" | "assistant"; content: string }>;
    page_state?: Record<string, unknown>;
    enable_tools?: boolean;
  },
  handlers: {
    onMeta?: (meta: {
      model: string;
      gateway_mode: string;
      tool_mode: string;
      available_tools: number;
      page_id: string;
      page_label: string;
    }) => void;
    onToolStart?: (ev: {
      call_id: string;
      tool: string;
      label: string;
      arguments?: Record<string, unknown>;
    }) => void;
    onToolResult?: (ev: {
      call_id: string;
      tool: string;
      label: string;
      ok: boolean;
      duration_ms: number;
      summary?: string;
      error?: string;
    }) => void;
    onDelta: (chunk: string) => void;
    onDone?: (info?: { mode?: string; tool_calls_count?: number; used_tools?: string[] }) => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSEStream({
    path: "/api/v1/agents/copilot/stream",
    body: params,
    signal,
    onError: handlers.onError,
    onUnexpectedClose: () => handlers.onError("Copilot 流式连接意外中断"),
    onEvent: (evt) => {
      const t = String(evt.type || "");
      if (t === "meta" && handlers.onMeta) {
        handlers.onMeta({
          model: String(evt.model || ""),
          gateway_mode: String(evt.gateway_mode || ""),
          tool_mode: String(evt.tool_mode || "function_call"),
          available_tools: Number(evt.available_tools || 0),
          page_id: String(evt.page_id || ""),
          page_label: String(evt.page_label || ""),
        });
      } else if (t === "tool_start" && handlers.onToolStart) {
        handlers.onToolStart({
          call_id: String(evt.call_id || ""),
          tool: String(evt.tool || ""),
          label: String(evt.label || evt.tool || ""),
          arguments: (evt.arguments as Record<string, unknown>) || {},
        });
      } else if (t === "tool_result" && handlers.onToolResult) {
        handlers.onToolResult({
          call_id: String(evt.call_id || ""),
          tool: String(evt.tool || ""),
          label: String(evt.label || evt.tool || ""),
          ok: Boolean(evt.ok),
          duration_ms: Number(evt.duration_ms || 0),
          summary: evt.summary ? String(evt.summary) : undefined,
          error: evt.error ? String(evt.error) : undefined,
        });
      } else if (t === "delta" && evt.content) {
        handlers.onDelta(String(evt.content));
      } else if (t === "error") {
        handlers.onError(String(evt.message || "Copilot 响应中断"));
      } else if (t === "done" && handlers.onDone) {
        handlers.onDone({
          mode: evt.mode ? String(evt.mode) : undefined,
          tool_calls_count:
            evt.tool_calls_count != null ? Number(evt.tool_calls_count) : undefined,
          used_tools: Array.isArray(evt.used_tools) ? (evt.used_tools as string[]) : undefined,
        });
      }
    },
  });
}

/**
 * 消费华尔街全球宏观 AI 投委会（7 节点多空辩论）SSE 流。
 */
export async function streamGlobalMacroICDebate(
  params: {
    focus_question?: string;
    tier?: "default" | "fast" | "reasoning";
    use_llm?: boolean;
  },
  handlers: {
    onStage?: (stage: string, message: string) => void;
    onDossier?: (dossier: Record<string, unknown>) => void;
    onAgentReport?: (report: MacroICAgentReport) => void;
    onDone?: (meta: {
      as_of: string;
      report_id?: number | null;
      verdict: string;
      stance: string;
      confidence: number | null;
      mode: string;
    }) => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSEStream({
    path: "/api/v1/global-macro/ic-debate/stream",
    body: params,
    signal,
    idleTimeoutMs: 120_000,
    onError: handlers.onError,
    onUnexpectedClose: () => handlers.onError("全球宏观 AI 投委会流意外断开"),
    onEvent: (evt) => {
      const t = String(evt.type || "");
      if (t === "stage" && handlers.onStage) {
        handlers.onStage(String(evt.stage || ""), String(evt.message || ""));
      } else if (t === "dossier" && handlers.onDossier) {
        handlers.onDossier(evt);
      } else if (t === "agent_report" && handlers.onAgentReport) {
        handlers.onAgentReport({
          phase: (evt.phase as MacroICAgentReport["phase"]) || "analyst",
          role_id: String(evt.role_id || ""),
          role_name: String(evt.role_name || ""),
          mode: String(evt.mode || "quant"),
          content: String(evt.content || ""),
          structured_verdict: evt.structured_verdict as MacroICAgentReport["structured_verdict"],
        });
      } else if (t === "error") {
        handlers.onError(String(evt.message || "全球宏观 AI 投委会推演中断"));
      } else if (t === "done" && handlers.onDone) {
        handlers.onDone({
          as_of: String(evt.as_of || ""),
          report_id: evt.report_id != null ? Number(evt.report_id) : null,
          verdict: String(evt.verdict || ""),
          stance: String(evt.stance || "neutral"),
          confidence: evt.confidence != null ? Number(evt.confidence) : null,
          mode: String(evt.mode || "quant"),
        });
      }
    },
  });
}
