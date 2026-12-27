import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTableSort } from "../components/ui/primitives";
import { api } from "../lib/api";
import { queryKeys } from "../lib/queryKeys";
import { useCopilotContext } from "../stores/copilotContext";
import { toast } from "../stores/toast";
import type { DslRule, ScreenerMatchItem, ScreenerRunResponse, StrategyDefinition, StrategyDsl } from "../types/market";

const OPS: Array<DslRule["op"]> = [">=", ">", "<=", "<", "==", "!="];

const NL_EXAMPLES = [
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

export { OPS, NL_EXAMPLES, type MatchSortField, SCOPE_STORAGE_KEY, loadSavedScope };

export function useScreenerPageState() {
  const navigate = useNavigate();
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
  const [nlPrompt, setNlPrompt] = useState("");
  const [nlLoading, setNlLoading] = useState(false);
  const [universeScope, setUniverseScope] = useState<"core" | "watchlist" | "lake">(loadSavedScope);
  const [excludeSt, setExcludeSt] = useState(true);
  const [excludeBse, setExcludeBse] = useState(false);
  const [result, setResult] = useState<ScreenerRunResponse | null>(null);
  const [running, setRunning] = useState(false);
  const [selectedSyms, setSelectedSyms] = useState<Set<string>>(new Set());
  const [batchBusy, setBatchBusy] = useState(false);
  const [tiltCollapsed, setTiltCollapsed] = useState(false);

  const scanAbortRef = useRef<AbortController | null>(null);

  const catalogQuery = useQuery({
    queryKey: ["screener-strategies"],
    queryFn: ({ signal }) => api.getScreenerStrategies({ signal }),
    staleTime: 60_000,
  });

  // OPT-26：联动盘中红绿灯总闸门与持仓/交易日志检测交易员连亏回撤冷静熔断提醒（复用共享缓存键）
  const tiltQuery = useQuery({
    queryKey: queryKeys.intradayOverview(true),
    queryFn: ({ signal }) => api.getIntradayOverview(undefined, true, { signal }),
    staleTime: 30_000,
  });
  const tiltAlert = tiltQuery.data?.tilt_alert;

  const catalog = catalogQuery.data;
  const activeStrategy = useMemo(
    () => catalog?.strategies.find((s) => s.strategy_id === activeId) ?? null,
    [catalog?.strategies, activeId]
  );
  const currentScreenTarget = () =>
    activeStrategy && !activeStrategy.dsl ? { strategy_id: activeId } : { dsl };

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

  useEffect(() => {
    if (!result) return;
    setCopilotExtras("/screener", {
      strategy_id: result.strategy_id,
      strategy_name: result.strategy_name,
      universe_scope: universeScope,
      matched_count: result.matched_count,
      scanned_count: result.scanned_count,
      top_matches: (result.matches || []).slice(0, 15).map((m) => ({
        symbol: m.symbol,
        name: m.name,
        price: m.price,
        pct_chg: m.pct_chg,
        score: m.score,
        theme: m.theme,
      })),
    });
  }, [result, universeScope, setCopilotExtras]);

  useEffect(() => {
    void executeScreen({ strategy_id: "builtin_right_ma_bull" });
    return () => {
      scanAbortRef.current?.abort();
      clearCopilotExtras("/screener");
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleAddToWatchlist = async (symbol: string, name: string) => {
    try {
      await api.addWatchlist({ symbol, name, group_name: "策略精选" });
      void queryClient.invalidateQueries({ queryKey: ["watchlist"] });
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

  const handleSelectStrategy = (s: StrategyDefinition) => {
    setActiveId(s.strategy_id);
    if (s.dsl) {
      setDsl(s.dsl);
    }
    void executeScreen({ strategy_id: s.strategy_id });
  };

  const handleAddRule = () => {
    setActiveId("adhoc_dsl");
    setDsl((prev) => ({
      ...prev,
      rules: [...prev.rules, { field: "volume_ratio", op: ">=", value: 1.1 }],
    }));
  };

  const handleUpdateRule = (index: number, patch: Partial<DslRule>) => {
    setActiveId("adhoc_dsl");
    setDsl((prev) => ({
      ...prev,
      rules: prev.rules.map((r, i) => (i === index ? { ...r, ...patch } : r)),
    }));
  };

  const handleRemoveRule = (index: number) => {
    setActiveId("adhoc_dsl");
    setDsl((prev) => ({
      ...prev,
      rules: prev.rules.length > 1 ? prev.rules.filter((_, i) => i !== index) : prev.rules,
    }));
  };

  const handleSaveCustom = async () => {
    const cleanName = saveName.trim();
    if (!cleanName) {
      toast.error("请先输入自定义策略名称再保存");
      return;
    }
    try {
      const res = await api.saveCustomStrategy({
        name: cleanName,
        category: "自定义策略",
        description: `可视化条件组合 (${dsl.logic}, ${dsl.rules.length} 条因子规则)`,
        dsl,
      });
      setSaveName("");
      setActiveId(res.strategy_id);
      await catalogQuery.refetch();
      toast.ok(`自定义策略「${res.name}」已保存`);
    } catch (err) {
      toast.error((err as Error).message || "保存策略失败");
    }
  };

  const handleDeleteCustom = async (sid: string, name: string) => {
    try {
      await api.deleteCustomStrategy(sid);
      await catalogQuery.refetch();
      toast.ok(`自定义策略「${name}」已删除`);
    } catch (err) {
      toast.error((err as Error).message || "删除策略失败");
    }
  };

  const runNlCompile = async (rawPrompt: string) => {
    const q = rawPrompt.trim();
    if (!q) return;
    setNlPrompt(q);
    setNlLoading(true);
    try {
      const parsed = await api.parseNaturalLanguageScreen(q, true);
      setDsl(parsed.dsl);
      setActiveId("adhoc_dsl");
      setSaveName(parsed.name.slice(0, 24));
      toast.ok(
        `${parsed.explanation}（${parsed.parser_mode === "llm" ? "AI 模型编译" : "量化语法编译"}）`
      );
      await executeScreen({ dsl: parsed.dsl });
    } catch (err) {
      toast.error((err as Error).message || "自然语言选股解析失败");
    } finally {
      setNlLoading(false);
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
  return { navigate, queryClient, activeId, setActiveId, screenerTab, setScreenerTab, dsl, setDsl,
    saveName, setSaveName, nlPrompt, setNlPrompt, nlLoading, universeScope, setUniverseScope,
    excludeSt, setExcludeSt, excludeBse, setExcludeBse, result, running, setRunning, selectedSyms,
    setSelectedSyms, batchBusy, setBatchBusy, tiltCollapsed, setTiltCollapsed, scanAbortRef,
    catalogQuery, tiltAlert, catalog, currentScreenTarget, executeScreen, handleAddToWatchlist,
    handleExportCsv, handleSelectStrategy, handleAddRule, handleUpdateRule, handleRemoveRule,
    handleSaveCustom, handleDeleteCustom, runNlCompile, matchSort, fields,
  } as const;
}
