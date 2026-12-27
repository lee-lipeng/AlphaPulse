/**
 * 轻量级纯 SVG A 股个股 1m 分时走势缩略图（IntradaySparkline）：
 * - 严格按 A 股 241 分钟标准槽位（09:30~11:30 / 13:01~15:00）对齐，盘中不拉伸失真；
 * - 同时绘制 0% 昨收基准虚线、午间 11:30 分割线、红/绿分时现价折线 + 柔和填充、VWAP 均价黄线；
 * - 卡片模式可选渲染底部微型分时成交量柱、首封/炸板/点火节点圆点，以及鼠标悬浮精确分钟读数。
 */

import { useId, useMemo, useState, type MouseEvent } from "react";
import { CANONICAL_1M_HHMM } from "../../lib/intradayChart";
import { formatPct, trendClass } from "../../lib/format";
import type { SectorOverlayEvent, SectorOverlayPoint } from "../../types/market";

const SLOT_INDEX_MAP: ReadonlyMap<string, number> = (() => {
  const m = new Map<string, number>();
  CANONICAL_1M_HHMM.forEach((hh, i) => m.set(hh, i));
  return m;
})();

interface IntradaySparklineProps {
  points?: SectorOverlayPoint[];
  events?: SectorOverlayEvent[];
  /** 当前最新涨跌幅（用于决定空/单点配色及辅助校验） */
  pctChg?: number | null;
  height?: number;
  width?: number | string;
  /** 是否在底部绘制微型成交量柱（适合卡片高度 >= 48px） */
  showVolume?: boolean;
  /** 是否启用鼠标悬浮分钟十字线与精确读数浮标 */
  interactive?: boolean;
  /** 是否显示左右两侧极简涨跌幅/时间标注（适合卡片模式） */
  showAxes?: boolean;
  /** 加载中状态：展示简洁骨架条 */
  loading?: boolean;
  className?: string;
}

interface MappedPoint {
  slot: number;
  x: number;
  y: number;
  vwapY: number | null;
  pt: SectorOverlayPoint;
}

