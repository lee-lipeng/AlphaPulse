/**
 * 顶栏一键主题调色盘（ThemePopover · UI-THEME-02）：
 * - 6 套金融级深浅主题 2×3 微缩色块网格，支持悬停实时预览与点击持久化；
 * - 内联集成界面密度（标准 / 紧凑）与涨跌语义色（红涨绿跌 / 绿涨红跌 / 红涨蓝跌）快捷切换。
 */

import { useEffect, useRef, useState } from "react";
import { Check, Palette, RotateCcw } from "lucide-react";
import {
  CUSTOM_QUOTE_PRESETS,
  DEFAULT_CUSTOM_QUOTE_COLORS,
  QUOTE_MODE_OPTIONS,
  THEME_CATALOG,
  applyTheme,
  isValidHexColor,
  useSettings,
  type Density,
  type ThemeId,
} from "../../stores/settings";
import { IconButton } from "../ui/Button";

export function ThemePopover() {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);

  const theme = useSettings((s) => s.theme);
  const quoteColorMode = useSettings((s) => s.quoteColorMode);
  const customQuoteColors = useSettings((s) => s.customQuoteColors);
  const density = useSettings((s) => s.density);
  const showBottomTape = useSettings((s) => s.showBottomTape);
  const setTheme = useSettings((s) => s.setTheme);
  const setQuoteColorMode = useSettings((s) => s.setQuoteColorMode);
  const setCustomQuoteColors = useSettings((s) => s.setCustomQuoteColors);
  const resetCustomQuoteColors = useSettings((s) => s.resetCustomQuoteColors);
  const setDensity = useSettings((s) => s.setDensity);
  const setShowBottomTape = useSettings((s) => s.setShowBottomTape);

  // 点击外部或按 Escape 关闭浮层并还原未保存的悬停预览
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        applyTheme(theme, quoteColorMode, customQuoteColors);
        setOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        applyTheme(theme, quoteColorMode, customQuoteColors);
        setOpen(false);
      }
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open, theme, quoteColorMode, customQuoteColors]);

  const handleSelectTheme = (id: ThemeId) => {
    setTheme(id);
    applyTheme(id, quoteColorMode, customQuoteColors);
  };

  const activeThemeMeta = THEME_CATALOG.find((t) => t.id === theme) || THEME_CATALOG[0];

  return (
    <div ref={containerRef} className="relative">
      <IconButton
        aria-label="切换终端主题皮肤与外观"
        aria-expanded={open}
        title="切换 6 套终端主题皮肤、自定义涨跌色与界面密度"
        onClick={() => setOpen((v) => !v)}
        className={open ? "border-accent text-accent" : ""}
      >
        <Palette className="h-3.5 w-3.5" />
      </IconButton>

      {open && (
        <div
          role="dialog"
          aria-label="终端主题调色盘"
          style={{ zIndex: "var(--z-dropdown)" }}
          className="overlay-surface animate-overlay-in absolute right-0 top-9 max-h-[calc(100vh-56px)] w-[min(332px,calc(100vw-16px))] overflow-y-auto p-3"
          onMouseLeave={() => applyTheme(theme, quoteColorMode, customQuoteColors)}
        >
          <div className="mb-2 flex items-center justify-between">
            <span className="text-xs font-semibold text-fg-strong">主题皮肤（悬停预览）</span>
            <span className="text-2xs text-faint">6 套内置金融主题</span>
          </div>

          <div className="grid grid-cols-2 gap-1.5">
            {THEME_CATALOG.map((item) => {
              const active = theme === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onMouseEnter={() => applyTheme(item.id, quoteColorMode, customQuoteColors)}
                  onClick={() => handleSelectTheme(item.id)}
                  className={`flex items-center gap-2 rounded-[var(--radius-sm)] border px-2 py-1.5 text-left transition-colors ${
                    active
                      ? "border-accent bg-accent-soft"
                      : "border-line bg-canvas/50 hover:border-line-hover hover:bg-raised"
                  }`}
                >
                  {/* 双色微缩预览色块 */}
                  <span
                    className="relative flex h-6 w-6 shrink-0 items-end justify-end overflow-hidden rounded-[var(--radius-xs)] border border-line-strong"
                    style={{ background: item.canvas }}
                  >
                    <span
                      className="h-3.5 w-3.5 rounded-tl-[4px]"
                      style={{ background: item.panel }}
                    />
                    <span
                      className="absolute right-0.5 top-0.5 h-1.5 w-1.5 rounded-full"
                      style={{ background: item.accent }}
                    />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1 text-xs font-medium text-fg-strong">
                      <span className="truncate">{item.name}</span>
                      {active && <Check className="h-3 w-3 shrink-0 text-accent" />}
                    </span>
                    <span className="block truncate text-2xs text-faint">{item.subtitle}</span>
                  </span>
                </button>
              );
            })}
          </div>

          {/* 涨跌语义色切换 + 自定义取色器 */}
          <div className="mt-3 border-t border-line pt-2.5">
            <div className="mb-1.5 flex items-center justify-between">
              <span className="text-2xs font-medium text-muted">涨跌配色习惯（全站与图表实时生效）</span>
              {(quoteColorMode !== "cn_red_up" || Boolean(customQuoteColors.accent)) && (
                <button
                  type="button"
                  onClick={() => {
                    resetCustomQuoteColors();
                    applyTheme(theme, "cn_red_up", DEFAULT_CUSTOM_QUOTE_COLORS);
                  }}
                  className="inline-flex items-center gap-0.5 text-2xs text-faint hover:text-accent"
                  title="恢复 A 股默认红涨绿跌与皮肤原色"
                >
                  <RotateCcw className="h-2.5 w-2.5" />
                  重置
                </button>
              )}
            </div>
            <div className="grid grid-cols-2 gap-1">
              {QUOTE_MODE_OPTIONS.map((opt) => {
                const active = quoteColorMode === opt.value;
                const upDot =
                  opt.value === "custom"
                    ? isValidHexColor(customQuoteColors.up)
                      ? customQuoteColors.up
                      : DEFAULT_CUSTOM_QUOTE_COLORS.up
                    : opt.upPreview;
                const downDot =
                  opt.value === "custom"
                    ? isValidHexColor(customQuoteColors.down)
                      ? customQuoteColors.down
                      : DEFAULT_CUSTOM_QUOTE_COLORS.down
                    : opt.downPreview;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => {
                      setQuoteColorMode(opt.value);
                      applyTheme(theme, opt.value, customQuoteColors);
                    }}
                    className={`flex items-center justify-between rounded-[var(--radius-xs)] border px-2 py-1 text-2xs transition-colors ${
                      active
                        ? "border-accent bg-accent-soft font-medium text-accent-strong"
                        : "border-line bg-canvas/60 text-muted hover:border-line-hover hover:text-fg-strong"
                    }`}
                  >
                    <span>{opt.label}</span>
                    <span className="inline-flex items-center gap-1" aria-hidden="true">
                      <span className="h-2 w-2 rounded-full" style={{ background: upDot }} />
                      <span className="h-2 w-2 rounded-full" style={{ background: downDot }} />
                    </span>
                  </button>
                );
              })}
            </div>

            {quoteColorMode === "custom" && (
              <div className="mt-2 space-y-2 rounded-[var(--radius-sm)] border border-line bg-canvas/70 p-2">
                <div className="grid grid-cols-3 gap-1.5">
                  {(
                    [
                      { key: "up", label: "涨 / 看多" },
                      { key: "down", label: "跌 / 看空" },
                      { key: "flat", label: "平盘中性" },
                    ] as const
                  ).map(({ key, label }) => (
                    <label
                      key={key}
                      className="flex cursor-pointer items-center justify-between gap-1 rounded-sm border border-line-strong bg-panel px-1.5 py-1 text-2xs text-muted hover:border-line-hover"
                    >
                      <span className="truncate">{label}</span>
                      <input
                        type="color"
                        aria-label={`自定义${label}颜色`}
                        value={
                          isValidHexColor(customQuoteColors[key])
                            ? customQuoteColors[key]
                            : DEFAULT_CUSTOM_QUOTE_COLORS[key]
                        }
                        onChange={(e) => {
                          const next = { ...customQuoteColors, [key]: e.target.value };
                          setCustomQuoteColors({ [key]: e.target.value });
                          applyTheme(theme, "custom", next);
                        }}
                        className="h-4 w-5 cursor-pointer rounded-xs border-0 bg-transparent p-0"
                      />
                    </label>
                  ))}
                </div>
                <div className="flex flex-wrap gap-1">
                  {CUSTOM_QUOTE_PRESETS.map((p) => {
                    const useUp = activeThemeMeta.isLight ? p.lightUp : p.up;
                    const useDown = activeThemeMeta.isLight ? p.lightDown : p.down;
                    const useFlat = activeThemeMeta.isLight ? p.lightFlat : p.flat;
                    return (
                      <button
                        key={p.id}
                        type="button"
                        onClick={() => {
                          const next = { ...customQuoteColors, up: useUp, down: useDown, flat: useFlat };
                          setCustomQuoteColors({ up: useUp, down: useDown, flat: useFlat });
                          applyTheme(theme, "custom", next);
                        }}
                        className="inline-flex items-center gap-1 rounded-sm border border-line bg-panel px-1.5 py-0.5 text-2xs text-muted hover:border-line-hover hover:text-fg"
                        title={p.desc}
                      >
                        <span className="h-1.5 w-1.5 rounded-full" style={{ background: useUp }} />
                        <span className="h-1.5 w-1.5 rounded-full" style={{ background: useDown }} />
                        <span>{p.name.replace("经典", "").replace("国际", "")}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {/* 可选自定义界面强调色 + 实时效果条 */}
            <div className="mt-2 flex items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-line bg-canvas/55 px-2 py-1 text-2xs">
              <span className="num flex items-center gap-2">
                <span className="up font-semibold">+3.28% 涨</span>
                <span className="flat">0.00%</span>
                <span className="down font-semibold">-1.85% 跌</span>
              </span>
              <label className="inline-flex cursor-pointer items-center gap-1 text-faint hover:text-fg">
                <span>强调色</span>
                <input
                  type="color"
                  aria-label="自定义界面强调色"
                  value={isValidHexColor(customQuoteColors.accent) ? customQuoteColors.accent : activeThemeMeta.accent}
                  onChange={(e) => {
                    const next = { ...customQuoteColors, accent: e.target.value };
                    setCustomQuoteColors({ accent: e.target.value });
                    applyTheme(theme, quoteColorMode, next);
                  }}
                  className="h-4 w-4 cursor-pointer rounded-xs border-0 bg-transparent p-0"
                />
              </label>
            </div>
          </div>

          {/* 界面密度与底栏行情条快捷开关 */}
          <div className="mt-2.5 space-y-2 border-t border-line pt-2.5">
            <div className="flex items-center justify-between">
              <span className="text-2xs font-medium text-muted">表格与控件密度</span>
              <div className="seg seg-sm">
                {(
                  [
                    { value: "standard", label: "标准" },
                    { value: "compact", label: "紧凑" },
                  ] as Array<{ value: Density; label: string }>
                ).map((d) => (
                  <button
                    key={d.value}
                    type="button"
                    data-active={density === d.value}
                    onClick={() => setDensity(d.value)}
                  >
                    {d.label}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-2xs font-medium text-muted">底部实时行情脉冲带</span>
              <div className="seg seg-sm">
                <button
                  type="button"
                  data-active={showBottomTape}
                  onClick={() => setShowBottomTape(true)}
                >
                  显示
                </button>
                <button
                  type="button"
                  data-active={!showBottomTape}
                  onClick={() => setShowBottomTape(false)}
                >
                  隐藏
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
