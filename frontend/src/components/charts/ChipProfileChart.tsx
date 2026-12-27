/**
 * 右侧筹码分布火焰图 (CYQ) + 量价分布分布图 (VPVR: POC / VAH / VAL) 双模工作台：
 * - CYQ 模式：80 档筹码衰减模型（获利盘红橙焰色 vs 套牢盘冷青色 + 平均成本与 90% 成本区）；
 * - VPVR 模式：基于当前周期真实 K 线 OHLCV 实时统计 60 档量价分布，自动标注 POC（最大成交密集价）
 *   与 70% 价值区上下轨 VAH / VAL，支持任意非分时周期（日K/周K/60m/30m/15m）无缝切换。
 */

import { useMemo, useState } from "react";
import { useEChart } from "../../hooks/useEChart";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import { formatPrice } from "../../lib/format";
import type { ChipSummary, KlineBar } from "../../types/market";

interface Props {
  chip: ChipSummary | null | undefined;
  bars?: KlineBar[];
  precision?: number;
  height?: number;
}

interface VpvrProfile {
  prices: number[];
  upVols: number[];
  downVols: number[];
  totalVols: number[];
  pocPrice: number;
  pocIdx: number;
  vahPrice: number;
  vahIdx: number;
  valPrice: number;
  valIdx: number;
  currPrice: number;
  currIdx: number;
}

function computeVpvr(bars: KlineBar[], binsCount = 56): VpvrProfile | null {
  const sample = bars.slice(-140).filter((b) => b.high > 0 && b.low > 0 && b.volume > 0);
  if (sample.length < 5) return null;

  let minP = Infinity;
  let maxP = -Infinity;
  for (const b of sample) {
    if (b.low < minP) minP = b.low;
    if (b.high > maxP) maxP = b.high;
  }
  if (!Number.isFinite(minP) || !Number.isFinite(maxP) || maxP <= minP) return null;

  const step = (maxP - minP) / binsCount;
  const prices = Array.from({ length: binsCount }, (_, i) => minP + (i + 0.5) * step);
  const upVols = new Array<number>(binsCount).fill(0);
  const downVols = new Array<number>(binsCount).fill(0);

  for (const b of sample) {
    const loIdx = Math.max(0, Math.min(binsCount - 1, Math.floor((b.low - minP) / step)));
    const hiIdx = Math.max(0, Math.min(binsCount - 1, Math.floor((b.high - minP) / step)));
    const span = Math.max(1, hiIdx - loIdx + 1);
    const share = b.volume / span;
    const isUp = b.close >= b.open;
    for (let k = loIdx; k <= hiIdx; k++) {
      if (isUp) upVols[k] += share;
      else downVols[k] += share;
    }
  }

  const totalVols = prices.map((_, i) => upVols[i] + downVols[i]);
  const grandTotal = totalVols.reduce((acc, v) => acc + v, 0);
  if (grandTotal <= 0) return null;

  let pocIdx = 0;
  for (let i = 1; i < binsCount; i++) {
    if (totalVols[i] > totalVols[pocIdx]) pocIdx = i;
  }

  // 从 POC 向两侧贪心扩展覆盖 70% 总成交量，确立标准 VAH / VAL 价值区
  let accVol = totalVols[pocIdx];
  let left = pocIdx;
  let right = pocIdx;
  const targetVol = grandTotal * 0.7;
  while (accVol < targetVol && (left > 0 || right < binsCount - 1)) {
    const leftVol = left > 0 ? totalVols[left - 1] : -1;
    const rightVol = right < binsCount - 1 ? totalVols[right + 1] : -1;
    if (rightVol >= leftVol && right < binsCount - 1) {
      right += 1;
      accVol += totalVols[right];
    } else if (left > 0) {
      left -= 1;
      accVol += totalVols[left];
    } else {
      break;
    }
  }

  const currPrice = sample[sample.length - 1].close;
  const currIdx = Math.max(0, Math.min(binsCount - 1, Math.floor((currPrice - minP) / step)));

  return {
    prices,
    upVols,
    downVols,
    totalVols,
    pocPrice: prices[pocIdx],
    pocIdx,
    vahPrice: prices[right],
    vahIdx: right,
    valPrice: prices[left],
    valIdx: left,
    currPrice,
    currIdx,
  };
}

