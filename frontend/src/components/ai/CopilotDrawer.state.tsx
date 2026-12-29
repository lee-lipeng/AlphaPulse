import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { api, streamCopilotChat } from "../../lib/api";
import { collectLivePageState, useCopilotContext } from "../../stores/copilotContext";
import { COPILOT_MAX_WIDTH, COPILOT_MIN_WIDTH, useSettings } from "../../stores/settings";
import { toast } from "../../stores/toast";
import type { CopilotProposalCardData } from "../../types/evolution";
import type {
  CopilotActionCardData,
  CopilotDynamicGroupSavedCardData,
  CopilotHistoryItem,
  CopilotMessageStatus,
  CopilotQueuedMessage,
  CopilotSavedStrategyCardData,
  CopilotSteerNote,
  CopilotToolTrace,
} from "../../types/market";
import { ToolTraceList } from "./CopilotDrawer.ToolTraceList";

export type CopilotEntry =
  | {
      kind: "message";
      id?: string;
      role: "user" | "assistant";
      content: string;
      prompt?: string;
      status?: CopilotMessageStatus;
      statusMessage?: string;
      reasoning?: string;
      steers?: CopilotSteerNote[];
      toolTraces?: CopilotToolTrace[];
      proposalCards?: CopilotProposalCardData[];
      actionCards?: CopilotActionCardData[];
      savedStrategies?: CopilotSavedStrategyCardData[];
      savedDynamicGroups?: CopilotDynamicGroupSavedCardData[];
      mode?: string;
      model?: string;
      finishReason?: string;
      errorMessage?: string;
      elapsedMs?: number;
      createdAt?: number;
    }
  | { kind: "divider"; label: string };

export interface CopilotSession {
  id: string;
  title: string;
  updatedAt: number;
  pageContext: string;
  focusSymbol?: string;
  entries: CopilotEntry[];
}

export interface Props {
  open: boolean;
  onClose: () => void;
  pageContext: string;
  focusSymbol?: string;
}

export const SESSION_KEY = "alphapulse.copilot.entries.v2";
const SESSIONS_STORAGE_KEY = "alphapulse.copilot.sessions.v1";
const MAX_SESSIONS = 15;
const MAX_ENTRIES_PER_SESSION = 60;

