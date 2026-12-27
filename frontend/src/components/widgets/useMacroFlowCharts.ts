import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useEChart } from "../../hooks/useEChart";
import { api } from "../../lib/api";
import { getDynamicChartPalette } from "../../lib/chartTokens";
import { buildChartTooltip } from "../../lib/echartsRegistry";
import type { GlobalMacroFlowsPositioningPanel, OpenRaiPanel } from "../../types/globalMacro";

// 与后端日元套息面板默认选中的 CFTC 日元期货一致。
const JPY_MARKET_CODE = "097741";
const COT_HISTORY_WEEKS = 52 * 3;

export function useMacroFlowCharts({ openRai, flows }: { openRai?: OpenRaiPanel; flows?: GlobalMacroFlowsPositioningPanel }) {
  const cotList = flows?.cot_positioning ?? [];
  const [selectedCotCode, setSelectedCotCode] = useState<string>(JPY_MARKET_CODE);

  const activeCotCode =
    cotList.some((c) => c.market_code === selectedCotCode)
      ? selectedCotCode
      : (cotList[0]?.market_code ?? "");

  const cotHistoryQuery = useQuery({
    queryKey: ["global-macro-cot-history", activeCotCode],
    queryFn: ({ signal }) => api.getGlobalMacroCotHistory(activeCotCode, COT_HISTORY_WEEKS, { signal }),
    enabled: Boolean(activeCotCode && flows?.cot_available),
    staleTime: 300_000,
    retry: 0,
  });

  // ECharts A: Open-RAI 180日历史曲线
  const raiChartRef = useEChart(
    (tokens) => {
      const hist = openRai?.history ?? [];
      if (!openRai?.available || hist.length === 0) return null;
      return {
        tooltip: buildChartTooltip(),
        grid: { left: 42, right: 20, top: 22, bottom: 26 },
        xAxis: {
          type: "category",
          data: hist.map((p) => p.date),
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          axisLine: { lineStyle: { color: tokens.line } },
        },
        yAxis: {
          type: "value",
          min: -3,
          max: 3,
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          splitLine: { lineStyle: { color: tokens.line } },
        },
        series: [
          {
            name: "Open-RAI 风险偏好",
            type: "line",
            showSymbol: false,
            smooth: true,
            lineStyle: { width: 2.2, color: tokens.accent },
            areaStyle: { color: getDynamicChartPalette(tokens).accentArea },
            markLine: {
              silent: true,
              symbol: "none",
              label: { fontSize: 10, color: tokens.muted },
              data: [
                { yAxis: 1.2, name: "过热", lineStyle: { color: tokens.warn, type: "dashed" } },
                { yAxis: 0, name: "中性", lineStyle: { color: tokens.lineStrong, type: "solid" } },
                { yAxis: -1.5, name: "极度恐慌", lineStyle: { color: tokens.up, type: "dashed" } },
              ],
            },
            data: hist.map((p) => p.score),
          },
        ],
      };
    },
    [openRai]
  );

  // ECharts B: CFTC COT 选中合约 3 年 (156W) 净头寸走势钻取图
  const cotDetailChartRef = useEChart(
    (tokens) => {
      const hist = cotHistoryQuery.data?.history ?? [];
      if (hist.length === 0) return null;
      const isTff = hist[0]?.report_type === "tff";
      return {
        tooltip: buildChartTooltip(),
        legend: { top: 4, textStyle: { color: tokens.muted, fontSize: 11 } },
        grid: { left: 58, right: 20, top: 34, bottom: 26 },
        xAxis: {
          type: "category",
          data: hist.map((h) => h.report_date),
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          axisLine: { lineStyle: { color: tokens.line } },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: {
            color: tokens.faint,
            fontSize: 10,
            fontFamily: tokens.fontMono,
            formatter: (v: number) => `${(v / 1000).toFixed(0)}k`,
          },
          splitLine: { lineStyle: { color: tokens.line } },
        },
        series: isTff
          ? [
              {
                name: "对冲基金 (Leveraged Funds)",
                type: "line",
                showSymbol: false,
                lineStyle: { width: 2.2, color: tokens.warn },
                data: hist.map((h) => h.lev_funds_net),
              },
              {
                name: "长线机构 (Asset Manager)",
                type: "line",
                showSymbol: false,
                lineStyle: { width: 2.0, color: tokens.accent },
                data: hist.map((h) => h.asset_mgr_net),
              },
            ]
          : [
              {
                name: "管理基金 (Managed Money)",
                type: "line",
                showSymbol: false,
                lineStyle: { width: 2.2, color: tokens.warn },
                data: hist.map((h) => h.managed_money_net),
              },
              {
                name: "产业商业净头寸 (Prod/Merc)",
                type: "line",
                showSymbol: false,
                lineStyle: { width: 1.8, color: tokens.accent, type: "dashed" },
                data: hist.map((h) => h.asset_mgr_net),
              },
            ],
      };
    },
    [cotHistoryQuery.data]
  );

  const yc = flows?.yen_carry_fragility;
  const ycBarColor =
    (yc?.score ?? 0) >= 75
      ? "bg-danger"
      : (yc?.score ?? 0) >= 55
        ? "bg-warn"
        : (yc?.score ?? 0) >= 35
          ? "bg-accent"
          : "bg-ok";

  return {
    cotList, setSelectedCotCode, activeCotCode, cotHistoryQuery, raiChartRef,
    cotDetailChartRef, yc, ycBarColor,
  };
}
