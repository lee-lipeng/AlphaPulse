import { FileSpreadsheet, X } from "lucide-react";
import { DataState } from "../components/ui/primitives";
import { formatPct, formatPrice, trendClass } from "../lib/format";
import { useEvolutionStudioPageState } from "./EvolutionStudioPage.state";

export function renderShadowLogDialog(state: ReturnType<typeof useEvolutionStudioPageState>) {
  const { navigate, shadowLogProposalId, setShadowLogProposalId, shadowLogsQuery } = state;
  return (
    shadowLogProposalId && (
      <div
        style={{ zIndex: "var(--z-modal)" }}
        className="fixed inset-0 flex items-center justify-center bg-black/65 p-4 backdrop-blur-[1px]"
        onClick={() => setShadowLogProposalId(null)}
      >
        <div
          role="dialog"
          aria-modal="true"
          aria-label="影子赛马逐票对比账本"
          className="overlay-surface flex max-h-[82vh] w-full max-w-4xl flex-col overflow-hidden border border-line"
          onClick={(e) => e.stopPropagation()}
        >
          <div className="flex items-center justify-between border-b border-line bg-surface/70 px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <FileSpreadsheet className="h-4 w-4 text-accent" />
              <h3 className="text-sm font-semibold text-fg-strong">
                Shadow 影子赛马逐票对比账本 · {shadowLogProposalId}
              </h3>
              {shadowLogsQuery.data && (
                <span className="num tag text-2xs">
                  Champion {shadowLogsQuery.data.champion_count} 笔 vs Shadow{" "}
                  {shadowLogsQuery.data.shadow_count} 笔
                </span>
              )}
            </div>
            <button
              type="button"
              onClick={() => setShadowLogProposalId(null)}
              className="rounded p-1 text-faint hover:bg-raised hover:text-fg-strong"
              aria-label="关闭逐票对比账本"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto p-3.5">
            <DataState
              loading={shadowLogsQuery.isLoading && !shadowLogsQuery.data}
              error={shadowLogsQuery.error ? (shadowLogsQuery.error as Error).message : null}
              onRetry={() => void shadowLogsQuery.refetch()}
            >
              {(shadowLogsQuery.data?.items || []).length === 0 ? (
                <div className="py-10 text-center text-xs text-faint">
                  该提案尚未记录到双轨影子赛马逐票触发样本（盘中策略触发后自动落库对比 Champion 与 Shadow 标的）。
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="dt">
                    <thead>
                      <tr>
                        <th>日期</th>
                        <th>轨道</th>
                        <th>策略</th>
                        <th>标的</th>
                        <th className="text-right">触发价</th>
                        <th className="text-right">置信分</th>
                        <th className="text-right">T+1 开盘%</th>
                        <th className="text-right">T+1 最高%</th>
                        <th className="text-right">T+1 收盘%</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(shadowLogsQuery.data?.items || []).map((row) => (
                        <tr
                          key={row.id}
                          onClick={() => {
                            setShadowLogProposalId(null);
                            navigate(`/technical/${encodeURIComponent(row.symbol)}`);
                          }}
                          className="cursor-pointer"
                        >
                          <td className="num text-2xs text-muted">{row.trade_date}</td>
                          <td>
                            <span
                              className={`tag text-2xs ${
                                row.track === "shadow"
                                  ? "border-accent text-accent"
                                  : "border-line text-muted"
                              }`}
                            >
                              {row.track === "shadow" ? "Shadow新参数" : "Champion基线"}
                            </span>
                          </td>
                          <td className="text-2xs text-muted">{row.strategy_id}</td>
                          <td className="whitespace-nowrap">
                            <span className="font-medium text-fg-strong">{row.name}</span>{" "}
                            <span className="num text-2xs text-faint">{row.symbol}</span>
                          </td>
                          <td className="num text-right">{formatPrice(row.trigger_price)}</td>
                          <td className="num text-right text-accent">
                            {row.confidence_score.toFixed(0)}
                          </td>
                          <td className={`num text-right ${trendClass(row.t1_open_ret_pct)}`}>
                            {row.t1_open_ret_pct != null ? formatPct(row.t1_open_ret_pct) : "—"}
                          </td>
                          <td className={`num text-right ${trendClass(row.t1_high_ret_pct)}`}>
                            {row.t1_high_ret_pct != null ? formatPct(row.t1_high_ret_pct) : "—"}
                          </td>
                          <td
                            className={`num text-right font-medium ${trendClass(
                              row.t1_close_ret_pct
                            )}`}
                          >
                            {row.t1_close_ret_pct != null ? formatPct(row.t1_close_ret_pct) : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </DataState>
          </div>
        </div>
      </div>
    )
  );
}
