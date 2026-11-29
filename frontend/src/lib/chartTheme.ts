/**
 * 全局图表视觉主题与 ECharts 按需注册中心（v3.0 全动态换肤版）：
 * - 实时读取当前主题 CSS 变量（支持 6 套深浅主题 + 3 种涨跌语义色），零硬编码暗黑写死色；
 * - Lightweight Charts 关闭左下角双白块水印（attributionLogo: false），彻底消除 K 线遮挡；
 * - 按需注册 ECharts 图表与组件，控制产物包体积。
 */

import * as echarts from "echarts/core";
import { BarChart, CandlestickChart, LineChart, RadarChart, ScatterChart } from "echarts/charts";
import {
  DataZoomComponent,
  GraphicComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  RadarComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import {
  ColorType,
  CrosshairMode,
  LineStyle,
  type ChartOptions,
  type DeepPartial,
} from "lightweight-charts";

echarts.use([
  BarChart,
  CandlestickChart,
  LineChart,
  RadarChart,
  ScatterChart,
  DataZoomComponent,
  GraphicComponent,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  MarkLineComponent,
  RadarComponent,
  CanvasRenderer,
]);

export { echarts };

export interface ChartTokens {
  isLight: boolean;
  canvas: string;
  panel: string;
  overlay: string;
  line: string;
  lineStrong: string;
  fgStrong: string;
  fg: string;
  muted: string;
  faint: string;
  accent: string;
  ok: string;
  warn: string;
  danger: string;
  up: string;
  down: string;
  fontMono: string;
  fontSans: string;
}

export interface DynamicChartPalette {
  ma5: string;
  ma10: string;
  ma20: string;
  ma30: string;
  ma60: string;
  ma120: string;
  ma250: string;
  expma12: string;
  expma50: string;
  bbi: string;
  sar: string;
  bollUpper: string;
  bollMid: string;
  bollLower: string;
  intradayPrice: string;
  intradayAreaTop: string;
  intradayAreaBottom: string;
  vwap: string;
  seriesSecondary: string;
  seriesTertiary: string;
  gridLine: string;
  crosshair: string;
  upBarSoft: string;
  downBarSoft: string;
  flatBarSoft: string;
  upVol: string;
  downVol: string;
  upMacd: string;
  downMacd: string;
  accentArea: string;
  accentRadarArea: string;
  hoverShadow: string;
  limitUpHighlight: string;
  brokenBoardHighlight: string;
  limitDownHighlight: string;
  chipProfit: string;
  chipTrapped: string;
}

function hexToRgba(hex: string, alpha: number, fallback: string): string {
  const clean = hex.trim();
  const m = clean.match(/^#([0-9a-fA-F]{6})$/);
  if (!m) return fallback;
  const n = parseInt(m[1], 16);
  const r = (n >> 16) & 255;
  const g = (n >> 8) & 255;
  const b = n & 255;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

/** 兼容旧引用的静态兜底色板（新图表应统一调用 getDynamicChartPalette(tokens)） */
export const CHART_PALETTE = {
  ma5: "#f59e0b",
  ma10: "#38bdf8",
  ma20: "#a78bfa",
  ma60: "#f472b6",
  bollUpper: "#f59e0b",
  bollMid: "#8b9bb4",
  bollLower: "#22c55e",
  intradayPrice: "#38bdf8",
  intradayAreaTop: "rgba(56, 189, 248, 0.16)",
  intradayAreaBottom: "rgba(56, 189, 248, 0.0)",
  vwap: "#f59e0b",
  seriesSecondary: "#8b9bb4",
  seriesTertiary: "#64748b",
  gridLine: "rgba(148, 163, 184, 0.10)",
  crosshair: "rgba(148, 163, 184, 0.40)",
  upBarSoft: "rgba(240, 72, 82, 0.50)",
  downBarSoft: "rgba(24, 184, 119, 0.50)",
  flatBarSoft: "rgba(139, 155, 180, 0.42)",
  upVol: "rgba(240, 72, 82, 0.34)",
  downVol: "rgba(24, 184, 119, 0.34)",
  upMacd: "rgba(240, 72, 82, 0.68)",
  downMacd: "rgba(24, 184, 119, 0.68)",
  accentArea: "rgba(245, 158, 11, 0.10)",
  accentRadarArea: "rgba(245, 158, 11, 0.16)",
  hoverShadow: "rgba(148, 163, 184, 0.06)",
} as const;

/** 基于当前主题深浅态与涨跌色动态派生图表色板（UI-THEME-02） */
export function getDynamicChartPalette(t: ChartTokens): DynamicChartPalette {
  const isLight = t.isLight;
  // 对齐同花顺分时视觉规范：深色模式高对比纯白分时线+暖金黄均价线，浅色模式深墨蓝分时线+琥珀均价线
  const intradayBase = isLight ? "#0f172a" : "#f1f5f9";
  return {
    ma5: t.accent,
    ma10: isLight ? "#0284c7" : "#60a5fa",
    ma20: isLight ? "#7c3aed" : "#c084fc",
    ma30: isLight ? "#0d9488" : "#2dd4bf",
    ma60: isLight ? "#db2777" : "#f472b6",
    ma120: isLight ? "#ea580c" : "#fb923c",
    ma250: isLight ? "#475569" : "#94a3b8",
    expma12: isLight ? "#d97706" : "#fbbf24",
    expma50: isLight ? "#4f46e5" : "#818cf8",
    bbi: isLight ? "#0891b2" : "#22d3ee",
    sar: isLight ? "#dc2626" : "#f59e0b",
    bollUpper: t.accent,
    bollMid: t.muted,
    bollLower: t.ok,
    intradayPrice: intradayBase,
    intradayAreaTop: isLight
      ? "rgba(37, 99, 235, 0.09)"
      : "rgba(241, 245, 249, 0.07)",
    intradayAreaBottom: isLight
      ? "rgba(37, 99, 235, 0.0)"
      : "rgba(241, 245, 249, 0.0)",
    vwap: isLight ? "#d97706" : "#f5b82e",
    seriesSecondary: t.muted,
    seriesTertiary: t.faint,
    gridLine: isLight ? "rgba(15, 23, 42, 0.07)" : "rgba(148, 163, 184, 0.09)",
    crosshair: isLight ? "rgba(15, 23, 42, 0.65)" : "rgba(226, 232, 240, 0.78)",
    upBarSoft: hexToRgba(t.up, isLight ? 0.62 : 0.52, CHART_PALETTE.upBarSoft),
    downBarSoft: hexToRgba(t.down, isLight ? 0.62 : 0.52, CHART_PALETTE.downBarSoft),
    flatBarSoft: hexToRgba(t.muted, 0.42, CHART_PALETTE.flatBarSoft),
    upVol: hexToRgba(t.up, isLight ? 0.58 : 0.56, CHART_PALETTE.upVol),
    downVol: hexToRgba(t.down, isLight ? 0.58 : 0.56, CHART_PALETTE.downVol),
    upMacd: hexToRgba(t.up, isLight ? 0.72 : 0.68, CHART_PALETTE.upMacd),
    downMacd: hexToRgba(t.down, isLight ? 0.72 : 0.68, CHART_PALETTE.downMacd),
    accentArea: hexToRgba(t.accent, isLight ? 0.11 : 0.10, CHART_PALETTE.accentArea),
    accentRadarArea: hexToRgba(t.accent, isLight ? 0.16 : 0.18, CHART_PALETTE.accentRadarArea),
    hoverShadow: isLight ? "rgba(15, 23, 42, 0.04)" : "rgba(255, 255, 255, 0.04)",
    limitUpHighlight: isLight ? "#d97706" : "#fbbf24",
    brokenBoardHighlight: isLight ? "#9333ea" : "#c084fc",
    limitDownHighlight: isLight ? "#0f766e" : "#14b8a6",
    chipProfit: hexToRgba(t.up, isLight ? 0.72 : 0.68, "rgba(240, 72, 82, 0.68)"),
    chipTrapped: isLight ? "rgba(71, 85, 105, 0.48)" : "rgba(100, 149, 237, 0.48)",
  };
}

const FALLBACK_TOKENS: ChartTokens = {
  isLight: false,
  canvas: "#080a0f",
  panel: "#0f131c",
  overlay: "#141925",
  line: "#1e2636",
  lineStrong: "#2b364c",
  fgStrong: "#f1f5f9",
  fg: "#cbd5e1",
  muted: "#8b9bb4",
  faint: "#6c7d97",
  accent: "#f59e0b",
  ok: "#22c55e",
  warn: "#f59e0b",
  danger: "#ef4444",
  up: "#f04852",
  down: "#18b877",
  fontMono: "JetBrains Mono, ui-monospace, monospace",
  fontSans: "Inter, PingFang SC, Microsoft YaHei, sans-serif",
};

export function getChartTokens(): ChartTokens {
  if (typeof window === "undefined") return FALLBACK_TOKENS;
  const root = document.documentElement;
  const isLight = root.dataset.theme === "daylight-ivory";
  const s = window.getComputedStyle(root);
  const pick = (name: string, fb: string) => s.getPropertyValue(name).trim() || fb;
  return {
    isLight,
    canvas: pick("--color-canvas", FALLBACK_TOKENS.canvas),
    panel: pick("--color-panel", FALLBACK_TOKENS.panel),
    overlay: pick("--color-overlay", FALLBACK_TOKENS.overlay),
    line: pick("--color-line", FALLBACK_TOKENS.line),
    lineStrong: pick("--color-line-strong", FALLBACK_TOKENS.lineStrong),
    fgStrong: pick("--color-fg-strong", FALLBACK_TOKENS.fgStrong),
    fg: pick("--color-fg", FALLBACK_TOKENS.fg),
    muted: pick("--color-muted", FALLBACK_TOKENS.muted),
    faint: pick("--color-faint", FALLBACK_TOKENS.faint),
    accent: pick("--color-accent", FALLBACK_TOKENS.accent),
    ok: pick("--color-ok", FALLBACK_TOKENS.ok),
    warn: pick("--color-warn", FALLBACK_TOKENS.warn),
    danger: pick("--color-danger", FALLBACK_TOKENS.danger),
    up: pick("--color-up", FALLBACK_TOKENS.up),
    down: pick("--color-down", FALLBACK_TOKENS.down),
    fontMono: pick("--font-mono", FALLBACK_TOKENS.fontMono),
    fontSans: pick("--font-sans", FALLBACK_TOKENS.fontSans),
  };
}

/** ECharts 通用主题感知浮层 Tooltip 配置 */
export function buildChartTooltip(extra?: Record<string, unknown>) {
  const t = getChartTokens();
  return {
    trigger: "axis",
    backgroundColor: t.overlay,
    borderColor: t.lineStrong,
    borderWidth: 1,
    textStyle: {
      color: t.fgStrong,
      fontSize: 12,
      fontFamily: t.fontMono,
    },
    ...extra,
  };
}

/** Lightweight Charts 通用画布、固定右轴宽度对齐、无白块水印与贯通十字线配置 */
export function buildLwChartOptions(
  width: number,
  height: number,
  isIntraday: boolean,
  opts?: {
    showTimeScale?: boolean;
    showVertCrosshair?: boolean;
    hideHorzGrid?: boolean;
    hideRightAxisTicks?: boolean;
  }
): DeepPartial<ChartOptions> {
  const t = getChartTokens();
  const p = getDynamicChartPalette(t);
  const showTimeScale = opts?.showTimeScale ?? true;
  const showVertCrosshair = opts?.showVertCrosshair ?? false;
  return {
    layout: {
      background: { type: ColorType.Solid, color: t.panel },
      textColor: t.muted,
      fontSize: 11,
      fontFamily: t.fontMono,
      attributionLogo: false,
    },
    localization: {
      locale: "zh-CN",
      dateFormat: "yyyy-MM-dd",
      timeFormatter: (time: unknown) => {
        if (typeof time === "number") {
          const d = new Date(time * 1000);
          const pad = (n: number) => String(n).padStart(2, "0");
          const y = d.getUTCFullYear();
          const m = pad(d.getUTCMonth() + 1);
          const day = pad(d.getUTCDate());
          const hh = pad(d.getUTCHours());
          const mm = pad(d.getUTCMinutes());
          return `${y}-${m}-${day} ${hh}:${mm}`;
        }
        if (typeof time === "object" && time !== null && "year" in time) {
          const bd = time as { year: number; month: number; day: number };
          return `${bd.year}-${String(bd.month).padStart(2, "0")}-${String(bd.day).padStart(2, "0")}`;
        }
        return String(time);
      },
    },
    grid: {
      vertLines: { color: p.gridLine },
      horzLines: opts?.hideHorzGrid ? { visible: false } : { color: p.gridLine },
    },
    crosshair: {
      mode: CrosshairMode.Normal,
      vertLine: {
        color: p.crosshair,
        style: LineStyle.Solid,
        width: 1,
        visible: showVertCrosshair,
        labelVisible: showTimeScale,
        labelBackgroundColor: "#2563eb",
      },
      horzLine: {
        color: p.crosshair,
        style: LineStyle.Solid,
        width: 1,
        labelBackgroundColor: "#2563eb",
      },
    },
    rightPriceScale: {
      borderColor: t.line,
      minimumWidth: 74,
      ...(opts?.hideRightAxisTicks ? { textColor: "transparent" } : {}),
    },
    timeScale: {
      visible: showTimeScale,
      borderColor: t.line,
      timeVisible: isIntraday,
      secondsVisible: false,
      fixLeftEdge: isIntraday,
      fixRightEdge: isIntraday,
    },
    width,
    height,
  };
}
