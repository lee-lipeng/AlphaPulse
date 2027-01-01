import { isOlderQuote } from "../lib/quoteTime";
/**
 * 全局共享实时行情与站内实时告警 WebSocket（v4.0 单连接 + 引用计数 + 后台保活）：
 * - 修复后台标签页 rAF 冻结引发的 45s 误杀：实时更新 lastRawMessageAt 并在后台跳过假死切断；
 * - 切回前台时若已断开立即重连，若已连接立即发送轻量 ping 校验活性；
 * - 惰性淘汰未订阅标的报价（上限 320 条），杜绝全天盯盘内存无限增长；
 * - 实时接收后端 MarketBroadcastHub 转发的 `type: "alert"` 推送并更新顶栏告警铃铛。
 */

import { create } from "zustand";
import { buildWsUrl, getExternalApiKey, getInteractionKey } from "../lib/env";
import { parseBackendTimestampMs } from "../lib/format";
import type { QuoteSnapshot } from "../types/market";

export interface LiveAlertMetric {
  label: string;
  value: string;
  trend?: string;
}

export interface LiveAlertEvent {
  id: string;
  topic: string;
  priority: string;
  title: string;
  summary: string;
  markdown_body?: string;
  metrics?: LiveAlertMetric[];
  tags?: string[];
  action_url?: string;
  action_label?: string;
  channel_name?: string;
  created_at: string;
}

interface MarketSocketState {
  connected: boolean;
  source: string;
  session: string;
  isLive: boolean;
  warning: string;
  lastMessageAt: number;
  quotes: Record<string, QuoteSnapshot>;
  alerts: LiveAlertEvent[];
  unreadAlerts: number;
  soundEnabled: boolean;
  activeP0Banner: LiveAlertEvent | null;
  markAlertsRead: () => void;
  clearAlerts: () => void;
  hydrateAlerts: (items: LiveAlertEvent[]) => void;
  toggleSound: () => void;
  dismissP0Banner: () => void;
}

function playAlertChime(priority: string) {
  try {
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = priority === "P0" ? "triangle" : "sine";
    osc.frequency.setValueAtTime(priority === "P0" ? 880 : 660, ctx.currentTime);
    if (priority === "P0") {
      osc.frequency.setValueAtTime(1046, ctx.currentTime + 0.12);
    }
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.28);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.3);
  } catch {
    // 忽略浏览器自动播放策略限制
  }
}

const ALERT_WATERMARK_KEY = "alphapulse.v1.alerts_watermark.v1";

interface AlertWatermark {
  clearedBeforeMs: number;
  clearedMaxLogId: number;
  readBeforeMs: number;
  readMaxLogId: number;
}

function loadAlertWatermark(): AlertWatermark {
  const empty: AlertWatermark = {
    clearedBeforeMs: 0,
    clearedMaxLogId: 0,
    readBeforeMs: 0,
    readMaxLogId: 0,
  };
  if (typeof window === "undefined") return empty;
  try {
    const raw = window.localStorage.getItem(ALERT_WATERMARK_KEY);
    if (!raw) return empty;
    const parsed = JSON.parse(raw) as Partial<AlertWatermark>;
    return {
      clearedBeforeMs: Number(parsed.clearedBeforeMs) || 0,
      clearedMaxLogId: Number(parsed.clearedMaxLogId) || 0,
      readBeforeMs: Number(parsed.readBeforeMs) || 0,
      readMaxLogId: Number(parsed.readMaxLogId) || 0,
    };
  } catch {
    return empty;
  }
}

function saveAlertWatermark(wm: AlertWatermark) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(ALERT_WATERMARK_KEY, JSON.stringify(wm));
  } catch {
    // ignore storage quota errors
  }
}

function extractAlertLogId(id: string): number {
  const m = /^log-(\d+)$/.exec(id || "");
  return m ? Number(m[1]) || 0 : 0;
}

function alertDedupKey(item: Pick<LiveAlertEvent, "topic" | "title" | "created_at">): string {
  const ts = parseBackendTimestampMs(item.created_at);
  const minuteBucket = Number.isFinite(ts)
    ? String(Math.floor(ts / 60_000))
    : (item.created_at || "").slice(0, 16);
  return `${item.topic}|${item.title}|${minuteBucket}`;
}

