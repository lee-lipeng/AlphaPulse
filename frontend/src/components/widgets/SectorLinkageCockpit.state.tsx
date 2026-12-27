import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ExternalLink } from "lucide-react";
import { useBatchIntradayCurves } from "../../hooks/useBatchIntradayCurves";
import { useEChart } from "../../hooks/useEChart";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import { formatAmount, formatPct, trendClass } from "../../lib/format";
import { useQuickPeek } from "../../stores/quickPeek";
import type { SectorLinkageCompareResponse, SectorOverlaySeries, SectorRoleKey, SectorRoleStock } from "../../types/market";
import { SyncedOverlayChart } from "./SectorLinkageCockpit.SyncedOverlayChart";

const ROLE_META: Record<
  Exclude<SectorRoleKey, "follower">,
  { title: string; subtitle: string; badgeCls: string }
> = {
  front_leader: {
    title: "前排情绪龙",
    subtitle: "空间高标 · 最早封板锚",
    badgeCls: "border-[var(--color-up)] text-up bg-canvas",
  },
  capacity_core: {
    title: "百亿容量中军",
    subtitle: "大资金定海神针 · 看 VWAP 承接",
    badgeCls: "border-[var(--color-info)] text-info bg-canvas",
  },
  pioneer_20cm: {
    title: "20cm 弹性套利",
    subtitle: "双创套利先锋 · 主板锁死首选",
    badgeCls: "border-[var(--color-accent)] text-accent bg-canvas",
  },
  low_catchup: {
    title: "低位补涨潜伏",
    subtitle: "近20日低位滞涨 · 刚放量启动",
    badgeCls: "border-[var(--color-ok)] text-ok bg-canvas",
  },
  drag_anchor: {
    title: "负反馈拖累锚",
    subtitle: "炸板 / 跌停 / 砸盘照妖镜",
    badgeCls: "border-[var(--color-down)] text-down bg-canvas",
  },
};