export function ChipProfileChart({ chip, bars = [], precision = 2, height = 380 }: Props) {
  const hasCyq = Boolean(chip && chip.bins_price?.length && chip.bins_prob?.length);
  const vpvr = useMemo(() => computeVpvr(bars), [bars]);
  const [preferredMode, setPreferredMode] = useState<"cyq" | "vpvr">("cyq");
  const mode: "cyq" | "vpvr" = preferredMode === "cyq" && !hasCyq && vpvr ? "vpvr" : preferredMode;

  const domRef = useEChart(
    (t) => {
      const p = getDynamicChartPalette(t);

      if (mode === "vpvr") {
        if (!vpvr) return null;
        const labels = vpvr.prices.map((px) => px.toFixed(precision));
        const markData: Array<Record<string, unknown>> = [
          {
            yAxis: vpvr.pocIdx,
            name: "POC",
            lineStyle: { color: t.accent, width: 1.8, type: "solid" },
            label: {
              show: true,
              position: "insideEndTop",
              formatter: `POC ${formatPrice(vpvr.pocPrice, precision)}`,
              color: t.accent,
              backgroundColor: t.panel,
              padding: [1, 3],
              borderRadius: 2,
              fontSize: 9,
              fontFamily: t.fontMono,
            },
          },
          {
            yAxis: vpvr.vahIdx,
            name: "VAH",
            lineStyle: { color: t.lineStrong, width: 1, type: "dashed" },
            label: {
              show: true,
              position: "insideStartTop",
              formatter: `VAH ${formatPrice(vpvr.vahPrice, precision)}`,
              color: t.muted,
              fontSize: 9,
              fontFamily: t.fontMono,
            },
          },
          {
            yAxis: vpvr.valIdx,
            name: "VAL",
            lineStyle: { color: t.lineStrong, width: 1, type: "dashed" },
            label: {
              show: true,
              position: "insideStartBottom",
              formatter: `VAL ${formatPrice(vpvr.valPrice, precision)}`,
              color: t.muted,
              fontSize: 9,
              fontFamily: t.fontMono,
            },
          },
          {
            yAxis: vpvr.currIdx,
            name: "现价",
            lineStyle: { color: t.fgStrong, width: 1, type: "dotted" },
            label: { show: false },
          },
        ];

        return {
          backgroundColor: "transparent",
          animation: false,
          tooltip: buildChartTooltip({
            trigger: "axis",
            axisPointer: { type: "line" },
            formatter: (params: unknown) => {
              const list = params as Array<{ dataIndex: number }>;
              if (!list?.length) return "";
              const idx = list[0].dataIndex;
              const px = vpvr.prices[idx];
              const tot = vpvr.totalVols[idx];
              const buyPct = tot > 0 ? (vpvr.upVols[idx] / tot) * 100 : 50;
              return `价位 ${formatPrice(px, precision)}<br/>阳量占比 <b>${buyPct.toFixed(0)}%</b> · 阴量 <b>${(100 - buyPct).toFixed(0)}%</b>`;
            },
          }),
          grid: { left: 46, right: 8, top: 12, bottom: 16 },
          xAxis: { type: "value", show: false },
          yAxis: {
            type: "category",
            data: labels,
            axisLine: { lineStyle: { color: t.line } },
            axisTick: { show: false },
            axisLabel: {
              color: t.faint,
              fontSize: 10,
              fontFamily: t.fontMono,
              interval: Math.max(1, Math.floor(labels.length / 7)),
            },
          },
          series: [
            {
              name: "阳量",
              type: "bar",
              stack: "vpvr",
              barCategoryGap: "12%",
              data: vpvr.upVols.map((v, i) => ({
                value: v,
                itemStyle: {
                  color: i === vpvr.pocIdx ? t.accent : p.upBarSoft,
                  opacity: i >= vpvr.valIdx && i <= vpvr.vahIdx ? 0.92 : 0.42,
                },
              })),
            },
            {
              name: "阴量",
              type: "bar",
              stack: "vpvr",
              barCategoryGap: "12%",
              data: vpvr.downVols.map((v, i) => ({
                value: v,
                itemStyle: {
                  color: i === vpvr.pocIdx ? t.accent : p.seriesSecondary,
                  opacity: i >= vpvr.valIdx && i <= vpvr.vahIdx ? 0.72 : 0.3,
                  borderRadius: [0, 2, 2, 0],
                },
              })),
              markLine: {
                silent: true,
                symbol: "none",
                data: markData,
              },
            },
          ],
        };
      }

      const binsPrice = chip?.bins_price || [];
      const binsProb = chip?.bins_prob || [];
      const binsProfit = chip?.bins_profit || [];
      if (!chip || binsPrice.length === 0 || binsProb.length === 0) return null;

      const labels = binsPrice.map((px) => px.toFixed(precision));
      const currPx = chip.current_price ?? chip.avg_cost;
      const nearestIdx = (target: number) => {
        let best = 0;
        let bestDist = Infinity;
        for (let i = 0; i < binsPrice.length; i++) {
          const d = Math.abs(binsPrice[i] - target);
          if (d < bestDist) {
            bestDist = d;
            best = i;
          }
        }
        return best;
      };

      const avgIdx = nearestIdx(chip.avg_cost);
      const currIdx = nearestIdx(currPx);
      const markData: Array<Record<string, unknown>> = [
        {
          yAxis: avgIdx,
          name: "均成本",
          lineStyle: { color: t.accent, width: 1.5, type: "solid" },
          label: {
            show: true,
            position: "insideEndTop",
            formatter: `均 ${formatPrice(chip.avg_cost, precision)}`,
            color: t.accent,
            fontSize: 10,
            fontFamily: t.fontMono,
          },
        },
        {
          yAxis: currIdx,
          name: "现价",
          lineStyle: { color: t.fgStrong, width: 1, type: "dashed" },
          label: {
            show: true,
            position: "insideStartBottom",
            formatter: `现 ${formatPrice(currPx, precision)}`,
            color: t.fgStrong,
            fontSize: 10,
            fontFamily: t.fontMono,
          },
        },
      ];

      if (chip.cost_range_90 && chip.cost_range_90.length === 2) {
        markData.push(
          {
            yAxis: nearestIdx(chip.cost_range_90[0]),
            lineStyle: { color: t.lineStrong, width: 1, type: "dotted" },
            label: { show: false },
          },
          {
            yAxis: nearestIdx(chip.cost_range_90[1]),
            lineStyle: { color: t.lineStrong, width: 1, type: "dotted" },
            label: { show: false },
          }
        );
      }

      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          axisPointer: { type: "line" },
          formatter: (params: unknown) => {
            const list = params as Array<{ dataIndex: number; value: number }>;
            if (!list?.length) return "";
            const idx = list[0].dataIndex;
            const px = binsPrice[idx];
            const prob = binsProb[idx];
            const isProfit = binsProfit[idx];
            return `价位 ${formatPrice(px, precision)}<br/>筹码密度 <b>${prob.toFixed(2)}%</b>（${
              isProfit ? "获利盘" : "上方套牢盘"
            }）`;
          },
        }),
        grid: { left: 46, right: 8, top: 12, bottom: 16 },
        xAxis: { type: "value", show: false },
        yAxis: {
          type: "category",
          data: labels,
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: {
            color: t.faint,
            fontSize: 10,
            fontFamily: t.fontMono,
            interval: Math.max(1, Math.floor(labels.length / 7)),
          },
        },
        series: [
          {
            type: "bar",
            barCategoryGap: "12%",
            data: binsProb.map((v, i) => ({
              value: v,
              itemStyle: {
                color: binsProfit[i] ? p.upBarSoft : p.seriesSecondary,
                opacity: binsProfit[i] ? 0.9 : 0.55,
                borderRadius: [0, 2, 2, 0],
              },
            })),
            markLine: {
              silent: true,
              symbol: "none",
              data: markData,
            },
          },
        ],
      };
    },
    [chip, vpvr, mode, precision]
  );

  if (!hasCyq && !vpvr) {
    return (
      <div className="flex h-48 items-center justify-center px-3 text-center text-xs text-faint">
        当前周期暂无筹码 / 量价分布数据
      </div>
    );
  }

  const vpvrPosLabel = vpvr
    ? vpvr.currPrice > vpvr.vahPrice
      ? "突破 VAH"
      : vpvr.currPrice < vpvr.valPrice
        ? "跌破 VAL"
        : "价值区内"
    : "—";

  return (
    <div className="flex flex-col">
      {hasCyq && vpvr && (
        <div className="flex items-center justify-center gap-1 border-b border-line bg-canvas/50 px-2 py-1 text-2xs">
          <button
            type="button"
            onClick={() => setPreferredMode("cyq")}
            className={`rounded-xs px-2 py-0.5 transition-colors ${
              mode === "cyq"
                ? "bg-accent/15 font-medium text-accent"
                : "text-muted hover:text-fg-strong"
            }`}
          >
            CYQ 筹码
          </button>
          <button
            type="button"
            onClick={() => setPreferredMode("vpvr")}
            className={`rounded-xs px-2 py-0.5 transition-colors ${
              mode === "vpvr"
                ? "bg-accent/15 font-medium text-accent"
                : "text-muted hover:text-fg-strong"
            }`}
          >
            VPVR 量价
          </button>
        </div>
      )}
      <div ref={domRef} style={{ height }} className="w-full" />
      {mode === "vpvr" && vpvr ? (
        <div className="grid grid-cols-2 gap-x-2 gap-y-1 border-t border-line bg-canvas/40 px-2.5 py-2 text-2xs">
          <div className="flex items-center justify-between gap-1 whitespace-nowrap">
            <span className="text-faint">POC</span>
            <span className="num font-semibold text-accent">
              {formatPrice(vpvr.pocPrice, precision)}
            </span>
          </div>
          <div className="flex items-center justify-between gap-1 whitespace-nowrap">
            <span className="text-faint">状态</span>
            <span className="truncate font-medium text-fg-strong">{vpvrPosLabel}</span>
          </div>
          <div className="flex items-center justify-between gap-1 whitespace-nowrap">
            <span className="text-faint">VAH</span>
            <span className="num font-medium text-fg">{formatPrice(vpvr.vahPrice, precision)}</span>
          </div>
          <div className="flex items-center justify-between gap-1 whitespace-nowrap">
            <span className="text-faint">VAL</span>
            <span className="num font-medium text-fg">{formatPrice(vpvr.valPrice, precision)}</span>
          </div>
        </div>
      ) : (
        chip && (
          <div className="grid grid-cols-2 gap-x-2 gap-y-1 border-t border-line bg-canvas/40 px-2.5 py-2 text-2xs">
            <div className="flex items-center justify-between gap-1 whitespace-nowrap">
              <span className="text-faint">获利盘</span>
              <span
                className={`num font-semibold ${
                  chip.profit_ratio >= 70
                    ? "up"
                    : chip.profit_ratio <= 25
                      ? "down"
                      : "text-fg-strong"
                }`}
              >
                {chip.profit_ratio.toFixed(1)}%
              </span>
            </div>
            <div className="flex items-center justify-between gap-1 whitespace-nowrap">
              <span className="text-faint">90%集中</span>
              <span className="num font-medium text-fg">{chip.concentration_90.toFixed(1)}%</span>
            </div>
            <div className="flex items-center justify-between gap-1 whitespace-nowrap">
              <span className="text-faint">均成本</span>
              <span className="num font-medium text-accent">
                {formatPrice(chip.avg_cost, precision)}
              </span>
            </div>
            <div className="flex items-center justify-between gap-1 whitespace-nowrap">
              <span className="text-faint">主筹峰</span>
              <span className="num font-medium text-fg">
                {formatPrice(chip.peak_price, precision)}
              </span>
            </div>
          </div>
        )
      )}
    </div>
  );
}
