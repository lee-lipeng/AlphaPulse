/**
 * 右侧停靠折叠栏（自选盯盘栏 / AI 助手）统一左缘拖拽调宽 Hook：
 * - 最大宽度动态限制为当前页面宽度的 1/3，并监听窗口尺寸变化自动钳制；
 * - 支持鼠标/指针拖拽、键盘左右方向键微调（±16px）与双击重置默认宽度，卸载时自动回收事件。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { getRightDockMaxWidth } from "../stores/settings";

function readViewportWidth(): number {
  if (typeof window === "undefined") return 1440;
  return document.documentElement.clientWidth || window.innerWidth || 1440;
}

export interface UseRightDockResizeOptions {
  width: number;
  setWidth: (next: number) => void;
  minWidth: number;
  defaultWidth: number;
}

export function useRightDockResize({
  width,
  setWidth,
  minWidth,
  defaultWidth,
}: UseRightDockResizeOptions) {
  const [viewportWidth, setViewportWidth] = useState<number>(readViewportWidth);
  const [isResizing, setIsResizing] = useState(false);
  const cleanupRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    const onResize = () => setViewportWidth(readViewportWidth());
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      cleanupRef.current?.();
    };
  }, []);

  const maxWidth = getRightDockMaxWidth(minWidth, viewportWidth);
  const clampedWidth = Math.min(maxWidth, Math.max(minWidth, Math.round(width)));

  const startResize = useCallback(
    (e: React.MouseEvent) => {
      if (e.button !== 0) return;
      e.preventDefault();
      cleanupRef.current?.();

      const startX = e.clientX;
      const startW = clampedWidth;
      document.body.style.userSelect = "none";
      document.body.style.cursor = "col-resize";
      setIsResizing(true);

      const onMove = (ev: MouseEvent) => {
        const liveMax = getRightDockMaxWidth(minWidth, readViewportWidth());
        const next = Math.min(liveMax, Math.max(minWidth, Math.round(startW + (startX - ev.clientX))));
        setWidth(next);
      };

      const cleanup = () => {
        document.body.style.userSelect = "";
        document.body.style.cursor = "";
        setIsResizing(false);
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", cleanup);
        window.removeEventListener("blur", cleanup);
        cleanupRef.current = null;
      };

      cleanupRef.current = cleanup;
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", cleanup);
      window.addEventListener("blur", cleanup);
    },
    [clampedWidth, minWidth, setWidth]
  );

  const resetWidth = useCallback(() => {
    const liveMax = getRightDockMaxWidth(minWidth, readViewportWidth());
    setWidth(Math.min(liveMax, Math.max(minWidth, defaultWidth)));
  }, [defaultWidth, minWidth, setWidth]);

  const handleResizeKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      const step = e.shiftKey ? 32 : 16;
      const liveMax = getRightDockMaxWidth(minWidth, readViewportWidth());
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        setWidth(Math.min(liveMax, clampedWidth + step));
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        setWidth(Math.max(minWidth, clampedWidth - step));
      } else if (e.key === "Home") {
        e.preventDefault();
        setWidth(minWidth);
      } else if (e.key === "End") {
        e.preventDefault();
        setWidth(liveMax);
      }
    },
    [clampedWidth, minWidth, setWidth]
  );

  return {
    clampedWidth,
    minWidth,
    maxWidth,
    isResizing,
    startResize,
    resetWidth,
    handleResizeKeyDown,
  } as const;
}
