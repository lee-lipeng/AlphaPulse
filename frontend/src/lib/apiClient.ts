import { buildApiUrl, getExternalApiKey, interactionHeaders, reportAccess } from "./env";
import { operationPaths as paths } from "./operationPaths.generated";

export interface RequestOptions {
  headers?: Record<string, string>;
  signal?: AbortSignal;
  timeoutMs?: number;
  keepalive?: boolean;
}

/** 路径参数和查询参数均从生成的业务契约传入。 */
export function queryPath(path: string, args: Record<string, unknown>): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(args)) {
    if (value == null) continue;
    const token = "{" + key + "}";
    if (path.includes(token)) path = path.replace(token, encodeURIComponent(String(value)));
    else params.set(key, String(value));
  }
  return params.size ? path + "?" + params : path;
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
  if (method !== "GET" || /^\/api\/v1\/(jobs|actions|mcp\/status|intraday\/sector-(?:radar|minute-samples))([/?]|$)/.test(path)) return false;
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
  const response = await fetch(url, { headers: { ...(key ? { "X-API-Key": key } : {}), ...interactionHeaders() }, redirect: "error" });
  reportAccess(response);
  if (!response.ok) throw new ApiError(`导出失败（HTTP ${response.status}）`, response.status);
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await response.blob());
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export const resultReferences = new WeakMap<object, string>();

async function rawFetchJson<T>(
  path: string,
  init: RequestInit,
  signal: AbortSignal
): Promise<T> {
  const apiKey = getExternalApiKey();
  const resp = await fetch(buildApiUrl(path), {
    ...init,
    redirect: "error",
    headers: {
      "Content-Type": "application/json",
      ...(apiKey ? { "X-API-Key": apiKey } : {}),
      ...interactionHeaders(path.startsWith("/api/v1/")),
      ...(init.headers || {}),
    },
    signal,
  });
  reportAccess(resp);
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
  const reference = resp.headers.get("X-AP-Result");
  if (reference && body && typeof body === "object") resultReferences.set(body, reference);
  return body as T;
}

// 首屏只合并与聚合接口口径一致的请求。排序后比较，保留额外筛选条件的独立请求。
const overviewGroups = {
  personal: queryPath(paths.overview_personal_overview, { defer_deck: true }),
  market: queryPath(paths.overview_market_overview, { defer_macro: true }),
};

function overviewKey(path: string) {
  const [url, query] = path.split("?", 2);
  if (!query) return url;
  const params = new URLSearchParams(query);
  params.sort();
  return url + "?" + params;
}

const overviewFields = new Map<string, [keyof typeof overviewGroups, string]>([
  [queryPath(paths.notify_list_notify_logs, { limit: 30 }), ["personal", "logs"]],
  [paths.short_term_list_daily_battle_plan, ["personal", "plan"]],
  [paths.watchlist_list_watchlist, ["personal", "watchlist"]],
  [paths.research_simulated_portfolio, ["personal", "portfolio"]],
  [paths.market_command_deck, ["personal", "deck"]],
  [paths.research_macro_timing_overview, ["market", "macro"]],
  [queryPath(paths.global_macro_overview, { include_live_anchors: false }), ["market", "global_macro"]],
  [paths.market_auto_sync_status, ["market", "sync"]],
]);
const overviewLoads = new Map<string, Promise<Record<string, unknown>>>();
const startupKey = getExternalApiKey();
// 桌面宿主加载脚本时内置服务可能尚未启动，窗口从首个首页业务请求开始。
let startupDeadline = location.pathname === "/" ? null : 0;

async function readInitial<T>(path: string, init: RequestInit, signal: AbortSignal): Promise<T> {
  const key = overviewFields.size ? overviewKey(path) : path;
  const entry = overviewFields.get(key);
  if (entry && startupDeadline === null) startupDeadline = Date.now() + 4000;
  if (entry && !init.headers && location.pathname === "/" && Date.now() < (startupDeadline ?? 0)
      && getExternalApiKey() === startupKey) {
    overviewFields.delete(key);
    const [group, field] = entry;
    let load = overviewLoads.get(group);
    if (!load) {
      // 驾驶舱和股债估值依赖外盘，首屏先渲染已就绪数据，再复用服务端并发任务补取慢项。
      load = rawFetchJson<Record<string, unknown>>(
        overviewGroups[group], {}, AbortSignal.timeout(8000)
      );
      overviewLoads.set(group, load);
      window.setTimeout(() => overviewLoads.delete(group), 8500);
    }
    try {
      const result = await load;
      if (signal.aborted) throw signal.reason;
      const value = result[field];
      if (value != null) {
        const ref = resultReferences.get(result);
        if (ref && typeof value === "object") resultReferences.set(value, ref);
        return value as T;
      }
    } catch (error) {
      if (signal.aborted || (error instanceof ApiError && error.status === 401)) throw error;
      // 聚合暂不可用时分项查询。
    }
  }
  return rawFetchJson<T>(path, init, signal);
}

