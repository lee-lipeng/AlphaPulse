import { CheckCircle2, FileSpreadsheet, FlaskConical, XCircle } from "lucide-react";
import { MarkdownLite } from "../components/ui/MarkdownLite";
import { Button, Panel, Segmented } from "../components/ui/primitives";
import { labelPolicyField, STATUS_BADGE } from "./EvolutionStudioPage.state";
import type { useEvolutionStudioPageState } from "./EvolutionStudioPage.state";

export function renderProposalReview(state: NonNullable<ReturnType<typeof useEvolutionStudioPageState>>) {
  const {
    tab, proposalFilter, setProposalFilter, rejectDraft, setRejectDraft,
    setShadowLogProposalId, decideMut, ov, filteredProposals,
  } = state;
  if (!ov || tab !== "proposals") return null;
  const strategies = new Map(ov.health.strategies.map((s) => [s.strategy_id, s.strategy_name]));
  const displayValue = (value: unknown) => {
    if (Array.isArray(value)) {
      return value.map((item) => strategies.get(item) ?? item).join("\n") || "空名单";
    }
    return typeof value === "string" ? value || "空白" : JSON.stringify(value);
  };

  return (
    <Panel
      title="AI 自进化提案审批流与 Shadow 双轨影子赛马"
      meta="先核验参数边界和单次步长。缺少回放证据时仅通过安全检查，按策略域要求观察或审批。"
      actions={
        <Segmented
          value={proposalFilter}
          onChange={setProposalFilter}
          options={[
            { value: "all", label: "全部" },
            { value: "awaiting_approval", label: "待审批" },
            { value: "shadow_running", label: "影子赛马" },
            { value: "canary_active", label: "观察期" },
            { value: "rejected", label: "已驳回" },
          ]}
        />
      }
    >
      {filteredProposals.length === 0 ? (
        <div className="p-8 text-center text-xs text-faint">
          当前筛选状态下暂无进化提案。可点击顶部「慢环深度进化」或前往「策略参数矩阵」手动发起，或直接在右侧 AI 助手中要求诊断并生成调优提案。
        </div>
      ) : (
        <div className="divide-y divide-line">
          {filteredProposals.map((p) => {
            const outcome = p.watchdog_outcome;
            const status = p.status === "canary_active" && outcome === "needs_review" ? "needs_review"
              : p.status === "stable_active" && outcome === "manual_only" ? "manual_only" : p.status;
            const sb = STATUS_BADGE[status] || STATUS_BADGE.archived;
            const diffEntries = Object.entries(p.guardrail_report?.diff || {});
            const verdict = String(p.backtest_evidence?.verdict || "");
            const paired = p.backtest_evidence?.paired_shadow_required === true;
            const shadowDays = paired || p.domain === "lhb.seat_dynamics" ? 12 : 5;
            const evidence = p.shadow_metrics?.evidence as { evidence_passed?: boolean; verdict?: string } | undefined;
            const awaitingEvidence = paired && (!evidence?.evidence_passed || p.status !== "awaiting_approval");
            const shadowDelta = p.shadow_metrics?.delta_score;
            return (
              <div key={p.proposal_id} className="space-y-2.5 p-3.5 text-xs">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-fg-strong">{p.title}</span>
                    <span className={`rounded border px-1.5 py-0.5 text-2xs ${sb.cls}`}>
                      {sb.label}
                    </span>
                    <span className="tag text-2xs">{p.domain_label}</span>
                    <span className="tag text-2xs text-accent">{p.regime_label}</span>
                    <span className="text-2xs text-faint">
                      {p.tier} · 来源 {p.trigger_source} · {p.proposal_id}
                    </span>
                  </div>
                  <span className="num text-2xs text-faint">
                    {p.created_at.replace("T", " ").slice(0, 19)}
                  </span>
                </div>

                {p.diagnosis_md && (
                  <div className="rounded-sm border border-line bg-canvas px-3 py-2 text-xs text-muted">
                    <MarkdownLite text={p.diagnosis_md} />
                  </div>
                )}

                <div className="grid grid-cols-1 gap-2.5 lg:grid-cols-2">
                  <div className="rounded-sm border border-line bg-canvas p-2.5">
                    <div className="flex items-center justify-between text-2xs text-faint">
                      <span>参数变更</span>
                      <span
                        className={
                          p.guardrail_report?.gate1_passed ? "text-ok" : "text-danger"
                        }
                      >
                        {p.guardrail_report?.gate1_passed
                          ? "Gate 1 红线通过"
                          : "Gate 1 拦截"}
                      </span>
                    </div>
                    {diffEntries.length === 0 ? (
                      <div className="mt-1 text-2xs text-faint">无参数差异</div>
                    ) : (
                      <div className="mt-1.5 space-y-2 text-2xs">
                        {diffEntries.map(([k, v]) => {
                          const strategy = k.startsWith("multipliers.") && strategies.get(k.slice("multipliers.".length));
                          const label = strategy ? strategy + "倍率" : labelPolicyField(k);
                          const numeric = typeof v.before === "number" && typeof v.after === "number";
                          return (
                            <div key={k} className={numeric ? "flex items-center justify-between gap-2" : "space-y-1 [overflow-wrap:anywhere]"}>
                              <span className="truncate text-muted" title={k}>{label}</span>
                              {numeric ? (
                                <span className="num shrink-0">
                                  {displayValue(v.before)} → <strong className="text-accent">{displayValue(v.after)}</strong>
                                </span>
                              ) : (
                                <div className="grid gap-1.5 whitespace-pre-wrap leading-relaxed md:grid-cols-2">
                                  <div className="rounded-xs bg-panel p-2 text-muted">原值{"\n"}{displayValue(v.before)}</div>
                                  <div className="rounded-xs bg-accent/10 p-2 text-accent">提议{"\n"}{displayValue(v.after)}</div>
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  <div className="rounded-sm border border-line bg-canvas p-2.5">
                    <div className="flex items-center justify-between text-2xs text-faint">
                      <span>Gate 2 盲测与 Gate 3 影子赛马</span>
                      {shadowDelta != null && (
                        <span
                          className={`num font-semibold ${
                            Number(shadowDelta) >= 0 ? "text-up" : "text-down"
                          }`}
                        >
                          Shadow Δ {Number(shadowDelta) >= 0 ? "+" : ""}
                          {String(shadowDelta)}
                        </span>
                      )}
                    </div>
                    <p className="mt-1 text-2xs leading-relaxed text-muted">
                      {evidence?.verdict || verdict || "已记录沙箱验证上下文。"}
                      {paired && awaitingEvidence && " 需至少 12 个已兑现的独立观察日，最早在启动后的第 13 个交易日完成验证。"}
                      {p.watchdog_reason && <span className="mt-1 block">{p.watchdog_reason}</span>}
                    </p>
                    {p.status === "shadow_running" && p.shadow_start_date && (
                      <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2">
                        <span className="num text-2xs text-accent">
                          影子赛马起始日：{p.shadow_start_date} · 目标观察{" "}
                          {p.shadow_target_days} 个交易日
                        </span>
                        <button
                          type="button"
                          onClick={() => setShadowLogProposalId(p.proposal_id)}
                          className="inline-flex items-center gap-1 rounded border border-accent/60 bg-panel px-1.5 py-0.5 text-2xs text-accent hover:bg-raised"
                        >
                          <FileSpreadsheet className="h-3 w-3" />
                          逐票对比账本
                        </button>
                      </div>
                    )}
                    {p.status !== "shadow_running" && shadowDelta != null && (
                      <div className="mt-1.5">
                        <button
                          type="button"
                          onClick={() => setShadowLogProposalId(p.proposal_id)}
                          className="inline-flex items-center gap-1 rounded border border-line-strong bg-panel px-1.5 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
                        >
                          <FileSpreadsheet className="h-3 w-3" />
                          查看历史影子赛马逐票明细
                        </button>
                      </div>
                    )}
                    {p.user_feedback && (
                      <div className="mt-1 text-2xs text-warn">
                        治理备注：{p.user_feedback}
                      </div>
                    )}
                  </div>
                </div>

                {(p.status === "awaiting_approval" || p.status === "shadow_running") && (
                  <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                    <input
                      type="text"
                      value={rejectDraft[p.proposal_id] || ""}
                      onChange={(e) =>
                        setRejectDraft((prev) => ({
                          ...prev,
                          [p.proposal_id]: e.target.value,
                        }))
                      }
                      placeholder="可选：输入审批备注或驳回理由（驳回理由将反写进反思记忆，防止 AI 重复犯错）"
                      className="input input-sm min-w-[260px] flex-1 text-xs"
                    />
                    <div className="flex flex-wrap items-center gap-1.5">
                      {p.status === "awaiting_approval" && (
                        <Button
                          size="sm"
                          disabled={decideMut.isPending}
                          onClick={() =>
                            decideMut.mutate({
                              proposalId: p.proposal_id,
                              decision: "start_shadow",
                              shadowDays,
                              feedback: rejectDraft[p.proposal_id] || "",
                            })
                          }
                        >
                          <FlaskConical className="h-3.5 w-3.5" />
                          启动 {shadowDays} 日影子观察
                        </Button>
                      )}
                      <Button
                        size="sm"
                        variant="primary"
                        disabled={decideMut.isPending || awaitingEvidence}
                        onClick={() =>
                          decideMut.mutate({
                            proposalId: p.proposal_id,
                            decision: "approve",
                            feedback: rejectDraft[p.proposal_id] || "",
                          })
                        }
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        批准生效 (进观察期)
                      </Button>
                      <Button
                        size="sm"
                        disabled={decideMut.isPending}
                        onClick={() =>
                          decideMut.mutate({
                            proposalId: p.proposal_id,
                            decision: "reject",
                            feedback: rejectDraft[p.proposal_id] || "",
                          })
                        }
                      >
                        <XCircle className="h-3.5 w-3.5" />
                        驳回
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </Panel>
  );
}
