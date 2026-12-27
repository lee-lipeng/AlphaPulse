import { buildApiUrl, getExternalApiKey } from "./env";




export interface RequestOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
  keepalive?: boolean;
}

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export function createCombinedSignal(external?: AbortSignal, timeoutMs = 20_000): {
  signal: AbortSignal;
  cleanup: () => void;
} {
  const ctrl = new AbortController();
  let timedOut = false;

  const timer =
    timeoutMs > 0
      ? window.setTimeout(() => {
          timedOut = true;
          ctrl.abort(new ApiError("请求超时，请检查后端或数据源状态", 408));
        }, timeoutMs)
      : undefined;

  const onExternalAbort = () => {
    ctrl.abort(external?.reason);
  };

  if (external) {
    if (external.aborted) {
      ctrl.abort(external.reason);
    } else {
      external.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  return {
    signal: ctrl.signal,
    cleanup: () => {
      if (timer !== undefined) window.clearTimeout(timer);
      if (external && !timedOut) external.removeEventListener("abort", onExternalAbort);
    },
  };
}

interface InflightGetEntry {
  promise: Promise<unknown>;
  controller: AbortController;
  waiters: number;
  cancelTimer?: number;
}

/** 客户端 GET 并发单飞去重表（消除 StrictMode 双挂与跨组件同 URL 2~5x 重复请求风暴）。 */
const inflightGets = new Map<string, InflightGetEntry>();
/** 极短 1.5s 响应微缓存，吸收级联挂载与不同 queryKey 对同一后端接口的瞬间重复拉取；任何写请求自动清空。 */
const recentGetCache = new Map<string, { expiresAt: number; data: unknown }>();
const RECENT_GET_TTL_MS = 1_500;

function isDeduplicatableGet(method: string, path: string): boolean {
  if (method !== "GET") return false;
  return !/[?&](?:force_refresh|refresh)=true(?:&|$)/i.test(path);
}

function attachCallerSignal<T>(
  sharedPromise: Promise<T>,
  extSignal: AbortSignal | null | undefined,
  onCallerDetach: () => void
): Promise<T> {
  if (!extSignal) {
    return sharedPromise.finally(onCallerDetach);
  }
  if (extSignal.aborted) {
    onCallerDetach();
    return Promise.reject(extSignal.reason ?? new DOMException("Aborted", "AbortError"));
  }
  return new Promise<T>((resolve, reject) => {
    let settled = false;
    const onAbort = () => {
      if (settled) return;
      settled = true;
      onCallerDetach();
      reject(extSignal.reason ?? new DOMException("Aborted", "AbortError"));
    };
    extSignal.addEventListener("abort", onAbort, { once: true });
    sharedPromise.then(
      (val) => {
        if (settled) return;
        settled = true;
        extSignal.removeEventListener("abort", onAbort);
        onCallerDetach();
        resolve(val);
      },
      (err) => {
        if (settled) return;
        settled = true;
        extSignal.removeEventListener("abort", onAbort);
        onCallerDetach();
        reject(err);
      }
    );
  });
}

/** 受保护文件用请求头鉴权，避免把密钥附加到下载链接。 */
export async function downloadApiFile(url: string, filename: string) {
  const key = getExternalApiKey();
  if (new URL(url, location.href).origin !== new URL(buildApiUrl("/"), location.href).origin) {
    throw new Error("下载地址与当前服务不一致");
  }
  const response = await fetch(url, { headers: key ? { "X-API-Key": key } : {}, redirect: "error" });
  if (!response.ok) throw new ApiError(`导出失败（HTTP ${response.status}）`, response.status);
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await response.blob());
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

async function rawFetchJson<T>(
  path: string,
  init: RequestInit,
  signal: AbortSignal
): Promise<T> {
  const apiKey = getExternalApiKey();
  const resp = await fetch(buildApiUrl(path), {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-Api-Envelope": "v2",
      ...(apiKey ? { "X-API-Key": apiKey } : {}),
      ...(init.headers || {}),
    },
    signal,
  });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const errBody = (await resp.json()) as { detail?: string };
      if (errBody?.detail) detail = errBody.detail;
    } catch {
      // 忽略非 JSON 错误体
    }
    throw new ApiError(detail, resp.status);
  }
  const body = await resp.json();
  // 兼容旧服务的裸响应及独立的 MCP 协议，只解包带标准元信息的成功信封。
  if (body?.ok === true && body.code === "OK" && body.meta?.request_id && "data" in body) {
    return body.data as T;
  }
  return body as T;
}

// 首屏按鉴权边界合并请求。只复用首次读取，后续手动刷新和轮询仍按原粒度执行。
const overviewFields = new Map<string, [string, string]>([
  ["/api/v1/notify/logs?limit=25", ["personal", "logs"]],
  ["/api/v1/short-term/battle-plan", ["personal", "plan"]],
  ["/api/v1/watchlist", ["personal", "watchlist"]],
  ["/api/v1/research/portfolio", ["personal", "portfolio"]],
  ["/api/v1/market/command-deck", ["personal", "deck"]],
  ["/api/v1/research/macro", ["market", "macro"]],
  ["/api/v1/global-macro/overview?include_live_anchors=false", ["market", "global_macro"]],
  ["/api/v1/market/auto-sync-status", ["market", "sync"]],
]);
const overviewLoads = new Map<string, Promise<Record<string, unknown>>>();
const startupKey = getExternalApiKey();
const startupDeadline = location.pathname === "/" ? Date.now() + 4000 : 0;

