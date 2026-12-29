/**
 * 锚定触发器的轻量二次确认浮层（ConfirmPopover · Portal 版）：
 * - 通过 createPortal 渲染到 document.body，防止表格/面板 overflow-hidden 裁切；
 * - 注册到全局浮层栈，支持 Enter 立即确认、Esc 取消、点击外部自动收起与焦点归还。
 */

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { AlertTriangle, Info } from "lucide-react";
import { useFocusTrap, useOverlayDismiss } from "../../stores/overlayStack";
import { Button } from "./Button";

export interface ConfirmPopoverProps {
  title: string;
  description?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  confirmVariant?: "danger" | "primary";
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  onConfirm: () => void | Promise<void>;
  align?: "right" | "left";
  children: (triggerProps: {
    onClick: () => void;
    "aria-expanded": boolean;
  }) => ReactNode;
}

export function ConfirmPopover({
  title,
  description,
  confirmLabel = "确认删除",
  cancelLabel = "取消",
  confirmVariant = "danger",
  open: controlledOpen,
  onOpenChange,
  onConfirm,
  align = "right",
  children,
}: ConfirmPopoverProps) {
  const [internalOpen, setInternalOpen] = useState(false);
  const isControlled = controlledOpen !== undefined;
  const open = isControlled ? controlledOpen : internalOpen;
  const setOpen = useCallback(
    (next: boolean) => {
      if (!isControlled) setInternalOpen(next);
      onOpenChange?.(next);
    },
    [isControlled, onOpenChange]
  );
  const [busy, setBusy] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const popRef = useRef<HTMLDivElement | null>(null);
  const id = useId();

  useOverlayDismiss(`confirm-${id}`, open, () => {
    if (!busy) setOpen(false);
  });
  useFocusTrap(popRef, open);

  const updatePos = useCallback(() => {
    const el = wrapRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const popW = 264;
    const popH = 148;
    const pad = 10;
    const clampedAnchorRight = Math.min(window.innerWidth - pad, Math.max(pad + popW, rect.right));
    let left = align === "right" ? clampedAnchorRight - popW : rect.left;
    left = Math.max(pad, Math.min(window.innerWidth - popW - pad, left));
    const belowSpace = window.innerHeight - rect.bottom;
    const rawTop = belowSpace > popH + 8 ? rect.bottom + 6 : rect.top - popH - 6;
    const top = Math.max(pad, Math.min(window.innerHeight - popH - pad, rawTop));
    setPos({ top, left });
  }, [align]);

  useEffect(() => {
    if (!open) return;
    updatePos();
    const onPointerDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (
        !busy &&
        wrapRef.current &&
        !wrapRef.current.contains(t) &&
        popRef.current &&
        !popRef.current.contains(t)
      ) {
        setOpen(false);
      }
    };
    const onReposition = () => updatePos();
    document.addEventListener("mousedown", onPointerDown);
    window.addEventListener("scroll", onReposition, true);
    window.addEventListener("resize", onReposition);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("scroll", onReposition, true);
      window.removeEventListener("resize", onReposition);
    };
  }, [open, busy, updatePos]);

  const handleConfirm = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await onConfirm();
      setOpen(false);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div ref={wrapRef} className="relative inline-flex" onClick={(e) => e.stopPropagation()}>
      {children({
        onClick: () => {
          if (!open) updatePos();
          setOpen(!open);
        },
        "aria-expanded": open,
      })}

      {open &&
        pos &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={popRef}
            role="alertdialog"
            aria-labelledby={`${id}-title`}
            style={{
              zIndex: "var(--z-modal)",
              position: "fixed",
              top: `${pos.top}px`,
              left: `${pos.left}px`,
            }}
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.target as HTMLElement).tagName !== "BUTTON") {
                e.preventDefault();
                void handleConfirm();
              }
            }}
            className="overlay-surface animate-overlay-in w-[264px] p-3 text-left"
          >
            <div className="flex items-start gap-2">
              {confirmVariant === "primary" ? (
                <Info
                  className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent"
                  aria-hidden="true"
                />
              ) : (
                <AlertTriangle
                  className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn"
                  aria-hidden="true"
                />
              )}
              <div className="min-w-0 flex-1">
                <div id={`${id}-title`} className="text-sm font-medium text-fg-strong">
                  {title}
                </div>
                {description && (
                  <div className="mt-1 whitespace-normal text-xs leading-relaxed text-muted">
                    {description}
                  </div>
                )}
              </div>
            </div>

            <div className="mt-3 flex items-center justify-end gap-1.5">
              <Button size="sm" disabled={busy} onClick={() => setOpen(false)}>
                {cancelLabel}
              </Button>
              <Button
                size="sm"
                variant={confirmVariant}
                loading={busy}
                autoFocus
                onClick={() => void handleConfirm()}
              >
                {confirmLabel}
              </Button>
            </div>
          </div>,
          document.body
        )}
    </div>
  );
}
