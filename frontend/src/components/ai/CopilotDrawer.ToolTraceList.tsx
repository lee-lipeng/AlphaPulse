import { useState } from "react";
import { AlertCircle, CheckCircle2, ChevronDown, ChevronRight, Database, Loader2, Square } from "lucide-react";
import type { CopilotToolTrace } from "../../types/market";

export function ToolTraceList({ traces }: { traces: CopilotToolTrace[] }) {
  const [expanded, setExpanded] = useState(false);
  if (!traces.length) return null;

  const runningCount = traces.filter((t) => t.status === "running").length;
  const okCount = traces.filter((t) => t.status === "done").length;
  const errCount = traces.filter((t) => t.status === "error").length;
  const stoppedCount = traces.filter((t) => t.status === "stopped").length;

  return (
    <div className="mb-2 rounded-sm border border-line bg-panel/70 text-xs">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left transition-colors hover:bg-raised/60"
      >
        <div className="flex min-w-0 items-center gap-1.5">
          {runningCount > 0 ? (
            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
          ) : errCount > 0 && okCount === 0 ? (
            <AlertCircle className="h-3.5 w-3.5 shrink-0 text-danger" />
          ) : (
            <Database className="h-3.5 w-3.5 shrink-0 text-ok" />
          )}
          <span className="truncate font-medium text-fg-strong">
            {runningCount > 0
              ? `正在实时调取 ${traces.length} 项数据工具…`
              : `已调取 ${okCount} 项真实数据${errCount > 0 ? `（${errCount} 项失败）` : ""}${stoppedCount > 0 ? `（${stoppedCount} 项已停止）` : ""}`}
          </span>
        </div>
        <span className="inline-flex shrink-0 items-center gap-1 text-2xs text-faint">
          {expanded ? "收起" : "详情"}
          {expanded ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
        </span>
      </button>

      {/* 未展开时展示紧凑的工具摘要条，确保用户一眼看到真实数据来源 */}
      {!expanded && (
        <div className="flex flex-wrap gap-1 border-t border-line/70 px-2.5 py-1.5">
          {traces.map((tr) => (
            <span
              key={tr.call_id}
              title={tr.summary || tr.error || tr.tool}
              className={`inline-flex max-w-full items-center gap-1 rounded-xs border px-1.5 py-0.5 text-2xs ${
                tr.status === "running"
                  ? "border-accent/40 bg-accent/10 text-accent"
                  : tr.status === "stopped"
                    ? "border-warn/35 bg-warn/10 text-warn"
                    : tr.status === "error"
                      ? "border-danger/40 bg-danger/10 text-danger"
                      : "border-line bg-canvas text-muted"
              }`}
            >
              {tr.status === "running" ? (
                <Loader2 className="h-2.5 w-2.5 shrink-0 animate-spin" />
              ) : tr.status === "stopped" ? (
                <Square className="h-2.5 w-2.5 shrink-0" />
              ) : tr.status === "error" ? (
                <AlertCircle className="h-2.5 w-2.5 shrink-0" />
              ) : (
                <CheckCircle2 className="h-2.5 w-2.5 shrink-0 text-ok" />
              )}
              <span className="truncate">{tr.label}</span>
              {tr.duration_ms != null && tr.status !== "running" && (
                <span className="num text-faint">
                  {tr.duration_ms < 1 ? "<1ms" : `${tr.duration_ms}ms`}
                </span>
              )}
            </span>
          ))}
        </div>
      )}

      {expanded && (
        <div className="divide-y divide-line/70 border-t border-line/70">
          {traces.map((tr) => {
            const hasArgs = tr.arguments && Object.keys(tr.arguments).length > 0;
            return (
              <div key={tr.call_id} className="space-y-0.5 px-2.5 py-1.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    {tr.status === "running" ? (
                      <Loader2 className="h-3 w-3 shrink-0 animate-spin text-accent" />
                    ) : tr.status === "stopped" ? (
                      <Square className="h-3 w-3 shrink-0 text-warn" />
                    ) : tr.status === "error" ? (
                      <AlertCircle className="h-3 w-3 shrink-0 text-danger" />
                    ) : (
                      <CheckCircle2 className="h-3 w-3 shrink-0 text-ok" />
                    )}
                    <span className="font-medium text-fg-strong">{tr.label}</span>
                    <span className="num truncate text-2xs text-faint">{tr.tool}</span>
                  </div>
                  {tr.duration_ms != null && tr.status !== "running" && (
                    <span className="num shrink-0 text-2xs text-faint">
                      {tr.duration_ms < 1 ? "<1ms" : `${tr.duration_ms}ms`}
                    </span>
                  )}
                </div>
                {hasArgs && (
                  <div className="num truncate text-2xs text-faint">
                    参数：{JSON.stringify(tr.arguments)}
                  </div>
                )}
                {tr.summary && <div className="text-2xs text-muted">{tr.summary}</div>}
                {tr.error && (
                  <div className={`text-2xs ${tr.status === "stopped" ? "text-warn" : "text-danger"}`}>
                    {tr.error}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
