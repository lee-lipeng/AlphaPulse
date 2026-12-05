/**
 * 全局空格键 / 悬停速览浮窗（StockQuickPeekModal · UX-02）：
 * - 在任意榜单按 Space 或点击 Eye 图标秒开：1m 分时均价缩略图 + 近 60 日 K 线缩略图 + 核心概念 + 买卖一档 + 一键加自选/进入完整K线；
 * - 支持 ↑ / ↓ 在当前榜单无缝上下切票看图，按 Esc 或 Space 关闭，零打断盯盘节奏。
 */

import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Compass, ExternalLink, Loader2, Star, X } from "lucide-react";
import { useEChart } from "../../hooks/useEChart";
import { api } from "../../lib/api";
import { getDynamicChartPalette } from "../../lib/chartTokens";
import { buildChartTooltip } from "../../lib/echartsRegistry";
import {
  boardLabel,
  formatAmount,
  formatPct,
  formatPrice,
  priceDigitsOf,
  trendClass,
} from "../../lib/format";
import { isTopOverlay, useOverlayDismiss } from "../../stores/overlayStack";
import { useQuickPeek } from "../../stores/quickPeek";
import { toast } from "../../stores/toast";
import type { KlineBar } from "../../types/market";
import { Button } from "../ui/Button";
import { Kbd } from "../ui/Tooltip";

function MiniIntradayChart({
  bars,
  vwap,
  prevClose,
  upLimit,
  downLimit,
  precision,
}: {
  bars: KlineBar[];
  vwap?: Array<number | null>;
  prevClose?: number;
  upLimit?: number;
  downLimit?: number;
  precision: number;
}) {
  const domRef = useEChart(
    (t) => {
      if (bars.length === 0) return null;
      const p = getDynamicChartPalette(t);
      const times = bars.map((b) => (b.time.length > 10 ? b.time.slice(11, 16) : b.time));
      const closes = bars.map((b) => b.close);
      const vwapPts = (vwap || []).slice(0, bars.length).map((v, idx) => {
        const refPx = closes[idx] || 0;
        if (v == null || v <= 0) return null;
        if (refPx > 0 && (v < refPx * 0.5 || v > refPx * 1.5)) return null;
        return v;
      });

      // A股标准对称分时坐标轴：以昨收为中轴对称展开，涨停贴顶、跌停贴底
      const refPrev = prevClose && prevClose > 0 ? prevClose : bars[0]?.open || closes[0] || 0;
      let yMin: number | undefined;
      let yMax: number | undefined;
      if (refPrev > 0) {
        let maxDev = 0;
        for (let i = 0; i < bars.length; i++) {
          const b = bars[i];
          maxDev = Math.max(
            maxDev,
            Math.abs(b.high - refPrev),
            Math.abs(b.low - refPrev),
            Math.abs(b.close - refPrev)
          );
          const vw = vwapPts[i];
          if (vw != null) maxDev = Math.max(maxDev, Math.abs(vw - refPrev));
        }
        const hasLimits = Boolean(
          upLimit && downLimit && upLimit > refPrev && downLimit < refPrev
        );
        const limitHalf = hasLimits
          ? Math.max(upLimit! - refPrev, refPrev - downLimit!)
          : Number.POSITIVE_INFINITY;
        const minHalf = refPrev * 0.01;
        const half =
          hasLimits && maxDev >= limitHalf * 0.92
            ? limitHalf
            : Math.min(Math.max(maxDev, minHalf), limitHalf);
        yMax = Number((refPrev + half).toFixed(precision + 2));
        yMin = Number(Math.max(0.01, refPrev - half).toFixed(precision + 2));
      }

      const maxPct =
        refPrev > 0 && yMax !== undefined ? ((yMax - refPrev) / refPrev) * 100 : 0;

      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({ trigger: "axis" }),
        grid: { left: 46, right: 44, top: 10, bottom: 20 },
        xAxis: {
          type: "category",
          data: times,
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: {
            color: t.faint,
            fontSize: 9,
            interval: Math.max(1, Math.floor(times.length / 4)),
          },
        },
        yAxis: [
          {
            type: "value",
            scale: true,
            min: yMin,
            max: yMax,
            splitNumber: 4,
            axisLabel: {
              color: (val: number) =>
                refPrev > 0 && val > refPrev + 1e-4
                  ? t.up
                  : refPrev > 0 && val < refPrev - 1e-4
                    ? t.down
                    : t.muted,
              fontSize: 9,
              fontFamily: t.fontMono,
              formatter: (v: number) => v.toFixed(precision),
            },
            splitLine: { lineStyle: { color: p.gridLine } },
          },
          {
            type: "value",
            min: -maxPct,
            max: maxPct,
            splitNumber: 4,
            axisLabel: {
              color: (val: number) =>
                val > 0.01 ? t.up : val < -0.01 ? t.down : t.muted,
              fontSize: 9,
              fontFamily: t.fontMono,
              formatter: (v: number) => `${v > 0.01 ? "+" : ""}${v.toFixed(2)}%`,
            },
            splitLine: { show: false },
          },
        ],
        series: [
          ...(vwapPts.some((v) => v != null)
            ? [
                {
                  name: "均价",
                  type: "line",
                  symbol: "none",
                  lineStyle: { color: p.vwap, width: 1.3 },
                  data: vwapPts,
                },
              ]
            : []),
          {
            name: "分时",
            type: "line",
            symbol: "none",
            lineStyle: { color: p.intradayPrice, width: 1.6 },
            areaStyle: { color: p.intradayAreaTop },
            data: closes,
            markLine:
              refPrev > 0
                ? {
                    silent: true,
                    symbol: "none",
                    lineStyle: { color: t.lineStrong, type: "dashed", width: 1 },
                    label: { show: false },
                    data: [{ yAxis: refPrev }],
                  }
                : undefined,
          },
        ],
      };
    },
    [bars, vwap, prevClose, upLimit, downLimit, precision]
  );

  return <div ref={domRef} className="h-[180px] w-full" />;
}

