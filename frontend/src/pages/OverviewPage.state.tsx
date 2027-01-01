import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useIsFetching, useQuery, useQueryClient } from "@tanstack/react-query";
import { DEFAULT_WATCHLIST_GROUP } from "../components/widgets/QuickAlertPopover";
import { useTableSort } from "../components/ui/primitives";
import { useBatchIntradayCurves } from "../hooks/useBatchIntradayCurves";
import { preferSocketQuote, useMarketConnection, useMarketSocket } from "../hooks/useMarketSocket";
import { useMarketBreadth } from "../hooks/useMarketBreadth";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { jobSubmission, JobTerminatedError } from "../lib/apiClient";
import { refreshActivePage } from "../lib/queryClient";
import { readFileAsBase64 } from "../lib/exportDoc";
import { validatePositionInput } from "../lib/validation";
import { scheduleUndoable, toast } from "../stores/toast";
import type { DynamicWatchlistItem, WatchlistEntry } from "../types/market";

type WatchSortField = "price" | "pct_chg" | "amount" | "turnover" | "total_mv";

/** 指数卡片内嵌日内分时微缩曲线（SVG Sparkline · DATA-COMP-04，零外部依赖且自动跟随主题涨跌色） */
function IndexSparkline({
  points,
  prevClose,
  isUp,
}: {
  points?: number[];
  prevClose: number;
  isUp: boolean;
}) {
  if (!points || points.length < 3) return null;
  const w = 120;
  const h = 24;
  const allVals = prevClose > 0 ? [...points, prevClose] : points;
  const minV = Math.min(...allVals);
  const maxV = Math.max(...allVals);
  const span = maxV - minV || 1;
  const toY = (v: number) => h - 2 - ((v - minV) / span) * (h - 4);
  const coords = points.map((v, i) => {
    const x = (i / Math.max(1, points.length - 1)) * w;
    return `${x.toFixed(1)},${toY(v).toFixed(1)}`;
  });
  const linePath = `M ${coords.join(" L ")}`;
  const areaPath = `${linePath} L ${w},${h} L 0,${h} Z`;
  const strokeColor = isUp ? "var(--color-up)" : "var(--color-down)";
  const fillColor = isUp ? "var(--color-up-soft)" : "var(--color-down-soft)";
  const refY = prevClose > 0 ? toY(prevClose) : null;

  return (
    <svg
      viewBox={`0 0 ${w} ${h}`}
      className="mt-1.5 h-6 w-full overflow-visible"
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      {refY !== null && (
        <line
          x1="0"
          y1={refY}
          x2={w}
          y2={refY}
          stroke="var(--color-line-strong)"
          strokeWidth="0.8"
          strokeDasharray="2 2"
        />
      )}
      <path d={areaPath} fill={fillColor} />
      <path d={linePath} fill="none" stroke={strokeColor} strokeWidth="1.35" strokeLinecap="round" />
    </svg>
  );
}

export { type WatchSortField, IndexSparkline };

