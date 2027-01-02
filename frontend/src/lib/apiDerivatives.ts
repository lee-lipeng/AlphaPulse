import { operations } from "./operations.generated";
import type { AutoSyncStatusResponse, CffexInstitutionsResponse, CommandDeckResponse, CrossLayerResonanceResponse, DeepMarketInsightResponse, HistoryRhymesResponse, KlinePeriod, MacroMarketAnaloguesResponse, OptionChainResponse, StockDerivativesFusionResponse, StockHologramResponse, StockWorkspaceResponse, ThemeLeadersResponse, SectorLinkageCompareResponse, BatchIntraday1mResponse, IntradaySectorRadarResponse, PostMarketReplayResponse, HotRankItem, LhbSeatProfile, LhbBranchStatItem, LhbBranchLabelItem } from "../types/market";
import type { RequestOptions } from "./apiClient";

export const derivativesApi = {

  getOptionChain: (underlying: string, expiryMonth?: string, opts?: RequestOptions) =>
    operations.options_option_chain<OptionChainResponse>({ underlying, expiry_month: expiryMonth || undefined }, { timeoutMs: 25_000, ...opts }),

  getCffexInstitutions: (
    params: { product?: string; tradeDate?: string; windowDays?: number; focusBroker?: string } = {},
    opts?: RequestOptions
  ) =>
    operations.options_cffex_institutions<CffexInstitutionsResponse>({
      product: params.product || undefined,
      trade_date: params.tradeDate || undefined,
      window_days: params.windowDays,
      focus_broker: params.focusBroker || undefined,
    }, { timeoutMs: 25_000, ...opts }),

  getStockDerivativesFusion: (symbol: string, opts?: RequestOptions) =>
    operations.options_stock_derivatives_fusion<StockDerivativesFusionResponse>({ symbol }, { timeoutMs: 25_000, ...opts }),

  syncOptionsData: (backfillDays = 10, products?: string[]) =>
    operations.options_sync_daily_options_data<{
      synced: boolean;
      as_of: string;
      backfill_days: number;
      option_stats_rows: number;
      cffex_position_rows: number;
      option_lhb_rows: number;
      latest_option_date: string | null;
      latest_cffex_date: string | null;
    }>({ backfill_days: backfillDays, products: products ?? null }, { timeoutMs: 60_000 }),

  // === v4.0 高价值聚合与实战新功能接口 ===
  getCommandDeck: (opts?: RequestOptions) =>
    operations.market_command_deck<CommandDeckResponse>({}, opts),

  getCrossLayerResonance: (forceRefresh = false, opts?: RequestOptions) =>
    operations.market_cross_layer_resonance<CrossLayerResonanceResponse>({ force_refresh: forceRefresh }, opts),

  getStockHologram: (
    symbol: string,
    plannedAmountYuan = 50_000,
    opts?: RequestOptions
  ) =>
    operations.market_stock_hologram<StockHologramResponse>({ symbol, planned_amount_yuan: plannedAmountYuan }, opts),

  getMacroMarketAnalogues: (topK = 5, forwardDays = 20, opts?: RequestOptions) =>
    operations.market_macro_market_analogues<MacroMarketAnaloguesResponse>({ top_k: topK, forward_days: forwardDays }, opts),

  getDeepMarketInsight: (
    params?: { trade_date?: string; lookback_days?: number },
    opts?: RequestOptions
  ) =>
    operations.market_deep_market_insight<DeepMarketInsightResponse>({
      trade_date: params?.trade_date || undefined,
      lookback_days: params?.lookback_days || undefined,
    }, opts),

  reconcileSentimentHistory: (force = true, lookbackDays = 45, opts?: RequestOptions) =>
    operations.market_trigger_reconcile_sentiment<{
      purged_corrupt: number;
      reconciled_official: number;
      reconciled_lake: number;
      total_verified: number;
      latest_date: string;
    }>({ force, lookback_days: lookbackDays }, { timeoutMs: 45_000, ...opts }),

  getAutoSyncStatus: (opts?: RequestOptions) =>
    operations.market_auto_sync_status<AutoSyncStatusResponse>({}, opts),

  triggerAutoSyncNow: (force = false, opts?: RequestOptions) =>
    operations.market_trigger_auto_sync_now<AutoSyncStatusResponse>({ force }, { timeoutMs: 60_000, ...opts }),

  getStockWorkspace: (
    symbol: string,
    period: KlinePeriod = "day",
    limit = 240,
    adjust: "qfq" | "hfq" | "none" = "qfq",
    forceRefresh = false,
    opts?: RequestOptions
  ) =>
    operations.market_stock_workspace<StockWorkspaceResponse>({ symbol, period, limit, adjust, force_refresh: forceRefresh }, opts),

  getHistoryRhymes: (
    symbol: string,
    window = 20,
    forwardDays = 10,
    topK = 5,
    opts?: RequestOptions
  ) =>
    operations.market_history_rhymes<HistoryRhymesResponse>({ symbol, window, forward_days: forwardDays, top_k: topK }, opts),

  getThemeLeaders: (
    params: { concept?: string; symbol?: string; limit?: number },
    opts?: RequestOptions
  ) =>
    operations.market_same_theme_leaders<ThemeLeadersResponse>({
      concept: params.concept || undefined,
      symbol: params.symbol || undefined,
      limit: params.limit || undefined,
    }, opts),

  // === 短线情绪周期：板块联动分时对比、资金进攻/退潮雷达与盘后分时复盘 ===
  getSectorLinkageCompare: (
    params: { concept?: string; symbol?: string; tradeDate?: string; includeBars?: boolean },
    opts?: RequestOptions
  ) =>
    operations.intraday_sector_linkage_compare<SectorLinkageCompareResponse>({
      concept: params.concept || undefined,
      symbol: params.symbol || undefined,
      trade_date: params.tradeDate || undefined,
      include_bars: params.includeBars === false ? false : undefined,
    }, { timeoutMs: 25_000, ...opts }),

  getIntradaySectorRadar: (tradeDate?: string, opts?: RequestOptions) =>
    operations.intraday_sector_intraday_radar<IntradaySectorRadarResponse>({ trade_date: tradeDate || undefined }, { timeoutMs: 25_000, ...opts }),

  getSectorMinuteSamples: (tradeDate: string, opts?: RequestOptions) =>
    operations.intraday_sector_minute_samples({ trade_date: tradeDate }, { timeoutMs: 30_000, ...opts }),

  triggerIntradayFrameCapture: () =>
    operations.intraday_trigger_intraday_timeline_capture<{ captured: boolean; trade_date?: string; tick_time?: string; sectors_written?: number }>({}),

  getBatchIntraday1m: (
    params: { symbols: string[]; tradeDate?: string; includeIndex?: boolean },
    opts?: RequestOptions
  ) =>
    operations.intraday_batch_intraday_1m<BatchIntraday1mResponse>({
      symbols: params.symbols.join(","),
      trade_date: params.tradeDate || undefined,
      include_index: params.includeIndex || undefined,
    }, { timeoutMs: 30_000, ...opts }),

  getPostMarketReplay: (
    params: { tradeDate?: string; concept?: string } = {},
    opts?: RequestOptions
  ) =>
    operations.short_term_post_market_replay<PostMarketReplayResponse>({
      trade_date: params.tradeDate || undefined,
      concept: params.concept || undefined,
    }, { timeoutMs: 30_000, ...opts }),

  triggerPostReplayArchive1m: (tradeDate?: string) =>
    operations.short_term_trigger_eod_focus_1m_archive<{
      archive: { trade_date: string; symbols: number; archived_symbols: number; missing_symbols: string[]; bars_written: number };
      genes: { as_of: string; computed: number; written: number };
    }>({ trade_date: tradeDate || undefined }, { timeoutMs: 60_000 }),

  getHotRankSnapshot: (params: { tradeDate?: string; limit?: number } = {}, opts?: RequestOptions) =>
    operations.short_term_hot_rank_snapshot<{ items: HotRankItem[]; surges: HotRankItem[]; count: number }>({ trade_date: params.tradeDate || undefined, limit: params.limit || undefined }, opts),

  getLhbSeatProfiles: (tradeDate?: string, opts?: RequestOptions) =>
    operations.short_term_lhb_seat_profiles<{ trade_date: string; count: number; profiles: LhbSeatProfile[] }>({ trade_date: tradeDate || undefined }, { timeoutMs: 25_000, ...opts }),

  getLhbBranchStats: (limit = 80, opts?: RequestOptions) =>
    operations.short_term_lhb_branch_stats<{ count: number; items: LhbBranchStatItem[] }>({ limit }, opts),

  syncLhbBranchStats: (period: "近一月" | "近三月" | "近六月" | "近一年" = "近一月") =>
    operations.short_term_sync_lhb_branch_stats<{ period: string; synced: number; source: string }>({ period }, { timeoutMs: 35_000 }),

  listLhbBranchLabels: (opts?: RequestOptions) =>
    operations.short_term_list_lhb_branch_labels<{ count: number; items: LhbBranchLabelItem[] }>({}, opts),
};
