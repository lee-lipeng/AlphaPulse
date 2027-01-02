/**
 * 金融数值格式化、A 股涨跌着色与北京时间交易时段倒计时辅助函数。
 */

import type { QuoteSnapshot } from "../types/market";

const EMPTY = "—";

function isMissing(val: number | null | undefined): val is null | undefined {
  return val === null || val === undefined || !Number.isFinite(val);
}

function snapZero(val: number, digits = 2): number {
  const eps = 0.5 * Math.pow(10, -digits);
  return Math.abs(val) < eps ? 0 : val;
}

export function formatPrice(val: number | null | undefined, digits = 2): string {
  if (isMissing(val)) return EMPTY;
  return snapZero(val, digits).toFixed(digits);
}

/** 带符号数值，如 +12.30 / -0.85（自动归零消除 -0.00） */
export function formatSigned(val: number | null | undefined, digits = 2): string {
  if (isMissing(val)) return EMPTY;
  const clean = snapZero(val, digits);
  return `${clean > 0 ? "+" : ""}${clean.toFixed(digits)}`;
}

export function formatPct(val: number | null | undefined, digits = 2): string {
  if (isMissing(val)) return EMPTY;
  const clean = snapZero(val, digits);
  return `${clean > 0 ? "+" : ""}${clean.toFixed(digits)}%`;
}

export function formatAmount(yuan: number | null | undefined): string {
  if (isMissing(yuan) || Math.abs(yuan) < 0.5) return EMPTY;
  const abs = Math.abs(yuan);
  if (abs >= 1e12) return `${snapZero(yuan / 1e12, 2).toFixed(2)}万亿`;
  if (abs >= 1e8) return `${snapZero(yuan / 1e8, 2).toFixed(2)}亿`;
  if (abs >= 1e4) return `${snapZero(yuan / 1e4, 1).toFixed(1)}万`;
  return snapZero(yuan, 0).toFixed(0);
}

/** 行情口径随市场而异，避免把沪深竞价额当作全天合计。 */
export function formatQuoteAmount(quote: QuoteSnapshot | null | undefined, compact = false): string {
  const amount = formatAmount(quote?.amount);
  if (quote?.turnover_scope === "auction_only") return `竞价额 ${amount}`;
  if (quote?.turnover_scope === "daily_total") return `全天额 ${amount}`;
  return compact ? amount : `额 ${amount}`;
}

/** 成交量（股/份）格式化：自动换算 亿份 / 万份 / 份 */
export function formatVolumeShares(
  shares: number | null | undefined,
  unit = "份"
): string {
  if (isMissing(shares) || Math.abs(shares) < 0.5) return EMPTY;
  const abs = Math.abs(shares);
  if (abs >= 1e8) return `${snapZero(shares / 1e8, 2).toFixed(2)}亿${unit}`;
  if (abs >= 1e7) return `${snapZero(shares / 1e4, 0).toFixed(0)}万${unit}`;
  if (abs >= 1e4) return `${snapZero(shares / 1e4, 1).toFixed(1)}万${unit}`;
  return `${snapZero(shares, 0).toFixed(0)}${unit}`;
}

/** 带符号金额格式化：缺失返回 "—"，零值返回 "0.00"，避免出现 "+—" 或 "-0.0亿" */
export function formatSignedAmount(yuan: number | null | undefined): string {
  if (isMissing(yuan)) return EMPTY;
  if (Math.abs(yuan) < 0.5) return "0.00";
  if (yuan > 0) return `+${formatAmount(yuan)}`;
  return formatAmount(yuan);
}

/** 自适应总市值/流通市值（兼容『元』与『亿元』双量纲，输出亿元数值字符串） */
export function formatMarketCapYi(raw: number | null | undefined, digits = 1): string {
  if (isMissing(raw) || raw <= 0) return EMPTY;
  const yi = raw > 1e6 ? raw / 1e8 : raw;
  return yi.toFixed(digits);
}

/** A 股红涨绿跌文字色类名 */
export function trendClass(val: number | null | undefined): "up" | "down" | "flat" {
  if (isMissing(val) || val === 0) return "flat";
  return val > 0 ? "up" : "down";
}

/** 场内 ETF / LOF 报价精确到 0.001，其余 0.01 */
export function priceDigitsOf(symbol: string, board?: string): number {
  if (board === "etf") return 3;
  return /^(51|56|58|15|16)\d{4}\./.test(symbol) ? 3 : 2;
}

const BOARD_LABELS: Record<string, string> = {
  main: "主板",
  chinext: "创业板",
  star: "科创板",
  bse: "北交所",
  etf: "ETF",
  index: "指数",
};

