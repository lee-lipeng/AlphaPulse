/**
 * 趋势周期、市场宽度、风格轮动与左侧/右侧双视角交易分析工作台（TrendSidesPage, FR-06 & FR-09 · v2.0）：
 * - 双 ECharts 图表统一迁移至 useEChart + chartTheme，零硬编码色值；
 * - 接入 TanStack Query 与 AbortSignal 防竞态：快速点击风格宽基或快捷标的时丢弃过期请求；
 * - 风险徽章与防接飞刀熔断横幅采用系统语义色（danger / warn / ok）。
 */

import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { AlertTriangle, BarChart3, Bot, Search } from "lucide-react";
import {
  AutoRefreshControl,
  Button,
  DataState,
  Input,
  MicroBar,
  PageHeader,
  Panel,
  SkeletonMetrics,
  Tooltip,
  interactiveRowProps,
} from "../components/ui/primitives";
import { MarketCycleResonanceCard } from "../components/widgets/MarketCycleResonanceCard";
import { useEChart } from "../hooks/useEChart";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import {
  buildChartTooltip,
  getDynamicChartPalette,
} from "../lib/chartTheme";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../lib/format";
import { validateSymbolCode } from "../lib/validation";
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

export function TrendSidesPage() {
  const navigate = useNavigate();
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

  return (
    <div className="space-y-4">
      <PageHeader
        title="大盘趋势与行业板块"
        meta={
          trend
            ? `截至 ${trend.as_of} · 多指数趋势周期与宽度${
                trend.lake_hydration && trend.lake_hydration.covered_count > 0
                  ? ` · 本地水化 ${trend.lake_hydration.mature_count}/${trend.lake_hydration.covered_count} (${trend.lake_hydration.progress_pct.toFixed(0)}%)`
                  : ""
              }`
            : "市场宏观趋势周期与个股左右侧交易决策分析"
        }
      >
        <AutoRefreshControl
          page="trend"
          updatedAt={trendQuery.dataUpdatedAt}
          isFetching={trendQuery.isFetching || lrQuery.isFetching}
          onRefresh={() => {
            void trendQuery.refetch();
            void lrQuery.refetch();
          }}
        />
      </PageHeader>

      <DataState
        loading={trendQuery.isLoading && !trend}
        error={!trend ? trendQuery.error : null}
        onRetry={() => void trendQuery.refetch()}
        skeleton={<SkeletonMetrics cols={6} />}
      >
        {trend && b && (
          <section className="panel panel-hero overflow-hidden">
            <div className="grid grid-cols-2 gap-px bg-line @[580px]/main:grid-cols-3 @[960px]/main:grid-cols-6">
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">大盘周期定调</div>
                <div className="mt-1 text-md font-semibold text-fg-strong">
                  {trend.market_regime}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">上证趋势阶段</div>
                <div className="mt-1 text-md font-semibold text-accent">{trend.sh_phase}</div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">当前领涨风格</div>
                <div className="mt-1 text-md font-semibold text-fg-strong">
                  {trend.leading_style}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">
                  站上 MA20 宽度 {b.sample_count ? `(${b.sample_count}只)` : ""}
                </div>
                <div className="num mt-1 text-lg font-semibold text-fg-strong">
                  {b.pct_above_ma20 != null ? `${b.pct_above_ma20.toFixed(1)}%` : "—"}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">站上 MA60 / MA250</div>
                <div className="num mt-1 text-md font-semibold text-fg">
                  {b.pct_above_ma60 != null ? `${b.pct_above_ma60.toFixed(0)}%` : "—"} /{" "}
                  {b.pct_above_ma250 != null ? `${b.pct_above_ma250.toFixed(0)}%` : "—"}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">20日新高-新低 (NH-NL)</div>
                <div className={`num mt-1 text-lg font-semibold ${trendClass(b.nh_nl_diff)}`}>
                  {b.nh_nl_diff > 0 ? `+${b.nh_nl_diff}` : b.nh_nl_diff}{" "}
                  <span className="text-xs font-normal text-faint">
                    ({b.nh_count}/{b.nl_count})
                  </span>
                </div>
              </div>
            </div>

            {trend.macro_overview && (
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line bg-canvas px-3.5 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-4">
                  {trend.macro_overview.erp?.erp_pct != null && (
                    <span>
                      沪深300 ERP：
                      <strong className="num text-accent">
                        {trend.macro_overview.erp.erp_pct.toFixed(2)}%
                      </strong>
                      {trend.macro_overview.erp.percentile_5y != null && (
                        <span className="num ml-1 text-muted">
                          (近5年 {trend.macro_overview.erp.percentile_5y.toFixed(0)}% 分位 ·{" "}
                          {trend.macro_overview.erp.regime})
                        </span>
                      )}
                    </span>
                  )}
                  <span className="text-muted">
                    跨资产：
                    <strong className="text-fg-strong">
                      {trend.macro_overview.stock_bond_seesaw.regime}
                    </strong>
                  </span>
                </div>
                {trend.macro_overview.futures_basis.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2.5">
                    {trend.macro_overview.futures_basis.map((fb) => (
                      <span
                        key={fb.contract}
                        className="num text-xs"
                        title={`${fb.name}: 期指 ${fb.futures_price} vs 现货 ${fb.spot_price} (${fb.status})`}
                      >
                        <span className="text-muted">{fb.contract}</span>{" "}
                        <span className={trendClass(fb.basis_points)}>
                          {fb.basis_points > 0 ? `+${fb.basis_points}` : fb.basis_points} (年化
                          {fb.annualized_basis_pct > 0 ? "+" : ""}
                          {fb.annualized_basis_pct}%)
                        </span>
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}
          </section>
        )}

        {/* 跨市场五维周期顶底共振温度计 */}
        <MarketCycleResonanceCard />

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <Panel
            className="xl:col-span-7"
            title="核心指数趋势周期坐标"
            meta="MA20 / MA60 / MA250 结构与 20 日乖离"
          >
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>指数</th>
                    <th className="text-right">最新点位</th>
                    <th className="text-right">5日 / 20日</th>
                    <th className="text-right">MA20</th>
                    <th className="text-right">MA60</th>
                    <th className="text-right">BIAS20</th>
                    <th>趋势周期</th>
                  </tr>
                </thead>
                <tbody>
                  {(trend?.index_trends || []).map((idx) => {
                    const missingBars = idx.close <= 0;
                    return (
                      <tr
                        key={idx.symbol}
                        {...interactiveRowProps(() =>
                          navigate(`/technical/${encodeURIComponent(idx.symbol)}`)
                        )}
                        className="cursor-pointer"
                      >
                        <td className="whitespace-nowrap">
                          <span className="font-medium text-fg-strong">{idx.name}</span>{" "}
                          <span className="num text-xs text-faint">{idx.symbol}</span>
                        </td>
                        <td className="num text-right font-medium text-fg-strong">
                          {missingBars ? <span className="text-faint">—</span> : idx.close.toFixed(2)}
                        </td>
                        <td className="num whitespace-nowrap text-right text-xs">
                          {missingBars ? (
                            <span className="text-faint">—</span>
                          ) : (
                            <>
                              <span className={trendClass(idx.ret_5d)}>{formatPct(idx.ret_5d)}</span>
                              <span className="mx-1 text-faint">/</span>
                              <span className={trendClass(idx.ret_20d)}>{formatPct(idx.ret_20d)}</span>
                            </>
                          )}
                        </td>
                        <td className="num text-right text-muted">
                          {missingBars ? "—" : idx.ma20.toFixed(1)}
                        </td>
                        <td className="num text-right text-muted">
                          {missingBars ? "—" : idx.ma60.toFixed(1)}
                        </td>
                        <td
                          className={`num text-right ${
                            missingBars ? "text-faint" : trendClass(idx.bias20)
                          }`}
                        >
                          {missingBars ? "—" : formatPct(idx.bias20)}
                        </td>
                        <td className="whitespace-nowrap">
                          {missingBars ? (
                            <span className="inline-flex items-center gap-1">
                              <span className="tag text-faint">{idx.phase}</span>
                              <Tooltip
                                align="right"
                                content="该指数历史日线样本不足 20 根，暂无法计算 MA20/MA60 趋势分期；可点击进入个股分析触发强制同步或前往市场全景执行全市场落湖。"
                              />
                            </span>
                          ) : (
                            <span className="tag">{idx.phase}</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Panel>

          <Panel
            className="xl:col-span-5"
            title="市场宽度演进"
            meta={b?.regime || "近30交易日站上均线占比"}
            bodyClassName="p-3"
          >
            <BreadthHistoryChart history={trend?.breadth_history || []} />
          </Panel>
        </div>

        {/* 四大风格轮动矩阵 */}
        <Panel title="市场风格轮动矩阵" meta="点击或按 Enter 立即在下方展开该宽基左右侧评测">
          <div className="overflow-x-auto">
            <table className="dt">
              <thead>
                <tr>
                  <th>风格类别</th>
                  <th>代表宽基 ETF</th>
                  <th className="text-right">现价</th>
                  <th className="text-right">5日涨跌</th>
                  <th className="text-right">20日涨跌</th>
                  <th className="text-right">60日涨跌</th>
                  <th className="text-right">20日相对沪深300超额</th>
                  <th>动量状态</th>
                </tr>
              </thead>
              <tbody>
                {(trend?.style_matrix || []).map((st) => (
                  <tr
                    key={st.symbol}
                    {...interactiveRowProps(() => selectTargetSymbol(st.symbol))}
                    className={`cursor-pointer ${
                      lrData?.symbol === st.symbol ? "bg-raised/80" : ""
                    }`}
                  >
                    <td className="whitespace-nowrap font-medium text-fg-strong">{st.style}</td>
                    <td className="whitespace-nowrap text-muted">
                      {st.name} <span className="num text-xs text-faint">{st.symbol}</span>
                    </td>
                    <td className="num text-right text-fg">{st.price.toFixed(3)}</td>
                    <td className={`num text-right ${trendClass(st.ret_5d)}`}>
                      {formatPct(st.ret_5d)}
                    </td>
                    <td className={`num text-right font-medium ${trendClass(st.ret_20d)}`}>
                      {formatPct(st.ret_20d)}
                    </td>
                    <td className={`num text-right ${trendClass(st.ret_60d)}`}>
                      {formatPct(st.ret_60d)}
                    </td>
                    <td className={`num text-right ${trendClass(st.rel_vs_hs300_20d)}`}>
                      {formatPct(st.rel_vs_hs300_20d)}
                    </td>
                    <td className="whitespace-nowrap">
                      <span className="tag">{st.momentum_tag}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>

        {/* OPT-24：30+ 核心行业 ECharts RRG 相对轮动四象限轨迹图 + 行业宽度与拥挤度排序表 */}
        {trend?.industry_rrg && trend.industry_rrg.length > 0 && (
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
            <Panel
              className="xl:col-span-6"
              title="行业 RRG 相对轮动四象限图（近5日轨迹）"
              meta="相对沪深300标准化强弱 · ★ 高亮刚从左上「改善」切入右上「领涨」新主线"
              bodyClassName="p-2"
            >
              <IndustryRrgChart items={trend.industry_rrg} />
            </Panel>

            <Panel
              className="xl:col-span-6"
              title="核心行业宽度与拥挤度排序"
              meta={`覆盖 ${trend.industry_rrg.length} 个行业 · 宽度 >85% 且成交占比处近60日极值提示「高拥挤防兑现」`}
            >
              <div className="max-h-[356px] overflow-y-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th>行业 (家数)</th>
                      <th className="text-right">站上 MA20 宽度</th>
                      <th className="text-right">成交占比 / 60日分位</th>
                      <th className="text-right">20日涨跌</th>
                      <th>RRG 象限 / 提示</th>
                    </tr>
                  </thead>
                  <tbody>
                    {trend.industry_rrg.map((row) => {
                      const qColor =
                        row.is_entering_leading
                          ? "var(--color-accent)"
                          : row.quadrant === "Leading"
                            ? "var(--color-up)"
                            : row.quadrant === "Weakening"
                              ? "var(--color-warn)"
                              : row.quadrant === "Improving"
                                ? "var(--color-ok)"
                                : "var(--color-muted)";
                      return (
                        <tr key={row.industry}>
                          <td className="whitespace-nowrap">
                            <span className="font-medium text-fg-strong">{row.industry}</span>
                            <span className="num ml-1 text-2xs text-faint">({row.stock_count})</span>
                          </td>
                          <td className="num whitespace-nowrap text-right">
                            <MicroBar
                              value={row.pct_above_ma20}
                              max={100}
                              tone={row.pct_above_ma20 > 85 ? "up" : "accent"}
                            >
                              {row.pct_above_ma20.toFixed(1)}%
                            </MicroBar>
                          </td>
                          <td className="num whitespace-nowrap text-right text-xs text-muted">
                            {row.turnover_share_pct > 0 ? (
                              <>
                                {row.turnover_share_pct.toFixed(2)}%{" "}
                                <span className="text-2xs text-faint">
                                  ({row.turnover_share_pct_rank_60d.toFixed(0)}%)
                                </span>
                              </>
                            ) : (
                              <span className="text-faint">—</span>
                            )}
                          </td>
                          <td className={`num whitespace-nowrap text-right ${trendClass(row.ret_20d)}`}>
                            {formatPct(row.ret_20d)}
                          </td>
                          <td className="whitespace-nowrap">
                            <div className="flex flex-wrap items-center gap-1">
                              <span
                                className="tag text-2xs"
                                style={{ borderColor: qColor, color: qColor }}
                              >
                                {row.is_entering_leading
                                  ? "★新切入领涨"
                                  : RRG_QUADRANT_LABEL[row.quadrant]}
                              </span>
                              {row.crowding_alert && (
                                <span
                                  className="tag text-2xs font-medium"
                                  style={{
                                    borderColor: "var(--color-warn)",
                                    color: "var(--color-warn)",
                                  }}
                                >
                                  {row.crowding_label || "高拥挤防兑现"}
                                </span>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </Panel>
          </div>
        )}
      </DataState>

      {/* 左侧交易 vs 右侧交易双视角分析器 */}
      <section ref={lrPanelRef} className="panel">
        <div className="panel-head flex-wrap gap-2 py-2">
          <div>
            <span className="panel-title">左侧交易 vs 右侧交易双视角分析引擎</span>
            <span className="ml-2 text-xs text-faint">
              支持 URL ?symbol= 深链直达，输入任意 A 股或 ETF 代码立即评测
            </span>
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              selectTargetSymbol(symbolInput);
            }}
            className="flex flex-wrap items-center gap-2"
          >
            <div className="flex flex-wrap items-center gap-1">
              {QUICK_PICKS.map((q) => (
                <Button
                  key={q.symbol}
                  size="sm"
                  variant={lrData?.symbol === q.symbol ? "primary" : "default"}
                  onClick={() => selectTargetSymbol(q.symbol)}
                >
                  {q.label}
                </Button>
              ))}
            </div>
            <div className="flex items-center gap-1.5">
              <Input
                controlSize="sm"
                mono
                value={symbolInput}
                onChange={(e) => setSymbolInput(e.target.value)}
                placeholder="输入代码如 688981"
                aria-label="左右侧评测证券代码"
                className="w-36"
              />
              <Button type="submit" size="sm" variant="primary" loading={lrQuery.isFetching}>
                {!lrQuery.isFetching && <Search className="h-3 w-3" />}
                评测
              </Button>
            </div>
          </form>
        </div>

        <DataState
          loading={lrQuery.isLoading && !lrData}
          error={lrQuery.error}
          onRetry={() => void lrQuery.refetch()}
          skeleton={<div className="p-6 text-center text-sm text-faint">正在计算六维评分…</div>}
        >
          {lrData && (
            <div className="space-y-4 p-4">
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-[3px] border border-line bg-canvas px-4 py-3">
                <div className="flex flex-wrap items-baseline gap-3">
                  <button
                    type="button"
                    onClick={() => navigate(`/technical/${encodeURIComponent(lrData.symbol)}`)}
                    className="text-lg font-semibold text-fg-strong hover:underline"
                  >
                    {lrData.name}
                  </button>
                  <span className="num text-sm text-faint">{lrData.symbol}</span>
                  <span className="tag">{lrData.theme}</span>
                  <span className={`num text-lg font-semibold ${trendClass(lrData.pct_chg)}`}>
                    {formatPrice(lrData.price, priceDigitsOf(lrData.symbol))} (
                    {formatPct(lrData.pct_chg)})
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-2 text-sm">
                  {lrData.risk_radar && (
                    <span
                      className="tag"
                      style={{ color: riskColor, borderColor: riskColor }}
                      title={lrData.risk_radar.summary}
                    >
                      {lrData.risk_radar.label}
                    </span>
                  )}
                  {lrData.position_sizing && lrData.position_sizing.suggested_shares > 0 && (
                    <span
                      className="num tag text-muted"
                      title="按 50 万参考本金、单笔 1.5% 最大风控预算测算建议开仓头寸"
                    >
                      以损定仓参考：{lrData.position_sizing.suggested_shares}股 (
                      {lrData.position_sizing.position_weight_pct}%)
                    </span>
                  )}
                  <span className="text-muted">综合定性：</span>
                  <span className="tag border-accent font-semibold text-accent">
                    {lrData.verdict}
                  </span>
                  <Button
                    size="sm"
                    onClick={() => navigate(`/technical/${encodeURIComponent(lrData.symbol)}`)}
                  >
                    <BarChart3 className="h-3 w-3 text-accent" />
                    日K与筹码
                  </Button>
                  <Button
                    size="sm"
                    onClick={() => navigate(`/agents?symbol=${encodeURIComponent(lrData.symbol)}`)}
                  >
                    <Bot className="h-3 w-3 text-accent" />
                    发起多空辩论
                  </Button>
                </div>
              </div>

              <p className="text-base text-muted">{lrData.verdict_detail}</p>

              {/* 防接飞刀硬熔断告警横幅（使用系统危险色而非上涨红） */}
              {lrData.left_side.knife_risk_triggered && (
                <div
                  role="alert"
                  className="flex items-start gap-2.5 rounded-[3px] border border-danger/50 bg-canvas px-3.5 py-2.5 text-sm text-fg-strong"
                >
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger" />
                  <div>
                    <div className="font-semibold text-danger">防接飞刀熔断机制已触发</div>
                    <ul className="mt-1 list-disc space-y-0.5 pl-4 text-fg">
                      {lrData.left_side.knife_warnings.map((w, i) => (
                        <li key={i}>{w}</li>
                      ))}
                    </ul>
                  </div>
                </div>
              )}

              <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                <div className="rounded-[3px] border border-line bg-canvas p-3.5 xl:col-span-4">
                  <div className="flex items-center justify-between border-b border-line pb-2">
                    <div>
                      <div className="text-base font-semibold text-fg-strong">
                        左侧交易视角（安全边际）
                      </div>
                      <div className="text-xs text-faint">{lrData.left_side.safety_level}</div>
                    </div>
                    <div className="num text-lg font-semibold text-accent">
                      {lrData.left_side.score.toFixed(1)}
                    </div>
                  </div>
                  <div className="mt-3 space-y-2">
                    {lrData.left_side.factors.map((f) => (
                      <div key={f.name} className="flex items-center justify-between text-sm">
                        <div>
                          <span className="text-fg">{f.name}</span>
                          <div className="num text-xs text-faint">{f.value}</div>
                        </div>
                        <div className="text-right">
                          <span className="num font-medium text-fg-strong">{f.score}分</span>
                          <div className="text-2xs text-muted">{f.status}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                  <div className="mt-3 border-t border-line pt-2.5 text-xs leading-relaxed text-muted">
                    <span className="font-medium text-fg-strong">左侧执行计划：</span>
                    {lrData.left_side.action_plan}
                  </div>
                </div>

                <div className="flex flex-col justify-between rounded-[3px] border border-line bg-canvas p-3.5 xl:col-span-4">
                  <div className="text-center text-sm font-medium text-fg-strong">
                    左右侧六维结构雷达图
                  </div>
                  <LeftRightRadarChart radar={lrData.radar} />
                  <div className="grid grid-cols-3 gap-2 border-t border-line pt-2.5 text-center text-xs">
                    <div>
                      <div className="text-faint">60日回撤</div>
                      <div className="num mt-0.5 font-medium down">
                        {lrData.metrics.drawdown_60d.toFixed(1)}%
                      </div>
                    </div>
                    <div>
                      <div className="text-faint">20日超额(vs300)</div>
                      <div
                        className={`num mt-0.5 font-medium ${trendClass(
                          lrData.metrics.rel_strength_20d
                        )}`}
                      >
                        {formatPct(lrData.metrics.rel_strength_20d)}
                      </div>
                    </div>
                    <div>
                      <div className="text-faint">RSI / BIAS20</div>
                      <div className="num mt-0.5 font-medium text-fg">
                        {lrData.metrics.rsi14} / {lrData.metrics.bias20}%
                      </div>
                    </div>
                  </div>
                </div>

                <div className="rounded-[3px] border border-line bg-canvas p-3.5 xl:col-span-4">
                  <div className="flex items-center justify-between border-b border-line pb-2">
                    <div>
                      <div className="text-base font-semibold text-fg-strong">
                        右侧交易视角（趋势动量）
                      </div>
                      <div className="text-xs text-faint">{lrData.right_side.trend_stage}</div>
                    </div>
                    <div className="num text-lg font-semibold up">
                      {lrData.right_side.score.toFixed(1)}
                    </div>
                  </div>
                  <div className="mt-3 space-y-2">
                    {lrData.right_side.factors.map((f) => (
                      <div key={f.name} className="flex items-center justify-between text-sm">
                        <div>
                          <span className="text-fg">{f.name}</span>
                          <div className="num text-xs text-faint">{f.value}</div>
                        </div>
                        <div className="text-right">
                          <span className="num font-medium text-fg-strong">{f.score}分</span>
                          <div className="text-2xs text-muted">{f.status}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                  <div className="mt-3 grid grid-cols-3 gap-2 rounded-[2px] border border-line bg-panel px-2.5 py-2 text-center text-xs">
                    <div>
                      <div className="text-faint">ATR止损位</div>
                      <div className="num mt-0.5 font-medium text-warn">
                        {formatPrice(lrData.right_side.stop_loss_price, priceDigitsOf(lrData.symbol))}
                      </div>
                    </div>
                    <div>
                      <div className="text-faint">右侧目标参考</div>
                      <div className="num mt-0.5 font-medium up">
                        {formatPrice(lrData.right_side.target_price, priceDigitsOf(lrData.symbol))}
                      </div>
                    </div>
                    <div>
                      <div className="text-faint">测算盈亏比</div>
                      <div className="num mt-0.5 font-semibold text-accent">
                        {lrData.right_side.risk_reward_ratio}:1
                      </div>
                    </div>
                  </div>
                  <div className="mt-2.5 text-xs leading-relaxed text-muted">
                    <span className="font-medium text-fg-strong">右侧执行计划：</span>
                    {lrData.right_side.action_plan}
                  </div>
                </div>
              </div>
            </div>
          )}
        </DataState>
      </section>
    </div>
  );
}
