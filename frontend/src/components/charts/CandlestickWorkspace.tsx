/**
 * TradingView Lightweight Charts 三窗格专业 K 线 / 分时 VWAP 工作台（v3.0 · IND-01 ~ 05）：
 * 1. 窗格 1（主图 ~56%）：K 线或分时 VWAP + 昨收基准虚线 + MA(5/10/20/30/60/120/250)/BOLL/EXPMA/BBI/SAR +
 *    A股涨停/炸板/跌停 K 线染色开关 + 未回补跳空缺口带 + 神奇九转(TD 1~9) + 5 种持久化画线工具；
 * 2. 窗格 2（独立量能窗格 ~18%）：VOL/AMT 成交量柱 + MAVOL5 / MAVOL10 双均量线 + 倍量柱/百日地量柱标记；
 * 3. 窗格 3（多维指标副图 ~26%，支持一键增开第 4 副图）：MACD / KDJ / RSI / CCI / OBV / WR / DMI + 自动顶底背离标记；
 * 4. 全部窗格时间轴与十字光标全同步，支持拖拽分隔条调节主图高度比例，100% 动态跟随 6 套主题与 3 种涨跌语义色。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import {
  createChart,
  LineStyle,
  type IChartApi,
  type ISeriesApi,
  type SeriesMarker,
  type SeriesType,
  type Time,
} from "lightweight-charts";
import {
  Anchor,
  GitCommitHorizontal,
  Loader2,
  Minus,
  Pencil,
  Ruler,
  SlidersHorizontal,
  Trash2,
  TrendingUp,
} from "lucide-react";
import { getChartTokens, getDynamicChartPalette } from "../../lib/chartTokens";
import { buildLwChartOptions } from "../../lib/lwChartOptions";
import { formatAmount, formatPct, formatPrice, trendClass } from "../../lib/format";
import { useSettings } from "../../stores/settings";
import type {
  KlineBar,
  KlineNewsEvent,
  KlinePeriod,
  PluginIndicatorMeta,
  TechnicalDivergence,
  UnfilledGapZone,
} from "../../types/market";

export type MainOverlayMode = "ma" | "boll" | "expma" | "bbi" | "sar" | "supertrend" | "none";
export type BuiltinSubIndicatorMode =
  | "macd"
  | "kdj"
  | "rsi"
  | "cci"
  | "obv"
  | "wr"
  | "dmi"
  | "squeeze"
  | "mfi"
  | "rs";
export type SubIndicatorMode = BuiltinSubIndicatorMode | `plugin:${string}`;
export type DrawingToolMode = "none" | "hline" | "ray" | "channel" | "fib" | "measure" | "avwap";

interface DrawingPoint {
  time: Time;
  barIdx: number;
  price: number;
}

interface SavedDrawing {
  id: string;
  kind: Exclude<DrawingToolMode, "none">;
  p1: DrawingPoint;
  p2?: DrawingPoint;
}

interface Props {
  symbol?: string;
  bars: KlineBar[];
  indicators: Record<string, Array<number | null>>;
  pluginIndicators?: PluginIndicatorMeta[];
  period?: KlinePeriod;
  overlay: MainOverlayMode;
  subChart: SubIndicatorMode;
  subChart2?: SubIndicatorMode | "none";
  precision?: number;
  prevClose?: number;
  upLimit?: number;
  downLimit?: number;
  events?: KlineNewsEvent[];
  volFlags?: Array<"double_vol" | "ground_vol" | null>;
  candleTags?: Array<"limit_up" | "broken_board" | "limit_down" | null>;
  tdSeq?: Array<number | null>;
  unfilledGaps?: UnfilledGapZone[];
  divergences?: TechnicalDivergence[];
  refreshing?: boolean;
}

const PERIOD_LABELS: Record<KlinePeriod, string> = {
  "1m": "分时 (含VWAP)",
  "5m": "5分钟",
  "15m": "15分钟",
  "30m": "30分钟",
  "60m": "60分钟",
  day: "日K",
  week: "周K",
  month: "月K",
};

const SUB_TITLES: Record<BuiltinSubIndicatorMode, string> = {
  macd: "MACD (12, 26, 9)",
  kdj: "KDJ (9, 3, 3)",
  rsi: "RSI (6, 12, 24)",
  cci: "CCI (14)",
  obv: "OBV / MAOBV30",
  wr: "WR (10, 6)",
  dmi: "DMI (14, 6)",
  squeeze: "TTM Squeeze (20)",
  mfi: "MFI(14) / CMF(20)",
  rs: "RS 相对强度 vs 基准",
};

function shortPluginSeriesLabel(pluginId: string, fullKey: string): string {
  const prefix = `ext_${pluginId}_`;
  return fullKey.startsWith(prefix) ? fullKey.slice(prefix.length).toUpperCase() : fullKey;
}

const ALL_MA_KEYS = ["ma5", "ma10", "ma20", "ma30", "ma60", "ma120", "ma250"] as const;
type MaKey = (typeof ALL_MA_KEYS)[number];

const FIB_RATIOS = [0, 0.236, 0.382, 0.5, 0.618, 1];
const INTRADAY_MARGIN_RATIO = 0.006;

function toChartTime(rawTime: string): Time {
  const s = rawTime.trim();
  if (s.length > 10 && (s.includes(" ") || s.includes("T"))) {
    const norm = s.replace("T", " ");
    const [datePart, timePart = "00:00"] = norm.split(" ");
    const [y, m, d] = datePart.split("-").map(Number);
    const [hh, mm, ss = 0] = timePart.split(":").map(Number);
    if (Number.isFinite(y) && Number.isFinite(m) && Number.isFinite(d)) {
      return Math.floor(Date.UTC(y, m - 1, d, hh || 0, mm || 0, ss || 0) / 1000) as Time;
    }
  }
  return s.slice(0, 10) as Time;
}

/** 生成 A 股单日标准 241 个连续竞价分钟标签（09:30~11:30 共 121 槽 + 13:01~15:00 共 120 槽） */
const CANONICAL_1M_HHMM: readonly string[] = (() => {
  const list: string[] = [];
  for (let mins = 9 * 60 + 30; mins <= 11 * 60 + 30; mins++) {
    list.push(`${String(Math.floor(mins / 60)).padStart(2, "0")}:${String(mins % 60).padStart(2, "0")}`);
  }
  for (let mins = 13 * 60 + 1; mins <= 15 * 60; mins++) {
    list.push(`${String(Math.floor(mins / 60)).padStart(2, "0")}:${String(mins % 60).padStart(2, "0")}`);
  }
  return list;
})();

