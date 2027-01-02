import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { type SecuritySearchResolution } from "../components/ui/primitives";
import { useBatchIntradayCurves } from "../hooks/useBatchIntradayCurves";
import { useMarketSocket } from "../hooks/useMarketSocket";
import { api } from "../lib/api";
import { useLinkageDrawer } from "../stores/linkageDrawer";
import { useQuickPeek } from "../stores/quickPeek";
import { toast } from "../stores/toast";
import type { SecuritySearchItem } from "../types/market";

const LAYOUTS = {
  "2x2": { maxSlots: 4, chartHeight: 156 },
  "3x2": { maxSlots: 6, chartHeight: 122 },
  "3x3": { maxSlots: 9, chartHeight: 92 },
};

export type GridLayoutMode = keyof typeof LAYOUTS;
export const MAX_MONITORS = Math.max(...Object.values(LAYOUTS).map((layout) => layout.maxSlots));
export const MONITOR_OPTIONS = (Object.keys(LAYOUTS) as GridLayoutMode[]).map((value) => ({
  value,
  label: value.replace("x", "×") + " (" + LAYOUTS[value].maxSlots + "窗)",
}));

interface MonitorSlot {
  symbol: string;
  name: string;
}

const STORAGE_KEY_SLOTS = "alphapulse.v1.monitor.slots.v1";
const STORAGE_KEY_LAYOUT = "alphapulse.v1.monitor.layout.v1";

const DEFAULT_INDEX_PRESET: MonitorSlot[] = [
  { symbol: "000001.SH", name: "上证指数" },
  { symbol: "399006.SZ", name: "创业板指" },
  { symbol: "000852.SH", name: "中证1000" },
  { symbol: "000300.SH", name: "沪深300" },
  { symbol: "000688.SH", name: "科创50" },
  { symbol: "399001.SZ", name: "深证成指" },
];

function loadSavedSlots(): MonitorSlot[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY_SLOTS);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((x) => x && typeof x.symbol === "string")
      .map((x) => ({ symbol: String(x.symbol).toUpperCase(), name: String(x.name || x.symbol) }))
      .slice(0, MAX_MONITORS);
  } catch {
    return [];
  }
}

function loadSavedLayout(): GridLayoutMode {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY_LAYOUT);
    const saved = MONITOR_OPTIONS.find(({ value }) => value === raw);
    if (saved) return saved.value;
  } catch {
    // ignore
  }
  return "3x2";
}

