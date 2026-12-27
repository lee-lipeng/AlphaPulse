import {
  LineStyle,
  type IChartApi,
  type ISeriesApi,
  type SeriesMarker,
  type SeriesType,
  type Time,
} from "lightweight-charts";
import {
  type SubIndicatorMode,
  toChartTime,
  buildLineData,
  buildValidValueMap,
  compareChartTime,
} from "./CandlestickWorkspace.shared";
import type { useChartModel } from "./CandlestickWorkspace.model";
import type { mountPrices } from "./CandlestickWorkspace.prices";

export function mountIndicators(model: ReturnType<typeof useChartModel>, prices: NonNullable<ReturnType<typeof mountPrices>>) {
  const { propPrevClose, divergences, volMetric, pluginById, intradayAxisMeta,
  } = model;
  const { safeBars, chartTimes, allTimeline, safeIndicators, safeVolFlags, rawSeenDates, tokens,
    palette, isIntraday, isMinuteLine, volChart,
  } = prices;

    // 2. 窗格 2：独立成交量/分时量柱 + MAVOL5 / MAVOL10 + 倍量/地量标记（IND-01）
    const volHist = volChart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceLineVisible: false,
      lastValueVisible: false,
    });
    const intradayRefPrev = intradayAxisMeta?.refPrev ?? propPrevClose ?? 0;
    volHist.setData(
      allTimeline.map((t, i) => {
        if (i >= safeBars.length) return { time: t };
        const b = safeBars[i];
        const flag = safeVolFlags[i];
        let isUp = b.close >= b.open;
        if (isMinuteLine) {
          const prevPx = i > 0 ? safeBars[i - 1].close : intradayRefPrev || b.open;
          isUp =
            b.close > prevPx
              ? true
              : b.close < prevPx
                ? false
                : b.close >= (intradayRefPrev || prevPx);
        }
        let barColor = isUp ? palette.upVol : palette.downVol;
        if (!isMinuteLine && flag === "double_vol") barColor = tokens.accent;
        else if (!isMinuteLine && flag === "ground_vol") barColor = palette.ma60;
        const value = volMetric === "amount" ? b.amount : Math.round(b.volume / 100);
        if (value == null) return { time: t };
        return {
          time: t,
          value,
          color: barColor,
        };
      })
    );
    const volMarkers: SeriesMarker<Time>[] = [];
    for (let i = 0; i < safeBars.length; i++) {
      if (safeVolFlags[i] === "double_vol") {
        volMarkers.push({
          time: chartTimes[i],
          position: "aboveBar",
          color: tokens.accent,
          shape: "circle",
          text: "倍",
          size: 0,
        });
      } else if (safeVolFlags[i] === "ground_vol") {
        volMarkers.push({
          time: chartTimes[i],
          position: "aboveBar",
          color: palette.ma60,
          shape: "circle",
          text: "地",
          size: 0,
        });
      }
    }
    if (volMarkers.length > 0 && !isIntraday) {
      volHist.setMarkers(volMarkers);
    }
    if (volMetric === "volume" && !isMinuteLine) {
      const toLotsArr = (arr?: Array<number | null>) =>
        arr ? arr.map((v) => (v == null ? null : Math.round(v / 100))) : undefined;
      const mv5 = volChart.addLineSeries({
        color: palette.ma5,
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      mv5.setData(buildLineData(allTimeline, toLotsArr(safeIndicators.mavol5)));
      const mv10 = volChart.addLineSeries({
        color: palette.ma10,
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      mv10.setData(buildLineData(allTimeline, toLotsArr(safeIndicators.mavol10)));
    }

    // 3. 窗格 3 / 4：多指标副图绘制函数（全周期 Whitespace 对齐 + 多窗格十字游标联动）
    interface PaneSyncTarget {
      chart: IChartApi;
      series: ISeriesApi<SeriesType>;
      valueByTime: Map<string, number>;
    }

    const renderSubIndicator = (chartApi: IChartApi, mode: SubIndicatorMode): PaneSyncTarget => {
      if (mode === "macd") {
        const hist = chartApi.addHistogramSeries({
          priceLineVisible: false,
          lastValueVisible: false,
        });
        const histValMap = new Map<string, number>();
        hist.setData(
          allTimeline.map((t, i) => {
            if (i >= safeBars.length) return { time: t };
            const val = safeIndicators.macd_hist?.[i] ?? 0;
            const num = val ?? 0;
            histValMap.set(String(t), num);
            return {
              time: t,
              value: num,
              color: num >= 0 ? palette.upMacd : palette.downMacd,
            };
          })
        );
        const difLine = chartApi.addLineSeries({
          color: palette.ma5,
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        difLine.setData(buildLineData(allTimeline, safeIndicators.macd_dif));
        const deaLine = chartApi.addLineSeries({
          color: palette.ma10,
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        deaLine.setData(buildLineData(allTimeline, safeIndicators.macd_dea));
        const macdDivMarkers: SeriesMarker<Time>[] = divergences
          .filter((d) => d.indicator === "macd" && rawSeenDates.has(d.end_time))
          .map((d) => ({
            time: toChartTime(d.end_time),
            position: d.kind === "bottom" ? "belowBar" : "aboveBar",
            color: d.kind === "bottom" ? tokens.up : tokens.warn,
            shape: d.kind === "bottom" ? "arrowUp" : "arrowDown",
            text: d.kind === "bottom" ? "底背" : "顶背",
          }));
        if (macdDivMarkers.length > 0) {
          macdDivMarkers.sort((a, b) => compareChartTime(a.time, b.time));
          difLine.setMarkers(macdDivMarkers);
        }
        return { chart: chartApi, series: hist, valueByTime: histValMap };
      }
      if (mode === "kdj") {
        let lead: ISeriesApi<"Line"> | null = null;
        for (const [k, col] of [
          ["kdj_k", palette.ma5],
          ["kdj_d", palette.ma10],
          ["kdj_j", palette.ma20],
        ] as Array<[string, string]>) {
          const s = chartApi.addLineSeries({
            color: col,
            lineWidth: 1,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          s.setData(buildLineData(allTimeline, safeIndicators[k]));
          if (!lead) lead = s;
        }
        return {
          chart: chartApi,
          series: lead!,
          valueByTime: buildValidValueMap(chartTimes, safeIndicators.kdj_k),
        };
      }
      if (mode === "rsi") {
        const s6 = chartApi.addLineSeries({
          color: palette.ma5,
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        s6.setData(buildLineData(allTimeline, safeIndicators.rsi6));
        for (const [k, col] of [
          ["rsi12", palette.ma10],
          ["rsi24", palette.ma20],
        ] as Array<[string, string]>) {
          const s = chartApi.addLineSeries({
            color: col,
            lineWidth: 1,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          s.setData(buildLineData(allTimeline, safeIndicators[k]));
        }
        const rsiDivMarkers: SeriesMarker<Time>[] = divergences
          .filter((d) => d.indicator === "rsi" && rawSeenDates.has(d.end_time))
          .map((d) => ({
            time: toChartTime(d.end_time),
            position: d.kind === "bottom" ? "belowBar" : "aboveBar",
            color: d.kind === "bottom" ? tokens.up : tokens.warn,
            shape: d.kind === "bottom" ? "arrowUp" : "arrowDown",
            text: d.kind === "bottom" ? "底背" : "顶背",
          }));
        if (rsiDivMarkers.length > 0) {
          rsiDivMarkers.sort((a, b) => compareChartTime(a.time, b.time));
          s6.setMarkers(rsiDivMarkers);
        }
        return {
          chart: chartApi,
          series: s6,
          valueByTime: buildValidValueMap(chartTimes, safeIndicators.rsi6),
        };
      }
      if (mode === "cci") {
        const s = chartApi.addLineSeries({
          color: tokens.accent,
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        s.setData(buildLineData(allTimeline, safeIndicators.cci14));
        for (const lv of [100, -100]) {
          s.createPriceLine({
            price: lv,
            color: tokens.lineStrong,
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: true,
            title: lv > 0 ? "+100" : "-100",
          });
        }
        return {
          chart: chartApi,
          series: s,
          valueByTime: buildValidValueMap(chartTimes, safeIndicators.cci14),
        };
      }
      if (mode === "obv") {
        const s1 = chartApi.addLineSeries({
          color: palette.ma5,
          lineWidth: 1,
          priceFormat: { type: "volume" },
          priceLineVisible: false,
          lastValueVisible: false,
        });
        s1.setData(buildLineData(allTimeline, safeIndicators.obv));
        const s2 = chartApi.addLineSeries({
          color: palette.ma20,
          lineWidth: 1,
          priceFormat: { type: "volume" },
          priceLineVisible: false,
          lastValueVisible: false,
        });
        s2.setData(buildLineData(allTimeline, safeIndicators.maobv30));
        return {
          chart: chartApi,
          series: s1,
          valueByTime: buildValidValueMap(chartTimes, safeIndicators.obv),
        };
      }
      if (mode === "wr") {
        const s10 = chartApi.addLineSeries({
          color: palette.ma5,
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        s10.setData(buildLineData(allTimeline, safeIndicators.wr10));
        const s6 = chartApi.addLineSeries({
          color: palette.ma20,
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        s6.setData(buildLineData(allTimeline, safeIndicators.wr6));
        for (const lv of [20, 80]) {
          s10.createPriceLine({
            price: lv,
            color: tokens.lineStrong,
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: false,
            title: String(lv),
          });
        }
        return {
          chart: chartApi,
          series: s10,
          valueByTime: buildValidValueMap(chartTimes, safeIndicators.wr10),
        };
      }
      if (mode === "squeeze") {
        const sqMom = safeIndicators.squeeze_mom || [];
        const sqOn = safeIndicators.squeeze_on || [];
        const hist = chartApi.addHistogramSeries({
          priceLineVisible: false,
          lastValueVisible: false,
        });
        hist.setData(
          allTimeline.map((time, i) => {
            const v = sqMom[i];
            if (v === null || v === undefined || Number.isNaN(v)) return { time };
            const isSqueezed = sqOn[i] === 1;
            const color = isSqueezed
              ? tokens.warn
              : v >= 0
                ? tokens.up
                : tokens.down;
            return { time, value: v, color };
          })
        );
        hist.createPriceLine({
          price: 0,
          color: tokens.lineStrong,
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: false,
          title: "0",
        });
        return {
          chart: chartApi,
          series: hist,
          valueByTime: buildValidValueMap(chartTimes, safeIndicators.squeeze_mom),
        };
      }
      if (mode === "mfi") {
        const mfiSeries = chartApi.addLineSeries({
          color: tokens.accent,
          lineWidth: 2,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        mfiSeries.setData(buildLineData(allTimeline, safeIndicators.mfi14));
        const cmfSeries = chartApi.addLineSeries({
          color: palette.ma20,
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          priceScaleId: "left",
          priceLineVisible: false,
          lastValueVisible: false,
        });
        cmfSeries.setData(buildLineData(allTimeline, safeIndicators.cmf20));
        for (const lv of [20, 80]) {
          mfiSeries.createPriceLine({
            price: lv,
            color: tokens.lineStrong,
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: false,
            title: String(lv),
          });
        }
        return {
          chart: chartApi,
          series: mfiSeries,
          valueByTime: buildValidValueMap(chartTimes, safeIndicators.mfi14),
        };
      }
      if (mode === "rs") {
        const rsSeries = chartApi.addLineSeries({
          color: tokens.accent,
          lineWidth: 2,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        rsSeries.setData(buildLineData(allTimeline, safeIndicators.rs_line));
        const rsMa = chartApi.addLineSeries({
          color: palette.ma20,
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        rsMa.setData(buildLineData(allTimeline, safeIndicators.rs_ma20));
        rsSeries.createPriceLine({
          price: 100,
          color: tokens.lineStrong,
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: false,
          title: "100",
        });
        return {
          chart: chartApi,
          series: rsSeries,
          valueByTime: buildValidValueMap(chartTimes, safeIndicators.rs_line),
        };
      }
      if (mode.startsWith("plugin:")) {
        const pid = mode.slice("plugin:".length);
        const plg = pluginById.get(pid);
        const extColors = [
          tokens.accent,
          palette.ma20,
          palette.seriesSecondary,
          palette.ma5,
        ];
        let leadSeries: ISeriesApi<"Line"> | null = null;
        let leadKey = "";
        let hasPos = false;
        let hasNeg = false;
        for (const [idx, sKey] of (plg?.series_keys || []).entries()) {
          const arr = safeIndicators[sKey];
          if (!arr) continue;
          for (const v of arr) {
            if (v != null && !Number.isNaN(v)) {
              if (v > 0) hasPos = true;
              if (v < 0) hasNeg = true;
            }
          }
          const line = chartApi.addLineSeries({
            color: extColors[idx % extColors.length],
            lineWidth: idx === 0 ? 2 : 1,
            lineStyle: idx > 0 ? LineStyle.Dashed : LineStyle.Solid,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          line.setData(buildLineData(allTimeline, arr));
          if (!leadSeries) {
            leadSeries = line;
            leadKey = sKey;
          }
        }
        if (leadSeries && hasPos && hasNeg) {
          leadSeries.createPriceLine({
            price: 0,
            color: tokens.lineStrong,
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: false,
            title: "0",
          });
        }
        if (!leadSeries) {
          leadSeries = chartApi.addLineSeries({
            color: tokens.accent,
            lineWidth: 1,
            priceLineVisible: false,
            lastValueVisible: false,
          });
        }
        return {
          chart: chartApi,
          series: leadSeries,
          valueByTime: leadKey ? buildValidValueMap(chartTimes, safeIndicators[leadKey]) : new Map(),
        };
      }
      let leadDmi: ISeriesApi<"Line"> | null = null;
      for (const [k, col, w] of [
        ["dmi_pdi", tokens.up, 1],
        ["dmi_mdi", tokens.down, 1],
        ["dmi_adx", tokens.accent, 2],
      ] as Array<[string, string, 1 | 2]>) {
        const s = chartApi.addLineSeries({
          color: col,
          lineWidth: w,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        s.setData(buildLineData(allTimeline, safeIndicators[k]));
        if (!leadDmi) leadDmi = s;
      }
      return {
        chart: chartApi,
        series: leadDmi!,
        valueByTime: buildValidValueMap(chartTimes, safeIndicators.dmi_pdi),
      };
    };
  return { volHist, renderSubIndicator,
  };
}
