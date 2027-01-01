/**
 * AEE v5.0 全站跨模块协同自进化总览卡（EvolutionSynergyCard）：
 * 直观呈现 8 大业务子系统（交割单/因子IC/龙虎榜/AI辩论/盘中策略/作战卡/跨市场/资讯降噪）
 * 向自进化闭环供血的实时状态与最新复合进化假设。
 */

import { useQuery } from "@tanstack/react-query";
import { Activity, CheckCircle2, Cpu, Sparkles } from "lucide-react";
import { api } from "../../lib/api";
import { queryKeys } from "../../lib/queryKeys";
import { Panel } from "../ui/primitives";

export function EvolutionSynergyCard({ domainCount, days = 45 }: { domainCount: number; days?: number }) {
  const query = useQuery({
    queryKey: queryKeys.evolutionSynergy(days),
    queryFn: ({ signal }) => api.getEvolutionSynergyReport(days, { signal }),
    staleTime: 60_000,
  });

  const data = query.data;
  if (!data) return null;

  const pf = data.telemetry.portfolio_behavior;
  const ic = data.telemetry.factor_ic;
  const ai = data.telemetry.ai_and_catalyst;

  return (
    <Panel
      title="AEE 全站跨模块协同自进化闭环"
      meta={
        <span className="inline-flex items-center gap-1.5 text-xs text-accent">
          <Cpu className="h-3.5 w-3.5" />
          已联通 {data.connected_modules.length} 大业务模块 · 已注册 {domainCount} 个策略域
        </span>
      }
    >
      <div className="space-y-3 p-3">
        <div className="grid grid-cols-2 gap-2 @[760px]/main:grid-cols-4">
          {data.connected_modules.map((mod) => (
            <div
              key={mod.id}
              className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-line bg-canvas px-2.5 py-2 text-xs"
            >
              <div className="min-w-0">
                <div className="truncate font-medium text-fg-strong">{mod.label}</div>
                <div className="num text-2xs text-faint">
                  {mod.status === "closed_loop" ? "双向闭环演化" : "实时观测归因"}
                  {mod.samples != null ? ` · 样本 ${mod.samples}` : ""}
                  {mod.drift_count != null ? ` · 漂移 ${mod.drift_count}` : ""}
                </div>
              </div>
              <CheckCircle2
                className={`h-3.5 w-3.5 shrink-0 ${
                  mod.status === "closed_loop" ? "text-ok" : "text-info"
                }`}
              />
            </div>
          ))}
        </div>

        <div className="grid grid-cols-1 gap-2.5 text-xs @[860px]/main:grid-cols-3">
          <div className="rounded-[var(--radius-sm)] border border-line bg-canvas p-2.5">
            <div className="font-medium text-fg-strong">真实交割单与作战计划</div>
            <div className="num mt-1 text-muted">
              闭环样本 {pf.sample_count} 笔 · 胜率{" "}
              {pf.win_rate_pct != null ? `${pf.win_rate_pct}%` : "—"} · 均亏 {pf.avg_loss_pct}% · 计划合规{" "}
              {pf.plan_compliance_pct != null ? `${pf.plan_compliance_pct}%` : "—"}
            </div>
          </div>
          <div className="rounded-[var(--radius-sm)] border border-line bg-canvas p-2.5">
            <div className="font-medium text-fg-strong">全市场因子 RankIC 实验室</div>
            <div className="num mt-1 text-muted">
              样本 {ic.sample_pairs} 股 · 动量{" "}
              {ic.factor_ics.momentum_rps != null ? ic.factor_ics.momentum_rps.toFixed(3) : "—"} · 低波{" "}
              {ic.factor_ics.low_volatility != null ? ic.factor_ics.low_volatility.toFixed(3) : "—"}
            </div>
          </div>
          <div className="rounded-[var(--radius-sm)] border border-line bg-canvas p-2.5">
            <div className="font-medium text-fg-strong">AI 双向辩论与告警降噪</div>
            <div className="num mt-1 text-muted">
              看多/回避 T+5：{ai.ai_bull_samples}/{ai.ai_avoid_samples} 份 · S/A催化 {ai.sa_catalyst_count} 条 · 告警噪声率{" "}
              {ai.notify_duplicate_noise_pct}%
            </div>
          </div>
        </div>

        {data.hypotheses.length > 0 && (
          <div className="space-y-1.5 rounded-[var(--radius-sm)] border border-accent/30 bg-accent/5 p-2.5">
            <div className="inline-flex items-center gap-1.5 text-xs font-semibold text-accent">
              <Sparkles className="h-3.5 w-3.5" />
              跨模块联合诊断发现 {data.hypotheses.length} 项待验证复合进化假设（已通过 L0 安全红线）
            </div>
            {data.hypotheses.map((h, i) => (
              <div key={i} className="flex items-start gap-2 text-xs text-fg">
                <Activity className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
                <div>
                  <span className="font-medium text-fg-strong">{h.title}</span>
                  <span className="ml-2 text-muted">{h.rationale}</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </Panel>
  );
}
