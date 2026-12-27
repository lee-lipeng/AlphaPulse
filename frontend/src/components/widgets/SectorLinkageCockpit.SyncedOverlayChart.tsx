import { useEChart } from "../../hooks/useEChart";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import { CANONICAL_1M_HHMM } from "../../lib/intradayChart";
import type { SectorOverlaySeries } from "../../types/market";

export function SyncedOverlayChart({
  seriesList,
  compositeCurve,
  indexCurve,
  height = 310,
}: {
  seriesList: SectorOverlaySeries[];
  compositeCurve: Array<{ hhmm: string; pct: number }>;
  indexCurve?: Array<{ hhmm: string; pct: number }>;
  height?: number;
}) {
  const domRef = useEChart(
    (t) => {
      const p = getDynamicChartPalette(t);
      const hasAnyPoints =
        seriesList.some((s) => s.points.length > 0) || compositeCurve.length > 0;
      if (!hasAnyPoints) return null;

      // 确定当前已走到的最远分钟槽位（盘中动态推进，盘后展示全天 241 槽）
      const observedSet = new Set<string>();
      for (const s of seriesList) {
        for (const pt of s.points) observedSet.add(pt.hhmm);
      }
      for (const pt of compositeCurve) observedSet.add(pt.hhmm);
      let maxSlot = 120;
      for (let i = CANONICAL_1M_HHMM.length - 1; i >= 0; i--) {
        if (observedSet.has(CANONICAL_1M_HHMM[i])) {
          maxSlot = Math.max(20, i);
          break;
        }
      }
      const xLabels = CANONICAL_1M_HHMM.slice(0, maxSlot + 1);

      const roleColor = (s: SectorOverlaySeries, idx: number): string => {
        if (s.is_focus) return t.accent;
        switch (s.role_key) {
          case "front_leader":
            return t.up;
          case "capacity_core":
            return p.ma10;
          case "pioneer_20cm":
            return p.ma20;
          case "low_catchup":
            return p.ma30;
          case "drag_anchor":
            return t.down;
          default:
            return [p.ma60, p.ma120, p.bbi][idx % 3];
        }
      };

      const alignCurve = (pts: Array<{ hhmm: string; pct: number }>) => {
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

      const echartsSeries: Record<string, unknown>[] = [];

      if (compositeCurve.length > 0) {
        echartsSeries.push({
          name: "板块合成均线",
          type: "line",
          showSymbol: false,
          smooth: false,
          lineStyle: { color: t.muted, width: 1.5, type: "dashed" },
          itemStyle: { color: t.muted },
          data: alignCurve(compositeCurve),
          z: 2,
        });
      }

      if (indexCurve && indexCurve.length > 0) {
        echartsSeries.push({
          name: "上证指数参照",
          type: "line",
          showSymbol: false,
          smooth: false,
          lineStyle: { color: t.faint, width: 1.2, type: "dotted" },
          itemStyle: { color: t.faint },
          data: alignCurve(indexCurve),
          z: 1,
        });
      }

      seriesList.forEach((s, idx) => {
        if (s.points.length === 0) return;
        const color = roleColor(s, idx);
        // 仅对当前焦点股与前排龙展示文字 Pin 标点，其余角色改用精简圆点防早盘文字堆叠遮挡
        const showPin = s.is_focus || s.role_key === "front_leader";
        const markPoints = s.events.slice(0, showPin ? 3 : 1).map((ev) => ({
          name: ev.label,
          coord: [ev.hhmm, ev.pct],
          value: showPin ? ev.label : "",
          symbol: showPin ? "pin" : "circle",
          symbolSize: showPin ? 24 : 7,
          itemStyle: {
            color:
              ev.type === "first_seal"
                ? t.up
                : ev.type === "broken" || ev.type === "break_vwap"
                  ? t.down
                  : t.accent,
          },
          label: { show: showPin, fontSize: 9, color: t.canvas, fontWeight: 600 },
        }));

        echartsSeries.push({
          name: `${s.name}·${s.role_label.split("(")[0]}`,
          type: "line",
          showSymbol: false,
          smooth: false,
          lineStyle: {
            color,
            width: s.is_focus || s.role_key === "front_leader" ? 2.4 : 1.7,
          },
          itemStyle: { color },
          data: alignCurve(s.points),
          markPoint: markPoints.length > 0 ? { data: markPoints } : undefined,
          z: s.is_focus ? 6 : s.role_key === "front_leader" ? 5 : 3,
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
            return `<div style="font-size:11px;margin-bottom:4px;color:${t.muted};">${list[0].axisValue} 同分时对比</div>${rows}`;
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
        grid: { left: 46, right: 16, top: 34, bottom: 24 },
        xAxis: {
          type: "category",
          data: xLabels,
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: {
            color: t.faint,
            fontSize: 10,
            fontFamily: t.fontMono,
            interval: (index: number, val: string) =>
              val === "09:30" ||
              val === "10:30" ||
              val === "11:30" ||
              val === "14:00" ||
              val === "15:00" ||
              index === xLabels.length - 1,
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
        series: echartsSeries.map((sr, i) =>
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
    [seriesList, compositeCurve, indexCurve]
  );

  return <div ref={domRef} style={{ height }} className="w-full" />;
}
