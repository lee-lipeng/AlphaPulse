/**
 * 专业术语释义浮层（Tooltip）与跨平台快捷键徽章（Kbd）：
 * - Tooltip 悬停 260ms 或键盘聚焦立即显示，通过 aria-describedby 关联辅助说明；
 * - Kbd 自动适配 macOS (⌘ / ⌥) 与 Windows/Linux (Ctrl / Alt) 符号展示。
 */

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { HelpCircle } from "lucide-react";

export interface TooltipProps {
  content: ReactNode;
  children?: ReactNode;
  align?: "center" | "left" | "right";
}

export function Tooltip({ content, children, align = "center" }: TooltipProps) {
  const [open, setOpen] = useState(false);
  const timerRef = useRef<number | undefined>(undefined);
  const tipId = useId();

  useEffect(() => {
    return () => window.clearTimeout(timerRef.current);
  }, []);

  const showDelayed = () => {
    window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => setOpen(true), 260);
  };

  const hide = () => {
    window.clearTimeout(timerRef.current);
    setOpen(false);
  };

  const posCls =
    align === "left"
      ? "left-0"
      : align === "right"
        ? "right-0"
        : "left-1/2 -translate-x-1/2";

  return (
    <span
      className="relative inline-flex items-center"
      onMouseEnter={showDelayed}
      onMouseLeave={hide}
      onFocus={() => setOpen(true)}
      onBlur={hide}
    >
      {children ? (
        <span tabIndex={0} aria-describedby={open ? tipId : undefined} className="inline-flex items-center gap-1">
          {children}
        </span>
      ) : (
        <button
          type="button"
          aria-label="指标说明"
          aria-describedby={open ? tipId : undefined}
          className="inline-flex items-center text-faint transition-colors hover:text-fg-strong"
        >
          <HelpCircle className="h-3 w-3" />
        </button>
      )}

      {open && (
        <span
          id={tipId}
          role="tooltip"
          style={{ zIndex: "var(--z-tooltip)" }}
          className={`overlay-surface pointer-events-none absolute bottom-full mb-1.5 w-max max-w-[260px] whitespace-normal px-2.5 py-1.5 text-left text-xs leading-relaxed font-normal text-fg ${posCls}`}
        >
          {content}
        </span>
      )}
    </span>
  );
}

const IS_MAC =
  typeof navigator !== "undefined" && /Mac|iPhone|iPad/i.test(navigator.platform || "");

export function Kbd({ children, className = "" }: { children: string; className?: string }) {
  const text = IS_MAC
    ? children
        .replace(/Ctrl\+/gi, "⌘")
        .replace(/Alt\+/gi, "⌥")
        .replace(/Shift\+/gi, "⇧")
    : children;
  return <kbd className={`kbd ${className}`.trim()}>{text}</kbd>;
}
