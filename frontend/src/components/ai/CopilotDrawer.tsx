/**
 * 全局上下文感知 AI 助手右侧停靠栏（非模态挤压布局）：
 * - 停靠在右侧工作区旁，不加全屏遮罩，支持边看盘、滚表格、切 K 线边连续提问；
 * - 左边缘支持拖拽调节宽度（360px–560px，自动持久化）；
 * - 会话保存于 sessionStorage，跨路由与刷新不丢失，上下文切换自动插入分隔标记；
 * - 多行自适应 textarea（Enter 发送 / Shift+Enter 换行），回答支持一键复制与重新生成。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { Copy, RefreshCw, RotateCcw, Send, Square, X } from "lucide-react";
import { streamCopilotChat } from "../../lib/api";
import {
  COPILOT_MAX_WIDTH,
  COPILOT_MIN_WIDTH,
  useSettings,
} from "../../stores/settings";
import { toast } from "../../stores/toast";
import { MarkdownLite } from "../ui/MarkdownLite";

type CopilotEntry =
  | { kind: "message"; role: "user" | "assistant"; content: string; prompt?: string }
  | { kind: "divider"; label: string };

interface Props {
  open: boolean;
  onClose: () => void;
  pageContext: string;
  focusSymbol?: string;
}

const SESSION_KEY = "alphapulse.copilot.entries";

const CONTEXT_PROMPTS: Record<string, string[]> = {
  集合竞价: [
    "今天竞价弱转强标的中，哪几只具备高封单与题材共振特征？",
    "当前竞价阶段核按钮效应明显吗？开盘前15分钟应重点规避什么？",
    "结合隔夜映射与竞价试盘，预判今日早盘主线方向。",
  ],
  连板与情绪: [
    "当前情绪温度与最高连板高度是否匹配？是否存在高低切信号？",
    "对比今日涨停池与炸板率，短线接力性价比如何？",
    "当前阶段适合做龙头分歧低吸还是首板套利？",
  ],
  个股分析: [
    "结合当前焦点标的的技术形态与筹码结构，给出关键支撑位与证伪止损位。",
    "当前标的偏左侧潜伏还是右侧突破？盈亏比是否划算？",
    "近期量价配合是否存在主力诱多或背离风险？",
  ],
  策略选股工厂: [
    "当前市场环境下，右侧动量突破策略与左侧超跌均值回归哪个胜率更高？",
    "帮我设计一套兼顾量比放大、站稳20日线且回撤可控的选股条件思路。",
    "选股命中标的集中分布在哪些行业？说明什么风格正在占优？",
  ],
};

const DEFAULT_PROMPTS = [
  "当前市场情绪处于什么阶段？今天建议把总仓位控制在多少？",
  "结合当前页面和焦点标的，左右侧哪个交易视角更占优？",
  "帮我总结今天盘面最值得警惕的风险信号与证伪条件。",
];

function loadSessionEntries(): CopilotEntry[] {
  try {
    const raw = window.sessionStorage.getItem(SESSION_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as CopilotEntry[];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function CopilotDrawer({ open, onClose, pageContext, focusSymbol = "" }: Props) {
  const width = useSettings((s) => s.copilotWidth);
  const setWidth = useSettings((s) => s.setCopilotWidth);

  const [entries, setEntries] = useState<CopilotEntry[]>(loadSessionEntries);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const prevCtxRef = useRef<string>(`${pageContext}|${focusSymbol}`);

  useEffect(() => {
    return () => abortRef.current?.abort();
  }, []);

  // 持久化会话到 sessionStorage
  useEffect(() => {
    try {
      window.sessionStorage.setItem(SESSION_KEY, JSON.stringify(entries.slice(-40)));
    } catch {
      // ignore
    }
  }, [entries]);

  // 当页面或焦点标的变化且已有对话历史时，插入上下文切换分隔线
  useEffect(() => {
    const nextCtx = `${pageContext}|${focusSymbol}`;
    if (prevCtxRef.current === nextCtx) return;
    prevCtxRef.current = nextCtx;
    setEntries((prev) => {
      const hasMessages = prev.some((e) => e.kind === "message");
      if (!hasMessages) return prev;
      const label = `上下文已切换至 · ${pageContext}${focusSymbol ? ` · ${focusSymbol}` : ""}`;
      const last = prev[prev.length - 1];
      if (last?.kind === "divider") {
        return [...prev.slice(0, -1), { kind: "divider", label }];
      }
      return [...prev, { kind: "divider", label }];
    });
  }, [pageContext, focusSymbol]);

  useEffect(() => {
    if (listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [entries, open]);

  // 自适应调整输入框高度（最多 5 行）
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(112, Math.max(32, el.scrollHeight))}px`;
  }, [input, open]);

  const quickQuestions = useMemo(
    () => CONTEXT_PROMPTS[pageContext] || DEFAULT_PROMPTS,
    [pageContext]
  );

  if (!open) return null;

  const sendQuestion = async (rawQ: string) => {
    const q = rawQ.trim();
    if (!q || streaming) return;

    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    setInput("");
    setStreaming(true);
    setEntries((prev) => [
      ...prev,
      { kind: "message", role: "user", content: q },
      { kind: "message", role: "assistant", content: "", prompt: q },
    ]);

    try {
      await streamCopilotChat(
        { question: q, page_context: pageContext, focus_symbol: focusSymbol },
        {
          onDelta: (chunk) => {
            setEntries((prev) => {
              const next = [...prev];
              const last = next[next.length - 1];
              if (last && last.kind === "message" && last.role === "assistant") {
                next[next.length - 1] = { ...last, content: last.content + chunk };
              }
              return next;
            });
          },
          onDone: () => setStreaming(false),
          onError: (msg) => {
            setEntries((prev) => {
              const next = [...prev];
              const last = next[next.length - 1];
              if (last && last.kind === "message" && last.role === "assistant") {
                next[next.length - 1] = { ...last, content: `请求中断：${msg}` };
              }
              return next;
            });
            setStreaming(false);
          },
        },
        ctrl.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setStreaming(false);
      }
    }
  };

  const startResize = (e: React.MouseEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = width;
    document.body.style.userSelect = "none";
    document.body.style.cursor = "col-resize";

    const onMove = (ev: MouseEvent) => {
      const delta = startX - ev.clientX;
      setWidth(Math.min(COPILOT_MAX_WIDTH, Math.max(COPILOT_MIN_WIDTH, startW + delta)));
    };
    const onUp = () => {
      document.body.style.userSelect = "";
      document.body.style.cursor = "";
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const hasAnyMessage = entries.some((e) => e.kind === "message");

  return (
    <aside
      aria-label="AI 助手"
      style={{ width }}
      onKeyDown={(e) => {
        // 仅当焦点位于 AI 助手内部时按 Esc 才收起停靠栏
        if (e.key === "Escape") {
          e.stopPropagation();
          onClose();
        }
      }}
      className="relative flex h-full shrink-0 flex-col border-l border-line bg-panel"
    >
      {/* 左侧宽度拖拽热区 */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="拖拽调节 AI 助手宽度"
        onMouseDown={startResize}
        className="absolute inset-y-0 -left-1 z-10 w-2 cursor-col-resize transition-colors hover:bg-accent/40"
      />

      <div className="flex h-11 shrink-0 items-center justify-between border-b border-line px-3.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="shrink-0 text-base font-semibold text-fg-strong">AI 助手</span>
          <span className="tag truncate text-2xs text-accent">
            {pageContext}
            {focusSymbol ? ` · ${focusSymbol}` : ""}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-2">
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

      <div ref={listRef} className="flex-1 space-y-3 overflow-y-auto p-3.5">
        {!hasAnyMessage ? (
          <div className="space-y-3 pt-1">
            <p className="text-sm leading-relaxed text-muted">
              已实时停靠并挂载工作台上下文（{pageContext}
              {focusSymbol ? `，焦点证券 ${focusSymbol}` : ""}）。你可以一边操作左侧行情表或 K 线，一边在此连续提问：
            </p>
            <div className="space-y-1.5">
              {quickQuestions.map((q) => (
                <button
                  key={q}
                  type="button"
                  onClick={() => void sendQuestion(q)}
                  className="block w-full rounded-[3px] border border-line bg-canvas px-3 py-2 text-left text-sm text-fg transition-colors hover:border-line-hover hover:bg-raised"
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

            const isLast = idx === entries.length - 1;
            const isStreamingHere = streaming && isLast && entry.role === "assistant";

            return (
              <div
                key={`msg-${idx}`}
                className={`group rounded-[3px] border px-3 py-2.5 text-base leading-[1.7] ${
                  entry.role === "user"
                    ? "ml-6 border-line-strong bg-raised text-fg-strong"
                    : "border-line bg-canvas text-fg"
                }`}
              >
                {entry.role === "user" ? (
                  <div className="whitespace-pre-wrap">{entry.content}</div>
                ) : (
                  <div>
                    <MarkdownLite text={entry.content || "思考中…"} />
                    {isStreamingHere && <span className="caret" />}
                    {!isStreamingHere && entry.content && (
                      <div className="mt-2 flex items-center justify-end gap-2 border-t border-line pt-1.5 text-2xs text-faint opacity-75 transition-opacity group-hover:opacity-100">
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
          placeholder="输入问题，Enter 发送 / Shift+Enter 换行…"
          className="input flex-1"
        />
        {streaming ? (
          <button
            type="button"
            onClick={() => {
              abortRef.current?.abort();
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