async function readInitial<T>(path: string, init: RequestInit, signal: AbortSignal): Promise<T> {
  const entry = overviewFields.get(path);
  if (entry && !init.headers && location.pathname === "/" && Date.now() < startupDeadline
      && getExternalApiKey() === startupKey) {
    overviewFields.delete(path);
    const [group, field] = entry;
    let load = overviewLoads.get(group);
    if (!load) {
      // 驾驶舱冷启动可能依赖外部行情，未就绪时由下方的单项请求补取。
      const query = group === "personal" ? "?defer_deck=true" : "";
      load = rawFetchJson<Record<string, unknown>>(
        `/api/v1/overview/${group}${query}`, {}, AbortSignal.timeout(8000)
      );
      overviewLoads.set(group, load);
      window.setTimeout(() => overviewLoads.delete(group), 8500);
    }
    try {
      const result = await load;
      if (signal.aborted) throw signal.reason;
      if (result[field] != null) return result[field] as T;
    } catch (error) {
      if (signal.aborted || (error instanceof ApiError && error.status === 401)) throw error;
      // 旧版本服务端没有聚合接口，仍可逐个读取。
    }
  }
  return rawFetchJson<T>(path, init, signal);
}

export async function requestJson<T>(
  path: string,
  init?: RequestInit & { timeoutMs?: number }
): Promise<T> {
  const { timeoutMs = 20_000, signal: extSignal, headers: extHeaders, ...restInit } = init || {};
  const method = (restInit.method || "GET").toUpperCase();

  // 任何写操作立即清空微缓存，确保写后立刻读 100% 拿到最新状态
  if (method !== "GET") {
    recentGetCache.clear();
    overviewFields.clear();
  }

  if (isDeduplicatableGet(method, path)) {
    const now = Date.now();
    const cached = recentGetCache.get(path);
    if (cached && cached.expiresAt > now) {
      return cached.data as T;
    }
    if (cached) recentGetCache.delete(path);

    let entry = inflightGets.get(path);
    if (!entry) {
      const sharedCtrl = new AbortController();
      const timer =
        timeoutMs > 0
          ? window.setTimeout(() => {
              sharedCtrl.abort(new ApiError("请求超时，请检查后端或数据源状态", 408));
            }, timeoutMs)
          : undefined;

      const sharedPromise = readInitial<T>(
        path,
        { ...restInit, headers: extHeaders },
        sharedCtrl.signal
      )
        .then((data) => {
          recentGetCache.set(path, { expiresAt: Date.now() + RECENT_GET_TTL_MS, data });
          if (recentGetCache.size > 128) {
            const ts = Date.now();
            for (const [k, v] of recentGetCache) {
              if (v.expiresAt <= ts) recentGetCache.delete(k);
            }
          }
          return data;
        })
        .catch((err) => {
          if (sharedCtrl.signal.aborted && sharedCtrl.signal.reason instanceof ApiError) {
            throw sharedCtrl.signal.reason;
          }
          throw err;
        })
        .finally(() => {
          if (timer !== undefined) window.clearTimeout(timer);
          if (entry?.cancelTimer !== undefined) window.clearTimeout(entry.cancelTimer);
          if (inflightGets.get(path) === entry) {
            inflightGets.delete(path);
          }
        });

      entry = {
        promise: sharedPromise,
        controller: sharedCtrl,
        waiters: 0,
      };
      inflightGets.set(path, entry);
    }

    if (entry.cancelTimer !== undefined) {
      window.clearTimeout(entry.cancelTimer);
      entry.cancelTimer = undefined;
    }
    entry.waiters += 1;
    const currentEntry = entry;
    const onDetach = () => {
      currentEntry.waiters = Math.max(0, currentEntry.waiters - 1);
      if (currentEntry.waiters === 0 && inflightGets.get(path) === currentEntry) {
        // 宽限 80ms 再中止底层请求，避免 StrictMode 卸载重挂载瞬间中断可复用的在途请求
        currentEntry.cancelTimer = window.setTimeout(() => {
          if (currentEntry.waiters === 0 && inflightGets.get(path) === currentEntry) {
            currentEntry.controller.abort();
            inflightGets.delete(path);
          }
        }, 80);
      }
    };

    return attachCallerSignal<T>(currentEntry.promise as Promise<T>, extSignal, onDetach);
  }

  const { signal, cleanup } = createCombinedSignal(extSignal ?? undefined, timeoutMs);
  try {
    return await rawFetchJson<T>(path, { ...restInit, headers: extHeaders }, signal);
  } catch (err) {
    if (signal.aborted && signal.reason instanceof ApiError) {
      throw signal.reason;
    }
    throw err;
  } finally {
    cleanup();
  }
}
