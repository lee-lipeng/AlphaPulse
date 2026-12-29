/**
 * 轻量图表 CSS 令牌与动态色板派生中心（零图表库依赖，避免击穿路由代码分割）。
 */

export interface ChartTokens {
  isLight: boolean;
  canvas: string;
  panel: string;
  surface: string;
  overlay: string;
  line: string;
  lineStrong: string;
  fgStrong: string;
  fg: string;
  muted: string;
  faint: string;
  accent: string;
  accentDeep: string;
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

export const CHART_PALETTE = {
  ma5: "#e5a93c",
  ma10: "#38bdf8",
  ma20: "#a78bfa",
  ma60: "#f472b6",
  bollUpper: "#e5a93c",
  bollMid: "#8c9cb5",
  bollLower: "#22c55e",
  intradayPrice: "#38bdf8",
  intradayAreaTop: "rgba(56, 189, 248, 0.16)",
  intradayAreaBottom: "rgba(56, 189, 248, 0.0)",
  vwap: "#e5a93c",
  seriesSecondary: "#8c9cb5",
  seriesTertiary: "#6b7b95",
  gridLine: "rgba(148, 163, 184, 0.09)",
  crosshair: "rgba(226, 232, 240, 0.65)",
  upBarSoft: "rgba(240, 75, 86, 0.50)",
  downBarSoft: "rgba(24, 186, 121, 0.50)",
  flatBarSoft: "rgba(140, 156, 181, 0.42)",
  upVol: "rgba(240, 75, 86, 0.34)",
  downVol: "rgba(24, 186, 121, 0.34)",
  upMacd: "rgba(240, 75, 86, 0.68)",
  downMacd: "rgba(24, 186, 121, 0.68)",
  accentArea: "rgba(229, 169, 60, 0.10)",
  accentRadarArea: "rgba(229, 169, 60, 0.16)",
  hoverShadow: "rgba(148, 163, 184, 0.06)",
} as const;

export function getDynamicChartPalette(t: ChartTokens): DynamicChartPalette {
  const isLight = t.isLight;
  const intradayBase = isLight ? "#0f172a" : "#f4f7fb";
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
      : "rgba(244, 247, 251, 0.07)",
    intradayAreaBottom: isLight
      ? "rgba(37, 99, 235, 0.0)"
      : "rgba(244, 247, 251, 0.0)",
    vwap: isLight ? "#d97706" : "#f5b82e",
    seriesSecondary: t.muted,
    seriesTertiary: t.faint,
    gridLine: isLight ? "rgba(15, 23, 42, 0.07)" : "rgba(148, 163, 184, 0.08)",
    crosshair: isLight ? "rgba(15, 23, 42, 0.58)" : "rgba(226, 232, 240, 0.68)",
    upBarSoft: hexToRgba(t.up, isLight ? 0.62 : 0.52, CHART_PALETTE.upBarSoft),
    downBarSoft: hexToRgba(t.down, isLight ? 0.62 : 0.52, CHART_PALETTE.downBarSoft),
    flatBarSoft: hexToRgba(t.muted, 0.42, CHART_PALETTE.flatBarSoft),
    upVol: hexToRgba(t.up, isLight ? 0.58 : 0.56, CHART_PALETTE.upVol),
    downVol: hexToRgba(t.down, isLight ? 0.58 : 0.56, CHART_PALETTE.downVol),
    upMacd: hexToRgba(t.up, isLight ? 0.72 : 0.68, CHART_PALETTE.upMacd),
    downMacd: hexToRgba(t.down, isLight ? 0.72 : 0.68, CHART_PALETTE.downMacd),
    accentArea: hexToRgba(t.accent, isLight ? 0.11 : 0.1, CHART_PALETTE.accentArea),
    accentRadarArea: hexToRgba(t.accent, isLight ? 0.16 : 0.18, CHART_PALETTE.accentRadarArea),
    hoverShadow: isLight ? "rgba(15, 23, 42, 0.04)" : "rgba(255, 255, 255, 0.04)",
    limitUpHighlight: isLight ? "#d97706" : "#fbbf24",
    brokenBoardHighlight: isLight ? "#9333ea" : "#c084fc",
    limitDownHighlight: isLight ? "#0f766e" : "#14b8a6",
    chipProfit: hexToRgba(t.up, isLight ? 0.72 : 0.68, "rgba(240, 75, 86, 0.68)"),
    chipTrapped: isLight ? "rgba(71, 85, 105, 0.48)" : "rgba(100, 149, 237, 0.48)",
  };
}

