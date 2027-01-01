import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTableSort } from "../components/ui/primitives";
import { api } from "../lib/api";
import { refreshWatchlistAfterWrite } from "../lib/queryClient";
import { queryKeys } from "../lib/queryKeys";
import { useCopilotContext } from "../stores/copilotContext";
import { toast } from "../stores/toast";
import type {
  DslRule,
  ScreenerMatchItem,
  ScreenerRunResponse,
  StrategyBacktestSnapshot,
  StrategyDefinition,
  StrategyDsl,
} from "../types/market";

const OPS: Array<DslRule["op"]> = [">=", ">", "<=", "<", "==", "!="];

const CUSTOM_CATEGORIES = [
  "自定义策略",
  "AI自定义",
  "右侧趋势",
  "短线波段",
  "左侧潜伏",
  "资金动量",
];

interface NlCompiledMeta {
  prompt: string;
  name: string;
  explanation: string;
  parser_mode: string;
}

const NL_EXAMPLES = [
  {
    label: "布林顶底 2.0",
    prompt: "筛选沪深主板触发布林顶底2.0 B点的股票",
  },
  {
    label: "欧奈尔 RPS+口袋支点",
    prompt: "筛选RPS20大于80且触发口袋支点、站上20日线的强势领涨股",
  },
  {
    label: "均线多头放量强势",
    prompt: "找出均线多头排列且站上60日线、量比大于1.2、RSI在45到75之间的趋势股",
  },
  {
    label: "低估值高安全垫",
    prompt: "筛选市盈率小于22且市净率小于2.5、站上20日线的低估值标的",
  },
];

type MatchSortField = "price" | "pct_chg" | "ret_20d" | "vol_ratio" | "score";

const SCOPE_STORAGE_KEY = "alphapulse:screener:scope";

function loadSavedScope(): "core" | "watchlist" | "lake" {
  try {
    const raw = window.localStorage.getItem(SCOPE_STORAGE_KEY);
    if (raw === "core" || raw === "watchlist" || raw === "lake") return raw;
  } catch {
    // 忽略隐私模式读取异常
  }
  return "core";
}

export {
  OPS,
  CUSTOM_CATEGORIES,
  NL_EXAMPLES,
  type MatchSortField,
  type NlCompiledMeta,
  SCOPE_STORAGE_KEY,
  loadSavedScope,
};

