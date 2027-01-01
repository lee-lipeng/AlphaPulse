import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Bell, CheckCheck, ChevronRight, Trash2 } from "lucide-react";
import { api } from "../../lib/api";
import { formatLocalTime, parseBackendTimestampMs } from "../../lib/format";
import { useMarketSocketStore, type LiveAlertEvent } from "../../stores/marketSocket";
import { useOverlayDismiss } from "../../stores/overlayStack";
import {
  AlertDetailModal,
  formatAlertTopic,
  resolveAlertActionUrl,
  type AlertDetailItem,
} from "../modals/AlertDetailModal";
import { IconButton } from "../ui/Button";

function alertPreviewText(al: LiveAlertEvent): string {
  const summary = (al.summary || "").trim();
  if (summary) return summary;
  const md = (al.markdown_body || "").replace(/[#*`>-]/g, " ").replace(/\s+/g, " ").trim();
  if (md) return md;
  return `${al.channel_name || "站内实时提醒"} · ${formatAlertTopic(al.topic)}`;
}

/** 顶栏实时预警铃铛浮层（支持点击消息查看完整详情、同组折叠切换、音效开关与 P0 强提醒条） */
export function LiveAlertsBell() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [selectedAlerts, setSelectedAlerts] = useState<AlertDetailItem[]>([]);
  const boxRef = useRef<HTMLDivElement | null>(null);
  const alerts = useMarketSocketStore((s) => s.alerts);
  const unread = useMarketSocketStore((s) => s.unreadAlerts);
  const soundEnabled = useMarketSocketStore((s) => s.soundEnabled);
  const activeP0Banner = useMarketSocketStore((s) => s.activeP0Banner);
  const markRead = useMarketSocketStore((s) => s.markAlertsRead);
  const clearAlerts = useMarketSocketStore((s) => s.clearAlerts);
  const hydrateAlerts = useMarketSocketStore((s) => s.hydrateAlerts);
  const toggleSound = useMarketSocketStore((s) => s.toggleSound);
  const dismissP0Banner = useMarketSocketStore((s) => s.dismissP0Banner);

  const closePopover = useCallback(() => setOpen(false), []);
  const closeDetail = useCallback(() => setSelectedAlerts([]), []);

  // 铃铛下拉内对同日同类重复告警进行折叠聚合，同时完整保留组内每条明细供点击查阅
  const foldedAlerts = useMemo(() => {
    const out: Array<{ alert: LiveAlertEvent; count: number; items: LiveAlertEvent[] }> = [];
    const seen = new Map<string, number>();
    for (const al of alerts) {
      const title = (al.title || "").replace(/（[^（）]*）$/, "").replace(/[+-]?\d+(?:\.\d+)?%?/g, "#");
      const key = [al.topic, al.priority, title.slice(0, 22)].join("|");
      const hit = seen.get(key);
      if (hit !== undefined) {
        out[hit].count += 1;
        out[hit].items.push(al);
      } else {
        seen.set(key, out.length);
        out.push({ alert: al, count: 1, items: [al] });
      }
    }
    return out;
  }, [alerts]);

  // 启动及盘中周期水合当日已落库的站内实时告警日志，确保刷新/晚打开页面也能看到完整盘中告警流
  useEffect(() => {
    let alive = true;
    const syncTodayAlerts = async () => {
      try {
        const res = await api.getNotifyLogs(30);
        if (!alive) return;
        const todayCn = new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Shanghai" });
        const todayItems: LiveAlertEvent[] = (res.items || [])
          .filter((log) => {
            if (log.status !== "success" && log.status !== "sent") return false;
            const ms = parseBackendTimestampMs(log.created_at);
            if (!Number.isFinite(ms)) return false;
            const logDate = new Date(ms).toLocaleDateString("en-CA", {
              timeZone: "Asia/Shanghai",
            });
            return logDate === todayCn;
          })
          .map((log) => ({
            id: `log-${log.id}`,
            topic: log.topic || "alert",
            priority: log.priority || "P1",
            title: log.title,
            summary: log.summary || "",
            markdown_body: log.markdown_body || "",
            metrics: log.metrics,
            tags: log.tags,
            action_url: resolveAlertActionUrl({
              action_url: log.action_url,
              title: log.title,
              topic: log.topic,
            }),
            action_label: log.action_label || "",
            channel_name: log.channel_name || "",
            created_at: log.created_at,
          }));
        if (todayItems.length > 0) hydrateAlerts(todayItems);
      } catch {
        // ignore network hiccup
      }
    };
    void syncTodayAlerts();
    const timer = window.setInterval(() => {
      if (!document.hidden) void syncTodayAlerts();
    }, 60_000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [hydrateAlerts]);

  const openAlertTarget = useCallback(
    (actionUrl?: string) => {
      if (!actionUrl) return;
      setOpen(false);
      setSelectedAlerts([]);
      try {
        const u = new URL(actionUrl, window.location.origin);
        navigate(`${u.pathname}${u.search}${u.hash}`);
      } catch {
        if (actionUrl.startsWith("/")) navigate(actionUrl);
      }
    },
    [navigate]
  );

  const openAlertDetail = useCallback((items: LiveAlertEvent[]) => {
    setOpen(false);
    setSelectedAlerts(items);
  }, []);

  useOverlayDismiss("live-alerts-popover", open, closePopover);

  useEffect(() => {
    if (!open) return;
    markRead();
    const onDown = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    return () => {
      window.removeEventListener("mousedown", onDown);
    };
  }, [open, markRead]);

  return (
    <div ref={boxRef} className="relative flex items-center gap-1.5">
      {activeP0Banner && (
        <div className="hidden max-w-[320px] animate-pulse items-center gap-1.5 rounded-xs border border-danger/60 bg-danger/15 px-2 py-0.5 text-2xs text-danger lg:inline-flex">
          <button
            type="button"
            onClick={() => {
              const target = activeP0Banner;
              dismissP0Banner();
              openAlertDetail([target]);
            }}
            className="truncate font-semibold hover:underline"
            title={activeP0Banner.summary || activeP0Banner.title}
          >
            P0急报：{activeP0Banner.title}
          </button>
          <button
            type="button"
            onClick={dismissP0Banner}
            aria-label="关闭P0提醒"
            className="shrink-0 opacity-75 hover:opacity-100"
          >
            ×
          </button>
        </div>
      )}
      <IconButton
        aria-label="查看盘中实时预警通知"
        aria-expanded={open}
        title="盘中实时预警通知"
        onClick={() => setOpen((v) => !v)}
        className={`relative ${open ? "border-accent text-accent" : ""}`}
      >
        <Bell className="h-3.5 w-3.5" />
        {unread > 0 && (
          <span className="num absolute -top-0.5 -right-0.5 flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-danger px-1 text-2xs font-bold text-white">
            {unread > 9 ? "9+" : unread}
          </span>
        )}
      </IconButton>

      {open && (
        <div
          role="dialog"
          aria-label="盘中实时告警中心"
          style={{
            zIndex: "var(--z-dropdown)",
            background: "color-mix(in srgb, var(--color-overlay) 96%, transparent)",
          }}
          className="overlay-surface animate-overlay-in absolute right-0 top-10 w-[356px] overflow-hidden shadow-2xl"
        >
          <div className="flex items-center justify-between border-b border-line bg-surface/60 px-3 py-2">
            <span className="text-xs font-semibold text-fg-strong">
              实时告警流 ({alerts.length})
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={toggleSound}
                className={`rounded px-1.5 py-0.5 text-2xs ${
                  soundEnabled ? "bg-accent-deep/60 text-accent" : "text-faint hover:bg-raised"
                }`}
                title="切换盘中 P0/P1 提示音"
              >
                {soundEnabled ? "声音开" : "已静音"}
              </button>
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
            {foldedAlerts.length === 0 ? (
              <div className="px-4 py-8 text-center text-xs text-faint">
                暂无盘中实时触发告警，命中价格/炸板/回封/止损止盈/突发催化预警后将在此秒级提醒
              </div>
            ) : (
              foldedAlerts.map(({ alert: al, count, items }) => {
                const preview = alertPreviewText(al);
                return (
                  <button
                    key={al.id}
                    type="button"
                    onClick={() => openAlertDetail(items)}
                    title="点击查看完整告警信息"
                    className="group block w-full px-3 py-2.5 text-left transition-colors hover:bg-raised/70"
                  >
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
                        {count > 1 && (
                          <span className="num ml-1.5 rounded bg-warn/15 px-1 text-2xs font-medium text-warn">
                            ×{count}
                          </span>
                        )}
                      </span>
                      <span className="num inline-flex shrink-0 items-center gap-0.5 text-2xs text-faint">
                        {formatLocalTime(al.created_at).slice(-8)}
                        <ChevronRight className="h-3 w-3 opacity-50 transition-transform group-hover:translate-x-0.5 group-hover:text-accent group-hover:opacity-100" />
                      </span>
                    </div>
                    {preview && (
                      <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-muted">
                        {preview}
                      </p>
                    )}
                  </button>
                );
              })
            )}
          </div>
        </div>
      )}

      <AlertDetailModal
        open={selectedAlerts.length > 0}
        items={selectedAlerts}
        onClose={closeDetail}
        onNavigate={openAlertTarget}
      />
    </div>
  );
}
