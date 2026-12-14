/**
 * 顶栏全局核心指数实时磁带（MarketTape）：
 * - 与市场全景共享 ["core-indices"] 查询缓存与全局单一 WebSocket 连接；
 * - 接入 TickCell 报价闪烁，跨页面常驻盘面涨跌脉搏。
 */

import { useMemo } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { preferSocketQuote, useMarketSocket } from "../../hooks/useMarketSocket";
import { api } from "../../lib/api";
import { formatPct, formatPrice, trendClass } from "../../lib/format";
import type { QuoteSnapshot } from "../../types/market";
import { TickCell } from "../ui/TickCell";

export const TAPE_SYMBOLS = ["000001.SH", "399001.SZ", "399006.SZ", "000300.SH"] as const;

const TAPE_SHORT_NAMES: Record<string, string> = {
  "000001.SH": "上证",
  "399001.SZ": "深成",
  "399006.SZ": "创业板",
  "000300.SH": "沪深300",
};

export function MarketTape() {
  const navigate = useNavigate();

  const ws = useMarketSocket(TAPE_SYMBOLS);

  const { data: indicesRes } = useQuery({
    queryKey: ["core-indices"],
    queryFn: ({ signal }) => api.getCoreIndices({ signal }),
    staleTime: 30_000,
    // WebSocket 在线推流时无需额外 HTTP 轮询，仅在断开且开盘时兜底拉取
    refetchInterval: (query) => ws.connected && !ws.warning ? false : query.state.data?.is_live ? 25_000 : 60_000,
  });

  const liveTape = useMemo(() => {
    const baseItems = indicesRes?.items || [];
    return TAPE_SYMBOLS.map((sym) => {
      const base = baseItems.find((s) => s.symbol === sym);
      return preferSocketQuote(ws.quotes[sym], base) ?? null;
    }).filter((x): x is QuoteSnapshot => x !== null);
  }, [indicesRes?.items, ws.quotes]);

  return (
    <div className="hidden min-w-0 flex-1 items-center justify-start gap-0.5 overflow-hidden px-1 xl:flex 2xl:justify-center 2xl:gap-1.5">
      {liveTape.map((idx, idxPos) => {
        const cls = trendClass(idx.pct_chg);
        const shortName = TAPE_SHORT_NAMES[idx.symbol] || idx.name;
        // 渐进式响应展示：避免 1440px 桌面视口中部磁带与右侧控制组挤压裁切
        const visibilityCls =
          idxPos === 0
            ? "flex"
            : idxPos === 1
              ? "hidden xl:flex"
              : idxPos === 2
                ? "hidden 2xl:flex"
                : "hidden min-[1720px]:flex";
        return (
          <button
            key={idx.symbol}
            type="button"
            onClick={() => navigate(`/technical/${encodeURIComponent(idx.symbol)}`)}
            className={`${visibilityCls} shrink-0 items-baseline gap-1 rounded-[2px] px-1 py-1 text-xs whitespace-nowrap transition-colors hover:bg-raised 2xl:px-1.5`}
            title={`${idx.name} (${idx.symbol}) · 点击查看 K 线`}
          >
            <span className="text-muted">{shortName}</span>
            <TickCell value={idx.price} className={`num font-medium ${cls}`}>
              {formatPrice(idx.price)}
            </TickCell>
            <span className={`num text-2xs ${cls}`}>{formatPct(idx.pct_chg)}</span>
          </button>
        );
      })}
    </div>
  );
}
