/**
 * 板块联动与五类角色同屏分时对比舱（SectorLinkageCockpit）：
 * - 复用于「短线联动作战页」「全局联动抽屉」与「每日复盘盘后分时回放」；
 * - 同屏对比同主线「前排情绪龙 / 百亿容量中军 / 20cm 弹性套利 / 低位补涨 / 负反馈拖累锚」；
 * - 支持「归一化同轴分时叠加（含首封/炸板/点火/破均线打点）」与「2×3 微型分时联屏（各带 VWAP 黄线）」双视图；
 * - 实时输出板块整体带动性 5 维评分与 5 大拉高诱多/主力出货红灯诊断。
 */

import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  Crown,
  ExternalLink,
  Eye,
  Flame,
  ShieldAlert,
  ShieldCheck,
  TrendingDown,
  Zap,
} from "lucide-react";
import { useEChart } from "../../hooks/useEChart";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import { formatAmount, formatPct, formatPrice, priceDigitsOf, trendClass } from "../../lib/format";
import { CANONICAL_1M_HHMM } from "../../lib/intradayChart";
import { useQuickPeek } from "../../stores/quickPeek";
import type {
  SectorLinkageCompareResponse,
  SectorOverlaySeries,
  SectorRoleKey,
  SectorRoleStock,
} from "../../types/market";
import { Panel, Segmented } from "../ui/primitives";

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

