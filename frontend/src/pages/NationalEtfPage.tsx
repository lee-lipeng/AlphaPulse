/**
 * 国家队深度动向推演、多季度持仓穿透与 18 大宽基 ETF 交易所真实份额长周期工作台（NationalEtfPage · v3.0）：
 * - 对齐沪深交易所 T-1 官方真实份额 × 官方单位净值（与东财/同花顺口径一致）；
 * - 支持近 3 月 / 半年 / 1 年 / 2 年长周期时间线自由切换、可调显示范围以及单品/同指数合并/全宽基三视角；
 * - 新增国家队深度动向推演模块（阶段周期识别、核心宽基波段成本锚与水位分位、疑似集体大额出手时间轴、风格结构拆解）；
 * - 国家队季报持仓穿透升级为近 8 季度多报告期切换 + 跨季持仓演变趋势图。
 */

import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BarChart3, Compass, RefreshCw } from "lucide-react";
import { MultiAssetToolboxPanel } from "../components/widgets/MultiAssetToolboxPanel";
import {
  AutoRefreshControl,
  Button,
  DataState,
  MicroBar,
  PageHeader,
  Panel,
  QuickSymActions,
  Segmented,
  SkeletonMetrics,
  SortableTh,
  interactiveRowProps,
  useTableSort,
} from "../components/ui/primitives";
import { useEChart } from "../hooks/useEChart";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../lib/chartTheme";
import { formatAmount, formatPct, trendClass } from "../lib/format";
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

