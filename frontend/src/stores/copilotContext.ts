import { buildNavGroups } from "../components/layout/navConfig";
import { resultReferences } from "../lib/apiClient";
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
  activeView: string;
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
  activeView: "",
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

export function resolveFrontendPageId(pathname: string): string {
  return useCopilotContext.getState().activeView || (pathname === "/" ? "overview" : pathname.split("/")[1] || "unknown");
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
    view_id: pageId,
    page_label: pageLabel,
  };
  const detectedFocus = routeFocusSymbol.trim();

  const activeQueries = queryClient.getQueryCache().findAll({ type: "active" });
  const activeKeys: string[] = [];
  const refs: { ref: string; updatedAt: number }[] = [];

  for (const q of activeQueries) {
    const ref = q.state.data && typeof q.state.data === "object" && resultReferences.get(q.state.data);
    if (typeof ref === "string") refs.push({ ref, updatedAt: q.state.dataUpdatedAt });
    const key = q.queryKey;
    if (!Array.isArray(key) || key.length === 0) continue;
    const head = String(key[0]);
    if (!activeKeys.includes(head)) activeKeys.push(head);

  }
  // 常驻行情查询可能最早创建，按最近一次成功响应排序，避免刚刷新就被裁掉。
  refs.reverse().sort((a, b) => b.updatedAt - a.updatedAt);
  state.result_refs = [...new Set(refs.map(({ ref }) => ref))].slice(0, 8);
  state.available_views = buildNavGroups(detectedFocus).flatMap(group => group.items)
    .filter(item => item.id !== "technical" || !!detectedFocus).map(item => item.id);

  if (detectedFocus) {
    state.focus_symbol = detectedFocus;
  }
  if (activeKeys.length > 0) {
    state.active_modules = activeKeys.slice(0, 12);
  }
  if (storeState.route === pathname && Object.keys(storeState.extras).length > 0) {
    state.view_extras = storeState.extras;
    state.filters = storeState.extras;
  }

  return { focusSymbol: detectedFocus, pageState: state };
}
