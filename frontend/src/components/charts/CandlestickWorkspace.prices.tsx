import { createChart, LineStyle, type IChartApi, type ISeriesApi, type SeriesMarker, type Time } from "lightweight-charts";
import { getChartTokens, getDynamicChartPalette } from "../../lib/chartTokens";
import { CANONICAL_1M_HHMM, INTRADAY_MARGIN_RATIO } from "../../lib/intradayChart";
import { buildLwChartOptions } from "../../lib/lwChartOptions";
import { ALL_MA_KEYS, type MaKey, toChartTime, buildLineData, compareChartTime } from "./CandlestickWorkspace.shared";
import type { useChartModel } from "./CandlestickWorkspace.model";
import { drawPriceOverlays } from "./CandlestickWorkspace.overlays";

export function mountPrices(model: ReturnType<typeof useChartModel>) {
  const {  period, overlay, subChart2, precision, events, unfilledGaps, divergences,
    largeOrderFlow, largeOrderTicks, stackWrapRef, mainRef, mainChartApiRef,
    primarySeriesRef, volRef, subRef, sub2Ref, highlightLimitCandles, showGaps, showTdSeq,
    showLargeOrderOverlay, largeOrderMinWan, enabledMas, enabledPluginOverlays, overlayPlugins,
    mainHeight, safeData, intradayAxisMeta,
  } = model;

    const {
      safeBars,
      chartTimes,
      allTimeline,
      safeIndicators,
      safeVolFlags,
      safeCandleTags,
      safeTdSeq,
      chartKeyToIdx,
      rawSeenDates,
    } = safeData;
    if (!mainRef.current || !volRef.current || !subRef.current || safeBars.length === 0) return;

    const tokens = getChartTokens();
    const palette = getDynamicChartPalette(tokens);
    const isIntraday = period === "1m" || period.endsWith("m");
    const isMinuteLine = period === "1m";
    const width = Math.max(240, mainRef.current.clientWidth || stackWrapRef.current?.clientWidth || 0);

    const hasSub2 = subChart2 !== "none" && Boolean(sub2Ref.current);
    const mainChart: IChartApi = createChart(
      mainRef.current,
      buildLwChartOptions(width, mainHeight, isIntraday, {
        showTimeScale: false,
        showVertCrosshair: false,
        hideHorzGrid: isMinuteLine,
        hideVertGrid: isMinuteLine,
        hideRightAxisTicks: isMinuteLine,
        lockViewport: isMinuteLine,
      })
    );
    mainChartApiRef.current = mainChart;
    const volChart: IChartApi = createChart(
      volRef.current,
      buildLwChartOptions(width, 104, isIntraday, {
        showTimeScale: false,
        showVertCrosshair: false,
        hideVertGrid: isMinuteLine,
        lockViewport: isMinuteLine,
      })
    );
    const subChartApi: IChartApi = createChart(
      subRef.current,
      buildLwChartOptions(width, 146, isIntraday, {
        showTimeScale: !hasSub2,
        showVertCrosshair: false,
        hideVertGrid: isMinuteLine,
        lockViewport: isMinuteLine,
      })
    );
    const sub2ChartApi: IChartApi | null =
      hasSub2 && sub2Ref.current
        ? createChart(
            sub2Ref.current,
            buildLwChartOptions(width, 134, isIntraday, {
              showTimeScale: true,
              showVertCrosshair: false,
              hideVertGrid: isMinuteLine,
              lockViewport: isMinuteLine,
            })
          )
        : null;

    // 1. 窗格 1：主 K 线 / 同花顺级分时 VWAP（昨收中轴 50% + 涨停紧贴最顶边 + 跌停紧贴最底边）
    let primaryPriceSeries: ISeriesApi<"Candlestick"> | ISeriesApi<"Area">;
    const mainMarkers: SeriesMarker<Time>[] = [];

    if (period === "1m") {
      mainChart.priceScale("right").applyOptions({
        scaleMargins: { top: INTRADAY_MARGIN_RATIO, bottom: INTRADAY_MARGIN_RATIO },
      });

      const autoscaleFn = intradayAxisMeta
        ? () => ({
            priceRange: {
              minValue: intradayAxisMeta.lower,
              maxValue: intradayAxisMeta.upper,
            },
          })
        : undefined;
      // 刚开盘仅有 1 根分时点时启用圆点标记，避免线段长度为 0 导致主图空白
      const isSingleIntradayPoint = safeBars.length === 1;

      // 先绘制暖金黄分时均价线（VWAP），再绘制纯白/高对比分时价格线使其始终压在均价线上方（指数无 VWAP 自动跳过）
      if (safeIndicators.vwap && safeIndicators.vwap.some((v) => v != null)) {
        const vwapSeries = mainChart.addLineSeries({
          color: palette.vwap,
          lineWidth: 2,
          priceLineVisible: false,
          lastValueVisible: false,
          pointMarkersVisible: isSingleIntradayPoint,
          pointMarkersRadius: 3,
          autoscaleInfoProvider: autoscaleFn,
        });
        vwapSeries.setData(buildLineData(allTimeline, safeIndicators.vwap));
      }

      const priceLine = mainChart.addAreaSeries({
        lineColor: palette.intradayPrice,
        topColor: palette.intradayAreaTop,
        bottomColor: palette.intradayAreaBottom,
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: false,
        pointMarkersVisible: isSingleIntradayPoint,
        pointMarkersRadius: 3,
        autoscaleInfoProvider: autoscaleFn,
        priceFormat: {
          type: "price",
          precision,
          minMove: precision === 3 ? 0.001 : 0.01,
        },
      });
      primaryPriceSeries = priceLine;
      priceLine.setData(
        allTimeline.map((t, i) =>
          i < safeBars.length ? { time: t, value: safeBars[i].close } : { time: t }
        )
      );

      // 分时主动大单累计净流叠加（左辅助轴，零干扰右侧 A 股对称涨跌幅主坐标）+ ≥50万/100万 大单买卖气球标记
      if (showLargeOrderOverlay) {
        const hhmmToTime = new Map<string, Time>();
        for (let i = 0; i < allTimeline.length && i < CANONICAL_1M_HHMM.length; i++) {
          hhmmToTime.set(CANONICAL_1M_HHMM[i], allTimeline[i]);
        }

        if (largeOrderFlow && largeOrderFlow.length >= 2) {
          const flowBySlot = new Map<string, number>();
          for (const pt of largeOrderFlow) {
            const hh = String(pt.time || "").slice(0, 5);
            if (hhmmToTime.has(hh) && Number.isFinite(pt.cum_net_wan)) {
              flowBySlot.set(hh, pt.cum_net_wan);
            }
          }
          // 逐笔接口仅返回最新 50 笔：只有当覆盖跨度 >= 30 分钟且 >= 10 个不同分钟槽位时才绘累计净流虚线，
          // 避免尾盘/活跃股最后 10 分钟逐笔在 241 分钟宽画布末端被纵轴拉伸成垂直断崖线
          let firstFlowIdx = -1;
          let lastFlowIdx = -1;
          for (let i = 0; i < safeBars.length && i < CANONICAL_1M_HHMM.length; i++) {
            if (flowBySlot.has(CANONICAL_1M_HHMM[i])) {
              if (firstFlowIdx === -1) firstFlowIdx = i;
              lastFlowIdx = i;
            }
          }
          const minSpanSlots = Math.min(30, Math.max(8, Math.floor(safeBars.length * 0.25)));
          if (
            flowBySlot.size >= 10 &&
            firstFlowIdx >= 0 &&
            lastFlowIdx - firstFlowIdx >= minSpanSlots
          ) {
            const flowSeries = mainChart.addLineSeries({
              priceScaleId: "left",
              color: palette.ma20,
              lineWidth: 1,
              lineStyle: LineStyle.Dashed,
              priceLineVisible: false,
              lastValueVisible: false,
              crosshairMarkerVisible: false,
            });
            mainChart.priceScale("left").applyOptions({
              visible: false,
              scaleMargins: { top: 0.24, bottom: 0.16 },
            });
            let carryFlow: number | null = null;
            const flowData: Array<{ time: Time; value?: number }> = [];
            for (let i = firstFlowIdx; i <= lastFlowIdx && i < safeBars.length; i++) {
              const hh = CANONICAL_1M_HHMM[i];
              const v = flowBySlot.get(hh);
              if (v !== undefined) carryFlow = v;
              if (carryFlow !== null) {
                flowData.push({ time: allTimeline[i], value: carryFlow });
              }
            }
            if (flowData.length >= 10) {
              flowSeries.setData(flowData as Array<{ time: Time; value: number }>);
            }
          }
        }

        if (largeOrderTicks && largeOrderTicks.length > 0) {
          const minYuan = largeOrderMinWan * 10_000;
          const hhmmToIdx = new Map<string, number>();
          for (let i = 0; i < CANONICAL_1M_HHMM.length; i++) {
            hhmmToIdx.set(CANONICAL_1M_HHMM[i], i);
          }
          // 按分钟聚合最大主动买/卖单，并对相邻 <= 4 分钟的同向气球执行极大值去重，彻底消除气球标签堆叠遮挡
          const bestBySlot = new Map<
            string,
            { side: "B" | "S"; amount: number; time: Time; slotIdx: number }
          >();
          for (const tk of largeOrderTicks) {
            if (tk.amount == null || tk.amount < minYuan || (tk.side !== "B" && tk.side !== "S")) continue;
            const hh = String(tk.time || "").slice(0, 5);
            const slotTime = hhmmToTime.get(hh);
            const slotIdx = hhmmToIdx.get(hh);
            if (!slotTime || slotIdx === undefined) continue;
            const slotKey = `${hh}|${tk.side}`;
            const prev = bestBySlot.get(slotKey);
            if (!prev || tk.amount > prev.amount) {
              bestBySlot.set(slotKey, { side: tk.side, amount: tk.amount, time: slotTime, slotIdx });
            }
          }
          const sortedCands = Array.from(bestBySlot.values()).sort((a, b) => b.amount - a.amount);
          const pickedBySide: Record<"B" | "S", number[]> = { B: [], S: [] };
          const topBalloons: typeof sortedCands = [];
          for (const cand of sortedCands) {
            if (topBalloons.length >= 8) break;
            if (pickedBySide[cand.side].some((idx) => Math.abs(idx - cand.slotIdx) <= 4)) {
              continue;
            }
            pickedBySide[cand.side].push(cand.slotIdx);
            topBalloons.push(cand);
          }
          for (const b of topBalloons) {
            const wan = Math.round(b.amount / 10_000);
            mainMarkers.push({
              time: b.time,
              position: b.side === "B" ? "belowBar" : "aboveBar",
              color: b.side === "B" ? tokens.up : tokens.down,
              shape: "circle",
              text: `${b.side === "B" ? "买" : "卖"}${wan}万`,
            });
          }
          if (mainMarkers.length > 0) {
            mainMarkers.sort((a, b) => compareChartTime(a.time, b.time));
            priceLine.setMarkers(mainMarkers);
          }
        }
      }
    } else {
      const candleSeries = mainChart.addCandlestickSeries({
        upColor: tokens.up,
        downColor: tokens.down,
        borderUpColor: tokens.up,
        borderDownColor: tokens.down,
        wickUpColor: tokens.up,
        wickDownColor: tokens.down,
        priceFormat: {
          type: "price",
          precision,
          minMove: precision === 3 ? 0.001 : 0.01,
        },
      });
      primaryPriceSeries = candleSeries;
      candleSeries.setData(
        safeBars.map((b, i) => {
          const tag = highlightLimitCandles ? safeCandleTags[i] : null;
          if (tag === "limit_up") {
            return {
              time: chartTimes[i],
              open: b.open,
              high: b.high,
              low: b.low,
              close: b.close,
              color: tokens.accent,
              borderColor: tokens.up,
              wickColor: tokens.accent,
            };
          }
          if (tag === "broken_board") {
            return {
              time: chartTimes[i],
              open: b.open,
              high: b.high,
              low: b.low,
              close: b.close,
              color: palette.ma20,
              borderColor: palette.ma20,
              wickColor: palette.ma20,
            };
          }
          if (tag === "limit_down") {
            return {
              time: chartTimes[i],
              open: b.open,
              high: b.high,
              low: b.low,
              close: b.close,
              color: palette.ma60,
              borderColor: tokens.down,
              wickColor: palette.ma60,
            };
          }
          return {
            time: chartTimes[i],
            open: b.open,
            high: b.high,
            low: b.low,
            close: b.close,
          };
        })
      );

      // 催化事件打点
      if (events.length > 0 && !isIntraday) {
        for (const ev of events) {
          if (!rawSeenDates.has(ev.time)) continue;
          mainMarkers.push({
            time: toChartTime(ev.time),
            position: ev.sentiment === "bearish" ? "belowBar" : "aboveBar",
            color:
              ev.sentiment === "bullish"
                ? tokens.up
                : ev.sentiment === "bearish"
                  ? tokens.down
                  : tokens.accent,
            shape: ev.sentiment === "bearish" ? "arrowDown" : "arrowUp",
            text: `${ev.importance}·${ev.source.slice(0, 2)}`,
          });
        }
      }

      // IND-02：神奇九转（TD Sequential 1~9）标记
      if (showTdSeq) {
        for (let i = 0; i < safeBars.length; i++) {
          const seq = safeTdSeq[i];
          if (seq == null || Math.abs(seq) < 6) continue;
          mainMarkers.push({
            time: chartTimes[i],
            position: seq > 0 ? "aboveBar" : "belowBar",
            color: seq === 9 ? tokens.down : seq === -9 ? tokens.up : tokens.muted,
            shape: "circle",
            text: String(Math.abs(seq)),
            size: Math.abs(seq) === 9 ? 1 : 0,
          });
        }
      }

      // IND-03：顶底背离主图标记
      for (const div of divergences) {
        if (!rawSeenDates.has(div.end_time)) continue;
        mainMarkers.push({
          time: toChartTime(div.end_time),
          position: div.kind === "bottom" ? "belowBar" : "aboveBar",
          color: div.kind === "bottom" ? tokens.up : tokens.warn,
          shape: div.kind === "bottom" ? "arrowUp" : "arrowDown",
          text: div.label,
        });
      }

      if (mainMarkers.length > 0) {
        mainMarkers.sort((a, b) => compareChartTime(a.time, b.time));
        candleSeries.setMarkers(mainMarkers);
      }

      // IND-02：未回补跳空缺口带
      if (showGaps && unfilledGaps.length > 0) {
        for (const g of unfilledGaps.slice(-4)) {
          const isUpGap = g.direction === "up";
          const gapColor = isUpGap ? tokens.up : tokens.down;
          candleSeries.createPriceLine({
            price: g.low,
            color: gapColor,
            lineWidth: 1,
            lineStyle: LineStyle.Dotted,
            axisLabelVisible: false,
            title: isUpGap ? `上缺口撑 ${g.start_time.slice(5)}` : "",
          });
          candleSeries.createPriceLine({
            price: g.high,
            color: gapColor,
            lineWidth: 1,
            lineStyle: LineStyle.Dotted,
            axisLabelVisible: false,
            title: !isUpGap ? `下缺口压 ${g.start_time.slice(5)}` : "",
          });
        }
      }

      // 主图叠加指标（MA 完整族 / BOLL / EXPMA / BBI / SAR）
      if (overlay === "ma") {
        const maColorMap: Record<MaKey, string> = {
          ma5: palette.ma5,
          ma10: palette.ma10,
          ma20: palette.ma20,
          ma30: palette.bollMid,
          ma60: palette.ma60,
          ma120: palette.seriesSecondary,
          ma250: palette.seriesTertiary,
        };
        for (const key of ALL_MA_KEYS) {
          if (!enabledMas[key]) continue;
          const rawArr = safeIndicators[key];
          if (!rawArr || !rawArr.some((v) => v !== null && v !== undefined && !Number.isNaN(v))) {
            continue;
          }
          const line = mainChart.addLineSeries({
            color: maColorMap[key],
            lineWidth: key === "ma120" || key === "ma250" ? 2 : 1,
            lineStyle: key === "ma250" ? LineStyle.Dashed : LineStyle.Solid,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          line.setData(buildLineData(chartTimes, rawArr));
        }
      } else if (overlay === "boll") {
        const bollDefs: Array<[string, string]> = [
          ["boll_upper", palette.bollUpper],
          ["boll_mid", palette.bollMid],
          ["boll_lower", palette.bollLower],
        ];
        for (const [key, color] of bollDefs) {
          const line = mainChart.addLineSeries({
            color,
            lineWidth: 1,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          line.setData(buildLineData(chartTimes, safeIndicators[key]));
        }
      } else if (overlay === "expma") {
        for (const [key, color] of [
          ["expma12", palette.ma5],
          ["expma50", palette.ma20],
        ] as Array<[string, string]>) {
          const line = mainChart.addLineSeries({
            color,
            lineWidth: 2,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          line.setData(buildLineData(chartTimes, safeIndicators[key]));
        }
      } else if (overlay === "bbi") {
        const line = mainChart.addLineSeries({
          color: tokens.accent,
          lineWidth: 2,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        line.setData(buildLineData(chartTimes, safeIndicators.bbi));
      } else if (overlay === "sar") {
        if (safeIndicators.sar?.some((v) => v != null)) {
          const sarLine = mainChart.addLineSeries({
            color: tokens.accent,
            lineWidth: 1,
            lineStyle: LineStyle.Dotted,
            pointMarkersVisible: true,
            pointMarkersRadius: 2,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          sarLine.setData(buildLineData(chartTimes, safeIndicators.sar));
        }
      } else if (overlay === "supertrend") {
        const stVals = safeIndicators.supertrend;
        const stDirs = safeIndicators.supertrend_dir;
        if (stVals?.some((v) => v != null)) {
          const bullArr = stVals.map((v, i) => (stDirs?.[i] === 1 ? v : null));
          const bearArr = stVals.map((v, i) => (stDirs?.[i] === -1 ? v : null));
          const bullLine = mainChart.addLineSeries({
            color: tokens.up,
            lineWidth: 2,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          bullLine.setData(buildLineData(chartTimes, bullArr));
          const bearLine = mainChart.addLineSeries({
            color: tokens.down,
            lineWidth: 2,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          bearLine.setData(buildLineData(chartTimes, bearArr));
        }
      }

      // 渲染已勾选的外部技术指标插件主图叠加序列（plugins/indicators/ overlay=True）
      const extPalette = [
        tokens.accent,
        palette.seriesSecondary,
        palette.ma20,
        palette.seriesTertiary,
      ];
      let extColorIdx = 0;
      for (const plg of overlayPlugins) {
        if (!enabledPluginOverlays[plg.plugin_id]) continue;
        for (const sKey of plg.series_keys) {
          const rawArr = safeIndicators[sKey];
          if (!rawArr || !rawArr.some((v) => v !== null && v !== undefined && !Number.isNaN(v))) {
            continue;
          }
          // 对缠论结构插件（笔/中枢ZG/中枢ZD）施加语义化视觉分层，其余插件循环多色调色板
          const isChanBi = sKey === "ext_chan_bi";
          const isChanZg = sKey === "ext_chan_hub_zg";
          const isChanZd = sKey === "ext_chan_hub_zd";
          const lineColor = isChanBi
            ? tokens.accent
            : isChanZg
              ? tokens.up
              : isChanZd
                ? tokens.down
                : extPalette[extColorIdx % extPalette.length];
          const lineStyle = isChanBi
            ? LineStyle.Solid
            : isChanZg || isChanZd
              ? LineStyle.Dashed
              : extColorIdx % 2 === 1
                ? LineStyle.Dashed
                : LineStyle.Solid;
          const line = mainChart.addLineSeries({
            color: lineColor,
            lineWidth: isChanBi ? 2 : isChanZg || isChanZd ? 1 : 2,
            lineStyle,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          line.setData(buildLineData(chartTimes, rawArr));
          extColorIdx += 1;
        }
      }
    }

    primarySeriesRef.current = primaryPriceSeries;

  drawPriceOverlays(model, mainChart, primaryPriceSeries, tokens, palette);
  return { safeBars, chartTimes, allTimeline, safeIndicators, safeVolFlags, chartKeyToIdx, rawSeenDates,
    tokens, palette, isIntraday, isMinuteLine, width, mainChart, volChart, subChartApi,
    sub2ChartApi, primaryPriceSeries,
  };
}
