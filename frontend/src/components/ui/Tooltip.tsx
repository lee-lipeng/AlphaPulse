/**
 * 专业术语释义浮层（Tooltip · Portal 版）与跨平台快捷键徽章（Kbd）：
 * - 通过 createPortal 渲染到 document.body，彻底杜绝被 overflow-hidden 面板或横向滚动表格裁切；
 * - 自动进行视口边界夹紧，悬停 220ms 或键盘聚焦立即显示。
 */

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { HelpCircle } from "lucide-react";

export interface TooltipProps {
  content: ReactNode;
  children?: ReactNode;
  align?: "center" | "left" | "right";
}

interface TipPos {
  top: number;
  left: number;
  placement: "top" | "bottom";
}

export function Tooltip({ content, children, align = "center" }: TooltipProps) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<TipPos | null>(null);
  const triggerRef = useRef<HTMLSpanElement | null>(null);
  const timerRef = useRef<number | undefined>(undefined);
  const tipId = useId();

  useEffect(() => {
    return () => window.clearTimeout(timerRef.current);
  }, []);

  const updatePos = useCallback(() => {
    const el = triggerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const estWidth = 260;
    const pad = 10;
    let left =
      align === "left"
        ? rect.left
        : align === "right"
          ? rect.right - estWidth
          : rect.left + rect.width / 2 - estWidth / 2;
    left = Math.max(pad, Math.min(window.innerWidth - estWidth - pad, left));
    const preferTop = rect.top > 90;
    const top = preferTop ? rect.top - 8 : rect.bottom + 8;
    setPos({ top, left, placement: preferTop ? "top" : "bottom" });
  }, [align]);

  const showDelayed = () => {
    window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => {
      updatePos();
      setOpen(true);
    }, 220);
  };

  const showImmediate = () => {
    window.clearTimeout(timerRef.current);
    updatePos();
    setOpen(true);
  };

  const hide = () => {
    window.clearTimeout(timerRef.current);
    setOpen(false);
  };

  useEffect(() => {
    if (!open) return;
    const onScrollOrResize = () => updatePos();
    window.addEventListener("scroll", onScrollOrResize, true);
    window.addEventListener("resize", onScrollOrResize);
    return () => {
      window.removeEventListener("scroll", onScrollOrResize, true);
      window.removeEventListener("resize", onScrollOrResize);
    };
  }, [open, updatePos]);

  return (
    <span
      ref={triggerRef}
      className="relative inline-flex items-center"
      onMouseEnter={showDelayed}
      onMouseLeave={hide}
      onFocus={showImmediate}
      onBlur={hide}
    >
      {children ? (
        <span
          tabIndex={0}
          aria-describedby={open ? tipId : undefined}
          className="inline-flex items-center gap-1"
        >
          {children}
        </span>
      ) : (
        <button
          type="button"
          aria-label="指标说明"
          aria-describedby={open ? tipId : undefined}
          className="inline-flex items-center text-faint transition-colors hover:text-fg-strong"
        >
          <HelpCircle className="h-3.5 w-3.5" />
        </button>
      )}

      {open &&
        pos &&
        typeof document !== "undefined" &&
        createPortal(
          <span
            id={tipId}
            role="tooltip"
            style={{
              zIndex: "var(--z-tooltip)",
              position: "fixed",
              left: `${pos.left}px`,
              top: `${pos.top}px`,
              transform: pos.placement === "top" ? "translateY(-100%)" : "none",
            }}
            className="overlay-surface pointer-events-none block w-max max-w-[268px] whitespace-normal px-2.5 py-1.5 text-left text-xs leading-relaxed font-normal text-fg"
          >
            {content}
          </span>,
          document.body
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
