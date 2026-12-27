import type { AutomationStatusResponse, BlacklistItem, CompareGroupPreset, FuyaoMcpProbeResponse, IntradayOverviewResponse, IntradaySignalHistoryResponse, IntradayStrategySignal, McpStatusResponse, OptionsOverviewResponse, PersonalBriefResponse, PreMarketPlanResponse, ShadowLogItem, StructuralAlertRuleItem } from "../types/market";
import { requestJson, type RequestOptions } from "./apiClient";

export const toolsApi = {

  getMcpStatus: (opts?: RequestOptions) =>
    requestJson<McpStatusResponse>("/api/v1/mcp/status", opts),

  probeFuyaoMcp: (forceRefresh = false, opts?: RequestOptions) =>
    requestJson<FuyaoMcpProbeResponse>(
      `/api/v1/mcp/fuyao/probe${forceRefresh ? "?force_refresh=true" : ""}`,
      opts
    ),

  callMcpJsonRpc: (
    payload: Record<string, unknown> | Array<Record<string, unknown>>,
    opts?: RequestOptions
  ) =>
    requestJson<import("../types/market").McpJsonRpcResponse>("/api/v1/mcp/rpc", {
      method: "POST",
      body: JSON.stringify(payload),
      timeoutMs: 45_000,
      ...opts,
    }),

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

  invokeDataToolsBatch: (
    calls: Array<{ tool: string; arguments?: Record<string, unknown> }>,
    maxConcurrency = 6,
    opts?: RequestOptions
  ) =>
    requestJson<import("../types/market").DataToolBatchInvokeResponse>("/api/v1/tools/batch", {
      method: "POST",
      body: JSON.stringify({ calls, max_concurrency: maxConcurrency }),
      timeoutMs: 45_000,
      ...opts,
    }),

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

  // === v5.0 盘中临盘覆写总控条、信号处置、全局黑名单与自定义联盯分组 ===
  getIntradayOverride: (opts?: RequestOptions) =>
    requestJson<import("../types/market").IntradayLiveOverride>("/api/v1/intraday/override", opts),

  updateIntradayOverride: (payload: {
    gate_mode_override?: "auto" | "OFFENSIVE" | "STRUCTURAL_DIVERGENCE" | "DEFENSIVE_FREEZE";
    ignore_vix_discount?: boolean;
    unlock_strategies?: boolean;
    max_dist_vwap_override?: number | null;
    min_confidence_override?: number | null;
    note?: string;
  }) =>
    requestJson<import("../types/market").IntradayLiveOverride>("/api/v1/intraday/override", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  resetIntradayOverride: () =>
    requestJson<import("../types/market").IntradayLiveOverride>("/api/v1/intraday/override", {
      method: "DELETE",
    }),

  actOnIntradaySignal: (
    signalId: string,
    payload: {
      symbol: string;
      action: "ignored" | "entered" | "watching" | "clear" | "blacklisted";
      note?: string;
      name?: string;
      blacklist_days?: number;
    }
  ) =>
    requestJson<Record<string, unknown>>(
      `/api/v1/intraday/signals/${encodeURIComponent(signalId)}/action`,
      { method: "POST", body: JSON.stringify(payload) }
    ),

  listBlacklist: (opts?: RequestOptions) =>
    requestJson<{ count: number; items: BlacklistItem[] }>("/api/v1/intraday/blacklist", opts),

  addBlacklist: (payload: { symbol: string; name?: string; reason?: string; days?: number }) =>
    requestJson<{ saved: boolean; item: BlacklistItem }>("/api/v1/intraday/blacklist", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  removeBlacklist: (symbol: string) =>
    requestJson<{ deleted: boolean; symbol: string }>(
      `/api/v1/intraday/blacklist/${encodeURIComponent(symbol)}`,
      { method: "DELETE" }
    ),

  getCompareGroups: (opts?: RequestOptions) =>
    requestJson<{ groups: CompareGroupPreset[] }>("/api/v1/intraday/compare-groups", opts),

  saveCompareGroups: (groups: CompareGroupPreset[]) =>
    requestJson<{ saved: boolean; groups: CompareGroupPreset[] }>(
      "/api/v1/intraday/compare-groups",
      { method: "PUT", body: JSON.stringify({ groups }) }
    ),

  listProposalShadowLogs: (proposalId: string, limit = 120, opts?: RequestOptions) =>
    requestJson<{
      proposal_id: string;
      count: number;
      champion_count: number;
      shadow_count: number;
      items: ShadowLogItem[];
    }>(`/api/v1/evolution/proposals/${encodeURIComponent(proposalId)}/shadow-logs?limit=${limit}`, opts),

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
};
