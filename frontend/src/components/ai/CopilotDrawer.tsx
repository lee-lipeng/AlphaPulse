/**
 * 全局上下文感知 + 全量数据工具调用 AI 助手右侧停靠栏（Codex 级实时交互工作台）：
 * - 实时采集当前页面路由、焦点标的与 React Query 活跃视图参数，自动传给后端 Function Calling 引擎；
 * - 支持实时思考过程折叠展示、工具调用轨迹、运行中即时停止 / 无缝续写 / 实时插话 / 待发送队列；
 * - 支持多会话本地持久化切换、用户消息编辑重发、Markdown 导出及后台持续运行（收起不中断）；
 * - 左边缘支持拖拽调节宽度（最大宽度限制为页面宽度的 1/3，自动持久化）。
 */

import { portfolioArchiveLabel } from "../../lib/portfolioArchive";
import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  BookmarkCheck,
  CheckCircle2,
  Copy,
  Cpu,
  Database,
  Download,
  FlaskConical,
  History,
  Loader2,
  PanelRight,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Square,
  Trash2,
  X,
  Zap,
} from "lucide-react";
import { api } from "../../lib/api";
import { formatPct, trendClass } from "../../lib/format";
import { useOverlayDismiss } from "../../stores/overlayStack";
import { toast } from "../../stores/toast";
import { Select } from "../ui/FormControls";
import { MarkdownLite } from "../ui/MarkdownLite";
import { CopilotComposer } from "./CopilotDrawer.Composer";
import { ReasoningBlock } from "./CopilotDrawer.ReasoningBlock";
import { ToolTraceList, useCopilotDrawerState } from "./CopilotDrawer.state";

const ACTION_PAYLOAD_LABELS: Record<string, string> = {
  items: "自选标的",
  symbol: "标的",
  name: "名称",
  group_name: "自选分组",
  alert_above: "上破预警",
  alert_below: "下穿预警",
  stop_loss: "止损价",
  target_price: "目标价",
  entry_price: "计划买价",
  shares: "股数",
  avg_cost: "均价",
  theme: "题材",
  thesis: "逻辑",
  note: "备注",
  role: "角色",
  entry_trigger: "入场触发",
  strategy_tag: "策略标签",
  strategy_id: "策略ID",
  trade_date: "交易日",
  direction: "方向",
  entry_pattern: "入场形态",
  market_stage: "情绪阶段",
  mistake_tag: "错题标签",
  pnl_pct: "盈亏(%)",
  reflection: "复盘总结",
  next_plan: "后续计划",
  user_note: "复盘笔记",
  reason: "原因",
  days: "天数",
  add_to_watchlist: "加自选",
  add_to_portfolio: "记持仓",
  record_journal: "记日志",
  branch_keyword: "营业部关键词",
  seat_category: "席位分类",
  seat_label: "席位标签",
  domain: "策略域",
  regime: "市场周期",
  target_version_id: "目标版本",
  gate_mode_override: "闸门模式",
  ignore_vix_discount: "忽略VIX折价",
  unlock_strategies: "解锁策略",
  max_dist_vwap_override: "最大VWAP偏离",
};

