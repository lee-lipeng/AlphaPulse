/**
 * 全局共享实时行情与站内实时告警 WebSocket（v4.0 单连接 + 引用计数 + 后台保活）：
 * - 修复后台标签页 rAF 冻结引发的 45s 误杀：实时更新 lastRawMessageAt 并在后台跳过假死切断；
 * - 切回前台时若已断开立即重连，若已连接立即发送轻量 ping 校验活性；
 * - 惰性淘汰未订阅标的报价（上限 320 条），杜绝全天盯盘内存无限增长；
 * - 实时接收后端 MarketBroadcastHub 转发的 `type: "alert"` 推送并更新顶栏告警铃铛。
 */

import { create } from "zustand";
import { buildWsUrl } from "../lib/env";
import type { QuoteSnapshot } from "../types/market";

export interface LiveAlertEvent {
  id: string;
  topic: string;
  priority: string;
  title: string;
  summary: string;
  tags?: string[];
  action_url?: string;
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
  markAlertsRead: () => void;
  clearAlerts: () => void;
}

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
  markAlertsRead: () => set({ unreadAlerts: 0 }),
  clearAlerts: () => set({ alerts: [], unreadAlerts: 0 }),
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
  const stamp = Date.parse(next.updated_at);
  const prevStamp = Date.parse(old.updated_at);
  if (Number.isFinite(prevStamp) && (!Number.isFinite(stamp) || stamp < prevStamp)) return false;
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

    return {
      ...prev,
      ...meta,
      quotes: nextQuotes,
      alerts: nextAlerts,
      unreadAlerts: nextUnread,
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

  const socket = new WebSocket(buildWsUrl("/ws/market"));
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
        tags?: string[];
        action_url?: string;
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
        tags: data.data.tags,
        action_url: data.data.action_url,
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
  // 清空上一连接未发布的行情，防止断线回退到 REST 后又被旧帧覆盖。
  pendingQuotes = [];
  pendingMeta = {};
  useMarketSocketStore.setState({ connected: false, isLive: false, source: "", quotes: {} });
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
