/**
 * 统一健壮 SSE（Server-Sent Events）流式消费引擎：
 * - 自动解析服务端 JSON `{ detail }` 错误响应；
 * - 在 `finally` 块强制释放 ReadableStream reader 锁；
 * - 流结束时冲刷尾帧 `buffer`（防止末帧无尾换行被截断丢失）；
 * - 若底层连接意外中断且未收到终止事件，兜底通知 `onStreamEnd` 杜绝 UI 永久卡死在 streaming 状态。
 */

import { buildApiUrl, getExternalApiKey, interactionHeaders, reportAccess } from "./env";

export interface SSEConsumeOptions {
  path: string;
  body: unknown;
  signal?: AbortSignal;
  idleTimeoutMs?: number;
  onEvent: (event: Record<string, unknown>) => void;
  onError: (message: string) => void;
  /** 当流意外断开且尚未收到显式 done/error 时触发的收尾回调 */
  onUnexpectedClose?: () => void;
}

function formatErrorDetail(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object") {
          const rec = item as { msg?: unknown; loc?: unknown };
          const loc = Array.isArray(rec.loc)
            ? rec.loc.filter((seg) => seg !== "body").join(".")
            : "";
          const msg = typeof rec.msg === "string" ? rec.msg : JSON.stringify(item);
          return loc ? `${loc}: ${msg}` : msg;
        }
        return String(item);
      })
      .filter(Boolean);
    if (parts.length > 0) return parts.join("；");
  }
  if (detail && typeof detail === "object") {
    try {
      return JSON.stringify(detail);
    } catch {
      return "请求参数校验失败";
    }
  }
  return "";
}

export async function consumeSSEStream({
  path,
  body,
  signal,
  idleTimeoutMs = 90_000,
  onEvent,
  onError,
  onUnexpectedClose,
}: SSEConsumeOptions): Promise<void> {
  let resp: Response;
  try {
    const apiKey = getExternalApiKey();
    resp = await fetch(buildApiUrl(path), {
      redirect: "error",
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...interactionHeaders(),
        ...(apiKey ? { "X-API-Key": apiKey } : {}),
      },
      body: JSON.stringify(body),
      signal,
    });
  } catch (err) {
    if (signal?.aborted) return;
    onError(err instanceof Error ? err.message : "网络连接失败");
    return;
  }

  reportAccess(resp);
  if (!resp.ok || !resp.body) {
    let errMsg = `HTTP ${resp.status}`;
    try {
      const parsed = (await resp.json()) as { detail?: unknown; message?: unknown };
      const formattedDetail = parsed.detail != null ? formatErrorDetail(parsed.detail) : "";
      const formattedMsg = parsed.message != null ? formatErrorDetail(parsed.message) : "";
      if (formattedDetail) errMsg = formattedDetail;
      else if (formattedMsg) errMsg = formattedMsg;
    } catch {
      // ignore non-json error body
    }
    onError(errMsg);
    return;
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let terminated = false;

  const processLine = (rawLine: string) => {
    const trimmed = rawLine.trim();
    if (!trimmed.startsWith("data:")) return;
    const jsonStr = trimmed.slice(5).trim();
    if (!jsonStr) return;
    if (jsonStr === "[DONE]") {
      terminated = true;
      return;
    }
    try {
      const evt = JSON.parse(jsonStr) as Record<string, unknown>;
      const t = String(evt.type || "");
      if (t === "done" || t === "error") terminated = true;
      onEvent(evt);
    } catch {
      if (import.meta.env.DEV) console.warn("[SSE] malformed JSON frame", jsonStr);
    }
  };

  try {
    while (true) {
      let idleTimer: ReturnType<typeof setTimeout> | undefined;
      const readPromise = reader.read();
      const timeoutPromise = new Promise<never>((_, reject) => {
        idleTimer = setTimeout(() => {
          reject(new Error("AI 流式响应超时，请检查模型网关连接"));
        }, idleTimeoutMs);
      });
      let chunkRes: ReadableStreamReadResult<Uint8Array>;
      try {
        chunkRes = await Promise.race([readPromise, timeoutPromise]);
      } finally {
        if (idleTimer !== undefined) clearTimeout(idleTimer);
      }
      const { done, value } = chunkRes;
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";
      for (const line of lines) {
        processLine(line);
      }
    }
    // 冲刷解码器与尾部残留缓冲行
    buffer += decoder.decode();
    if (buffer.trim()) {
      for (const tail of buffer.split("\n")) {
        processLine(tail);
      }
    }
    if (!terminated && !signal?.aborted) {
      if (onUnexpectedClose) onUnexpectedClose();
      else onError("流式连接未正常结束，内容可能未完整生成");
    }
  } catch (err) {
    if (!signal?.aborted) {
      onError(err instanceof Error ? err.message : "流式连接意外中断");
    }
  } finally {
    try {
      if (!terminated) {
        await reader.cancel().catch(() => {});
      }
    } catch {
      // ignore
    }
    try {
      reader.releaseLock();
    } catch {
      // ignore
    }
  }
}
