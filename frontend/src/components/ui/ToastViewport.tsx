/**
 * 全局左下角 Toast 视口（位于底栏上方，永不遮挡顶栏与右侧 AI 助手 / 自选停靠栏）：
 * - 系统状态严格使用语义色（ok / info / warn / danger）+ 语义图标，不借用行情涨跌红绿；
 * - 支持内嵌「撤销」或「重试」动作按钮。
 */

import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from "lucide-react";
import { useToastStore, type ToastTone } from "../../stores/toast";

const TONE_META: Record<
  ToastTone,
  { color: string; Icon: typeof Info; role: "status" | "alert" }
> = {
  ok: { color: "var(--color-ok)", Icon: CheckCircle2, role: "status" },
  info: { color: "var(--color-info)", Icon: Info, role: "status" },
  warn: { color: "var(--color-warn)", Icon: AlertTriangle, role: "status" },
  error: { color: "var(--color-danger)", Icon: AlertCircle, role: "alert" },
};

export function ToastViewport() {
  const items = useToastStore((s) => s.items);
  const dismiss = useToastStore((s) => s.dismiss);

  if (items.length === 0) return null;

  return (
    <div
      aria-live="polite"
      style={{ zIndex: "var(--z-toast)" }}
      className="pointer-events-none fixed bottom-10 left-4 flex w-full max-w-[340px] flex-col gap-2"
    >
      {items.map((item) => {
        const meta = TONE_META[item.tone];
        const Icon = meta.Icon;
        return (
          <div
            key={item.id}
            role={meta.role}
            style={{ borderLeftColor: meta.color }}
            className="overlay-surface animate-overlay-in pointer-events-auto flex items-start gap-2.5 border-l-2 px-3 py-2.5 text-sm text-fg"
          >
            <Icon
              className="mt-0.5 h-3.5 w-3.5 shrink-0"
              style={{ color: meta.color }}
              aria-hidden="true"
            />
            <div className="min-w-0 flex-1">
              <div className="break-words text-fg-strong">{item.message}</div>
              {item.detail && (
                <div className="mt-0.5 break-words text-xs text-muted">{item.detail}</div>
              )}
            </div>
            {item.action && (
              <button
                type="button"
                onClick={() => {
                  item.action?.onClick();
                  dismiss(item.id);
                }}
                className="btn btn-sm btn-primary shrink-0"
              >
                {item.action.label}
              </button>
            )}
            <button
              type="button"
              onClick={() => dismiss(item.id)}
              aria-label="关闭通知"
              className="mt-0.5 rounded-xs p-0.5 text-faint transition-colors hover:text-fg-strong"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
