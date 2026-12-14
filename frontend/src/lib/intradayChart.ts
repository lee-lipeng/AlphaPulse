/**
 * A 股盘中分时图共享数据归一化与对称坐标轴计算工具：
 * - 统一服务于主工作台 CandlestickWorkspace (Lightweight Charts) 与速览浮窗 MiniIntradayChart (ECharts)；
 * - 严格按 A 股连续竞价 241 个标准分钟槽位（09:30~11:30 共 121 槽 + 13:01~15:00 共 120 槽）对齐；
 * - 正确合并 13:00 午盘开盘点与 13:01 首分钟槽位，支持盘中任意时刻（含 09:30 单点）、涨跌停贴边、
 *   20cm/30cm 地天板 VWAP 保留以及无涨跌幅限制新股（+100%+）动态坐标。
 */

import type { KlineBar } from "../types/market";

/** A 股单日标准 241 个连续竞价分钟标签（09:30=槽0, 10:30=槽60, 11:30=槽120, 14:00=槽180, 15:00=槽240） */
export const CANONICAL_1M_HHMM: readonly string[] = (() => {
  const list: string[] = [];
  for (let mins = 9 * 60 + 30; mins <= 11 * 60 + 30; mins++) {
    list.push(`${String(Math.floor(mins / 60)).padStart(2, "0")}:${String(mins % 60).padStart(2, "0")}`);
  }
  for (let mins = 13 * 60 + 1; mins <= 15 * 60; mins++) {
    list.push(`${String(Math.floor(mins / 60)).padStart(2, "0")}:${String(mins % 60).padStart(2, "0")}`);
  }
  return list;
})();

/** 分时主图上下边缘留白比例（确保涨停/跌停线贴边清晰且不被容器裁切） */
export const INTRADAY_MARGIN_RATIO = 0.012;

export interface NormalizedIntradayResult {
  sessionDate: string;
  /** 已发生的连续槽位（长度 0 ~ 241，严格对应 CANONICAL_1M_HHMM[0..lastSlotWithData]） */
  bars: KlineBar[];
  /** 每个槽位对应的原始 bars 数组下标（缺失分钟自动平推时为 null） */
  slotOrigIndices: Array<number | null>;
  /** 经当日价格区间校准后的分时均价线（仅包含有效且合理的 VWAP 值） */
  cleanVwap: Array<number | null>;
}

export interface IntradayAxisMeta {
  refPrev: number;
  upper: number;
  lower: number;
  half: number;
  snapToLimit: boolean;
  /** 昨收中轴在绘图区中的顶部百分比位置（正常对称时严格为 50） */
  prevLinePct: number;
  /** 上四分位与下四分位在绘图区中的顶部百分比位置 */
  upperQuarterPct: number;
  lowerQuarterPct: number;
  topLabelPrice: number;
  upperQuarterPrice: number;
  lowerQuarterPrice: number;
  bottomLabelPrice: number;
  topPct: number;
  upperQuarterPctChg: number;
  lowerQuarterPctChg: number;
  bottomPct: number;
}

function mergeIntradaySlot(
  earlier: { bar: KlineBar; origIdx: number },
  later: { bar: KlineBar; origIdx: number },
  targetTime: string
): { bar: KlineBar; origIdx: number } {
  const openPx = earlier.bar.open > 0 ? earlier.bar.open : later.bar.open;
  const highCandidates = [earlier.bar.high, later.bar.high].filter((v) => v > 0);
  const lowCandidates = [earlier.bar.low, later.bar.low].filter((v) => v > 0);
  const closePx = later.bar.close > 0 ? later.bar.close : earlier.bar.close;
  return {
    origIdx: later.origIdx,
    bar: {
      time: targetTime,
      open: openPx || closePx,
      high: highCandidates.length > 0 ? Math.max(...highCandidates) : closePx,
      low: lowCandidates.length > 0 ? Math.min(...lowCandidates) : closePx,
      close: closePx,
      volume: (earlier.bar.volume || 0) + (later.bar.volume || 0),
      amount: earlier.bar.amount == null || later.bar.amount == null
        ? null
        : earlier.bar.amount + later.bar.amount,
    },
  };
}

/**
 * 将原始 1m 分时数据严格归一化到最新单一交易日的 241 分钟标准时间槽：
 * - 自动过滤跨日脏行与非连续竞价时段（<09:30 / 11:31~12:59 / >15:00）；
 * - 正确合并 13:00 午盘开盘点到 13:01 槽位（不因升序遍历顺序而丢失 13:00 成交量与高低价）；
 * - 盘中中间缺失的分钟槽使用前一分钟收盘价平推并设量额为 0；
 * - 使用当日实际最高/最低价包络校准 VWAP，兼顾 20cm/30cm 地天板与新股行情同时剔除量纲异常值。
 */
