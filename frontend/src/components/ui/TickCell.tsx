/**
 * 报价跳动闪烁原语（TickCell / useTickFlash）：
 * - 当价格较上一次推送发生变化时触发 600ms 红/绿底色衰减闪烁，同值重渲染不闪烁；
 * - 受全局设置 tickFlash 控制，且遵循系统 prefers-reduced-motion。
 */

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useSettings } from "../../stores/settings";

export function useTickFlash(value: number | null | undefined): {
  flashClass: string;
  flashKey: number;
} {
  const tickFlash = useSettings((s) => s.tickFlash);
  const prevRef = useRef<number | null | undefined>(value);
  const [flash, setFlash] = useState<{ dir: "up" | "down" | null; seq: number }>({
    dir: null,
    seq: 0,
  });

  useEffect(() => {
    const prev = prevRef.current;
    prevRef.current = value;
    if (!tickFlash) return;
    if (
      prev === null ||
      prev === undefined ||
      value === null ||
      value === undefined ||
      Number.isNaN(prev) ||
      Number.isNaN(value) ||
      value === prev
    ) {
      return;
    }
    setFlash((s) => ({ dir: value > prev ? "up" : "down", seq: s.seq + 1 }));
    const timer = window.setTimeout(() => {
      setFlash((s) => ({ ...s, dir: null }));
    }, 620);
    return () => window.clearTimeout(timer);
  }, [value, tickFlash]);

  const flashClass =
    flash.dir === "up"
      ? "animate-tick-up"
      : flash.dir === "down"
        ? "animate-tick-down"
        : "";

  return { flashClass, flashKey: flash.seq };
}

export function TickCell({
  value,
  className = "",
  children,
}: {
  value: number | null | undefined;
  className?: string;
  children: ReactNode;
}) {
  const { flashClass, flashKey } = useTickFlash(value);
  return (
    <span
      key={flashKey}
      className={`inline-block rounded-[2px] px-1 -mx-1 ${flashClass} ${className}`.trim()}
    >
      {children}
    </span>
  );
}
