/**
 * 操作草案审批卡片（ApprovalCard · Fey Atelier 治理工单）：
 * - 同时复用于「任务与审批中心」抽屉与「AI 助手」窄栏对话流；
 * - 展示变更目标、字段旧值 → 新值差异、行内改参输入（两步安全护栏：改参后先更新预览再确认提交）与终态回执；
 * - 保持严格的表单控件无障碍命名与版本冲突防误提机制。
 */

import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Clock,
  RotateCcw,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import { announceApprovalChange, announceJob, ApiError, requestJson, type JobTicket } from "../../lib/apiClient";
import type { CopilotActionCardData } from "../../types/market";
import { Button } from "../ui/Button";

const display = (value: unknown) =>
  value == null
    ? "未设置"
    : value === ""
      ? "空文本"
      : typeof value === "object"
        ? JSON.stringify(value)
        : String(value);

/** 仅在剩余有效期 ≤ 1 小时时展示紧凑倒计时，避免长有效期草案出现冗长天数。 */
function formatExpiryCountdown(expiresEpochSec: number, nowMs: number): string | null {
  const remainingSec = Math.floor(expiresEpochSec - nowMs / 1000);
  if (remainingSec <= 0 || remainingSec > 3600) return null;
  if (remainingSec < 60) return `剩余 ${remainingSec}s`;
  const mins = Math.floor(remainingSec / 60);
  const secs = remainingSec % 60;
  return secs > 0 && mins < 10 ? `剩余 ${mins}m ${secs}s` : `剩余 ${mins} 分钟`;
}

