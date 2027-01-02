import { useMemo, useState } from "react";
import { useEChart } from "../hooks/useEChart";
import { buildChartTooltip, echarts, getChartTokens, getDynamicChartPalette, type ChartTokens } from "../lib/chartTheme";
import { formatPct, trendClass } from "../lib/format";
import { CANONICAL_1M_HHMM } from "../lib/intradayChart";
import type { OperationResults } from "../lib/operations.generated";
import type { IntradaySentimentPoint, SectorRaceSeries } from "../types/market";

type Supplement = OperationResults["intraday_sector_minute_samples"];
type Timed = { tick_time: string };

function minute(row: Timed) {
  return row.tick_time.slice(0, 5);
}

/** 只裁剪首尾无数据时段。保留竞价和 13:00 原始采样，午休不占宽度。 */
function timeAxis(observed: string[], t: ChartTokens) {
  const ticks = [...new Set(observed)].sort();
  const first = ticks[0];
  const last = ticks[ticks.length - 1];
  const data = [...new Set([...ticks, ...CANONICAL_1M_HHMM.filter((x) => x > first && x < last)])].sort();
  return {
    type: "category",
    data,
    boundaryGap: data.length === 1,
    axisLine: { lineStyle: { color: t.line } },
    axisTick: { show: false },
    axisLabel: {
      color: t.faint, fontSize: 10, fontFamily: t.fontMono, hideOverlap: true,
      showMinLabel: true, showMaxLabel: true,
      interval: (_: number, v: string) => data.length < 12 || v === first || v === last
        || (data.length < 60 ? /[05]$/.test(v) : /:(00|30)$/.test(v)),
    },
  };
}

/** 缺测处留空。仅有一个点或缺口两端孤立的采样也必须可见。 */
function linePoints(ticks: string[], values: Map<string, number>) {
  return {
    connectNulls: false,
    showSymbol: true,
    showAllSymbol: true,
    symbol: "circle",
    // 部分源从 13:01 开始。显式使用时间坐标，不为其他曲线额外插入 13:00 空槽。
    data: ticks.filter((tick) => tick !== "13:00" || values.has(tick)).map((tick, i, slots) => {
      const value = values.get(tick);
      if (value == null || !Number.isFinite(value)) return [tick, null];
      const isolated = !values.has(slots[i - 1]) && !values.has(slots[i + 1]);
      return { value: [tick, value], symbolSize: isolated ? 7 : values.size < 8 ? 4 : 0 };
    }),
  };
}

function EmptyTimeline({ children }: { children: string }) {
  return <div className="flex h-[270px] items-center justify-center text-xs text-muted">{children}</div>;
}

