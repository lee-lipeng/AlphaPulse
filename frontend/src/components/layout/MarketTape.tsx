/**
 * 顶栏全局核心指数实时磁带（MarketTape）：
 * - 与市场全景共享 ["core-indices"] 查询缓存与全局单一 WebSocket 连接；
 * - 接入 TickCell 报价闪烁，跨页面常驻盘面涨跌脉搏。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { SlidersHorizontal } from "lucide-react";
import { preferSocketQuote, useMarketSocket } from "../../hooks/useMarketSocket";
import { api } from "../../lib/api";
import { formatPct, formatPrice, trendClass } from "../../lib/format";
import type { QuoteSnapshot } from "../../types/market";
import { TickCell } from "../ui/TickCell";

export const TAPE_SYMBOLS = ["000001.SH", "399006.SZ", "000852.SH", "399001.SZ"] as const;

const TAPE_CANDIDATES: Array<{ symbol: string; short: string; label: string }> = [
  { symbol: "000001.SH", short: "上证", label: "上证指数" },
  { symbol: "399006.SZ", short: "创业", label: "创业板指" },
  { symbol: "000852.SH", short: "中证1000", label: "中证1000" },
  { symbol: "399001.SZ", short: "深成", label: "深证成指" },
  { symbol: "000300.SH", short: "沪深300", label: "沪深300" },
  { symbol: "000688.SH", short: "科创50", label: "科创50" },
  { symbol: "000905.SH", short: "中证500", label: "中证500" },
  { symbol: "899050.BJ", short: "北证50", label: "北证50" },
];

const TAPE_SHORT_NAMES: Record<string, string> = Object.fromEntries(
  TAPE_CANDIDATES.map((c) => [c.symbol, c.short])
);

const TAPE_STORAGE_KEY = "alphapulse.market_tape.symbols.v1";

function loadCustomTapeSymbols(): string[] {
  try {
    const raw = window.localStorage.getItem(TAPE_STORAGE_KEY);
    if (!raw) return [...TAPE_SYMBOLS];
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed) && parsed.length > 0) {
      const valid = parsed.filter(
        (s): s is string => typeof s === "string" && s in TAPE_SHORT_NAMES
      );
      if (valid.length > 0) return valid.slice(0, 4);
    }
  } catch {
    // ignore storage failure
  }
  return [...TAPE_SYMBOLS];
}

export function MarketTape({ placement = "top" }: { placement?: "top" | "bottom" }) {
  const navigate = useNavigate();
  const [customSyms, setCustomSyms] = useState<string[]>(loadCustomTapeSymbols);
  const [pickerOpen, setPickerOpen] = useState(false);
  const pickerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    try {
      window.localStorage.setItem(TAPE_STORAGE_KEY, JSON.stringify(customSyms));
    } catch {
      // ignore
    }
  }, [customSyms]);

  useEffect(() => {
    if (!pickerOpen) return;
    const onDown = (e: MouseEvent) => {
      if (pickerRef.current && !pickerRef.current.contains(e.target as Node)) {
        setPickerOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPickerOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [pickerOpen]);

  const wsSubSyms = useMemo(
    () => Array.from(new Set([...customSyms, "000001.SH", "000852.SH"])),
    [customSyms]
  );
  const ws = useMarketSocket(wsSubSyms);

  const { data: indicesRes } = useQuery({
    queryKey: ["core-indices"],
    queryFn: ({ signal }) => api.getCoreIndices({ signal }),
    staleTime: 30_000,
    // WebSocket 在线推流时无需额外 HTTP 轮询，仅在断开且开盘时兜底拉取
    refetchInterval: (query) => ws.connected && !ws.warning ? false : query.state.data?.is_live ? 25_000 : 60_000,
  });

  // 共享全市场涨跌宽度缓存（用于宽屏顶栏展示涨/跌家数脉搏）
  const { data: breadthRes } = useQuery({
    queryKey: ["breadth-distribution", true],
    queryFn: ({ signal }) => api.getBreadthDistribution(false, { signal }, true),
    staleTime: 60_000,
  });

  const liveTape = useMemo(() => {
    const baseItems = indicesRes?.items || [];
    return customSyms
      .map((sym) => {
        const base = baseItems.find((s) => s.symbol === sym);
        return preferSocketQuote(ws.quotes[sym], base) ?? null;
      })
      .filter((x): x is QuoteSnapshot => x !== null);
  }, [indicesRes?.items, ws.quotes, customSyms]);

  const scissorDiff = useMemo(() => {
    const baseItems = indicesRes?.items || [];
    const sh = preferSocketQuote(
      ws.quotes["000001.SH"],
      baseItems.find((s) => s.symbol === "000001.SH")
    );
    const csi1000 = preferSocketQuote(
      ws.quotes["000852.SH"],
      baseItems.find((s) => s.symbol === "000852.SH")
    );
    if (!sh || !csi1000) return null;
    return Number((csi1000.pct_chg - sh.pct_chg).toFixed(2));
  }, [indicesRes?.items, ws.quotes]);

  const toggleTapeSym = (sym: string) => {
    setCustomSyms((prev) => {
      if (prev.includes(sym)) {
        if (prev.length <= 1) return prev;
        return prev.filter((s) => s !== sym);
      }
      if (prev.length >= 4) {
        return [...prev.slice(0, 3), sym];
      }
      return [...prev, sym];
    });
  };

  const isBottom = placement === "bottom";

  return (
    <div
      ref={pickerRef}
      className={
        isBottom
          ? "relative flex min-w-0 flex-1 items-center justify-start gap-2"
          : "relative hidden min-w-0 flex-1 items-center justify-start gap-1 px-1 lg:flex 2xl:justify-center 2xl:gap-1.5"
      }
    >
      {liveTape.map((idx, idxPos) => {
        const cls = trendClass(idx.pct_chg);
        const shortName = TAPE_SHORT_NAMES[idx.symbol] || idx.name;
        const visibilityCls = isBottom
          ? idxPos === 0
            ? "flex"
            : idxPos === 1
              ? "flex"
              : idxPos === 2
                ? "hidden md:flex"
                : "hidden lg:flex"
          : idxPos === 0
            ? "flex"
            : idxPos === 1
              ? "hidden xl:flex"
              : idxPos === 2
                ? "hidden min-[1380px]:flex"
                : "hidden min-[1680px]:flex";
        return (
          <button
            key={idx.symbol}
            type="button"
            onClick={() => navigate(`/technical/${encodeURIComponent(idx.symbol)}`)}
            className={`${visibilityCls} shrink-0 items-baseline gap-1 rounded-xs px-1 py-0.5 text-2xs whitespace-nowrap transition-colors hover:bg-raised`}
            title={`${idx.name} (${idx.symbol}) · 点击查看 K 线`}
          >
            <span className="text-muted">{shortName}</span>
            <TickCell value={idx.price} className={`num font-medium ${cls}`}>
              {formatPrice(idx.price)}
            </TickCell>
            <span className={`num text-2xs ${cls}`}>{formatPct(idx.pct_chg)}</span>
          </button>
        );
      })}
      {scissorDiff !== null && (
        <button
          type="button"
          onClick={() => navigate("/intraday")}
          className={`num hidden shrink-0 items-center gap-1 rounded-full bg-surface/80 px-2 py-0.5 text-2xs whitespace-nowrap transition-colors hover:text-fg-strong ${
            isBottom ? "xl:inline-flex" : "min-[1520px]:inline-flex"
          }`}
          title="中证1000 相对 上证指数 实时涨跌幅差值（正值=小盘情绪占优，负值=权重护盘/小盘失血）"
        >
          <span className="text-faint">小盘差</span>
          <span className={`font-semibold ${trendClass(scissorDiff)}`}>
            {scissorDiff > 0 ? "+" : ""}
            {scissorDiff.toFixed(2)}%
          </span>
        </button>
      )}
      {breadthRes && (breadthRes.up_count > 0 || breadthRes.down_count > 0) && (
        <button
          type="button"
          onClick={() => navigate("/")}
          className={`num hidden shrink-0 items-center gap-1 rounded-full bg-surface/80 px-2 py-0.5 text-2xs whitespace-nowrap transition-colors hover:text-fg-strong ${
            isBottom ? "xl:inline-flex" : "min-[1620px]:inline-flex"
          }`}
          title={`全市场涨跌家数：涨 ${breadthRes.up_count} / 跌 ${breadthRes.down_count}`}
        >
          <span className="up">↑{breadthRes.up_count}</span>
          <span className="text-faint">/</span>
          <span className="down">↓{breadthRes.down_count}</span>
        </button>
      )}
      <button
        type="button"
        onClick={() => setPickerOpen((v) => !v)}
        className={`hidden shrink-0 rounded p-1 text-faint transition-colors hover:bg-raised hover:text-fg-strong sm:inline-flex ${
          pickerOpen ? "text-accent" : ""
        }`}
        title="自定义常驻指数磁带（最多选 4 个）"
        aria-label="自定义顶栏指数磁带"
      >
        <SlidersHorizontal className="h-3 w-3" />
      </button>

      {pickerOpen && (
        <div
          style={{ zIndex: "var(--z-dropdown)" }}
          className={`overlay-surface animate-overlay-in absolute w-60 p-2.5 text-xs ${
            isBottom ? "bottom-8 left-0" : "top-9 left-1/2 -translate-x-1/2"
          }`}
        >
          <div className="mb-1.5 flex items-center justify-between">
            <span className="font-semibold text-fg-strong">自定义顶栏指数 (最多4个)</span>
            <button
              type="button"
              onClick={() => setCustomSyms([...TAPE_SYMBOLS])}
              className="text-2xs text-accent hover:underline"
            >
              恢复默认
            </button>
          </div>
          <div className="grid grid-cols-2 gap-1">
            {TAPE_CANDIDATES.map((c) => {
              const active = customSyms.includes(c.symbol);
              return (
                <button
                  key={c.symbol}
                  type="button"
                  onClick={() => toggleTapeSym(c.symbol)}
                  className={`flex items-center justify-between rounded-xs border px-2 py-1 text-left text-2xs transition-colors ${
                    active
                      ? "border-accent bg-accent-deep/50 font-medium text-accent-strong"
                      : "border-line bg-canvas text-muted hover:text-fg-strong"
                  }`}
                >
                  <span>{c.short}</span>
                  <span className="num text-2xs opacity-75">{c.symbol.slice(0, 6)}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
