/**
 * 组合级事件驱动策略回测实验室（StrategyBacktestPanel）：
 * 嵌入 ScreenerPage，对当前选中内置策略或自定义 DSL 运行严格 A 股 T+1 组合级回测
 * （含一字涨跌停过滤、滑点/佣金/印花税、硬止损、移动止盈、最长持有期与沪深300 MA20 大盘闸门）。
 */

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { FlaskConical, Play } from "lucide-react";
import { useEChart } from "../../hooks/useEChart";
import { api } from "../../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import { formatPct, trendClass } from "../../lib/format";
import { toast } from "../../stores/toast";
import type { PortfolioEquityPoint, StrategyBacktestResponse, StrategyDsl } from "../../types/market";
import { Button, NumberInput, Switch } from "../ui/primitives";

function BacktestEquityChart({ points }: { points: PortfolioEquityPoint[] }) {
  const domRef = useEChart(
    (t) => {
      if (points.length === 0) return null;
      const dyn = getDynamicChartPalette(t);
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
            return [
              `<div style="font-weight:600;margin-bottom:3px;color:${t.fgStrong}">${pt.trade_date}</div>`,
              `<div style="color:${t.accent}">策略净值收益：<b>${pt.return_pct >= 0 ? "+" : ""}${pt.return_pct.toFixed(2)}%</b></div>`,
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
            name: "组合策略收益(%)",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.2,
            showSymbol: false,
            lineStyle: { width: 2, color: t.accent },
            areaStyle: { color: dyn.accentArea, opacity: 0.22 },
            data: points.map((p) => p.return_pct),
          },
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
    [points]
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
  const [days, setDays] = useState("180");
  const [maxPositions, setMaxPositions] = useState("5");
  const [stopLossPct, setStopLossPct] = useState("-6");
  const [trailingTriggerPct, setTrailingTriggerPct] = useState("8");
  const [trailingDrawdownPct, setTrailingDrawdownPct] = useState("5");
  const [maxHoldDays, setMaxHoldDays] = useState("10");
  const [useMarketGate, setUseMarketGate] = useState(true);
  const [result, setResult] = useState<StrategyBacktestResponse | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      api.runStrategyBacktest({
        strategy_id: strategyId || null,
        custom_dsl: customDsl || null,
        days: Number(days) || 180,
        max_positions: Number(maxPositions) || 5,
        stop_loss_pct: Number(stopLossPct) || -6,
        trailing_trigger_pct: Number(trailingTriggerPct) || 8,
        trailing_drawdown_pct: Number(trailingDrawdownPct) || 5,
        max_hold_days: Number(maxHoldDays) || 10,
        use_market_gate: useMarketGate,
      }),
    onSuccess: (res) => {
      setResult(res);
      if (res.status !== "ok") {
        toast.info(res.message || "样本不足");
      } else {
        toast.ok(`组合回测完成：${res.strategy_name}`);
      }
    },
    onError: (err: Error) => {
      toast.error(err.message || "组合回测执行失败");
    },
  });

  const s = result?.summary;

  return (
    <div className="panel">
      <div className="panel-head">
        <span className="panel-title inline-flex items-center gap-1.5">
          <FlaskConical className="h-3.5 w-3.5 text-accent" />
          组合级事件驱动回测实验室（A股严格 T+1 · 涨跌停过滤 · 真实滑点与税费）
        </span>
        <span className="text-2xs text-faint">当前策略：{strategyLabel || strategyId || "自定义DSL"}</span>
      </div>

      <div className="space-y-3 p-3 text-xs">
        {/* 参数栏 */}
        <div className="grid grid-cols-2 items-end gap-2 rounded-[3px] border border-line bg-canvas p-2.5 md:grid-cols-8">
          <label className="space-y-0.5">
            <span className="text-2xs text-faint">回测天数</span>
            <NumberInput value={days} onChange={setDays} controlSize="sm" />
          </label>
          <label className="space-y-0.5">
            <span className="text-2xs text-faint">最大持股数</span>
            <NumberInput value={maxPositions} onChange={setMaxPositions} controlSize="sm" />
          </label>
          <label className="space-y-0.5">
            <span className="text-2xs text-faint">硬止损(%)</span>
            <NumberInput value={stopLossPct} onChange={setStopLossPct} controlSize="sm" />
          </label>
          <label className="space-y-0.5">
            <span className="text-2xs text-faint">移动止盈触发%</span>
            <NumberInput value={trailingTriggerPct} onChange={setTrailingTriggerPct} controlSize="sm" />
          </label>
          <label className="space-y-0.5">
            <span className="text-2xs text-faint">高点回撤止盈%</span>
            <NumberInput value={trailingDrawdownPct} onChange={setTrailingDrawdownPct} controlSize="sm" />
          </label>
          <label className="space-y-0.5">
            <span className="text-2xs text-faint">最长持有(日)</span>
            <NumberInput value={maxHoldDays} onChange={setMaxHoldDays} controlSize="sm" />
          </label>
          <div className="flex flex-col justify-end gap-1 pb-0.5">
            <span className="text-2xs text-faint">HS300 MA20 闸门</span>
            <div className="flex items-center gap-1.5">
              <Switch
                on={useMarketGate}
                onChange={() => setUseMarketGate((v) => !v)}
                ariaLabel="沪深300 MA20 大盘闸门"
              />
              <span className="text-2xs text-muted">{useMarketGate ? "开启" : "关闭"}</span>
            </div>
          </div>
          <Button
            size="sm"
            variant="primary"
            loading={mutation.isPending}
            onClick={() => mutation.mutate()}
          >
            <Play className="h-3.5 w-3.5" />
            运行回测
          </Button>
        </div>

        {result && result.status !== "ok" && (
          <div className="rounded-[3px] border border-warn/40 bg-warn/10 p-2.5 text-xs text-fg">
            {result.message || "数据湖历史样本不足，请先在系统配置页补齐日线。"}
          </div>
        )}

        {s && result && (
          <div className="space-y-3">
            {/* 回测核心绩效 KPI */}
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
                <div className="num text-2xs text-faint">¥{Math.round(s.final_equity).toLocaleString("zh-CN")}</div>
              </div>
              <div className="rounded-[3px] border border-line bg-canvas p-2">
                <div className="text-2xs text-faint">最大回撤</div>
                <div className="num mt-0.5 text-base font-semibold text-danger">
                  {s.max_drawdown_pct.toFixed(2)}%
                </div>
                <div className="num text-2xs text-faint">覆盖 {result.params?.universe_tested ?? 0} 只股票</div>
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

            <BacktestEquityChart points={result.equity_curve} />

            {/* 牛熊市胜率矩阵 + 最近成交记录 */}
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
      </div>
    </div>
  );
}
