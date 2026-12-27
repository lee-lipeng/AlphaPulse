/**
 * Fey Atelier 旗舰视觉原语（feyPrimitives）：
 * - SplitPrice：小数位弱化大号价格/资产数字（Fey / Mercury 排版标志）
 * - StockAvatar：按标的/行业色稳定派生的渐变单字圆角徽标
 * - SmoothSparkline：Catmull-Rom 三次贝塞尔平滑曲线 + 垂直渐隐面积 + 末端脉冲点
 * - ArcGauge：半圆弧形情绪温度 / 仓位上限 / 健康分仪表盘
 * - PriceRangeTrack：止损 ← 现价 → 目标可视化安全垫滑轨
 * - BreadthSpectrum：悬停无闪烁读取的流光分段市场宽度光谱条
 */

import { useId, useState, type ReactNode } from "react";

const AVATAR_HUES = [
  "#6366f1",
  "#8b5cf6",
  "#ec4899",
  "#f43f5e",
  "#f59e0b",
  "#10b981",
  "#0ea5e9",
  "#14b8a6",
];

function hashHue(seed: string): string {
  let h = 0;
  for (let i = 0; i < seed.length; i += 1) {
    h = (h * 31 + seed.charCodeAt(i)) >>> 0;
  }
  return AVATAR_HUES[h % AVATAR_HUES.length];
}

/** 弱化小数位的大号价格显示（如 1,518.40 → 1,518 + 弱化 .40） */
export function SplitPrice({
  value,
  digits = 2,
  prefix = "",
  suffix = "",
  className = "",
}: {
  value: number | null | undefined;
  digits?: number;
  prefix?: string;
  suffix?: string;
  className?: string;
}) {
  if (value == null || !Number.isFinite(value)) {
    return <span className={`num ${className}`}>—</span>;
  }
  const formatted = value.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  const dotIdx = formatted.indexOf(".");
  if (dotIdx < 0) {
    return (
      <span className={`num ${className}`}>
        {prefix}
        {formatted}
        {suffix}
      </span>
    );
  }
  const intPart = formatted.slice(0, dotIdx);
  const fracPart = formatted.slice(dotIdx);
  return (
    <span className={`num ${className}`}>
      {prefix}
      {intPart}
      <span className="text-[0.68em] opacity-50">{fracPart}</span>
      {suffix}
    </span>
  );
}

/** 标的圆角渐变单字微标 */
export function StockAvatar({
  symbol,
  name,
  size = "sm",
}: {
  symbol: string;
  name?: string;
  size?: "xs" | "sm" | "md" | "lg";
}) {
  const cleanName = (name || symbol).replace(/^(?:ST|\*ST|N|C)/i, "").trim();
  const ch = cleanName.slice(0, 1) || symbol.slice(0, 1) || "A";
  const hue = hashHue(symbol || cleanName);
  const dim =
    size === "xs"
      ? "h-5 w-5 rounded-[6px] text-2xs"
      : size === "md"
        ? "h-8 w-8 rounded-[10px] text-xs"
        : size === "lg"
          ? "h-10 w-10 rounded-[12px] text-md"
          : "h-7 w-7 rounded-[8px] text-xs";
  return (
    <span
      aria-hidden="true"
      className={`inline-flex shrink-0 items-center justify-center font-semibold text-white shadow-sm ${dim}`}
      style={{
        background: `linear-gradient(135deg, ${hue}, color-mix(in srgb, ${hue} 62%, #000))`,
      }}
    >
      {ch}
    </span>
  );
}

function buildSmoothSvgPath(coords: Array<[number, number]>): string {
  if (coords.length < 2) return "";
  let d = `M ${coords[0][0].toFixed(1)} ${coords[0][1].toFixed(1)}`;
  for (let i = 0; i < coords.length - 1; i += 1) {
    const p0 = coords[Math.max(0, i - 1)];
    const p1 = coords[i];
    const p2 = coords[i + 1];
    const p3 = coords[Math.min(coords.length - 1, i + 2)];
    const c1x = p1[0] + (p2[0] - p0[0]) / 6;
    const c1y = p1[1] + (p2[1] - p0[1]) / 6;
    const c2x = p2[0] - (p3[0] - p1[0]) / 6;
    const c2y = p2[1] - (p3[1] - p1[1]) / 6;
    d += ` C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, ${p2[0].toFixed(1)} ${p2[1].toFixed(1)}`;
  }
  return d;
}

