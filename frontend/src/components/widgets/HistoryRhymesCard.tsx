/**
 * 本地 DuckDB「历史相似 K 线与未来收益扇形匹配器（HistoryRhymesCard · v4.0）」：
 * - 100% 离线调用本地向量化 NumPy 引擎，检索历史上最相似的 Top-5 真实价量形态；
 * - 直观渲染当前形态 vs 历史均值及 P25–P75 未来 T+1~T+10 演化扇形图，助力客观赔率研判。
 */

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { History, Sparkles } from "lucide-react";
import { useEChart } from "../../hooks/useEChart";
import { api } from "../../lib/api";
import { buildChartTooltip } from "../../lib/echartsRegistry";
import { formatPct, trendClass } from "../../lib/format";
import { Segmented } from "../ui/primitives";

export function HistoryRhymesCard({ symbol }: { symbol: string }) {
  const navigate = useNavigate();
  const [windowDays, setWindowDays] = useState<"15" | "20" | "30">("20");

  const query = useQuery({
    queryKey: ["history-rhymes", symbol, windowDays],
    queryFn: ({ signal }) => api.getHistoryRhymes(symbol, Number(windowDays), 10, 5, { signal }),
    enabled: Boolean(symbol),
    placeholderData: keepPreviousData,
    staleTime: 180_000,
    retry: 0,
  });

  const data = query.data;

  const chartRef = useEChart(
    (tokens) => {
      if (!data?.available || !data.current_path.length || !data.stats.mean_forward_path?.length) {
        return null;
      }
      const curLen = data.current_path.length;
      const fwdLen = data.stats.mean_forward_path.length;
      const anchorVal = data.current_path[curLen - 1] ?? 0;

      const xLabels: string[] = [
        ...data.current_path.map((_, i) => (i === curLen - 1 ? "今日" : `T-${curLen - 1 - i}`)),
        ...data.stats.mean_forward_path.map((_, i) => `T+${i + 1}`),
      ];

      const curSeries: Array<number | null> = [
        ...data.current_path,
        ...Array.from({ length: fwdLen }, () => null),
      ];
      const padPrefix = Array.from({ length: curLen - 1 }, () => null);
      const meanSeries: Array<number | null> = [
        ...padPrefix,
        anchorVal,
        ...data.stats.mean_forward_path.map((v) => Number((anchorVal + v).toFixed(2))),
      ];
      const p75Series: Array<number | null> = [
        ...padPrefix,
        anchorVal,
        ...(data.stats.p75_forward_path || []).map((v) => Number((anchorVal + v).toFixed(2))),
      ];
      const p25Series: Array<number | null> = [
        ...padPrefix,
        anchorVal,
        ...(data.stats.p25_forward_path || []).map((v) => Number((anchorVal + v).toFixed(2))),
      ];

      return {
        animationDuration: 280,
        tooltip: buildChartTooltip({
          valueFormatter: (v: unknown) => (typeof v === "number" ? `${v >= 0 ? "+" : ""}${v.toFixed(2)}%` : "—"),
        }),
        legend: {
          top: 0,
          right: 4,
          itemWidth: 12,
          itemHeight: 6,
          textStyle: { color: tokens.muted, fontSize: 11 },
        },
        grid: { left: 42, right: 12, top: 28, bottom: 22 },
        xAxis: {
          type: "category",
          data: xLabels,
          axisLine: { lineStyle: { color: tokens.line } },
          axisLabel: { color: tokens.faint, fontSize: 10 },
        },
        yAxis: {
          type: "value",
          splitLine: { lineStyle: { color: tokens.line, type: "dashed" } },
          axisLabel: {
            color: tokens.faint,
            fontSize: 10,
            formatter: (v: number) => `${v >= 0 ? "+" : ""}${v}%`,
          },
        },
        series: [
          {
            name: "当前走势",
            type: "line",
            data: curSeries,
            showSymbol: false,
            lineStyle: { color: tokens.accent, width: 2.2 },
            itemStyle: { color: tokens.accent },
          },
          {
            name: "相似均值演化",
            type: "line",
            data: meanSeries,
            showSymbol: false,
            lineStyle: { color: tokens.up, width: 2, type: "dashed" },
            itemStyle: { color: tokens.up },
          },
          {
            name: "75分位上沿",
            type: "line",
            data: p75Series,
            showSymbol: false,
            lineStyle: { color: tokens.ok, width: 1, opacity: 0.65 },
            itemStyle: { color: tokens.ok },
          },
          {
            name: "25分位下沿",
            type: "line",
            data: p25Series,
            showSymbol: false,
            lineStyle: { color: tokens.down, width: 1, opacity: 0.65 },
            itemStyle: { color: tokens.down },
          },
        ],
      };
    },
    [data]
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <History className="h-3.5 w-3.5 text-accent" />
          <span className="text-sm font-semibold text-fg-strong">历史相似走势对比</span>
          <span className="tag text-2xs">本地历史数据</span>
        </div>
        <Segmented<"15" | "20" | "30">
          size="sm"
          ariaLabel="相似形态回看窗口"
          value={windowDays}
          onChange={setWindowDays}
          options={[
            { value: "15", label: "15日" },
            { value: "20", label: "20日" },
            { value: "30", label: "30日" },
          ]}
        />
      </div>

      {query.isLoading && !data ? (
        <div className="space-y-2 py-4">
          <div className="skeleton-block h-10 w-full" />
          <div className="skeleton-block h-44 w-full" />
        </div>
      ) : !data?.available ? (
        <div className="rounded-[var(--radius-sm)] border border-line bg-surface p-3 text-xs leading-relaxed text-muted">
          {data?.message || "本地历史 K 线样本较少，请先在「系统设置 → 数据源与本地数据」同步历史日线。"}
        </div>
      ) : (
        <>
          {/* T+3 / T+5 / T+10 统计卡 */}
          <div className="grid grid-cols-3 gap-2">
            {[
              { label: "T+3 胜率 / 中位", wr: data.stats.win_rate_t3_pct, med: data.stats.median_t3_pct },
              { label: "T+5 胜率 / 中位", wr: data.stats.win_rate_t5_pct, med: data.stats.median_t5_pct },
              { label: "T+10 胜率 / 中位", wr: data.stats.win_rate_t10_pct, med: data.stats.median_t10_pct },
            ].map((item) => (
              <div
                key={item.label}
                className="rounded-[var(--radius-sm)] border border-line bg-surface px-2.5 py-2"
              >
                <div className="text-2xs text-faint">{item.label}</div>
                <div className="num mt-1 flex flex-wrap items-baseline justify-between gap-x-1 gap-y-0.5">
                  <span className="text-sm font-semibold text-fg-strong">
                    {item.wr != null ? `${item.wr.toFixed(0)}%` : "—"}
                  </span>
                  <span className={`text-xs font-medium ${trendClass(item.med)}`}>
                    {item.med != null ? formatPct(item.med) : "—"}
                  </span>
                </div>
              </div>
            ))}
          </div>

          {/* 演化扇形曲线 */}
          <div ref={chartRef} className="h-[196px] w-full" />

          {/* 最相似 Top 5 样本明细 */}
          <div className="space-y-1">
            <div className="flex items-center justify-between text-2xs text-faint">
              <span className="inline-flex items-center gap-1">
                <Sparkles className="h-3 w-3 text-accent" />
                Top {data.matches.length} 相似历史片段
              </span>
              <span className="num">
                已扫描 {data.scanned_symbols ?? 0} 股 · {data.scanned_windows ?? 0} 窗口
              </span>
            </div>
            <div className="divide-y divide-line rounded-[var(--radius-sm)] border border-line bg-canvas">
              {data.matches.map((m, idx) => (
                <button
                  key={`${m.symbol}-${m.start_date}-${idx}`}
                  type="button"
                  onClick={() => navigate(`/technical/${encodeURIComponent(m.symbol)}`)}
                  className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-raised"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate font-medium text-fg-strong">{m.name}</span>
                      {m.same_stock && (
                        <span className="rounded bg-accent-soft px-1 text-2xs text-accent-strong">
                          本股历史
                        </span>
                      )}
                      <span className="num text-2xs text-accent">{m.similarity_pct}% 相似</span>
                    </div>
                    <div className="num text-2xs text-faint">
                      {m.start_date} ~ {m.end_date}
                    </div>
                  </div>
                  <div className="num flex shrink-0 items-center gap-2 text-2xs">
                    <span className={trendClass(m.ret_t3)}>T3 {formatPct(m.ret_t3)}</span>
                    <span className={`font-semibold ${trendClass(m.ret_t5)}`}>
                      T5 {formatPct(m.ret_t5)}
                    </span>
                    <span className={trendClass(m.ret_t10)}>T10 {formatPct(m.ret_t10)}</span>
                  </div>
                </button>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
