import { useCopilotContext } from "../../stores/copilotContext";
/**
 * 极简机构终端 2.0 · 复合工作台导航壳（WorkspaceHub）：
 * - 通过 URL `?tab=` 持久化当前子视图，支持后退恢复与旧路由无损重定向；
 * - 采用单行低噪吸顶 Tab 条 + 按需 Suspense 懒加载，在不丢失任何专业深度的前提下
 *   将 19 个零散侧栏页面收束为 10 个高内聚工作台。
 */

import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentType,
  type CSSProperties,
  type ReactNode,
} from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import type { LucideIcon } from "lucide-react";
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

  const tabbarRef = useRef<HTMLDivElement | null>(null);
  const [tabbarHeight, setTabbarHeight] = useState(41);

  useEffect(() => {
    const el = tabbarRef.current;
    if (!el) return;
    const syncHeight = () => {
      const h = Math.round(el.getBoundingClientRect().height);
      if (h > 0) setTabbarHeight(h);
    };
    syncHeight();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(syncHeight);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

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

  return (
    <div className="space-y-4">
      <div
        ref={tabbarRef}
        role="tablist"
        aria-label="工作台视图切换"
        className="hub-tabbar sticky -top-4 z-20 -mx-3 -mt-4 mb-1 flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2 backdrop-blur-md sm:-mx-6 sm:px-6 2xl:-mx-7 2xl:px-7"
        style={{ background: "color-mix(in srgb, var(--color-canvas) 96%, transparent)" }}
      >
        <div className="flex flex-wrap items-center gap-4">
          {tabs.map((tab, idx) => {
            const Icon = tab.icon;
            const isActive = tab.id === activeTab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                onClick={() => selectTab(tab.id)}
                title={idx < 5 ? `${tab.label} (快捷键 Alt+${idx + 1})` : tab.label}
                className="fey-subtab inline-flex items-center gap-1.5 px-1 py-1 text-xs font-medium"
              >
                {Icon && (
                  <Icon
                    className={`h-3.5 w-3.5 shrink-0 ${isActive ? "text-accent" : "opacity-75"}`}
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
        {trailing && <div className="flex items-center gap-2">{trailing}</div>}
      </div>

      <div
        className="fey-hub-content"
        style={{ "--hub-sticky-top": `calc(${tabbarHeight}px - 1rem)` } as CSSProperties}
      >
        <ErrorBoundary resetKey={activeTab.id}>
          <Suspense fallback={<TabSkeleton />}>{activeTab.render()}</Suspense>
        </ErrorBoundary>
      </div>
    </div>
  );
}

/** 轻量渲染懒加载页面组件的帮助函数 */
export function renderLazyView(Comp: ComponentType) {
  return <Comp />;
}
