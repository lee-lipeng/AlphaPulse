/**
 * 多维跨市场历史相似状态窗口检索卡片（P3）：
 * - 基于当前全球 VIX / 美债 10Y 实际利率 / 铜金比代理 × 国内 ERP / MA20 宽度 / 短线情绪联合特征向量；
 * - 检索 DuckDB 历史最相似的 5 个非重叠窗口，并统计真实 20D 后验沪深 300 / 创业板 / 黄金胜率与中位数收益。
 */

import { useQuery } from "@tanstack/react-query";
import { History, RefreshCw } from "lucide-react";
import { api } from "../../lib/api";
import { formatPct, trendClass } from "../../lib/format";
import { Button } from "../ui/primitives";

const ASSET_LABELS: Record<string, string> = {
  hs300: "沪深 300",
  chinext: "创业板指",
  gold_gld: "国际黄金(GLD)",
};

export function MacroAnaloguesCard() {
  const query = useQuery({
    queryKey: ["macro-market-analogues", 5, 20],
    queryFn: ({ signal }) => api.getMacroMarketAnalogues(5, 20, { signal }),
    staleTime: 120_000,
  });

  const data = query.data;

  return (
    <section className="panel overflow-hidden">
      <div className="panel-head flex-wrap gap-2 py-2">
        <div className="flex flex-wrap items-center gap-2">
          <History className="h-3.5 w-3.5 text-accent" />
          <span className="panel-title">多维跨市场历史相似状态检索（全球宏观 × 国内周期 20D 后验统计）</span>
          {data?.active_features && data.active_features.length > 0 && (
            <span className="tag text-2xs text-muted">
              对齐维度：{data.active_features.join(" / ")}
            </span>
          )}
        </div>
        <Button
          size="sm"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
          title="刷新历史相似窗口"
        >
          <RefreshCw className={`h-3 w-3 ${query.isFetching ? "animate-spin text-accent" : ""}`} />
          刷新
        </Button>
      </div>

      <div className="space-y-3 p-3 text-xs">
        {query.isLoading && !data ? (
          <div className="py-5 text-center text-faint">正在对齐 DuckDB 跨市场历史状态向量…</div>
        ) : !data || !data.available ? (
          <div className="rounded-xs border border-line bg-canvas px-3 py-4 text-center text-2xs text-faint">
            {data?.reason || "跨市场历史样本尚未完整覆盖，同步全球宏观与国内指数日线后自动呈现历史相似日后验统计。"}
          </div>
        ) : (
          <>
            {/* 20D 后验大类资产胜率与中位数汇总卡片 */}
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              {Object.entries(data.forward_summary).map(([key, stat]) => (
                <div key={key} className="rounded-xs border border-line bg-canvas px-3 py-2">
                  <div className="flex items-center justify-between text-2xs text-muted">
                    <span className="font-medium text-fg-strong">{ASSET_LABELS[key] || key}</span>
                    <span className="inline-flex items-center gap-1">
                      {stat.samples < 5 && (
                        <span
                          className="rounded-xs border border-warn/50 bg-warn/10 px-1 text-2xs text-warn"
                          title="相似历史样本不足 5 次，统计置信度较低，仅作辅助参考"
                        >
                          低置信度
                        </span>
                      )}
                      <span className="num">样本 {stat.samples} 次</span>
                    </span>
                  </div>
                  <div className="mt-1 flex items-baseline justify-between gap-2">
                    <span className={`num text-base font-semibold ${trendClass(stat.median_ret_pct)}`}>
                      中位 {formatPct(stat.median_ret_pct)}
                    </span>
                    <span className="num text-2xs text-muted">
                      胜率 <strong className={stat.win_rate_pct >= 60 ? "text-up" : stat.win_rate_pct <= 40 ? "text-down" : "text-fg"}>{stat.win_rate_pct.toFixed(0)}%</strong> · 均值 {formatPct(stat.avg_ret_pct)}
                    </span>
                  </div>
                </div>
              ))}
            </div>

            {/* Top 5 历史相似窗口明细表 */}
            <div className="overflow-x-auto rounded-xs border border-line">
              <table className="dt w-full text-2xs">
                <thead>
                  <tr>
                    <th>相似历史日</th>
                    <th className="text-right">向量相似度</th>
                    <th className="text-right">当日 VIX / TIPS</th>
                    <th className="text-right">当日 ERP / 宽度</th>
                    <th className="text-right">后20D 沪深300</th>
                    <th className="text-right">后20D 创业板</th>
                    <th className="text-right">后20D 黄金</th>
                  </tr>
                </thead>
                <tbody>
                  {data.matches.map((m) => (
                    <tr key={m.match_date}>
                      <td className="num font-medium text-fg-strong">{m.match_date}</td>
                      <td className="num text-right font-semibold text-accent">
                        {m.similarity_pct.toFixed(1)}%
                      </td>
                      <td className="num text-right text-muted">
                        {m.snapshot.vix != null ? m.snapshot.vix.toFixed(1) : "—"} /{" "}
                        {m.snapshot.tips_10y != null ? `${m.snapshot.tips_10y.toFixed(2)}%` : "—"}
                      </td>
                      <td className="num text-right text-muted">
                        {m.snapshot.erp_pct != null ? `${m.snapshot.erp_pct.toFixed(2)}%` : "—"} /{" "}
                        {m.snapshot.breadth_ma20 != null ? `${m.snapshot.breadth_ma20.toFixed(0)}%` : "—"}
                      </td>
                      <td className={`num text-right font-medium ${m.forward_returns_20d.hs300 != null ? trendClass(m.forward_returns_20d.hs300) : "text-faint"}`}>
                        {m.forward_returns_20d.hs300 != null ? formatPct(m.forward_returns_20d.hs300) : "—"}
                      </td>
                      <td className={`num text-right font-medium ${m.forward_returns_20d.chinext != null ? trendClass(m.forward_returns_20d.chinext) : "text-faint"}`}>
                        {m.forward_returns_20d.chinext != null ? formatPct(m.forward_returns_20d.chinext) : "—"}
                      </td>
                      <td className={`num text-right font-medium ${m.forward_returns_20d.gold_gld != null ? trendClass(m.forward_returns_20d.gold_gld) : "text-faint"}`}>
                        {m.forward_returns_20d.gold_gld != null ? formatPct(m.forward_returns_20d.gold_gld) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
