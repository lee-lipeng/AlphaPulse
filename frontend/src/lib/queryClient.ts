/**
 * 全局 TanStack Query 客户端单例配置：
 * - 默认 20s 新鲜窗口，路由往返优先秒开展示缓存并在后台静默校验；
 * - 标签页处于后台时暂停定时轮询（refetchIntervalInBackground: false），节省网络与数据源消耗。
 */

import { QueryClient } from "@tanstack/react-query";

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 20_000,
      gcTime: 5 * 60_000,
      retry: 1,
      refetchOnWindowFocus: true,
      refetchIntervalInBackground: false,
    },
    mutations: {
      retry: 0,
    },
  },
});
