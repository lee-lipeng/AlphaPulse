/**
 * 实时告警完整详情浮窗（AlertDetailModal）：
 * - 通过 createPortal 渲染到 document.body，避开 TopBar backdrop-blur / overflow-x-clip 裁切；
 * - 展示未截断标题、结构化指标卡片、摘要、Markdown 完整正文（支持代码胶囊一键速览）及关联页面直达；
 * - 当点击被折叠聚合（×N）的告警组时，支持在组内多条原始告警间自由切换查阅。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ChevronLeft, ChevronRight, Copy, ExternalLink, X } from "lucide-react";
import { formatLocalTime } from "../../lib/format";
import type { LiveAlertMetric } from "../../stores/marketSocket";
import { useFocusTrap, useOverlayDismiss } from "../../stores/overlayStack";
import { toast } from "../../stores/toast";
import { Button } from "../ui/Button";
import { MarkdownLite } from "../ui/MarkdownLite";

export interface AlertDetailItem {
  id: string;
  topic: string;
  priority: string;
  title: string;
  summary?: string;
  markdown_body?: string;
  metrics?: LiveAlertMetric[];
  tags?: string[];
  action_url?: string;
  action_label?: string;
  channel_name?: string;
  status?: string;
  error_message?: string;
  created_at: string;
}

interface Props {
  open: boolean;
  items: AlertDetailItem[];
  onClose: () => void;
  onNavigate?: (actionUrl: string) => void;
}

const TOPIC_LABELS: Record<string, string> = {
  "news.breaking_s": "突发 S 级催化",
  "macro.black_swan": "全球宏观黑天鹅",
  "national.intervention": "国家队护盘监测",
  "portfolio.stop_loss": "持仓止损警报",
  "portfolio.target_hit": "持仓止盈触达",
  "intraday.limit_up_broken": "涨停炸板警报",
  "intraday.limit_up_reseal": "涨停回封",
  "intraday.limit_down": "跌停警报",
  "intraday.limit_down_open": "跌停撬板",
  "intraday.surge_or_dive": "短时急拉/跳水",
  "intraday.composite_and": "复合预警命中",
  "system.test": "推送通道测试",
};

/** 将告警 topic 映射为易读中文分类名称 */
export function formatAlertTopic(topic?: string): string {
  const clean = (topic || "").trim();
  if (!clean) return "实时告警";
  if (TOPIC_LABELS[clean]) return TOPIC_LABELS[clean];
  if (clean.startsWith("news.")) return "资讯催化";
  if (clean.startsWith("macro.")) return "全球宏观";
  if (clean.startsWith("portfolio.")) return "持仓风控";
  if (clean.startsWith("intraday.")) return "盘中异动";
  if (clean.startsWith("auction.")) return "集合竞价";
  if (clean.startsWith("options.") || clean.startsWith("derivatives.")) return "期权/期指";
  if (clean.startsWith("national.")) return "宽基与护盘";
  if (clean.startsWith("review.") || clean.startsWith("brief.")) return "复盘与简报";
  if (clean.includes("price")) return "价格预警";
  return clean;
}

/** 优先使用后端返回的 action_url，缺省时按证券代码或 topic 推断站内落地页 */
export function resolveAlertActionUrl(
  alert: Pick<AlertDetailItem, "action_url" | "title" | "topic">
): string {
  if (alert.action_url && alert.action_url.trim()) return alert.action_url.trim();
  const symMatch = (alert.title || "").match(
    /\b((?:00|30|60|68|51|56|58|15|16|83|87|88|92|43)\d{4}(?:\.(?:SH|SZ|BJ))?)\b/i
  );
  if (symMatch) {
    return `/technical/${encodeURIComponent(symMatch[1].toUpperCase())}`;
  }
  const topic = (alert.topic || "").toLowerCase();
  if (topic.startsWith("news.")) return "/news";
  if (topic.startsWith("macro.")) return "/global-macro";
  if (topic.startsWith("national.")) return "/national-etf";
  if (topic.startsWith("options.") || topic.startsWith("derivatives.")) return "/options";
  if (topic.startsWith("auction.")) return "/auction";
  if (topic.startsWith("review.")) return "/review";
  if (topic.startsWith("intraday.")) return "/intraday";
  return "/notifications";
}

