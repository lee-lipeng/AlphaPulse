/**
 * 界面偏好与 6 套专业主题皮肤设置（持久化到 localStorage）：
 * - 6 套金融级深浅主题（obsidian-pro / midnight-cyan / bloomberg-amber / vermilion-dragon / daylight-ivory / nordic-slate）；
 * - 3 种涨跌语义色模式（红涨绿跌 / 绿涨红跌 / 红蓝无障碍）；
 * - 界面密度、报价闪烁、自动刷新策略与右侧停靠宽度。
 */

import { create } from "zustand";
import { persist } from "zustand/middleware";

export type Density = "standard" | "compact";

export type ThemeId =
  | "fey-atelier"
  | "obsidian-pro"
  | "midnight-cyan"
  | "bloomberg-amber"
  | "vermilion-dragon"
  | "daylight-ivory"
  | "nordic-slate";

export type QuoteColorMode = "cn_red_up" | "intl_green_up" | "a11y_red_blue" | "custom";

export interface CustomQuoteColors {
  /** 上涨 / 看多 / 正动能主色（HEX #rrggbb） */
  up: string;
  /** 下跌 / 看空 / 负动能主色（HEX #rrggbb） */
  down: string;
  /** 平盘 / 中性基准色（HEX #rrggbb） */
  flat: string;
  /** 可选自定义界面强调色（留空 "" 表示跟随当前主题默认强调色） */
  accent: string;
}

export const DEFAULT_CUSTOM_QUOTE_COLORS: CustomQuoteColors = {
  up: "#f45b69",
  down: "#22c58b",
  flat: "#8b8f9f",
  accent: "",
};

export interface CustomQuotePreset {
  id: string;
  name: string;
  desc: string;
  up: string;
  down: string;
  flat: string;
  /** 浅色皮肤（daylight-ivory）下的高对比度衍生色 */
  lightUp: string;
  lightDown: string;
  lightFlat: string;
}

export const CUSTOM_QUOTE_PRESETS: readonly CustomQuotePreset[] = [
  { id: "cn_classic", name: "经典红涨绿跌", desc: "A股默认高对比", up: "#f04b56", down: "#18ba79", flat: "#8c9cb5", lightUp: "#dc2626", lightDown: "#059669", lightFlat: "#64748b" },
  { id: "intl_classic", name: "国际绿涨红跌", desc: "美股/港股习惯", up: "#18ba79", down: "#f04b56", flat: "#8c9cb5", lightUp: "#059669", lightDown: "#dc2626", lightFlat: "#64748b" },
  { id: "rose_teal", name: "霓虹粉涨青跌", desc: "柔和护眼高辨识", up: "#fb7185", down: "#2dd4bf", flat: "#94a3b8", lightUp: "#e11d48", lightDown: "#0d9488", lightFlat: "#64748b" },
  { id: "amber_blue", name: "琥珀橙涨蓝跌", desc: "色弱友好方案", up: "#fb923c", down: "#38bdf8", flat: "#94a3b8", lightUp: "#d97706", lightDown: "#0284c7", lightFlat: "#64748b" },
  { id: "gold_purple", name: "熔金涨暮紫跌", desc: "夜间极低眩光", up: "#f59e0b", down: "#a78bfa", flat: "#94a3b8", lightUp: "#b45309", lightDown: "#7c3aed", lightFlat: "#64748b" },
] as const;

export function isValidHexColor(hex: unknown): hex is string {
  return typeof hex === "string" && /^#[0-9a-fA-F]{6}$/.test(hex.trim());
}

