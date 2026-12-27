import { Play, Plus, Save, Trash2 } from "lucide-react";
import { Button, ConfirmPopover, Input, Panel, Segmented, Select } from "../components/ui/primitives";
import { MultiFactorPanel } from "../components/widgets/MultiFactorPanel";
import { formatPct, trendClass } from "../lib/format";
import type { DslRule } from "../types/market";
import { OPS, NL_EXAMPLES } from "./ScreenerPage.state";
import type { useScreenerPageState } from "./ScreenerPage.state";
import { renderScreeningResults } from "./ScreenerPage.ScreeningResults";

export function renderScreeningDesk(state: NonNullable<ReturnType<typeof useScreenerPageState>>) {
  const {
    activeId, setActiveId, screenerTab, setScreenerTab, dsl, setDsl, saveName, setSaveName,
    nlPrompt, setNlPrompt, nlLoading, universeScope, excludeSt, excludeBse, result, running,
    catalogQuery, catalog, currentScreenTarget, executeScreen, handleSelectStrategy,
    handleAddRule, handleUpdateRule, handleRemoveRule, handleSaveCustom, handleDeleteCustom,
    runNlCompile, fields,
  } = state;
  return (<>

      {/* 工作台三模式分段切换：避免单页长滚动，按使用流程聚焦 */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Segmented<"dsl" | "multifactor" | "backtest">
          ariaLabel="选股功能切换"
          value={screenerTab}
          onChange={setScreenerTab}
          options={[
            {
              value: "dsl",
              label: result ? `条件与 AI 选股 (${result.matches.length})` : "条件与 AI 选股",
            },
            { value: "multifactor", label: "多指标综合打分" },
            { value: "backtest", label: "历史策略回测" },
          ]}
        />
        <span className="text-2xs text-faint">
          {screenerTab === "dsl"
            ? "输入中文条件自动转为透明筛选规则，并统计历史 T+1/3/5/10 胜率"
            : screenerTab === "multifactor"
              ? "按动量、估值、筹码等多项指标综合权重打分排序"
              : "模拟真实 A 股 T+1、涨跌停与交易税费，检验策略历史收益与回撤"}
        </span>
      </div>

      {/* AI 自然语言转透明 JSON DSL 选股条 */}
      {screenerTab === "dsl" && (
      <>
      <section className="panel space-y-2 p-3">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void runNlCompile(nlPrompt);
          }}
          className="flex flex-wrap items-center gap-2"
        >
          <span className="whitespace-nowrap text-sm font-medium text-accent">AI 自然语言选股</span>
          <Input
            value={nlPrompt}
            onChange={(e) => setNlPrompt(e.target.value)}
            placeholder="输入中文条件，例如：站上20日线且均线多头排列、量比大于1.2、RSI在45到70之间…"
            aria-label="自然语言选股条件"
            className="min-w-[240px] flex-1"
          />
          <Button
            type="submit"
            variant="primary"
            loading={nlLoading}
            disabled={running}
            className="shrink-0"
          >
            {nlLoading ? "编译中…" : "转为透明 DSL 并扫描"}
          </Button>
        </form>
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="text-faint">常用范式一键填入：</span>
          {NL_EXAMPLES.map((ex) => (
            <button
              key={ex.label}
              type="button"
              disabled={nlLoading || running}
              onClick={() => void runNlCompile(ex.prompt)}
              className="rounded-xs border border-line-strong bg-canvas px-2 py-0.5 text-muted transition-colors hover:border-accent hover:text-fg-strong"
            >
              {ex.label}
            </button>
          ))}
        </div>
      </section>

      {/* 顶部紧凑策略模板网格（首屏直达 DSL 条件编排器与扫描结果，消除左侧整屏竖长列表） */}
      <Panel
        title="策略模板库"
        meta={
          catalogQuery.isLoading
            ? "加载模板中…"
            : `${catalog?.strategies.length ?? 0} 套策略${
                catalog?.lake_hydration && catalog.lake_hydration.covered_count > 0
                  ? ` · 数据湖完整历史 ${catalog.lake_hydration.mature_count}/${catalog.lake_hydration.covered_count} 只 (${catalog.lake_hydration.progress_pct.toFixed(0)}%)`
                  : ""
              }`
        }
        bodyClassName="p-2.5"
      >
        {catalogQuery.isLoading && !catalog ? (
          <div className="grid grid-cols-2 gap-2 @[760px]/main:grid-cols-4">
            {[0, 1, 2, 3].map((idx) => (
              <div key={idx} className="h-14 animate-pulse rounded-[var(--radius-md)] bg-raised/70" />
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-2 @[560px]/main:grid-cols-2 @[920px]/main:grid-cols-4">
            {(catalog?.strategies || []).map((s) => {
              const selected = s.strategy_id === activeId;
              return (
                <div
                  key={s.strategy_id}
                  role="button"
                  tabIndex={0}
                  onClick={() => handleSelectStrategy(s)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      handleSelectStrategy(s);
                    }
                  }}
                  title={s.description}
                  className={`cursor-pointer rounded-[var(--radius-md)] border px-3 py-2.5 transition-colors ${
                    selected
                      ? "border-accent bg-accent-soft"
                      : "border-line bg-surface/55 hover:border-line-hover hover:bg-hover/60"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="truncate text-sm font-semibold text-fg-strong">{s.name}</span>
                    <div className="flex shrink-0 items-center gap-1">
                      <span className="tag text-2xs">{s.category}</span>
                      {s.source === "custom" && (
                        <ConfirmPopover
                          title={`删除策略「${s.name}」？`}
                          description="删除后无法恢复该自定义因子组合。"
                          onConfirm={() => handleDeleteCustom(s.strategy_id, s.name)}
                        >
                          {(triggerProps) => (
                            <button
                              type="button"
                              {...triggerProps}
                              aria-label={`删除自定义策略 ${s.name}`}
                              className="p-0.5 text-faint hover:text-danger"
                            >
                              <Trash2 className="h-3 w-3" />
                            </button>
                          )}
                        </ConfirmPopover>
                      )}
                    </div>
                  </div>
                  <p className="mt-1 line-clamp-1 text-2xs text-muted">{s.description}</p>
                </div>
              );
            })}
          </div>
        )}
      </Panel>

      {/* 可视化条件编排器 + T+N 历史验证 + 选股命中列表（全宽直达） */}
      <div className="space-y-4">
        <div className="space-y-4">
          <section className="panel">
            <div className="panel-head flex-wrap gap-2 py-1.5">
              <div className="flex items-center gap-2.5">
                <span className="panel-title">可视化条件编排器 (DSL)</span>
                <Segmented<"AND" | "OR">
                  size="sm"
                  ariaLabel="条件组合逻辑"
                  value={dsl.logic}
                  onChange={(logic) => {
                    setActiveId("adhoc_dsl");
                    setDsl((prev) => ({ ...prev, logic }));
                  }}
                  options={[
                    { value: "AND", label: "全部满足 (AND)" },
                    { value: "OR", label: "任一满足 (OR)" },
                  ]}
                />
              </div>
              <Button size="sm" onClick={handleAddRule}>
                <Plus className="h-3 w-3" />
                新增因子条件
              </Button>
            </div>

            <div className="space-y-2 p-3.5">
              {dsl.rules.map((rule, idx) => (
                <div key={idx} className="flex flex-wrap items-center gap-2">
                  <Select
                    aria-label={`条件 ${idx + 1} 因子字段`}
                    value={rule.field}
                    onChange={(e) => handleUpdateRule(idx, { field: e.target.value })}
                    className="min-w-[200px] flex-1"
                  >
                    {fields.map((f) => (
                      <option key={f.field} value={f.field}>
                        {f.label}
                      </option>
                    ))}
                  </Select>
                  <Select
                    aria-label={`条件 ${idx + 1} 比较符`}
                    value={rule.op}
                    onChange={(e) =>
                      handleUpdateRule(idx, { op: e.target.value as DslRule["op"] })
                    }
                    className="num w-24"
                  >
                    {OPS.map((op) => (
                      <option key={op} value={op}>
                        {op}
                      </option>
                    ))}
                  </Select>
                  <Input
                    mono
                    type="number"
                    step="0.1"
                    aria-label={`条件 ${idx + 1} 阈值`}
                    value={rule.value}
                    onChange={(e) => {
                      const n = Number(e.target.value);
                      if (Number.isFinite(n)) handleUpdateRule(idx, { value: n });
                    }}
                    className="w-28"
                  />
                  <Button
                    onClick={() => handleRemoveRule(idx)}
                    disabled={dsl.rules.length <= 1}
                    aria-label="移除该条件"
                    title="移除该条件"
                    className="px-2 text-faint"
                  >
                    <Trash2 className="h-3 w-3" />
                  </Button>
                </div>
              ))}

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3">
                <div className="flex items-center gap-1.5">
                  <Input
                    value={saveName}
                    onChange={(e) => setSaveName(e.target.value)}
                    placeholder="输入名称保存为个人策略…"
                    aria-label="自定义策略名称"
                    className="w-52"
                  />
                  <Button onClick={() => void handleSaveCustom()}>
                    <Save className="h-3 w-3" />
                    保存策略
                  </Button>
                </div>
                <Button
                  variant="primary"
                  loading={running}
                  onClick={() => void executeScreen({ dsl })}
                >
                  {!running && <Play className="h-3 w-3" />}
                  {running ? "扫描验证中…" : "立即扫描并回测"}
                </Button>
              </div>
            </div>
          </section>

          {/* 轻量化历史信号验证 */}
          {result && !result.validation && (
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
              <Button
                size="sm"
                variant="default"
                disabled={running}
                onClick={() => void executeScreen({ ...currentScreenTarget(), validateHistory: true })}
              >
                运行历史验证
              </Button>
              <span>重新扫描当前条件并验证历史信号，耗时长于普通扫描。</span>
            </div>
          )}
          {result?.validation && (
            <section className="panel">
              <div className="panel-head">
                <span className="panel-title">轻量化历史信号验证（{result.strategy_name}）</span>
                <span className="num panel-meta">
                  {result.validation.lookback_window} · 累计信号 {result.validation.total_signals} 次
                </span>
              </div>
              <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-4">
                {result.validation.horizons.map((h) => (
                  <div key={h.horizon} className="bg-panel px-3.5 py-2.5">
                    <div className="flex items-center justify-between text-xs text-faint">
                      <span className="num font-semibold text-fg-strong">{h.horizon} 持仓</span>
                      <span className="num">{h.samples} 样本</span>
                    </div>
                    <div className="num mt-1.5 text-md font-semibold text-accent">
                      胜率 {h.samples > 0 ? `${h.win_rate.toFixed(1)}%` : "—"}
                    </div>
                    <div className="num mt-1 flex items-center justify-between text-xs">
                      <span className={trendClass(h.avg_return)}>
                        扣费净收 {formatPct(h.avg_return)}
                      </span>
                      {h.alpha_vs_hs300 != null ? (
                        <span className={trendClass(h.alpha_vs_hs300)}>
                          超额 {formatPct(h.alpha_vs_hs300)}
                          {h.benchmark_samples != null && h.benchmark_samples < h.samples && ` (${h.benchmark_samples}/${h.samples})`}
                        </span>
                      ) : (
                        <span className="text-faint">基准不足</span>
                      )}
                    </div>
                    {!!h.unclosed_samples && <div className="text-2xs text-warn">期末未平仓 {h.unclosed_samples} 笔</div>}
                    <div className="num mt-0.5 flex items-center justify-between text-2xs text-faint">
                      <span>赔率 {h.profit_loss_ratio ?? "—"}:1</span>
                      <span className="down">回撤 {h.max_drawdown.toFixed(1)}%</span>
                    </div>
                  </div>
                ))}
              </div>
              {result.validation.regime_slices && result.validation.regime_slices.length > 0 && (
                <div className="flex flex-wrap items-center gap-4 border-t border-line px-3.5 py-1.5 text-xs text-muted">
                  <span className="text-faint">市场环境切面验证(T+5)：</span>
                  {result.validation.regime_slices.map((rs) => (
                    <span key={rs.regime} className="num">
                      {rs.regime} 胜率 <strong className="text-fg-strong">{rs.win_rate}%</strong> (
                      <span className={trendClass(rs.avg_net_return_t5)}>
                        {formatPct(rs.avg_net_return_t5)}
                      </span>
                      , {rs.samples}次)
                    </span>
                  ))}
                </div>
              )}
              <div className="border-t border-line bg-canvas px-3.5 py-1.5 text-xs text-faint">
                {result.validation.note}
              </div>
            </section>
          )}

          {/* 当日选股扫描结果明细表 */}
          {renderScreeningResults(state)}
        </div>
      </div>
      </>
      )}

      {/* P1-3：横截面多因子加权复合打分选股（CSS 隐藏保活，切 Tab 不丢失正在运行或已算完的榜单） */}
      <div className={screenerTab === "multifactor" ? "" : "hidden"}>
        <MultiFactorPanel
          fieldCatalog={catalog?.field_catalog || []}
          presets={catalog?.multifactor_presets}
          universeScope={universeScope}
          excludeSt={excludeSt}
          excludeBse={excludeBse}
        />
      </div>

      {/* V4 组合级事件驱动回测实验室（CSS 隐藏保活，切回时保留 A/B 对比基准与净值曲线） */}
      </>);
}
