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
  CANONICAL_1M_HHMM,
  computeIntradayAxisMeta,
  normalizeIntraday1mBars,
} from "../../lib/intradayChart";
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
      const normalized = normalizeIntraday1mBars(bars, vwap, prevClose);
      if (normalized.bars.length === 0) return null;

      const p = getDynamicChartPalette(t);
      const totalSlots = CANONICAL_1M_HHMM.length;
      const closes: Array<number | null> = Array.from({ length: totalSlots }, (_, i) =>
        i < normalized.bars.length ? normalized.bars[i].close : null
      );
      const vwapPts: Array<number | null> = Array.from({ length: totalSlots }, (_, i) =>
        i < normalized.cleanVwap.length ? normalized.cleanVwap[i] : null
      );

      // A股标准对称分时坐标轴：严格按 241 槽位对齐，以昨收为中轴展开，左右轴同源步长绝不错行
      const axisMeta = computeIntradayAxisMeta({
        bars: normalized.bars,
        cleanVwap: normalized.cleanVwap,
        prevClose,
        upLimit,
        downLimit,
        marginRatio: 0,
      });
      const refPrev = axisMeta?.refPrev ?? 0;
      const isSinglePoint = normalized.bars.length === 1;

      let yMin: number | undefined;
      let yMax: number | undefined;
      let yInterval: number | undefined;
      if (axisMeta) {
        const rawStep = Math.max(1e-6, (axisMeta.upper - axisMeta.lower) / 4);
        const step = Number(rawStep.toFixed(precision + 4));
        const symmetric = Math.abs(axisMeta.prevLinePct - 50) < 0.05;
        if (symmetric) {
          yMin = Number((refPrev - step * 2).toFixed(precision + 4));
          yMax = Number((refPrev + step * 2).toFixed(precision + 4));
        } else {
          yMin = Number(axisMeta.lower.toFixed(precision + 4));
          yMax = Number((yMin + step * 4).toFixed(precision + 4));
        }
        yInterval = step;
      }

      const formatPctTick = (val: number) => {
        if (refPrev <= 0) return "";
        const pct = ((val - refPrev) / refPrev) * 100;
        if (Math.abs(pct) < 0.005) return "0.00%";
        return `${pct > 0 ? "+" : ""}${pct.toFixed(2)}%`;
      };

      const hasVwap = vwapPts.some((v) => v != null);

      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = Array.isArray(params) ? params : [params];
            const first = list[0] as
              | { dataIndex?: number; axisValueLabel?: string }
              | undefined;
            const idx = first?.dataIndex ?? -1;
            if (idx < 0 || idx >= normalized.bars.length) return "";
            const px = closes[idx];
            if (px == null) return "";
            const vw = vwapPts[idx];
            const pct = refPrev > 0 ? ((px - refPrev) / refPrev) * 100 : 0;
            const pctStr = `${pct > 0 ? "+" : ""}${pct.toFixed(2)}%`;
            const pctColor = pct > 0.005 ? t.up : pct < -0.005 ? t.down : t.muted;
            const hhmm = CANONICAL_1M_HHMM[idx] || first?.axisValueLabel || "";
            const lines = [
              `<div style="font-size:11px;color:${t.muted};margin-bottom:2px">${hhmm}</div>`,
              `<div>分时 <strong style="color:${pctColor}">${px.toFixed(precision)}</strong> <span style="color:${pctColor}">(${pctStr})</span></div>`,
            ];
            if (vw != null) {
              lines.push(
                `<div>均价 <strong style="color:${p.vwap}">${vw.toFixed(precision)}</strong></div>`
              );
            }
            return lines.join("");
          },
        }),
        grid: { left: 48, right: 48, top: 10, bottom: 20 },
        xAxis: {
          type: "category",
          boundaryGap: false,
          data: CANONICAL_1M_HHMM as unknown as string[],
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: {
            color: t.faint,
            fontSize: 9,
            interval: 0,
            showMinLabel: true,
            showMaxLabel: true,
            formatter: (_val: string, idx: number) => {
              if (idx === 0) return "09:30";
              if (idx === 60) return "10:30";
              if (idx === 120) return "11:30";
              if (idx === 180) return "14:00";
              if (idx === 240) return "15:00";
              return "";
            },
          },
        },
        yAxis: [
          {
            type: "value",
            scale: true,
            min: yMin,
            max: yMax,
            interval: yInterval,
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
            position: "right",
            scale: true,
            min: yMin,
            max: yMax,
            interval: yInterval,
            axisLabel: {
              color: (val: number) =>
                refPrev > 0 && val > refPrev + 1e-4
                  ? t.up
                  : refPrev > 0 && val < refPrev - 1e-4
                    ? t.down
                    : t.muted,
              fontSize: 9,
              fontFamily: t.fontMono,
              formatter: formatPctTick,
            },
            splitLine: { show: false },
          },
        ],
        series: [
          ...(hasVwap
            ? [
                {
                  name: "均价",
                  type: "line",
                  yAxisIndex: 0,
                  showSymbol: isSinglePoint,
                  symbol: isSinglePoint ? "circle" : "none",
                  symbolSize: 4,
                  connectNulls: false,
                  lineStyle: { color: p.vwap, width: 1.3 },
                  itemStyle: { color: p.vwap },
                  data: vwapPts,
                },
              ]
            : []),
          {
            name: "分时",
            type: "line",
            yAxisIndex: 0,
            showSymbol: isSinglePoint,
            symbol: isSinglePoint ? "circle" : "none",
            symbolSize: 5,
            connectNulls: false,
            lineStyle: { color: p.intradayPrice, width: 1.6 },
            itemStyle: { color: p.intradayPrice },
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
          {
            name: "_pct_axis_anchor",
            type: "line",
            yAxisIndex: 1,
            silent: true,
            showSymbol: false,
            tooltip: { show: false },
            lineStyle: { opacity: 0 },
            data: [],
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
                prevClose={
                  q?.prev_close ||
                  minData.quote?.prev_close ||
                  minData.prev_close ||
                  dayData?.prev_close ||
                  undefined
                }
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