export function ApprovalCard({ initial }: { initial: Pick<CopilotActionCardData, "card_id"> }) {
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [nowMs, setNowMs] = useState(() => Date.now());
  const path = "/api/v1/actions/" + encodeURIComponent(initial.card_id);
  const queryKey = ["action", initial.card_id];
  const { data, isError, isFetching, error: loadError, refetch } = useQuery({
    queryKey,
    queryFn: () => requestJson<CopilotActionCardData>(path),
    retry: false,
  });

  const shouldTickExpiry =
    Boolean(data) &&
    data!.status === "pending" &&
    data!.expires * 1000 > nowMs &&
    data!.expires * 1000 - nowMs <= 3_600_000;

  useEffect(() => {
    if (!shouldTickExpiry) return;
    const timer = window.setInterval(() => setNowMs(Date.now()), 5_000);
    return () => window.clearInterval(timer);
  }, [shouldTickExpiry]);

  if (loadError instanceof ApiError && loadError.status === 404) {
    return <p className="mt-2 text-xs text-muted">此草案已失效或不属于当前会话，请重新生成。</p>;
  }
  if (!data || isError) {
    if (isError) {
      return (
        <div
          role="alert"
          className="mt-2.5 flex items-center gap-2 rounded-[var(--radius-md)] border border-danger/35 border-l-2 border-l-danger bg-panel/80 px-3 py-2.5 text-xs text-danger"
        >
          <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>暂时无法核对草案</span>
          <button type="button" disabled={isFetching} onClick={() => void refetch()}>重试</button>
        </div>
      );
    }
    return (
      <div className="mt-2.5 space-y-2 rounded-[var(--radius-md)] border border-line bg-panel/75 p-3">
        <div className="flex items-center justify-between gap-2">
          <div className="skeleton-block h-3.5 w-36" />
          <div className="skeleton-block h-4 w-12 rounded-full" />
        </div>
        <div className="skeleton-block h-8 w-full" />
        <p className="text-2xs text-faint">正在核对草案…</p>
      </div>
    );
  }

  const card = data;
  const edited = Object.keys(draft).length > 0;
  const expired = card.expires * 1000 <= nowMs;

  const submit = async (decision: "revise" | "reject" | "confirm") => {
    if (busy || !data) return;
    setBusy(true);
    setError("");
    try {
      const changes =
        decision === "revise"
          ? Object.fromEntries(
              Object.entries(draft).map(([key, value]) => {
                const field = card.changes.fields[key];
                if (!field?.editable) throw new Error("预览已变化，请重新核对");
                if (field.kind === "text") {
                  if (!value.trim() && field.allow_blank === false) {
                    throw new Error(field.label + "不能为空");
                  }
                  return [key, value.trim() ? value : ""];
                }
                if (!value.trim()) {
                  if (!field.nullable) throw new Error(field.label + "不能为空");
                  return [key, null];
                }
                if (!Number.isFinite(Number(value))) {
                  throw new Error(field.label + "请输入有效数值");
                }
                return [key, Number(value)];
              })
            )
          : undefined;
      const next = await requestJson<CopilotActionCardData>(path + "/" + decision, {
        method: "POST",
        headers: decision === "confirm" ? { "X-AP-Approval": data.approval ?? "" } : {},
        body: JSON.stringify({ revision: data.revision, changes }),
      });
      client.setQueryData(queryKey, next);
      setDraft({});
      announceApprovalChange();
      const task = next.result?.pending_job ?? next.result;
      if (task?.job_id) announceJob(task as JobTicket);
      if (next.status === "committed") {
        await Promise.all(next.invalidates.map((key) => client.invalidateQueries({ queryKey: [key] })));
      }
    } catch (e) {
      if (e instanceof ApiError && (e.status === 403 || e.status === 409)) {
        // 服务重启或其他窗口改过版本后，重新展示差异，禁止自动重提。
        setDraft({});
        await client.invalidateQueries({ queryKey });
        announceApprovalChange();
      }
      setError((e as Error).message);
      void client.invalidateQueries({ queryKey });
    } finally {
      setBusy(false);
    }
  };

  const queued = card.result?.job_id || card.result?.pending_job?.job_id;
  const pending = card.status === "pending" && !expired;
  const expiryHint = pending ? formatExpiryCountdown(card.expires, nowMs) : null;
  const fieldEntries = Object.entries(card.changes.fields);

  const shellTone = pending
    ? edited
      ? "border-accent/45 border-l-accent bg-panel/90"
      : "border-warn/35 border-l-warn bg-panel/90"
    : card.status === "committed"
      ? "border-ok/30 border-l-ok bg-panel/75"
      : "border-line border-l-line-strong bg-surface/45";

  const headTone = pending
    ? edited
      ? "bg-accent-soft/35"
      : "bg-warn/8"
    : card.status === "committed"
      ? "bg-ok/8"
      : "bg-surface/60";

  const terminalStatusText = isError
    ? "无法验证当前会话的草案"
    : card.status === "committed"
      ? card.result?.pending_job
        ? "已保存，后续任务进度请在任务中心查看"
        : queued
          ? "已提交后台任务，请在任务中心查看结果"
          : "已提交"
      : expired
        ? "已过期"
        : "已拒绝";

  return (
    <div
      className={`mt-2.5 overflow-hidden rounded-[var(--radius-md)] border border-l-2 text-xs shadow-sm transition-colors ${shellTone}`}
    >
      {/* 草案抬头：操作标题、目标对象与有效期 */}
      <div className={`flex items-start justify-between gap-2.5 border-b border-line px-3 py-2.5 ${headTone}`}>
        <div className="flex min-w-0 items-start gap-2">
          <span className="mt-0.5 shrink-0" aria-hidden="true">
            {pending ? (
              <ShieldAlert className={`h-3.5 w-3.5 ${edited ? "text-accent" : "text-warn"}`} />
            ) : card.status === "committed" ? (
              <CheckCircle2 className="h-3.5 w-3.5 text-ok" />
            ) : expired ? (
              <Clock className="h-3.5 w-3.5 text-faint" />
            ) : (
              <XCircle className="h-3.5 w-3.5 text-danger" />
            )}
          </span>
          <div className="min-w-0">
            <strong className="block truncate text-xs font-semibold text-fg-strong">
              {card.title}
            </strong>
            <div className="mt-0.5 truncate text-2xs text-muted" title={card.changes.target}>
              {card.changes.target}
            </div>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {expiryHint && (
            <span className="num inline-flex items-center gap-1 rounded-full border border-line bg-canvas/60 px-2 py-0.5 text-2xs text-muted">
              <Clock className="h-2.5 w-2.5 text-faint" aria-hidden="true" />
              {expiryHint}
            </span>
          )}
          <span className="num rounded-full border border-line bg-surface/80 px-2 py-0.5 text-2xs text-faint">
            版本 {card.revision}
          </span>
        </div>
      </div>

      {/* 字段变更明细与行内改参区 */}
      <div className="divide-y divide-line/65 bg-canvas/45">
        {fieldEntries.map(([key, field]) => {
          const isDirty = key in draft;
          const canEdit = pending && field.editable;
          const isRequired =
            field.kind === "number" ? !field.nullable : field.allow_blank === false;
          return (
            <div
              key={key}
              className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 transition-colors hover:bg-surface/35"
            >
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="flex items-center gap-1.5">
                  <span className="text-xs font-medium text-fg">{field.label}</span>
                  {isDirty && (
                    <span className="rounded-full bg-accent-soft px-1.5 py-px text-2xs font-medium text-accent-strong">
                      已修改
                    </span>
                  )}
                  {!field.editable && pending && (
                    <span className="rounded-full border border-line bg-surface/70 px-1.5 py-px text-2xs text-faint">
                      只读
                    </span>
                  )}
                </div>
                <div className="num flex flex-wrap items-center gap-1 text-2xs break-all">
                  <span className={field.changed ? "text-faint line-through decoration-faint/60" : "text-faint"}>
                    {display(field.before)}
                  </span>
                  <ArrowRight className="h-2.5 w-2.5 shrink-0 text-faint" aria-hidden="true" />
                  <span
                    className={
                      field.changed
                        ? "font-medium text-accent-strong"
                        : "text-muted"
                    }
                  >
                    {field.changed ? display(field.after) : "保留"}
                  </span>
                </div>
              </div>

              {canEdit &&
                (field.choices?.length ? (
                  <select
                    className="select select-sm w-32 shrink-0"
                    aria-label={field.label}
                    disabled={busy}
                    value={draft[key] ?? String(field.after ?? "")}
                    onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
                  >
                    {field.after == null && (
                      <option disabled value="">
                        未设置
                      </option>
                    )}
                    {field.choices.map((option) => (
                      <option key={option} value={option}>
                        {option}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    className={`input input-sm w-28 shrink-0 ${field.kind === "number" ? "num" : ""}`}
                    aria-label={field.label}
                    disabled={busy}
                    value={draft[key] ?? String(field.after ?? "")}
                    placeholder={isRequired ? "必填" : "清除"}
                    onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
                  />
                ))}
            </div>
          );
        })}
      </div>

      {/* 底部操作条或终态回执 */}
      <div className="space-y-2 border-t border-line bg-surface/40 px-3 py-2">
        {pending && !isError ? (
          <>
            {edited && (
              <div className="text-2xs text-accent-strong">
                参数已修改，请先点击「更新预览」核对变更后再确认提交。
              </div>
            )}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <Button
                  size="sm"
                  variant="primary"
                  loading={busy}
                  disabled={busy || isFetching || !data || (!edited && !data.approval)}
                  onClick={() => void submit(edited ? "revise" : "confirm")}
                >
                  {edited ? "更新预览" : "确认提交"}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy || !data}
                  onClick={() => void submit("reject")}
                  className="hover:text-danger"
                >
                  拒绝
                </Button>
              </div>
              {edited && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setDraft({});
                    setError("");
                  }}
                  className="inline-flex items-center gap-1 text-2xs text-faint transition-colors hover:text-fg-strong disabled:opacity-45"
                >
                  <RotateCcw className="h-3 w-3" />
                  还原改动
                </button>
              )}
            </div>
          </>
        ) : (
          <div
            className={`flex items-center gap-1.5 text-2xs font-medium ${
              isError
                ? "text-danger"
                : card.status === "committed"
                  ? "text-ok"
                  : expired
                    ? "text-muted"
                    : "text-danger"
            }`}
          >
            <span>{terminalStatusText}</span>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="flex items-start gap-1.5 rounded-[var(--radius-xs)] border border-danger/35 bg-danger/10 px-2.5 py-1.5 text-2xs text-danger"
          >
            <AlertCircle className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
            <span className="min-w-0 flex-1 break-words">{error}</span>
          </div>
        )}
      </div>
    </div>
  );
}
