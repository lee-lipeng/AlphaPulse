/**
 * 组合级事件驱动策略回测与防过拟合实验室（StrategyBacktestPanel · v2.0）：
 * 1. 单次回测：严格 A 股 T+1、分板块涨跌停、硬止损、移动追踪止盈、可选指标离场条件与策略 A/B 基准留存对比；
 * 2. 二维参数敏感性热力图：扫描硬止损 × 最长持有周期网格，鉴别稳健参数高原 vs 过拟合孤岛；
 * 3. Walk-Forward 样本外防过拟合检验：滚动样本内(IS)寻优 + 样本外(OOS)盲测拼接净值曲线；
 * 4. 本地单因子 RankIC / IC_IR 实验室：通过开放工具网关调用插件 `evaluate_factor_ic`。
 */

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { FlaskConical, Grid3X3, Pin, Play, ShieldCheck, Sliders } from "lucide-react";
import { useEChart } from "../../hooks/useEChart";
import { api } from "../../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import { formatPct, trendClass } from "../../lib/format";
import { toast } from "../../stores/toast";
import type {
  BacktestHeatmapResponse,
  BacktestWalkForwardResponse,
  PortfolioEquityPoint,
  StrategyBacktestResponse,
  StrategyDsl,
} from "../../types/market";
import { Button, NumberInput, Segmented, Select, Switch } from "../ui/primitives";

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
          top: 0,
          left: "center",
          textStyle: { color: t.muted, fontSize: 11 },
          itemWidth: 12,
        },
        grid: { left: 48, right: 44, top: 30, bottom: 24 },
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
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10, formatter: "{value}%" },
            splitLine: { lineStyle: { color: dyn.gridLine } },
          },
          {
            type: "value",
            name: "回撤(%)",
            max: 0,
            nameTextStyle: { color: t.faint, fontSize: 10 },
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

export function StrategyBacktestPanel({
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

  return (
    <div className="panel">
      <div className="panel-head flex-wrap gap-2">
        <span className="panel-title inline-flex items-center gap-1.5">
          <FlaskConical className="h-3.5 w-3.5 text-accent" />
          组合级回测与防过拟合实验室（T+1 · 参数热力图 · Walk-Forward · 因子 IC）
        </span>
        <div className="flex flex-wrap items-center gap-2">
          <Segmented<LabTab>
            size="sm"
            ariaLabel="回测实验室子模式"
            value={labTab}
            onChange={setLabTab}
            options={[
              { value: "single", label: "单次回测 & A/B" },
              { value: "heatmap", label: "参数热力图" },
              { value: "walk_forward", label: "Walk-Forward" },
              { value: "factor_ic", label: "因子 IC (插件)" },
            ]}
          />
          <span className="text-2xs text-faint">
            {strategyLabel || strategyId || "自定义DSL"}
            {result?.strategy_source === "plugin" && (
              <span className="ml-1.5 rounded-[2px] border border-accent/40 bg-accent-deep px-1 py-0.5 text-accent">
                Python 插件
              </span>
            )}
          </span>
        </div>
      </div>

      <div className="space-y-3 p-3 text-xs">
        {/* 共享基础风控参数栏 */}
        {labTab !== "factor_ic" && (
          <div className="grid grid-cols-2 items-end gap-2 rounded-[3px] border border-line bg-canvas p-2.5 md:grid-cols-9">
            <label className="space-y-0.5">
              <span className="text-2xs text-faint">回测天数</span>
              <NumberInput value={days} onChange={setDays} controlSize="sm" />
            </label>
            <label className="space-y-0.5">
              <span className="text-2xs text-faint">最大持股</span>
              <NumberInput value={maxPositions} onChange={setMaxPositions} controlSize="sm" />
            </label>
            {labTab === "single" ? (
              <label className="space-y-0.5">
                <span className="text-2xs text-faint">硬止损(%)</span>
                <NumberInput value={stopLossPct} onChange={setStopLossPct} controlSize="sm" />
              </label>
            ) : labTab === "walk_forward" ? (
              <label className="space-y-0.5">
                <span className="text-2xs text-faint">滚动折数</span>
                <Select controlSize="sm" value={wfFolds} onChange={(e) => setWfFolds(e.target.value)}>
                  <option value="2">2 折</option>
                  <option value="3">3 折(推荐)</option>
                  <option value="4">4 折</option>
                </Select>
              </label>
            ) : (
              <div className="space-y-0.5">
                <span className="text-2xs text-faint">止损网格</span>
                <div className="num flex h-7 items-center rounded-[3px] border border-line bg-surface px-2 text-2xs text-muted">
                  -4/-6/-8/-10%
                </div>
              </div>
            )}
            <label className="space-y-0.5">
              <span className="text-2xs text-faint">止盈触发%</span>
              <NumberInput value={trailingTriggerPct} onChange={setTrailingTriggerPct} controlSize="sm" />
            </label>
            <label className="space-y-0.5">
              <span className="text-2xs text-faint">回撤止盈%</span>
              <NumberInput value={trailingDrawdownPct} onChange={setTrailingDrawdownPct} controlSize="sm" />
            </label>
            {labTab === "single" ? (
              <label className="space-y-0.5">
                <span className="text-2xs text-faint">最长持有(日)</span>
                <NumberInput value={maxHoldDays} onChange={setMaxHoldDays} controlSize="sm" />
              </label>
            ) : (
              <div className="space-y-0.5">
                <span className="text-2xs text-faint">持有周期网格</span>
                <div className="num flex h-7 items-center rounded-[3px] border border-line bg-surface px-2 text-2xs text-muted">
                  5/10/15/20日
                </div>
              </div>
            )}
            <label className="space-y-0.5">
              <span className="text-2xs text-faint">指标退出条件</span>
              <Select
                controlSize="sm"
                value={exitRule}
                onChange={(e) => setExitRule(e.target.value as ExitRule)}
              >
                <option value="none">仅止损/周期</option>
                <option value="close_below_ma20">跌破 MA20</option>
                <option value="close_below_ma10">跌破 MA10</option>
                <option value="rsi_overbought_80">RSI14≥80止盈</option>
              </Select>
            </label>
            <div className="flex flex-col justify-end gap-1 pb-0.5">
              <span className="text-2xs text-faint">HS300 闸门</span>
              <div className="flex items-center gap-1.5">
                <Switch
                  on={useMarketGate}
                  onChange={() => setUseMarketGate((v) => !v)}
                  ariaLabel="沪深300 MA20 大盘闸门"
                />
                <span className="text-2xs text-muted">{useMarketGate ? "开" : "关"}</span>
              </div>
            </div>
            {labTab === "single" && (
              <div className="flex flex-col justify-end gap-1 pb-0.5">
                <span
                  className="text-2xs text-faint"
                  title="跨市场宏观闸门：全球 VIX≥26 或国内情绪<25 恐慌期禁止开新仓"
                >
                  全球VIX/情绪闸门
                </span>
                <div className="flex items-center gap-1.5">
                  <Switch
                    on={useMacroVixGate}
                    onChange={() => setUseMacroVixGate((v) => !v)}
                    ariaLabel="开启全球 VIX 与情绪跨市场宏观闸门"
                  />
                  <span className="text-2xs text-muted">{useMacroVixGate ? "开" : "关"}</span>
                </div>
              </div>
            )}
            <div>
              {labTab === "single" && (
                <Button
                  size="sm"
                  variant="primary"
                  className="w-full"
                  loading={mutation.isPending}
                  onClick={() => mutation.mutate(undefined)}
                >
                  <Play className="h-3.5 w-3.5" />
                  运行回测
                </Button>
              )}
              {labTab === "heatmap" && (
                <Button
                  size="sm"
                  variant="primary"
                  className="w-full"
                  loading={heatmapMutation.isPending}
                  onClick={() => heatmapMutation.mutate()}
                >
                  <Grid3X3 className="h-3.5 w-3.5" />
                  扫描网格
                </Button>
              )}
              {labTab === "walk_forward" && (
                <Button
                  size="sm"
                  variant="primary"
                  className="w-full"
                  loading={wfMutation.isPending}
                  onClick={() => wfMutation.mutate()}
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  样本外验证
                </Button>
              )}
            </div>
          </div>
        )}

        {/* === 子页签 1：单次回测 + A/B 对比 === */}
        {labTab === "single" && (
          <>
            {result && result.status !== "ok" && (
              <div className="rounded-[3px] border border-warn/40 bg-warn/10 p-2.5 text-xs text-fg">
                {result.message || "数据湖历史样本不足，请先在系统配置页补齐日线。"}
              </div>
            )}

            {s && result && (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-2xs text-muted">
                    {baselineA
                      ? `已固定基准 A：「${baselineA.strategy_name}」（止损 ${baselineA.params?.stop_loss_pct}% / 持有 ${baselineA.params?.max_hold_days}日），修改参数再跑即自动并排对比`
                      : "可将本次回测结果固定为对比基准 A，调参或切换策略后再跑即可同图对照"}
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Button
                      size="sm"
                      onClick={() => {
                        setBaselineA(result);
                        toast.ok(`已将当前回测固定为对比基准 A (${result.strategy_name})`);
                      }}
                    >
                      <Pin className="h-3 w-3" />
                      设为 A 基准
                    </Button>
                    {baselineA && (
                      <Button size="sm" onClick={() => setBaselineA(null)}>
                        清除对比 A
                      </Button>
                    )}
                  </div>
                </div>

                {/* A/B 核心差异对照条 */}
                {sA && baselineA && (
                  <div className="overflow-x-auto rounded-[3px] border border-accent/40 bg-canvas p-2">
                    <div className="mb-1 text-2xs font-medium text-accent">
                      策略 A/B 绩效对比（A：{baselineA.strategy_name} vs B 当前：{result.strategy_name}）
                    </div>
                    <table className="dt w-full text-2xs">
                      <thead>
                        <tr>
                          <th>版本</th>
                          <th className="text-right">累计收益</th>
                          <th className="text-right">超额收益</th>
                          <th className="text-right">最大回撤</th>
                          <th className="text-right">夏普比率</th>
                          <th className="text-right">胜率</th>
                          <th className="text-right">盈亏比</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr>
                          <td className="font-medium text-warn">基准 A</td>
                          <td className={`num text-right ${trendClass(sA.total_return_pct)}`}>
                            {formatPct(sA.total_return_pct)}
                          </td>
                          <td className={`num text-right ${trendClass(sA.excess_return_pct)}`}>
                            {formatPct(sA.excess_return_pct)}
                          </td>
                          <td className="num text-right text-danger">{sA.max_drawdown_pct.toFixed(2)}%</td>
                          <td className="num text-right">{sA.sharpe_ratio?.toFixed(2) ?? "—"}</td>
                          <td className="num text-right">{sA.win_rate_pct.toFixed(1)}%</td>
                          <td className="num text-right">
                            {sA.profit_loss_ratio != null ? `${sA.profit_loss_ratio.toFixed(2)}:1` : "—"}
                          </td>
                        </tr>
                        <tr>
                          <td className="font-medium text-accent">当前 B</td>
                          <td className={`num text-right font-semibold ${trendClass(s.total_return_pct)}`}>
                            {formatPct(s.total_return_pct)}
                          </td>
                          <td className={`num text-right font-semibold ${trendClass(s.excess_return_pct)}`}>
                            {formatPct(s.excess_return_pct)}
                          </td>
                          <td className="num text-right font-semibold text-danger">
                            {s.max_drawdown_pct.toFixed(2)}%
                          </td>
                          <td className="num text-right font-semibold">
                            {s.sharpe_ratio?.toFixed(2) ?? "—"}
                          </td>
                          <td className="num text-right font-semibold">{s.win_rate_pct.toFixed(1)}%</td>
                          <td className="num text-right font-semibold">
                            {s.profit_loss_ratio != null ? `${s.profit_loss_ratio.toFixed(2)}:1` : "—"}
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                )}

                <div className="grid grid-cols-2 gap-2 md:grid-cols-6">
                  <div className="rounded-[3px] border border-line bg-canvas p-2">
                    <div className="text-2xs text-faint">策略累计 / 超额</div>
                    <div className={`num mt-0.5 text-base font-semibold ${trendClass(s.total_return_pct)}`}>
                      {formatPct(s.total_return_pct)}
                    </div>
                    <div className={`num text-2xs ${trendClass(s.excess_return_pct)}`}>
                      超额 {formatPct(s.excess_return_pct)}
                    </div>
                  </div>
                  <div className="rounded-[3px] border border-line bg-canvas p-2">
                    <div className="text-2xs text-faint">年化收益 / 期末资产</div>
                    <div className={`num mt-0.5 text-base font-semibold ${trendClass(s.annualized_return_pct)}`}>
                      {formatPct(s.annualized_return_pct)}
                    </div>
                    <div className="num text-2xs text-faint">
                      ¥{Math.round(s.final_equity).toLocaleString("zh-CN")}
                    </div>
                  </div>
                  <div className="rounded-[3px] border border-line bg-canvas p-2">
                    <div className="text-2xs text-faint">最大回撤</div>
                    <div className="num mt-0.5 text-base font-semibold text-danger">
                      {s.max_drawdown_pct.toFixed(2)}%
                    </div>
                    <div className="num text-2xs text-faint">
                      覆盖 {result.params?.universe_tested ?? 0} 股 · 真RPS/分板块涨跌停
                    </div>
                  </div>
                  <div className="rounded-[3px] border border-line bg-canvas p-2">
                    <div className="text-2xs text-faint">夏普 / 卡玛比率</div>
                    <div className="num mt-0.5 text-base font-semibold text-accent">
                      {s.sharpe_ratio != null ? s.sharpe_ratio.toFixed(2) : "—"}
                    </div>
                    <div className="num text-2xs text-muted">
                      Calmar {s.calmar_ratio != null ? s.calmar_ratio.toFixed(2) : "—"}
                    </div>
                  </div>
                  <div className="rounded-[3px] border border-line bg-canvas p-2">
                    <div className="text-2xs text-faint">胜率 / 交易笔数</div>
                    <div className="num mt-0.5 text-base font-semibold text-fg-strong">
                      {s.win_rate_pct.toFixed(1)}%
                    </div>
                    <div className="num text-2xs text-faint">共 {s.total_trades} 笔闭环</div>
                  </div>
                  <div className="rounded-[3px] border border-line bg-canvas p-2">
                    <div className="text-2xs text-faint">盈亏比</div>
                    <div className="num mt-0.5 text-base font-semibold text-ok">
                      {s.profit_loss_ratio != null ? `${s.profit_loss_ratio.toFixed(2)}:1` : "—"}
                    </div>
                    <div className="num text-2xs text-muted">
                      +{s.avg_win_pct.toFixed(1)}% / -{s.avg_loss_pct.toFixed(1)}%
                    </div>
                  </div>
                </div>

                <BacktestEquityChart
                  points={result.equity_curve}
                  baselinePoints={baselineA?.equity_curve}
                />

                <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
                  <div className="overflow-x-auto rounded-[3px] border border-line lg:col-span-4">
                    <div className="border-b border-line bg-canvas px-2.5 py-1.5 text-2xs font-medium text-fg-strong">
                      分大盘行情状态胜率矩阵
                    </div>
                    <table className="dt w-full text-2xs">
                      <thead>
                        <tr>
                          <th>开仓时行情</th>
                          <th className="text-right">交易数</th>
                          <th className="text-right">胜率</th>
                          <th className="text-right">单笔均盈</th>
                        </tr>
                      </thead>
                      <tbody>
                        {result.regime_breakdown.map((rg) => (
                          <tr key={rg.regime}>
                            <td className="font-medium text-fg-strong">{rg.regime}</td>
                            <td className="num text-right">{rg.trades}</td>
                            <td className="num text-right">{rg.win_rate_pct.toFixed(1)}%</td>
                            <td className={`num text-right font-semibold ${trendClass(rg.avg_pnl_pct)}`}>
                              {formatPct(rg.avg_pnl_pct)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    {result.multi_regime_breakdown &&
                      (result.multi_regime_breakdown.global_vix.length > 0 ||
                        result.multi_regime_breakdown.breadth.length > 0 ||
                        result.multi_regime_breakdown.sentiment.length > 0) && (
                        <>
                          <div className="border-y border-line bg-canvas px-2.5 py-1.5 text-2xs font-medium text-fg-strong">
                            多维跨市场 Regime 胜率拆解（宽度 / 情绪 / 全球 VIX）
                          </div>
                          <table className="dt w-full text-2xs">
                            <thead>
                              <tr>
                                <th>跨市场状态</th>
                                <th className="text-right">交易数</th>
                                <th className="text-right">胜率</th>
                                <th className="text-right">单笔均盈</th>
                              </tr>
                            </thead>
                            <tbody>
                              {[
                                ...result.multi_regime_breakdown.global_vix.map((rg) => ({ ...rg, _dim: "vix" })),
                                ...result.multi_regime_breakdown.breadth.map((rg) => ({ ...rg, _dim: "breadth" })),
                                ...result.multi_regime_breakdown.sentiment.map((rg) => ({ ...rg, _dim: "sent" })),
                              ].map((rg) => (
                                <tr key={`mr-${rg._dim}-${rg.regime}`}>
                                  <td className="text-muted">{rg.regime}</td>
                                  <td className="num text-right">{rg.trades}</td>
                                  <td className="num text-right">{rg.win_rate_pct.toFixed(1)}%</td>
                                  <td
                                    className={`num text-right font-semibold ${trendClass(rg.avg_pnl_pct)}`}
                                  >
                                    {formatPct(rg.avg_pnl_pct)}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </>
                      )}
                  </div>

                  <div className="overflow-x-auto rounded-[3px] border border-line lg:col-span-8">
                    <div className="border-b border-line bg-canvas px-2.5 py-1.5 text-2xs font-medium text-fg-strong">
                      模拟成交记录（最近 {Math.min(15, result.trades.length)} 笔）
                    </div>
                    <table className="dt w-full text-2xs">
                      <thead>
                        <tr>
                          <th>代码</th>
                          <th>买入→卖出</th>
                          <th className="text-right">买价/卖价</th>
                          <th className="text-right">持有</th>
                          <th className="text-right">净收益</th>
                          <th>离场原因</th>
                        </tr>
                      </thead>
                      <tbody>
                        {result.trades.slice(0, 15).map((tr, i) => (
                          <tr key={`${tr.symbol}-${tr.entry_date}-${i}`}>
                            <td className="num font-medium text-fg-strong">{tr.symbol}</td>
                            <td className="num text-faint">
                              {tr.entry_date.slice(5)} → {tr.exit_date.slice(5)}
                            </td>
                            <td className="num text-right">
                              {tr.entry_price.toFixed(2)} / {tr.exit_price.toFixed(2)}
                            </td>
                            <td className="num text-right text-muted">{tr.hold_days}d</td>
                            <td className={`num text-right font-semibold ${trendClass(tr.pnl_pct)}`}>
                              {formatPct(tr.pnl_pct)}
                            </td>
                            <td className="text-muted">{tr.exit_reason}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            )}
          </>
        )}

        {/* === 子页签 2：二维参数敏感性热力图 === */}
        {labTab === "heatmap" && heatmapRes && (
          <div className="space-y-2.5">
            {heatmapRes.status !== "ok" ? (
              <div className="rounded-[3px] border border-warn/40 bg-warn/10 p-2.5 text-xs">
                {heatmapRes.message}
              </div>
            ) : (
              <>
                <div
                  className={`rounded-[3px] border px-3 py-2 text-xs ${
                    heatmapRes.robustness === "high"
                      ? "border-ok/40 bg-ok/10 text-fg-strong"
                      : heatmapRes.robustness === "low"
                        ? "border-danger/40 bg-danger/10 text-fg-strong"
                        : "border-warn/40 bg-warn/10 text-fg-strong"
                  }`}
                >
                  {heatmapRes.diagnosis}
                </div>
                <div className="overflow-x-auto rounded-[3px] border border-line">
                  <table className="dt w-full text-2xs">
                    <thead>
                      <tr>
                        <th>止损 \ 最长持有</th>
                        {heatmapRes.hold_days_values.map((hd) => (
                          <th key={hd} className="text-center">
                            {hd} 交易日
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {heatmapRes.stop_loss_values.map((sl) => (
                        <tr key={sl}>
                          <td className="num font-medium text-fg-strong">止损 {sl}%</td>
                          {heatmapRes.hold_days_values.map((hd) => {
                            const cell = heatmapRes.cells.find(
                              (c) => c.stop_loss_pct === sl && c.max_hold_days === hd
                            );
                            if (!cell) return <td key={hd} className="text-center">—</td>;
                            const bg =
                              cell.total_return_pct >= 8
                                ? "bg-[var(--color-up)]/20"
                                : cell.total_return_pct > 0
                                  ? "bg-[var(--color-up)]/10"
                                  : cell.total_return_pct <= -8
                                    ? "bg-[var(--color-down)]/20"
                                    : "bg-[var(--color-down)]/10";
                            const isBest =
                              heatmapRes.best_cell &&
                              heatmapRes.best_cell.stop_loss_pct === sl &&
                              heatmapRes.best_cell.max_hold_days === hd;
                            return (
                              <td key={hd} className={`num p-0 text-center ${bg}`}>
                                <button
                                  type="button"
                                  onClick={() => {
                                    setStopLossPct(String(sl));
                                    setMaxHoldDays(String(hd));
                                    setLabTab("single");
                                    mutation.mutate({ stopLoss: sl, holdDays: hd });
                                  }}
                                  title={`点击应用「止损 ${sl}% / 持有 ${hd}日」并立即运行单次回测`}
                                  className={`block h-full w-full px-2 py-1.5 transition-colors hover:bg-accent/20 ${
                                    isBest ? "ring-1 ring-inset ring-accent" : ""
                                  }`}
                                >
                                  <div className={`font-semibold ${trendClass(cell.total_return_pct)}`}>
                                    {isBest ? "★ " : ""}
                                    {formatPct(cell.total_return_pct)}
                                  </div>
                                  <div className="text-[10px] text-muted">
                                    S {cell.sharpe_ratio?.toFixed(2) ?? "—"} · DD {cell.max_drawdown_pct.toFixed(1)}%
                                  </div>
                                </button>
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        )}

        {/* === 子页签 3：Walk-Forward 样本外滚动防过拟合检验 === */}
        {labTab === "walk_forward" && wfRes && (
          <div className="space-y-2.5">
            {wfRes.status !== "ok" || !wfRes.summary ? (
              <div className="rounded-[3px] border border-warn/40 bg-warn/10 p-2.5 text-xs">
                {wfRes.message}
              </div>
            ) : (
              <>
                <div
                  className={`rounded-[3px] border px-3 py-2 text-xs ${
                    wfRes.summary.overfit_risk === "low"
                      ? "border-ok/40 bg-ok/10 text-fg-strong"
                      : wfRes.summary.overfit_risk === "high"
                        ? "border-danger/40 bg-danger/10 text-fg-strong"
                        : "border-warn/40 bg-warn/10 text-fg-strong"
                  }`}
                >
                  {wfRes.summary.verdict}
                </div>
                <BacktestEquityChart
                  points={wfRes.oos_equity_curve}
                  title="样本外 (OOS) 滚动拼接净值(%)"
                />
                <div className="overflow-x-auto rounded-[3px] border border-line">
                  <table className="dt w-full text-2xs">
                    <thead>
                      <tr>
                        <th>折次</th>
                        <th>样本内 (IS) 寻优区间</th>
                        <th>样本外 (OOS) 盲测区间</th>
                        <th>IS 最优参数</th>
                        <th className="text-right">IS 收益</th>
                        <th className="text-right">OOS 收益</th>
                        <th className="text-right">OOS 回撤</th>
                        <th className="text-right">OOS 胜率/笔数</th>
                      </tr>
                    </thead>
                    <tbody>
                      {wfRes.folds.map((f) => (
                        <tr key={f.fold}>
                          <td className="num font-medium text-fg-strong">Fold #{f.fold}</td>
                          <td className="num text-faint">{f.is_range}</td>
                          <td className="num text-fg">{f.oos_range}</td>
                          <td className="num text-accent">
                            止损 {f.best_stop_loss_pct}% / 持有 {f.best_max_hold_days}d
                          </td>
                          <td className={`num text-right ${trendClass(f.is_return_pct)}`}>
                            {formatPct(f.is_return_pct)}
                          </td>
                          <td className={`num text-right font-semibold ${trendClass(f.oos_return_pct)}`}>
                            {formatPct(f.oos_return_pct)}
                          </td>
                          <td className="num text-right text-danger">
                            {f.oos_max_drawdown_pct.toFixed(1)}%
                          </td>
                          <td className="num text-right text-muted">
                            {f.oos_win_rate_pct.toFixed(0)}% ({f.oos_trades})
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        )}

        {/* === 子页签 4：本地单因子 RankIC / IC_IR 实验室（插件驱动） === */}
        {labTab === "factor_ic" && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[3px] border border-line bg-canvas p-2.5">
              <div className="inline-flex items-center gap-1.5 text-xs text-fg-strong">
                <Sliders className="h-3.5 w-3.5 text-accent" />
                <span>基于本地 DuckDB 历史截面检验常见量价因子的真实预测力（插件 `evaluate_factor_ic`）</span>
              </div>
              <div className="flex items-center gap-2">
                <Segmented<"5" | "10">
                  size="sm"
                  ariaLabel="因子预测持有期"
                  value={icFwdDays}
                  onChange={setIcFwdDays}
                  options={[
                    { value: "5", label: "预测 T+5" },
                    { value: "10", label: "预测 T+10" },
                  ]}
                />
                <Button
                  size="sm"
                  variant="primary"
                  loading={icMutation.isPending}
                  onClick={() => icMutation.mutate()}
                >
                  <Play className="h-3 w-3" />
                  运行因子 IC 检验
                </Button>
              </div>
            </div>

            {icRes && !icRes.available && (
              <div className="rounded-[3px] border border-warn/40 bg-warn/10 p-2.5 text-xs">
                {icRes.message}
              </div>
            )}

            {icRes && icRes.available && (
              <div className="overflow-x-auto rounded-[3px] border border-line">
                <div className="border-b border-line bg-canvas px-2.5 py-1.5 text-2xs text-muted">
                  样本区间 {icRes.date_range} · 标的池 {icRes.universe_size} 股 · 评估 {icRes.periods_evaluated} 个横截面（预测未来 T+{icRes.forward_days}）
                </div>
                <table className="dt w-full text-2xs">
                  <thead>
                    <tr>
                      <th>因子名称</th>
                      <th className="text-right">RankIC 均值</th>
                      <th className="text-right">IC_IR (稳定性)</th>
                      <th className="text-right">IC&gt;0 胜率</th>
                      <th className="text-right">Top20%-Bot20%</th>
                      <th>建议打分方向</th>
                      <th>实证有效性判定</th>
                    </tr>
                  </thead>
                  <tbody>
                    {icRes.factors.map((f) => (
                      <tr key={f.factor}>
                        <td>
                          <span className="font-medium text-fg-strong">{f.label}</span>
                          <span className="ml-1.5 text-faint">{f.description}</span>
                        </td>
                        <td className={`num text-right font-semibold ${trendClass(f.mean_rank_ic)}`}>
                          {f.mean_rank_ic >= 0 ? "+" : ""}
                          {f.mean_rank_ic.toFixed(4)}
                        </td>
                        <td className={`num text-right font-semibold ${trendClass(f.ic_ir)}`}>
                          {f.ic_ir >= 0 ? "+" : ""}
                          {f.ic_ir.toFixed(3)}
                        </td>
                        <td className="num text-right text-muted">{f.ic_positive_rate_pct.toFixed(1)}%</td>
                        <td className={`num text-right ${trendClass(f.top_minus_bottom_pct)}`}>
                          {formatPct(f.top_minus_bottom_pct)}
                        </td>
                        <td>
                          <span className="tag text-2xs">
                            {f.suggested_direction === "desc" ? "越大越好 (desc)" : "越小越好 (asc)"}
                          </span>
                        </td>
                        <td className="font-medium text-fg-strong">{f.verdict}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
