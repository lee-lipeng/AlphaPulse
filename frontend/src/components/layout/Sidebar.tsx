/**
 * 左侧四维分组可折叠导航栏（Sidebar）。
 */

import { NavLink, useLocation } from "react-router-dom";
import { PanelLeftClose, PanelLeftOpen, X } from "lucide-react";
import type { SystemHealth } from "../../types/market";
import type { NavGroup } from "./navConfig";

interface Props {
  collapsed: boolean;
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
  onToggle: () => void;
  navGroups: NavGroup[];
  health?: SystemHealth | null;
}

export function Sidebar({
  collapsed,
  mobileOpen = false,
  onCloseMobile,
  onToggle,
  navGroups,
  health,
}: Props) {
  const location = useLocation();

  const activeProvidersCount =
    health?.providers.filter((p) => p.enabled && p.available && p.health.state !== "open").length ??
    0;

  const isDrawer = mobileOpen;
  const effectiveCollapsed = isDrawer ? false : collapsed;

  return (
    <>
      {mobileOpen && (
        <div
          role="presentation"
          onClick={onCloseMobile}
          style={{ zIndex: "var(--z-dropdown)" }}
          className="fixed inset-0 bg-black/45 backdrop-blur-[1px] md:hidden"
        />
      )}
      <aside
        aria-label="主工作台导航"
        style={mobileOpen ? { zIndex: "var(--z-modal)" } : undefined}
        className={`flex shrink-0 flex-col border-r border-line bg-panel transition-[width] duration-150 ${
          mobileOpen
            ? "fixed inset-y-0 left-0 w-[216px] shadow-2xl md:relative md:inset-auto md:shadow-none"
            : "relative hidden md:flex"
        } ${effectiveCollapsed ? "md:w-[52px]" : "md:w-[200px]"}`}
      >
        <div
          className={`flex h-11 items-center border-b border-line ${
            effectiveCollapsed ? "justify-center px-1" : "justify-between px-3"
          }`}
        >
          {!effectiveCollapsed && (
            <div className="flex min-w-0 items-center gap-2">
              <img
                src="/logo.png"
                alt="AlphaPulse"
                className="h-5 w-5 shrink-0 rounded-[4px] object-contain"
              />
              <span className="truncate text-base font-semibold tracking-tight text-fg-strong">
                AlphaPulse
              </span>
              <span className="num text-2xs text-faint">v{health?.version ?? "1.1.0"}</span>
            </div>
          )}
          {mobileOpen ? (
            <button
              type="button"
              onClick={onCloseMobile}
              className="rounded-[2px] p-1 text-faint transition-colors hover:bg-raised hover:text-fg-strong md:hidden"
              title="关闭导航抽屉 (Esc)"
              aria-label="关闭导航抽屉"
            >
              <X className="h-4 w-4" />
            </button>
          ) : null}
          <button
            type="button"
            onClick={onToggle}
            className="hidden rounded-[2px] p-1 text-faint transition-colors hover:bg-raised hover:text-fg-strong md:inline-flex"
            title={collapsed ? "展开侧边栏 ([)" : "折叠侧边栏 ([)"}
            aria-label={collapsed ? "展开侧边栏" : "折叠侧边栏"}
          >
            {collapsed ? (
              <PanelLeftOpen className="h-3.5 w-3.5 text-accent" />
            ) : (
              <PanelLeftClose className="h-3.5 w-3.5" />
            )}
          </button>
        </div>

        <nav className="flex-1 space-y-3 overflow-y-auto py-2.5">
          {navGroups.map((group, gIdx) => (
            <div key={group.groupLabel}>
              {effectiveCollapsed ? (
                gIdx > 0 && <div className="mx-2.5 my-2 h-px bg-line" />
              ) : (
                <div className="mb-1 px-3 text-2xs font-medium tracking-wider text-faint">
                  {group.groupLabel}
                </div>
              )}
              <div>
                {group.items.map((item) => {
                  const Icon = item.icon;
                  const isTechnicalRoute =
                    item.id === "technical" && location.pathname.startsWith("/technical");
                  return (
                    <NavLink
                      key={item.id}
                      to={item.to}
                      end={item.to === "/"}
                      onClick={() => {
                        if (mobileOpen) onCloseMobile?.();
                      }}
                      title={
                        effectiveCollapsed
                          ? `${item.label} (G ${item.chordKey})`
                          : `快捷键 G ${item.chordKey}`
                      }
                      className={({ isActive }) => {
                        const active = isActive || isTechnicalRoute;
                        return `group flex items-center border-l-2 text-sm transition-colors ${
                          effectiveCollapsed ? "justify-center py-2" : "justify-between gap-2 px-3 py-1.5"
                        } ${
                          active
                            ? "border-accent bg-raised font-medium text-fg-strong"
                            : "border-transparent text-muted hover:bg-raised/60 hover:text-fg-strong"
                        }`;
                      }}
                    >
                      <span className="flex min-w-0 items-center gap-2.5">
                        <Icon className="h-3.5 w-3.5 shrink-0 opacity-85" />
                        {!effectiveCollapsed && <span className="truncate">{item.label}</span>}
                      </span>
                      {!effectiveCollapsed && (
                        <span className="num ml-2 shrink-0 text-2xs text-faint opacity-0 transition-opacity group-hover:opacity-75">
                          G {item.chordKey}
                        </span>
                      )}
                    </NavLink>
                  );
                })}
              </div>
            </div>
          ))}
        </nav>

        {effectiveCollapsed ? (
          <div
            className="flex flex-col items-center gap-1 border-t border-line py-2 text-2xs text-faint"
            title={`数据湖标的: ${health?.lake_stats.covered_symbols ?? 0} | 可用数据源: ${activeProvidersCount}`}
          >
            <span
              className="dot"
              style={{
                background: activeProvidersCount > 0 ? "var(--color-ok)" : "var(--color-disabled)",
              }}
            />
            <span className="num text-muted">{activeProvidersCount}源</span>
          </div>
        ) : (
          <div className="space-y-1 border-t border-line px-3 py-2 text-xs text-faint">
            <div className="flex items-center justify-between">
              <span>数据湖标的</span>
              <span className="num text-muted">{health?.lake_stats.covered_symbols ?? 0}</span>
            </div>
            <div className="flex items-center justify-between">
              <span>健康数据源</span>
              <span className="num text-muted">{activeProvidersCount} 路在线</span>
            </div>
          </div>
        )}
      </aside>
    </>
  );
}
