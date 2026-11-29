/**
 * 强类型 REST API 与流式 SSE 客户端（支持 AbortSignal 竞态取消、超时保护与状态码分层错误）。
 */

import { buildApiUrl } from "./env";
import type {
  AgentReportEvent,
  AnomalyCapitalResponse,
  ArchivedResearchReportItem,
  AuctionAnalysisResponse,
  AutomationStatusResponse,
  DailyReviewResponse,
  DebateDossierMeta,
  FuyaoMcpProbeResponse,
  IntradayOverviewResponse,
  IntradaySignalHistoryResponse,
  IntradayStrategySignal,
  IntradayTicksResponse,
  KlinePeriod,
  KlineResponse,
  LeftRightAnalysisResponse,
  LLMConfigPublic,
  LLMProviderPreset,
  MacroOverviewResponse,
  MarketBreadthDistributionResponse,
  McpStatusResponse,
  MultiPeriodResonanceResponse,
  NationalEtfOverviewResponse,
  NaturalLanguageScreenResponse,
  NewsFeedResponse,
  NotifyChannelItem,
  NotifyChannelType,
  NotifyLogItem,
  PluginItem,
  PositionSizeResult,
  PreMarketPlanResponse,
  ProviderHealthItem,
  QuoteSnapshot,
  ScreenerRunResponse,
  ScreenerStrategiesResponse,
  SecuritySearchItem,
  SentimentLadderResponse,
  SimulatedPortfolioResponse,
  StockFundamentalsResponse,
  StockRiskRadar,
  StockTradePlanResponse,
  StrategyDsl,
  SystemHealth,
  TrendOverviewResponse,
  WatchlistEntry,
} from "../types/market";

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
  const { timeoutMs = 20_000, signal: extSignal, ...restInit } = init || {};
  const { signal, cleanup } = createCombinedSignal(extSignal ?? undefined, timeoutMs);

  try {
    const resp = await fetch(buildApiUrl(path), {
      headers: {
        "Content-Type": "application/json",
        ...(restInit.headers || {}),
      },
      ...restInit,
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
    requestJson<{ plugins_dir: string; items: PluginItem[] }>("/api/v1/system/plugins", opts),
  togglePlugin: (category: string, pluginId: string, enabled: boolean) =>
    requestJson<{ updated: boolean }>(
      `/api/v1/system/plugins/${encodeURIComponent(category)}/${encodeURIComponent(pluginId)}`,
      { method: "PATCH", body: JSON.stringify({ enabled }) }
    ),
  syncSecurities: () =>
    requestJson<{ synced: number; source: string }>("/api/v1/system/sync/securities", {
      method: "POST",
      timeoutMs: 90_000,
    }),

  // === Phase 2: 集合竞价、盘中异动资金、连板情绪与每日复盘 ===
  getAuctionAnalysis: (opts?: RequestOptions) =>
    requestJson<AuctionAnalysisResponse>("/api/v1/short-term/auction", opts),

  getAnomalyCapital: (opts?: RequestOptions) =>
    requestJson<AnomalyCapitalResponse>("/api/v1/short-term/anomaly-capital", opts),

  getSentimentLadder: (opts?: RequestOptions) =>
    requestJson<SentimentLadderResponse>("/api/v1/short-term/sentiment-ladder", {
      timeoutMs: 30_000,
      ...opts,
    }),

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

  pushDailyReview: () =>
    requestJson<{ results: Array<{ channel_id: number; status: string; error: string }> }>(
      "/api/v1/short-term/review/push",
      { method: "POST" }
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

  calculatePositionSize: (payload: {
    capital: number;
    risk_pct: number;
    symbol: string;
    entry_price: number;
    stop_loss_price: number;
    target_price?: number | null;
    max_single_weight_pct?: number;
  }) =>
    requestJson<PositionSizeResult>("/api/v1/research/position-sizer", {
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
    requestJson<{ items: ArchivedResearchReportItem[] }>(
      `/api/v1/agents/reports?symbol=${encodeURIComponent(symbol)}&limit=${limit}`,
      opts
    ),

  getMcpStatus: (opts?: RequestOptions) =>
    requestJson<McpStatusResponse>("/api/v1/mcp/status", opts),

  probeFuyaoMcp: (opts?: RequestOptions) =>
    requestJson<FuyaoMcpProbeResponse>("/api/v1/mcp/fuyao/probe", opts),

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

  triggerAutomationJob: (jobName: "auction_brief" | "intraday_alerts" | "daily_review") =>
    requestJson<Record<string, unknown>>(
      `/api/v1/notify/automation/trigger/${encodeURIComponent(jobName)}`,
      { method: "POST", timeoutMs: 60_000 }
    ),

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
};

/**
 * 消费 SSE 流式 AI 个股诊股事件。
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
  const resp = await fetch(buildApiUrl("/api/v1/ai/diagnose/stream"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
    signal,
  });
  if (!resp.ok || !resp.body) {
    let errMsg = `HTTP ${resp.status}`;
    try {
      const body = (await resp.json()) as { detail?: string };
      if (body.detail) errMsg = body.detail;
    } catch {
      // ignore
    }
    handlers.onError(errMsg);
    return;
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";

    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed.startsWith("data:")) continue;
      const jsonStr = trimmed.slice(5).trim();
      if (!jsonStr) continue;
      try {
        const evt = JSON.parse(jsonStr) as {
          type: string;
          content?: string;
          message?: string;
          model?: string;
          gateway_mode?: string;
          provenance?: Record<string, string>;
        };
        if (evt.type === "meta" && handlers.onMeta) {
          handlers.onMeta({
            model: evt.model || "",
            gateway_mode: evt.gateway_mode || "",
            provenance: evt.provenance || {},
          });
        } else if (evt.type === "delta" && evt.content) {
          handlers.onDelta(evt.content);
        } else if (evt.type === "error") {
          handlers.onError(evt.message || "AI 分析流中断");
        } else if (evt.type === "done" && handlers.onDone) {
          handlers.onDone();
        }
      } catch {
        // 忽略不完整行
      }
    }
  }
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
  const resp = await fetch(buildApiUrl("/api/v1/short-term/review/ai-stream"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
    signal,
  });
  if (!resp.ok || !resp.body) {
    let errMsg = `HTTP ${resp.status}`;
    try {
      const body = (await resp.json()) as { detail?: string };
      if (body.detail) errMsg = body.detail;
    } catch {
      // ignore
    }
    handlers.onError(errMsg);
    return;
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";

    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed.startsWith("data:")) continue;
      const jsonStr = trimmed.slice(5).trim();
      if (!jsonStr) continue;
      try {
        const evt = JSON.parse(jsonStr) as {
          type: string;
          content?: string;
          message?: string;
          model?: string;
          gateway_mode?: string;
          trade_date?: string;
        };
        if (evt.type === "meta" && handlers.onMeta) {
          handlers.onMeta({
            model: evt.model || "",
            gateway_mode: evt.gateway_mode || "",
            trade_date: evt.trade_date || "",
          });
        } else if (evt.type === "delta" && evt.content) {
          handlers.onDelta(evt.content);
        } else if (evt.type === "error") {
          handlers.onError(evt.message || "AI 复盘流中断");
        } else if (evt.type === "done" && handlers.onDone) {
          handlers.onDone();
        }
      } catch {
        // ignore
      }
    }
  }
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
  const resp = await fetch(buildApiUrl("/api/v1/agents/debate/stream"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
    signal,
  });
  if (!resp.ok || !resp.body) {
    handlers.onError(`HTTP ${resp.status}`);
    return;
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";

    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed.startsWith("data:")) continue;
      const jsonStr = trimmed.slice(5).trim();
      if (!jsonStr) continue;
      try {
        const evt = JSON.parse(jsonStr) as Record<string, unknown>;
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
      } catch {
        // ignore
      }
    }
  }
}

/**
 * 消费 Phase 4 全局上下文 AI Copilot 副驾驶 SSE 流。
 */
export async function streamCopilotChat(
  params: {
    question: string;
    page_context: string;
    focus_symbol?: string;
    tier?: "default" | "fast" | "reasoning";
  },
  handlers: {
    onDelta: (chunk: string) => void;
    onDone?: () => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  const resp = await fetch(buildApiUrl("/api/v1/agents/copilot/stream"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
    signal,
  });
  if (!resp.ok || !resp.body) {
    handlers.onError(`HTTP ${resp.status}`);
    return;
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";

    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed.startsWith("data:")) continue;
      const jsonStr = trimmed.slice(5).trim();
      if (!jsonStr) continue;
      try {
        const evt = JSON.parse(jsonStr) as { type: string; content?: string; message?: string };
        if (evt.type === "delta" && evt.content) {
          handlers.onDelta(evt.content);
        } else if (evt.type === "error") {
          handlers.onError(evt.message || "Copilot 响应中断");
        } else if (evt.type === "done" && handlers.onDone) {
          handlers.onDone();
        }
      } catch {
        // ignore
      }
    }
  }
}