function MiniDailyCandleChart({
  bars,
  ma5,
  ma20,
  precision,
}: {
  bars: KlineBar[];
  ma5?: Array<number | null>;
  ma20?: Array<number | null>;
  precision: number;
}) {
  const domRef = useEChart(
    (t) => {
      if (bars.length === 0) return null;
      const p = getDynamicChartPalette(t);
      const slice = bars.slice(-60);
      const offset = Math.max(0, bars.length - 60);
      const dates = slice.map((b) => b.time.slice(5));
      const ohlc = slice.map((b) => [b.open, b.close, b.low, b.high]);
      const m5 = (ma5 || []).slice(offset);
      const m20 = (ma20 || []).slice(offset);
      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({ trigger: "axis" }),
        grid: { left: 46, right: 8, top: 10, bottom: 20 },
        xAxis: {
          type: "category",
          data: dates,
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: {
            color: t.faint,
            fontSize: 9,
            interval: Math.max(1, Math.floor(dates.length / 4)),
          },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: {
            color: t.faint,
            fontSize: 9,
            fontFamily: t.fontMono,
            formatter: (v: number) => v.toFixed(precision),
          },
          splitLine: { lineStyle: { color: p.gridLine } },
        },
        series: [
          {
            name: "日K",
            type: "candlestick",
            data: ohlc,
            itemStyle: {
              color: t.up,
              color0: t.down,
              borderColor: t.up,
              borderColor0: t.down,
            },
          },
          {
            name: "MA5",
            type: "line",
            symbol: "none",
            lineStyle: { color: p.ma5, width: 1 },
            data: m5,
          },
          {
            name: "MA20",
            type: "line",
            symbol: "none",
            lineStyle: { color: p.ma20, width: 1 },
            data: m20,
          },
        ],
      };
    },
    [bars, ma5, ma20, precision]
  );

  return <div ref={domRef} className="h-[180px] w-full" />;
}

