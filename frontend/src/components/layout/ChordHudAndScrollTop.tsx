/**
 * 终端辅助微交互浮层组（ChordHudAndScrollTop）：
 * - ChordPaletteHud：按下 G 键待命期间，于视口底部居中浮现 Fey 磨砂快捷键导航胶囊，支持按键直达或鼠标点选；
 * - ScrollToTopButton：工作台在页签行预留入口，独立页使用正文与滚动条之间的留白。
 */

import { useEffect, useState, type RefObject } from "react";
import { ArrowUp } from "lucide-react";
import { Kbd } from "../ui/Tooltip";
import type { NavItem } from "./navConfig";

export function ChordPaletteHud({
  armed,
  items,
  onSelect,
  onCancel,
}: {
  armed: boolean;
  items: NavItem[];
  onSelect: (to: string) => void;
  onCancel: () => void;
}) {
  if (!armed) return null;

  return (
    <div
      role="status"
      aria-live="polite"
      style={{ zIndex: "var(--z-dropdown)" }}
      className="pointer-events-none fixed inset-x-0 bottom-11 flex justify-center px-3"
    >
      <div className="fey-glass animate-overlay-in pointer-events-auto flex max-w-full flex-wrap items-center justify-center gap-1 rounded-full px-3 py-1.5 shadow-xl">
        <span className="mr-1 inline-flex items-center gap-1 text-2xs font-semibold text-accent-strong">
          <Kbd>G</Kbd>
          <span>直达工作台</span>
        </span>
        <span className="mx-0.5 h-3 w-px bg-line-strong" aria-hidden="true" />
        {items.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => onSelect(item.to)}
            className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-2xs text-fg transition-colors hover:bg-accent-soft hover:text-accent-strong"
            title={`前往 ${item.label} (G ${item.chordKey})`}
          >
            <Kbd>{item.chordKey}</Kbd>
            <span className="whitespace-nowrap">{item.shortLabel}</span>
          </button>
        ))}
        <button
          type="button"
          onClick={onCancel}
          className="ml-1 rounded-full px-1.5 py-0.5 text-2xs text-faint hover:text-fg-strong"
          title="取消快捷跳转 (Esc)"
        >
          Esc
        </button>
      </div>
    </div>
  );
}

export function ScrollToTopButton({
  mainRef,
  resetKey,
}: {
  mainRef: RefObject<HTMLElement | null>;
  resetKey: string;
}) {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const el = mainRef.current;
    if (!el) return;
    const sync = () => setVisible(el.scrollTop > 480);
    sync();
    el.addEventListener("scroll", sync, { passive: true });
    return () => el.removeEventListener("scroll", sync);
  }, [mainRef, resetKey]);

  return (
    <button
      type="button"
      onClick={() => {
        mainRef.current?.scrollTo({ top: 0, behavior: "smooth" });
      }}
      aria-label="回到页面顶部"
      title="平滑回到页面顶部"
      style={{ zIndex: "var(--z-sticky)" }}
      className={`fey-glass inline-flex shrink-0 items-center justify-center gap-1 rounded-full p-1.5 text-xs font-medium text-fg-strong transition-colors peer-empty:absolute peer-empty:right-[7px] peer-empty:bottom-3 peer-empty:h-9 peer-empty:w-5 peer-empty:px-0 peer-empty:[&>span]:hidden hover:border-accent hover:text-accent sm:px-3 ${
        visible ? "animate-overlay-in" : "invisible"
      }`}
    >
      <ArrowUp className="h-3.5 w-3.5 text-accent" />
      <span className="hidden sm:inline">顶部</span>
    </button>
  );
}
