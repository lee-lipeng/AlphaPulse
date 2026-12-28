import type { KeyboardEvent, RefObject } from "react";
import {
  CornerDownLeft,
  ListPlus,
  Pencil,
  Play,
  RefreshCw,
  Send,
  Square,
  Trash2,
  X,
  Zap,
} from "lucide-react";
import type { CopilotQueuedMessage } from "../../types/market";

interface Props {
  input: string;
  setInput: (val: string) => void;
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  streaming: boolean;
  liveStatusMessage: string;
  liveElapsedMs: number;
  pendingSteerCount: number;
  queue: CopilotQueuedMessage[];
  queuePaused: boolean;
  canContinueLast: boolean;
  lastStoppedReasonLabel: string;
  lastUserPrompt: string;
  onSend: (text: string) => void;
  onSteer: (text: string) => void;
  onEnqueue: (text: string) => void;
  onStop: () => void;
  onContinueLast: () => void;
  onRegenerateLast: () => void;
  onPromoteQueueItem: (id: string) => void;
  onEditQueueItem: (id: string) => void;
  onRemoveQueueItem: (id: string) => void;
  onClearQueue: () => void;
  onResumeQueue: () => void;
}

function formatSec(ms: number): string {
  return `${(Math.max(0, ms) / 1000).toFixed(1)}s`;
}

/**
 * Codex 风格实时交互输入台：
 * - 运行中永不锁定输入框：支持实时插话 (Enter)、排队下一轮 (Ctrl+Enter) 与即时停止 (Esc/按钮)；
 * - 支持待发送队列管理（立即插话 / 回填编辑 / 移除 / 暂停恢复）；
 * - 中断或截断后提供一键「继续生成」与「重新生成」恢复条。
 */
