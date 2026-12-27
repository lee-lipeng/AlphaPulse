import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, useTableSort } from "../components/ui/primitives";
import { useEChart } from "../hooks/useEChart";
import { useMarketSocket } from "../hooks/useMarketSocket";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../lib/chartTheme";
import { trendClass } from "../lib/format";
import { toast } from "../stores/toast";
import type {
  BroadEtfItem,
  EtfShareSeriesPoint,
  NationalHoldingItem,
  NationalHoldingsTimelinePoint,
} from "../types/market";

type EtfSortField =
  | "pct_chg"
  | "shares_yi"
  | "aum_yi"
  | "flow_1d"
  | "flow_5d"
  | "flow_20d";
type HoldSortField = "ratio" | "mv" | "shares";
type ChartPerspective = "single" | "index" | "all";
type WindowOption = "60" | "120" | "250" | "500";

// 页面跳转期间保留分析筛选，避免变更路由参数导致页面滚动复位。
let lastEtfView = {
  focusSymbol: "510300.SH",
  windowDays: "250" as WindowOption,
  chartMode: "single" as ChartPerspective,
  viewMode: "items" as "items" | "index_agg",
  rightSubTab: "events" as "events" | "factors",
  category: "ALL",
  reportPeriod: "LATEST",
};

const tooltipBounds = {
  confine: true,
  extraCssText: "max-width: min(280px, calc(100vw - 96px)); white-space: normal;",
};

