import type { ReviewCalendarResponse, SystemDiagnosticsResponse, TradePlanAdoptResponse, LhbBranchLabelItem } from "../types/market";
import type { DecisionReplayResponse, EvolutionAutonomyLevel, EvolutionOverviewResponse, EvolutionProposalItem, EvolutionSynergyReport, EvolutionTimingGateResponse, LhbBranchDeepProfileResponse, LhbDriftRadarResponse, LhbDynamicSeatProfile, LhbStockForecast, MarketCycleRegimeResponse, PolicyDomainCatalogItem, PolicyVersionItem, RuntimeConfigView } from "../types/evolution";
import type { CotHistoryResponse, GlobalMacroNetworkConfig, GlobalMacroOverviewResponse, GlobalMacroSyncResponse, MacroBlackSwanAlert, MacroICArchivedDetail, MacroICArchivedSummary } from "../types/globalMacro";
import { requestJson, type RequestOptions } from "./apiClient";
import { operations } from "./operations.generated";
import type { EvolutionAdaptation } from "../types/evolution";

export const evolutionApi = {

  upsertLhbBranchLabel: (payload: {
    branch_keyword: string;
    seat_category: LhbBranchLabelItem["seat_category"];
    seat_label: string;
    note?: string;
  }) =>
    operations.short_term_upsert_lhb_branch_label<LhbBranchLabelItem>(payload),

  deleteLhbBranchLabel: (labelId: number) =>
    requestJson<{ deleted: boolean; id: number }>(
      `/api/v1/short-term/lhb-branches/labels/${labelId}`,
      { method: "DELETE" }
    ),

  // =========================================================================
  // v4.0 AI 自进化控制中心与龙虎榜席位动力学接口
  // =========================================================================
  getEvolutionOverview: (opts?: RequestOptions) =>
    operations.evolution_overview<EvolutionOverviewResponse>({}, opts),

  getEvolutionRegime: (persist = false, opts?: RequestOptions) =>
    operations.evolution_market_cycle_regime<MarketCycleRegimeResponse>({ persist }, opts),

  listPolicyDomains: (regime?: string, opts?: RequestOptions) =>
    operations.evolution_list_policy_domains<{ regime: string; autonomy_level: EvolutionAutonomyLevel; items: PolicyDomainCatalogItem[] }>({ regime: regime || undefined }, opts),

  simulatePolicyPatch: (
    domain: string,
    payload: { regime?: string; patch: Record<string, unknown>; days?: number; allow_large_step?: boolean }
  ) =>
    operations.evolution_simulate_policy_patch({ ...payload, domain }, { timeoutMs: 30_000 }),

  createEvolutionProposal: (payload: {
    domain: string;
    regime?: string;
    patch: Record<string, unknown>;
    title: string;
    diagnosis_md?: string;
    risk_level?: "low" | "medium" | "high";
    allow_large_step?: boolean;
  }) =>
    operations.evolution_create_evolution_proposal<EvolutionProposalItem & { simulation?: Record<string, unknown> }>(payload, { timeoutMs: 30_000 }),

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

  listPolicyVersions: (domain?: string, regime?: string, limit = 40, opts?: RequestOptions) =>
    operations.evolution_list_policy_versions<{ count: number; items: PolicyVersionItem[] }>({ limit, domain: domain || undefined, regime: regime || undefined }, opts),

  updateEvolutionGovernance: (payload: {
    autonomy_level?: EvolutionAutonomyLevel;
    daily_token_budget?: number;
    current_regime?: string;
    adaptation?: Partial<EvolutionAdaptation>;
  }) =>
    requestJson<{ autonomy_level: EvolutionAutonomyLevel; daily_token_budget: number; current_regime: string; adaptation: EvolutionAdaptation }>(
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
  ) =>
    operations.evolution_list_decision_signals_replay<DecisionReplayResponse>({
      trade_date: params?.trade_date || undefined,
      days: params?.days,
      source_engine: params?.source_engine || undefined,
      outcome_status: params?.outcome_status || undefined,
      root_cause: params?.root_cause || undefined,
      limit: params?.limit,
      auto_sync: params?.auto_sync === false ? false : undefined,
    }, opts),

  syncDecisionSignalsReplay: (days = 45) =>
    operations.evolution_sync_and_backfill_decisions<{ synced_new: number; backfilled: number; timing_gate: EvolutionTimingGateResponse }>({ days }, { timeoutMs: 45_000 }),

  getEvolutionTimingGate: (days?: number, opts?: RequestOptions) =>
    operations.evolution_timing_gate<EvolutionTimingGateResponse>({ days }, opts),

  getEvolutionSynergyReport: (days?: number, opts?: RequestOptions) =>
    operations.evolution_synergy_report<EvolutionSynergyReport>({ days }, opts),

  listLhbSeatDynamicsProfiles: (
    params?: { regime?: string; only_drifted?: boolean; keyword?: string; limit?: number },
    opts?: RequestOptions
  ) =>
    operations.evolution_list_lhb_seat_dynamics_profiles<{ count: number; regime: string; items: LhbDynamicSeatProfile[] }>({
      regime: params?.regime || undefined,
      only_drifted: params?.only_drifted || undefined,
      keyword: params?.keyword || undefined,
      limit: params?.limit || undefined,
    }, opts),

  getLhbBranchDeepProfile: (branchName: string, limit = 30, opts?: RequestOptions) =>
    operations.evolution_lhb_branch_deep_profile<LhbBranchDeepProfileResponse>({ branch_name: branchName, limit }, opts),

  getStockLhbForecast: (symbol: string, tradeDate?: string, regime?: string, opts?: RequestOptions) =>
    operations.evolution_stock_lhb_forecast<LhbStockForecast>({ symbol, trade_date: tradeDate || undefined, regime: regime || undefined }, opts),

  getLhbDriftRadar: (limit = 20, opts?: RequestOptions) =>
    operations.evolution_lhb_drift_radar<LhbDriftRadarResponse>({ limit }, opts),

  syncRebuildLhbDynamics: operations.evolution_sync_and_rebuild_lhb_dynamics,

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

  getReviewCalendar: (year?: number, month?: number, opts?: RequestOptions) =>
    operations.research_monthly_review_calendar<ReviewCalendarResponse>({ year: year || undefined, month: month || undefined }, opts),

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
    operations.global_macro_overview<GlobalMacroOverviewResponse>({ include_live_anchors: includeLiveAnchors }, { timeoutMs: 25_000, ...opts }),

  syncGlobalMacro: (
    payload: { scope?: "all" | "domestic" | "overseas"; lookback_years?: number } = {},
    opts?: RequestOptions
  ) =>
    operations.global_macro_sync_global_macro<GlobalMacroSyncResponse>({ scope: payload.scope ?? "all", lookback_years: payload.lookback_years ?? 5 }, { timeoutMs: 60_000, ...opts }),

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
    operations.global_macro_cot_history<CotHistoryResponse>({ market_code: marketCode, limit }, opts),

  listGlobalMacroICReports: (limit = 20, opts?: RequestOptions) =>
    operations.global_macro_list_global_macro_ic_reports<{ count: number; items: MacroICArchivedSummary[] }>({ limit }, opts),

  getGlobalMacroICReport: (reportId: number, opts?: RequestOptions) =>
    operations.global_macro_ic_report<MacroICArchivedDetail>({ report_id: reportId }, opts),

  deleteGlobalMacroICReport: (reportId: number) =>
    requestJson<{ ok: boolean; deleted_id: number }>(
      `/api/v1/global-macro/ic-debate/reports/${reportId}`,
      { method: "DELETE" }
    ),
};