export function CopilotComposer({
  input,
  setInput,
  textareaRef,
  streaming,
  liveStatusMessage,
  liveElapsedMs,
  pendingSteerCount,
  queue,
  queuePaused,
  canContinueLast,
  lastStoppedReasonLabel,
  lastUserPrompt,
  onSend,
  onSteer,
  onEnqueue,
  onStop,
  onContinueLast,
  onRegenerateLast,
  onPromoteQueueItem,
  onEditQueueItem,
  onRemoveQueueItem,
  onClearQueue,
  onResumeQueue,
}: Props) {
  const trimmed = input.trim();

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing) return;

    if (e.key === "Escape" && streaming && !trimmed) {
      e.preventDefault();
      e.stopPropagation();
      onStop();
      return;
    }

    if (e.key === "ArrowUp" && !input && !streaming && lastUserPrompt) {
      e.preventDefault();
      setInput(lastUserPrompt);
      return;
    }

    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!trimmed) return;
      if (streaming) {
        if (e.ctrlKey || e.metaKey) {
          onEnqueue(trimmed);
        } else {
          onSteer(trimmed);
        }
      } else {
        onSend(trimmed);
      }
    }
  };

  return (
    <div className="shrink-0 border-t border-line bg-canvas">
      {/* 运行中实时状态脉搏条 */}
      {streaming && (
        <div className="flex items-center justify-between gap-2 border-b border-line/70 bg-panel/70 px-3 py-1.5 text-2xs">
          <div className="flex min-w-0 items-center gap-1.5">
            <span className="dot shrink-0 animate-pulse bg-accent" />
            <span className="truncate text-fg">
              {liveStatusMessage || "正在处理当前任务…"}
            </span>
            {pendingSteerCount > 0 && (
              <span className="shrink-0 rounded-full bg-accent-soft px-1.5 py-0.5 text-2xs font-medium text-accent-strong">
                {pendingSteerCount} 条插话待生效
              </span>
            )}
          </div>
          <span className="num shrink-0 text-faint">{formatSec(liveElapsedMs)}</span>
        </div>
      )}

      {/* 中断 / 截断快捷继续恢复条 */}
      {!streaming && canContinueLast && (
        <div className="flex items-center justify-between gap-2 border-b border-line/70 bg-warn/8 px-3 py-1.5 text-2xs">
          <span className="truncate text-warn">{lastStoppedReasonLabel}</span>
          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              onClick={onContinueLast}
              className="btn btn-primary btn-sm h-6 px-2 text-2xs"
            >
              <Play className="h-3 w-3" />
              继续生成
            </button>
            <button
              type="button"
              onClick={onRegenerateLast}
              className="btn btn-sm h-6 px-2 text-2xs"
            >
              <RefreshCw className="h-3 w-3" />
              重试
            </button>
          </div>
        </div>
      )}

      {/* 待发送队列面板 */}
      {queue.length > 0 && (
        <div className="border-b border-line/70 bg-surface/60 px-3 py-2 text-xs">
          <div className="mb-1.5 flex items-center justify-between gap-2 text-2xs">
            <span className="font-medium text-fg-strong">
              待发送队列 · {queue.length}
              {queuePaused && !streaming && (
                <span className="ml-1.5 text-warn">（已暂停）</span>
              )}
            </span>
            <div className="flex items-center gap-2">
              {queuePaused && !streaming && (
                <button
                  type="button"
                  onClick={onResumeQueue}
                  className="inline-flex items-center gap-1 font-medium text-accent hover:underline"
                >
                  <Play className="h-2.5 w-2.5" />
                  继续队列
                </button>
              )}
              <button
                type="button"
                onClick={onClearQueue}
                className="inline-flex items-center gap-0.5 text-faint hover:text-danger"
                title="清空待发送队列"
              >
                <Trash2 className="h-2.5 w-2.5" />
                清空
              </button>
            </div>
          </div>
          <div className="max-h-28 space-y-1 overflow-y-auto">
            {queue.map((item, idx) => (
              <div
                key={item.id}
                className="flex items-center justify-between gap-1.5 rounded-xs border border-line bg-canvas px-2 py-1 text-2xs"
              >
                <span className="num shrink-0 text-faint">{idx + 1}.</span>
                <span className="min-w-0 flex-1 truncate text-fg" title={item.text}>
                  {item.text}
                </span>
                <div className="flex shrink-0 items-center gap-1">
                  {streaming && (
                    <button
                      type="button"
                      onClick={() => onPromoteQueueItem(item.id)}
                      className="rounded-xs p-0.5 text-accent transition-colors hover:bg-accent-soft"
                      title="立即插话注入当前任务"
                    >
                      <Zap className="h-3 w-3" />
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => onEditQueueItem(item.id)}
                    className="rounded-xs p-0.5 text-faint transition-colors hover:bg-raised hover:text-fg-strong"
                    title="回填到输入框编辑"
                  >
                    <Pencil className="h-3 w-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() => onRemoveQueueItem(item.id)}
                    className="rounded-xs p-0.5 text-faint transition-colors hover:bg-raised hover:text-danger"
                    title="移除该排队消息"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 主输入与实时操作按钮区 */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!trimmed) return;
          if (streaming) onSteer(trimmed);
          else onSend(trimmed);
        }}
        className="p-2.5"
      >
        <div className="flex items-end gap-1.5">
          <textarea
            ref={textareaRef}
            rows={1}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={
              streaming
                ? "运行中可随时输入：Enter 实时插话 · Ctrl+Enter 排队下一轮…"
                : "可问任意个股、连板池、消息面或当前页面数据（Enter 发送，↑ 回填）…"
            }
            className="input flex-1 resize-none leading-relaxed"
          />

          {streaming ? (
            <div className="flex shrink-0 items-center gap-1">
              {trimmed && (
                <>
                  <button
                    type="submit"
                    className="btn btn-primary btn-sm h-8 px-2 text-xs"
                    title="Enter · 实时插话，直接引导当前思考与后续调用"
                  >
                    <Zap className="h-3 w-3" />
                    插话
                  </button>
                  <button
                    type="button"
                    onClick={() => onEnqueue(trimmed)}
                    className="btn btn-sm h-8 px-2 text-xs"
                    title="Ctrl+Enter · 加入队列，本轮完成后自动执行"
                  >
                    <ListPlus className="h-3 w-3" />
                    排队
                  </button>
                </>
              )}
              <button
                type="button"
                onClick={onStop}
                className="btn btn-sm h-8 border-danger/40 px-2.5 text-xs text-danger hover:bg-danger/10"
                title="停止当前生成（空输入框按 Esc 也可停止）"
              >
                <Square className="h-3 w-3 fill-current" />
                停止
              </button>
            </div>
          ) : (
            <button
              type="submit"
              disabled={!trimmed}
              className="btn btn-primary h-8 shrink-0 px-3 text-xs"
              title="发送消息 (Enter)"
            >
              <Send className="h-3 w-3" />
              发送
            </button>
          )}
        </div>

        <div className="mt-1.5 flex items-center justify-between text-2xs text-faint">
          <span className="inline-flex items-center gap-1">
            <CornerDownLeft className="h-2.5 w-2.5" />
            {streaming
              ? "Enter 实时插话 · Ctrl+Enter 排队 · Esc 停止"
              : "Enter 发送 · Shift+Enter 换行 · ↑ 编辑上一句"}
          </span>
        </div>
      </form>
    </div>
  );
}
