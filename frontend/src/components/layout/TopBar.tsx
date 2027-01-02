/**
 * Fey Atelier 悬浮灵动顶栏（TopBar v6.0）：
 * - 左侧：品牌标识 + 窄屏菜单按钮 + 独立 1s 交易时段时钟胶囊（不触发整条顶栏重渲染）；
 * - 中部：居中磨砂悬浮灵动导航岛（9 大高频工作台短字一行全呈 + ⌘K 全局融合搜索触发器）；
 * - 右侧：实时预警铃铛、主题皮肤调色盘、系统中心齿轮、统一右侧停靠坞（自选 / AI 助手）与 Tauri 窗口控制。
 */

import { memo, useEffect, useMemo, useState } from "react";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import { useIsFetching, useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bot,
  Download,
  Loader2,
  Menu,
  PanelRight,
  Search,
  Settings,
  WifiOff,
} from "lucide-react";
import { useActiveNavScroll } from "../../hooks/useActiveNavScroll";
import { useMarketConnection, useMarketSocket } from "../../hooks/useMarketSocket";
import { api } from "../../lib/api";
import { evaluatePlanLiveState } from "../../lib/battlePlanEval";
import {
  handleDesktopDragMouseDown,
  handleDesktopTitleDoubleClick,
  isTauriRuntime,
} from "../../lib/env";
import { computeSessionCountdown, formatSessionLabel } from "../../lib/format";
import { useCopilotContext } from "../../stores/copilotContext";
import { useDesktopUpdater } from "../../stores/desktopUpdater";
import type { SystemHealth } from "../../types/market";
import { IconButton } from "../ui/Button";
import { ConfirmPopover } from "../ui/ConfirmPopover";
import { Kbd } from "../ui/Tooltip";
import type { NavGroup } from "./navConfig";
import { ThemePopover } from "./ThemePopover";
import { LiveAlertsBell } from "./TopBar.LiveAlertsBell";
import { WindowControls } from "./WindowControls";

const SessionClock = memo(function SessionClock({
  session,
  healthError,
  backendPhase,
  statusDotColor,
  connected,
  source,
  onNavigate,
}: {
  session: string;
  healthError: boolean;
  backendPhase?: string;
  statusDotColor: string;
  connected: boolean;
  source: string;
  onNavigate: (to: string) => void;
}) {
  const [nowMs, setNowMs] = useState(() => Date.now());

  useEffect(() => {
    if (session === "closed" || session === "post_market") return;
    const t = window.setInterval(() => {
      if (!document.hidden) setNowMs(Date.now());
    }, 1000);
    return () => window.clearInterval(t);
  }, [session]);

  const countdown = computeSessionCountdown(session, nowMs);
  const cnTime = new Date(nowMs).toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "Asia/Shanghai",
  });
  const isAuctionWindow =
    session === "auction_cancel" ||
    session === "auction_locked" ||
    session === "auction_match";
  const isTailWindow = session === "afternoon" && cnTime >= "14:25" && cnTime <= "15:00";

  return (
    <div
      className="hidden shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-line bg-surface/70 px-2.5 py-1 text-muted min-[1360px]:inline-flex"
      title={
        connected
          ? `实时行情推送已连接 (${source || "主行情源"})`
          : "实时行情推送重连中"
      }
    >
      <span className="dot shrink-0" style={{ background: statusDotColor }} />
      <span className="text-2xs font-medium text-fg">
        {backendPhase === "extracting"
          ? "初始化"
          : backendPhase === "starting"
            ? "启动中"
            : healthError
              ? "离线"
              : formatSessionLabel(session)}
      </span>
      {countdown ? (
        <span
          className={`num text-2xs ${
            countdown.isUrgent ? "font-semibold text-accent" : "text-faint"
          }`}
        >
          {countdown.label}
        </span>
      ) : (
        <span className="num hidden text-2xs text-faint 2xl:inline">{cnTime}</span>
      )}
      {isAuctionWindow && (
        <button
          type="button"
          onClick={() => onNavigate("/battle?tab=auction")}
          className="rounded-full bg-accent-soft px-1.5 py-0.5 text-2xs font-medium text-accent-strong transition-colors hover:bg-accent/25"
          title="早盘竞价黄金窗口：一键直达集合竞价分析"
        >
          竞价 →
        </button>
      )}
      {isTailWindow && (
        <button
          type="button"
          onClick={() => onNavigate("/battle")}
          className="rounded-full bg-warn/15 px-1.5 py-0.5 text-2xs font-medium text-warn transition-colors hover:bg-warn/25"
          title="尾盘 14:25–15:00 关键窗口：一键直达盘中作战室"
        >
          尾盘 →
        </button>
      )}
    </div>
  );
});

