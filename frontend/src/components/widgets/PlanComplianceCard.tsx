/**
 * 盘前计划 → 盘中执行 → 盘后「知行合一评分」复盘闭环卡（PlanComplianceCard）：
 * - 自动对照当日/历史交易日作战计划单（BattlePlan）与实际成交日志（TradeJournal）；
 * - 量化对比「计划内执行交易」与「盘中临盘冲动交易」的笔数、胜率与单笔均盈，并核算知行合一综合分（0–100）。
 */

import { useMemo } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, ClipboardCheck, ShieldAlert } from "lucide-react";
import { api } from "../../lib/api";
import { evaluatePlanLiveState } from "../../lib/battlePlanEval";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../../lib/format";
import type { TradeJournalItem } from "../../types/market";

interface Props {
  tradeDate: string;
  journals: TradeJournalItem[];
}

export function PlanComplianceCard({ tradeDate, journals }: Props) {
  const navigate = useNavigate();

  const planQuery = useQuery({
    queryKey: ["battle-plan", tradeDate || "today"],
    queryFn: ({ signal }) => api.getBattlePlan(tradeDate || undefined, { signal }),
    enabled: Boolean(tradeDate),
    staleTime: 30_000,
  });

  const plans = planQuery.data?.items || [];

  const summary = useMemo(() => {
    const planSymSet = new Set(plans.map((p) => p.symbol.toUpperCase()));

    // 区分计划内交易 vs 临盘冲动交易（标的命中当日作战计划，或笔记明确标注「作战计划/计划内」）
    const actionJournals = journals.filter((j) => j.direction !== "observe");
    const plannedTrades: TradeJournalItem[] = [];
    const impulseTrades: TradeJournalItem[] = [];

    for (const j of actionJournals) {
      const sym = j.symbol.toUpperCase();
      const inPlan =
        planSymSet.has(sym) ||
        /作战计划|计划内/.test(`${j.reflection || ""} ${j.entry_pattern || ""}`);
      if (inPlan) plannedTrades.push(j);
      else impulseTrades.push(j);
    }

    const calcStats = (list: TradeJournalItem[]) => {
      const closed = list.filter((x) => x.pnl_pct != null);
      const wins = closed.filter((x) => (x.pnl_pct ?? 0) > 0).length;
      const winRate = closed.length > 0 ? (wins / closed.length) * 100 : null;
      const avgPnl =
        closed.length > 0
          ? closed.reduce((acc, x) => acc + (x.pnl_pct ?? 0), 0) / closed.length
          : null;
      return { count: list.length, closed: closed.length, winRate, avgPnl };
    };

    const plannedStats = calcStats(plannedTrades);
    const impulseStats = calcStats(impulseTrades);

    const disciplinedCount = actionJournals.filter(
      (j) => !j.mistake_tag || j.mistake_tag === "严守纪律"
    ).length;
    const executedPlanCount = plans.filter(
      (p) => p.status === "entered" || p.status === "stopped" || p.status === "triggered"
    ).length;
    const liveEvalList = plans.map((p) => ({
      plan: p,
      trigger: evaluatePlanLiveState(p, p.live_price),
    }));
    const invalidatedCount = liveEvalList.filter((x) => x.trigger?.code === "invalidated").length;
    const readyCount = liveEvalList.filter((x) => x.trigger?.code === "ready").length;

    // 知行合一综合分（0–100）：计划内占比 45% + 无错题纪律率 35% + 计划落地跟踪率 20%
    let score: number | null = null;
    if (actionJournals.length > 0) {
      const planRatio = plannedTrades.length / actionJournals.length;
      const disciplineRatio = disciplinedCount / actionJournals.length;
      const followRatio = plans.length > 0 ? Math.min(1, executedPlanCount / plans.length) : 1;
      score = Math.round(planRatio * 45 + disciplineRatio * 35 + followRatio * 20);
    } else if (plans.length > 0) {
      const handled = plans.filter((p) => p.status !== "pending").length;
      score = Math.round(60 + (handled / plans.length) * 40);
    }

    return {
      plannedStats,
      impulseStats,
      disciplinedCount,
      totalActions: actionJournals.length,
      executedPlanCount,
      invalidatedCount,
      readyCount,
      liveEvalList,
      score,
    };
  }, [plans, journals]);

  if (plans.length === 0 && journals.length === 0) {
    return null;
  }

  const scoreTone =
    summary.score == null
      ? "text-muted"
      : summary.score >= 80
        ? "text-ok"
        : summary.score >= 60
          ? "text-accent"
          : "text-danger";

  return (
    <section className="panel overflow-hidden">
      <div className="panel-head flex-wrap gap-2 py-2">
        <span className="panel-title inline-flex items-center gap-1.5">
          <ClipboardCheck className="h-3.5 w-3.5 text-accent" />
          盘前计划 → 盘中触发 → 盘后知行合一闭环复盘 ({tradeDate})
        </span>
        <div className="num flex flex-wrap items-center gap-2 text-2xs">
          <span>
            计划 <strong className="text-fg-strong">{plans.length}</strong> 只
          </span>
          {summary.readyCount > 0 && (
            <span className="tag border-accent text-accent">就绪 {summary.readyCount}</span>
          )}
          {summary.invalidatedCount > 0 && (
            <span className="tag border-danger/60 text-danger">破位作废 {summary.invalidatedCount}</span>
          )}
          <span>
            实操日志 <strong className="text-fg-strong">{summary.totalActions}</strong> 笔
          </span>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-px bg-line md:grid-cols-12">
        {/* 左：知行合一综合评分 */}
        <div className="flex flex-col justify-between bg-panel p-3.5 md:col-span-4">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-muted">当日知行合一评分</span>
            {summary.score != null && summary.score >= 80 ? (
              <CheckCircle2 className="h-4 w-4 text-ok" />
            ) : (
              <ShieldAlert className="h-4 w-4 text-warn" />
            )}
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className={`num text-2xl font-bold leading-none ${scoreTone}`}>
              {summary.score != null ? summary.score : "—"}
            </span>
            <span className="text-xs text-faint">/ 100</span>
            <span className={`text-xs font-medium ${scoreTone}`}>
              {summary.score == null
                ? "待记录实盘"
                : summary.score >= 80
                  ? "严守计划"
                  : summary.score >= 60
                    ? "略有偏离"
                    : "冲动偏离警戒"}
            </span>
          </div>
          <p className="mt-2 text-2xs leading-relaxed text-faint">
            {summary.totalActions > 0
              ? `当日实操 ${summary.totalActions} 笔中，计划内 ${summary.plannedStats.count} 笔、盘中临盘 ${summary.impulseStats.count} 笔，无错题严守纪律 ${summary.disciplinedCount}/${summary.totalActions} 笔。`
              : `当日已制定 ${plans.length} 只作战计划（已跟踪处置 ${plans.filter((p) => p.status !== "pending").length} 只），录入成交日志后将自动对比计划内 vs 冲动交易胜率。`}
          </p>
        </div>

        {/* 中：计划内执行 vs 盘中临盘冲动交易 绩效对照表 */}
        <div className="bg-panel p-3.5 md:col-span-4">
          <div className="mb-2 text-xs font-medium text-fg-strong">
            计划内交易 vs 临盘冲动交易对比
          </div>
          <table className="dt w-full text-2xs">
            <thead>
              <tr>
                <th>交易来源</th>
                <th className="text-right">笔数</th>
                <th className="text-right">胜率</th>
                <th className="text-right">单笔均盈</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="font-medium text-accent">计划内执行</td>
                <td className="num text-right">{summary.plannedStats.count}</td>
                <td className="num text-right">
                  {summary.plannedStats.winRate != null
                    ? `${summary.plannedStats.winRate.toFixed(0)}%`
                    : "—"}
                </td>
                <td
                  className={`num text-right font-semibold ${trendClass(
                    summary.plannedStats.avgPnl
                  )}`}
                >
                  {summary.plannedStats.avgPnl != null
                    ? formatPct(summary.plannedStats.avgPnl)
                    : "—"}
                </td>
              </tr>
              <tr>
                <td className="font-medium text-warn">临盘计划外</td>
                <td className="num text-right">{summary.impulseStats.count}</td>
                <td className="num text-right">
                  {summary.impulseStats.winRate != null
                    ? `${summary.impulseStats.winRate.toFixed(0)}%`
                    : "—"}
                </td>
                <td
                  className={`num text-right font-semibold ${trendClass(
                    summary.impulseStats.avgPnl
                  )}`}
                >
                  {summary.impulseStats.avgPnl != null
                    ? formatPct(summary.impulseStats.avgPnl)
                    : "—"}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        {/* 右：计划标的触发与落地追踪条 */}
        <div className="bg-panel p-3.5 md:col-span-4">
          <div className="mb-2 text-xs font-medium text-fg-strong">作战计划实时触发核对</div>
          {summary.liveEvalList.length === 0 ? (
            <div className="py-3 text-center text-2xs text-faint">当日未登记作战计划标的</div>
          ) : (
            <div className="max-h-28 space-y-1.5 overflow-y-auto pr-1">
              {summary.liveEvalList.map(({ plan, trigger }) => {
                const digits = priceDigitsOf(plan.symbol);
                return (
                  <button
                    key={plan.id}
                    type="button"
                    onClick={() => navigate(`/technical/${encodeURIComponent(plan.symbol)}`)}
                    className="flex w-full items-center justify-between gap-2 rounded-xs border border-line bg-canvas px-2 py-1 text-left text-2xs transition-colors hover:border-accent"
                    title={trigger?.detail || plan.entry_trigger || plan.notes}
                  >
                    <span className="truncate font-medium text-fg-strong">
                      {plan.name}{" "}
                      <span className="num text-faint">
                        {plan.entry_price != null ? `买${formatPrice(plan.entry_price, digits)}` : ""}
                        {plan.stop_loss != null ? ` / 损${formatPrice(plan.stop_loss, digits)}` : ""}
                      </span>
                    </span>
                    <span
                      className={`shrink-0 rounded-xs border px-1 py-0.2 text-2xs font-medium ${
                        trigger?.code === "invalidated"
                          ? "border-danger/60 bg-danger/10 text-danger"
                          : trigger?.code === "ready"
                            ? "border-accent bg-accent-deep/50 text-accent-strong"
                            : trigger?.code === "target_hit"
                              ? "border-[var(--color-up)] text-up"
                              : "border-line text-muted"
                      }`}
                    >
                      {trigger ? trigger.label : plan.status === "entered" ? "已上车" : "待触发"}
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
