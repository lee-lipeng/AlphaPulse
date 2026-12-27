/**
 * 数据状态统一反馈与新鲜度控制组件：
 * - DataState：标准化首屏骨架、加载错误（带重试）与空状态引导；
 * - FreshnessBadge + AutoRefreshControl：展示最后成功更新时间、过期告警与刷新频率选择器。
 */

import { Select } from "./FormControls";
import { useEffect, useState, type ReactNode } from "react";
import { AlertCircle, Inbox, RefreshCw } from "lucide-react";
import { useRefreshPolicy, type RefreshPageKey } from "../../hooks/useRefreshPolicy";
import { Button } from "./Button";

const marketClock = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
  timeZone: "Asia/Shanghai",
});

export function FreshnessBadge({
  updatedAt,
  staleAfterMs = 120_000,
  isLive = false,
  monitorStaleness = isLive,
}: {
  updatedAt?: number;
  staleAfterMs?: number;
  isLive?: boolean;
  monitorStaleness?: boolean;
}) {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!updatedAt || !monitorStaleness) return;
    const t = window.setInterval(() => setNow(Date.now()), 5_000);
    return () => window.clearInterval(t);
  }, [updatedAt, monitorStaleness]);

  if (!updatedAt || !Number.isFinite(updatedAt)) return null;
  const isStale = monitorStaleness && now - updatedAt > staleAfterMs;
  const time = marketClock.format(updatedAt);

  return (
    <span
      className={`num inline-flex items-center gap-1 text-xs ${
        isStale ? "text-warn" : "text-faint"
      }`}
      title={isStale ? "数据超过预期刷新窗口（北京时间）" : isLive ? "行情推送时刻（北京时间）" : "最近一次拉取时间（北京时间）"}
    >
      <span>{isLive ? (isStale ? `行情 ${time}` : `${time} 实时`) : `拉取 ${time}`}</span>
      {isStale && <span>(可能过期)</span>}
    </span>
  );
}

export function AutoRefreshControl({
  page,
  updatedAt,
  isFetching = false,
  onRefresh,
  session,
}: {
  page: RefreshPageKey;
  updatedAt?: number;
  isFetching?: boolean;
  onRefresh: () => void;
  session?: string;
}) {
  const { intervalMs, policyMs, autoRefresh, override, setOverride } = useRefreshPolicy(
    page,
    session
  );

  const selectValue =
    override === undefined ? "auto" : override === 0 ? "off" : String(override);

  const autoSuffix = policyMs ? `${Math.round(policyMs / 1000)}s` : "休市停";

  return (
    <div className="inline-flex flex-wrap items-center gap-2">
      <FreshnessBadge
        updatedAt={updatedAt}
        staleAfterMs={intervalMs ? Math.max(90_000, intervalMs * 3) : 180_000}
        monitorStaleness={Boolean(intervalMs)}
      />

      <div className="inline-flex items-center gap-1">
        <span
          className="dot"
          style={{
            background: intervalMs ? "var(--color-ok)" : "var(--color-disabled)",
          }}
          title={intervalMs ? `每 ${Math.round(intervalMs / 1000)} 秒自动刷新` : "自动刷新已暂停"}
        />
        <Select
          aria-label="自动刷新频率"
          value={autoRefresh ? selectValue : "off"}
          disabled={!autoRefresh}
          onChange={(e) => {
            const v = e.target.value;
            if (v === "auto") setOverride(undefined);
            else if (v === "off") setOverride(0);
            else setOverride(Number(v));
          }}
          className="select select-sm num w-auto appearance-none"
          title={autoRefresh ? "切换当前页面自动轮询间隔" : "已在系统配置中全局关闭自动刷新"}
        >
          <option value="auto">自动({autoSuffix})</option>
          <option value="5000">5s 轮询</option>
          <option value="15000">15s 轮询</option>
          <option value="30000">30s 轮询</option>
          <option value="60000">60s 轮询</option>
          <option value="off">暂停自动</option>
        </Select>
      </div>

      <Button
        size="sm"
        onClick={onRefresh}
        title="立即刷新当前页数据 (快捷键 R)"
      >
        <RefreshCw className={`h-3 w-3 ${isFetching ? "animate-spin text-accent" : ""}`} />
        刷新
      </Button>
    </div>
  );
}

export interface DataStateProps {
  loading?: boolean;
  error?: Error | string | null;
  empty?: boolean;
  emptyText?: string;
  emptyAction?: ReactNode;
  onRetry?: () => void;
  skeleton?: ReactNode;
  children: ReactNode;
}

export function DataState({
  loading = false,
  error = null,
  empty = false,
  emptyText = "当前条件下暂无数据",
  emptyAction,
  onRetry,
  skeleton,
  children,
}: DataStateProps) {
  if (loading) {
    return <>{skeleton}</>;
  }

  if (error) {
    const msg = typeof error === "string" ? error : error.message || "数据加载失败";
    return (
      <div role="alert" className="panel flex flex-col items-center justify-center gap-2.5 px-4 py-10 text-center">
        <AlertCircle className="h-4 w-4 text-danger" aria-hidden="true" />
        <div className="max-w-md text-sm text-fg-strong">{msg}</div>
        {onRetry && (
          <Button size="sm" onClick={onRetry}>
            <RefreshCw className="h-3 w-3" />
            重试加载
          </Button>
        )}
      </div>
    );
  }

  if (empty) {
    return (
      <div className="flex flex-col items-center justify-center gap-2 px-4 py-10 text-center text-faint">
        <Inbox className="h-4 w-4 opacity-70" aria-hidden="true" />
        <div className="text-sm">{emptyText}</div>
        {emptyAction && <div className="mt-1">{emptyAction}</div>}
      </div>
    );
  }

  return <>{children}</>;
}
