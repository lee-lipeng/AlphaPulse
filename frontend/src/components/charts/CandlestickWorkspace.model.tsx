import { useEffect, useMemo, useRef, useState } from "react";
import { type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { getChartTokens, getDynamicChartPalette } from "../../lib/chartTokens";
import {
  CANONICAL_1M_HHMM,
  computeIntradayAxisMeta,
  INTRADAY_MARGIN_RATIO,
  normalizeIntraday1mBars,
} from "../../lib/intradayChart";
import { getThemeSignature, useSettings } from "../../stores/settings";
import type { KlineBar, KlineNewsEvent } from "../../types/market";
import {
  type DrawingToolMode,
  type DrawingPoint,
  type SavedDrawing,
  type Props,
  type MaKey,
  toChartTime,
  loadSavedDrawings,
  EMPTY_PLUGIN_INDICATORS,
  EMPTY_EVENTS,
  EMPTY_VOL_FLAGS,
  EMPTY_CANDLE_TAGS,
  EMPTY_NUM_OR_NULL,
  EMPTY_GAPS,
  EMPTY_DIVERGENCES,
  compareChartTime,
} from "./CandlestickWorkspace.shared";

export function useChartModel({
  symbol = "",
  bars,
  indicators,
  pluginIndicators = EMPTY_PLUGIN_INDICATORS,
  period = "day",
  overlay,
  subChart,
  subChart2 = "none",
  precision = 2,
  prevClose: propPrevClose,
  upLimit,
  downLimit,
  events = EMPTY_EVENTS,
  volFlags = EMPTY_VOL_FLAGS,
  candleTags = EMPTY_CANDLE_TAGS,
  tdSeq = EMPTY_NUM_OR_NULL,
  unfilledGaps = EMPTY_GAPS,
  divergences = EMPTY_DIVERGENCES,
  refreshing = false,
  tradeLevels,
  largeOrderFlow,
  largeOrderTicks,
  onQuickLevelFromPrice,
}: Props) {
  const stackWrapRef = useRef<HTMLDivElement | null>(null);
  const guideLineRef = useRef<HTMLDivElement | null>(null);
  const mainRef = useRef<HTMLDivElement | null>(null);
  const mainChartApiRef = useRef<IChartApi | null>(null);
  const primarySeriesRef = useRef<ISeriesApi<"Candlestick"> | ISeriesApi<"Area"> | null>(null);
  const savedRangeRef = useRef<{ key: string; from: number; to: number } | null>(null);
  const resizeCleanupRef = useRef<(() => void) | null>(null);
  const dragCleanupRef = useRef<(() => void) | null>(null);
  const volRef = useRef<HTMLDivElement | null>(null);
  const subRef = useRef<HTMLDivElement | null>(null);
  const sub2Ref = useRef<HTMLDivElement | null>(null);
  const [previewThemeTick, setPreviewThemeTick] = useState(0);

  useEffect(() => {
    const onTheme = () => setPreviewThemeTick((v) => v + 1);
    window.addEventListener("alphapulse:theme-change", onTheme);
    return () => {
      window.removeEventListener("alphapulse:theme-change", onTheme);
      resizeCleanupRef.current?.();
      dragCleanupRef.current?.();
    };
  }, []);
  const isPointerInsideStackRef = useRef<boolean>(false);
  const syncByClientXRef = useRef<((clientX: number) => void) | null>(null);
  const clearAllCrosshairsRef = useRef<(() => void) | null>(null);
  const [rightAxisW, setRightAxisW] = useState<number>(74);

  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [volMetric, setVolMetric] = useState<"volume" | "amount">("volume");
  const [highlightLimitCandles, setHighlightLimitCandles] = useState(true);
  const [showGaps, setShowGaps] = useState(true);
  const [showTdSeq, setShowTdSeq] = useState(false);
  // 分时主动大单净流曲线 + 单笔大单买卖气球叠加（仅 1m 分时生效）
  const [showLargeOrderOverlay, setShowLargeOrderOverlay] = useState(true);
  const [largeOrderMinWan, setLargeOrderMinWan] = useState<50 | 100>(50);
  // 画布上直接鼠标拖拽水平线 / 止损线 / 止盈线态
  const [hoverDragTarget, setHoverDragTarget] = useState<{
    kind: "hline" | "stop_loss" | "target_price";
    drawingId?: string;
    label: string;
    price: number;
  } | null>(null);
  const [dragPreview, setDragPreview] = useState<{
    kind: "hline" | "stop_loss" | "target_price";
    drawingId?: string;
    label: string;
    price: number;
    y: number;
  } | null>(null);
  const dragPreviewRef = useRef<typeof dragPreview>(null);
  dragPreviewRef.current = dragPreview;
  const [enabledMas, setEnabledMas] = useState<Record<MaKey, boolean>>({
    ma5: true,
    ma10: true,
    ma20: true,
    ma30: false,
    ma60: true,
    ma120: false,
    ma250: false,
  });
  const [enabledPluginOverlays, setEnabledPluginOverlays] = useState<Record<string, boolean>>({});
  const overlayPlugins = useMemo(
    () => pluginIndicators.filter((p) => p.overlay && p.series_keys.length > 0),
    [pluginIndicators]
  );
  const pluginById = useMemo(
    () => new Map(pluginIndicators.map((p) => [p.plugin_id, p])),
    [pluginIndicators]
  );

  // 窗格 1 高度支持鼠标拖拽调节
  const [mainHeight, setMainHeight] = useState<number>(() =>
    Math.min(440, Math.max(300, Math.round((typeof window !== "undefined" ? window.innerHeight : 900) * 0.4)))
  );

  // IND-05 轻量画线工具与按 symbol+period 本地持久化
  const drawingStorageKey = symbol ? `alphapulse.v1.drawings.${symbol}.${period}` : "";
  const [drawTool, setDrawTool] = useState<DrawingToolMode>("none");
  const [pendingPoint, setPendingPoint] = useState<DrawingPoint | null>(null);
  const [drawings, setDrawings] = useState<SavedDrawing[]>(() =>
    loadSavedDrawings(drawingStorageKey)
  );
  const [measureNote, setMeasureNote] = useState<string>("");

  const drawToolRef = useRef<DrawingToolMode>(drawTool);
  const pendingPointRef = useRef<DrawingPoint | null>(pendingPoint);
  drawToolRef.current = drawTool;
  pendingPointRef.current = pendingPoint;

  useEffect(() => {
    setDrawings(loadSavedDrawings(drawingStorageKey));
    setPendingPoint(null);
    setMeasureNote("");
  }, [drawingStorageKey]);

  useEffect(() => {
    if (!drawingStorageKey) return;
    try {
      window.localStorage.setItem(drawingStorageKey, JSON.stringify(drawings));
    } catch {
      // ignore
    }
  }, [drawingStorageKey, drawings]);

  const themeKey = useSettings(getThemeSignature);
  const livePalette = useMemo(
    () => getDynamicChartPalette(getChartTokens()),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [themeKey, previewThemeTick]
  );

  const safeData = useMemo(() => {
    const safeBars: KlineBar[] = [];
    const chartTimes: Time[] = [];
    const safeIndicators: Record<string, Array<number | null>> = {};
    const chartKeyToIdx = new Map<string, number>();

    const indexed = bars.map((bar, origIdx) => {
      const ct = toChartTime(bar.time);
      return { bar, origIdx, ct, key: String(ct) };
    });
    indexed.sort((a, b) => compareChartTime(a.ct, b.ct));

    let allTimeline: Time[] = [];
    let safeVolFlags: Array<"double_vol" | "ground_vol" | null> = [];
    let safeCandleTags: Array<"limit_up" | "broken_board" | "limit_down" | null> = [];
    let safeTdSeq: Array<number | null> = [];

    if (period === "1m" && bars.length > 0) {
      // 严格按 A 股 241 分钟标准槽位对齐（09:30=槽0, 10:30=槽60, 11:30=槽120, 14:00=槽180, 15:00=槽240）
      const normalized = normalizeIntraday1mBars(bars, indicators.vwap, propPrevClose);
      if (normalized.sessionDate && normalized.bars.length > 0) {
        allTimeline = CANONICAL_1M_HHMM.map((hhmm) =>
          toChartTime(`${normalized.sessionDate} ${hhmm}`)
        );
        for (let s = 0; s < normalized.bars.length; s++) {
          const ct = allTimeline[s];
          safeBars.push(normalized.bars[s]);
          chartTimes.push(ct);
          chartKeyToIdx.set(String(ct), s);
        }
        for (const [k, arr] of Object.entries(indicators)) {
          if (k === "vwap") {
            safeIndicators[k] = normalized.cleanVwap;
            continue;
          }
          safeIndicators[k] = normalized.slotOrigIndices.map((origIdx) =>
            origIdx !== null ? arr[origIdx] ?? null : null
          );
        }
        safeVolFlags = normalized.slotOrigIndices.map((idx) =>
          idx !== null ? volFlags[idx] ?? null : null
        );
        safeCandleTags = normalized.slotOrigIndices.map((idx) =>
          idx !== null ? candleTags[idx] ?? null : null
        );
        safeTdSeq = normalized.slotOrigIndices.map((idx) =>
          idx !== null ? tdSeq[idx] ?? null : null
        );
      }
    } else {
      const seen = new Set<string>();
      const keptIndices: number[] = [];
      for (const entry of indexed) {
        if (!seen.has(entry.key)) {
          seen.add(entry.key);
          chartKeyToIdx.set(entry.key, safeBars.length);
          safeBars.push(entry.bar);
          chartTimes.push(entry.ct);
          keptIndices.push(entry.origIdx);
        }
      }
      for (const [k, arr] of Object.entries(indicators)) {
        safeIndicators[k] = keptIndices.map((idx) => arr[idx] ?? null);
      }
      safeVolFlags = keptIndices.map((idx) => volFlags[idx] ?? null);
      safeCandleTags = keptIndices.map((idx) => candleTags[idx] ?? null);
      safeTdSeq = keptIndices.map((idx) => tdSeq[idx] ?? null);
      allTimeline = [...chartTimes];
    }

    const rawSeenDates = new Set(safeBars.map((b) => b.time));
    const eventMap = new Map<string, KlineNewsEvent>();
    for (const ev of events) {
      if (rawSeenDates.has(ev.time) && !eventMap.has(ev.time)) {
        eventMap.set(ev.time, ev);
      }
    }

    return {
      safeBars,
      chartTimes,
      allTimeline,
      safeIndicators,
      safeVolFlags,
      safeCandleTags,
      safeTdSeq,
      chartKeyToIdx,
      rawSeenDates,
      eventMap,
    };
  }, [bars, indicators, events, volFlags, candleTags, tdSeq, period, propPrevClose]);

  // 同花顺规范分时对称坐标轴元数据（昨收严格居中 50%，涨停贴最顶边，跌停贴最底边，左价右涨跌幅）
  const intradayAxisMeta = useMemo(() => {
    if (period !== "1m" || safeData.safeBars.length === 0) return null;
    return computeIntradayAxisMeta({
      bars: safeData.safeBars,
      cleanVwap: safeData.safeIndicators.vwap,
      prevClose: propPrevClose,
      upLimit,
      downLimit,
      marginRatio: INTRADAY_MARGIN_RATIO,
    });
  }, [period, safeData, propPrevClose, upLimit, downLimit]);

  useEffect(() => {
    setHoverIdx(null);
  }, [safeData]);
  return { symbol, indicators, period, overlay, subChart, subChart2, precision, propPrevClose, upLimit,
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
  } as const;
}
