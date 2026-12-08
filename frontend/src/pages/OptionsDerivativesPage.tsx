/**
 * 每日股票期权与机构多空雷达工作台（OptionsDerivativesPage）：
 * - 实时聚合上交所/深交所全部 9 大场内股票期权（ETF 期权）每日 PCR、未平仓量与 QVIX 波动率指数；
 * - 深度展示中金所 7 大股指期货/期权（IF/IH/IC/IM/IO/MO/HO）前 20 机构每日多单、空单、净持仓与日增减变动
 *   （重点追踪中信期货、国泰君安、东证期货、海通期货等头部机构）；
 * - 实时解析新浪 ETF 期权 T 型报价与完整 Greeks/IV，计算 Max Pain 最大痛点、Call/Put 持仓墙、
 *   Net GEX 净 Gamma 敞口、IV 偏度及异动合约，并与东方财富 ETF 期权龙虎榜交叉印证。
 */

import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  BarChart3,
  Database,
  Flame,
  Info,
  RefreshCw,
  Scale,
  TrendingUp,
} from "lucide-react";
import {
  AutoRefreshControl,
  Button,
  DataState,
  Notice,
  PageHeader,
  Panel,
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
import { formatPct, trendClass } from "../lib/format";
import { toast } from "../stores/toast";
import type {
  CffexBrokerPositionItem,
  CffexNetHistoryPoint,
  EtfOptionDailyStatItem,
  OptionChainResponse,
  OptionLhbRow,
} from "../types/market";

type EtfSortKey = "total_volume" | "total_oi" | "volume_pcr" | "oi_pcr" | "qvix" | "spot_pct_chg";
type BrokerSortKey = "long_oi" | "long_chg" | "short_oi" | "short_chg" | "net_oi" | "net_chg" | "volume";
type WallChartMode = "oi_wall" | "gex" | "max_pain";
type ChainTabMode = "t_chain" | "unusual" | "lhb";

const tooltipBounds = {
  confine: true,
  extraCssText: "max-width: min(300px, calc(100vw - 96px)); white-space: normal;",
};

function fmtLots(n: number | null | undefined, signed = false): string {
  if (n == null || !Number.isFinite(n)) return "—";
  const sign = signed && n > 0 ? "+" : "";
  const abs = Math.abs(n);
  if (abs >= 100_000) return `${sign}${(n / 10_000).toFixed(2)}万`;
  return `${sign}${Math.round(n).toLocaleString("zh-CN")}`;
}

function fmtSigned(n: number | null | undefined, digits = 2, suffix = ""): string {
  if (n == null || !Number.isFinite(n)) return "—";
  const sign = n > 0 ? "+" : "";
  return `${sign}${n.toFixed(digits)}${suffix}`;
}

/** 焦点 ETF 股票期权 PCR 与 QVIX 波动率历史走势图 */
function OptionPcrQvixChart({
  pcrHistory,
  qvixHistory,
  title,
}: {
  pcrHistory: EtfOptionDailyStatItem[];
  qvixHistory: Array<{ trade_date: string; close: number }>;
  title: string;
}) {
  const merged = useMemo(() => {
    const qMap = new Map(qvixHistory.map((q) => [q.trade_date, q.close]));
    const pMap = new Map(pcrHistory.map((p) => [p.trade_date, p]));
    const dates = Array.from(new Set([...pcrHistory.map((p) => p.trade_date), ...qvixHistory.map((q) => q.trade_date)])).sort();
    return dates.map((d) => {
      const p = pMap.get(d);
      return {
        trade_date: d,
        oi_pcr: p ? p.oi_pcr : null,
        volume_pcr: p ? p.volume_pcr : null,
        qvix: qMap.get(d) ?? p?.qvix ?? null,
      };
    });
  }, [pcrHistory, qvixHistory]);

  const domRef = useEChart(
    (t) => {
      if (merged.length === 0) return null;
      const dyn = getDynamicChartPalette(t);
      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip({
          ...tooltipBounds,
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = Array.isArray(params) ? (params as Array<{ dataIndex?: number }>) : [];
            const idx = typeof list[0]?.dataIndex === "number" ? list[0].dataIndex : -1;
            const pt = idx >= 0 ? merged[idx] : undefined;
            if (!pt) return "";
            return [
              `<div style="font-weight:600;margin-bottom:4px;color:${t.fgStrong}">${title} · ${pt.trade_date}</div>`,
              pt.oi_pcr != null ? `<div style="color:${t.accent}">持仓量 PCR：<b>${pt.oi_pcr.toFixed(2)}%</b></div>` : "",
              pt.volume_pcr != null ? `<div style="color:${dyn.ma20}">成交量 PCR：<b>${pt.volume_pcr.toFixed(2)}%</b></div>` : "",
              pt.qvix != null ? `<div style="color:${t.warn}">QVIX 波动率：<b>${pt.qvix.toFixed(2)}</b></div>` : "",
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
        grid: { left: 46, right: 44, top: 34, bottom: 26 },
        xAxis: {
          type: "category",
          data: merged.map((m) => m.trade_date.slice(5)),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.faint, fontSize: 10 },
        },
        yAxis: [
          {
            type: "value",
            name: "PCR(%)",
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10 },
            splitLine: { lineStyle: { color: dyn.gridLine } },
          },
          {
            type: "value",
            name: "QVIX",
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10 },
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: "持仓量PCR(%)",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.25,
            showSymbol: false,
            connectNulls: true,
            lineStyle: { width: 2, color: t.accent },
            data: merged.map((m) => m.oi_pcr),
          },
          {
            name: "成交量PCR(%)",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.25,
            showSymbol: false,
            connectNulls: true,
            lineStyle: { width: 1.5, type: "dashed", color: dyn.ma20 },
            data: merged.map((m) => m.volume_pcr),
          },
          {
            name: "QVIX恐慌指数",
            type: "line",
            yAxisIndex: 1,
            smooth: 0.25,
            showSymbol: false,
            connectNulls: true,
            lineStyle: { width: 1.8, color: t.warn },
            areaStyle: { color: dyn.accentArea, opacity: 0.25 },
            data: merged.map((m) => m.qvix),
          },
        ],
      };
    },
    [merged, title]
  );

  if (merged.length === 0) {
    return (
      <div className="flex h-[220px] items-center justify-center text-xs text-faint">
        暂无历史趋势数据，请点击右上角「同步回补历史」写入 DuckDB 数据湖
      </div>
    );
  }
  return <div ref={domRef} className="h-[220px] w-full" />;
}