export function boardLabel(board: string): string {
  return BOARD_LABELS[board] || board;
}

const SESSION_LABELS: Record<string, string> = {
  closed: "休市",
  pre_market: "盘前",
  auction_cancel: "集合竞价 · 可撤单",
  auction_locked: "集合竞价 · 不可撤",
  auction_match: "竞价撮合",
  morning: "交易中",
  lunch_break: "午间休市",
  afternoon: "交易中",
  closing_auction: "尾盘竞价",
  post_market: "已收盘",
};

export function formatSessionLabel(session: string): string {
  return SESSION_LABELS[session] || session;
}

/**
 * 基于北京时间（UTC+8）计算当前交易阶段距下一关键节点的倒计时文案。
 * 非活跃休市或已收盘返回 null，避免无意义的数字跳动。
 */
export function computeSessionCountdown(
  session: string,
  nowMs = Date.now()
): { label: string; isUrgent: boolean } | null {
  if (session === "closed" || session === "post_market") return null;

  const bj = new Date(nowMs + 8 * 3600_000);
  const secOfDay =
    bj.getUTCHours() * 3600 + bj.getUTCMinutes() * 60 + bj.getUTCSeconds();

  const hm = (h: number, m: number) => h * 3600 + m * 60;
  let targetSec = 0;
  let prefix = "";
  let isUrgent = false;

  switch (session) {
    case "pre_market":
      targetSec = hm(9, 15);
      prefix = "距竞价";
      break;
    case "auction_cancel":
      targetSec = hm(9, 20);
      prefix = "距禁撤";
      isUrgent = true;
      break;
    case "auction_locked":
      targetSec = hm(9, 25);
      prefix = "距撮合";
      isUrgent = true;
      break;
    case "auction_match":
      targetSec = hm(9, 30);
      prefix = "距开盘";
      isUrgent = true;
      break;
    case "morning":
      targetSec = hm(11, 30);
      prefix = "距午休";
      break;
    case "lunch_break":
      targetSec = hm(13, 0);
      prefix = "距午盘";
      break;
    case "afternoon":
      targetSec = hm(15, 0);
      prefix = "距收盘";
      break;
    case "closing_auction":
      targetSec = hm(15, 0);
      prefix = "距收盘";
      isUrgent = true;
      break;
    default:
      return null;
  }

  const remain = targetSec - secOfDay;
  if (remain <= 0 || remain > 6 * 3600) return null;

  const hh = Math.floor(remain / 3600);
  const mm = Math.floor((remain % 3600) / 60);
  const ss = remain % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  const timeStr = hh > 0 ? `${hh}:${pad(mm)}:${pad(ss)}` : `${pad(mm)}:${pad(ss)}`;

  return { label: `${prefix} ${timeStr}`, isUrgent };
}

/**
 * 将后端时间字符串解析为 UTC 毫秒时间戳（无时区后缀时按 UTC 解释，避免本地时区偏差 8 小时）。
 */
export function parseBackendTimestampMs(iso?: string | null): number {
  if (!iso) return Number.NaN;
  const normalized = iso.trim().replace(" ", "T");
  if (!normalized) return Number.NaN;
  const hasTz = /([zZ]|[+-]\d{2}:?\d{2})$/.test(normalized);
  return Date.parse(hasTz ? normalized : `${normalized}Z`);
}

/**
 * 将后端时间字符串格式化为本地时间 "MM-DD HH:mm:ss"。
 * 后端以 UTC 存储且可能不带时区后缀，此处统一按 UTC 解析，避免显示偏差 8 小时。
 */
export function formatLocalTime(iso: string): string {
  if (!iso) return EMPTY;
  const ms = parseBackendTimestampMs(iso);
  if (!Number.isFinite(ms)) return iso;
  const d = new Date(ms);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

/** 设置与运行诊断共用同一套表达，覆盖多时点和竞价采样窗口。 */
export function formatSchedule(job: { interval_seconds?: number | null; cron_expr?: string | null }): string {
  const seconds = job.interval_seconds;
  if (seconds && seconds > 0) {
    if (seconds % 3600 === 0) return `每 ${seconds / 3600} 小时`;
    if (seconds % 60 === 0) return `每 ${seconds / 60} 分钟`;
    return `每 ${seconds} 秒`;
  }
  const expr = job.cron_expr;
  if (!expr) return "按计划执行";
  const range = expr.match(/^([\d:]+)-([\d:]+)\/(\d+)s$/);
  if (range) return `每天 ${range[1]} 至 ${range[2]}，每 ${range[3]} 秒`;
  return `每天 ${expr.split(",").join("、")}`;
}
