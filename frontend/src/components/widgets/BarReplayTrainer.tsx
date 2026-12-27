/**
 * K 线 Bar Replay 盲测盘感训练器（BarReplayTrainer）：
 * - 基于当前标的真实历史 K 线随机切分盲测起点（默认隐藏真实日期防止后视镜作弊）；
 * - 支持 Space / → 逐根推进未来 K 线、自动播放、半仓/满仓买入与卖出，严格执行 A 股 T+1 与真实税费；
 * - 实时在图表上标注 B/S 买卖点并统计策略收益 vs 同期买入持有超额、最大回撤与胜率。
 */

import { estimateSimulatedFee } from "../../lib/simulatedFees";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  createChart,
  type IChartApi,
  type ISeriesApi,
  type SeriesMarker,
  type Time,
} from "lightweight-charts";
import {
  Eye,
  EyeOff,
  FastForward,
  Pause,
  Play,
  RotateCcw,
  Shuffle,
  X,
} from "lucide-react";
import { getChartTokens, getDynamicChartPalette } from "../../lib/chartTokens";
import { buildLwChartOptions } from "../../lib/lwChartOptions";
import { formatPct, formatPrice, trendClass } from "../../lib/format";
import { getThemeSignature, useSettings } from "../../stores/settings";
import { toast } from "../../stores/toast";
import type { KlineBar } from "../../types/market";
import { Button } from "../ui/primitives";

interface ReplayTrade {
  barIdx: number;
  time: string;
  side: "buy" | "sell";
  price: number;
  shares: number;
  pnlPct?: number;
}

interface Props {
  symbol: string;
  name?: string;
  bars: KlineBar[];
  precision?: number;
  onClose: () => void;
}

const BASE_INIT_CASH = 100_000;
const WARMUP_BARS = 35;

/** 针对高价股（如茅台等单手超 10 万标的）按首根价动态抬升训练初始本金，保证半仓至少可买 2~3 手。 */
function calcTrainingCapital(refPrice: number | undefined): number {
  if (!refPrice || !Number.isFinite(refPrice) || refPrice <= 0) return BASE_INIT_CASH;
  const minForFiveLots = refPrice * 100 * 5;
  if (minForFiveLots <= BASE_INIT_CASH) return BASE_INIT_CASH;
  return Math.ceil(minForFiveLots / 100_000) * 100_000;
}

