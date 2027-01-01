/**
 * 全系统推荐买卖点走势复盘与深度错因归因面板（v4.1）。
 *
 * 同时嵌入：
 * 1. 每日复盘工作台（/review）：与当日盘后复盘同步回放系统推荐买卖点的真实走势与偏差原因；
 * 2. AI 进化中心（/evolution）：作为「买卖点复盘与归因」主视图，衔接反滞后进化时机门控。
 */

import { Fragment, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  RefreshCw,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { api } from "../../lib/api";
import { toast } from "../../stores/toast";
import type { DecisionSignalReplayItem } from "../../types/evolution";
import { MarkdownLite } from "../ui/MarkdownLite";
import { Button, DataState, Panel, Segmented } from "../ui/primitives";

const SOURCE_OPTIONS = [
  { value: "all", label: "全部来源" },
  { value: "intraday_strategy", label: "盘中策略" },
  { value: "trade_advisor_plan", label: "交易作战卡" },
  { value: "trade_advisor_exit", label: "四维卖点" },
  { value: "trend_sides", label: "左右侧" },
  { value: "battle_plan", label: "作战计划" },
  { value: "ai_debate", label: "AI辩论" },
];

const OUTCOME_FILTER_OPTIONS = [
  { value: "all", label: "全部状态" },
  { value: "deviations", label: "仅看偏差单" },
  { value: "wins", label: "盈利/避险" },
  { value: "pending", label: "待走势确认" },
];

const OUTCOME_BADGE: Record<string, string> = {
  win: "border-up/40 text-up",
  saved_drawdown: "border-ok/50 text-ok",
  faded_win: "border-warn/50 text-warn",
  stopped_rebound: "border-warn/50 text-warn",
  loss: "border-down/50 text-down",
  sold_early: "border-warn/50 text-warn",
  flat: "border-line text-muted",
  neutral_exit: "border-line text-muted",
  pending: "border-line text-faint",
};

const VERDICT_TONE_CLS: Record<string, string> = {
  accent: "border-accent/50 bg-accent/5 text-accent",
  ok: "border-ok/40 bg-ok/5 text-ok",
  warn: "border-warn/50 bg-warn/5 text-warn",
  muted: "border-line bg-canvas text-muted",
};

function fmtSigned(v: number | null | undefined, suffix = "%"): string {
  if (v == null || Number.isNaN(v)) return "-";
  return `${v >= 0 ? "+" : ""}${v.toFixed(2)}${suffix}`;
}

function pctTone(v: number | null | undefined): string {
  if (v == null) return "text-faint";
  if (v > 0) return "text-up";
  if (v < 0) return "text-down";
  return "text-muted";
}

export function DecisionReplayPanel({
  tradeDate,
  embeddedInEvolution = false,
}: {
  tradeDate?: string;
  embeddedInEvolution?: boolean;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [scope, setScope] = useState<"rolling" | "single">(tradeDate ? "rolling" : "rolling");
  const [sourceFilter, setSourceFilter] = useState<string>("all");
  const [outcomeFilter, setOutcomeFilter] = useState<string>("all");
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const effectiveDate = scope === "single" && tradeDate ? tradeDate : undefined;

  const replayQuery = useQuery({
    queryKey: ["evolution-decisions-replay", effectiveDate ?? "rolling", sourceFilter],
    queryFn: ({ signal }) =>
      api.listDecisionSignalsReplay(
        {
          trade_date: effectiveDate,
          days: 21,
          source_engine: sourceFilter === "all" ? undefined : sourceFilter,
          limit: 100,
          auto_sync: true,
        },
        { signal }
      ),
    staleTime: 30_000,
  });

  const timingGateQuery = useQuery({
    queryKey: ["evolution-timing-gate-compact"],
    queryFn: ({ signal }) => api.getEvolutionTimingGate(undefined, { signal }),
    enabled: !embeddedInEvolution,
    staleTime: 45_000,
  });

  const syncMut = useMutation({
    mutationFn: () => api.syncDecisionSignalsReplay(45),
    onSuccess: (res) => {
      toast.ok(`决策复盘台账已同步：新增 ${res.synced_new} 条 · 回填走势与归因 ${res.backfilled} 条`);
      void queryClient.invalidateQueries({ queryKey: ["evolution-decisions-replay"] });
      void queryClient.invalidateQueries({ queryKey: ["evolution-timing-gate-compact"] });
      void queryClient.invalidateQueries({ queryKey: ["evolution-overview"] });
    },
    onError: (e: Error) => toast.error(e.message || "同步决策复盘失败"),
  });

  const data = replayQuery.data;
  const gate = timingGateQuery.data;

  const visibleItems: DecisionSignalReplayItem[] = (data?.items ?? []).filter((item) => {
    if (outcomeFilter === "deviations") {
      return ["loss", "faded_win", "stopped_rebound", "sold_early"].includes(item.outcome_status);
    }
    if (outcomeFilter === "wins") {
      return ["win", "saved_drawdown"].includes(item.outcome_status);
    }
    if (outcomeFilter === "pending") {
      return item.outcome_status === "pending";
    }
    return true;
  });

  return (
    <Panel
      title="系统推荐买卖点复盘与深度错因追踪"
      meta={
        data
          ? `汇总盘中策略 / 作战卡 / 四维卖点 / 左右侧 / 作战计划 / AI辩论 · 闭环 ${data.summary.closed_records} 笔 · 更新 ${data.as_of}`
          : "自动记录买卖点触发上下文并回填真实 T+1/T+3/T+5 走势、MFE/MAE 与大盘超额 Alpha"
      }
      actions={
        <div className="flex flex-wrap items-center gap-1.5">
          {tradeDate && (
            <Segmented
              value={scope}
              onChange={(v) => setScope(v as "rolling" | "single")}
              options={[
                { value: "rolling", label: "近21日滚动" },
                { value: "single", label: `仅看 ${tradeDate}` },
              ]}
            />
          )}
          <Button
            size="sm"
            onClick={() => syncMut.mutate()}
            disabled={syncMut.isPending}
            title="从全站策略与 DuckDB 真实日线同步买卖点并重算 7 类深度错因"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${syncMut.isPending ? "animate-spin" : ""}`} />
            {syncMut.isPending ? "回填中…" : "同步回填走势"}
          </Button>
          {!embeddedInEvolution && (
            <Button size="sm" variant="primary" onClick={() => navigate("/evolution")}>
              <Sparkles className="h-3.5 w-3.5" />
              进化时机中枢
              <ArrowRight className="h-3 w-3" />
            </Button>
          )}
        </div>
      }
    >
      <div className="space-y-3 p-3.5 text-xs">
        {/* 复盘页内嵌「进化时机门控」精简结论条：先告知用户本次复盘是否需要进化 */}
        {!embeddedInEvolution && gate && (
          <div
            className={`flex flex-wrap items-center justify-between gap-2 rounded-sm border px-3 py-2 ${
              VERDICT_TONE_CLS[gate.verdict_tone] || VERDICT_TONE_CLS.muted
            }`}
          >
            <div className="flex min-w-0 items-center gap-2">
              {gate.should_evolve ? (
                <Sparkles className="h-4 w-4 shrink-0" />
              ) : gate.verdict === "HOLD_OBSERVE" ? (
                <CheckCircle2 className="h-4 w-4 shrink-0" />
              ) : gate.verdict === "HOLD_COOLDOWN" ? (
                <Clock className="h-4 w-4 shrink-0" />
              ) : (
                <ShieldAlert className="h-4 w-4 shrink-0" />
              )}
              <div className="min-w-0">
                <span className="font-semibold">{gate.verdict_label}</span>
                <span className="mx-1.5 text-faint">·</span>
                <span className="text-fg">{gate.headline}</span>
              </div>
            </div>
            <div className="num flex shrink-0 items-center gap-3 text-2xs text-muted">
              <span>
                进化必要度 <strong className="text-fg-strong">{gate.necessity_score}</strong>/100
              </span>
              <span>
                方案滞后风险{" "}
                <strong
                  className={
                    gate.lag_assessment.lag_risk_level === "high"
                      ? "text-danger"
                      : gate.lag_assessment.lag_risk_level === "medium"
                        ? "text-warn"
                        : "text-ok"
                  }
                >
                  {gate.lag_assessment.lag_risk_score}
                </strong>
                /100
              </span>
            </div>
          </div>
        )}

        <DataState
          loading={replayQuery.isLoading}
          error={replayQuery.error ? (replayQuery.error as Error).message : null}
          empty={!data}
          onRetry={() => void replayQuery.refetch()}
        >
          {data && (
            <>
              {/* 6 格汇总指标 */}
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
                <div className="rounded-xs border border-line bg-canvas px-2.5 py-2">
                  <div className="text-2xs text-faint">闭环 / 待确认</div>
                  <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                    {data.summary.closed_records}
                    <span className="ml-1 text-2xs font-normal text-faint">
                      / {data.summary.pending_records} 待走完
                    </span>
                  </div>
                </div>
                <div className="rounded-xs border border-line bg-canvas px-2.5 py-2">
                  <div className="text-2xs text-faint">综合兑现胜率</div>
                  <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                    {data.summary.win_rate_pct != null ? `${data.summary.win_rate_pct}%` : "-"}
                  </div>
                </div>
                <div className="rounded-xs border border-line bg-canvas px-2.5 py-2">
                  <div className="text-2xs text-faint">T+1 买点均收</div>
                  <div className={`num mt-0.5 text-sm font-semibold ${pctTone(data.summary.avg_t1_ret_pct)}`}>
                    {fmtSigned(data.summary.avg_t1_ret_pct)}
                  </div>
                </div>
                <div className="rounded-xs border border-line bg-canvas px-2.5 py-2">
                  <div className="text-2xs text-faint">同期大盘超额 Alpha</div>
                  <div className={`num mt-0.5 text-sm font-semibold ${pctTone(data.summary.avg_excess_alpha_t1)}`}>
                    {fmtSigned(data.summary.avg_excess_alpha_t1)}
                  </div>
                </div>
                <div className="rounded-xs border border-line bg-canvas px-2.5 py-2">
                  <div className="text-2xs text-faint">洗盘误止损后反包</div>
                  <div className="num mt-0.5 text-sm font-semibold text-warn">
                    {data.summary.washout_stop_count}
                    <span className="ml-1 text-2xs font-normal text-faint">笔</span>
                  </div>
                </div>
                <div className="rounded-xs border border-line bg-canvas px-2.5 py-2">
                  <div className="text-2xs text-faint">冲高回落未兑现</div>
                  <div className="num mt-0.5 text-sm font-semibold text-accent">
                    {data.summary.faded_win_count}
                    <span className="ml-1 text-2xs font-normal text-faint">笔</span>
                  </div>
                </div>
              </div>

              {/* 筛选栏 + 错因分布标签 */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2 overflow-x-auto">
                  <Segmented
                    value={sourceFilter}
                    onChange={setSourceFilter}
                    options={SOURCE_OPTIONS}
                  />
                  <Segmented
                    value={outcomeFilter}
                    onChange={setOutcomeFilter}
                    options={OUTCOME_FILTER_OPTIONS}
                  />
                </div>
                {data.root_cause_counts.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 text-2xs">
                    <span className="text-faint">偏差根因分布：</span>
                    {data.root_cause_counts.slice(0, 4).map((rc) => (
                      <span
                        key={rc.code}
                        className={`rounded border px-1.5 py-0.5 ${
                          rc.is_structural_flaw
                            ? "border-warn/40 text-warn"
                            : "border-line text-muted"
                        }`}
                      >
                        {rc.label} ({rc.count})
                      </span>
                    ))}
                  </div>
                )}
              </div>

              {/* 买卖点决策路径复盘表 */}
              {visibleItems.length === 0 ? (
                <div className="rounded-sm border border-line bg-canvas p-5 text-center text-muted">
                  当前筛选条件下暂无买卖点记录。盘中策略雷达、交易作战卡、四维卖点教练、左右侧决策与盘前作战计划触发后将自动沉淀至此表。
                </div>
              ) : (
                <div className="overflow-x-auto rounded-sm border border-line">
                  <table className="w-full border-collapse text-left text-xs">
                    <thead>
                      <tr className="border-b border-line bg-canvas text-2xs text-faint">
                        <th className="px-2.5 py-2 font-medium">日期 / 决策来源</th>
                        <th className="px-2 py-2 font-medium">标的</th>
                        <th className="px-2 py-2 font-medium">方向 / 价位锚点</th>
                        <th className="px-2 py-2 text-right font-medium">T+1 开 / 收</th>
                        <th className="px-2 py-2 text-right font-medium">T+3 收</th>
                        <th className="px-2 py-2 text-right font-medium">MFE / MAE</th>
                        <th className="px-2 py-2 text-right font-medium">超额 Alpha</th>
                        <th className="px-2 py-2 font-medium">走势结果与深度错因</th>
                        <th className="w-8 px-2 py-2" />
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line">
                      {visibleItems.slice(0, 50).map((it) => {
                        const isExp = expandedId === it.decision_id;
                        const dirBadge =
                          it.direction === "sell"
                            ? { label: "卖点", cls: "border-down/50 text-down" }
                            : it.direction === "t0"
                              ? { label: "做T", cls: "border-accent/50 text-accent" }
                              : { label: "买点", cls: "border-up/50 text-up" };
                        return (
                          <Fragment key={it.decision_id}>
                            <tr
                              onClick={() => setExpandedId(isExp ? null : it.decision_id)}
                              className="cursor-pointer hover:bg-raised/40"
                            >
                              <td className="px-2.5 py-2">
                                <div className="flex items-center gap-1.5">
                                  <span className="num text-2xs text-faint">{it.trade_date}</span>
                                  <span className="tag text-2xs">{it.source_label}</span>
                                </div>
                                <div className="mt-0.5 max-w-[190px] truncate text-2xs text-muted">
                                  {it.strategy_name}
                                </div>
                              </td>
                              <td className="px-2 py-2 whitespace-nowrap">
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    navigate(`/technical/${encodeURIComponent(it.symbol)}`);
                                  }}
                                  className="font-medium text-fg-strong hover:text-accent"
                                >
                                  {it.name}
                                </button>
                                <div className="num text-2xs text-faint">{it.symbol}</div>
                              </td>
                              <td className="px-2 py-2 whitespace-nowrap">
                                <div className="flex items-center gap-1.5">
                                  <span className={`rounded border px-1 py-0.5 text-2xs ${dirBadge.cls}`}>
                                    {dirBadge.label}
                                  </span>
                                  <span className="num font-medium text-fg-strong">
                                    ¥{it.ref_price.toFixed(2)}
                                  </span>
                                </div>
                                <div className="num mt-0.5 text-2xs text-faint">
                                  {it.stop_loss_price ? `损¥${it.stop_loss_price.toFixed(2)}` : "无硬损"}
                                  {it.target_price ? ` · 标¥${it.target_price.toFixed(2)}` : ""}
                                </div>
                              </td>
                              <td className="num whitespace-nowrap px-2 py-2 text-right">
                                <span className={pctTone(it.ret_t1_open)}>
                                  {fmtSigned(it.ret_t1_open)}
                                </span>
                                <span className="mx-1 text-faint">/</span>
                                <span className={`font-semibold ${pctTone(it.ret_t1_close)}`}>
                                  {fmtSigned(it.ret_t1_close)}
                                </span>
                              </td>
                              <td className={`num whitespace-nowrap px-2 py-2 text-right ${pctTone(it.ret_t3_close)}`}>
                                {fmtSigned(it.ret_t3_close)}
                              </td>
                              <td className="num whitespace-nowrap px-2 py-2 text-right">
                                <span className="text-up">{fmtSigned(it.mfe_pct)}</span>
                                <span className="mx-1 text-faint">/</span>
                                <span className="text-down">{fmtSigned(it.mae_pct)}</span>
                              </td>
                              <td className={`num whitespace-nowrap px-2 py-2 text-right font-medium ${pctTone(it.excess_alpha_t1)}`}>
                                {fmtSigned(it.excess_alpha_t1)}
                              </td>
                              <td className="px-2 py-2">
                                <div className="flex flex-wrap items-center gap-1">
                                  <span
                                    className={`inline-block whitespace-nowrap rounded border px-1.5 py-0.5 text-2xs ${
                                      OUTCOME_BADGE[it.outcome_status] || OUTCOME_BADGE.pending
                                    }`}
                                  >
                                    {it.outcome_label}
                                  </span>
                                  {it.root_cause_label && (
                                    <span
                                      className={`inline-block whitespace-nowrap rounded border px-1.5 py-0.5 text-2xs ${
                                        it.is_structural_flaw
                                          ? "border-warn/50 text-warn"
                                          : "border-line text-faint"
                                      }`}
                                    >
                                      {it.root_cause_label}
                                    </span>
                                  )}
                                </div>
                              </td>
                              <td className="px-2 py-2 text-faint">
                                {isExp ? (
                                  <ChevronUp className="h-3.5 w-3.5" />
                                ) : (
                                  <ChevronDown className="h-3.5 w-3.5" />
                                )}
                              </td>
                            </tr>
                            {isExp && (
                              <tr className="bg-canvas/80">
                                <td colSpan={9} className="p-3">
                                  <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                                    <div className="rounded-sm border border-line bg-panel p-2.5">
                                      <div className="mb-1.5 flex items-center justify-between text-2xs">
                                        <span className="font-semibold text-fg-strong">
                                          一、当时为何提示该{dirBadge.label}（触发依据与环境快照）
                                        </span>
                                        <span className="tag">周期：{it.regime_label}</span>
                                      </div>
                                      <ul className="list-disc space-y-1 pl-4 text-2xs text-muted">
                                        {it.reasons.length > 0 ? (
                                          it.reasons.map((r, idx) => <li key={idx}>{r}</li>)
                                        ) : (
                                          <li>{it.verdict_label || it.strategy_name}</li>
                                        )}
                                      </ul>
                                      <div className="num mt-2 flex flex-wrap gap-2 border-t border-line pt-1.5 text-2xs text-faint">
                                        <span>触发时间 {it.triggered_at || "-"}</span>
                                        <span>置信度 {it.confidence_score}</span>
                                        {it.entry_low && it.entry_high && (
                                          <span>
                                            区间 ¥{it.entry_low.toFixed(2)}~¥{it.entry_high.toFixed(2)}
                                          </span>
                                        )}
                                        {it.hit_stop_loss && (
                                          <span className="text-down">· 路径曾触及止损</span>
                                        )}
                                        {it.stop_then_rebound && (
                                          <span className="text-warn">· 触损后 T+3/T+5 反包</span>
                                        )}
                                        {it.hit_target && (
                                          <span className="text-up">· 触及目标位</span>
                                        )}
                                      </div>
                                    </div>

                                    <div className="rounded-sm border border-line bg-panel p-2.5">
                                      <div className="mb-1.5 flex items-center justify-between text-2xs">
                                        <span className="font-semibold text-fg-strong">
                                          二、真实走势偏差与深度因果归因
                                        </span>
                                        {it.root_cause_code && (
                                          <span
                                            className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 ${
                                              it.is_structural_flaw
                                                ? "border-warn/50 text-warn"
                                                : "border-line text-muted"
                                            }`}
                                          >
                                            <AlertTriangle className="h-3 w-3" />
                                            {it.is_structural_flaw ? "内生结构缺陷(可靶向进化)" : "外部/偶发因素(不改规则)"}
                                          </span>
                                        )}
                                      </div>
                                      <div className="text-2xs leading-relaxed text-muted">
                                        <MarkdownLite text={it.postmortem_md} />
                                      </div>
                                      {it.index_ret_t1 != null && (
                                        <div className="num mt-2 flex flex-wrap gap-3 border-t border-line pt-1.5 text-2xs text-faint">
                                          <span>同期指数 T+1：{fmtSigned(it.index_ret_t1)}</span>
                                          <span>同期指数 T+3：{fmtSigned(it.index_ret_t3)}</span>
                                          <span>超额 Alpha T+3：{fmtSigned(it.excess_alpha_t3)}</span>
                                          {it.ret_t5_close != null && (
                                            <span>T+5 收盘：{fmtSigned(it.ret_t5_close)}</span>
                                          )}
                                        </div>
                                      )}
                                    </div>
                                  </div>
                                </td>
                              </tr>
                            )}
                          </Fragment>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </DataState>
      </div>
    </Panel>
  );
}

export default DecisionReplayPanel;