/** 将用户输入的 3/6 位 HEX（含省略前导 #）归一化为标准小写 #rrggbb；不合法返回 null */
export function normalizeHexColor(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const cleaned = raw.trim().replace(/^#/, "");
  if (/^[0-9a-fA-F]{3}$/.test(cleaned)) {
    const exp = cleaned
      .split("")
      .map((c) => c + c)
      .join("");
    return `#${exp.toLowerCase()}`;
  }
  if (/^[0-9a-fA-F]{6}$/.test(cleaned)) {
    return `#${cleaned.toLowerCase()}`;
  }
  return null;
}

export function sanitizeCustomQuoteColors(raw: unknown): CustomQuoteColors {
  const obj = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  return {
    up: normalizeHexColor(obj.up) ?? DEFAULT_CUSTOM_QUOTE_COLORS.up,
    down: normalizeHexColor(obj.down) ?? DEFAULT_CUSTOM_QUOTE_COLORS.down,
    flat: normalizeHexColor(obj.flat) ?? DEFAULT_CUSTOM_QUOTE_COLORS.flat,
    accent: normalizeHexColor(obj.accent) ?? "",
  };
}

function hexToRgbTuple(hex: string): [number, number, number] | null {
  const m = hex.trim().match(/^#([0-9a-fA-F]{6})$/);
  if (!m) return null;
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function mixHex(hex: string, target: [number, number, number], ratio: number): string {
  const rgb = hexToRgbTuple(hex);
  if (!rgb) return hex;
  const ch = (a: number, b: number) => Math.round(a * (1 - ratio) + b * ratio);
  const toHex = (v: number) => Math.max(0, Math.min(255, v)).toString(16).padStart(2, "0");
  return `#${toHex(ch(rgb[0], target[0]))}${toHex(ch(rgb[1], target[1]))}${toHex(ch(rgb[2], target[2]))}`;
}

export interface ThemeMeta {
  id: ThemeId;
  name: string;
  subtitle: string;
  isLight: boolean;
  canvas: string;
  panel: string;
  accent: string;
}

export const THEME_CATALOG: readonly ThemeMeta[] = [
  {
    id: "fey-atelier",
    name: "暗夜画廊",
    subtitle: "Fey 旗舰微光（默认）",
    isLight: false,
    canvas: "#08080c",
    panel: "#14151e",
    accent: "#a78bfa",
  },
  {
    id: "obsidian-pro",
    name: "曜石精工",
    subtitle: "深靛锻金沉稳",
    isLight: false,
    canvas: "#07090d",
    panel: "#10131c",
    accent: "#e8b24a",
  },
  {
    id: "midnight-cyan",
    name: "深海极光",
    subtitle: "量化科技护眼",
    isLight: false,
    canvas: "#060a12",
    panel: "#0d1524",
    accent: "#38bdf8",
  },
  {
    id: "bloomberg-amber",
    name: "彭博黑金",
    subtitle: "经典紧凑高对比",
    isLight: false,
    canvas: "#050507",
    panel: "#0d0d11",
    accent: "#ff9f1c",
  },
  {
    id: "vermilion-dragon",
    name: "朱砂玄黑",
    subtitle: "A股超短进攻",
    isLight: false,
    canvas: "#0b080a",
    panel: "#140f12",
    accent: "#fb7185",
  },
  {
    id: "daylight-ivory",
    name: "晨曦瓷玉",
    subtitle: "日间杂志暖白",
    isLight: true,
    canvas: "#f4f4f1",
    panel: "#ffffff",
    accent: "#6d28d9",
  },
] as const;

export const QUOTE_MODE_OPTIONS: ReadonlyArray<{
  value: QuoteColorMode;
  label: string;
  desc: string;
  upPreview: string;
  downPreview: string;
}> = [
  { value: "cn_red_up", label: "红涨绿跌", desc: "A股标准", upPreview: "#f04b56", downPreview: "#18ba79" },
  { value: "intl_green_up", label: "绿涨红跌", desc: "美/港股习惯", upPreview: "#18ba79", downPreview: "#f04b56" },
  { value: "a11y_red_blue", label: "红涨蓝跌", desc: "色弱无障碍", upPreview: "#f04b56", downPreview: "#3b82f6" },
  { value: "custom", label: "自定义", desc: "自由取色", upPreview: "#fb7185", downPreview: "#2dd4bf" },
];

/** 页面刷新间隔覆盖：undefined = 按交易时段自动；0 = 关闭；>0 = 固定毫秒 */
export type RefreshOverride = number | undefined;

interface SettingsState {
  theme: ThemeId;
  quoteColorMode: QuoteColorMode;
  customQuoteColors: CustomQuoteColors;
  density: Density;
  showBottomTape: boolean;
  tickFlash: boolean;
  autoRefresh: boolean;
  refreshOverrides: Record<string, RefreshOverride>;
  activityWidth: number;
  copilotWidth: number;
  watchlistRailWidth: number;
  setTheme: (t: ThemeId) => void;
  setQuoteColorMode: (m: QuoteColorMode) => void;
  setCustomQuoteColors: (patch: Partial<CustomQuoteColors>) => void;
  resetCustomQuoteColors: () => void;
  setDensity: (d: Density) => void;
  setShowBottomTape: (on: boolean) => void;
  setTickFlash: (on: boolean) => void;
  setAutoRefresh: (on: boolean) => void;
  setRefreshOverride: (page: string, value: RefreshOverride) => void;
  setActivityWidth: (w: number) => void;
  setCopilotWidth: (w: number) => void;
  setWatchlistRailWidth: (w: number) => void;
}

export function getThemeSignature(s: Pick<SettingsState, "theme" | "quoteColorMode" | "customQuoteColors">): string {
  const c = sanitizeCustomQuoteColors(s.customQuoteColors);
  return `${s.theme}-${s.quoteColorMode}-${s.quoteColorMode === "custom" ? `${c.up}-${c.down}-${c.flat}` : ""}-${c.accent}`;
}

/** 右侧折叠栏最大宽度比例（限制为页面宽度的 1/3） */
export const RIGHT_DOCK_MAX_VIEWPORT_RATIO = 1 / 3;
export const WATCHLIST_RAIL_MIN_WIDTH = 268;
export const WATCHLIST_RAIL_DEFAULT_WIDTH = 280;
export const ACTIVITY_MIN_WIDTH = 340;
export const ACTIVITY_DEFAULT_WIDTH = 440;
export const COPILOT_MIN_WIDTH = 320;
export const COPILOT_DEFAULT_WIDTH = 400;

/** 动态计算右侧折叠栏允许的最大像素宽度（不超过视口宽度的 1/3，且不低于最小可用宽度） */
export function getRightDockMaxWidth(minWidth: number, viewportWidth?: number): number {
  const vw =
    viewportWidth ??
    (typeof window !== "undefined"
      ? document.documentElement.clientWidth || window.innerWidth
      : 1440);
  if (!Number.isFinite(vw) || vw <= 0) return Math.max(minWidth, 480);
  return Math.max(minWidth, Math.floor(vw * RIGHT_DOCK_MAX_VIEWPORT_RATIO));
}

export const useSettings = create<SettingsState>()(
  persist(
    (set) => ({
      theme: "fey-atelier",
      quoteColorMode: "cn_red_up",
      customQuoteColors: { ...DEFAULT_CUSTOM_QUOTE_COLORS },
      density: "standard",
      showBottomTape: true,
      tickFlash: true,
      autoRefresh: true,
      refreshOverrides: {},
      activityWidth: ACTIVITY_DEFAULT_WIDTH,
      copilotWidth: COPILOT_DEFAULT_WIDTH,
      watchlistRailWidth: WATCHLIST_RAIL_DEFAULT_WIDTH,
      setTheme: (theme) => set({ theme }),
      setQuoteColorMode: (quoteColorMode) => set({ quoteColorMode }),
      setCustomQuoteColors: (patch) =>
        set((s) => {
          const prev = sanitizeCustomQuoteColors(s.customQuoteColors);
          const next: CustomQuoteColors = { ...prev };
          if (patch.up !== undefined) {
            const norm = normalizeHexColor(patch.up);
            if (norm) next.up = norm;
          }
          if (patch.down !== undefined) {
            const norm = normalizeHexColor(patch.down);
            if (norm) next.down = norm;
          }
          if (patch.flat !== undefined) {
            const norm = normalizeHexColor(patch.flat);
            if (norm) next.flat = norm;
          }
          if (patch.accent !== undefined) {
            next.accent = patch.accent.trim() === "" ? "" : (normalizeHexColor(patch.accent) ?? prev.accent);
          }
          return { customQuoteColors: next };
        }),
      resetCustomQuoteColors: () =>
        set({
          quoteColorMode: "cn_red_up",
          customQuoteColors: { ...DEFAULT_CUSTOM_QUOTE_COLORS },
        }),
      setDensity: (density) => set({ density }),
      setShowBottomTape: (showBottomTape) => set({ showBottomTape }),
      setTickFlash: (tickFlash) => set({ tickFlash }),
      setAutoRefresh: (autoRefresh) => set({ autoRefresh }),
      setRefreshOverride: (page, value) =>
        set((s) => {
          const next = { ...s.refreshOverrides };
          if (value === undefined) delete next[page];
          else next[page] = value;
          return { refreshOverrides: next };
        }),
      setActivityWidth: (w) =>
        set({
          activityWidth: Math.min(
            getRightDockMaxWidth(ACTIVITY_MIN_WIDTH),
            Math.max(ACTIVITY_MIN_WIDTH, Math.round(w))
          ),
        }),
      setCopilotWidth: (w) =>
        set({
          copilotWidth: Math.min(
            getRightDockMaxWidth(COPILOT_MIN_WIDTH),
            Math.max(COPILOT_MIN_WIDTH, Math.round(w))
          ),
        }),
      setWatchlistRailWidth: (w) =>
        set({
          watchlistRailWidth: Math.min(
            getRightDockMaxWidth(WATCHLIST_RAIL_MIN_WIDTH),
            Math.max(WATCHLIST_RAIL_MIN_WIDTH, Math.round(w))
          ),
        }),
    }),
    {
      name: "alphapulse.v1.settings",
      version: 4,
      migrate: (persistedState, version) => {
        const prev = (persistedState && typeof persistedState === "object"
          ? persistedState
          : {}) as Partial<SettingsState>;
        const validThemes = new Set<string>([...THEME_CATALOG.map((t) => t.id), "nordic-slate"]);
        const validModes = new Set<string>(QUOTE_MODE_OPTIONS.map((m) => m.value));
        const migratedTheme =
          version < 4 && (!prev.theme || prev.theme === "obsidian-pro")
            ? "fey-atelier"
            : validThemes.has(String(prev.theme || ""))
              ? (prev.theme as ThemeId)
              : "fey-atelier";
        return {
          ...prev,
          theme: migratedTheme,
          showBottomTape: typeof prev.showBottomTape === "boolean" ? prev.showBottomTape : true,
          quoteColorMode: validModes.has(String(prev.quoteColorMode || ""))
            ? (prev.quoteColorMode as QuoteColorMode)
            : "cn_red_up",
          customQuoteColors: sanitizeCustomQuoteColors(prev.customQuoteColors),
        } as SettingsState;
      },
      merge: (persistedState, currentState) => {
        const prev = (persistedState && typeof persistedState === "object"
          ? persistedState
          : {}) as Partial<SettingsState>;
        const validThemes = new Set<string>([...THEME_CATALOG.map((t) => t.id), "nordic-slate"]);
        const validModes = new Set<string>(QUOTE_MODE_OPTIONS.map((m) => m.value));
        return {
          ...currentState,
          ...prev,
          theme: validThemes.has(String(prev.theme || "")) ? (prev.theme as ThemeId) : currentState.theme,
          showBottomTape: typeof prev.showBottomTape === "boolean" ? prev.showBottomTape : currentState.showBottomTape,
          quoteColorMode: validModes.has(String(prev.quoteColorMode || ""))
            ? (prev.quoteColorMode as QuoteColorMode)
            : currentState.quoteColorMode,
          customQuoteColors: sanitizeCustomQuoteColors(prev.customQuoteColors),
          activityWidth:
            typeof prev.activityWidth === "number" && Number.isFinite(prev.activityWidth)
              ? prev.activityWidth
              : currentState.activityWidth,
          watchlistRailWidth:
            typeof prev.watchlistRailWidth === "number" && Number.isFinite(prev.watchlistRailWidth)
              ? prev.watchlistRailWidth
              : currentState.watchlistRailWidth,
        };
      },
    }
  )
);

/** 将密度偏好同步到 <html data-density>，供 CSS 标尺变量切换 */
export function applyDensity(density: Density) {
  document.documentElement.dataset.density = density;
}

const CUSTOM_QUOTE_VARS = ["--color-up", "--color-up-soft", "--color-down", "--color-down-soft", "--color-flat"] as const;
const CUSTOM_ACCENT_VARS = ["--color-accent", "--color-accent-strong", "--color-accent-soft", "--color-accent-deep"] as const;
let themeSwitchRaf1: number | null = null;
let themeSwitchRaf2: number | null = null;

/** 将主题皮肤、涨跌语义色及用户自定义色同步至 <html>，联动 theme-color 并广播图表重绘事件 */
export function applyTheme(
  theme: ThemeId,
  quoteColorMode: QuoteColorMode,
  customQuoteColors?: CustomQuoteColors
) {
  const root = document.documentElement;
  const meta = THEME_CATALOG.find((t) => t.id === theme) || THEME_CATALOG[0];
  const custom = sanitizeCustomQuoteColors(customQuoteColors);
  const sig = `${theme}|${quoteColorMode}|${quoteColorMode === "custom" ? `${custom.up}|${custom.down}|${custom.flat}` : ""}|${custom.accent}`;
  const prevTheme = root.dataset.theme;
  const themeChanged = Boolean(prevTheme) && prevTheme !== theme;
  const changed = root.dataset.themeSig !== sig;

  if (themeChanged) {
    if (themeSwitchRaf1 !== null) cancelAnimationFrame(themeSwitchRaf1);
    if (themeSwitchRaf2 !== null) cancelAnimationFrame(themeSwitchRaf2);
    root.classList.add("theme-switching");
  }

  root.dataset.theme = theme;
  root.dataset.quoteMode = quoteColorMode;
  root.dataset.themeSig = sig;

  const softAlpha = meta.isLight ? 0.11 : 0.15;

  if (quoteColorMode === "custom") {
    const upHex = isValidHexColor(custom.up) ? custom.up.trim() : DEFAULT_CUSTOM_QUOTE_COLORS.up;
    const downHex = isValidHexColor(custom.down) ? custom.down.trim() : DEFAULT_CUSTOM_QUOTE_COLORS.down;
    const flatHex = isValidHexColor(custom.flat) ? custom.flat.trim() : DEFAULT_CUSTOM_QUOTE_COLORS.flat;
    const upRgb = hexToRgbTuple(upHex);
    const downRgb = hexToRgbTuple(downHex);
    root.style.setProperty("--color-up", upHex);
    root.style.setProperty("--color-down", downHex);
    root.style.setProperty("--color-flat", flatHex);
    if (upRgb) {
      root.style.setProperty("--color-up-soft", `rgb(${upRgb[0]} ${upRgb[1]} ${upRgb[2]} / ${softAlpha})`);
    }
    if (downRgb) {
      root.style.setProperty("--color-down-soft", `rgb(${downRgb[0]} ${downRgb[1]} ${downRgb[2]} / ${softAlpha})`);
    }
  } else {
    CUSTOM_QUOTE_VARS.forEach((v) => root.style.removeProperty(v));
  }

  if (isValidHexColor(custom.accent)) {
    const accHex = custom.accent.trim();
    const accRgb = hexToRgbTuple(accHex);
    root.style.setProperty("--color-accent", accHex);
    root.style.setProperty(
      "--color-accent-strong",
      meta.isLight ? mixHex(accHex, [15, 23, 42], 0.18) : mixHex(accHex, [255, 255, 255], 0.22)
    );
    if (accRgb) {
      root.style.setProperty(
        "--color-accent-soft",
        `rgb(${accRgb[0]} ${accRgb[1]} ${accRgb[2]} / ${meta.isLight ? 0.12 : 0.16})`
      );
    }
    root.style.setProperty(
      "--color-accent-deep",
      meta.isLight ? mixHex(accHex, [255, 255, 255], 0.88) : mixHex(accHex, [10, 14, 22], 0.82)
    );
  } else {
    CUSTOM_ACCENT_VARS.forEach((v) => root.style.removeProperty(v));
  }

  const themeColorMeta = document.querySelector('meta[name="theme-color"]');
  if (themeColorMeta) {
    themeColorMeta.setAttribute("content", meta.canvas);
  }
  if (themeChanged && typeof window !== "undefined") {
    // 强制同步样式重算，确保深浅主题切换瞬间所有带 transition-colors 的卡片与按钮原子更新
    void root.offsetHeight;
    themeSwitchRaf1 = requestAnimationFrame(() => {
      themeSwitchRaf1 = null;
      themeSwitchRaf2 = requestAnimationFrame(() => {
        themeSwitchRaf2 = null;
        root.classList.remove("theme-switching");
      });
    });
  }
  if (changed && typeof window !== "undefined") {
    window.dispatchEvent(
      new CustomEvent("alphapulse:theme-change", { detail: { theme, quoteColorMode, customQuoteColors: custom } })
    );
  }
}
