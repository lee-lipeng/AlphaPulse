import { useQuery } from "@tanstack/react-query";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { useChartControls } from "./TechnicalPage.shared";

export function useTechnicalQueries(symbol: string, controls: ReturnType<typeof useChartControls>) {
  const { period, adjust, splitView, secondaryPeriod, tapeTab } = controls;
  const techRefresh = useRefreshPolicy("technical");

  const klineQuery = useQuery({
    queryKey: ["kline", symbol, period, adjust, 240],
    queryFn: ({ signal }) => api.getKline(symbol, adjust, 240, false, period, { signal }),
    placeholderData: (prior) => prior?.adjust === adjust ? prior : undefined,
    staleTime: period === "1m" ? 5_000 : 20_000,
    refetchInterval: techRefresh.intervalMs,
  });

  // 主图分时/K线就绪后再并发加载次级辅助分析面板，避免 6 路重请求抢占 HTTP 连接池拖慢切股首帧
  const klineReady = Boolean(
    klineQuery.data?.symbol &&
      (klineQuery.data.symbol.toUpperCase() === symbol ||
        (symbol.length === 6 && klineQuery.data.symbol.toUpperCase().startsWith(`${symbol}.`)))
  );

  const secondaryKlineQuery = useQuery({
    queryKey: ["kline", symbol, secondaryPeriod, adjust, 180],
    queryFn: ({ signal }) => api.getKline(symbol, adjust, 180, false, secondaryPeriod, { signal }),
    enabled: splitView && secondaryPeriod !== period && klineReady,
    placeholderData: (prior) => prior?.adjust === adjust ? prior : undefined,
    staleTime: secondaryPeriod === "1m" ? 5_000 : 25_000,
    refetchInterval: splitView && secondaryPeriod !== period ? techRefresh.intervalMs : false,
  });

  const fundQuery = useQuery({
    queryKey: ["fundamentals", symbol],
    queryFn: ({ signal }) => api.getFundamentals(symbol, { signal }),
    enabled: Boolean(symbol) && klineReady,
    staleTime: 120_000,
    retry: 0,
  });

  const resonanceQuery = useQuery({
    queryKey: ["resonance", symbol],
    queryFn: ({ signal }) => api.getResonance(symbol, { signal }),
    enabled: Boolean(symbol) && klineReady,
    staleTime: 25_000,
    retry: 0,
  });

  const ticksQuery = useQuery({
    queryKey: ["intraday-ticks", symbol],
    queryFn: ({ signal }) => api.getIntradayTicks(symbol, 50, { signal }),
    enabled: Boolean(symbol) && (tapeTab === "ticks" || period === "1m"),
    staleTime: 5_000,
    refetchInterval:
      (tapeTab === "ticks" || period === "1m") && techRefresh.intervalMs
        ? Math.min(8_000, techRefresh.intervalMs)
        : false,
    retry: 0,
  });

  const portfolioQuery = useQuery({
    queryKey: ["portfolio"],
    queryFn: ({ signal }) => api.getPortfolio({ signal }),
    staleTime: 60_000,
    retry: 0,
  });

  return {
    klineQuery, klineReady, secondaryKlineQuery, fundQuery, resonanceQuery, ticksQuery,
    portfolioQuery,
  };
}