function EtfLongTimelineChart({
  series: fullSeries,
  title,
  mode,
  resetKey,
}: {
  series: EtfShareSeriesPoint[];
  title: string;
  mode: ChartPerspective;
  resetKey: string;
}) {
  const [startDate, setStartDate] = useState<string | null>(null);
  const [endDate, setEndDate] = useState<string | null>(null);

  // 切换外部大周期窗口（近3月/近半年/近1年/近2年）时自动重置局部滑块范围，避免旧日期落出新窗口导致折叠为单日
  useEffect(() => {
    setStartDate(null);
    setEndDate(null);
  }, [resetKey]);

  const lastIndex = Math.max(0, fullSeries.length - 1);
  const oldestDate = fullSeries[0]?.trade_date ?? "";
  const newestDate = fullSeries[lastIndex]?.trade_date ?? "";
  const effectiveEnd = endDate && endDate >= oldestDate ? endDate : null;
  const effectiveStart = startDate && startDate <= newestDate ? startDate : null;
  const firstAfterEnd = effectiveEnd ? fullSeries.findIndex((point) => point.trade_date > effectiveEnd) : -1;
  const endIndex = firstAfterEnd === -1 ? lastIndex : Math.max(0, firstAfterEnd - 1);
  const firstAtStart = effectiveStart ? fullSeries.findIndex((point) => point.trade_date >= effectiveStart) : 0;
  const startIndex = firstAtStart === -1 ? endIndex : Math.min(firstAtStart, endIndex);

  // 针对当前选中子区间重新累积净申赎，保证拖动左右手柄后累计曲线与悬浮窗均严格对齐选定区间
  const series = useMemo(() => {
    const sliced = fullSeries.slice(startIndex, endIndex + 1);
    let runningCum = 0;
    return sliced.map((pt) => {
      runningCum += pt.net_flow_yi;
      return { ...pt, cum_net_flow_yi: Number(runningCum.toFixed(2)) };
    });
  }, [fullSeries, startIndex, endIndex]);

  const rangeStats = useMemo(() => {
    if (series.length === 0) return { netFlowYi: 0, shareDeltaYi: 0 };
    const netFlowYi = series[series.length - 1].cum_net_flow_yi ?? 0;
    const shareDeltaYi = series[series.length - 1].shares_yi - series[0].shares_yi;
    return { netFlowYi, shareDeltaYi };
  }, [series]);
  const domRef = useEChart(
    (t) => {
      if (series.length === 0) return null;
      const dyn = getDynamicChartPalette(t);
      const isAllMode = mode === "all";
      const primaryName = isAllMode
        ? "18宽基窗口累计净流(亿)"
        : mode === "index"
          ? `${title} 合并份额(亿份)`
          : `${title} 官方份额(亿份)`;
      const primaryAxisName = isAllMode ? "累计净流(亿)" : "份额(亿份)";
      const primaryData = series.map((p) =>
        isAllMode ? (p.cum_net_flow_yi ?? 0) : p.shares_yi
      );

      const flowData = series.map((p) => ({
        value: p.net_flow_yi,
        itemStyle: {
          color: p.net_flow_yi >= 0 ? t.up : t.down,
          opacity: 0.65,
        },
      }));

      const navData = series.map((p) => (p.nav && p.nav > 0 ? p.nav : null));

      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip({
          ...tooltipBounds,
          formatter: (params: unknown) => {
            const list = Array.isArray(params) ? params : [];
            const idx = list[0]?.dataIndex ?? 0;
            const pt = series.find((point) => point.trade_date === list[0]?.axisValue) ?? series[idx];
            if (!pt) return "";
            const nfSign = pt.net_flow_yi > 0 ? "+" : "";
            const cumVal = pt.cum_net_flow_yi ?? 0;
            const cumSign = cumVal > 0 ? "+" : "";
            const shChg = pt.shares_change_yi ?? 0;
            const shChgSign = shChg > 0 ? "+" : "";
            return [
              `<div style="font-weight:600;margin-bottom:4px;color:${t.fgStrong}">${pt.trade_date}</div>`,
              `<div style="color:${t.fg}">官方份额：<b>${pt.shares_yi.toFixed(2)} 亿份</b> (${shChgSign}${shChg.toFixed(2)} 亿份)</div>`,
              `<div style="color:${pt.net_flow_yi >= 0 ? t.up : t.down}">当日净申赎：<b>${nfSign}${pt.net_flow_yi.toFixed(2)} 亿元</b></div>`,
              `<div style="color:${cumVal >= 0 ? t.up : t.down}">窗口累计净流：<b>${cumSign}${cumVal.toFixed(1)} 亿元</b></div>`,
              pt.nav && pt.nav > 0
                ? `<div style="color:${t.muted}">官方单位净值：${pt.nav.toFixed(4)} · 收盘价：${pt.close > 0 ? pt.close.toFixed(3) : "—"}</div>`
                : "",
              pt.aum_yi && pt.aum_yi > 0
                ? `<div style="color:${t.muted}">官方参考规模：${pt.aum_yi.toFixed(1)} 亿元</div>`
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
        grid: { left: 48, right: 48, top: 56, bottom: 31 },
        xAxis: {
          type: "category",
          data: series.map((p) => p.trade_date),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: {
            color: t.muted,
            fontSize: 10,
            formatter: (v: string) => (series.length > 90 ? v.slice(2, 7) : v.slice(5)),
          },
        },
        yAxis: [
          {
            type: "value",
            scale: true,
            name: primaryAxisName,
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
            splitLine: { lineStyle: { color: dyn.gridLine } },
          },
          {
            type: "value",
            scale: true,
            name: isAllMode ? "单日净流(亿)" : "单位净值",
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
            splitLine: { show: false },
          },
          {
            type: "value",
            show: false,
            scale: true,
          },
        ],
        series: [
          {
            name: "当日净申赎(亿)",
            type: "bar",
            yAxisIndex: isAllMode ? 1 : 2,
            barMaxWidth: 6,
            data: flowData,
          },
          {
            name: primaryName,
            type: "line",
            yAxisIndex: 0,
            smooth: 0.15,
            symbol: "none",
            lineStyle: { color: t.accent, width: 2 },
            areaStyle: { color: dyn.accentArea },
            data: primaryData,
          },
          ...(!isAllMode
            ? [
                {
                  name: mode === "index" ? "代表ETF单位净值" : "官方单位净值",
                  type: "line" as const,
                  yAxisIndex: 1,
                  smooth: 0.15,
                  symbol: "none",
                  lineStyle: { color: dyn.seriesSecondary, width: 1.5 },
                  data: navData,
                },
              ]
            : []),
        ],
      };
    },
    [series, title, mode]
  );

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="num text-muted">
            {fullSeries[startIndex]?.trade_date} 至 {fullSeries[endIndex]?.trade_date}
          </span>
          {series.length >= 2 && (
            <span className="num text-2xs text-faint">
              区间净流{" "}
              <b className={trendClass(rangeStats.netFlowYi)}>
                {rangeStats.netFlowYi > 0 ? "+" : ""}
                {rangeStats.netFlowYi.toFixed(1)}亿
              </b>
              {mode !== "all" && (
                <>
                  {" · 份额 "}
                  <b className={trendClass(rangeStats.shareDeltaYi)}>
                    {rangeStats.shareDeltaYi > 0 ? "+" : ""}
                    {rangeStats.shareDeltaYi.toFixed(1)}亿份
                  </b>
                </>
              )}
            </span>
          )}
        </div>
        <Button
          size="sm"
          onClick={() => {
            setStartDate(null);
            setEndDate(null);
          }}
          disabled={startDate === null && endDate === null}
        >
          恢复完整区间
        </Button>
      </div>
      <div ref={domRef} className="h-[310px] w-full" />
      <div className="relative h-8" role="group" aria-label="图表日期范围">
        <div aria-hidden="true" className="absolute inset-x-2 top-1/2 h-1 -translate-y-1/2 rounded-full bg-line-strong">
          <div
            className="absolute inset-y-0 rounded-full bg-accent"
            style={{
              left: `${100 * startIndex / Math.max(lastIndex, 1)}%`,
              right: `${100 * (lastIndex - endIndex) / Math.max(lastIndex, 1)}%`,
            }}
          />
        </div>
        {[
          { label: "起始日期", value: startIndex, lower: 0, upper: endIndex, setDate: setStartDate },
          { label: "结束日期", value: endIndex, lower: startIndex, upper: lastIndex, setDate: setEndDate },
        ].map(({ label, value, lower, upper, setDate }) => (
          <input
            key={label}
            aria-label={label}
            aria-valuetext={fullSeries[value]?.trade_date}
            type="range"
            min={0}
            max={lastIndex}
            value={value}
            disabled={lastIndex === 0}
            onChange={(event) => {
              const index = Math.max(lower, Math.min(upper, event.currentTarget.valueAsNumber));
              setDate(fullSeries[index].trade_date);
            }}
            className="etf-range-thumb"
            style={{ zIndex: label === "起始日期" && startIndex === lastIndex ? 2 : 1 }}
          />
        ))}
      </div>
    </div>
  );
}

function HoldingsTimelineChart({
  timeline,
}: {
  timeline: NationalHoldingsTimelinePoint[];
}) {
  const domRef = useEChart(
    (t) => {
      if (timeline.length === 0) return null;
      const dyn = getDynamicChartPalette(t);
      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip({
          ...tooltipBounds,
          formatter: (params: unknown) => {
            const list = Array.isArray(params) ? params : [];
            const idx = list[0]?.dataIndex ?? 0;
            const pt = timeline[idx];
            if (!pt) return "";
            if (!pt.record_count) return `${pt.report_period} · 暂无披露记录`;
            return [
              `<div style="font-weight:600;margin-bottom:4px;color:${t.fgStrong}">${pt.report_period}</div>`,
              `<div style="color:${t.fg}">核心样本持仓市值：<b>${pt.total_mv_yi.toFixed(1)} 亿元</b> (${pt.stock_count}只 / ${pt.record_count}条)</div>`,
              `<div style="color:${t.up}">新进 ${pt.new_count} · 增持 ${pt.increase_count}</div>`,
              `<div style="color:${t.down}">减持 ${pt.decrease_count} · 不变 ${pt.unchanged_count}</div>`,
            ].join("");
          },
        }),
        legend: {
          top: 0,
          right: 8,
          textStyle: { color: t.muted, fontSize: 10 },
          itemWidth: 10,
        },
        grid: { left: 54, right: 44, top: 28, bottom: 24 },
        xAxis: {
          type: "category",
          data: timeline.map((p) => p.period_short),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.muted, fontSize: 10, fontFamily: t.fontMono },
        },
        yAxis: [
          {
            type: "value",
            scale: true,
            name: "市值(亿)",
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
            splitLine: { lineStyle: { color: dyn.gridLine } },
          },
          {
            type: "value",
            name: "变动次数",
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: "参考持仓市值(亿)",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.2,
            symbolSize: 5,
            lineStyle: { color: t.accent, width: 2 },
            areaStyle: { color: dyn.accentArea },
            data: timeline.map((p) => p.record_count ? p.total_mv_yi : null),
          },
          {
            name: "增持/新进",
            type: "bar",
            yAxisIndex: 1,
            barMaxWidth: 12,
            itemStyle: { color: t.up, opacity: 0.75 },
            data: timeline.map((p) => p.record_count ? p.increase_count + p.new_count : null),
          },
          {
            name: "减持",
            type: "bar",
            yAxisIndex: 1,
            barMaxWidth: 12,
            itemStyle: { color: t.down, opacity: 0.75 },
            data: timeline.map((p) => p.record_count ? p.decrease_count : null),
          },
        ],
      };
    },
    [timeline]
  );

  return <div ref={domRef} className="h-[150px] w-full" />;
}