function mergeAlertDetails(existing: LiveAlertEvent, incoming: LiveAlertEvent): LiveAlertEvent {
  return {
    ...existing,
    summary: existing.summary || incoming.summary,
    markdown_body: existing.markdown_body || incoming.markdown_body,
    metrics: existing.metrics && existing.metrics.length > 0 ? existing.metrics : incoming.metrics,
    tags: existing.tags && existing.tags.length > 0 ? existing.tags : incoming.tags,
    action_url: existing.action_url || incoming.action_url,
    action_label: existing.action_label || incoming.action_label,
    channel_name: existing.channel_name || incoming.channel_name,
  };
}

function maxAlertCursor(items: LiveAlertEvent[]): { maxMs: number; maxLogId: number } {
  let maxMs = 0;
  let maxLogId = 0;
  for (const item of items) {
    const ts = parseBackendTimestampMs(item.created_at);
    if (Number.isFinite(ts) && ts > maxMs) maxMs = ts;
    const lid = extractAlertLogId(item.id);
    if (lid > maxLogId) maxLogId = lid;
  }
  return { maxMs, maxLogId };
}

function isAlertAtOrBefore(item: LiveAlertEvent, beforeMs: number, maxLogId: number): boolean {
  const lid = extractAlertLogId(item.id);
  if (lid > 0 && maxLogId > 0 && lid <= maxLogId) return true;
  if (beforeMs > 0) {
    const ts = parseBackendTimestampMs(item.created_at);
    if (!Number.isFinite(ts) || ts <= beforeMs) return true;
  }
  return false;
}

let alertWatermark: AlertWatermark = loadAlertWatermark();

export const useMarketSocketStore = create<MarketSocketState>((set) => ({
  connected: false,
  source: "",
  session: "closed",
  isLive: false,
  warning: "",
  lastMessageAt: 0,
  quotes: {},
  alerts: [],
  unreadAlerts: 0,
  soundEnabled:
    typeof window !== "undefined" ? window.localStorage.getItem("ap_alert_sound") !== "off" : true,
  activeP0Banner: null,
  markAlertsRead: () =>
    set((prev) => {
      const { maxMs, maxLogId } = maxAlertCursor(prev.alerts);
      alertWatermark = {
        ...alertWatermark,
        readBeforeMs: Math.max(alertWatermark.readBeforeMs, Date.now(), maxMs),
        readMaxLogId: Math.max(alertWatermark.readMaxLogId, maxLogId),
      };
      saveAlertWatermark(alertWatermark);
      return { unreadAlerts: 0 };
    }),
  clearAlerts: () =>
    set((prev) => {
      const { maxMs, maxLogId } = maxAlertCursor(prev.alerts);
      const nextClearedMs = Math.max(alertWatermark.clearedBeforeMs, Date.now(), maxMs);
      const nextClearedId = Math.max(alertWatermark.clearedMaxLogId, maxLogId);
      alertWatermark = {
        clearedBeforeMs: nextClearedMs,
        clearedMaxLogId: nextClearedId,
        readBeforeMs: Math.max(alertWatermark.readBeforeMs, nextClearedMs),
        readMaxLogId: Math.max(alertWatermark.readMaxLogId, nextClearedId),
      };
      saveAlertWatermark(alertWatermark);
      pendingAlerts = [];
      return { alerts: [], unreadAlerts: 0, activeP0Banner: null };
    }),
  hydrateAlerts: (items) =>
    set((prev) => {
      if (!items.length) return prev;
      const existingByKey = new Map<string, number>();
      const updatedPrev = [...prev.alerts];
      let enriched = false;
      for (let i = 0; i < updatedPrev.length; i += 1) {
        existingByKey.set(alertDedupKey(updatedPrev[i]), i);
      }
      const fresh: LiveAlertEvent[] = [];
      for (const item of items) {
        if (
          isAlertAtOrBefore(item, alertWatermark.clearedBeforeMs, alertWatermark.clearedMaxLogId)
        ) {
          continue;
        }
        const key = alertDedupKey(item);
        const hitIdx = existingByKey.get(key);
        if (hitIdx !== undefined) {
          if (hitIdx >= 0) {
            const nextMerged = mergeAlertDetails(updatedPrev[hitIdx], item);
            if (
              nextMerged.summary !== updatedPrev[hitIdx].summary ||
              nextMerged.markdown_body !== updatedPrev[hitIdx].markdown_body ||
              nextMerged.action_url !== updatedPrev[hitIdx].action_url ||
              nextMerged.action_label !== updatedPrev[hitIdx].action_label
            ) {
              updatedPrev[hitIdx] = nextMerged;
              enriched = true;
            }
          }
          continue;
        }
        existingByKey.set(key, -1);
        fresh.push(item);
      }
      if (!fresh.length && !enriched) return prev;
      const merged = [...updatedPrev, ...fresh]
        .sort(
          (a, b) =>
            (parseBackendTimestampMs(b.created_at) || 0) -
            (parseBackendTimestampMs(a.created_at) || 0)
        )
        .slice(0, MAX_ALERTS_KEPT);
      const unreadFreshCount = fresh.filter(
        (item) => !isAlertAtOrBefore(item, alertWatermark.readBeforeMs, alertWatermark.readMaxLogId)
      ).length;
      return {
        alerts: merged,
        unreadAlerts:
          prev.alerts.length === 0
            ? Math.min(9, unreadFreshCount)
            : Math.min(9, prev.unreadAlerts + unreadFreshCount),
      };
    }),
  toggleSound: () =>
    set((s) => {
      const next = !s.soundEnabled;
      try {
        window.localStorage.setItem("ap_alert_sound", next ? "on" : "off");
      } catch {
        // ignore
      }
      return { soundEnabled: next };
    }),
  dismissP0Banner: () => set({ activeP0Banner: null }),
}));

