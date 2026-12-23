/**
 * 同题材四维身位比价浮层（ThemeLeaderModal · v4.0）：
 * - 在个股决策舱点击任意概念胶囊即可秒开：按「涨停前排 / 20cm 弹性先锋 / 容量中军 / 后排跟随」排序；
 * - 清晰标示当前标的在同题材内的绝对身位与龙头涨幅差，直击 A 股“锚定龙一、去弱留强”刚需。
 */

import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Crown, ExternalLink, Eye, Flame, X } from "lucide-react";
import { api } from "../../lib/api";
import { formatAmount, formatPct, formatPrice, priceDigitsOf, trendClass } from "../../lib/format";
import { useFocusTrap, useOverlayDismiss } from "../../stores/overlayStack";
import { useLinkageDrawer } from "../../stores/linkageDrawer";
import { useQuickPeek } from "../../stores/quickPeek";

interface Props {
  open: boolean;
  concept: string;
  focusSymbol: string;
  onClose: () => void;
}

export function ThemeLeaderModal({ open, concept, focusSymbol, onClose }: Props) {
  const navigate = useNavigate();
  const openPeek = useQuickPeek((s) => s.openPeek);
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const [activeConcept, setActiveConcept] = useState(concept);

  useEffect(() => {
    if (open) setActiveConcept(concept);
  }, [open, concept]);

  useOverlayDismiss("theme-leader-modal", open, onClose);
  useFocusTrap(dialogRef, open);

  const query = useQuery({
    queryKey: ["theme-leaders", activeConcept, focusSymbol],
    queryFn: ({ signal }) =>
      api.getThemeLeaders({ concept: activeConcept, symbol: focusSymbol, limit: 20 }, { signal }),
    enabled: open && Boolean(activeConcept || focusSymbol),
    staleTime: 15_000,
  });

  if (!open) return null;

  const data = query.data;
  const items = data?.items || [];
  const peekList = items.map((x) => ({ symbol: x.symbol, name: x.name }));

  return (
    <div
      style={{ zIndex: "var(--z-modal)" }}
      className="fixed inset-0 flex items-center justify-center bg-black/65 p-4 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="同板块个股涨跌对比"
        className="overlay-surface animate-overlay-in flex max-h-[82vh] w-full max-w-3xl flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-3 border-b border-line bg-surface/60 px-4 py-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <Flame className="h-4 w-4 text-accent" />
              <h2 className="text-md font-semibold text-fg-strong">
                同板块个股对比 · {data?.concept || activeConcept || "加载中…"}
              </h2>
              {data && (
                <span className="num tag">
                  上涨占比 {data.up_ratio_pct.toFixed(0)}% · {data.total_peers} 只股票
                </span>
              )}
              {data?.focus_rank && (
                <span className="num rounded-full bg-accent-soft px-2 py-0.5 text-xs font-semibold text-accent-strong">
                  板块排名 第 {data.focus_rank} 名
                </span>
              )}
            </div>
            {data?.related_concepts && data.related_concepts.length > 1 && (
              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                {data.related_concepts.map((c) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => setActiveConcept(c)}
                    className={`rounded-full border px-2 py-0.5 text-2xs transition-colors ${
                      c === (data.concept || activeConcept)
                        ? "border-accent bg-accent-deep font-medium text-accent-strong"
                        : "border-line-strong bg-canvas text-muted hover:border-line-hover hover:text-fg-strong"
                    }`}
                  >
                    {c}
                  </button>
                ))}
              </div>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              onClick={() => {
                const targetConcept = data?.concept || activeConcept;
                onClose();
                openLinkage({ concept: targetConcept, symbol: focusSymbol });
              }}
              className="btn btn-sm border-accent text-accent hover:bg-raised"
              title="打开前排/中军/20cm/低位补涨同步分时叠加与防诱多诊断舱"
            >
              分时联动 & 防诱多
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭身位比价弹窗"
              className="rounded p-1 text-faint hover:bg-raised hover:text-fg-strong"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-auto">
          {query.isLoading ? (
            <div className="space-y-2 p-4">
              <div className="skeleton-block h-8 w-full" />
              <div className="skeleton-block h-8 w-full" />
              <div className="skeleton-block h-8 w-full" />
            </div>
          ) : items.length === 0 ? (
            <div className="p-8 text-center text-sm text-faint">
              暂无该题材成分股实时行情数据，可在收盘后同步概念映射后再查
            </div>
          ) : (
            <table className="dt">
              <thead>
                <tr>
                  <th className="w-12">排名</th>
                  <th>标的</th>
                  <th>板块角色</th>
                  <th className="text-right">现价</th>
                  <th className="text-right">涨跌幅</th>
                  <th className="text-right">落后龙头</th>
                  <th className="text-right">成交额</th>
                  <th className="text-right">换手</th>
                  <th className="text-right">联动</th>
                </tr>
              </thead>
              <tbody>
                {items.map((row) => {
                  const digits = priceDigitsOf(row.symbol);
                  const roleCls =
                    row.role === "涨停前排"
                      ? "border-up/40 bg-up-soft text-up"
                      : row.role === "20cm 弹性先锋"
                        ? "border-accent/50 bg-accent-soft text-accent-strong"
                        : row.role === "容量中军"
                          ? "border-info/40 bg-info/10 text-info"
                          : "border-line-strong bg-surface text-muted";
                  return (
                    <tr
                      key={row.symbol}
                      className={row.is_focus ? "bg-accent-deep/35" : ""}
                    >
                      <td className="num text-muted">
                        {row.rank === 1 ? (
                          <Crown className="inline h-3.5 w-3.5 text-accent" />
                        ) : (
                          `#${row.rank}`
                        )}
                      </td>
                      <td>
                        <button
                          type="button"
                          onClick={() => {
                            onClose();
                            navigate(`/technical/${encodeURIComponent(row.symbol)}`);
                          }}
                          className="text-left hover:text-accent"
                        >
                          <span className="font-medium text-fg-strong">{row.name}</span>
                          {row.is_focus && (
                            <span className="ml-1.5 rounded bg-accent-soft px-1 text-2xs text-accent-strong">
                              当前
                            </span>
                          )}
                          <div className="num text-2xs text-faint">{row.symbol}</div>
                        </button>
                      </td>
                      <td>
                        <span className={`inline-flex rounded border px-1.5 py-0.5 text-2xs font-medium ${roleCls}`}>
                          {row.role}
                        </span>
                      </td>
                      <td className="num text-right text-fg">{formatPrice(row.price, digits)}</td>
                      <td className={`num text-right font-semibold ${trendClass(row.pct_chg)}`}>
                        {formatPct(row.pct_chg)}
                      </td>
                      <td className="num text-right text-xs text-muted">
                        {row.rank === 1 ? "领涨锚" : formatPct(row.gap_to_leader_pct)}
                      </td>
                      <td className="num text-right text-muted">{formatAmount(row.amount)}</td>
                      <td className="num text-right text-muted">
                        {row.turnover_rate != null ? `${row.turnover_rate.toFixed(1)}%` : "—"}
                      </td>
                      <td className="text-right">
                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => openPeek(row.symbol, row.name, peekList)}
                            className="rounded p-1 text-faint hover:bg-surface hover:text-accent"
                            title="速览分时与日 K"
                          >
                            <Eye className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              onClose();
                              navigate(`/technical/${encodeURIComponent(row.symbol)}`);
                            }}
                            className="rounded p-1 text-faint hover:bg-surface hover:text-fg-strong"
                            title="进入个股决策舱"
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
}
