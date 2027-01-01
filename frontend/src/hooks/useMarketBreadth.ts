import { useQuery } from "@tanstack/react-query";
import { create } from "zustand";
import { api } from "../lib/api";

// 同一窗口只展示一种涨跌统计口径，让行情条、首页和助手共用同一份活动查询。
const useBreadthScope = create(() => ({ excludeSt: true }));

function setExcludeStBreadth(excludeSt: boolean) {
  useBreadthScope.setState({ excludeSt });
}

export function useMarketBreadth(intervalMs?: number | false) {
  const excludeStBreadth = useBreadthScope((s) => s.excludeSt);
  const breadthQuery = useQuery({
    queryKey: ["breadth-distribution", excludeStBreadth],
    queryFn: ({ signal }) => api.getBreadthDistribution(false, { signal }, excludeStBreadth),
    // 行情条只订阅缓存，首页负责轮询。切换口径时不要沿用上一份样本。
    staleTime: intervalMs === undefined ? 60_000 : 0,
    refetchInterval: (query) => {
      if (intervalMs === undefined) return false;
      if (query.state.data?.data_status === "unavailable" && query.state.dataUpdateCount < 2) return 5000;
      return intervalMs;
    },
  });
  return { breadthQuery, excludeStBreadth, setExcludeStBreadth };
}
