/**
 * 桌面端极简品牌启动页（DesktopBootScreen）：
 * - 面向终端用户的简洁无技术术语启动画面，等待本地服务就绪后平滑淡出进入首页；
 * - 顶部保留无边框窗口拖拽与窗口控制，异常时提供友好的重试入口与可折叠诊断信息。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, ChevronDown, Power, RefreshCw } from "lucide-react";
import { api } from "../../lib/api";
import {
  getDesktopBackendStatus,
  handleDesktopDragMouseDown,
  handleDesktopTitleDoubleClick,
  quitDesktopApp,
  restartDesktopBackend,
  type DesktopBackendStatus,
} from "../../lib/env";
import type { SystemHealth } from "../../types/market";
import { WindowControls } from "./WindowControls";

interface Props {
  onReady: (health: SystemHealth) => void;
}

const BOOT_TIMEOUT_MS = 35_000;

export function DesktopBootScreen({ onReady }: Props) {
  const [hostStatus, setHostStatus] = useState<DesktopBackendStatus | null>(null);
  const [exiting, setExiting] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [timedOut, setTimedOut] = useState(false);
  const [showDetails, setShowDetails] = useState(false);

  const startedAtRef = useRef(Date.now());
  const readyFiredRef = useRef(false);
  const onReadyRef = useRef(onReady);
  onReadyRef.current = onReady;

  const isError = !retrying && (hostStatus?.phase === "error" || timedOut);
  const isExtracting = hostStatus?.phase === "extracting";

  // 超时兜底保护（首次解压阶段不计入普通启动超时）
  useEffect(() => {
    if (exiting || isError || isExtracting) return;
    const timer = window.setInterval(() => {
      if (Date.now() - startedAtRef.current >= BOOT_TIMEOUT_MS) {
        setTimedOut(true);
      }
    }, 500);
    return () => window.clearInterval(timer);
  }, [exiting, isError, isExtracting]);

  // 静默探活：就绪即刻淡出进入主界面
  useEffect(() => {
    let cancelled = false;
    let pollTimer = 0;
    let readyTimer = 0;

    const probeOnce = async () => {
      if (cancelled || readyFiredRef.current) return;

      const [status, health] = await Promise.all([
        getDesktopBackendStatus(),
        api.getSystemHealth({ timeoutMs: 2_500 }).catch(() => null),
      ]);
      if (cancelled || readyFiredRef.current) return;

      if (status) {
        setHostStatus(status);
      }

      if (health && health.status === "ok") {
        readyFiredRef.current = true;
        setExiting(true);
        const delay = Date.now() - startedAtRef.current < 250 ? 40 : 220;
        readyTimer = window.setTimeout(() => {
          if (!cancelled) onReadyRef.current(health);
        }, delay);
        return;
      }

      if (status?.phase === "error") {
        return;
      }

      pollTimer = window.setTimeout(() => {
        void probeOnce();
      }, 450);
    };

    void probeOnce();
    return () => {
      cancelled = true;
      window.clearTimeout(pollTimer);
      window.clearTimeout(readyTimer);
    };
  }, [retrying]);

  const handleRetry = useCallback(async () => {
    startedAtRef.current = Date.now();
    setTimedOut(false);
    setShowDetails(false);
    setRetrying(true);
    try {
      const next = await restartDesktopBackend();
      if (next) setHostStatus(next);
    } finally {
      setRetrying(false);
    }
  }, []);

  const loadingText = exiting
    ? "准备就绪，即将进入…"
    : isExtracting
      ? "正在完成首次初始化，请稍候…"
      : "正在为您准备投研工作台…";

  return (
    <div
      className={`relative flex h-screen w-full select-none flex-col overflow-hidden bg-canvas text-fg transition-opacity duration-200 ${
        exiting ? "opacity-0" : "opacity-100"
      }`}
    >
      {/* 柔和克制的居中品牌光晕 */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{
          backgroundImage:
            "radial-gradient(520px 280px at 50% 42%, color-mix(in srgb, var(--color-accent) 10%, transparent), transparent 72%)",
        }}
      />

      {/* 顶部隐形拖拽条与右上角窗口控制 */}
      <header
        onMouseDown={handleDesktopDragMouseDown}
        onDoubleClick={handleDesktopTitleDoubleClick}
        className="relative z-10 flex h-12 shrink-0 items-center justify-end"
      >
        <WindowControls
          onClose={isError ? () => void quitDesktopApp() : undefined}
          closeTitle={
            isError
              ? "退出 AlphaPulse"
              : "隐藏至系统托盘（右键托盘图标可彻底退出）"
          }
        />
      </header>

      {/* 极简居中主视觉 */}
      <main className="relative z-10 flex flex-1 flex-col items-center justify-center px-6 pb-16">
        <div className="flex flex-col items-center text-center">
          {/* 品牌 Logo */}
          <div className="flex h-16 w-16 items-center justify-center rounded-2xl border border-line bg-panel/80 shadow-[0_12px_32px_rgb(0_0_0/0.35)]">
            <img
              src="/logo.png"
              alt="AlphaPulse"
              className="h-9 w-9 object-contain"
            />
          </div>

          <h1 className="mt-5 text-[22px] font-semibold tracking-tight text-fg-strong">
            AlphaPulse
          </h1>
          <p className="mt-1 text-xs tracking-wide text-muted">
            A 股智能投研终端
          </p>

          {!isError ? (
            <div className="mt-8 flex flex-col items-center">
              <div className="h-[2px] w-48 overflow-hidden rounded-full bg-surface">
                {exiting ? (
                  <div className="h-full w-full bg-accent transition-all duration-200" />
                ) : (
                  <div className="boot-sweep-bar h-full w-2/5 rounded-full bg-gradient-to-r from-transparent via-accent to-transparent" />
                )}
              </div>
              <p className="mt-3.5 text-xs text-faint">{loadingText}</p>
            </div>
          ) : (
            <div className="mt-7 w-full max-w-[340px] rounded-[var(--radius-panel)] border border-line bg-panel/90 p-5 text-left">
              <div className="flex items-start gap-2.5">
                <AlertCircle
                  className="mt-0.5 h-4 w-4 shrink-0 text-danger"
                  aria-hidden="true"
                />
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-fg-strong">
                    启动遇到了一点问题
                  </p>
                  <p className="mt-1 text-xs leading-relaxed text-muted">
                    未能顺利完成初始化，请尝试重新启动或稍后再试。
                  </p>
                </div>
              </div>

              <div className="mt-4 flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => void handleRetry()}
                  disabled={retrying}
                  className="btn btn-primary btn-sm flex-1 justify-center"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${retrying ? "animate-spin" : ""}`} />
                  <span>{retrying ? "正在重新启动…" : "重新尝试"}</span>
                </button>
                <button
                  type="button"
                  onClick={() => void quitDesktopApp()}
                  className="btn btn-sm"
                >
                  <Power className="h-3.5 w-3.5" />
                  <span>退出</span>
                </button>
              </div>

              {(hostStatus?.message || hostStatus?.log_path) && (
                <div className="mt-3 border-t border-line pt-2.5">
                  <button
                    type="button"
                    onClick={() => setShowDetails((v) => !v)}
                    className="inline-flex items-center gap-1 text-2xs text-faint transition-colors hover:text-muted"
                  >
                    <ChevronDown
                      className={`h-3 w-3 transition-transform ${showDetails ? "rotate-180" : ""}`}
                    />
                    <span>{showDetails ? "收起诊断信息" : "查看诊断信息"}</span>
                  </button>
                  {showDetails && (
                    <div className="mt-2 select-text rounded-[var(--radius-xs)] border border-line bg-canvas px-2.5 py-2 text-2xs leading-relaxed text-faint">
                      {hostStatus?.message && (
                        <p className="break-all text-muted">{hostStatus.message}</p>
                      )}
                      {hostStatus?.log_path && (
                        <p className="num mt-1 break-all">日志：{hostStatus.log_path}</p>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