export interface JobTicket {
  job_id: string;
  operation: string;
  title: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled" | "unknown";
  created: number;
  started: number | null;
  finished: number | null;
  error: string;
  invalidates: string[];
  result?: unknown;
}

export function announceJob(job: JobTicket, silent = false) {
  window.dispatchEvent(new CustomEvent("alphapulse-job", { detail: { ...job, silent } }));
}

export function announceApprovalChange() {
  window.dispatchEvent(new Event("alphapulse-approval"));
}

const foregroundJobs = new Set<string>();
export const isAwaitingJob = (id: string) => foregroundJobs.has(id);

async function waitForJob<T>(job: JobTicket, signal?: AbortSignal | null): Promise<T> {
  foregroundJobs.add(job.job_id);
  try {
    return await pollJob<T>(job, signal);
  } finally {
    foregroundJobs.delete(job.job_id);
  }
}

async function pollJob<T>(job: JobTicket, signal?: AbortSignal | null): Promise<T> {
  announceJob(job);
  const deadline = Date.now() + 15 * 60_000;
  let latest = job;
  while (latest.status === "queued" || latest.status === "running") {
    if (Date.now() > deadline) throw new ApiError("任务仍在后台，请在任务中心查看进度", 408);
    await new Promise(resolve => window.setTimeout(resolve, 900));
    signal?.throwIfAborted();
    try {
      latest = await requestJson<JobTicket>(`/api/v1/jobs/${encodeURIComponent(job.job_id)}`, { signal });
    } catch (error) {
      if (signal?.aborted) throw error;
      throw new ApiError("任务已提交，连接中断。请到任务中心核实结果，避免重复提交。", 503);
    }
  }
  announceJob(latest);
  if (latest.status === "failed" || latest.status === "cancelled") {
    throw new JobTerminatedError(latest.error || "任务已取消", 409);
  }
  if (latest.status !== "succeeded") throw new ApiError(latest.error || "任务结果未确认，请核实任务状态", 409);
  discardQueryCache();
  return latest.result as T;
}

/** 用户主动刷新不应命中刚完成的旧响应，仍允许多个观察者共用在途请求。 */
export function clearCompletedReads() {
  recentGetCache.clear();
  overviewFields.clear();
  overviewLoads.clear();
}

/** 写入后还要分离写入前发出的请求，防止旧响应覆盖新查询。 */
export function discardQueryCache() {
  clearCompletedReads();
  inflightGets.clear();
}

const SUBMISSION_HEADER = "X-AP-Submission";

function submissionId() {
  return Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
}

/** 一次用户操作用一个提交编号。丢失回执时由原重试按钮持有，不按参数缓存不同用户意图。 */
export function jobSubmission(): RequestOptions {
  return { headers: { [SUBMISSION_HEADER]: submissionId() } };
}

export class JobTerminatedError extends ApiError {}

export async function requestJson<T>(
  path: string,
  init?: RequestInit & { timeoutMs?: number }
): Promise<T> {
  const { timeoutMs = 20_000, signal: extSignal, headers: extHeaders, ...restInit } = init || {};
  const method = (restInit.method || "GET").toUpperCase();

  // 任何写操作立即清空微缓存，确保写后立刻读 100% 拿到最新状态
  if (method !== "GET") {
    discardQueryCache();
  }

  if (!extHeaders && isDeduplicatableGet(method, path)) {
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
          if (inflightGets.get(path) !== entry) return data;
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
    const headers = new Headers(extHeaders);
    if (method === "POST" && !headers.has(SUBMISSION_HEADER)) {
      headers.set(SUBMISSION_HEADER, submissionId());
    }
    const result = await rawFetchJson<T>(path, { ...restInit, headers: Object.fromEntries(headers) }, signal);
    if (method !== "GET") discardQueryCache();
    const body = result as Partial<JobTicket> & { pending_job?: JobTicket } | null;
    if (method !== "GET" && !path.startsWith("/api/v1/jobs/")) {
      // 嵌套票据属于已提交命令的后续作业。作业失败不能改变保存回执的类型或状态。
      if (body?.pending_job?.job_id) {
        announceJob(body.pending_job, true);
      } else if (body?.job_id && body.operation && body.status) {
        cleanup();
        return waitForJob<T>(body as JobTicket, extSignal);
      }
    }
    return result;
  } catch (err) {
    if (signal.aborted && signal.reason instanceof ApiError) {
      throw signal.reason;
    }
    throw err;
  } finally {
    cleanup();
  }
}
