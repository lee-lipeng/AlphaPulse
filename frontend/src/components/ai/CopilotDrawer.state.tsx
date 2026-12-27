import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { api, streamCopilotChat } from "../../lib/api";
import { collectLivePageState, useCopilotContext } from "../../stores/copilotContext";
import { COPILOT_MAX_WIDTH, COPILOT_MIN_WIDTH, useSettings } from "../../stores/settings";
import { toast } from "../../stores/toast";
import type { CopilotProposalCardData } from "../../types/evolution";
import type { CopilotActionCardData, CopilotHistoryItem, CopilotToolTrace } from "../../types/market";
import { ToolTraceList } from "./CopilotDrawer.ToolTraceList";

type CopilotEntry =
  | {
      kind: "message";
      id?: string;
      role: "user" | "assistant";
      content: string;
      prompt?: string;
      toolTraces?: CopilotToolTrace[];
      proposalCards?: CopilotProposalCardData[];
      actionCards?: CopilotActionCardData[];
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
  市场总览: [
    "结合当前页面指数、涨跌家数分布与大盘建议仓位，研判今天盘面风格和操作策略。",
    "帮我检查一下我当前的模拟持仓与自选股，哪些股票触发了止损或价格提醒？",
    "查一下今天最新的重要财经资讯与主力资金净流入方向。",
  ],
  盘中实战室: [
    "结合当前大盘环境提示和盘中触发的重点机会，现在有哪些高性价比标的？",
    "列出今天集合竞价真弱转强与爆量抢筹前排真实标的，结合板块给出早盘盯盘优先级。",
    "检查一下我持仓股今天的盘中做T机会与防守价位。",
  ],
  短线情绪与联动: [
    "详细拆解今天的连板高度分布、晋级率与涨停/炸板/跌停池结构。",
    "当前市场情绪温度与最高连板高度是否匹配？有哪些高标触发了监管异动红线？",
    "结合今日龙虎榜焦点席位和主力净流入主线板块，现在适合龙头接力还是低吸首板？",
  ],
  个股分析: [
    "深度分析当前焦点股票：整合 K 线指标、多周期走势、筹码成本、财报估值、最新公告与消息给出全面研判。",
    "结合当前股票的买卖价位参考，给出具体关注区间、止损位与目标盈亏比。",
    "查看当前股票今日逐笔大单流向与五档盘口，主力是在吸筹还是派发？",
  ],
  "趋势 · ETF · 期权": [
    "结合多指数趋势阶段、涨跌宽度与申万行业强弱轮动，当前占优风格与领先行业是什么？",
    "拆解当前 18 大宽基 ETF 近 1/5/20 日份额净申购资金流向，大盘蓝筹与中小盘谁在获增配？",
    "分析中金所 IF/IC/IM 股指期货基差贴水与 ETF 期权 PCR 情绪是否存在预期差。",
  ],
  全球宏观与资讯: [
    "结合当前美元净流动性、美债实际利率与桥水增长-通胀四象限，剖析未来一季度全球股市的顺逆风。",
    "汇总当前四源快讯中最核心的重要利好事件，哪些板块催化最具持续性？",
    "检查当前全球信用利差 HY OAS 与近期偏利空消息面，有哪些尾部风险需要防范？",
  ],
  选股与回测: [
    "结合当前页面选股结果与大盘环境，帮我进一步精选 3 只并说明逻辑。",
    "用“站上20日线且均线多头排列、成交额大于20亿、放量”帮我跑一次选股并分析胜率。",
    "对比当前市场环境下右侧趋势突破与左侧超跌反弹哪类策略更占优？",
  ],
  复盘与进化: [
    "结合当前复盘日期的大盘量能、情绪、连板梯队与次日锚定观察池，做一份核心作战总结。",
    "诊断当前顺指数大周期 Regime 和各盘中策略近期胜率退化情况，给出沙箱验证后的参数优化建议。",
    "复盘昨日观察池今天的竞价兑现情况，以及交易日志错题本里的主要扣分项。",
  ],
  "AI 深度研报": [
    "汇总近期已归档的 AI 深度研报及发布后的真实涨跌回溯表现。",
    "帮我查询一下当前系统健康状态与已启用的数据源概览。",
    "结合大盘情绪与主线资金，推荐今天最值得做深度分析的 2 只核心股票。",
  ],
  系统与集成中心: [
    "帮我检查当前行情数据源健康度、本地历史数据覆盖率与已加载插件列表。",
    "检查我当前启用的盘中预警规则与最新推送记录，有没有遗漏关键止损提醒？",
    "目前哪些免费行情源响应最快、是否存在熔断降级？",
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

export { type CopilotEntry, type Props, SESSION_KEY, CONTEXT_PROMPTS, DEFAULT_PROMPTS, loadSessionEntries, ToolTraceList };

export function useCopilotDrawerState({ open, onClose, pageContext, focusSymbol = "" }: Props) {
  const width = useSettings((s) => s.copilotWidth);
  const setWidth = useSettings((s) => s.setCopilotWidth);
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [decidingPropId, setDecidingPropId] = useState<string | null>(null);
  const [executingCardIds, setExecutingCardIds] = useState<Record<string, "busy" | "done">>({});

  const executeCopilotActionCard = async (card: CopilotActionCardData) => {
    setExecutingCardIds((m) => ({ ...m, [card.card_id]: "busy" }));
    try {
      const p = card.payload || {};
      if (card.action_type === "set_watchlist_alert") {
        const sym = String(p.symbol || card.symbol);
        const wl = await api.getWatchlist();
        const found = wl.items.find((x) => x.symbol === sym);
        if (found) {
          await api.updateWatchlistItem(found.id, {
            group_name: p.group_name ? String(p.group_name) : undefined,
            note: p.note != null ? String(p.note) : undefined,
            alert_above: p.alert_above != null ? Number(p.alert_above) : undefined,
            alert_below: p.alert_below != null ? Number(p.alert_below) : undefined,
          });
        } else {
          await api.addWatchlist({
            symbol: sym,
            name: card.name,
            group_name: p.group_name ? String(p.group_name) : "核心龙头",
            note: p.note ? String(p.note) : "",
            alert_above: p.alert_above != null ? Number(p.alert_above) : null,
            alert_below: p.alert_below != null ? Number(p.alert_below) : null,
          });
        }
        queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      } else if (card.action_type === "update_position_stop_target") {
        const sym = String(p.symbol || card.symbol);
        await api.patchPortfolioPosition(sym, {
          stop_loss: p.stop_loss != null ? Number(p.stop_loss) : undefined,
          target_price: p.target_price != null ? Number(p.target_price) : undefined,
          thesis: p.thesis != null ? String(p.thesis) : undefined,
        });
        queryClient.invalidateQueries({ queryKey: ["portfolio"] });
      } else if (card.action_type === "add_battle_plan") {
        await api.upsertBattlePlan({
          symbol: String(p.symbol || card.symbol),
          name: card.name,
          role: p.role ? String(p.role) : "核心前排",
          auction_open_min_pct: p.auction_open_min_pct != null ? Number(p.auction_open_min_pct) : null,
          auction_open_max_pct: p.auction_open_max_pct != null ? Number(p.auction_open_max_pct) : null,
          entry_price: p.entry_price != null ? Number(p.entry_price) : null,
          stop_loss: p.stop_loss != null ? Number(p.stop_loss) : null,
          target_price: p.target_price != null ? Number(p.target_price) : null,
          entry_trigger: p.entry_trigger ? String(p.entry_trigger) : "",
        });
        queryClient.invalidateQueries({ queryKey: ["battle-plan"] });
      } else if (card.action_type === "set_gate_override") {
        await api.updateIntradayOverride({
          gate_mode_override: (p.gate_mode_override as "auto" | "OFFENSIVE" | "STRUCTURAL_DIVERGENCE" | "DEFENSIVE_FREEZE") || "auto",
          ignore_vix_discount: Boolean(p.ignore_vix_discount),
          unlock_strategies: Boolean(p.unlock_strategies),
          max_dist_vwap_override: p.max_dist_vwap_override != null ? Number(p.max_dist_vwap_override) : null,
          note: p.note ? String(p.note) : "Copilot确认覆写",
        });
        queryClient.invalidateQueries({ queryKey: ["intraday-overview"] });
      } else if (card.action_type === "add_blacklist") {
        await api.addBlacklist({
          symbol: String(p.symbol || card.symbol),
          name: card.name,
          reason: p.reason ? String(p.reason) : "Copilot拉黑屏蔽",
          days: p.days != null ? Number(p.days) : 5,
        });
        queryClient.invalidateQueries({ queryKey: ["intraday-overview"] });
      } else if (card.action_type === "update_lhb_branch_label") {
        await api.upsertLhbBranchLabel({
          branch_keyword: String(p.branch_keyword || ""),
          seat_category: String(p.seat_category || "locked_hot_money") as
            | "locked_hot_money"
            | "pioneer_hot_money"
            | "quant_hf"
            | "lhasa_retail"
            | "institution"
            | "normal_branch",
          seat_label: String(p.seat_label || ""),
          note: p.note ? String(p.note) : "",
        });
        queryClient.invalidateQueries({ queryKey: ["lhb-branch-labels"] });
      } else if (card.action_type === "rollback_policy_version") {
        await api.rollbackPolicyDomain(String(p.domain || ""), {
          regime: p.regime ? String(p.regime) : "ALL",
          target_version_id: p.target_version_id ? String(p.target_version_id) : undefined,
          reason: p.reason ? String(p.reason) : "Copilot 确认回滚",
        });
        queryClient.invalidateQueries({ queryKey: ["evolution-overview"] });
        queryClient.invalidateQueries({ queryKey: ["evolution-policies"] });
      }
      setExecutingCardIds((m) => ({ ...m, [card.card_id]: "done" }));
      toast.ok(`已执行：${card.title}`);
    } catch (err) {
      setExecutingCardIds((m) => {
        const next = { ...m };
        delete next[card.card_id];
        return next;
      });
      toast.error((err as Error).message || "执行失败");
    }
  };
  const copilotRoute = useCopilotContext((s) => s.route);
  const copilotExtras = useCopilotContext((s) => s.extras);
  const pendingPrompt = useCopilotContext((s) => s.pendingPrompt);
  const consumePendingPrompt = useCopilotContext((s) => s.consumePendingPrompt);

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

  const sendQuestionRef = useRef<(rawQ: string) => Promise<void>>(async () => {});

  // 响应外部跨组件发起的「一键问 AI」（命令面板直达 / 右键诊股 / 速览浮窗 AI 诊股）
  useEffect(() => {
    if (!open || !pendingPrompt || streaming) return;
    const prompt = consumePendingPrompt();
    if (prompt) {
      void sendQuestionRef.current(prompt);
    }
  }, [open, pendingPrompt, streaming, consumePendingPrompt]);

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
          onProposalCard: (card) => {
            updateLastAssistant((last) => {
              const prevCards = last.proposalCards || [];
              if (prevCards.some((c) => c.proposal_id === card.proposal_id)) return last;
              return { ...last, proposalCards: [...prevCards, card] };
            });
          },
          onActionCard: (card) => {
            updateLastAssistant((last) => {
              const prevCards = last.actionCards || [];
              if (prevCards.some((c) => c.card_id === card.card_id)) return last;
              return { ...last, actionCards: [...prevCards, card] };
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
  sendQuestionRef.current = sendQuestion;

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
  return { onClose, pageContext, focusSymbol, width, navigate, queryClient, decidingPropId, setDecidingPropId,
    executingCardIds, executeCopilotActionCard, entries, setEntries, input, setInput, tier,
    setTier, streaming, setStreaming, abortRef, activeAssistantIdRef, listRef, textareaRef,
    stickToBottomRef, finalizeRunningTraces, quickQuestions, sendQuestion, startResize,
    hasAnyMessage,
  } as const;
}
