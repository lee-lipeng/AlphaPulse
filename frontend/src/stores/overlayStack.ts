/**
 * 全局浮层栈与焦点陷阱管理：
 * - 所有模态框、Popover、命令面板按打开顺序入栈，按下 Escape 仅关闭栈顶浮层；
 * - 模态浮层支持 Tab 焦点循环陷阱（useFocusTrap）并在关闭时将焦点归还触发元素。
 */

import { useCallback, useEffect, type RefObject } from "react";

interface StackEntry {
  id: string;
  onClose: () => void;
}

const stack: StackEntry[] = [];
let listenerBound = false;

/** 判断是否存在任意已激活的全局模态/浮层（供局部快捷键判定避免抢占） */
export function hasActiveOverlay(): boolean {
  return stack.length > 0;
}

/** 判断指定 id 是否位于当前浮层栈顶 */
export function isTopOverlay(id: string): boolean {
  return stack.length > 0 && stack[stack.length - 1]?.id === id;
}

function ensureGlobalEscListener() {
  if (listenerBound || typeof window === "undefined") return;
  listenerBound = true;
  window.addEventListener(
    "keydown",
    (e) => {
      if (e.key !== "Escape" || stack.length === 0) return;
      const top = stack[stack.length - 1];
      if (!top) return;
      e.preventDefault();
      e.stopPropagation();
      top.onClose();
    },
    true
  );
}

/** 将当前激活的浮层注册到 Esc 栈顶 */
export function useOverlayDismiss(id: string, active: boolean, onClose: () => void) {
  useEffect(() => {
    if (!active) return;
    ensureGlobalEscListener();
    const entry: StackEntry = { id, onClose };
    const existingIdx = stack.findIndex((x) => x.id === id);
    if (existingIdx >= 0) stack.splice(existingIdx, 1);
    stack.push(entry);

    return () => {
      const idx = stack.findIndex((x) => x === entry);
      if (idx >= 0) stack.splice(idx, 1);
    };
  }, [id, active, onClose]);
}

/** 顶底栏菜单只在栈顶时响应外部点击，按 Esc 关闭后把焦点交还给开关。 */
export function usePopoverDismiss(
  id: string,
  active: boolean,
  container: RefObject<HTMLElement | null>,
  onClose: () => void
) {
  const dismiss = useCallback(() => {
    onClose();
    container.current?.querySelector<HTMLButtonElement>("button[aria-expanded]")?.focus({ preventScroll: true });
  }, [container, onClose]);
  useOverlayDismiss(id, active, dismiss);

  useEffect(() => {
    if (!active) return;
    const root = container.current;
    if (!root) return;
    const onOutside = (event: Event) => {
      if (isTopOverlay(id) && !root.contains(event.target as Node)) onClose();
    };
    // 切到窄屏时底部行情栏会隐藏，隐藏的弹层不能继续拦截快捷键。
    const observer = new ResizeObserver(() => {
      if (!root.getClientRects().length) onClose();
    });
    observer.observe(root);
    window.addEventListener("pointerdown", onOutside);
    window.addEventListener("focusin", onOutside);
    return () => {
      observer.disconnect();
      window.removeEventListener("pointerdown", onOutside);
      window.removeEventListener("focusin", onOutside);
    };
  }, [active, container, id, onClose]);
}

const FOCUSABLE_SELECTOR =
  'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])';

/** 模态浮层焦点陷阱与关闭焦点归还 */
export function useFocusTrap(containerRef: RefObject<HTMLElement | null>, active: boolean) {
  useEffect(() => {
    if (!active) return;
    const previousFocused = document.activeElement as HTMLElement | null;
    const container = containerRef.current;

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Tab" || !container) return;
      const nodes = Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
        (el) => el.offsetParent !== null
      );
      if (nodes.length === 0) return;
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (e.shiftKey) {
        if (document.activeElement === first || !container.contains(document.activeElement)) {
          e.preventDefault();
          last.focus();
        }
      } else if (document.activeElement === last || !container.contains(document.activeElement)) {
        e.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      if (previousFocused && typeof previousFocused.focus === "function") {
        window.requestAnimationFrame(() => {
          if (document.contains(previousFocused)) previousFocused.focus();
        });
      }
    };
  }, [containerRef, active]);
}
