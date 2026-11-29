/**
 * 可点击表格行键盘导航原语（v3.0 联动全局空格键速览浮窗）：
 * - 为 <tr> 提供 tabIndex=0，支持 ↑/↓ 在当前 tbody 内上下移动焦点、Enter 激活跳转；
 * - 若当前行内包含证券代码（data-quick-symbol / data-peek-symbol），按 Space 立即弹出分时+日K速览浮窗并支持 ↑/↓ 连续切票。
 */

import type { KeyboardEvent } from "react";
import { useQuickPeek, type PeekItem } from "../../stores/quickPeek";

export function interactiveRowProps(onActivate: () => void, peekSymbol?: string) {
  return {
    tabIndex: 0,
    ...(peekSymbol ? { "data-peek-symbol": peekSymbol } : {}),
    onClick: onActivate,
    onKeyDown: (e: KeyboardEvent<HTMLTableRowElement>) => {
      if (e.target !== e.currentTarget) return;
      if (e.key === "Enter") {
        e.preventDefault();
        onActivate();
      } else if (e.key === " ") {
        e.preventDefault();
        const current = e.currentTarget;
        const sym =
          peekSymbol ||
          current.dataset.peekSymbol ||
          current.querySelector<HTMLElement>("[data-quick-symbol]")?.dataset.quickSymbol ||
          "";
        if (sym) {
          const tbody = current.parentElement;
          const list: PeekItem[] = [];
          if (tbody) {
            const rows = Array.from(tbody.querySelectorAll<HTMLTableRowElement>("tr[tabindex]"));
            for (const row of rows) {
              const s =
                row.dataset.peekSymbol ||
                row.querySelector<HTMLElement>("[data-quick-symbol]")?.dataset.quickSymbol ||
                "";
              if (s) list.push({ symbol: s });
            }
          }
          useQuickPeek.getState().openPeek(sym, "", list.length > 0 ? list : [{ symbol: sym }]);
        } else {
          onActivate();
        }
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const current = e.currentTarget;
        const tbody = current.parentElement;
        if (!tbody) return;
        const rows = Array.from(tbody.querySelectorAll<HTMLTableRowElement>("tr[tabindex]"));
        const idx = rows.indexOf(current);
        if (idx < 0) return;
        const nextIdx =
          e.key === "ArrowDown"
            ? Math.min(rows.length - 1, idx + 1)
            : Math.max(0, idx - 1);
        rows[nextIdx]?.focus();
      }
    },
  };
}