export function NationalEtfPage() {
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

  return (
    <div className="space-y-4">
      <PageHeader
        title="国家队深度动向与宽基 ETF 资金流"
        meta={
          data
            ? `行情截至 ${data.as_of} · 沪深交易所官方份额截至 ${data.shares_as_of || "暂无披露数据"}${
                cov?.earliest_date
                  ? ` · 时间线 ${cov.earliest_date} ~ ${cov.latest_date} (${cov.available_days}日)`
                  : ""
              }${cov?.backfill_in_progress ? " · 正在后台补齐更长交易所历史…" : ""}`
            : "上交所/深交所官方日度份额、国家队行为周期推演与多季度持仓穿透"
        }
      >
        <div className="flex flex-wrap items-center gap-2">
          <Segmented
            size="sm"
            ariaLabel="国家队与多资产工具箱切换"
            value={pageSection}
            onChange={setPageSection}
            options={[
              { value: "national", label: "国家队与18宽基" },
              { value: "toolbox", label: "全天候ETF轮动与可转债" },
            ]}
          />
          {pageSection === "national" && (
            <>
              <Button
                size="sm"
                onClick={() => calibration.mutate(queryKey)}
                disabled={isRefreshing}
                title="向沪深交易所与数据中心重新校准最新份额、净值与季报持仓"
              >
                <RefreshCw className={`h-3 w-3 ${calibration.isPending ? "animate-spin" : ""}`} />
                校准数据
              </Button>
              <AutoRefreshControl
                page="national"
                updatedAt={etfQuery.dataUpdatedAt}
                isFetching={isRefreshing}
                onRefresh={() => {
                  if (!calibration.isPending) void etfQuery.refetch();
                }}
              />
            </>
          )}
        </div>
      </PageHeader>

      {pageSection === "toolbox" ? (
        <MultiAssetToolboxPanel />
      ) : (
      <DataState
        loading={etfQuery.isLoading && !data}
        error={!data ? etfQuery.error : null}
        onRetry={() => void etfQuery.refetch()}
        skeleton={<SkeletonMetrics cols={6} />}
      >
        {sum && mon && (
          <section className="panel overflow-hidden">
            <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-3 lg:grid-cols-6">
              <div className="min-w-0 bg-panel px-3 py-2.5">
                <div className="truncate text-xs text-faint">18宽基总规模</div>
                <div className="num mt-1 whitespace-nowrap text-md font-semibold text-fg-strong">
                  {sum.total_aum_yi ? `${sum.total_aum_yi.toFixed(0)}亿` : "—"}
                </div>
              </div>
              <div className="min-w-0 bg-panel px-3 py-2.5">
                <div className="truncate text-xs text-faint">当日净申赎</div>
                <div
                  className={`num mt-1 whitespace-nowrap text-md font-semibold ${trendClass(sum.total_net_flow_1d)}`}
                >
                  {sum.total_net_flow_1d > 0 ? "+" : ""}
                  {formatAmount(sum.total_net_flow_1d)}
                </div>
              </div>
              <div className="min-w-0 bg-panel px-3 py-2.5">
                <div className="truncate text-xs text-faint">近5日净流</div>
                <div
                  className={`num mt-1 whitespace-nowrap text-md font-semibold ${trendClass(sum.total_net_flow_5d)}`}
                >
                  {sum.total_net_flow_5d > 0 ? "+" : ""}
                  {formatAmount(sum.total_net_flow_5d)}
                </div>
              </div>
              <div className="min-w-0 bg-panel px-3 py-2.5">
                <div className="truncate text-xs text-faint">近20日净流</div>
                <div
                  className={`num mt-1 whitespace-nowrap text-md font-semibold ${trendClass(sum.total_net_flow_20d || 0)}`}
                >
                  {sum.total_net_flow_20d != null
                    ? `${sum.total_net_flow_20d > 0 ? "+" : ""}${formatAmount(sum.total_net_flow_20d)}`
                    : "—"}
                </div>
              </div>
              <div className="min-w-0 bg-panel px-3 py-2">
                <div className="truncate text-xs text-faint">大盘 / 中小盘 5日</div>
                <div className="num mt-0.5 space-y-0.5 text-xs font-semibold leading-tight">
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-2xs font-normal text-faint">大盘</span>
                    <span className={trendClass(sum.large_cap_5d)}>
                      {sum.large_cap_5d > 0 ? "+" : ""}
                      {formatAmount(sum.large_cap_5d)}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-2xs font-normal text-faint">中小</span>
                    <span className={trendClass(sum.mid_small_5d)}>
                      {sum.mid_small_5d > 0 ? "+" : ""}
                      {formatAmount(sum.mid_small_5d)}
                    </span>
                  </div>
                </div>
              </div>
              <div className="min-w-0 bg-panel px-3 py-2.5">
                <div className="truncate text-xs text-faint">国家队行为阶段</div>
                <div className={`mt-1 truncate text-sm font-semibold ${regimeColor}`}>
                  {deep?.regime_phase || mon.alert_level}
                  <span className="num ml-1 text-2xs text-muted">
                    ({mon.overall_score.toFixed(0)}分)
                  </span>
                </div>
              </div>
            </div>
          </section>
        )}

        {/* 第一行：宽基真实份额矩阵 + 长周期双轴份额与净流图 */}
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <Panel
            fill
            className="min-h-[380px] min-w-0 xl:col-span-7 xl:max-h-[455px]"
            title="宽基 ETF 交易所真实份额与资金流矩阵"
            actions={
              <Segmented<"items" | "index_agg">
                size="sm"
                ariaLabel="宽基汇总模式"
                value={viewMode}
                onChange={setViewMode}
                options={[
                  { value: "items", label: "18只单品明细" },
                  { value: "index_agg", label: "按跟踪指数合并" },
                ]}
              />
            }
          >
            {viewMode === "index_agg" && data?.index_aggregates ? (
              <table className="dt">
                <thead>
                  <tr>
                    <th>跟踪指数</th>
                    <th>风格</th>
                    <th className="text-right">合计份额(亿份)</th>
                    <th className="text-right">合计规模(亿)</th>
                    <th className="text-right">当日合并净流</th>
                    <th className="text-right">5日合并净流</th>
                    <th className="text-right">20日合并净流</th>
                  </tr>
                </thead>
                <tbody>
                  {data.index_aggregates.map((ag) => (
                    <tr
                      key={ag.index_name}
                      {...interactiveRowProps(() => {
                        if (ag.lead_symbol) setFocusSymbol(ag.lead_symbol);
                        setChartMode("index");
                      })}
                      className="cursor-pointer"
                    >
                      <td className="whitespace-nowrap font-medium text-fg-strong">
                        {ag.index_name}{" "}
                        <span className="text-2xs text-faint">({ag.etf_count}只)</span>
                      </td>
                      <td className="whitespace-nowrap text-xs text-muted">{ag.style}</td>
                      <td className="num text-right text-fg">
                        {ag.total_shares_yi?.toFixed(2) ?? "—"}
                        {ag.shares_change_1d_yi != null && ag.shares_change_1d_yi !== 0 && (
                          <span
                            className={`ml-1 text-2xs ${trendClass(ag.shares_change_1d_yi)}`}
                          >
                            ({ag.shares_change_1d_yi > 0 ? "+" : ""}
                            {ag.shares_change_1d_yi.toFixed(1)})
                          </span>
                        )}
                      </td>
                      <td className="num text-right text-fg">{ag.total_aum_yi.toFixed(1)}</td>
                      <td className={`num text-right font-medium ${trendClass(ag.net_flow_1d)}`}>
                        <MicroBar value={ag.net_flow_1d} max={maxAggFlow1d}>
                          {ag.net_flow_1d > 0 ? "+" : ""}
                          {formatAmount(ag.net_flow_1d)}
                        </MicroBar>
                      </td>
                      <td className={`num text-right ${trendClass(ag.net_flow_5d)}`}>
                        {ag.net_flow_5d > 0 ? "+" : ""}
                        {formatAmount(ag.net_flow_5d)}
                      </td>
                      <td className={`num text-right ${trendClass(ag.net_flow_20d)}`}>
                        {ag.net_flow_20d > 0 ? "+" : ""}
                        {formatAmount(ag.net_flow_20d)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <table className="dt">
                <thead>
                  <tr>
                    <th className="px-2">宽基 ETF / 溢价</th>
                    <SortableTh
                      label="现价 / 涨跌"
                      field="pct_chg"
                      activeKey={etfSort.sortKey}
                      direction={etfSort.sortDir}
                      onToggle={etfSort.toggleSort}
                      className="px-1.5"
                    />
                    <SortableTh
                      label="份额(亿)"
                      field="shares_yi"
                      activeKey={etfSort.sortKey}
                      direction={etfSort.sortDir}
                      onToggle={etfSort.toggleSort}
                      className="px-1.5"
                    />
                    <SortableTh
                      label="规模"
                      field="aum_yi"
                      activeKey={etfSort.sortKey}
                      direction={etfSort.sortDir}
                      onToggle={etfSort.toggleSort}
                      className="px-1.5"
                    />
                    <SortableTh
                      label="当日净流"
                      field="flow_1d"
                      activeKey={etfSort.sortKey}
                      direction={etfSort.sortDir}
                      onToggle={etfSort.toggleSort}
                      className="px-1.5"
                    />
                    <SortableTh
                      label="5日净流"
                      field="flow_5d"
                      activeKey={etfSort.sortKey}
                      direction={etfSort.sortDir}
                      onToggle={etfSort.toggleSort}
                      className="px-1.5"
                    />
                    <SortableTh
                      label="20日净流"
                      field="flow_20d"
                      activeKey={etfSort.sortKey}
                      direction={etfSort.sortDir}
                      onToggle={etfSort.toggleSort}
                      className="px-1.5"
                    />
                  </tr>
                </thead>
                <tbody>
                  {etfSort.sortedRows.map((row) => {
                    const selected = row.symbol === focusSymbol;
                    const prem = row.premium_rate_pct ?? row.iopv_premium_pct;
                    const shChg = row.shares_change_1d_yi;
                    return (
                      <tr
                        key={row.symbol}
                        {...interactiveRowProps(() => showSingleEtf(row.symbol))}
                        className={`cursor-pointer ${selected ? "bg-raised" : ""}`}
                      >
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <div className="flex items-center gap-1.5">
                            <span className="font-medium text-fg-strong">{row.name}</span>
                            {row.national_core && (
                              <span className="tag text-2xs text-accent">护盘锚</span>
                            )}
                          </div>
                          <div className="mt-0.5 flex items-center gap-1.5 text-2xs text-faint">
                            <span className="num">{row.symbol}</span>
                            <span>·</span>
                            <span>{row.index_name}</span>
                            {prem != null && (
                              <span className={`num ${trendClass(prem)}`}>
                                (溢{prem > 0 ? "+" : ""}
                                {prem.toFixed(2)}%)
                              </span>
                            )}
                          </div>
                        </td>
                        <td
                          className={`num px-1.5 whitespace-nowrap text-right ${trendClass(
                            row.pct_chg
                          )}`}
                        >
                          <div>{row.price.toFixed(3)}</div>
                          <div className="text-2xs">{formatPct(row.pct_chg)}</div>
                        </td>
                        <td className="num px-1.5 whitespace-nowrap text-right text-fg">
                          <div>{row.shares_yi.toFixed(2)}</div>
                          {shChg != null && (
                            <div className={`text-2xs ${trendClass(shChg)}`}>
                              {shChg > 0 ? "+" : ""}
                              {shChg.toFixed(2)}
                            </div>
                          )}
                        </td>
                        <td className="num px-1.5 whitespace-nowrap text-right text-fg">
                          {row.aum_yi.toFixed(1)}
                        </td>
                        <td
                          className={`num px-1.5 whitespace-nowrap text-right font-medium ${trendClass(
                            row.net_flow_1d
                          )}`}
                        >
                          <MicroBar value={row.net_flow_1d} max={maxFlow1d}>
                            {row.net_flow_1d > 0 ? "+" : ""}
                            {formatAmount(row.net_flow_1d)}
                          </MicroBar>
                        </td>
                        <td
                          className={`num px-1.5 whitespace-nowrap text-right ${trendClass(
                            row.net_flow_5d
                          )}`}
                        >
                          {row.net_flow_5d > 0 ? "+" : ""}
                          {formatAmount(row.net_flow_5d)}
                        </td>
                        <td
                          className={`num px-1.5 whitespace-nowrap text-right ${trendClass(
                            row.net_flow_20d
                          )}`}
                        >
                          {row.net_flow_20d > 0 ? "+" : ""}
                          {formatAmount(row.net_flow_20d)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </Panel>

          <Panel
            className="min-w-0 xl:col-span-5"
            title={chartTitle}
            meta={
              activeSeries.length > 0
                ? `${activeSeries[0].trade_date} ~ ${activeSeries[activeSeries.length - 1].trade_date} · ${activeSeries.length} 个交易日${
                    cov?.backfill_in_progress ? "（历史补齐中…）" : ""
                  }`
                : undefined
            }
            actions={
              <div className="flex items-center gap-1">
                <Button
                  size="sm"
                  onClick={() => navigate(`/trend?symbol=${encodeURIComponent(focusSymbol)}`)}
                >
                  <Compass className="h-3 w-3 text-accent" />
                  左右侧
                </Button>
                <Button
                  size="sm"
                  onClick={() => navigate(`/technical/${encodeURIComponent(focusSymbol)}`)}
                >
                  <BarChart3 className="h-3 w-3 text-accent" />
                  日K线
                </Button>
              </div>
            }
            bodyClassName="p-3 space-y-2.5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Segmented<ChartPerspective>
                size="sm"
                ariaLabel="图表观察维度"
                value={chartMode}
                onChange={setChartMode}
                options={[
                  { value: "single", label: "单品份额" },
                  { value: "index", label: "同指数合并" },
                  { value: "all", label: "18宽基合计" },
                ]}
              />
              <Segmented<WindowOption>
                size="sm"
                ariaLabel="历史时间窗口"
                value={windowDays}
                onChange={setWindowDays}
                options={[
                  { value: "60", label: "近3月" },
                  { value: "120", label: "近半年" },
                  { value: "250", label: "近1年" },
                  { value: "500", label: "近2年" },
                ]}
              />
            </div>
            {activeSeries.length > 0 ? (
              <EtfLongTimelineChart
                series={activeSeries}
                title={focusEtf?.index_name || focusSymbol}
                mode={chartMode}
                resetKey={windowDays}
              />
            ) : (
              <div className="grid h-[310px] place-items-center text-sm text-muted" role="status">
                {etfQuery.isFetching ? "正在加载份额时间线…" : "当前视角暂无份额历史"}
              </div>
            )}
          </Panel>
        </div>

        {/* 第二行：国家队深度动向推演（波段成本锚 + 风格偏好） + 疑似大额出手时间轴/三因子监测 */}
        {deep && (
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
            <Panel
              className="min-w-0 xl:col-span-7"
              title="国家队深度动向推演 · 成本锚、水位分位与风格偏好"
              meta={`核心8大护盘锚总规模 ${deep.core_aum_yi.toFixed(0)} 亿 · 平均水位 ${deep.avg_position_pct.toFixed(1)}% · 估算浮盈 ${deep.avg_floating_pnl_pct > 0 ? "+" : ""}${deep.avg_floating_pnl_pct.toFixed(2)}%`}
              bodyClassName="p-3.5 space-y-3"
            >
              {/* 阶段研判与核心要点 */}
              <div className="rounded-[3px] border border-line bg-canvas px-3 py-2.5 text-xs space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className={`text-sm font-semibold ${regimeColor}`}>
                      {deep.regime_phase}
                    </span>
                    <span className="tag text-2xs">{deep.style_verdict}</span>
                  </div>
                  <div className="num flex items-center gap-2.5 text-muted">
                    <span>
                      核心5日{" "}
                      <b className={trendClass(deep.core_flow_5d_yi)}>
                        {deep.core_flow_5d_yi > 0 ? "+" : ""}
                        {deep.core_flow_5d_yi.toFixed(1)}亿
                      </b>
                    </span>
                    <span>
                      20日{" "}
                      <b className={trendClass(deep.core_flow_20d_yi)}>
                        {deep.core_flow_20d_yi > 0 ? "+" : ""}
                        {deep.core_flow_20d_yi.toFixed(1)}亿
                      </b>
                    </span>
                    <span>
                      60日{" "}
                      <b className={trendClass(deep.core_flow_60d_yi)}>
                        {deep.core_flow_60d_yi > 0 ? "+" : ""}
                        {deep.core_flow_60d_yi.toFixed(1)}亿
                      </b>
                    </span>
                  </div>
                </div>
                <ul className="space-y-1 text-muted leading-relaxed">
                  {deep.insights.map((line, i) => (
                    <li key={i}>{line}</li>
                  ))}
                </ul>
              </div>

              {/* 8只核心护盘锚波段成本与水位表 */}
              <div className="overflow-x-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th>核心护盘锚</th>
                      <th className="text-right">现份额 [区间低~高]</th>
                      <th className="text-right">仓位水位</th>
                      <th className="text-right">本轮估算成本 / 现净值</th>
                      <th className="text-right">估算浮盈亏</th>
                      <th>动向判定</th>
                    </tr>
                  </thead>
                  <tbody>
                    {deep.cost_anchors.map((a) => (
                      <tr
                        key={a.symbol}
                        {...interactiveRowProps(() => {
                          setFocusSymbol(a.symbol);
                          setChartMode("single");
                        })}
                        className="cursor-pointer"
                      >
                        <td className="whitespace-nowrap font-medium text-fg-strong">
                          {a.name}{" "}
                          <span className="num text-2xs text-faint">{a.symbol.slice(0, 6)}</span>
                        </td>
                        <td
                          className="num whitespace-nowrap text-right text-fg"
                          title={`谷底 ${a.min_shares_yi.toFixed(1)}亿(${a.min_date}) · 峰值 ${a.max_shares_yi.toFixed(1)}亿(${a.max_date}) · 低点以来净流 ${a.wave_net_flow_yi > 0 ? "+" : ""}${a.wave_net_flow_yi.toFixed(1)}亿`}
                        >
                          {a.current_shares_yi.toFixed(1)}亿{" "}
                          <span className="text-2xs text-faint">
                            [{a.min_shares_yi.toFixed(0)}~{a.max_shares_yi.toFixed(0)}]
                          </span>
                        </td>
                        <td className="num whitespace-nowrap text-right">
                          <div className="inline-flex items-center gap-1.5">
                            <div className="h-1.5 w-14 overflow-hidden rounded-full bg-raised">
                              <div
                                className="h-full bg-accent"
                                style={{ width: `${Math.min(100, Math.max(2, a.position_pct))}%` }}
                              />
                            </div>
                            <span className="text-fg">{a.position_pct.toFixed(0)}%</span>
                          </div>
                        </td>
                        <td className="num whitespace-nowrap text-right text-fg">
                          {a.est_cost_nav.toFixed(4)} /{" "}
                          <span className="text-muted">{a.current_nav.toFixed(4)}</span>
                        </td>
                        <td
                          className={`num whitespace-nowrap text-right font-medium ${trendClass(
                            a.floating_pnl_pct
                          )}`}
                        >
                          {a.floating_pnl_pct > 0 ? "+" : ""}
                          {a.floating_pnl_pct.toFixed(2)}%
                        </td>
                        <td className="whitespace-nowrap">
                          <span
                            className="tag text-2xs"
                            style={{
                              color:
                                a.action_tag === "持续回补" || a.action_tag === "近期增持"
                                  ? "var(--color-up)"
                                  : a.action_tag === "有序减仓" || a.action_tag === "近期流出"
                                    ? "var(--color-down)"
                                    : undefined,
                            }}
                          >
                            {a.action_tag}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* 风格资金结构对比 */}
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {deep.style_preference.map((sp) => (
                  <div
                    key={sp.group}
                    className="rounded-[3px] border border-line bg-canvas px-2.5 py-2 text-xs"
                  >
                    <div className="truncate font-medium text-fg-strong">{sp.group}</div>
                    <div className="num mt-1 flex items-center justify-between text-2xs text-muted">
                      <span>20日净流</span>
                      <span className={`font-semibold ${trendClass(sp.flow_20d_yi)}`}>
                        {sp.flow_20d_yi > 0 ? "+" : ""}
                        {sp.flow_20d_yi.toFixed(1)}亿
                      </span>
                    </div>
                    <div className="num flex items-center justify-between text-2xs text-faint">
                      <span>60日 / 规模</span>
                      <span>
                        <span className={trendClass(sp.flow_60d_yi)}>
                          {sp.flow_60d_yi > 0 ? "+" : ""}
                          {sp.flow_60d_yi.toFixed(0)}亿
                        </span>{" "}
                        / {sp.aum_yi.toFixed(0)}亿
                      </span>
                    </div>
                  </div>
                ))}
              </div>

              <p className="border-t border-line pt-2 text-2xs leading-relaxed text-faint">
                {deep.methodology_note}
              </p>
            </Panel>

            <Panel
              className="min-w-0 xl:col-span-5"
              title={
                rightSubTab === "events"
                  ? "疑似国家队大额出手时间轴"
                  : "三因子疑似护盘盘面监测"
              }
              actions={
                <Segmented<"events" | "factors">
                  size="sm"
                  ariaLabel="护盘监测视角"
                  value={rightSubTab}
                  onChange={setRightSubTab}
                  options={[
                    { value: "events", label: "大额出手时间轴" },
                    { value: "factors", label: "盘面三因子" },
                  ]}
                />
              }
              bodyClassName="p-3.5"
            >
              {rightSubTab === "events" ? (
                <div className="space-y-2.5">
                  <div className="text-xs text-muted">
                    自动扫描窗口内 8 只核心护盘锚单日异常净申赎事件（识别逆势托底、集体回补与逢高派发节点）。
                  </div>
                  {deep.intervention_events.length === 0 ? (
                    <div className="py-8 text-center text-xs text-faint">
                      当前观察窗口内暂未检测到超阈值集体大额异常申赎日。
                    </div>
                  ) : (
                    <div className="max-h-[360px] overflow-y-auto">
                      <table className="dt">
                        <thead>
                          <tr>
                            <th>日期</th>
                            <th>事件判定</th>
                            <th className="text-right">核心净流(亿)</th>
                            <th className="text-right">同步/涨跌</th>
                            <th>主力标的</th>
                          </tr>
                        </thead>
                        <tbody>
                          {deep.intervention_events.map((ev) => (
                            <tr
                              key={ev.trade_date}
                              {...(ev.lead_symbol
                                ? interactiveRowProps(() => showSingleEtf(ev.lead_symbol!))
                                : {})}
                              className={ev.lead_symbol ? "cursor-pointer" : undefined}
                              title={
                                ev.lead_symbol
                                  ? `点击切换主图至当日主力标的 ${ev.lead_etf} (${ev.lead_symbol})`
                                  : undefined
                              }
                            >
                              <td className="num whitespace-nowrap text-xs text-fg">
                                {ev.trade_date}
                              </td>
                              <td className="whitespace-nowrap">
                                <span
                                  className="tag text-2xs"
                                  style={{
                                    color:
                                      ev.direction === "inflow"
                                        ? "var(--color-up)"
                                        : "var(--color-down)",
                                    borderColor:
                                      ev.direction === "inflow"
                                        ? "var(--color-up)"
                                        : "var(--color-down)",
                                  }}
                                >
                                  {ev.event_type}
                                </span>
                              </td>
                              <td
                                className={`num whitespace-nowrap text-right font-semibold ${trendClass(
                                  ev.core_net_flow_yi
                                )}`}
                              >
                                {ev.core_net_flow_yi > 0 ? "+" : ""}
                                {ev.core_net_flow_yi.toFixed(1)}
                              </td>
                              <td className="num whitespace-nowrap text-right text-2xs text-muted">
                                {ev.sync_etf_count}/{ev.total_core_count}只 ·{" "}
                                <span className={trendClass(ev.avg_etf_pct)}>
                                  {ev.avg_etf_pct > 0 ? "+" : ""}
                                  {ev.avg_etf_pct.toFixed(1)}%
                                </span>
                              </td>
                              <td className="truncate max-w-[110px] text-2xs text-muted">
                                {ev.lead_etf}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              ) : (
                mon && (
                  <div className="space-y-3">
                    <div className="rounded-[3px] border border-line bg-canvas px-3 py-2.5 text-sm">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-fg-strong">{mon.alert_level}</span>
                        <span className="num text-md font-semibold text-accent">
                          综合分 {mon.overall_score.toFixed(1)} / 100
                        </span>
                      </div>
                      <p className="mt-1 text-xs text-muted">{mon.summary}</p>
                    </div>

                    <div className="overflow-x-auto">
                      <table className="dt">
                        <thead>
                          <tr>
                            <th>核心监测宽基</th>
                            <th className="text-right">量能(50%)</th>
                            <th className="text-right">方向(20%)</th>
                            <th className="text-right">份额(30%)</th>
                            <th className="text-right">综合分</th>
                          </tr>
                        </thead>
                        <tbody>
                          {mon.core_etfs.map((c) => (
                            <tr
                              key={c.symbol}
                              {...interactiveRowProps(() => showSingleEtf(c.symbol))}
                              className="cursor-pointer"
                            >
                              <td className="whitespace-nowrap font-medium text-fg-strong">
                                {c.name}{" "}
                                <span className="num text-2xs text-faint">
                                  (全天{c.vol_multiple_20d.toFixed(1)}x
                                  {c.tail_surge_multiple != null
                                    ? `·尾盘${c.tail_surge_multiple.toFixed(1)}x`
                                    : ""}
                                  )
                                </span>
                              </td>
                              <td className="num text-right text-fg">
                                {c.volume_factor.toFixed(0)}
                              </td>
                              <td className="num text-right text-fg">
                                {c.direction_factor.toFixed(0)}
                              </td>
                              <td className="num text-right text-fg">
                                {c.share_factor.toFixed(0)}
                              </td>
                              <td className="num text-right font-semibold text-accent">
                                {c.composite_score.toFixed(1)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    <p className="border-t border-line pt-2 text-2xs leading-relaxed text-faint">
                      {mon.disclaimer}
                    </p>
                  </div>
                )
              )}
            </Panel>
          </div>
        )}

        {/* 第三行：国家队多季度公开持仓穿透与跨季演变 */}
        <Panel
          title="国家队多季度公开持仓穿透（覆盖近 8 个财报季）"
          meta={
            activeReportPeriod
              ? `当前报告期：${activeReportPeriod === "ALL" ? "全部已同步报告期" : activeReportPeriod} · 共 ${holdSort.sortedRows.length} 条记录`
              : "直连东财数据中心十大流通股东多季度穿透"
          }
          actions={
            <div className="flex flex-wrap items-center gap-1.5">
              {data?.report_periods && data.report_periods.length > 0 && (
                <select
                  aria-label="选择财报报告期"
                  value={reportPeriod === "LATEST" ? "LATEST" : activeReportPeriod ?? "LATEST"}
                  onChange={(e) => setReportPeriod(e.target.value)}
                  className="h-7 rounded-[3px] border border-line bg-canvas px-2 text-xs text-fg focus:border-accent focus:outline-none"
                >
                  <option value="LATEST">
                    最新报告期 ({data.report_periods[0]?.split(" ")[0]})
                  </option>
                  {data.report_periods.map((rp) => (
                    <option key={rp} value={rp}>
                      {rp}
                    </option>
                  ))}
                  <option value="ALL">全部报告期汇总</option>
                </select>
              )}
              <div className="flex flex-wrap items-center gap-1">
                {(data?.holder_categories || ["ALL"]).map((cat) => (
                  <Button
                    key={cat}
                    size="sm"
                    variant={category === cat ? "primary" : "default"}
                    onClick={() => setCategory(cat)}
                  >
                    {cat === "ALL" ? "全部机构" : cat}
                  </Button>
                ))}
              </div>
            </div>
          }
          bodyClassName="space-y-3 p-3.5"
        >
          {holdingsTimeline.length > 0 && (
            <div className="rounded-[3px] border border-line bg-canvas p-2.5">
              <div className="mb-1 flex flex-wrap items-center justify-between gap-1 text-xs text-muted">
                <span>{category === "ALL" ? "全部机构" : category} · 跨季度公开持仓趋势</span>
                <span className="num text-2xs text-faint">
                  {holdingsTimeline[0].period_short} 至 {holdingsTimeline[holdingsTimeline.length - 1].period_short}
                </span>
              </div>
              {hasHoldingsTimeline ? (
                <HoldingsTimelineChart timeline={holdingsTimeline} />
              ) : (
                <p className="py-4 text-center text-xs text-muted">已同步的报告期内暂无该机构的披露记录</p>
              )}
            </div>
          )}

          <div className="max-h-[380px] overflow-auto">
            <table className="dt">
              <thead>
                <tr>
                  <th>重仓标的</th>
                  <th>报告期</th>
                  <th>机构归类</th>
                  <th>公开持仓主体</th>
                  <SortableTh
                    label="持股(万股)"
                    field="shares"
                    activeKey={holdSort.sortKey}
                    direction={holdSort.sortDir}
                    onToggle={holdSort.toggleSort}
                  />
                  <SortableTh
                    label="占流通比%"
                    field="ratio"
                    activeKey={holdSort.sortKey}
                    direction={holdSort.sortDir}
                    onToggle={holdSort.toggleSort}
                  />
                  <SortableTh
                    label="参考市值(亿)"
                    field="mv"
                    activeKey={holdSort.sortKey}
                    direction={holdSort.sortDir}
                    onToggle={holdSort.toggleSort}
                  />
                  <th>季度变动明细</th>
                </tr>
              </thead>
              <tbody>
                {holdSort.sortedRows.length === 0 && (
                  <tr>
                    <td colSpan={8} className="py-6 text-center text-sm text-muted">
                      {data?.holdings_status === "unavailable"
                        ? "暂未取得公开持仓数据"
                        : "所选报告期和机构暂无披露记录"}
                    </td>
                  </tr>
                )}
                {holdSort.sortedRows.map((h, i) => (
                  <tr
                    key={`${h.symbol}-${h.report_period}-${i}`}
                    {...interactiveRowProps(() =>
                      navigate(`/technical/${encodeURIComponent(h.symbol)}`)
                    )}
                    className="group cursor-pointer"
                  >
                    <td className="whitespace-nowrap">
                      <div className="relative flex items-center gap-1.5">
                        <span className="font-medium text-fg-strong">{h.name}</span>
                        <span className="num text-xs text-faint">{h.symbol}</span>
                        <QuickSymActions symbol={h.symbol} overlay />
                      </div>
                    </td>
                    <td className="num whitespace-nowrap text-xs text-muted">
                      {h.report_period.split(" ")[0]}
                    </td>
                    <td className="whitespace-nowrap">
                      <span className="tag">{h.holder_category}</span>
                    </td>
                    <td className="max-w-[260px] text-xs leading-snug text-muted">
                      <span className="line-clamp-2" title={h.holder_name}>
                        {h.holder_name}
                      </span>
                    </td>
                    <td className="num text-right text-fg">
                      {h.holding_shares_wan ? h.holding_shares_wan.toFixed(1) : "—"}
                    </td>
                    <td className="num text-right text-fg">{h.holding_ratio_pct.toFixed(2)}%</td>
                    <td className="num text-right font-medium text-fg-strong">
                      {h.est_market_value_yi.toFixed(1)}
                    </td>
                    <td className="whitespace-nowrap">
                      <span
                        className="tag text-2xs"
                        style={{
                          color:
                            h.change_type === "新进" || h.change_type === "增持"
                              ? "var(--color-up)"
                              : h.change_type === "减持"
                                ? "var(--color-down)"
                                : undefined,
                          borderColor:
                            h.change_type === "新进" || h.change_type === "增持"
                              ? "var(--color-up)"
                              : h.change_type === "减持"
                                ? "var(--color-down)"
                                : undefined,
                        }}
                      >
                        {h.change_desc || h.change_type}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      </DataState>
      )}
    </div>
  );
}
