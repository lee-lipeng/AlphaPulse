/**
 * 全局轻提示（Toast）与可撤销乐观操作队列：
 * - 右下角最多同时展示 3 条；success / info / warn 默认自动消失，error 默认常驻直至关闭或重试；
 * - 支持乐观删除延迟提交（scheduleUndoable）：倒计时内点击「撤销」立即回滚；
 *   页面卸载（beforeunload / pagehide）时自动同步 flush 待提交任务，防止关闭窗口导致删除丢失。
 */

import { create } from "zustand";

export type ToastTone = "ok" | "info" | "warn" | "error";

export interface ToastAction {
  label: string;
  onClick: () => void;
}

export interface ToastItem {
  id: string;
  tone: ToastTone;
  message: string;
  detail?: string;
  action?: ToastAction;
  /** 0 表示常驻不自动关闭 */
  durationMs: number;
  createdAt: number;
}

interface ToastStore {
  items: ToastItem[];
  push: (input: {
    tone?: ToastTone;
    message: string;
    detail?: string;
    action?: ToastAction;
    durationMs?: number;
  }) => string;
  dismiss: (id: string) => void;
  clear: () => void;
}

const timers = new Map<string, number>();
let seq = 0;

export const useToastStore = create<ToastStore>((set, get) => ({
  items: [],
  push: ({ tone = "info", message, detail, action, durationMs }) => {
    const id = `t-${Date.now()}-${++seq}`;
    const resolvedDuration =
      durationMs !== undefined ? durationMs : tone === "error" ? 0 : action ? 5000 : 3200;

    const item: ToastItem = {
      id,
      tone,
      message,
      detail,
      action,
      durationMs: resolvedDuration,
      createdAt: Date.now(),
    };

    set((state) => {
      const trimmed = state.items.slice(-2);
      const evictedIds = state.items.slice(0, Math.max(0, state.items.length - 2)).map((x) => x.id);
      for (const eid of evictedIds) {
        const t = timers.get(eid);
        if (t) window.clearTimeout(t);
        timers.delete(eid);
      }
      return { items: [...trimmed, item] };
    });

    if (resolvedDuration > 0 && typeof window !== "undefined") {
      const handle = window.setTimeout(() => {
        timers.delete(id);
        get().dismiss(id);
      }, resolvedDuration);
      timers.set(id, handle);
    }

    return id;
  },
  dismiss: (id) => {
    const t = timers.get(id);
    if (t) window.clearTimeout(t);
    timers.delete(id);
    set((state) => ({ items: state.items.filter((x) => x.id !== id) }));
  },
  clear: () => {
    for (const t of timers.values()) window.clearTimeout(t);
    timers.clear();
    set({ items: [] });
  },
}));

/** 便捷静态调用 API，可在组件内外统一触发 */
export const toast = {
  ok: (message: string, opts?: { detail?: string; action?: ToastAction; durationMs?: number }) =>
    useToastStore.getState().push({ tone: "ok", message, ...opts }),
  info: (message: string, opts?: { detail?: string; action?: ToastAction; durationMs?: number }) =>
    useToastStore.getState().push({ tone: "info", message, ...opts }),
  warn: (message: string, opts?: { detail?: string; action?: ToastAction; durationMs?: number }) =>
    useToastStore.getState().push({ tone: "warn", message, ...opts }),
  error: (message: string, opts?: { detail?: string; action?: ToastAction; durationMs?: number }) =>
    useToastStore.getState().push({ tone: "error", message, ...opts }),
  dismiss: (id: string) => useToastStore.getState().dismiss(id),
};

interface PendingCommit {
  timer: number;
  flushSync: () => void;
}

const pendingCommits = new Map<string, PendingCommit>();

if (typeof window !== "undefined") {
  const flushAllPending = () => {
    for (const [key, entry] of pendingCommits.entries()) {
      window.clearTimeout(entry.timer);
      pendingCommits.delete(key);
      try {
        entry.flushSync();
      } catch {
        // 卸载阶段忽略异常
      }
    }
  };
  window.addEventListener("pagehide", flushAllPending);
  window.addEventListener("beforeunload", flushAllPending);
}

/**
 * 乐观删除 + 5s 撤销调度器：
 * - 立即调用 applyOptimistic 更新界面，弹出带「撤销」按钮的 Toast；
 * - 若用户在窗口期内点击撤销，调用 rollback 恢复，不发网络请求；
 * - 倒计时结束执行 commit；若请求失败自动 rollback 并弹出错误 Toast；
 * - 若倒计时期间关闭标签页，通过 keepalive 请求在卸载前落盘。
 */
export function scheduleUndoable(options: {
  key: string;
  message: string;
  delayMs?: number;
  applyOptimistic: () => void;
  rollback: () => void;
  commit: () => Promise<unknown>;
  keepaliveFlush?: () => void;
}) {
  const {
    key,
    message,
    delayMs = 5000,
    applyOptimistic,
    rollback,
    commit,
    keepaliveFlush,
  } = options;

  // 若同一 key 已有挂起任务，先立即提交前一个任务
  const prev = pendingCommits.get(key);
  if (prev) {
    window.clearTimeout(prev.timer);
    pendingCommits.delete(key);
    prev.flushSync();
  }

  applyOptimistic();
  let cancelled = false;

  const executeCommit = () => {
    if (cancelled) return;
    pendingCommits.delete(key);
    commit().catch((err: unknown) => {
      rollback();
      toast.error(`操作失败，已自动恢复：${(err as Error)?.message || "未知错误"}`);
    });
  };

  const timer = window.setTimeout(executeCommit, delayMs);
  pendingCommits.set(key, {
    timer,
    flushSync: () => {
      if (cancelled) return;
      if (keepaliveFlush) keepaliveFlush();
      else void commit();
    },
  });

  const toastId = toast.info(message, {
    durationMs: delayMs,
    action: {
      label: "撤销",
      onClick: () => {
        cancelled = true;
        const entry = pendingCommits.get(key);
        if (entry) {
          window.clearTimeout(entry.timer);
          pendingCommits.delete(key);
        }
        toast.dismiss(toastId);
        rollback();
        toast.ok("已撤销操作", { durationMs: 2000 });
      },
    },
  });
}
