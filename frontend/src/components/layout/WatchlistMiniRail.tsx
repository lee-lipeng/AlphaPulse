/**
 * 全局可收起「自选与持仓盯盘窄边栏（WatchlistMiniRail · UX-03）」：
 * - 宽度 240px，支持在任意页面常驻盯盘自选股与本地模拟持仓的实时红绿跳动与止损距离；
 * - 接入全局单连接 WebSocket 与 TickCell 跳动闪烁，点击条目秒切完整 K 线或速览浮窗。
 */

import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Eye, ShieldAlert, X } from "lucide-react";
import { useMarketSocket } from "../../hooks/useMarketSocket";
import { api } from "../../lib/api";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../../lib/format";
import { useQuickPeek } from "../../stores/quickPeek";
import { Segmented, TickCell } from "../ui/primitives";

interface Props {
  open: boolean;
  onClose: () => void;
}

export function WatchlistMiniRail({ open, onClose }: Props) {
  const navigate = useNavigate();
  const openPeek = useQuickPeek((s) => s.openPeek);
  const [tab, setTab] = useState<"watch" | "portfolio">("watch");

  const watchQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: ({ signal }) => api.getWatchlist({ signal }),
    enabled: open,
    staleTime: 25_000,
  });

  const pfQuery = useQuery({
    queryKey: ["portfolio"],
    queryFn: ({ signal }) => api.getPortfolio({ signal }),
    enabled: open,
    staleTime: 25_000,
  });

  const watchItems = watchQuery.data?.items || [];
  const positions = pfQuery.data?.positions || [];

  const subSyms = useMemo(() => {
    if (!open) return [];
    const set = new Set<string>();
    watchItems.forEach((w) => set.add(w.symbol));
    positions.forEach((p) => set.add(p.symbol));
    return Array.from(set);
  }, [open, watchItems, positions]);

  const ws = useMarketSocket(subSyms);

  if (!open) return null;

  const peekWatchList = watchItems.map((w) => ({ symbol: w.symbol, name: w.name }));
  const peekPfList = positions.map((p) => ({ symbol: p.symbol, name: p.name }));

  return (
    <aside
      aria-label="自选与持仓盯盘窄边栏"
      className="flex h-full w-[240px] shrink-0 flex-col border-l border-line bg-panel"
    >
      <div className="flex items-center justify-between gap-1.5 border-b border-line px-2.5 py-2">
        <Segmented<"watch" | "portfolio">
          size="sm"
          ariaLabel="盯盘窄栏切换"
          value={tab}
          onChange={setTab}
          options={[
            { value: "watch", label: `自选 (${watchItems.length})` },
            { value: "portfolio", label: `持仓 (${positions.length})` },
          ]}
        />
        <button
          type="button"
          onClick={onClose}
          className="rounded p-1 text-faint hover:bg-raised hover:text-fg-strong"
          title="收起盯盘窄栏"
          aria-label="收起盯盘窄栏"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto divide-y divide-line">
        {tab === "watch" ? (
          watchItems.length === 0 ? (
            <div className="px-3 py-8 text-center text-xs text-faint">
              暂无自选股，可在全景页或个股页添加
            </div>
          ) : (
            watchItems.map((w) => {
              const q = ws.quotes[w.symbol] || w.quote;
              const digits = priceDigitsOf(w.symbol);
              const pctCls = trendClass(q?.pct_chg);
              const hitAlert =
                q &&
                ((w.alert_above != null && q.price >= w.alert_above) ||
                  (w.alert_below != null && q.price <= w.alert_below));
              return (
                <div
                  key={w.id}
                  onClick={() => navigate(`/technical/${encodeURIComponent(w.symbol)}`)}
                  className="group flex cursor-pointer items-center justify-between gap-2 px-2.5 py-2 transition-colors hover:bg-raised"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1">
                      <span className="truncate text-xs font-medium text-fg-strong">
                        {w.name || w.symbol}
                      </span>
                      {hitAlert && (
                        <ShieldAlert
                          className="h-3 w-3 shrink-0 text-warn"
                          aria-label="触发预警价"
                        />
                      )}
                    </div>
                    <div className="num text-2xs text-faint">{w.symbol}</div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <div className="text-right">
                      <TickCell
                        value={q?.price}
                        className={`num block text-xs font-semibold ${pctCls}`}
                      >
                        {q ? formatPrice(q.price, digits) : "—"}
                      </TickCell>
                      <span className={`num block text-2xs ${pctCls}`}>
                        {q ? formatPct(q.pct_chg) : "—"}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        openPeek(w.symbol, w.name, peekWatchList);
                      }}
                      className="rounded p-1 text-faint opacity-0 transition-opacity hover:bg-canvas hover:text-accent group-hover:opacity-100"
                      title="速览分时与日K"
                    >
                      <Eye className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              );
            })
          )
        ) : positions.length === 0 ? (
          <div className="px-3 py-8 text-center text-xs text-faint">
            暂无模拟持仓，可在全景页或定仓工具录入
          </div>
        ) : (
          positions.map((pos) => {
            const q = ws.quotes[pos.symbol];
            const px = q?.price ?? pos.market_price;
            const pnlPct =
              pos.avg_cost > 0 ? ((px - pos.avg_cost) / pos.avg_cost) * 100 : pos.unrealized_pnl_pct;
            const digits = priceDigitsOf(pos.symbol);
            const distStop =
              pos.stop_loss != null && px > 0
                ? ((px - pos.stop_loss) / px) * 100
                : null;
            const stopDanger = distStop !== null && distStop <= 2.0;

            return (
              <div
                key={pos.symbol}
                onClick={() => navigate(`/technical/${encodeURIComponent(pos.symbol)}`)}
                className="group cursor-pointer px-2.5 py-2 transition-colors hover:bg-raised"
              >
                <div className="flex items-center justify-between gap-1.5">
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-xs font-medium text-fg-strong">
                      {pos.name || pos.symbol}
                    </div>
                    <div className="num text-2xs text-faint">
                      成本 {formatPrice(pos.avg_cost, digits)} · {pos.weight_pct.toFixed(0)}%仓
                    </div>
                  </div>
                  <div className="flex items-center gap-1">
                    <div className="text-right">
                      <TickCell
                        value={px}
                        className={`num block text-xs font-semibold ${trendClass(q?.pct_chg ?? pnlPct)}`}
                      >
                        {formatPrice(px, digits)}
                      </TickCell>
                      <span className={`num block text-2xs font-medium ${trendClass(pnlPct)}`}>
                        盈 {formatPct(pnlPct)}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        openPeek(pos.symbol, pos.name, peekPfList);
                      }}
                      className="rounded p-1 text-faint opacity-0 transition-opacity hover:bg-canvas hover:text-accent group-hover:opacity-100"
                      title="速览分时与日K"
                    >
                      <Eye className="h-3 w-3" />
                    </button>
                  </div>
                </div>
                {distStop !== null && (
                  <div
                    className={`num mt-1 flex items-center justify-between text-2xs ${
                      stopDanger ? "font-medium text-danger" : "text-faint"
                    }`}
                  >
                    <span>止损 {formatPrice(pos.stop_loss, digits)}</span>
                    <span>
                      {distStop <= 0 ? "⚠ 已破止损" : `距止损 +${distStop.toFixed(1)}%`}
                    </span>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}
