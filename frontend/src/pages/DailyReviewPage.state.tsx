import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useBlocker, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useBatchIntradayCurves } from "../hooks/useBatchIntradayCurves";
import { api, streamDailyReviewAI } from "../lib/api";
import type { DailyReviewResponse } from "../types/market";
import { validateSymbolCode } from "../lib/validation";
import { toast } from "../stores/toast";

const MISTAKE_TAGS = [
  "严守纪律",
  "知行合一",
  "追高打板",
  "逆势抄底",
  "卖飞主升",
  "未守止损",
  "情绪上头",
  "仓位失控",
];

const ENTRY_PATTERNS = [
  "打板",
  "接力",
  "半路",
  "弱转强",
  "核心低吸",
  "反核",
  "尾盘先手",
  "观察",
];

export { MISTAKE_TAGS, ENTRY_PATTERNS };

export function useDailyReviewPageState() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [pendingDate, setPendingDate] = useState("");
  const [availableDates, setAvailableDates] = useState<string[]>([]);
  const [selectedDate, setSelectedDate] = useState<string>("");
  // 仅当用户主动点击切换历史日期时才更新，确保首屏所有子面板与主复盘接口完全并行启动且不触发二次重复请求
  const [userPickedDate, setUserPickedDate] = useState<string>("");
  const [note, setNote] = useState("");
  const [cleanNote, setCleanNote] = useState("");
  const noteRequestPending = useRef(false);
  const journalRequestPending = useRef(false);
  const [savingNote, setSavingNote] = useState(false);
  const [savedAt, setSavedAt] = useState("");
  const [capturingSnapshot, setCapturingSnapshot] = useState(false);
  const [pushing, setPushing] = useState(false);

  const [aiText, setAiText] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [tier, setTier] = useState<"default" | "fast" | "reasoning">("default");

  // 交易日志/错题本表单与行内编辑（v5.0）
  const [jSymbol, setJSymbol] = useState("");
  const [jDirection, setJDirection] = useState<"buy" | "sell" | "observe">("observe");
  const [jPattern, setJPattern] = useState("打板");
  const [jTag, setJTag] = useState("严守纪律");
  const [jPnl, setJPnl] = useState("");
  const [jReflection, setJReflection] = useState("");
  const [jPlan, setJPlan] = useState("");
  const [editingJournalId, setEditingJournalId] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState<{
    direction: "buy" | "sell" | "observe";
    entry_pattern: string;
    mistake_tag: string;
    pnl_pct: string;
    reflection: string;
    next_plan: string;
  } | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const [draftDate, setDraftDate] = useState("");
  const currentReviewRef = useRef("");

  const reviewQuery = useQuery({
    queryKey: ["daily-review", selectedDate],
    queryFn: ({ signal }) => api.getDailyReview(selectedDate || undefined, { signal }),
  });

  // 精确日期的交互只能消费该日期的响应。无归档时不保留上一日的可写表单。
  const response = reviewQuery.data;
  const data = !selectedDate || response?.trade_date === selectedDate ? response : undefined;
  const loadedDate = data?.trade_date ?? "";
  const canEdit = Boolean(loadedDate && loadedDate === draftDate);

  // 批量加载「次日竞价锚定观察池」与「昨日观察池实盘兑现追踪」个股 1m 分时曲线
  const reviewPoolSymbols = useMemo(() => {
    const syms: string[] = [];
    for (const w of data?.next_day_watch_pool || []) syms.push(w.symbol);
    for (const rw of data?.prev_watch_pool_realization?.items || []) syms.push(rw.symbol);
    return syms;
  }, [data]);

  const { seriesMap: reviewPoolCurves, isLoading: reviewCurvesLoading } = useBatchIntradayCurves(
    reviewPoolSymbols,
    {
      tradeDate: loadedDate || undefined,
      enabled: Boolean(loadedDate && reviewPoolSymbols.length > 0),
    }
  );

  const stopAI = useCallback(() => {
    const prior = abortRef.current;
    abortRef.current = null;
    prior?.abort();
    setStreaming(false);
  }, []);

  useEffect(() => () => abortRef.current?.abort(), []);

  useEffect(() => {
    currentReviewRef.current = loadedDate;
    if (!data || draftDate === loadedDate) return;
    // 首次打开时确定交易日，避免标签页恢复时默认日期自动跨日替换草稿。
    if (!selectedDate) {
      queryClient.setQueryData(["daily-review", loadedDate], data);
      setSelectedDate(loadedDate);
    }
    if (data.available_dates) setAvailableDates(data.available_dates);
    setDraftDate(loadedDate);
    setNote(data.user_note || "");
    setCleanNote(data.user_note || "");
    setAiText(data.ai_summary || "");
    setSavedAt("");
  }, [data, draftDate, loadedDate, queryClient, selectedDate]);

  const patchReviewCache = useCallback(async (
    date: string,
    change: Partial<Pick<DailyReviewResponse, "user_note" | "ai_summary">>
  ) => {
    const opts = {
      predicate: (query: { queryKey: readonly unknown[] }) =>
        query.queryKey[0] === "daily-review" &&
        (query.queryKey[1] === date || query.queryKey[1] === ""),
    };
    // 旧读取不能在保存完成后把缓存覆盖回较早版本。
    await queryClient.cancelQueries(opts);
    queryClient.setQueriesData<DailyReviewResponse>(opts, (existing) =>
      existing?.trade_date === date ? { ...existing, ...change } : existing
    );
  }, [queryClient]);

  const changeDate = (date: string) => {
    setPendingDate("");
    stopAI();
    currentReviewRef.current = "";
    setDraftDate("");
    setJSymbol("");
    setJPnl("");
    setJReflection("");
    setJPlan("");
    setSelectedDate(date);
    setUserPickedDate(date);
  };

  const isDirty = canEdit && note !== cleanNote;
  const requestDate = (date: string) => {
    if (!date || date === (selectedDate || loadedDate) || noteRequestPending.current || journalRequestPending.current || pushing) return;
    if (isDirty) {
      setPendingDate(date);
      return;
    }
    changeDate(date);
  };

  // 未保存离开拦截（Data Router 原生支持）
  const blocker = useBlocker(isDirty);

  useEffect(() => {
    if (!isDirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [isDirty]);

  const handleSaveNote = useCallback(async () => {
    if (!canEdit || noteRequestPending.current) return false;
    const date = loadedDate;
    noteRequestPending.current = true;
    setSavingNote(true);
    try {
      await api.saveReviewNote({
        trade_date: date,
        user_note: note,
      });
      await patchReviewCache(date, { user_note: note });
      void queryClient.invalidateQueries({ queryKey: ["review-calendar"] });
      const nowStr = new Date().toLocaleTimeString("zh-CN", { hour12: false });
      setCleanNote(note);
      setSavedAt(nowStr);
      toast.ok(`复盘手记已保存 (${nowStr})`, { durationMs: 2200 });
      return true;
    } catch (err) {
      toast.error((err as Error).message || "保存复盘手记失败");
      return false;
    } finally {
      noteRequestPending.current = false;
      setSavingNote(false);
    }
  }, [canEdit, loadedDate, note, patchReviewCache, queryClient]);

  // 页面级 Ctrl+S / Cmd+S 保存手记
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        void handleSaveNote();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handleSaveNote]);

  const handlePushCard = async () => {
    if (!canEdit || pushing) return;
    setPushing(true);
    try {
      const res = await api.pushDailyReview(loadedDate);
      const okCnt = res.results.filter((r) => r.status === "success").length;
      if (okCnt > 0) {
        toast.ok(`复盘简报推送完成：成功 ${okCnt} / ${res.results.length} 个渠道`);
      } else {
        toast.error(`复盘推送未成功（0 / ${res.results.length}），请检查「推送通道」配置`);
      }
    } catch (err) {
      toast.error((err as Error).message || "推送失败");
    } finally {
      setPushing(false);
    }
  };

  const handleStartAI = async () => {
    if (!canEdit) return;
    const date = loadedDate;
    abortRef.current?.abort();
    let summary = "";
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setStreaming(true);
    setAiText("");

    try {
      await streamDailyReviewAI(
        { trade_date: date, tier },
        {
          onDelta: (chunk) => {
            if (abortRef.current !== ctrl) return;
            summary += chunk;
            setAiText(summary);
          },
          onDone: () => {
            if (abortRef.current !== ctrl) return;
            if (summary.trim()) void patchReviewCache(date, { ai_summary: summary.trim() });
            setStreaming(false);
          },
          onError: (msg) => {
            if (abortRef.current !== ctrl) return;
            setAiText(data?.ai_summary || "");
            toast.error(msg);
            setStreaming(false);
          },
        },
        ctrl.signal
      );
    } catch (err) {
      if (abortRef.current !== ctrl) return;
      setAiText(data?.ai_summary || "");
      if ((err as Error).name !== "AbortError") {
        toast.error((err as Error).message || "AI 复盘生成中断");
      }
      setStreaming(false);
    }
  };

  const handleAddJournal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canEdit || journalRequestPending.current) return;
    const date = loadedDate;
    const symErr = validateSymbolCode(jSymbol);
    if (symErr) {
      toast.error(symErr);
      return;
    }

    let parsedPnl: number | null = null;
    if (jPnl.trim()) {
      const n = Number(jPnl.trim());
      if (!Number.isFinite(n)) {
        toast.error("盈亏百分比请输入有效数字（如 4.5 或 -2.1）");
        return;
      }
      parsedPnl = n;
    }
    journalRequestPending.current = true;
    try {
      await api.createJournalEntry({
        trade_date: date,
        symbol: jSymbol.trim(),
        direction: jDirection,
        entry_pattern: jPattern,
        market_stage: data?.sentiment?.stage || "",
        mistake_tag: jTag,
        pnl_pct: parsedPnl,
        reflection: jReflection.trim(),
        next_plan: jPlan.trim(),
      });
      if (currentReviewRef.current === date) {
        setJSymbol("");
        setJPnl("");
        setJReflection("");
        setJPlan("");
        await reviewQuery.refetch();
      }
      void queryClient.invalidateQueries({ queryKey: ["review-calendar"] });
      toast.ok("已记入交易错题本");
    } catch (err) {
      toast.error((err as Error).message || "新增日志失败");
    } finally {
      journalRequestPending.current = false;
    }
  };

  const handleSaveEditJournal = async (id: number) => {
    if (!editDraft || journalRequestPending.current) return;
    let parsedPnl: number | null = null;
    if (editDraft.pnl_pct.trim()) {
      const n = Number(editDraft.pnl_pct.trim());
      if (!Number.isFinite(n)) {
        toast.error("盈亏百分比请输入有效数字");
        return;
      }
      parsedPnl = n;
    }
    journalRequestPending.current = true;
    try {
      await api.updateJournalEntry(id, {
        direction: editDraft.direction,
        entry_pattern: editDraft.entry_pattern,
        mistake_tag: editDraft.mistake_tag,
        pnl_pct: parsedPnl,
        reflection: editDraft.reflection.trim(),
        next_plan: editDraft.next_plan.trim(),
      });
      setEditingJournalId(null);
      setEditDraft(null);
      await reviewQuery.refetch();
      void queryClient.invalidateQueries({ queryKey: ["review-calendar"] });
      toast.ok("交易日志已更新");
    } catch (err) {
      toast.error((err as Error).message || "更新日志失败");
    } finally {
      journalRequestPending.current = false;
    }
  };

  const handlePrefillFromExecutions = async () => {
    if (!loadedDate) return;
    try {
      const res = await api.listTradeExecutions(40);
      const dayExecs = (res.items || []).filter((ex) => ex.trade_date === loadedDate);
      if (dayExecs.length === 0) {
        toast.info(`${loadedDate} 暂无已录入的模拟交割流水`);
        return;
      }
      const existingSyms = new Set((data?.journals || []).map((j) => j.symbol));
      const pick = dayExecs.find((ex) => !existingSyms.has(ex.symbol)) || dayExecs[0];
      setJSymbol(pick.symbol);
      setJDirection(pick.side === "sell" || pick.side === "t_sell" ? "sell" : "buy");
      if (pick.strategy_tag && ENTRY_PATTERNS.includes(pick.strategy_tag)) {
        setJPattern(pick.strategy_tag);
      }
      setJReflection(pick.thesis || `交割流水：${pick.side} ${pick.shares}股 @ ${pick.price}`);
      toast.ok(`已从 ${loadedDate} 交割流水回填 ${pick.name || pick.symbol} 草稿，补充反思后提交`);
    } catch (err) {
      toast.error((err as Error).message || "读取交割单失败");
    }
  };

  const handleAddWatchToPlan = async (w: DailyReviewResponse["next_day_watch_pool"][number]) => {
    try {
      await api.upsertBattlePlan({
        symbol: w.symbol,
        name: w.name,
        theme: w.theme,
        role: w.role,
        entry_trigger: w.anchor_rule,
      });
      await queryClient.invalidateQueries({ queryKey: ["battle-plan"] });
      toast.ok(`已将「${w.name}」加入明日作战计划单`);
    } catch (err) {
      toast.error((err as Error).message || "写入计划单失败");
    }
  };

  const handleDeleteJournal = async (id: number) => {
    if (!canEdit || journalRequestPending.current) return;
    journalRequestPending.current = true;
    try {
      await api.deleteJournalEntry(id);
      await reviewQuery.refetch();
      void queryClient.invalidateQueries({ queryKey: ["review-calendar"] });
      toast.ok("交易日志记录已删除");
    } catch (err) {
      toast.error((err as Error).message || "删除日志失败");
    } finally {
      journalRequestPending.current = false;
    }
  };

  const displayDate = selectedDate || loadedDate;
  const childTradeDate = userPickedDate || undefined;
  const selectableDates = Array.from(new Set([
    ...(displayDate ? [displayDate] : []),
    ...(data?.available_dates ?? availableDates),
  ])).sort((a, b) => b.localeCompare(a));

  const s = data?.sentiment;
  const liq = data?.liquidity;
  return { navigate, queryClient, pendingDate, setPendingDate, availableDates, selectedDate, userPickedDate,
    note, setNote, savingNote, savedAt, capturingSnapshot, setCapturingSnapshot, pushing,
    aiText, streaming, tier, setTier, jSymbol, setJSymbol, jDirection, setJDirection, jPattern,
    setJPattern, jTag, setJTag, jPnl, setJPnl, jReflection, setJReflection, jPlan, setJPlan,
    editingJournalId, setEditingJournalId, editDraft, setEditDraft, reviewQuery, response,
    data, loadedDate, canEdit, reviewPoolCurves, reviewCurvesLoading, stopAI, changeDate,
    isDirty, requestDate, blocker, handleSaveNote, handlePushCard, handleStartAI, handleAddJournal,
    handleSaveEditJournal, handlePrefillFromExecutions, handleAddWatchToPlan, handleDeleteJournal,
    displayDate, childTradeDate, selectableDates, s, liq,
  } as const;
}
