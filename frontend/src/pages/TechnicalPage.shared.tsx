import { lazy, useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronLeft, ChevronRight, Copy } from "lucide-react";
import { type MainOverlayMode, type SubIndicatorMode } from "../components/charts/CandlestickWorkspace";
import { hasActiveOverlay } from "../stores/overlayStack";
import { toast } from "../stores/toast";
import type { IntradayTicksResponse, KlinePeriod } from "../types/market";

export function TickSourceNote({ tape }: { tape: IntradayTicksResponse }) {
  const source = tape.source === "tencent" ? "腾讯" : tape.source === "eastmoney" ? "东财" : tape.source;
  return (
    <div className="mb-1 text-2xs text-faint" title={tape.note}>
      {tape.data_status === "reported"
        ? `${source} · ${tape.trade_date} · 分笔可能合并成交`
        : `${source} · 仅供参考，未披露交易日和成交额`}
    </div>
  );
}

const BarReplayTrainer = lazy(() =>
  import("../components/widgets/BarReplayTrainer").then((m) => ({
    default: m.BarReplayTrainer,
  }))
);

/** 视口懒挂载容器：切股瞬间优先保障主图 K 线首帧，屏下重型分析卡片靠近视口或空闲 900ms 后自动装载 */
function ViewportLazyMount({
  resetKey,
  placeholder,
  children,
}: {
  resetKey: string;
  placeholder: string;
  children: React.ReactNode;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    setVisible(false);
    const el = hostRef.current;
    if (!el || typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const obs = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setVisible(true);
          obs.disconnect();
        }
      },
      { rootMargin: "200px" }
    );
    obs.observe(el);
    const idleTimer = window.setTimeout(() => {
      setVisible(true);
      obs.disconnect();
    }, 900);
    return () => {
      obs.disconnect();
      window.clearTimeout(idleTimer);
    };
  }, [resetKey]);

  return (
    <div ref={hostRef}>
      {visible ? (
        children
      ) : (
        <div className="panel px-3.5 py-4 text-center text-xs text-faint">{placeholder}</div>
      )}
    </div>
  );
}
import type { ReactNode } from "react";

function useChartControls() {
  const [period, setPeriod] = useState<KlinePeriod>("day");
  const [adjust, setAdjust] = useState<"qfq" | "hfq" | "none">("qfq");
  const [overlay, setOverlay] = useState<MainOverlayMode>("ma");
  const [subChart, setSubChart] = useState<SubIndicatorMode>("macd");
  const [subChart2, setSubChart2] = useState<SubIndicatorMode | "none">("none");
  const [showChipFlame, setShowChipFlame] = useState(true);
  const [splitView, setSplitView] = useState(false);
  const [secondaryPeriod, setSecondaryPeriod] = useState<KlinePeriod>("60m");
  const [tapeTab, setTapeTab] = useState<"orderbook" | "ticks">("orderbook");
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const [inspectorTab, setInspectorTab] = useState<"rhymes" | "ai">("rhymes");
  return {
    period, setPeriod, adjust, setAdjust, overlay, setOverlay, subChart, setSubChart,
    subChart2, setSubChart2, showChipFlame, setShowChipFlame, splitView, setSplitView,
    secondaryPeriod, setSecondaryPeriod, tapeTab, setTapeTab, inspectorOpen,
    setInspectorOpen, inspectorTab, setInspectorTab,
  };
}

/** 将多周期共振标签映射为可直接切换的 K 线周期 */
function resolveResonancePeriod(label: string): KlinePeriod | null {
  const s = label.trim().toLowerCase();
  if (s.includes("周") || s === "week" || s === "1w") return "week";
  if (s.includes("日") || s === "day" || s === "1d") return "day";
  if (s.includes("60")) return "60m";
  if (s.includes("30")) return "30m";
  if (s.includes("15")) return "15m";
  if (s.includes("5m")) return "5m";
  if (s.includes("分时") || s.includes("1m")) return "1m";
  return null;
}

