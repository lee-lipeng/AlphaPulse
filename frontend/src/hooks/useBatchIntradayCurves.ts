/**
 * 批量获取多只个股 1m 分时曲线的共享 React Query Hook：
 * - 自动去重并按规范顺序稳定 queryKey，避免不同组件重复请求；
 * - 盘中 20s 刷新容忍、盘后/历史日 5 分钟强缓存，切换 Tab 零抖动；
 * - 支持多批（最多 32 只/次）并可选附带上证指数 1m 基准曲线。
 */

import { useMemo } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { useRefreshPolicy } from "./useRefreshPolicy";
import type { BatchIntraday1mItem } from "../types/market";

export function useBatchIntradayCurves(
  symbols: ReadonlyArray<string | undefined | null>,
  options: {
    tradeDate?: string;
    includeIndex?: boolean;
    enabled?: boolean;
    refetchInterval?: number | false;
  } = {}
) {
  const { tradeDate, includeIndex = false, enabled = true, refetchInterval } = options;
  const livePolicy = useRefreshPolicy("anomaly");
  // 盘中自动按策略刷新防止分时缩略图与现价撕裂；历史回放不轮询
  const effectiveInterval =
    refetchInterval !== undefined
      ? refetchInterval
      : tradeDate
        ? false
        : livePolicy.intervalMs;

  const normalized = useMemo(() => {
    const set = new Set<string>();
    for (const raw of symbols) {
      const s = (raw || "").trim().toUpperCase();
      if (s && s.length >= 6) {
        set.add(s);
        if (set.size >= 32) break;
      }
    }
    return Array.from(set).sort();
  }, [symbols]);

  const query = useQuery({
    queryKey: ["batch-intraday-1m", tradeDate || "live", includeIndex ? "idx" : "no-idx", normalized.join(",")],
    queryFn: ({ signal }) =>
      api.getBatchIntraday1m(
        {
          symbols: normalized,
          tradeDate: tradeDate || undefined,
          includeIndex,
        },
        { signal }
      ),
    enabled: enabled && (normalized.length > 0 || includeIndex),
    placeholderData: keepPreviousData,
    staleTime: tradeDate ? 120_000 : 12_000,
    refetchInterval: effectiveInterval,
  });

  const seriesMap: Record<string, BatchIntraday1mItem> = query.data?.series || {};
  const indexCurve = query.data?.index_curve || [];

  return {
    seriesMap,
    indexCurve,
    isLoading: query.isLoading || query.isFetching,
    isFetching: query.isFetching,
    tradeDate: query.data?.trade_date || tradeDate,
    refetch: query.refetch,
  };
}
