import { buildApiUrl } from "./env";
import type { IntradayTicksResponse, KlinePeriod, KlineResponse, LLMConfigPublic, LLMProviderPreset, MarketBreadthDistributionResponse, MultiPeriodResonanceResponse, NotifyChannelItem, NotifyChannelType, NotifyLogItem, PluginItem, PluginLoadError, PreTradeChecklistResponse, ProviderHealthItem, QuoteSnapshot, SecuritySearchItem, StockFundamentalsResponse, StockRiskRadar, StockTradePlanResponse, SystemHealth, WatchlistEntry, WatchlistImportResponse } from "../types/market";
import { requestJson, type RequestOptions } from "./apiClient";

export const marketApi = {
  // === 行情与技术分析 ===
  getCoreIndices: (opts?: RequestOptions) =>
    requestJson<{ session: string; is_live: boolean; source: string; sparklines_pending?: boolean; quotes_pending?: boolean; items: QuoteSnapshot[] }>(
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
    requestJson<{ quote_source: string; items: WatchlistEntry[]; groups?: string[] }>(
      "/api/v1/watchlist",
      opts
    ),

  createWatchlistGroup: (name: string) =>
    requestJson<{ created: boolean; name: string; groups: string[] }>("/api/v1/watchlist/groups", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),

  renameWatchlistGroup: (oldName: string, newName: string) =>
    requestJson<{ renamed: boolean; old_name: string; new_name: string; groups: string[] }>(
      `/api/v1/watchlist/groups/${encodeURIComponent(oldName)}`,
      {
        method: "PATCH",
        body: JSON.stringify({ new_name: newName }),
      }
    ),

  deleteWatchlistGroup: (
    groupName: string,
    mode: "move_to_default" | "delete_items" = "move_to_default"
  ) =>
    requestJson<{
      deleted: boolean;
      group_name: string;
      moved_count: number;
      deleted_items_count: number;
      groups: string[];
    }>(`/api/v1/watchlist/groups/${encodeURIComponent(groupName)}?mode=${mode}`, {
      method: "DELETE",
    }),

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

  updateWatchlistItem: (
    id: number,
    payload: {
      group_name?: string;
      note?: string;
      sort_order?: number;
      alert_above?: number | null;
      alert_below?: number | null;
      clear_alert_above?: boolean;
      clear_alert_below?: boolean;
    }
  ) =>
    requestJson<{ updated: boolean; id: number; group_name: string; note: string }>(
      `/api/v1/watchlist/${id}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    ),

  deleteWatchlist: (id: number, opts?: RequestOptions) =>
    requestJson<{ deleted: boolean }>(`/api/v1/watchlist/${id}`, {
      method: "DELETE",
      ...opts,
    }),

  // === 策略动态自选分组 ===
  getDynamicWatchlistGroups: (opts?: RequestOptions) =>
    requestJson<{ items: import("../types/market").DynamicWatchlistGroup[]; count: number }>(
      "/api/v1/watchlist/dynamic-groups",
      opts
    ),

  createDynamicWatchlistGroup: (payload: {
    strategy_id: string;
    name?: string;
    universe_scope?: "core" | "watchlist" | "lake";
    exclude_st?: boolean;
    exclude_bse?: boolean;
    max_items?: number;
    refresh_interval_sec?: number;
    run_immediately?: boolean;
  }) =>
    requestJson<import("../types/market").DynamicWatchlistGroupDetailResponse>(
      "/api/v1/watchlist/dynamic-groups",
      {
        method: "POST",
        body: JSON.stringify(payload),
        timeoutMs: 45_000,
      }
    ),

  getDynamicWatchlistGroupItems: (
    groupId: string,
    refresh = false,
    opts?: RequestOptions
  ) =>
    requestJson<import("../types/market").DynamicWatchlistGroupDetailResponse>(
      `/api/v1/watchlist/dynamic-groups/${encodeURIComponent(groupId)}/items?refresh=${refresh}`,
      {
        timeoutMs: 45_000,
        ...opts,
      }
    ),

  updateDynamicWatchlistGroup: (
    groupId: string,
    payload: {
      name?: string;
      universe_scope?: "core" | "watchlist" | "lake";
      exclude_st?: boolean;
      exclude_bse?: boolean;
      max_items?: number;
      refresh_interval_sec?: number;
    }
  ) =>
    requestJson<import("../types/market").DynamicWatchlistGroupDetailResponse>(
      `/api/v1/watchlist/dynamic-groups/${encodeURIComponent(groupId)}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
        timeoutMs: 45_000,
      }
    ),

  deleteDynamicWatchlistGroup: (groupId: string) =>
    requestJson<{ deleted: boolean; group_id: string }>(
      `/api/v1/watchlist/dynamic-groups/${encodeURIComponent(groupId)}`,
      { method: "DELETE" }
    ),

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
};