/**
 * 构建带 WhitespaceData 占位的折线序列数据：
 * 当前置均线/指标为 null 或分时盘中后续时间槽未生成时，保留 `{ time }` 占位，
 * 确保主图与所有副图在日K/周K/月K/分钟K/分时下拥有完全一致的逻辑索引与像素级对齐。
 */
function buildLineData(
  allTimes: Time[],
  values?: Array<number | null>
): Array<{ time: Time; value: number } | { time: Time }> {
  if (!values) return [];
  return allTimes.map((time, i) => {
    const v = values[i];
    if (v !== null && v !== undefined && !Number.isNaN(v)) {
      return { time, value: v };
    }
    return { time };
  });
}

function buildValidValueMap(
  chartTimes: Time[],
  values?: Array<number | null>
): Map<string, number> {
  const m = new Map<string, number>();
  if (!values) return m;
  for (let i = 0; i < chartTimes.length; i++) {
    const v = values[i];
    if (v !== null && v !== undefined && !Number.isNaN(v)) {
      m.set(String(chartTimes[i]), v);
    }
  }
  return m;
}

function fmtInd(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return val.toFixed(digits);
}

function loadSavedDrawings(storageKey: string): SavedDrawing[] {
  if (!storageKey) return [];
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as SavedDrawing[];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

const EMPTY_PLUGIN_INDICATORS: PluginIndicatorMeta[] = [];
const EMPTY_EVENTS: KlineNewsEvent[] = [];
const EMPTY_VOL_FLAGS: NonNullable<Props["volFlags"]> = [];
const EMPTY_CANDLE_TAGS: NonNullable<Props["candleTags"]> = [];
const EMPTY_NUM_OR_NULL: Array<number | null> = [];
const EMPTY_GAPS: UnfilledGapZone[] = [];
const EMPTY_DIVERGENCES: TechnicalDivergence[] = [];

function compareChartTime(a: Time, b: Time): number {
  if (typeof a === "number" && typeof b === "number") return a - b;
  return String(a).localeCompare(String(b));
}

export function CandlestickWorkspace({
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
}: Props) {
  const stackWrapRef = useRef<HTMLDivElement | null>(null);
  const guideLineRef = useRef<HTMLDivElement | null>(null);
  const mainRef = useRef<HTMLDivElement | null>(null);
  const mainChartApiRef = useRef<IChartApi | null>(null);
  const savedRangeRef = useRef<{ key: string; from: number; to: number } | null>(null);
  const resizeCleanupRef = useRef<(() => void) | null>(null);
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
  const drawingStorageKey = symbol ? `alphapulse.drawings.${symbol}.${period}` : "";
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

  const themeKey = useSettings((s) => `${s.theme}-${s.quoteColorMode}`);
  const livePalette = useMemo(
    () => getDynamicChartPalette(getChartTokens()),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [themeKey]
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

    if (period === "1m" && indexed.length > 0) {
      // 严格按 A 股 241 分钟标准槽位对齐（09:30=槽0, 10:30=槽60, 11:30=槽120, 14:00=槽180, 15:00=槽240）
      const lastNormTime = indexed[indexed.length - 1].bar.time.replace("T", " ");
      const sessionDate = lastNormTime.slice(0, 10);
      const byHhMm = new Map<string, { bar: KlineBar; origIdx: number }>();

      for (const entry of indexed) {
        const normT = entry.bar.time.replace("T", " ");
        if (!normT.startsWith(sessionDate)) continue;
        const hhmm = normT.slice(11, 16);
        if (!hhmm || hhmm < "09:30" || hhmm > "15:00") continue;
        if (hhmm > "11:30" && hhmm < "13:00") continue;
        if (hhmm === "13:00") {
          // 13:00 午盘开盘点归并至 13:01 首分钟槽位，保持上/下午严格 121+120 对称比例
          const existing1301 = byHhMm.get("13:01");
          if (existing1301) {
            byHhMm.set("13:01", {
              origIdx: existing1301.origIdx,
              bar: {
                ...existing1301.bar,
                open: entry.bar.open,
                high: Math.max(entry.bar.high, existing1301.bar.high),
                low: Math.min(entry.bar.low, existing1301.bar.low),
                volume: entry.bar.volume + existing1301.bar.volume,
                amount: entry.bar.amount + existing1301.bar.amount,
              },
            });
          } else {
            byHhMm.set("13:01", {
              origIdx: entry.origIdx,
              bar: { ...entry.bar, time: `${sessionDate} 13:01` },
            });
          }
          continue;
        }
        byHhMm.set(hhmm, { bar: entry.bar, origIdx: entry.origIdx });
      }

      allTimeline = CANONICAL_1M_HHMM.map((hhmm) => toChartTime(`${sessionDate} ${hhmm}`));
      let lastSlotWithData = -1;
      for (let s = CANONICAL_1M_HHMM.length - 1; s >= 0; s--) {
        if (byHhMm.has(CANONICAL_1M_HHMM[s])) {
          lastSlotWithData = s;
          break;
        }
      }

      if (lastSlotWithData >= 0) {
        let firstKnownEntry: { bar: KlineBar; origIdx: number } | undefined;
        for (let s = 0; s <= lastSlotWithData; s++) {
          const hit = byHhMm.get(CANONICAL_1M_HHMM[s]);
          if (hit) {
            firstKnownEntry = hit;
            break;
          }
        }
        const slotOrigIndices: Array<number | null> = [];
        let prevCloseCarry = firstKnownEntry
          ? firstKnownEntry.bar.open > 0
            ? firstKnownEntry.bar.open
            : firstKnownEntry.bar.close
          : 0;

        for (let s = 0; s <= lastSlotWithData; s++) {
          const hhmm = CANONICAL_1M_HHMM[s];
          const ct = allTimeline[s];
          const hit = byHhMm.get(hhmm);
          if (hit) {
            prevCloseCarry = hit.bar.close;
            safeBars.push({ ...hit.bar, time: `${sessionDate} ${hhmm}` });
            slotOrigIndices.push(hit.origIdx);
          } else {
            safeBars.push({
              time: `${sessionDate} ${hhmm}`,
              open: prevCloseCarry,
              high: prevCloseCarry,
              low: prevCloseCarry,
              close: prevCloseCarry,
              volume: 0,
              amount: 0,
            });
            slotOrigIndices.push(null);
          }
          chartTimes.push(ct);
          chartKeyToIdx.set(String(ct), safeBars.length - 1);
        }

        for (const [k, arr] of Object.entries(indicators)) {
          let lastIndVal: number | null = null;
          safeIndicators[k] = slotOrigIndices.map((origIdx) => {
            if (origIdx !== null) {
              lastIndVal = arr[origIdx] ?? lastIndVal;
              return arr[origIdx] ?? null;
            }
            return k === "vwap" ? lastIndVal : null;
          });
        }
        safeVolFlags = slotOrigIndices.map((idx) => (idx !== null ? volFlags[idx] ?? null : null));
        safeCandleTags = slotOrigIndices.map((idx) => (idx !== null ? candleTags[idx] ?? null : null));
        safeTdSeq = slotOrigIndices.map((idx) => (idx !== null ? tdSeq[idx] ?? null : null));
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
  }, [bars, indicators, events, volFlags, candleTags, tdSeq, period]);

  // 同花顺规范分时对称坐标轴元数据（昨收严格居中 50%，涨停贴最顶边，跌停贴最底边，左价右涨跌幅）
  const intradayAxisMeta = useMemo(() => {
    if (period !== "1m" || safeData.safeBars.length === 0) return null;
    const { safeBars, safeIndicators } = safeData;
    const refPrev =
      propPrevClose && propPrevClose > 0
        ? propPrevClose
        : safeBars[0]?.open || safeBars[0]?.close || 0;
    if (refPrev <= 0) return null;

    let maxDev = 0;
    for (let i = 0; i < safeBars.length; i++) {
      const b = safeBars[i];
      maxDev = Math.max(
        maxDev,
        Math.abs(b.high - refPrev),
        Math.abs(b.low - refPrev),
        Math.abs(b.close - refPrev)
      );
      const vw = safeIndicators.vwap?.[i];
      if (vw != null && vw > 0 && vw >= refPrev * 0.7 && vw <= refPrev * 1.3) {
        maxDev = Math.max(maxDev, Math.abs(vw - refPrev));
      }
    }

    const hasLimits = Boolean(
      upLimit && downLimit && upLimit > refPrev && downLimit < refPrev
    );
    const limitHalf = hasLimits
      ? Math.max(upLimit! - refPrev, refPrev - downLimit!)
      : Number.POSITIVE_INFINITY;
    const minHalf = refPrev * 0.01;
    const snapToLimit = Boolean(hasLimits && maxDev >= limitHalf * 0.92);
    const half = snapToLimit
      ? limitHalf
      : Math.min(Math.max(maxDev, minHalf), limitHalf);

    const upper = refPrev + half;
    const lower = Math.max(0.01, refPrev - half);
    const topLabelPrice = snapToLimit && upLimit ? upLimit : upper;
    const bottomLabelPrice = snapToLimit && downLimit ? downLimit : lower;
    const topPct = ((topLabelPrice - refPrev) / refPrev) * 100;
    const bottomPct = ((bottomLabelPrice - refPrev) / refPrev) * 100;
    const midHalfPct = (half / refPrev) * 50;

    return {
      refPrev,
      upper,
      lower,
      half,
      snapToLimit,
      topLabelPrice,
      upperQuarterPrice: refPrev + half * 0.5,
      lowerQuarterPrice: refPrev - half * 0.5,
      bottomLabelPrice,
      topPct,
      midHalfPct,
      bottomPct,
    };
  }, [period, safeData, propPrevClose, upLimit, downLimit]);

  useEffect(() => {
    setHoverIdx(null);
  }, [safeData]);

  // 辅助渲染某个副图指标窗格（供窗格 3 与可选窗格 4 复用）
  useEffect(() => {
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
    const width = mainRef.current.clientWidth;

    const hasSub2 = subChart2 !== "none" && Boolean(sub2Ref.current);
    const mainChart: IChartApi = createChart(
      mainRef.current,
      buildLwChartOptions(width, mainHeight, isIntraday, {
        showTimeScale: false,
        showVertCrosshair: false,
        hideHorzGrid: isMinuteLine,
        hideRightAxisTicks: isMinuteLine,
      })
    );
    mainChartApiRef.current = mainChart;
    const volChart: IChartApi = createChart(
      volRef.current,
      buildLwChartOptions(width, 104, isIntraday, {
        showTimeScale: false,
        showVertCrosshair: false,
      })
    );
    const subChartApi: IChartApi = createChart(
      subRef.current,
      buildLwChartOptions(width, 146, isIntraday, {
        showTimeScale: !hasSub2,
        showVertCrosshair: false,
      })
    );
    const sub2ChartApi: IChartApi | null =
      hasSub2 && sub2Ref.current
        ? createChart(
            sub2Ref.current,
            buildLwChartOptions(width, 134, isIntraday, {
              showTimeScale: true,
              showVertCrosshair: false,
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

      // 先绘制暖金黄分时均价线（VWAP），再绘制纯白/高对比分时价格线使其始终压在均价线上方（指数无 VWAP 自动跳过）
      if (safeIndicators.vwap) {
        const cleanVwap = safeBars.map((b, i) => {
          const v = safeIndicators.vwap?.[i];
          if (v == null || v <= 0) return null;
          if (b.close > 0 && (v < b.close * 0.7 || v > b.close * 1.3)) return null;
          return v;
        });
        if (cleanVwap.some((v) => v != null)) {
          const vwapSeries = mainChart.addLineSeries({
            color: palette.vwap,
            lineWidth: 2,
            priceLineVisible: false,
            lastValueVisible: false,
            autoscaleInfoProvider: autoscaleFn,
          });
          vwapSeries.setData(buildLineData(allTimeline, cleanVwap));
        }
      }

      const priceLine = mainChart.addAreaSeries({
        lineColor: palette.intradayPrice,
        topColor: palette.intradayAreaTop,
        bottomColor: palette.intradayAreaBottom,
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: false,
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
            color: seq === 9 ? tokens.danger : seq === -9 ? tokens.ok : tokens.muted,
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
        return {
          time: t,
          value: volMetric === "amount" ? b.amount : Math.round(b.volume / 100),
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

    const mainValMap = new Map<string, number>();
    const volValMap = new Map<string, number>();
    for (let i = 0; i < safeBars.length; i++) {
      const tk = String(chartTimes[i]);
      mainValMap.set(tk, safeBars[i].close);
      volValMap.set(
        tk,
        volMetric === "amount" ? safeBars[i].amount : Math.round(safeBars[i].volume / 100)
      );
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
    };

    let syncingRange = false;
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

    const hideGuideLine = () => {
      if (guideLineRef.current) {
        guideLineRef.current.style.opacity = "0";
      }
    };

    const showGuideLineAtTime = (targetTime: Time) => {
      const coordX = mainChart.timeScale().timeToCoordinate(targetTime);
      const plotMaxW = mainChart.timeScale().width();
      if (
        guideLineRef.current &&
        coordX !== null &&
        coordX >= 0 &&
        (plotMaxW <= 0 || coordX <= plotMaxW)
      ) {
        guideLineRef.current.style.transform = `translate3d(${Math.round(coordX)}px, 0, 0)`;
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
      const plotMaxW = mainChart.timeScale().width();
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
    observer.observe(observeTarget);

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
    enabledMas,
    unfilledGaps,
    divergences,
    drawings,
    overlayPlugins,
    enabledPluginOverlays,
    pluginById,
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
        : 0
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

  return (
    <div className="panel relative overflow-hidden">
      {refreshing && (
        <div className="overlay-surface pointer-events-none absolute top-2 right-2 z-10 inline-flex items-center gap-1.5 px-2 py-0.5 text-2xs text-accent">
          <Loader2 className="h-3 w-3 animate-spin" />
          同步行情中…
        </div>
      )}

      {/* 窗格 1 顶部读数头：分时模式采用同花顺「时间 + 均价 + 数值 + 涨跌额 + 涨跌幅」规范，K线模式展示完整 OHLC */}
      <div className="panel-head flex-wrap gap-2 py-1.5">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs">
          <span className="panel-title">
            {period === "1m" && vwapAt == null ? "分时走势" : PERIOD_LABELS[period]}
          </span>
          {activeBar && period === "1m" && (
            <>
              <span className="num text-muted">
                时间{" "}
                {activeBar.time.length >= 16
                  ? `${activeBar.time.slice(5, 10)} ${activeBar.time.slice(11, 16)}`
                  : activeBar.time}
              </span>
              {vwapAt != null && (
                <span className="num" style={{ color: livePalette.vwap }}>
                  均价:{fmtInd(vwapAt, precision)}
                </span>
              )}
              <span className="num text-muted">
                数值:<strong className={`ml-0.5 font-semibold ${barCls}`}>{formatPrice(activeBar.close, precision)}</strong>
              </span>
              <span className={`num font-medium ${barCls}`}>
                {activeDiff > 0 ? "+" : ""}
                {activeDiff.toFixed(precision)}
              </span>
              <span className={`num font-semibold ${barCls}`}>{formatPct(activePct)}</span>
              {Boolean(intradayAxisMeta && upLimit && upLimit > 0) &&
                Math.abs(activeBar.close - upLimit!) <= (precision === 3 ? 0.001 : 0.01) && (
                  <span className="tag border-[var(--color-up)] text-2xs up">涨停</span>
                )}
              {Boolean(intradayAxisMeta && downLimit && downLimit > 0) &&
                Math.abs(activeBar.close - downLimit!) <= (precision === 3 ? 0.001 : 0.01) && (
                  <span className="tag border-[var(--color-down)] text-2xs down">跌停</span>
                )}
            </>
          )}
          {activeBar && period !== "1m" && (
            <>
              <span className="num text-muted">{activeBar.time}</span>
              <span className="num text-muted">
                开 <strong className="font-normal text-fg">{formatPrice(activeBar.open, precision)}</strong>
              </span>
              <span className="num text-muted">
                高 <strong className="font-normal up">{formatPrice(activeBar.high, precision)}</strong>
              </span>
              <span className="num text-muted">
                低 <strong className="font-normal down">{formatPrice(activeBar.low, precision)}</strong>
              </span>
              <span className="num text-muted">
                收 <strong className={`font-medium ${barCls}`}>{formatPrice(activeBar.close, precision)}</strong>
              </span>
              <span className={`num ${barCls}`}>
                {activeDiff > 0 ? "+" : ""}
                {activeDiff.toFixed(precision)}
              </span>
              <span className={`num font-medium ${barCls}`}>{formatPct(activePct)}</span>
              {activeCandleTag === "limit_up" && (
                <span className="tag border-accent text-2xs text-accent">涨停板</span>
              )}
              {activeCandleTag === "broken_board" && (
                <span className="tag border-[var(--color-warn)] text-2xs text-warn">炸板长上影</span>
              )}
              {activeCandleTag === "limit_down" && (
                <span className="tag border-[var(--color-down)] text-2xs down">跌停板</span>
              )}
            </>
          )}
        </div>

        {/* 均线/布林/EXPMA/BBI/SAR 或分时昨收/涨跌停实时参考 */}
        <div className="num flex flex-wrap items-center gap-2.5 text-2xs">
          {period === "1m" && intradayAxisMeta && (
            <>
              <span className="text-muted">
                昨收:{formatPrice(intradayAxisMeta.refPrev, precision)}
              </span>
              {upLimit != null && upLimit > 0 ? (
                <span className="up">涨停:{formatPrice(upLimit, precision)}</span>
              ) : null}
              {downLimit != null && downLimit > 0 ? (
                <span className="down">跌停:{formatPrice(downLimit, precision)}</span>
              ) : null}
            </>
          )}
          {period !== "1m" && overlay === "ma" && (
            <>
              {ALL_MA_KEYS.filter((k) => enabledMas[k]).map((k) => (
                <span
                  key={k}
                  style={{
                    color: livePalette[k] || livePalette.seriesSecondary,
                  }}
                >
                  {k.toUpperCase()}:{fmtInd(indAt(k), precision)}
                </span>
              ))}
            </>
          )}
          {period !== "1m" && overlay === "boll" && (
            <>
              <span style={{ color: livePalette.bollUpper }}>UP:{fmtInd(indAt("boll_upper"), precision)}</span>
              <span style={{ color: livePalette.bollMid }}>MID:{fmtInd(indAt("boll_mid"), precision)}</span>
              <span style={{ color: livePalette.bollLower }}>LOW:{fmtInd(indAt("boll_lower"), precision)}</span>
            </>
          )}
          {period !== "1m" && overlay === "expma" && (
            <>
              <span style={{ color: livePalette.ma5 }}>EXP12:{fmtInd(indAt("expma12"), precision)}</span>
              <span style={{ color: livePalette.ma20 }}>EXP50:{fmtInd(indAt("expma50"), precision)}</span>
            </>
          )}
          {period !== "1m" && overlay === "bbi" && (
            <span className="text-accent">BBI:{fmtInd(indAt("bbi"), precision)}</span>
          )}
          {period !== "1m" && overlay === "sar" && (
            <span className="text-accent">SAR:{fmtInd(indAt("sar"), precision)}</span>
          )}
          {period !== "1m" && overlay === "supertrend" && (
            <span className={indAt("supertrend_dir") === 1 ? "up" : "down"}>
              ST(10,3):{fmtInd(indAt("supertrend"), precision)}{" "}
              {indAt("supertrend_dir") === 1 ? "(多头)" : indAt("supertrend_dir") === -1 ? "(空头)" : ""}
            </span>
          )}
          {period !== "1m" &&
            overlayPlugins
              .filter((p) => enabledPluginOverlays[p.plugin_id])
              .flatMap((p) =>
                p.series_keys.map((sKey) => (
                  <span key={sKey} className="text-accent">
                    {shortPluginSeriesLabel(p.plugin_id, sKey)}:{fmtInd(indAt(sKey), precision)}
                  </span>
                ))
              )}
        </div>
      </div>

      {/* A 股增强开关 + 均线勾选 + IND-05 轻量画线工具栏 */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas/45 px-3 py-1 text-2xs">
        <div className="flex flex-wrap items-center gap-1.5">
          {period !== "1m" && overlay === "ma" && (
            <div className="flex flex-wrap items-center gap-1 pr-1.5 border-r border-line">
              {ALL_MA_KEYS.map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setEnabledMas((prev) => ({ ...prev, [k]: !prev[k] }))}
                  className={`rounded-[3px] px-1.5 py-0.5 transition-colors ${
                    enabledMas[k]
                      ? "bg-raised font-medium text-fg-strong"
                      : "text-faint hover:text-muted"
                  }`}
                >
                  {k.replace("ma", "")}
                </button>
              ))}
            </div>
          )}
          {period !== "1m" && overlayPlugins.length > 0 && (
            <div className="flex flex-wrap items-center gap-1 border-r border-line pr-1.5">
              {overlayPlugins.map((plg) => {
                const active = Boolean(enabledPluginOverlays[plg.plugin_id]);
                return (
                  <button
                    key={plg.plugin_id}
                    type="button"
                    onClick={() =>
                      setEnabledPluginOverlays((prev) => ({
                        ...prev,
                        [plg.plugin_id]: !prev[plg.plugin_id],
                      }))
                    }
                    className={`rounded-[3px] border px-1.5 py-0.5 transition-colors ${
                      active
                        ? "border-accent bg-accent-deep font-medium text-accent"
                        : "border-line bg-canvas text-muted hover:border-line-strong hover:text-fg"
                    }`}
                    title={`叠加技术指标插件：${plg.name}`}
                  >
                    +{plg.name}
                  </button>
                );
              })}
            </div>
          )}
          {period !== "1m" && (
            <>
              <button
                type="button"
                onClick={() => setHighlightLimitCandles((v) => !v)}
                className={`rounded-[3px] border px-1.5 py-0.5 transition-colors ${
                  highlightLimitCandles
                    ? "border-accent bg-accent-deep text-accent"
                    : "border-line text-muted hover:text-fg"
                }`}
                title="高亮历史涨停板(金红)、炸板长上影(紫)与跌停板(青)"
              >
                涨跌停染色
              </button>
              <button
                type="button"
                onClick={() => setShowGaps((v) => !v)}
                className={`rounded-[3px] border px-1.5 py-0.5 transition-colors ${
                  showGaps
                    ? "border-accent bg-accent-deep text-accent"
                    : "border-line text-muted hover:text-fg"
                }`}
                title="标出近120日未回补跳空缺口支撑/压力带"
              >
                未补缺口({unfilledGaps.length})
              </button>
              <button
                type="button"
                onClick={() => setShowTdSeq((v) => !v)}
                className={`rounded-[3px] border px-1.5 py-0.5 transition-colors ${
                  showTdSeq
                    ? "border-accent bg-accent-deep text-accent"
                    : "border-line text-muted hover:text-fg"
                }`}
                title="神奇九转 TD Sequential 1~9 衰竭拐点序列"
              >
                神奇九转
              </button>
            </>
          )}
        </div>

        {/* IND-05 5 大画线工具 */}
        <div className="flex flex-wrap items-center gap-1">
          <span className="mr-0.5 inline-flex items-center gap-0.5 text-faint">
            <Pencil className="h-3 w-3" />
            画线:
          </span>
          {(
            [
              ["hline", "水平线", Minus],
              ["avwap", "锚定VWAP", Anchor],
              ["ray", "趋势线", TrendingUp],
              ["channel", "通道", SlidersHorizontal],
              ["fib", "黄金分割", GitCommitHorizontal],
              ["measure", "测尺", Ruler],
            ] as const
          ).map(([id, label, Icon]) => {
            const active = drawTool === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => {
                  setDrawTool(active ? "none" : id);
                  setPendingPoint(null);
                  setMeasureNote(active ? "" : `画线模式「${label}」：请在K线图点击锚点`);
                }}
                className={`inline-flex items-center gap-0.5 rounded-[3px] border px-1.5 py-0.5 transition-colors ${
                  active
                    ? "border-accent bg-accent-deep font-medium text-accent"
                    : "border-line bg-panel text-muted hover:border-line-strong hover:text-fg"
                }`}
              >
                <Icon className="h-2.5 w-2.5" />
                {label}
              </button>
            );
          })}
          {drawings.length > 0 && (
            <button
              type="button"
              onClick={() => {
                setDrawings([]);
                setPendingPoint(null);
                setMeasureNote("");
              }}
              className="inline-flex items-center gap-0.5 rounded-[3px] border border-line px-1.5 py-0.5 text-faint hover:border-[var(--color-danger)] hover:text-danger"
              title="清空当前标的保存的全部画线"
            >
              <Trash2 className="h-2.5 w-2.5" />
              清({drawings.length})
            </button>
          )}
        </div>
      </div>

      {(measureNote || hoveredEvent) && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas px-3 py-1 text-xs">
          <span className="truncate text-accent">
            {measureNote ||
              (hoveredEvent
                ? `[${hoveredEvent.importance}级·${hoveredEvent.source}] ${hoveredEvent.title}`
                : "")}
          </span>
          {hoveredEvent && !measureNote && (
            <span className="num shrink-0 text-faint">{hoveredEvent.time}</span>
          )}
        </div>
      )}

      {/* 多窗格贯通式十字线包裹容器（一条实线游标从主图顶沿无断层直贯全部副图，分时/日K/周K/月K/分钟K全周期通用） */}
      <div
        ref={stackWrapRef}
        onMouseEnter={() => {
          isPointerInsideStackRef.current = true;
        }}
        onMouseMove={(e) => {
          isPointerInsideStackRef.current = true;
          const target = e.target as HTMLElement | null;
          // 当鼠标经过窗格间标题栏或分隔条（非 canvas）时，平滑接管垂直贯通线与全副图数值同步
          if (!target || target.tagName !== "CANVAS") {
            syncByClientXRef.current?.(e.clientX);
          }
        }}
        onMouseLeave={() => {
          isPointerInsideStackRef.current = false;
          if (clearAllCrosshairsRef.current) {
            clearAllCrosshairsRef.current();
          } else {
            if (guideLineRef.current) guideLineRef.current.style.opacity = "0";
            setHoverIdx(null);
          }
        }}
        className="relative w-full min-w-0 overflow-hidden select-none"
      >
        <div
          ref={guideLineRef}
          aria-hidden="true"
          style={{
            borderLeftColor: livePalette.crosshair,
            opacity: 0,
            bottom: 24,
          }}
          className="pointer-events-none absolute top-0 left-0 z-[7] w-0 border-l border-solid"
        />

        {/* 窗格 1：主图画布 + 同花顺分时内嵌对称网格与「左价右幅」五档刻度 */}
        <div className="relative w-full min-w-0 overflow-hidden">
          <div
            ref={mainRef}
            className={`w-full min-w-0 overflow-hidden ${drawTool !== "none" ? "cursor-crosshair" : ""}`}
          />
          {period === "1m" && intradayAxisMeta && (
            <div
              aria-hidden="true"
              style={{ right: rightAxisW }}
              className="num pointer-events-none absolute inset-y-0 left-0 z-[4] text-[11px]"
            >
              {/* 上四分位与下四分位对称细网格线 + 正中 50% 昨收基准虚线 */}
              <div
                style={{
                  top: `${(INTRADAY_MARGIN_RATIO + (1 - 2 * INTRADAY_MARGIN_RATIO) * 0.25) * 100}%`,
                  borderTopColor: livePalette.gridLine,
                }}
                className="absolute inset-x-0 border-t"
              />
              <div
                style={{
                  top: "50%",
                  borderTopColor: "var(--color-line-strong)",
                }}
                className="absolute inset-x-0 border-t border-dashed"
              />
              <div
                style={{
                  top: `${(INTRADAY_MARGIN_RATIO + (1 - 2 * INTRADAY_MARGIN_RATIO) * 0.75) * 100}%`,
                  borderTopColor: livePalette.gridLine,
                }}
                className="absolute inset-x-0 border-t"
              />

              {/* 顶沿：涨停/日内对称上轨（左价 · 右涨幅，置于顶沿涨停线正下方避免穿字） */}
              <div className="absolute inset-x-1.5 top-[6px] flex items-center justify-between leading-none">
                <span className="rounded-[2px] bg-panel/80 px-1 py-0.5 font-medium up">
                  {formatPrice(intradayAxisMeta.topLabelPrice, precision)}
                </span>
                <span className="rounded-[2px] bg-panel/80 px-1 py-0.5 font-medium up">
                  +{intradayAxisMeta.topPct.toFixed(2)}%
                </span>
              </div>

              {/* 上半区中位（+1/2 幅度） */}
              <div
                style={{
                  top: `${(INTRADAY_MARGIN_RATIO + (1 - 2 * INTRADAY_MARGIN_RATIO) * 0.25) * 100}%`,
                }}
                className="absolute inset-x-1.5 -translate-y-1/2 flex items-center justify-between text-2xs leading-none opacity-80"
              >
                <span className="rounded-[2px] bg-panel/75 px-1 up">
                  {formatPrice(intradayAxisMeta.upperQuarterPrice, precision)}
                </span>
                <span className="rounded-[2px] bg-panel/75 px-1 up">
                  +{intradayAxisMeta.midHalfPct.toFixed(2)}%
                </span>
              </div>

              {/* 正中 50%：昨收中轴（左昨收价 · 右 0.00%） */}
              <div className="absolute inset-x-1.5 top-1/2 -translate-y-1/2 flex items-center justify-between leading-none">
                <span className="rounded-[2px] bg-panel/85 px-1 text-muted">
                  {formatPrice(intradayAxisMeta.refPrev, precision)}
                </span>
                <span className="rounded-[2px] bg-panel/85 px-1 text-muted">0.00%</span>
              </div>

              {/* 下半区中位（-1/2 幅度） */}
              <div
                style={{
                  top: `${(INTRADAY_MARGIN_RATIO + (1 - 2 * INTRADAY_MARGIN_RATIO) * 0.75) * 100}%`,
                }}
                className="absolute inset-x-1.5 -translate-y-1/2 flex items-center justify-between text-2xs leading-none opacity-80"
              >
                <span className="rounded-[2px] bg-panel/75 px-1 down">
                  {formatPrice(intradayAxisMeta.lowerQuarterPrice, precision)}
                </span>
                <span className="rounded-[2px] bg-panel/75 px-1 down">
                  -{intradayAxisMeta.midHalfPct.toFixed(2)}%
                </span>
              </div>

              {/* 底沿：跌停/日内对称下轨（左价 · 右跌幅，置于底沿跌停线正上方避免穿字） */}
              <div className="absolute inset-x-1.5 bottom-[6px] flex items-center justify-between leading-none">
                <span className="rounded-[2px] bg-panel/80 px-1 py-0.5 font-medium down">
                  {formatPrice(intradayAxisMeta.bottomLabelPrice, precision)}
                </span>
                <span className="rounded-[2px] bg-panel/80 px-1 py-0.5 font-medium down">
                  {intradayAxisMeta.bottomPct.toFixed(2)}%
                </span>
              </div>
            </div>
          )}
        </div>

        {/* 分时专属同花顺式开休市关键时间刻度带（09:30 · 11:30/13:00 · 15:00） */}
        {period === "1m" && (
          <div
            style={{ paddingRight: rightAxisW }}
            className="num flex items-center justify-between border-t border-line bg-panel px-1.5 py-0.5 text-2xs text-faint"
          >
            <span>09:30</span>
            <span>10:30</span>
            <span>11:30/13:00</span>
            <span>14:00</span>
            <span>15:00</span>
          </div>
        )}

        {/* 可拖拽主/量能窗格分隔条 */}
        <div
          role="separator"
          aria-orientation="horizontal"
          title="按住上下拖拽调节主图高度"
          onMouseDown={startResizeMain}
          className="h-1 cursor-row-resize border-y border-line bg-canvas/70 transition-colors hover:bg-accent/40"
        />

        {/* 窗格 2：独立量能窗格头 + 画布（分时量 / VOL 成交量 + MAVOL5/10 + 倍量/地量） */}
        <div className="panel-head py-1">
          <div className="flex items-center gap-2">
            <span className="panel-meta">{period === "1m" ? "分时量" : "量能"}</span>
            <button
              type="button"
              onClick={() => setVolMetric((v) => (v === "volume" ? "amount" : "volume"))}
              className="rounded-[3px] border border-line bg-canvas px-1.5 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
            >
              {volMetric === "volume" ? "VOL 成交量" : "AMT 成交额"}
            </button>
            {period !== "1m" && activeVolFlag === "double_vol" && (
              <span className="tag border-accent text-2xs text-accent">倍量阳柱</span>
            )}
            {period !== "1m" && activeVolFlag === "ground_vol" && (
              <span className="tag border-line-strong text-2xs text-muted">百日地量</span>
            )}
          </div>
          <div className="num flex flex-wrap items-center gap-3 text-2xs">
            {activeBar && period === "1m" && (
              <>
                <span className={barCls}>现手:{(activeBar.volume / 100).toFixed(0)}手</span>
                <span className="text-fg">额:{formatAmount(activeBar.amount)}</span>
              </>
            )}
            {activeBar && period !== "1m" && (
              <span className="text-fg">
                {volMetric === "amount"
                  ? `额:${formatAmount(activeBar.amount)}`
                  : `量:${(activeBar.volume / 100).toFixed(0)}手`}
              </span>
            )}
            {volMetric === "volume" && period !== "1m" && (
              <>
                <span style={{ color: livePalette.ma5 }}>
                  MAV5:{indAt("mavol5") != null ? `${(indAt("mavol5")! / 100).toFixed(0)}手` : "—"}
                </span>
                <span style={{ color: livePalette.ma10 }}>
                  MAV10:{indAt("mavol10") != null ? `${(indAt("mavol10")! / 100).toFixed(0)}手` : "—"}
                </span>
              </>
            )}
          </div>
        </div>
        <div ref={volRef} className="w-full" />

        {/* 窗格 3：主副图指标 */}
        <div className="panel-head border-t border-line py-1">
          <div className="flex items-center gap-2">
            <span className="panel-meta">
              {subChart.startsWith("plugin:")
                ? `插件 · ${pluginById.get(subChart.slice("plugin:".length))?.name || subChart}`
                : SUB_TITLES[subChart as BuiltinSubIndicatorMode]}
            </span>
            {divergences
              .filter((d) => d.indicator === subChart)
              .slice(-1)
              .map((d) => (
                <span
                  key={`${d.indicator}-${d.end_time}`}
                  className={`tag text-2xs ${
                    d.kind === "bottom"
                      ? "border-[var(--color-up)] up"
                      : "border-[var(--color-warn)] text-warn"
                  }`}
                >
                  {d.label} ({d.end_time.slice(5)})
                </span>
              ))}
          </div>
          <div className="num flex items-center gap-3 text-2xs">{renderSubReadout(subChart)}</div>
        </div>
        <div ref={subRef} className="w-full" />

        {/* 窗格 4（可选第二副图） */}
        {subChart2 !== "none" && (
          <>
            <div className="panel-head border-t border-line py-1">
              <span className="panel-meta">
                副图2 ·{" "}
                {subChart2.startsWith("plugin:")
                  ? `插件 · ${pluginById.get(subChart2.slice("plugin:".length))?.name || subChart2}`
                  : SUB_TITLES[subChart2 as BuiltinSubIndicatorMode]}
              </span>
              <div className="num flex items-center gap-3 text-2xs">
                {renderSubReadout(subChart2)}
              </div>
            </div>
            <div ref={sub2Ref} className="w-full" />
          </>
        )}
      </div>
    </div>
  );
}
