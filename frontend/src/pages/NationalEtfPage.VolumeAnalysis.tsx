/**
 * 宽基 ETF 当日成交量与过去 20 日平均成交量实时对比及爆量排行模块：
 * - 支持盘中按已开盘时长折算全天成交量（与过去 20 个交易日日均量严格对齐）及实际已成交量双视角；
 * - 默认按爆量倍数降序排行，支持 18 只单品明细与按跟踪指数合并切换；
 * - 接入 WebSocket 实时行情，盘中自动更新成交量、爆量倍数与可视化对比柱图。
 */

import { useMemo } from "react";
import { Flame } from "lucide-react";
import {
  MicroBar,
  Panel,
  Segmented,
  SortableTh,
  interactiveRowProps,
} from "../components/ui/primitives";
import { useEChart } from "../hooks/useEChart";
import { buildChartTooltip, getDynamicChartPalette } from "../lib/chartTheme";
import { formatAmount, formatPct, formatVolumeShares, trendClass } from "../lib/format";
import {
  classifyVolumeSurge,
  tooltipBounds,
  type VolumeChartMode,
  type VolumeMetricMode,
  type VolumeViewMode,
  type useNationalEtfPageState,
} from "./NationalEtfPage.state";

interface ChartBarRow {
  key: string;
  label: string;
  fullName: string;
  symbol: string;
  volume: number;
  projectedVolume: number;
  avgVolume20d: number;
  ratio: number;
  actualRatio: number;
  surgeRatio: number;
  amount: number;
  pctChg: number;
  surgeLevel: string;
  signal: string;
}

function surgeLevelStyle(ratio: number): { color?: string; borderColor?: string } {
  if (ratio >= 2.5) return { color: "var(--color-danger)", borderColor: "var(--color-danger)" };
  if (ratio >= 1.8) return { color: "var(--color-warn)", borderColor: "var(--color-warn)" };
  if (ratio >= 1.3) return { color: "var(--color-up)", borderColor: "var(--color-up)" };
  if (ratio > 0 && ratio < 0.75) {
    return { color: "var(--color-down)", borderColor: "var(--color-down)" };
  }
  return {};
}

function surgeRatioTextClass(ratio: number): string {
  if (ratio >= 2.5) return "text-danger font-semibold";
  if (ratio >= 1.8) return "text-warn font-semibold";
  if (ratio >= 1.3) return "text-up font-semibold";
  if (ratio > 0 && ratio < 0.75) return "text-down";
  return "text-fg";
}

