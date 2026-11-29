/**
 * 全局「空格键 / 速览」状态管理（UX-02）：
 * - 在全站任意股票榜单中按 Space 或点击 Eye 图标即刻打开速览浮窗；
 * - 支持携带当前列表代码集合，浮窗内直接按 ↑ / ↓ 键无缝切票看图。
 */

import { create } from "zustand";

export interface PeekItem {
  symbol: string;
  name?: string;
}

interface QuickPeekState {
  open: boolean;
  symbol: string;
  name: string;
  list: PeekItem[];
  openPeek: (symbol: string, name?: string, list?: PeekItem[]) => void;
  closePeek: () => void;
  step: (delta: -1 | 1) => void;
}

export const useQuickPeek = create<QuickPeekState>((set, get) => ({
  open: false,
  symbol: "",
  name: "",
  list: [],
  openPeek: (symbol, name = "", list) => {
    const clean = symbol.trim().toUpperCase();
    if (!clean) return;
    const nextList = list && list.length > 0 ? list : [{ symbol: clean, name }];
    set({ open: true, symbol: clean, name, list: nextList });
  },
  closePeek: () => set({ open: false }),
  step: (delta) => {
    const { list, symbol } = get();
    if (list.length <= 1) return;
    const idx = list.findIndex((x) => x.symbol.toUpperCase() === symbol.toUpperCase());
    if (idx < 0) return;
    const nextIdx = (idx + delta + list.length) % list.length;
    const target = list[nextIdx];
    if (target) {
      set({ symbol: target.symbol, name: target.name || "" });
    }
  },
}));