function SyncedOverlayChart({
  seriesList,
  compositeCurve,
  indexCurve,
  height = 310,
}: {
  seriesList: SectorOverlaySeries[];
  compositeCurve: Array<{ hhmm: string; pct: number }>;
  indexCurve?: Array<{ hhmm: string; pct: number }>;
  height?: number;
}) {
  const domRef = useEChart(
    (t) => {
      const p = getDynamicChartPalette(t);
      const hasAnyPoints =
        seriesList.some((s) => s.points.length > 0) || compositeCurve.length > 0;
      if (!hasAnyPoints) return null;

      // 确定当前已走到的最远分钟槽位（盘中动态推进，盘后展示全天 241 槽）
      const observedSet = new Set<string>();
      for (const s of seriesList) {
        for (const pt of s.points) observedSet.add(pt.hhmm);
      }
      for (const pt of compositeCurve) observedSet.add(pt.hhmm);
      let maxSlot = 120;
      for (let i = CANONICAL_1M_HHMM.length - 1; i >= 0; i--) {
        if (observedSet.has(CANONICAL_1M_HHMM[i])) {
          maxSlot = Math.max(20, i);
          break;
        }
      }
      const xLabels = CANONICAL_1M_HHMM.slice(0, maxSlot + 1);

      const roleColor = (s: SectorOverlaySeries, idx: number): string => {
        if (s.is_focus) return t.accent;
        switch (s.role_key) {
          case "front_leader":
            return t.up;
          case "capacity_core":
            return p.ma10;
          case "pioneer_20cm":
            return p.ma20;
          case "low_catchup":
            return p.ma30;
          case "drag_anchor":
            return t.down;
          default:
            return [p.ma60, p.ma120, p.bbi][idx % 3];
        }
      };

      const alignCurve = (pts: Array<{ hhmm: string; pct: number }>) => {
        const m = new Map(pts.map((x) => [x.hhmm, x.pct]));
        let carry: number | null = null;
        return xLabels.map((hh) => {
          const v = m.get(hh);
          if (v !== undefined) {
            carry = v;
            return v;
          }
          return carry;
        });
      };

      const echartsSeries: Record<string, unknown>[] = [];

      if (compositeCurve.length > 0) {
        echartsSeries.push({
          name: "板块合成均线",
          type: "line",
          showSymbol: false,
          smooth: false,
          lineStyle: { color: t.muted, width: 1.5, type: "dashed" },
          itemStyle: { color: t.muted },
          data: alignCurve(compositeCurve),
          z: 2,
        });
      }

      if (indexCurve && indexCurve.length > 0) {
        echartsSeries.push({
          name: "上证指数参照",
          type: "line",
          showSymbol: false,
          smooth: false,
          lineStyle: { color: t.faint, width: 1.2, type: "dotted" },
          itemStyle: { color: t.faint },
          data: alignCurve(indexCurve),
          z: 1,
        });
      }

      seriesList.forEach((s, idx) => {
        if (s.points.length === 0) return;
        const color = roleColor(s, idx);
        // 仅对当前焦点股与前排龙展示文字 Pin 标点，其余角色改用精简圆点防早盘文字堆叠遮挡
        const showPin = s.is_focus || s.role_key === "front_leader";
        const markPoints = s.events.slice(0, showPin ? 3 : 1).map((ev) => ({
          name: ev.label,
          coord: [ev.hhmm, ev.pct],
          value: showPin ? ev.label : "",
          symbol: showPin ? "pin" : "circle",
          symbolSize: showPin ? 24 : 7,
          itemStyle: {
            color:
              ev.type === "first_seal"
                ? t.up
                : ev.type === "broken" || ev.type === "break_vwap"
                  ? t.down
                  : t.accent,
          },
          label: { show: showPin, fontSize: 9, color: t.canvas, fontWeight: 600 },
        }));

        echartsSeries.push({
          name: `${s.name}·${s.role_label.split("(")[0]}`,
          type: "line",
          showSymbol: false,
          smooth: false,
          lineStyle: {
            color,
            width: s.is_focus || s.role_key === "front_leader" ? 2.4 : 1.7,
          },
          itemStyle: { color },
          data: alignCurve(s.points),
          markPoint: markPoints.length > 0 ? { data: markPoints } : undefined,
          z: s.is_focus ? 6 : s.role_key === "front_leader" ? 5 : 3,
        });
      });

      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          axisPointer: { type: "cross", lineStyle: { color: p.crosshair } },
          formatter: (params: unknown) => {
            const list = params as Array<{
              axisValue: string;
              seriesName: string;
              color: string;
              value: number | null;
            }>;
            if (!list?.length) return "";
            const rows = list
              .filter((x) => x.value != null && Number.isFinite(x.value))
              .sort((a, b) => (b.value ?? -999) - (a.value ?? -999))
              .map(
                (x) =>
                  `<div style="display:flex;justify-content:space-between;gap:12px;">
                    <span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${x.color};margin-right:5px;"></span>${x.seriesName}</span>
                    <b style="font-family:${t.fontMono};">${(x.value ?? 0) >= 0 ? "+" : ""}${(x.value ?? 0).toFixed(2)}%</b>
                  </div>`
              )
              .join("");
            return `<div style="font-size:11px;margin-bottom:4px;color:${t.muted};">${list[0].axisValue} 同分时对比</div>${rows}`;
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
        grid: { left: 46, right: 16, top: 34, bottom: 24 },
        xAxis: {
          type: "category",
          data: xLabels,
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: {
            color: t.faint,
            fontSize: 10,
            fontFamily: t.fontMono,
            interval: (index: number, val: string) =>
              val === "09:30" ||
              val === "10:30" ||
              val === "11:30" ||
              val === "14:00" ||
              val === "15:00" ||
              index === xLabels.length - 1,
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
        series: echartsSeries.map((sr, i) =>
          i === 0
            ? {
                ...sr,
                markLine: {
                  silent: true,
                  symbol: "none",
                  lineStyle: { color: t.lineStrong, type: "dashed", width: 1 },
                  label: { show: false },
                  data: [{ yAxis: 0 }],
                },
              }
            : sr
        ),
      };
    },
    [seriesList, compositeCurve, indexCurve]
  );

  return <div ref={domRef} style={{ height }} className="w-full" />;
}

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
      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = params as Array<{ axisValue: string; seriesName: string; value: number | null }>;
            if (!list?.length) return "";
            return `${list[0].axisValue}<br/>${list
              .filter((x) => x.value != null)
              .map((x) => `${x.seriesName}: <b>${(x.value ?? 0) >= 0 ? "+" : ""}${(x.value ?? 0).toFixed(2)}%</b>`)
              .join("<br/>")}`;
          },
        }),
        grid: { left: 36, right: 8, top: 8, bottom: 18 },
        xAxis: {
          type: "category",
          data: xLabels,
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.faint, fontSize: 9, fontFamily: t.fontMono, interval: Math.max(1, Math.floor(xLabels.length / 3)) },
        },
        yAxis: {
          type: "value",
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
        series: [
          {
            name: "涨幅",
            type: "line",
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
            showSymbol: false,
            lineStyle: { color: p.vwap, width: 1.2 },
            data: series.points.map((pt) => pt.vwap_pct),
          },
        ],
      };
    },
    [series],
    "linkage-mini-grid"
  );

  return (
    <div
      className={`rounded-[3px] border bg-panel p-2 transition-colors ${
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

export function SectorLinkageCockpit({
  data,
  indexCurve,
  onSelectConcept,
  onSelectFocusSymbol,
  compact = false,
  onAfterNavigate,
}: Props) {
  const navigate = useNavigate();
  const openPeek = useQuickPeek((s) => s.openPeek);
  const [chartMode, setChartMode] = useState<"overlay" | "grid">("overlay");
  const [showAllMembers, setShowAllMembers] = useState(false);

  const drive = data.drive_assessment;
  const trap = data.trap_diagnosis;
  const sum = data.sector_summary;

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

  return (
    <div className="space-y-3">
      {/* 顶栏：题材切换胶囊 + 整体带动性 vs 防诱多诊断双卡 */}
      {data.related_concepts.length > 1 && onSelectConcept && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-2xs text-faint">切换关联题材：</span>
          {data.related_concepts.map((c) => (
            <button
              key={c}
              type="button"
              onClick={() => onSelectConcept(c)}
              className={`rounded-full border px-2.5 py-0.5 text-2xs transition-colors ${
                c === data.concept
                  ? "border-accent bg-accent-deep font-semibold text-accent-strong"
                  : "border-line-strong bg-canvas text-muted hover:border-accent hover:text-fg-strong"
              }`}
            >
              {c}
            </button>
          ))}
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
        {/* 板块整体带动性 5 维仪表卡 */}
        <section className="panel p-3 lg:col-span-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Flame className="h-4 w-4 text-accent" />
              <span className="text-sm font-semibold text-fg-strong">
                {data.concept || "主线板块"} · 整体带动性
              </span>
              <span
                className="num rounded-[2px] border px-1.5 py-0.5 text-xs font-semibold"
                style={{ borderColor: driveColorVar, color: driveColorVar }}
              >
                {drive.score != null ? `${drive.score.toFixed(1)} 分 · ${drive.grade}` : drive.grade}
              </span>
            </div>
            <div className="num flex flex-wrap items-center gap-2 text-2xs text-muted">
              <span>红盘 {sum.up_ratio_pct.toFixed(0)}%</span>
              <span>
                涨停 <strong className="up">{sum.limit_up_count}</strong> / 炸{" "}
                <strong className="text-warn">{sum.broken_count}</strong> / 跌{" "}
                <strong className="down">{sum.limit_down_count}</strong>
              </span>
              <span className={sum.main_net_inflow !== 0 ? trendClass(sum.main_net_inflow) : "text-faint"}>
                主力 {formatFlowSafe(sum.main_net_inflow)}
              </span>
            </div>
          </div>

          <div className="mt-2.5 grid grid-cols-5 gap-2">
            {(
              [
                ["扩散广度", drive.sub_scores.diffusion],
                ["脉冲协同", drive.sub_scores.sync_pulse],
                ["梯队完整", drive.sub_scores.echelon],
                ["封板稳定", drive.sub_scores.seal_stability],
                ["资金共振", drive.sub_scores.capital_resonance],
              ] as const
            ).map(([lbl, val]) => (
              <div key={lbl} className="space-y-1">
                <div className="flex items-center justify-between text-2xs">
                  <span className="text-faint">{lbl}</span>
                  <span className="num font-medium text-fg">{val.toFixed(0)}</span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-canvas">
                  <div
                    className="h-full rounded-full transition-all"
                    style={{
                      width: `${Math.max(4, Math.min(100, val))}%`,
                      backgroundColor:
                        val >= 70
                          ? "var(--color-up)"
                          : val >= 45
                            ? "var(--color-accent)"
                            : "var(--color-down)",
                    }}
                  />
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* 防拉高诱多 / 主力出货红灯诊断卡 */}
        <section
          className="panel p-3 lg:col-span-6"
          style={{ borderLeftWidth: 3, borderLeftColor: trapBorderVar }}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              {trap.risk_level === "danger" ? (
                <ShieldAlert className="h-4 w-4 text-danger" />
              ) : trap.risk_level === "caution" ? (
                <AlertTriangle className="h-4 w-4 text-warn" />
              ) : (
                <ShieldCheck className="h-4 w-4 text-ok" />
              )}
              <span className="text-sm font-semibold text-fg-strong">
                防诱多出货诊断
                {trap.target_name ? ` · ${trap.target_name}` : ""}
              </span>
            </div>
            <span
              className="rounded-[2px] border px-2 py-0.5 text-xs font-semibold"
              style={{ borderColor: trapBorderVar, color: trapBorderVar }}
            >
              {trap.verdict}
            </span>
          </div>

          <p className="mt-1.5 text-xs leading-relaxed text-fg">{trap.action_guidance}</p>

          {trap.flags.length > 0 && (
            <div className="mt-2 space-y-1">
              {trap.flags.map((fl) => (
                <div
                  key={fl.code}
                  className="flex items-start gap-1.5 rounded-[2px] bg-canvas px-2 py-1 text-2xs"
                >
                  <span
                    className="mt-0.5 shrink-0 font-semibold"
                    style={{
                      color:
                        fl.severity === "danger" ? "var(--color-danger)" : "var(--color-warn)",
                    }}
                  >
                    [{fl.title}]
                  </span>
                  <span className="text-muted">{fl.detail}</span>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      {/* 核心区：同屏分时对比图（同轴叠加 vs 2×3 微型联屏） */}
      <Panel
        title={`五类核心角色同步分时对比 · ${data.concept}`}
        meta={
          data.is_historical
            ? `历史归档复盘 (${data.trade_date}) · 对齐 241 分钟槽`
            : `交易日 ${data.trade_date} · 点击微型卡片或角色行可切换防诱多诊断焦点`
        }
        actions={
          <Segmented<"overlay" | "grid">
            size="sm"
            ariaLabel="分时对比模式切换"
            value={chartMode}
            onChange={setChartMode}
            options={[
              { value: "overlay", label: "同轴涨幅叠加" },
              { value: "grid", label: "微型联屏(带VWAP)" },
            ]}
          />
        }
      >
        <div className="p-2.5">
          {chartMode === "overlay" ? (
            data.overlay_series.some((s) => s.points.length > 0) ? (
              <SyncedOverlayChart
                seriesList={data.overlay_series}
                compositeCurve={data.sector_composite_curve}
                indexCurve={indexCurve}
                height={compact ? 250 : 310}
              />
            ) : (
              <div className="flex h-[220px] items-center justify-center text-xs text-faint">
                当前标的暂无 1m 分时曲线（盘中实时通道或收盘归档就绪后自动呈现）
              </div>
            )
          ) : (
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
              {data.overlay_series.map((s) => (
                <MiniRoleIntradayCard
                  key={s.symbol}
                  series={s}
                  onSelectFocus={(sym) => onSelectFocusSymbol?.(sym)}
                  onOpenStock={goStock}
                />
              ))}
            </div>
          )}
        </div>
      </Panel>

      {/* 五类角色结构化对照矩阵 */}
      <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2 xl:grid-cols-5">
        {roleGroups.map(({ key, rows }) => {
          const meta = ROLE_META[key];
          return (
            <section key={key} className="panel flex flex-col overflow-hidden">
              <div className="border-b border-line bg-surface/50 px-2.5 py-2">
                <div className="flex items-center justify-between gap-1">
                  <span className="inline-flex items-center gap-1 text-xs font-semibold text-fg-strong">
                    {key === "front_leader" && <Crown className="h-3.5 w-3.5 text-up" />}
                    {key === "pioneer_20cm" && <Zap className="h-3.5 w-3.5 text-accent" />}
                    {key === "drag_anchor" && <TrendingDown className="h-3.5 w-3.5 text-down" />}
                    {meta.title}
                  </span>
                  <span className="num text-2xs text-faint">{rows.length}只</span>
                </div>
                <div className="mt-0.5 text-2xs text-faint">{meta.subtitle}</div>
              </div>
              <div className="divide-y divide-line">
                {rows.length === 0 ? (
                  <div className="px-2.5 py-4 text-center text-2xs text-faint">暂无达标标的</div>
                ) : (
                  rows.map((st) => {
                    const digits = priceDigitsOf(st.symbol);
                    return (
                      <div
                        key={st.symbol}
                        className={`p-2.5 text-xs transition-colors ${
                          st.is_focus ? "bg-accent-deep/30" : "hover:bg-raised/60"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-1">
                          <button
                            type="button"
                            onClick={() =>
                              onSelectFocusSymbol ? onSelectFocusSymbol(st.symbol) : goStock(st.symbol)
                            }
                            className="min-w-0 truncate text-left hover:text-accent"
                            title="点击设为当前诱多诊断对比焦点"
                          >
                            <span className="font-semibold text-fg-strong">{st.name}</span>
                            {st.continuous_boards >= 2 && (
                              <span className="num ml-1 rounded bg-up-soft px-1 text-2xs font-semibold text-up">
                                {st.continuous_boards}板
                              </span>
                            )}
                          </button>
                          <span className={`num shrink-0 font-semibold ${trendClass(st.pct_chg)}`}>
                            {formatPct(st.pct_chg)}
                          </span>
                        </div>

                        <div className="num mt-1 flex flex-wrap items-center justify-between gap-x-2 text-2xs text-muted">
                          <span>现 {formatPrice(st.price, digits)}</span>
                          <span className={trendClass(st.dist_vwap_pct)}>
                            VWAP {formatPct(st.dist_vwap_pct)}
                          </span>
                          <span className={st.ret_3m !== 0 ? trendClass(st.ret_3m) : "text-faint"}>
                            3m {formatRet3mSafe(st.ret_3m)}
                          </span>
                        </div>

                        <div className="num mt-1 flex flex-wrap items-center justify-between gap-x-2 text-2xs text-faint">
                          <span>额 {formatAmount(st.amount)}</span>
                          <span>流 {st.circ_mv_yi.toFixed(0)}亿</span>
                          {st.main_net_inflow !== 0 && (
                            <span className={trendClass(st.main_net_inflow)}>
                              主 {formatFlowSafe(st.main_net_inflow)}
                            </span>
                          )}
                        </div>

                        <div className="mt-1.5 flex flex-wrap items-center justify-between gap-1">
                          <div className="flex flex-wrap items-center gap-1">
                            {st.seal_amount_yi > 0 && (
                              <span className="num rounded bg-canvas px-1 py-0.2 text-2xs text-up">
                                封{st.seal_amount_yi.toFixed(1)}亿
                              </span>
                            )}
                            {st.hot_rank != null && st.hot_rank <= 80 && (
                              <span className="num rounded bg-canvas px-1 py-0.2 text-2xs text-accent">
                                人气#{st.hot_rank}
                              </span>
                            )}
                            {key === "low_catchup" && st.ret_20d != null && (
                              <span className="num rounded bg-canvas px-1 py-0.2 text-2xs text-ok">
                                20日{formatPct(st.ret_20d)}
                              </span>
                            )}
                            {st.gene_tag && (
                              <span className="rounded bg-canvas px-1 py-0.2 text-2xs text-muted">
                                {st.gene_tag.split("(")[0]}
                              </span>
                            )}
                          </div>
                          <div className="inline-flex items-center gap-1">
                            <button
                              type="button"
                              onClick={() => openPeek(st.symbol, st.name, peekList)}
                              className="rounded p-0.5 text-faint hover:text-accent"
                              title="速览分时与K线"
                            >
                              <Eye className="h-3 w-3" />
                            </button>
                            <button
                              type="button"
                              onClick={() => goStock(st.symbol)}
                              className="rounded p-0.5 text-faint hover:text-fg-strong"
                              title="打开个股分析"
                            >
                              <ExternalLink className="h-3 w-3" />
                            </button>
                          </div>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </section>
          );
        })}
      </div>

      {/* 可展开的同板块完整成分股身位对比表 */}
      <Panel
        title={`同板块完整成分股身位对照 (${data.members.length}只)`}
        meta="点击任意行可切换为防诱多诊断焦点"
        actions={
          <button
            type="button"
            onClick={() => setShowAllMembers((v) => !v)}
            className="text-xs text-accent hover:underline"
          >
            {showAllMembers ? "收起明细" : "展开全部"}
          </button>
        }
      >
        <div className="overflow-x-auto">
          <table className="dt">
            <thead>
              <tr>
                <th>标的</th>
                <th>角色</th>
                <th className="text-right">涨幅</th>
                <th className="text-right">3m涨速</th>
                <th className="text-right">偏离VWAP</th>
                <th className="text-right">主力净流</th>
                <th className="text-right">成交额 / 流通</th>
                <th className="text-right">20日涨幅</th>
                <th className="text-right">人气</th>
                <th className="text-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {(showAllMembers ? data.members : data.members.slice(0, 10)).map((m) => (
                <tr
                  key={m.symbol}
                  onClick={() => onSelectFocusSymbol?.(m.symbol)}
                  className={`cursor-pointer ${m.is_focus ? "bg-accent-deep/30" : ""}`}
                >
                  <td className="whitespace-nowrap">
                    <span className="font-medium text-fg-strong">{m.name}</span>
                    <span className="num ml-1.5 text-2xs text-faint">{m.symbol}</span>
                  </td>
                  <td className="whitespace-nowrap">
                    <span className="tag text-2xs">{m.role_label}</span>
                  </td>
                  <td className={`num text-right font-semibold ${trendClass(m.pct_chg)}`}>
                    {formatPct(m.pct_chg)}
                  </td>
                  <td className={`num text-right ${m.ret_3m !== 0 ? trendClass(m.ret_3m) : "text-faint"}`}>
                    {formatRet3mSafe(m.ret_3m)}
                  </td>
                  <td className={`num text-right ${trendClass(m.dist_vwap_pct)}`}>
                    {formatPct(m.dist_vwap_pct)}
                  </td>
                  <td className={`num text-right ${m.main_net_inflow !== 0 ? trendClass(m.main_net_inflow) : "text-faint"}`}>
                    {formatFlowSafe(m.main_net_inflow)}
                  </td>
                  <td className="num text-right text-muted">
                    {formatAmount(m.amount)} / {m.circ_mv_yi.toFixed(0)}亿
                  </td>
                  <td className={`num text-right ${m.ret_20d != null ? trendClass(m.ret_20d) : "text-faint"}`}>
                    {m.ret_20d != null ? formatPct(m.ret_20d) : "—"}
                  </td>
                  <td className="num text-right text-xs text-accent">
                    {m.hot_rank != null ? `#${m.hot_rank}` : "—"}
                  </td>
                  <td className="text-right" onClick={(e) => e.stopPropagation()}>
                    <button
                      type="button"
                      onClick={() => goStock(m.symbol)}
                      className="text-2xs text-accent hover:underline"
                    >
                      K线
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}