const MAX_SUBSCRIPTIONS = 100;
const MAX_CACHED_QUOTES = 320;
const MAX_ALERTS_KEPT = 30;
const HEARTBEAT_MS = 20_000;
const STALE_MS = 50_000;
const BACKOFF_BASE_MS = 1_000;
const BACKOFF_MAX_MS = 30_000;

const refCounts = new Map<string, number>();
let ws: WebSocket | null = null;
let reconnectTimer: number | undefined;
let heartbeatTimer: number | undefined;
let subscribeTimer: number | undefined;
let attempt = 0;
let lastSentKey = "";
let lastRawMessageAt = 0;
let pendingQuotes: QuoteSnapshot[] = [];
let pendingAlerts: LiveAlertEvent[] = [];
let pendingMeta: Partial<MarketSocketState> = {};
let rafId: number | undefined;

function sameLevels(a?: QuoteSnapshot["bids"], b?: QuoteSnapshot["bids"]): boolean {
  if (a === b) return true;
  if (!a || !b || a.length !== b.length) return false;
  return a.every((level, i) => level.price === b[i].price && level.volume_lots === b[i].volume_lots);
}

function shouldUpdateQuote(old: QuoteSnapshot | undefined, next: QuoteSnapshot): boolean {
  if (!old) return true;
  if (isOlderQuote(next, old)) return false;
  if (!sameLevels(old.bids, next.bids) || !sameLevels(old.asks, next.asks)) return true;
  const a = old.sparkline;
  const b = next.sparkline;
  if (a !== b && (!a || !b || a.length !== b.length || a.some((value, i) => value !== b[i]))) return true;
  return Object.keys({ ...old, ...next }).some((key) => {
    const f = key as keyof QuoteSnapshot;
    return f !== "bids" && f !== "asks" && f !== "sparkline" && !Object.is(old[f], next[f]);
  });
}

function activeSymbols(): string[] {
  return Array.from(refCounts.keys()).slice(0, MAX_SUBSCRIPTIONS);
}

