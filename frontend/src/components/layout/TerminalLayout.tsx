/**
 * 终端主外壳（TerminalLayout v2.0）：
 * - 编排可折叠 Sidebar、全局状态 TopBar、主滚动工作区与右侧挤压式停靠 CopilotDrawer；
 * - 管理全局键盘体系（Ctrl+K / Ctrl+J / [ / ? / R 刷新 / G+字母序列模块直达）；
 * - 自动维护路由切换滚动复位与历史回退恢复、窗口标题更新及密度令牌同步。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Outlet,
  useLocation,
  useNavigate,
  useNavigationType,
  useSearchParams,
} from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { useRecents } from "../../stores/recents";
import { applyDensity, applyTheme, useSettings } from "../../stores/settings";
import { toast } from "../../stores/toast";
import { CopilotDrawer } from "../ai/CopilotDrawer";
import { StockQuickPeekModal } from "../modals/StockQuickPeekModal";
import { ErrorBoundary } from "../ui/ErrorBoundary";
import { ToastViewport } from "../ui/ToastViewport";
import { CommandPalette } from "./CommandPalette";
import { buildNavGroups } from "./navConfig";
import { ShortcutHelpModal } from "./ShortcutHelpModal";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";
import { WatchlistMiniRail } from "./WatchlistMiniRail";

const STORAGE_SIDEBAR_KEY = "alphapulse.sidebar_collapsed";
const STORAGE_LAST_SYM_KEY = "alphapulse.last_symbol";
const STORAGE_COPILOT_OPEN_KEY = "alphapulse.copilot_open";
const STORAGE_MINI_RAIL_KEY = "alphapulse.mini_rail_open";

export function TerminalLayout() {
  const navigate = useNavigate();
  const location = useLocation();
  const navType = useNavigationType();
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();

  const density = useSettings((s) => s.density);
  const theme = useSettings((s) => s.theme);
  const quoteColorMode = useSettings((s) => s.quoteColorMode);
  const recordRoute = useRecents((s) => s.recordRoute);

  const mainRef = useRef<HTMLElement | null>(null);
  const scrollPositionsRef = useRef<Map<string, number>>(new Map());
  const chordTimerRef = useRef<number | undefined>(undefined);
  const autoCollapsedByCopilotRef = useRef(false);

  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem(STORAGE_SIDEBAR_KEY) === "1";
    } catch {
      return false;
    }
  });

  const [lastSymbol, setLastSymbol] = useState<string>(() => {
    try {
      return window.localStorage.getItem(STORAGE_LAST_SYM_KEY) || "600519.SH";
    } catch {
      return "600519.SH";
    }
  });

  const [copilotOpen, setCopilotOpen] = useState<boolean>(() => {
    try {
      return window.sessionStorage.getItem(STORAGE_COPILOT_OPEN_KEY) === "1";
    } catch {
      return false;
    }
  });

  const [miniRailOpen, setMiniRailOpen] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem(STORAGE_MINI_RAIL_KEY) === "1";
    } catch {
      return false;
    }
  });

  const closeCopilot = useCallback(() => {
    setCopilotOpen(false);
    try {
      window.sessionStorage.setItem(STORAGE_COPILOT_OPEN_KEY, "0");
    } catch {
      // ignore
    }
    if (autoCollapsedByCopilotRef.current) {
      autoCollapsedByCopilotRef.current = false;
      setCollapsed(false);
    }
  }, []);

  const toggleMiniRail = useCallback(() => {
    if (copilotOpen) {
      closeCopilot();
      setMiniRailOpen(true);
      try {
        window.localStorage.setItem(STORAGE_MINI_RAIL_KEY, "1");
      } catch {
        // ignore
      }
      return;
    }
    setMiniRailOpen((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(STORAGE_MINI_RAIL_KEY, next ? "1" : "0");
      } catch {
        // ignore
      }
      return next;
    });
  }, [copilotOpen, closeCopilot]);

  // 页面首次挂载（含 sessionStorage 恢复 Ctrl+J 展开态）及窗口缩放时，窄视口自动收起左侧栏防止主工作区挤压裁切
  useEffect(() => {
    if (!copilotOpen) return;
    const syncNarrowCollapse = () => {
      if (window.innerWidth < 1480) {
        setCollapsed((wasCollapsed) => {
          if (!wasCollapsed) {
            autoCollapsedByCopilotRef.current = true;
            return true;
          }
          return wasCollapsed;
        });
      }
    };
    syncNarrowCollapse();
    window.addEventListener("resize", syncNarrowCollapse);
    return () => window.removeEventListener("resize", syncNarrowCollapse);
  }, [copilotOpen]);

  const [cmdOpen, setCmdOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [chordArmed, setChordArmed] = useState(false);

  // 路由切换或按 Esc 时自动收起窄屏侧边抽屉
  useEffect(() => {
    setMobileNavOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!mobileNavOpen) return;
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMobileNavOpen(false);
    };
    window.addEventListener("keydown", onEsc);
    return () => window.removeEventListener("keydown", onEsc);
  }, [mobileNavOpen]);

  // 同步界面密度与 6 套主题皮肤至根元素
  useEffect(() => {
    applyDensity(density);
  }, [density]);

  useEffect(() => {
    applyTheme(theme, quoteColorMode);
  }, [theme, quoteColorMode]);

  // 提取当前路由下的焦点证券（兼容 /technical/:symbol 与 ?symbol= 参数）
  const activeFocusSymbol = useMemo(() => {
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
    autoCollapsedByCopilotRef.current = false;
    setCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(STORAGE_SIDEBAR_KEY, next ? "1" : "0");
      } catch {
        // ignore
      }
      return next;
    });
  }, []);

  const toggleCopilot = useCallback(() => {
    setCopilotOpen((prev) => {
      const next = !prev;
      try {
        window.sessionStorage.setItem(STORAGE_COPILOT_OPEN_KEY, next ? "1" : "0");
      } catch {
        // ignore
      }
      // 在窄视口打开停靠副驾驶时自动收起左侧栏，关闭后若未手动改动则自动恢复展开态
      if (next && window.innerWidth < 1480) {
        setCollapsed((wasCollapsed) => {
          if (!wasCollapsed) {
            autoCollapsedByCopilotRef.current = true;
            return true;
          }
          return wasCollapsed;
        });
      } else if (!next && autoCollapsedByCopilotRef.current) {
        autoCollapsedByCopilotRef.current = false;
        setCollapsed(false);
      }
      return next;
    });
  }, []);

  const navGroups = useMemo(() => buildNavGroups(lastSymbol), [lastSymbol]);
  const flatNavItems = useMemo(() => navGroups.flatMap((g) => g.items), [navGroups]);

  const currentPageLabel = useMemo(() => {
    const matched = flatNavItems.find((n) => {
      if (n.to === "/") return location.pathname === "/";
      if (n.id === "technical") return location.pathname.startsWith("/technical");
      return location.pathname.startsWith(n.to);
    });
    return matched?.label || "投研终端";
  }, [flatNavItems, location.pathname]);

  // 记录最近访问路由并同步窗口标题（个股页加载行情后会进一步覆写实时价格标题）
  useEffect(() => {
    if (!location.pathname.startsWith("/technical/")) {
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

  // 系统健康与模型状态查询（20s 共享缓存）
  const { data: health, isError: healthError } = useQuery({
    queryKey: ["system-health"],
    queryFn: ({ signal }) => api.getSystemHealth({ signal }),
    staleTime: 15_000,
    refetchInterval: 20_000,
  });

  const refreshCurrentPage = useCallback(() => {
    void queryClient.invalidateQueries({ refetchType: "active" });
    window.dispatchEvent(new CustomEvent("alphapulse:refresh"));
    toast.info(`正在刷新「${currentPageLabel}」数据…`, { durationMs: 1600 });
  }, [queryClient, currentPageLabel]);

  // 全局键盘快捷键：Ctrl+K / Ctrl+J / [ / ? / R / G+模块键
  useEffect(() => {
    const disarmChord = () => {
      window.clearTimeout(chordTimerRef.current);
      setChordArmed(false);
    };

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

      if (inEditable || e.ctrlKey || e.metaKey || e.altKey || cmdOpen || helpOpen) {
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
      } else if (e.key === "?") {
        e.preventDefault();
        setHelpOpen((v) => !v);
      } else if (upper === "R" && !e.shiftKey) {
        e.preventDefault();
        refreshCurrentPage();
      } else if (upper === "G" && !e.shiftKey) {
        e.preventDefault();
        setChordArmed(true);
        window.clearTimeout(chordTimerRef.current);
        chordTimerRef.current = window.setTimeout(() => setChordArmed(false), 1400);
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.clearTimeout(chordTimerRef.current);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [
    chordArmed,
    cmdOpen,
    helpOpen,
    flatNavItems,
    navigate,
    toggleCopilot,
    toggleSidebar,
    refreshCurrentPage,
  ]);

  return (
    <div className="flex h-screen w-full max-w-full overflow-hidden bg-canvas text-fg">
      <Sidebar
        collapsed={collapsed}
        mobileOpen={mobileNavOpen}
        onCloseMobile={() => setMobileNavOpen(false)}
        onToggle={toggleSidebar}
        navGroups={navGroups}
        health={health}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar
          health={health}
          healthError={healthError}
          copilotOpen={copilotOpen}
          miniRailOpen={miniRailOpen && !copilotOpen}
          chordArmed={chordArmed}
          onOpenCommand={() => setCmdOpen(true)}
          onOpenMobileNav={() => setMobileNavOpen(true)}
          onToggleCopilot={toggleCopilot}
          onToggleMiniRail={toggleMiniRail}
          onOpenShortcutHelp={() => setHelpOpen(true)}
        />

        <div className="flex min-h-0 flex-1 overflow-hidden">
          <main
            ref={mainRef}
            onScroll={(e) => {
              scrollPositionsRef.current.set(location.key, e.currentTarget.scrollTop);
            }}
            className="@container/main min-w-0 flex-1 overflow-y-auto p-4"
          >
            <ErrorBoundary resetKey={location.pathname}>
              <Outlet />
            </ErrorBoundary>
          </main>

          <WatchlistMiniRail
            open={miniRailOpen && !copilotOpen}
            onClose={() => {
              setMiniRailOpen(false);
              try {
                window.localStorage.setItem(STORAGE_MINI_RAIL_KEY, "0");
              } catch {
                // ignore
              }
            }}
          />

          <CopilotDrawer
            open={copilotOpen}
            onClose={closeCopilot}
            pageContext={currentPageLabel}
            focusSymbol={activeFocusSymbol}
          />
        </div>
      </div>

      <StockQuickPeekModal />

      <CommandPalette
        open={cmdOpen}
        onClose={() => setCmdOpen(false)}
        flatNavItems={flatNavItems}
        lastSymbol={lastSymbol}
        focusSymbol={activeFocusSymbol}
        sidebarCollapsed={collapsed}
        onToggleSidebar={toggleSidebar}
        onToggleCopilot={toggleCopilot}
        onOpenShortcutHelp={() => setHelpOpen(true)}
        onRefreshCurrentPage={refreshCurrentPage}
      />

      <ShortcutHelpModal
        open={helpOpen}
        onClose={() => setHelpOpen(false)}
        navGroups={navGroups}
      />

      <ToastViewport />
    </div>
  );
}
