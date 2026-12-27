import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEChart } from "../hooks/useEChart";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../lib/chartTheme";
import { validateSymbolCode } from "../lib/validation";
import { useLinkageDrawer } from "../stores/linkageDrawer";
import { toast } from "../stores/toast";
import type { IndustryRrgItem, MarketBreadthPoint } from "../types/market";

const QUICK_PICKS = [
  { symbol: "688981.SH", label: "中芯国际" },
  { symbol: "600519.SH", label: "贵州茅台" },
  { symbol: "300750.SZ", label: "宁德时代" },
  { symbol: "300308.SZ", label: "中际旭创" },
  { symbol: "510300.SH", label: "沪深300ETF" },
];

function BreadthHistoryChart({ history }: { history: MarketBreadthPoint[] }) {
  const domRef = useEChart(
    (t) => {
      if (history.length === 0) return null;
      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip(),
        legend: {
          top: 0,
          right: 6,
          textStyle: { color: t.muted, fontSize: 11 },
          itemWidth: 12,
          itemHeight: 2,
        },
        grid: { left: 36, right: 34, top: 28, bottom: 24 },
        xAxis: {
          type: "category",
          data: history.map((h) => h.trade_date.slice(5)),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.muted, fontSize: 10 },
        },
        yAxis: {
          type: "value",
          min: 0,
          max: 100,
          axisLabel: {
            color: t.faint,
            fontSize: 10,
            fontFamily: t.fontMono,
            formatter: "{value}%",
          },
          splitLine: { lineStyle: { color: getDynamicChartPalette(t).gridLine } },
        },
        series: [
          {
            name: "站上MA20",
            type: "line",
            smooth: 0.2,
            symbol: "none",
            lineStyle: { color: t.accent, width: 2 },
            data: history.map((h) => h.pct_above_ma20),
            markLine: {
              silent: true,
              symbol: "none",
              lineStyle: { type: "dashed", color: t.lineStrong },
              data: [{ yAxis: 80 }, { yAxis: 20 }],
            },
          },
          {
            name: "站上MA60",
            type: "line",
            smooth: 0.2,
            symbol: "none",
            lineStyle: { color: getDynamicChartPalette(t).seriesSecondary, width: 1.5 },
            data: history.map((h) => h.pct_above_ma60),
          },
          {
            name: "站上MA120",
            type: "line",
            smooth: 0.2,
            symbol: "none",
            lineStyle: { color: getDynamicChartPalette(t).seriesTertiary, width: 1.2, type: "dashed" },
            data: history.map((h) => h.pct_above_ma120),
          },
        ],
      };
    },
    [history]
  );

  return <div ref={domRef} className="h-[240px] w-full" />;
}

function LeftRightRadarChart({
  radar,
}: {
  radar: Array<{ axis: string; value: number; side: "left" | "right" }>;
}) {
  const domRef = useEChart(
    (t) => {
      if (radar.length === 0) return null;
      return {
        backgroundColor: "transparent",
        radar: {
          radius: "66%",
          indicator: radar.map((r) => ({ name: r.axis, max: 100 })),
          axisName: { color: t.muted, fontSize: 11 },
          splitNumber: 4,
          splitLine: { lineStyle: { color: t.line } },
          splitArea: { areaStyle: { color: ["transparent"] } },
          axisLine: { lineStyle: { color: t.line } },
        },
        series: [
          {
            type: "radar",
            data: [
              {
                value: radar.map((r) => r.value),
                name: "左右侧六维评分",
                symbol: "circle",
                symbolSize: 4,
                lineStyle: { color: t.accent, width: 1.8 },
                itemStyle: { color: t.accent },
                areaStyle: { color: getDynamicChartPalette(t).accentRadarArea },
              },
            ],
          },
        ],
      };
    },
    [radar]
  );

  return <div ref={domRef} className="h-[235px] w-full" />;
}

const RRG_QUADRANT_LABEL: Record<IndustryRrgItem["quadrant"], string> = {
  Leading: "领涨",
  Weakening: "转弱",
  Lagging: "落后",
  Improving: "改善",
};