function flushPending() {
  rafId = undefined;
  const quotes = pendingQuotes;
  const newAlerts = pendingAlerts;
  const meta = pendingMeta;
  pendingQuotes = [];
  pendingAlerts = [];
  pendingMeta = {};
  useMarketSocketStore.setState((prev) => {
    let nextQuotes = prev.quotes;
    if (quotes.length > 0) {
      let changed = false;
      const merged: Record<string, QuoteSnapshot> = { ...prev.quotes };
      for (const q of quotes) {
        const old = merged[q.symbol];
        if (shouldUpdateQuote(old, q)) {
          merged[q.symbol] = q;
          changed = true;
        }
      }
      if (changed) {
        nextQuotes = merged;
        const keys = Object.keys(nextQuotes);
        if (keys.length > MAX_CACHED_QUOTES) {
          const trimmed: Record<string, QuoteSnapshot> = {};
          for (const k of keys) {
            if (refCounts.has(k)) trimmed[k] = nextQuotes[k];
          }
          // 保留最近写入的未订阅标的直至 200 条缓冲
          const recentNonSub = keys.filter((k) => !refCounts.has(k)).slice(-120);
          for (const k of recentNonSub) trimmed[k] = nextQuotes[k];
          nextQuotes = trimmed;
        }
      }
    }
    const nextAlerts =
      newAlerts.length > 0
        ? [...newAlerts.reverse(), ...prev.alerts].slice(0, MAX_ALERTS_KEPT)
        : prev.alerts;
    const nextUnread =
      newAlerts.length > 0 ? prev.unreadAlerts + newAlerts.length : prev.unreadAlerts;
    const latestUrgent = newAlerts.find((a) => a.priority === "P0") || null;
    if (newAlerts.length > 0 && prev.soundEnabled) {
      const topAl = latestUrgent || newAlerts[0];
      if (topAl.priority === "P0" || topAl.priority === "P1") {
        playAlertChime(topAl.priority);
      }
    }
    if (latestUrgent && typeof Notification !== "undefined" && Notification.permission === "granted") {
      try {
        new Notification(latestUrgent.title, { body: latestUrgent.summary });
      } catch {
        // ignore
      }
    }

    return {
      ...prev,
      ...meta,
      quotes: nextQuotes,
      alerts: nextAlerts,
      unreadAlerts: nextUnread,
      activeP0Banner: latestUrgent ?? prev.activeP0Banner,
    };
  });
}

function scheduleFlush() {
  if (document.hidden) {
    // 后台标签页直接更新连接态与交易时段，并对积压队列限长裁剪
    if (Object.keys(pendingMeta).length > 0) {
      const meta = pendingMeta;
      pendingMeta = {};
      useMarketSocketStore.setState((prev) => ({ ...prev, ...meta }));
    }
    if (pendingQuotes.length > 120) {
      const latestMap = new Map<string, QuoteSnapshot>();
      for (const q of pendingQuotes) latestMap.set(q.symbol, q);
      pendingQuotes = Array.from(latestMap.values());
    }
    if (pendingAlerts.length > MAX_ALERTS_KEPT) {
      pendingAlerts = pendingAlerts.slice(-MAX_ALERTS_KEPT);
    }
    return;
  }
  if (rafId === undefined) rafId = window.requestAnimationFrame(flushPending);
}

function sendSubscribe(force = false) {
  const symbols = activeSymbols();
  const key = symbols.join(",");
  if (!ws || ws.readyState !== WebSocket.OPEN || symbols.length === 0) return;
  if (!force && key === lastSentKey) return;
  lastSentKey = key;
  ws.send(JSON.stringify({ action: "subscribe", symbols }));
}

function scheduleSubscribe() {
  window.clearTimeout(subscribeTimer);
  subscribeTimer = window.setTimeout(() => {
    if (!ws) connect();
    else sendSubscribe();
  }, 50);
}

function startHeartbeat() {
  window.clearInterval(heartbeatTimer);
  heartbeatTimer = window.setInterval(() => {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    if (document.hidden) {
      // 后台标签页仅发保活 ping，不因浏览器限频而误杀连接
      try {
        ws.send(JSON.stringify({ action: "ping" }));
      } catch {
        // ignore
      }
      return;
    }
    const silentFor = Date.now() - lastRawMessageAt;
    if (lastRawMessageAt > 0 && silentFor > STALE_MS) {
      ws.close();
      return;
    }
    ws.send(JSON.stringify({ action: "ping" }));
  }, HEARTBEAT_MS);
}

function scheduleReconnect() {
  window.clearTimeout(reconnectTimer);
  if (refCounts.size === 0) return;
  if (document.hidden) return;
  const delay = Math.min(BACKOFF_MAX_MS, BACKOFF_BASE_MS * 2 ** attempt);
  const jitter = delay * (0.8 + Math.random() * 0.4);
  attempt += 1;
  reconnectTimer = window.setTimeout(connect, jitter);
}

