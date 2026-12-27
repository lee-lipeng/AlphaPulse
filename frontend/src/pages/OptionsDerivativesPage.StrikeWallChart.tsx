import { useMemo } from "react";
import { useEChart } from "../hooks/useEChart";
import { buildChartTooltip, getDynamicChartPalette } from "../lib/chartTheme";
import type { OptionChainResponse } from "../types/market";
import { tooltipBounds, fmtLots, fmtSigned, type WallChartMode } from "./OptionsDerivativesPage.format";

/** 行权价 Call/Put 持仓墙 / Net GEX / Max Pain 可视化图 */
export function StrikeWallChart({
  chain,
  mode,
}: {
  chain: OptionChainResponse | undefined;
  mode: WallChartMode;
}) {
  const rows = chain?.t_chain ?? [];
  const spot = chain?.spot_price ?? 0;
  const maxPainPx = chain?.max_pain?.max_pain_price ?? null;

  // 聚焦标的价格附近最有交易价值的最多 24 档行权价（或全量若不超过 26 档）
  const visibleRows = useMemo(() => {
    if (rows.length <= 26 || spot <= 0) return rows;
    let nearest = 0;
    let best = Infinity;
    rows.forEach((r, idx) => {
      const d = Math.abs(r.strike - spot);
      if (d < best) {
        best = d;
        nearest = idx;
      }
    });
    const start = Math.max(0, nearest - 12);
    return rows.slice(start, start + 25);
  }, [rows, spot]);

  const domRef = useEChart(
    (t) => {
      if (visibleRows.length === 0) return null;
      const dyn = getDynamicChartPalette(t);
      const strikes = visibleRows.map((r) => r.strike.toFixed(3));
      const nearestSpotLabel =
        spot > 0
          ? visibleRows.reduce((best, r) =>
              Math.abs(r.strike - spot) < Math.abs(best.strike - spot) ? r : best
            ).strike.toFixed(3)
          : null;
      const maxPainLabel = maxPainPx != null ? maxPainPx.toFixed(3) : null;

      const markLines: Array<Record<string, unknown>> = [];
      if (nearestSpotLabel && strikes.includes(nearestSpotLabel)) {
        markLines.push({
          xAxis: nearestSpotLabel,
          name: "标的现价",
          lineStyle: { color: t.accent, width: 1.5, type: "dashed" },
          label: { formatter: `现价 ${spot.toFixed(3)}`, color: t.accent, fontSize: 10 },
        });
      }
      if (maxPainLabel && strikes.includes(maxPainLabel)) {
        markLines.push({
          xAxis: maxPainLabel,
          name: "Max Pain",
          lineStyle: { color: t.warn, width: 1.5, type: "solid" },
          label: {
            formatter: `痛点 ${maxPainPx?.toFixed(3)}`,
            color: t.warn,
            fontSize: 10,
            position: "insideEndTop",
          },
        });
      }

      if (mode === "gex") {
        return {
          backgroundColor: "transparent",
          tooltip: buildChartTooltip({
            ...tooltipBounds,
            trigger: "axis",
            formatter: (params: unknown) => {
              const list = Array.isArray(params) ? params : [];
              const idx = list[0]?.dataIndex ?? 0;
              const r = visibleRows[idx];
              if (!r) return "";
              return [
                `<div style="font-weight:600;margin-bottom:4px;color:${t.fgStrong}">行权价 ${r.strike.toFixed(3)}</div>`,
                `<div style="color:${r.net_gex_wan >= 0 ? t.ok : t.danger}">净 Gamma 敞口：<b>${fmtSigned(r.net_gex_wan, 1, " 万元")}</b></div>`,
                `<div style="color:${t.muted}">认购 OI：${fmtLots(r.call_oi)} · 认沽 OI：${fmtLots(r.put_oi)}</div>`,
              ].join("");
            },
          }),
          grid: { left: 54, right: 24, top: 36, bottom: 30 },
          xAxis: {
            type: "category",
            data: strikes,
            axisLine: { lineStyle: { color: t.line } },
            axisLabel: { color: t.faint, fontSize: 10, rotate: 30 },
          },
          yAxis: {
            type: "value",
            name: "Net GEX(万元)",
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10 },
            splitLine: { lineStyle: { color: dyn.gridLine } },
          },
          series: [
            {
              name: "净Gamma敞口",
              type: "bar",
              barMaxWidth: 20,
              data: visibleRows.map((r) => ({
                value: r.net_gex_wan,
                itemStyle: { color: r.net_gex_wan >= 0 ? t.ok : t.danger, opacity: 0.8 },
              })),
              markLine: { symbol: "none", silent: true, data: markLines },
            },
          ],
        };
      }

      if (mode === "max_pain") {
        const curveMap = new Map(
          (chain?.max_pain?.payout_curve ?? []).map((p) => [p.strike.toFixed(3), p.payout_yi])
        );
        return {
          backgroundColor: "transparent",
          tooltip: buildChartTooltip({
            ...tooltipBounds,
            trigger: "axis",
            formatter: (params: unknown) => {
              const list = Array.isArray(params) ? params : [];
              const k = list[0]?.axisValue ?? "";
              const val = curveMap.get(k);
              return `<div style="font-weight:600;color:${t.fgStrong}">假设到期结算价 ${k}</div><div style="color:${t.warn}">买方总行权赔付：<b>${val != null ? val.toFixed(3) : "—"} 亿元</b></div>`;
            },
          }),
          grid: { left: 54, right: 24, top: 36, bottom: 30 },
          xAxis: {
            type: "category",
            data: strikes,
            axisLine: { lineStyle: { color: t.line } },
            axisLabel: { color: t.faint, fontSize: 10, rotate: 30 },
          },
          yAxis: {
            type: "value",
            name: "到期赔付(亿元)",
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10 },
            splitLine: { lineStyle: { color: dyn.gridLine } },
          },
          series: [
            {
              name: "卖方总赔付(亿元)",
              type: "line",
              smooth: 0.2,
              lineStyle: { width: 2, color: t.warn },
              areaStyle: { color: dyn.accentArea, opacity: 0.25 },
              data: strikes.map((k) => curveMap.get(k) ?? null),
              markLine: { symbol: "none", silent: true, data: markLines },
            },
          ],
        };
      }

      // 默认：Call 阻力墙 vs Put 支撑墙（未平仓量 OI）
      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip({
          ...tooltipBounds,
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = Array.isArray(params) ? params : [];
            const idx = list[0]?.dataIndex ?? 0;
            const r = visibleRows[idx];
            if (!r) return "";
            return [
              `<div style="font-weight:600;margin-bottom:4px;color:${t.fgStrong}">行权价 ${r.strike.toFixed(3)}</div>`,
              `<div style="color:${t.up}">认购持仓(Call OI)：<b>${fmtLots(r.call_oi)} 张</b> · 成交 ${fmtLots(r.call_vol)}</div>`,
              `<div style="color:${t.down}">认沽持仓(Put OI)：<b>${fmtLots(r.put_oi)} 张</b> · 成交 ${fmtLots(r.put_vol)}</div>`,
              r.call_iv != null || r.put_iv != null
                ? `<div style="color:${t.muted}">IV：购 ${r.call_iv?.toFixed(1) ?? "—"}% / 沽 ${r.put_iv?.toFixed(1) ?? "—"}%</div>`
                : "",
            ]
              .filter(Boolean)
              .join("");
          },
        }),
        legend: {
          top: 0,
          left: "center",
          textStyle: { color: t.muted, fontSize: 11 },
          itemWidth: 12,
        },
        grid: { left: 54, right: 24, top: 36, bottom: 30 },
        xAxis: {
          type: "category",
          data: strikes,
          axisLine: { lineStyle: { color: t.line } },
          axisLabel: { color: t.faint, fontSize: 10, rotate: 30 },
        },
        yAxis: {
          type: "value",
          name: "持仓量(张)",
          nameTextStyle: { color: t.faint, fontSize: 10 },
          axisLabel: { color: t.faint, fontSize: 10 },
          splitLine: { lineStyle: { color: dyn.gridLine } },
        },
        series: [
          {
            name: "认购持仓(阻力墙)",
            type: "bar",
            barMaxWidth: 14,
            itemStyle: { color: t.up, opacity: 0.8 },
            data: visibleRows.map((r) => r.call_oi),
            markLine: { symbol: "none", silent: true, data: markLines },
          },
          {
            name: "认沽持仓(支撑墙)",
            type: "bar",
            barMaxWidth: 14,
            itemStyle: { color: t.down, opacity: 0.8 },
            data: visibleRows.map((r) => r.put_oi),
          },
        ],
      };
    },
    [visibleRows, spot, maxPainPx, mode, chain?.max_pain?.payout_curve]
  );

  if (visibleRows.length === 0) {
    return (
      <div className="flex h-[240px] items-center justify-center text-xs text-faint">
        暂未获取到该到期月的期权链行情数据
      </div>
    );
  }
  return <div ref={domRef} className="h-[240px] w-full" />;
}