interface Props {
  health?: SystemHealth | null;
  healthError?: boolean;
  backendPhase?: string;
  backendMessage?: string;
  navGroups: NavGroup[];
  activityTriggerRef: (node: HTMLDivElement | null) => void;
  copilotOpen: boolean;
  miniRailOpen?: boolean;
  chordArmed: boolean;
  onOpenCommand: () => void;
  onOpenMobileNav?: () => void;
  onToggleCopilot: () => void;
  onToggleMiniRail?: () => void;
}

export function TopBar({
  health,
  healthError = false,
  backendPhase,
  backendMessage,
  navGroups,
  activityTriggerRef,
  copilotOpen,
  miniRailOpen = false,
  chordArmed,
  onOpenCommand,
  onOpenMobileNav,
  onToggleCopilot,
  onToggleMiniRail,
}: Props) {
  const navigate = useNavigate();
  const location = useLocation();
  const navRef = useActiveNavScroll(location.pathname);
  const fetchingCount = useIsFetching();
  const wsConn = useMarketConnection();
  const copilotRunning = useCopilotContext((s) => s.isRunning);

  const primaryNavItems = useMemo(
    () => navGroups.flatMap((g) => g.items.filter((i) => !i.footer)),
    [navGroups]
  );

  // 订阅当日盘前作战计划实时触发状态
  const todayPlanQuery = useQuery({
    queryKey: ["battle-plan", "today"],
    queryFn: ({ signal }) => api.getBattlePlan(undefined, { signal }),
    staleTime: 45_000,
  });
  const planSyms = useMemo(
    () => (todayPlanQuery.data?.items || []).map((p) => p.symbol),
    [todayPlanQuery.data?.items]
  );
  const planWs = useMarketSocket(planSyms);
  const livePlanTrigger = useMemo(() => {
    const items = todayPlanQuery.data?.items || [];
    let firstInvalidated: { symbol: string; name: string; detail: string } | null = null;
    let firstReady: { symbol: string; name: string; detail: string } | null = null;
    let invCnt = 0;
    let readyCnt = 0;
    for (const p of items) {
      const livePx = planWs.quotes[p.symbol]?.price ?? p.live_price;
      const st = evaluatePlanLiveState(p, livePx);
      if (st?.code === "invalidated") {
        invCnt += 1;
        if (!firstInvalidated) firstInvalidated = { symbol: p.symbol, name: p.name, detail: st.detail };
      } else if (st?.code === "ready" || st?.code === "target_hit") {
        readyCnt += 1;
        if (!firstReady) firstReady = { symbol: p.symbol, name: p.name, detail: st.detail };
      }
    }
    return { invCnt, readyCnt, firstInvalidated, firstReady };
  }, [todayPlanQuery.data?.items, planWs.quotes]);

  const activeSession = wsConn.session !== "closed" ? wsConn.session : health?.session || "closed";
  const isMarketLive = wsConn.isLive || Boolean(health?.is_market_live);
  const isBackendBooting =
    !health && (backendPhase === "extracting" || backendPhase === "starting");

  const statusDotColor = isBackendBooting
    ? "var(--color-accent)"
    : healthError
      ? "var(--color-danger)"
      : isMarketLive
        ? wsConn.connected
          ? "var(--color-ok)"
          : "var(--color-warn)"
        : "var(--color-accent)";

  const isDesktop = isTauriRuntime();
  // 桌面端还要给窗口控制键预留宽度，窄窗口优先保留九个工作台入口。
  const auxiliaryLabel = isDesktop ? "min-[72rem]:inline" : "sm:inline";
  const isSettingsActive = location.pathname.startsWith("/settings");
  const updateStatus = useDesktopUpdater((s) => s.status);
  const updateInstalling = useDesktopUpdater((s) => s.installing);
  const installConfirmOpen = useDesktopUpdater((s) => s.installConfirmOpen);
  const setInstallConfirmOpen = useDesktopUpdater((s) => s.setInstallConfirmOpen);
  const installNow = useDesktopUpdater((s) => s.installNow);
  const updateVer = updateStatus?.latest_release?.version || "";
  const updatePhase = updateStatus?.phase || "idle";
  const updateSkipped = Boolean(updateVer && updateStatus?.config.skipped_version === updateVer);
  const updateReady = isDesktop && !updateSkipped && updatePhase === "ready" && Boolean(updateVer);
  const updateIsInstalling = isDesktop && (updatePhase === "installing" || updateInstalling);
  const updateManualAvailable =
    isDesktop &&
    !updateSkipped &&
    updatePhase === "available" &&
    Boolean(updateVer) &&
    (!updateStatus?.config.auto_update_enabled ||
      !updateStatus?.latest_release?.asset_download_url);

  return (
    <div className="shrink-0">
      <header
        style={{ zIndex: "var(--z-header)" }}
        onMouseDown={handleDesktopDragMouseDown}
        onDoubleClick={handleDesktopTitleDoubleClick}
        className={`relative flex h-[54px] min-w-0 select-none items-center justify-between gap-2 overflow-x-clip border-b border-line/70 backdrop-blur-md sm:gap-3 ${
          isDesktop ? "pl-3 pr-0 sm:pl-4" : "px-3 sm:px-5"
        }`}
      >
        {/* 左侧：窄屏菜单 + AlphaPulse 品牌徽标 + 交易时钟胶囊 */}
        <div className="flex shrink-0 items-center gap-2.5">
          {onOpenMobileNav && (
            <IconButton
              aria-label="打开导航菜单"
              title="打开工作台导航菜单"
              onClick={onOpenMobileNav}
              className="md:hidden"
            >
              <Menu className="h-4 w-4" />
            </IconButton>
          )}
          <button
            type="button"
            onClick={() => navigate("/")}
            className="flex shrink-0 items-center gap-2 text-left transition-opacity hover:opacity-90"
            title="返回市场总览 (G O)"
          >
            <span
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[10px] shadow-sm"
              style={{
                background: "linear-gradient(135deg, var(--color-up), var(--color-accent))",
              }}
            >
              <img
                src="/logo.png"
                alt="AlphaPulse"
                className="h-4 w-4 rounded-xs object-contain"
              />
            </span>
            <span className={`hidden text-sm font-semibold tracking-tight text-fg-strong ${auxiliaryLabel}`}>
              AlphaPulse
            </span>
          </button>

          <SessionClock
            session={activeSession}
            healthError={healthError}
            backendPhase={isBackendBooting ? backendPhase : undefined}
            statusDotColor={statusDotColor}
            connected={wsConn.connected}
            source={wsConn.source}
            onNavigate={(to) => navigate(to)}
          />
        </div>

        {/* 中部：Fey Atelier 磨砂悬浮灵动导航岛（9 大高频工作台一行直达 + ⌘K 命令搜索） */}
        <nav
          aria-label="主工作台灵动导航"
          data-no-drag
          className="fey-glass hidden min-w-0 items-center gap-0.5 rounded-full px-1.5 py-1 md:flex"
        >
          <div ref={navRef} className="flex min-w-0 items-center gap-0.5 overflow-x-auto">
            {primaryNavItems.map((item) => {
              const isTechnicalRoute =
                item.id === "technical" &&
                (location.pathname.startsWith("/stock") ||
                  location.pathname.startsWith("/technical"));
              return (
                <NavLink
                  key={item.id}
                  to={item.to}
                  end={item.to === "/"}
                  title={`${item.label} (快捷键 G ${item.chordKey})`}
                  className={({ isActive }) => {
                    const active = isActive || isTechnicalRoute;
                    return `shrink-0 rounded-full px-1.5 py-1 text-xs whitespace-nowrap transition-colors min-[74rem]:px-2 xl:px-2.5 ${
                      active
                        ? "bg-accent-soft font-semibold text-accent-strong"
                        : "text-muted hover:bg-hover/70 hover:text-fg-strong"
                    }`;
                  }}
                >
                  {item.shortLabel}
                </NavLink>
              );
            })}
          </div>
          <span className="mx-1 h-3.5 w-px shrink-0 bg-line-strong" aria-hidden="true" />
          <button
            type="button"
            onClick={onOpenCommand}
            aria-label="搜证券 / 命令"
            title="搜索证券 / 执行命令 (Ctrl+K)"
            className="inline-flex shrink-0 items-center gap-1.5 rounded-full px-2 py-1 text-xs text-muted transition-colors hover:bg-hover/70 hover:text-fg-strong xl:px-2.5"
          >
            <Search className="h-3.5 w-3.5 text-accent" />
            <span className="hidden 2xl:inline">搜索</span>
            <Kbd className="hidden xl:inline-flex">Ctrl+K</Kbd>
          </button>
        </nav>

        {/* 右侧：窄屏搜索 + 计划提醒 + G键提示 + 告警铃铛 + 主题 + 设置齿轮 + 右侧停靠坞 + 窗口按钮 */}
        <div data-no-drag className="flex h-full shrink-0 items-center gap-1.5 text-sm max-[360px]:gap-0.5">
          <IconButton
            aria-label="搜证券 / 命令"
            title="搜证券 / 命令 (Ctrl+K)"
            onClick={onOpenCommand}
            className="md:hidden"
          >
            <Search className="h-3.5 w-3.5 text-accent" />
          </IconButton>

          {chordArmed && (
            <span className="num hidden rounded-full border border-accent bg-accent-soft px-2 py-0.5 text-2xs font-medium text-accent-strong sm:inline">
              G- …
            </span>
          )}

          {livePlanTrigger.invCnt > 0 && livePlanTrigger.firstInvalidated && (
            <button
              type="button"
              onClick={() =>
                navigate(`/stock/${encodeURIComponent(livePlanTrigger.firstInvalidated!.symbol)}`)
              }
              className="hidden shrink-0 items-center gap-1 rounded-full bg-danger/15 px-2 py-0.5 text-2xs font-semibold text-danger hover:bg-danger/25 2xl:inline-flex"
              title={`今日作战计划触发作废：${livePlanTrigger.firstInvalidated.name} · ${livePlanTrigger.firstInvalidated.detail}`}
            >
              破位 {livePlanTrigger.invCnt}
            </button>
          )}
          {livePlanTrigger.invCnt === 0 && livePlanTrigger.readyCnt > 0 && livePlanTrigger.firstReady && (
            <button
              type="button"
              onClick={() =>
                navigate(`/stock/${encodeURIComponent(livePlanTrigger.firstReady!.symbol)}`)
              }
              className="hidden shrink-0 items-center gap-1 rounded-full bg-accent-soft px-2 py-0.5 text-2xs font-semibold text-accent-strong hover:bg-accent/25 2xl:inline-flex"
              title={`今日作战计划触发就绪：${livePlanTrigger.firstReady.name} · ${livePlanTrigger.firstReady.detail}`}
            >
              就绪 {livePlanTrigger.readyCnt}
            </button>
          )}

          {updateReady && (
            <ConfirmPopover
              align="right"
              confirmVariant="primary"
              open={installConfirmOpen}
              onOpenChange={setInstallConfirmOpen}
              title={`确定安装 AlphaPulse v${updateVer}？`}
              description="系统将先完成 DuckDB 数据刷盘并安全关闭当前窗口与本地后端，随后自动覆盖升级并重启（个人数据与配置不受影响）。"
              confirmLabel="确定安装"
              cancelLabel="取消"
              onConfirm={() => installNow()}
            >
              {(triggerProps) => (
                <button
                  type="button"
                  {...triggerProps}
                  className="inline-flex shrink-0 items-center gap-1 rounded-full bg-ok/15 px-2.5 py-0.5 text-2xs font-semibold text-ok transition-colors hover:bg-ok/25"
                  title={`新版本 v${updateVer} 已后台下载并校验就绪，点击确认后自动安装并重启`}
                >
                  <Download className="h-3 w-3" />
                  <span className="num">安装 v{updateVer}</span>
                </button>
              )}
            </ConfirmPopover>
          )}

          {!updateReady && updateIsInstalling && (
            <span
              role="status"
              className="inline-flex shrink-0 items-center gap-1 rounded-full bg-accent-soft px-2.5 py-0.5 text-2xs font-semibold text-accent-strong"
              title="正在完成刷盘并启动覆盖升级程序…"
            >
              <Loader2 className="h-3 w-3 animate-spin" />
              <span>正在安装…</span>
            </span>
          )}

          {!updateReady && !updateIsInstalling && updateManualAvailable && (
            <button
              type="button"
              onClick={() => navigate("/settings?tab=settings#desktop-update")}
              className="hidden shrink-0 items-center gap-1 rounded-full bg-accent-soft px-2 py-0.5 text-2xs font-semibold text-accent-strong transition-colors hover:bg-accent/25 sm:inline-flex"
              title={`发现新版本 v${updateVer}，点击查看更新详情`}
            >
              <Download className="h-3 w-3" />
              <span className="num">v{updateVer}</span>
            </button>
          )}

          <div ref={activityTriggerRef} className="contents" />
          <LiveAlertsBell />

          <ThemePopover />

          <IconButton
            aria-label="系统与集成中心"
            title="系统与集成中心 (G C)"
            onClick={() => navigate("/settings")}
            className={isSettingsActive ? "border-accent text-accent" : ""}
          >
            <Settings className="h-3.5 w-3.5" />
          </IconButton>

          {onToggleMiniRail && (
            <IconButton
              aria-label="展开/收起自选与持仓盯盘窄栏 (])"
              aria-pressed={miniRailOpen}
              title="自选与持仓实时盯盘窄栏 (快捷键 ])"
              onClick={onToggleMiniRail}
              className={miniRailOpen ? "border-accent text-accent" : ""}
            >
              <PanelRight className="h-3.5 w-3.5" />
            </IconButton>
          )}

          <button
            type="button"
            onClick={onToggleCopilot}
            aria-label="AI助手"
            aria-pressed={copilotOpen}
            className={`btn btn-sm relative shrink-0 rounded-full ${copilotOpen ? "btn-primary" : ""}`}
            title={
              copilotRunning
                ? "AI 助手正在后台运行中，点击展开查看 (Ctrl+J)"
                : "停靠/收起全局 AI 助手 (Ctrl+J)"
            }
          >
            {copilotRunning ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />
            ) : (
              <Bot className="h-3.5 w-3.5 text-accent" />
            )}
            <span className={`hidden ${auxiliaryLabel}`}>AI助手</span>
            {copilotRunning && !copilotOpen && (
              <span
                aria-hidden="true"
                className="dot absolute -top-0.5 -right-0.5 bg-accent"
                style={{ animation: "fey-pulse 1.4s ease-in-out infinite" }}
              />
            )}
          </button>

          <WindowControls />
        </div>

        {fetchingCount > 0 && <span aria-hidden="true" className="fetch-bar" />}
      </header>

      {(isBackendBooting || healthError || wsConn.warning) && (
        <div
          role="status"
          className="flex items-center justify-between gap-2 border-b border-line bg-surface/80 px-4 py-1.5 text-xs backdrop-blur-sm"
        >
          <span
            className={`inline-flex items-center gap-1.5 ${
              isBackendBooting ? "text-fg" : "text-warn"
            }`}
          >
            {isBackendBooting ? (
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" aria-hidden="true" />
            ) : healthError ? (
              <WifiOff className="h-3.5 w-3.5 shrink-0 text-danger" aria-hidden="true" />
            ) : (
              <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-warn" aria-hidden="true" />
            )}
            <span>
              {isBackendBooting
                ? backendMessage ||
                  (backendPhase === "extracting"
                    ? "首次启动正在初始化内置后端引擎，请稍候…"
                    : "正在启动本地后端服务，请稍候…")
                : healthError
                  ? backendMessage || "无法连接本地后端 API，正在自动重试连接…"
                  : wsConn.warning}
            </span>
          </span>
          <span className="num text-2xs text-faint">
            {isBackendBooting
              ? "后端初始化中"
              : wsConn.connected
                ? "WS 在线"
                : "WS 自动退避重连中"}
          </span>
        </div>
      )}
    </div>
  );
}
