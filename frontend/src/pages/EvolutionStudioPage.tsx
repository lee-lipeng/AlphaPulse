/**
 * AlphaPulse v4.0 AI 进化控制中心（Evolution Studio · /evolution）。
 *
 * 聚合四大核心工作台视图：
 * 1. 顺指数周期感知与策略健康矩阵（Regime 实时诊断 + 7大盘中策略 MWU 倍率与退化归因 + AI研报校准）；
 * 2. 进化提案收件箱与 Shadow 双轨影子赛马（Gate 1/2 证据展示 + 批准/启动影子/带反馈驳回）；
 * 3. 策略域参数矩阵与版本回滚树（分周期在线调参、沙箱反事实检验与回滚）；
 * 4. 龙虎榜席位五态动力学雷达（单股次日博弈推演 + 风格漂移/新晋黑马告警 + 协同马甲/毒药图谱 + 席位深度穿透）。
 */

import {
  Cpu,
  FlaskConical,
  GitBranch,
  History,
  Play,
  Radar,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type { EvolutionAutonomyLevel, EvolutionRegimeCode } from "../types/evolution";
import { ArcGauge, Button, ConfirmPopover, DataState, PageHeader, Panel, Segmented, SkeletonMetrics, SkeletonTable } from "../components/ui/primitives";
import { labelPolicyField, REGIME_OPTIONS, AUTONOMY_OPTIONS, STATUS_BADGE } from "./EvolutionStudioPage.state";
import { renderSeatDynamics } from "./EvolutionStudioPage.SeatDynamics";
import { renderPolicyDesk } from "./EvolutionStudioPage.PolicyDesk";
import { PolicyFieldEditor } from "./EvolutionStudioPage.PolicyFields";
import { needsReplayEvidence, useEvolutionStudioPageState } from "./EvolutionStudioPage.state";
import { renderShadowLogDialog } from "./EvolutionStudioPage.ShadowLogDialog";

export function EvolutionStudioPage() {
  const state = useEvolutionStudioPageState();
  const {
    tab, pendingLv3Confirm, setPendingLv3Confirm, policyRegime, setPolicyRegime,
    setSelectedDomain, patchDraft, setPatchDraft, simResult, setSimResult, overviewQuery,
    changePolicyField, hasDraft, staleDraft, policyBusy, canSubmit,
    refreshAll, governanceMut, fastCycleMut, slowCycleMut, lhbRebuildMut, rollbackMut,
    simulateMut, createPropMut, ov, activeDomainCatalog, currentDomainObj,
  } = state;

  return (
    <div className="space-y-4">
      <PageHeader
        title="AI 进化中心 · 自主演进与席位动力学中枢"
        meta={
          ov ? (
            <span className="inline-flex flex-wrap items-center gap-2">
              <span className="tag border-accent/40 font-medium text-accent">
                生效参数槽 {ov.governance.current_regime_label}
              </span>
              <span>{ov.regime.index_trend_score == null ? "收盘指数待补齐" : `收盘诊断置信度 ${(ov.regime.confidence * 100).toFixed(0)}%`}</span>
              <span>更新于 {ov.as_of}</span>
            </span>
          ) : (
            "双环受控自进化架构 · L0安全护栏 + Walk-Forward反事实盲测 + Shadow影子赛马 + 龙虎榜五态博弈"
          )
        }
      >
        <Button
          size="sm"
          onClick={() => fastCycleMut.mutate()}
          disabled={fastCycleMut.isPending}
          title="执行 T+1 收益回填、顺指数周期同步、MWU 防御降权、Shadow 计分与 Watchdog 回滚巡检"
        >
          <Play className="h-3.5 w-3.5" />
          {fastCycleMut.isPending ? "快环运行中…" : "快环自适应"}
        </Button>
        <Button
          size="sm"
          variant="primary"
          onClick={() => slowCycleMut.mutate()}
          disabled={slowCycleMut.isPending}
          title="运行策略退化归因、Trust-Region 反事实寻优与 AI 辩论 Text-Policy 演化"
        >
          <Sparkles className="h-3.5 w-3.5" />
          {slowCycleMut.isPending ? "慢环推演中…" : "慢环深度进化"}
        </Button>
        <Button
          size="sm"
          onClick={() => lhbRebuildMut.mutate()}
          disabled={lhbRebuildMut.isPending}
          title="拉取最新全市场龙虎榜买卖前五并重算五态概率与协同军团图谱"
        >
          <Radar className="h-3.5 w-3.5" />
          {lhbRebuildMut.isPending ? "建模中…" : "龙虎榜五态重算"}
        </Button>
        <Button size="sm" onClick={refreshAll} title="刷新全站进化数据">
          <RefreshCw className="h-3.5 w-3.5" />
        </Button>
      </PageHeader>

      <DataState
        loading={overviewQuery.isLoading}
        skeleton={
          <div className="space-y-3">
            <SkeletonMetrics cols={4} />
            <Panel title="策略运行状态" meta={<span role="status">正在读取进化数据…</span>}>
              <SkeletonTable rows={5} cols={4} />
            </Panel>
          </div>
        }
        error={overviewQuery.error ? (overviewQuery.error as Error).message : null}
        empty={!ov}
        onRetry={() => void overviewQuery.refetch()}
      >
        {ov && (
          <>
            {/* 顶部核心 KPI + 自治旋钮（1440px 下 4 张 KPI 满排一行，消除 3+1 孤立留白） */}
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4 2xl:grid-cols-6">
              <div className="panel p-3">
                <div className="text-2xs text-faint">收盘周期诊断</div>
                <div className="mt-1 truncate text-sm font-semibold text-accent">
                  {ov.regime.regime_label}
                </div>
                <div className="num mt-0.5 text-2xs text-muted">
                  仓位倍率 {ov.regime.aligned_decision.position_multiplier.toFixed(2)}x · 指数分{" "}
                  {ov.regime.index_trend_score ?? "—"}
                </div>
              </div>

              <div className="panel flex items-center justify-between gap-2 p-3">
                <div className="min-w-0">
                  <div className="text-2xs text-faint">健康分 · 达标策略合并胜率</div>
                  <div className="num mt-1 text-lg font-semibold text-fg-strong">
                    {ov.summary_counts.health_score == null ? "待样本积累" : `${ov.summary_counts.health_score}%`}
                  </div>
                  <div className="mt-0.5 text-2xs text-muted">
                    {ov.summary_counts.degraded_strategies > 0 ? (
                      <span className="text-danger">
                        {ov.summary_counts.degraded_strategies} 套策略显著退化
                      </span>
                    ) : (
                      <span>参与计分 {ov.health.scored_samples ?? 0} 笔</span>
                    )}
                  </div>
                </div>
                {ov.summary_counts.health_score != null && (
                  <ArcGauge value={ov.summary_counts.health_score} label={`${ov.summary_counts.health_score}`} size={72} />
                )}
              </div>

              <div className="panel p-3">
                <div className="text-2xs text-faint">提案审批与影子赛马</div>
                <div className="num mt-1 text-lg font-semibold text-fg-strong">
                  {ov.summary_counts.pending_proposals}
                  <span className="ml-1 text-xs font-normal text-accent">
                    / {ov.summary_counts.shadow_running} 赛马中
                  </span>
                </div>
                <div className="mt-0.5 text-2xs text-muted">
                  灰度 {ov.summary_counts.canary_versions} 个，其中待复核 {ov.summary_counts.review_required_versions ?? 0} 个
                </div>
              </div>

              <div className="panel p-3">
                <div className="text-2xs text-faint">已画像龙虎榜席位</div>
                <div className="num mt-1 text-lg font-semibold text-fg-strong">
                  {ov.summary_counts.profiled_lhb_branches}
                </div>
                <div className="mt-0.5 text-2xs text-muted">
                  漂移告警{" "}
                  <strong className={ov.summary_counts.lhb_drift_alerts > 0 ? "text-warn" : "text-fg"}>
                    {ov.summary_counts.lhb_drift_alerts}
                  </strong>{" "}
                  · 新晋黑马 <strong className="text-up">{ov.summary_counts.lhb_darkhorses}</strong>
                </div>
              </div>

              <div className="panel col-span-2 p-3 md:col-span-4 2xl:col-span-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-2xs text-faint">全局自治权限等级 (Autonomy Dial)</span>
                  <span className="text-2xs text-ok">L0 红线永不可越界</span>
                </div>
                <div className="mt-1.5 overflow-x-auto">
                  <Segmented
                    value={ov.governance.autonomy_level}
                    onChange={(v) => {
                      const lv = v as EvolutionAutonomyLevel;
                      if (lv === "lv3_bounded_auto" && ov.governance.autonomy_level !== "lv3_bounded_auto") {
                        setPendingLv3Confirm(true);
                        return;
                      }
                      governanceMut.mutate(lv);
                    }}
                    options={AUTONOMY_OPTIONS}
                  />
                </div>
                {pendingLv3Confirm && (
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-xs border border-warn bg-canvas px-2 py-1.5 text-2xs">
                    <span className="text-warn">
                      确认开启 Lv3 边界全自动？（高置信且过影子赛马的策略将自动晋级）
                    </span>
                    <div className="flex items-center gap-1">
                      <Button size="sm" onClick={() => setPendingLv3Confirm(false)}>
                        取消
                      </Button>
                      <Button
                        size="sm"
                        variant="primary"
                        onClick={() => {
                          setPendingLv3Confirm(false);
                          governanceMut.mutate("lv3_bounded_auto");
                        }}
                      >
                        确认开启
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            </div>
            {renderPolicyDesk(state)}
            {tab === "policies" && (
              <fieldset disabled={policyBusy} className="min-w-0 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-xs text-muted">
                    <GitBranch className="h-4 w-4 text-accent" />
                    <span>切换顺指数大周期参数槽：</span>
                  </div>
                  <Segmented
                    value={policyRegime}
                    wrap
                    onChange={(v) => {
                      if (v === policyRegime) return;
                      setPolicyRegime(v as EvolutionRegimeCode);
                      setPatchDraft({});
                      setSimResult(null);
                    }}
                    options={REGIME_OPTIONS}
                  />
                </div>

                <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                  <Panel className="xl:col-span-4" title={`${ov.domains.length} 个可演化策略域`}>
                    <div className="divide-y divide-line">
                      {activeDomainCatalog.map((d) => {
                        const active = d.domain === currentDomainObj?.domain;
                        return (
                          <button
                            key={d.domain}
                            type="button"
                            onClick={() => {
                              if (active) return;
                              setSelectedDomain(d.domain);
                              setPatchDraft({});
                              setSimResult(null);
                            }}
                            className={`block w-full px-3 py-2.5 text-left transition-colors ${
                              active ? "bg-accent/10 text-fg-strong" : "text-fg hover:bg-raised/50"
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-xs font-semibold">{d.label}</span>
                              <span className="tag text-2xs">{d.tier}</span>
                            </div>
                            <div className="mt-0.5 line-clamp-2 text-2xs text-faint">
                              {d.description}
                            </div>
                            <div className="num mt-1 text-2xs text-muted">
                              版本：{d.version_id} ({d.status})
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </Panel>

                  <Panel
                    className="xl:col-span-8"
                    title={
                      currentDomainObj
                        ? `${currentDomainObj.label} (${policyRegime})`
                        : "策略参数详情"
                    }
                    meta={currentDomainObj ? `当前版本 ${currentDomainObj.version_id}` : ""}
                    actions={
                      currentDomainObj && (
                        <div className="flex flex-wrap items-center gap-1.5">
                          {hasDraft && (
                            <Button size="sm" onClick={() => { setPatchDraft({}); setSimResult(null); }}>
                              清空草稿
                            </Button>
                          )}
                          <Button
                            size="sm"
                            disabled={!canSubmit}
                            onClick={() => simulateMut.mutate()}
                          >
                            <FlaskConical className="h-3.5 w-3.5" />
                            {simulateMut.isPending ? "盲测中…" : "Gate 1+2 沙箱盲测"}
                          </Button>
                          <Button
                            size="sm"
                            variant="primary"
                            disabled={!canSubmit}
                            onClick={() => createPropMut.mutate()}
                          >
                            生成进化提案
                          </Button>
                          <ConfirmPopover
                            title={`确认回滚「${currentDomainObj.label}」(${policyRegime})？`}
                            description="回滚后将立即恢复至上一稳定版本或出厂默认基线参数。"
                            confirmLabel="确认回滚"
                            onConfirm={() =>
                              rollbackMut.mutate({
                                domain: currentDomainObj.domain,
                                regime: policyRegime,
                                targetVersionId: null,
                              })
                            }
                          >
                            {(triggerProps) => (
                              <Button
                                size="sm"
                                disabled={rollbackMut.isPending}
                                {...triggerProps}
                                title="一键回滚至上一稳定版本或出厂默认基线"
                              >
                                <RotateCcw className="h-3.5 w-3.5" />
                                回滚
                              </Button>
                            )}
                          </ConfirmPopover>
                        </div>
                      )
                    }
                  >
                    {currentDomainObj && (
                      <div className="space-y-3 p-3.5">
                        {currentDomainObj.domain === "market.cycle_regime" && (
                          <p className="text-xs text-muted">
                            周期识别阈值统一在全局基准中调整，分周期参数控制风格与仓位倍率。
                            数值不小于 1 时每次最多调 25%，小于 1 时每次最多调 0.15。
                          </p>
                        )}
                        {staleDraft && (
                          <div className="text-xs text-warn" role="alert">
                            生效版本已更新，请清空旧草稿后基于最新参数调整。
                          </div>
                        )}
                        {simResult && !staleDraft && (
                          <div
                            className={`rounded-sm border p-2.5 text-xs ${
                              simResult.gate1_passed && simResult.gate2_passed
                                ? needsReplayEvidence(simResult)
                                  ? "border-line bg-canvas text-muted"
                                  : "border-ok/50 bg-canvas text-fg"
                                : "border-danger/50 bg-canvas text-danger"
                            }`}
                          >
                            <div className="font-semibold">
                              {simResult.gate1_passed && simResult.gate2_passed
                                ? needsReplayEvidence(simResult)
                                  ? "仅通过安全检查，等待验证"
                                  : "沙箱盲测通过"
                                : "沙箱拦截"}
                            </div>
                            <p className="mt-1 text-2xs text-muted">
                              {String(simResult.verdict || "")}
                            </p>
                          </div>
                        )}

                        <fieldset disabled={staleDraft} className="grid min-w-0 grid-cols-1 gap-2.5 md:grid-cols-2">
                          {currentDomainObj.fields.map((f) => (
                            <div
                              key={f.name}
                              className={`min-w-0 rounded-sm border bg-canvas p-2.5 text-xs ${f.name in patchDraft ? "border-accent/60" : "border-line"}`}
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-medium text-fg-strong [overflow-wrap:anywhere]" title={f.name}>
                                  {labelPolicyField(f.name)}
                                </span>
                                {f.minimum != null && f.maximum != null && (
                                  <span className="num text-2xs text-faint">
                                    L0 [{f.minimum}, {f.maximum}]
                                  </span>
                                )}
                              </div>
                              <div className="mt-0.5 text-2xs text-muted">{f.description}</div>
                              <PolicyFieldEditor
                                field={f}
                                draft={patchDraft[f.name]}
                                strategies={ov.health.strategies}
                                onChange={(value) => changePolicyField(f, value)}
                              />
                            </div>
                          ))}
                        </fieldset>
                      </div>
                    )}
                  </Panel>
                </div>

                {/* Git 式版本树与审计流 */}
                <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
                  <Panel
                    title="不可变策略版本演进历史 (Git Timeline)"
                    meta="支持任意历史版本一键秒级回滚"
                  >
                    {ov.versions.length === 0 ? (
                      <div className="p-4 text-xs text-faint">
                        当前均运行在经过验证的默认基线版本，尚无演进提交记录。
                      </div>
                    ) : (
                      <div className="divide-y divide-line text-xs">
                        {ov.versions.slice(0, 12).map((v) => {
                          const outcome = v.metrics?.watchdog_outcome;
                          const status = v.status === "canary" && outcome === "needs_review" ? "needs_review"
                            : v.status === "active" && outcome === "manual_only" ? "manual_only" : v.status;
                          const sb = STATUS_BADGE[status] || STATUS_BADGE.archived;
                          return (
                            <div
                              key={v.version_id}
                              className="flex items-center justify-between gap-2 p-3"
                            >
                              <div className="min-w-0">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span className="num font-semibold text-fg-strong">
                                    {v.version_id}
                                  </span>
                                  <span className={`rounded border px-1 py-0.5 text-2xs ${sb.cls}`}>
                                    {sb.label}
                                  </span>
                                  <span className="tag text-2xs">{v.domain_label}</span>
                                  <span className="text-2xs text-accent">{v.regime_label}</span>
                                </div>
                                <div className="mt-0.5 truncate text-2xs text-muted">
                                  {v.reason}
                                </div>
                                {typeof v.metrics?.watchdog_reason === "string" && (
                                  <div className="mt-1 text-2xs text-muted">{v.metrics.watchdog_reason}</div>
                                )}
                              </div>
                              {v.status !== "active" && v.status !== "canary" && (
                                <ConfirmPopover
                                  title={`确认回滚至版本 ${v.version_id}？`}
                                  description={`将立即覆盖 ${v.domain_label} (${v.regime_label}) 当前参数。未完成验证的灰度版本将重新观察。`}
                                  confirmLabel="确认回滚"
                                  onConfirm={() =>
                                    rollbackMut.mutate({
                                      domain: v.domain,
                                      regime: v.regime,
                                      targetVersionId: v.version_id,
                                    })
                                  }
                                >
                                  {(triggerProps) => (
                                    <Button
                                      size="sm"
                                      disabled={rollbackMut.isPending}
                                      {...triggerProps}
                                    >
                                      <RotateCcw className="h-3 w-3" />
                                      回滚至此
                                    </Button>
                                  )}
                                </ConfirmPopover>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </Panel>

                  <Panel
                    title="自进化全链路审计事件流"
                    meta="自动降权、审批发布、Watchdog 回滚全程留痕"
                  >
                    {ov.audit_events.length === 0 ? (
                      <div className="p-4 text-xs text-faint">暂无审计事件记录。</div>
                    ) : (
                      <div className="divide-y divide-line text-xs">
                        {ov.audit_events.slice(0, 12).map((ev) => (
                          <div
                            key={ev.id}
                            className="flex items-start justify-between gap-2 p-3"
                          >
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5">
                                <History className="h-3 w-3 shrink-0 text-accent" />
                                <span className="font-medium text-fg-strong">
                                  {ev.action_type}
                                </span>
                                <span className="text-2xs text-faint">by {ev.actor}</span>
                              </div>
                              <div className="mt-0.5 text-2xs text-muted">{ev.summary}</div>
                            </div>
                            <span className="num shrink-0 text-2xs text-faint">
                              {ev.created_at.replace("T", " ").slice(5, 19)}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </Panel>
                </div>
              </fieldset>
            )}
            {renderSeatDynamics(state)}
          </>
        )}
      </DataState>

      {/* v5.0 Shadow 双轨影子赛马逐票对比账本弹窗（去黑箱化） */}
      {renderShadowLogDialog(state)}

      {/* 底部架构护栏提示 */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-sm border border-line bg-panel px-3.5 py-2 text-2xs text-faint">
        <span className="inline-flex items-center gap-1.5">
          <ShieldCheck className="h-3.5 w-3.5 text-ok" />
          <span>
            双环受控进化保障：L0 风控红线永不可越界 · Trust-Region 步长约束 · Walk-Forward
            防过拟合 · Shadow 双轨赛马 · 快环巡检灰度版本并按证据回滚
          </span>
        </span>
        <span className="inline-flex items-center gap-1 text-muted">
          <Cpu className="h-3.5 w-3.5 text-accent" />
          <span>右侧 AI 助手 (Ctrl+J) 支持对话发起策略归因、沙箱检验与提案审批</span>
        </span>
      </div>
    </div>
  );
}

export default EvolutionStudioPage;
