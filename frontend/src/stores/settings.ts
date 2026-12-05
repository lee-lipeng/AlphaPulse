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
  | "obsidian-pro"
  | "midnight-cyan"
  | "bloomberg-amber"
  | "vermilion-dragon"
  | "daylight-ivory"
  | "nordic-slate";

export type QuoteColorMode = "cn_red_up" | "intl_green_up" | "a11y_red_blue";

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
    id: "obsidian-pro",
    name: "黑曜精工",
    subtitle: "现代机构旗舰（默认）",
    isLight: false,
    canvas: "#090c12",
    panel: "#101520",
    accent: "#e5a93c",
  },
  {
    id: "midnight-cyan",
    name: "深海极光",
    subtitle: "量化科技护眼",
    isLight: false,
    canvas: "#070d17",
    panel: "#0d1626",
    accent: "#38bdf8",
  },
  {
    id: "bloomberg-amber",
    name: "彭博黑金",
    subtitle: "经典高对比终端",
    isLight: false,
    canvas: "#050505",
    panel: "#0c0c0e",
    accent: "#ff9f1c",
  },
  {
    id: "vermilion-dragon",
    name: "朱砂玄黑",
    subtitle: "A股超短战神",
    isLight: false,
    canvas: "#0c090a",
    panel: "#141012",
    accent: "#f43f5e",
  },
  {
    id: "daylight-ivory",
    name: "宣纸晴空",
    subtitle: "日间清爽浅色",
    isLight: true,
    canvas: "#f5f7fa",
    panel: "#ffffff",
    accent: "#2563eb",
  },
  {
    id: "nordic-slate",
    name: "雾凇灰蓝",
    subtitle: "柔和多屏常驻",
    isLight: false,
    canvas: "#171c25",
    panel: "#1f2633",
    accent: "#7dd3fc",
  },
] as const;

export const QUOTE_MODE_OPTIONS: ReadonlyArray<{
  value: QuoteColorMode;
  label: string;
  desc: string;
}> = [
  { value: "cn_red_up", label: "红涨绿跌", desc: "A股标准" },
  { value: "intl_green_up", label: "绿涨红跌", desc: "美/港股习惯" },
  { value: "a11y_red_blue", label: "红涨蓝跌", desc: "色弱无障碍" },
];

/** 页面刷新间隔覆盖：undefined = 按交易时段自动；0 = 关闭；>0 = 固定毫秒 */
export type RefreshOverride = number | undefined;

interface SettingsState {
  theme: ThemeId;
  quoteColorMode: QuoteColorMode;
  density: Density;
  tickFlash: boolean;
  autoRefresh: boolean;
  refreshOverrides: Record<string, RefreshOverride>;
  copilotWidth: number;
  setTheme: (t: ThemeId) => void;
  setQuoteColorMode: (m: QuoteColorMode) => void;
  setDensity: (d: Density) => void;
  setTickFlash: (on: boolean) => void;
  setAutoRefresh: (on: boolean) => void;
  setRefreshOverride: (page: string, value: RefreshOverride) => void;
  setCopilotWidth: (w: number) => void;
}

export const COPILOT_MIN_WIDTH = 360;
export const COPILOT_MAX_WIDTH = 560;

export const useSettings = create<SettingsState>()(
  persist(
    (set) => ({
      theme: "obsidian-pro",
      quoteColorMode: "cn_red_up",
      density: "standard",
      tickFlash: true,
      autoRefresh: true,
      refreshOverrides: {},
      copilotWidth: 420,
      setTheme: (theme) => set({ theme }),
      setQuoteColorMode: (quoteColorMode) => set({ quoteColorMode }),
      setDensity: (density) => set({ density }),
      setTickFlash: (tickFlash) => set({ tickFlash }),
      setAutoRefresh: (autoRefresh) => set({ autoRefresh }),
      setRefreshOverride: (page, value) =>
        set((s) => {
          const next = { ...s.refreshOverrides };
          if (value === undefined) delete next[page];
          else next[page] = value;
          return { refreshOverrides: next };
        }),
      setCopilotWidth: (w) =>
        set({
          copilotWidth: Math.min(COPILOT_MAX_WIDTH, Math.max(COPILOT_MIN_WIDTH, Math.round(w))),
        }),
    }),
    {
      name: "alphapulse.settings",
      version: 2,
      migrate: (persistedState) => persistedState as SettingsState,
    }
  )
);

/** 将密度偏好同步到 <html data-density>，供 CSS 标尺变量切换 */
export function applyDensity(density: Density) {
  document.documentElement.dataset.density = density;
}

/** 将主题皮肤与涨跌语义色同步至 <html>，联动 theme-color 并广播图表重绘事件（支持悬停预览零撕裂） */
export function applyTheme(theme: ThemeId, quoteColorMode: QuoteColorMode) {
  const root = document.documentElement;
  const changed = root.dataset.theme !== theme || root.dataset.quoteMode !== quoteColorMode;
  root.dataset.theme = theme;
  root.dataset.quoteMode = quoteColorMode;
  const meta = THEME_CATALOG.find((t) => t.id === theme) || THEME_CATALOG[0];
  const themeColorMeta = document.querySelector('meta[name="theme-color"]');
  if (themeColorMeta) {
    themeColorMeta.setAttribute("content", meta.canvas);
  }
  if (changed && typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("alphapulse:theme-change", { detail: { theme, quoteColorMode } }));
  }
}