function MiniRoleIntradayCard({
  series,
  onSelectFocus,
  onOpenStock,
}: {
  series: SectorOverlaySeries;
  onSelectFocus: (sym: string) => void;
  onOpenStock: (sym: string) => void;
}) {
  const domRef = useEChart(
    (t) => {
      if (series.points.length === 0) return null;
      const p = getDynamicChartPalette(t);
      const xLabels = series.points.map((pt) => pt.hhmm);
      const lineColor = series.pct_chg >= 0 ? t.up : t.down;
      const volData = series.points.map((pt, idx) => {
        const prev = idx > 0 ? series.points[idx - 1].pct : 0;
        return {
          value: pt.volume,
          itemStyle: { color: pt.pct >= prev ? p.upVol : p.downVol },
        };
      });
      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          axisPointer: { type: "line", lineStyle: { color: p.crosshair } },
          formatter: (params: unknown) => {
            const list = params as Array<{ axisValue: string; seriesName: string; value: number | null }>;
            if (!list?.length) return "";
            return `${list[0].axisValue}<br/>${list
              .filter((x) => x.seriesName !== "量能" && x.value != null)
              .map((x) => `${x.seriesName}: <b>${(x.value ?? 0) >= 0 ? "+" : ""}${(x.value ?? 0).toFixed(2)}%</b>`)
              .join("<br/>")}`;
          },
        }),
        axisPointer: { link: [{ xAxisIndex: "all" }] },
        grid: [
          { left: 36, right: 8, top: 6, height: "62%" },
          { left: 36, right: 8, top: "73%", height: "18%" },
        ],
        xAxis: [
          {
            type: "category",
            gridIndex: 0,
            data: xLabels,
            axisLine: { lineStyle: { color: t.line } },
            axisTick: { show: false },
            axisLabel: { show: false },
          },
          {
            type: "category",
            gridIndex: 1,
            data: xLabels,
            axisLine: { lineStyle: { color: t.line } },
            axisTick: { show: false },
            axisLabel: {
              color: t.faint,
              fontSize: 9,
              fontFamily: t.fontMono,
              interval: Math.max(1, Math.floor(xLabels.length / 3)),
            },
          },
        ],
        yAxis: [
          {
            type: "value",
            gridIndex: 0,
            scale: true,
            splitNumber: 3,
            axisLabel: {
              color: t.faint,
              fontSize: 9,
              fontFamily: t.fontMono,
              formatter: (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(0)}%`,
            },
            splitLine: { lineStyle: { color: p.gridLine } },
          },
          {
            type: "value",
            gridIndex: 1,
            show: false,
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: "涨幅",
            type: "line",
            xAxisIndex: 0,
            yAxisIndex: 0,
            showSymbol: false,
            lineStyle: { color: lineColor, width: 1.7 },
            areaStyle: { color: series.pct_chg >= 0 ? p.upVol : p.downVol, opacity: 0.25 },
            data: series.points.map((pt) => pt.pct),
            markLine: {
              silent: true,
              symbol: "none",
              lineStyle: { color: t.lineStrong, type: "dashed", width: 1 },
              label: { show: false },
              data: [{ yAxis: 0 }],
            },
          },
          {
            name: "VWAP",
            type: "line",
            xAxisIndex: 0,
            yAxisIndex: 0,
            showSymbol: false,
            lineStyle: { color: p.vwap, width: 1.2 },
            data: series.points.map((pt) => pt.vwap_pct),
          },
          {
            name: "量能",
            type: "bar",
            xAxisIndex: 1,
            yAxisIndex: 1,
            data: volData,
            barMaxWidth: 2.5,
          },
        ],
      };
    },
    [series],
    "linkage-mini-grid"
  );

  return (
    <div
      className={`rounded-sm border bg-panel p-2 transition-colors ${
        series.is_focus ? "border-accent" : "border-line hover:border-line-strong"
      }`}
    >
      <div className="mb-1 flex items-center justify-between gap-1.5">
        <button
          type="button"
          onClick={() => onSelectFocus(series.symbol)}
          className="min-w-0 truncate text-left hover:text-accent"
          title="点击设为当前诱多诊断焦点"
        >
          <span className="text-xs font-semibold text-fg-strong">{series.name}</span>
          <span className="ml-1 rounded border border-line-strong px-1 py-0.2 text-2xs text-muted">
            {series.role_label.split("(")[0]}
          </span>
        </button>
        <div className="flex shrink-0 items-center gap-1.5">
          <span className={`num text-xs font-semibold ${trendClass(series.pct_chg)}`}>
            {formatPct(series.pct_chg)}
          </span>
          <button
            type="button"
            onClick={() => onOpenStock(series.symbol)}
            className="text-faint hover:text-accent"
            title="进入个股 K 线"
          >
            <ExternalLink className="h-3 w-3" />
          </button>
        </div>
      </div>
      <div className="mb-1 flex items-center justify-between text-2xs text-faint">
        <span className="num">VWAP偏离 {formatPct(series.dist_vwap_pct)}</span>
        {series.events.length > 0 && (
          <span className="truncate text-accent">
            {series.events.map((e) => `${e.hhmm}${e.label}`).slice(0, 2).join(" · ")}
          </span>
        )}
      </div>
      {series.points.length > 0 ? (
        <div ref={domRef} className="h-[132px] w-full" />
      ) : (
        <div className="flex h-[132px] items-center justify-center text-2xs text-faint">
          暂无 1m 分时（收盘后可一键归档）
        </div>
      )}
    </div>
  );
}

interface Props {
  data: SectorLinkageCompareResponse;
  indexCurve?: Array<{ hhmm: string; pct: number }>;
  onSelectConcept?: (concept: string) => void;
  onSelectFocusSymbol?: (symbol: string) => void;
  compact?: boolean;
  onAfterNavigate?: () => void;
}

export { ROLE_META, SyncedOverlayChart, MiniRoleIntradayCard, type Props };

export function useSectorLinkageCockpitState({
  data,
  indexCurve,
  onSelectConcept,
  onSelectFocusSymbol,
  compact = false,
  onAfterNavigate,
}: Props) {
  const navigate = useNavigate();
  const openPeek = useQuickPeek((s) => s.openPeek);
  const [chartMode, setChartMode] = useState<"both" | "overlay" | "grid">(
    compact ? "overlay" : "both"
  );
  const [showAllMembers, setShowAllMembers] = useState(false);
  const [pinnedSyms, setPinnedSyms] = useState<string[]>([]);

  const drive = data.drive_assessment;
  const trap = data.trap_diagnosis;
  const sum = data.sector_summary;

  // 汇总五类角色卡 + 可见成分股 + 手动加入对比标的，统一批量补齐尚未在 overlay_series 中的 1m 分时曲线
  const overlayBySym = useMemo(() => {
    const m = new Map<string, SectorOverlaySeries>();
    for (const s of data.overlay_series) m.set(s.symbol, s);
    return m;
  }, [data.overlay_series]);

  const missingCurveSyms = useMemo(() => {
    const syms: string[] = [];
    const seen = new Set<string>(
      data.overlay_series.filter((s) => s.points.length > 0).map((s) => s.symbol)
    );
    const push = (sym?: string) => {
      if (!sym || seen.has(sym)) return;
      seen.add(sym);
      syms.push(sym);
    };
    for (const s of pinnedSyms) push(s);
    for (const grp of Object.values(data.roles)) {
      for (const st of grp) push(st.symbol);
    }
    const visMembers = showAllMembers ? data.members.slice(0, 24) : data.members.slice(0, 12);
    for (const m of visMembers) push(m.symbol);
    return syms.slice(0, 28);
  }, [data.overlay_series, data.roles, data.members, showAllMembers, pinnedSyms]);

  const { seriesMap: extraCurves, isLoading: extraCurvesLoading } = useBatchIntradayCurves(
    missingCurveSyms,
    {
      tradeDate: data.is_historical ? data.trade_date : undefined,
      enabled: missingCurveSyms.length > 0,
    }
  );

  const memberBySym = useMemo(() => {
    const m = new Map<string, SectorRoleStock>();
    for (const item of data.members) m.set(item.symbol, item);
    for (const grp of Object.values(data.roles)) {
      for (const st of grp) {
        if (!m.has(st.symbol)) m.set(st.symbol, st);
      }
    }
    return m;
  }, [data.members, data.roles]);

  // 合并默认 6 只核心角色 + 用户自由勾选加入对比的成分股，实时进入顶部同轴叠加与微型联屏
  const effectiveOverlaySeries = useMemo<SectorOverlaySeries[]>(() => {
    const base = [...data.overlay_series];
    const baseSet = new Set(base.map((s) => s.symbol));
    for (const sym of pinnedSyms) {
      if (baseSet.has(sym)) continue;
      const meta = memberBySym.get(sym);
      const curve = extraCurves[sym];
      if (!meta && !curve) continue;
      baseSet.add(sym);
      base.push({
        symbol: sym,
        name: meta?.name || curve?.name || sym,
        role_key: meta?.role_key || "follower",
        role_label: meta?.role_label || "自定义对比",
        is_focus: Boolean(meta?.is_focus),
        pct_chg: meta?.pct_chg ?? curve?.pct_chg ?? 0,
        dist_vwap_pct: meta?.dist_vwap_pct ?? curve?.dist_vwap_pct ?? 0,
        points: curve?.points || [],
        events: curve?.events || [],
      });
    }
    return base;
  }, [data.overlay_series, pinnedSyms, memberBySym, extraCurves]);

  const togglePinCompare = (sym: string) => {
    setPinnedSyms((prev) =>
      prev.includes(sym) ? prev.filter((x) => x !== sym) : [...prev.slice(-3), sym]
    );
  };

  const getStockCurve = (sym: string) => {
    const ov = overlayBySym.get(sym);
    if (ov && ov.points.length > 0) return { points: ov.points, events: ov.events };
    const ex = extraCurves[sym];
    if (ex) return { points: ex.points, events: ex.events };
    return { points: [], events: [] };
  };

  const trapBorderVar =
    trap.risk_level === "danger"
      ? "var(--color-danger)"
      : trap.risk_level === "caution"
        ? "var(--color-warn)"
        : "var(--color-ok)";

  const driveColorVar =
    drive.score == null
      ? "var(--color-muted)"
      : drive.score >= 70
        ? "var(--color-up)"
        : drive.score >= 50
          ? "var(--color-accent)"
          : "var(--color-down)";

  const isClosedSession = data.session === "post_market" || data.session === "closed";
  const formatFlowSafe = (val: number) => {
    if (!Number.isFinite(val) || val === 0) return "—";
    return `${val > 0 ? "+" : ""}${formatAmount(val)}`;
  };
  const formatRet3mSafe = (val: number) => {
    if (isClosedSession && val === 0) return "—";
    return formatPct(val);
  };

  const goStock = (sym: string) => {
    onAfterNavigate?.();
    navigate(`/technical/${encodeURIComponent(sym)}`);
  };

  const peekList = useMemo(
    () => data.members.map((m) => ({ symbol: m.symbol, name: m.name })),
    [data.members]
  );

  const roleGroups: Array<{ key: Exclude<SectorRoleKey, "follower">; rows: SectorRoleStock[] }> = [
    { key: "front_leader", rows: data.roles.front_leader },
    { key: "capacity_core", rows: data.roles.capacity_core },
    { key: "pioneer_20cm", rows: data.roles.pioneer_20cm },
    { key: "low_catchup", rows: data.roles.low_catchup },
    { key: "drag_anchor", rows: data.roles.drag_anchor },
  ];
  return { data, indexCurve, onSelectConcept, onSelectFocusSymbol, compact, openPeek, chartMode,
    setChartMode, showAllMembers, setShowAllMembers, pinnedSyms, setPinnedSyms, drive,
    trap, sum, overlayBySym, extraCurvesLoading, effectiveOverlaySeries, togglePinCompare,
    getStockCurve, trapBorderVar, driveColorVar, formatFlowSafe, formatRet3mSafe, goStock,
    peekList, roleGroups,
  } as const;
}
