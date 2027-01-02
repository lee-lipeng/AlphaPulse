/**
 * 全站 React Query 集中键工厂（QueryKeys · v5.0）：
 * 消除跨页面因自定义 key 不一致导致的重复请求与缓存无法共享问题。
 */

export const queryKeys = {
  systemHealth: () => ["system-health"] as const,
  runtimeConfig: () => ["system-runtime-config"] as const,
  coreIndices: () => ["core-indices"] as const,
  watchlist: () => ["watchlist"] as const,
  portfolio: () => ["portfolio"] as const,
  breadthDistribution: (excludeSt: boolean) => ["breadth-distribution", excludeSt] as const,
  macroOverview: () => ["macro-overview"] as const,
  globalMacroOverview: (includePhase2 = true) => ["global-macro-overview", includePhase2] as const,
  intradayOverview: (excludeSt = true) => ["intraday-overview", excludeSt] as const,
  sentimentLadder: (excludeSt = true) => ["sentiment-ladder", excludeSt] as const,
  deepMarketInsight: (tradeDate?: string, lookback = 25) =>
    ["deep-market-insight", tradeDate || "latest", lookback] as const,
  evolutionOverview: () => ["evolution-overview"] as const,
  evolutionSynergy: (days = 45) => ["evolution-synergy-report", days] as const,
  notifyLogs: (limit = 40) => ["notify-logs", limit] as const,
  dataTool: <T extends unknown[]>(...args: T) => ["data-tool", ...args] as const,
  mcpStatus: () => ["mcp-status"] as const,
} as const;