export function StockQuickPeekModal() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { open, symbol, name, list, closePeek, step } = useQuickPeek();
  const [addingWatch, setAddingWatch] = useState(false);

  const dayQuery = useQuery({
    queryKey: ["quick-peek-day", symbol],
    queryFn: ({ signal }) => api.getKline(symbol, "qfq", 90, false, "day", { signal }),
    enabled: open && Boolean(symbol),
    staleTime: 30_000,
  });

  const minQuery = useQuery({
    queryKey: ["quick-peek-1m", symbol],
    queryFn: ({ signal }) => api.getKline(symbol, "qfq", 240, false, "1m", { signal }),
    enabled: open && Boolean(symbol),
    staleTime: 15_000,
  });

  useOverlayDismiss("stock-quick-peek", open, closePeek);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      // 若 CommandPalette 等上层浮层已压在栈顶，则让渡键盘事件避免冲突
      if (!isTopOverlay("stock-quick-peek")) return;
      if (e.key === " ") {
        e.preventDefault();
        e.stopPropagation();
        closePeek();
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        e.stopPropagation();
        step(1);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        e.stopPropagation();
        step(-1);
      } else if (e.key === "Enter") {
        e.preventDefault();
        e.stopPropagation();
        closePeek();
        navigate(`/technical/${encodeURIComponent(symbol)}`);
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [open, symbol, closePeek, step, navigate]);

  const idxInList = useMemo(
    () => list.findIndex((x) => x.symbol.toUpperCase() === symbol.toUpperCase()),
    [list, symbol]
  );

  if (!open || !symbol) return null;

  const dayData = dayQuery.data;
  const minData = minQuery.data;
  const q = dayData?.quote || minData?.quote;
  const displayName = dayData?.name || name || symbol;
  const digits = priceDigitsOf(symbol, dayData?.board);
  const pctCls = trendClass(q?.pct_chg);
  const concepts = dayData?.concepts || [];
  const bid1 = q?.bids?.[0];
  const ask1 = q?.asks?.[0];

  const handleAddWatchlist = async () => {
    setAddingWatch(true);
    try {
      await api.addWatchlist({
        symbol,
        name: displayName,
        group_name: "核心观察",
      });
      await queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      toast.ok(`已将 ${displayName} (${symbol}) 加入自选`);
    } catch (err) {
      toast.error((err as Error).message || "加入自选失败");
    } finally {
      setAddingWatch(false);
    }
  };

  return (
    <div
      style={{ zIndex: "var(--z-modal)" }}
      className="fixed inset-0 flex items-center justify-center bg-canvas/70 p-4 backdrop-blur-[2px]"
      onClick={closePeek}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`${displayName} 速览浮窗`}
        onClick={(e) => e.stopPropagation()}
        className="overlay-surface w-full max-w-[820px] overflow-hidden"
      >
        {/* 顶部证券头 + 切票操作 */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-panel px-4 py-2.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="text-md font-semibold text-fg-strong">{displayName}</span>
            <span className="num text-xs text-muted">{symbol}</span>
            {dayData?.board && <span className="tag">{boardLabel(dayData.board)}</span>}
            {q && (
              <>
                <span className={`num text-lg font-semibold ${pctCls}`}>
                  {formatPrice(q.price, digits)}
                </span>
                <span className={`num text-sm font-medium ${pctCls}`}>
                  {formatPct(q.pct_chg)}
                </span>
                <span className="num text-xs text-muted">额 {formatAmount(q.amount)}</span>
                {q.turnover_rate != null && q.turnover_rate > 0 && (
                  <span className="num text-xs text-muted">换 {q.turnover_rate.toFixed(2)}%</span>
                )}
              </>
            )}
          </div>

          <div className="flex items-center gap-1.5">
            {list.length > 1 && (
              <div className="mr-1 inline-flex items-center gap-1 text-2xs text-faint">
                <button
                  type="button"
                  onClick={() => step(-1)}
                  className="btn btn-sm px-1.5"
                  title="上一只 (↑)"
                >
                  <ArrowUp className="h-3 w-3" />
                </button>
                <span className="num">
                  {idxInList >= 0 ? idxInList + 1 : 1}/{list.length}
                </span>
                <button
                  type="button"
                  onClick={() => step(1)}
                  className="btn btn-sm px-1.5"
                  title="下一只 (↓)"
                >
                  <ArrowDown className="h-3 w-3" />
                </button>
              </div>
            )}
            <button
              type="button"
              onClick={closePeek}
              className="rounded p-1 text-muted hover:bg-raised hover:text-fg-strong"
              aria-label="关闭速览"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* 概念标签 + 买卖一档微观条 */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas/50 px-4 py-1.5 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            {dayData?.industry && <span className="tag">{dayData.industry}</span>}
            {concepts.map((c) => (
              <span key={c} className="tag border-accent/50 text-accent">
                {c}
              </span>
            ))}
            {dayData?.chip_summary && (
              <span className="num text-2xs text-muted">
                获利盘{" "}
                <strong className="text-fg-strong">
                  {dayData.chip_summary.profit_ratio.toFixed(1)}%
                </strong>{" "}
                · 均成本 {formatPrice(dayData.chip_summary.avg_cost, digits)}
              </span>
            )}
          </div>

          <div className="num flex items-center gap-3 text-2xs">
            {bid1 && (
              <span className="text-muted">
                买一{" "}
                <strong className="up">{formatPrice(bid1.price, digits)}</strong> ({bid1.volume_lots}手)
              </span>
            )}
            {ask1 && (
              <span className="text-muted">
                卖一{" "}
                <strong className="down">{formatPrice(ask1.price, digits)}</strong> ({ask1.volume_lots}手)
              </span>
            )}
          </div>
        </div>

        {/* 双图并排：左 1m 分时均价 / 右近 60 日 K 线 */}
        <div className="grid grid-cols-1 gap-px bg-line md:grid-cols-2">
          <div className="bg-panel p-2.5">
            <div className="mb-1 flex items-center justify-between px-1 text-2xs">
              <span className="font-medium text-fg-strong">当日分时 + VWAP 均价线</span>
              {minQuery.isFetching && <Loader2 className="h-3 w-3 animate-spin text-accent" />}
            </div>
            {minData && minData.bars.length > 0 ? (
              <MiniIntradayChart
                bars={minData.bars}
                vwap={minData.indicators.vwap}
                prevClose={q?.prev_close || minData.quote?.prev_close}
                upLimit={dayData?.up_limit || minData.up_limit}
                downLimit={dayData?.down_limit || minData.down_limit}
                precision={digits}
              />
            ) : (
              <div className="flex h-[180px] items-center justify-center text-xs text-faint">
                {minQuery.isLoading ? "加载分时…" : "暂无分时数据"}
              </div>
            )}
          </div>

          <div className="bg-panel p-2.5">
            <div className="mb-1 flex items-center justify-between px-1 text-2xs">
              <span className="font-medium text-fg-strong">近 60 日 K 线（MA5 / MA20）</span>
              {dayQuery.isFetching && <Loader2 className="h-3 w-3 animate-spin text-accent" />}
            </div>
            {dayData && dayData.bars.length > 0 ? (
              <MiniDailyCandleChart
                bars={dayData.bars}
                ma5={dayData.indicators.ma5}
                ma20={dayData.indicators.ma20}
                precision={digits}
              />
            ) : (
              <div className="flex h-[180px] items-center justify-center text-xs text-faint">
                {dayQuery.isLoading ? "加载日 K…" : "暂无日 K 数据"}
              </div>
            )}
          </div>
        </div>

        {/* 底部操作与快捷键提示 */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-panel px-4 py-2">
          <div className="flex items-center gap-2 text-2xs text-faint">
            <span>
              <Kbd>↑</Kbd> <Kbd>↓</Kbd> 切票
            </span>
            <span>
              <Kbd>Enter</Kbd> 进入完整K线
            </span>
            <span>
              <Kbd>Space</Kbd> / <Kbd>Esc</Kbd> 关闭
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            <Button size="sm" loading={addingWatch} onClick={() => void handleAddWatchlist()}>
              <Star className="h-3 w-3 text-accent" />
              +自选
            </Button>
            <Button
              size="sm"
              onClick={() => {
                closePeek();
                navigate(`/trend?symbol=${encodeURIComponent(symbol)}`);
              }}
            >
              <Compass className="h-3 w-3 text-accent" />
              左右侧
            </Button>
            <Button
              size="sm"
              variant="primary"
              onClick={() => {
                closePeek();
                navigate(`/technical/${encodeURIComponent(symbol)}`);
              }}
            >
              <ExternalLink className="h-3 w-3" />
              完整 K 线分析
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
