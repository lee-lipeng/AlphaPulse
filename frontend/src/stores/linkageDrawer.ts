/**
 * 全局「板块联动分时对比舱」抽屉状态管理：
 * - 在异动流、盘中机会、涨停天梯、个股分析或每日复盘中点击任意板块或标的即可秒开；
 * - 一屏透视同主线「前排情绪龙 / 容量中军 / 20cm 弹性套利 / 低位补涨 / 负反馈拖累锚」同步分时与防诱多诊断。
 */

import { create } from "zustand";

interface LinkageDrawerState {
  open: boolean;
  concept: string;
  symbol: string;
  tradeDate?: string;
  openLinkage: (params: { concept?: string; symbol?: string; tradeDate?: string }) => void;
  closeLinkage: () => void;
}

export const useLinkageDrawer = create<LinkageDrawerState>((set) => ({
  open: false,
  concept: "",
  symbol: "",
  tradeDate: undefined,
  openLinkage: ({ concept = "", symbol = "", tradeDate }) => {
    set({
      open: true,
      concept: concept.trim(),
      symbol: symbol.trim().toUpperCase(),
      tradeDate,
    });
  },
  closeLinkage: () => set({ open: false }),
}));
