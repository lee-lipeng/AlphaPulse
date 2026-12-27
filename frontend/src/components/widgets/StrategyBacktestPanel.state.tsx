import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useEChart } from "../../hooks/useEChart";
import { api } from "../../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import { toast } from "../../stores/toast";
import type {
  BacktestHeatmapResponse,
  BacktestWalkForwardResponse,
  PortfolioEquityPoint,
  StrategyBacktestResponse,
  StrategyDsl,
} from "../../types/market";

type ExitRule = "none" | "close_below_ma20" | "close_below_ma10" | "rsi_overbought_80";
type LabTab = "single" | "heatmap" | "walk_forward" | "factor_ic";

interface FactorIcItem {
  factor: string;
  label: string;
  description: string;
  sample_periods: number;
  mean_rank_ic: number;
  ic_std: number;
  ic_ir: number;
  ic_positive_rate_pct: number;
  top_minus_bottom_pct: number;
  suggested_direction: "asc" | "desc";
  verdict: string;
}

interface FactorIcLabResult {
  available: boolean;
  message?: string;
  forward_days?: number;
  periods_evaluated?: number;
  universe_size?: number;
  date_range?: string;
  factors: FactorIcItem[];
}

function BacktestEquityChart({
  points,
  baselinePoints,
  title = "组合策略收益(%)",
}: {
  points: PortfolioEquityPoint[];
  baselinePoints?: PortfolioEquityPoint[];
  title?: string;
}) {
  const domRef = useEChart(
    (t) => {
      if (points.length === 0) return null;
      const dyn = getDynamicChartPalette(t);
      const baseMap = new Map(
        (baselinePoints || []).map((pt) => [pt.trade_date, pt.return_pct])
      );
      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip({
          confine: true,
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = Array.isArray(params) ? params : [];
            const idx = list[0]?.dataIndex ?? 0;
            const pt = points[idx];
            if (!pt) return "";
            const baseVal = baseMap.get(pt.trade_date);
            return [
              `<div style="font-weight:600;margin-bottom:3px;color:${t.fgStrong}">${pt.trade_date}</div>`,
              `<div style="color:${t.accent}">${title}：<b>${pt.return_pct >= 0 ? "+" : ""}${pt.return_pct.toFixed(2)}%</b></div>`,
              baseVal != null
                ? `<div style="color:${t.warn}">基准 A 收益：<b>${baseVal >= 0 ? "+" : ""}${baseVal.toFixed(2)}%</b></div>`
                : "",
              pt.benchmark_return_pct != null
                ? `<div style="color:${t.muted}">沪深300基准：<b>${pt.benchmark_return_pct >= 0 ? "+" : ""}${pt.benchmark_return_pct.toFixed(2)}%</b></div>`
                : "",
              `<div style="color:${t.danger}">策略回撤：<b>${pt.drawdown_pct.toFixed(2)}%</b></div>`,
            ]
              .filter(Boolean)
              .join("");
          },
        }),
        legend: {
          top: 2,
          left: "center",
          textStyle: { color: t.muted, fontSize: 11 },
          itemWidth: 12,
        },
        grid: { left: 52, right: 52, top: 44, bottom: 26 },
        xAxis: {
          type: "category",
          data: points.map((p) => p.trade_date.slice(5)),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.faint, fontSize: 10 },
        },
        yAxis: [
          {
            type: "value",
            name: "收益(%)",
            nameGap: 10,
            nameTextStyle: { color: t.faint, fontSize: 10, align: "left" },
            axisLabel: { color: t.faint, fontSize: 10, formatter: "{value}%" },
            splitLine: { lineStyle: { color: dyn.gridLine } },
          },
          {
            type: "value",
            name: "回撤(%)",
            nameGap: 10,
            max: 0,
            nameTextStyle: { color: t.faint, fontSize: 10, align: "right" },
            axisLabel: { color: t.faint, fontSize: 10, formatter: "{value}%" },
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: title,
            type: "line",
            yAxisIndex: 0,
            smooth: 0.2,
            showSymbol: false,
            lineStyle: { width: 2, color: t.accent },
            areaStyle: { color: dyn.accentArea, opacity: 0.22 },
            data: points.map((p) => p.return_pct),
          },
          ...(baselinePoints && baselinePoints.length > 0
            ? [
                {
                  name: "对比基准 A(%)",
                  type: "line" as const,
                  yAxisIndex: 0,
                  smooth: 0.2,
                  showSymbol: false,
                  lineStyle: { width: 1.5, color: t.warn },
                  data: points.map((p) => baseMap.get(p.trade_date) ?? null),
                },
              ]
            : []),
          {
            name: "沪深300基准(%)",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.2,
            showSymbol: false,
            lineStyle: { width: 1.5, type: "dashed", color: t.muted },
            data: points.map((p) => p.benchmark_return_pct),
          },
          {
            name: "回撤(%)",
            type: "bar",
            yAxisIndex: 1,
            barMaxWidth: 8,
            itemStyle: { color: t.danger, opacity: 0.3 },
            data: points.map((p) => p.drawdown_pct),
          },
        ],
      };
    },
    [points, baselinePoints, title]
  );

  if (points.length === 0) return null;
  return <div ref={domRef} className="h-[220px] w-full" />;
}

export { type ExitRule, type LabTab, type FactorIcItem, type FactorIcLabResult, BacktestEquityChart };

