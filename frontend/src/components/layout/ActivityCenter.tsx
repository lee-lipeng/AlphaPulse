/** 任务与审批中心。只分页显示当前会话的业务记录，队列回执在离开当前页后继续核对。 */

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Copy,
  HelpCircle,
  History,
  Inbox,
  ListChecks,
  Loader2,
  RefreshCw,
  ShieldCheck,
  X,
} from "lucide-react";
import { discardQueryCache, isAwaitingJob, requestJson, type JobTicket } from "../../lib/apiClient";
import { hasActiveOverlay } from "../../stores/overlayStack";
import type { InvalidationKey } from "../../lib/operationPaths.generated";
import { toast } from "../../stores/toast";
import type { CopilotActionCardData } from "../../types/market";
import { ApprovalCard } from "../ai/ApprovalCard";
import { Button, IconButton } from "../ui/Button";
import { Notice } from "../ui/primitives";
import { Kbd } from "../ui/Tooltip";
import { RightDock } from "./RightDock";

const STATUS_LABELS = {
  queued: "排队中",
  running: "执行中",
  succeeded: "已完成",
  failed: "执行失败",
  cancelled: "已取消",
  unknown: "结果待核实",
  committed: "已提交",
  rejected: "已拒绝",
  pending: "待确认",
  revised: "已改参",
} as const;

type StatusKey = keyof typeof STATUS_LABELS;
type ScopeTab = "all" | "approvals" | "jobs" | "events";

type HistoryPayload = {
  approval_total: number;
  event_total: number;
  items: CopilotActionCardData[];
  events: {
    id: number;
    title?: string | null;
    status: StatusKey;
    created: number;
    invalidates: string[];
  }[];
};

const INVALIDATE_LABELS: Record<string, string> = {
  "compare-groups": "分时联盯分组",
  "global-macro-overview": "全球宏观总览",
  "global-macro-strip": "宏观快览",
  "global-macro-cot-history": "持仓报告历史",
  macro: "宏观指标",
  "macro-overview": "宏观择时",
  "options-chain": "期权链",
  "options-cffex-inst": "中金所机构持仓",
  "lhb-seat-profiles": "龙虎榜席位",
  "lhb-branch-labels": "席位标签",
  "evolution-decisions-replay": "决策回放",
  "evolution-timing-gate-compact": "择时信号",
  "evolution-lhb-profiles": "席位动态画像",
  "evolution-lhb-branch": "营业部画像",
  "breadth-distribution": "市场涨跌分布",
  "deep-market-insight": "市场深度分析",
  "core-indices": "核心指数",
  watchlist: "自选池",
  portfolio: "持仓",
  "battle-plan": "作战计划",
  "daily-review": "每日复盘",
  "review-calendar": "复盘日历",
  "sentiment-ladder": "连板情绪",
  "system-lake-health": "数据湖",
  "auto-sync-status": "自动同步",
  "equity-turnovers": "成交额",
  "notify-alert-rules": "预警规则",
  "notify-automation": "自动化推送",
  "notify-personal-brief": "个人简报",
  "dynamic-watchlist-groups": "动态分组",
  "dynamic-watchlist-items": "动态标的",
  "screener-strategies": "选股策略",
  "evolution-overview": "进化总览",
  "evolution-policy-domains": "策略参数",
  "intraday-overview": "盘中盯盘",
  "intraday-sector-radar": "板块分时",
  "sector-minute-samples": "板块分时样本",
  "sector-linkage-compare": "板块联动",
  "intraday-signal-history": "异动记录",
  "intraday-blacklist": "观察黑名单",
  "post-market-replay": "盘后复盘",
  "options-overview": "期权概览",
  "national-etf": "宽基 ETF",
  "news-feed": "快讯流",
  "archived-reports": "研报归档",
  "security-search": "证券索引",
} satisfies Record<Exclude<InvalidationKey, "operation-jobs"> | "portfolio", string>;

const STATUS_STYLE: Record<
  StatusKey,
  { badge: string; dot: string; border: string }
> = {
  running: {
    badge: "border-accent/40 bg-accent-soft text-accent-strong",
    dot: "bg-accent",
    border: "border-l-accent",
  },
  queued: {
    badge: "border-info/35 bg-info/12 text-info",
    dot: "bg-info",
    border: "border-l-info",
  },
  succeeded: {
    badge: "border-ok/35 bg-ok/12 text-ok",
    dot: "bg-ok",
    border: "border-l-ok",
  },
  committed: {
    badge: "border-ok/35 bg-ok/12 text-ok",
    dot: "bg-ok",
    border: "border-l-ok",
  },
  failed: {
    badge: "border-danger/35 bg-danger/12 text-danger",
    dot: "bg-danger",
    border: "border-l-danger",
  },
  rejected: {
    badge: "border-danger/35 bg-danger/12 text-danger",
    dot: "bg-danger",
    border: "border-l-danger",
  },
  cancelled: {
    badge: "border-line-strong bg-surface text-muted",
    dot: "bg-faint",
    border: "border-l-line-strong",
  },
  unknown: {
    badge: "border-warn/40 bg-warn/12 text-warn",
    dot: "bg-warn",
    border: "border-l-warn",
  },
  pending: {
    badge: "border-warn/40 bg-warn/12 text-warn",
    dot: "bg-warn",
    border: "border-l-warn",
  },
  revised: {
    badge: "border-accent/35 bg-accent-soft/80 text-accent-strong",
    dot: "bg-accent",
    border: "border-l-accent",
  },
};

