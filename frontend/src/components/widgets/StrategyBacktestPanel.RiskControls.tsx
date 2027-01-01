import { makePortfolioSnapshot, portfolioArchiveLabel } from "../../lib/portfolioArchive";
import { BookmarkPlus, Bot, Grid3X3, Pin, Play, Save, ShieldCheck } from "lucide-react";
import { formatPct, trendClass } from "../../lib/format";
import cases from "../../lib/screenerStudy.json";
import { toast } from "../../stores/toast";
import { Button, Input, NumberInput, Select, Switch } from "../ui/primitives";
import { type ExitRule, BacktestEquityChart } from "./StrategyBacktestPanel.state";
import type { useStrategyBacktestPanelState } from "./StrategyBacktestPanel.state";

export function renderRiskControls(state: NonNullable<ReturnType<typeof useStrategyBacktestPanelState>>) {
  const {
    activeStrategy,
    customDsl,
    strategyLabel,
    draftOrigin,
    draftNlPrompt,
    draftDescription,
    savingCustom,
    onSaveCustomStrategy,
    onAskCopilot,
    saveTitle,
    setSaveTitle,
    saveCat,
    setSaveCat,
    labTab,
    setLabTab,
    days,
    setDays,
    maxPositions,
    setMaxPositions,
    stopLossPct,
    setStopLossPct,
    trailingTriggerPct,
    setTrailingTriggerPct,
    trailingDrawdownPct,
    setTrailingDrawdownPct,
    maxHoldDays,
    setMaxHoldDays,
    useMarketGate,
    setUseMarketGate,
    useMacroVixGate,
    setUseMacroVixGate,
    exitRule,
    setExitRule,
    wfFolds,
    setWfFolds,
    result,
    baselineA,
    setBaselineA,
    heatmapRes,
    wfRes,
    mutation,
    heatmapMutation,
    wfMutation,
    s,
    sA,
  } = state;
  const archivedBt = activeStrategy?.backtest_summary;
  const rules = (customDsl ?? activeStrategy?.dsl)?.rules ?? [];
  const weakMarket = rules.some((r) => r.field === "market_regime" && r.op === "==" && r.value === -1);
  const neutralMarket = rules.some((r) => r.field === "market_regime" && r.op === "==" && r.value === 0);
  const currentReport = labTab === "single" ? result : labTab === "heatmap" ? heatmapRes : wfRes;
  const study = customDsl?.logic === "AND" && cases.find((example) =>
    example.rules.length === rules.length && example.rules.every((rule, i) =>
      rule.field === rules[i].field && rule.op === rules[i].op && rule.value === rules[i].value
    )
  );
  const archiveLabel = archivedBt && portfolioArchiveLabel(archivedBt);
  return (<>
        {/* 共享基础风控参数栏（使用容器查询响应式折行，AI 抽屉展开时零挤压重叠） */}
        {labTab !== "factor_ic" && (
          <div className="grid grid-cols-2 items-end gap-2.5 rounded-sm border border-line bg-canvas p-2.5 @[540px]/main:grid-cols-3 @[780px]/main:grid-cols-5 @[1180px]/main:grid-cols-10">
            <label className="min-w-0 space-y-0.5">
              <span className="block truncate text-2xs text-faint">回测天数</span>
              <NumberInput value={days} onChange={setDays} controlSize="sm" className="w-full" />
            </label>
            <label className="min-w-0 space-y-0.5">
              <span className="block truncate text-2xs text-faint">最大持股</span>
              <NumberInput value={maxPositions} onChange={setMaxPositions} controlSize="sm" className="w-full" />
            </label>
            {labTab === "single" ? (
              <label className="min-w-0 space-y-0.5">
                <span className="block truncate text-2xs text-faint">硬止损(%)</span>
                <NumberInput value={stopLossPct} onChange={setStopLossPct} controlSize="sm" className="w-full" />
              </label>
            ) : labTab === "walk_forward" ? (
              <label className="min-w-0 space-y-0.5">
                <span className="block truncate text-2xs text-faint">滚动折数</span>
                <Select controlSize="sm" value={wfFolds} onChange={(e) => setWfFolds(e.target.value)} className="w-full">
                  <option value="2">2 折</option>
                  <option value="3">3 折(推荐)</option>
                  <option value="4">4 折</option>
                </Select>
              </label>
            ) : (
              <div className="min-w-0 space-y-0.5">
                <span className="block truncate text-2xs text-faint">止损网格</span>
                <div className="num flex h-7 items-center truncate rounded-sm border border-line bg-surface px-2 text-2xs text-muted">
                  -4/-6/-8/-10%
                </div>
              </div>
            )}
            <label className="min-w-0 space-y-0.5">
              <span className="block truncate text-2xs text-faint">止盈触发%</span>
              <NumberInput value={trailingTriggerPct} onChange={setTrailingTriggerPct} controlSize="sm" className="w-full" />
            </label>
            <label className="min-w-0 space-y-0.5">
              <span className="block truncate text-2xs text-faint">回撤止盈%</span>
              <NumberInput value={trailingDrawdownPct} onChange={setTrailingDrawdownPct} controlSize="sm" className="w-full" />
            </label>
            {labTab === "single" ? (
              <label className="min-w-0 space-y-0.5">
                <span className="block truncate text-2xs text-faint">最长持有(日)</span>
                <NumberInput value={maxHoldDays} onChange={setMaxHoldDays} controlSize="sm" className="w-full" />
              </label>
            ) : (
              <div className="min-w-0 space-y-0.5">
                <span className="block truncate text-2xs text-faint">持有周期网格</span>
                <div className="num flex h-7 items-center truncate rounded-sm border border-line bg-surface px-2 text-2xs text-muted">
                  {labTab === "walk_forward" ? "6/10/15 日" : "5/10/15/20 日"}
                </div>
              </div>
            )}
            <label className="min-w-0 space-y-0.5">
              <span className="block truncate text-2xs text-faint">指标退出条件</span>
              <Select
                controlSize="sm"
                aria-label="指标退出条件"
                value={exitRule}
                onChange={(e) => setExitRule(e.target.value as ExitRule)}
                className="w-full"
              >
                <option value="none">仅止损/周期</option>
                <option value="close_below_ma20">跌破 MA20</option>
                <option value="close_below_ma10">跌破 MA10</option>
                <option value="rsi_overbought_80">RSI14≥80止盈</option>
                <option value="boll_v2_sell">布林顶底 2.0 S 点 · 次日开盘</option>
              </Select>
            </label>
            <div className="flex min-w-0 flex-col justify-end gap-1 pb-0.5">
              <span className="truncate text-2xs text-faint">HS300 闸门</span>
              <div className="flex items-center gap-1.5">
                <Switch
                  on={useMarketGate}
                  onChange={() => setUseMarketGate((v) => !v)}
                  ariaLabel="沪深300 MA20 大盘闸门"
                />
                <span className="text-2xs text-muted">{useMarketGate ? "开" : "关"}</span>
              </div>
            </div>
              <div className="flex min-w-0 flex-col justify-end gap-1 pb-0.5">
                <span
                  className="truncate text-2xs text-faint"
                  title="信号日前已发布的 VIX ≥ 26 或当日情绪低于 25 时拦截次日开仓。VIX 观测超过 7 个自然日按缺失处理，缺失项不拦截。"
                >
                  VIX/情绪闸门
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
            <div className="min-w-0">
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

        {labTab !== "factor_ic" && currentReport?.status === "ok" && currentReport.message && (
          <p className="text-xs text-warn">{currentReport.message}</p>
        )}
        {labTab === "walk_forward" && (
          <p className="text-2xs text-muted">
            每折只测试 6 组止损和持有期。−5% 配 6 或 10 日，−7% 和 −9% 各配 10 或 15 日。
          </p>
        )}
        {labTab !== "factor_ic" && (weakMarket || neutralMarket) && useMarketGate && (
          <p className="text-xs text-warn">
            当前条件筛选{weakMarket ? "弱市" : "震荡市"}，沪深 300 低于 MA20 的 99.5% 时，均线闸门会阻止开仓。可关闭闸门对比两种结果。
          </p>
        )}
        {labTab !== "factor_ic" && exitRule === "boll_v2_sell" && (
          <p className="text-xs text-muted">
            S 点在收盘确认，最早于下一交易日开盘卖出。开盘跌停则收盘再试，仍跌停或停牌则顺延，止损和到期规则仍然生效。
          </p>
        )}

        {/* === 子页签 1：单次回测 + A/B 对比 === */}
        {labTab === "single" && (
          <>
            {study && (
              <div className="flex flex-wrap items-center gap-2 rounded-sm border border-line p-2 text-2xs text-muted">
                <Button
                  size="sm"
                  disabled={mutation.isPending}
                  onClick={() => mutation.mutate({ fixed: true, holdDays: study.hold + 1 })}
                >
                  本地固定持有试算
                </Button>
                <span className="flex-1 basis-64">
                  {study.name} · 10 仓，含买入日 {study.hold + 1} 日，仅到期收盘退出。本次关闭两个闸门、止损和止盈。
                  沿用本地回测天数、抽样股票池、候选分配与费用，结果可能与全主板研究不同。
                </span>
              </div>
            )}
            {result?.params?.fixed_horizon_only && (
              <p className="text-xs text-muted">
                下方为固定持有试算结果，持有 {result.params.max_hold_days} 日。上方风控参数仅用于常规回测。
              </p>
            )}
            {!result && !mutation.isPending && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-sm border border-dashed border-line-strong bg-canvas/70 px-3.5 py-3 text-xs text-muted">
                <div className="space-y-1">
                  <div className="font-medium text-fg-strong">
                    当前待回测策略：{strategyLabel || activeStrategy?.name || "自定义策略"}
                  </div>
                  {archivedBt && archivedBt.total_return_pct != null ? (
                    <div className="num text-2xs text-muted">
                      {archiveLabel && <div className="text-fg">{archiveLabel}</div>}
                      策略库已归档参考成绩：
                      <span className={`font-semibold ${trendClass(archivedBt.total_return_pct)}`}>
                        {archivedBt.kind === "t_plus_n" ? "T+5 " : "收益 "}
                        {formatPct(archivedBt.total_return_pct)}
                      </span>
                      {archivedBt.max_drawdown_pct != null &&
                        ` · 最大回撤 ${archivedBt.max_drawdown_pct.toFixed(2)}%`}
                      {archivedBt.win_rate_pct != null &&
                        ` · 胜率 ${archivedBt.win_rate_pct.toFixed(1)}%`}
                      {archivedBt.sharpe_ratio != null &&
                        ` · 夏普 ${archivedBt.sharpe_ratio.toFixed(2)}`}
                      （点击右侧运行完整回测即可查看净值曲线与逐笔成交）
                    </div>
                  ) : (
                    <div className="text-2xs text-faint">
                      调整上方风控参数后点击「运行回测」，即可基于本地 DuckDB 数据湖生成严格 T+1 组合净值曲线与胜率矩阵。
                    </div>
                  )}
                </div>
                <Button
                  size="sm"
                  variant="primary"
                  onClick={() => mutation.mutate(undefined)}
                >
                  <Play className="h-3 w-3" />
                  立即运行组合回测
                </Button>
              </div>
            )}

            {result && result.status !== "ok" && (
              <div className="rounded-sm border border-warn/40 bg-warn/10 p-2.5 text-xs text-fg">
                {result.message || "数据湖历史样本不足，请先在系统配置页补齐日线。"}
              </div>
            )}

            {s && result && (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-2xs text-muted">
                    {baselineA
                      ? `已固定基准 A「${baselineA.strategy_name}」（${baselineA.params?.fixed_horizon_only ? "仅到期退出" : `止损 ${baselineA.params?.stop_loss_pct}%`} / 持有 ${baselineA.params?.max_hold_days}日），修改参数再跑即自动并排对比`
                      : "可将本次回测结果固定为对比基准 A，调参或切换策略后再跑即可同图对照"}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {onAskCopilot && (
                      <Button
                        size="sm"
                        onClick={() =>
                          onAskCopilot(
                            `请深度分析策略「${result.strategy_name}」的本次组合回测结果：回测 ${result.params?.days ?? days} 天，累计收益 ${s.total_return_pct.toFixed(2)}%，超额收益 ${s.excess_return_pct != null ? `${s.excess_return_pct.toFixed(2)}%` : "—"}，年化 ${s.annualized_return_pct.toFixed(2)}%，最大回撤 ${s.max_drawdown_pct.toFixed(2)}%，夏普 ${s.sharpe_ratio?.toFixed(2) ?? "—"}，胜率 ${s.win_rate_pct.toFixed(1)}%（共 ${s.total_trades} 笔），盈亏比 ${s.profit_loss_ratio?.toFixed(2) ?? "—"}:1。请结合大盘状态胜率矩阵指出短板，并建议是否值得收录进我的自定义策略库或进一步调优参数。`
                          )
                        }
                      >
                        <Bot className="h-3 w-3 text-accent" />
                        AI 深度点评回测
                      </Button>
                    )}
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

                {/* 回测满意后一键收录到「我的自定义策略库」（附带真实回测绩效快照） */}
                {onSaveCustomStrategy && customDsl && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-sm border border-ok/35 bg-ok/8 px-3 py-2">
                    <div className="flex flex-wrap items-center gap-1.5 text-xs">
                      <BookmarkPlus className="h-3.5 w-3.5 shrink-0 text-ok" />
                      <span className="font-medium text-fg-strong">
                        {activeStrategy?.source === "custom"
                          ? `已属于自定义策略库「${activeStrategy.name}」`
                          : activeStrategy
                            ? "认可此模块策略？可复制一份到我的自定义策略库"
                            : s.total_return_pct > 0
                              ? "回测录得正收益，可一键收录至「我的自定义策略库」"
                              : "认可当前筛选框架？可调整参数或收录至「我的自定义策略库」"}
                      </span>
                      <span className="text-2xs text-muted">
                        （将自动保存本次回测收益 / 胜率 / 回撤成绩快照）
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {activeStrategy?.source === "custom" ? (
                        <Button
                          size="sm"
                          variant="primary"
                          loading={savingCustom}
                          onClick={() =>
                            void onSaveCustomStrategy({
                              strategyId: activeStrategy.strategy_id,
                              name: activeStrategy.name,
                              category: activeStrategy.category,
                              description: activeStrategy.description,
                              origin: activeStrategy.origin,
                              nlPrompt: activeStrategy.nl_prompt,
                              backtestSummary: makePortfolioSnapshot(result, Number(days) || 180),
                            })
                          }
                        >
                          <Save className="h-3 w-3" />
                          同步回测成绩到策略库
                        </Button>
                      ) : (
                        <>
                          <Input
                            controlSize="sm"
                            value={saveTitle}
                            onChange={(e) => setSaveTitle(e.target.value)}
                            placeholder="输入自定义策略名称…"
                            aria-label="回测后收藏自定义策略名称"
                            className="w-48"
                          />
                          <Select
                            controlSize="sm"
                            aria-label="回测后收藏策略分类"
                            value={saveCat}
                            onChange={(e) => setSaveCat(e.target.value)}
                            className="w-28"
                          >
                            <option value="自定义策略">自定义策略</option>
                            <option value="AI自定义">AI自定义</option>
                            <option value="右侧趋势">右侧趋势</option>
                            <option value="短线波段">短线波段</option>
                            <option value="左侧潜伏">左侧潜伏</option>
                            <option value="资金动量">资金动量</option>
                          </Select>
                          <Button
                            size="sm"
                            variant="primary"
                            loading={savingCustom}
                            onClick={() =>
                              void onSaveCustomStrategy({
                                name: saveTitle.trim() || result.strategy_name || "自定义策略",
                                category: saveCat,
                                description:
                                  draftDescription ||
                                  `经 ${result.params?.days ?? days} 日组合回测验证（收益 ${formatPct(s.total_return_pct)} / 胜率 ${s.win_rate_pct.toFixed(1)}% / 回撤 ${s.max_drawdown_pct.toFixed(1)}%）`,
                                origin: activeStrategy ? "manual" : draftOrigin,
                                nlPrompt: draftNlPrompt || undefined,
                                backtestSummary: makePortfolioSnapshot(result, Number(days) || 180),
                              })
                            }
                          >
                            <BookmarkPlus className="h-3 w-3" />
                            添加到自定义策略库
                          </Button>
                        </>
                      )}
                    </div>
                  </div>
                )}

                {/* A/B 核心差异对照条 */}
                {sA && baselineA && (
                  <div className="overflow-x-auto rounded-sm border border-accent/40 bg-canvas p-2">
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
                  <div className="rounded-sm border border-line bg-canvas p-2">
                    <div className="text-2xs text-faint">策略累计 / 超额</div>
                    <div className={`num mt-0.5 text-base font-semibold ${trendClass(s.total_return_pct)}`}>
                      {formatPct(s.total_return_pct)}
                    </div>
                    <div className={`num text-2xs ${trendClass(s.excess_return_pct)}`}>
                      超额 {formatPct(s.excess_return_pct)}
                    </div>
                  </div>
                  <div className="rounded-sm border border-line bg-canvas p-2">
                    <div className="text-2xs text-faint">年化收益 / 期末资产</div>
                    <div className={`num mt-0.5 text-base font-semibold ${trendClass(s.annualized_return_pct)}`}>
                      {formatPct(s.annualized_return_pct)}
                    </div>
                    <div className="num text-2xs text-faint">
                      ¥{Math.round(s.final_equity).toLocaleString("zh-CN")}
                    </div>
                  </div>
                  <div className="rounded-sm border border-line bg-canvas p-2">
                    <div className="text-2xs text-faint">最大回撤</div>
                    <div className="num mt-0.5 text-base font-semibold text-danger">
                      {s.max_drawdown_pct.toFixed(2)}%
                    </div>
                    <div className="num text-2xs text-faint">
                      覆盖 {result.params?.universe_tested ?? 0} 股 · 真RPS/分板块涨跌停
                    </div>
                  </div>
                  <div className="rounded-sm border border-line bg-canvas p-2">
                    <div className="text-2xs text-faint">夏普 / 卡玛比率</div>
                    <div className="num mt-0.5 text-base font-semibold text-accent">
                      {s.sharpe_ratio != null ? s.sharpe_ratio.toFixed(2) : "—"}
                    </div>
                    <div className="num text-2xs text-muted">
                      Calmar {s.calmar_ratio != null ? s.calmar_ratio.toFixed(2) : "—"}
                    </div>
                  </div>
                  <div className="rounded-sm border border-line bg-canvas p-2">
                    <div className="text-2xs text-faint">胜率 / 交易笔数</div>
                    <div className="num mt-0.5 text-base font-semibold text-fg-strong">
                      {s.win_rate_pct.toFixed(1)}%
                    </div>
                    <div className="num text-2xs text-faint">共 {s.total_trades} 笔闭环</div>
                  </div>
                  <div className="rounded-sm border border-line bg-canvas p-2">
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
                  <div className="overflow-x-auto rounded-sm border border-line lg:col-span-4">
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

                  <div className="overflow-x-auto rounded-sm border border-line lg:col-span-8">
                    <div className="border-b border-line bg-canvas px-2.5 py-1.5 text-2xs font-medium text-fg-strong">
                      模拟成交记录（最近 {Math.min(15, result.trades.length)} 笔）
                    </div>
                    <table className="dt w-full text-2xs">
                      <thead>
                        <tr>
                          <th>代码</th>
                          <th>买入→卖出</th>
                          <th className="text-right" title="买价含佣金。跨除权持仓的卖价按买入时每股折算，未扣卖出费用。">
                            买价/卖价
                          </th>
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
              <div className="rounded-sm border border-warn/40 bg-warn/10 p-2.5 text-xs">
                {heatmapRes.message}
              </div>
            ) : (
              <>
                <div
                  className={`rounded-sm border px-3 py-2 text-xs ${
                    heatmapRes.robustness === "high"
                      ? "border-ok/40 bg-ok/10 text-fg-strong"
                      : heatmapRes.robustness === "low"
                        ? "border-danger/40 bg-danger/10 text-fg-strong"
                        : "border-warn/40 bg-warn/10 text-fg-strong"
                  }`}
                >
                  {heatmapRes.diagnosis}
                </div>
                <div className="overflow-x-auto rounded-sm border border-line">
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
                                  <div className="text-2xs text-muted">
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
              <div className="rounded-sm border border-warn/40 bg-warn/10 p-2.5 text-xs">
                {wfRes.message}
              </div>
            ) : (
              <>
                <div
                  className={`rounded-sm border px-3 py-2 text-xs ${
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
                <div className="overflow-x-auto rounded-sm border border-line">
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
        </>);
}