function IndustryRrgChart({ items }: { items: IndustryRrgItem[] }) {
  const domRef = useEChart(
    (t) => {
      if (items.length === 0) return null;
      const topItems = items.slice(0, 18);

      const quadColor = (item: IndustryRrgItem) => {
        if (item.is_entering_leading) return t.accent;
        if (item.quadrant === "Leading") return t.up;
        if (item.quadrant === "Weakening") return t.warn;
        if (item.quadrant === "Improving") return t.ok;
        return t.muted;
      };

      const dyn = getDynamicChartPalette(t);
      const topLeadingNames = new Set(
        topItems
          .filter((it) => it.quadrant === "Leading")
          .slice(0, 4)
          .map((it) => it.industry)
      );

      const trailSeries = topItems.map((item) => {
        const col = quadColor(item);
        const showLabelByDefault =
          item.is_entering_leading || item.crowding_alert || topLeadingNames.has(item.industry);
        return {
          name: item.industry,
          type: "line" as const,
          smooth: 0.25,
          showSymbol: true,
          symbol: "circle",
          symbolSize: (_val: unknown, params: { dataIndex: number }) =>
            params.dataIndex === item.trail.length - 1
              ? item.is_entering_leading
                ? 11
                : 8
              : 3,
          lineStyle: {
            color: col,
            width: item.is_entering_leading ? 2.4 : 1.3,
            opacity: item.is_entering_leading ? 0.95 : 0.68,
          },
          itemStyle: {
            color: col,
            borderColor: item.is_entering_leading ? t.fgStrong : col,
            borderWidth: item.is_entering_leading ? 1.5 : 0,
          },
          labelLayout: { hideOverlap: true, moveOverlap: "shiftY" as const },
          label: {
            show: showLabelByDefault,
            position: "right" as const,
            distance: 5,
            fontSize: item.is_entering_leading ? 11 : 10,
            fontWeight: item.is_entering_leading ? 600 : 400,
            color: item.is_entering_leading ? t.accent : t.fg,
            formatter: (params: { dataIndex: number }) =>
              params.dataIndex === item.trail.length - 1
                ? item.is_entering_leading
                  ? `★${item.industry}`
                  : item.industry
                : "",
          },
          emphasis: {
            label: { show: true },
          },
          data: item.trail.map((pt) => [pt.rs_ratio, pt.rs_momentum, pt.trade_date]),
        };
      });

      // 轴中心线参考系列（x=100, y=100）
      const axisGuideSeries = {
        name: "象限轴线",
        type: "scatter" as const,
        silent: true,
        symbolSize: 0,
        data: [[100, 100]],
        markLine: {
          silent: true,
          symbol: "none",
          lineStyle: { type: "dashed" as const, color: t.lineStrong, width: 1.2 },
          label: { show: false },
          data: [{ xAxis: 100 }, { yAxis: 100 }],
        },
      };

      // 动态对称计算 X/Y 轴范围（对齐 4 的整数倍且至少覆盖 [90, 110]，杜绝刻度 92/93 粘连与轨迹裁切）
      const allRatios = topItems.flatMap((it) => it.trail.map((pt) => pt.rs_ratio));
      const allMoms = topItems.flatMap((it) => it.trail.map((pt) => pt.rs_momentum));
      const maxXDelta = Math.max(8, ...allRatios.map((v) => Math.abs(v - 100)));
      const maxYDelta = Math.max(8, ...allMoms.map((v) => Math.abs(v - 100)));
      const xHalf = Math.ceil((maxXDelta + 1.5) / 4) * 4;
      const yHalf = Math.ceil((maxYDelta + 1.5) / 4) * 4;

      const lookup = new Map(topItems.map((it) => [it.industry, it]));

      return {
        backgroundColor: "transparent",
        grid: { left: 52, right: 64, top: 38, bottom: 36 },
        tooltip: {
          ...buildChartTooltip({ trigger: "item" }),
          formatter: (params: { seriesName?: string; value?: [number, number, string] }) => {
            const name = params.seriesName || "";
            const it = lookup.get(name);
            if (!it) return "";
            const dt = params.value?.[2] || "";
            return [
              `<div style="font-weight:600;color:${t.fgStrong}">${it.industry} (${RRG_QUADRANT_LABEL[it.quadrant]}${it.is_entering_leading ? " · ★新切入领涨" : ""})</div>`,
              `<div style="color:${t.muted};margin-top:2px">日期: ${dt} · RS-Ratio: ${params.value?.[0]?.toFixed(2)} · RS-Mom: ${params.value?.[1]?.toFixed(2)}</div>`,
              `<div style="color:${t.fg}">站上MA20宽度: ${it.pct_above_ma20.toFixed(1)}% · 成交占比: ${it.turnover_share_pct > 0 ? `${it.turnover_share_pct.toFixed(2)}%` : "—"} (60日${it.turnover_share_pct_rank_60d.toFixed(0)}%分位)</div>`,
              it.crowding_alert
                ? `<div style="color:${t.warn};font-weight:600">⚠ 高拥挤防兑现警示</div>`
                : "",
            ].join("");
          },
        },
        graphic: [
          {
            type: "text",
            right: 72,
            top: 42,
            style: { text: "领涨 Leading", fill: t.up, fontSize: 10.5, fontWeight: 600, opacity: 0.78 },
          },
          {
            type: "text",
            right: 72,
            bottom: 44,
            style: { text: "转弱 Weakening", fill: t.warn, fontSize: 10.5, opacity: 0.75 },
          },
          {
            type: "text",
            left: 62,
            bottom: 44,
            style: { text: "落后 Lagging", fill: t.muted, fontSize: 10.5, opacity: 0.75 },
          },
          {
            type: "text",
            left: 62,
            top: 42,
            style: { text: "改善 Improving", fill: t.ok, fontSize: 10.5, fontWeight: 600, opacity: 0.78 },
          },
        ],
        xAxis: {
          type: "value",
          name: "RS-Ratio",
          nameLocation: "middle",
          nameGap: 22,
          nameTextStyle: { color: t.faint, fontSize: 10 },
          min: 100 - xHalf,
          max: 100 + xHalf,
          interval: 4,
          axisLine: { lineStyle: { color: t.line } },
          axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
          splitLine: { lineStyle: { color: dyn.gridLine } },
        },
        yAxis: {
          type: "value",
          name: "RS-Mom",
          nameGap: 14,
          nameTextStyle: { color: t.faint, fontSize: 10 },
          min: 100 - yHalf,
          max: 100 + yHalf,
          interval: 4,
          axisLine: { lineStyle: { color: t.line } },
          axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
          splitLine: { lineStyle: { color: dyn.gridLine } },
        },
        series: [axisGuideSeries, ...trailSeries],
      };
    },
    [items]
  );

  return <div ref={domRef} className="h-[340px] w-full" />;
}

