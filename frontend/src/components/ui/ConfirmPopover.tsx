/**
 * 锚定触发器的轻量二次确认浮层（ConfirmPopover）：
 * - 用于不可撤销的破坏性操作（删除推送通道、自定义策略、复盘笔记等），避免全屏遮罩打断视线；
 * - 注册到全局浮层栈，支持 Enter 立即确认、Esc 取消、点击外部自动收起与焦点归还。
 */

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { AlertTriangle } from "lucide-react";
import { useFocusTrap, useOverlayDismiss } from "../../stores/overlayStack";
import { Button } from "./Button";

export interface ConfirmPopoverProps {
  title: string;
  description?: string;
  confirmLabel?: string;
  cancelLabel?: string;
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
  onConfirm,
  align = "right",
  children,
}: ConfirmPopoverProps) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const popRef = useRef<HTMLDivElement | null>(null);
  const id = useId();

  useOverlayDismiss(`confirm-${id}`, open, () => {
    if (!busy) setOpen(false);
  });
  useFocusTrap(popRef, open);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node) && !busy) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open, busy]);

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
        onClick: () => setOpen((v) => !v),
        "aria-expanded": open,
      })}

      {open && (
        <div
          ref={popRef}
          role="alertdialog"
          aria-labelledby={`${id}-title`}
          style={{ zIndex: "var(--z-dropdown)" }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.target as HTMLElement).tagName !== "BUTTON") {
              e.preventDefault();
              void handleConfirm();
            }
          }}
          className={`overlay-surface animate-overlay-in absolute top-full mt-1.5 w-64 p-3 text-left ${
            align === "right" ? "right-0" : "left-0"
          }`}
        >
          <div className="flex items-start gap-2">
            <AlertTriangle
              className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn"
              aria-hidden="true"
            />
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
              variant="danger"
              loading={busy}
              autoFocus
              onClick={() => void handleConfirm()}
            >
              {confirmLabel}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
