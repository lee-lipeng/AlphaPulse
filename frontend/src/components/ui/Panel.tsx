/**
 * 终端标准面板骨架（Panel）：
 * - 统一渲染 .panel + .panel-head，支持标题、副标题/元数据、右侧操作区；
 * - collapsible=true 时支持折叠收起，若传入 panelId 自动持久化折叠状态至 localStorage；
 * - fill=true 时采用纵向弹性布局撑满父容器并内部滚动，替代死板的固定像素高度。
 */

import { useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";

export interface PanelProps {
  title?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  collapsible?: boolean;
  defaultCollapsed?: boolean;
  panelId?: string;
  fill?: boolean;
  bodyClassName?: string;
  className?: string;
  children: ReactNode;
}

export function Panel({
  title,
  meta,
  actions,
  collapsible = false,
  defaultCollapsed = false,
  panelId,
  fill = false,
  bodyClassName = "",
  className = "",
  children,
}: PanelProps) {
  const storageKey = panelId ? `alphapulse.v1.panel.${panelId}` : "";
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    if (!collapsible || !storageKey) return defaultCollapsed;
    try {
      const saved = window.localStorage.getItem(storageKey);
      if (saved === "1") return true;
      if (saved === "0") return false;
    } catch {
      // 忽略存储异常
    }
    return defaultCollapsed;
  });

  const toggle = () => {
    setCollapsed((prev) => {
      const next = !prev;
      if (storageKey) {
        try {
          window.localStorage.setItem(storageKey, next ? "1" : "0");
        } catch {
          // ignore
        }
      }
      return next;
    });
  };

  const hasHead = Boolean(title || meta || actions || collapsible);

  return (
    <section
      className={`panel ${fill ? "flex min-h-0 flex-col overflow-hidden" : ""} ${className}`.trim()}
    >
      {hasHead && (
        <div
          className={`panel-head flex-wrap ${collapsed ? "border-b-0" : ""}`}
        >
          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            {collapsible && (
              <button
                type="button"
                onClick={toggle}
                aria-expanded={!collapsed}
                aria-label={collapsed ? "展开面板" : "折叠面板"}
                className="rounded-xs p-0.5 text-faint transition-colors hover:bg-raised hover:text-fg-strong"
              >
                {collapsed ? (
                  <ChevronRight className="h-3.5 w-3.5" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" />
                )}
              </button>
            )}
            {title && <span className="panel-title min-w-0 wrap-anywhere whitespace-normal">{title}</span>}
            {meta && <span className="panel-meta min-w-0 wrap-anywhere whitespace-normal">{meta}</span>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </div>
      )}
      {!collapsed && (
        <div
          className={`${fill ? "panel-scroll-stable min-h-0 flex-1 overflow-y-auto" : ""} ${bodyClassName}`.trim()}
        >
          {children}
        </div>
      )}
    </section>
  );
}
