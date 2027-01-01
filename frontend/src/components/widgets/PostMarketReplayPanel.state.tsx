import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useBatchIntradayCurves } from "../../hooks/useBatchIntradayCurves";
import { api } from "../../lib/api";
import { useLinkageDrawer } from "../../stores/linkageDrawer";
import { toast } from "../../stores/toast";
import type { LhbBranchLabelItem, LhbSeatProfile, LhbSeatRow } from "../../types/market";
import { type CompareStockCurve } from "./MultiStockIntradayCompare";

interface Props {
  tradeDate?: string;
  enabled?: boolean;
}

const SEAT_CATEGORY_OPTIONS: Array<{ value: LhbBranchLabelItem["seat_category"]; label: string }> = [
  { value: "locked_hot_money", label: "一线实力/格局游资" },
  { value: "pioneer_hot_money", label: "短线点火/兑现敏感" },
  { value: "quant_hf", label: "高频量化/做T席位" },
  { value: "lhasa_retail", label: "互联网散户大本营" },
  { value: "institution", label: "机构专用/长线" },
  { value: "normal_branch", label: "常规席位" },
];

const SOURCE_BADGE: Record<string, string> = {
  user_label: "自定义",
  editable_label: "可编辑库",
  dynamic_behavior: "动态战绩",
  institutional: "制度识别",
};

export { type Props, SEAT_CATEGORY_OPTIONS, SOURCE_BADGE };