/** Catmull-Rom 平滑贝塞尔微缩曲线（支持昨收虚线与渐变面积填充） */
export function SmoothSparkline({
  points,
  prevClose,
  isUp,
  width = 88,
  height = 24,
  showEndDot = true,
  className = "",
}: {
  points?: number[] | null;
  prevClose?: number;
  isUp: boolean;
  width?: number;
  height?: number;
  showEndDot?: boolean;
  className?: string;
}) {
  const uid = useId().replace(/:/g, "");
  if (!points || points.length < 2) {
    return <div className={className} style={{ height }} aria-hidden="true" />;
  }
  const refVals = prevClose && prevClose > 0 ? [...points, prevClose] : points;
  const min = Math.min(...refVals);
  const max = Math.max(...refVals);
  const span = Math.max(1e-6, max - min);
  const padX = 2;
  const padY = 3;
  const coords: Array<[number, number]> = points.map((p, idx) => [
    padX + (idx / (points.length - 1)) * (width - padX * 2),
    height - padY - ((p - min) / span) * (height - padY * 2),
  ]);
  const line = buildSmoothSvgPath(coords);
  const area = `${line} L ${(width - padX).toFixed(1)} ${height} L ${padX} ${height} Z`;
  const stroke = isUp ? "var(--color-up)" : "var(--color-down)";
  const last = coords[coords.length - 1];
  const baseY =
    prevClose && prevClose > 0
      ? height - padY - ((prevClose - min) / span) * (height - padY * 2)
      : null;

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className={`block shrink-0 overflow-visible ${className}`}
      style={{ width: "100%", maxWidth: width, height }}
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={`fey-sp-${uid}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={stroke} stopOpacity="0.28" />
          <stop offset="100%" stopColor={stroke} stopOpacity="0" />
        </linearGradient>
      </defs>
      {baseY != null && (
        <line
          x1={padX}
          y1={baseY}
          x2={width - padX}
          y2={baseY}
          stroke="var(--color-line-strong)"
          strokeDasharray="2 3"
          strokeWidth="1"
        />
      )}
      <path d={area} fill={`url(#fey-sp-${uid})`} />
      <path d={line} fill="none" stroke={stroke} strokeWidth="1.65" strokeLinecap="round" />
      {showEndDot && <circle cx={last[0]} cy={last[1]} r="2" fill={stroke} />}
    </svg>
  );
}

/** 半圆弧形情绪温度 / 仓位 / 健康分仪表盘 */
export function ArcGauge({
  value,
  max = 100,
  label,
  subLabel,
  size = 96,
}: {
  value: number;
  max?: number;
  label?: ReactNode;
  subLabel?: string;
  size?: number;
}) {
  const uid = useId().replace(/:/g, "");
  const clamped = Math.max(0, Math.min(max, value));
  const ratio = max > 0 ? clamped / max : 0;
  const r = 36;
  const cx = 48;
  const cy = 44;
  const circ = Math.PI * r;
  const fill = ratio * circ;
  const height = Math.round(size * 0.58);

  return (
    <svg
      width={size}
      height={height}
      viewBox="0 0 96 56"
      className="shrink-0 overflow-visible"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={`fey-arc-${uid}`} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stopColor="var(--color-down)" />
          <stop offset="50%" stopColor="var(--color-warn)" />
          <stop offset="100%" stopColor="var(--color-up)" />
        </linearGradient>
      </defs>
      <path
        d={`M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}`}
        fill="none"
        stroke="var(--color-line-strong)"
        strokeWidth="6"
        strokeLinecap="round"
      />
      <path
        d={`M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}`}
        fill="none"
        stroke={`url(#fey-arc-${uid})`}
        strokeWidth="6"
        strokeLinecap="round"
        strokeDasharray={`${fill.toFixed(1)} ${circ.toFixed(1)}`}
      />
      <text
        x={cx}
        y={cy - 8}
        textAnchor="middle"
        fill="var(--color-fg-strong)"
        fontSize="15"
        fontWeight="600"
        className="num"
      >
        {label ?? `${Math.round(clamped)}°`}
      </text>
      {subLabel && (
        <text
          x={cx}
          y={cy + 7}
          textAnchor="middle"
          fill="var(--color-muted)"
          fontSize="10"
        >
          {subLabel}
        </text>
      )}
    </svg>
  );
}

/** 止损 ← 现价 → 目标可视化安全垫轨道 */
export function PriceRangeTrack({
  price,
  stop,
  target,
  digits = 2,
}: {
  price: number;
  stop: number;
  target: number;
  digits?: number;
}) {
  if (!Number.isFinite(price) || !Number.isFinite(stop) || !Number.isFinite(target)) {
    return null;
  }
  const lo = Math.min(stop, price, target) * 0.985;
  const hi = Math.max(stop, price, target) * 1.01;
  const span = Math.max(1e-6, hi - lo);
  const pos = (v: number) => Math.max(3, Math.min(97, ((v - lo) / span) * 100));
  const pStop = pos(stop);
  const pCur = pos(price);
  const pTar = pos(target);
  const broken = price < stop;

  return (
    <div className="space-y-1.5">
      <div className="relative h-2 rounded-full bg-surface">
        <div
          className="absolute inset-y-0 rounded-full opacity-55"
          style={{
            left: `${Math.min(pStop, pCur)}%`,
            width: `${Math.abs(pCur - pStop)}%`,
            background: broken ? "var(--color-danger)" : "var(--color-accent)",
          }}
        />
        <div
          className="absolute top-1/2 h-3.5 w-1 -translate-y-1/2 rounded-full"
          style={{ left: `${pStop}%`, background: "var(--color-down)" }}
          title={`止损 ${stop.toFixed(digits)}`}
        />
        <div
          className="absolute top-1/2 h-3.5 w-1 -translate-y-1/2 rounded-full"
          style={{ left: `${pTar}%`, background: "var(--color-up)" }}
          title={`目标 ${target.toFixed(digits)}`}
        />
        <div
          className="absolute top-1/2 h-3.5 w-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white shadow"
          style={{
            left: `${pCur}%`,
            background: broken ? "var(--color-danger)" : "var(--color-accent)",
          }}
        />
      </div>
      <div className="num flex items-center justify-between text-2xs">
        <span className="down">止损 {stop.toFixed(digits)}</span>
        <span className="font-medium text-fg-strong">现价 {price.toFixed(digits)}</span>
        <span className="up">目标 {target.toFixed(digits)}</span>
      </div>
    </div>
  );
}

/** 流光分段市场宽度光谱条（悬停实时展示对应区间家数与占比） */
export function BreadthSpectrum({
  buckets,
  total,
  upCount,
  downCount,
}: {
  buckets: ReadonlyArray<{ label: string; count: number }>;
  total: number;
  upCount: number;
  downCount: number;
}) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  if (total <= 0 || buckets.length === 0) return null;

  const active = hoverIdx != null ? buckets[hoverIdx] : null;
  const resolveTone = (label: string) => {
    if (label === "平盘") return { color: "var(--color-flat)", alpha: 0.4 };
    if (label === "涨停") return { color: "var(--color-up)", alpha: 1 };
    if (label === ">7%" || label === "5~7%") return { color: "var(--color-up)", alpha: 0.78 };
    if (label === "3~5%" || label === "0~3%") return { color: "var(--color-up)", alpha: 0.48 };
    if (label === "跌停") return { color: "var(--color-down)", alpha: 1 };
    if (label === "<-7%" || label === "-5~-7%") return { color: "var(--color-down)", alpha: 0.78 };
    return { color: "var(--color-down)", alpha: 0.45 };
  };

  return (
    <div className="space-y-1.5" onMouseLeave={() => setHoverIdx(null)}>
      <div className="flex items-center justify-between text-xs">
        <span className="text-muted">
          {active ? `${active.label} 区间` : "全市场涨跌光谱（悬停明细）"}
        </span>
        <span className="num font-medium text-fg-strong">
          {active ? (
            `${active.count} 家 (${((active.count / total) * 100).toFixed(1)}%)`
          ) : (
            <>
              <span className="up">涨 {upCount}</span>
              <span className="mx-1 text-faint">·</span>
              <span className="down">跌 {downCount}</span>
            </>
          )}
        </span>
      </div>
      <div className="flex h-2.5 w-full gap-0.5 overflow-hidden rounded-full bg-surface">
        {buckets.map((b, idx) => {
          const wPct = Math.max(1.8, (b.count / total) * 100);
          const { color, alpha } = resolveTone(b.label);
          const opacity = hoverIdx == null ? alpha : hoverIdx === idx ? 1 : alpha * 0.4;
          return (
            <div
              key={b.label}
              onMouseEnter={() => setHoverIdx(idx)}
              style={{ width: `${wPct.toFixed(1)}%`, background: color, opacity }}
              className="h-full cursor-pointer transition-opacity duration-150"
              title={`${b.label}: ${b.count} 家`}
            />
          );
        })}
      </div>
    </div>
  );
}