export function BarReplayTrainer({ symbol, name, bars, precision = 2, onClose }: Props) {
  const themeKey = useSettings(getThemeSignature);
  const [previewTick, setPreviewTick] = useState(0);

  useEffect(() => {
    const onTheme = () => setPreviewTick((v) => v + 1);
    window.addEventListener("alphapulse:theme-change", onTheme);
    return () => window.removeEventListener("alphapulse:theme-change", onTheme);
  }, []);

  const safeBars = useMemo(() => {
    const seenDates = new Set<string>();
    const out: KlineBar[] = [];
    const sorted = [...bars]
      .filter((b) => b.open > 0 && b.high > 0 && b.low > 0 && b.close > 0)
      .sort((a, b) => a.time.localeCompare(b.time));
    for (const b of sorted) {
      if (!seenDates.has(b.time)) {
        seenDates.add(b.time);
        out.push(b);
      }
    }
    return out;
  }, [bars]);
  const canTrain = safeBars.length >= WARMUP_BARS + 20;
  const safeBarsRef = useRef(safeBars);
  safeBarsRef.current = safeBars;

  const pickRandomStart = useCallback(() => {
    const list = safeBarsRef.current;
    if (list.length < WARMUP_BARS + 20) return WARMUP_BARS;
    const minIdx = WARMUP_BARS;
    const maxIdx = Math.max(minIdx, list.length - 25);
    return minIdx + Math.floor(Math.random() * (maxIdx - minIdx + 1));
  }, []);

  const [startIdx, setStartIdx] = useState<number>(() => pickRandomStart());
  const [cursorIdx, setCursorIdx] = useState<number>(() => startIdx);
  const [blindMode, setBlindMode] = useState(true);
  const [autoPlay, setAutoPlay] = useState(false);
  const [playSpeed, setPlaySpeed] = useState<"1x" | "2x" | "4x">("2x");
  const [showTradesLog, setShowTradesLog] = useState(false);

  const [initCash, setInitCash] = useState<number>(() =>
    calcTrainingCapital(safeBars[startIdx]?.close)
  );
  // 虚拟训练账户状态（严格 T+1：lockedShares 需推进到下一根 K 线才能卖出）
  const [cash, setCash] = useState<number>(() => calcTrainingCapital(safeBars[startIdx]?.close));
  const [shares, setShares] = useState(0);
  const [lockedShares, setLockedShares] = useState(0);
  const [avgCost, setAvgCost] = useState(0);
  const [peakEquity, setPeakEquity] = useState<number>(() =>
    calcTrainingCapital(safeBars[startIdx]?.close)
  );
  const [maxDdPct, setMaxDdPct] = useState(0);
  const [trades, setTrades] = useState<ReplayTrade[]>([]);

  const chartWrapRef = useRef<HTMLDivElement | null>(null);
  const chartApiRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const ma5Ref = useRef<ISeriesApi<"Line"> | null>(null);
  const ma20Ref = useRef<ISeriesApi<"Line"> | null>(null);

  const resetSession = useCallback((newStart: number) => {
    const cap = calcTrainingCapital(safeBarsRef.current[newStart]?.close);
    setAutoPlay(false);
    setStartIdx(newStart);
    setCursorIdx(newStart);
    setInitCash(cap);
    setCash(cap);
    setShares(0);
    setLockedShares(0);
    setAvgCost(0);
    setPeakEquity(cap);
    setMaxDdPct(0);
    setTrades([]);
  }, []);

  const initializedRef = useRef(canTrain);
  const prevSymbolRef = useRef(symbol);

  // 仅在切换标的或首次从不可训练变为可训练时初始化/重置，避免 15s 行情轮询清空进行中的训练
  useEffect(() => {
    const symbolChanged = prevSymbolRef.current !== symbol;
    const becameTrainable = canTrain && !initializedRef.current;
    prevSymbolRef.current = symbol;
    if (!canTrain) {
      initializedRef.current = false;
      return;
    }
    if (symbolChanged || becameTrainable) {
      initializedRef.current = true;
      resetSession(pickRandomStart());
    }
  }, [symbol, canTrain, pickRandomStart, resetSession]);

  const currentBar = safeBars[cursorIdx];
  const startBar = safeBars[startIdx];
  const isFinished = cursorIdx >= safeBars.length - 1;
  const sellableShares = Math.max(0, shares - lockedShares);

  const equity = currentBar ? cash + shares * currentBar.close : initCash;
  const strategyRetPct = ((equity / Math.max(initCash, 1)) - 1) * 100;
  const buyHoldRetPct =
    currentBar && startBar && startBar.close > 0
      ? ((currentBar.close / startBar.close) - 1) * 100
      : 0;
  const closedSells = trades.filter((t) => t.side === "sell" && t.pnlPct != null);
  const winRatePct =
    closedSells.length > 0
      ? (closedSells.filter((t) => (t.pnlPct ?? 0) > 0).length / closedSells.length) * 100
      : null;

  const stepForward = useCallback(() => {
    if (cursorIdx >= safeBars.length - 1) {
      setAutoPlay(false);
      return;
    }
    const next = cursorIdx + 1;
    setCursorIdx(next);
    setLockedShares(0); // 新交易日解除昨日买入 T+1 冻结
    const nb = safeBars[next];
    if (nb) {
      const curEq = cash + shares * nb.close;
      const nextPk = Math.max(peakEquity, curEq);
      const dd = (curEq / Math.max(nextPk, 1) - 1) * 100;
      if (nextPk !== peakEquity) setPeakEquity(nextPk);
      setMaxDdPct((oldDd) => Math.min(oldDd, dd));
    }
  }, [cursorIdx, safeBars, cash, shares, peakEquity]);

  useEffect(() => {
    if (!autoPlay) return;
    const delayMs = playSpeed === "1x" ? 850 : playSpeed === "4x" ? 220 : 480;
    const timer = window.setInterval(stepForward, delayMs);
    return () => window.clearInterval(timer);
  }, [autoPlay, playSpeed, stepForward]);

  const handleBuy = useCallback(
    (fraction: number) => {
      if (!currentBar) return;
      const budget = cash * fraction;
      const px = currentBar.close;
      const lots = Math.floor(budget / (px * 100 * 1.0005));
      if (lots < 1) {
        toast.info("训练账户可用资金不足买入 1 手（100 股）");
        return;
      }
      const qty = lots * 100;
      const amt = qty * px;
      const fee = estimateSimulatedFee(amt, "buy");
      if (cash < amt + fee) return;
      const newShares = shares + qty;
      const newCost = (avgCost * shares + amt + fee) / newShares;
      setCash((c) => c - amt - fee);
      setShares(newShares);
      setLockedShares((lk) => lk + qty);
      setAvgCost(newCost);
      setTrades((prev) => [
        ...prev,
        { barIdx: cursorIdx, time: currentBar.time, side: "buy", price: px, shares: qty },
      ]);
    },
    [avgCost, cash, currentBar, cursorIdx, shares]
  );

  const handleSell = useCallback(
    (fraction: number) => {
      if (!currentBar) return;
      if (sellableShares < 100) {
        toast.info(
          shares > 0
            ? "当前持仓为当日新买（A股 T+1 冻结），请推进至下一交易日后再卖出"
            : "当前无可用持仓可卖"
        );
        return;
      }
      const rawLots = Math.max(1, Math.floor((sellableShares * fraction) / 100));
      const qty = Math.min(sellableShares, rawLots * 100);
      const px = currentBar.close;
      const amt = qty * px;
      const fee = estimateSimulatedFee(amt, "sell");
      const pnlPct = avgCost > 0 ? (((amt - fee) / qty / avgCost) - 1) * 100 : 0;
      const rem = shares - qty;
      setCash((c) => c + amt - fee);
      setShares(rem);
      if (rem === 0) setAvgCost(0);
      setTrades((prev) => [
        ...prev,
        {
          barIdx: cursorIdx,
          time: currentBar.time,
          side: "sell",
          price: px,
          shares: qty,
          pnlPct: Number(pnlPct.toFixed(2)),
        },
      ]);
    },
    [avgCost, currentBar, cursorIdx, sellableShares, shares]
  );

  // 键盘快捷键：Space/→ 推进下一根，B 半仓买，S 全部清仓（存在顶层模态浮层时自动暂停避免误触发）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (document.querySelector('[role="dialog"][aria-modal="true"], [role="alertdialog"]')) return;
      if (e.code === "Space" || e.code === "ArrowRight") {
        e.preventDefault();
        stepForward();
      } else if (e.key.toLowerCase() === "b" && !isFinished) {
        e.preventDefault();
        handleBuy(0.5);
      } else if (e.key.toLowerCase() === "s" && sellableShares >= 100) {
        e.preventDefault();
        handleSell(1.0);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [stepForward, handleBuy, handleSell, isFinished, sellableShares]);

  // 初始化 Lightweight Charts 训练画布
  useEffect(() => {
    const el = chartWrapRef.current;
    if (!el || !canTrain) return;
    const tokens = getChartTokens();
    const palette = getDynamicChartPalette(tokens);

    const chart = createChart(el, {
      ...buildLwChartOptions(el.clientWidth, 300, false),
      timeScale: {
        borderColor: tokens.line,
        timeVisible: false,
        tickMarkFormatter: (t: Time) => (blindMode ? `#${String(t)}` : String(t).slice(5)),
      },
    });
    const candle = chart.addCandlestickSeries({
      upColor: tokens.up,
      downColor: tokens.down,
      borderUpColor: tokens.up,
      borderDownColor: tokens.down,
      wickUpColor: tokens.up,
      wickDownColor: tokens.down,
      priceFormat: { type: "price", precision, minMove: Math.pow(10, -precision) },
    });
    const ma5 = chart.addLineSeries({
      color: palette.ma5,
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
    });
    const ma20 = chart.addLineSeries({
      color: palette.ma20,
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    chartApiRef.current = chart;
    candleRef.current = candle;
    ma5Ref.current = ma5;
    ma20Ref.current = ma20;

    const ro = new ResizeObserver(() => {
      if (chartWrapRef.current) {
        chart.applyOptions({ width: chartWrapRef.current.clientWidth });
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
      chartApiRef.current = null;
      candleRef.current = null;
      ma5Ref.current = null;
      ma20Ref.current = null;
    };
  }, [canTrain, themeKey, previewTick, precision, blindMode]);

  // 随着 cursorIdx 推进增量更新可见 K 线、均线与 B/S 买卖标记
  useEffect(() => {
    if (!candleRef.current || !ma5Ref.current || !ma20Ref.current || !canTrain) return;
    const visible = safeBars.slice(Math.max(0, startIdx - WARMUP_BARS), cursorIdx + 1);
    const offset = Math.max(0, startIdx - WARMUP_BARS);

    const hasDuplicateDays = new Set(visible.map((b) => b.time.slice(0, 10))).size < visible.length;
    const toKey = (idx: number, b: KlineBar): Time =>
      blindMode || hasDuplicateDays
        ? ((idx + 1) as unknown as Time)
        : (b.time.slice(0, 10) as Time);

    candleRef.current.setData(
      visible.map((b, i) => ({
        time: toKey(offset + i, b),
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      }))
    );

    const calcMa = (periodN: number) =>
      visible.map((b, i) => {
        if (i + 1 < periodN) return { time: toKey(offset + i, b) };
        let sum = 0;
        for (let k = i - periodN + 1; k <= i; k++) sum += visible[k].close;
        return { time: toKey(offset + i, b), value: Number((sum / periodN).toFixed(precision)) };
      });

    ma5Ref.current.setData(calcMa(5));
    ma20Ref.current.setData(calcMa(20));

    const tokensNow = getChartTokens();
    const markers: SeriesMarker<Time>[] = trades
      .filter((tr) => tr.barIdx >= offset && tr.barIdx <= cursorIdx)
      .map((tr) => ({
        time: toKey(tr.barIdx, safeBars[tr.barIdx]),
        position: (tr.side === "buy" ? "belowBar" : "aboveBar") as SeriesMarker<Time>["position"],
        color: tr.side === "buy" ? tokensNow.up : tokensNow.down,
        shape: (tr.side === "buy" ? "arrowUp" : "arrowDown") as SeriesMarker<Time>["shape"],
        text: tr.side === "buy" ? "B" : tr.pnlPct != null ? `S(${tr.pnlPct >= 0 ? "+" : ""}${tr.pnlPct}%)` : "S",
      }))
      .sort((a, b) =>
        typeof a.time === "number" && typeof b.time === "number"
          ? a.time - b.time
          : String(a.time).localeCompare(String(b.time))
      );
    candleRef.current.setMarkers(markers);
    chartApiRef.current?.timeScale().scrollToRealTime();
  }, [canTrain, safeBars, startIdx, cursorIdx, blindMode, trades, precision, themeKey, previewTick]);

  if (!canTrain) {
    return (
      <div className="panel p-3 text-xs text-muted">
        当前周期 K 线样本不足（至少需要 {WARMUP_BARS + 20} 根），请切换至「日K」后开启 Bar Replay 盲测训练。
      </div>
    );
  }

  return (
    <section className="panel border-l-2 border-l-accent">
      <div className="panel-head flex-wrap gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="panel-title text-accent">
            Bar Replay K 线盲测复盘训练器 · {blindMode && !isFinished ? "盲测标的（日期已隐藏）" : `${name || symbol} (${symbol})`}
          </span>
          <span className="num text-2xs text-faint">
            本金 ¥{initCash.toLocaleString("zh-CN")} · 进度 {cursorIdx - startIdx + 1} /{" "}
            {safeBars.length - startIdx} 根
            {(!blindMode || isFinished) && currentBar ? ` · 当前 ${currentBar.time.slice(0, 10)}` : ""}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" onClick={() => setBlindMode((v) => !v)}>
            {blindMode ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />}
            {blindMode ? "揭晓日期" : "隐藏盲测"}
          </Button>
          <Button size="sm" onClick={() => resetSession(pickRandomStart())}>
            <Shuffle className="h-3 w-3" />
            随机新切点
          </Button>
          <Button size="sm" onClick={() => resetSession(startIdx)}>
            <RotateCcw className="h-3 w-3" />
            重来本局
          </Button>
          <Button size="sm" onClick={onClose}>
            <X className="h-3 w-3" />
            退出训练
          </Button>
        </div>
      </div>

      <div className="space-y-3 p-3 text-xs">
        {/* 实时战绩 KPI 条 */}
        <div className="grid grid-cols-2 gap-2 md:grid-cols-6">
          <div className="rounded-sm border border-line bg-canvas p-2">
            <div className="text-2xs text-faint">当前模拟价 / 均成本</div>
            <div className="num mt-0.5 font-semibold text-fg-strong">
              {currentBar ? formatPrice(currentBar.close, precision) : "—"}
            </div>
            <div className="num text-2xs text-faint">
              持仓 {shares}股{lockedShares > 0 ? ` (T+1锁${lockedShares})` : ""}
            </div>
          </div>
          <div className="rounded-sm border border-line bg-canvas p-2">
            <div className="text-2xs text-faint">训练账户总权益</div>
            <div className="num mt-0.5 font-semibold text-fg-strong">
              ¥{Math.round(equity).toLocaleString("zh-CN")}
            </div>
            <div className="num text-2xs text-faint">可用现金 ¥{Math.round(cash).toLocaleString("zh-CN")}</div>
          </div>
          <div className="rounded-sm border border-line bg-canvas p-2">
            <div className="text-2xs text-faint">你的操盘收益</div>
            <div className={`num mt-0.5 text-sm font-semibold ${trendClass(strategyRetPct)}`}>
              {formatPct(strategyRetPct)}
            </div>
            <div className={`num text-2xs ${trendClass(strategyRetPct - buyHoldRetPct)}`}>
              超额 {formatPct(strategyRetPct - buyHoldRetPct)}
            </div>
          </div>
          <div className="rounded-sm border border-line bg-canvas p-2">
            <div className="text-2xs text-faint">同期买入持有基准</div>
            <div className={`num mt-0.5 text-sm font-semibold ${trendClass(buyHoldRetPct)}`}>
              {formatPct(buyHoldRetPct)}
            </div>
            <div className="text-2xs text-faint">衡量择时真实贡献</div>
          </div>
          <div className="rounded-sm border border-line bg-canvas p-2">
            <div className="text-2xs text-faint">最大动态回撤</div>
            <div className="num mt-0.5 font-semibold text-danger">{maxDdPct.toFixed(2)}%</div>
            <div className="text-2xs text-faint">峰值 ¥{Math.round(peakEquity).toLocaleString("zh-CN")}</div>
          </div>
          <div className="rounded-sm border border-line bg-canvas p-2">
            <div className="text-2xs text-faint">平仓胜率 / 交易</div>
            <div className="num mt-0.5 font-semibold text-accent">
              {winRatePct != null ? `${winRatePct.toFixed(0)}%` : "—"}
            </div>
            <div className="num text-2xs text-faint">
              共 {trades.length} 次下单（{closedSells.length} 次平仓）
            </div>
          </div>
        </div>

        {/* 回放图表画布 */}
        <div ref={chartWrapRef} className="w-full rounded-sm border border-line bg-canvas" />

        {/* 操盘与单步控制栏 */}
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-sm border border-line bg-canvas px-3 py-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <Button size="sm" variant="primary" disabled={isFinished} onClick={stepForward}>
              <FastForward className="h-3.5 w-3.5" />
              下一根 K 线 (Space / →)
            </Button>
            <Button
              size="sm"
              disabled={isFinished}
              onClick={() => setAutoPlay((v) => !v)}
            >
              {autoPlay ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
              {autoPlay ? "暂停" : "自动推进"}
            </Button>
            <div className="inline-flex overflow-hidden rounded-sm border border-line bg-surface text-2xs">
              {(["1x", "2x", "4x"] as const).map((sp) => (
                <button
                  key={sp}
                  type="button"
                  onClick={() => setPlaySpeed(sp)}
                  className={`px-2 py-1 transition-colors ${
                    playSpeed === sp
                      ? "bg-accent/15 font-semibold text-accent"
                      : "text-muted hover:text-fg-strong"
                  }`}
                >
                  {sp}
                </button>
              ))}
            </div>
            {trades.length > 0 && (
              <Button size="sm" onClick={() => setShowTradesLog((v) => !v)}>
                {showTradesLog ? "收起明细" : `成交明细 (${trades.length})`}
              </Button>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Button size="sm" onClick={() => handleBuy(0.5)} disabled={isFinished}>
              买入 50% (B)
            </Button>
            <Button size="sm" variant="primary" onClick={() => handleBuy(1.0)} disabled={isFinished}>
              满仓买入
            </Button>
            <Button size="sm" onClick={() => handleSell(0.5)} disabled={sellableShares < 100}>
              卖出 50%
            </Button>
            <Button size="sm" variant="danger" onClick={() => handleSell(1.0)} disabled={sellableShares < 100}>
              全部清仓 (S)
            </Button>
          </div>
        </div>

        {showTradesLog && trades.length > 0 && (
          <div className="max-h-40 overflow-y-auto rounded-sm border border-line">
            <table className="dt w-full text-2xs">
              <thead>
                <tr>
                  <th>序号</th>
                  <th>时点</th>
                  <th>方向</th>
                  <th className="text-right">成交价</th>
                  <th className="text-right">股数</th>
                  <th className="text-right">平仓盈亏</th>
                </tr>
              </thead>
              <tbody>
                {[...trades].reverse().map((tr, i) => (
                  <tr key={`${tr.barIdx}-${tr.side}-${i}`}>
                    <td className="num text-faint">#{trades.length - i}</td>
                    <td className="num text-muted">
                      {blindMode && !isFinished ? `K线 #${tr.barIdx + 1}` : tr.time.slice(0, 10)}
                    </td>
                    <td>
                      <span
                        className={`rounded px-1 py-0.5 ${
                          tr.side === "buy" ? "bg-up/15 text-up" : "bg-down/15 text-down"
                        }`}
                      >
                        {tr.side === "buy" ? "买入" : "卖出"}
                      </span>
                    </td>
                    <td className="num text-right">{formatPrice(tr.price, precision)}</td>
                    <td className="num text-right">{tr.shares}</td>
                    <td className={`num text-right font-medium ${trendClass(tr.pnlPct)}`}>
                      {tr.pnlPct != null ? formatPct(tr.pnlPct) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