export function SectorRaceChart({
  series, supplemental, loading, onPickSector,
}: {
  series: SectorRaceSeries[];
  supplemental?: Supplement["sectors"];
  loading: boolean;
  onPickSector: (theme: string) => void;
}) {
  const rows = useMemo(() => {
    const extra = new Map(supplemental?.map((row) => [row.theme, row]));
    return series.map((s) => {
      const supplement = s.points.length < 2 ? extra.get(s.theme) : undefined;
      const sample = supplement?.source === "members" ? supplement.symbols : [];
      const points = supplement?.points ?? s.points;
      const values = new Map(points.map((pt) => [minute(pt), pt.avg_pct]));
      const suffix = sample.length ? ` · ${sample.length}只样本` : supplement ? " · 指数" : values.size === 1 ? " · 快照" : "";
      return { ...s, values, sample, legend: `${s.side === "attack" ? "▲" : "▼"} ${s.theme}${suffix}` };
    }).filter((row) => row.values.size > 0);
  }, [series, supplemental]);
  const hasTrend = rows.some((r) => r.values.size > 1);
  const hasSample = rows.some((r) => r.sample.length > 0);
  const [hidden, setHidden] = useState<string[]>([]);
  const tokens = getChartTokens();
  const palette = getDynamicChartPalette(tokens);
  const attackColors = [tokens.up, tokens.accent, palette.ma10, palette.ma20, palette.ma60];
  const retreatColors = [tokens.down, palette.ma30, tokens.muted];
  let attackIndex = 0;
  let retreatIndex = 0;
  const lines = rows.map((row) => ({
    ...row,
    color: row.side === "attack"
      ? attackColors[attackIndex++ % attackColors.length]
      : retreatColors[retreatIndex++ % retreatColors.length],
  }));
  const visible = lines.filter((row) => !hidden.includes(row.theme));
  // 排行换组后，旧的隐藏选项不能让新的整张图空白。
  const displayed = visible.length ? visible : lines;
  const domRef = useEChart((t) => {
    if (!rows.length) return null;
    const xAxis = timeAxis(rows.flatMap((s) => [...s.values.keys()]), t);
    return {
      animation: false,
      tooltip: buildChartTooltip({
        confine: true,
        formatter: (items: Array<{ axisValue: string; seriesName: string; marker: string; value: [string, number] }>) => {
          const visible = items.filter((x) => Number.isFinite(x.value[1])).sort((x, y) => y.value[1] - x.value[1]);
          return visible.length ? [
            visible[0].axisValue,
            ...visible.map((x) => `${x.marker} ${echarts.format.encodeHTML(x.seriesName)}　<b>${formatPct(x.value[1])}</b>`),
          ].join("<br/>") : "";
        },
      }),
      grid: { left: 51, right: 25, top: 12, bottom: 25 },
      xAxis,
      yAxis: {
        type: "value", scale: true,
        axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono, formatter: (v: number) => `${v.toFixed(1)}%` },
        splitLine: { lineStyle: { color: palette.gridLine } },
      },
      series: displayed.map(({ legend, side, color, values }) => ({
        name: legend, type: "line", ...linePoints(xAxis.data, values),
        lineStyle: { color, width: side === "attack" ? 2 : 1.6, type: side === "attack" ? "solid" : "dashed" },
        itemStyle: { color },
      })),
    };
  }, [rows, hidden]);

  return (
    <div className="min-w-0 space-y-1.5">
      {rows.length > 0 && (
        <div role="group" aria-label="板块分时图例" className="flex flex-wrap gap-x-3 gap-y-1 px-2">
          {lines.map((row) => {
            const shown = displayed.includes(row);
            return (
              <button
                key={row.theme} type="button" aria-pressed={shown}
                disabled={shown && displayed.length === 1}
                title={shown ? (displayed.length === 1 ? "至少保留一个板块" : "隐藏此曲线") : "显示此曲线"}
                className="inline-flex min-h-5 min-w-0 items-center gap-1 text-2xs leading-5 text-muted hover:text-fg-strong aria-[pressed=false]:opacity-50"
                onClick={() => setHidden(lines
                  .filter((other) => other === row ? shown : !displayed.includes(other))
                  .map((other) => other.theme))}
              >
                <span
                  aria-hidden="true"
                  className="w-4 shrink-0 border-t-2"
                  style={{ borderColor: row.color, borderStyle: row.side === "attack" ? "solid" : "dashed" }}
                />
                <span className={shown ? "" : "line-through"}>{row.legend}</span>
              </button>
            );
          })}
        </div>
      )}
      {rows.length ? <div ref={domRef} role="img" aria-label="板块分时涨跌幅" className="h-[244px] w-full" />
        : <EmptyTimeline>{loading ? "正在读取同日分时…" : "当前交易日暂无板块分时，等待行情采样。"}</EmptyTimeline>}
      {!hasTrend && rows.length > 0 && (
        <p className="px-2 text-xs text-muted">{loading ? "正在读取同日分时…" : "当前只有板块快照，至少两个不同分钟的采样才能形成走势。"}</p>
      )}
      {hasSample && (
        <p className="px-2 text-2xs text-muted">标注“样本”的曲线为成交活跃成分股的等权涨跌幅，悬停下方板块可查看样本。下方数值为板块快照。</p>
      )}
      {rows.length > 0 && <div className="flex flex-wrap items-center gap-1.5 px-2 pb-1">
        <span className="text-2xs text-faint">联动查看</span>
        {rows.map((s) => (
          <button
            key={s.theme} type="button" title={s.sample.join("、") || s.legend}
            onClick={() => onPickSector(s.theme)}
            className="rounded border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-fg hover:border-accent hover:text-accent"
          >
            {s.theme} <span className={`num ${trendClass(s.latest_pct)}`}>{formatPct(s.latest_pct)}</span>
          </button>
        ))}
      </div>}
    </div>
  );
}

