import { type Time } from "lightweight-charts";
import type {
  IntradayTickItem,
  IntradayTicksResponse,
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

export interface TradePriceLevels {
  avgCost?: number | null;
  stopLoss?: number | null;
  targetPrice?: number | null;
  alertAbove?: number | null;
  alertBelow?: number | null;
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
  tradeLevels?: TradePriceLevels;
  largeOrderFlow?: IntradayTicksResponse["large_flow_curve"];
  largeOrderTicks?: IntradayTickItem[];
  onQuickLevelFromPrice?: (
    kind: "entry" | "stop_loss" | "target_price" | "alert_above" | "alert_below",
    price: number
  ) => void;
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

export { type DrawingPoint, type SavedDrawing, type Props, PERIOD_LABELS, SUB_TITLES, shortPluginSeriesLabel, ALL_MA_KEYS, type MaKey, FIB_RATIOS, toChartTime, buildLineData, buildValidValueMap, fmtInd, loadSavedDrawings, EMPTY_PLUGIN_INDICATORS, EMPTY_EVENTS, EMPTY_VOL_FLAGS, EMPTY_CANDLE_TAGS, EMPTY_NUM_OR_NULL, EMPTY_GAPS, EMPTY_DIVERGENCES, compareChartTime };