export const CONTEXT_PROMPTS: Record<string, string[]> = {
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
    "帮我设计一套高胜率低回撤的右侧趋势回踩自定义策略，先运行 180 天组合回测分析收益、回撤与胜率，效果好就自动添加到我的自定义策略库。",
    "对我当前的策略运行组合回测与参数热力图防过拟合检验，分析止损与持有周期如何调优。",
    "按当前全球宏观自适应多因子模型跑一次选股，并把前 3 只最强标的生成「批量加自选」确认卡。",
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

export const DEFAULT_PROMPTS = [
  "分析当前页面展示的全部核心数据，提炼最关键的盘面结论与风险提示。",
  "查一下今天完整的连板天梯、涨停炸板情绪与最新 S/A 级消息面催化。",
  "帮我深度分析贵州茅台或宁德时代的实时走势、基本面排雷与交易计划。",
];

function makeId(prefix: string): string {
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function deriveSessionTitle(entries: CopilotEntry[], fallback: string): string {
  const firstUser = entries.find((e) => e.kind === "message" && e.role === "user");
  if (firstUser && firstUser.kind === "message") {
    const clean = firstUser.content.replace(/\s+/g, " ").trim();
    return clean.length > 22 ? `${clean.slice(0, 22)}…` : clean;
  }
  return fallback || "新对话";
}

/** 清洗从存储恢复的消息：绝不让刷新后的旧消息残留 streaming/running 状态导致永久卡在“思考中”。 */
function sanitizeLoadedEntries(raw: unknown): CopilotEntry[] {
  if (!Array.isArray(raw)) return [];
  const out: CopilotEntry[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const rec = item as CopilotEntry;
    if (rec.kind === "divider") {
      if (typeof rec.label === "string") out.push(rec);
      continue;
    }
    if (rec.kind !== "message") continue;
    if (rec.role === "user") {
      out.push({
        ...rec,
        id: rec.id || makeId("usr"),
      });
      continue;
    }
    const traces = Array.isArray(rec.toolTraces)
      ? rec.toolTraces.map((tr) =>
          tr.status === "running"
            ? { ...tr, status: "stopped" as const, error: tr.error || "会话已重新加载" }
            : tr
        )
      : undefined;
    const steers = Array.isArray(rec.steers)
      ? rec.steers.map((st) => (st.status === "pending" ? { ...st, status: "applied" as const } : st))
      : undefined;
    const wasStreaming = rec.status === "streaming";
    const resolvedStatus: CopilotMessageStatus = wasStreaming
      ? "stopped"
      : rec.status || (rec.content?.trim() ? "done" : "stopped");
    out.push({
      ...rec,
      id: rec.id || makeId("asst"),
      status: resolvedStatus,
      statusMessage: undefined,
      toolTraces: traces,
      steers,
    });
  }
  return out.slice(-MAX_ENTRIES_PER_SESSION);
}

function createEmptySession(pageContext: string, focusSymbol?: string): CopilotSession {
  return {
    id: makeId("sess"),
    title: "新对话",
    updatedAt: Date.now(),
    pageContext,
    focusSymbol,
    entries: [],
  };
}

function compactHistoryContent(text: string, maxChars = 4800): string {
  const clean = text.trim();
  if (clean.length <= maxChars) return clean;
  const headLen = Math.floor(maxChars * 0.72);
  const tailLen = maxChars - headLen - 20;
  return `${clean.slice(0, headLen)}\n…（中间内容已精简）…\n${clean.slice(-Math.max(200, tailLen))}`;
}

export function loadSessionEntries(): CopilotEntry[] {
  try {
    const raw = window.sessionStorage.getItem(SESSION_KEY);
    if (!raw) return [];
    return sanitizeLoadedEntries(JSON.parse(raw));
  } catch {
    return [];
  }
}

function loadPersistedSessions(pageContext: string, focusSymbol?: string): {
  sessions: CopilotSession[];
  activeId: string;
} {
  try {
    const raw = window.localStorage.getItem(SESSIONS_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as { sessions?: CopilotSession[]; activeId?: string };
      if (Array.isArray(parsed.sessions) && parsed.sessions.length > 0) {
        const cleaned = parsed.sessions
          .filter((s) => s && typeof s.id === "string")
          .slice(0, MAX_SESSIONS)
          .map((s) => ({
            ...s,
            entries: sanitizeLoadedEntries(s.entries),
          }));
        if (cleaned.length > 0) {
          const validActive = cleaned.some((s) => s.id === parsed.activeId)
            ? String(parsed.activeId)
            : cleaned[0].id;
          return { sessions: cleaned, activeId: validActive };
        }
      }
    }
  } catch {
    // ignore storage errors
  }

  // 平滑迁移旧版 sessionStorage 对话记录
  const legacyEntries = loadSessionEntries();
  const initial: CopilotSession = {
    id: makeId("sess"),
    title: deriveSessionTitle(legacyEntries, "新对话"),
    updatedAt: Date.now(),
    pageContext,
    focusSymbol,
    entries: legacyEntries,
  };
  return { sessions: [initial], activeId: initial.id };
}

function savePersistedSessions(sessions: CopilotSession[], activeId: string) {
  try {
    const compact = sessions.slice(0, MAX_SESSIONS).map((s) => ({
      ...s,
      entries: s.entries.slice(-MAX_ENTRIES_PER_SESSION),
    }));
    window.localStorage.setItem(
      SESSIONS_STORAGE_KEY,
      JSON.stringify({ sessions: compact, activeId })
    );
  } catch {
    // ignore quota errors
  }
}

export { ToolTraceList };

export function useCopilotDrawerState({ open, onClose, pageContext, focusSymbol = "" }: Props) {
  const width = useSettings((s) => s.copilotWidth);
  const setWidth = useSettings((s) => s.setCopilotWidth);
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [decidingPropId, setDecidingPropId] = useState<string | null>(null);
  const [executingCardIds, setExecutingCardIds] = useState<Record<string, "busy" | "done">>({});
  const executingCardRef = useRef<Set<string>>(new Set());

  const copilotRoute = useCopilotContext((s) => s.route);
  const copilotExtras = useCopilotContext((s) => s.extras);
  const pendingPrompt = useCopilotContext((s) => s.pendingPrompt);
  const consumePendingPrompt = useCopilotContext((s) => s.consumePendingPrompt);
  const setGlobalRunning = useCopilotContext((s) => s.setIsRunning);

  const initialStore = useMemo(() => loadPersistedSessions(pageContext, focusSymbol), []);
  const [sessions, setSessions] = useState<CopilotSession[]>(initialStore.sessions);
  const [activeSessionId, setActiveSessionId] = useState<string>(initialStore.activeId);

  const activeSession = useMemo(
    () => sessions.find((s) => s.id === activeSessionId) || sessions[0],
    [sessions, activeSessionId]
  );
  const entries = activeSession?.entries ?? [];

  const [input, setInput] = useState("");
  const [tier, setTier] = useState<"default" | "fast" | "reasoning">("default");
  const [enableTools, setEnableTools] = useState(true);
  const [streaming, setStreaming] = useState(false);
  const [liveStatusMessage, setLiveStatusMessage] = useState("");
  const [liveElapsedMs, setLiveElapsedMs] = useState(0);
  const [queue, setQueue] = useState<CopilotQueuedMessage[]>([]);
  const [queuePaused, setQueuePaused] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const activeRunIdRef = useRef<string | null>(null);
  const activeAssistantIdRef = useRef<string | null>(null);
  const activeSessionIdRef = useRef<string>(activeSessionId);
  activeSessionIdRef.current = activeSessionId;

  const runStartedAtRef = useRef<number>(0);
  const listRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const prevCtxRef = useRef<string>(`${pageContext}|${focusSymbol}`);
  const resizeCleanupRef = useRef<(() => void) | null>(null);
  const persistTimerRef = useRef<number | undefined>(undefined);
  const stickToBottomRef = useRef(true);

  const sessionsRef = useRef(sessions);
  sessionsRef.current = sessions;
  const entriesRef = useRef(entries);
  entriesRef.current = entries;
  const streamingRef = useRef(streaming);
  streamingRef.current = streaming;
  const queueRef = useRef(queue);
  queueRef.current = queue;

  const updateSessionEntries = useCallback(
    (
      updater: (prev: CopilotEntry[]) => CopilotEntry[],
      targetSessionId?: string
    ) => {
      const sid = targetSessionId ?? activeSessionIdRef.current;
      setSessions((prevSessions) =>
        prevSessions.map((sess) => {
          if (sess.id !== sid) return sess;
          const nextEntries = updater(sess.entries);
          return {
            ...sess,
            entries: nextEntries,
            title: deriveSessionTitle(nextEntries, sess.title || "新对话"),
            updatedAt: Date.now(),
          };
        })
      );
    },
    []
  );

  const setEntries = useCallback(
    (value: CopilotEntry[] | ((prev: CopilotEntry[]) => CopilotEntry[])) => {
      updateSessionEntries((prev) => (typeof value === "function" ? value(prev) : value));
    },
    [updateSessionEntries]
  );

  // 同步运行状态到全局 Store，供 TopBar 在抽屉收起时显示后台运行指示点
  useEffect(() => {
    setGlobalRunning(streaming);
  }, [streaming, setGlobalRunning]);

  // 实时运行耗时计时器（仅流式运行时激活）
  useEffect(() => {
    if (!streaming) return;
    const t = window.setInterval(() => {
      if (runStartedAtRef.current > 0) {
        setLiveElapsedMs(Date.now() - runStartedAtRef.current);
      }
    }, 250);
    return () => window.clearInterval(t);
  }, [streaming]);

  const executeCopilotActionCard = async (card: CopilotActionCardData) => {
    if (executingCardRef.current.has(card.card_id)) return;
    if (executingCardIds[card.card_id] === "busy" || executingCardIds[card.card_id] === "done") {
      return;
    }
    executingCardRef.current.add(card.card_id);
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
          gate_mode_override:
            (p.gate_mode_override as "auto" | "OFFENSIVE" | "STRUCTURAL_DIVERGENCE" | "DEFENSIVE_FREEZE") ||
            "auto",
          ignore_vix_discount: Boolean(p.ignore_vix_discount),
          unlock_strategies: Boolean(p.unlock_strategies),
          max_dist_vwap_override:
            p.max_dist_vwap_override != null ? Number(p.max_dist_vwap_override) : null,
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
      } else if (card.action_type === "batch_add_watchlist") {
        const groupName = p.group_name ? String(p.group_name) : "AI精选";
        const items = Array.isArray(p.items) ? (p.items as Array<Record<string, unknown>>) : [];
        let added = 0;
        let updated = 0;
        const wl = await api.getWatchlist();
        for (const it of items) {
          const sym = String(it.symbol || "").trim();
          if (!sym) continue;
          const existing = wl.items.find(
            (x) => x.symbol === sym && x.group_name === groupName
          );
          if (existing) {
            if (it.note != null || it.alert_above != null || it.alert_below != null) {
              await api.updateWatchlistItem(existing.id, {
                note: it.note != null ? String(it.note) : undefined,
                alert_above: it.alert_above != null ? Number(it.alert_above) : undefined,
                alert_below: it.alert_below != null ? Number(it.alert_below) : undefined,
              });
              updated += 1;
            }
          } else {
            await api.addWatchlist({
              symbol: sym,
              name: it.name ? String(it.name) : "",
              group_name: groupName,
              note: it.note ? String(it.note) : "",
              alert_above: it.alert_above != null ? Number(it.alert_above) : null,
              alert_below: it.alert_below != null ? Number(it.alert_below) : null,
            });
            added += 1;
          }
        }
        queryClient.invalidateQueries({ queryKey: ["watchlist"] });
        setExecutingCardIds((m) => ({ ...m, [card.card_id]: "done" }));
        toast.ok(`已加入自选「${groupName}」：新增 ${added} 只${updated ? `，更新 ${updated} 只` : ""}`);
        return;
      } else if (card.action_type === "adopt_trade_plan") {
        await api.adoptTradePlan({
          symbol: String(p.symbol || card.symbol),
          entry_price: Number(p.entry_price),
          stop_loss: Number(p.stop_loss),
          target_price: p.target_price != null ? Number(p.target_price) : null,
          shares: p.shares != null ? Number(p.shares) : 0,
          thesis: p.thesis ? String(p.thesis) : "",
          strategy_tag: p.strategy_tag ? String(p.strategy_tag) : "AI交易计划",
          add_to_watchlist: p.add_to_watchlist !== false,
          add_to_portfolio: Boolean(p.add_to_portfolio),
          record_journal: p.record_journal !== false,
        });
        queryClient.invalidateQueries({ queryKey: ["watchlist"] });
        queryClient.invalidateQueries({ queryKey: ["portfolio"] });
        queryClient.invalidateQueries({ queryKey: ["daily-review"] });
      } else if (card.action_type === "upsert_simulated_position") {
        await api.upsertPortfolioPosition({
          symbol: String(p.symbol || card.symbol),
          shares: Number(p.shares),
          avg_cost: Number(p.avg_cost),
          stop_loss: p.stop_loss != null ? Number(p.stop_loss) : null,
          target_price: p.target_price != null ? Number(p.target_price) : null,
          theme: p.theme ? String(p.theme) : "",
          thesis: p.thesis ? String(p.thesis) : "",
        });
        queryClient.invalidateQueries({ queryKey: ["portfolio"] });
      } else if (card.action_type === "record_trade_journal") {
        await api.createJournalEntry(p);
        queryClient.invalidateQueries({ queryKey: ["daily-review"] });
      } else if (card.action_type === "save_daily_review_note") {
        await api.saveReviewNote({
          trade_date: String(p.trade_date || new Date().toISOString().slice(0, 10)),
          user_note: String(p.user_note || ""),
        });
        queryClient.invalidateQueries({ queryKey: ["daily-review"] });
      } else if (card.action_type === "delete_custom_strategy") {
        await api.deleteCustomStrategy(String(p.strategy_id || ""));
        queryClient.invalidateQueries({ queryKey: ["screener-strategies"] });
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
    } finally {
      executingCardRef.current.delete(card.card_id);
    }
  };

  const finalizeRunningTraces = useCallback(
    (
      reason: string,
      targetStatus: "error" | "stopped" = "stopped",
      targetId?: string | null,
      targetSessionId?: string
    ) => {
      const lookupId = targetId ?? activeAssistantIdRef.current;
      updateSessionEntries((prev) => {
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
        if (target.kind !== "message") return prev;
        const patchedTraces = target.toolTraces?.map((t) =>
          t.status === "running" ? { ...t, status: targetStatus, error: reason } : t
        );
        const next = [...prev];
        next[idx] = {
          ...target,
          toolTraces: patchedTraces,
        };
        return next;
      }, targetSessionId);
    },
    [updateSessionEntries]
  );

  useEffect(() => {
    return () => {
      const rid = activeRunIdRef.current;
      if (rid) {
        void api.stopCopilotRun(rid).catch(() => {});
      }
      abortRef.current?.abort();
      resizeCleanupRef.current?.();
      window.clearTimeout(persistTimerRef.current);
      setGlobalRunning(false);
      savePersistedSessions(sessionsRef.current, activeSessionIdRef.current);
    };
  }, [setGlobalRunning]);

  // 防抖持久化多会话到 localStorage
  useEffect(() => {
    window.clearTimeout(persistTimerRef.current);
    const delay = streaming ? 700 : 120;
    persistTimerRef.current = window.setTimeout(() => {
      savePersistedSessions(sessions, activeSessionId);
    }, delay);
  }, [sessions, activeSessionId, streaming]);

  // 当页面或焦点标的变化且已有对话历史时，插入上下文切换分隔线
  useEffect(() => {
    const nextCtx = `${pageContext}|${focusSymbol}`;
    if (prevCtxRef.current === nextCtx) return;
    prevCtxRef.current = nextCtx;
    updateSessionEntries((prev) => {
      const hasMessages = prev.some((e) => e.kind === "message");
      if (!hasMessages) return prev;
      const label = `上下文已切换至 · ${pageContext}${focusSymbol ? ` · ${focusSymbol}` : ""}`;
      const last = prev[prev.length - 1];
      if (last?.kind === "divider") {
        return [...prev.slice(0, -1), { kind: "divider", label }];
      }
      return [...prev, { kind: "divider", label }];
    });
  }, [pageContext, focusSymbol, updateSessionEntries]);

  // 仅当用户贴近底部时自动跟随滚动，允许流式期间自由回看历史
  useEffect(() => {
    const el = listRef.current;
    if (el && open && stickToBottomRef.current) {
      el.scrollTop = el.scrollHeight;
    }
  }, [entries, open]);

  // 自适应调整输入框高度（最多 5 行）
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(120, Math.max(32, el.scrollHeight))}px`;
  }, [input, open]);

  const quickQuestions = useMemo(
    () => CONTEXT_PROMPTS[pageContext] || DEFAULT_PROMPTS,
    [pageContext]
  );

  const runCopilotStream = useCallback(
    async ({
      question,
      history,
      assistantId,
      sessionId,
      continueFrom,
      cachedToolContext,
    }: {
      question: string;
      history: CopilotHistoryItem[];
      assistantId: string;
      sessionId: string;
      continueFrom?: string;
      cachedToolContext?: Array<{ tool: string; label?: string; summary?: string }>;
    }) => {
      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;

      const runId = makeId("run");
      activeRunIdRef.current = runId;
      activeAssistantIdRef.current = assistantId;
      runStartedAtRef.current = Date.now();
      setLiveElapsedMs(0);
      setLiveStatusMessage(continueFrom ? "正在续写剩余分析…" : "正在连接 AI 引擎…");
      setStreaming(true);

      const liveCtx = collectLivePageState(
        queryClient,
        location.pathname,
        pageContext,
        focusSymbol,
        { route: copilotRoute, extras: copilotExtras }
      );

      const updateAssistant = (
        updater: (
          msg: Extract<CopilotEntry, { kind: "message" }>
        ) => Extract<CopilotEntry, { kind: "message" }>
      ) => {
        updateSessionEntries((prev) => {
          const idx = prev.findIndex(
            (e) => e.kind === "message" && e.role === "assistant" && e.id === assistantId
          );
          if (idx < 0) return prev;
          const target = prev[idx];
          if (target.kind !== "message") return prev;
          const next = [...prev];
          next[idx] = updater(target);
          return next;
        }, sessionId);
      };

      try {
        await streamCopilotChat(
          {
            question: question.slice(0, 1950),
            page_context: pageContext,
            focus_symbol: liveCtx.focusSymbol,
            tier,
            history,
            page_state: liveCtx.pageState,
            enable_tools: enableTools,
            run_id: runId,
            continue_from: continueFrom ? continueFrom.slice(-7200) : undefined,
            cached_tool_context: cachedToolContext?.length ? cachedToolContext : undefined,
          },
          {
            onMeta: (meta) => {
              if (meta.run_id) activeRunIdRef.current = meta.run_id;
              updateAssistant((last) => ({
                ...last,
                model: meta.model,
              }));
            },
            onStatus: (ev) => {
              if (ev.message) setLiveStatusMessage(ev.message);
              updateAssistant((last) => ({
                ...last,
                statusMessage: ev.message,
              }));
            },
            onReasoning: (chunk) => {
              setLiveStatusMessage("模型深度思考中…");
              updateAssistant((last) => ({
                ...last,
                reasoning: (last.reasoning || "") + chunk,
                statusMessage: "模型深度思考中…",
              }));
            },
            onSteerApplied: (message) => {
              setLiveStatusMessage("已吸收实时补充指令，继续推演…");
              updateAssistant((last) => {
                const prevSteers = last.steers || [];
                let matched = false;
                const nextSteers: CopilotSteerNote[] = prevSteers.map((st) => {
                  if (!matched && st.status === "pending" && st.message === message) {
                    matched = true;
                    return { ...st, status: "applied" };
                  }
                  return st;
                });
                if (!matched) {
                  nextSteers.push({
                    id: makeId("steer"),
                    message,
                    status: "applied",
                    createdAt: Date.now(),
                  });
                }
                return { ...last, steers: nextSteers };
              });
            },
            onToolStart: (ev) => {
              setLiveStatusMessage(`正在调取：${ev.label}…`);
              updateAssistant((last) => ({
                ...last,
                statusMessage: `正在调取：${ev.label}…`,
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
              updateAssistant((last) => {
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
              updateAssistant((last) => {
                const prevCards = last.proposalCards || [];
                if (prevCards.some((c) => c.proposal_id === card.proposal_id)) return last;
                return { ...last, proposalCards: [...prevCards, card] };
              });
            },
            onActionCard: (card) => {
              updateAssistant((last) => {
                const prevCards = last.actionCards || [];
                if (prevCards.some((c) => c.card_id === card.card_id)) return last;
                return { ...last, actionCards: [...prevCards, card] };
              });
            },
            onStrategySaved: (strategy) => {
              void queryClient.invalidateQueries({ queryKey: ["screener-strategies"] });
              toast.ok(
                strategy.updated
                  ? `AI 助手已更新自定义策略「${strategy.name}」`
                  : `AI 助手已自动添加至「我的自定义策略库」：${strategy.name}`
              );
              updateAssistant((last) => {
                const prevList = last.savedStrategies || [];
                const idx = prevList.findIndex((s) => s.strategy_id === strategy.strategy_id);
                const nextList =
                  idx >= 0
                    ? [...prevList.slice(0, idx), strategy, ...prevList.slice(idx + 1)]
                    : [...prevList, strategy];
                return { ...last, savedStrategies: nextList };
              });
            },
            onDynamicGroupSaved: (group) => {
              void queryClient.invalidateQueries({ queryKey: ["dynamic-watchlist-groups"] });
              toast.ok(
                `已添加自选动态分组「${group.name}」· 当前命中 ${group.last_matched_count} 只`
              );
              updateAssistant((last) => {
                const prevList = last.savedDynamicGroups || [];
                const idx = prevList.findIndex((g) => g.group_id === group.group_id);
                const nextList =
                  idx >= 0
                    ? [...prevList.slice(0, idx), group, ...prevList.slice(idx + 1)]
                    : [...prevList, group];
                return { ...last, savedDynamicGroups: nextList };
              });
            },
            onDelta: (chunk) => {
              setLiveStatusMessage("正在生成分析结论…");
              updateAssistant((last) => ({
                ...last,
                content: last.content + chunk,
                statusMessage: undefined,
              }));
            },
            onDone: (info) => {
              if (abortRef.current !== ctrl) return;
              const elapsed =
                runStartedAtRef.current > 0 ? Date.now() - runStartedAtRef.current : 0;
              const stopped = Boolean(info?.stopped);
              if (stopped) {
                finalizeRunningTraces("已停止", "stopped", assistantId, sessionId);
              }
              updateAssistant((last) => ({
                ...last,
                mode: info?.mode || last.mode,
                status: stopped ? "stopped" : "done",
                finishReason: info?.finish_reason || (stopped ? "stopped" : "stop"),
                statusMessage: undefined,
                elapsedMs: (last.elapsedMs || 0) + elapsed,
              }));
              activeRunIdRef.current = null;
              activeAssistantIdRef.current = null;
              setLiveStatusMessage("");
              setStreaming(false);
            },
            onError: (msg) => {
              if (abortRef.current !== ctrl) return;
              const elapsed =
                runStartedAtRef.current > 0 ? Date.now() - runStartedAtRef.current : 0;
              finalizeRunningTraces("连接中断", "error", assistantId, sessionId);
              updateAssistant((last) => ({
                ...last,
                status: "error",
                errorMessage: msg,
                statusMessage: undefined,
                elapsedMs: (last.elapsedMs || 0) + elapsed,
              }));
              if (queueRef.current.length > 0) {
                setQueuePaused(true);
              }
              activeRunIdRef.current = null;
              activeAssistantIdRef.current = null;
              setLiveStatusMessage("");
              setStreaming(false);
            },
          },
          ctrl.signal
        );
      } catch (err) {
        if (abortRef.current !== ctrl) return;
        if ((err as Error).name !== "AbortError") {
          const msg = (err as Error).message || "流式连接异常中断";
          finalizeRunningTraces("连接中断", "error", assistantId, sessionId);
          updateAssistant((last) => ({
            ...last,
            status: "error",
            errorMessage: msg,
            statusMessage: undefined,
          }));
          activeRunIdRef.current = null;
          activeAssistantIdRef.current = null;
          setLiveStatusMessage("");
          setStreaming(false);
        }
      }
    },
    [
      queryClient,
      location.pathname,
      pageContext,
      focusSymbol,
      copilotRoute,
      copilotExtras,
      tier,
      enableTools,
      updateSessionEntries,
      finalizeRunningTraces,
    ]
  );

  const stopGeneration = useCallback(
    (opts?: { keepQueue?: boolean }) => {
      const keepQueue = opts?.keepQueue ?? true;
      const rid = activeRunIdRef.current;
      const asstId = activeAssistantIdRef.current;
      const sid = activeSessionIdRef.current;
      const elapsed = runStartedAtRef.current > 0 ? Date.now() - runStartedAtRef.current : 0;

      if (rid) {
        void api.stopCopilotRun(rid).catch(() => {});
      }
      abortRef.current?.abort();
      abortRef.current = null;

      if (asstId) {
        finalizeRunningTraces("已手动停止", "stopped", asstId, sid);
        updateSessionEntries((prev) => {
          const idx = prev.findIndex(
            (e) => e.kind === "message" && e.role === "assistant" && e.id === asstId
          );
          if (idx < 0) return prev;
          const target = prev[idx];
          if (target.kind !== "message") return prev;
          const next = [...prev];
          next[idx] = {
            ...target,
            status: "stopped",
            finishReason: "stopped",
            statusMessage: undefined,
            elapsedMs: (target.elapsedMs || 0) + elapsed,
          };
          return next;
        }, sid);
      }

      if (!keepQueue) {
        setQueue([]);
        setQueuePaused(false);
      } else if (queueRef.current.length > 0) {
        setQueuePaused(true);
      }

      activeRunIdRef.current = null;
      activeAssistantIdRef.current = null;
      setLiveStatusMessage("");
      setStreaming(false);
    },
    [finalizeRunningTraces, updateSessionEntries]
  );

  const buildHistoryBeforeIndex = (list: CopilotEntry[], exclusiveIndex: number): CopilotHistoryItem[] =>
    list
      .slice(0, exclusiveIndex)
      .filter(
        (e): e is Extract<CopilotEntry, { kind: "message" }> =>
          e.kind === "message" && Boolean(e.content.trim())
      )
      .slice(-10)
      .map((m) => ({ role: m.role, content: compactHistoryContent(m.content) }));

  const sendQuestion = useCallback(
    async (rawQ: string) => {
      const q = rawQ.trim();
      if (!q || streamingRef.current) return;

      const sid = activeSessionIdRef.current;
      const currentEntries = entriesRef.current;
      const history = buildHistoryBeforeIndex(currentEntries, currentEntries.length);

      const userId = makeId("usr");
      const assistantId = makeId("asst");
      stickToBottomRef.current = true;
      setInput("");

      updateSessionEntries(
        (prev) => [
          ...prev,
          { kind: "message", id: userId, role: "user", content: q, createdAt: Date.now() },
          {
            kind: "message",
            id: assistantId,
            role: "assistant",
            content: "",
            prompt: q,
            status: "streaming",
            statusMessage: "正在分析意图与规划数据调用…",
            toolTraces: [],
            steers: [],
            createdAt: Date.now(),
          },
        ],
        sid
      );

      await runCopilotStream({
        question: q,
        history,
        assistantId,
        sessionId: sid,
      });
    },
    [runCopilotStream, updateSessionEntries]
  );

  const sendQuestionRef = useRef(sendQuestion);
  sendQuestionRef.current = sendQuestion;

  // 实时插话（Codex 风格：在当前运行中直接注入补充/纠偏内容；若恰好收尾则自动转入下一轮不丢失）
  const steerActiveRun = useCallback(
    async (rawText: string) => {
      const text = rawText.trim();
      if (!text) return;

      if (!streamingRef.current) {
        await sendQuestionRef.current(text);
        return;
      }

      setInput("");
      const runId = activeRunIdRef.current;
      const asstId = activeAssistantIdRef.current;
      const sid = activeSessionIdRef.current;

      if (!runId || !asstId) {
        setQueuePaused(false);
        setQueue((prev) => [{ id: makeId("q"), text, createdAt: Date.now() }, ...prev]);
        return;
      }

      const steerId = makeId("steer");
      updateSessionEntries((prev) => {
        const idx = prev.findIndex(
          (e) => e.kind === "message" && e.role === "assistant" && e.id === asstId
        );
        if (idx < 0) return prev;
        const target = prev[idx];
        if (target.kind !== "message") return prev;
        const next = [...prev];
        next[idx] = {
          ...target,
          steers: [
            ...(target.steers || []),
            { id: steerId, message: text, status: "pending", createdAt: Date.now() },
          ],
        };
        return next;
      }, sid);

      try {
        const res = await api.steerCopilotRun(runId, text);
        if (res.accepted) {
          toast.ok("已实时提交补充指令，将在下一阶段生效", { durationMs: 2200 });
          return;
        }
      } catch {
        // 回退至队列确保消息不丢失
      }

      // 若原运行刚刚结束未能注入，移除 pending 标记并立即作为下一轮执行
      updateSessionEntries((prev) => {
        const idx = prev.findIndex(
          (e) => e.kind === "message" && e.role === "assistant" && e.id === asstId
        );
        if (idx < 0) return prev;
        const target = prev[idx];
        if (target.kind !== "message") return prev;
        const next = [...prev];
        next[idx] = {
          ...target,
          steers: (target.steers || []).filter((s) => s.id !== steerId),
        };
        return next;
      }, sid);

      if (!streamingRef.current) {
        await sendQuestionRef.current(text);
      } else {
        setQueuePaused(false);
        setQueue((prev) => [{ id: makeId("q"), text, createdAt: Date.now() }, ...prev]);
      }
    },
    [updateSessionEntries]
  );

  const enqueueMessage = useCallback((rawText: string) => {
    const text = rawText.trim();
    if (!text) return;
    setInput("");
    if (!streamingRef.current) {
      void sendQuestionRef.current(text);
      return;
    }
    setQueuePaused(false);
    setQueue((prev) => [...prev, { id: makeId("q"), text, createdAt: Date.now() }]);
    toast.ok("已加入待发送队列，当前轮完成后自动执行", { durationMs: 2000 });
  }, []);

  const promoteQueueItem = useCallback(
    (queueId: string) => {
      const target = queueRef.current.find((q) => q.id === queueId);
      if (!target) return;
      setQueue((prev) => prev.filter((q) => q.id !== queueId));
      void steerActiveRun(target.text);
    },
    [steerActiveRun]
  );

  const editQueueItem = useCallback((queueId: string) => {
    const target = queueRef.current.find((q) => q.id === queueId);
    if (!target) return;
    setQueue((prev) => prev.filter((q) => q.id !== queueId));
    setInput(target.text);
    textareaRef.current?.focus();
  }, []);

  const removeQueueItem = useCallback((queueId: string) => {
    setQueue((prev) => prev.filter((q) => q.id !== queueId));
  }, []);

  const clearQueue = useCallback(() => {
    setQueue([]);
    setQueuePaused(false);
  }, []);

  const resumeQueue = useCallback(() => {
    setQueuePaused(false);
  }, []);

  // 自动消费待发送队列（仅在非流式且未暂停时弹出首项执行）
  useEffect(() => {
    if (streaming || queuePaused || queue.length === 0) return;
    const [nextItem, ...rest] = queue;
    setQueue(rest);
    void sendQuestionRef.current(nextItem.text);
  }, [streaming, queuePaused, queue]);

  // 续写被停止、中断或长度截断的助手回复（复用已拉取工具摘要，原气泡无缝续写）
  const continueMessage = useCallback(
    async (assistantId: string) => {
      if (streamingRef.current) return;
      const sid = activeSessionIdRef.current;
      const list = entriesRef.current;
      const idx = list.findIndex(
        (e) => e.kind === "message" && e.role === "assistant" && e.id === assistantId
      );
      if (idx < 0) return;
      const target = list[idx];
      if (target.kind !== "message") return;

      // 查找对应的用户提问及其之前的历史记录
      let promptIdx = idx;
      let question = (target.prompt || "").trim();
      for (let i = idx - 1; i >= 0; i--) {
        const prev = list[i];
        if (prev.kind === "message" && prev.role === "user") {
          promptIdx = i;
          if (!question) question = prev.content.trim();
          break;
        }
      }
      if (!question) return;

      const history = buildHistoryBeforeIndex(list, promptIdx);
      const cachedToolContext = (target.toolTraces || [])
        .filter((tr) => tr.status === "done")
        .map((tr) => ({
          tool: tr.tool,
          label: tr.label,
          summary: tr.summary || "",
        }));
      const continueFrom = target.content.trim();

      stickToBottomRef.current = true;
      updateSessionEntries((prev) => {
        const next = [...prev];
        const cur = next[idx];
        if (!cur || cur.kind !== "message") return prev;
        next[idx] = {
          ...cur,
          status: "streaming",
          errorMessage: undefined,
          finishReason: undefined,
          statusMessage: continueFrom ? "正在紧接断点续写分析…" : "正在继续执行分析…",
        };
        return next;
      }, sid);

      await runCopilotStream({
        question,
        history,
        assistantId,
        sessionId: sid,
        continueFrom: continueFrom || undefined,
        cachedToolContext,
      });
    },
    [runCopilotStream, updateSessionEntries]
  );

  // 重新生成指定助手回复（截断该条之后的历史，干净重跑）
  const regenerateMessage = useCallback(
    async (assistantId: string) => {
      if (streamingRef.current) return;
      const sid = activeSessionIdRef.current;
      const list = entriesRef.current;
      const idx = list.findIndex(
        (e) => e.kind === "message" && e.role === "assistant" && e.id === assistantId
      );
      if (idx < 0) return;
      const target = list[idx];
      if (target.kind !== "message") return;

      let promptIdx = idx;
      let question = (target.prompt || "").trim();
      for (let i = idx - 1; i >= 0; i--) {
        const prev = list[i];
        if (prev.kind === "message" && prev.role === "user") {
          promptIdx = i;
          if (!question) question = prev.content.trim();
          break;
        }
      }
      if (!question) return;

      const history = buildHistoryBeforeIndex(list, promptIdx);
      const newAsstId = makeId("asst");
      stickToBottomRef.current = true;

      updateSessionEntries(
        (prev) => [
          ...prev.slice(0, idx),
          {
            kind: "message",
            id: newAsstId,
            role: "assistant",
            content: "",
            prompt: question,
            status: "streaming",
            statusMessage: "正在重新生成分析…",
            toolTraces: [],
            steers: [],
            createdAt: Date.now(),
          },
        ],
        sid
      );

      await runCopilotStream({
        question,
        history,
        assistantId: newAsstId,
        sessionId: sid,
      });
    },
    [runCopilotStream, updateSessionEntries]
  );

  // 编辑任意一条用户消息并从该节点重新分叉生成
  const editAndResendUserMessage = useCallback(
    async (entryIndex: number, newText: string) => {
      const q = newText.trim();
      if (!q || streamingRef.current) return;
      const sid = activeSessionIdRef.current;
      const list = entriesRef.current;
      if (entryIndex < 0 || entryIndex >= list.length) return;

      const history = buildHistoryBeforeIndex(list, entryIndex);
      const userId = makeId("usr");
      const assistantId = makeId("asst");
      stickToBottomRef.current = true;

      updateSessionEntries(
        (prev) => [
          ...prev.slice(0, entryIndex),
          { kind: "message", id: userId, role: "user", content: q, createdAt: Date.now() },
          {
            kind: "message",
            id: assistantId,
            role: "assistant",
            content: "",
            prompt: q,
            status: "streaming",
            statusMessage: "正在按新问题重新分析…",
            toolTraces: [],
            steers: [],
            createdAt: Date.now(),
          },
        ],
        sid
      );

      await runCopilotStream({
        question: q,
        history,
        assistantId,
        sessionId: sid,
      });
    },
    [runCopilotStream, updateSessionEntries]
  );

  const deleteEntryAt = useCallback(
    (entryIndex: number) => {
      if (streamingRef.current) return;
      updateSessionEntries((prev) => prev.filter((_, i) => i !== entryIndex));
    },
    [updateSessionEntries]
  );

  // 多会话管理
  const createNewSession = useCallback(() => {
    if (streamingRef.current) {
      stopGeneration({ keepQueue: false });
    }
    const fresh = createEmptySession(pageContext, focusSymbol);
    setSessions((prev) => [fresh, ...prev].slice(0, MAX_SESSIONS));
    setActiveSessionId(fresh.id);
    setQueue([]);
    setQueuePaused(false);
    setInput("");
  }, [pageContext, focusSymbol, stopGeneration]);

  const switchSession = useCallback(
    (targetId: string) => {
      if (targetId === activeSessionIdRef.current) return;
      if (streamingRef.current) {
        stopGeneration({ keepQueue: false });
      }
      setActiveSessionId(targetId);
      setQueue([]);
      setQueuePaused(false);
    },
    [stopGeneration]
  );

  const deleteSession = useCallback(
    (targetId: string) => {
      if (targetId === activeSessionIdRef.current && streamingRef.current) {
        stopGeneration({ keepQueue: false });
      }
      setSessions((prev) => {
        const remaining = prev.filter((s) => s.id !== targetId);
        if (remaining.length === 0) {
          const fresh = createEmptySession(pageContext, focusSymbol);
          setActiveSessionId(fresh.id);
          return [fresh];
        }
        if (targetId === activeSessionIdRef.current) {
          setActiveSessionId(remaining[0].id);
        }
        return remaining;
      });
    },
    [pageContext, focusSymbol, stopGeneration]
  );

  const clearCurrentSession = useCallback(() => {
    if (streamingRef.current) {
      stopGeneration({ keepQueue: false });
    }
    setEntries([]);
    setQueue([]);
    setQueuePaused(false);
  }, [setEntries, stopGeneration]);

  const exportCurrentSessionMarkdown = useCallback(() => {
    const msgs = entriesRef.current.filter(
      (e): e is Extract<CopilotEntry, { kind: "message" }> => e.kind === "message"
    );
    if (msgs.length === 0) {
      toast.info("当前会话暂无可导出的内容");
      return;
    }
    const now = new Date();
    const stamp = `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}${String(now.getDate()).padStart(2, "0")}-${String(now.getHours()).padStart(2, "0")}${String(now.getMinutes()).padStart(2, "0")}`;
    const lines: string[] = [
      `# AlphaPulse AI 投研对话记录`,
      `- 导出时间：${now.toLocaleString("zh-CN")}`,
      `- 页面上下文：${pageContext}${focusSymbol ? ` · ${focusSymbol}` : ""}`,
      "",
    ];
    for (const m of msgs) {
      if (m.role === "user") {
        lines.push(`## 用户提问`, "", m.content, "");
      } else {
        const toolCount = (m.toolTraces || []).filter((t) => t.status === "done").length;
        lines.push(
          `## AI 助手回复${toolCount > 0 ? `（调用 ${toolCount} 项真实数据）` : ""}`,
          "",
          m.content || "（无正文）",
          ""
        );
      }
    }
    const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `alphapulse-ai-${stamp}.md`;
    a.click();
    URL.revokeObjectURL(url);
    toast.ok("已导出 Markdown 投研记录");
  }, [pageContext, focusSymbol]);

  // 响应外部跨组件发起的「一键问 AI」（空闲时立即执行，运行中自动加入队列不丢失）
  useEffect(() => {
    if (!open || !pendingPrompt) return;
    const prompt = consumePendingPrompt();
    if (!prompt) return;
    if (streamingRef.current) {
      setQueuePaused(false);
      setQueue((prev) => [...prev, { id: makeId("q"), text: prompt, createdAt: Date.now() }]);
      toast.ok("当前任务运行中，已将提问加入待发送队列", { durationMs: 2200 });
    } else {
      void sendQuestionRef.current(prompt);
    }
  }, [open, pendingPrompt, consumePendingPrompt]);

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

  // 计算最新助手消息是否可一键继续（已停止 / 连接中断 / 长度截断 / 空正文）
  const lastAssistantMeta = useMemo(() => {
    for (let i = entries.length - 1; i >= 0; i--) {
      const e = entries[i];
      if (e.kind === "message" && e.role === "assistant" && e.id) {
        const isTruncated = e.finishReason === "length";
        const isStopped = e.status === "stopped";
        const isError = e.status === "error";
        const isEmptyDone = e.status !== "streaming" && !e.content.trim();
        const canContinue = isStopped || isError || isTruncated || isEmptyDone;
        let label = "";
        if (isStopped) label = "已手动停止，可无缝续写或重新生成";
        else if (isError) label = `连接中断：${e.errorMessage || "请重试或继续"}`;
        else if (isTruncated) label = "模型触及单次输出上限，内容尚未写完";
        else if (isEmptyDone) label = "上一轮未输出正文，可点击继续或重试";
        return { id: e.id, canContinue, label };
      }
    }
    return { id: "", canContinue: false, label: "" };
  }, [entries]);

  const lastUserPrompt = useMemo(() => {
    for (let i = entries.length - 1; i >= 0; i--) {
      const e = entries[i];
      if (e.kind === "message" && e.role === "user") return e.content;
    }
    return "";
  }, [entries]);

  const pendingSteerCount = useMemo(() => {
    const asstId = activeAssistantIdRef.current;
    if (!streaming || !asstId) return 0;
    const target = entries.find(
      (e) => e.kind === "message" && e.role === "assistant" && e.id === asstId
    );
    if (!target || target.kind !== "message") return 0;
    return (target.steers || []).filter((s) => s.status === "pending").length;
  }, [entries, streaming]);

  const hasAnyMessage = entries.some((e) => e.kind === "message");

  return {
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
    setEntries,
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
    startResize,
    hasAnyMessage,
    lastAssistantMeta,
    lastUserPrompt,
  } as const;
}