/** 中金所机构每日净多空持仓与当日变动趋势图 */
function CffexInstHistoryChart({
  series,
  label,
}: {
  series: CffexNetHistoryPoint[];
  label: string;
}) {
  const domRef = useEChart(
    (t) => {
      if (series.length === 0) return null;
      const dyn = getDynamicChartPalette(t);
      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip({
          ...tooltipBounds,
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = Array.isArray(params) ? params : [];
            const idx = list[0]?.dataIndex ?? 0;
            const pt = series[idx];
            if (!pt) return "";
            return [
              `<div style="font-weight:600;margin-bottom:4px;color:${t.fgStrong}">${label} · ${pt.trade_date}</div>`,
              `<div style="color:${t.up}">多单持仓：<b>${fmtLots(pt.long_oi)}</b> (${fmtLots(pt.long_chg, true)})</div>`,
              `<div style="color:${t.down}">空单持仓：<b>${fmtLots(pt.short_oi)}</b> (${fmtLots(pt.short_chg, true)})</div>`,
              `<div style="color:${pt.net_oi >= 0 ? t.up : t.down}">净持仓：<b>${fmtLots(pt.net_oi, true)} 手</b></div>`,
              `<div style="color:${pt.net_chg >= 0 ? t.up : t.down}">当日净变化：<b>${fmtLots(pt.net_chg, true)} 手</b></div>`,
              pt.index_close != null
                ? `<div style="color:${t.warn}">对应现货指数：<b>${pt.index_close.toFixed(2)}</b></div>`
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
        grid: { left: 54, right: 54, top: 34, bottom: 26 },
        xAxis: {
          type: "category",
          data: series.map((s) => s.trade_date.slice(5)),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.faint, fontSize: 10 },
        },
        yAxis: [
          {
            type: "value",
            name: "净持仓(手)",
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10 },
            splitLine: { lineStyle: { color: dyn.gridLine } },
          },
          {
            type: "value",
            name: "日变动(手)",
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10 },
            splitLine: { show: false },
          },
          {
            type: "value",
            show: false,
            scale: true,
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: "当日净变动(加多+/加空-)",
            type: "bar",
            yAxisIndex: 1,
            barMaxWidth: 16,
            data: series.map((s) => ({
              value: s.net_chg,
              itemStyle: { color: s.net_chg >= 0 ? t.up : t.down, opacity: 0.72 },
            })),
          },
          {
            name: "累计净持仓(多-空)",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.2,
            symbolSize: 4,
            lineStyle: { width: 2, color: t.accent },
            itemStyle: { color: t.accent },
            data: series.map((s) => s.net_oi),
          },
          ...(series.some((s) => s.index_close != null)
            ? [
                {
                  name: "对应指数走势",
                  type: "line",
                  yAxisIndex: 2,
                  smooth: 0.2,
                  showSymbol: false,
                  connectNulls: true,
                  lineStyle: { width: 1.5, type: "dashed", color: t.warn },
                  itemStyle: { color: t.warn },
                  data: series.map((s) => s.index_close ?? null),
                },
              ]
            : []),
        ],
      };
    },
    [series, label]
  );

  if (series.length === 0) {
    return (
      <div className="flex h-[220px] items-center justify-center text-xs text-faint">
        暂无该机构多日持仓曲线，可点击顶部「同步回补历史」拉取近 15 日中金所数据
      </div>
    );
  }
  return <div ref={domRef} className="h-[220px] w-full" />;
}

