/**
 * 多股自由分时联动对比器（MultiStockIntradayCompare）：
 * - 支持「同轴涨幅叠加（含上证指数开关）」与「多股同步联屏（每张含价线 + VWAP 均价黄线 + 底部量能柱 + 十字准线同步联动）」双视图；
 * - 复用于每日复盘核心观察池 Top6 同屏分时对比、卡位新旧龙分时直比、以及短线联动自由勾选对比。
 */

import { useMemo, useState, type ReactNode } from "react";
import { ExternalLink, X } from "lucide-react";
import { useEChart } from "../../hooks/useEChart";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import { formatPct, trendClass } from "../../lib/format";
import { CANONICAL_1M_HHMM } from "../../lib/intradayChart";
import type { SectorOverlayEvent, SectorOverlayPoint } from "../../types/market";
import { Panel, Segmented } from "../ui/primitives";

export interface CompareStockCurve {
  symbol: string;
  name: string;
  tag?: string;
  pct_chg: number;
  dist_vwap_pct?: number;
  points: SectorOverlayPoint[];
  events?: SectorOverlayEvent[];
}

function MultiOverlayChart({
  items,
  indexCurve,
  showIndex,
  height = 260,
}: {
  items: CompareStockCurve[];
  indexCurve?: Array<{ hhmm: string; pct: number }>;
  showIndex: boolean;
  height?: number;
}) {
  const domRef = useEChart(
    (t) => {
      const valid = items.filter((s) => s.points.length > 0);
      if (valid.length === 0) return null;
      const p = getDynamicChartPalette(t);

      const observed = new Set<string>();
      for (const s of valid) {
        for (const pt of s.points) observed.add(pt.hhmm);
      }
      let maxSlot = 120;
      for (let i = CANONICAL_1M_HHMM.length - 1; i >= 0; i--) {
        if (observed.has(CANONICAL_1M_HHMM[i])) {
          maxSlot = Math.max(20, i);
          break;
        }
      }
      const xLabels = CANONICAL_1M_HHMM.slice(0, maxSlot + 1);
      const colors = [t.up, t.accent, p.ma10, p.ma20, p.ma30, t.down, p.ma60, p.ma120];

      const align = (pts: Array<{ hhmm: string; pct: number }>) => {
        const m = new Map(pts.map((x) => [x.hhmm, x.pct]));
        let carry: number | null = null;
        return xLabels.map((hh) => {
          const v = m.get(hh);
          if (v !== undefined) {
            carry = v;
            return v;
          }
          return carry;
        });
      };

      const series: Record<string, unknown>[] = [];
      if (showIndex && indexCurve && indexCurve.length > 0) {
        series.push({
          name: "上证指数",
          type: "line",
          showSymbol: false,
          lineStyle: { color: t.faint, width: 1.3, type: "dashed" },
          itemStyle: { color: t.faint },
          data: align(indexCurve),
          z: 1,
        });
      }

      valid.forEach((s, idx) => {
        const color = colors[idx % colors.length];
        series.push({
          name: s.tag ? `${s.name}·${s.tag}` : s.name,
          type: "line",
          showSymbol: false,
          lineStyle: { color, width: idx === 0 ? 2.2 : 1.7 },
          itemStyle: { color },
          data: align(s.points),
          z: idx === 0 ? 5 : 3,
        });
      });

      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          axisPointer: { type: "cross", lineStyle: { color: p.crosshair } },
          formatter: (params: unknown) => {
            const list = params as Array<{
              axisValue: string;
              seriesName: string;
              color: string;
              value: number | null;
            }>;
            if (!list?.length) return "";
            const rows = list
              .filter((x) => x.value != null && Number.isFinite(x.value))
              .sort((a, b) => (b.value ?? -999) - (a.value ?? -999))
              .map(
                (x) =>
                  `<div style="display:flex;justify-content:space-between;gap:12px;">
                    <span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${x.color};margin-right:5px;"></span>${x.seriesName}</span>
                    <b style="font-family:${t.fontMono};">${(x.value ?? 0) >= 0 ? "+" : ""}${(x.value ?? 0).toFixed(2)}%</b>
                  </div>`
              )
              .join("");
            return `<div style="font-size:11px;margin-bottom:4px;color:${t.muted};">${list[0].axisValue} 多股分时走势对比</div>${rows}`;
          },
        }),
        legend: {
          top: 0,
          left: 4,
          right: 4,
          type: "scroll",
          textStyle: { color: t.muted, fontSize: 11 },
          itemWidth: 14,
          itemHeight: 8,
        },
        grid: { left: 46, right: 14, top: 32, bottom: 22 },
        xAxis: {
          type: "category",
          data: xLabels,
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: {
            color: t.faint,
            fontSize: 10,
            fontFamily: t.fontMono,
            interval: (idx: number, val: string) =>
              val === "09:30" ||
              val === "10:30" ||
              val === "11:30" ||
              val === "14:00" ||
              val === "15:00" ||
              idx === xLabels.length - 1,
          },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: {
            color: t.faint,
            fontSize: 10,
            fontFamily: t.fontMono,
            formatter: (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(1)}%`,
          },
          splitLine: { lineStyle: { color: p.gridLine } },
        },
        series: series.map((sr, i) =>
          i === 0
            ? {
                ...sr,
                markLine: {
                  silent: true,
                  symbol: "none",
                  lineStyle: { color: t.lineStrong, type: "dashed", width: 1 },
                  label: { show: false },
                  data: [{ yAxis: 0 }],
                },
              }
            : sr
        ),
      };
    },
    [items, indexCurve, showIndex]
  );

  return <div ref={domRef} style={{ height }} className="w-full" />;
}

function SyncedMiniVolIntradayTile({
  item,
  connectGroup,
  onOpenStock,
  onRemove,
}: {
  item: CompareStockCurve;
  connectGroup: string;
  onOpenStock?: (sym: string) => void;
  onRemove?: (sym: string) => void;
}) {
  const domRef = useEChart(
    (t) => {
      if (item.points.length === 0) return null;
      const p = getDynamicChartPalette(t);
      const xLabels = item.points.map((pt) => pt.hhmm);
      const lineColor = item.pct_chg >= 0 ? t.up : t.down;
      const volData = item.points.map((pt, idx) => {
        const prev = idx > 0 ? item.points[idx - 1].pct : 0;
        return {
          value: pt.volume,
          itemStyle: { color: pt.pct >= prev ? p.upVol : p.downVol },
        };
      });

      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          axisPointer: { type: "line", lineStyle: { color: p.crosshair } },
          formatter: (params: unknown) => {
            const list = params as Array<{
              axisValue: string;
              seriesName: string;
              value: number | null;
            }>;
            if (!list?.length) return "";
            const rows = list
              .filter((x) => x.seriesName !== "量能" && x.value != null)
              .map(
                (x) =>
                  `${x.seriesName}: <b>${(x.value ?? 0) >= 0 ? "+" : ""}${(x.value ?? 0).toFixed(2)}%</b>`
              )
              .join("<br/>");
            return `${list[0].axisValue}<br/>${rows}`;
          },
        }),
        axisPointer: { link: [{ xAxisIndex: "all" }] },
        grid: [
          { left: 36, right: 6, top: 6, height: "56%" },
          { left: 36, right: 6, top: "68%", height: "16%" },
        ],
        xAxis: [
          {
            type: "category",
            gridIndex: 0,
            data: xLabels,
            axisLine: { lineStyle: { color: t.line } },
            axisTick: { show: false },
            axisLabel: { show: false },
          },
          {
            type: "category",
            gridIndex: 1,
            data: xLabels,
            axisLine: { lineStyle: { color: t.line } },
            axisTick: { show: false },
            axisLabel: {
              color: t.faint,
              fontSize: 9,
              fontFamily: t.fontMono,
              interval: Math.max(1, Math.floor(xLabels.length / 3)),
            },
          },
        ],
        yAxis: [
          {
            type: "value",
            gridIndex: 0,
            scale: true,
            splitNumber: 2,
            axisLabel: {
              color: t.faint,
              fontSize: 9,
              fontFamily: t.fontMono,
              formatter: (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(0)}%`,
            },
            splitLine: { lineStyle: { color: p.gridLine } },
          },
          {
            type: "value",
            gridIndex: 1,
            show: false,
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: "涨幅",
            type: "line",
            xAxisIndex: 0,
            yAxisIndex: 0,
            showSymbol: false,
            lineStyle: { color: lineColor, width: 1.6 },
            areaStyle: { color: item.pct_chg >= 0 ? p.upVol : p.downVol, opacity: 0.22 },
            data: item.points.map((pt) => pt.pct),
            markLine: {
              silent: true,
              symbol: "none",
              lineStyle: { color: t.lineStrong, type: "dashed", width: 1 },
              label: { show: false },
              data: [{ yAxis: 0 }],
            },
          },
          {
            name: "VWAP",
            type: "line",
            xAxisIndex: 0,
            yAxisIndex: 0,
            showSymbol: false,
            lineStyle: { color: p.vwap, width: 1.15 },
            data: item.points.map((pt) => pt.vwap_pct),
          },
          {
            name: "量能",
            type: "bar",
            xAxisIndex: 1,
            yAxisIndex: 1,
            data: volData,
            barMaxWidth: 2.5,
          },
        ],
      };
    },
    [item],
    connectGroup
  );

  return (
    <div className="rounded-sm border border-line bg-panel p-2 hover:border-line-strong">
      <div className="mb-1 flex items-center justify-between gap-1">
        <div className="min-w-0 truncate">
          <span className="text-xs font-semibold text-fg-strong">{item.name}</span>
          {item.tag && (
            <span className="ml-1 rounded border border-line-strong px-1 py-0.2 text-2xs text-muted">
              {item.tag}
            </span>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <span className={`num text-xs font-semibold ${trendClass(item.pct_chg)}`}>
            {formatPct(item.pct_chg)}
          </span>
          {onOpenStock && (
            <button
              type="button"
              onClick={() => onOpenStock(item.symbol)}
              className="text-faint hover:text-accent"
              title="打开个股分时与K线"
            >
              <ExternalLink className="h-3 w-3" />
            </button>
          )}
          {onRemove && (
            <button
              type="button"
              onClick={() => onRemove(item.symbol)}
              className="text-faint hover:text-danger"
              title="移出对比"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>
      </div>
      <div className="mb-0.5 flex items-center justify-between text-2xs text-faint">
        <span className="num">
          {item.dist_vwap_pct != null ? `VWAP偏离 ${formatPct(item.dist_vwap_pct)}` : item.symbol}
        </span>
        {item.events && item.events.length > 0 && (
          <span className="truncate text-accent">
            {item.events.slice(0, 2).map((e) => `${e.hhmm}${e.label}`).join(" · ")}
          </span>
        )}
      </div>
      {item.points.length > 0 ? (
        <div ref={domRef} className="h-[146px] w-full" />
      ) : (
        <div className="flex h-[146px] items-center justify-center text-2xs text-faint">
          暂无 1m 分时曲线
        </div>
      )}
    </div>
  );
}

export function MultiStockIntradayCompare({
  title,
  meta,
  items,
  indexCurve,
  loading = false,
  defaultMode = "grid",
  connectGroup = "multi-intraday-compare",
  onOpenStock,
  onRemoveSymbol,
  extraActions,
}: {
  title: string;
  meta?: string;
  items: CompareStockCurve[];
  indexCurve?: Array<{ hhmm: string; pct: number }>;
  loading?: boolean;
  defaultMode?: "overlay" | "grid";
  connectGroup?: string;
  onOpenStock?: (sym: string) => void;
  onRemoveSymbol?: (sym: string) => void;
  extraActions?: ReactNode;
}) {
  const [mode, setMode] = useState<"overlay" | "grid">(defaultMode);
  const [showIndex, setShowIndex] = useState(true);
  const [hiddenSyms, setHiddenSyms] = useState<Record<string, boolean>>({});

  const visibleItems = useMemo(
    () => items.filter((it) => !hiddenSyms[it.symbol]),
    [items, hiddenSyms]
  );

  const toggleSym = (sym: string) => {
    setHiddenSyms((prev) => ({ ...prev, [sym]: !prev[sym] }));
  };

  return (
    <Panel
      title={title}
      meta={meta}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {extraActions}
          {mode === "overlay" && indexCurve && indexCurve.length > 0 && (
            <button
              type="button"
              onClick={() => setShowIndex((v) => !v)}
              className={`rounded border px-2 py-0.5 text-2xs transition-colors ${
                showIndex
                  ? "border-accent bg-accent-deep/30 text-accent-strong"
                  : "border-line-strong bg-canvas text-faint hover:text-fg"
              }`}
            >
              {showIndex ? "已叠加指数" : "+叠加指数"}
            </button>
          )}
          <Segmented<"overlay" | "grid">
            size="sm"
            wrap
            ariaLabel="多股分时对比视图"
            value={mode}
            onChange={setMode}
            options={[
              { value: "grid", label: "多股联屏(含VWAP/量柱)" },
              { value: "overlay", label: "同轴涨幅叠加" },
            ]}
          />
        </div>
      }
    >
      <div className="space-y-2.5 p-2.5">
        {items.length > 1 && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-2xs text-faint">勾选参与对比标的：</span>
            {items.map((it) => {
              const hidden = Boolean(hiddenSyms[it.symbol]);
              return (
                <button
                  key={it.symbol}
                  type="button"
                  onClick={() => toggleSym(it.symbol)}
                  className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-2xs transition-colors ${
                    hidden
                      ? "border-line bg-canvas text-faint line-through opacity-60"
                      : "border-line-strong bg-surface text-fg hover:border-accent"
                  }`}
                >
                  <span>{it.name}</span>
                  <span className={`num font-semibold ${trendClass(it.pct_chg)}`}>
                    {formatPct(it.pct_chg)}
                  </span>
                </button>
              );
            })}
          </div>
        )}

        {loading && !items.some((i) => i.points.length > 0) ? (
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {[0, 1, 2].map((k) => (
              <div key={k} className="h-[170px] animate-pulse rounded-sm bg-canvas/80" />
            ))}
          </div>
        ) : mode === "overlay" ? (
          visibleItems.some((s) => s.points.length > 0) ? (
            <MultiOverlayChart
              items={visibleItems}
              indexCurve={indexCurve}
              showIndex={showIndex}
            />
          ) : (
            <div className="flex h-[200px] items-center justify-center text-xs text-faint">
              暂无可叠加的 1m 分时曲线（收盘后可点击「归档核心分时」写入历史曲线）
            </div>
          )
        ) : (
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {visibleItems.map((it) => (
              <SyncedMiniVolIntradayTile
                key={it.symbol}
                item={it}
                connectGroup={connectGroup}
                onOpenStock={onOpenStock}
                onRemove={onRemoveSymbol}
              />
            ))}
          </div>
        )}
      </div>
    </Panel>
  );
}
