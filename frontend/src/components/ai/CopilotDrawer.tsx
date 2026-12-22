/**
 * 全局上下文感知 + 全量数据工具调用 AI 助手右侧停靠栏（非模态挤压布局）：
 * - 实时采集当前页面路由、焦点标的与 React Query 活跃视图参数，自动传给后端 Function Calling 引擎；
 * - 支持多轮对话历史记忆、模型档位切换（主力 / 快速 / 推理）与实时工具调用轨迹折叠卡片；
 * - 左边缘支持拖拽调节宽度（360px–560px，自动持久化）；会话保存于 sessionStorage。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Database,
  Loader2,
  RefreshCw,
  RotateCcw,
  Send,
  Square,
  X,
} from "lucide-react";
import { streamCopilotChat } from "../../lib/api";
import { collectLivePageState, useCopilotContext } from "../../stores/copilotContext";
import {
  COPILOT_MAX_WIDTH,
  COPILOT_MIN_WIDTH,
  useSettings,
} from "../../stores/settings";
import { toast } from "../../stores/toast";
import type { CopilotHistoryItem, CopilotToolTrace } from "../../types/market";
import { MarkdownLite } from "../ui/MarkdownLite";

type CopilotEntry =
  | {
      kind: "message";
      id?: string;
      role: "user" | "assistant";
      content: string;
      prompt?: string;
      toolTraces?: CopilotToolTrace[];
      mode?: string;
      model?: string;
    }
  | { kind: "divider"; label: string };

interface Props {
  open: boolean;
  onClose: () => void;
  pageContext: string;
  focusSymbol?: string;
}

const SESSION_KEY = "alphapulse.copilot.entries.v2";

const CONTEXT_PROMPTS: Record<string, string[]> = {
  行情首页: [
    "结合当前页面指数、涨跌家数分布与大盘建议仓位，研判今天盘面风格和操作策略。",
    "帮我检查一下我当前的模拟持仓与自选股，哪些股票触发了止损或价格提醒？",
    "查一下今天最新的重要财经资讯与主力资金净流入方向。",
  ],
  盘中机会: [
    "结合当前大盘环境提示和盘中触发的重点机会，现在有哪些高性价比标的？",
    "看看涨停封单情况，哪些连板股封单较稳、哪些有炸板风险？",
    "检查一下我持仓股今天的盘中做T机会与防守价位。",
  ],
  集合竞价: [
    "列出今天集合竞价真弱转强与爆量抢筹前排真实标的，结合板块给出早盘盯盘优先级。",
    "今天竞价大跌低开的股票有哪些？结合隔夜外盘判断开盘基调。",
    "帮我分析当前页面竞价最强板块与龙头承接预期。",
  ],
  资金异动: [
    "结合今日两市预测成交额、领涨板块和个股主力净流入前十，拆解今天真正的主线资金方向。",
    "当前有哪些板块或个股出现了量价资金背离警示？需要规避什么风险？",
    "查一下主力净流入前 3 名股票的技术形态与相关消息面。",
  ],
  涨停连板: [
    "详细拆解今天的连板高度分布、晋级率与涨停/炸板/跌停池结构。",
    "当前市场情绪温度与最高连板高度是否匹配？有哪些高标触发了监管异动红线？",
    "结合今日龙虎榜焦点席位和主线板块，现在适合龙头接力还是低吸首板？",
  ],
  趋势与板块: [
    "结合多指数趋势阶段、涨跌宽度与申万行业强弱轮动，当前占优风格与领先行业是什么？",
    "结合当前焦点标的的走势评测、止损位与盈亏比，分析低吸潜伏还是突破跟随更优。",
    "查一下当前股债性价比 ERP 与 IF/IC/IM 期指基差贴水状态。",
  ],
  全球宏观: [
    "结合当前美元净流动性、美债实际利率与桥水增长-通胀四象限，剖析未来一季度全球主要股市的资金流向与顺逆风。",
    "对比当前中美收益率曲线与美元微笑定位，分析对港股恒生科技、A 股红利与科技成长风格的具体传导。",
    "检查当前全球信用利差 HY OAS、萨姆规则与金融条件是否触发宏观尾部风险预警。",
  ],
  "ETF与国家队": [
    "拆解当前 18 大宽基 ETF 近 1/5/20 日份额净申购资金流向，大盘蓝筹与中小盘谁在获资金增配？",
    "当前国家队护盘评分处于什么级别？最新报告期汇金/证金持仓有何变化？",
    "监测跨境 ETF 实时溢价风险，哪些品种存在明显高溢价回调风险？",
  ],
  资讯与公告: [
    "汇总当前三源快讯中最核心的重要利好事件，哪些板块催化最具持续性？",
    "帮我结合最新消息面与今日涨停池，找出消息面与资金共振最强的方向。",
    "近期有哪些偏利空的宏观或行业消息需要防范？",
  ],
  个股分析: [
    "深度分析当前焦点股票：整合 K 线指标、多周期走势、筹码成本、财报估值、最新公告与消息给出全面研判。",
    "结合当前股票的买卖价位参考，给出具体关注区间、止损位与目标盈亏比。",
    "查看当前股票今日逐笔大单流向与五档盘口，主力是在吸筹还是派发？",
  ],
  条件选股: [
    "结合当前页面选股结果与大盘环境，帮我进一步精选 3 只并说明逻辑。",
    "用“站上20日线且均线多头排列、成交额大于20亿、放量”帮我跑一次选股并分析胜率。",
    "对比当前市场环境下右侧趋势突破与左侧超跌反弹哪类策略更占优？",
  ],
  "AI 深度研报": [
    "汇总近期已归档的 AI 深度研报及发布后的真实涨跌回溯表现。",
    "帮我查询一下当前系统健康状态与已启用的数据源概览。",
    "结合大盘情绪与主线资金，推荐今天最值得做深度分析的 2 只核心股票。",
  ],
  期权与期指: [
    "拆解当前焦点 ETF 期权的 PCR、最大痛点与波动率分位，给出压力支撑参考。",
    "分析中金所 IF/IC/IM 股指期货席位多空净变动，机构主力是在加多还是加空？",
    "对比今日 ETF 期权大户方向与大盘现货走势是否存在预期差。",
  ],
  预警与推送: [
    "检查我当前启用的盘中预警规则与最新推送记录，有没有遗漏关键止损提醒？",
    "为我生成一份今日自选股与模拟持仓的简明摘要。",
  ],
  系统设置: [
    "帮我检查当前行情数据源健康度、本地历史数据覆盖率与已加载插件列表。",
    "目前哪些免费行情源响应最快、是否存在熔断降级？",
  ],
  每日复盘: [
    "结合当前复盘日期的大盘量能、情绪、连板梯队、龙虎榜与次日锚定观察池，做一份核心作战总结。",
    "复盘一下昨日观察池今天的竞价兑现情况，以及我交易日志错题本里的主要扣分项。",
    "结合今日复盘与最新隔夜/盘后消息面，梳理明天开盘最关键的 3 个锚定观察点。",
  ],
};

const DEFAULT_PROMPTS = [
  "分析当前页面展示的全部核心数据，提炼最关键的盘面结论与风险提示。",
  "查一下今天完整的连板天梯、涨停炸板情绪与最新 S/A 级消息面催化。",
  "帮我深度分析贵州茅台或宁德时代的实时走势、基本面排雷与交易计划。",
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

function ToolTraceList({ traces }: { traces: CopilotToolTrace[] }) {
  const [expanded, setExpanded] = useState(false);
  if (!traces.length) return null;

  const runningCount = traces.filter((t) => t.status === "running").length;
  const okCount = traces.filter((t) => t.status === "done").length;
  const errCount = traces.filter((t) => t.status === "error").length;

  return (
    <div className="mb-2 rounded-[3px] border border-line bg-panel/70 text-xs">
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
              : `已调取 ${okCount} 项真实数据${errCount > 0 ? `（${errCount} 项失败）` : ""}`}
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
              className={`inline-flex max-w-full items-center gap-1 rounded-[2px] border px-1.5 py-0.5 text-2xs ${
                tr.status === "running"
                  ? "border-accent/40 bg-accent/10 text-accent"
                  : tr.status === "error"
                    ? "border-danger/40 bg-danger/10 text-danger"
                    : "border-line bg-canvas text-muted"
              }`}
            >
              {tr.status === "running" ? (
                <Loader2 className="h-2.5 w-2.5 shrink-0 animate-spin" />
              ) : tr.status === "error" ? (
                <AlertCircle className="h-2.5 w-2.5 shrink-0" />
              ) : (
                <CheckCircle2 className="h-2.5 w-2.5 shrink-0 text-ok" />
              )}
              <span className="truncate">{tr.label}</span>
              {tr.duration_ms != null && tr.status !== "running" && (
                <span className="num text-faint">{tr.duration_ms}ms</span>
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
                    ) : tr.status === "error" ? (
                      <AlertCircle className="h-3 w-3 shrink-0 text-danger" />
                    ) : (
                      <CheckCircle2 className="h-3 w-3 shrink-0 text-ok" />
                    )}
                    <span className="font-medium text-fg-strong">{tr.label}</span>
                    <span className="num truncate text-2xs text-faint">{tr.tool}</span>
                  </div>
                  {tr.duration_ms != null && tr.status !== "running" && (
                    <span className="num shrink-0 text-2xs text-faint">{tr.duration_ms}ms</span>
                  )}
                </div>
                {hasArgs && (
                  <div className="num truncate text-2xs text-faint">
                    参数：{JSON.stringify(tr.arguments)}
                  </div>
                )}
                {tr.summary && <div className="text-2xs text-muted">{tr.summary}</div>}
                {tr.error && <div className="text-2xs text-danger">{tr.error}</div>}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function CopilotDrawer({ open, onClose, pageContext, focusSymbol = "" }: Props) {
  const width = useSettings((s) => s.copilotWidth);
  const setWidth = useSettings((s) => s.setCopilotWidth);
  const location = useLocation();
  const queryClient = useQueryClient();
  const copilotRoute = useCopilotContext((s) => s.route);
  const copilotExtras = useCopilotContext((s) => s.extras);

  const [entries, setEntries] = useState<CopilotEntry[]>(loadSessionEntries);
  const [input, setInput] = useState("");
  const [tier, setTier] = useState<"default" | "fast" | "reasoning">("default");
  const [streaming, setStreaming] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const activeAssistantIdRef = useRef<string | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const prevCtxRef = useRef<string>(`${pageContext}|${focusSymbol}`);
  const resizeCleanupRef = useRef<(() => void) | null>(null);
  const persistTimerRef = useRef<number | undefined>(undefined);
  const stickToBottomRef = useRef(true);

  const entriesRef = useRef(entries);
  entriesRef.current = entries;

  const finalizeRunningTraces = useCallback((reason: string, targetId?: string | null) => {
    const lookupId = targetId ?? activeAssistantIdRef.current;
    setEntries((prev) => {
      let idx = -1;
      if (lookupId) {
        idx = prev.findIndex(
          (e) => e.kind === "message" && e.role === "assistant" && e.id === lookupId
        );
      }
      if (idx < 0) {
        for (let i = prev.length - 1; i >= 0; i--) {
          const e = prev[i];
          if (e.kind === "message" && e.role === "assistant") {
            idx = i;
            break;
          }
        }
      }
      if (idx < 0) return prev;
      const target = prev[idx];
      if (target.kind !== "message" || !target.toolTraces?.length) {
        return prev;
      }
      if (!target.toolTraces.some((t) => t.status === "running")) return prev;
      const patchedTraces = target.toolTraces.map((t) =>
        t.status === "running" ? { ...t, status: "error" as const, error: reason } : t
      );
      const next = [...prev];
      next[idx] = { ...target, toolTraces: patchedTraces };
      return next;
    });
  }, []);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      resizeCleanupRef.current?.();
      window.clearTimeout(persistTimerRef.current);
      try {
        window.sessionStorage.setItem(SESSION_KEY, JSON.stringify(entriesRef.current.slice(-40)));
      } catch {
        // ignore
      }
    };
  }, []);

  // 防抖持久化会话到 sessionStorage（避免 SSE 流式每 token 触发 50~200 次/秒同步序列化）
  useEffect(() => {
    window.clearTimeout(persistTimerRef.current);
    const delay = streaming ? 600 : 120;
    persistTimerRef.current = window.setTimeout(() => {
      try {
        window.sessionStorage.setItem(SESSION_KEY, JSON.stringify(entries.slice(-40)));
      } catch {
        // ignore
      }
    }, delay);
  }, [entries, streaming]);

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

  // 仅当用户原本贴近底部时自动跟随滚动，允许流式输出期间向上回看历史消息不被强拉
  useEffect(() => {
    const el = listRef.current;
    if (el && stickToBottomRef.current) {
      el.scrollTop = el.scrollHeight;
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

    // 采集最近 10 条历史对话供后端多轮记忆
    const history: CopilotHistoryItem[] = entries
      .filter(
        (e): e is Extract<CopilotEntry, { kind: "message" }> =>
          e.kind === "message" && Boolean(e.content.trim())
      )
      .slice(-10)
      .map((m) => ({ role: m.role, content: m.content }));

    // 实时采集当前页面路由、焦点证券及活跃 React Query 视图参数
    const liveCtx = collectLivePageState(
      queryClient,
      location.pathname,
      pageContext,
      focusSymbol,
      { route: copilotRoute, extras: copilotExtras }
    );

    const assistantId = `asst-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    activeAssistantIdRef.current = assistantId;

    setInput("");
    setStreaming(true);
    setEntries((prev) => [
      ...prev,
      { kind: "message", role: "user", content: q },
      { kind: "message", id: assistantId, role: "assistant", content: "", prompt: q, toolTraces: [] },
    ]);

    const updateLastAssistant = (
      updater: (msg: Extract<CopilotEntry, { kind: "message" }>) => Extract<CopilotEntry, { kind: "message" }>
    ) => {
      setEntries((prev) => {
        const idx = prev.findIndex(
          (e) => e.kind === "message" && e.role === "assistant" && e.id === assistantId
        );
        if (idx < 0) return prev;
        const target = prev[idx];
        if (target.kind !== "message") return prev;
        const next = [...prev];
        next[idx] = updater(target);
        return next;
      });
    };

    try {
      await streamCopilotChat(
        {
          question: q,
          page_context: pageContext,
          focus_symbol: liveCtx.focusSymbol,
          tier,
          history,
          page_state: liveCtx.pageState,
          enable_tools: true,
        },
        {
          onMeta: (meta) => {
            updateLastAssistant((last) => ({
              ...last,
              model: meta.model,
            }));
          },
          onToolStart: (ev) => {
            updateLastAssistant((last) => ({
              ...last,
              toolTraces: [
                ...(last.toolTraces || []),
                {
                  call_id: ev.call_id,
                  tool: ev.tool,
                  label: ev.label,
                  arguments: ev.arguments,
                  status: "running",
                },
              ],
            }));
          },
          onToolResult: (ev) => {
            updateLastAssistant((last) => {
              const prevTraces = last.toolTraces || [];
              const idx = prevTraces.findIndex((t) => t.call_id === ev.call_id);
              const updatedTrace: CopilotToolTrace = {
                call_id: ev.call_id,
                tool: ev.tool,
                label: ev.label,
                arguments: idx >= 0 ? prevTraces[idx].arguments : undefined,
                status: ev.ok ? "done" : "error",
                duration_ms: ev.duration_ms,
                summary: ev.summary,
                error: ev.error,
              };
              const nextTraces =
                idx >= 0
                  ? [...prevTraces.slice(0, idx), updatedTrace, ...prevTraces.slice(idx + 1)]
                  : [...prevTraces, updatedTrace];
              return { ...last, toolTraces: nextTraces };
            });
          },
          onDelta: (chunk) => {
            updateLastAssistant((last) => ({
              ...last,
              content: last.content + chunk,
            }));
          },
          onDone: (info) => {
            if (abortRef.current !== ctrl) return;
            if (info?.mode) {
              updateLastAssistant((last) => ({ ...last, mode: info.mode }));
            }
            activeAssistantIdRef.current = null;
            setStreaming(false);
          },
          onError: (msg) => {
            if (abortRef.current !== ctrl) return;
            finalizeRunningTraces("连接中断", assistantId);
            updateLastAssistant((last) => ({
              ...last,
              content: last.content ? `${last.content}\n\n> 请求中断：${msg}` : `请求中断：${msg}`,
            }));
            activeAssistantIdRef.current = null;
            setStreaming(false);
          },
        },
        ctrl.signal
      );
    } catch (err) {
      if (abortRef.current !== ctrl) return;
      if ((err as Error).name !== "AbortError") {
        activeAssistantIdRef.current = null;
        setStreaming(false);
      }
    }
  };

  const startResize = (e: React.MouseEvent) => {
    e.preventDefault();
    resizeCleanupRef.current?.();
    const startX = e.clientX;
    const startW = width;
    document.body.style.userSelect = "none";
    document.body.style.cursor = "col-resize";

    const onMove = (ev: MouseEvent) => {
      const delta = startX - ev.clientX;
      setWidth(Math.min(COPILOT_MAX_WIDTH, Math.max(COPILOT_MIN_WIDTH, startW + delta)));
    };
    const cleanup = () => {
      document.body.style.userSelect = "";
      document.body.style.cursor = "";
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", cleanup);
      resizeCleanupRef.current = null;
    };
    resizeCleanupRef.current = cleanup;
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", cleanup);
  };

  const hasAnyMessage = entries.some((e) => e.kind === "message");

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

      <div className="flex h-11 shrink-0 items-center justify-between gap-2 border-b border-line px-3.5">
        <div className="flex min-w-0 items-center gap-1.5">
          <span className="shrink-0 text-base font-semibold text-fg-strong">AI 助手</span>
          <span className="tag truncate text-2xs text-accent" title={`${pageContext}${focusSymbol ? ` · ${focusSymbol}` : ""}`}>
            {pageContext}
            {focusSymbol ? ` · ${focusSymbol}` : ""}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <select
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
          </select>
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
            <div className="rounded-[3px] border border-line bg-canvas p-2.5 text-xs leading-relaxed text-muted">
              <div className="flex items-center gap-1.5 font-medium text-fg-strong">
                <Database className="h-3.5 w-3.5 text-ok" />
                <span>已接入全站真实数据工具（Function Calling）</span>
              </div>
              <p className="mt-1">
                当前挂载页面「{pageContext}
                {focusSymbol ? ` · ${focusSymbol}` : ""}」。可直接询问任意个股（支持中文名/代码）、完整连板天梯与涨跌停池、竞价异动、主力资金、国家队宽基、三源消息面或当前页面全量数据：
              </p>
            </div>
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
                    {traces.length > 0 && <ToolTraceList traces={traces} />}
                    <MarkdownLite
                      text={
                        entry.content ||
                        (traces.some((t) => t.status === "running")
                          ? "正在拉取真实数据并汇总分析…"
                          : "思考中…")
                      }
                    />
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