function EtfVolumeSurgeChart({
  rows,
  chartMode,
  useActualMetric,
  isIntradayProjected,
}: {
  rows: ChartBarRow[];
  chartMode: VolumeChartMode;
  useActualMetric: boolean;
  isIntradayProjected: boolean;
}) {
  const displayRows = useMemo(
    () => rows.slice(0, chartMode === "ratio" ? 10 : 8).reverse(),
    [rows, chartMode]
  );

  const domRef = useEChart(
    (t) => {
      if (displayRows.length === 0) return null;
      const dyn = getDynamicChartPalette(t);

      if (chartMode === "compare") {
        const currentSeriesName =
          isIntradayProjected && !useActualMetric ? "折算全天成交量(亿份)" : "当日实际成交量(亿份)";
        return {
          backgroundColor: "transparent",
          tooltip: buildChartTooltip({
            ...tooltipBounds,
            axisPointer: { type: "shadow" },
            formatter: (params: unknown) => {
              const list = Array.isArray(params) ? params : [];
              const idx = list[0]?.dataIndex ?? 0;
              const row = displayRows[idx];
              if (!row) return "";
              const deltaPct = (row.ratio - 1) * 100;
              return [
                `<div style="font-weight:600;margin-bottom:4px;color:${t.fgStrong}">${row.fullName}</div>`,
                `<div style="color:${t.fg}">当日实际量：<b>${formatVolumeShares(row.volume)}</b></div>`,
                isIntradayProjected
                  ? `<div style="color:${t.accent}">折算全天量：<b>${formatVolumeShares(row.projectedVolume)}</b></div>`
                  : "",
                `<div style="color:${t.muted}">过去20日均量：<b>${formatVolumeShares(row.avgVolume20d)}</b></div>`,
                `<div style="color:${row.ratio >= 1.3 ? t.up : row.ratio < 0.75 ? t.down : t.fg}">对比倍数：<b>${row.ratio.toFixed(2)}x</b> (${deltaPct >= 0 ? "+" : ""}${deltaPct.toFixed(1)}%)</div>`,
                `<div style="color:${t.muted}">当日成交额：${formatAmount(row.amount)} · 涨跌 ${formatPct(row.pctChg)}</div>`,
              ]
                .filter(Boolean)
                .join("");
            },
          }),
          legend: {
            top: 0,
            left: "center",
            textStyle: { color: t.muted, fontSize: 10 },
            itemWidth: 10,
            itemHeight: 8,
          },
          grid: { left: 96, right: 38, top: 30, bottom: 24 },
          xAxis: {
            type: "value",
            name: "亿份",
            nameGap: 4,
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
            splitLine: { lineStyle: { color: dyn.gridLine } },
          },
          yAxis: {
            type: "category",
            data: displayRows.map((r) => r.label),
            axisLine: { lineStyle: { color: t.line } },
            axisTick: { show: false },
            axisLabel: { color: t.fg, fontSize: 10 },
          },
          series: [
            {
              name: currentSeriesName,
              type: "bar",
              barMaxWidth: 9,
              itemStyle: { color: t.accent, borderRadius: [0, 2, 2, 0] },
              data: displayRows.map((r) =>
                Number(((useActualMetric ? r.volume : r.projectedVolume) / 1e8).toFixed(2))
              ),
            },
            {
              name: "过去20日均量(亿份)",
              type: "bar",
              barMaxWidth: 9,
              itemStyle: { color: t.faint, opacity: 0.55, borderRadius: [0, 2, 2, 0] },
              data: displayRows.map((r) => Number((r.avgVolume20d / 1e8).toFixed(2))),
            },
          ],
        };
      }

      const maxRatio = Math.max(2.0, ...displayRows.map((r) => r.ratio));
      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip({
          ...tooltipBounds,
          axisPointer: { type: "shadow" },
          formatter: (params: unknown) => {
            const list = Array.isArray(params) ? params : [];
            const idx = list[0]?.dataIndex ?? 0;
            const row = displayRows[idx];
            if (!row) return "";
            const deltaPct = (row.ratio - 1) * 100;
            return [
              `<div style="font-weight:600;margin-bottom:4px;color:${t.fgStrong}">${row.fullName}</div>`,
              `<div style="color:${row.ratio >= 1.8 ? t.warn : row.ratio >= 1.3 ? t.up : t.fg}">爆量倍数：<b>${row.ratio.toFixed(2)}x</b> (${deltaPct >= 0 ? "+" : ""}${deltaPct.toFixed(1)}%) · ${row.surgeLevel}</div>`,
              isIntradayProjected
                ? `<div style="color:${t.muted}">已成交实值比：${row.actualRatio.toFixed(2)}x · 折算全天比：${row.surgeRatio.toFixed(2)}x</div>`
                : "",
              `<div style="color:${t.fg}">当日量 / 20日均：${formatVolumeShares(row.volume)} / ${formatVolumeShares(row.avgVolume20d)}</div>`,
              isIntradayProjected
                ? `<div style="color:${t.accent}">折算全天预估量：${formatVolumeShares(row.projectedVolume)}</div>`
                : "",
              `<div style="color:${t.muted}">成交额：${formatAmount(row.amount)} · 涨跌 ${formatPct(row.pctChg)} (${row.signal})</div>`,
            ]
              .filter(Boolean)
              .join("");
          },
        }),
        grid: { left: 96, right: 44, top: 18, bottom: 24 },
        xAxis: {
          type: "value",
          min: 0,
          max: Number((maxRatio * 1.12).toFixed(2)),
          axisLabel: {
            color: t.faint,
            fontSize: 10,
            fontFamily: t.fontMono,
            formatter: (v: number) => `${v.toFixed(1)}x`,
          },
          splitLine: { lineStyle: { color: dyn.gridLine } },
        },
        yAxis: {
          type: "category",
          data: displayRows.map((r) => r.label),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.fg, fontSize: 10 },
        },
        series: [
          {
            name: useActualMetric ? "已成交/20日均" : "爆量倍数",
            type: "bar",
            barMaxWidth: 14,
            label: {
              show: true,
              position: "right",
              color: t.fg,
              fontSize: 10,
              fontFamily: t.fontMono,
              formatter: (p: { value?: number }) =>
                typeof p.value === "number" ? `${p.value.toFixed(2)}x` : "",
            },
            data: displayRows.map((r) => ({
              value: r.ratio,
              itemStyle: {
                borderRadius: [0, 3, 3, 0],
                color:
                  r.ratio >= 2.5
                    ? t.danger
                    : r.ratio >= 1.8
                      ? t.warn
                      : r.ratio >= 1.3
                        ? t.up
                        : r.ratio > 0 && r.ratio < 0.75
                          ? t.down
                          : t.accent,
                opacity: r.ratio >= 1.3 ? 0.88 : 0.65,
              },
            })),
            markLine: {
              silent: true,
              symbol: "none",
              label: {
                color: t.faint,
                fontSize: 9,
                fontFamily: t.fontMono,
                formatter: "{b}",
              },
              data: [
                {
                  name: "1.0x均量",
                  xAxis: 1.0,
                  lineStyle: { color: t.muted, type: "dashed", width: 1 },
                },
                ...(maxRatio >= 1.6
                  ? [
                      {
                        name: "1.8x爆量",
                        xAxis: 1.8,
                        lineStyle: { color: t.warn, type: "dashed", width: 1 },
                      },
                    ]
                  : []),
              ],
            },
          },
        ],
      };
    },
    [displayRows, chartMode, useActualMetric, isIntradayProjected]
  );

  return <div ref={domRef} className="h-[285px] w-full" />;
}

