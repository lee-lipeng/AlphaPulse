/**
 * 顶栏状态与控制条（TopBar v4.0）：
 * - 将 1 秒交易倒计时独立抽离为叶子组件 SessionClock，彻底杜绝每秒触发整条顶栏与指数磁带重渲染；
 * - 新增实时告警铃铛浮层（LiveAlertsBell），消费后端 EventBus -> WebSocket 直推告警；
 * - 集成 Ctrl+K 搜索命令框、核心指数磁带、模型路由、主题调色盘、自选窄栏开关 (])、快捷键帮助与 AI 助手开关。
 */

import { memo, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useIsFetching } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bell,
  Bot,
  CheckCheck,
  Keyboard,
  Loader2,
  Menu,
  PanelRight,
  Search,
  Trash2,
  WifiOff,
} from "lucide-react";
import { useMarketConnection } from "../../hooks/useMarketSocket";
import {
  handleDesktopDragMouseDown,
  handleDesktopTitleDoubleClick,
  isTauriRuntime,
} from "../../lib/env";
import { computeSessionCountdown, formatLocalTime, formatSessionLabel } from "../../lib/format";
import { useMarketSocketStore } from "../../stores/marketSocket";
import type { SystemHealth } from "../../types/market";
import { IconButton } from "../ui/Button";
import { Kbd } from "../ui/Tooltip";
import { MarketTape } from "./MarketTape";
import { ThemePopover } from "./ThemePopover";
import { WindowControls } from "./WindowControls";

