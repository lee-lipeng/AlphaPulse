/**
 * 最近访问证券与最近访问模块持久化记录（服务于 Ctrl+K 命令中心零查询秒开）。
 */

import { create } from "zustand";
import { persist } from "zustand/middleware";

export interface RecentSecurity {
  symbol: string;
  name: string;
  board?: string;
}

interface RecentsState {
  securities: RecentSecurity[];
  routes: Array<{ to: string; label: string }>;
  recordSecurity: (item: RecentSecurity) => void;
  recordRoute: (to: string, label: string) => void;
}

export const useRecents = create<RecentsState>()(
  persist(
    (set) => ({
      securities: [
        { symbol: "600519.SH", name: "贵州茅台", board: "main" },
        { symbol: "300750.SZ", name: "宁德时代", board: "chinext" },
        { symbol: "688981.SH", name: "中芯国际", board: "star" },
      ],
      routes: [],
      recordSecurity: (item) =>
        set((s) => {
          const rest = s.securities.filter((x) => x.symbol !== item.symbol);
          return { securities: [item, ...rest].slice(0, 6) };
        }),
      recordRoute: (to, label) =>
        set((s) => {
          const rest = s.routes.filter((x) => x.to !== to);
          return { routes: [{ to, label }, ...rest].slice(0, 5) };
        }),
    }),
    {
      name: "alphapulse.v1.recents",
      version: 1,
      migrate: (persistedState) => persistedState as RecentsState,
    }
  )
);