export function normalizeIntraday1mBars(
  bars: KlineBar[],
  rawVwap?: Array<number | null>,
  fallbackPrevClose?: number
): NormalizedIntradayResult {
  if (bars.length === 0) {
    return { sessionDate: "", bars: [], slotOrigIndices: [], cleanVwap: [] };
  }

  const parsed = bars
    .map((bar, origIdx) => {
      const normT = bar.time.trim().replace("T", " ");
      const datePart = normT.slice(0, 10);
      const hhmm = normT.length >= 16 ? normT.slice(11, 16) : "";
      return { bar, origIdx, datePart, hhmm };
    })
    .filter((entry) => entry.datePart.length === 10 && entry.hhmm.length === 5 && entry.bar.close > 0);

  if (parsed.length === 0) {
    return { sessionDate: "", bars: [], slotOrigIndices: [], cleanVwap: [] };
  }

  parsed.sort((a, b) => {
    const dCmp = a.datePart.localeCompare(b.datePart);
    return dCmp !== 0 ? dCmp : a.hhmm.localeCompare(b.hhmm);
  });

  const sessionDate = parsed[parsed.length - 1].datePart;
  const byHhMm = new Map<string, { bar: KlineBar; origIdx: number; srcHhmm: string }>();

  for (const entry of parsed) {
    if (entry.datePart !== sessionDate) continue;
    const { hhmm } = entry;
    if (hhmm < "09:30" || hhmm > "15:00") continue;
    if (hhmm > "11:30" && hhmm < "13:00") continue;

    // 13:00 午盘开盘点统一归并到 13:01 槽位，保持上午 121 槽 + 下午 120 槽严格 50/50 布局
    const targetHhmm = hhmm === "13:00" ? "13:01" : hhmm;
    const targetTime = `${sessionDate} ${targetHhmm}`;
    const existing = byHhMm.get(targetHhmm);

    if (existing && (hhmm === "13:00" || existing.srcHhmm === "13:00")) {
      const merged =
        existing.srcHhmm <= hhmm
          ? mergeIntradaySlot(existing, entry, targetTime)
          : mergeIntradaySlot(entry, existing, targetTime);
      byHhMm.set(targetHhmm, { ...merged, srcHhmm: hhmm >= existing.srcHhmm ? hhmm : existing.srcHhmm });
    } else {
      byHhMm.set(targetHhmm, {
        origIdx: entry.origIdx,
        srcHhmm: hhmm,
        bar: { ...entry.bar, time: targetTime },
      });
    }
  }

  let lastSlotWithData = -1;
  for (let s = CANONICAL_1M_HHMM.length - 1; s >= 0; s--) {
    if (byHhMm.has(CANONICAL_1M_HHMM[s])) {
      lastSlotWithData = s;
      break;
    }
  }

  if (lastSlotWithData < 0) {
    return { sessionDate, bars: [], slotOrigIndices: [], cleanVwap: [] };
  }

  let firstKnown: { bar: KlineBar; origIdx: number } | undefined;
  for (let s = 0; s <= lastSlotWithData; s++) {
    const hit = byHhMm.get(CANONICAL_1M_HHMM[s]);
    if (hit) {
      firstKnown = hit;
      break;
    }
  }

  let prevCloseCarry = firstKnown
    ? firstKnown.bar.open > 0
      ? firstKnown.bar.open
      : firstKnown.bar.close
    : fallbackPrevClose && fallbackPrevClose > 0
      ? fallbackPrevClose
      : 0;

  const outBars: KlineBar[] = [];
  const slotOrigIndices: Array<number | null> = [];
  let dayMinLow = Number.POSITIVE_INFINITY;
  let dayMaxHigh = 0;

  for (let s = 0; s <= lastSlotWithData; s++) {
    const hhmm = CANONICAL_1M_HHMM[s];
    const hit = byHhMm.get(hhmm);
    if (hit) {
      const b = hit.bar;
      prevCloseCarry = b.close;
      const hi = Math.max(b.high || b.close, b.open || b.close, b.close);
      const lo = Math.min(b.low > 0 ? b.low : b.close, b.open > 0 ? b.open : b.close, b.close);
      dayMinLow = Math.min(dayMinLow, lo);
      dayMaxHigh = Math.max(dayMaxHigh, hi);
      outBars.push({ ...b, time: `${sessionDate} ${hhmm}`, high: hi, low: lo });
      slotOrigIndices.push(hit.origIdx);
    } else {
      dayMinLow = Math.min(dayMinLow, prevCloseCarry);
      dayMaxHigh = Math.max(dayMaxHigh, prevCloseCarry);
      outBars.push({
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
  }

  // 当日物理价格包络（VWAP 数学上必然落在当日最低价与最高价之间，留 5% 容差兼容数据微漂移）
  const vwapMinBound = Number.isFinite(dayMinLow) && dayMinLow > 0 ? dayMinLow * 0.95 : 0;
  const vwapMaxBound = dayMaxHigh > 0 ? dayMaxHigh * 1.05 : Number.POSITIVE_INFINITY;

  const cleanVwap: Array<number | null> = [];
  let lastValidVwap: number | null = null;
  for (let i = 0; i < outBars.length; i++) {
    const origIdx = slotOrigIndices[i];
    if (origIdx !== null) {
      const raw = rawVwap?.[origIdx];
      if (
        raw != null &&
        Number.isFinite(raw) &&
        raw > 0 &&
        raw >= vwapMinBound &&
        raw <= vwapMaxBound
      ) {
        lastValidVwap = raw;
        cleanVwap.push(raw);
      } else {
        cleanVwap.push(null);
      }
    } else {
      cleanVwap.push(lastValidVwap);
    }
  }

  return { sessionDate, bars: outBars, slotOrigIndices, cleanVwap };
}

/**
 * 计算同花顺规范的分时对称纵轴元数据：
 * - 常规行情以昨收为严格中轴 50% 对称展开，普通波动预留 8% 纵轴呼吸空间避免曲线压挡顶底文字；
 * - 逼近涨停/跌停（>= 92% 且未突破涨跌停上限）自动吸附至涨跌停价贴边；
 * - 无涨跌幅限制新股或实际波动超出估算涨跌停时自动扩容，绝不把曲线截出画布；
 * - 当涨幅 >100% 触发下轨 0.01 保底时，按真实价格比例精确输出昨收与四分位百分比坐标。
 */
export function computeIntradayAxisMeta(params: {
  bars: KlineBar[];
  cleanVwap?: Array<number | null>;
  prevClose?: number;
  upLimit?: number;
  downLimit?: number;
  marginRatio?: number;
}): IntradayAxisMeta | null {
  const {
    bars,
    cleanVwap,
    prevClose,
    upLimit,
    downLimit,
    marginRatio = INTRADAY_MARGIN_RATIO,
  } = params;
  if (bars.length === 0) return null;

  const refPrev =
    prevClose && prevClose > 0 ? prevClose : bars[0]?.open || bars[0]?.close || 0;
  if (refPrev <= 0) return null;

  let maxDev = 0;
  for (let i = 0; i < bars.length; i++) {
    const b = bars[i];
    maxDev = Math.max(
      maxDev,
      Math.abs(b.high - refPrev),
      Math.abs(b.low - refPrev),
      Math.abs(b.close - refPrev)
    );
    const vw = cleanVwap?.[i];
    if (vw != null && Number.isFinite(vw) && vw > 0) {
      maxDev = Math.max(maxDev, Math.abs(vw - refPrev));
    }
  }

  const hasLimits = Boolean(
    upLimit && downLimit && upLimit > refPrev && downLimit < refPrev
  );
  const limitHalf = hasLimits
    ? Math.max(upLimit! - refPrev, refPrev - downLimit!)
    : Number.POSITIVE_INFINITY;
  const minHalf = Math.max(refPrev * 0.01, 0.01);

  const exceededLimit = hasLimits && maxDev > limitHalf * 1.005;
  const snapToLimit = Boolean(hasLimits && !exceededLimit && maxDev >= limitHalf * 0.92);

  let half: number;
  if (exceededLimit) {
    // 无涨跌幅限制新股或盘中突破估算涨跌停：按真实最大偏离留 5% 余量完整展开，绝不裁切价格线
    half = Math.max(maxDev * 1.05, minHalf);
  } else if (snapToLimit) {
    half = limitHalf;
  } else {
    // 常规盘中波动给 8% 呼吸空间避免最高/最低点顶压画布边缘文字，且不超过涨跌停幅度
    const padded = Math.max(maxDev * 1.08, minHalf);
    half = hasLimits ? Math.min(padded, limitHalf) : padded;
  }

  const upper = refPrev + half;
  const lower = Math.max(0.01, refPrev - half);
  const span = Math.max(upper - lower, 1e-6);

  const usableSpan = 1 - 2 * marginRatio;
  const priceToTopPct = (px: number) =>
    (marginRatio + usableSpan * ((upper - px) / span)) * 100;

  const topLabelPrice = snapToLimit && upLimit ? upLimit : upper;
  const bottomLabelPrice = snapToLimit && downLimit ? downLimit : lower;
  const upperQuarterPrice = upper - span * 0.25;
  const lowerQuarterPrice = lower + span * 0.25;

  return {
    refPrev,
    upper,
    lower,
    half,
    snapToLimit,
    prevLinePct: priceToTopPct(refPrev),
    upperQuarterPct: priceToTopPct(upperQuarterPrice),
    lowerQuarterPct: priceToTopPct(lowerQuarterPrice),
    topLabelPrice,
    upperQuarterPrice,
    lowerQuarterPrice,
    bottomLabelPrice,
    topPct: ((topLabelPrice - refPrev) / refPrev) * 100,
    upperQuarterPctChg: ((upperQuarterPrice - refPrev) / refPrev) * 100,
    lowerQuarterPctChg: ((lowerQuarterPrice - refPrev) / refPrev) * 100,
    bottomPct: ((bottomLabelPrice - refPrev) / refPrev) * 100,
  };
}
