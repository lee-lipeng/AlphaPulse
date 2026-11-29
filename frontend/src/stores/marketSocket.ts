/**
 * 全局共享实时行情 WebSocket（单连接 + 引用计数订阅）：
 * - 全应用只维护一条 /ws/market 连接，避免多组件各自建连导致后端重复轮询行情源；
 * - 组件通过 retain/release 登记关注的标的，合并后一次性发送全量 subscribe（后端语义为全量替换，上限 100）；
 * - 指数退避重连（1s → 30s，带抖动）、20s 心跳 + 45s 假死检测、页面不可见时暂停重连；
 * - 行情消息按 requestAnimationFrame 合并后写入 store，降低高频推送下的渲染压力。
 */

import { create } from "zustand";
import { buildWsUrl } from "../lib/env";
import type { QuoteSnapshot } from "../types/market";

interface MarketSocketState {
  connected: boolean;
  source: string;
  session: string;
  isLive: boolean;
  warning: string;
  lastMessageAt: number;
  quotes: Record<string, QuoteSnapshot>;
}

export const useMarketSocketStore = create<MarketSocketState>(() => ({
  connected: false,
  source: "",
  session: "closed",
  isLive: false,
  warning: "",
  lastMessageAt: 0,
  quotes: {},
}));

const MAX_SUBSCRIPTIONS = 100;
const HEARTBEAT_MS = 20_000;
const STALE_MS = 45_000;
const BACKOFF_BASE_MS = 1_000;
const BACKOFF_MAX_MS = 30_000;

const refCounts = new Map<string, number>();
let ws: WebSocket | null = null;
let reconnectTimer: number | undefined;
let heartbeatTimer: number | undefined;
let subscribeTimer: number | undefined;
let attempt = 0;
let lastSentKey = "";
let pendingQuotes: QuoteSnapshot[] = [];
let pendingMeta: Partial<MarketSocketState> = {};
let rafId: number | undefined;

function activeSymbols(): string[] {
  return Array.from(refCounts.keys()).slice(0, MAX_SUBSCRIPTIONS);
}

function flushPending() {
  rafId = undefined;
  const quotes = pendingQuotes;
  const meta = pendingMeta;
  pendingQuotes = [];
  pendingMeta = {};
  useMarketSocketStore.setState((prev) => {
    if (quotes.length === 0) return { ...prev, ...meta };
    const next = { ...prev.quotes };
    for (const q of quotes) next[q.symbol] = q;
    return { ...prev, ...meta, quotes: next };
  });
}

function scheduleFlush() {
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

/** 订阅变化做 50ms 合并，避免同一渲染周期内多个组件挂载触发多次发送 */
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
    const silentFor = Date.now() - useMarketSocketStore.getState().lastMessageAt;
    if (silentFor > STALE_MS) {
      // 长时间无任何消息判定为假死，主动关闭触发重连
      ws.close();
      return;
    }
    ws.send(JSON.stringify({ action: "ping" }));
  }, HEARTBEAT_MS);
}

function scheduleReconnect() {
  window.clearTimeout(reconnectTimer);
  if (refCounts.size === 0) return;
  if (document.hidden) return; // 可见时由 visibilitychange 立即重连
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
    attempt = 0;
    useMarketSocketStore.setState({ connected: true, warning: "", lastMessageAt: Date.now() });
    sendSubscribe(true);
    startHeartbeat();
  };

  socket.onmessage = (event) => {
    let data: {
      type: string;
      source?: string;
      session?: string;
      is_live?: boolean;
      message?: string;
      items?: QuoteSnapshot[];
    };
    try {
      data = JSON.parse(event.data as string);
    } catch {
      return;
    }
    pendingMeta.lastMessageAt = Date.now();
    if (data.type === "quotes" && Array.isArray(data.items)) {
      pendingQuotes.push(...data.items);
      if (data.source) pendingMeta.source = data.source;
      if (data.session) pendingMeta.session = data.session;
      pendingMeta.isLive = Boolean(data.is_live);
      pendingMeta.warning = "";
    } else if (data.type === "warning") {
      pendingMeta.warning = data.message || "行情源暂时不可用";
    }
    scheduleFlush();
  };

  socket.onclose = () => {
    if (ws === socket) ws = null;
    window.clearInterval(heartbeatTimer);
    useMarketSocketStore.setState({ connected: false });
    scheduleReconnect();
  };

  socket.onerror = () => {
    // 错误后浏览器会触发 onclose，统一在 onclose 中处理重连
  };
}

function disconnect() {
  window.clearTimeout(reconnectTimer);
  window.clearInterval(heartbeatTimer);
  const socket = ws;
  ws = null;
  socket?.close();
  useMarketSocketStore.setState({ connected: false });
}

if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && refCounts.size > 0 && !ws) {
      attempt = 0;
      connect();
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