function connect() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
  window.clearTimeout(reconnectTimer);

  const url = buildWsUrl("/ws/v1/market");
  const protocols = ["alphapulse"];
  for (const [prefix, value] of [["auth", getExternalApiKey()], ["ui", getInteractionKey()]]) {
    if (!value) continue;
    const token = btoa(Array.from(new TextEncoder().encode(value), (byte) => String.fromCharCode(byte)).join(""))
      .replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
    protocols.push(`${prefix}.${token}`);
  }
  const socket = protocols.length > 1 ? new WebSocket(url, protocols) : new WebSocket(url);
  ws = socket;
  lastSentKey = "";

  socket.onopen = () => {
    if (ws !== socket) return;
    attempt = 0;
    lastRawMessageAt = Date.now();
    useMarketSocketStore.setState({ connected: true, warning: "", lastMessageAt: lastRawMessageAt });
    sendSubscribe(true);
    startHeartbeat();
  };

  socket.onmessage = (event) => {
    if (ws !== socket) return;
    let data: {
      type: string;
      topic?: string;
      source?: string;
      session?: string;
      is_live?: boolean;
      message?: string;
      items?: QuoteSnapshot[];
      data?: {
        topic?: string;
        priority?: string;
        title?: string;
        summary?: string;
        markdown_body?: string;
        metrics?: LiveAlertMetric[];
        tags?: string[];
        action_url?: string;
        action_label?: string;
        created_at?: string;
      };
    };
    try {
      data = JSON.parse(event.data as string);
    } catch {
      return;
    }
    // 同步记录底层消息到达时间戳（独立于 rAF 批量刷新，杜绝后台误判假死）
    lastRawMessageAt = Date.now();
    pendingMeta.lastMessageAt = lastRawMessageAt;

    if (data.type === "quotes" && Array.isArray(data.items)) {
      pendingQuotes.push(...data.items);
      if (data.source) pendingMeta.source = data.source;
      if (data.session) pendingMeta.session = data.session;
      pendingMeta.isLive = Boolean(data.is_live);
      pendingMeta.warning = "";
    } else if (data.type === "warning") {
      pendingMeta.warning = data.message || "行情源暂时不可用";
    } else if (data.type === "alert" && data.data) {
      pendingAlerts.push({
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        topic: data.data.topic || data.topic || "alert",
        priority: data.data.priority || "P2",
        title: data.data.title || "盘中实时预警",
        summary: data.data.summary || "",
        markdown_body: data.data.markdown_body || "",
        metrics: Array.isArray(data.data.metrics) ? data.data.metrics : undefined,
        tags: Array.isArray(data.data.tags) ? data.data.tags : undefined,
        action_url: data.data.action_url || "",
        action_label: data.data.action_label || "",
        channel_name: "实时推送",
        created_at: data.data.created_at || new Date().toISOString(),
      });
    }
    scheduleFlush();
  };

  socket.onclose = () => {
    if (ws !== socket) return;
    ws = null;
    window.clearInterval(heartbeatTimer);
    resetSocketQuotes();
    scheduleReconnect();
  };

  socket.onerror = () => {
    // 统一在 onclose 处理退避重连
  };
}

function resetSocketQuotes() {
  // 断线重连期间保留上次已渲染的报价缓存仅标记重连中，彻底消除全屏报价闪烁倒退
  pendingQuotes = [];
  pendingMeta = {};
  useMarketSocketStore.setState({ connected: false, isLive: false, warning: "行情通道重连中..." });
}

export function refreshMarketConnection() {
  if (!refCounts.size) return;
  disconnect();
  attempt = 0;
  if (!document.hidden) connect();
}

function disconnect() {
  window.clearTimeout(reconnectTimer);
  window.clearInterval(heartbeatTimer);
  if (rafId !== undefined) {
    window.cancelAnimationFrame(rafId);
    rafId = undefined;
  }
  const socket = ws;
  ws = null;
  socket?.close();
  resetSocketQuotes();
}

if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      if (pendingQuotes.length > 0 || pendingAlerts.length > 0 || Object.keys(pendingMeta).length > 0) {
        flushPending();
      }
      if (refCounts.size > 0) {
        if (!ws) {
          attempt = 0;
          connect();
        } else if (ws.readyState === WebSocket.OPEN) {
          try {
            ws.send(JSON.stringify({ action: "ping" }));
          } catch {
            // ignore
          }
        }
      }
    }
  });
}

/** 登记关注标的，返回释放函数；最后一个订阅者释放后断开连接 */
export function retainSymbols(symbols: readonly string[]): () => void {
  const uniq = Array.from(new Set(symbols.filter(Boolean)));
  for (const s of uniq) refCounts.set(s, (refCounts.get(s) || 0) + 1);
  scheduleSubscribe();
  return () => {
    for (const s of uniq) {
      const n = (refCounts.get(s) || 0) - 1;
      if (n <= 0) refCounts.delete(s);
      else refCounts.set(s, n);
    }
    if (refCounts.size === 0) {
      window.clearTimeout(subscribeTimer);
      disconnect();
    } else {
      scheduleSubscribe();
    }
  };
}