function defaultActionLabel(url: string): string {
  try {
    const path = new URL(url, window.location.origin).pathname;
    if (path.startsWith("/technical/") || path.startsWith("/stock/")) return "查看个股分时与 K 线";
    if (path.startsWith("/news")) return "前往快讯与公告";
    if (path.startsWith("/global-macro")) return "打开全球宏观驾驶舱";
    if (path.startsWith("/national-etf")) return "查看宽基 ETF 监测";
    if (path.startsWith("/options")) return "查看期权与期指";
    if (path.startsWith("/auction")) return "前往集合竞价";
    if (path.startsWith("/intraday") || path.startsWith("/battle")) return "前往盘中作战室";
    if (path.startsWith("/review")) return "查看每日复盘";
    if (path.startsWith("/notifications") || path.startsWith("/settings")) return "前往推送与规则中心";
  } catch {
    // ignore malformed URL
  }
  return "前往关联页面";
}

function metricValueClass(trend?: string): string {
  switch (trend) {
    case "up":
      return "text-up";
    case "down":
      return "text-down";
    case "warn":
      return "text-warn";
    default:
      return "text-fg-strong";
  }
}

function buildCopyText(item: AlertDetailItem): string {
  const lines: string[] = [
    `[${item.priority || "P2"}] ${item.title}`,
    `时间：${formatLocalTime(item.created_at)} | 分类：${formatAlertTopic(item.topic)}`,
  ];
  if (item.summary && item.summary.trim()) {
    lines.push("", `摘要：${item.summary.trim()}`);
  }
  if (item.metrics && item.metrics.length > 0) {
    lines.push(
      "",
      "关键指标：",
      ...item.metrics.map((m) => `- ${m.label}：${m.value}`)
    );
  }
  if (item.markdown_body && item.markdown_body.trim()) {
    lines.push("", item.markdown_body.trim());
  }
  if (item.error_message && item.error_message.trim()) {
    lines.push("", `错误信息：${item.error_message.trim()}`);
  }
  return lines.join("\n");
}

