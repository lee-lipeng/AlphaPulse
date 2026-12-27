import { LineStyle, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { getChartTokens, getDynamicChartPalette } from "../../lib/chartTokens";
import { formatPrice } from "../../lib/format";
import { FIB_RATIOS } from "./CandlestickWorkspace.shared";
import type { useChartModel } from "./CandlestickWorkspace.model";

export function drawPriceOverlays(
  model: ReturnType<typeof useChartModel>,
  mainChart: IChartApi,
  primaryPriceSeries: ISeriesApi<"Candlestick"> | ISeriesApi<"Area">,
  tokens: ReturnType<typeof getChartTokens>,
  palette: ReturnType<typeof getDynamicChartPalette>,
) {
  const { tradeLevels, drawings, precision, safeData: { safeBars, chartTimes } } = model;

    // v5.0 图上实盘价位叠加（成本/止损/止盈/突破预警/跌破预警）
    if (tradeLevels) {
      if (tradeLevels.avgCost != null && tradeLevels.avgCost > 0) {
        primaryPriceSeries.createPriceLine({
          price: tradeLevels.avgCost,
          color: tokens.accent,
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: `成本 ${formatPrice(tradeLevels.avgCost, precision)}`,
        });
      }
      if (tradeLevels.stopLoss != null && tradeLevels.stopLoss > 0) {
        primaryPriceSeries.createPriceLine({
          price: tradeLevels.stopLoss,
          color: tokens.down,
          lineWidth: 2,
          lineStyle: LineStyle.Solid,
          axisLabelVisible: true,
          title: `止损 ${formatPrice(tradeLevels.stopLoss, precision)}`,
        });
      }
      if (tradeLevels.targetPrice != null && tradeLevels.targetPrice > 0) {
        primaryPriceSeries.createPriceLine({
          price: tradeLevels.targetPrice,
          color: tokens.up,
          lineWidth: 2,
          lineStyle: LineStyle.Solid,
          axisLabelVisible: true,
          title: `止盈 ${formatPrice(tradeLevels.targetPrice, precision)}`,
        });
      }
      if (tradeLevels.alertAbove != null && tradeLevels.alertAbove > 0) {
        primaryPriceSeries.createPriceLine({
          price: tradeLevels.alertAbove,
          color: tokens.warn,
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: true,
          title: `预警↑ ${formatPrice(tradeLevels.alertAbove, precision)}`,
        });
      }
      if (tradeLevels.alertBelow != null && tradeLevels.alertBelow > 0) {
        primaryPriceSeries.createPriceLine({
          price: tradeLevels.alertBelow,
          color: tokens.warn,
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: true,
          title: `预警↓ ${formatPrice(tradeLevels.alertBelow, precision)}`,
        });
      }
    }

    // IND-05：在主图渲染所有持久化画线
    for (const d of drawings) {
      if (d.kind === "hline") {
        primaryPriceSeries.createPriceLine({
          price: d.p1.price,
          color: tokens.accent,
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: `水平 ${formatPrice(d.p1.price, precision)}`,
        });
      } else if (d.kind === "avwap") {
        // Anchored VWAP：从用户点击锚定 K 线起向后累计 (典型价 × 成交量) / 累计成交量
        const startIdx = Math.max(0, Math.min(safeBars.length - 1, d.p1.barIdx));
        let cumPv = 0;
        let cumVol = 0;
        const avwapData: Array<{ time: Time; value: number }> = [];
        for (let k = startIdx; k < safeBars.length; k++) {
          const b = safeBars[k];
          const tp = (b.high + b.low + b.close) / 3;
          const v = Math.max(b.volume || 0, 1e-6);
          cumPv += tp * v;
          cumVol += v;
          if (cumVol > 0) {
            avwapData.push({ time: chartTimes[k], value: Number((cumPv / cumVol).toFixed(precision)) });
          }
        }
        if (avwapData.length > 0) {
          const avwapSeries = mainChart.addLineSeries({
            color: palette.seriesSecondary,
            lineWidth: 2,
            lineStyle: LineStyle.Solid,
            priceLineVisible: false,
            lastValueVisible: true,
            title: `AVWAP(${String(safeBars[startIdx]?.time || "").slice(5, 10)})`,
          });
          avwapSeries.setData(avwapData);
        }
      } else if (d.kind === "fib" && d.p2) {
        const hi = Math.max(d.p1.price, d.p2.price);
        const lo = Math.min(d.p1.price, d.p2.price);
        const span = hi - lo;
        for (const ratio of FIB_RATIOS) {
          const lv = lo + span * ratio;
          primaryPriceSeries.createPriceLine({
            price: lv,
            color: ratio === 0.382 || ratio === 0.618 ? tokens.accent : tokens.lineStrong,
            lineWidth: 1,
            lineStyle: LineStyle.Dotted,
            axisLabelVisible: true,
            title: `Fib ${(ratio * 100).toFixed(1)}%`,
          });
        }
      } else if ((d.kind === "ray" || d.kind === "channel" || d.kind === "measure") && d.p2) {
        const i1 = Math.max(0, Math.min(safeBars.length - 1, d.p1.barIdx));
        const i2 = Math.max(0, Math.min(safeBars.length - 1, d.p2.barIdx));
        const startI = Math.min(i1, i2);
        const endI = Math.max(i1, i2);
        if (startI < endI) {
          const pStart = i1 <= i2 ? d.p1.price : d.p2.price;
          const pEnd = i1 <= i2 ? d.p2.price : d.p1.price;
          const raySeries = mainChart.addLineSeries({
            color: d.kind === "measure" ? palette.seriesSecondary : tokens.accent,
            lineWidth: 1,
            lineStyle: d.kind === "measure" ? LineStyle.Dashed : LineStyle.Solid,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          raySeries.setData([
            { time: chartTimes[startI], value: pStart },
            { time: chartTimes[endI], value: pEnd },
          ]);
          if (d.kind === "channel") {
            const offset = Math.max(Math.abs(pEnd - pStart) * 0.35, pStart * 0.03);
            const upperCh = mainChart.addLineSeries({
              color: tokens.accent,
              lineWidth: 1,
              lineStyle: LineStyle.Dotted,
              priceLineVisible: false,
              lastValueVisible: false,
            });
            upperCh.setData([
              { time: chartTimes[startI], value: pStart + offset },
              { time: chartTimes[endI], value: pEnd + offset },
            ]);
          }
        }
      }
    }
}