export function IntradaySparkline({
  points = [],
  events = [],
  pctChg,
  height = 56,
  width = "100%",
  showVolume = false,
  interactive = true,
  showAxes = false,
  loading = false,
  className = "",
}: IntradaySparklineProps) {
  const uid = useId().replace(/:/g, "");
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const vbW = 240;
  const vbH = Math.max(24, height);
  const padTop = showAxes ? 4 : 2;
  const volH = showVolume ? Math.max(8, Math.round(vbH * 0.22)) : 0;
  const padBottom = (showAxes ? 4 : 2) + volH;
  const plotH = Math.max(12, vbH - padTop - padBottom);

  const layout = useMemo(() => {
    if (!points || points.length === 0) return null;

    const valid: Array<{ slot: number; pt: SectorOverlayPoint }> = [];
    for (const pt of points) {
      const slot = SLOT_INDEX_MAP.get(pt.hhmm);
      if (slot !== undefined && Number.isFinite(pt.pct)) {
        valid.push({ slot, pt });
      }
    }
    if (valid.length === 0) return null;
    valid.sort((a, b) => a.slot - b.slot);

    let minPct = 0;
    let maxPct = 0;
    let maxVol = 0;
    for (const { pt } of valid) {
      if (pt.pct < minPct) minPct = pt.pct;
      if (pt.pct > maxPct) maxPct = pt.pct;
      if (pt.vwap_pct != null && Number.isFinite(pt.vwap_pct)) {
        if (pt.vwap_pct < minPct) minPct = pt.vwap_pct;
        if (pt.vwap_pct > maxPct) maxPct = pt.vwap_pct;
      }
      if (pt.volume > maxVol) maxVol = pt.volume;
    }

    // 围绕 0% 对称包络（常见涨跌幅区间内保持 A 股经典居中 0% 基准线，超幅时平滑贴边）
    const absMax = Math.max(Math.abs(minPct), Math.abs(maxPct), 1.5);
    const half = Math.min(22, absMax * 1.12);
    const yMax = Math.max(half, maxPct * 1.06);
    const yMin = Math.min(-half, minPct * 1.06);
    const span = Math.max(0.5, yMax - yMin);

    const toX = (slot: number) => (slot / 240) * vbW;
    const toY = (pct: number) => padTop + ((yMax - pct) / span) * plotH;

    const mapped: MappedPoint[] = valid.map(({ slot, pt }) => ({
      slot,
      x: toX(slot),
      y: toY(pt.pct),
      vwapY: pt.vwap_pct != null && Number.isFinite(pt.vwap_pct) ? toY(pt.vwap_pct) : null,
      pt,
    }));

    const zeroY = toY(0);
    const pricePath = mapped
      .map((m, i) => `${i === 0 ? "M" : "L"}${m.x.toFixed(1)},${m.y.toFixed(1)}`)
      .join(" ");

    const areaPath =
      mapped.length >= 2
        ? `${pricePath} L${mapped[mapped.length - 1].x.toFixed(1)},${zeroY.toFixed(1)} L${mapped[0].x.toFixed(1)},${zeroY.toFixed(1)} Z`
        : "";

    let vwapPath = "";
    let vwapOpen = false;
    for (const m of mapped) {
      if (m.vwapY == null) {
        vwapOpen = false;
        continue;
      }
      vwapPath += `${vwapOpen ? "L" : "M"}${m.x.toFixed(1)},${m.vwapY.toFixed(1)} `;
      vwapOpen = true;
    }

    const lastPct = mapped[mapped.length - 1].pt.pct;
    const isUp = (pctChg ?? lastPct) >= 0;

    const eventDots = (events || [])
      .map((ev) => {
        const slot = SLOT_INDEX_MAP.get(ev.hhmm);
        if (slot === undefined) return null;
        return {
          x: toX(slot),
          y: toY(ev.pct),
          ev,
        };
      })
      .filter((x): x is { x: number; y: number; ev: SectorOverlayEvent } => x !== null);

    return {
      mapped,
      zeroY,
      yMax,
      yMin,
      maxVol,
      pricePath,
      areaPath,
      vwapPath,
      isUp,
      eventDots,
    };
  }, [points, events, pctChg, vbW, padTop, plotH]);

  const handleMouseMove = (e: MouseEvent<HTMLDivElement>) => {
    if (!interactive || !layout || layout.mapped.length === 0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const targetSlot = ratio * 240;
    let bestIdx = 0;
    let bestDist = Infinity;
    for (let i = 0; i < layout.mapped.length; i++) {
      const d = Math.abs(layout.mapped[i].slot - targetSlot);
      if (d < bestDist) {
        bestDist = d;
        bestIdx = i;
      }
    }
    setHoverIdx(bestIdx);
  };

  const containerStyle = {
    width: typeof width === "number" ? `${width}px` : width,
    height: `${height}px`,
  };

  if (loading && !layout) {
    return (
      <div
        style={containerStyle}
        className={`relative overflow-hidden rounded-xs bg-canvas/80 ${className}`}
        aria-label="加载分时图中"
      >
        <div className="h-full w-full animate-pulse bg-gradient-to-r from-canvas via-raised/70 to-canvas" />
      </div>
    );
  }

  if (!layout) {
    return (
      <div
        style={containerStyle}
        className={`relative flex items-center justify-center rounded-xs border border-dashed border-line/70 bg-canvas/50 text-2xs text-faint ${className}`}
      >
        <span>暂无分时</span>
      </div>
    );
  }

  const strokeColor = layout.isUp ? "var(--color-up)" : "var(--color-down)";
  const hovered = hoverIdx != null ? layout.mapped[hoverIdx] : null;
  const volTop = vbH - volH;

  return (
    <div
      style={containerStyle}
      className={`relative select-none overflow-hidden rounded-xs bg-canvas/65 ${
        interactive ? "cursor-crosshair" : ""
      } ${className}`}
      onMouseMove={interactive ? handleMouseMove : undefined}
      onMouseLeave={interactive ? () => setHoverIdx(null) : undefined}
    >
      <svg
        viewBox={`0 0 ${vbW} ${vbH}`}
        preserveAspectRatio="none"
        className="block h-full w-full"
        aria-hidden="true"
      >
        <defs>
          <linearGradient id={`grad-${uid}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={strokeColor} stopOpacity="0.22" />
            <stop offset="100%" stopColor={strokeColor} stopOpacity="0.02" />
          </linearGradient>
        </defs>

        {/* 11:30 / 13:01 午间分割竖线 */}
        <line
          x1={vbW * 0.5}
          y1={0}
          x2={vbW * 0.5}
          y2={vbH}
          stroke="var(--color-line)"
          strokeOpacity="0.55"
          strokeWidth="1"
          strokeDasharray="2 2"
          vectorEffect="non-scaling-stroke"
        />

        {/* 0% 昨收基准虚线 */}
        <line
          x1={0}
          y1={layout.zeroY}
          x2={vbW}
          y2={layout.zeroY}
          stroke="var(--color-line-strong)"
          strokeOpacity="0.85"
          strokeWidth="1"
          strokeDasharray="3 2"
          vectorEffect="non-scaling-stroke"
        />

        {/* 柔和面积填充 */}
        {layout.areaPath && <path d={layout.areaPath} fill={`url(#grad-${uid})`} />}

        {/* 底部微型分时成交量柱 */}
        {showVolume && layout.maxVol > 0 && (
          <g>
            {layout.mapped.map((m, idx) => {
              if (m.pt.volume <= 0) return null;
              const prevPct = idx > 0 ? layout.mapped[idx - 1].pt.pct : 0;
              const barH = Math.max(1, (m.pt.volume / layout.maxVol) * (volH - 2));
              const isRise = m.pt.pct >= prevPct;
              return (
                <line
                  key={m.slot}
                  x1={m.x}
                  y1={vbH - 1}
                  x2={m.x}
                  y2={vbH - 1 - barH}
                  stroke={isRise ? "var(--color-up)" : "var(--color-down)"}
                  strokeOpacity="0.45"
                  strokeWidth="1"
                  vectorEffect="non-scaling-stroke"
                />
              );
            })}
            <line
              x1={0}
              y1={volTop}
              x2={vbW}
              y2={volTop}
              stroke="var(--color-line)"
              strokeOpacity="0.4"
              strokeWidth="0.75"
              vectorEffect="non-scaling-stroke"
            />
          </g>
        )}

        {/* VWAP 分时均价黄线 */}
        {layout.vwapPath && (
          <path
            d={layout.vwapPath}
            fill="none"
            stroke="var(--color-warn)"
            strokeOpacity="0.88"
            strokeWidth="1.1"
            vectorEffect="non-scaling-stroke"
          />
        )}

        {/* 现价分时折线 */}
        <path
          d={layout.pricePath}
          fill="none"
          stroke={strokeColor}
          strokeWidth="1.5"
          strokeLinejoin="round"
          strokeLinecap="round"
          vectorEffect="non-scaling-stroke"
        />

        {/* 关键节点标记（首封/炸板/点火/破均线） */}
        {height >= 42 &&
          layout.eventDots.slice(0, 3).map(({ x, y, ev }, idx) => (
            <circle
              key={`${ev.hhmm}-${idx}`}
              cx={x}
              cy={y}
              r={2.3}
              fill={
                ev.type === "first_seal"
                  ? "var(--color-up)"
                  : ev.type === "broken" || ev.type === "break_vwap"
                    ? "var(--color-down)"
                    : "var(--color-accent)"
              }
            />
          ))}

        {/* 悬浮定位竖线与圆点 */}
        {hovered && (
          <g>
            <line
              x1={hovered.x}
              y1={0}
              x2={hovered.x}
              y2={vbH}
              stroke="var(--color-accent)"
              strokeOpacity="0.75"
              strokeWidth="1"
              vectorEffect="non-scaling-stroke"
            />
            <circle cx={hovered.x} cy={hovered.y} r={2.8} fill="var(--color-accent)" />
          </g>
        )}
      </svg>

      {/* 可选极简上下涨跌刻度（卡片模式） */}
      {showAxes && !hovered && (
        <>
          <span className="num pointer-events-none absolute top-0.5 left-1 text-2xs leading-none text-up/80">
            +{layout.yMax.toFixed(1)}%
          </span>
          <span
            className="num pointer-events-none absolute left-1 text-2xs leading-none text-down/80"
            style={{ bottom: showVolume ? `${volH + 2}px` : "2px" }}
          >
            {layout.yMin.toFixed(1)}%
          </span>
          <span className="num pointer-events-none absolute top-0.5 right-1 text-2xs leading-none text-faint">
            {layout.mapped[layout.mapped.length - 1].pt.hhmm}
          </span>
        </>
      )}

      {/* 悬浮实时分钟读数浮标 */}
      {hovered && (
        <div
          className={`num pointer-events-none absolute top-0.5 z-10 flex items-center gap-1 rounded bg-panel/95 px-1.5 py-0.5 text-2xs leading-none shadow-sm ring-1 ring-line-strong ${
            hovered.slot > 120 ? "left-1" : "right-1"
          }`}
        >
          <span className="text-faint">{hovered.pt.hhmm}</span>
          <span className={`font-semibold ${trendClass(hovered.pt.pct)}`}>
            {formatPct(hovered.pt.pct)}
          </span>
          {hovered.pt.vwap_pct != null && height >= 42 && (
            <span className="text-warn">均{formatPct(hovered.pt.vwap_pct)}</span>
          )}
        </div>
      )}
    </div>
  );
}
