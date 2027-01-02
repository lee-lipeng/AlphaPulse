import { DecisionReplayPanel } from "../components/widgets/DecisionReplayPanel";
import { EvolutionSynergyCard } from "../components/widgets/EvolutionSynergyCard";
import { Button, Panel, Segmented } from "../components/ui/primitives";
import { type StudioTab, HEALTH_BADGE } from "./EvolutionStudioPage.state";
import type { useEvolutionStudioPageState } from "./EvolutionStudioPage.state";
import { renderProposalReview } from "./EvolutionStudioPage.ProposalReview";
import { EvolutionAdaptationPanel } from "./EvolutionStudioPage.Adaptation";
import { formatPct } from "../lib/format";

export function renderPolicyDesk(state: NonNullable<ReturnType<typeof useEvolutionStudioPageState>>) {
  const { tab, setTab, ov } = state;
  if (!ov) return null;
  return (<>

            {/* 主导航 Tabs */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Segmented
                wrap
                value={tab}
                onChange={(v) => setTab(v as StudioTab)}
                options={[
                  { value: "overview", label: "周期感知与时机门控" },
                  {
                    value: "decisions",
                    label: `买卖点复盘与归因 (${ov.summary_counts.closed_decisions ?? 0})`,
                  },
                  {
                    value: "proposals",
                    label: `提案审批与影子赛马 (${ov.summary_counts.pending_proposals + ov.summary_counts.shadow_running})`,
                  },
                  { value: "policies", label: `策略参数矩阵 (${ov.domains.length}域)` },
                  {
                    value: "lhb",
                    label: `龙虎榜席位动力学 (${ov.summary_counts.profiled_lhb_branches})`,
                  },
                ]}
              />
            </div>

            {/* ================= Tab 1: 顺指数周期感知、时机门控与策略健康矩阵 ================= */}
            {tab === "overview" && (
              <div className="space-y-4">
                {ov.governance.adaptation && <EvolutionAdaptationPanel overview={ov} />}
                <EvolutionSynergyCard domainCount={ov.domains.length} days={ov.health.lookback_days} />
                {ov.timing_gate && (
                  <Panel
                    title="进化时机门控与反滞后性评估（Evolution Timing Gate）"
                    meta="深度复盘优先 · 拒绝见错就改 · 过滤大盘突杀与周期拐点后视镜滞后风险"
                    actions={
                      <Button size="sm" onClick={() => setTab("decisions")}>
                        查看买卖点复盘明细
                      </Button>
                    }
                  >
                    <div className="space-y-3 p-3.5 text-xs">
                      <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
                        <div className="rounded-sm border border-line bg-canvas p-3 lg:col-span-7">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span
                              className={`rounded border px-2 py-0.5 text-xs font-semibold ${
                                ov.timing_gate.verdict === "TRIGGER_EVOLVE"
                                  ? "border-accent/50 text-accent"
                                  : ov.timing_gate.verdict === "HOLD_OBSERVE"
                                    ? "border-ok/50 text-ok"
                                    : ov.timing_gate.verdict === "HOLD_COOLDOWN"
                                      ? "border-line text-muted"
                                      : "border-warn/50 text-warn"
                              }`}
                            >
                              {ov.timing_gate.verdict_label}
                            </span>
                            <div className="num flex items-center gap-3 text-2xs text-muted">
                              <span>
                                进化必要度{" "}
                                <strong className="text-fg-strong">
                                  {ov.timing_gate.necessity_score}
                                </strong>
                                /100
                              </span>
                              <span>
                                闭环样本{" "}
                                <strong className="text-fg-strong">
                                  {ov.timing_gate.sample_stats.total_closed}
                                </strong>
                                笔 ({ov.timing_gate.sample_stats.distinct_days}日)
                              </span>
                            </div>
                          </div>
                          <p className="mt-2 font-medium text-fg-strong">
                            {ov.timing_gate.headline}
                          </p>
                          <div className="mt-2.5 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                            {ov.timing_gate.checks.map((ck) => (
                              <div
                                key={ck.key}
                                className="rounded-xs border border-line bg-panel px-2.5 py-1.5"
                              >
                                <div className="flex items-center justify-between gap-1.5">
                                  <span className="font-medium text-fg-strong">{ck.name}</span>
                                  <span
                                    className={`shrink-0 text-2xs font-semibold ${
                                      ck.passed ? "text-ok" : "text-warn"
                                    }`}
                                  >
                                    {ck.passed ? "通过" : "拦截/未触发"}
                                  </span>
                                </div>
                                <div className="mt-0.5 text-2xs text-muted">{ck.detail}</div>
                              </div>
                            ))}
                          </div>
                        </div>

                        <div className="space-y-2.5 rounded-sm border border-line bg-canvas p-3 lg:col-span-5">
                          <div className="flex items-center justify-between">
                            <span className="font-semibold text-fg-strong">
                              新方案滞后性检验（Anti-Lag）
                            </span>
                            <span
                              className={`num rounded border px-1.5 py-0.5 text-2xs font-semibold ${
                                ov.timing_gate.lag_assessment.lag_risk_level === "high"
                                  ? "border-danger/50 text-danger"
                                  : ov.timing_gate.lag_assessment.lag_risk_level === "medium"
                                    ? "border-warn/50 text-warn"
                                    : "border-ok/40 text-ok"
                              }`}
                            >
                              滞后风险 {ov.timing_gate.lag_assessment.lag_risk_score}/100
                            </span>
                          </div>
                          <div className="flex flex-wrap gap-1.5 text-2xs">
                            <span
                              className={`tag ${
                                ov.timing_gate.lag_assessment.is_inflection_point
                                  ? "border-warn/50 text-warn"
                                  : "text-muted"
                              }`}
                            >
                              {ov.timing_gate.lag_assessment.is_inflection_point
                                ? "周期拐点/切换期"
                                : "周期结构稳态"}
                            </span>
                            <span
                              className={`tag ${
                                ov.timing_gate.lag_assessment.is_self_healing
                                  ? "border-ok/50 text-ok"
                                  : "text-muted"
                              }`}
                            >
                              {ov.timing_gate.lag_assessment.is_self_healing
                                ? "近5日自然自愈中"
                                : "未检测到自然自愈"}
                            </span>
                            {ov.timing_gate.lag_assessment.early_win_rate_pct != null &&
                              ov.timing_gate.lag_assessment.recent_win_rate_pct != null && (
                                <span className="num tag text-muted">
                                  前期→近期胜率 {ov.timing_gate.lag_assessment.early_win_rate_pct}% →{" "}
                                  {ov.timing_gate.lag_assessment.recent_win_rate_pct}%
                                </span>
                              )}
                          </div>
                          <ul className="list-disc space-y-1 pl-4 text-2xs text-muted">
                            {ov.timing_gate.lag_assessment.lag_reasons.map((r, i) => (
                              <li key={i}>{r}</li>
                            ))}
                          </ul>

                          {ov.timing_gate.root_cause_breakdown.length > 0 && (
                            <div className="border-t border-line pt-2">
                              <div className="mb-1 text-2xs font-medium text-faint">
                                近期偏差 7 类根因分布（仅结构性缺陷允许定向进化）
                              </div>
                              <div className="space-y-1">
                                {ov.timing_gate.root_cause_breakdown.slice(0, 4).map((rc) => (
                                  <div
                                    key={rc.code}
                                    className="flex items-center justify-between gap-2 text-2xs"
                                  >
                                    <span className="truncate text-fg">
                                      {rc.label}
                                      <span className="ml-1 text-faint">
                                        ({rc.is_structural_flaw ? "结构性" : "外因/噪点"})
                                      </span>
                                    </span>
                                    <span className="num shrink-0 font-medium text-fg-strong">
                                      {rc.count}笔 ({rc.share_pct}%)
                                    </span>
                                  </div>
                                ))}
                              </div>
                            </div>
                          )}
                        </div>
                      </div>
                    </div>
                  </Panel>
                )}

              <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                <Panel
                  className="xl:col-span-5"
                  title="顺指数同周期环境诊断"
                  meta={`收盘基准日 ${ov.regime.trade_date} · 生效参数槽 ${ov.governance.current_regime_label}`}
                >
                  <div className="space-y-3 p-3.5 text-xs">
                    <div className="rounded-sm border border-accent/35 bg-canvas p-3">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm font-semibold text-accent">
                          {ov.regime.regime_label}
                        </span>
                        <span className="num tag text-2xs text-fg">
                          {ov.regime.index_trend_score == null ? "待补数据" : `置信度 ${(ov.regime.confidence * 100).toFixed(0)}%`}
                        </span>
                      </div>
                      <p className="mt-1.5 leading-relaxed text-muted">{ov.regime.summary}</p>
                      <div className="mt-2.5 grid grid-cols-2 gap-2 border-t border-line pt-2">
                        <div>
                          <div className="text-2xs text-faint">顺周期主攻风格</div>
                          <div className="mt-0.5 font-medium text-fg-strong">
                            {ov.regime.aligned_decision.preferred_style === "balanced" ? "均衡" : ov.regime.aligned_decision.preferred_style}
                          </div>
                        </div>
                        <div>
                          <div className="text-2xs text-faint">仓位参考系数</div>
                          <div className="num mt-0.5 font-semibold text-accent">
                            {ov.regime.aligned_decision.position_multiplier.toFixed(2)}x
                          </div>
                        </div>
                      </div>
                      <p className="mt-2 text-2xs leading-relaxed text-muted">
                        优先核验 · {ov.health.strategies
                          .filter((s) => ov.regime.aligned_decision.preferred_strategies.includes(s.strategy_id))
                          .map((s) => s.strategy_name).join("、") || "未指定"}
                      </p>
                    </div>

                    <div className="grid grid-cols-3 gap-2 text-center">
                      <div className="rounded-xs border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">指数趋势</div>
                        <div className="num mt-0.5 font-semibold text-fg-strong">
                          {ov.regime.index_trend_score ?? "—"}
                        </div>
                      </div>
                      <div className="rounded-xs border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">MA20宽度</div>
                        <div className="num mt-0.5 font-semibold text-fg-strong">
                          {ov.regime.breadth_ma20_pct == null ? "—" : `${ov.regime.breadth_ma20_pct.toFixed(1)}%`}
                        </div>
                      </div>
                      <div className="rounded-xs border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">MA60宽度</div>
                        <div className="num mt-0.5 font-semibold text-fg-strong">
                          {ov.regime.breadth_ma60_pct == null ? "—" : `${ov.regime.breadth_ma60_pct.toFixed(1)}%`}
                        </div>
                      </div>
                      <div className="rounded-xs border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">短线情绪</div>
                        <div className="num mt-0.5 font-semibold text-fg-strong">
                          {ov.regime.sentiment_score ?? "—"}
                        </div>
                      </div>
                      <div className="rounded-xs border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">炸板率</div>
                        <div className="num mt-0.5 font-semibold text-fg-strong">
                          {ov.regime.broken_board_rate == null ? "—" : `${ov.regime.broken_board_rate.toFixed(1)}%`}
                        </div>
                      </div>
                      <div className="rounded-xs border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">量能/5日</div>
                        <div className="num mt-0.5 font-semibold text-fg-strong">
                          {ov.regime.volume_ratio_ma5 == null ? "—" : `${ov.regime.volume_ratio_ma5.toFixed(2)}x`}
                        </div>
                      </div>
                    </div>

                    {ov.regime.index_details.length > 0 && (
                      <div className="space-y-1.5">
                        <div className="text-2xs font-medium text-faint">核心宽基指数多周期结构</div>
                        {ov.regime.index_details.map((idx) => (
                          <div
                            key={idx.symbol}
                            className="flex items-center justify-between rounded-xs border border-line bg-canvas px-2.5 py-1.5"
                          >
                            <span className="font-medium text-fg-strong">
                              {idx.name}{" "}
                              <span className="num text-2xs text-faint">{idx.symbol}</span>
                            </span>
                            <div className="num flex items-center gap-3 text-2xs">
                              <span className={idx.above_ma20 ? "text-up" : "text-down"}>
                                {idx.above_ma20 ? "站上MA20" : "MA20下方"}
                              </span>
                              <span>
                                20日 {idx.ret_20d >= 0 ? "+" : ""}
                                {idx.ret_20d}%
                              </span>
                              <span className="font-semibold text-fg-strong">{idx.score}分</span>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {/* AI 研报校准与个人账本错题 */}
                    <div className="grid grid-cols-1 gap-2 border-t border-line pt-3 sm:grid-cols-2">
                      <div className="rounded-xs border border-line bg-canvas p-2.5">
                        <div className="text-2xs text-faint">AI 多空辩论 T+5 看多校准</div>
                        <div className="num mt-1 text-sm font-semibold text-fg-strong">
                          {ov.health.ai_research_calibration.bullish_t5_hit_rate_pct != null
                            ? `${ov.health.ai_research_calibration.bullish_t5_hit_rate_pct}%`
                            : "待样本累积"}
                        </div>
                        <div className="text-2xs text-faint">
                          看多 {ov.health.ai_research_calibration.bullish_samples} 份 · 误判 {ov.health.ai_research_calibration.bull_miss_count} 例
                        </div>
                        <div className="mt-1 text-2xs text-muted">
                          大模型配对 {ov.health.ai_research_calibration.benchmark_samples} 份 · 均收 {formatPct(ov.health.ai_research_calibration.paired_avg_ret_t5)}
                          ，超额 {formatPct(ov.health.ai_research_calibration.avg_excess_pct)}
                        </div>
                        <div className="text-2xs text-faint">
                          触及误判线但未跑输宽基 {ov.health.ai_research_calibration.market_misses} 份
                          {!!ov.health.ai_research_calibration.untagged_samples && (
                            <> · 未标记周期已排除 {ov.health.ai_research_calibration.untagged_samples} 份</>
                          )}
                        </div>
                      </div>
                      <div className="rounded-xs border border-line bg-canvas p-2.5">
                        <div className="text-2xs text-faint">交易账本反思反馈</div>
                        <div className="num mt-1 text-sm font-semibold text-fg-strong">
                          {ov.health.portfolio_feedback.win_rate_pct != null
                            ? `胜率 ${ov.health.portfolio_feedback.win_rate_pct}%`
                            : "待流水累积"}
                        </div>
                        <div className="truncate text-2xs text-faint">
                          {ov.health.portfolio_feedback.top_mistake_tags.length > 0
                            ? `高频错题：${ov.health.portfolio_feedback.top_mistake_tags
                                .slice(0, 2)
                                .map((m) => `${m.tag}(${m.count})`)
                                .join(" · ")}`
                            : "暂无高频复发失血标签"}
                        </div>
                      </div>
                    </div>
                  </div>
                </Panel>

                <Panel
                  className="xl:col-span-7"
                  title="七大盘中策略实时健康归因与 MWU 动态倍率"
                  meta={`近 ${ov.health.lookback_days} 个交易日，当前周期每策略最多 30 笔，满 ${ov.governance.adaptation?.min_samples ?? 5} 笔参与调权`}
                >
                  <div className="overflow-x-auto">
                    <table className="w-full border-collapse text-left text-xs">
                      <thead>
                        <tr className="border-b border-line text-2xs text-faint">
                          <th className="whitespace-nowrap px-3 py-2 font-medium">策略模块</th>
                          <th className="whitespace-nowrap px-2 py-2 text-right font-medium">样本</th>
                          <th className="whitespace-nowrap px-2 py-2 text-right font-medium">T+1 胜率</th>
                          <th className="whitespace-nowrap px-2 py-2 text-right font-medium">T+1 均高 / 均收</th>
                          <th className="whitespace-nowrap px-2 py-2 text-right font-medium">MWU 倍率</th>
                          <th className="whitespace-nowrap px-2 py-2 font-medium">健康状态</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-line">
                        {ov.health.strategies.map((st) => {
                          const hb = HEALTH_BADGE[st.health_status] || HEALTH_BADGE.insufficient_data;
                          return (
                            <tr key={st.strategy_id} className="hover:bg-raised/40">
                              <td className="px-3 py-2.5">
                                <div className="font-medium text-fg-strong">
                                  {st.strategy_name}
                                  {st.is_cooled && (
                                    <span className="ml-1.5 rounded border border-warn/50 px-1 py-0.5 text-2xs text-warn">
                                      冷却保护
                                    </span>
                                  )}
                                </div>
                                <div className="mt-0.5 text-2xs text-faint">{st.diagnosis}</div>
                              </td>
                              <td className="num px-2 py-2.5 text-right text-muted">
                                {st.sample_count}
                              </td>
                              <td className="num px-2 py-2.5 text-right font-medium text-fg-strong">
                                {st.win_rate_pct != null ? `${st.win_rate_pct}%` : "-"}
                              </td>
                              <td className="num px-2 py-2.5 text-right">
                                {st.avg_t1_close_pct != null ? (
                                  <>
                                    <span className={st.avg_t1_high_pct == null ? "text-faint" : st.avg_t1_high_pct >= 0 ? "text-up" : "text-down"}>
                                      {formatPct(st.avg_t1_high_pct)}
                                    </span>
                                    <span className="mx-1 text-faint">/</span>
                                    <span className={st.avg_t1_close_pct >= 0 ? "text-up" : "text-down"}>
                                      {st.avg_t1_close_pct >= 0 ? "+" : ""}
                                      {st.avg_t1_close_pct}%
                                    </span>
                                    <div className="whitespace-nowrap text-2xs text-muted" title="仅用有同期宽基的样本计算">
                                      超额 {formatPct(st.avg_excess_pct)}
                                    </div>
                                  </>
                                ) : (
                                  <span className="text-faint">-</span>
                                )}
                              </td>
                              <td className="num px-2 py-2.5 text-right font-semibold text-accent">
                                {st.current_multiplier.toFixed(2)}x
                              </td>
                              <td className="whitespace-nowrap px-2 py-2.5">
                                <span
                                  className={`inline-block whitespace-nowrap rounded border px-1.5 py-0.5 text-2xs ${hb.cls}`}
                                >
                                  {hb.label}
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </Panel>
              </div>
              </div>
            )}

            {/* ================= Tab 1.5: 买卖点走势复盘与深度错因归因 ================= */}
            {tab === "decisions" && <DecisionReplayPanel embeddedInEvolution />}

            {/* ================= Tab 2: 提案收件箱与 Shadow 影子赛马 ================= */}
            {renderProposalReview(state)}

            </>);
}