export function useScreenerPageState() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();

  const [activeId, setActiveId] = useState<string>("builtin_right_ma_bull");
  const [screenerTab, setScreenerTab] = useState<"dsl" | "multifactor" | "backtest">("dsl");
  const [dsl, setDsl] = useState<StrategyDsl>({
    logic: "AND",
    rules: [
      { field: "ma_bullish", op: "==", value: 1 },
      { field: "above_ma60", op: "==", value: 1 },
      { field: "macd_hist", op: ">", value: 0 },
    ],
  });
  const [saveName, setSaveName] = useState("");
  const [saveCategory, setSaveCategory] = useState("自定义策略");
  const [nlPrompt, setNlPrompt] = useState("");
  const [nlMeta, setNlMeta] = useState<NlCompiledMeta | null>(null);
  const [nlLoading, setNlLoading] = useState(false);
  const [savingCustom, setSavingCustom] = useState(false);
  const [moduleCollapsed, setModuleCollapsed] = useState(false);
  const [universeScope, setUniverseScope] = useState<"core" | "watchlist" | "lake">(loadSavedScope);
  const [excludeSt, setExcludeSt] = useState(true);
  const [excludeBse, setExcludeBse] = useState(false);
  const [result, setResult] = useState<ScreenerRunResponse | null>(null);
  const [running, setRunning] = useState(false);
  const [selectedSyms, setSelectedSyms] = useState<Set<string>>(new Set());
  const [batchBusy, setBatchBusy] = useState(false);
  const [tiltCollapsed, setTiltCollapsed] = useState(false);

  const scanAbortRef = useRef<AbortController | null>(null);
  const handledUrlKeyRef = useRef<string>("");
  const nlInflightRef = useRef(false);
  const saveInflightRef = useRef(false);
  const deleteInflightRef = useRef<Set<string>>(new Set());
  const subscribeInflightRef = useRef<Set<string>>(new Set());
  const [subscribingSid, setSubscribingSid] = useState<string | null>(null);

  const catalogQuery = useQuery({
    queryKey: ["screener-strategies"],
    queryFn: ({ signal }) => api.getScreenerStrategies({ signal }),
    staleTime: 60_000,
  });

  const dynamicGroupsQuery = useQuery({
    queryKey: ["dynamic-watchlist-groups"],
    queryFn: ({ signal }) => api.getDynamicWatchlistGroups({ signal }),
    staleTime: 30_000,
  });

  const dynamicGroupByStrategy = useMemo(() => {
    const map = new Map<string, (NonNullable<typeof dynamicGroupsQuery.data>["items"])[number]>();
    for (const g of dynamicGroupsQuery.data?.items || []) {
      map.set(g.strategy_id, g);
    }
    return map;
  }, [dynamicGroupsQuery.data?.items]);

  // OPT-26：联动盘中红绿灯总闸门与持仓/交易日志检测交易员连亏回撤冷静熔断提醒（复用共享缓存键）
  const tiltQuery = useQuery({
    queryKey: queryKeys.intradayOverview(true),
    queryFn: ({ signal }) => api.getIntradayOverview(undefined, true, { signal }),
    staleTime: 30_000,
  });
  const tiltAlert = tiltQuery.data?.tilt_alert;

  const catalog = catalogQuery.data;
  const customStrategies = useMemo(
    () => (catalog?.strategies || []).filter((s) => s.source === "custom"),
    [catalog?.strategies]
  );
  const moduleStrategies = useMemo(
    () => (catalog?.strategies || []).filter((s) => s.source !== "custom"),
    [catalog?.strategies]
  );
  const activeStrategy = useMemo(
    () => catalog?.strategies.find((s) => s.strategy_id === activeId) ?? null,
    [catalog?.strategies, activeId]
  );
  const currentScreenTarget = () =>
    activeStrategy?.source === "plugin" ? { strategy_id: activeId } : { dsl };

  // 切换策略或编辑条件后，旧请求不得覆盖草稿，也不能把旧胜率保存到新规则。
  const invalidateScreen = () => {
    scanAbortRef.current?.abort();
    setRunning(false);
    setResult(null);
    setSelectedSyms(new Set());
  };
  const editDraft = () => {
    invalidateScreen();
    setActiveId("adhoc_dsl");
  };

  const executeScreen = async (opts: {
    strategy_id?: string;
    dsl?: StrategyDsl;
    scope?: "core" | "watchlist" | "lake";
    nextExcludeSt?: boolean;
    nextExcludeBse?: boolean;
    validateHistory?: boolean;
  }) => {
    scanAbortRef.current?.abort();
    const ctrl = new AbortController();
    scanAbortRef.current = ctrl;

    setRunning(true);
    try {
      const res = await api.runScreener(
        {
          strategy_id: opts.strategy_id,
          dsl: opts.dsl,
          run_backtest: opts.validateHistory ?? false,
          universe_scope: opts.scope || universeScope,
          exclude_st: opts.nextExcludeSt ?? excludeSt,
          exclude_bse: opts.nextExcludeBse ?? excludeBse,
        },
        { signal: ctrl.signal }
      );
      if (scanAbortRef.current !== ctrl || ctrl.signal.aborted) return;
      setResult(res);
      setSelectedSyms(new Set());
      if (res.dsl) {
        setDsl(res.dsl);
      }
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        toast.error((err as Error).message || "策略扫描执行失败");
      }
    } finally {
      if (scanAbortRef.current === ctrl) {
        setRunning(false);
      }
    }
  };

  const setCopilotExtras = useCopilotContext((s) => s.setPageExtras);
  const clearCopilotExtras = useCopilotContext((s) => s.clearPageExtras);
  const requestCopilotAsk = useCopilotContext((s) => s.requestAsk);

  // 支持从 AI 助手「已添加自定义策略」卡片通过 URL 深链直达指定策略与页签
  const urlStrategyId = searchParams.get("strategy_id") || "";
  const urlTab = searchParams.get("tab") || "";
  useEffect(() => {
    const key = `${urlStrategyId}|${urlTab}`;
    if (!urlStrategyId && !urlTab) return;
    if (handledUrlKeyRef.current === key) return;

    if (urlTab === "dsl" || urlTab === "multifactor" || urlTab === "backtest") {
      setScreenerTab(urlTab);
    }

    if (urlStrategyId) {
      const found = catalog?.strategies.find((s) => s.strategy_id === urlStrategyId);
      if (!found) {
        if (!catalogQuery.isFetching) {
          void catalogQuery.refetch();
        }
        return;
      }
      handledUrlKeyRef.current = key;
      invalidateScreen();
      setActiveId(found.strategy_id);
      if (found.dsl) setDsl(found.dsl);
      setNlMeta(null);
      if (urlTab !== "backtest") {
        void executeScreen({ strategy_id: found.strategy_id });
      }
    } else {
      handledUrlKeyRef.current = key;
    }

    // 消费后清理 URL 查询参数，避免刷新时反复触发
    const next = new URLSearchParams(searchParams);
    next.delete("strategy_id");
    next.delete("tab");
    setSearchParams(next, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlStrategyId, urlTab, catalog?.strategies]);

  // 当当前选中的自定义策略被删除（含通过 AI 助手确认卡远程删除）时，自动回退至有效策略并同步刷新扫描结果，杜绝上下数据错配
  useEffect(() => {
    if (!catalog?.strategies || catalog.strategies.length === 0) return;
    if (!activeId || activeId === "adhoc_dsl") return;
    const stillExists = catalog.strategies.some((s) => s.strategy_id === activeId);
    if (stillExists) return;

    const fallback =
      catalog.strategies.find((s) => s.source === "custom") ||
      catalog.strategies.find((s) => s.strategy_id === "builtin_right_ma_bull") ||
      catalog.strategies[0];
    if (!fallback) return;

    setActiveId(fallback.strategy_id);
    if (fallback.dsl) setDsl(fallback.dsl);
    setNlMeta(null);
    setResult(null);
    if (screenerTab !== "backtest") {
      void executeScreen({ strategy_id: fallback.strategy_id });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [catalog?.strategies, activeId]);

  useEffect(() => {
    const t5 = result?.validation?.horizons.find((h) => h.days === 5);
    setCopilotExtras("/screener", {
      active_tab: screenerTab,
      active_strategy_id: activeId,
      active_strategy_name: activeStrategy?.name || nlMeta?.name || saveName || "当前自定义DSL",
      active_strategy_source: activeStrategy?.source || "adhoc_dsl",
      custom_strategies_count: customStrategies.length,
      module_strategies_count: moduleStrategies.length,
      dsl,
      nl_prompt: nlMeta?.prompt || activeStrategy?.nl_prompt || "",
      universe_scope: universeScope,
      matched_count: result?.matched_count ?? 0,
      scanned_count: result?.scanned_count ?? 0,
      validation_t5: t5
        ? {
            samples: t5.samples,
            win_rate: t5.win_rate,
            avg_return: t5.avg_return,
            alpha_vs_hs300: t5.alpha_vs_hs300,
            max_drawdown: t5.max_drawdown,
          }
        : null,
      top_matches: (result?.matches || []).slice(0, 15).map((m) => ({
        symbol: m.symbol,
        name: m.name,
        price: m.price,
        pct_chg: m.pct_chg,
        score: m.score,
        theme: m.theme,
      })),
    });
  }, [
    screenerTab,
    activeId,
    activeStrategy,
    nlMeta,
    saveName,
    customStrategies.length,
    moduleStrategies.length,
    dsl,
    result,
    universeScope,
    setCopilotExtras,
  ]);

  useEffect(() => {
    if (!urlStrategyId) {
      void executeScreen({ strategy_id: "builtin_right_ma_bull" });
    }
    return () => {
      scanAbortRef.current?.abort();
      clearCopilotExtras("/screener");
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleAddToWatchlist = async (symbol: string, name: string) => {
    try {
      await api.addWatchlist({ symbol, name, group_name: "策略精选" });
      void refreshWatchlistAfterWrite(queryClient);
      toast.ok(`已将 ${name} (${symbol}) 加入自选分组「策略精选」`);
    } catch (err) {
      toast.error((err as Error).message || "加入自选失败");
    }
  };

  const handleExportCsv = () => {
    if (!result || result.matches.length === 0) return;
    const headers = [
      "代码",
      "名称",
      "题材",
      "最新价",
      "当日涨跌%",
      "20日涨跌%",
      "量比",
      "RSI14",
      "BIAS20%",
      "评分",
      "命中理由",
    ];
    const rows = result.matches.map((m) => [
      m.symbol,
      m.name,
      m.theme,
      m.price,
      m.pct_chg,
      m.ret_20d,
      m.volume_ratio,
      m.rsi14,
      m.bias20,
      m.score,
      m.reasons.join("; "),
    ]);
    const csvContent =
      "\uFEFF" +
      [headers, ...rows]
        .map((line) => line.map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(","))
        .join("\n");
    const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `alphapulse_screener_${result.as_of}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    toast.ok(`已导出 ${result.matches.length} 条选股结果 CSV`);
  };

  const handleSelectStrategy = (s: StrategyDefinition, opts?: { openBacktest?: boolean }) => {
    invalidateScreen();
    setActiveId(s.strategy_id);
    setNlMeta(null);
    if (s.dsl) {
      setDsl(s.dsl);
    }
    if (opts?.openBacktest) {
      setScreenerTab("backtest");
      return;
    }
    void executeScreen({ strategy_id: s.strategy_id });
  };

  const loadStudyCase = (name: string, rules: DslRule[]) => {
    editDraft();
    setNlMeta(null);
    setDsl({ logic: "AND", rules: rules.map((rule) => ({ ...rule })) });
    setSaveName(name);
    setSaveCategory("自定义策略");
  };

  const handleAddRule = () => {
    editDraft();
    setDsl((prev) => ({
      ...prev,
      rules: [...prev.rules, { field: "volume_ratio", op: ">=", value: 1.1 }],
    }));
  };

  const handleUpdateRule = (index: number, patch: Partial<DslRule>) => {
    editDraft();
    setDsl((prev) => ({
      ...prev,
      rules: prev.rules.map((r, i) => (i === index ? { ...r, ...patch } : r)),
    }));
  };

  const handleRemoveRule = (index: number) => {
    editDraft();
    setDsl((prev) => ({
      ...prev,
      rules: prev.rules.length > 1 ? prev.rules.filter((_, i) => i !== index) : prev.rules,
    }));
  };

  const buildValidationSnapshot = (): StrategyBacktestSnapshot | null => {
    const val = result?.validation;
    if (!val?.horizons?.length || !result?.dsl || JSON.stringify(result.dsl) !== JSON.stringify(dsl)) return null;
    const h5 = val.horizons.find((h) => h.days === 5) || val.horizons[0];
    if (!h5 || h5.samples <= 0) return null;
    return {
      kind: "t_plus_n",
      as_of: result?.as_of,
      days: h5.days,
      total_return_pct: h5.avg_return,
      excess_return_pct: h5.alpha_vs_hs300 ?? null,
      max_drawdown_pct: h5.max_drawdown,
      win_rate_pct: h5.win_rate,
      profit_loss_ratio: h5.profit_loss_ratio ?? null,
      total_trades: h5.samples,
    };
  };

  const handleSaveCustom = async (opts?: {
    strategyId?: string;
    name?: string;
    category?: string;
    description?: string;
    origin?: "manual" | "nl_screener" | "ai_assistant";
    nlPrompt?: string;
    backtestSummary?: StrategyBacktestSnapshot | null;
  }) => {
    if (saveInflightRef.current) return null;
    const cleanName = (opts?.name ?? saveName).trim() || nlMeta?.name?.trim() || "";
    if (!cleanName) {
      toast.error("请先输入自定义策略名称再保存");
      return null;
    }
    const resolvedOrigin: "manual" | "nl_screener" | "ai_assistant" =
      opts?.origin || (nlMeta ? "nl_screener" : "manual");
    const resolvedCategory = (opts?.category || saveCategory || "自定义策略").trim();
    const resolvedDesc =
      (opts?.description || "").trim() ||
      nlMeta?.explanation ||
      `可视化条件组合 (${dsl.logic}, ${dsl.rules.length} 条因子规则)`;
    const resolvedPrompt = opts?.nlPrompt ?? nlMeta?.prompt ?? activeStrategy?.nl_prompt ?? "";
    const resolvedSummary =
      opts?.backtestSummary !== undefined ? opts.backtestSummary : buildValidationSnapshot();

    saveInflightRef.current = true;
    setSavingCustom(true);
    try {
      const res = await api.saveCustomStrategy({
        strategy_id: opts?.strategyId,
        name: cleanName,
        category: resolvedCategory,
        description: resolvedDesc,
        dsl,
        origin: resolvedOrigin,
        nl_prompt: resolvedPrompt || undefined,
        backtest_summary: resolvedSummary ? { ...resolvedSummary } : undefined,
      });
      setSaveName("");
      setActiveId(res.strategy_id);
      setNlMeta(null);
      await Promise.all(["screener-strategies", "dynamic-watchlist-groups", "dynamic-watchlist-items"].map(
        key => queryClient.invalidateQueries({ queryKey: [key] })
      ));
      toast.ok(
        res.updated
          ? `已更新自定义策略「${res.name}」`
          : `已添加到「我的自定义策略库」：${res.name}`
      );
      return res;
    } catch (err) {
      toast.error((err as Error).message || "保存策略失败");
      return null;
    } finally {
      saveInflightRef.current = false;
      setSavingCustom(false);
    }
  };

  const handleDeleteCustom = async (sid: string, name: string) => {
    if (deleteInflightRef.current.has(sid)) return;
    deleteInflightRef.current.add(sid);
    try {
      await api.deleteCustomStrategy(sid);
      await Promise.all(["screener-strategies", "dynamic-watchlist-groups", "dynamic-watchlist-items"].map(
        key => queryClient.invalidateQueries({ queryKey: [key] })
      ));
      toast.ok(`自定义策略「${name}」已删除`);
    } catch (err) {
      toast.error((err as Error).message || "删除策略失败");
    } finally {
      deleteInflightRef.current.delete(sid);
    }
  };

  const runNlCompile = async (rawPrompt: string) => {
    const q = rawPrompt.trim();
    if (!q || nlInflightRef.current) return;
    nlInflightRef.current = true;
    setNlPrompt(q);
    setNlLoading(true);
    try {
      const parsed = await api.parseNaturalLanguageScreen(q, true);
      setDsl(parsed.dsl);
      editDraft();
      const rawSuggested = parsed.name.replace(/^语义选股[:：]\s*/, "").trim() || q;
      const suggestedName =
        rawSuggested.length > 32 ? `${rawSuggested.slice(0, 31).trim()}…` : rawSuggested;
      setSaveName(suggestedName);
      setSaveCategory("自定义策略");
      setNlMeta({
        prompt: q,
        name: suggestedName,
        explanation: parsed.explanation,
        parser_mode: parsed.parser_mode,
      });
      toast.ok(
        `${parsed.explanation}（${parsed.parser_mode === "llm" ? "AI 模型编译" : "量化语法编译"}）`
      );
      await executeScreen({ dsl: parsed.dsl });
    } catch (err) {
      toast.error((err as Error).message || "自然语言选股解析失败");
    } finally {
      nlInflightRef.current = false;
      setNlLoading(false);
    }
  };

  const handleSubscribeDynamicGroup = async (target?: StrategyDefinition | null) => {
    const strat = target ?? activeStrategy;
    let targetSid = strat?.strategy_id || "";
    let targetName = strat?.name || "";

    // 若用户对尚未入库的临时/自然语言策略点“加自选动态分组”，自动先保存到自定义策略库再订阅
    if (!targetSid) {
      const autoName =
        saveName.trim() ||
        nlMeta?.name?.trim() ||
        `动态策略_${new Date().toISOString().slice(5, 10)}`;
      const saved = await handleSaveCustom({
        name: autoName,
        category: saveCategory || "自定义策略",
        description:
          nlMeta?.explanation ||
          `可视化条件组合 (${dsl.logic}, ${dsl.rules.length} 条因子规则)`,
        origin: nlMeta ? "nl_screener" : "manual",
        nlPrompt: nlMeta?.prompt || undefined,
      });
      if (!saved?.strategy_id) return;
      targetSid = saved.strategy_id;
      targetName = saved.name;
    }

    const existing = dynamicGroupByStrategy.get(targetSid);
    if (existing) {
      navigate(`/?watch_group=${encodeURIComponent(existing.group_id)}`);
      return;
    }

    if (subscribeInflightRef.current.has(targetSid)) return;
    subscribeInflightRef.current.add(targetSid);
    setSubscribingSid(targetSid);
    try {
      const res = await api.createDynamicWatchlistGroup({
        strategy_id: targetSid,
        name: targetName,
        universe_scope: universeScope,
        exclude_st: excludeSt,
        exclude_bse: excludeBse,
        run_immediately: true,
      });
      await queryClient.invalidateQueries({ queryKey: ["dynamic-watchlist-groups"] });
      toast.ok(
        `已保存动态分组「${res.group.name}」${res.pending_job ? "，扫描进度可在任务中心查看" : ""}`,
        {
          action: {
            label: "前往查看",
            onClick: () => navigate(`/?watch_group=${encodeURIComponent(res.group.group_id)}`),
          },
          durationMs: 5000,
        }
      );
    } catch (err) {
      toast.error((err as Error).message || "订阅自选动态分组失败");
    } finally {
      subscribeInflightRef.current.delete(targetSid);
      setSubscribingSid((cur) => (cur === targetSid ? null : cur));
    }
  };

  const matchSort = useTableSort<ScreenerMatchItem, MatchSortField>(
    result?.matches || [],
    useMemo(
      () => ({
        price: (m) => m.price,
        pct_chg: (m) => m.pct_chg,
        ret_20d: (m) => m.ret_20d,
        vol_ratio: (m) => m.volume_ratio,
        score: (m) => m.score,
      }),
      []
    ),
    "score",
    "desc",
    "screener-matches"
  );

  const fields = catalog?.field_catalog || [];
  return {
    navigate,
    queryClient,
    activeId,
    setActiveId,
    activeStrategy,
    customStrategies,
    moduleStrategies,
    screenerTab,
    setScreenerTab,
    dsl,
    setDsl,
    saveName,
    setSaveName,
    saveCategory,
    setSaveCategory,
    savingCustom,
    moduleCollapsed,
    setModuleCollapsed,
    nlPrompt,
    setNlPrompt,
    nlMeta,
    setNlMeta,
    nlLoading,
    universeScope,
    setUniverseScope,
    excludeSt,
    setExcludeSt,
    excludeBse,
    setExcludeBse,
    result,
    running,
    setRunning,
    selectedSyms,
    setSelectedSyms,
    batchBusy,
    setBatchBusy,
    tiltCollapsed,
    setTiltCollapsed,
    scanAbortRef,
    catalogQuery,
    tiltAlert,
    catalog,
    currentScreenTarget,
    editDraft,
    executeScreen,
    handleAddToWatchlist,
    handleExportCsv,
    handleSelectStrategy,
    handleAddRule,
    loadStudyCase,
    handleUpdateRule,
    handleRemoveRule,
    handleSaveCustom,
    handleDeleteCustom,
    handleSubscribeDynamicGroup,
    dynamicGroupByStrategy,
    subscribingSid,
    runNlCompile,
    requestCopilotAsk,
    matchSort,
    fields,
  } as const;
}