function formatActionPayloadEntry(key: string, value: unknown): string {
  if (key === "items" && Array.isArray(value)) {
    return value
      .slice(0, 8)
      .map((it) => {
        if (it && typeof it === "object") {
          const rec = it as Record<string, unknown>;
          return `${rec.name || ""}${rec.symbol ? `(${rec.symbol})` : ""}`.trim();
        }
        return String(it);
      })
      .filter(Boolean)
      .join("、");
  }
  if (typeof value === "boolean") return value ? "是" : "否";
  if (value == null) return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function formatShortTime(ts: number): string {
  const diff = Math.max(0, Date.now() - ts);
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)}分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)}小时前`;
  return new Date(ts).toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit" });
}

export function CopilotDrawer(
  props: Parameters<typeof useCopilotDrawerState>[0] & { onSwitchToWatchlist?: () => void }
) {
  const { onSwitchToWatchlist, ...stateProps } = props;
  useOverlayDismiss("copilot-drawer", stateProps.open, stateProps.onClose);
  const state = useCopilotDrawerState(stateProps);

  const [historyOpen, setHistoryOpen] = useState(false);
  const [editingIdx, setEditingIdx] = useState<number | null>(null);
  const [editingText, setEditingText] = useState("");
  const historyContainerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!historyOpen) return;
    const onPointerDown = (ev: MouseEvent) => {
      const container = historyContainerRef.current;
      if (container && !container.contains(ev.target as Node)) {
        setHistoryOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [historyOpen]);

  const {
    open,
    onClose,
    pageContext,
    focusSymbol,
    width,
    navigate,
    queryClient,
    decidingPropId,
    setDecidingPropId,
    executingCardIds,
    executeCopilotActionCard,
    sessions,
    activeSessionId,
    entries,
    input,
    setInput,
    tier,
    setTier,
    enableTools,
    setEnableTools,
    streaming,
    liveStatusMessage,
    liveElapsedMs,
    pendingSteerCount,
    queue,
    queuePaused,
    activeAssistantIdRef,
    listRef,
    textareaRef,
    stickToBottomRef,
    quickQuestions,
    sendQuestion,
    steerActiveRun,
    enqueueMessage,
    stopGeneration,
    continueMessage,
    regenerateMessage,
    editAndResendUserMessage,
    deleteEntryAt,
    promoteQueueItem,
    editQueueItem,
    removeQueueItem,
    clearQueue,
    resumeQueue,
    createNewSession,
    switchSession,
    deleteSession,
    clearCurrentSession,
    exportCurrentSessionMarkdown,
    minWidth,
    maxWidth,
    isResizing,
    startResize,
    resetWidth,
    handleResizeKeyDown,
    hasAnyMessage,
    lastAssistantMeta,
    lastUserPrompt,
  } = state;

  return (
    <div
      style={{ width }}
      className={`relative my-2.5 mr-2.5 h-[calc(100%-20px)] shrink-0 ${open ? "flex" : "hidden"}`}
    >
      {/* 左侧宽度拖拽热区（最大限制为页面宽度的 1/3） */}
      <div
        role="separator"
        tabIndex={0}
        aria-orientation="vertical"
        aria-label="拖拽调节 AI 助手宽度"
        aria-valuemin={minWidth}
        aria-valuemax={maxWidth}
        aria-valuenow={width}
        title="拖拽调节 AI 助手宽度（最大为页面宽度的 1/3，双击恢复默认）"
        onMouseDown={startResize}
        onDoubleClick={resetWidth}
        onKeyDown={handleResizeKeyDown}
        className="group/resize absolute inset-y-2 -left-1.5 z-20 flex w-3 cursor-col-resize items-center justify-center focus-visible:outline-none"
      >
        <span
          className={`h-full w-[2px] rounded-full transition-colors ${
            isResizing
              ? "bg-accent"
              : "bg-transparent group-hover/resize:bg-accent/65 group-focus-visible/resize:bg-accent/80"
          }`}
        />
      </div>

      <aside
        aria-label="AI 助手"
        aria-hidden={!open}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            if (historyOpen) {
              e.stopPropagation();
              setHistoryOpen(false);
              return;
            }
            if (editingIdx !== null) {
              e.stopPropagation();
              setEditingIdx(null);
              return;
            }
            if (streaming) {
              e.stopPropagation();
              stopGeneration();
              return;
            }
            e.stopPropagation();
            onClose();
          }
        }}
        className="fey-glass relative flex h-full w-full flex-col overflow-hidden rounded-[var(--radius-panel)]"
      >

      {/* 双层紧凑顶栏：主行放标题与窗口操作，副行放档位/数据工具/会话操作，360px 窄宽零拥挤 */}
      <div ref={historyContainerRef} className="relative shrink-0 border-b border-line">
        <div className="flex h-10 items-center justify-between gap-2 px-3">
          <div className="flex min-w-0 flex-1 items-center gap-1.5">
            <span className="shrink-0 whitespace-nowrap text-base font-semibold text-fg-strong">
              AI 助手
            </span>
            <span
              className="tag min-w-0 truncate text-2xs text-accent"
              title={`${pageContext}${focusSymbol ? ` · ${focusSymbol}` : ""}`}
            >
              {pageContext}
              {focusSymbol ? ` · ${focusSymbol}` : ""}
            </span>
          </div>

          <div className="flex shrink-0 items-center gap-1">
            <button
              type="button"
              onClick={() => setHistoryOpen((v) => !v)}
              aria-expanded={historyOpen}
              className={`rounded-xs p-1 transition-colors ${
                historyOpen
                  ? "bg-accent-soft text-accent"
                  : "text-faint hover:bg-raised hover:text-fg-strong"
              }`}
              aria-label="历史会话"
              title={`历史会话 (${sessions.length})`}
            >
              <History className="h-3.5 w-3.5" />
            </button>

            <button
              type="button"
              onClick={() => {
                setHistoryOpen(false);
                createNewSession();
              }}
              className="rounded-xs p-1 text-faint transition-colors hover:bg-raised hover:text-fg-strong"
              aria-label="新建对话"
              title="新建对话"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>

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
              className="rounded-xs p-1 text-faint transition-colors hover:bg-raised hover:text-fg-strong"
              aria-label="收起 AI 助手 (Ctrl+J)"
              title="收起 AI 助手（后台继续运行，Ctrl+J）"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex h-8 items-center justify-between gap-2 border-t border-line/60 bg-surface/35 px-3">
          <div className="flex shrink-0 items-center gap-1.5">
            <Select
              aria-label="模型档位"
              value={tier}
              disabled={streaming}
              onChange={(e) => setTier(e.target.value as "default" | "fast" | "reasoning")}
              className="select select-sm h-6 pr-5 text-2xs text-muted"
              title="选择 AI 助手推理档位"
            >
              <option value="default">主力</option>
              <option value="fast">快速</option>
              <option value="reasoning">推理</option>
            </Select>

            <button
              type="button"
              disabled={streaming}
              aria-pressed={enableTools}
              onClick={() => setEnableTools((v) => !v)}
              className={`inline-flex h-6 shrink-0 items-center gap-1 whitespace-nowrap rounded-xs border px-2 text-2xs transition-colors disabled:opacity-45 ${
                enableTools
                  ? "border-ok/35 bg-ok/10 text-ok"
                  : "border-line bg-surface text-faint hover:text-fg"
              }`}
              title={
                enableTools
                  ? "已启用全站真实数据工具（Function Calling），点击可切换为纯对话模式"
                  : "当前为纯对话模式，点击启用实时数据工具"
              }
            >
              <Database className="h-3 w-3 shrink-0" />
              <span>数据工具</span>
            </button>
          </div>

          {hasAnyMessage && (
            <div className="flex shrink-0 items-center gap-1.5">
              <button
                type="button"
                onClick={exportCurrentSessionMarkdown}
                className="inline-flex h-6 shrink-0 items-center gap-1 whitespace-nowrap rounded-xs px-1.5 text-2xs text-faint transition-colors hover:bg-raised hover:text-fg-strong"
                aria-label="导出对话为 Markdown"
                title="导出对话为 Markdown"
              >
                <Download className="h-3 w-3 shrink-0" />
                <span>导出</span>
              </button>
              <button
                type="button"
                onClick={clearCurrentSession}
                className="inline-flex h-6 shrink-0 items-center gap-1 whitespace-nowrap rounded-xs px-1.5 text-2xs text-faint transition-colors hover:bg-raised hover:text-danger"
                aria-label="清空当前对话"
                title="清空当前对话记录"
              >
                <RotateCcw className="h-3 w-3 shrink-0" />
                <span>清空</span>
              </button>
            </div>
          )}
        </div>

        {/* 历史多会话切换浮层 */}
        {historyOpen && (
          <div className="overlay-surface absolute top-10 right-2 left-2 z-30 max-h-72 overflow-y-auto p-2 text-xs">
            <div className="mb-1.5 flex items-center justify-between border-b border-line pb-1.5">
              <span className="font-semibold text-fg-strong">会话历史（本地保存）</span>
              <button
                type="button"
                onClick={() => {
                  setHistoryOpen(false);
                  createNewSession();
                }}
                className="inline-flex items-center gap-1 text-2xs font-medium text-accent hover:underline"
              >
                <Plus className="h-3 w-3" />
                新建对话
              </button>
            </div>
            <div className="space-y-1">
              {sessions.map((sess) => {
                const isActive = sess.id === activeSessionId;
                const msgCount = sess.entries.filter((e) => e.kind === "message").length;
                return (
                  <div
                    key={sess.id}
                    className={`flex items-center justify-between gap-2 rounded-xs border px-2 py-1.5 transition-colors ${
                      isActive
                        ? "border-accent/50 bg-accent-soft/60 text-fg-strong"
                        : "border-transparent bg-canvas/70 text-fg hover:border-line hover:bg-raised"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => {
                        switchSession(sess.id);
                        setHistoryOpen(false);
                      }}
                      className="min-w-0 flex-1 text-left"
                    >
                      <div className="truncate font-medium">{sess.title || "新对话"}</div>
                      <div className="mt-0.5 flex items-center gap-2 text-2xs text-faint">
                        <span>{sess.pageContext}</span>
                        <span>{msgCount} 条消息</span>
                        <span>{formatShortTime(sess.updatedAt)}</span>
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={() => deleteSession(sess.id)}
                      className="shrink-0 rounded-xs p-1 text-faint transition-colors hover:bg-raised hover:text-danger"
                      title="删除会话"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* 主消息区 */}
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
                {focusSymbol ? ` · ${focusSymbol}` : ""}」。运行中支持随时<strong>停止</strong>、
                <strong>无缝续写</strong>、<strong>实时插话引导</strong>与<strong>多任务排队</strong>，收起抽屉后台持续运行：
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

            if (entry.role === "user") {
              const isEditing = editingIdx === idx;
              return (
                <div
                  key={entry.id || `usr-${idx}`}
                  className="group ml-6 rounded-sm border border-line-strong bg-raised px-3 py-2 text-base leading-[1.65] text-fg-strong"
                >
                  {isEditing ? (
                    <div className="space-y-2">
                      <textarea
                        rows={3}
                        autoFocus
                        value={editingText}
                        onChange={(e) => setEditingText(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                            e.preventDefault();
                            const nextText = editingText.trim();
                            setEditingIdx(null);
                            if (nextText) void editAndResendUserMessage(idx, nextText);
                          }
                        }}
                        className="input w-full text-sm"
                      />
                      <div className="flex items-center justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={() => setEditingIdx(null)}
                          className="btn btn-sm h-6 px-2 text-2xs"
                        >
                          取消
                        </button>
                        <button
                          type="button"
                          disabled={!editingText.trim() || streaming}
                          onClick={() => {
                            const nextText = editingText.trim();
                            setEditingIdx(null);
                            if (nextText) void editAndResendUserMessage(idx, nextText);
                          }}
                          className="btn btn-primary btn-sm h-6 px-2 text-2xs"
                        >
                          保存并重发
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <div className="whitespace-pre-wrap">{entry.content}</div>
                      <div className="mt-1 flex items-center justify-end gap-2 text-2xs text-faint opacity-0 transition-opacity group-hover:opacity-100">
                        <button
                          type="button"
                          onClick={() => {
                            navigator.clipboard
                              ?.writeText(entry.content)
                              .then(() => toast.ok("已复制提问", { durationMs: 1800 }))
                              .catch(() => toast.error("复制失败"));
                          }}
                          className="inline-flex items-center gap-0.5 hover:text-fg-strong"
                        >
                          <Copy className="h-2.5 w-2.5" />
                          复制
                        </button>
                        {!streaming && (
                          <>
                            <button
                              type="button"
                              onClick={() => {
                                setEditingIdx(idx);
                                setEditingText(entry.content);
                              }}
                              className="inline-flex items-center gap-0.5 hover:text-accent"
                            >
                              <Pencil className="h-2.5 w-2.5" />
                              编辑重发
                            </button>
                            <button
                              type="button"
                              onClick={() => deleteEntryAt(idx)}
                              className="inline-flex items-center gap-0.5 hover:text-danger"
                            >
                              <Trash2 className="h-2.5 w-2.5" />
                              删除
                            </button>
                          </>
                        )}
                      </div>
                    </>
                  )}
                </div>
              );
            }

            const isStreamingHere =
              streaming &&
              (activeAssistantIdRef.current
                ? entry.id === activeAssistantIdRef.current
                : idx === entries.length - 1);
            const traces = entry.toolTraces || [];
            const steers = entry.steers || [];
            const hasContent = Boolean(entry.content.trim());
            const isStopped = entry.status === "stopped";
            const isError = entry.status === "error";
            const isTruncated = entry.finishReason === "length";
            const needsRecovery = !isStreamingHere && (isStopped || isError || isTruncated || !hasContent);
            const okToolCount = traces.filter((t) => t.status === "done").length;

            return (
              <div
                key={entry.id || `asst-${idx}`}
                className="group rounded-sm border border-line bg-canvas px-3 py-2.5 text-base leading-[1.7] text-fg"
              >
                {traces.length > 0 && <ToolTraceList traces={traces} />}

                {entry.reasoning && (
                  <ReasoningBlock
                    reasoning={entry.reasoning}
                    isThinking={isStreamingHere}
                    hasContent={hasContent}
                  />
                )}

                {/* 本轮实时插话记录标签 */}
                {steers.length > 0 && (
                  <div className="mb-2 space-y-1">
                    {steers.map((st) => (
                      <div
                        key={st.id}
                        className="flex items-center justify-between gap-2 rounded-xs border border-accent/30 bg-accent-soft/45 px-2 py-1 text-2xs"
                      >
                        <span className="inline-flex min-w-0 items-center gap-1 text-fg">
                          <Zap className="h-3 w-3 shrink-0 text-accent" />
                          <span className="truncate" title={st.message}>
                            实时指令：{st.message}
                          </span>
                        </span>
                        <span
                          className={`shrink-0 text-2xs ${
                            st.status === "applied" ? "text-ok" : "text-accent"
                          }`}
                        >
                          {st.status === "applied" ? "已注入" : "待生效"}
                        </span>
                      </div>
                    ))}
                  </div>
                )}

                {/* 正文或精准状态反馈（彻底杜绝结束后仍显示“思考中…”的假卡死） */}
                {hasContent ? (
                  <div>
                    <MarkdownLite text={entry.content} />
                    {isStreamingHere && <span className="caret" />}
                  </div>
                ) : isStreamingHere ? (
                  <div className="flex items-center gap-2 py-1 text-sm text-muted">
                    <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
                    <span>
                      {entry.statusMessage ||
                        (traces.some((t) => t.status === "running")
                          ? "正在拉取真实数据并汇总分析…"
                          : "深度思考中…")}
                    </span>
                  </div>
                ) : (
                  <div
                    className={`flex items-center gap-2 rounded-xs border px-2.5 py-2 text-xs ${
                      isError
                        ? "border-danger/35 bg-danger/8 text-danger"
                        : "border-warn/35 bg-warn/8 text-warn"
                    }`}
                  >
                    {isError ? (
                      <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                    ) : (
                      <Square className="h-3 w-3 shrink-0" />
                    )}
                    <span className="min-w-0 flex-1">
                      {isError
                        ? `请求中断：${entry.errorMessage || "请检查模型网关连接"}`
                        : isStopped
                          ? okToolCount > 0
                            ? `已停止生成（已保留 ${okToolCount} 项真实数据，点击下方「继续」可直接整合结论）`
                            : "已停止生成，可点击下方「继续」或「重试」"
                          : "模型本次未返回正文内容，可点击下方「继续」或「重试」"}
                    </span>
                  </div>
                )}

                {/* 部分输出后中断/停止/截断的明确提示条 */}
                {hasContent && !isStreamingHere && (isError || isStopped || isTruncated) && (
                  <div
                    className={`mt-2 flex items-center gap-1.5 rounded-xs border px-2 py-1 text-2xs ${
                      isError
                        ? "border-danger/35 bg-danger/8 text-danger"
                        : "border-warn/35 bg-warn/8 text-warn"
                    }`}
                  >
                    {isError ? (
                      <AlertCircle className="h-3 w-3 shrink-0" />
                    ) : (
                      <Square className="h-2.5 w-2.5 shrink-0" />
                    )}
                    <span className="truncate">
                      {isError
                        ? `连接中断：${entry.errorMessage || "内容未完整生成"}`
                        : isTruncated
                          ? "已触及单次输出长度上限，可点击「继续」无缝续写"
                          : "已手动停止生成，可点击「继续」从断点接着写"}
                    </span>
                  </div>
                )}

                {/* 策略演化提案交互卡 */}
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
                            {Object.entries(pc.diff)
                              .slice(0, 4)
                              .map(([k, v]) => (
                                <div key={k} className="flex items-center justify-between gap-2">
                                  <span className="truncate text-faint">{k}</span>
                                  <span className="shrink-0 text-fg">
                                    {String(v.before)} →{" "}
                                    <strong className="text-accent">{String(v.after)}</strong>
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
                                    queryClient.invalidateQueries({
                                      queryKey: ["evolution-overview"],
                                    });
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
                                    queryClient.invalidateQueries({
                                      queryKey: ["evolution-overview"],
                                    });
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

                {/* AI 助手自动保存至「我的自定义策略库」的交互卡片 */}
                {entry.savedStrategies && entry.savedStrategies.length > 0 && (
                  <div className="mt-2.5 space-y-2">
                    {entry.savedStrategies.map((st) => {
                      const bt = st.backtest_summary;
                      const archiveLabel = bt && portfolioArchiveLabel(bt);
                      return (
                        <div
                          key={st.strategy_id}
                          className="rounded-sm border border-ok/45 border-l-2 border-l-ok bg-ok/6 p-2.5 text-xs"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-1.5">
                            <span className="inline-flex items-center gap-1 font-semibold text-fg-strong">
                              <BookmarkCheck className="h-3.5 w-3.5 text-ok" />
                              {st.name}
                            </span>
                            <div className="flex items-center gap-1">
                              <span className="inline-flex items-center gap-0.5 rounded-xs border border-accent/45 bg-accent-soft px-1.5 py-0.5 text-2xs font-medium text-accent">
                                <Sparkles className="h-2.5 w-2.5" />
                                {st.origin_label || "AI 助手生成"}
                              </span>
                              <span className="rounded-xs border border-ok/40 bg-ok/12 px-1.5 py-0.5 text-2xs font-medium text-ok">
                                我的自定义策略库
                              </span>
                            </div>
                          </div>
                          {st.description && (
                            <p className="mt-1 text-2xs leading-relaxed text-muted">
                              {st.description}
                            </p>
                          )}
                          {st.readable_rules && (
                            <div className="num mt-1.5 rounded-xs border border-line bg-canvas px-2 py-1 text-2xs text-fg">
                              规则：{st.readable_rules}
                            </div>
                          )}
                          {bt && bt.total_return_pct != null && (
                            <div className="num mt-1.5 flex flex-wrap items-center gap-2.5 rounded-xs border border-line bg-canvas px-2 py-1 text-2xs">
                              {archiveLabel && <span className="basis-full text-fg">{archiveLabel}</span>}
                              <span className={`font-semibold ${trendClass(bt.total_return_pct)}`}>
                                回测收益 {formatPct(bt.total_return_pct)}
                              </span>
                              {bt.max_drawdown_pct != null && (
                                <span className="text-danger">
                                  最大回撤 {bt.max_drawdown_pct.toFixed(2)}%
                                </span>
                              )}
                              {bt.win_rate_pct != null && (
                                <span className="text-fg">
                                  胜率 {bt.win_rate_pct.toFixed(1)}%
                                </span>
                              )}
                              {bt.sharpe_ratio != null && (
                                <span className="text-accent">
                                  夏普 {bt.sharpe_ratio.toFixed(2)}
                                </span>
                              )}
                            </div>
                          )}
                          <div className="mt-2 flex flex-wrap items-center justify-end gap-1.5">
                            <button
                              type="button"
                              onClick={async () => {
                                try {
                                  const res = await api.createDynamicWatchlistGroup({
                                    strategy_id: st.strategy_id,
                                    name: st.name,
                                    universe_scope: "core",
                                  });
                                  void queryClient.invalidateQueries({
                                    queryKey: ["dynamic-watchlist-groups"],
                                  });
                                  toast.ok(
                                    `已添加到自选动态分组「${res.group.name}」(${res.group.last_matched_count}只)`
                                  );
                                  navigate(`/?watch_group=${encodeURIComponent(res.group.group_id)}`);
                                } catch (err) {
                                  toast.error((err as Error).message || "订阅动态自选失败");
                                }
                              }}
                              className="btn btn-sm"
                              title="将此策略加入首页「自选观察」动态分组并实时刷新命中个股"
                            >
                              <Zap className="h-3 w-3 text-info" />
                              加入动态自选
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                navigate(
                                  `/screener?strategy_id=${encodeURIComponent(st.strategy_id)}&tab=dsl`
                                )
                              }
                              className="btn btn-sm"
                            >
                              <Play className="h-3 w-3" />
                              前往选股扫描
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                navigate(
                                  `/screener?strategy_id=${encodeURIComponent(st.strategy_id)}&tab=backtest`
                                )
                              }
                              className="btn btn-primary btn-sm"
                            >
                              <FlaskConical className="h-3 w-3" />
                              前往回测实验室
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}

                {/* AI 助手订阅「策略动态自选分组」交互卡片 */}
                {entry.savedDynamicGroups && entry.savedDynamicGroups.length > 0 && (
                  <div className="mt-2.5 space-y-2">
                    {entry.savedDynamicGroups.map((dg) => (
                      <div
                        key={dg.group_id}
                        className="rounded-sm border border-info/45 border-l-2 border-l-info bg-info/8 p-2.5 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-1.5">
                          <span className="inline-flex items-center gap-1 font-semibold text-fg-strong">
                            <Zap className="h-3.5 w-3.5 text-info" />
                            {dg.name}
                          </span>
                          <span className="rounded-xs border border-info/40 bg-info/12 px-1.5 py-0.5 text-2xs font-medium text-info">
                            动态自选分组 · {dg.last_matched_count} 只
                          </span>
                        </div>
                        <div className="mt-1 text-2xs text-muted">
                          绑定策略：{dg.strategy_name} · 股票池：{dg.universe_scope_label}
                        </div>
                        {dg.top_items && dg.top_items.length > 0 && (
                          <div className="num mt-1.5 flex flex-wrap gap-1.5 rounded-xs border border-line bg-canvas px-2 py-1 text-2xs">
                            {dg.top_items.map((it) => (
                              <span key={it.symbol} className="text-fg">
                                {it.name}
                                {it.pct_chg != null && (
                                  <span className={`ml-0.5 ${trendClass(it.pct_chg)}`}>
                                    {formatPct(it.pct_chg)}
                                  </span>
                                )}
                              </span>
                            ))}
                          </div>
                        )}
                        <div className="mt-2 flex items-center justify-end gap-1.5">
                          <button
                            type="button"
                            onClick={() =>
                              navigate(`/?watch_group=${encodeURIComponent(dg.group_id)}`)
                            }
                            className="btn btn-primary btn-sm"
                          >
                            <Zap className="h-3 w-3" />
                            前往自选动态分组查看
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {/* Confirm-Before-Write 一键确认执行卡（覆盖自选/持仓/交易计划/日志/复盘/盘中覆写/策略删除） */}
                {entry.actionCards && entry.actionCards.length > 0 && (
                  <div className="mt-2.5 space-y-2">
                    {entry.actionCards.map((ac) => {
                      const execState = executingCardIds[ac.card_id];
                      const isDestructive = ac.action_type === "delete_custom_strategy";
                      return (
                        <div
                          key={ac.card_id}
                          className={`rounded-sm border p-2.5 text-xs ${
                            isDestructive
                              ? "border-danger/45 bg-danger/6"
                              : "border-ok/40 bg-ok/5"
                          }`}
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
                          <div className="num mt-1.5 flex flex-wrap gap-x-2.5 gap-y-1 rounded-xs border border-line bg-canvas px-2 py-1 text-2xs text-muted">
                            {Object.entries(ac.payload || {}).map(([k, v]) => (
                              <span key={k} className="max-w-full break-all">
                                {ACTION_PAYLOAD_LABELS[k] || k}：
                                <strong className="text-fg-strong">
                                  {formatActionPayloadEntry(k, v)}
                                </strong>
                              </span>
                            ))}
                          </div>
                          <div className="mt-2 flex items-center justify-end gap-2">
                            {execState === "done" ? (
                              <span className="inline-flex items-center gap-1 text-2xs font-medium text-ok">
                                <CheckCircle2 className="h-3.5 w-3.5" />
                                {isDestructive ? "已确认删除" : "已落库生效"}
                              </span>
                            ) : (
                              <button
                                type="button"
                                disabled={execState === "busy"}
                                onClick={() => void executeCopilotActionCard(ac)}
                                className={`btn btn-sm ${isDestructive ? "border-danger/50 text-danger hover:bg-danger/15" : "btn-primary"}`}
                              >
                                {execState === "busy"
                                  ? "执行中…"
                                  : isDestructive
                                    ? "确认删除"
                                    : "确认写入生效"}
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}

                {/* 助手消息底部工具栏（无论正文是否为空，只要非流式即提供完整恢复与操作） */}
                {!isStreamingHere && (
                  <div
                    className={`mt-2 flex items-center justify-between gap-2 border-t border-line pt-1.5 text-2xs text-faint transition-opacity ${
                      needsRecovery ? "opacity-100" : "opacity-75 group-hover:opacity-100"
                    }`}
                  >
                    <span className="num truncate">
                      {entry.mode === "quant_fallback"
                        ? "本地真实数据降级"
                        : entry.mode === "prefetch_fallback"
                          ? "智能预取分析"
                          : entry.model || "Function Calling"}
                      {entry.elapsedMs ? ` · ${(entry.elapsedMs / 1000).toFixed(1)}s` : ""}
                    </span>
                    <div className="flex shrink-0 items-center gap-2">
                      {entry.id && !streaming && (
                        <button
                          type="button"
                          onClick={() => void continueMessage(entry.id!)}
                          className={`inline-flex items-center gap-1 ${
                            needsRecovery
                              ? "font-medium text-accent hover:underline"
                              : "hover:text-accent"
                          }`}
                          title={needsRecovery ? "紧接断点无缝续写" : "基于当前内容继续深挖补充"}
                        >
                          <Play className="h-3 w-3" />
                          {needsRecovery ? "继续" : "续写"}
                        </button>
                      )}
                      {hasContent && (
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
                      )}
                      {entry.id && !streaming && (
                        <button
                          type="button"
                          onClick={() => void regenerateMessage(entry.id!)}
                          className="inline-flex items-center gap-1 hover:text-accent"
                          title="重新生成此回复"
                        >
                          <RefreshCw className="h-3 w-3" />
                          重试
                        </button>
                      )}
                      {!streaming && (
                        <button
                          type="button"
                          onClick={() => deleteEntryAt(idx)}
                          className="inline-flex items-center gap-1 hover:text-danger"
                          title="删除此条回复"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      )}
                    </div>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* Codex 级底部实时控制与输入台 */}
      <CopilotComposer
        input={input}
        setInput={setInput}
        textareaRef={textareaRef}
        streaming={streaming}
        liveStatusMessage={liveStatusMessage}
        liveElapsedMs={liveElapsedMs}
        pendingSteerCount={pendingSteerCount}
        queue={queue}
        queuePaused={queuePaused}
        canContinueLast={lastAssistantMeta.canContinue}
        lastStoppedReasonLabel={lastAssistantMeta.label}
        lastUserPrompt={lastUserPrompt}
        onSend={(text) => void sendQuestion(text)}
        onSteer={(text) => void steerActiveRun(text)}
        onEnqueue={enqueueMessage}
        onStop={() => stopGeneration()}
        onContinueLast={() => {
          if (lastAssistantMeta.id) void continueMessage(lastAssistantMeta.id);
        }}
        onRegenerateLast={() => {
          if (lastAssistantMeta.id) void regenerateMessage(lastAssistantMeta.id);
        }}
        onPromoteQueueItem={promoteQueueItem}
        onEditQueueItem={editQueueItem}
        onRemoveQueueItem={removeQueueItem}
        onClearQueue={clearQueue}
        onResumeQueue={resumeQueue}
      />
      </aside>
    </div>
  );
}
