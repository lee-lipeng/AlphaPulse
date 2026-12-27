import type { AutoSyncStatusResponse, CffexInstitutionsResponse, CommandDeckResponse, CrossLayerResonanceResponse, DeepMarketInsightResponse, HistoryRhymesResponse, KlinePeriod, MacroMarketAnaloguesResponse, OptionChainResponse, StockDerivativesFusionResponse, StockHologramResponse, StockWorkspaceResponse, ThemeLeadersResponse, SectorLinkageCompareResponse, BatchIntraday1mResponse, IntradaySectorRadarResponse, PostMarketReplayResponse, HotRankItem, LhbSeatProfile, LhbBranchStatItem, LhbBranchLabelItem } from "../types/market";
import { requestJson, type RequestOptions } from "./apiClient";

export const derivativesApi = {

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

  getBatchIntraday1m: (
    params: { symbols: string[]; tradeDate?: string; includeIndex?: boolean },
    opts?: RequestOptions
  ) => {
    const q = new URLSearchParams();
    q.set("symbols", params.symbols.join(","));
    if (params.tradeDate) q.set("trade_date", params.tradeDate);
    if (params.includeIndex) q.set("include_index", "true");
    return requestJson<BatchIntraday1mResponse>(`/api/v1/intraday/batch-1m?${q.toString()}`, {
      timeoutMs: 30_000,
      ...opts,
    });
  },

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
};
