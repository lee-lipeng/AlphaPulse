/**
 * 顶栏一键主题调色盘（ThemePopover · UI-THEME-02）：
 * - 6 套金融级深浅主题 2×3 微缩色块网格，支持悬停实时预览与点击持久化；
 * - 内联集成界面密度（标准 / 紧凑）与涨跌语义色（红涨绿跌 / 绿涨红跌 / 红涨蓝跌）快捷切换。
 */

import { useEffect, useRef, useState } from "react";
import { Check, Palette } from "lucide-react";
import {
  QUOTE_MODE_OPTIONS,
  THEME_CATALOG,
  applyTheme,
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
  const density = useSettings((s) => s.density);
  const setTheme = useSettings((s) => s.setTheme);
  const setQuoteColorMode = useSettings((s) => s.setQuoteColorMode);
  const setDensity = useSettings((s) => s.setDensity);

  // 点击外部或按 Escape 关闭浮层并还原未保存的悬停预览
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        applyTheme(theme, quoteColorMode);
        setOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        applyTheme(theme, quoteColorMode);
        setOpen(false);
      }
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open, theme, quoteColorMode]);

  const handleSelectTheme = (id: ThemeId) => {
    setTheme(id);
    applyTheme(id, quoteColorMode);
  };

  return (
    <div ref={containerRef} className="relative">
      <IconButton
        aria-label="切换终端主题皮肤与外观"
        aria-expanded={open}
        title="切换 6 套终端主题皮肤、涨跌色与界面密度"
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
          className="overlay-surface animate-overlay-in absolute right-0 top-9 w-[312px] p-3"
          onMouseLeave={() => applyTheme(theme, quoteColorMode)}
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
                  onMouseEnter={() => applyTheme(item.id, quoteColorMode)}
                  onClick={() => handleSelectTheme(item.id)}
                  className={`flex items-center gap-2 rounded-[5px] border px-2 py-1.5 text-left transition-colors ${
                    active
                      ? "border-accent bg-accent-deep/80"
                      : "border-line-strong bg-canvas/70 hover:border-line-hover hover:bg-raised"
                  }`}
                >
                  {/* 双色微缩预览色块 */}
                  <span
                    className="relative flex h-6 w-6 shrink-0 items-end justify-end overflow-hidden rounded-[4px] border border-line-strong"
                    style={{ background: item.canvas }}
                  >
                    <span
                      className="h-3.5 w-3.5 rounded-tl-[3px]"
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

          {/* 涨跌语义色切换 */}
          <div className="mt-3 border-t border-line pt-2.5">
            <div className="mb-1.5 text-2xs font-medium text-muted">涨跌配色习惯</div>
            <div className="grid grid-cols-3 gap-1">
              {QUOTE_MODE_OPTIONS.map((opt) => {
                const active = quoteColorMode === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => {
                      setQuoteColorMode(opt.value);
                      applyTheme(theme, opt.value);
                    }}
                    className={`rounded-[4px] border px-1.5 py-1 text-center text-2xs transition-colors ${
                      active
                        ? "border-accent bg-accent-deep font-medium text-accent-strong"
                        : "border-line-strong bg-canvas text-muted hover:border-line-hover hover:text-fg-strong"
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>

          {/* 界面密度快捷开关 */}
          <div className="mt-2.5 flex items-center justify-between border-t border-line pt-2.5">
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
        </div>
      )}
    </div>
  );
}