/** 个股头部证券代码一键复制 + 自选/最近标的上下切票控件（支持 Alt+[ / Alt+]） */
function StockHeaderNav({
  symbol,
  displayName,
  watchlist,
  recents,
  onNavigateSymbol,
}: {
  symbol: string;
  displayName: string;
  watchlist: ReadonlyArray<{ symbol: string; name: string }>;
  recents: ReadonlyArray<{ symbol: string; name: string }>;
  onNavigateSymbol: (sym: string) => void;
}) {
  const [copied, setCopied] = useState(false);

  const cycleList = useMemo(() => {
    const upper = symbol.toUpperCase();
    const inWatch = watchlist.some((w) => w.symbol.toUpperCase() === upper);
    const source = inWatch ? watchlist : [...watchlist, ...recents];
    const seen = new Set<string>();
    const out: Array<{ symbol: string; name: string }> = [];
    for (const item of source) {
      const k = item.symbol.toUpperCase();
      if (!k || seen.has(k)) continue;
      seen.add(k);
      out.push({ symbol: k, name: item.name || k });
    }
    return out;
  }, [symbol, watchlist, recents]);

  const curIdx = cycleList.findIndex((x) => x.symbol === symbol.toUpperCase());
  const hasCycle = cycleList.length > 1 && curIdx >= 0;
  const prevItem = hasCycle ? cycleList[(curIdx - 1 + cycleList.length) % cycleList.length] : null;
  const nextItem = hasCycle ? cycleList[(curIdx + 1) % cycleList.length] : null;

  useEffect(() => {
    if (!prevItem || !nextItem) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || hasActiveOverlay()) return;
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.key === "[") {
        e.preventDefault();
        onNavigateSymbol(prevItem.symbol);
      } else if (e.key === "]") {
        e.preventDefault();
        onNavigateSymbol(nextItem.symbol);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [prevItem, nextItem, onNavigateSymbol]);

  const handleCopy = () => {
    navigator.clipboard
      ?.writeText(symbol)
      .then(() => {
        setCopied(true);
        toast.ok(`已复制证券代码 ${symbol}`, { durationMs: 1500 });
        window.setTimeout(() => setCopied(false), 1400);
      })
      .catch(() => toast.error("复制失败，请检查浏览器剪贴板权限"));
  };

  return (
    <span className="inline-flex items-center gap-1">
      {displayName !== symbol && (
        <button
          type="button"
          onClick={handleCopy}
          aria-label={`复制证券代码 ${symbol}`}
          title="点击复制证券代码"
          className="num inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-xs text-faint transition-colors hover:bg-hover hover:text-accent"
        >
          <span>{symbol}</span>
          {copied ? (
            <Check className="h-3 w-3 text-ok" />
          ) : (
            <Copy className="h-2.5 w-2.5 opacity-70" />
          )}
        </button>
      )}
      {prevItem && nextItem && (
        <span className="inline-flex items-center rounded-full border border-line bg-surface/65 p-0.5">
          <button
            type="button"
            onClick={() => onNavigateSymbol(prevItem.symbol)}
            aria-label={`上一只：${prevItem.name}`}
            title={`上一只：${prevItem.name} (${prevItem.symbol}) · Alt+[`}
            className="rounded-full p-0.5 text-muted transition-colors hover:bg-hover hover:text-fg-strong"
          >
            <ChevronLeft className="h-3 w-3" />
          </button>
          <span className="num px-1 text-2xs text-faint">
            {curIdx + 1}/{cycleList.length}
          </span>
          <button
            type="button"
            onClick={() => onNavigateSymbol(nextItem.symbol)}
            aria-label={`下一只：${nextItem.name}`}
            title={`下一只：${nextItem.name} (${nextItem.symbol}) · Alt+]`}
            className="rounded-full p-0.5 text-muted transition-colors hover:bg-hover hover:text-fg-strong"
          >
            <ChevronRight className="h-3 w-3" />
          </button>
        </span>
      )}
    </span>
  );
}

export {
  BarReplayTrainer,
  ViewportLazyMount,
  useChartControls,
  resolveResonancePeriod,
  StockHeaderNav,
  type ReactNode,
};
