import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { type SecuritySearchResolution } from "../components/ui/primitives";
import { type CompareStockCurve } from "../components/widgets/MultiStockIntradayCompare";
import { useBatchIntradayCurves } from "../hooks/useBatchIntradayCurves";
import { useEChart } from "../hooks/useEChart";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../lib/chartTheme";
import { CANONICAL_1M_HHMM } from "../lib/intradayChart";
import { formatPct, trendClass } from "../lib/format";
import { useLinkageDrawer } from "../stores/linkageDrawer";
import { toast } from "../stores/toast";
import type {
  CompareGroupPreset,
  IntradaySectorRadarResponse,
  IntradaySentimentPoint,
  SectorRaceSeries,
} from "../types/market";

function SectorRaceChart({
  series,
  onPickSector,
}: {
  series: SectorRaceSeries[];
  onPickSector: (theme: string) => void;
}) {
  const domRef = useEChart(
    (t) => {
      const valid = series.filter((s) => s.points.length > 0);
      if (valid.length === 0) return null;
      const p = getDynamicChartPalette(t);
      // 将板块赛跑图统一映射到 A 股标准 241 分钟等距交易轴，消除采样稀疏导致的横轴视觉跳跃
      const rawTimes = Array.from(
        new Set(valid.flatMap((s) => s.points.map((pt) => pt.tick_time.slice(0, 5))))
      ).sort();
      const lastRaw = rawTimes[rawTimes.length - 1] || "15:00";
      let maxSlot = CANONICAL_1M_HHMM.length - 1;
      for (let i = CANONICAL_1M_HHMM.length - 1; i >= 0; i--) {
        if (CANONICAL_1M_HHMM[i] <= lastRaw) {
          maxSlot = i;
          break;
        }
      }
      const allTimes =
        rawTimes.length > 0 && rawTimes[0] >= "09:30" && rawTimes[0] <= "15:00"
          ? (CANONICAL_1M_HHMM.slice(0, Math.max(10, maxSlot + 1)) as unknown as string[])
          : rawTimes;

      const attackColors = [t.up, t.accent, p.ma10, p.ma20, p.ma60];
      const retreatColors = [t.down, p.ma30, t.muted];
      let aIdx = 0;
      let rIdx = 0;

      const eSeries = valid.map((s) => {
        const color =
          s.side === "attack"
            ? attackColors[aIdx++ % attackColors.length]
            : retreatColors[rIdx++ % retreatColors.length];
        const ptMap = new Map(s.points.map((x) => [x.tick_time.slice(0, 5), x.avg_pct]));
        let carry: number | null = null;
        return {
          name: `${s.side === "attack" ? "▲" : "▼"} ${s.theme}`,
          type: "line",
          showSymbol: false,
          connectNulls: false,
          smooth: 0.15,
          lineStyle: {
            color,
            width: s.side === "attack" ? 2.1 : 1.5,
            type: s.side === "attack" ? "solid" : "dashed",
          },
          itemStyle: { color },
          data: allTimes.map((tk) => {
            const v = ptMap.get(tk);
            if (v !== undefined) {
              carry = v;
              return v;
            }
            return carry;
          }),
        };
      });

      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = params as Array<{
              axisValue: string;
              seriesName: string;
              color: string;
              value: number | null;
            }>;
            if (!list?.length) return "";
            const rows = list
              .filter((x) => x.value != null)
              .sort((a, b) => (b.value ?? -999) - (a.value ?? -999))
              .map(
                (x) =>
                  `<div style="display:flex;justify-content:space-between;gap:10px;">
                    <span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${x.color};margin-right:5px;"></span>${x.seriesName}</span>
                    <b style="font-family:${t.fontMono};">${(x.value ?? 0) >= 0 ? "+" : ""}${(x.value ?? 0).toFixed(2)}%</b>
                  </div>`
              )
              .join("");
            return `<div style="font-size:11px;margin-bottom:4px;color:${t.muted};">${list[0].axisValue} 板块强弱赛跑</div>${rows}`;
          },
        }),
        legend: {
          top: 0,
          left: 4,
          right: 4,
          type: "scroll",
          textStyle: { color: t.muted, fontSize: 11 },
          itemWidth: 14,
          itemHeight: 8,
        },
        grid: { left: 44, right: 14, top: 34, bottom: 24 },
        xAxis: {
          type: "category",
          boundaryGap: false,
          data: allTimes,
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: {
            color: t.faint,
            fontSize: 10,
            fontFamily: t.fontMono,
            interval: 0,
            formatter: (val: string, idx: number) => {
              if (allTimes.length > 20) {
                const lastIdx = allTimes.length - 1;
                if (idx === 0 || idx === lastIdx) return val;
                if (
                  (val === "10:30" || val === "11:30" || val === "14:00" || val === "15:00") &&
                  idx >= 16 &&
                  lastIdx - idx >= 18
                ) {
                  return val;
                }
                return "";
              }
              return val;
            },
          },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: {
            color: t.faint,
            fontSize: 10,
            fontFamily: t.fontMono,
            formatter: (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(1)}%`,
          },
          splitLine: { lineStyle: { color: p.gridLine } },
        },
        series: eSeries.map((sr, i) =>
          i === 0
            ? {
                ...sr,
                markLine: {
                  silent: true,
                  symbol: "none",
                  lineStyle: { color: t.lineStrong, type: "dashed" },
                  label: { show: false },
                  data: [{ yAxis: 0 }],
                },
              }
            : sr
        ),
      };
    },
    [series]
  );

  return (
    <div className="space-y-1.5">
      <div ref={domRef} className="h-[270px] w-full" />
      <div className="flex flex-wrap items-center gap-1.5 px-2 pb-1">
        <span className="text-2xs text-faint">点击一键解剖分时联动：</span>
        {series.map((s) => (
          <button
            key={s.theme}
            type="button"
            onClick={() => onPickSector(s.theme)}
            className="rounded border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-fg hover:border-accent hover:text-accent"
          >
            {s.theme}{" "}
            <span className={`num ${trendClass(s.latest_pct)}`}>{formatPct(s.latest_pct)}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

function IntradaySentimentMicroChart({ points }: { points: IntradaySentimentPoint[] }) {
  const domRef = useEChart(
    (t) => {
      if (points.length === 0) return null;
      const p = getDynamicChartPalette(t);
      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = params as Array<{ dataIndex: number }>;
            const pt = list?.length ? points[list[0].dataIndex] : undefined;
            if (!pt) return "";
            return `${pt.tick_time} [${pt.stage}]<br/>情绪分: <b>${pt.score}</b> · 涨停 ${pt.limit_up_count} / 炸板 ${pt.broken_count} / 跌停 ${pt.limit_down_count}<br/>炸板率: ${pt.broken_rate}% · 红盘比: ${pt.up_ratio}% · 大面 ${pt.big_drawdown_count} 家`;
          },
        }),
        legend: {
          top: 0,
          textStyle: { color: t.muted, fontSize: 11 },
        },
        grid: { left: 40, right: 44, top: 30, bottom: 24 },
        xAxis: {
          type: "category",
          data: points.map((x) => x.tick_time),
          axisLine: { lineStyle: { color: t.line } },
          axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
        },
        yAxis: [
          {
            type: "value",
            min: 0,
            max: 100,
            axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
            splitLine: { lineStyle: { color: p.gridLine } },
          },
          {
            type: "value",
            axisLabel: {
              color: t.faint,
              fontSize: 10,
              fontFamily: t.fontMono,
              formatter: "{value}%",
            },
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: "情绪温度",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.2,
            showSymbol: points.length <= 3,
            lineStyle: { color: t.accent, width: 2 },
            itemStyle: { color: t.accent },
            areaStyle: { color: p.accentArea },
            data: points.map((x) => x.score),
          },
          {
            name: "实时炸板率%",
            type: "line",
            yAxisIndex: 1,
            smooth: 0.2,
            showSymbol: false,
            lineStyle: { color: t.down, width: 1.5, type: "dashed" },
            itemStyle: { color: t.down },
            data: points.map((x) => x.broken_rate),
          },
          {
            name: "全市场红盘比%",
            type: "line",
            yAxisIndex: 1,
            smooth: 0.2,
            showSymbol: false,
            lineStyle: { color: t.up, width: 1.3 },
            itemStyle: { color: t.up },
            data: points.map((x) => x.up_ratio),
          },
        ],
      };
    },
    [points]
  );

  if (points.length === 0) {
    return (
      <div className="flex h-[270px] items-center justify-center text-xs text-faint">
        盘中交易时段每分钟自动记录情绪微观轨迹，或点击右上角「采样当前帧」立即生成节点
      </div>
    );
  }
  return <div ref={domRef} className="h-[270px] w-full" />;
}

export { SectorRaceChart, IntradaySentimentMicroChart };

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
      retreat_sectors: rawRadar.retreat_sectors.length > 0 ? rawRadar.retreat_sectors : prev.retreat_sectors,
      fan_rotation:
        rawRadar.fan_rotation && rawRadar.fan_rotation.top3_amount_share_pct > 0
          ? rawRadar.fan_rotation
          : prev.fan_rotation,
      seesaw_pairs: rawRadar.seesaw_pairs.length > 0 ? rawRadar.seesaw_pairs : prev.seesaw_pairs,
    };
  }, [rawRadar, radarDegraded]);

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
    radarDegraded, radar, cockpitQuery, handleQuickLookup, handleCaptureFrame, playbook,
    fan, negWall, stanceColorVar, activeWingRows, activeHotRows, radarCurves, radarCurvesLoading,
  } as const;
}