export function useStrategyBacktestPanelState({
  strategyId,
  customDsl,
  strategyLabel,
}: {
  strategyId?: string;
  customDsl?: StrategyDsl;
  strategyLabel?: string;
}) {
  const [labTab, setLabTab] = useState<LabTab>("single");
  const [days, setDays] = useState("180");
  const [maxPositions, setMaxPositions] = useState("5");
  const [stopLossPct, setStopLossPct] = useState("-6");
  const [trailingTriggerPct, setTrailingTriggerPct] = useState("8");
  const [trailingDrawdownPct, setTrailingDrawdownPct] = useState("5");
  const [maxHoldDays, setMaxHoldDays] = useState("10");
  const [useMarketGate, setUseMarketGate] = useState(true);
  const [useMacroVixGate, setUseMacroVixGate] = useState(false);
  const [exitRule, setExitRule] = useState<ExitRule>("none");
  const [wfFolds, setWfFolds] = useState("3");
  const [icFwdDays, setIcFwdDays] = useState<"5" | "10">("5");

  const [result, setResult] = useState<StrategyBacktestResponse | null>(null);
  const [baselineA, setBaselineA] = useState<StrategyBacktestResponse | null>(null);
  const [heatmapRes, setHeatmapRes] = useState<BacktestHeatmapResponse | null>(null);
  const [wfRes, setWfRes] = useState<BacktestWalkForwardResponse | null>(null);
  const [icRes, setIcRes] = useState<FactorIcLabResult | null>(null);

  const mutation = useMutation({
    mutationFn: (override?: { stopLoss?: number; holdDays?: number }) =>
      api.runStrategyBacktest({
        strategy_id: strategyId || null,
        custom_dsl: customDsl || null,
        days: Number(days) || 180,
        max_positions: Number(maxPositions) || 5,
        stop_loss_pct: override?.stopLoss ?? (Number(stopLossPct) || -6),
        trailing_trigger_pct: Number(trailingTriggerPct) || 8,
        trailing_drawdown_pct: Number(trailingDrawdownPct) || 5,
        max_hold_days: override?.holdDays ?? (Number(maxHoldDays) || 10),
        use_market_gate: useMarketGate,
        use_macro_vix_gate: useMacroVixGate,
        exit_indicator_rule: exitRule,
      }),
    onSuccess: (res) => {
      setResult(res);
      if (res.status !== "ok") toast.info(res.message || "样本不足");
      else toast.ok(`组合回测完成：${res.strategy_name}`);
    },
    onError: (err: Error) => toast.error(err.message || "组合回测执行失败"),
  });

  const heatmapMutation = useMutation({
    mutationFn: () =>
      api.runBacktestHeatmap({
        strategy_id: strategyId || null,
        custom_dsl: customDsl || null,
        days: Number(days) || 180,
        max_positions: Number(maxPositions) || 5,
        trailing_trigger_pct: Number(trailingTriggerPct) || 8,
        trailing_drawdown_pct: Number(trailingDrawdownPct) || 5,
        use_market_gate: useMarketGate,
        exit_indicator_rule: exitRule,
      }),
    onSuccess: (res) => {
      setHeatmapRes(res);
      if (res.status !== "ok") toast.info(res.message || "样本不足");
      else toast.ok("二维参数敏感性热力图扫描完成");
    },
    onError: (err: Error) => toast.error(err.message || "热力图扫描失败"),
  });

  const wfMutation = useMutation({
    mutationFn: () =>
      api.runBacktestWalkForward({
        strategy_id: strategyId || null,
        custom_dsl: customDsl || null,
        days: Math.max(120, Number(days) || 240),
        folds: Number(wfFolds) || 3,
        max_positions: Number(maxPositions) || 5,
        trailing_trigger_pct: Number(trailingTriggerPct) || 8,
        trailing_drawdown_pct: Number(trailingDrawdownPct) || 5,
        use_market_gate: useMarketGate,
        exit_indicator_rule: exitRule,
      }),
    onSuccess: (res) => {
      setWfRes(res);
      if (res.status !== "ok") toast.info(res.message || "样本不足");
      else toast.ok("Walk-Forward 样本外滚动检验完成");
    },
    onError: (err: Error) => toast.error(err.message || "Walk-Forward 检验失败"),
  });

  const icMutation = useMutation({
    mutationFn: async () => {
      const res = await api.invokeDataTool("evaluate_factor_ic", {
        forward_days: Number(icFwdDays),
        lookback_days: Number(days) || 180,
        universe_limit: 150,
      });
      if (!res.ok) throw new Error(res.error || "单因子 IC 插件执行失败");
      return res.data as unknown as FactorIcLabResult;
    },
    onSuccess: (res) => {
      setIcRes(res);
      if (!res.available) toast.info(res.message || "本地样本不足");
      else toast.ok(`已完成 ${res.factors.length} 项量价因子 RankIC 检验`);
    },
    onError: (err: Error) => toast.error(err.message || "单因子 IC 检验失败"),
  });

  const s = result?.summary;
  const sA = baselineA?.summary;
  return { strategyId, strategyLabel, labTab, setLabTab, days, setDays, maxPositions, setMaxPositions,
    stopLossPct, setStopLossPct, trailingTriggerPct, setTrailingTriggerPct, trailingDrawdownPct,
    setTrailingDrawdownPct, maxHoldDays, setMaxHoldDays, useMarketGate, setUseMarketGate,
    useMacroVixGate, setUseMacroVixGate, exitRule, setExitRule, wfFolds, setWfFolds, icFwdDays,
    setIcFwdDays, result, baselineA, setBaselineA, heatmapRes, wfRes, icRes, mutation,
    heatmapMutation, wfMutation, icMutation, s, sA,
  } as const;
}