const FALLBACK_TOKENS: ChartTokens = {
  isLight: false,
  canvas: "#08080c",
  panel: "#12131a",
  surface: "#181a24",
  overlay: "#14151e",
  line: "rgba(255, 255, 255, 0.08)",
  lineStrong: "rgba(255, 255, 255, 0.14)",
  fgStrong: "#fafafc",
  fg: "#d5d8e4",
  muted: "#8b8f9f",
  faint: "#63687c",
  accent: "#a78bfa",
  accentDeep: "rgba(139, 92, 246, 0.18)",
  ok: "#22c55e",
  warn: "#f59e0b",
  danger: "#f43f5e",
  up: "#f45b69",
  down: "#22c58b",
  fontMono: "JetBrains Mono, ui-monospace, monospace",
  fontSans: "Inter, PingFang SC, Microsoft YaHei, sans-serif",
};

/**
 * 将现代 CSS Color 4 空格/斜杠写法（如 `rgb(255 255 255 / 0.135)`）归一化为逗号分隔 `rgba(...)`，
 * 兼容 lightweight-charts 等不支持斜杠语法的 Canvas 颜色解析器。
 */
export function normalizeCanvasColor(raw: string): string {
  const clean = raw.trim();
  const slashMatch = clean.match(
    /^rgba?\(\s*(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s*(?:\/\s*(\d+(?:\.\d+)?)(%?)\s*)?\)$/i
  );
  if (!slashMatch) return clean;
  const r = Math.round(Number(slashMatch[1]));
  const g = Math.round(Number(slashMatch[2]));
  const b = Math.round(Number(slashMatch[3]));
  if (slashMatch[4] === undefined) {
    return `rgb(${r}, ${g}, ${b})`;
  }
  const rawAlpha = Number(slashMatch[4]);
  const alpha = slashMatch[5] === "%" ? rawAlpha / 100 : rawAlpha;
  const clamped = Math.max(0, Math.min(1, Number.isFinite(alpha) ? alpha : 1));
  return `rgba(${r}, ${g}, ${b}, ${Number(clamped.toFixed(4))})`;
}

export function getChartTokens(): ChartTokens {
  if (typeof window === "undefined") return FALLBACK_TOKENS;
  const root = document.documentElement;
  const isLight = root.dataset.theme === "daylight-ivory";
  const s = window.getComputedStyle(root);
  const pick = (name: string, fb: string) =>
    normalizeCanvasColor(s.getPropertyValue(name).trim() || fb);
  const pickRaw = (name: string, fb: string) => s.getPropertyValue(name).trim() || fb;
  return {
    isLight,
    canvas: pick("--color-canvas", FALLBACK_TOKENS.canvas),
    panel: pick("--color-panel", FALLBACK_TOKENS.panel),
    surface: pick("--color-surface", FALLBACK_TOKENS.surface),
    overlay: pick("--color-overlay", FALLBACK_TOKENS.overlay),
    line: pick("--color-line", FALLBACK_TOKENS.line),
    lineStrong: pick("--color-line-strong", FALLBACK_TOKENS.lineStrong),
    fgStrong: pick("--color-fg-strong", FALLBACK_TOKENS.fgStrong),
    fg: pick("--color-fg", FALLBACK_TOKENS.fg),
    muted: pick("--color-muted", FALLBACK_TOKENS.muted),
    faint: pick("--color-faint", FALLBACK_TOKENS.faint),
    accent: pick("--color-accent", FALLBACK_TOKENS.accent),
    accentDeep: pick("--color-accent-deep", FALLBACK_TOKENS.accentDeep),
    ok: pick("--color-ok", FALLBACK_TOKENS.ok),
    warn: pick("--color-warn", FALLBACK_TOKENS.warn),
    danger: pick("--color-danger", FALLBACK_TOKENS.danger),
    up: pick("--color-up", FALLBACK_TOKENS.up),
    down: pick("--color-down", FALLBACK_TOKENS.down),
    fontMono: pickRaw("--font-mono", FALLBACK_TOKENS.fontMono),
    fontSans: pickRaw("--font-sans", FALLBACK_TOKENS.fontSans),
  };
}
