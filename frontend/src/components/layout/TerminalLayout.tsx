/**
 * 终端主外壳（TerminalLayout v2.0）：
 * - 编排可折叠 Sidebar、全局状态 TopBar、主滚动工作区与右侧挤压式停靠 CopilotDrawer；
 * - 管理全局键盘体系（Ctrl+K / Ctrl+J / [ / ? / R 刷新 / G+字母序列模块直达）；
 * - 自动维护路由切换滚动复位与历史回退恢复、窗口标题更新及密度令牌同步。
 */

import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Outlet,
  useLocation,
  useNavigate,
  useNavigationType,
  useSearchParams,
} from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { refreshActivePage } from "../../lib/queryClient";
import {
  getDesktopBackendStatus,
  isTauriRuntime,
  type DesktopBackendStatus,
  type DesktopUpdateStatus,
} from "../../lib/env";
import { useDesktopUpdater } from "../../stores/desktopUpdater";
import { hasActiveOverlay, isTopOverlay, useOverlayDismiss } from "../../stores/overlayStack";
import { useCopilotContext } from "../../stores/copilotContext";
import { useLinkageDrawer } from "../../stores/linkageDrawer";
import { useQuickPeek } from "../../stores/quickPeek";
import { useRecents } from "../../stores/recents";
import { applyDensity, applyTheme, useSettings } from "../../stores/settings";
import { toast } from "../../stores/toast";
import { ErrorBoundary } from "../ui/ErrorBoundary";
import { ToastViewport } from "../ui/ToastViewport";
import { StockContextMenu } from "../modals/StockContextMenu";
import { buildNavGroups } from "./navConfig";
import { ActivityCenter } from "./ActivityCenter";
import { BottomTickerBar } from "./BottomTickerBar";
import { ChordPaletteHud, ScrollToTopButton } from "./ChordHudAndScrollTop";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";
import { WatchlistMiniRail } from "./WatchlistMiniRail";

// 懒加载重型浮层与 AI 抽屉，避免在轻量路由首屏提前拉取 ECharts 与 1700+ 行辅助模块
const CopilotDrawer = lazy(() =>
  import("../ai/CopilotDrawer").then((m) => ({ default: m.CopilotDrawer }))
);
const StockQuickPeekModal = lazy(() =>
  import("../modals/StockQuickPeekModal").then((m) => ({ default: m.StockQuickPeekModal }))
);
const SectorLinkageDrawer = lazy(() =>
  import("../modals/SectorLinkageDrawer").then((m) => ({ default: m.SectorLinkageDrawer }))
);
const CommandPalette = lazy(() =>
  import("./CommandPalette").then((m) => ({ default: m.CommandPalette }))
);
const ShortcutHelpModal = lazy(() =>
  import("./ShortcutHelpModal").then((m) => ({ default: m.ShortcutHelpModal }))
);

const STORAGE_LAST_SYM_KEY = "alphapulse.v1.last_symbol";
const STORAGE_COPILOT_OPEN_KEY = "alphapulse.v1.copilot_open";
const STORAGE_MINI_RAIL_KEY = "alphapulse.v1.mini_rail_open";

