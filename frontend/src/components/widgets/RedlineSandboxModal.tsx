/**
 * 精准「压异动」未来 5 日滚动基数沙盘推演弹窗（RedlineSandboxModal）：
 * - 严格按沪深北交易所官方基准（深证A指 399107 / 创业板综 399102 / 上证A指 000002 / 科创50 000688 / 北证50 899050）测算；
 * - 展示当前 3日/10日/30日偏离、10日内4次异动计数，以及未来 T+0..T+4 剔除过期基数后的精确安全收盘价与临界触发价；
 * - 支持拖动假设基准指数涨跌幅滑块实时重算压异动红线。
 */

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ShieldAlert, X } from "lucide-react";
import { api } from "../../lib/api";
import { formatPct, formatPrice, priceDigitsOf } from "../../lib/format";
import { useOverlayDismiss } from "../../stores/overlayStack";
import { DataState } from "../ui/primitives";

interface RedlineSandboxModalProps {
  symbol: string | null;
  onClose: () => void;
}

export function RedlineSandboxModal({ symbol, onClose }: RedlineSandboxModalProps) {
  const [benchPct, setBenchPct] = useState(0);

  useOverlayDismiss("redline-sandbox-modal", Boolean(symbol), onClose);

  useEffect(() => {
    if (symbol) setBenchPct(0);
  }, [symbol]);

  const query = useQuery({
    queryKey: ["redline-sandbox", symbol, benchPct],
    queryFn: ({ signal }) => api.getRedlineSandbox(symbol!, benchPct, { signal }),
    enabled: Boolean(symbol),
    staleTime: 30_000,
  });

  if (!symbol) return null;
  const data = query.data;
  const digits = priceDigitsOf(symbol);

  return (
    <div
      style={{ zIndex: "var(--z-modal)" }}
      className="fixed inset-0 flex items-center justify-center bg-black/65 p-4 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="压异动未来5日滚动沙盘"
        className="overlay-surface w-full max-w-3xl overflow-hidden border border-line"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-line bg-surface/70 px-4 py-3">
          <div className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-warn" />
            <h3 className="text-sm font-semibold text-fg-strong">
              压异动 5 日滚动基数沙盘 · {data?.name || symbol}{" "}
              <span className="num font-normal text-faint">{symbol}</span>
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-faint hover:bg-raised hover:text-fg-strong"
            aria-label="关闭沙盘"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-3 p-4">
          <DataState
            loading={query.isLoading && !data}
            error={!data ? query.error : null}
            onRetry={() => void query.refetch()}
          >
            {data && (
              <>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <div className="rounded-[var(--radius-xs)] border border-line bg-canvas px-3 py-2">
                    <div className="text-2xs text-faint">官方对标基准</div>
                    <div className="num mt-0.5 text-xs font-semibold text-fg-strong">
                      {data.benchmark}
                      {data.actual_benchmark !== data.benchmark && (
                        <span className="ml-1 text-2xs text-warn">(代理 {data.actual_benchmark})</span>
                      )}
                    </div>
                  </div>
                  <div className="rounded-[var(--radius-xs)] border border-line bg-canvas px-3 py-2">
                    <div className="text-2xs text-faint">10日最大偏离 (红线100%)</div>
                    <div
                      className={`num mt-0.5 text-sm font-semibold ${
                        (data.current_dev_10d_pct || 0) >= 90
                          ? "text-danger"
                          : (data.current_dev_10d_pct || 0) >= 75
                            ? "text-warn"
                            : "text-fg-strong"
                      }`}
                    >
                      {data.current_dev_10d_pct != null ? formatPct(data.current_dev_10d_pct) : "—"}
                    </div>
                  </div>
                  <div className="rounded-[var(--radius-xs)] border border-line bg-canvas px-3 py-2">
                    <div className="text-2xs text-faint">30日最大偏离 (红线200%)</div>
                    <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                      {data.current_dev_30d_pct != null ? formatPct(data.current_dev_30d_pct) : "—"}
                    </div>
                  </div>
                  <div className="rounded-[var(--radius-xs)] border border-line bg-canvas px-3 py-2">
                    <div className="text-2xs text-faint">
                      10日内3日异动次数 (4次触红)
                    </div>
                    <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                      {data.abnormal_3d_count_in_10d ?? 0} 次
                      <span className="ml-1.5 text-2xs font-normal text-muted">
                        (3日 {formatPct(data.current_dev_3d_pct || 0)}/{data.three_day_threshold_pct}%)
                      </span>
                    </div>
                  </div>
                </div>

                {/* 交互式基准指数假设涨跌幅滑块 */}
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-xs)] border border-line bg-surface/50 px-3 py-2 text-xs">
                  <span className="text-muted">
                    假设未来每个交易日基准指数涨跌幅：
                    <strong className="num ml-1 text-accent">
                      {benchPct > 0 ? `+${benchPct.toFixed(1)}%` : `${benchPct.toFixed(1)}%`}
                    </strong>
                  </span>
                  <div className="flex items-center gap-2">
                    <input
                      type="range"
                      min={-3}
                      max={3}
                      step={0.5}
                      value={benchPct}
                      onChange={(e) => setBenchPct(Number(e.target.value))}
                      className="w-36 accent-[var(--color-accent)]"
                    />
                    <button
                      type="button"
                      onClick={() => setBenchPct(0)}
                      className="btn btn-sm text-2xs"
                    >
                      归零
                    </button>
                  </div>
                </div>

                {data.projections.length === 0 ? (
                  <div className="rounded border border-line bg-canvas p-4 text-center text-xs text-muted">
                    {data.message || "暂无足够历史日线推演"}
                  </div>
                ) : (
                  <div className="overflow-x-auto rounded-xs border border-line">
                    <table className="dt">
                      <thead>
                        <tr>
                          <th>推演日</th>
                          <th>10日有效基数日</th>
                          <th className="text-right">10日临界触发价</th>
                          <th className="text-right">30日临界触发价</th>
                          <th className="text-right">压异动安全收盘上限</th>
                          <th className="text-right">距现价安全空间</th>
                          <th>涨停评估</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.projections.map((p) => (
                          <tr key={p.trade_date}>
                            <td className="font-medium text-fg-strong">
                              {p.offset_label}{" "}
                              <span className="num text-2xs text-faint">{p.trade_date.slice(5)}</span>
                            </td>
                            <td className="num text-xs text-muted">
                              {p.binding_base_date_10d.slice(5)} (¥{formatPrice(p.binding_base_close_10d, digits)})
                            </td>
                            <td className="num text-right text-warn">
                              ¥{formatPrice(p.trigger_price_10d, digits)}
                            </td>
                            <td className="num text-right text-muted">
                              {p.trigger_price_30d > 0 ? `¥${formatPrice(p.trigger_price_30d, digits)}` : "—"}
                            </td>
                            <td className="num text-right font-semibold text-fg-strong">
                              ¥{formatPrice(p.safe_max_close, digits)}
                            </td>
                            <td
                              className={`num text-right font-semibold ${
                                p.safe_gain_from_now_pct <= 5
                                  ? "text-danger"
                                  : p.safe_gain_from_now_pct <= 12
                                    ? "text-warn"
                                    : "up"
                              }`}
                            >
                              {formatPct(p.safe_gain_from_now_pct)}
                            </td>
                            <td>
                              {p.would_trigger_on_limit_up ? (
                                <span className="tag border-danger/60 text-2xs text-danger">
                                  <AlertTriangle className="mr-0.5 inline h-3 w-3" />
                                  涨停即触红线
                                </span>
                              ) : (
                                <span className="tag border-ok/50 text-2xs text-ok">安全可板</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            )}
          </DataState>
        </div>
      </div>
    </div>
  );
}