export function VolumeAnalysisSection({
  state,
}: {
  state: NonNullable<ReturnType<typeof useNationalEtfPageState>>;
}) {
  const {
    focusSymbol,
    setFocusSymbol,
    setChartMode,
    showSingleEtf,
    liveVolumeAnalysis: va,
    volumeViewMode,
    setVolumeViewMode,
    volumeMetricMode,
    setVolumeMetricMode,
    volumeChartMode,
    setVolumeChartMode,
    useActualMetric,
    volumeSort,
    indexVolumeSort,
    anchorWs,
  } = state;

  const maxItemRatio = useMemo(
    () =>
      Math.max(
        2,
        ...(va?.items || []).map((r) =>
          useActualMetric ? r.volume_ratio_actual_20d : r.volume_surge_ratio_20d
        )
      ),
    [va?.items, useActualMetric]
  );

  const maxIndexRatio = useMemo(
    () =>
      Math.max(
        2,
        ...(va?.by_index || []).map((r) =>
          useActualMetric ? r.volume_ratio_actual_20d : r.volume_surge_ratio_20d
        )
      ),
    [va?.by_index, useActualMetric]
  );

  const chartRows = useMemo<ChartBarRow[]>(() => {
    if (!va) return [];
    if (volumeViewMode === "by_index") {
      return [...va.by_index]
        .sort((a, b) => {
          const ra = useActualMetric ? a.volume_ratio_actual_20d : a.volume_surge_ratio_20d;
          const rb = useActualMetric ? b.volume_ratio_actual_20d : b.volume_surge_ratio_20d;
          return rb - ra || b.volume - a.volume;
        })
        .map((r) => {
          const activeRatio = useActualMetric
            ? r.volume_ratio_actual_20d
            : r.volume_surge_ratio_20d;
          const { surgeLevel, volumePriceSignal } = classifyVolumeSurge(
            activeRatio,
            r.avg_pct_chg,
            r.volume > 0 && r.avg_volume_20d > 0
          );
          return {
            key: r.index_name,
            label: r.index_name,
            fullName: `${r.index_name} (${r.etf_count}只宽基合并)`,
            symbol: r.lead_symbol,
            volume: r.volume,
            projectedVolume: r.projected_volume,
            avgVolume20d: r.avg_volume_20d,
            ratio: activeRatio,
            actualRatio: r.volume_ratio_actual_20d,
            surgeRatio: r.volume_surge_ratio_20d,
            amount: r.amount,
            pctChg: r.avg_pct_chg,
            surgeLevel,
            signal: volumePriceSignal,
          };
        });
    }
    return [...va.items]
      .sort((a, b) => {
        const ra = useActualMetric ? a.volume_ratio_actual_20d : a.volume_surge_ratio_20d;
        const rb = useActualMetric ? b.volume_ratio_actual_20d : b.volume_surge_ratio_20d;
        return rb - ra || b.volume - a.volume;
      })
      .map((r) => {
        const activeRatio = useActualMetric
          ? r.volume_ratio_actual_20d
          : r.volume_surge_ratio_20d;
        const { surgeLevel, volumePriceSignal } = classifyVolumeSurge(
          activeRatio,
          r.pct_chg,
          r.volume > 0 && r.avg_volume_20d > 0
        );
        return {
          key: r.symbol,
          label: r.name.replace(/ETF$/, "").slice(0, 8),
          fullName: `${r.name} (${r.symbol})`,
          symbol: r.symbol,
          volume: r.volume,
          projectedVolume: r.projected_volume,
          avgVolume20d: r.avg_volume_20d,
          ratio: activeRatio,
          actualRatio: r.volume_ratio_actual_20d,
          surgeRatio: r.volume_surge_ratio_20d,
          amount: r.amount,
          pctChg: r.pct_chg,
          surgeLevel,
          signal: volumePriceSignal,
        };
      });
  }, [va, volumeViewMode, useActualMetric]);

  const activeCounts = useMemo(() => {
    let extreme = 0;
    let significant = 0;
    let expand = 0;
    let shrink = 0;
    for (const row of chartRows) {
      if (row.ratio >= 2.5) extreme += 1;
      if (row.ratio >= 1.8) significant += 1;
      if (row.ratio >= 1.3) expand += 1;
      else if (row.ratio > 0 && row.ratio < 0.75) shrink += 1;
    }
    return { extreme, significant, expand, shrink };
  }, [chartRows]);

  if (!va || va.items.length === 0) return null;

  const vSum = va.summary;
  const overallRatio = useActualMetric
    ? vSum.overall_volume_ratio_actual_20d
    : vSum.overall_volume_surge_ratio_20d;
  const overallDeltaPct =
    vSum.total_avg_volume_20d > 0 && vSum.total_volume > 0 ? (overallRatio - 1) * 100 : 0;

  const topRow = chartRows[0];
  const progressMeta = va.is_intraday_projected
    ? `盘中折算 ${va.elapsed_minutes}/${va.total_minutes}m (${va.intraday_progress_pct.toFixed(0)}%)`
    : "收盘全天口径";

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <Panel
        fill
        className="min-h-[380px] min-w-0 xl:col-span-7 xl:max-h-[470px]"
        title={
          <span className="inline-flex items-center gap-1.5">
            <Flame className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
            <span>宽基 ETF 当日成交量与过去 20 日均量爆量排行</span>
          </span>
        }
        meta={`行情日 ${va.as_of} · ${progressMeta}${
          anchorWs.connected && anchorWs.isLive ? " · 实时推送" : ""
        }`}
        actions={
          <div className="flex flex-wrap items-center gap-1.5">
            {va.is_intraday_projected && (
              <Segmented<VolumeMetricMode>
                size="sm"
                ariaLabel="盘中爆量计算口径"
                value={volumeMetricMode}
                onChange={setVolumeMetricMode}
                options={[
                  { value: "projected", label: "折算全天" },
                  { value: "actual", label: "实际已成交" },
                ]}
              />
            )}
            <Segmented<VolumeViewMode>
              size="sm"
              ariaLabel="成交量对比汇总维度"
              value={volumeViewMode}
              onChange={setVolumeViewMode}
              options={[
                { value: "items", label: "18只单品" },
                { value: "by_index", label: "按指数合并" },
              ]}
            />
          </div>
        }
      >
        <div className="overflow-x-auto">
          {volumeViewMode === "by_index" ? (
            <table className="dt">
              <thead>
                <tr>
                  <th className="px-1.5">跟踪指数</th>
                  <SortableTh
                    label="涨跌"
                    field="pct_chg"
                    activeKey={indexVolumeSort.sortKey}
                    direction={indexVolumeSort.sortDir}
                    onToggle={indexVolumeSort.toggleSort}
                    className="px-1"
                  />
                  <SortableTh
                    label={useActualMetric ? "当日量" : "当日/折算"}
                    field="volume"
                    activeKey={indexVolumeSort.sortKey}
                    direction={indexVolumeSort.sortDir}
                    onToggle={indexVolumeSort.toggleSort}
                    className="px-1"
                  />
                  <SortableTh
                    label="20日均量"
                    field="avg_volume"
                    activeKey={indexVolumeSort.sortKey}
                    direction={indexVolumeSort.sortDir}
                    onToggle={indexVolumeSort.toggleSort}
                    className="px-1"
                  />
                  <SortableTh
                    label={useActualMetric ? "实值比" : "爆量倍数"}
                    field="surge_ratio"
                    activeKey={indexVolumeSort.sortKey}
                    direction={indexVolumeSort.sortDir}
                    onToggle={indexVolumeSort.toggleSort}
                    className="px-1"
                    title="当日成交量（盘中按已开盘时长折算全天）÷ 过去 20 个交易日日均成交量，默认降序排列"
                  />
                  <SortableTh
                    label="成交额"
                    field="amount"
                    activeKey={indexVolumeSort.sortKey}
                    direction={indexVolumeSort.sortDir}
                    onToggle={indexVolumeSort.toggleSort}
                    className="px-1"
                  />
                  <th className="px-1.5">量能定性</th>
                </tr>
              </thead>
              <tbody>
                {indexVolumeSort.sortedRows.map((row, idx) => {
                  const ratio = useActualMetric
                    ? row.volume_ratio_actual_20d
                    : row.volume_surge_ratio_20d;
                  const deltaPct =
                    row.avg_volume_20d > 0 && row.volume > 0 ? (ratio - 1) * 100 : 0;
                  const { surgeLevel, volumePriceSignal } = classifyVolumeSurge(
                    ratio,
                    row.avg_pct_chg,
                    row.volume > 0 && row.avg_volume_20d > 0
                  );
                  const amtSharePct =
                    vSum.total_amount > 0 ? (row.amount / vSum.total_amount) * 100 : 0;
                  return (
                    <tr
                      key={row.index_name}
                      {...interactiveRowProps(() => {
                        if (row.lead_symbol) setFocusSymbol(row.lead_symbol);
                        setChartMode("index");
                      })}
                      className="cursor-pointer"
                    >
                      <td className="px-1.5 py-1.5 whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span
                            className={`num inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-xs text-2xs ${
                              idx < 3
                                ? "bg-accent/20 font-semibold text-accent"
                                : "bg-raised text-faint"
                            }`}
                          >
                            {idx + 1}
                          </span>
                          <span className="font-medium text-fg-strong">{row.index_name}</span>
                          <span className="text-2xs text-faint">({row.etf_count}只)</span>
                        </div>
                        <div className="mt-0.5 pl-5.5 text-2xs text-faint">
                          领放 {row.lead_name.replace(/ETF$/, "")}
                        </div>
                      </td>
                      <td
                        className={`num px-1 whitespace-nowrap text-right ${trendClass(
                          row.avg_pct_chg
                        )}`}
                      >
                        {formatPct(row.avg_pct_chg)}
                      </td>
                      <td className="num px-1 whitespace-nowrap text-right text-fg">
                        <div>{formatVolumeShares(row.volume)}</div>
                        {va.is_intraday_projected && !useActualMetric && (
                          <div className="text-2xs text-faint">
                            折 {formatVolumeShares(row.projected_volume)}
                          </div>
                        )}
                      </td>
                      <td className="num px-1 whitespace-nowrap text-right text-muted">
                        <div>{formatVolumeShares(row.avg_volume_20d)}</div>
                        <div className="text-2xs text-faint">
                          {row.avg_amount_20d != null && row.avg_amount_20d > 0
                            ? `均额 ${formatAmount(row.avg_amount_20d)}`
                            : "20日均"}
                        </div>
                      </td>
                      <td
                        className={`num px-1 whitespace-nowrap text-right ${surgeRatioTextClass(
                          ratio
                        )}`}
                        title={`实际已成交 ${row.volume_ratio_actual_20d.toFixed(2)}x · 折算全天 ${row.volume_surge_ratio_20d.toFixed(2)}x`}
                      >
                        <MicroBar
                          value={ratio}
                          max={maxIndexRatio}
                          tone={ratio >= 1.3 ? "up" : ratio < 0.75 ? "down" : "accent"}
                        >
                          {ratio > 0 ? `${ratio.toFixed(2)}x` : "—"}
                        </MicroBar>
                        <div className="text-2xs text-faint">
                          {row.volume > 0 && row.avg_volume_20d > 0
                            ? `${deltaPct >= 0 ? "+" : ""}${deltaPct.toFixed(0)}%`
                            : "—"}
                        </div>
                      </td>
                      <td className="num px-1 whitespace-nowrap text-right text-fg">
                        <div>{formatAmount(row.amount)}</div>
                        <div className="text-2xs text-faint">
                          {row.amount_surge_ratio_20d != null && row.amount_surge_ratio_20d > 0
                            ? `额比 ${row.amount_surge_ratio_20d.toFixed(2)}x`
                            : `占 ${amtSharePct.toFixed(1)}%`}
                        </div>
                      </td>
                      <td
                        className="px-1.5 whitespace-nowrap"
                        title={`当前口径 ${ratio.toFixed(2)}x（折算全天 ${row.volume_surge_ratio_20d.toFixed(2)}x）`}
                      >
                        <span className="tag text-2xs" style={surgeLevelStyle(ratio)}>
                          {surgeLevel}
                        </span>
                        <div className="mt-0.5 text-2xs text-faint">{volumePriceSignal}</div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          ) : (
            <table className="dt">
              <thead>
                <tr>
                  <th className="px-1.5">宽基 ETF</th>
                  <SortableTh
                    label="现价/涨跌"
                    field="pct_chg"
                    activeKey={volumeSort.sortKey}
                    direction={volumeSort.sortDir}
                    onToggle={volumeSort.toggleSort}
                    className="px-1"
                  />
                  <SortableTh
                    label={useActualMetric ? "当日量" : "当日/折算"}
                    field="volume"
                    activeKey={volumeSort.sortKey}
                    direction={volumeSort.sortDir}
                    onToggle={volumeSort.toggleSort}
                    className="px-1"
                    title="当日实时累计成交量（盘中附按已开盘时长折算的全天预估成交量）"
                  />
                  <SortableTh
                    label="20日均量"
                    field="avg_volume"
                    activeKey={volumeSort.sortKey}
                    direction={volumeSort.sortDir}
                    onToggle={volumeSort.toggleSort}
                    className="px-1"
                    title="严格剔除今日后的最近 20 个交易日日均成交量"
                  />
                  <SortableTh
                    label={useActualMetric ? "实值比" : "爆量倍数"}
                    field="surge_ratio"
                    activeKey={volumeSort.sortKey}
                    direction={volumeSort.sortDir}
                    onToggle={volumeSort.toggleSort}
                    className="px-1"
                    title="爆量倍数 = 当日折算全天成交量 ÷ 过去 20 日平均成交量（收盘后即当日实际量 ÷ 20 日均量），默认按爆量从大到小排序"
                  />
                  <SortableTh
                    label="成交额"
                    field="amount"
                    activeKey={volumeSort.sortKey}
                    direction={volumeSort.sortDir}
                    onToggle={volumeSort.toggleSort}
                    className="px-1"
                  />
                  <th className="px-1.5">量能定性</th>
                </tr>
              </thead>
              <tbody>
                {volumeSort.sortedRows.map((row, idx) => {
                  const selected = row.symbol === focusSymbol;
                  const ratio = useActualMetric
                    ? row.volume_ratio_actual_20d
                    : row.volume_surge_ratio_20d;
                  const deltaPct =
                    row.avg_volume_20d > 0 && row.volume > 0 ? (ratio - 1) * 100 : 0;
                  const { surgeLevel, volumePriceSignal } = classifyVolumeSurge(
                    ratio,
                    row.pct_chg,
                    row.volume > 0 && row.avg_volume_20d > 0
                  );
                  const amtSharePct =
                    vSum.total_amount > 0 ? (row.amount / vSum.total_amount) * 100 : 0;
                  return (
                    <tr
                      key={row.symbol}
                      {...interactiveRowProps(() => showSingleEtf(row.symbol))}
                      className={`cursor-pointer ${selected ? "bg-raised" : ""}`}
                    >
                      <td className="px-1.5 py-1.5 whitespace-nowrap">
                        <div className="flex items-center gap-1">
                          <span
                            className={`num inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-xs text-2xs ${
                              idx < 3
                                ? "bg-accent/20 font-semibold text-accent"
                                : "bg-raised text-faint"
                            }`}
                          >
                            {idx + 1}
                          </span>
                          <span className="font-medium text-fg-strong">{row.name}</span>
                          {row.national_core && (
                            <span
                              className="tag px-1 text-2xs text-accent"
                              title="国家队核心护盘锚"
                            >
                              锚
                            </span>
                          )}
                        </div>
                        <div className="mt-0.5 flex items-center gap-1 pl-5 text-2xs text-faint">
                          <span className="num">{row.symbol}</span>
                          <span>·</span>
                          <span>{row.index_name}</span>
                        </div>
                      </td>
                      <td
                        className={`num px-1 whitespace-nowrap text-right ${trendClass(
                          row.pct_chg
                        )}`}
                      >
                        <div>{row.price.toFixed(3)}</div>
                        <div className="text-2xs">{formatPct(row.pct_chg)}</div>
                      </td>
                      <td className="num px-1 whitespace-nowrap text-right text-fg">
                        <div>{formatVolumeShares(row.volume)}</div>
                        {va.is_intraday_projected && !useActualMetric && (
                          <div className="text-2xs text-faint">
                            折 {formatVolumeShares(row.projected_volume)}
                          </div>
                        )}
                      </td>
                      <td
                        className="num px-1 whitespace-nowrap text-right text-muted"
                        title={`统计样本：过去 ${row.volume_baseline_days} 个交易日日均成交量`}
                      >
                        <div>{formatVolumeShares(row.avg_volume_20d)}</div>
                        <div className="text-2xs text-faint">
                          {row.avg_amount_20d != null && row.avg_amount_20d > 0
                            ? `均额 ${formatAmount(row.avg_amount_20d)}`
                            : `近${row.volume_baseline_days}日均`}
                        </div>
                      </td>
                      <td
                        className={`num px-1 whitespace-nowrap text-right ${surgeRatioTextClass(
                          ratio
                        )}`}
                        title={`实际已成交 ${row.volume_ratio_actual_20d.toFixed(2)}x · 折算全天 ${row.volume_surge_ratio_20d.toFixed(2)}x（基准：前${row.volume_baseline_days}日均量）`}
                      >
                        <MicroBar
                          value={ratio}
                          max={maxItemRatio}
                          tone={ratio >= 1.3 ? "up" : ratio < 0.75 ? "down" : "accent"}
                        >
                          {ratio > 0 ? `${ratio.toFixed(2)}x` : "—"}
                        </MicroBar>
                        <div className="text-2xs text-faint">
                          {row.volume > 0 && row.avg_volume_20d > 0
                            ? `${deltaPct >= 0 ? "+" : ""}${deltaPct.toFixed(0)}%`
                            : "—"}
                        </div>
                      </td>
                      <td className="num px-1 whitespace-nowrap text-right text-fg">
                        <div>{formatAmount(row.amount)}</div>
                        <div className="text-2xs text-faint">
                          {row.amount_surge_ratio_20d != null && row.amount_surge_ratio_20d > 0
                            ? `额比 ${row.amount_surge_ratio_20d.toFixed(2)}x`
                            : `占 ${amtSharePct.toFixed(1)}%`}
                        </div>
                      </td>
                      <td
                        className="px-1.5 whitespace-nowrap"
                        title={`当前口径 ${ratio.toFixed(2)}x（折算全天 ${row.volume_surge_ratio_20d.toFixed(2)}x）`}
                      >
                        <span className="tag text-2xs" style={surgeLevelStyle(ratio)}>
                          {surgeLevel}
                        </span>
                        <div className="mt-0.5 text-2xs text-faint">{volumePriceSignal}</div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </Panel>

      <Panel
        className="min-w-0 xl:col-span-5"
        title="宽基爆量对比 · 当日 vs 20 日均量"
        meta={`对比基准：前 ${va.baseline_days} 日均量`}
        actions={
          <Segmented<VolumeChartMode>
            size="sm"
            ariaLabel="成交量对比图表模式"
            value={volumeChartMode}
            onChange={setVolumeChartMode}
            options={[
              { value: "ratio", label: "爆量倍数排行" },
              { value: "compare", label: "今量 vs 20日均" },
            ]}
          />
        }
        bodyClassName="p-3 space-y-2.5"
      >
        <div className="grid grid-cols-2 gap-2">
          <div className="rounded-sm border border-line bg-canvas px-2.5 py-2">
            <div className="truncate text-2xs text-faint">18宽基实时总成交量</div>
            <div className="num mt-0.5 truncate text-sm font-semibold text-fg-strong">
              {formatVolumeShares(vSum.total_volume)}
            </div>
            <div className="num truncate text-2xs text-faint">
              {va.is_intraday_projected
                ? `折算 ${formatVolumeShares(vSum.total_projected_volume)} · 20日均 ${formatVolumeShares(vSum.total_avg_volume_20d)}`
                : `20日均 ${formatVolumeShares(vSum.total_avg_volume_20d)}`}
            </div>
          </div>

          <div className="rounded-sm border border-line bg-canvas px-2.5 py-2">
            <div className="truncate text-2xs text-faint">
              {useActualMetric ? "全宽基已成交比" : "全宽基整体爆量"}
            </div>
            <div className={`num mt-0.5 truncate text-sm ${surgeRatioTextClass(overallRatio)}`}>
              {overallRatio > 0 ? `${overallRatio.toFixed(2)}x` : "—"}
              <span className="ml-1 text-2xs font-normal text-muted">
                ({overallDeltaPct >= 0 ? "+" : ""}
                {overallDeltaPct.toFixed(1)}%)
              </span>
            </div>
            <div className="num truncate text-2xs text-faint">
              实值 {vSum.overall_volume_ratio_actual_20d.toFixed(2)}x ·{" "}
              {vSum.overall_amount_surge_ratio_20d != null &&
              vSum.overall_amount_surge_ratio_20d > 0
                ? `额比 ${vSum.overall_amount_surge_ratio_20d.toFixed(2)}x`
                : `总额 ${formatAmount(vSum.total_amount)}`}
            </div>
          </div>

          <div className="rounded-sm border border-line bg-canvas px-2.5 py-2">
            <div className="truncate text-2xs text-faint">
              {volumeViewMode === "by_index" ? "跟踪指数放量 / 缩量" : "宽基放量 / 缩量家数"}
            </div>
            <div className="num mt-0.5 flex items-center gap-2 text-xs font-semibold">
              <span className="text-warn">
                爆量≥1.8x: {activeCounts.significant}
                {volumeViewMode === "by_index" ? "个" : "只"}
              </span>
              <span className="text-up">放量: {activeCounts.expand}</span>
            </div>
            <div className="num truncate text-2xs text-faint">
              极端≥2.5x {activeCounts.extreme}
              {volumeViewMode === "by_index" ? "个" : "只"} · 缩量&lt;0.75x {activeCounts.shrink}
              {volumeViewMode === "by_index" ? "个" : "只"}
            </div>
          </div>

          <button
            type="button"
            onClick={() => {
              if (!topRow?.symbol) return;
              if (volumeViewMode === "by_index") {
                setFocusSymbol(topRow.symbol);
                setChartMode("index");
              } else {
                showSingleEtf(topRow.symbol);
              }
            }}
            className="rounded-sm border border-line bg-canvas px-2.5 py-2 text-left transition-colors hover:border-line-strong hover:bg-raised"
            title="点击切换下方长周期图至今日爆量榜首标的"
          >
            <div className="truncate text-2xs text-faint">
              {volumeViewMode === "by_index" ? "今日爆量榜首指数" : "今日爆量榜首"}
            </div>
            <div className="mt-0.5 flex items-baseline justify-between gap-1">
              <span className="truncate text-xs font-semibold text-fg-strong">
                {topRow?.label || vSum.top_surge_name || "—"}
              </span>
              <span className={`num shrink-0 text-sm ${surgeRatioTextClass(topRow?.ratio || 0)}`}>
                {topRow && topRow.ratio > 0 ? `${topRow.ratio.toFixed(2)}x` : "—"}
              </span>
            </div>
            <div className="num truncate text-2xs text-faint">
              {topRow
                ? va.is_intraday_projected && !useActualMetric
                  ? `折 ${formatVolumeShares(topRow.projectedVolume)} / 均 ${formatVolumeShares(topRow.avgVolume20d)}`
                  : `${formatVolumeShares(topRow.volume)} / 均 ${formatVolumeShares(topRow.avgVolume20d)}`
                : "暂无数据"}
            </div>
          </button>
        </div>

        <EtfVolumeSurgeChart
          rows={chartRows}
          chartMode={volumeChartMode}
          useActualMetric={useActualMetric}
          isIntradayProjected={va.is_intraday_projected}
        />
      </Panel>
    </div>
  );
}