export { QUICK_PICKS, BreadthHistoryChart, LeftRightRadarChart, RRG_QUADRANT_LABEL, IndustryRrgChart };

export function useTrendSidesPageState() {
  const navigate = useNavigate();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);
  const [searchParams, setSearchParams] = useSearchParams();
  const querySymbol = searchParams.get("symbol")?.trim() || "";

  const [activeSymbol, setActiveSymbol] = useState(querySymbol || "688981.SH");
  const [symbolInput, setSymbolInput] = useState(querySymbol || "688981.SH");
  const lrPanelRef = useRef<HTMLElement | null>(null);

  const policy = useRefreshPolicy("trend");

  const trendQuery = useQuery({
    queryKey: ["trend-overview"],
    queryFn: ({ signal }) => api.getTrendOverview({ signal }),
    refetchInterval: policy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const lrQuery = useQuery({
    queryKey: ["left-right", activeSymbol],
    queryFn: ({ signal }) => api.getLeftRightAnalysis(activeSymbol, { signal }),
    placeholderData: keepPreviousData,
  });

  useEffect(() => {
    if (querySymbol && querySymbol !== activeSymbol) {
      setActiveSymbol(querySymbol);
      setSymbolInput(querySymbol);
      lrPanelRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }, [querySymbol, activeSymbol]);

  useEffect(() => {
    if (lrQuery.data?.symbol) {
      setSymbolInput(lrQuery.data.symbol);
    }
  }, [lrQuery.data?.symbol]);

  const selectTargetSymbol = (sym: string) => {
    const clean = sym.trim();
    const symErr = validateSymbolCode(clean);
    if (symErr) {
      toast.error(symErr);
      return;
    }
    setActiveSymbol(clean);
    setSymbolInput(clean);
    setSearchParams({ symbol: clean }, { replace: true });
  };

  const trend = trendQuery.data;
  const lrData = lrQuery.data;
  const b = trend?.breadth;

  const riskColor =
    lrData?.risk_radar?.risk_level === "red"
      ? "var(--color-danger)"
      : lrData?.risk_radar?.risk_level === "yellow"
        ? "var(--color-warn)"
        : "var(--color-ok)";
  return { navigate, openLinkage, symbolInput, setSymbolInput, lrPanelRef, trendQuery, lrQuery, selectTargetSymbol,
    trend, lrData, b, riskColor,
  } as const;
}
