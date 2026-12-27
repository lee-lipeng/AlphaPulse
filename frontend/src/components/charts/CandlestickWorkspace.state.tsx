import { useEffect } from "react";
import { type IChartApi, type Time } from "lightweight-charts";
import { formatPct, formatPrice, trendClass } from "../../lib/format";
import {
  type SubIndicatorMode,
  type DrawingPoint,
  type Props,
  shortPluginSeriesLabel,
  fmtInd,
} from "./CandlestickWorkspace.shared";
import { useChartModel } from "./CandlestickWorkspace.model";
import { mountPrices } from "./CandlestickWorkspace.prices";
import { mountIndicators } from "./CandlestickWorkspace.indicators";

export function useCandlestickWorkspaceState(props: Props) {
  const model = useChartModel(props);
  const { symbol,  period, overlay, subChart, subChart2, precision, propPrevClose, upLimit,
    downLimit, events, unfilledGaps, divergences, refreshing, tradeLevels, largeOrderFlow,
    largeOrderTicks, onQuickLevelFromPrice, stackWrapRef, guideLineRef, mainRef, mainChartApiRef,
    primarySeriesRef, savedRangeRef, resizeCleanupRef, dragCleanupRef, volRef, subRef,
    sub2Ref, previewThemeTick, isPointerInsideStackRef, syncByClientXRef, clearAllCrosshairsRef,
    rightAxisW, setRightAxisW, hoverIdx, setHoverIdx, volMetric, setVolMetric, highlightLimitCandles,
    setHighlightLimitCandles, showGaps, setShowGaps, showTdSeq, setShowTdSeq, showLargeOrderOverlay,
    setShowLargeOrderOverlay, largeOrderMinWan, setLargeOrderMinWan, hoverDragTarget, setHoverDragTarget,
    dragPreview, setDragPreview, dragPreviewRef, enabledMas, setEnabledMas, enabledPluginOverlays,
    setEnabledPluginOverlays, overlayPlugins, pluginById, mainHeight, setMainHeight, drawTool,
    setDrawTool, setPendingPoint, drawings, setDrawings, measureNote, setMeasureNote, drawToolRef,
    pendingPointRef, themeKey, livePalette, safeData, intradayAxisMeta,
  } = model;
  useEffect(() => {
    const prices = mountPrices(model);
    if (!prices) return;
    const { safeBars, chartTimes, allTimeline, chartKeyToIdx, isIntraday, isMinuteLine,  mainChart,
    volChart, subChartApi, sub2ChartApi, primaryPriceSeries, } = prices;
    const { volHist, renderSubIndicator, } = mountIndicators(model, prices);
    type PaneSyncTarget = ReturnType<typeof renderSubIndicator>;

    const mainValMap = new Map<string, number>();
    const volValMap = new Map<string, number>();
    for (let i = 0; i < safeBars.length; i++) {
      const tk = String(chartTimes[i]);
      mainValMap.set(tk, safeBars[i].close);
      const val = volMetric === "amount" ? safeBars[i].amount : Math.round(safeBars[i].volume / 100);
      if (val != null) volValMap.set(tk, val);
    }

    const sub1Target = renderSubIndicator(subChartApi, subChart);
    const sub2Target =
      sub2ChartApi && subChart2 !== "none" ? renderSubIndicator(sub2ChartApi, subChart2) : null;

    const syncPanes: PaneSyncTarget[] = [
      { chart: mainChart, series: primaryPriceSeries, valueByTime: mainValMap },
      { chart: volChart, series: volHist, valueByTime: volValMap },
      sub1Target,
      ...(sub2Target ? [sub2Target] : []),
    ];

    // 4. 全周期（分时 / 5m~60m / 日K / 周K / 月K）多窗格时间轴与同花顺式「一线贯通全图」实线十字游标双向同步
    const allCharts: IChartApi[] = syncPanes.map((p) => p.chart);

    // 关键修复：Lightweight Charts 的 DataLayer 会过滤 WhitespaceData，盘中仅 1..N 根分时时
    // baseIndex 会停留在 N-1 而非 240，与 fixRightEdge:true 冲突会把整条分时线推到画布最右侧！
    // 在每个分时窗格挂载一条不可见且独立叠加轴（priceScaleId:""）的全天 241 槽时间锚点序列，
    // 不影响任何绘制与 Y 轴自动缩放，却能将全部窗格 baseIndex 严格锁定在 240（15:00）。
    if (isMinuteLine && allTimeline.length > 0) {
      const anchorData = allTimeline.map((time) => ({ time, value: 0 }));
      allCharts.forEach((ch) => {
        const anchor = ch.addLineSeries({
          visible: false,
          priceScaleId: "",
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        });
        anchor.setData(anchorData);
      });
    }

    let syncingRange = false;
    const fitIntradayCharts = () => {
      if (!isMinuteLine) return;
      syncingRange = true;
      try {
        allCharts.forEach((ch) => ch.timeScale().fitContent());
      } finally {
        syncingRange = false;
      }
    };

    const equalizeRightAxisWidths = () => {
      let maxAxisW = 74;
      for (const ch of allCharts) {
        const w = Math.ceil(ch.priceScale("right").width());
        if (w > maxAxisW) maxAxisW = w;
      }
      allCharts.forEach((ch) =>
        ch.applyOptions({ rightPriceScale: { minimumWidth: maxAxisW } })
      );
      setRightAxisW((prev) => (prev === maxAxisW ? prev : maxAxisW));
      fitIntradayCharts();
    };

    if (!isMinuteLine) {
      allCharts.forEach((srcChart, srcIdx) => {
        srcChart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
          if (syncingRange || !range) return;
          syncingRange = true;
          allCharts.forEach((dstChart, dstIdx) => {
            if (dstIdx !== srcIdx) {
              dstChart.timeScale().setVisibleLogicalRange(range);
            }
          });
          syncingRange = false;
        });
      });
    }

    const hideGuideLine = () => {
      if (guideLineRef.current) {
        guideLineRef.current.style.opacity = "0";
      }
    };

    const getPlotMaxWidth = () => {
      const tsW = mainChart.timeScale().width();
      if (tsW > 0) return tsW;
      const boxW = mainRef.current?.clientWidth ?? stackWrapRef.current?.clientWidth ?? 0;
      const axisW = Math.ceil(mainChart.priceScale("right").width());
      return Math.max(0, boxW - axisW);
    };

    const showGuideLineAtTime = (targetTime: Time) => {
      const coordX = mainChart.timeScale().timeToCoordinate(targetTime);
      const plotMaxW = getPlotMaxWidth();
      if (
        guideLineRef.current &&
        coordX !== null &&
        coordX >= -1 &&
        (plotMaxW <= 0 || coordX <= plotMaxW + 1)
      ) {
        const clampedX = Math.max(0, plotMaxW > 0 ? Math.min(plotMaxW, coordX) : coordX);
        guideLineRef.current.style.transform = `translate3d(${Math.round(clampedX)}px, 0, 0)`;
        guideLineRef.current.style.opacity = "1";
      } else {
        hideGuideLine();
      }
    };

    let syncingCrosshair = false;
    const clearAllCrosshairs = () => {
      if (syncingCrosshair) return;
      syncingCrosshair = true;
      try {
        syncPanes.forEach((p) => p.chart.clearCrosshairPosition());
        hideGuideLine();
        setHoverIdx(null);
      } finally {
        syncingCrosshair = false;
      }
    };
    clearAllCrosshairsRef.current = clearAllCrosshairs;

    // 支持鼠标跨过窗格标题栏/分隔条时无缝保持贯通游标与全部副图联动，零闪烁
    syncByClientXRef.current = (clientX: number) => {
      if (!stackWrapRef.current || syncingCrosshair || safeBars.length === 0) return;
      const rect = stackWrapRef.current.getBoundingClientRect();
      const relX = clientX - rect.left;
      const plotMaxW = getPlotMaxWidth();
      if (relX < 0 || (plotMaxW > 0 && relX > plotMaxW)) {
        clearAllCrosshairs();
        return;
      }
      const logical = mainChart.timeScale().coordinateToLogical(relX);
      if (logical === null) return;
      const clampedIdx = Math.max(0, Math.min(safeBars.length - 1, Math.round(logical)));
      const targetTime = chartTimes[clampedIdx];
      const timeKey = String(targetTime);

      syncingCrosshair = true;
      try {
        setHoverIdx((prev) => (prev === clampedIdx ? prev : clampedIdx));
        syncPanes.forEach((dstPane) => {
          const v = dstPane.valueByTime.get(timeKey);
          if (v !== undefined && Number.isFinite(v)) {
            dstPane.chart.setCrosshairPosition(v, targetTime, dstPane.series);
          } else {
            dstPane.chart.clearCrosshairPosition();
          }
        });
        showGuideLineAtTime(targetTime);
      } finally {
        syncingCrosshair = false;
      }
    };

    syncPanes.forEach((srcPane, srcIdx) => {
      srcPane.chart.subscribeCrosshairMove((param) => {
        if (syncingCrosshair) return;
        syncingCrosshair = true;
        try {
          if (!param.time || !param.point || param.point.x < 0 || param.point.y < 0) {
            if (!isPointerInsideStackRef.current) {
              syncPanes.forEach((dstPane, dstIdx) => {
                if (dstIdx !== srcIdx) dstPane.chart.clearCrosshairPosition();
              });
              hideGuideLine();
              setHoverIdx(null);
            }
            return;
          }

          const rawKey = String(param.time);
          const mappedIdx = chartKeyToIdx.get(rawKey);
          // 若鼠标悬停在盘中尚未收盘的右侧空白槽，自动吸附到最新一根有效分时点
          const effectiveIdx = mappedIdx !== undefined ? mappedIdx : safeBars.length - 1;
          const effectiveTime = chartTimes[effectiveIdx];
          const effectiveKey = String(effectiveTime);

          setHoverIdx((prev) => (prev === effectiveIdx ? prev : effectiveIdx));

          syncPanes.forEach((dstPane, dstIdx) => {
            if (dstIdx === srcIdx && mappedIdx !== undefined) return;
            const v = dstPane.valueByTime.get(effectiveKey);
            if (v !== undefined && Number.isFinite(v)) {
              dstPane.chart.setCrosshairPosition(v, effectiveTime, dstPane.series);
            } else {
              dstPane.chart.clearCrosshairPosition();
            }
          });

          showGuideLineAtTime(effectiveTime);
        } finally {
          syncingCrosshair = false;
        }
      });
    });

    // IND-05：主图点击交互式画线
    mainChart.subscribeClick((param) => {
      const tool = drawToolRef.current;
      if (tool === "none" || !param.time || !param.point) return;
      const idx = chartKeyToIdx.get(String(param.time));
      const px = primaryPriceSeries.coordinateToPrice(param.point.y);
      if (idx === undefined || px === null || !Number.isFinite(px)) return;

      const pt: DrawingPoint = { time: param.time, barIdx: idx, price: Number(px.toFixed(precision)) };
      if (tool === "hline" || tool === "avwap") {
        setDrawings((prev) => [...prev, { id: `${Date.now()}`, kind: tool, p1: pt }]);
        if (tool === "avwap") {
          const dtStr = String(safeBars[idx]?.time || "").slice(0, 10);
          setMeasureNote(`已锚定 Anchored VWAP（起点 ${dtStr} · ${formatPrice(pt.price, precision)}）`);
        } else {
          setMeasureNote(`水平线已画在 ${formatPrice(pt.price, precision)}，右侧可一键转为预警或止损止盈位`);
        }
        setDrawTool("none");
        return;
      }
      const p1 = pendingPointRef.current;
      if (!p1) {
        setPendingPoint(pt);
        setMeasureNote(`已锚定起点 ${formatPrice(pt.price, precision)}，请点击第二点完成绘制`);
      } else {
        if (tool === "measure") {
          const pct = p1.price > 0 ? ((pt.price - p1.price) / p1.price) * 100 : 0;
          const spanBars = Math.abs(pt.barIdx - p1.barIdx) + 1;
          setMeasureNote(
            `区间测尺：${formatPrice(p1.price, precision)} → ${formatPrice(pt.price, precision)}（${formatPct(pct)} · ${spanBars} 根K线）`
          );
        } else {
          setMeasureNote("");
        }
        setDrawings((prev) => [...prev, { id: `${Date.now()}`, kind: tool, p1, p2: pt }]);
        setPendingPoint(null);
        setDrawTool("none");
      }
    });

    // 初始视图：若当前标与周期存在已缩放区间则恢复，避免切换指标或刷新时强冲用户视野
    const rangeKey = `${symbol}|${period}`;
    const savedRange = savedRangeRef.current;
    if (
      savedRange &&
      savedRange.key === rangeKey &&
      !isIntraday &&
      Number.isFinite(savedRange.from) &&
      Number.isFinite(savedRange.to)
    ) {
      const r = { from: savedRange.from, to: savedRange.to };
      allCharts.forEach((ch) => ch.timeScale().setVisibleLogicalRange(r));
    } else if (!isIntraday && safeBars.length > 105) {
      const range = { from: safeBars.length - 100, to: safeBars.length + 3 };
      allCharts.forEach((ch) => ch.timeScale().setVisibleLogicalRange(range));
    } else if (isMinuteLine) {
      fitIntradayCharts();
    } else {
      allCharts.forEach((ch) => ch.timeScale().fitContent());
    }

    const rafId = window.requestAnimationFrame(equalizeRightAxisWidths);

    const observeTarget = stackWrapRef.current || mainRef.current;
    const observer = new ResizeObserver((entries) => {
      const boxW = entries[0]?.contentRect?.width ?? observeTarget?.clientWidth ?? 0;
      const nextW = Math.floor(boxW);
      if (nextW > 60) {
        allCharts.forEach((ch) => ch.applyOptions({ width: nextW }));
        equalizeRightAxisWidths();
      }
    });
    if (observeTarget) observer.observe(observeTarget);

    return () => {
      try {
        const curRange = mainChart.timeScale().getVisibleLogicalRange();
        if (curRange && !isIntraday) {
          savedRangeRef.current = { key: rangeKey, from: curRange.from, to: curRange.to };
        }
      } catch {
        // ignore
      }
      mainChartApiRef.current = null;
      primarySeriesRef.current = null;
      window.cancelAnimationFrame(rafId);
      syncByClientXRef.current = null;
      clearAllCrosshairsRef.current = null;
      hideGuideLine();
      observer.disconnect();
      allCharts.forEach((ch) => ch.remove());
    };
  }, [
    symbol,
    safeData,
    intradayAxisMeta,
    period,
    overlay,
    subChart,
    subChart2,
    precision,
    propPrevClose,
    upLimit,
    downLimit,
    events,
    themeKey,
    previewThemeTick,
    volMetric,
    highlightLimitCandles,
    showGaps,
    showTdSeq,
    showLargeOrderOverlay,
    largeOrderMinWan,
    largeOrderFlow,
    largeOrderTicks,
    enabledMas,
    unfilledGaps,
    divergences,
    drawings,
    overlayPlugins,
    enabledPluginOverlays,
    pluginById,
    tradeLevels?.avgCost,
    tradeLevels?.stopLoss,
    tradeLevels?.targetPrice,
    tradeLevels?.alertAbove,
    tradeLevels?.alertBelow,
  ]);

  // 独立轻量高度同步：拖拽分隔条直接调用 applyOptions({ height })，彻底告别每像素销毁重建 4 个画布
  useEffect(() => {
    if (mainChartApiRef.current) {
      mainChartApiRef.current.applyOptions({ height: mainHeight });
    }
  }, [mainHeight]);

  const startResizeMain = (e: React.MouseEvent) => {
    e.preventDefault();
    resizeCleanupRef.current?.();
    const startY = e.clientY;
    const startH = mainHeight;
    document.body.style.userSelect = "none";
    document.body.style.cursor = "row-resize";
    const onMove = (ev: MouseEvent) => {
      const next = Math.max(240, Math.min(580, startH + (ev.clientY - startY)));
      setMainHeight(next);
    };
    const cleanup = () => {
      document.body.style.userSelect = "";
      document.body.style.cursor = "";
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", cleanup);
      resizeCleanupRef.current = null;
    };
    resizeCleanupRef.current = cleanup;
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", cleanup);
  };

  const { safeBars, safeIndicators, safeCandleTags, safeVolFlags, eventMap } = safeData;
  const activeIdx =
    hoverIdx !== null && hoverIdx >= 0 && hoverIdx < safeBars.length
      ? hoverIdx
      : safeBars.length - 1;
  const activeBar = activeIdx >= 0 ? safeBars[activeIdx] : null;
  const prevClose =
    period === "1m"
      ? propPrevClose && propPrevClose > 0
        ? propPrevClose
        : intradayAxisMeta?.refPrev ?? 0
      : activeBar && activeIdx > 0
        ? safeBars[activeIdx - 1].close
        : propPrevClose && propPrevClose > 0
          ? propPrevClose
          : activeBar?.open ?? 0;
  const activeDiff = activeBar && prevClose > 0 ? activeBar.close - prevClose : 0;
  const activePct =
    activeBar && prevClose > 0 ? (activeDiff / prevClose) * 100 : 0;
  const barCls = trendClass(activePct);
  const hoveredEvent = activeBar ? eventMap.get(activeBar.time) : undefined;
  const activeCandleTag = activeIdx >= 0 ? safeCandleTags[activeIdx] : null;
  const activeVolFlag = activeIdx >= 0 ? safeVolFlags[activeIdx] : null;

  const indAt = (key: string) =>
    activeIdx >= 0 ? safeIndicators[key]?.[activeIdx] ?? null : null;
  const vwapAt = indAt("vwap");

  const renderSubReadout = (mode: SubIndicatorMode) => {
    if (mode === "macd") {
      return (
        <>
          <span style={{ color: livePalette.ma5 }}>DIF:{fmtInd(indAt("macd_dif"), 3)}</span>
          <span style={{ color: livePalette.ma10 }}>DEA:{fmtInd(indAt("macd_dea"), 3)}</span>
          <span className={trendClass(indAt("macd_hist"))}>
            MACD:{fmtInd(indAt("macd_hist"), 3)}
          </span>
        </>
      );
    }
    if (mode === "kdj") {
      return (
        <>
          <span style={{ color: livePalette.ma5 }}>K:{fmtInd(indAt("kdj_k"), 1)}</span>
          <span style={{ color: livePalette.ma10 }}>D:{fmtInd(indAt("kdj_d"), 1)}</span>
          <span style={{ color: livePalette.ma20 }}>J:{fmtInd(indAt("kdj_j"), 1)}</span>
        </>
      );
    }
    if (mode === "rsi") {
      return (
        <>
          <span style={{ color: livePalette.ma5 }}>RSI6:{fmtInd(indAt("rsi6"), 1)}</span>
          <span style={{ color: livePalette.ma10 }}>RSI12:{fmtInd(indAt("rsi12"), 1)}</span>
          <span style={{ color: livePalette.ma20 }}>RSI24:{fmtInd(indAt("rsi24"), 1)}</span>
        </>
      );
    }
    if (mode === "cci") {
      return <span className="text-accent">CCI14:{fmtInd(indAt("cci14"), 1)}</span>;
    }
    if (mode === "obv") {
      return (
        <>
          <span style={{ color: livePalette.ma5 }}>OBV:{fmtInd(indAt("obv"), 0)}</span>
          <span style={{ color: livePalette.ma20 }}>MAOBV30:{fmtInd(indAt("maobv30"), 0)}</span>
        </>
      );
    }
    if (mode === "wr") {
      return (
        <>
          <span style={{ color: livePalette.ma5 }}>WR10:{fmtInd(indAt("wr10"), 1)}</span>
          <span style={{ color: livePalette.ma20 }}>WR6:{fmtInd(indAt("wr6"), 1)}</span>
        </>
      );
    }
    if (mode === "squeeze") {
      const sq = indAt("squeeze_on");
      const mom = indAt("squeeze_mom");
      return (
        <>
          <span className={sq === 1 ? "font-semibold text-warn" : "text-muted"}>
            状态:{sq === 1 ? "压缩蓄力(ON)" : "已释放"}
          </span>
          <span className={trendClass(mom)}>动能:{fmtInd(mom, 3)}</span>
        </>
      );
    }
    if (mode === "mfi") {
      return (
        <>
          <span className="text-accent">MFI14:{fmtInd(indAt("mfi14"), 1)}</span>
          <span style={{ color: livePalette.ma20 }}>CMF20:{fmtInd(indAt("cmf20"), 3)}</span>
        </>
      );
    }
    if (mode === "rs") {
      const hasRs = safeIndicators.rs_line?.some((v) => v != null);
      if (!hasRs) {
        return (
          <span className="text-faint">
            {period !== "day"
              ? "RS 相对强度仅适用于个股日K周期"
              : "基准指数日线同步中或当前标的为指数"}
          </span>
        );
      }
      return (
        <>
          <span className="text-accent">RS:{fmtInd(indAt("rs_line"), 2)}</span>
          <span style={{ color: livePalette.ma20 }}>RS_MA20:{fmtInd(indAt("rs_ma20"), 2)}</span>
        </>
      );
    }
    if (mode.startsWith("plugin:")) {
      const pid = mode.slice("plugin:".length);
      const plg = pluginById.get(pid);
      if (!plg || plg.series_keys.length === 0) {
        return <span className="text-faint">插件指标暂无数据</span>;
      }
      return (
        <>
          {plg.series_keys.map((sKey, idx) => (
            <span
              key={sKey}
              className={idx === 0 ? "text-accent" : "text-muted"}
            >
              {shortPluginSeriesLabel(plg.plugin_id, sKey)}:{fmtInd(indAt(sKey), 3)}
            </span>
          ))}
        </>
      );
    }
    return (
      <>
        <span className="up">PDI:{fmtInd(indAt("dmi_pdi"), 1)}</span>
        <span className="down">MDI:{fmtInd(indAt("dmi_mdi"), 1)}</span>
        <span className="text-accent">ADX:{fmtInd(indAt("dmi_adx"), 1)}</span>
      </>
    );
  };
  return { period, overlay, subChart, subChart2, precision, upLimit, downLimit, events, unfilledGaps,
    divergences, refreshing, tradeLevels, onQuickLevelFromPrice, stackWrapRef, guideLineRef,
    mainRef, mainChartApiRef, primarySeriesRef, dragCleanupRef, volRef, subRef, sub2Ref,
    isPointerInsideStackRef, syncByClientXRef, clearAllCrosshairsRef, rightAxisW, setHoverIdx,
    volMetric, setVolMetric, highlightLimitCandles, setHighlightLimitCandles, showGaps,
    setShowGaps, showTdSeq, setShowTdSeq, showLargeOrderOverlay, setShowLargeOrderOverlay,
    largeOrderMinWan, setLargeOrderMinWan, hoverDragTarget, setHoverDragTarget, dragPreview,
    setDragPreview, dragPreviewRef, enabledMas, setEnabledMas, enabledPluginOverlays, setEnabledPluginOverlays,
    overlayPlugins, pluginById, drawTool, setDrawTool, setPendingPoint, drawings, setDrawings,
    measureNote, setMeasureNote, livePalette, intradayAxisMeta, startResizeMain, activeBar,
    activeDiff, activePct, barCls, hoveredEvent, activeCandleTag, activeVolFlag, indAt,
    vwapAt, renderSubReadout,
  } as const;
}