export function usePostMarketReplayPanelState({ tradeDate, enabled = true }: Props) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);

  const [selectedConcept, setSelectedConcept] = useState<string>("");
  const [subTab, setSubTab] = useState<"watch" | "replay" | "lhb" | "abnormal">("watch");
  const [expandedLhb, setExpandedLhb] = useState<string | null>(null);
  const [archiving, setArchiving] = useState(false);
  const [customCompareSyms, setCustomCompareSyms] = useState<string[]>([]);

  // 动态龙虎榜席位管理与在线打标状态
  const [syncingStats, setSyncingStats] = useState(false);
  const [showLabelMgr, setShowLabelMgr] = useState(false);
  const [labelKw, setLabelKw] = useState("");
  const [labelCat, setLabelCat] = useState<LhbBranchLabelItem["seat_category"]>("locked_hot_money");
  const [labelText, setLabelText] = useState("");
  const [labelNote, setLabelNote] = useState("");
  const [savingLabel, setSavingLabel] = useState(false);

  // 切换历史复盘交易日时清空上次选中的概念与临时对比列表，防跨日错位
  useEffect(() => {
    setSelectedConcept("");
    setCustomCompareSyms([]);
  }, [tradeDate]);

  const replayQuery = useQuery({
    queryKey: ["post-market-replay", tradeDate || "", selectedConcept],
    queryFn: ({ signal }) =>
      api.getPostMarketReplay(
        { tradeDate: tradeDate || undefined, concept: selectedConcept || undefined },
        { signal }
      ),
    enabled,
    placeholderData: keepPreviousData,
    staleTime: 60_000,
  });

  const labelsQuery = useQuery({
    queryKey: ["lhb-branch-labels"],
    queryFn: ({ signal }) => api.listLhbBranchLabels({ signal }),
    enabled: subTab === "lhb" && showLabelMgr,
    staleTime: 60_000,
  });

  const data = replayQuery.data;

  // 按当前复盘页签按需批量拉取个股 1m 分时走势图（供观察池联屏/卡片、卡位新旧龙直比、反核大长腿、龙虎榜与压异动行内展示）
  const activeTabSymbols = useMemo(() => {
    if (!data) return [];
    const list: string[] = [];
    if (subTab === "watch") {
      for (const item of data.high_recognition_watch_pool.slice(0, 14)) {
        list.push(item.symbol);
      }
    } else if (subTab === "replay") {
      for (const tk of data.takeover_events.slice(0, 8)) {
        list.push(tk.challenger_symbol);
        if (tk.old_leader_symbol) list.push(tk.old_leader_symbol);
      }
      for (const pr of data.panic_reversals.slice(0, 8)) {
        list.push(pr.symbol);
      }
    } else if (subTab === "lhb") {
      for (const p of data.lhb_seat_profiles.slice(0, 16)) {
        list.push(p.symbol);
      }
    } else if (subTab === "abnormal") {
      for (const ab of data.abnormal_suppress_radar.slice(0, 18)) {
        list.push(ab.symbol);
      }
    }
    return list;
  }, [data, subTab]);

  const { seriesMap: tabCurves, isLoading: tabCurvesLoading } = useBatchIntradayCurves(
    activeTabSymbols,
    {
      tradeDate: data?.trade_date || tradeDate,
      enabled: Boolean(data && activeTabSymbols.length > 0),
    }
  );

  // 核心观察池顶部多股同步分时对比组（默认取前 6 只高辨识度核心票，支持用户在下方任意卡片勾选增删）
  const watchCompareItems = useMemo<CompareStockCurve[]>(() => {
    if (!data) return [];
    const pool = data.high_recognition_watch_pool;
    const picked =
      customCompareSyms.length > 0
        ? pool.filter((it) => customCompareSyms.includes(it.symbol))
        : pool.slice(0, 6);
    return picked.map((it) => {
      const c = tabCurves[it.symbol];
      return {
        symbol: it.symbol,
        name: it.name,
        tag: `${it.theme}·${it.tactical_role.split(" ")[0]}`,
        pct_chg: it.pct_chg,
        dist_vwap_pct: c?.dist_vwap_pct,
        points: c?.points || [],
        events: c?.events || [],
      };
    });
  }, [data, customCompareSyms, tabCurves]);

  const activeCompareSymSet = useMemo(
    () => new Set(watchCompareItems.map((x) => x.symbol)),
    [watchCompareItems]
  );

  const toggleWatchCompare = (sym: string) => {
    if (!data) return;
    setCustomCompareSyms((prev) => {
      const base =
        prev.length > 0
          ? prev
          : data.high_recognition_watch_pool.slice(0, 6).map((x) => x.symbol);
      if (base.includes(sym)) {
        return base.length > 1 ? base.filter((x) => x !== sym) : base;
      }
      return [...base.slice(-5), sym];
    });
  };

  const handleAddToBattlePlan = async (item: (typeof data extends { high_recognition_watch_pool: infer P } | undefined ? P : never)[number]) => {
    try {
      await api.upsertBattlePlan({
        symbol: item.symbol,
        name: item.name,
        theme: item.theme,
        role: item.tactical_role,
        entry_trigger: item.scenarios.strong.trigger,
        invalidation_rule: item.scenarios.weak.trigger,
        notes: `${item.scenarios.position_hint} | 强:${item.scenarios.strong.action}`,
      });
      await queryClient.invalidateQueries({ queryKey: ["battle-plan"] });
      toast.ok(`已将「${item.name}」写入明日作战计划单（含强弱情景纪律）`);
    } catch (err) {
      toast.error((err as Error).message || "加入明日作战计划失败");
    }
  };

  const handleArchive1m = async () => {
    setArchiving(true);
    try {
      const res = await api.triggerPostReplayArchive1m(tradeDate);
      const { archive } = res;
      const message = `${archive.trade_date} 已归档 ${archive.archived_symbols}/${archive.symbols} 只、${archive.bars_written} 条 1m 分时，更新 ${res.genes.written} 只股性基因`;
      if (archive.missing_symbols.length) {
        toast.warn(`${message}，${archive.missing_symbols.length} 只缺少当日分时`);
      } else {
        toast.ok(message);
      }
      void replayQuery.refetch();
    } catch (err) {
      toast.error((err as Error).message || "分时归档失败");
    } finally {
      setArchiving(false);
    }
  };

  const handleSyncBranchStats = async () => {
    setSyncingStats(true);
    try {
      const res = await api.syncLhbBranchStats("近一月");
      if (res.synced > 0) {
        toast.ok(`已同步最新 ${res.synced} 家活跃营业部近一月真实胜率统计`);
        await queryClient.invalidateQueries({ queryKey: ["post-market-replay"] });
        await queryClient.invalidateQueries({ queryKey: ["lhb-seat-profiles"] });
      } else {
        toast.info("东财营业部统计接口暂冷却，保留本地已同步胜率库");
      }
    } catch (err) {
      toast.error((err as Error).message || "同步营业部胜率库失败");
    } finally {
      setSyncingStats(false);
    }
  };

  const handleQuickTagBranch = (seat: LhbSeatRow) => {
    // 提取营业部最具辨识度的后半段地名/关键词便于用户编辑
    const shortKw = seat.branch_name
      .replace(/^.*证券(股份有限公司|有限责任公司)?/, "")
      .replace(/证券营业部$/, "")
      .trim() || seat.branch_name;
    setLabelKw(shortKw);
    setLabelText("");
    setLabelCat(
      (seat.seat_category as LhbBranchLabelItem["seat_category"]) || "locked_hot_money"
    );
    setLabelNote(`来自 ${seat.branch_name}`);
    setShowLabelMgr(true);
  };

  const handleSaveBranchLabel = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!labelKw.trim() || !labelText.trim()) {
      toast.error("请填写营业部关键词与自定义标签");
      return;
    }
    setSavingLabel(true);
    try {
      await api.upsertLhbBranchLabel({
        branch_keyword: labelKw.trim(),
        seat_category: labelCat,
        seat_label: labelText.trim(),
        note: labelNote.trim(),
      });
      toast.ok(`已保存席位标签「${labelText.trim()}」，画像实时重算生效`);
      setLabelKw("");
      setLabelText("");
      setLabelNote("");
      void labelsQuery.refetch();
      await queryClient.invalidateQueries({ queryKey: ["post-market-replay"] });
      await queryClient.invalidateQueries({ queryKey: ["lhb-seat-profiles"] });
    } catch (err) {
      toast.error((err as Error).message || "保存席位标签失败");
    } finally {
      setSavingLabel(false);
    }
  };

  const handleDeleteBranchLabel = async (id: number) => {
    try {
      await api.deleteLhbBranchLabel(id);
      toast.ok("已移除该席位自定义标签");
      void labelsQuery.refetch();
      await queryClient.invalidateQueries({ queryKey: ["post-market-replay"] });
      await queryClient.invalidateQueries({ queryKey: ["lhb-seat-profiles"] });
    } catch (err) {
      toast.error((err as Error).message || "删除失败");
    }
  };

  const renderLhbBadgeColor = (lvl: LhbSeatProfile["profile_level"]) => {
    if (lvl === "bullish") return "var(--color-up)";
    if (lvl === "danger") return "var(--color-danger)";
    if (lvl === "warn") return "var(--color-warn)";
    return "var(--color-muted)";
  };
  return { tradeDate, enabled, navigate, openLinkage, selectedConcept, setSelectedConcept, subTab,
    setSubTab, expandedLhb, setExpandedLhb, archiving, customCompareSyms, setCustomCompareSyms,
    syncingStats, showLabelMgr, setShowLabelMgr, labelKw, setLabelKw, labelCat, setLabelCat,
    labelText, setLabelText, savingLabel, replayQuery, labelsQuery, data, tabCurves, tabCurvesLoading,
    watchCompareItems, activeCompareSymSet, toggleWatchCompare, handleAddToBattlePlan,
    handleArchive1m, handleSyncBranchStats, handleQuickTagBranch, handleSaveBranchLabel,
    handleDeleteBranchLabel, renderLhbBadgeColor,
  } as const;
}
