import { operations } from "./operations.generated";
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

  invokeDataTool: (
    toolName: string,
    args: Record<string, unknown> = {},
    opts?: RequestOptions
  ) =>
    requestJson<import("../types/market").DataToolInvokeResponse>(
      `/api/v1/extensions/${encodeURIComponent(toolName)}/read`,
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
    requestJson<import("../types/market").DataToolBatchInvokeResponse>("/api/v1/extensions/batch", {
      method: "POST",
      body: JSON.stringify({ calls, max_concurrency: maxConcurrency }),
      timeoutMs: 45_000,
      ...opts,
    }),

  // === 定时自动推送与盘中价格预警调度 ===
  getAutomationStatus: (opts?: RequestOptions) =>
    operations.notify_automation_status<AutomationStatusResponse>({}, opts),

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
    operations.notify_list_alert_rules<{ items: StructuralAlertRuleItem[]; count: number }>({}, opts),

  upsertAlertRule: (payload: {
    rule_type: string;
    symbol?: string;
    threshold: number;
    enabled: boolean;
    cooldown_minutes?: number;
    note?: string;
  }) =>
    operations.notify_upsert_alert_rule<{ saved: boolean; rule: StructuralAlertRuleItem }>(payload),

  deleteAlertRule: (ruleId: number) =>
    requestJson<{ deleted: boolean; id: number }>(`/api/v1/notify/alert-rules/${ruleId}`, {
      method: "DELETE",
    }),

  previewPersonalBrief: (opts?: RequestOptions) =>
    operations.notify_preview_personal_brief<PersonalBriefResponse>({}, { timeoutMs: 25_000, ...opts }),

  // === v2.2 盘中红绿灯总闸门与七大实战策略台 ===
  getIntradayOverview: (strategyId?: string, excludeSt = true, opts?: RequestOptions) =>
    operations.intraday_overview<IntradayOverviewResponse>({ strategy_id: strategyId || undefined, exclude_st: excludeSt }, { timeoutMs: 30_000, ...opts }),

  getHoldingTSignals: (opts?: RequestOptions) =>
    operations.intraday_holding_t_signals<{
      as_of: string;
      gate_mode?: string;
      positions_count: number;
      signals: IntradayStrategySignal[];
      note?: string;
    }>({}, opts),

  getSealRadar: (onlyWatchAndHeld = false, opts?: RequestOptions) =>
    operations.intraday_seal_radar<{
      as_of: string;
      gate_mode: string;
      only_watch_and_held: boolean;
      quality_pool: IntradayStrategySignal[];
      decay_alerts: IntradayOverviewResponse["seal_decay_radar"];
    }>({ only_watch_and_held: onlyWatchAndHeld }, opts),

  getIntradaySignalHistory: (strategyId?: string, days = 20, opts?: RequestOptions) =>
    operations.intraday_signal_history<IntradaySignalHistoryResponse>({ days, strategy_id: strategyId || undefined }, opts),

  // === v5.0 盘中临盘覆写总控条、信号处置、全局黑名单与自定义联盯分组 ===
  getIntradayOverride: (opts?: RequestOptions) =>
    operations.intraday_live_override<import("../types/market").IntradayLiveOverride>({}, opts),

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
    operations.intraday_act_on_intraday_signal({ ...payload, signal_id: signalId }),

  listBlacklist: (opts?: RequestOptions) =>
    operations.intraday_list_intraday_blacklist<{ count: number; items: BlacklistItem[] }>({}, opts),

  addBlacklist: (payload: { symbol: string; name?: string; reason?: string; days?: number }) =>
    operations.intraday_add_intraday_blacklist<{ saved: boolean; item: BlacklistItem }>(payload),

  removeBlacklist: (symbol: string) =>
    requestJson<{ deleted: boolean; symbol: string }>(
      `/api/v1/intraday/blacklist/${encodeURIComponent(symbol)}`,
      { method: "DELETE" }
    ),

  getCompareGroups: (opts?: RequestOptions) =>
    operations.intraday_compare_groups<{ groups: CompareGroupPreset[] }>({}, opts),

  saveCompareGroups: (groups: CompareGroupPreset[]) =>
    operations.intraday_save_intraday_compare_groups<{ saved: boolean; groups: CompareGroupPreset[] }>({ groups }),

  listProposalShadowLogs: (proposalId: string, limit = 120, opts?: RequestOptions) =>
    operations.evolution_list_proposal_shadow_logs<{
      proposal_id: string;
      count: number;
      champion_count: number;
      shadow_count: number;
      items: ShadowLogItem[];
    }>({ proposal_id: proposalId, limit }, opts),

  // === OPT-25 盘前作战图（08:45–09:25） ===
  getPreMarketPlan: (tradeDate?: string, opts?: RequestOptions) =>
    operations.short_term_pre_market_plan<PreMarketPlanResponse>({ trade_date: tradeDate || undefined }, { timeoutMs: 30_000, ...opts }),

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
  ) =>
    operations.options_overview<OptionsOverviewResponse>({
      underlying: params.underlying || undefined,
      cffex_var: params.cffexVar || undefined,
      expiry_month: params.expiryMonth || undefined,
      window_days: params.windowDays,
      focus_broker: params.focusBroker || undefined,
    }, { timeoutMs: 35_000, ...opts }),
};