export function TerminalLayout() {
  const navigate = useNavigate();
  const location = useLocation();
  const navType = useNavigationType();
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();

  const density = useSettings((s) => s.density);
  const theme = useSettings((s) => s.theme);
  const quoteColorMode = useSettings((s) => s.quoteColorMode);
  const customQuoteColors = useSettings((s) => s.customQuoteColors);
  const showBottomTape = useSettings((s) => s.showBottomTape);
  const setShowBottomTape = useSettings((s) => s.setShowBottomTape);
  const recordRoute = useRecents((s) => s.recordRoute);
  const peekOpen = useQuickPeek((s) => s.open);
  const linkageOpen = useLinkageDrawer((s) => s.open);
  const pendingCopilotPrompt = useCopilotContext((s) => s.pendingPrompt);

  const mainRef = useRef<HTMLElement | null>(null);
  const [hubBarHost, setHubBarHost] = useState<HTMLDivElement | null>(null);
  const scrollPositionsRef = useRef<Map<string, number>>(new Map());

  const [lastSymbol, setLastSymbol] = useState<string>(() => {
    try {
      return window.localStorage.getItem(STORAGE_LAST_SYM_KEY) || "600519.SH";
    } catch {
      return "600519.SH";
    }
  });

  const [activityTrigger, setActivityTrigger] = useState<HTMLDivElement | null>(null);
  const [activeDock, setActiveDock] = useState<"activity" | "copilot" | "watchlist" | null>(() => {
    try {
      if (window.sessionStorage.getItem(STORAGE_COPILOT_OPEN_KEY) === "1") return "copilot";
      if (window.localStorage.getItem(STORAGE_MINI_RAIL_KEY) === "1") return "watchlist";
    } catch {
      // 禁用存储时仍允许本次会话切换停靠栏。
    }
    return null;
  });
  const copilotOpen = activeDock === "copilot";
  const miniRailOpen = activeDock === "watchlist";
  const [copilotMounted, setCopilotMounted] = useState(copilotOpen);

  useEffect(() => {
    if (copilotOpen) setCopilotMounted(true);
    try {
      window.sessionStorage.setItem(STORAGE_COPILOT_OPEN_KEY, copilotOpen ? "1" : "0");
      window.localStorage.setItem(STORAGE_MINI_RAIL_KEY, miniRailOpen ? "1" : "0");
    } catch {
      // 仅影响下一次打开时的记忆。
    }
  }, [copilotOpen, miniRailOpen]);

  const closeDock = useCallback(() => setActiveDock(null), []);
  const setActivityOpen = useCallback((open: boolean) => setActiveDock(open ? "activity" : null), []);
  const toggleMiniRail = useCallback(() => {
    setActiveDock((prev) => prev === "watchlist" ? null : "watchlist");
  }, []);
  const toggleCopilot = useCallback(() => {
    setActiveDock((prev) => prev === "copilot" ? null : "copilot");
  }, []);

  // 监听桌面端 Tauri 托盘发出的安全路由事件（同时兼容 string 与 { path } 载荷，替代不安全的 eval pushState）
  useEffect(() => {
    const onExternalNav = (e: Event) => {
      const detail = (e as CustomEvent<string | { path?: string }>).detail;
      const route = typeof detail === "string" ? detail : detail?.path;
      if (typeof route === "string" && route.startsWith("/")) {
        navigate(route);
      }
    };
    window.addEventListener("alphapulse:navigate", onExternalNav);
    return () => window.removeEventListener("alphapulse:navigate", onExternalNav);
  }, [navigate]);

  // 桌面端程序自动更新状态同步与发现新版本 / 下载就绪温和提示（同一版本+阶段仅提示一次）
  const notifiedUpdateRef = useRef<string>("");
  useEffect(() => {
    if (!isTauriRuntime()) return;
    const store = useDesktopUpdater.getState();
    void store.refreshStatus();

    const onUpdateState = (e: Event) => {
      const detail = (e as CustomEvent<DesktopUpdateStatus | null>).detail;
      if (!detail || typeof detail !== "object") return;
      useDesktopUpdater.getState().applyEventStatus(detail);

      const relVer = detail.latest_release?.version;
      if (!relVer || window.location.pathname.startsWith("/settings")) return;
      const isSkipped = detail.config.skipped_version === relVer;
      if (detail.phase === "ready") {
        const key = `ready:${relVer}`;
        if (notifiedUpdateRef.current !== key) {
          notifiedUpdateRef.current = key;
          toast.ok(`新版本 AlphaPulse v${relVer} 已在后台下载就绪`, {
            detail: `点击右上角「安装 v${relVer}」确认后即可自动安装并重启，绝不打断盘中盯盘。`,
            durationMs: 7000,
            action: {
              label: "立即安装",
              onClick: () => useDesktopUpdater.getState().setInstallConfirmOpen(true),
            },
          });
        }
      } else if (
        detail.phase === "available" &&
        !isSkipped &&
        (!detail.config.auto_update_enabled || !detail.latest_release?.asset_download_url)
      ) {
        const key = `available:${relVer}`;
        if (notifiedUpdateRef.current !== key) {
          notifiedUpdateRef.current = key;
          toast.info(`发现新版本 AlphaPulse v${relVer}`, {
            detail: "可在系统设置中下载官方安装包或查看 GitHub Releases。",
            durationMs: 6000,
            action: {
              label: "查看更新",
              onClick: () => navigate("/settings?tab=settings#desktop-update"),
            },
          });
        }
      }
    };

    window.addEventListener("alphapulse:update-state", onUpdateState);
    return () => window.removeEventListener("alphapulse:update-state", onUpdateState);
  }, [navigate]);

  const [cmdOpen, setCmdOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [chordArmed, setChordArmed] = useState(false);
  const closeMobileNav = useCallback(() => setMobileNavOpen(false), []);
  const disarmChord = useCallback(() => setChordArmed(false), []);
  useOverlayDismiss("mobile-nav", mobileNavOpen, closeMobileNav);
  useOverlayDismiss("workspace-chord", chordArmed, disarmChord);

  useEffect(closeMobileNav, [location.pathname, closeMobileNav]);

  useEffect(() => {
    if (!mobileNavOpen) return;
    const desktop = window.matchMedia("(min-width: 48rem)");
    desktop.addEventListener("change", closeMobileNav);
    return () => desktop.removeEventListener("change", closeMobileNav);
  }, [mobileNavOpen, closeMobileNav]);

  // 计时器跟随待命状态，避免键盘监听器重新绑定时提前清掉刚启动的计时器。
  useEffect(() => {
    if (!chordArmed) return;
    const timer = window.setTimeout(disarmChord, 2400);
    return () => window.clearTimeout(timer);
  }, [chordArmed, disarmChord]);

  // 同步界面密度与 6 套主题皮肤至根元素
  useEffect(() => {
    applyDensity(density);
  }, [density]);

  useEffect(() => {
    applyTheme(theme, quoteColorMode, customQuoteColors);
  }, [theme, quoteColorMode, customQuoteColors]);

  // 提取当前路由下的焦点证券（兼容 /stock/:symbol、/technical/:symbol 与 ?symbol= 参数）
  const activeFocusSymbol = useMemo(() => {
    if (location.pathname.startsWith("/stock/")) {
      const sym = decodeURIComponent(location.pathname.replace("/stock/", "")).trim();
      if (sym) return sym;
    }
    if (location.pathname.startsWith("/technical/")) {
      const sym = decodeURIComponent(location.pathname.replace("/technical/", "")).trim();
      if (sym) return sym;
    }
    return searchParams.get("symbol")?.trim() || "";
  }, [location.pathname, searchParams]);

  useEffect(() => {
    if (activeFocusSymbol) {
      setLastSymbol(activeFocusSymbol);
      try {
        window.localStorage.setItem(STORAGE_LAST_SYM_KEY, activeFocusSymbol);
      } catch {
        // ignore
      }
    }
  }, [activeFocusSymbol]);

  const toggleSidebar = useCallback(() => {
    setShowBottomTape(!showBottomTape);
  }, [showBottomTape, setShowBottomTape]);

  useEffect(() => {
    if (pendingCopilotPrompt) setActiveDock("copilot");
  }, [pendingCopilotPrompt]);

  const navGroups = useMemo(() => buildNavGroups(lastSymbol), [lastSymbol]);
  const flatNavItems = useMemo(() => navGroups.flatMap((g) => g.items), [navGroups]);

  const currentPageLabel = useMemo(() => {
    const matched = flatNavItems.find((n) => {
      if (n.to === "/") return location.pathname === "/";
      if (n.id === "technical") {
        return location.pathname.startsWith("/stock") || location.pathname.startsWith("/technical");
      }
      return location.pathname.startsWith(n.to);
    });
    return matched?.label || "投研终端";
  }, [flatNavItems, location.pathname]);

  // 记录最近访问路由并同步窗口标题（个股页加载行情后会进一步覆写实时价格标题）
  useEffect(() => {
    const isStockPage =
      location.pathname.startsWith("/stock/") || location.pathname.startsWith("/technical/");
    if (!isStockPage) {
      document.title = `${currentPageLabel} · AlphaPulse`;
    } else {
      document.title = `${activeFocusSymbol || "个股分析"} · AlphaPulse`;
    }
    recordRoute(location.pathname + location.search, currentPageLabel);
  }, [location.pathname, location.search, currentPageLabel, activeFocusSymbol, recordRoute]);

  // 路由切换时复位滚动条；浏览器后退/前进（POP）时恢复先前滚动位置
  useEffect(() => {
    const el = mainRef.current;
    if (!el) return;
    if (navType === "POP") {
      const saved = scrollPositionsRef.current.get(location.key) ?? 0;
      el.scrollTop = saved;
    } else {
      el.scrollTop = 0;
    }
  }, [location.key, navType]);

  // 系统健康与模型状态查询（离线/启动阶段 1.5s 快速重连，在线后盘中 25s、休市 60s 低开销轮询）
  const { data: lastHealth, isError: healthError } = useQuery({
    queryKey: ["system-health"],
    queryFn: ({ signal }) => api.getSystemHealth({ signal }),
    staleTime: 20_000,
    retry: 0,
    refetchInterval: (q) =>
      !q.state.data || q.state.status === "error"
        ? 1_500
        : q.state.data.is_market_live
          ? 25_000
          : 60_000,
  });
  // 后台刷新失败时仍会保留上一次成功的数据，不能据此跳过宿主探测和重连后的刷新。
  const health = healthError ? undefined : lastHealth;

  // 桌面端启动/离线期间轮询宿主后端阶段状态（区分“首次解压初始化 / 启动中 / 异常离线”）
  const [desktopBackendStatus, setDesktopBackendStatus] = useState<DesktopBackendStatus | null>(
    null
  );
  useEffect(() => {
    if (!isTauriRuntime() || health) {
      setDesktopBackendStatus(null);
      return;
    }
    let cancelled = false;
    const poll = async () => {
      const status = await getDesktopBackendStatus();
      if (!cancelled) setDesktopBackendStatus(status);
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 1_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [health]);

  // 后端从离线/冷启动恢复在线时，自动重刷当前活跃页面查询，消除首屏初始失败残留
  const hadOfflineRef = useRef(false);
  useEffect(() => {
    if (!health) {
      hadOfflineRef.current = true;
      return;
    }
    if (hadOfflineRef.current) {
      hadOfflineRef.current = false;
      void queryClient.invalidateQueries({
        refetchType: "active",
        predicate: query => query.queryKey[0] !== "system-health",
      });
    }
  }, [health, queryClient]);

  const refreshCurrentPage = useCallback(() => {
    void refreshActivePage();
    toast.info(`正在刷新「${currentPageLabel}」数据…`, { durationMs: 1600 });
  }, [currentPageLabel]);

  // 全局键盘快捷键：Ctrl+K / Ctrl+J / [ / ? / R / G+模块键
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const inEditable =
        !!target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        disarmChord();
        setCmdOpen((v) => !v);
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") {
        e.preventDefault();
        disarmChord();
        toggleCopilot();
        return;
      }

      if (
        inEditable ||
        e.ctrlKey ||
        e.metaKey ||
        e.altKey ||
        cmdOpen ||
        helpOpen ||
        (hasActiveOverlay() && !isTopOverlay("workspace-chord"))
      ) {
        return;
      }

      const upper = e.key.toUpperCase();

      if (chordArmed) {
        e.preventDefault();
        disarmChord();
        const hit = flatNavItems.find((item) => item.chordKey === upper);
        if (hit) {
          navigate(hit.to);
        }
        return;
      }

      if (e.key === "[") {
        e.preventDefault();
        toggleSidebar();
      } else if (e.key === "]") {
        e.preventDefault();
        toggleMiniRail();
      } else if (e.key === "?") {
        e.preventDefault();
        setHelpOpen((v) => !v);
      } else if (upper === "R" && !e.shiftKey) {
        e.preventDefault();
        refreshCurrentPage();
      } else if (upper === "G" && !e.shiftKey) {
        e.preventDefault();
        setChordArmed(true);
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    chordArmed,
    disarmChord,
    cmdOpen,
    helpOpen,
    flatNavItems,
    navigate,
    toggleCopilot,
    toggleMiniRail,
    toggleSidebar,
    refreshCurrentPage,
  ]);

  return (
    <div className="fey-stage flex h-screen w-full max-w-full flex-col overflow-hidden text-fg">
      <Sidebar
        collapsed={false}
        mobileOpen={mobileNavOpen}
        onCloseMobile={closeMobileNav}
        onToggle={toggleSidebar}
        navGroups={navGroups}
        health={health}
      />

      <TopBar
        health={health}
        healthError={healthError}
        backendPhase={desktopBackendStatus?.phase}
        backendMessage={desktopBackendStatus?.message}
        navGroups={navGroups}
        activityTriggerRef={setActivityTrigger}
        copilotOpen={copilotOpen}
        miniRailOpen={miniRailOpen}
        chordArmed={chordArmed}
        onOpenCommand={() => setCmdOpen(true)}
        onOpenMobileNav={() => setMobileNavOpen(true)}
        onToggleCopilot={toggleCopilot}
        onToggleMiniRail={toggleMiniRail}
      />

      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        <div className="relative flex min-w-0 flex-1 flex-col">
          {/* 页签独占一行，主区的滚动、锚点和键盘聚焦都以页签下缘为起点。 */}
          <div className="mx-auto flex w-full max-w-[calc(2400px+3.5rem)] shrink-0 items-center gap-2 bg-canvas px-3 sm:px-6 2xl:px-7">
            <div
              ref={setHubBarHost}
              className="hub-tabbar peer @container/hub flex min-w-0 flex-1 flex-wrap items-center justify-between gap-x-3 empty:hidden"
            />
            <ScrollToTopButton mainRef={mainRef} resetKey={location.pathname} />
          </div>
          <main
            ref={mainRef}
            onScroll={(e) => {
              scrollPositionsRef.current.set(location.key, e.currentTarget.scrollTop);
            }}
            className="@container/main main-scroll-shell min-h-0 flex-1 overflow-y-auto border-line px-6 py-4 has-[.fey-hub-content]:border-t has-[.fey-hub-content]:pt-2 max-sm:pl-3 max-sm:has-[.fey-hub-content]:pr-3 2xl:px-7"
          >
            <div className="mx-auto w-full max-w-[2400px]">
              <ErrorBoundary resetKey={location.pathname}>
                <Outlet context={hubBarHost} />
              </ErrorBoundary>
            </div>
          </main>
        </div>

        <ActivityCenter
          trigger={activityTrigger}
          open={activeDock === "activity"}
          onOpenChange={setActivityOpen}
        />
        <WatchlistMiniRail
          open={miniRailOpen}
          onSwitchToCopilot={toggleCopilot}
          onClose={closeDock}
        />

        {copilotMounted && (
          <ErrorBoundary resetKey="copilot-drawer">
            <Suspense fallback={null}>
              <CopilotDrawer
                open={copilotOpen}
                onClose={closeDock}
                onSwitchToWatchlist={toggleMiniRail}
                pageContext={currentPageLabel}
                focusSymbol={activeFocusSymbol}
              />
            </Suspense>
          </ErrorBoundary>
        )}
      </div>

      <BottomTickerBar health={health} onOpenShortcutHelp={() => setHelpOpen(true)} />

      <ChordPaletteHud
        armed={chordArmed}
        items={flatNavItems}
        onSelect={(to) => {
          disarmChord();
          navigate(to);
        }}
        onCancel={disarmChord}
      />

      <StockContextMenu />

      {peekOpen && (
        <ErrorBoundary resetKey="stock-quick-peek">
          <Suspense fallback={null}>
            <StockQuickPeekModal />
          </Suspense>
        </ErrorBoundary>
      )}

      {linkageOpen && (
        <ErrorBoundary resetKey="sector-linkage-drawer">
          <Suspense fallback={null}>
            <SectorLinkageDrawer />
          </Suspense>
        </ErrorBoundary>
      )}

      {cmdOpen && (
        <Suspense fallback={null}>
          <CommandPalette
            open={cmdOpen}
            onClose={() => setCmdOpen(false)}
            flatNavItems={flatNavItems}
            lastSymbol={lastSymbol}
            focusSymbol={activeFocusSymbol}
            sidebarCollapsed={!showBottomTape}
            onToggleSidebar={toggleSidebar}
            onToggleCopilot={toggleCopilot}
            onOpenShortcutHelp={() => setHelpOpen(true)}
            onRefreshCurrentPage={refreshCurrentPage}
          />
        </Suspense>
      )}

      {helpOpen && (
        <Suspense fallback={null}>
          <ShortcutHelpModal
            open={helpOpen}
            onClose={() => setHelpOpen(false)}
            navGroups={navGroups}
          />
        </Suspense>
      )}

      <ToastViewport />
    </div>
  );
}
