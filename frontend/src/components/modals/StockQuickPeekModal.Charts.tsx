import { useEChart } from "../../hooks/useEChart";
import { getDynamicChartPalette } from "../../lib/chartTokens";
import { buildChartTooltip } from "../../lib/echartsRegistry";
import { CANONICAL_1M_HHMM, computeIntradayAxisMeta, normalizeIntraday1mBars } from "../../lib/intradayChart";
import type { KlineBar } from "../../types/market";

export function MiniIntradayChart({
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

export function MiniDailyCandleChart({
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
