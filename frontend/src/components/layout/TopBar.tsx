/**
 * 顶栏状态与控制条（TopBar）：
 * - 集成 Ctrl+K 命令触发器、实时指数磁带、全局连接状态、交易时段倒计时、模型路由、快捷键帮助与副驾驶开关；
 * - 任意后台查询刷新时底边展示 2px 无打扰滑动进度条；离线或行情源告警时展示醒目窄状态条。
 */

import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useIsFetching } from "@tanstack/react-query";
import { AlertTriangle, Bot, Keyboard, Menu, PanelRight, Search, WifiOff } from "lucide-react";
import { useMarketConnection } from "../../hooks/useMarketSocket";
import { computeSessionCountdown, formatSessionLabel } from "../../lib/format";
import type { SystemHealth } from "../../types/market";
import { IconButton } from "../ui/Button";
import { Kbd } from "../ui/Tooltip";
import { MarketTape } from "./MarketTape";
import { ThemePopover } from "./ThemePopover";

interface Props {
  health?: SystemHealth | null;
  healthError?: boolean;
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
  const [nowMs, setNowMs] = useState(() => Date.now());

  const activeSession = wsConn.session !== "closed" ? wsConn.session : health?.session || "closed";
  const isMarketLive = wsConn.isLive || Boolean(health?.is_market_live);

  useEffect(() => {
    if (activeSession === "closed" || activeSession === "post_market") return;
    const t = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [activeSession]);

  const countdown = computeSessionCountdown(activeSession, nowMs);

  const statusDotColor = healthError
    ? "var(--color-danger)"
    : isMarketLive
      ? wsConn.connected
        ? "var(--color-ok)"
        : "var(--color-warn)"
      : "var(--color-accent)";

  return (
    <div className="shrink-0">
      <header
        style={{ zIndex: "var(--z-header)" }}
        className="relative flex h-11 items-center justify-between gap-2.5 border-b border-line bg-panel px-3.5"
      >
        {/* 左侧：窄屏汉堡导航触发 + 统一命令与证券搜索触发器 */}
        <div className="flex shrink-0 items-center gap-1.5">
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
            className="flex h-7 w-36 shrink-0 items-center justify-between gap-1.5 rounded-[3px] border border-line-strong bg-canvas px-2 text-sm text-faint transition-colors hover:border-line-hover hover:text-muted sm:w-40 2xl:w-52"
          >
            <span className="flex min-w-0 items-center gap-1.5">
              <Search className="h-3.5 w-3.5 shrink-0" />
              <span className="truncate">搜证券 / 跳模块</span>
            </span>
            <Kbd className="hidden shrink-0 sm:inline-flex">Ctrl+K</Kbd>
          </button>
        </div>

        {/* 中部：全局核心指数实时磁带 */}
        <MarketTape />

        {/* 右侧：G 序列提示、连接与时段倒计时、模型路由、快捷键与副驾驶 */}
        <div className="flex shrink-0 items-center gap-2 text-sm">
          {chordArmed && (
            <span className="num rounded-[2px] border border-accent bg-accent-deep px-1.5 py-0.5 text-2xs font-medium text-accent-strong">
              G- 等待模块键…
            </span>
          )}

          <div
            className="flex shrink-0 items-center gap-1.5 whitespace-nowrap text-muted"
            title={
              wsConn.connected
                ? `实时行情推送已连接 (${wsConn.source || "主行情源"})`
                : "实时行情推送重连中"
            }
          >
            <span className="dot shrink-0" style={{ background: statusDotColor }} />
            <span className="text-xs">
              {healthError ? "后端离线" : formatSessionLabel(activeSession)}
            </span>
            {countdown && (
              <span
                className={`num hidden text-2xs sm:inline ${
                  countdown.isUrgent ? "font-medium text-accent" : "text-faint"
                }`}
              >
                · {countdown.label}
              </span>
            )}
          </div>

          <span className="hidden h-3 w-px bg-line-strong sm:inline-block" />

          <button
            type="button"
            onClick={() => navigate("/settings")}
            className="hidden max-w-[180px] shrink-0 items-center gap-1 whitespace-nowrap text-xs text-muted transition-colors hover:text-fg-strong xl:max-w-[220px] sm:flex"
            title={`模型网关: ${health?.llm_default_model || "未配置"}（点击进入系统配置）`}
          >
            <span className="shrink-0 text-faint">
              {health?.llm_mode === "magpie" ? "Magpie" : "LiteLLM"}
            </span>
            <span className="num truncate text-fg">
              {health?.llm_default_model?.replace(/^openai\//, "") || "未配置"}
            </span>
          </button>

          <ThemePopover />

          {onToggleMiniRail && (
            <IconButton
              aria-label="展开/收起自选与持仓盯盘窄栏"
              aria-pressed={miniRailOpen}
              title="自选与持仓实时盯盘窄栏"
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
        </div>

        {fetchingCount > 0 && <span aria-hidden="true" className="fetch-bar" />}
      </header>

      {/* 离线或行情源降级细条：不弹窗打断，保持全局可见 */}
      {(healthError || wsConn.warning) && (
        <div
          role="status"
          className="flex items-center justify-between gap-2 border-b border-line bg-canvas px-3.5 py-1 text-xs"
        >
          <span className="inline-flex items-center gap-1.5 text-warn">
            {healthError ? (
              <WifiOff className="h-3 w-3 shrink-0 text-danger" aria-hidden="true" />
            ) : (
              <AlertTriangle className="h-3 w-3 shrink-0 text-warn" aria-hidden="true" />
            )}
            <span>
              {healthError
                ? "无法连接本地后端 API，正在自动重试连接…"
                : wsConn.warning}
            </span>
          </span>
          <span className="num text-2xs text-faint">
            {wsConn.connected ? "WS 在线" : "WS 自动退避重连中"}
          </span>
        </div>
      )}
    </div>
  );
}