/** 独立 1s 倒计时叶子组件：仅自身每秒更新，不波及 TopBar 与 MarketTape */
const SessionClock = memo(function SessionClock({
  session,
  healthError,
  backendPhase,
  statusDotColor,
  connected,
  source,
}: {
  session: string;
  healthError: boolean;
  backendPhase?: string;
  statusDotColor: string;
  connected: boolean;
  source: string;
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

  return (
    <div
      className="flex shrink-0 items-center gap-1.5 whitespace-nowrap text-muted"
      title={
        connected
          ? `实时行情推送已连接 (${source || "主行情源"})`
          : "实时行情推送重连中"
      }
    >
      <span className="dot shrink-0" style={{ background: statusDotColor }} />
      <span className="text-xs font-medium text-fg">
        {backendPhase === "extracting"
          ? "初始化引擎"
          : backendPhase === "starting"
            ? "启动后端中"
            : healthError
              ? "后端离线"
              : formatSessionLabel(session)}
      </span>
      {countdown ? (
        <span
          className={`num hidden text-2xs sm:inline ${
            countdown.isUrgent ? "font-semibold text-accent" : "text-faint"
          }`}
        >
          {countdown.label}
        </span>
      ) : (
        <span className="num hidden text-2xs text-faint sm:inline">
          {new Date(nowMs).toLocaleTimeString("zh-CN", {
            hour: "2-digit",
            minute: "2-digit",
            hour12: false,
            timeZone: "Asia/Shanghai",
          })}
        </span>
      )}
    </div>
  );
});

/** 顶栏实时预警铃铛浮层 */
function LiveAlertsBell() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement | null>(null);
  const alerts = useMarketSocketStore((s) => s.alerts);
  const unread = useMarketSocketStore((s) => s.unreadAlerts);
  const markRead = useMarketSocketStore((s) => s.markAlertsRead);
  const clearAlerts = useMarketSocketStore((s) => s.clearAlerts);

  useEffect(() => {
    if (!open) return;
    markRead();
    const onDown = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open, markRead]);

  return (
    <div ref={boxRef} className="relative">
      <IconButton
        aria-label="查看盘中实时预警通知"
        aria-expanded={open}
        title="盘中实时预警通知"
        onClick={() => setOpen((v) => !v)}
        className={`relative ${open ? "border-accent text-accent" : ""}`}
      >
        <Bell className="h-3.5 w-3.5" />
        {unread > 0 && (
          <span className="num absolute -top-0.5 -right-0.5 flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-danger px-1 text-[9px] font-bold text-white">
            {unread > 9 ? "9+" : unread}
          </span>
        )}
      </IconButton>

      {open && (
        <div
          role="dialog"
          aria-label="盘中实时告警中心"
          style={{ zIndex: "var(--z-dropdown)" }}
          className="overlay-surface animate-overlay-in absolute right-0 top-10 w-[336px] overflow-hidden"
        >
          <div className="flex items-center justify-between border-b border-line bg-surface/60 px-3 py-2">
            <span className="text-xs font-semibold text-fg-strong">
              实时告警流 ({alerts.length})
            </span>
            <div className="flex items-center gap-1.5">
              {alerts.length > 0 && (
                <button
                  type="button"
                  onClick={clearAlerts}
                  className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-2xs text-faint hover:bg-raised hover:text-fg"
                >
                  <Trash2 className="h-3 w-3" />
                  清空
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  navigate("/notifications");
                }}
                className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-2xs text-accent hover:bg-raised"
              >
                <CheckCheck className="h-3 w-3" />
                管理规则
              </button>
            </div>
          </div>

          <div className="max-h-72 divide-y divide-line overflow-y-auto">
            {alerts.length === 0 ? (
              <div className="px-4 py-8 text-center text-xs text-faint">
                暂无盘中实时触发告警，命中价格/封单/护盘预警后将在此秒级提醒
              </div>
            ) : (
              alerts.map((al) => (
                <div key={al.id} className="px-3 py-2.5 transition-colors hover:bg-raised/60">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-xs font-semibold text-fg-strong">
                      <span
                        className={`mr-1.5 rounded px-1 py-0.5 text-2xs ${
                          al.priority === "P0"
                            ? "bg-danger/15 text-danger"
                            : al.priority === "P1"
                              ? "bg-warn/15 text-warn"
                              : "bg-surface text-muted"
                        }`}
                      >
                        {al.priority}
                      </span>
                      {al.title}
                    </span>
                    <span className="num shrink-0 text-2xs text-faint">
                      {formatLocalTime(al.created_at).slice(-8)}
                    </span>
                  </div>
                  {al.summary && (
                    <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-muted">
                      {al.summary}
                    </p>
                  )}
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}

interface Props {
  health?: SystemHealth | null;
  healthError?: boolean;
  backendPhase?: string;
  backendMessage?: string;
  copilotOpen: boolean;
  miniRailOpen?: boolean;
  chordArmed: boolean;
  onOpenCommand: () => void;
  onOpenMobileNav?: () => void;
  onToggleCopilot: () => void;
  onToggleMiniRail?: () => void;
  onOpenShortcutHelp: () => void;
}

export function TopBar({
  health,
  healthError = false,
  backendPhase,
  backendMessage,
  copilotOpen,
  miniRailOpen = false,
  chordArmed,
  onOpenCommand,
  onOpenMobileNav,
  onToggleCopilot,
  onToggleMiniRail,
  onOpenShortcutHelp,
}: Props) {
  const navigate = useNavigate();
  const fetchingCount = useIsFetching();
  const wsConn = useMarketConnection();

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

  return (
    <div className="shrink-0">
      <header
        style={{ zIndex: "var(--z-header)" }}
        onMouseDown={handleDesktopDragMouseDown}
        onDoubleClick={handleDesktopTitleDoubleClick}
        className={`relative flex h-12 min-w-0 select-none items-center justify-between gap-2 overflow-x-clip border-b border-line bg-panel sm:gap-3 ${
          isDesktop ? "pl-3 pr-0 sm:pl-4" : "px-3 sm:px-4"
        }`}
      >
        {/* 左侧：窄屏抽屉开关 + 统一命令与证券极速搜索触发器 */}
        <div className="flex min-w-0 shrink items-center gap-2">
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
            onClick={onOpenCommand}
            className="flex h-8 w-32 min-w-0 items-center justify-between gap-1.5 rounded-[var(--radius-sm)] border border-line-strong bg-canvas px-2.5 text-sm text-faint transition-colors hover:border-line-hover hover:text-muted sm:w-40 lg:w-48 2xl:w-60"
          >
            <span className="flex min-w-0 items-center gap-1.5">
              <Search className="h-3.5 w-3.5 shrink-0 text-accent" />
              <span className="truncate">搜证券 / 命令</span>
            </span>
            <Kbd className="hidden shrink-0 lg:inline-flex">Ctrl+K</Kbd>
          </button>
        </div>

        {/* 中部：全局核心指数实时磁带 */}
        <MarketTape />

        {/* 右侧：G 键引导、交易时钟、模型网关、告警铃铛、主题、自选窄栏、快捷键、AI助手 */}
        <div className="flex shrink-0 items-center gap-1.5 text-sm sm:gap-2">
          {chordArmed && (
            <span className="num rounded-[var(--radius-xs)] border border-accent bg-accent-deep px-2 py-0.5 text-2xs font-medium text-accent-strong">
              G- 等待模块键…
            </span>
          )}

          <SessionClock
            session={activeSession}
            healthError={healthError}
            backendPhase={isBackendBooting ? backendPhase : undefined}
            statusDotColor={statusDotColor}
            connected={wsConn.connected}
            source={wsConn.source}
          />

          <span className="hidden h-3.5 w-px bg-line-strong xl:inline-block" />

          <button
            type="button"
            onClick={() => navigate("/settings")}
            className="hidden max-w-[175px] shrink-0 items-center gap-1.5 rounded-[var(--radius-sm)] px-2 py-1 text-xs text-muted transition-colors hover:bg-raised hover:text-fg-strong xl:flex 2xl:max-w-[215px]"
            title={`模型网关: ${health?.llm_default_model || "未配置"}（点击进入系统配置）`}
          >
            <span className="shrink-0 text-faint">
              {health?.llm_mode === "magpie" ? "Magpie" : "LLM"}
            </span>
            <span className="num truncate text-fg">
              {health?.llm_default_model?.replace(/^openai\//, "") || "未配置"}
            </span>
          </button>

          <LiveAlertsBell />

          <ThemePopover />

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

          <IconButton
            aria-label="查看键盘快捷键帮助 (?)"
            title="键盘快捷键一览 (?)"
            onClick={onOpenShortcutHelp}
          >
            <Keyboard className="h-3.5 w-3.5" />
          </IconButton>

          <button
            type="button"
            onClick={onToggleCopilot}
            aria-pressed={copilotOpen}
            className={`btn btn-sm shrink-0 ${copilotOpen ? "btn-primary" : ""}`}
            title="停靠/收起全局 AI 助手 (Ctrl+J)"
          >
            <Bot className="h-3.5 w-3.5 text-accent" />
            <span>AI助手</span>
            <Kbd className="hidden xl:inline-flex">Ctrl+J</Kbd>
          </button>

          <WindowControls />
        </div>

        {fetchingCount > 0 && <span aria-hidden="true" className="fetch-bar" />}
      </header>

      {(isBackendBooting || healthError || wsConn.warning) && (
        <div
          role="status"
          className="flex items-center justify-between gap-2 border-b border-line bg-surface px-4 py-1.5 text-xs"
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
