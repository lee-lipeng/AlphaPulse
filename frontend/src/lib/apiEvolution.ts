import type { ReviewCalendarResponse, SystemDiagnosticsResponse, TradePlanAdoptResponse, LhbBranchLabelItem } from "../types/market";
import type { DecisionReplayResponse, EvolutionAutonomyLevel, EvolutionOverviewResponse, EvolutionProposalItem, EvolutionSynergyReport, EvolutionTimingGateResponse, LhbBranchDeepProfileResponse, LhbDriftRadarResponse, LhbDynamicSeatProfile, LhbStockForecast, MarketCycleRegimeResponse, PolicyDomainCatalogItem, PolicyVersionItem, RuntimeConfigView } from "../types/evolution";
import type { CotHistoryResponse, GlobalMacroNetworkConfig, GlobalMacroOverviewResponse, GlobalMacroSyncResponse, MacroBlackSwanAlert, MacroICArchivedDetail, MacroICArchivedSummary } from "../types/globalMacro";
import { requestJson, type RequestOptions } from "./apiClient";

export const evolutionApi = {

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

  // =========================================================================
  // v4.0 AI 自进化控制中心与龙虎榜席位动力学接口
  // =========================================================================
  getEvolutionOverview: (opts?: RequestOptions) =>
    requestJson<EvolutionOverviewResponse>("/api/v1/evolution/overview", opts),

  getEvolutionRegime: (persist = false, opts?: RequestOptions) =>
    requestJson<MarketCycleRegimeResponse>(`/api/v1/evolution/regime?persist=${persist}`, opts),

  listPolicyDomains: (regime?: string, opts?: RequestOptions) => {
    const q = regime ? `?regime=${encodeURIComponent(regime)}` : "";
    return requestJson<{ regime: string; autonomy_level: EvolutionAutonomyLevel; items: PolicyDomainCatalogItem[] }>(
      `/api/v1/evolution/policies${q}`,
      opts
    );
  },

  simulatePolicyPatch: (
    domain: string,
    payload: { regime?: string; patch: Record<string, unknown>; days?: number; allow_large_step?: boolean }
  ) =>
    requestJson<Record<string, unknown>>(`/api/v1/evolution/policies/${encodeURIComponent(domain)}/simulate`, {
      method: "POST",
      body: JSON.stringify(payload),
      timeoutMs: 30_000,
    }),

  createEvolutionProposal: (payload: {
    domain: string;
    regime?: string;
    patch: Record<string, unknown>;
    title: string;
    diagnosis_md?: string;
    risk_level?: "low" | "medium" | "high";
    allow_large_step?: boolean;
  }) =>
    requestJson<EvolutionProposalItem>("/api/v1/evolution/proposals", {
      method: "POST",
      body: JSON.stringify(payload),
      timeoutMs: 30_000,
    }),

  decideEvolutionProposal: (
    proposalId: string,
    payload: { decision: "approve" | "start_shadow" | "reject"; feedback?: string; shadow_days?: number }
  ) =>
    requestJson<{ proposal_id: string; status: string; activated_version: unknown; feedback: string }>(
      `/api/v1/evolution/proposals/${encodeURIComponent(proposalId)}/decision`,
      { method: "POST", body: JSON.stringify(payload) }
    ),

  rollbackPolicyDomain: (
    domain: string,
    payload: { regime?: string; target_version_id?: string | null; reason?: string }
  ) =>
    requestJson<Record<string, unknown>>(`/api/v1/evolution/policies/${encodeURIComponent(domain)}/rollback`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listPolicyVersions: (domain?: string, regime?: string, limit = 40, opts?: RequestOptions) => {
    const params = new URLSearchParams({ limit: String(limit) });
    if (domain) params.set("domain", domain);
    if (regime) params.set("regime", regime);
    return requestJson<{ count: number; items: PolicyVersionItem[] }>(
      `/api/v1/evolution/versions?${params.toString()}`,
      opts
    );
  },

  updateEvolutionGovernance: (payload: {
    autonomy_level?: EvolutionAutonomyLevel;
    daily_token_budget?: number;
    current_regime?: string;
  }) =>
    requestJson<{ autonomy_level: EvolutionAutonomyLevel; daily_token_budget: number; current_regime: string }>(
      "/api/v1/evolution/governance",
      { method: "PUT", body: JSON.stringify(payload) }
    ),

  triggerFastEvolutionCycle: () =>
    requestJson<Record<string, unknown>>("/api/v1/evolution/cycles/fast", {
      method: "POST",
      timeoutMs: 45_000,
    }),

  triggerSlowEvolutionCycle: (useLlm = true, force = false) =>
    requestJson<Record<string, unknown>>("/api/v1/evolution/cycles/slow", {
      method: "POST",
      body: JSON.stringify({ use_llm: useLlm, force }),
      timeoutMs: 60_000,
    }),

  listDecisionSignalsReplay: (
    params?: {
      trade_date?: string;
      days?: number;
      source_engine?: string;
      outcome_status?: string;
      root_cause?: string;
      limit?: number;
      auto_sync?: boolean;
    },
    opts?: RequestOptions
  ) => {
    const qs = new URLSearchParams();
    if (params?.trade_date) qs.set("trade_date", params.trade_date);
    if (params?.days != null) qs.set("days", String(params.days));
    if (params?.source_engine) qs.set("source_engine", params.source_engine);
    if (params?.outcome_status) qs.set("outcome_status", params.outcome_status);
    if (params?.root_cause) qs.set("root_cause", params.root_cause);
    if (params?.limit != null) qs.set("limit", String(params.limit));
    if (params?.auto_sync === false) qs.set("auto_sync", "false");
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return requestJson<DecisionReplayResponse>(`/api/v1/evolution/decisions${suffix}`, opts);
  },

  syncDecisionSignalsReplay: (days = 45) =>
    requestJson<{ synced_new: number; backfilled: number; timing_gate: EvolutionTimingGateResponse }>(
      "/api/v1/evolution/decisions/sync",
      {
        method: "POST",
        body: JSON.stringify({ days }),
        timeoutMs: 45_000,
      }
    ),

  getEvolutionTimingGate: (days = 30, opts?: RequestOptions) =>
    requestJson<EvolutionTimingGateResponse>(`/api/v1/evolution/timing-gate?days=${days}`, opts),

  getEvolutionSynergyReport: (days = 45, opts?: RequestOptions) =>
    requestJson<EvolutionSynergyReport>(`/api/v1/evolution/synergy-report?days=${days}`, opts),

  listLhbSeatDynamicsProfiles: (
    params?: { regime?: string; only_drifted?: boolean; keyword?: string; limit?: number },
    opts?: RequestOptions
  ) => {
    const qs = new URLSearchParams();
    if (params?.regime) qs.set("regime", params.regime);
    if (params?.only_drifted) qs.set("only_drifted", "true");
    if (params?.keyword) qs.set("keyword", params.keyword);
    if (params?.limit) qs.set("limit", String(params.limit));
    return requestJson<{ count: number; regime: string; items: LhbDynamicSeatProfile[] }>(
      `/api/v1/evolution/lhb/profiles?${qs.toString()}`,
      opts
    );
  },

  getLhbBranchDeepProfile: (branchName: string, limit = 30, opts?: RequestOptions) =>
    requestJson<LhbBranchDeepProfileResponse>(
      `/api/v1/evolution/lhb/branch?branch_name=${encodeURIComponent(branchName)}&limit=${limit}`,
      opts
    ),

  getStockLhbForecast: (symbol: string, tradeDate?: string, regime?: string, opts?: RequestOptions) => {
    const qs = new URLSearchParams();
    if (tradeDate) qs.set("trade_date", tradeDate);
    if (regime) qs.set("regime", regime);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return requestJson<LhbStockForecast>(
      `/api/v1/evolution/lhb/forecast/${encodeURIComponent(symbol)}${suffix}`,
      opts
    );
  },

  getLhbDriftRadar: (limit = 20, opts?: RequestOptions) =>
    requestJson<LhbDriftRadarResponse>(`/api/v1/evolution/lhb/radar?limit=${limit}`, opts),

  syncRebuildLhbDynamics: (payload?: { trade_date?: string | null; hydrate_history_days?: number }) =>
    requestJson<Record<string, unknown>>("/api/v1/evolution/lhb/sync-rebuild", {
      method: "POST",
      body: JSON.stringify(payload || { hydrate_history_days: 2 }),
      timeoutMs: 90_000,
    }),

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

  getRuntimeConfig: (opts?: RequestOptions) =>
    requestJson<RuntimeConfigView>("/api/v1/system/runtime-config", opts),

  updateRuntimeConfig: (patch: Record<string, unknown>) =>
    requestJson<RuntimeConfigView>("/api/v1/system/runtime-config", {
      method: "PUT",
      body: JSON.stringify(patch),
    }),

  resetRuntimeConfig: () =>
    requestJson<RuntimeConfigView>("/api/v1/system/runtime-config", {
      method: "DELETE",
    }),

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