export function AlertDetailModal({ open, items, onClose, onNavigate }: Props) {
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const [activeIndex, setActiveIndex] = useState(0);

  useEffect(() => {
    setActiveIndex(0);
  }, [items, open]);

  useOverlayDismiss("alert-detail-modal", open && items.length > 0, onClose);
  useFocusTrap(dialogRef, open && items.length > 0);

  const safeIndex = Math.min(activeIndex, Math.max(0, items.length - 1));
  const active = items[safeIndex];

  const resolvedUrl = useMemo(
    () => (active ? resolveAlertActionUrl(active) : ""),
    [active]
  );

  if (!open || !active || typeof document === "undefined") return null;

  const summaryText = (active.summary || "").trim();
  const bodyText = (active.markdown_body || "").trim();
  const showSummary = Boolean(summaryText && summaryText !== bodyText);
  const hasDetailContent = Boolean(
    showSummary ||
      bodyText ||
      (active.metrics && active.metrics.length > 0) ||
      (active.error_message && active.error_message.trim())
  );
  const actionLabel = (active.action_label || "").trim() || defaultActionLabel(resolvedUrl);

  const handleCopy = () => {
    const text = buildCopyText(active);
    navigator.clipboard
      ?.writeText(text)
      .then(() => toast.ok("已复制告警完整内容", { durationMs: 1800 }))
      .catch(() => toast.error("复制失败，请手动选中文本复制"));
  };

  return createPortal(
    <div
      style={{ zIndex: 48 }}
      className="fixed inset-0 flex items-center justify-center bg-black/65 p-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="实时告警完整详情"
        onClick={(e) => e.stopPropagation()}
        className="overlay-surface animate-overlay-in flex max-h-[86vh] w-full max-w-[660px] flex-col overflow-hidden shadow-2xl"
      >
        {/* 顶栏：优先级 + 主题分类 + 触发时间 + 关闭 */}
        <div className="flex items-center justify-between gap-2 border-b border-line bg-panel px-4 py-2.5">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <span
              className={`shrink-0 rounded px-1.5 py-0.5 text-2xs font-semibold ${
                active.priority === "P0"
                  ? "bg-danger/15 text-danger"
                  : active.priority === "P1"
                    ? "bg-warn/15 text-warn"
                    : "bg-surface text-muted"
              }`}
            >
              {active.priority || "P2"}
            </span>
            <span className="tag shrink-0">{formatAlertTopic(active.topic)}</span>
            {active.channel_name && (
              <span className="truncate text-2xs text-faint">{active.channel_name}</span>
            )}
            <span className="num shrink-0 text-2xs text-faint">
              {formatLocalTime(active.created_at)}
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭告警详情"
            className="shrink-0 rounded p-1 text-faint transition-colors hover:bg-raised hover:text-fg-strong"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* 同组折叠多条记录切换条 */}
        {items.length > 1 && (
          <div className="flex items-center justify-between gap-2 border-b border-line bg-surface/50 px-4 py-2">
            <div className="flex min-w-0 items-center gap-1.5 overflow-x-auto">
              <span className="shrink-0 text-2xs font-medium text-warn">
                同组共 {items.length} 条
              </span>
              {items.map((entry, idx) => (
                <button
                  key={entry.id}
                  type="button"
                  onClick={() => setActiveIndex(idx)}
                  className={`num shrink-0 rounded-xs border px-2 py-0.5 text-2xs transition-colors ${
                    idx === safeIndex
                      ? "border-accent bg-accent-soft font-semibold text-accent-strong"
                      : "border-line bg-panel text-muted hover:text-fg-strong"
                  }`}
                >
                  #{idx + 1} {formatLocalTime(entry.created_at).slice(-8)}
                </button>
              ))}
            </div>
            <div className="flex shrink-0 items-center gap-1">
              <button
                type="button"
                disabled={safeIndex === 0}
                onClick={() => setActiveIndex((i) => Math.max(0, i - 1))}
                aria-label="上一条同组告警"
                className="rounded border border-line bg-panel p-0.5 text-muted hover:text-fg-strong disabled:opacity-40"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                disabled={safeIndex >= items.length - 1}
                onClick={() => setActiveIndex((i) => Math.min(items.length - 1, i + 1))}
                aria-label="下一条同组告警"
                className="rounded border border-line bg-panel p-0.5 text-muted hover:text-fg-strong disabled:opacity-40"
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        )}

        {/* 主体内容：可滚动、可复制选中 */}
        <div className="min-h-0 flex-1 space-y-3.5 overflow-y-auto px-5 py-4 select-text">
          <h2 className="text-base font-semibold leading-snug text-fg-strong break-words">
            {active.title}
          </h2>

          {active.tags && active.tags.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              {active.tags.map((tag, idx) => (
                <span key={`${tag}-${idx}`} className="tag border-accent/40 text-accent">
                  {tag}
                </span>
              ))}
            </div>
          )}

          {active.metrics && active.metrics.length > 0 && (
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {active.metrics.map((m, idx) => (
                <div
                  key={`${m.label}-${idx}`}
                  className="rounded-sm border border-line bg-surface/60 px-3 py-2"
                >
                  <div className="text-2xs text-faint">{m.label}</div>
                  <div className={`num mt-0.5 text-sm font-semibold break-words ${metricValueClass(m.trend)}`}>
                    {m.value}
                  </div>
                </div>
              ))}
            </div>
          )}

          {showSummary && (
            <div className="rounded-sm border border-line border-l-2 border-l-accent bg-surface/40 px-3.5 py-2.5 text-sm leading-relaxed text-fg whitespace-pre-wrap break-words">
              {summaryText}
            </div>
          )}

          {bodyText && (
            <div className="rounded-sm border border-line bg-panel px-4 py-3 text-sm leading-relaxed text-fg break-words">
              <MarkdownLite text={bodyText} />
            </div>
          )}

          {active.error_message && active.error_message.trim() && (
            <div className="rounded-sm border border-danger/40 bg-danger/10 px-3.5 py-2.5 text-xs leading-relaxed text-danger whitespace-pre-wrap break-words">
              推送异常：{active.error_message}
            </div>
          )}

          {!hasDetailContent && (
            <div className="rounded-sm border border-dashed border-line bg-surface/30 px-3.5 py-3 text-xs leading-relaxed text-muted">
              该条历史告警产生于详情归档升级前，仅保留完整标题与基础元信息（主题：{active.topic || "alert"}），可点击下方按钮前往关联页面核查上下文。
            </div>
          )}
        </div>

        {/* 底栏操作：复制全文 / 前往关联页面 / 关闭 */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-panel px-4 py-2.5">
          <Button size="sm" onClick={handleCopy}>
            <Copy className="h-3 w-3" />
            复制全文
          </Button>
          <div className="flex items-center gap-2">
            {onNavigate && resolvedUrl && (
              <Button
                size="sm"
                variant="primary"
                onClick={() => {
                  onClose();
                  onNavigate(resolvedUrl);
                }}
              >
                <ExternalLink className="h-3 w-3" />
                {actionLabel}
              </Button>
            )}
            <Button size="sm" onClick={onClose}>
              关闭
            </Button>
          </div>
        </div>
      </div>
    </div>,
    document.body
  );
}
