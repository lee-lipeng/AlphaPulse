import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { type SecuritySearchResolution } from "../components/ui/primitives";
import { type CompareStockCurve } from "../components/widgets/MultiStockIntradayCompare";
import { useBatchIntradayCurves } from "../hooks/useBatchIntradayCurves";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { useLinkageDrawer } from "../stores/linkageDrawer";
import { toast } from "../stores/toast";
import type {
  CompareGroupPreset,
  IntradaySectorRadarResponse,
} from "../types/market";

export function useSectorLinkagePageState() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);

  const [wingTab, setWingTab] = useState<"attack" | "retreat">("attack");
  const [chartTab, setChartTab] = useState<"race" | "sentiment">("race");
  const [hotTab, setHotTab] = useState<"surges" | "top">("surges");
  const [selectedConcept, setSelectedConcept] = useState<string>("");
  const [focusSymbol, setFocusSymbol] = useState<string>("");
  const [quickQuery, setQuickQuery] = useState<string>("");
  const [quickRes, setQuickRes] = useState<SecuritySearchResolution | null>(null);
  const [capturing, setCapturing] = useState(false);

  // v5.0 持久化跨板块多股分时联盯矩阵状态
  const [activeGroupId, setActiveGroupId] = useState<string>("");
  const [newGroupName, setNewGroupName] = useState("");
  const [addSymInput, setAddSymInput] = useState("");
  const [addSymRes, setAddSymRes] = useState<SecuritySearchResolution | null>(null);
  const [savingGroups, setSavingGroups] = useState(false);

  const policy = useRefreshPolicy("anomaly");
  const radarQuery = useQuery({
    queryKey: ["intraday-sector-radar"],
    queryFn: ({ signal }) => api.getIntradaySectorRadar(undefined, { signal }),
    refetchInterval: policy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const compareGroupsQuery = useQuery({
    queryKey: ["compare-groups"],
    queryFn: ({ signal }) => api.getCompareGroups({ signal }),
    staleTime: 60_000,
  });

  const compareGroups: CompareGroupPreset[] = compareGroupsQuery.data?.groups || [];
  useEffect(() => {
    if (!activeGroupId && compareGroups.length > 0) {
      setActiveGroupId(compareGroups[0].id);
    }
  }, [compareGroups, activeGroupId]);

  const activeCompareGroup =
    compareGroups.find((g) => g.id === activeGroupId) || compareGroups[0] || null;
  const activeCompareSymbols = activeCompareGroup?.symbols || [];

  const {
    seriesMap: customCompareCurves,
    indexCurve: customIndexCurve,
    isLoading: customCompareLoading,
  } = useBatchIntradayCurves(activeCompareSymbols, {
    includeIndex: true,
    enabled: activeCompareSymbols.length > 0,
  });

  const customCompareItems = useMemo<CompareStockCurve[]>(() => {
    return activeCompareSymbols.map((sym) => {
      const c = customCompareCurves[sym];
      return {
        symbol: sym,
        name: c?.name || sym,
        pct_chg: c?.pct_chg ?? 0,
        dist_vwap_pct: c?.dist_vwap_pct,
        points: c?.points || [],
        events: c?.events || [],
      };
    });
  }, [activeCompareSymbols, customCompareCurves]);

  const persistCompareGroups = async (next: CompareGroupPreset[], msg?: string) => {
    setSavingGroups(true);
    try {
      const res = await api.saveCompareGroups(next);
      queryClient.setQueryData(["compare-groups"], { groups: res.groups });
      if (msg) toast.ok(msg);
    } catch (err) {
      toast.error((err as Error).message || "保存联盯分组失败");
    } finally {
      setSavingGroups(false);
    }
  };

  const handleAddSymbolToGroup = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetSym = (addSymRes?.symbol || addSymInput).trim().toUpperCase();
    if (!targetSym || (addSymRes && !addSymRes.canSubmit)) {
      toast.error("请先通过代码 / 名称 / 拼音选择要加入联盯的证券");
      return;
    }
    try {
      let resolved = targetSym;
      if (!/^\d{6}\.(SH|SZ|BJ)$/.test(resolved)) {
        const sr = await api.searchSecurities(resolved, 3);
        const hit = sr.items.find(
          (x) => x.symbol.toUpperCase() === resolved || x.code === resolved
        );
        if (hit) resolved = hit.symbol.toUpperCase();
      }
      const targetGroup = activeCompareGroup || {
        id: `grp-${Date.now()}`,
        name: "核心跨板块联盯",
        symbols: [],
      };
      if (targetGroup.symbols.includes(resolved)) {
        toast.info(`${resolved} 已在当前联盯组中`);
        setAddSymInput("");
        return;
      }
      const nextGroup: CompareGroupPreset = {
        ...targetGroup,
        symbols: [...targetGroup.symbols.slice(-7), resolved],
      };
      const exists = compareGroups.some((g) => g.id === targetGroup.id);
      const nextList = exists
        ? compareGroups.map((g) => (g.id === targetGroup.id ? nextGroup : g))
        : [...compareGroups, nextGroup];
      setActiveGroupId(nextGroup.id);
      setAddSymInput("");
      const displayLabel = addSymRes?.item
        ? `${addSymRes.item.name} (${resolved})`
        : resolved;
      await persistCompareGroups(nextList, `已将 ${displayLabel} 加入「${nextGroup.name}」同屏联盯`);
    } catch (err) {
      toast.error((err as Error).message || "添加联盯标的失败");
    }
  };

  const handleRemoveSymbolFromGroup = async (sym: string) => {
    if (!activeCompareGroup) return;
    const nextList = compareGroups.map((g) =>
      g.id === activeCompareGroup.id
        ? { ...g, symbols: g.symbols.filter((s) => s !== sym) }
        : g
    );
    await persistCompareGroups(nextList);
  };

  const handleCreateGroup = async () => {
    const nm = newGroupName.trim();
    if (!nm) return;
    const nextG: CompareGroupPreset = { id: `grp-${Date.now()}`, name: nm, symbols: [] };
    setNewGroupName("");
    setActiveGroupId(nextG.id);
    await persistCompareGroups([...compareGroups, nextG], `已新建跨板块联盯分组「${nm}」`);
  };

  const handleDeleteActiveGroup = async () => {
    if (!activeCompareGroup || compareGroups.length <= 1) return;
    const nextList = compareGroups.filter((g) => g.id !== activeCompareGroup.id);
    setActiveGroupId(nextList[0]?.id || "");
    await persistCompareGroups(nextList, `已删除联盯分组「${activeCompareGroup.name}」`);
  };

  const rawRadar = radarQuery.data;
  // 容灾保底：盘中若某次轮询因数据源限流退化导致进攻板块骤降为空，保留最近一帧有效快照并显式标示降级态
  const lastValidRadarRef = useRef<IntradaySectorRadarResponse | null>(null);
  if (rawRadar && rawRadar.attack_sectors.length > 0) {
    lastValidRadarRef.current = rawRadar;
  }
  const radarDegraded = Boolean(
    rawRadar &&
      rawRadar.trade_date === lastValidRadarRef.current?.trade_date &&
      rawRadar.flow_source !== "historical_archive" &&
      rawRadar.attack_sectors.length === 0 &&
      lastValidRadarRef.current &&
      lastValidRadarRef.current.attack_sectors.length > 0
  );
  const radar = useMemo<IntradaySectorRadarResponse | undefined>(() => {
    if (!rawRadar) return undefined;
    if (!radarDegraded || !lastValidRadarRef.current) return rawRadar;
    const prev = lastValidRadarRef.current;
    return {
      ...rawRadar,
      attack_sectors: prev.attack_sectors,
      sector_race_series: rawRadar.sector_race_series.length ? rawRadar.sector_race_series : prev.sector_race_series,
      retreat_sectors: rawRadar.retreat_sectors.length > 0 ? rawRadar.retreat_sectors : prev.retreat_sectors,
      fan_rotation:
        rawRadar.fan_rotation && rawRadar.fan_rotation.top3_amount_share_pct > 0
          ? rawRadar.fan_rotation
          : prev.fan_rotation,
      seesaw_pairs: rawRadar.seesaw_pairs.length > 0 ? rawRadar.seesaw_pairs : prev.seesaw_pairs,
    };
  }, [rawRadar, radarDegraded]);

  // 只有缺少连续观测时才请求补充分时，首屏资金榜和风险提示不等待成分查询。
  const races = radar?.sector_race_series ?? [];
  const sparseThemes = races.filter((s) => s.points.length < 2).map((s) => s.theme).sort();
  const sparseSentiment = (radar?.sentiment_intraday_curve?.length ?? 0) < 2;
  const tradeDate = radar?.trade_date ?? "";
  const needMinutes = Boolean(tradeDate && races.length && radar?.flow_source !== "historical_archive" &&
    (sparseThemes.length || sparseSentiment));
  const boards = races.map((r) => `${r.theme}:${r.board_code ?? ""}`).sort();
  const minuteQuery = useQuery({
    queryKey: ["sector-minute-samples", tradeDate, radar?.session, radar?.flow_source,
      boards, sparseThemes, sparseSentiment],
    enabled: needMinutes,
    queryFn: ({ signal }) => api.getSectorMinuteSamples(tradeDate, { signal }),
    // 同日同源的短暂刷新保留已显示的曲线，切换日期或来源不能借用旧样本。
    placeholderData: (prev, query) =>
      prev?.trade_date === tradeDate && query?.queryKey[3] === radar?.flow_source ? prev : undefined,
    staleTime: 60_000,
    retry: false,
    refetchInterval: policy.intervalMs ? Math.max(60_000, policy.intervalMs) : false,
  });
  const minuteSamples = needMinutes && minuteQuery.data?.trade_date === tradeDate ? minuteQuery.data : undefined;

  // 默认自动锁定当日最强资金进攻主线进入下方分时联动对比舱
  useEffect(() => {
    if (!selectedConcept && radar?.attack_sectors?.length) {
      setSelectedConcept(radar.attack_sectors[0].theme);
    }
  }, [radar, selectedConcept]);

  const cockpitQuery = useQuery({
    queryKey: ["sector-linkage-compare", selectedConcept, focusSymbol],
    queryFn: ({ signal }) =>
      api.getSectorLinkageCompare(
        {
          concept: selectedConcept,
          symbol: focusSymbol,
          includeBars: true,
        },
        { signal }
      ),
    enabled: Boolean(selectedConcept || focusSymbol),
    refetchInterval: policy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const handleQuickLookup = (e: React.FormEvent) => {
    e.preventDefault();
    const q = (quickRes?.symbol || quickQuery).trim();
    if (!q) return;
    if (quickRes?.item || /^\d{6}(\.(SH|SZ|BJ))?$/i.test(q)) {
      setFocusSymbol((quickRes?.item?.symbol || q).toUpperCase());
      setSelectedConcept("");
    } else {
      // 既支持输入板块名（如 华为算力/机器人），也支持输入个股简称（后端自动解析）
      setSelectedConcept(q);
      setFocusSymbol(q);
    }
  };

  const handleCaptureFrame = async () => {
    setCapturing(true);
    try {
      const res = await api.triggerIntradayFrameCapture();
      if (res.captured) {
        toast.ok(`已采样 ${res.tick_time} 板块强度与情绪帧（${res.sectors_written ?? 0} 个板块）`);
        void radarQuery.refetch();
        void queryClient.invalidateQueries({ queryKey: ["sector-minute-samples", tradeDate] });
      } else {
        toast.info("当前未写入新帧，请确认行情快照就绪");
      }
    } catch (err) {
      toast.error((err as Error).message || "采样失败");
    } finally {
      setCapturing(false);
    }
  };

  const playbook = radar?.decision_playbook;
  const fan = radar?.fan_rotation;
  const negWall = radar?.negative_feedback_wall;

  const stanceColorVar =
    playbook?.stance_level === "danger"
      ? "var(--color-danger)"
      : playbook?.stance_level === "ok"
        ? "var(--color-up)"
        : "var(--color-warn)";

  const activeWingRows = wingTab === "attack" ? radar?.attack_sectors || [] : radar?.retreat_sectors || [];
  const activeHotRows = hotTab === "surges" ? radar?.hot_rank_surges || [] : radar?.hot_rank_top || [];

  // 批量拉取双翼领涨锚 + 负反馈墙 + 人气飙升榜前排标的的 1m 分时走势图
  const radarSparkSymbols = useMemo(() => {
    const list: string[] = [];
    for (const r of activeWingRows.slice(0, 10)) {
      if (r.leader_symbol) list.push(r.leader_symbol);
    }
    for (const it of (negWall?.items || []).slice(0, 10)) {
      list.push(it.symbol);
    }
    for (const h of activeHotRows.slice(0, 12)) {
      list.push(h.symbol);
    }
    return list;
  }, [activeWingRows, negWall, activeHotRows]);

  const { seriesMap: radarCurves, isLoading: radarCurvesLoading } = useBatchIntradayCurves(
    radarSparkSymbols,
    { enabled: radarSparkSymbols.length > 0 }
  );
  return { navigate, openLinkage, wingTab, setWingTab, chartTab, setChartTab, hotTab, setHotTab,
    selectedConcept, setSelectedConcept, focusSymbol, setFocusSymbol, quickQuery, setQuickQuery,
    setQuickRes, capturing, setActiveGroupId, newGroupName, setNewGroupName, addSymInput,
    setAddSymInput, addSymRes, setAddSymRes, savingGroups, radarQuery, compareGroups, activeCompareGroup,
    activeCompareSymbols, customIndexCurve, customCompareLoading, customCompareItems, handleAddSymbolToGroup,
    handleRemoveSymbolFromGroup, handleCreateGroup, handleDeleteActiveGroup, lastValidRadarRef,
    radarDegraded, radar, needMinutes, minuteSamples, minuteQuery, cockpitQuery, handleQuickLookup, handleCaptureFrame, playbook,
    fan, negWall, stanceColorVar, activeWingRows, activeHotRows, radarCurves, radarCurvesLoading,
  } as const;
}