/** 行权价 Call/Put 持仓墙 / Net GEX / Max Pain 可视化图 */
function StrikeWallChart({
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

export function OptionsDerivativesPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [focusUnderlying, setFocusUnderlying] = useState("510300.SH");
  const [cffexVar, setCffexVar] = useState("IF");
  const [expiryMonth, setExpiryMonth] = useState<string>("");
  const [windowDays, setWindowDays] = useState<"15" | "30" | "60">("30");
  const [focusBroker, setFocusBroker] = useState("中信期货");
  const [instCurveMode, setInstCurveMode] = useState<"top20" | "broker">("broker");
  const [wallMode, setWallMode] = useState<WallChartMode>("oi_wall");
  const [chainTab, setChainTab] = useState<ChainTabMode>("t_chain");
  const [lhbTypeFilter, setLhbTypeFilter] = useState<string>("ALL");
  const [showDisclosure, setShowDisclosure] = useState(true);

  const policy = useRefreshPolicy("options");

  // V4 局部独立查询：确保品种、席位与回溯窗口完整纳入 queryKey，彻底消除闭包旧缓存失配
  const overviewQuery = useQuery({
    queryKey: ["options-overview", focusUnderlying, Number(windowDays), cffexVar, focusBroker],
    queryFn: ({ signal }) =>
      api.getOptionsOverview(
        {
          underlying: focusUnderlying,
          cffexVar,
          windowDays: Number(windowDays),
          focusBroker,
        },
        { signal }
      ),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
    refetchInterval: policy.intervalMs,
  });

  const useDedicatedInst = Boolean(
    overviewQuery.data &&
      (cffexVar !== overviewQuery.data.cffex_institutions?.product ||
        focusBroker !== overviewQuery.data.cffex_institutions?.focus_broker)
  );

  const instQuery = useQuery({
    queryKey: ["options-cffex-inst", cffexVar, Number(windowDays), focusBroker],
    queryFn: ({ signal }) =>
      api.getCffexInstitutions(
        {
          product: cffexVar,
          windowDays: Number(windowDays),
          focusBroker,
        },
        { signal }
      ),
    enabled: useDedicatedInst,
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  });

  const chainQuery = useQuery({
    queryKey: ["options-chain", focusUnderlying, expiryMonth],
    queryFn: ({ signal }) =>
      api.getOptionChain(focusUnderlying, expiryMonth || undefined, { signal }),
    enabled: Boolean(expiryMonth),
    placeholderData: keepPreviousData,
    staleTime: 15_000,
  });

  const syncMutation = useMutation({
    mutationFn: (days: number) => api.syncOptionsData(days),
    onSuccess: (res) => {
      toast.ok(
        `同步完成：期权统计 ${res.option_stats_rows} 条 · 中金所机构 ${res.cffex_position_rows} 条 · 龙虎榜 ${res.option_lhb_rows} 条`
      );
      void queryClient.invalidateQueries({ queryKey: ["options-overview"] });
      void queryClient.invalidateQueries({ queryKey: ["options-cffex-inst"] });
      void queryClient.invalidateQueries({ queryKey: ["options-chain"] });
    },
    onError: (err) => {
      toast.error(`同步失败：${err instanceof Error ? err.message : String(err)}`);
    },
  });

  const data = overviewQuery.data;
  const chain = expiryMonth ? (chainQuery.data ?? data?.option_chain) : data?.option_chain;
  const inst = useDedicatedInst ? (instQuery.data ?? data?.cffex_institutions) : data?.cffex_institutions;
  const mkt = data?.market_summary;

  const etfExtractors = useMemo<
    Record<EtfSortKey, (r: EtfOptionDailyStatItem) => number | null | undefined>
  >(
    () => ({
      total_volume: (r) => r.total_volume,
      total_oi: (r) => r.total_oi,
      volume_pcr: (r) => r.volume_pcr,
      oi_pcr: (r) => r.oi_pcr,
      qvix: (r) => r.qvix ?? -1,
      spot_pct_chg: (r) => r.spot_pct_chg ?? -999,
    }),
    []
  );

  const etfSort = useTableSort<EtfOptionDailyStatItem, EtfSortKey>(
    data?.etf_daily_stats ?? [],
    etfExtractors,
    "total_oi",
    "desc",
    "options-etf-sort"
  );

  const brokerExtractors = useMemo<
    Record<BrokerSortKey, (r: CffexBrokerPositionItem) => number | null | undefined>
  >(
    () => ({
      long_oi: (r) => r.long_oi,
      long_chg: (r) => r.long_chg,
      short_oi: (r) => r.short_oi,
      short_chg: (r) => r.short_chg,
      net_oi: (r) => r.net_oi,
      net_chg: (r) => r.net_chg,
      volume: (r) => r.volume,
    }),
    []
  );

  const brokerSort = useTableSort<CffexBrokerPositionItem, BrokerSortKey>(
    inst?.brokers ?? [],
    brokerExtractors,
    "net_chg",
    "desc",
    "options-broker-sort"
  );

  const filteredLhb: OptionLhbRow[] = useMemo(() => {
    const rows = data?.option_lhb?.rows ?? [];
    if (lhbTypeFilter === "ALL") return rows;
    return rows.filter((r) => r.trade_type === lhbTypeFilter);
  }, [data?.option_lhb?.rows, lhbTypeFilter]);

  const handleSelectEtf = (item: EtfOptionDailyStatItem) => {
    setFocusUnderlying(item.underlying);
    setExpiryMonth("");
    if (item.cffex_futures) {
      setCffexVar(item.cffex_futures);
    }
  };

  const focusStat = useMemo(
    () => (data?.etf_daily_stats ?? []).find((x) => x.underlying === focusUnderlying),
    [data?.etf_daily_stats, focusUnderlying]
  );

  const focusDisplayName = useMemo(() => {
    if (focusStat?.name) return focusStat.name;
    const cat = (data?.catalog?.etf_options ?? []).find((x) => x.symbol === focusUnderlying);
    return cat?.name || chain?.name || focusUnderlying;
  }, [focusStat?.name, data?.catalog?.etf_options, chain?.name, focusUnderlying]);

  return (
    <div className="space-y-4">
      <PageHeader
        title={
          <span className="inline-flex items-center gap-2">
            <Scale className="h-4 w-4 text-accent" />
            期权与期指多空数据
          </span>
        }
        meta={
          <span className="inline-flex flex-wrap items-center gap-2">
            <span>
              期权统计日：<strong className="num text-fg">{data?.stats_trade_date || "—"}</strong>
            </span>
            <span>·</span>
            <span>
              中金所持仓日：<strong className="num text-fg">{inst?.trade_date || "—"}</strong>
            </span>
            <span>·</span>
            <span>数据源：上交所 / 深交所 / 中金所 / 新浪期权链 / 东方财富（100% 零付费）</span>
          </span>
        }
      >
        <Segmented
          value={windowDays}
          onChange={setWindowDays}
          options={[
            { value: "15", label: "15日" },
            { value: "30", label: "30日" },
            { value: "60", label: "60日" },
          ]}
        />
        <Button
          size="sm"
          loading={syncMutation.isPending}
          onClick={() => syncMutation.mutate(15)}
          title="拉取近 15 个交易日上交所/深交所期权统计、中金所 7 品种机构多空持仓与期权龙虎榜落入本地 DuckDB"
        >
          <Database className="h-3.5 w-3.5" />
          同步回补15日
        </Button>
        <AutoRefreshControl
          page="options"
          updatedAt={overviewQuery.dataUpdatedAt}
          isFetching={overviewQuery.isFetching}
          onRefresh={() => void overviewQuery.refetch()}
        />
      </PageHeader>

      {showDisclosure && data?.disclosure && (
        <Notice tone="info" onClose={() => setShowDisclosure(false)}>
          <span className="text-xs leading-relaxed">{data.disclosure}</span>
        </Notice>
      )}

      {/* 顶部 6 格高密度 KPI 概览条 */}
      {overviewQuery.isLoading && !data ? (
        <SkeletonMetrics cols={6} />
      ) : (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          <div className="panel p-3">
            <div className="text-2xs text-faint">9大股票期权日成交</div>
            <div className="num mt-1 text-lg font-semibold text-fg-strong">
              {fmtLots(mkt?.total_volume)} <span className="text-xs font-normal text-muted">张</span>
            </div>
            <div className="num mt-0.5 text-2xs text-muted">
              购 {fmtLots(mkt?.call_volume)} / 沽 {fmtLots(mkt?.put_volume)}
            </div>
          </div>

          <div className="panel p-3">
            <div className="text-2xs text-faint">全市场未平仓总量 (OI)</div>
            <div className="num mt-1 text-lg font-semibold text-fg-strong">
              {fmtLots(mkt?.total_oi)} <span className="text-xs font-normal text-muted">张</span>
            </div>
            <div className="mt-0.5 text-2xs text-accent">{mkt?.sentiment_tag || "—"}</div>
          </div>

          <div className="panel p-3">
            <div className="text-2xs text-faint">全市场持仓 / 成交 PCR</div>
            <div className="num mt-1 text-lg font-semibold text-fg-strong">
              {mkt?.oi_pcr != null ? `${mkt.oi_pcr.toFixed(1)}%` : "—"}
              <span className="ml-1.5 text-xs font-normal text-muted">
                / {mkt?.volume_pcr != null ? `${mkt.volume_pcr.toFixed(1)}%` : "—"}
              </span>
            </div>
            <div className="mt-0.5 text-2xs text-faint">认沽/认购比（&gt;90%偏恐慌）</div>
          </div>

          <div className="panel p-3">
            <div className="text-2xs text-faint">
              {chain?.name || focusUnderlying} 最大痛点
            </div>
            <div className="num mt-1 text-lg font-semibold text-warn">
              {chain?.max_pain?.max_pain_price != null
                ? chain.max_pain.max_pain_price.toFixed(3)
                : "—"}
            </div>
            <div className="num mt-0.5 text-2xs text-muted">
              偏离 {fmtSigned(chain?.max_pain?.distance_pct, 2, "%")}
              {chain?.days_left != null ? ` · 剩 ${chain.days_left} 天` : ""}
            </div>
          </div>

          <div className="panel p-3">
            <div className="text-2xs text-faint">焦点 IV / QVIX · Net GEX</div>
            <div className="num mt-1 text-lg font-semibold text-fg-strong">
              {focusStat?.qvix != null
                ? focusStat.qvix.toFixed(1)
                : chain?.atm_iv_pct != null
                  ? `${chain.atm_iv_pct.toFixed(1)}%`
                  : "—"}
              <span
                className={`ml-1.5 text-xs font-medium ${
                  (chain?.net_gex_yi ?? 0) >= 0 ? "text-ok" : "text-danger"
                }`}
              >
                GEX {fmtSigned(chain?.net_gex_yi, 2, "亿")}
              </span>
            </div>
            <div className="num mt-0.5 text-2xs text-muted">
              1年分位 {focusStat?.qvix_percentile_1y != null ? `${focusStat.qvix_percentile_1y}%` : "—"} · Skew{" "}
              {fmtSigned(chain?.iv_skew_pct, 1, "%")}
            </div>
          </div>

          <div className="panel p-3">
            <div className="text-2xs text-faint">中金所 {cffexVar} 前20机构净变</div>
            <div
              className={`num mt-1 text-lg font-semibold ${trendClass(
                inst?.summary?.top20_net_chg ?? 0
              )}`}
            >
              {fmtLots(inst?.summary?.top20_net_chg, true)}{" "}
              <span className="text-xs font-normal text-muted">手</span>
            </div>
            <div className="num mt-0.5 text-2xs text-muted">
              中信净变{" "}
              <span className={trendClass(inst?.summary?.citic_net_chg ?? 0)}>
                {fmtLots(inst?.summary?.citic_net_chg, true)}
              </span>
            </div>
          </div>
        </div>
      )}

      <DataState
        loading={overviewQuery.isLoading && !data}
        error={overviewQuery.error}
        onRetry={() => void overviewQuery.refetch()}
        empty={!data}
      >
        {/* 主区第一行：左 9 大股票期权每日统计 + PCR/QVIX 曲线；右 中金所机构每日多空单雷达 */}
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* 左侧：9 大场内股票期权每日统计与 PCR/QVIX 趋势 */}
          <div className="space-y-4 xl:col-span-6">
            <Panel
              title={
                <span className="inline-flex items-center gap-1.5">
                  <BarChart3 className="h-3.5 w-3.5 text-accent" />
                  9 大场内股票期权每日统计（点击行切换联动）
                </span>
              }
              meta={`${data?.stats_trade_date || "最新"} · 沪深交易所官方`}
            >
              <div className="overflow-x-auto">
                <table className="dt w-full text-[11px]">
                  <thead>
                    <tr>
                      <th className="whitespace-nowrap px-1.5 text-left">标的 / 风格</th>
                      <SortableTh
                        label="现价"
                        field="spot_pct_chg"
                        activeKey={etfSort.sortKey}
                        direction={etfSort.sortDir}
                        onToggle={etfSort.toggleSort}
                        align="right"
                        className="whitespace-nowrap px-1.5"
                      />
                      <SortableTh
                        label="成交"
                        field="total_volume"
                        activeKey={etfSort.sortKey}
                        direction={etfSort.sortDir}
                        onToggle={etfSort.toggleSort}
                        align="right"
                        className="whitespace-nowrap px-1.5"
                      />
                      <SortableTh
                        label="未平仓"
                        field="total_oi"
                        activeKey={etfSort.sortKey}
                        direction={etfSort.sortDir}
                        onToggle={etfSort.toggleSort}
                        align="right"
                        className="whitespace-nowrap px-1.5"
                      />
                      <SortableTh
                        label="成PCR"
                        field="volume_pcr"
                        activeKey={etfSort.sortKey}
                        direction={etfSort.sortDir}
                        onToggle={etfSort.toggleSort}
                        align="right"
                        className="whitespace-nowrap px-1.5"
                      />
                      <SortableTh
                        label="持PCR"
                        field="oi_pcr"
                        activeKey={etfSort.sortKey}
                        direction={etfSort.sortDir}
                        onToggle={etfSort.toggleSort}
                        align="right"
                        className="whitespace-nowrap px-1.5"
                      />
                      <SortableTh
                        label="QVIX"
                        field="qvix"
                        activeKey={etfSort.sortKey}
                        direction={etfSort.sortDir}
                        onToggle={etfSort.toggleSort}
                        align="right"
                        className="whitespace-nowrap px-1.5"
                      />
                    </tr>
                  </thead>
                  <tbody>
                    {etfSort.sortedRows.map((item) => {
                      const active = item.underlying === focusUnderlying;
                      return (
                        <tr
                          key={item.underlying}
                          {...interactiveRowProps(() => handleSelectEtf(item))}
                          className={active ? "bg-accent/10" : undefined}
                        >
                          <td className="px-1.5">
                            <div className="flex items-center gap-1 whitespace-nowrap">
                              <span className="font-medium text-fg-strong">{item.name}</span>
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  navigate(`/technical/${encodeURIComponent(item.underlying)}`);
                                }}
                                className="num text-2xs text-faint hover:text-accent"
                                title="跳转到该 ETF 的 K 线与技术分析页"
                              >
                                {item.underlying.split(".")[0]}
                              </button>
                            </div>
                            <div className="whitespace-nowrap text-2xs text-faint">
                              {item.style} · {item.cffex_futures}/{item.cffex_option} ·{" "}
                              {item.trade_date.slice(5)}
                            </div>
                          </td>
                          <td className="num whitespace-nowrap px-1.5 text-right">
                            <div>{item.spot_price != null ? item.spot_price.toFixed(3) : "—"}</div>
                            <div className={`text-2xs ${trendClass(item.spot_pct_chg ?? 0)}`}>
                              {item.spot_pct_chg != null ? formatPct(item.spot_pct_chg) : "—"}
                            </div>
                          </td>
                          <td className="num whitespace-nowrap px-1.5 text-right">
                            {fmtLots(item.total_volume)}
                          </td>
                          <td className="num whitespace-nowrap px-1.5 text-right font-medium text-fg-strong">
                            {fmtLots(item.total_oi)}
                          </td>
                          <td className="num whitespace-nowrap px-1.5 text-right">
                            {item.volume_pcr.toFixed(1)}%
                          </td>
                          <td
                            className={`num whitespace-nowrap px-1.5 text-right font-medium ${
                              item.oi_pcr >= 90
                                ? "text-ok"
                                : item.oi_pcr <= 55
                                  ? "text-warn"
                                  : "text-fg"
                            }`}
                          >
                            {item.oi_pcr.toFixed(1)}%
                          </td>
                          <td className="num whitespace-nowrap px-1.5 text-right">
                            <div>{item.qvix != null ? item.qvix.toFixed(1) : "—"}</div>
                            {item.qvix_percentile_1y != null && (
                              <div className="text-2xs text-faint">
                                {Math.round(item.qvix_percentile_1y)}%位
                              </div>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                    {etfSort.sortedRows.length === 0 && (
                      <tr>
                        <td colSpan={7} className="py-6 text-center text-faint">
                          暂无交易所每日统计，点击右上角「同步回补15日」立即拉取
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </Panel>

            <Panel
              title={
                <span className="inline-flex items-center gap-1.5">
                  <TrendingUp className="h-3.5 w-3.5 text-accent" />
                  {focusDisplayName} · PCR 与 QVIX 波动率趋势
                </span>
              }
              meta={`近 ${windowDays} 交易日`}
            >
              <div className="p-2">
                <OptionPcrQvixChart
                  pcrHistory={data?.focus_pcr_history ?? []}
                  qvixHistory={data?.focus_qvix_history ?? []}
                  title={focusDisplayName}
                />
              </div>
            </Panel>
          </div>

          {/* 右侧：中金所每日机构多空单雷达（IF/IH/IC/IM + IO/MO/HO） */}
          <div className="space-y-4 xl:col-span-6">
            <Panel
              title={
                <span className="inline-flex items-center gap-1.5">
                  <Activity className="h-3.5 w-3.5 text-accent" />
                  中金所每日机构多空持仓龙虎榜（全合约合并）
                </span>
              }
              meta={
                <span className="inline-flex items-center gap-2">
                  <span>{inst?.product_meta?.name || cffexVar}</span>
                  <span className="text-accent">{inst?.summary?.signal_label || ""}</span>
                </span>
              }
            >
              {/* 品种切换栏 */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2">
                <div className="flex flex-wrap gap-1">
                  {(data?.catalog?.cffex_products ?? []).map((p) => {
                    const active = p.product === cffexVar;
                    return (
                      <button
                        key={p.product}
                        type="button"
                        onClick={() => setCffexVar(p.product)}
                        className={`rounded-[3px] border px-2 py-0.5 text-xs transition-colors ${
                          active
                            ? "border-accent bg-accent/15 font-semibold text-accent"
                            : "border-line bg-canvas text-muted hover:text-fg-strong"
                        }`}
                      >
                        {p.product}
                        <span className="ml-1 text-2xs opacity-75">
                          {p.kind === "option" ? "期权" : "期指"}
                        </span>
                      </button>
                    );
                  })}
                </div>
                <span className="num text-2xs text-faint">
                  多空比 {inst?.summary?.long_short_ratio?.toFixed(3) ?? "—"} · 前20净单{" "}
                  <strong className={trendClass(inst?.summary?.top20_net_oi ?? 0)}>
                    {fmtLots(inst?.summary?.top20_net_oi, true)}
                  </strong>
                </span>
              </div>

              {/* 头部重点机构多空速览条（点击切换下方历史追踪席位） */}
              {(inst?.key_brokers ?? []).length > 0 && (
                <div className="grid grid-cols-2 gap-1.5 border-b border-line bg-canvas/50 px-3 py-2 sm:grid-cols-5">
                  {(inst?.key_brokers ?? []).slice(0, 5).map((b) => {
                    const selected = b.broker === focusBroker;
                    return (
                      <button
                        key={b.broker}
                        type="button"
                        onClick={() => {
                          setFocusBroker(b.broker);
                          setInstCurveMode("broker");
                        }}
                        className={`rounded-[3px] border px-2 py-1 text-left transition-colors ${
                          selected
                            ? "border-accent bg-accent/10"
                            : "border-line bg-panel hover:border-line-strong"
                        }`}
                      >
                        <div className="truncate text-2xs font-medium text-fg-strong">
                          {b.broker}
                        </div>
                        <div className={`num text-xs font-semibold ${trendClass(b.net_chg)}`}>
                          日变 {fmtLots(b.net_chg, true)}
                        </div>
                        <div className="num text-2xs text-faint">
                          净 {fmtLots(b.net_oi, true)}
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}

              {/* 前 20 机构详细多单/空单/增减排序表 */}
              <div className="max-h-[296px] overflow-auto">
                <table className="dt w-full text-xs">
                  <thead className="sticky top-0 z-10 bg-panel">
                    <tr>
                      <th className="text-left">机构会员</th>
                      <SortableTh
                        label="多单"
                        field="long_oi"
                        activeKey={brokerSort.sortKey}
                        direction={brokerSort.sortDir}
                        onToggle={brokerSort.toggleSort}
                        align="right"
                      />
                      <SortableTh
                        label="多单增减"
                        field="long_chg"
                        activeKey={brokerSort.sortKey}
                        direction={brokerSort.sortDir}
                        onToggle={brokerSort.toggleSort}
                        align="right"
                      />
                      <SortableTh
                        label="空单"
                        field="short_oi"
                        activeKey={brokerSort.sortKey}
                        direction={brokerSort.sortDir}
                        onToggle={brokerSort.toggleSort}
                        align="right"
                      />
                      <SortableTh
                        label="空单增减"
                        field="short_chg"
                        activeKey={brokerSort.sortKey}
                        direction={brokerSort.sortDir}
                        onToggle={brokerSort.toggleSort}
                        align="right"
                      />
                      <SortableTh
                        label="净持仓"
                        field="net_oi"
                        activeKey={brokerSort.sortKey}
                        direction={brokerSort.sortDir}
                        onToggle={brokerSort.toggleSort}
                        align="right"
                      />
                      <SortableTh
                        label="当日净变"
                        field="net_chg"
                        activeKey={brokerSort.sortKey}
                        direction={brokerSort.sortDir}
                        onToggle={brokerSort.toggleSort}
                        align="right"
                      />
                    </tr>
                  </thead>
                  <tbody>
                    {brokerSort.sortedRows.slice(0, 22).map((b) => {
                      const isKey = b.broker === focusBroker;
                      return (
                        <tr
                          key={b.broker}
                          {...interactiveRowProps(() => {
                            setFocusBroker(b.broker);
                            setInstCurveMode("broker");
                          })}
                          className={isKey ? "bg-accent/10" : undefined}
                        >
                          <td className="font-medium text-fg-strong">{b.broker}</td>
                          <td className="num text-right text-up">{fmtLots(b.long_oi)}</td>
                          <td className={`num text-right ${trendClass(b.long_chg)}`}>
                            {fmtLots(b.long_chg, true)}
                          </td>
                          <td className="num text-right text-down">{fmtLots(b.short_oi)}</td>
                          <td className={`num text-right ${trendClass(-b.short_chg)}`}>
                            {fmtLots(b.short_chg, true)}
                          </td>
                          <td className={`num text-right font-medium ${trendClass(b.net_oi)}`}>
                            {fmtLots(b.net_oi, true)}
                          </td>
                          <td className={`num text-right font-semibold ${trendClass(b.net_chg)}`}>
                            {fmtLots(b.net_chg, true)}
                          </td>
                        </tr>
                      );
                    })}
                    {brokerSort.sortedRows.length === 0 && (
                      <tr>
                        <td colSpan={7} className="py-6 text-center text-faint">
                          暂无中金所 {cffexVar} 机构持仓数据，点击右上角「同步回补15日」获取
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </Panel>

            <Panel
              title={
                <span className="inline-flex items-center gap-1.5">
                  <Scale className="h-3.5 w-3.5 text-accent" />
                  {cffexVar} · {instCurveMode === "broker" ? `${focusBroker} 席位` : "前 20 机构合并"}
                  净多空历史曲线
                </span>
              }
              actions={
                <Segmented
                  value={instCurveMode}
                  onChange={setInstCurveMode}
                  options={[
                    { value: "broker", label: focusBroker },
                    { value: "top20", label: "前20合计" },
                  ]}
                />
              }
            >
              <div className="p-2">
                <CffexInstHistoryChart
                  series={
                    instCurveMode === "broker"
                      ? (inst?.focus_broker_history ?? [])
                      : (inst?.top20_history ?? [])
                  }
                  label={`${cffexVar} · ${instCurveMode === "broker" ? focusBroker : "前20机构合计"}`}
                />
              </div>
            </Panel>
          </div>
        </div>

        {/* 主区第二行：期权链持仓墙 / Max Pain / Net GEX 深度分析 + T 型报价 / 异动合约 / ETF期权龙虎榜 */}
        <Panel
          title={
            <span className="inline-flex items-center gap-2">
              <Flame className="h-3.5 w-3.5 text-accent" />
              <span>
                {chain?.name || focusUnderlying}（{focusUnderlying}）期权链深度剖析
              </span>
              {chain?.spot_price ? (
                <span className="num text-xs font-normal text-muted">
                  标的现价 <strong className="text-fg-strong">{chain.spot_price.toFixed(3)}</strong>{" "}
                  <span className={trendClass(chain.spot_pct_chg)}>
                    ({formatPct(chain.spot_pct_chg)})
                  </span>
                </span>
              ) : null}
            </span>
          }
          actions={
            <div className="flex flex-wrap items-center gap-2">
              {/* 到期月切换 */}
              {(chain?.expiry_months ?? []).length > 0 && (
                <div className="flex items-center gap-1">
                  {(chain?.expiry_months ?? []).map((m) => {
                    const active = (expiryMonth || chain?.selected_expiry_month) === m;
                    return (
                      <button
                        key={m}
                        type="button"
                        onClick={() => setExpiryMonth(m)}
                        className={`num rounded-[3px] border px-2 py-0.5 text-2xs transition-colors ${
                          active
                            ? "border-accent bg-accent/15 font-semibold text-accent"
                            : "border-line bg-canvas text-muted hover:text-fg-strong"
                        }`}
                      >
                        {m}
                      </button>
                    );
                  })}
                </div>
              )}
              <Segmented
                value={wallMode}
                onChange={setWallMode}
                options={[
                  { value: "oi_wall", label: "Call/Put 持仓墙" },
                  { value: "gex", label: "Net GEX 敞口" },
                  { value: "max_pain", label: "Max Pain 曲线" },
                ]}
              />
            </div>
          }
        >
          {/* 关键衍生壁垒摘要带 */}
          <div className="grid grid-cols-1 gap-2 border-b border-line bg-canvas/50 px-3 py-2 text-xs md:grid-cols-4">
            <div>
              <span className="text-faint">认购阻力墙（Call OI Top2）：</span>
              <span className="num font-medium text-up">
                {(chain?.call_walls ?? [])
                  .slice(0, 2)
                  .map((w) => `${w.strike.toFixed(3)} (${fmtLots(w.oi)})`)
                  .join(" / ") || "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">认沽支撑墙（Put OI Top2）：</span>
              <span className="num font-medium text-down">
                {(chain?.put_walls ?? [])
                  .slice(0, 2)
                  .map((w) => `${w.strike.toFixed(3)} (${fmtLots(w.oi)})`)
                  .join(" / ") || "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">平值 IV / 虚值 Skew：</span>
              <span className="num font-medium text-fg-strong">
                {chain?.atm_iv_pct != null ? `${chain.atm_iv_pct.toFixed(1)}%` : "—"} /{" "}
                {fmtSigned(chain?.iv_skew_pct, 2, "%")}
              </span>
            </div>
            <div className="truncate" title={chain?.gex_note}>
              <span className="text-faint">Gamma 环境：</span>
              <span
                className={
                  (chain?.net_gex_yi ?? 0) >= 0.5
                    ? "text-ok"
                    : (chain?.net_gex_yi ?? 0) <= -0.5
                      ? "text-danger"
                      : "text-fg"
                }
              >
                {chain?.gex_regime || "—"}
              </span>
            </div>
          </div>

          <div className="p-2">
            <StrikeWallChart chain={chain} mode={wallMode} />
          </div>

          {/* 下半区切换：完整 T 型报价 / 异动合约雷达 / ETF 期权机构龙虎榜 */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-y border-line px-3 py-2">
            <Segmented
              value={chainTab}
              onChange={setChainTab}
              options={[
                { value: "t_chain", label: `T型报价链 (${chain?.t_chain?.length ?? 0}档)` },
                {
                  value: "unusual",
                  label: `异动合约雷达 (${chain?.unusual_contracts?.length ?? 0})`,
                },
                {
                  value: "lhb",
                  label: `ETF期权机构龙虎榜 (${
                    data?.option_lhb?.underlying && data.option_lhb.underlying !== focusUnderlying
                      ? `参考: ${data.option_lhb.underlying_name}`
                      : data?.option_lhb?.underlying_name || ""
                  })`,
                },
              ]}
            />
            {chainTab === "lhb" && (
              <Segmented
                value={lhbTypeFilter}
                onChange={setLhbTypeFilter}
                options={[
                  { value: "ALL", label: "全部" },
                  { value: "认购持仓量", label: "认购持仓" },
                  { value: "认沽持仓量", label: "认沽持仓" },
                  { value: "认购交易量", label: "认购成交" },
                  { value: "认沽交易量", label: "认沽成交" },
                ]}
              />
            )}
            {chainTab === "t_chain" && (
              <span className="inline-flex items-center gap-1 text-2xs text-faint">
                <Info className="h-3 w-3" />
                左侧认购 Call · 中间行权价（高亮为平值附近）· 右侧认沽 Put
              </span>
            )}
          </div>

          {chainTab === "t_chain" && (
            <div className="max-h-[400px] overflow-auto">
              <table className="dt w-full text-xs">
                <thead className="sticky top-0 z-10 bg-panel">
                  <tr>
                    <th className="text-right">认购IV</th>
                    <th className="text-right">Delta</th>
                    <th className="text-right">持仓OI</th>
                    <th className="text-right">成交量</th>
                    <th className="text-right">认购现价/涨跌</th>
                    <th className="bg-canvas text-center font-semibold text-fg-strong">行权价</th>
                    <th className="text-left">认沽现价/涨跌</th>
                    <th className="text-right">成交量</th>
                    <th className="text-right">持仓OI</th>
                    <th className="text-right">Delta</th>
                    <th className="text-right">认沽IV</th>
                  </tr>
                </thead>
                <tbody>
                  {(chain?.t_chain ?? []).map((r) => {
                    const spotPx = chain?.spot_price ?? 0;
                    const isAtm =
                      spotPx > 0 && Math.abs(r.strike - spotPx) / spotPx <= 0.015;
                    const isMaxPain =
                      chain?.max_pain?.max_pain_price != null &&
                      Math.abs(r.strike - chain.max_pain.max_pain_price) < 1e-4;
                    return (
                      <tr key={r.strike} className={isAtm ? "bg-accent/10" : undefined}>
                        <td className="num text-right text-muted">
                          {r.call?.iv_pct != null ? `${r.call.iv_pct.toFixed(1)}%` : "—"}
                        </td>
                        <td className="num text-right text-faint">
                          {r.call?.delta != null ? r.call.delta.toFixed(2) : "—"}
                        </td>
                        <td className="num text-right">{fmtLots(r.call_oi)}</td>
                        <td className="num text-right text-muted">{fmtLots(r.call_vol)}</td>
                        <td className="num text-right">
                          {r.call ? (
                            <>
                              <span className="font-medium text-fg-strong">
                                {r.call.price.toFixed(4)}
                              </span>
                              <span className={`ml-1 text-2xs ${trendClass(r.call.pct_chg)}`}>
                                {formatPct(r.call.pct_chg)}
                              </span>
                            </>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td className="num bg-canvas text-center font-semibold text-fg-strong">
                          <span>{r.strike.toFixed(3)}</span>
                          {isMaxPain && (
                            <span className="ml-1 rounded-[2px] bg-warn/20 px-1 text-2xs text-warn">
                              痛点
                            </span>
                          )}
                        </td>
                        <td className="num text-left">
                          {r.put ? (
                            <>
                              <span className="font-medium text-fg-strong">
                                {r.put.price.toFixed(4)}
                              </span>
                              <span className={`ml-1 text-2xs ${trendClass(r.put.pct_chg)}`}>
                                {formatPct(r.put.pct_chg)}
                              </span>
                            </>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td className="num text-right text-muted">{fmtLots(r.put_vol)}</td>
                        <td className="num text-right">{fmtLots(r.put_oi)}</td>
                        <td className="num text-right text-faint">
                          {r.put?.delta != null ? r.put.delta.toFixed(2) : "—"}
                        </td>
                        <td className="num text-right text-muted">
                          {r.put?.iv_pct != null ? `${r.put.iv_pct.toFixed(1)}%` : "—"}
                        </td>
                      </tr>
                    );
                  })}
                  {(chain?.t_chain ?? []).length === 0 && (
                    <tr>
                      <td colSpan={11} className="py-6 text-center text-faint">
                        暂无期权 T 型报价数据
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          )}

          {chainTab === "unusual" && (
            <div className="overflow-x-auto">
              <table className="dt w-full text-xs">
                <thead>
                  <tr>
                    <th className="text-left">合约简称</th>
                    <th className="text-center">方向</th>
                    <th className="text-right">行权价</th>
                    <th className="text-right">虚实值偏离</th>
                    <th className="text-right">最新价 / 涨跌</th>
                    <th className="text-right">日成交</th>
                    <th className="text-right">持仓OI</th>
                    <th className="text-right">量仓比</th>
                    <th className="text-right">IV</th>
                    <th className="text-left">异动标签</th>
                  </tr>
                </thead>
                <tbody>
                  {(chain?.unusual_contracts ?? []).map((u) => (
                    <tr key={u.code}>
                      <td className="font-medium text-fg-strong">{u.name}</td>
                      <td className="text-center">
                        <span
                          className={`rounded-[2px] px-1.5 py-0.5 text-2xs font-medium ${
                            u.side === "call"
                              ? "bg-up/15 text-up"
                              : "bg-down/15 text-down"
                          }`}
                        >
                          {u.side === "call" ? "认购" : "认沽"}
                        </span>
                      </td>
                      <td className="num text-right">{u.strike.toFixed(3)}</td>
                      <td className="num text-right text-muted">
                        {fmtSigned(u.moneyness_pct, 1, "%")}
                      </td>
                      <td className="num text-right">
                        <span>{u.price.toFixed(4)}</span>
                        <span className={`ml-1 text-2xs ${trendClass(u.pct_chg)}`}>
                          {formatPct(u.pct_chg)}
                        </span>
                      </td>
                      <td className="num text-right font-medium">{fmtLots(u.volume)}</td>
                      <td className="num text-right text-muted">{fmtLots(u.oi)}</td>
                      <td className="num text-right font-semibold text-accent">
                        {u.vol_oi_ratio.toFixed(2)}x
                      </td>
                      <td className="num text-right text-muted">
                        {u.iv_pct != null ? `${u.iv_pct.toFixed(1)}%` : "—"}
                      </td>
                      <td className="text-warn">{u.tag}</td>
                    </tr>
                  ))}
                  {(chain?.unusual_contracts ?? []).length === 0 && (
                    <tr>
                      <td colSpan={10} className="py-6 text-center text-faint">
                        当前到期月暂无达到高活跃阈值的异动期权合约
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          )}

          {chainTab === "lhb" && (
            <div className="overflow-x-auto">
              <div className="flex items-center justify-between bg-canvas/40 px-3 py-1.5 text-2xs text-faint">
                <span>
                  东方财富期权龙虎榜 · 标的：{data?.option_lhb?.underlying_name}（
                  {data?.option_lhb?.underlying}）
                </span>
                <span>披露交易日：{data?.option_lhb?.trade_date || "—"}</span>
              </div>
              <table className="data-table w-full text-xs">
                <thead>
                  <tr>
                    <th className="text-left">榜单类型</th>
                    <th className="text-center">名次</th>
                    <th className="text-left">期权经营机构</th>
                    <th className="text-right">成交/持仓量</th>
                    <th className="text-right">日增减</th>
                    <th className="text-right">净量</th>
                    <th className="text-right">占总市场比</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredLhb.map((r, idx) => (
                    <tr key={`${r.trade_type}-${r.broker}-${idx}`}>
                      <td>
                        <span
                          className={
                            r.trade_type.includes("认购") ? "text-up" : "text-down"
                          }
                        >
                          {r.trade_type}
                        </span>
                      </td>
                      <td className="num text-center text-faint">
                        {r.rank > 0 ? `#${r.rank}` : "合计"}
                      </td>
                      <td className="font-medium text-fg-strong">{r.broker}</td>
                      <td className="num text-right">{fmtLots(r.qty)}</td>
                      <td className={`num text-right ${trendClass(r.qty_change)}`}>
                        {fmtLots(r.qty_change, true)}
                      </td>
                      <td className={`num text-right font-medium ${trendClass(r.net_qty)}`}>
                        {fmtLots(r.net_qty, true)}
                      </td>
                      <td className="num text-right text-muted">
                        {(r.ratio * 100).toFixed(2)}%
                      </td>
                    </tr>
                  ))}
                  {filteredLhb.length === 0 && (
                    <tr>
                      <td colSpan={7} className="py-6 text-center text-faint">
                        暂无该标的期权龙虎榜记录，可点击右上角「同步回补15日」拉取
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
      </DataState>

      {/* 底部快速刷新状态提示 */}
      {overviewQuery.isFetching && data && (
        <div className="flex items-center justify-end gap-1.5 text-2xs text-faint">
          <RefreshCw className="h-3 w-3 animate-spin" />
          正在更新期权与机构多空数据...
        </div>
      )}
    </div>
  );
}
