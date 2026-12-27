/**
 * 全局 TanStack Query 客户端单例配置：
 * - 默认 30s 新鲜窗口，路由往返优先秒开展示缓存；
 * - 关闭切窗全页重刷（refetchOnWindowFocus: false），由 useRefreshPolicy 交易时段策略与 WebSocket 精确驱动，
 *   消除切换窗口时整页十几个接口并发重复轰炸；
 * - 4xx（含 408 超时）不盲目重试，防止慢接口超时后引发二次并发雪崩。
 */

import { QueryClient } from "@tanstack/react-query";
import { ApiError } from "./api";

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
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
