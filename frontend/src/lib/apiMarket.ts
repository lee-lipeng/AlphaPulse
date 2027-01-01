import { operations } from "./operations.generated";
import { buildApiUrl } from "./env";
import type { KlinePeriod, KlineResponse, LLMConfigPublic, LLMProviderPreset, MarketBreadthDistributionResponse, MultiPeriodResonanceResponse, NotifyChannelItem, NotifyChannelType, NotifyLogItem, PluginItem, PluginLoadError, PreTradeChecklistResponse, ProviderHealthItem, QuoteSnapshot, SecuritySearchItem, StockFundamentalsResponse, StockRiskRadar, StockTradePlanResponse, SystemHealth, WatchlistEntry, WatchlistImportResponse } from "../types/market";
import { requestJson, type RequestOptions } from "./apiClient";

function positive(value?: number) {
  return value != null && value > 0 ? value : undefined;
}

export const marketApi = {
  // === 行情与技术分析 ===
  getCoreIndices: (opts?: RequestOptions) =>
    operations.market_core_indices<{ session: string; is_live: boolean; source: string; sparklines_pending?: boolean; quotes_pending?: boolean; items: QuoteSnapshot[] }>({}, opts),

  searchSecurities: (q: string, limit = 20, opts?: RequestOptions) =>
    operations.market_search_securities<{ items: SecuritySearchItem[] }>({ q, limit }, opts),

  getKline: (
    symbol: string,
    adjust: "qfq" | "hfq" | "none" = "qfq",
    limit = 240,
    forceRefresh = false,
    period: KlinePeriod = "day",
    opts?: RequestOptions
  ) =>
    operations.market_kline_with_indicators<KlineResponse>({ symbol, period, adjust, limit, force_refresh: forceRefresh }, { timeoutMs: 30_000, ...opts }),

  getResonance: (symbol: string, opts?: RequestOptions) =>
    operations.market_multi_period_resonance<MultiPeriodResonanceResponse>({ symbol }, { timeoutMs: 12_000, ...opts }),

  getIntradayTicks: (symbol: string, limit = 50, opts?: RequestOptions) =>
    operations.market_intraday_ticks({ symbol, limit }, { timeoutMs: 8_000, ...opts }),

  getStockTradePlan: (symbol: string, opts?: RequestOptions) =>
    operations.market_stock_trade_plan<StockTradePlanResponse>({ symbol }, { timeoutMs: 15_000, ...opts }),

  getPreTradeChecklist: (
    symbol: string,
    params?: {
      entry_price?: number;
      stop_loss?: number;
      target_price?: number;
      planned_amount?: number;
    },
    opts?: RequestOptions
  ) =>
    operations.market_run_pre_trade_checklist<PreTradeChecklistResponse>({
      symbol,
      entry_price: positive(params?.entry_price),
      stop_loss: positive(params?.stop_loss),
      target_price: positive(params?.target_price),
      planned_amount: positive(params?.planned_amount),
    }, { timeoutMs: 20_000, ...opts }),

  getBreadthDistribution: (refresh = false, opts?: RequestOptions, excludeSt = true) =>
    operations.market_breadth_distribution<MarketBreadthDistributionResponse>({ refresh, exclude_st: excludeSt }, { timeoutMs: 30_000, ...opts }),

  triggerEodSync: (opts?: RequestOptions) =>
    operations.market_trigger_eod_lake_sync({}, { timeoutMs: 120_000, ...opts }),

  getRiskRadar: (symbol: string, opts?: RequestOptions) =>
    operations.market_stock_risk_radar<StockRiskRadar>({ symbol }, opts),

  getFundamentals: (symbol: string, opts?: RequestOptions) =>
    operations.market_stock_fundamentals<StockFundamentalsResponse>({ symbol }, opts),

  // === 自选监控池 ===
  getWatchlist: (opts?: RequestOptions) =>
    operations.watchlist_list_watchlist<{ quote_source: string; items: WatchlistEntry[]; groups?: string[] }>({}, opts),

  createWatchlistGroup: (name: string) => operations.watchlist_create_group({ name }),

  renameWatchlistGroup: (oldName: string, newName: string) =>
    operations.watchlist_rename_watchlist_group({ new_name: newName, group_name: oldName }),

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
    operations.watchlist_add_watchlist_item<{ id: number; symbol: string; name: string }>(payload),

  updateWatchlistAlerts: (
    id: number,
    payload: { alert_above: number | null; alert_below: number | null; new_group_name?: string; note?: string }
  ) =>
    operations.watchlist_alerts({ item_id: id, ...payload }),

  deleteWatchlist: (id: number, opts?: RequestOptions) =>
    requestJson<{ deleted: boolean }>(`/api/v1/watchlist/${id}`, {
      method: "DELETE",
      ...opts,
    }),

  // === 策略动态自选分组 ===
  getDynamicWatchlistGroups: (opts?: RequestOptions) =>
    operations.watchlist_list_dynamic_watchlist_groups<{ items: import("../types/market").DynamicWatchlistGroup[]; count: number }>({}, opts),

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
    operations.watchlist_create_dynamic_watchlist_group<import("../types/market").DynamicWatchlistGroupDetailResponse>(payload, { timeoutMs: 45_000 }),

  getDynamicWatchlistGroupItems: (
    groupId: string,
    refresh = false,
    opts?: RequestOptions
  ) =>
    (refresh ? operations.watchlist_refresh_dynamic_group : operations.watchlist_dynamic_watchlist_group_items)<import("../types/market").DynamicWatchlistGroupDetailResponse>({ group_id: groupId }, { timeoutMs: 45_000, ...opts }),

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
    operations.watchlist_patch_dynamic_watchlist_group<import("../types/market").DynamicWatchlistGroupDetailResponse>({ ...payload, group_id: groupId }, { timeoutMs: 45_000 }),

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
    operations.notify_list_channel_types<{ items: NotifyChannelType[] }>({}, opts),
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
    operations.notify_list_notify_logs<{ items: NotifyLogItem[] }>({ limit }, opts),

  // === 系统与数据源健康 ===
  getSystemHealth: (opts?: RequestOptions) =>
    requestJson<SystemHealth>("/api/v1/system/health", opts),
  getProviders: (opts?: RequestOptions) =>
    requestJson<{ items: ProviderHealthItem[] }>("/api/v1/system/providers", opts),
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
    operations.system_trigger_security_sync<{ synced: number; source: string }>({}, { timeoutMs: 90_000 }),
};
