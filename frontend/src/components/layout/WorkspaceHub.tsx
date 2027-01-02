/**
 * 极简机构终端 2.0 · 复合工作台导航壳（WorkspaceHub）：
 * - 通过 URL `?tab=` 持久化当前子视图，支持后退恢复与旧路由无损重定向；
 * - 页签渲染到主滚动区上方，子视图按需懒加载。
 */

import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  type ComponentType,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { useLocation, useOutletContext, useSearchParams } from "react-router-dom";
import type { LucideIcon } from "lucide-react";
import { useActiveNavScroll } from "../../hooks/useActiveNavScroll";
import { useCopilotContext } from "../../stores/copilotContext";
import { hasActiveOverlay } from "../../stores/overlayStack";
import { ErrorBoundary } from "../ui/ErrorBoundary";
import { SkeletonMetrics, SkeletonTable } from "../ui/primitives";

export interface HubTabDef {
  id: string;
  label: string;
  subtitle?: string;
  icon?: LucideIcon;
  badge?: string;
  render: () => ReactNode;
}

interface WorkspaceHubProps {
  /** URL 查询参数名称，默认 "tab" */
  paramKey?: string;
  /** 默认激活 Tab ID */
  defaultTab: string;
  /** 子工作台列表 */
  tabs: HubTabDef[];
  /** 可选右侧紧凑附加操作槽 */
  trailing?: ReactNode;
}

/** 页签和子页快捷操作共享预留行，空间不足时各自换行，避免浮在数据上。 */
export function WorkspaceBar({ children }: { children: ReactNode }) {
  const host = useOutletContext<HTMLDivElement | null>();
  return host ? createPortal(children, host) : <>{children}</>;
}

function TabSkeleton() {
  return (
    <div className="space-y-4">
      <SkeletonMetrics cols={5} />
      <div className="panel">
        <SkeletonTable rows={6} cols={6} />
      </div>
    </div>
  );
}

export function WorkspaceHub({
  paramKey = "tab",
  defaultTab,
  tabs,
  trailing,
}: WorkspaceHubProps) {
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const storageKey = `alphapulse.v1.hubtab:${location.pathname}:${paramKey}`;
  const rawTab = searchParams.get(paramKey) || "";
  const validIds = useMemo(() => new Set(tabs.map((t) => t.id)), [tabs]);

  const savedTab = (() => {
    if (rawTab) return "";
    try {
      const v = window.sessionStorage.getItem(storageKey) || "";
      return validIds.has(v) ? v : "";
    } catch {
      return "";
    }
  })();

  const activeId = validIds.has(rawTab) ? rawTab : savedTab || defaultTab;
  const activeTab = tabs.find((t) => t.id === activeId) || tabs[0];
  useEffect(() => {
    useCopilotContext.setState({ activeView: activeTab.id });
    return () => useCopilotContext.setState({ activeView: "" });
  }, [activeTab.id]);

  const tabbarRef = useActiveNavScroll(activeTab.id);

  useEffect(() => {
    if (rawTab && !validIds.has(rawTab)) {
      const next = new URLSearchParams(searchParams);
      next.set(paramKey, defaultTab);
      setSearchParams(next, { replace: true });
    }
  }, [rawTab, defaultTab, paramKey, searchParams, setSearchParams, validIds]);

  useEffect(() => {
    try {
      window.sessionStorage.setItem(storageKey, activeId);
    } catch {
      // ignore
    }
  }, [storageKey, activeId]);

  const selectTab = useCallback(
    (id: string) => {
      if (id === activeId) return;
      const next = new URLSearchParams(searchParams);
      next.set(paramKey, id);
      setSearchParams(next, { replace: false });
    },
    [activeId, paramKey, searchParams, setSearchParams]
  );

  // Alt+1..5 快速切换当前复合工作台的子视图
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || hasActiveOverlay()) return;
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      const num = Number(e.key);
      if (Number.isInteger(num) && num >= 1 && num <= tabs.length) {
        e.preventDefault();
        selectTab(tabs[num - 1].id);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [tabs, selectTab]);

  const handleTabKey = (event: ReactKeyboardEvent<HTMLButtonElement>, index: number) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const count = tabs.length;
    let next: number;
    switch (event.key) {
      case "ArrowLeft": next = (index + count - 1) % count; break;
      case "ArrowRight": next = (index + 1) % count; break;
      case "Home": next = 0; break;
      case "End": next = count - 1; break;
      default: return;
    }
    event.preventDefault();
    const buttons = event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]');
    buttons?.[next]?.focus();
    selectTab(tabs[next].id);
  };

  return (
    <>
      <WorkspaceBar>
        <div
          ref={tabbarRef}
          role="tablist"
          aria-label="工作台视图切换"
          className="flex min-w-0 max-w-full items-center gap-2 overflow-x-auto py-2 sm:gap-4"
        >
          {tabs.map((tab, idx) => {
            const Icon = tab.icon;
            const isActive = tab.id === activeTab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                tabIndex={isActive ? 0 : -1}
                onClick={() => selectTab(tab.id)}
                onKeyDown={(event) => handleTabKey(event, idx)}
                title={idx < 5 ? `${tab.label} (快捷键 Alt+${idx + 1})` : tab.label}
                className="fey-subtab inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap px-1 py-1 text-xs font-medium focus-visible:-outline-offset-1"
              >
                {Icon && (
                  <Icon
                    className={`h-3.5 w-3.5 shrink-0 max-[360px]:hidden ${isActive ? "text-accent" : "opacity-75"}`}
                    aria-hidden="true"
                  />
                )}
                <span>{tab.label}</span>
                {tab.badge && (
                  <span className="rounded-full bg-accent-soft px-1.5 py-0.5 text-2xs leading-none text-accent-strong">
                    {tab.badge}
                  </span>
                )}
              </button>
            );
          })}
        </div>
        {trailing && <div className="flex shrink-0 items-center gap-2">{trailing}</div>}
      </WorkspaceBar>
      <div className="fey-hub-content">
        <ErrorBoundary resetKey={activeTab.id}>
          <Suspense fallback={<TabSkeleton />}>{activeTab.render()}</Suspense>
        </ErrorBoundary>
      </div>
    </>
  );
}

/** 轻量渲染懒加载页面组件的帮助函数 */
export function renderLazyView(Comp: ComponentType) {
  return <Comp />;
}
