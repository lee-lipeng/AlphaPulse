import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTableSort } from "../components/ui/primitives";
import { useEChart } from "../hooks/useEChart";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../lib/chartTheme";
import { toast } from "../stores/toast";
import type { CffexBrokerPositionItem, CffexNetHistoryPoint, EtfOptionDailyStatItem, OptionLhbRow } from "../types/market";
import { tooltipBounds, fmtLots, fmtSigned, type WallChartMode } from "./OptionsDerivativesPage.format";
import { StrikeWallChart } from "./OptionsDerivativesPage.StrikeWallChart";

type EtfSortKey = "total_volume" | "total_oi" | "volume_pcr" | "oi_pcr" | "qvix" | "spot_pct_chg";
type BrokerSortKey = "long_oi" | "long_chg" | "short_oi" | "short_chg" | "net_oi" | "net_chg" | "volume";

type ChainTabMode = "t_chain" | "unusual" | "lhb";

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
        暂无历史趋势数据，可点击右上角「同步回补15日」获取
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
        暂无该机构多日持仓曲线，可点击右上角「同步回补15日」获取
      </div>
    );
  }
  return <div ref={domRef} className="h-[220px] w-full" />;
}

export { type EtfSortKey, type BrokerSortKey, type WallChartMode, type ChainTabMode, tooltipBounds, fmtLots, fmtSigned, OptionPcrQvixChart, CffexInstHistoryChart, StrikeWallChart };

export function useOptionsDerivativesPageState() {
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

  // 补充接入实时股指期货 IF / IH / IC / IM 贴水与年化基差（改为复用轻量 macro-overview，避免 30s 重复拉取全量趋势全景）
  const futuresBasisQuery = useQuery({
    queryKey: ["macro-overview"],
    queryFn: ({ signal }) => api.getMacroOverview({ signal }),
    staleTime: 60_000,
    refetchInterval: policy.intervalMs ? Math.max(60_000, policy.intervalMs) : false,
  });
  const futuresBasis = futuresBasisQuery.data?.futures_basis ?? [];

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
  return { navigate, focusUnderlying, cffexVar, setCffexVar, expiryMonth, setExpiryMonth, windowDays,
    setWindowDays, focusBroker, setFocusBroker, instCurveMode, setInstCurveMode, wallMode,
    setWallMode, chainTab, setChainTab, lhbTypeFilter, setLhbTypeFilter, overviewQuery,
    futuresBasis, syncMutation, data, chain, inst, mkt, etfSort, brokerSort, filteredLhb,
    handleSelectEtf, focusStat, focusDisplayName,
  } as const;
}