export function useOverviewPageState() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const { intervalMs } = useRefreshPolicy("overview");
  const wsConn = useMarketConnection();
  const wsLive = wsConn.connected && !wsConn.warning;

  const [macroRadarExpanded, setMacroRadarExpanded] = useState(false);
  const [distTab, setDistTab] = useState<"full" | "indices">("full");
  const [lowerDeckTab, setLowerDeckTab] = useState<"watch" | "portfolio" | "all">("watch");
  const [watchGroupFilter, setWatchGroupFilter] = useState<string>("ALL");
  const [refreshingDynId, setRefreshingDynId] = useState<string | null>(null);
  const [pinningSym, setPinningSym] = useState<string | null>(null);
  const handledWatchGroupParamRef = useRef<string>("");
  const [watchSearch, setWatchSearch] = useState("");
  const [watchViewMode, setWatchViewModeState] = useState<"table" | "gallery">(() => {
    try {
      return window.localStorage.getItem("alphapulse.v1.watch_view") === "gallery"
        ? "gallery"
        : "table";
    } catch {
      return "table";
    }
  });
  const setWatchViewMode = (mode: "table" | "gallery") => {
    setWatchViewModeState(mode);
    try {
      window.localStorage.setItem("alphapulse.v1.watch_view", mode);
    } catch {
      // ignore
    }
  };
  const [syncingEod, setSyncingEod] = useState(false);

  const [showWatchImport, setShowWatchImport] = useState(false);
  const [watchImportText, setWatchImportText] = useState("");
  const [importingWatch, setImportingWatch] = useState(false);
  const watchFileRef = useRef<HTMLInputElement | null>(null);

  // 模拟持仓录入与行内改止损/止盈态
  const [posSymbol, setPosSymbol] = useState("");
  const [posShares, setPosShares] = useState("");
  const [posCost, setPosCost] = useState("");
  const [posStop, setPosStop] = useState("");
  const [posTarget, setPosTarget] = useState("");
  const [posTouched, setPosTouched] = useState(false);
  const [savingPos, setSavingPos] = useState(false);
  const [editingPosSym, setEditingPosSym] = useState<string | null>(null);
  const [editPosStop, setEditPosStop] = useState("");
  const [editPosTarget, setEditPosTarget] = useState("");

  const [capitalInput, setCapitalInput] = useState("");
  const [editingCapital, setEditingCapital] = useState(false);

  const indicesQuery = useQuery({
    queryKey: ["core-indices"],
    queryFn: ({ signal }) => api.getCoreIndices({ signal }),
    // WS 在线时报价走增量推送，仅 60s 低频同步分时微缩曲线，大幅削减冗余 REST 轮询
    refetchInterval: (query) => (query.state.data?.sparklines_pending || query.state.data?.quotes_pending) && query.state.dataUpdateCount < 3
      ? 4000
      : wsLive ? (intervalMs ? Math.max(60_000, intervalMs) : false) : intervalMs,
  });

  const watchlistQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: ({ signal }) => api.getWatchlist({ signal }),
    refetchInterval: (query) =>
      query.state.data?.quote_source === "unavailable" && query.state.dataUpdateCount < 3
        ? 4_000
        : wsLive ? false : intervalMs,
  });

  const dynamicGroupsQuery = useQuery({
    queryKey: ["dynamic-watchlist-groups"],
    queryFn: ({ signal }) => api.getDynamicWatchlistGroups({ signal }),
    staleTime: 30_000,
  });

  const dynamicGroups = useMemo(
    () => dynamicGroupsQuery.data?.items || [],
    [dynamicGroupsQuery.data?.items]
  );

  const activeDynamicGroup = useMemo(
    () => dynamicGroups.find((g) => g.group_id === watchGroupFilter) ?? null,
    [dynamicGroups, watchGroupFilter]
  );

  // 支持从选股页或 AI 助手卡片通过 /?watch_group=dyn_xxx 直达对应动态策略自选分组
  const urlWatchGroup = searchParams.get("watch_group") || "";
  useEffect(() => {
    if (!urlWatchGroup || handledWatchGroupParamRef.current === urlWatchGroup) return;
    if (urlWatchGroup.startsWith("dyn_")) {
      const exists = dynamicGroups.some((g) => g.group_id === urlWatchGroup);
      if (!exists) {
        if (!dynamicGroupsQuery.isFetching) void dynamicGroupsQuery.refetch();
        return;
      }
    }
    handledWatchGroupParamRef.current = urlWatchGroup;
    setWatchGroupFilter(urlWatchGroup);
    if (lowerDeckTab === "portfolio") setLowerDeckTab("watch");
    const next = new URLSearchParams(searchParams);
    next.delete("watch_group");
    setSearchParams(next, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlWatchGroup, dynamicGroups]);

  const dynamicGroupItemsQuery = useQuery({
    queryKey: ["dynamic-watchlist-items", activeDynamicGroup?.group_id ?? ""],
    queryFn: ({ signal }) =>
      api.getDynamicWatchlistGroupItems(activeDynamicGroup!.group_id, false, { signal }),
    enabled: Boolean(activeDynamicGroup),
    refetchInterval: activeDynamicGroup
      ? Math.max(30_000, (activeDynamicGroup.refresh_interval_sec || 60) * 1000)
      : false,
    staleTime: 15_000,
  });

  const { breadthQuery, excludeStBreadth, setExcludeStBreadth } = useMarketBreadth(intervalMs);

  const macroQuery = useQuery({
    queryKey: ["macro-overview"],
    queryFn: ({ signal }) => api.getMacroOverview({ signal }),
    refetchInterval: intervalMs ? Math.max(60_000, intervalMs) : false,
  });

  const globalMacroStripQuery = useQuery({
    queryKey: ["global-macro-strip"],
    queryFn: ({ signal }) => api.getGlobalMacroOverview(false, { signal }),
    staleTime: 180_000,
    retry: 0,
  });
  const globalMacroStrip = globalMacroStripQuery.data ?? null;

  const portfolioQuery = useQuery({
    queryKey: ["portfolio"],
    queryFn: ({ signal }) => api.getPortfolio({ signal }),
    refetchInterval: wsLive ? false : intervalMs,
  });

  const autoSyncQuery = useQuery({
    queryKey: ["auto-sync-status"],
    queryFn: ({ signal }) => api.getAutoSyncStatus({ signal }),
    refetchInterval: (q) => (syncingEod || q.state.data?.state === "syncing" ? 2_000 : 60_000),
  });

  const autoSync = autoSyncQuery.data ?? null;
  const prevSyncStateRef = useRef<string>("");

  // 后台自动入库完成后，静默刷新首页分布、指数与跨日深研卡片，无需用户手动刷新
  useEffect(() => {
    const cur = autoSync?.state ?? "";
    if (prevSyncStateRef.current === "syncing" && cur === "up_to_date") {
      void Promise.all([
        queryClient.invalidateQueries({ queryKey: ["breadth-distribution"] }),
        queryClient.invalidateQueries({ queryKey: ["deep-market-insight"] }),
        queryClient.invalidateQueries({ queryKey: ["sentiment-ladder"] }),
        queryClient.invalidateQueries({ queryKey: ["core-indices"] }),
      ]);
    }
    prevSyncStateRef.current = cur;
  }, [autoSync?.state, queryClient]);

  const indices = indicesQuery.data?.items || [];
  const watchlist = watchlistQuery.data?.items || [];
  const dynamicItemsRaw = dynamicGroupItemsQuery.data?.items || [];
  const activeDynamicGroupLive = dynamicGroupItemsQuery.data?.group ?? activeDynamicGroup;
  const breadthDist = breadthQuery.data ?? null;
  const macro = macroQuery.data ?? null;
  const portfolio = portfolioQuery.data ?? null;

  useEffect(() => {
    if (portfolio && !editingCapital) {
      setCapitalInput(String(portfolio.total_capital));
    }
  }, [portfolio, editingCapital]);

  const subscribeSymbols = useMemo(() => {
    // 优先级保底：持仓 > 指数 > 当前动态策略组 > 静态自选（确保 100 只上限时高优标的永不被淘汰）
    const set = new Set<string>();
    portfolio?.positions.forEach((p) => set.add(p.symbol));
    indices.forEach((i) => set.add(i.symbol));
    dynamicItemsRaw.forEach((d) => set.add(d.symbol));
    watchlist.forEach((w) => set.add(w.symbol));
    return Array.from(set);
  }, [indices, watchlist, dynamicItemsRaw, portfolio]);

  const ws = useMarketSocket(subscribeSymbols);

  const liveIndices = useMemo(
    () =>
      indices.map((item) => {
        const quote = preferSocketQuote(ws.quotes[item.symbol], item);
        return quote !== item && quote ? { ...quote, sparkline: item.sparkline } : item;
      }),
    [indices, ws.quotes]
  );

  const liveWatchlist = useMemo(
    () =>
      watchlist.map((item) => ({
        ...item,
        quote: preferSocketQuote(ws.quotes[item.symbol], item.quote) ?? item.quote,
      })),
    [watchlist, ws.quotes]
  );

  const staticSymbolSet = useMemo(
    () => new Set(liveWatchlist.map((w) => w.symbol)),
    [liveWatchlist]
  );

  const liveDynamicItems = useMemo<DynamicWatchlistItem[]>(
    () =>
      dynamicItemsRaw.map((item) => ({
        ...item,
        in_static_watchlist: staticSymbolSet.has(item.symbol) || item.in_static_watchlist,
        quote: preferSocketQuote(ws.quotes[item.symbol], item.quote) ?? item.quote,
      })),
    [dynamicItemsRaw, staticSymbolSet, ws.quotes]
  );

  const watchGroups = useMemo(() => {
    const counts = new Map<string, number>();
    const ordered = watchlistQuery.data?.groups?.length
      ? watchlistQuery.data.groups
      : [DEFAULT_WATCHLIST_GROUP];
    for (const g of ordered) {
      if (g && g !== "ALL" && g !== "全部") counts.set(g, 0);
    }
    if (!counts.has(DEFAULT_WATCHLIST_GROUP)) {
      counts.set(DEFAULT_WATCHLIST_GROUP, 0);
    }
    for (const w of liveWatchlist) {
      const grp = w.group_name || DEFAULT_WATCHLIST_GROUP;
      counts.set(grp, (counts.get(grp) || 0) + 1);
    }
    return Array.from(counts.entries());
  }, [liveWatchlist, watchlistQuery.data?.groups]);

  const filteredWatchlist = useMemo<Array<WatchlistEntry | DynamicWatchlistItem>>(() => {
    const base: Array<WatchlistEntry | DynamicWatchlistItem> = activeDynamicGroup
      ? liveDynamicItems
      : watchGroupFilter === "ALL"
        ? liveWatchlist
        : liveWatchlist.filter((w) => (w.group_name || DEFAULT_WATCHLIST_GROUP) === watchGroupFilter);
    const q = watchSearch.trim().toLowerCase();
    if (!q) return base;
    return base.filter(
      (w) =>
        w.symbol.toLowerCase().includes(q) ||
        w.name.toLowerCase().includes(q) ||
        (w.group_name || "").toLowerCase().includes(q) ||
        (w.note || "").toLowerCase().includes(q)
    );
  }, [activeDynamicGroup, liveDynamicItems, liveWatchlist, watchGroupFilter, watchSearch]);

  const sortExtractors = useMemo<
    Record<WatchSortField, (row: WatchlistEntry | DynamicWatchlistItem) => number | null | undefined>
  >(
    () => ({
      price: (r) => r.quote?.price,
      pct_chg: (r) => r.quote?.pct_chg,
      amount: (r) => r.quote?.amount,
      turnover: (r) => r.quote?.turnover_rate,
      total_mv: (r) => r.quote?.total_mv,
    }),
    []
  );

  const { sortedRows, sortKey, sortDir, toggleSort } = useTableSort(
    filteredWatchlist,
    sortExtractors,
    null,
    "desc",
    "overview-watchlist"
  );

  // 批量获取当前自选观察可见标的的 1m 分时曲线（含 VWAP 均价与关键节点，最多 32 只/批）
  const watchSparkSymbols = useMemo(
    () => (lowerDeckTab === "portfolio" ? [] : sortedRows.slice(0, 32).map((r) => r.symbol)),
    [lowerDeckTab, sortedRows]
  );
  const { seriesMap: watchSparkMap, isLoading: watchSparkLoading } = useBatchIntradayCurves(
    watchSparkSymbols,
    { enabled: watchSparkSymbols.length > 0 }
  );

  // 批量获取模拟持仓标的的 1m 分时曲线（含 VWAP 均价与关键节点）
  const portfolioSparkSymbols = useMemo(
    () =>
      lowerDeckTab === "watch"
        ? []
        : (portfolio?.positions || []).slice(0, 32).map((p) => p.symbol),
    [lowerDeckTab, portfolio?.positions]
  );
  const { seriesMap: portfolioSparkMap, isLoading: portfolioSparkLoading } =
    useBatchIntradayCurves(portfolioSparkSymbols, {
      enabled: portfolioSparkSymbols.length > 0,
    });

  const maxAmount = useMemo(() => {
    const sourceRows = activeDynamicGroup ? liveDynamicItems : liveWatchlist;
    return Math.max(1, ...sourceRows.map((r) => r.quote?.amount || 0));
  }, [activeDynamicGroup, liveDynamicItems, liveWatchlist]);

  const maxBucketCount = useMemo(
    () => Math.max(1, ...(breadthDist?.buckets.map((b) => b.count) || [1])),
    [breadthDist]
  );

  const posValidation = useMemo(
    () =>
      validatePositionInput({
        symbol: posSymbol,
        shares: posShares,
        cost: posCost,
        stop: posStop,
      }),
    [posSymbol, posShares, posCost, posStop]
  );

  const handleRefreshDynamicGroup = async (groupId: string) => {
    if (refreshingDynId === groupId) return;
    setRefreshingDynId(groupId);
    try {
      const res = await api.getDynamicWatchlistGroupItems(groupId, true);
      queryClient.setQueryData(["dynamic-watchlist-items", groupId], res);
      await queryClient.invalidateQueries({ queryKey: ["dynamic-watchlist-groups"] });
      toast.ok(
        `动态分组「${res.group.name}」已刷新：扫描 ${res.group.last_scanned_count} 只，命中 ${res.group.last_matched_count} 只`
      );
    } catch (err) {
      toast.error((err as Error).message || "刷新动态分组失败");
    } finally {
      setRefreshingDynId((cur) => (cur === groupId ? null : cur));
    }
  };

  const handleChangeDynamicScope = async (
    groupId: string,
    scope: "core" | "watchlist" | "lake"
  ) => {
    setRefreshingDynId(groupId);
    try {
      const res = await api.updateDynamicWatchlistGroup(groupId, { universe_scope: scope });
      await queryClient.cancelQueries({ queryKey: ["dynamic-watchlist-items", groupId] });
      queryClient.setQueryData(["dynamic-watchlist-items", groupId], res);
      await Promise.all(["dynamic-watchlist-groups", "dynamic-watchlist-items"].map(
        key => queryClient.invalidateQueries({ queryKey: [key] })
      ));
      toast.ok(`已保存股票池「${res.group.universe_scope_label}」${res.pending_job ? "，扫描进度可在任务中心查看" : ""}`);
    } catch (err) {
      toast.error((err as Error).message || "切换动态分组股票池失败");
    } finally {
      setRefreshingDynId((cur) => (cur === groupId ? null : cur));
    }
  };

  const handleDeleteDynamicGroup = async (groupId: string, name: string) => {
    try {
      await api.deleteDynamicWatchlistGroup(groupId);
      if (watchGroupFilter === groupId) setWatchGroupFilter("ALL");
      await queryClient.invalidateQueries({ queryKey: ["dynamic-watchlist-groups"] });
      toast.ok(`已移除动态策略分组「${name}」（底层策略已保留）`);
    } catch (err) {
      toast.error((err as Error).message || "移除动态分组失败");
    }
  };

  const handlePinDynamicStock = async (row: DynamicWatchlistItem) => {
    if (pinningSym === row.symbol) return;
    setPinningSym(row.symbol);
    try {
      await api.addWatchlist({
        symbol: row.symbol,
        name: row.name,
        group_name: "策略精选",
        note: row.note ? `[${row.group_name}] ${row.note}` : `来自策略动态组：${row.group_name}`,
      });
      await queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      toast.ok(`已将 ${row.name} (${row.symbol}) 固定加入静态自选「策略精选」`);
    } catch (err) {
      toast.error((err as Error).message || "固定加入自选失败");
    } finally {
      setPinningSym((cur) => (cur === row.symbol ? null : cur));
    }
  };

  const handleCreateWatchlistGroup = async (rawName: string) => {
    const name = rawName.trim();
    if (!name) return;
    try {
      const res = await api.createWatchlistGroup(name);
      await queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      setWatchGroupFilter(res.name);
      toast.ok(`已新建自选分组「${res.name}」`);
    } catch (err) {
      toast.error((err as Error).message || "新建分组失败");
      throw err;
    }
  };

  const handleDeleteWatchlistGroup = async (groupName: string) => {
    try {
      const res = await api.deleteWatchlistGroup(groupName, "move_to_default");
      await queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      if (watchGroupFilter === groupName) {
        setWatchGroupFilter("ALL");
      }
      toast.ok(
        res.moved_count > 0
          ? `已删除分组「${groupName}」，组内 ${res.moved_count} 只标的已自动归入「${DEFAULT_WATCHLIST_GROUP}」`
          : `已删除分组「${groupName}」`
      );
    } catch (err) {
      toast.error((err as Error).message || "删除分组失败");
    }
  };

  const handleBatchImportWatchlist = async (payload: {
    raw_text?: string;
    content_base64?: string;
  }) => {
    setImportingWatch(true);
    try {
      const targetGroup =
        watchGroupFilter === "ALL" || activeDynamicGroup
          ? DEFAULT_WATCHLIST_GROUP
          : watchGroupFilter;
      const res = await api.importWatchlistBatch({ ...payload, group_name: targetGroup });
      await watchlistQuery.refetch();
      toast.ok(
        `自选导入完成：识别 ${res.parsed_count} 只，新增 ${res.added_count} 只（跳过重复 ${res.skipped_count}）`
      );
      setWatchImportText("");
      setShowWatchImport(false);
    } catch (err) {
      toast.error((err as Error).message || "批量导入自选失败");
    } finally {
      setImportingWatch(false);
    }
  };

  const handleWatchFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    try {
      const b64 = await readFileAsBase64(file);
      await handleBatchImportWatchlist({ content_base64: b64 });
    } catch (err) {
      toast.error((err as Error).message || "读取自选文件失败");
    }
  };

  const handleDeleteWatchlist = (row: WatchlistEntry) => {
    const prevSnapshot = watchlistQuery.data;
    scheduleUndoable({
      key: `wl-del-${row.id}`,
      message: `已移出 ${row.name} (${row.symbol})`,
      applyOptimistic: () => {
        queryClient.setQueryData(["watchlist"], (old: typeof prevSnapshot) =>
          old ? { ...old, items: old.items.filter((item) => item.id !== row.id) } : old
        );
      },
      rollback: () => {
        if (prevSnapshot) queryClient.setQueryData(["watchlist"], prevSnapshot);
      },
      commit: () => api.deleteWatchlist(row.id),
      keepaliveFlush: () => {
        void api.deleteWatchlist(row.id, { keepalive: true });
      },
    });
  };

  const handleTriggerEodSync = async (submission = jobSubmission()) => {
    setSyncingEod(true);
    try {
      const res = await api.triggerAutoSyncNow(false, submission);
      await queryClient.cancelQueries({ queryKey: ["auto-sync-status"] });
      queryClient.setQueryData(["auto-sync-status"], res);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["breadth-distribution"] }),
        queryClient.invalidateQueries({ queryKey: ["deep-market-insight"] }),
        queryClient.invalidateQueries({ queryKey: ["sentiment-ladder"] }),
        queryClient.invalidateQueries({ queryKey: ["system-lake-health"] }),
      ]);
      if (!res.all_fresh || res.last_error) {
        toast.info(res.last_error || `截至 ${res.latest_closed_day} 的行情数据仍有缺口，请查看同步状态`);
      } else {
        toast.ok(
          res.last_actions.length > 0
            ? `核心行情已同步，${res.last_actions.join("、")}`
            : `核心行情已是最新（截至 ${res.latest_closed_day}）`
        );
      }
    } catch (err) {
      toast.error((err as Error).message || "行情同步失败", {
        action: {
          label: "重试",
          onClick: () => void handleTriggerEodSync(err instanceof JobTerminatedError ? undefined : submission),
        },
      });
    } finally {
      setSyncingEod(false);
    }
  };

  const handleSavePosition = async (e: React.FormEvent) => {
    e.preventDefault();
    setPosTouched(true);
    if (posValidation.hasError) return;

    setSavingPos(true);
    try {
      const next = await api.upsertPortfolioPosition({
        symbol: posSymbol.trim(),
        shares: Number(posShares),
        avg_cost: Number(posCost),
        stop_loss: posStop.trim() ? Number(posStop) : undefined,
        target_price: posTarget.trim() ? Number(posTarget) : undefined,
      });
      queryClient.setQueryData(["portfolio"], next);
      setPosSymbol("");
      setPosShares("");
      setPosCost("");
      setPosStop("");
      setPosTarget("");
      setPosTouched(false);
      if (posValidation.warnings.length > 0) {
        toast.warn("模拟持仓已录入", { detail: posValidation.warnings.join("；") });
      } else {
        toast.ok("模拟持仓已更新");
      }
    } catch (err) {
      toast.error((err as Error).message || "保存模拟持仓失败");
    } finally {
      setSavingPos(false);
    }
  };

  const handlePatchPositionInline = async (sym: string, stopVal: number | null, targetVal: number | null) => {
    try {
      const next = await api.patchPortfolioPosition(sym, {
        stop_loss: stopVal,
        clear_stop_loss: stopVal === null,
        target_price: targetVal,
        clear_target_price: targetVal === null,
      });
      queryClient.setQueryData(["portfolio"], next);
      setEditingPosSym(null);
      toast.ok(`已实时更新 ${sym} 止损/止盈保护线`);
    } catch (err) {
      toast.error((err as Error).message || "更新止损/止盈失败");
    }
  };

  const handleDeletePosition = (sym: string, name: string) => {
    const prevPortfolio = portfolioQuery.data;
    scheduleUndoable({
      key: `pos-del-${sym}`,
      message: `已移除模拟持仓 ${name} (${sym})`,
      applyOptimistic: () => {
        queryClient.setQueryData(["portfolio"], (old: typeof prevPortfolio) =>
          old ? { ...old, positions: old.positions.filter((p) => p.symbol !== sym) } : old
        );
      },
      rollback: () => {
        if (prevPortfolio) queryClient.setQueryData(["portfolio"], prevPortfolio);
      },
      commit: async () => {
        const next = await api.deletePortfolioPosition(sym);
        queryClient.setQueryData(["portfolio"], next);
      },
      keepaliveFlush: () => {
        void api.deletePortfolioPosition(sym, { keepalive: true });
      },
    });
  };

  const handleSaveCapital = async (e: React.FormEvent) => {
    e.preventDefault();
    const val = Number(capitalInput);
    if (!Number.isFinite(val) || val <= 0) {
      toast.error("账户总本金须为大于 0 的数字");
      return;
    }
    try {
      const next = await api.updatePortfolioCapital(val);
      queryClient.setQueryData(["portfolio"], next);
      setEditingCapital(false);
      toast.ok(`账户总本金已更新为 ${(val / 10000).toFixed(2)} 万元`);
    } catch (err) {
      toast.error((err as Error).message || "更新本金失败");
    }
  };

  const deckFetching = useIsFetching({ queryKey: ["command-deck"] });
  const anyFetching =
    indicesQuery.isFetching || watchlistQuery.isFetching || breadthQuery.isFetching || deckFetching > 0;
  return { navigate, intervalMs, macroRadarExpanded, setMacroRadarExpanded, distTab, setDistTab,
    lowerDeckTab, setLowerDeckTab, watchGroupFilter, setWatchGroupFilter, watchSearch, setWatchSearch,
    watchViewMode, setWatchViewMode, syncingEod, showWatchImport,
    setShowWatchImport, watchImportText, setWatchImportText, importingWatch, watchFileRef,
    posSymbol, setPosSymbol, posShares, setPosShares, posCost, setPosCost, posStop, setPosStop,
    posTarget, setPosTarget, posTouched, setPosTouched, savingPos, editingPosSym, setEditingPosSym,
    editPosStop, setEditPosStop, editPosTarget, setEditPosTarget, capitalInput, setCapitalInput,
    editingCapital, setEditingCapital, excludeStBreadth, setExcludeStBreadth, indicesQuery,
    watchlistQuery, dynamicGroupsQuery, dynamicGroupItemsQuery, dynamicGroups, activeDynamicGroup,
    activeDynamicGroupLive, refreshingDynId, pinningSym, breadthQuery, globalMacroStrip, autoSync,
    indices, watchlist, breadthDist, macro, portfolio, ws, liveIndices, liveWatchlist, watchGroups,
    sortedRows, sortKey, sortDir, toggleSort, watchSparkMap, watchSparkLoading,
    portfolioSparkMap, portfolioSparkLoading, maxAmount, maxBucketCount, posValidation, refreshAll: refreshActivePage,
    handleRefreshDynamicGroup, handleChangeDynamicScope, handleDeleteDynamicGroup,
    handleCreateWatchlistGroup, handleDeleteWatchlistGroup,
    handlePinDynamicStock, handleBatchImportWatchlist,
    handleWatchFileChange, handleDeleteWatchlist, handleTriggerEodSync, handleSavePosition,
    handlePatchPositionInline, handleDeletePosition, handleSaveCapital, anyFetching,
  } as const;
}