function StatusIcon({ status }: { status: JobTicket["status"] }) {
  switch (status) {
    case "running":
      return <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" aria-hidden="true" />;
    case "queued":
      return <Clock className="h-3.5 w-3.5 shrink-0 text-info" aria-hidden="true" />;
    case "succeeded":
      return <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-ok" aria-hidden="true" />;
    case "failed":
      return <AlertCircle className="h-3.5 w-3.5 shrink-0 text-danger" aria-hidden="true" />;
    case "cancelled":
      return <Ban className="h-3.5 w-3.5 shrink-0 text-faint" aria-hidden="true" />;
    default:
      return <HelpCircle className="h-3.5 w-3.5 shrink-0 text-warn" aria-hidden="true" />;
  }
}

const chineseTitle = (title?: string | null) => title && /[\u4e00-\u9fff]/.test(title) ? title : null;

const fullTime = (epoch: number) =>
  new Date(epoch * 1000).toLocaleString("zh-CN", { hour12: false });

function compactTime(epoch: number): string {
  const d = new Date(epoch * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function formatDuration(job: JobTicket, nowSec: number): string | null {
  if (job.status === "running" && job.started) {
    const sec = Math.max(0, Math.floor(nowSec - job.started));
    return sec < 60 ? `已运行 ${sec}s` : `已运行 ${Math.floor(sec / 60)}m ${sec % 60}s`;
  }
  if (job.started && job.finished && job.finished >= job.started) {
    const sec = Math.round(job.finished - job.started);
    return sec < 60 ? `耗时 ${sec}s` : `耗时 ${Math.floor(sec / 60)}m ${sec % 60}s`;
  }
  return null;
}

function isPlainRecord(val: unknown): val is Record<string, unknown> {
  return Boolean(val) && typeof val === "object" && !Array.isArray(val);
}

const RESULT_LABELS: Record<string, string> = {
  ok: "执行成功", message: "说明", reason: "原因", hydrated_count: "已补齐数量", batch_size: "每批数量",
  persisted_bars: "入库行情条数", existing_bars: "已有行情条数", synced_bars: "同步行情条数",
  persisted_valuations: "入库估值条数", synced_new: "新增数量", updated: "更新数量",
  checked: "核对数量", captured: "已采集", synced: "已同步", sectors_written: "写入板块数",
  signals_recorded: "记录信号数", backfilled: "已回填", backfill_days: "回填天数",
  trade_date: "交易日", as_of: "数据截至", latest_date: "最新日期", title: "标题",
  strategy_name: "策略名称", scanned_count: "扫描数量", matched_count: "命中数量",
  avg_return_pct: "平均收益率（%）", trades: "交易记录", watch_pool_count: "观察池数量",
  items: "结果明细", matches: "匹配结果", summary: "摘要", total_verified: "核验总数",
  written_series_rows: "写入指标记录", written_calendar_events: "写入日历事件",
  option_stats_rows: "期权统计条数", cffex_position_rows: "机构持仓条数", option_lhb_rows: "期权龙虎榜条数",
};

function formatScalar(val: unknown): string {
  if (val == null) return "—";
  if (typeof val === "boolean") return val ? "是" : "否";
  if (typeof val === "string" || typeof val === "number") return String(val);
  return Array.isArray(val) ? `共 ${val.length} 条` : `共 ${Object.keys(val).length} 项`;
}

const active = (job: JobTicket) => job.status === "queued" || job.status === "running";
const pendingKey = "alphapulse.v1.pendingJobs";
let volatilePending: Set<string> | undefined;

/** 与页面会话同寿命，只保存回执编号。单次最多核对 64 个，超出部分留给下一次轮询。 */
function pendingJobs(): Set<string> {
  if (volatilePending) return new Set(volatilePending);
  try {
    const ids: unknown = JSON.parse(sessionStorage.getItem(pendingKey) ?? "[]");
    if (Array.isArray(ids)) {
      return new Set(ids.filter((id) => typeof id === "string" && /^[\w-]{1,48}$/.test(id)));
    }
  } catch {
    // 损坏的本地记录不能妨碍用户打开任务中心。
  }
  return new Set();
}

function savePending(ids: Set<string>) {
  try {
    if (ids.size) sessionStorage.setItem(pendingKey, JSON.stringify([...ids]));
    else sessionStorage.removeItem(pendingKey);
    volatilePending = undefined;
  } catch {
    // 浏览器禁用存储或配额不足时，本次会话仍继续跟踪回执。
    volatilePending = new Set(ids);
  }
  return ids.size > 0;
}

async function listJobs(page: number, size: number, signal: AbortSignal) {
  const requested = [...pendingJobs()].slice(0, 64);
  const params = new URLSearchParams({ page: String(page), page_size: String(size) });
  for (const id of requested) params.append("tracked", id);
  const { items, tracking = [], total = items.length } = await requestJson<{
    items: JobTicket[];
    tracking: JobTicket[];
    total: number;
  }>(`/api/v1/jobs?${params}`, { signal });
  return { items, receipts: [...items, ...tracking], total, requested };
}

function FinishedJob({ id }: { id: string }) {
  const [viewMode, setViewMode] = useState<"summary" | "json">("summary");
  const details = useQuery({
    queryKey: ["job-output", id],
    queryFn: () => requestJson<JobTicket>("/api/v1/jobs/" + encodeURIComponent(id)),
    retry: false,
  });

  if (details.isError) {
    return (
      <div
        role="alert"
        className="flex items-center justify-between gap-2 border-t border-line bg-danger/8 px-3 py-2 text-2xs text-danger"
      >
        <span className="inline-flex items-center gap-1.5">
          <AlertCircle className="h-3 w-3 shrink-0" aria-hidden="true" />
          <span>结果暂时无法读取</span>
        </span>
        <button
          type="button"
          onClick={() => void details.refetch()}
          className="text-2xs font-medium text-accent hover:underline"
        >
          重试
        </button>
      </div>
    );
  }

  if (!details.data) {
    return (
      <div className="flex items-center gap-2 border-t border-line bg-canvas/70 px-3 py-2.5 text-2xs text-muted">
        <Loader2 className="h-3 w-3 animate-spin text-accent" aria-hidden="true" />
        <span>正在读取结果…</span>
      </div>
    );
  }

  const result = details.data.result;
  // 同步类任务把实际回执放在 result 内，外层还附带整份数据库诊断。
  const fields: Record<string, unknown> = isPlainRecord(result) ? result : { 结果: result };
  const { result: nested, ...envelope } = fields;
  // 同名字段以实际执行回执为准，避免重复显示外层诊断中的计数。
  const entries = Object.entries(isPlainRecord(nested) ? { ...envelope, ...nested } : fields);
  const summary = entries.filter(([key]) => Object.hasOwn(RESULT_LABELS, key) || chineseTitle(key)).slice(0, 24);
  const rawJson = JSON.stringify(result, null, 2);

  const handleCopy = () => {
    navigator.clipboard
      ?.writeText(rawJson)
      .then(() => toast.ok("已复制任务结果", { durationMs: 1800 }))
      .catch(() => toast.error("复制失败"));
  };

  return (
    <div className="border-t border-line bg-canvas/75 px-3 py-2.5">
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="text-2xs font-medium text-muted">执行结果</span>
        <div className="flex items-center gap-1.5">
          <div className="inline-flex rounded-[var(--radius-xs)] border border-line bg-surface/80 p-0.5 text-2xs">
              <button
                type="button"
                onClick={() => setViewMode("summary")}
                className={`rounded-[4px] px-1.5 py-0.5 transition-colors ${
                  viewMode === "summary"
                    ? "bg-accent-soft font-medium text-accent-strong"
                    : "text-faint hover:text-fg"
                }`}
              >
                摘要
              </button>
              <button
                type="button"
                onClick={() => setViewMode("json")}
                className={`rounded-[4px] px-1.5 py-0.5 transition-colors ${
                  viewMode === "json"
                    ? "bg-accent-soft font-medium text-accent-strong"
                    : "text-faint hover:text-fg"
                }`}
              >
                JSON
              </button>
          </div>
          <button
            type="button"
            onClick={handleCopy}
            className="inline-flex items-center gap-1 rounded-[var(--radius-xs)] border border-line bg-surface/70 px-1.5 py-0.5 text-2xs text-muted transition-colors hover:border-line-hover hover:text-fg-strong"
          >
            <Copy className="h-2.5 w-2.5" aria-hidden="true" />
            复制
          </button>
        </div>
      </div>

      {viewMode === "summary" ? (
        <div className="max-h-60 divide-y divide-line/60 overflow-y-auto rounded-[var(--radius-sm)] border border-line bg-panel/75 px-2.5">
          {summary.map(([key, value]) => (
            <div key={key} className="flex items-baseline justify-between gap-3 py-1.5 text-2xs">
              <span className="shrink-0 text-muted">{RESULT_LABELS[key] ?? key}</span>
              <span className="num min-w-0 break-all text-right font-medium text-fg-strong">
                {formatScalar(value)}
              </span>
            </div>
          ))}
          {entries.length > summary.length && (
            <p className="py-1.5 text-2xs text-muted">另有 {entries.length - summary.length} 项，请在 JSON 中查看。</p>
          )}
          {!entries.length && <p className="py-1.5 text-2xs text-muted">任务已完成，无附加结果。</p>}
        </div>
      ) : (
        <pre className="num max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-[var(--radius-sm)] border border-line bg-panel/80 p-2.5 text-2xs leading-relaxed text-fg">
          {rawJson}
        </pre>
      )}
    </div>
  );
}

function ActivityPager({ label, page, total, size, onChange }: {
  label: string;
  page: number;
  total: number;
  size: number;
  onChange: (page: number) => void;
}) {
  const pages = Math.max(1, Math.ceil(total / size));
  if (pages === 1 && page <= 1) return null;
  return (
    <nav className="flex shrink-0 items-center gap-1 text-2xs text-muted" aria-label={`${label}分页`}>
      <IconButton
        aria-label={`${label}上一页`}
        disabled={page <= 1}
        onClick={() => onChange(page - 1)}
      >
        <ChevronLeft className="h-3.5 w-3.5" />
      </IconButton>
      <span className="num" aria-live="polite">{page} / {pages}</span>
      <IconButton
        aria-label={`${label}下一页`}
        disabled={page >= pages}
        onClick={() => onChange(page + 1)}
      >
        <ChevronRight className="h-3.5 w-3.5" />
      </IconButton>
    </nav>
  );
}

export function ActivityCenter({ trigger, open, onOpenChange }: {
  trigger: HTMLDivElement | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const client = useQueryClient();
  const contentRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const [watch, setWatch] = useState(() => pendingJobs().size > 0);
  const [scope, setScope] = useState<ScopeTab>("all");
  const [approvalPage, setApprovalPage] = useState(1);
  const [jobPage, setJobPage] = useState(1);
  const [eventPage, setEventPage] = useState(1);
  const approvalSize = scope === "all" ? 2 : 4;
  const jobSize = scope === "all" ? 3 : 6;
  const eventSize = scope === "all" ? 5 : 12;
  const [expanded, setExpanded] = useState("");
  const [eventsExpanded, setEventsExpanded] = useState(true);
  const [cancellingId, setCancellingId] = useState("");
  const [nowSec, setNowSec] = useState(() => Date.now() / 1000);

  function changeScope(next: ScopeTab) {
    setScope(next);
    setApprovalPage(1);
    setJobPage(1);
    setEventPage(1);
    setExpanded("");
    contentRef.current?.scrollTo({ top: 0 });
  }

  // 停靠栏允许操作主工作区，浮层打开时优先由浮层处理 Esc。
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented || hasActiveOverlay()) return;
      onOpenChange(false);
      buttonRef.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onOpenChange]);

  const jobs = useQuery({
    queryKey: ["operation-jobs", jobPage, jobSize],
    enabled: open || watch,
    placeholderData: keepPreviousData,
    retry: false,
    queryFn: ({ signal }) => listJobs(jobPage, jobSize, signal),
    staleTime: 0,
    refetchInterval: open || watch ? 2500 : false,
  });

  const history = useQuery({
    queryKey: ["operation-history", approvalPage, approvalSize, eventPage, eventSize],
    enabled: open,
    placeholderData: keepPreviousData,
    retry: false,
    queryFn: ({ signal }) => requestJson<HistoryPayload>(
      `/api/v1/actions?approval_page=${approvalPage}&approval_size=${approvalSize}&event_page=${eventPage}&event_size=${eventSize}`,
      { signal }
    ),
    refetchOnMount: "always",
  });

  const items = jobs.data?.items ?? [];
  const approvals = history.data?.items ?? [];
  const events = history.data?.events ?? [];
  const running = jobs.data?.receipts.filter(active).length ?? 0;
  const hasRunningNow = items.some((j) => j.status === "running");
  const jobTotal = jobs.data?.total ?? items.length;
  const pendingApprovalCount = history.data?.approval_total ?? approvals.length;
  const eventTotal = history.data?.event_total ?? events.length;

  // 助手也能新增、确认或拒绝审批。收起时按事件核对角标，不在后台轮询。
  const refetchHistory = history.refetch;
  useEffect(() => {
    const refresh = () => void refetchHistory();
    window.addEventListener("alphapulse-approval", refresh);
    return () => window.removeEventListener("alphapulse-approval", refresh);
  }, [refetchHistory]);

  useEffect(() => {
    if (history.isPlaceholderData || !history.data?.items.length) return;
    const remaining = Math.min(...history.data.items.map((card) => card.expires)) * 1000 - Date.now();
    if (!Number.isFinite(remaining) || remaining <= 0) return;
    const timer = window.setTimeout(() => void refetchHistory(), remaining + 200);
    return () => window.clearTimeout(timer);
  }, [history.data, history.isPlaceholderData, refetchHistory]);

  // 审批完成或过期后，最后一页可能消失。各列表只修正自己的页码。
  useEffect(() => {
    if (!jobs.data || jobs.isPlaceholderData) return;
    setJobPage((p) => Math.min(p, Math.ceil(jobTotal / jobSize) || 1));
  }, [jobs.data, jobs.isPlaceholderData, jobTotal, jobSize]);

  useEffect(() => {
    if (!history.data || history.isPlaceholderData) return;
    setApprovalPage((p) => Math.min(p, Math.ceil(pendingApprovalCount / approvalSize) || 1));
    setEventPage((p) => Math.min(p, Math.ceil(eventTotal / eventSize) || 1));
  }, [history.data, history.isPlaceholderData, pendingApprovalCount, approvalSize, eventTotal, eventSize]);

  // 仅在抽屉展开且存在执行中任务时每秒刷新耗时读数，静止时零计时器开销
  useEffect(() => {
    if (!open || !hasRunningNow) return;
    setNowSec(Date.now() / 1000);
    const timer = window.setInterval(() => setNowSec(Date.now() / 1000), 1000);
    return () => window.clearInterval(timer);
  }, [open, hasRunningNow]);

  useEffect(() => {
    const start = (event: Event) => {
      const job = (event as CustomEvent<JobTicket & { silent?: boolean }>).detail;
      if (active(job)) {
        setWatch(savePending(pendingJobs().add(job.job_id)));
        if (!job.silent) toast.info("已加入后台任务，可在任务中心查看进度");
      } else if (isAwaitingJob(job.job_id)) {
        // 前台先拿到终态时由提交页提示结果，任务中心仍同步跨页数据。
        const tracked = pendingJobs();
        if (tracked.delete(job.job_id)) {
          setWatch(savePending(tracked));
          discardQueryCache();
          for (const key of [...job.invalidates, "operation-history"]) {
            if (key !== "operation-jobs") void client.invalidateQueries({ queryKey: [key] });
          }
        }
      }
      void client.invalidateQueries({ queryKey: ["operation-jobs"] });
    };
    window.addEventListener("alphapulse-job", start);
    return () => window.removeEventListener("alphapulse-job", start);
  }, [client]);

  useEffect(() => {
    if (!jobs.data || jobs.isFetching || jobs.isError || jobs.isPlaceholderData) return;
    const tracked = pendingJobs();
    const missing = new Set(jobs.data.requested);
    const refresh = new Set<string>();
    for (const job of jobs.data.receipts) {
      missing.delete(job.job_id);
      if (active(job)) tracked.add(job.job_id);
      else if (tracked.delete(job.job_id)) {
        for (const key of job.invalidates) if (key !== "operation-jobs") refresh.add(key);
        refresh.add("operation-history");
        if (job.error && !isAwaitingJob(job.job_id)) toast.error(job.error);
      }
    }
    // 只清理这次成功核对且已不存在的回执，不能丢掉在请求途中刚提交的任务。
    for (const id of missing) tracked.delete(id);
    setWatch(savePending(tracked));
    if (refresh.size) {
      discardQueryCache();
      for (const key of refresh) void client.invalidateQueries({ queryKey: [key] });
    }
  }, [client, jobs.data, jobs.isFetching, jobs.isError, jobs.isPlaceholderData]);

  async function cancel(id: string) {
    if (cancellingId === id) return;
    setCancellingId(id);
    try {
      await requestJson("/api/v1/jobs/" + encodeURIComponent(id) + "/cancel", { method: "POST" });
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setCancellingId("");
      void jobs.refetch();
      void history.refetch();
    }
  }

  const refreshAll = () => {
    void jobs.refetch();
    void history.refetch();
  };

  const isRefreshing = jobs.isFetching || history.isFetching;
  const badgeCount = running > 0 ? running : pendingApprovalCount;
  const triggerTitle =
    running > 0
      ? `任务与审批中心 · ${running} 项后台任务进行中`
      : pendingApprovalCount > 0
        ? `任务与审批中心 · ${pendingApprovalCount} 项待确认操作`
        : "任务与审批中心";

  const showApprovals = scope === "all" || scope === "approvals";
  const showJobs = scope === "all" || scope === "jobs";
  const showEvents = scope === "all" || scope === "events";

  return (
    <>
      {trigger && createPortal(
        <IconButton
          ref={buttonRef}
          aria-label="任务与审批中心"
          aria-expanded={open}
          title={triggerTitle}
          onClick={() => onOpenChange(!open)}
          className={`relative ${open ? "border-accent text-accent" : ""}`}
        >
          <ListChecks className="h-3.5 w-3.5" />
          {badgeCount > 0 && (
            <span
              className={`num absolute -top-0.5 -right-0.5 flex h-3.5 min-w-3.5 items-center justify-center rounded-full px-1 text-2xs font-semibold leading-none ${
                running > 0 ? "bg-accent text-canvas" : "bg-warn text-canvas"
              }`}
            >
              {badgeCount > 9 ? "9+" : badgeCount}
            </span>
          )}
        </IconButton>,
        trigger
      )}

      {open && (
        <RightDock kind="activity">
          <aside
            role="dialog"
            aria-label="任务与审批中心"
            className="fey-glass flex h-full w-full min-w-0 flex-col overflow-hidden rounded-[var(--radius-panel)]"
          >
            <div className="flex shrink-0 items-center justify-between gap-2.5 border-b border-line bg-surface/45 px-4 py-3">
              <div className="flex min-w-0 items-center gap-2.5">
                <span
                  aria-hidden="true"
                  className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[var(--radius-sm)] border border-accent/30 bg-accent-soft text-accent"
                >
                  <ListChecks className="h-3.5 w-3.5" />
                </span>
                <div className="min-w-0">
                  <strong className="block truncate text-sm font-semibold tracking-tight text-fg-strong">
                    任务与审批中心
                  </strong>
                  <div className="mt-0.5 flex items-center gap-1.5 text-2xs text-faint">
                    {running > 0 ? (
                      <>
                        <span className="dot fey-pulse bg-accent" aria-hidden="true" />
                        <span className="text-muted">
                          队列实时同步中
                          {pendingApprovalCount > 0 ? ` · ${pendingApprovalCount} 项待审批` : ""}
                        </span>
                      </>
                    ) : pendingApprovalCount > 0 ? (
                      <>
                        <span className="dot bg-warn" aria-hidden="true" />
                        <span className="text-warn">{pendingApprovalCount} 项草案等待核对确认</span>
                      </>
                    ) : (
                      <span>当前会话草案、后台任务与操作留痕</span>
                    )}
                  </div>
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <IconButton
                  aria-label="刷新任务"
                  title="立即同步最新状态"
                  onClick={refreshAll}
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin text-accent" : ""}`}
                  />
                </IconButton>
                <IconButton aria-label="关闭任务中心" title="关闭 (Esc)" onClick={() => onOpenChange(false)}>
                  <X className="h-4 w-4" />
                </IconButton>
              </div>
            </div>

            {/* 视图聚焦分段栏（默认「全部」一次呈现核心面板，单项多时可一键聚焦） */}
            <div className="shrink-0 border-b border-line bg-panel/60 px-4 py-2">
              <div className="seg seg-sm flex w-full [&>button]:min-w-0 [&>button]:px-1" role="tablist" aria-label="任务中心视图筛选">
                {(
                  [
                    { id: "all", label: "全部", count: null, tone: "" },
                    {
                      id: "approvals",
                      label: "待审批",
                      count: pendingApprovalCount,
                      tone: pendingApprovalCount > 0 ? "text-warn" : "",
                    },
                    {
                      id: "jobs",
                      label: "后台任务",
                      count: jobTotal,
                      tone: running > 0 ? "text-accent" : "",
                    },
                    {
                      id: "events",
                      label: "操作记录",
                      count: eventTotal,
                      tone: "",
                    },
                  ] as const
                ).map((tab) => {
                  const selected = scope === tab.id;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      data-active={selected}
                      onClick={() => changeScope(tab.id)}
                      className="inline-flex flex-1 items-center justify-center gap-1"
                    >
                      <span>{tab.label}</span>
                      {tab.count !== null && tab.count > 0 && (
                        <span
                          className={`num text-2xs ${
                            selected ? "text-accent-strong" : tab.tone || "text-faint"
                          }`}
                        >
                          {tab.count}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* 主滚动内容区 */}
            <div ref={contentRef} className="panel-scroll-stable min-h-0 flex-1 space-y-4 overflow-y-auto p-3 text-xs">
              {(jobs.error || history.error) && (
                <Notice
                  tone="error"
                  action={
                    <Button size="sm" onClick={refreshAll}>
                      重试
                    </Button>
                  }
                >
                  {(jobs.error ?? history.error)?.message}
                </Notice>
              )}

              {/* 区块 1：待确认操作草案 */}
              {showApprovals && (
                <section className="space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        aria-hidden="true"
                        className={`dot ${pendingApprovalCount > 0 ? "bg-warn" : "bg-line-strong"}`}
                      />
                      <h3 className="text-xs font-semibold text-fg-strong">
                        待确认操作 · {pendingApprovalCount}
                      </h3>
                    </div>
                    <ActivityPager label="待审批" page={approvalPage} total={pendingApprovalCount} size={approvalSize} onChange={setApprovalPage} />
                  </div>

                  {history.isLoading && !history.data ? (
                    <div className="space-y-2 rounded-[var(--radius-md)] border border-line bg-panel/70 p-3">
                      <div className="skeleton-block h-3.5 w-40" />
                      <div className="skeleton-block h-10 w-full" />
                    </div>
                  ) : pendingApprovalCount === 0 ? (
                    scope === "approvals" ? (
                      <div className="flex flex-col items-center justify-center gap-2 rounded-[var(--radius-md)] border border-dashed border-line bg-surface/30 px-4 py-10 text-center">
                        <ShieldCheck className="h-5 w-5 text-faint" aria-hidden="true" />
                        <div className="text-xs font-medium text-muted">暂无待确认的操作草案</div>
                        <p className="max-w-xs text-2xs leading-relaxed text-faint">
                          由 AI 助手提议的自选、预警、计划或参数修改会先在此生成可核对草案，经您确认后才正式写入。
                        </p>
                      </div>
                    ) : (
                      <div className="flex items-center gap-2.5 rounded-[var(--radius-md)] border border-dashed border-line bg-surface/25 px-3.5 py-2.5 text-2xs text-faint">
                        <ShieldCheck className="h-3.5 w-3.5 shrink-0 opacity-75" aria-hidden="true" />
                        <span>当前无待确认的操作草案</span>
                      </div>
                    )
                  ) : (
                    <div className="space-y-2.5 [&>div]:mt-0">
                      {approvals.map((card) => (
                        <ApprovalCard key={card.card_id} initial={card} />
                      ))}
                    </div>
                  )}
                </section>
              )}

              {/* 区块 2：持久化后台任务队列 */}
              {showJobs && (
                <section className="space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        aria-hidden="true"
                        className={`dot ${running > 0 ? "fey-pulse bg-accent" : "bg-line-strong"}`}
                      />
                      <h3 className="text-xs font-semibold text-fg-strong">
                        后台任务 · {running} 项进行中
                      </h3>
                    </div>
                    <ActivityPager
                      label="后台任务" page={jobPage} total={jobTotal} size={jobSize}
                      onChange={(page) => { setExpanded(""); setJobPage(page); }}
                    />
                  </div>

                  {jobs.isLoading && !jobs.data ? (
                    <div className="space-y-2">
                      {[0, 1].map((idx) => (
                        <div
                          key={idx}
                          className="space-y-2 rounded-[var(--radius-md)] border border-line bg-panel/75 p-3"
                        >
                          <div className="flex items-center justify-between">
                            <div className="skeleton-block h-3.5 w-32" />
                            <div className="skeleton-block h-4 w-14 rounded-full" />
                          </div>
                          <div className="skeleton-block h-3 w-44" />
                        </div>
                      ))}
                      <span className="sr-only">正在读取任务…</span>
                    </div>
                  ) : jobs.data && !items.length ? (
                    <div className="flex flex-col items-center justify-center gap-1.5 rounded-[var(--radius-md)] border border-dashed border-line bg-surface/25 px-4 py-8 text-center">
                      <Inbox className="h-4 w-4 text-faint opacity-75" aria-hidden="true" />
                      <span className="text-xs text-muted">当前会话暂无任务</span>
                      <span className="text-2xs text-faint">
                        批量扫描、策略回测或数据湖补齐等耗时任务会在此持续追踪
                      </span>
                    </div>
                  ) : (
                    <div className="space-y-2">
                      {items.map((job) => {
                        const style = STATUS_STYLE[job.status] ?? STATUS_STYLE.unknown;
                        const isExpanded = expanded === job.job_id;
                        const duration = formatDuration(job, nowSec);
                        const scopeTags = job.invalidates
                          .filter((k) => k !== "operation-jobs")
                          .slice(0, 3);
                        return (
                          <div
                            key={job.job_id}
                            className={`relative overflow-hidden rounded-[var(--radius-md)] border border-line border-l-2 bg-panel/80 transition-colors hover:border-line-strong ${style.border}`}
                          >
                            {job.status === "running" && (
                              <div
                                aria-hidden="true"
                                className="pointer-events-none absolute inset-x-0 top-0 h-[2px] overflow-hidden bg-accent-soft"
                              >
                                <div className="boot-sweep-bar h-full w-1/3 bg-accent" />
                              </div>
                            )}

                            <div className="space-y-2 px-3 py-2.5">
                              <div className="flex items-start justify-between gap-2.5">
                                <div className="flex min-w-0 items-start gap-2">
                                  <span className="mt-0.5 shrink-0">
                                    <StatusIcon status={job.status} />
                                  </span>
                                  <span className="min-w-0 break-words text-xs font-semibold leading-snug text-fg-strong">
                                    {chineseTitle(job.title) ?? "后台任务"}
                                  </span>
                                </div>
                                <span
                                  className={`shrink-0 rounded-full border px-2 py-0.5 text-2xs font-medium ${style.badge}`}
                                >
                                  {STATUS_LABELS[job.status]}
                                </span>
                              </div>

                              <div className="flex flex-wrap items-center justify-between gap-2 pl-[22px]">
                                <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-2xs text-faint">
                                  <span className="num" title={fullTime(job.created)}>
                                    {compactTime(job.created)}
                                  </span>
                                  {duration && (
                                    <span className="num text-muted">{duration}</span>
                                  )}
                                  {scopeTags.map((tag) => (
                                    <span
                                      key={tag}
                                      className="rounded-full border border-line bg-surface/70 px-1.5 py-px text-2xs text-muted"
                                    >
                                      {INVALIDATE_LABELS[tag] ?? "其他数据"}
                                    </span>
                                  ))}
                                </div>

                                <div className="flex shrink-0 items-center gap-1.5">
                                  {job.status === "queued" && (
                                    <Button
                                      size="sm"
                                      loading={cancellingId === job.job_id}
                                      onClick={() => void cancel(job.job_id)}
                                      className="hover:border-danger/50 hover:text-danger"
                                    >
                                      取消排队
                                    </Button>
                                  )}
                                  {job.status === "succeeded" && (
                                    <Button
                                      size="sm"
                                      variant={isExpanded ? "primary" : "default"}
                                      onClick={() => setExpanded(isExpanded ? "" : job.job_id)}
                                    >
                                      <span>{isExpanded ? "收起结果" : "查看结果"}</span>
                                      {isExpanded ? (
                                        <ChevronDown className="h-3 w-3" aria-hidden="true" />
                                      ) : (
                                        <ChevronRight className="h-3 w-3" aria-hidden="true" />
                                      )}
                                    </Button>
                                  )}
                                </div>
                              </div>

                              {job.error && (
                                <div className="ml-[22px] flex items-start gap-1.5 rounded-[var(--radius-sm)] border border-danger/30 bg-danger/8 px-2.5 py-1.5 text-2xs leading-relaxed text-danger">
                                  <AlertCircle
                                    className="mt-0.5 h-3 w-3 shrink-0"
                                    aria-hidden="true"
                                  />
                                  <span className="min-w-0 flex-1 break-words">{job.error}</span>
                                </div>
                              )}
                            </div>

                            {isExpanded && <FinishedJob id={job.job_id} />}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </section>
              )}

              {/* 区块 3：操作留痕时间轴 */}
              {showEvents && (
                <section className="overflow-hidden rounded-[var(--radius-md)] border border-line bg-panel/65">
                  {scope === "all" ? (
                    <button
                      type="button"
                      aria-expanded={eventsExpanded}
                      onClick={() => setEventsExpanded((v) => !v)}
                      className="flex w-full items-center justify-between gap-2 px-3.5 py-2.5 text-left transition-colors hover:bg-surface/60"
                    >
                      <span className="inline-flex items-center gap-2 text-xs font-semibold text-fg-strong">
                        <History className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
                        <span>操作记录</span>
                        <span className="num rounded-full border border-line bg-surface/80 px-1.5 py-px text-2xs font-normal text-muted">
                          {eventTotal}
                        </span>
                      </span>
                      {eventsExpanded ? (
                        <ChevronDown className="h-3.5 w-3.5 text-faint" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5 text-faint" aria-hidden="true" />
                      )}
                    </button>
                  ) : (
                    <div className="flex items-center justify-between border-b border-line bg-surface/40 px-3.5 py-2.5">
                      <span className="inline-flex items-center gap-2 text-xs font-semibold text-fg-strong">
                        <History className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
                        <span>操作记录</span>
                      </span>
                      <ActivityPager label="操作记录" page={eventPage} total={eventTotal} size={eventSize} onChange={setEventPage} />
                    </div>
                  )}

                  {(scope === "events" || eventsExpanded) && (
                    <div
                      className={
                        scope === "all"
                          ? "border-t border-line bg-canvas/40 px-3.5 py-2.5"
                          : "bg-canvas/40 px-3.5 py-2.5"
                      }
                    >
                      {scope === "all" && (eventTotal > eventSize || eventPage > 1) && (
                        <div className="mb-2 flex justify-end">
                          <ActivityPager label="操作记录" page={eventPage} total={eventTotal} size={eventSize} onChange={setEventPage} />
                        </div>
                      )}
                      {history.isLoading ? (
                        <div className="skeleton-block h-10 w-full" />
                      ) : events.length === 0 ? (
                        <div className="py-5 text-center text-2xs text-faint">
                          当前会话暂无操作留痕
                        </div>
                      ) : (
                        <ol className="relative space-y-2.5 border-l border-line pl-3.5">
                          {events.map((e) => {
                            const st = STATUS_STYLE[e.status] ?? STATUS_STYLE.unknown;
                            const impactTags = e.invalidates
                              .filter((k) => k !== "operation-jobs")
                              .slice(0, 3);
                            return (
                              <li key={e.id} className="relative">
                                <span
                                  aria-hidden="true"
                                  className={`absolute -left-[18px] top-1.5 h-2 w-2 rounded-full ring-2 ring-panel ${st.dot}`}
                                />
                                <div className="flex items-start justify-between gap-2">
                                  <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                                    <span
                                      className={`shrink-0 rounded-full border px-1.5 py-px text-2xs font-medium ${st.badge}`}
                                    >
                                      {STATUS_LABELS[e.status]}
                                    </span>
                                    <span className="min-w-0 break-words text-xs leading-relaxed text-fg">
                                      {chineseTitle(e.title) ?? (impactTags.length ? `更新${INVALIDATE_LABELS[impactTags[0]] ?? "业务数据"}` : "历史操作")}
                                    </span>
                                  </div>
                                  <span
                                    className="num shrink-0 text-2xs text-faint"
                                    title={fullTime(e.created)}
                                  >
                                    {compactTime(e.created)}
                                  </span>
                                </div>
                                {impactTags.length > 0 && (
                                  <div className="mt-1 flex flex-wrap items-center gap-1">
                                    {impactTags.map((tag) => (
                                      <span
                                        key={tag}
                                        className="rounded-full border border-line/80 bg-surface/60 px-1.5 py-px text-2xs text-faint"
                                      >
                                        {INVALIDATE_LABELS[tag] ?? "其他数据"}
                                      </span>
                                    ))}
                                  </div>
                                )}
                              </li>
                            );
                          })}
                        </ol>
                      )}
                    </div>
                  )}
                </section>
              )}
            </div>

            {/* 抽屉底栏：作用域说明与键盘提示 */}
            <div className="flex shrink-0 items-center justify-between gap-2 border-t border-line bg-surface/40 px-4 py-2 text-2xs text-faint">
              <span className="truncate">收起面板后，后台任务继续运行</span>
              <span className="inline-flex shrink-0 items-center gap-1">
                <Kbd>Esc</Kbd>
                <span>收起</span>
              </span>
            </div>
          </aside>
        </RightDock>
      )}
    </>
  );
}