export { type EtfSortField, type HoldSortField, type ChartPerspective, type WindowOption, lastEtfView, tooltipBounds, EtfLongTimelineChart, HoldingsTimelineChart };

export function useNationalEtfPageState() {
  const navigate = useNavigate();
  const [focusSymbol, setFocusSymbol] = useState(lastEtfView.focusSymbol);
  const [pageSection, setPageSection] = useState<"national" | "toolbox">("national");
  const [windowDays, setWindowDays] = useState(lastEtfView.windowDays);
  const [chartMode, setChartMode] = useState(lastEtfView.chartMode);
  const [viewMode, setViewMode] = useState(lastEtfView.viewMode);
  const [rightSubTab, setRightSubTab] = useState(lastEtfView.rightSubTab);
  const [category, setCategory] = useState(lastEtfView.category);
  const [reportPeriod, setReportPeriod] = useState(lastEtfView.reportPeriod);
  useEffect(() => {
    lastEtfView = { focusSymbol, windowDays, chartMode, viewMode, rightSubTab, category, reportPeriod };
  }, [focusSymbol, windowDays, chartMode, viewMode, rightSubTab, category, reportPeriod]);
  const queryClient = useQueryClient();
  const queryKey = ["national-etf", focusSymbol, windowDays] as const;
  const policy = useRefreshPolicy("national");
  const calibration = useMutation({
    mutationFn: async (key: typeof queryKey) => {
      const [, symbol, days] = key;
      await queryClient.cancelQueries({ queryKey: key, exact: true });
      return api.getNationalEtfOverview(symbol, "ALL", {
        windowDays: Number(days),
        reportPeriod: "ALL",
        refresh: true,
      });
    },
    onSuccess: (fresh, key) => queryClient.setQueryData(key, fresh),
    onError: (error) => toast.error(error.message || "数据校准失败"),
  });
  const etfQuery = useQuery({
    queryKey,
    enabled: !calibration.isPending,
    queryFn: ({ signal }) =>
      api.getNationalEtfOverview(focusSymbol, "ALL", {
        signal,
        windowDays: Number(windowDays),
        reportPeriod: "ALL",
      }),
    refetchInterval: (q) => {
      const bf = q.state.data?.history_coverage?.backfill_in_progress;
      if (bf) return 3500;
      return policy.intervalMs;
    },
    placeholderData: keepPreviousData,
  });

  const data = etfQuery.data;
  const sum = data?.summary;
  const mon = data?.intervention_monitor;
  const deep = data?.deep_analysis;
  const cov = data?.history_coverage;
  const focusEtf = data?.etf_matrix.find((e) => e.symbol === focusSymbol);
  const coreAnchorSyms = useMemo(
    () => (deep?.cost_anchors || []).map((a) => a.symbol),
    [deep?.cost_anchors]
  );
  const anchorWs = useMarketSocket(coreAnchorSyms);
  const etfMatrixMap = useMemo(() => {
    const m = new Map<string, BroadEtfItem>();
    for (const row of data?.etf_matrix || []) m.set(row.symbol, row);
    return m;
  }, [data?.etf_matrix]);

  const activeSeries = useMemo(() => {
    if (!data || etfQuery.isPlaceholderData) return [];
    if (chartMode === "index") return data.focus_index_series ?? [];
    if (chartMode === "all") return data.all_broad_series ?? [];
    return data.focus_series;
  }, [data, chartMode, etfQuery.isPlaceholderData]);

  const showSingleEtf = (symbol: string) => {
    setFocusSymbol(symbol);
    setChartMode("single");
  };
  const isRefreshing = etfQuery.isFetching || calibration.isPending;

  const etfSort = useTableSort<BroadEtfItem, EtfSortField>(
    data?.etf_matrix || [],
    useMemo(
      () => ({
        pct_chg: (r) => r.pct_chg,
        shares_yi: (r) => r.shares_yi,
        aum_yi: (r) => r.aum_yi,
        flow_1d: (r) => r.net_flow_1d,
        flow_5d: (r) => r.net_flow_5d,
        flow_20d: (r) => r.net_flow_20d,
      }),
      []
    ),
    null,
    "desc",
    "national-etf-matrix"
  );

  const maxFlow1d = useMemo(
    () => Math.max(1, ...(data?.etf_matrix || []).map((r) => Math.abs(r.net_flow_1d || 0))),
    [data?.etf_matrix]
  );

  const maxAggFlow1d = useMemo(
    () =>
      Math.max(1, ...(data?.index_aggregates || []).map((r) => Math.abs(r.net_flow_1d || 0))),
    [data?.index_aggregates]
  );

  const activeReportPeriod = reportPeriod === "ALL"
    ? "ALL"
    : data?.report_periods?.includes(reportPeriod) ? reportPeriod : data?.report_periods?.[0];
  const categoryHoldings = useMemo(
    () => (data?.national_holdings ?? []).filter(
      (holding) => category === "ALL" || holding.holder_category === category
    ),
    [data?.national_holdings, category]
  );
  const filteredHoldings = useMemo(
    () => categoryHoldings.filter(
      (holding) => activeReportPeriod === "ALL" || holding.report_period === activeReportPeriod
    ),
    [activeReportPeriod, categoryHoldings]
  );
  const holdingsTimeline = useMemo(() => {
    if (category === "ALL") return data?.holdings_timeline ?? [];
    return (data?.holdings_timeline ?? []).map((period) => {
      const rows = categoryHoldings.filter((holding) => holding.report_period === period.report_period);
      const count = (change: string) => rows.filter((holding) => holding.change_type === change).length;
      return {
        ...period,
        total_mv_yi: rows.reduce((sum, holding) => sum + holding.est_market_value_yi, 0),
        record_count: rows.length,
        stock_count: new Set(rows.map((holding) => holding.symbol)).size,
        new_count: count("新进"),
        increase_count: count("增持"),
        decrease_count: count("减持"),
        unchanged_count: count("不变"),
      };
    });
  }, [category, categoryHoldings, data?.holdings_timeline]);
  const hasHoldingsTimeline = holdingsTimeline.some((period) => period.record_count > 0);

  const holdSort = useTableSort<NationalHoldingItem, HoldSortField>(
    filteredHoldings,
    useMemo(
      () => ({
        shares: (h) => h.holding_shares_wan || 0,
        ratio: (h) => h.holding_ratio_pct,
        mv: (h) => h.est_market_value_yi,
      }),
      []
    ),
    null,
    "desc",
    "national-holdings"
  );

  const regimeColor =
    deep?.regime_tone === "bullish"
      ? "text-up"
      : deep?.regime_tone === "bearish"
        ? "text-down"
        : "text-accent";

  const chartTitle =
    chartMode === "all"
      ? "18大宽基全口径资金流"
      : chartMode === "index"
        ? `${focusEtf?.index_name || data?.focus_index_name || "沪深300"} 合并份额`
        : focusEtf
          ? `${focusEtf.name} (${focusEtf.symbol})`
          : focusSymbol;
  return { navigate, focusSymbol, setFocusSymbol, pageSection, setPageSection, windowDays, setWindowDays,
    chartMode, setChartMode, viewMode, setViewMode, rightSubTab, setRightSubTab, category,
    setCategory, reportPeriod, setReportPeriod, queryKey, calibration, etfQuery, data,
    sum, mon, deep, cov, focusEtf, anchorWs, etfMatrixMap, activeSeries, showSingleEtf,
    isRefreshing, etfSort, maxFlow1d, maxAggFlow1d, activeReportPeriod, holdingsTimeline,
    hasHoldingsTimeline, holdSort, regimeColor, chartTitle,
  } as const;
}