export function useMultiMonitorState() {
  const navigate = useNavigate();
  const openPeek = useQuickPeek((s) => s.openPeek);
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);

  const [layout, setLayout] = useState<GridLayoutMode>(loadSavedLayout);
  const [slots, setSlots] = useState<MonitorSlot[]>(loadSavedSlots);
  const [initialized, setInitialized] = useState(() => loadSavedSlots().length > 0);
  const [inputQuery, setInputQuery] = useState("");
  const [selectedItem, setSelectedItem] = useState<SecuritySearchItem | null>(null);
  const [addRes, setAddRes] = useState<SecuritySearchResolution | null>(null);
  const [adding, setAdding] = useState(false);

  const { maxSlots, chartHeight } = LAYOUTS[layout];

  const watchQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: ({ signal }) => api.getWatchlist({ signal }),
    staleTime: 30_000,
  });

  const pfQuery = useQuery({
    queryKey: ["portfolio"],
    queryFn: ({ signal }) => api.getPortfolio({ signal }),
    staleTime: 30_000,
  });

  const sentimentQuery = useQuery({
    queryKey: ["sentiment-ladder", true],
    queryFn: ({ signal }) => api.getSentimentLadder({ signal }, true),
    staleTime: 30_000,
  });

  const battlePlanQuery = useQuery({
    queryKey: ["battle-plan", "today"],
    queryFn: ({ signal }) => api.getBattlePlan(undefined, { signal }),
    staleTime: 45_000,
  });

  const planBySym = useMemo(() => {
    const m = new Map<string, (NonNullable<typeof battlePlanQuery.data>["items"])[number]>();
    for (const p of battlePlanQuery.data?.items || []) m.set(p.symbol.toUpperCase(), p);
    return m;
  }, [battlePlanQuery.data?.items]);

  // 首次访问若本地未保存自订盯盘墙，则按「持仓 + 自选 + 核心指数」自动填满首屏
  useEffect(() => {
    if (initialized) return;
    if (watchQuery.isLoading || pfQuery.isLoading) return;
    const merged: MonitorSlot[] = [];
    const seen = new Set<string>();
    const push = (sym: string, nm: string) => {
      const up = sym.toUpperCase();
      if (seen.has(up) || merged.length >= MAX_MONITORS) return;
      seen.add(up);
      merged.push({ symbol: up, name: nm || up });
    };
    for (const p of pfQuery.data?.positions || []) push(p.symbol, p.name);
    for (const w of watchQuery.data?.items || []) push(w.symbol, w.name);
    for (const idx of DEFAULT_INDEX_PRESET) push(idx.symbol, idx.name);
    setSlots(merged.slice(0, MAX_MONITORS));
    setInitialized(true);
  }, [initialized, watchQuery.isLoading, pfQuery.isLoading, watchQuery.data, pfQuery.data]);

  useEffect(() => {
    if (!initialized) return;
    try {
      window.localStorage.setItem(STORAGE_KEY_SLOTS, JSON.stringify(slots));
    } catch {
      // ignore
    }
  }, [slots, initialized]);

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY_LAYOUT, layout);
    } catch {
      // ignore
    }
  }, [layout]);

  const visibleSlots = useMemo(() => slots.slice(0, maxSlots), [slots, maxSlots]);
  const visibleSymbols = useMemo(() => visibleSlots.map((s) => s.symbol), [visibleSlots]);

  const ws = useMarketSocket(visibleSymbols);
  const { seriesMap, isLoading: curvesLoading, isFetching: curvesFetching, refetch } =
    useBatchIntradayCurves(visibleSymbols, {
      enabled: visibleSymbols.length > 0,
    });

  const watchBySym = useMemo(() => {
    const m = new Map<string, (NonNullable<typeof watchQuery.data>["items"])[number]>();
    for (const w of watchQuery.data?.items || []) m.set(w.symbol.toUpperCase(), w);
    return m;
  }, [watchQuery.data?.items]);

  const posBySym = useMemo(() => {
    const m = new Map<string, (NonNullable<typeof pfQuery.data>["positions"])[number]>();
    for (const p of pfQuery.data?.positions || []) m.set(p.symbol.toUpperCase(), p);
    return m;
  }, [pfQuery.data?.positions]);

  const handleAddSymbol = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetSymbol = (addRes?.symbol || inputQuery).trim().toUpperCase();
    const matchedItem = addRes?.item ?? selectedItem;
    if (!targetSymbol || (addRes && !addRes.canSubmit)) {
      toast.error("请先通过代码 / 名称 / 拼音选择有效证券");
      return;
    }
    setAdding(true);
    try {
      let target: MonitorSlot;
      if (matchedItem) {
        target = { symbol: matchedItem.symbol.toUpperCase(), name: matchedItem.name };
      } else {
        const sr = await api.searchSecurities(targetSymbol, 3);
        const hit = sr.items.find(
          (x) => x.symbol.toUpperCase() === targetSymbol || x.code === targetSymbol
        );
        target = { symbol: (hit?.symbol || targetSymbol).toUpperCase(), name: hit?.name || targetSymbol };
      }
      if (slots.some((s) => s.symbol === target.symbol)) {
        // 若已在列表中但被超出当前宫格数量隐藏，将其前置到首位立即可见
        setSlots((prev) => [target, ...prev.filter((x) => x.symbol !== target.symbol)]);
        toast.info(`已将 ${target.name} 置顶至盯盘墙首位`);
      } else {
        setSlots((prev) => [target, ...prev].slice(0, MAX_MONITORS));
        toast.ok(`已将 ${target.name} (${target.symbol}) 加入盯盘墙`);
      }
      setInputQuery("");
      setSelectedItem(null);
    } catch (err) {
      toast.error((err as Error).message || "添加盯盘标的失败");
    } finally {
      setAdding(false);
    }
  };

  const applyPreset = (kind: "watch" | "portfolio" | "leaders" | "indices") => {
    const next: MonitorSlot[] = [];
    const seen = new Set<string>();
    const add = (sym: string, name: string) => {
      const up = sym.toUpperCase();
      if (seen.has(up) || next.length >= MAX_MONITORS) return;
      seen.add(up);
      next.push({ symbol: up, name: name || up });
    };

    if (kind === "watch") {
      for (const w of watchQuery.data?.items || []) add(w.symbol, w.name);
      if (next.length === 0) {
        toast.warn("当前自选池为空，请先添加自选股");
        return;
      }
      setSlots(next);
      toast.ok(`已一键载入 ${next.length} 只自选股至盯盘墙`);
      return;
    }

    if (kind === "portfolio") {
      for (const p of pfQuery.data?.positions || []) add(p.symbol, p.name);
      if (next.length === 0) {
        toast.warn("当前暂无模拟持仓");
        return;
      }
      setSlots(next);
      toast.ok(`已一键载入 ${next.length} 只当前持仓至盯盘墙`);
      return;
    }

    if (kind === "leaders") {
      const lu = sentimentQuery.data?.pools?.limit_up || [];
      const sorted = [...lu].sort(
        (a, b) =>
          (b.continuous_boards || 0) - (a.continuous_boards || 0) ||
          (b.seal_amount || 0) - (a.seal_amount || 0)
      );
      for (const item of sorted) add(item.symbol, item.name);
      if (next.length === 0) {
        toast.warn("当前暂无涨停连板前排数据");
        return;
      }
      setSlots(next);
      toast.ok(`已一键载入今日连板前排 ${next.length} 只至盯盘墙`);
      return;
    }

    setSlots(DEFAULT_INDEX_PRESET);
    toast.ok("已切换为核心大盘宽基同屏墙");
  };

  const watchGroups = useMemo(() => {
    const map = new Map<string, MonitorSlot[]>();
    for (const w of watchQuery.data?.items || []) {
      const grp = w.group_name || "自选股";
      const list = map.get(grp) || [];
      list.push({ symbol: w.symbol.toUpperCase(), name: w.name || w.symbol });
      map.set(grp, list);
    }
    return Array.from(map.entries());
  }, [watchQuery.data?.items]);

  const hotThemes = useMemo(() => {
    const byTheme = new Map<string, MonitorSlot[]>();
    for (const item of sentimentQuery.data?.pools?.limit_up || []) {
      const th = (item.theme || "").trim();
      if (!th || th === "A股") continue;
      const list = byTheme.get(th) || [];
      if (!list.some((x) => x.symbol === item.symbol.toUpperCase())) {
        list.push({ symbol: item.symbol.toUpperCase(), name: item.name || item.symbol });
      }
      byTheme.set(th, list);
    }
    return Array.from(byTheme.entries())
      .filter(([, list]) => list.length >= 2)
      .sort((a, b) => b[1].length - a[1].length)
      .slice(0, 6);
  }, [sentimentQuery.data?.pools?.limit_up]);

  const gridCls = layout === "2x2"
    ? "grid-cols-1 @[600px]/main:grid-cols-2"
    : "grid-cols-1 @[600px]/main:grid-cols-2 @[1080px]/main:grid-cols-3";
  const peekList = visibleSlots.map((s) => ({ symbol: s.symbol, name: s.name }));

  return {
    navigate, openPeek, openLinkage, layout, setLayout, slots, setSlots, inputQuery,
    setInputQuery, setSelectedItem, addRes, setAddRes, adding, maxSlots, watchQuery, pfQuery,
    planBySym, visibleSlots, ws, seriesMap, curvesLoading, curvesFetching, refetch, watchBySym,
    posBySym, handleAddSymbol, applyPreset, watchGroups, hotThemes, gridCls, chartHeight,
    peekList,
  };
}
