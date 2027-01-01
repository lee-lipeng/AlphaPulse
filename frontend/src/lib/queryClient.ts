/**
 * 全局 TanStack Query 客户端单例配置：
 * - 默认 30s 新鲜窗口，路由往返优先秒开展示缓存；
 * - 关闭切窗全页重刷（refetchOnWindowFocus: false），由 useRefreshPolicy 交易时段策略与 WebSocket 精确驱动，
 *   消除切换窗口时整页十几个接口并发重复轰炸；
 * - 4xx（含 408 超时）不盲目重试，防止慢接口超时后引发二次并发雪崩。
 */

import { QueryClient, replaceEqualDeep } from "@tanstack/react-query";
import { ApiError, clearCompletedReads, resultReferences } from "./apiClient";

/** 缓存可能复用旧对象或合并出新对象。页面引用必须对应本次响应，不能沿用旧授权。 */
function shareQueryData(previous: unknown, incoming: unknown) {
  const shared = replaceEqualDeep(previous, incoming);
  if (!shared || typeof shared !== "object" || shared === incoming) return shared;
  const ref = incoming && typeof incoming === "object" ? resultReferences.get(incoming) : undefined;
  if (ref) resultReferences.set(shared, ref);
  else if (resultReferences.has(shared)) return incoming;
  return shared;
}

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      structuralSharing: shareQueryData,
      staleTime: 30_000,
      gcTime: 10 * 60_000,
      retry: (failureCount, error) => {
        if (failureCount >= 1) return false;
        if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
          return false;
        }
        return true;
      },
      refetchOnWindowFocus: false,
      refetchIntervalInBackground: false,
    },
    mutations: {
      retry: 0,
    },
  },
});

/** 自选写入成功后先取消旧读取。首次加载没有缓存时，单独失效会复用写入前的请求。 */
export async function refreshWatchlistAfterWrite(client: QueryClient) {
  const scope = { queryKey: ["watchlist"] };
  await client.cancelQueries(scope);
  return client.invalidateQueries(scope);
}

let refreshing: { route: string; task: Promise<void> } | undefined;

/** 工具栏和快捷键共享当前页面的一轮读取。慢请求未完成时重复刷新不会取消请求或重发快查询。 */
export function refreshActivePage() {
  const route = location.pathname + location.search;
  if (refreshing?.route === route) return refreshing.task;
  clearCompletedReads();
  const task = queryClient.invalidateQueries(
    { type: "active", refetchType: "active" },
    { cancelRefetch: false }
  ).finally(() => {
    if (refreshing?.task === task) refreshing = undefined;
  });
  refreshing = { route, task };
  window.dispatchEvent(new CustomEvent("alphapulse:refresh"));
  return task;
}
