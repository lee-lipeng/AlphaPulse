/**
 * 无边框原生桌面端窗口控制按钮组（仅在 Tauri WebView 环境中渲染）：
 * - 与深色金融终端顶栏无缝融合，消除 Windows 原生亮色/蓝色系统标题栏割裂感；
 * - 实时同步最大化/还原状态，点击关闭默认隐藏至系统托盘（也可通过 onClose 覆写为彻底退出）。
 */

import { useEffect, useState } from "react";
import {
  desktopWindowClose,
  desktopWindowIsMaximized,
  desktopWindowMinimize,
  desktopWindowToggleMaximize,
  isTauriRuntime,
} from "../../lib/env";

interface Props {
  /** 可选自定义关闭动作（如启动页出错时直接彻底退出） */
  onClose?: () => void;
  closeTitle?: string;
}

export function WindowControls({
  onClose,
  closeTitle = "隐藏至系统托盘（右键托盘图标可彻底退出）",
}: Props) {
  const isDesktop = isTauriRuntime();
  const [maximized, setMaximized] = useState(false);

  useEffect(() => {
    if (!isDesktop) return;
    let disposed = false;
    let resizeTimer = 0;

    const sync = () => {
      void desktopWindowIsMaximized().then((val) => {
        if (!disposed) setMaximized(val);
      });
    };

    const onResize = () => {
      window.clearTimeout(resizeTimer);
      resizeTimer = window.setTimeout(sync, 120);
    };

    const onCustomToggle = (ev: Event) => {
      const detail = (ev as CustomEvent<{ maximized?: boolean }>).detail;
      if (typeof detail?.maximized === "boolean") {
        setMaximized(detail.maximized);
      }
    };

    sync();
    window.addEventListener("resize", onResize);
    window.addEventListener("alphapulse:window-maximized", onCustomToggle);
    return () => {
      disposed = true;
      window.clearTimeout(resizeTimer);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("alphapulse:window-maximized", onCustomToggle);
    };
  }, [isDesktop]);

  if (!isDesktop) return null;

  return (
    <div
      data-no-drag
      className="ml-1 flex h-12 shrink-0 items-stretch border-l border-line"
      role="group"
      aria-label="窗口控制"
    >
      <button
        type="button"
        onClick={() => desktopWindowMinimize()}
        title="最小化"
        aria-label="最小化窗口"
        className="inline-flex w-10 items-center justify-center text-muted transition-colors hover:bg-raised hover:text-fg-strong"
      >
        <svg width="10" height="10" viewBox="0 0 10 10" fill="none" aria-hidden="true">
          <path d="M1 5.5H9" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
        </svg>
      </button>

      <button
        type="button"
        onClick={() => {
          void desktopWindowToggleMaximize().then((val) => {
            if (typeof val === "boolean") setMaximized(val);
          });
        }}
        title={maximized ? "向下还原" : "最大化"}
        aria-label={maximized ? "向下还原窗口" : "最大化窗口"}
        className="inline-flex w-10 items-center justify-center text-muted transition-colors hover:bg-raised hover:text-fg-strong"
      >
        {maximized ? (
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none" aria-hidden="true">
            <path
              d="M3 3V1.5H8.5V7H7"
              stroke="currentColor"
              strokeWidth="1.15"
              strokeLinejoin="round"
            />
            <rect
              x="1.5"
              y="3"
              width="5.5"
              height="5.5"
              stroke="currentColor"
              strokeWidth="1.15"
              rx="0.5"
            />
          </svg>
        ) : (
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none" aria-hidden="true">
            <rect
              x="1.5"
              y="1.5"
              width="7"
              height="7"
              stroke="currentColor"
              strokeWidth="1.15"
              rx="0.5"
            />
          </svg>
        )}
      </button>

      <button
        type="button"
        onClick={() => (onClose ? onClose() : desktopWindowClose())}
        title={closeTitle}
        aria-label="关闭窗口"
        className="inline-flex w-11 items-center justify-center text-muted transition-colors hover:bg-danger hover:text-white"
      >
        <svg width="10" height="10" viewBox="0 0 10 10" fill="none" aria-hidden="true">
          <path
            d="M1.75 1.75L8.25 8.25M8.25 1.75L1.75 8.25"
            stroke="currentColor"
            strokeWidth="1.25"
            strokeLinecap="round"
          />
        </svg>
      </button>
    </div>
  );
}
