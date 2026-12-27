/**
 * 实时行情 WebSocket 订阅 Hooks（基于全局单连接 marketSocket store）：
 * - useMarketSocket(symbols)：按引用计数登记关注标的，返回连接状态与订阅标的子集行情；
 *   注意：useShallow 仅执行一层浅比较，因此连接元信息与 quotes 字典分别独立执行一层浅比较，确保 React 19 useSyncExternalStore getSnapshot 引用稳定；
 * - useQuote(symbol)：细粒度选择器，仅当目标标的行情变化时触发当前组件重渲染；
 * - useMarketConnection()：顶栏轻量读取全局连接状态、时段与数据源告警。
 */

import { isOlderQuote, quoteTime } from "../lib/quoteTime";
import { useEffect, useMemo } from "react";
import { useShallow } from "zustand/react/shallow";
import { retainSymbols, useMarketSocketStore } from "../stores/marketSocket";
import type { QuoteSnapshot } from "../types/market";

export function useQuotesSubscription(symbols: readonly string[]) {
  const symbolsKey = useMemo(
    () =>
      Array.from(new Set(symbols.filter(Boolean)))
        .sort()
        .join(","),
    [symbols]
  );

  useEffect(() => {
    if (!symbolsKey) return;
    return retainSymbols(symbolsKey.split(","));
  }, [symbolsKey]);
}

export function useQuote(symbol: string | undefined): QuoteSnapshot | undefined {
  const list = useMemo(() => (symbol ? [symbol] : []), [symbol]);
  useQuotesSubscription(list);
  return useMarketSocketStore((s) => (symbol ? s.quotes[symbol] : undefined));
}

export function useMarketConnection() {
  return useMarketSocketStore(
    useShallow((s) => ({
      connected: s.connected,
      source: s.source,
      session: s.session,
      isLive: s.isLive,
      warning: s.warning,
    }))
  );
}

/** 丢弃较旧的推送，并优先融合含真实五档盘口（bids/asks）的快照，避免无盘口源覆盖五档。 */
export function preferSocketQuote(socket?: QuoteSnapshot, rest?: QuoteSnapshot | null) {
  if (!socket) return rest ?? undefined;
  if (!rest) return socket;
  if (socket.symbol !== rest.symbol) return rest;
  const primary = isOlderQuote(socket, rest) ? rest : socket;
  const secondary = primary === rest ? socket : rest;
  const primaryHasOb = (primary.bids?.length ?? 0) > 0 || (primary.asks?.length ?? 0) > 0;
  const secondaryHasOb = (secondary.bids?.length ?? 0) > 0 || (secondary.asks?.length ?? 0) > 0;
  if (!primaryHasOb && secondaryHasOb && Math.abs(quoteTime(primary) - quoteTime(secondary)) <= 30_000) {
    return {
      ...primary,
      bids: secondary.bids,
      asks: secondary.asks,
      committee_ratio: primary.committee_ratio ?? secondary.committee_ratio,
      outer_vol: primary.outer_vol ?? secondary.outer_vol,
      inner_vol: primary.inner_vol ?? secondary.inner_vol,
    };
  }
  return primary;
}

export function useMarketSocket(symbols: readonly string[]) {
  useQuotesSubscription(symbols);
  const conn = useMarketConnection();
  const quotes = useMarketSocketStore(
    useShallow((s) => {
      const picked: Record<string, QuoteSnapshot> = {};
      for (const sym of symbols) {
        const q = s.quotes[sym];
        if (q) picked[sym] = q;
      }
      return picked;
    })
  );

  return useMemo(
    () => ({
      ...conn,
      quotes,
    }),
    [conn, quotes]
  );
}
