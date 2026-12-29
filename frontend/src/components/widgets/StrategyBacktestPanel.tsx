/**
 * 组合级事件驱动策略回测与防过拟合实验室（StrategyBacktestPanel · v2.0）：
 * 1. 单次回测：严格 A 股 T+1、分板块涨跌停、硬止损、移动追踪止盈、可选指标离场条件与策略 A/B 基准留存对比；
 * 2. 二维参数敏感性热力图：扫描硬止损 × 最长持有周期网格，鉴别稳健参数高原 vs 过拟合孤岛；
 * 3. Walk-Forward 样本外防过拟合检验：滚动样本内(IS)寻优 + 样本外(OOS)盲测拼接净值曲线；
 * 4. 本地单因子 RankIC / IC_IR 实验室：通过开放工具网关调用插件 `evaluate_factor_ic`。
 */

import { FlaskConical, Play, Sliders } from "lucide-react";
import { formatPct, trendClass } from "../../lib/format";
import { Button, Segmented, Select } from "../ui/primitives";
import { type LabTab } from "./StrategyBacktestPanel.state";
import { renderRiskControls } from "./StrategyBacktestPanel.RiskControls";
import { useStrategyBacktestPanelState } from "./StrategyBacktestPanel.state";

export function StrategyBacktestPanel(props: Parameters<typeof useStrategyBacktestPanelState>[0]) {
  const state = useStrategyBacktestPanelState(props);
  const {
    strategyId,
    activeStrategy,
    customStrategies,
    moduleStrategies,
    strategyLabel,
    onSelectStrategy,
    labTab,
    setLabTab,
    icFwdDays,
    setIcFwdDays,
    icRes,
    icMutation,
  } = state;

  const allStrategies = [...customStrategies, ...moduleStrategies];
  const selectValue =
    activeStrategy?.strategy_id || (strategyId === "adhoc_dsl" ? "adhoc_dsl" : "");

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
          {allStrategies.length > 0 && onSelectStrategy ? (
            <div className="flex items-center gap-1.5">
              <Select
                controlSize="sm"
                aria-label="选择回测策略"
                value={selectValue}
                onChange={(e) => {
                  const found = allStrategies.find((x) => x.strategy_id === e.target.value);
                  if (found) onSelectStrategy(found);
                }}
                className="max-w-[240px]"
              >
                {!activeStrategy && (
                  <option value="adhoc_dsl">✦ 临时/自然语言：{strategyLabel || "未保存策略"}</option>
                )}
                {customStrategies.length > 0 && (
                  <optgroup label={`★ 我的自定义策略库 (${customStrategies.length})`}>
                    {customStrategies.map((s) => (
                      <option key={s.strategy_id} value={s.strategy_id}>
                        [自定义] {s.name}
                      </option>
                    ))}
                  </optgroup>
                )}
                {moduleStrategies.length > 0 && (
                  <optgroup label={`系统模块策略库 (${moduleStrategies.length})`}>
                    {moduleStrategies.map((s) => (
                      <option key={s.strategy_id} value={s.strategy_id}>
                        [{s.source === "plugin" ? "插件" : "模块"}] {s.name}
                      </option>
                    ))}
                  </optgroup>
                )}
              </Select>
              <span
                className={`shrink-0 whitespace-nowrap rounded-xs border px-1.5 py-0.5 text-2xs font-medium ${
                  activeStrategy?.source === "custom"
                    ? "border-ok/40 bg-ok/12 text-ok"
                    : activeStrategy?.source === "plugin"
                      ? "border-accent/40 bg-accent-deep text-accent"
                      : activeStrategy
                        ? "border-info/35 bg-info/10 text-info"
                        : "border-warn/40 bg-warn/12 text-warn"
                }`}
              >
                {activeStrategy?.source === "custom"
                  ? `我的自定义${activeStrategy.origin_label ? ` · ${activeStrategy.origin_label}` : ""}`
                  : activeStrategy?.source === "plugin"
                    ? "Python 插件"
                    : activeStrategy
                      ? "系统模块"
                      : "未入库"}
              </span>
            </div>
          ) : (
            <span className="text-2xs text-faint">
              {strategyLabel || strategyId || "自定义DSL"}
            </span>
          )}
        </div>
      </div>

      <div className="space-y-3 p-3 text-xs">{renderRiskControls(state)}{labTab === "factor_ic" && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-sm border border-line bg-canvas p-2.5">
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
              <div className="rounded-sm border border-warn/40 bg-warn/10 p-2.5 text-xs">
                {icRes.message}
              </div>
            )}

            {icRes && icRes.available && (
              <div className="overflow-x-auto rounded-sm border border-line">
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
