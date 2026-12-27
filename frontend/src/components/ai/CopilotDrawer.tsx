/**
 * 全局上下文感知 + 全量数据工具调用 AI 助手右侧停靠栏（非模态挤压布局）：
 * - 实时采集当前页面路由、焦点标的与 React Query 活跃视图参数，自动传给后端 Function Calling 引擎；
 * - 支持多轮对话历史记忆、模型档位切换（主力 / 快速 / 推理）与实时工具调用轨迹折叠卡片；
 * - 左边缘支持拖拽调节宽度（360px–560px，自动持久化）；会话保存于 sessionStorage。
 */

import { Select } from "../ui/FormControls";
import { CheckCircle2, Copy, Cpu, Database, PanelRight, RefreshCw, RotateCcw, Send, Square, X } from "lucide-react";
import { api } from "../../lib/api";
import { useOverlayDismiss } from "../../stores/overlayStack";
import { toast } from "../../stores/toast";
import { MarkdownLite } from "../ui/MarkdownLite";
import { ToolTraceList } from "./CopilotDrawer.state";
import { useCopilotDrawerState } from "./CopilotDrawer.state";

export function CopilotDrawer(
  props: Parameters<typeof useCopilotDrawerState>[0] & { onSwitchToWatchlist?: () => void }
) {
  const { onSwitchToWatchlist, ...stateProps } = props;
  useOverlayDismiss("copilot-drawer", stateProps.open, stateProps.onClose);
  const state = useCopilotDrawerState(stateProps);
  if (!state) return null;
  const { onClose, pageContext, focusSymbol, width, navigate, queryClient, decidingPropId, setDecidingPropId,
    executingCardIds, executeCopilotActionCard, entries, setEntries, input, setInput, tier,
    setTier, streaming, setStreaming, abortRef, activeAssistantIdRef, listRef, textareaRef,
    stickToBottomRef, finalizeRunningTraces, quickQuestions, sendQuestion, startResize,
    hasAnyMessage,
  } = state;

  return (
    <aside
      aria-label="AI 助手"
      style={{ width }}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          onClose();
        }
      }}
      className="fey-glass relative my-2.5 mr-2.5 flex h-[calc(100%-20px)] shrink-0 flex-col overflow-hidden rounded-[var(--radius-panel)]"
    >
      {/* 左侧宽度拖拽热区 */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="拖拽调节 AI 助手宽度"
        onMouseDown={startResize}
        className="absolute inset-y-0 -left-1 z-10 w-2 cursor-col-resize transition-colors hover:bg-accent/40"
      />

      <div className="flex h-11 shrink-0 items-center justify-between gap-2 border-b border-line px-3.5">
        <div className="flex min-w-0 items-center gap-1.5">
          <span className="shrink-0 text-base font-semibold text-fg-strong">AI 助手</span>
          <span className="tag truncate text-2xs text-accent" title={`${pageContext}${focusSymbol ? ` · ${focusSymbol}` : ""}`}>
            {pageContext}
            {focusSymbol ? ` · ${focusSymbol}` : ""}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <Select
            aria-label="模型档位"
            value={tier}
            disabled={streaming}
            onChange={(e) => setTier(e.target.value as "default" | "fast" | "reasoning")}
            className="select select-sm h-6 pr-6 text-2xs text-muted"
            title="选择 AI 助手推理档位"
          >
            <option value="default">主力</option>
            <option value="fast">快速</option>
            <option value="reasoning">推理</option>
          </Select>
          {hasAnyMessage && (
            <button
              type="button"
              disabled={streaming}
              onClick={() => setEntries([])}
              className="inline-flex items-center gap-1 text-xs text-faint transition-colors hover:text-fg-strong disabled:opacity-40"
              title="清空当前对话记录"
            >
              <RotateCcw className="h-3 w-3" />
              清空
            </button>
          )}
          {onSwitchToWatchlist && (
            <button
              type="button"
              onClick={onSwitchToWatchlist}
              className="rounded-xs p-1 text-faint transition-colors hover:bg-raised hover:text-accent"
              aria-label="切换至自选与持仓盯盘窄栏"
              title="切换至自选与持仓盯盘窄栏 (])"
            >
              <PanelRight className="h-3.5 w-3.5" />
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            className="p-0.5 text-faint transition-colors hover:text-fg-strong"
            aria-label="收起 AI 助手 (Ctrl+J)"
            title="收起 AI 助手 (Ctrl+J)"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      <div
        ref={listRef}
        onScroll={(e) => {
          const el = e.currentTarget;
          stickToBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 64;
        }}
        className="flex-1 space-y-3 overflow-y-auto p-3.5"
      >
        {!hasAnyMessage ? (
          <div className="space-y-3 pt-1">
            <div className="rounded-sm border border-line bg-canvas p-2.5 text-xs leading-relaxed text-muted">
              <div className="flex items-center gap-1.5 font-medium text-fg-strong">
                <Database className="h-3.5 w-3.5 text-ok" />
                <span>已接入全站真实数据工具（Function Calling）</span>
              </div>
              <p className="mt-1">
                当前挂载页面「{pageContext}
                {focusSymbol ? ` · ${focusSymbol}` : ""}」。可直接询问任意个股（支持中文名/代码）、完整连板天梯与涨跌停池、竞价异动、主力资金、国家队宽基、四源消息面或当前页面全量数据：
              </p>
            </div>
            <div className="space-y-1.5">
              {quickQuestions.map((q) => (
                <button
                  key={q}
                  type="button"
                  onClick={() => void sendQuestion(q)}
                  className="block w-full rounded-sm border border-line bg-canvas px-3 py-2 text-left text-sm text-fg transition-colors hover:border-line-hover hover:bg-raised"
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
        ) : (
          entries.map((entry, idx) => {
            if (entry.kind === "divider") {
              return (
                <div
                  key={`div-${idx}`}
                  className="flex items-center gap-2 py-1 text-2xs text-faint"
                >
                  <span className="h-px flex-1 bg-line" />
                  <span className="truncate">{entry.label}</span>
                  <span className="h-px flex-1 bg-line" />
                </div>
              );
            }

            const isStreamingHere =
              streaming &&
              entry.role === "assistant" &&
              (activeAssistantIdRef.current
                ? entry.id === activeAssistantIdRef.current
                : idx === entries.length - 1);
            const traces = entry.toolTraces || [];

            return (
              <div
                key={`msg-${idx}`}
                className={`group rounded-sm border px-3 py-2.5 text-base leading-[1.7] ${
                  entry.role === "user"
                    ? "ml-6 border-line-strong bg-raised text-fg-strong"
                    : "border-line bg-canvas text-fg"
                }`}
              >
                {entry.role === "user" ? (
                  <div className="whitespace-pre-wrap">{entry.content}</div>
                ) : (
                  <div>
                    {traces.length > 0 && <ToolTraceList traces={traces} />}
                    <MarkdownLite
                      text={
                        entry.content ||
                        (traces.some((t) => t.status === "running")
                          ? "正在拉取真实数据并汇总分析…"
                          : "思考中…")
                      }
                    />
                    {entry.proposalCards && entry.proposalCards.length > 0 && (
                      <div className="mt-2.5 space-y-2">
                        {entry.proposalCards.map((pc) => (
                          <div
                            key={pc.proposal_id}
                            className="rounded-sm border border-accent/40 bg-panel p-2.5 text-xs"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="inline-flex items-center gap-1 font-semibold text-fg-strong">
                                <Cpu className="h-3.5 w-3.5 text-accent" />
                                {pc.title}
                              </span>
                              <span className="tag text-2xs text-accent">{pc.status}</span>
                            </div>
                            <div className="mt-1 text-2xs text-faint">
                              域：{pc.domain_label} · 周期：{pc.regime_label} · 编号：{pc.proposal_id}
                            </div>
                            {pc.verdict && (
                              <p className="mt-1 text-2xs leading-relaxed text-muted">{pc.verdict}</p>
                            )}
                            {Object.keys(pc.diff || {}).length > 0 && (
                              <div className="num mt-1.5 space-y-0.5 rounded-xs border border-line bg-canvas px-2 py-1 text-2xs">
                                {Object.entries(pc.diff).slice(0, 4).map(([k, v]) => (
                                  <div key={k} className="flex items-center justify-between gap-2">
                                    <span className="truncate text-faint">{k}</span>
                                    <span className="shrink-0 text-fg">
                                      {String(v.before)} → <strong className="text-accent">{String(v.after)}</strong>
                                    </span>
                                  </div>
                                ))}
                              </div>
                            )}
                            <div className="mt-2 flex flex-wrap items-center gap-1.5">
                              {pc.status === "awaiting_approval" && (
                                <>
                                  <button
                                    type="button"
                                    disabled={decidingPropId === pc.proposal_id}
                                    onClick={async () => {
                                      setDecidingPropId(pc.proposal_id);
                                      try {
                                        await api.decideEvolutionProposal(pc.proposal_id, {
                                          decision: "start_shadow",
                                          shadow_days: 5,
                                        });
                                        toast.ok("已启动 5 日 Shadow 双轨影子赛马");
                                        queryClient.invalidateQueries({ queryKey: ["evolution-overview"] });
                                      } catch (err) {
                                        toast.error((err as Error).message || "启动失败");
                                      } finally {
                                        setDecidingPropId(null);
                                      }
                                    }}
                                    className="btn btn-sm"
                                  >
                                    启动影子赛马
                                  </button>
                                  <button
                                    type="button"
                                    disabled={decidingPropId === pc.proposal_id}
                                    onClick={async () => {
                                      setDecidingPropId(pc.proposal_id);
                                      try {
                                        await api.decideEvolutionProposal(pc.proposal_id, {
                                          decision: "approve",
                                        });
                                        toast.ok("提案已批准生效并进入观察期保护");
                                        queryClient.invalidateQueries({ queryKey: ["evolution-overview"] });
                                      } catch (err) {
                                        toast.error((err as Error).message || "批准失败");
                                      } finally {
                                        setDecidingPropId(null);
                                      }
                                    }}
                                    className="btn btn-primary btn-sm"
                                  >
                                    批准生效
                                  </button>
                                </>
                              )}
                              <button
                                type="button"
                                onClick={() => navigate("/evolution")}
                                className="text-2xs text-accent hover:underline"
                              >
                                前往进化中心 →
                              </button>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                    {/* 超短线 Confirm-Before-Write 一键确认执行卡 */}
                    {entry.actionCards && entry.actionCards.length > 0 && (
                      <div className="mt-2.5 space-y-2">
                        {entry.actionCards.map((ac) => {
                          const state = executingCardIds[ac.card_id];
                          return (
                            <div
                              key={ac.card_id}
                              className="rounded-sm border border-ok/40 bg-ok/5 p-2.5 text-xs"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="font-semibold text-fg-strong">{ac.title}</span>
                                {ac.live_price != null && (
                                  <span className="num text-2xs text-accent">
                                    现 ¥{ac.live_price.toFixed(2)}
                                  </span>
                                )}
                              </div>
                              {ac.summary && (
                                <p className="mt-1 text-2xs leading-relaxed text-muted">{ac.summary}</p>
                              )}
                              <div className="num mt-1.5 flex flex-wrap gap-1.5 rounded-xs border border-line bg-canvas px-2 py-1 text-2xs text-muted">
                                {Object.entries(ac.payload || {}).map(([k, v]) => (
                                  <span key={k}>
                                    {k}: <strong className="text-fg-strong">{String(v)}</strong>
                                  </span>
                                ))}
                              </div>
                              <div className="mt-2 flex items-center justify-end gap-2">
                                {state === "done" ? (
                                  <span className="inline-flex items-center gap-1 text-2xs font-medium text-ok">
                                    <CheckCircle2 className="h-3.5 w-3.5" />
                                    已落库生效
                                  </span>
                                ) : (
                                  <button
                                    type="button"
                                    disabled={state === "busy"}
                                    onClick={() => void executeCopilotActionCard(ac)}
                                    className="btn btn-primary btn-sm"
                                  >
                                    {state === "busy" ? "执行中…" : "确认写入生效"}
                                  </button>
                                )}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                    {isStreamingHere && <span className="caret" />}
                    {!isStreamingHere && entry.content && (
                      <div className="mt-2 flex items-center justify-between gap-2 border-t border-line pt-1.5 text-2xs text-faint opacity-75 transition-opacity group-hover:opacity-100">
                        <span className="num truncate">
                          {entry.mode === "quant_fallback"
                            ? "本地真实数据降级"
                            : entry.mode === "prefetch_fallback"
                              ? "智能预取分析"
                              : entry.model || "Function Calling"}
                        </span>
                        <div className="flex shrink-0 items-center gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              navigator.clipboard
                                ?.writeText(entry.content)
                                .then(() => toast.ok("回答已复制到剪贴板", { durationMs: 2000 }))
                                .catch(() => toast.error("复制失败"));
                            }}
                            className="inline-flex items-center gap-1 hover:text-fg-strong"
                          >
                            <Copy className="h-3 w-3" />
                            复制
                          </button>
                          {entry.prompt && !streaming && (
                            <button
                              type="button"
                              onClick={() => void sendQuestion(entry.prompt!)}
                              className="inline-flex items-center gap-1 hover:text-accent"
                            >
                              <RefreshCw className="h-3 w-3" />
                              重新生成
                            </button>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void sendQuestion(input);
        }}
        className="flex items-end gap-2 border-t border-line bg-canvas p-3"
      >
        <textarea
          ref={textareaRef}
          rows={1}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void sendQuestion(input);
            }
          }}
          placeholder="可问任意个股、连板池、消息面或当前页面数据（Enter 发送）…"
          className="input flex-1"
        />
        {streaming ? (
          <button
            type="button"
            onClick={() => {
              abortRef.current?.abort();
              finalizeRunningTraces("已手动停止");
              activeAssistantIdRef.current = null;
              setStreaming(false);
            }}
            className="btn shrink-0"
          >
            <Square className="h-3 w-3 text-danger" />
            停止
          </button>
        ) : (
          <button type="submit" disabled={!input.trim()} className="btn btn-primary shrink-0">
            <Send className="h-3 w-3" />
            发送
          </button>
        )}
      </form>
    </aside>
  );
}
