/**
 * AI Copilot 全局页面实时上下文仓库与 React Query 活跃视图参数采集器。
 *
 * 设计目标：
 * - 自动从当前激活的 React Query 缓存键中提取用户在各页面的实时筛选条件、焦点标的、周期与日期，
 *   无需侵入修改每一个页面；
 * - 同时提供 `useCopilotContext` 供存在纯前端临时态的页面（如选股结果）主动上报当前屏幕摘要，
 *   让 AI 助手与当前页面所见数据保持 100% 同步。
 */

import type { QueryClient } from "@tanstack/react-query";
import { create } from "zustand";

interface CopilotContextState {
  route: string;
  extras: Record<string, unknown>;
  pendingPrompt: string | null;
  isRunning: boolean;
  setPageExtras: (route: string, extras: Record<string, unknown>) => void;
  clearPageExtras: (route?: string) => void;
  requestAsk: (prompt: string) => void;
  consumePendingPrompt: () => string | null;
  setIsRunning: (running: boolean) => void;
}

export const useCopilotContext = create<CopilotContextState>((set, get) => ({
  route: "",
  extras: {},
  pendingPrompt: null,
  isRunning: false,
  setPageExtras: (route, extras) => set({ route, extras }),
  clearPageExtras: (route) =>
    set((state) => {
      if (!route || state.route === route) {
        return { route: "", extras: {} };
      }
      return state;
    }),
  requestAsk: (prompt) => {
    const clean = prompt.trim();
    if (!clean) return;
    set({ pendingPrompt: clean });
  },
  consumePendingPrompt: () => {
    const cur = get().pendingPrompt;
    if (!cur) return null;
    set({ pendingPrompt: null });
    return cur;
  },
  setIsRunning: (isRunning) => set({ isRunning }),
}));

const ROUTE_TO_PAGE_ID: Array<[string, string]> = [
  ["/battle", "intraday"],
  ["/short-term", "sentiment"],
  ["/stock", "technical"],
  ["/markets", "trend"],
  ["/macro", "global"],
  ["/research-ai", "agents"],
  ["/intraday", "intraday"],
  ["/auction", "auction"],
  ["/anomaly", "anomaly"],
  ["/sentiment", "sentiment"],
  ["/trend", "trend"],
  ["/national-etf", "national"],
  ["/options", "options"],
  ["/news", "news"],
  ["/technical", "technical"],
  ["/screener", "screener"],
  ["/agents", "agents"],
  ["/review", "review"],
  ["/notifications", "notifications"],
  ["/settings", "settings"],
];

export function resolveFrontendPageId(pathname: string): string {
  for (const [prefix, pid] of ROUTE_TO_PAGE_ID) {
    if (pathname.startsWith(prefix)) return pid;
  }
  return "overview";
}

/**
 * 采集当前挂载页面的紧凑视图状态（含活跃查询参数与页面主动上报的临时状态），
 * 随每次 AI 提问传给后端，确保 AI 准确知道用户当前看到的页面、标的、日期与筛选条件。
 */
export function collectLivePageState(
  queryClient: QueryClient,
  pathname: string,
  pageLabel: string,
  routeFocusSymbol: string,
  storeState: { route: string; extras: Record<string, unknown> }
): { focusSymbol: string; pageState: Record<string, unknown> } {
  const pageId = resolveFrontendPageId(pathname);
  const state: Record<string, unknown> = {
    route: pathname,
    page_id: pageId,
    page_label: pageLabel,
  };
  let detectedFocus = routeFocusSymbol.trim();

  const activeQueries = queryClient.getQueryCache().findAll({ type: "active" });
  const activeKeys: string[] = [];

  for (const q of activeQueries) {
    const key = q.queryKey;
    if (!Array.isArray(key) || key.length === 0) continue;
    const head = String(key[0]);
    if (!activeKeys.includes(head)) activeKeys.push(head);

    if (head === "kline" && key.length >= 4) {
      if (!detectedFocus && typeof key[1] === "string") detectedFocus = key[1];
      state.period = String(key[2] || "day");
      state.adjust = String(key[3] || "qfq");
    } else if (head === "national-etf" && key.length >= 2) {
      if (typeof key[1] === "string" && key[1]) {
        state.focus_symbol = key[1];
        if (!detectedFocus) detectedFocus = key[1];
      }
      if (key[2] != null) state.window_days = Number(key[2]);
    } else if (head === "options-overview" && key.length >= 2) {
      if (typeof key[1] === "string" && key[1]) {
        state.focus_symbol = key[1];
        if (!detectedFocus) detectedFocus = key[1];
      }
      if (typeof key[2] === "number" || (typeof key[2] === "string" && /^\d+$/.test(key[2]))) {
        state.window_days = Number(key[2]);
      } else if (typeof key[2] === "string" && key[2]) {
        state.cffex_var = key[2];
      }
      if (typeof key[3] === "string" && key[3]) state.cffex_var = key[3];
      if (typeof key[4] === "string" && key[4]) state.focus_broker = key[4];
      else if (typeof key[4] === "number") state.window_days = key[4];
    } else if (head === "left-right" && key.length >= 2 && typeof key[1] === "string") {
      if (!detectedFocus && key[1]) detectedFocus = key[1];
    } else if (head === "news-feed" && key.length >= 4) {
      state.importance = String(key[1] || "ALL");
      state.sentiment = String(key[2] || "ALL");
      state.source = String(key[3] || "ALL");
      if (key.length >= 7) {
        state.category = String(key[4] || "ALL");
        state.hide_noise = Boolean(key[5]);
        if (key[6]) state.keyword = String(key[6]);
      } else if (key[4] && key[4] !== "ALL") {
        state.keyword = String(key[4]);
      }
    } else if (head === "daily-review" && key.length >= 2 && key[1]) {
      state.trade_date = String(key[1]);
    } else if ((head === "intraday-overview" || head === "breadth-distribution") && key.length >= 2) {
      state.exclude_st = Boolean(key[1]);
    }
  }

  if (detectedFocus) {
    state.focus_symbol = detectedFocus;
  }
  if (activeKeys.length > 0) {
    state.active_modules = activeKeys.slice(0, 12);
  }
  if (storeState.route === pathname && Object.keys(storeState.extras).length > 0) {
    state.view_extras = storeState.extras;
  }

  return { focusSymbol: detectedFocus, pageState: state };
}