export function IntradaySentimentMicroChart({
  points, breadth, loading,
}: {
  points: IntradaySentimentPoint[];
  breadth?: Supplement["breadth"];
  loading: boolean;
}) {
  const domRef = useEChart((t) => {
    if (!points.length && !breadth?.length) return null;
    const palette = getDynamicChartPalette(t);
    const xAxis = timeAxis((breadth || points).map(minute), t);
    const samples = new Map(breadth?.map((p) => [minute(p), p]));
    const observed = new Map(points.map((p) => [minute(p), p]));
    const line = (name: string, color: string, values: Map<string, number>, right = false, dashed = false) => ({
      name, type: "line", yAxisIndex: Number(right), itemStyle: { color },
      lineStyle: { color, width: 1.9, type: dashed ? "dashed" : "solid" },
      ...linePoints(xAxis.data, values),
    });
    const label = { color: t.faint, fontSize: 10, fontFamily: t.fontMono };
    return {
      animation: false,
      tooltip: buildChartTooltip({
        confine: true,
        formatter: (items: Array<{ axisValue: string }>) => {
          const tick = items[0]?.axisValue;
          const sample = samples.get(tick);
          if (sample) return `${tick} · ${sample.count} 只成分样本<br/>红盘率 ${sample.up_ratio}%<br/>涨幅中位数 ${formatPct(sample.median_pct)}`;
          const pt = observed.get(tick);
          if (breadth || !pt) return "";
          return [
            `${tick}　${echarts.format.encodeHTML(pt.stage)}`,
            `情绪分 <b>${pt.score}</b> · 红盘比 ${pt.up_ratio}%`,
            `涨停 ${pt.limit_up_count} · 炸板 ${pt.broken_count} · 跌停 ${pt.limit_down_count}`,
            `炸板率 ${pt.broken_rate}% · 大幅回撤 ${pt.big_drawdown_count} 家`,
          ].join("<br/>");
        },
      }),
      legend: { top: 0, itemHeight: 12, itemWidth: 16, textStyle: { color: t.muted, fontSize: 11, lineHeight: 16 } },
      grid: { left: 43, right: 49, top: 32, bottom: 25 },
      xAxis,
      yAxis: [
        { type: "value", min: 0, max: 100, axisLabel: { ...label, formatter: breadth ? "{value}%" : "{value}" },
          splitLine: { lineStyle: { color: palette.gridLine } } },
        { type: "value", scale: true, ...(breadth ? {} : { min: 0, max: 100 }),
          axisLabel: { ...label, formatter: "{value}%" }, splitLine: { show: false } },
      ],
      series: breadth ? [
        line("样本红盘率", t.accent, new Map(breadth.map((p) => [minute(p), p.up_ratio]))),
        line("样本涨幅中位数（右轴）", t.up, new Map(breadth.map((p) => [minute(p), p.median_pct])), true),
      ] : [
        line("情绪温度", t.accent, new Map(points.map((p) => [minute(p), p.score]))),
        line("炸板率", t.down, new Map(points.map((p) => [minute(p), p.broken_rate])), true, true),
        line("全市场红盘比", t.up, new Map(points.map((p) => [minute(p), p.up_ratio])), true),
      ],
    };
  }, [points, breadth]);
  const last = points.at(-1);
  return (
    <div className="space-y-2">
      {last || breadth?.length ? <div ref={domRef} role="img" aria-label="盘中情绪分时走势" className="h-[270px] w-full" />
        : <EmptyTimeline>{loading ? "正在读取同日分时…" : "当日暂无情绪采样，交易时段将自动记录。"}</EmptyTimeline>}
      {breadth?.length ? (
        <p className="px-2 text-xs text-muted">图中为所列板块中去重后的 {breadth[0].count} 只成分股样本，仅供对照。</p>
      ) : points.length === 1 && (
        <p className="px-2 text-xs text-muted">{loading ? "正在读取同日分时…" : "当前只有一次情绪实采，暂无连续走势。"}</p>
      )}
      {last && <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-2 pb-1 text-xs text-muted">
        <span>全市场实采 {minute(last)}</span>
        <span className="text-fg-strong">{last.stage} · {last.score} 分</span>
        <span>炸板率 {last.broken_rate}%</span><span>红盘比 {last.up_ratio}%</span>
        <span>涨停 {last.limit_up_count} 家</span><span>跌停 {last.limit_down_count} 家</span>
      </div>}
    </div>
  );
}
