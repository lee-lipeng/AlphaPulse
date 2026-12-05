/**
 * 左侧交易动线可折叠导航栏（Sidebar v4.0）：
 * - 主工作台聚焦三大交易阶段（交易作战 / 深度投研 / 策略复盘），当前交易时段推荐入口附带微脉冲指示；
 * - 终端运维（推送与预警 / 系统配置）紧凑锚定在侧栏页脚，减少导航滚屏压迫感。
 */

import { NavLink, useLocation } from "react-router-dom";
import { PanelLeftClose, PanelLeftOpen, X } from "lucide-react";
import { useMarketConnection } from "../../hooks/useMarketSocket";
import type { SystemHealth } from "../../types/market";
import type { NavGroup, NavItem } from "./navConfig";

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
  const wsConn = useMarketConnection();
  const activeSession = wsConn.session !== "closed" ? wsConn.session : health?.session || "closed";

  const activeProvidersCount =
    health?.providers.filter((p) => p.enabled && p.available && p.health.state !== "open").length ??
    0;

  const isDrawer = mobileOpen;
  const effectiveCollapsed = isDrawer ? false : collapsed;

  const mainGroups = navGroups
    .map((g) => ({ ...g, items: g.items.filter((i) => !i.footer) }))
    .filter((g) => g.items.length > 0);
  const footerItems: NavItem[] = navGroups.flatMap((g) => g.items.filter((i) => i.footer));

  const renderLink = (item: NavItem) => {
    const Icon = item.icon;
    const isTechnicalRoute =
      item.id === "technical" && location.pathname.startsWith("/technical");
    const isHotNow = Boolean(item.hotSessions?.includes(activeSession));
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
          return `group relative mx-2 flex items-center rounded-[var(--radius-sm)] text-sm transition-colors ${
            effectiveCollapsed ? "justify-center px-0 py-2" : "justify-between gap-2 px-2.5 py-1.5"
          } ${
            active
              ? "bg-raised font-medium text-fg-strong shadow-[inset_0_0_0_1px_var(--color-line-strong)]"
              : "text-muted hover:bg-surface hover:text-fg-strong"
          }`;
        }}
      >
        {({ isActive }) => {
          const active = isActive || isTechnicalRoute;
          return (
            <>
              {active && (
                <span
                  aria-hidden="true"
                  className="absolute left-0 top-1.5 bottom-1.5 w-[2.5px] rounded-r-full bg-accent"
                />
              )}
              <span className="flex min-w-0 items-center gap-2.5">
                <Icon
                  className={`h-4 w-4 shrink-0 ${
                    active ? "text-accent" : "opacity-80 group-hover:opacity-100"
                  }`}
                />
                {!effectiveCollapsed && <span className="truncate">{item.label}</span>}
              </span>
              {!effectiveCollapsed && (
                <span className="flex shrink-0 items-center gap-1.5">
                  {isHotNow && (
                    <span
                      className="rounded-full bg-accent-soft px-1.5 py-0.5 text-[10px] font-medium text-accent-strong"
                      title="当前时段常用入口"
                    >
                      当前
                    </span>
                  )}
                  <span className="num text-2xs text-faint opacity-0 transition-opacity group-hover:opacity-75">
                    G {item.chordKey}
                  </span>
                </span>
              )}
            </>
          );
        }}
      </NavLink>
    );
  };

  return (
    <>
      {mobileOpen && (
        <div
          role="presentation"
          onClick={onCloseMobile}
          style={{ zIndex: "var(--z-dropdown)" }}
          className="fixed inset-0 bg-black/50 backdrop-blur-[2px] md:hidden"
        />
      )}
      <aside
        aria-label="主工作台导航"
        style={mobileOpen ? { zIndex: "var(--z-modal)" } : undefined}
        className={`flex shrink-0 flex-col border-r border-line bg-panel transition-[width] duration-150 ${
          mobileOpen
            ? "fixed inset-y-0 left-0 w-[224px] shadow-2xl md:relative md:inset-auto md:shadow-none"
            : "relative hidden md:flex"
        } ${effectiveCollapsed ? "md:w-[58px]" : "md:w-[214px]"}`}
      >
        {/* 品牌头 */}
        <div
          className={`flex h-12 items-center border-b border-line ${
            effectiveCollapsed ? "justify-center px-1" : "justify-between px-3.5"
          }`}
        >
          {!effectiveCollapsed && (
            <div className="flex min-w-0 items-center gap-2">
              <img
                src="/logo.png"
                alt="AlphaPulse"
                className="h-5 w-5 shrink-0 rounded-[var(--radius-xs)] object-contain"
              />
              <span className="truncate text-base font-semibold tracking-tight text-fg-strong">
                AlphaPulse
              </span>
              <span className="num rounded bg-surface px-1.5 py-0.5 text-2xs text-faint">
                v{health?.version ?? "1.2.0"}
              </span>
            </div>
          )}
          {mobileOpen ? (
            <button
              type="button"
              onClick={onCloseMobile}
              className="rounded-[var(--radius-xs)] p-1 text-faint transition-colors hover:bg-raised hover:text-fg-strong md:hidden"
              title="关闭导航抽屉 (Esc)"
              aria-label="关闭导航抽屉"
            >
              <X className="h-4 w-4" />
            </button>
          ) : null}
          <button
            type="button"
            onClick={onToggle}
            className="hidden rounded-[var(--radius-xs)] p-1 text-faint transition-colors hover:bg-raised hover:text-fg-strong md:inline-flex"
            title={collapsed ? "展开侧边栏 ([)" : "折叠侧边栏 ([)"}
            aria-label={collapsed ? "展开侧边栏" : "折叠侧边栏"}
          >
            {collapsed ? (
              <PanelLeftOpen className="h-4 w-4 text-accent" />
            ) : (
              <PanelLeftClose className="h-4 w-4" />
            )}
          </button>
        </div>

        {/* 主三大交易阶段导航 */}
        <nav className="flex-1 space-y-4 overflow-y-auto py-3">
          {mainGroups.map((group, gIdx) => (
            <div key={group.groupLabel}>
              {effectiveCollapsed ? (
                gIdx > 0 && <div className="mx-3 my-2 h-px bg-line" />
              ) : (
                <div className="mb-1.5 px-4 text-2xs font-medium text-faint">
                  {group.groupLabel}
                </div>
              )}
              <div className="space-y-0.5">{group.items.map(renderLink)}</div>
            </div>
          ))}
        </nav>

        {/* 页脚固定运维入口与数据源脉搏 */}
        <div className="border-t border-line py-2">
          <div className="space-y-0.5">{footerItems.map(renderLink)}</div>
          {effectiveCollapsed ? (
            <div
              className="mt-2 flex flex-col items-center gap-1 border-t border-line pt-2 text-2xs text-faint"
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
            <div className="mx-3 mt-2 flex items-center justify-between rounded-[var(--radius-sm)] bg-surface px-2.5 py-1.5 text-xs text-faint">
              <span className="flex items-center gap-1.5">
                <span
                  className="dot"
                  style={{
                    background: activeProvidersCount > 0 ? "var(--color-ok)" : "var(--color-disabled)",
                  }}
                />
                <span className="num text-fg">{activeProvidersCount}</span>
                <span>源在线</span>
              </span>
              <span className="num text-muted" title="本地 DuckDB 数据湖已覆盖标的数">
                湖 {health?.lake_stats.covered_symbols ?? 0}
              </span>
            </div>
          )}
        </div>
      </aside>
    </>
  );
}
