/**
 * 每日自动化复盘工作台（DailyReviewPage, FR-12 · v2.0）：
 * - 全页统一响应 Ctrl+S / Cmd+S 保存手记；手记有未保存修改时切换路由触发 useBlocker 防丢失拦截；
 * - 交易错题本删除接入 ConfirmPopover 二次确认；
 * - 原生下拉全面升级为 Select 原语，反馈收敛至全局 Toast。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { useBlocker, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Download, Play, Plus, RefreshCw, Save, Send, Square, Trash2 } from "lucide-react";
import { ErrorBoundary } from "../components/ui/ErrorBoundary";
import { MarkdownLite } from "../components/ui/MarkdownLite";
import { MarketDeepInsightCard } from "../components/widgets/MarketDeepInsightCard";
import { PortfolioAnalyticsPanel } from "../components/widgets/PortfolioAnalyticsPanel";
import { PostMarketReplayPanel } from "../components/widgets/PostMarketReplayPanel";
import { PreMarketBattlePlanPanel } from "../components/widgets/PreMarketBattlePlanPanel";
import { ReviewCalendarCard } from "../components/widgets/ReviewCalendarCard";
import {
  Button,
  ConfirmPopover,
  DataState,
  Input,
  Kbd,
  NumberInput,
  PageHeader,
  Panel,
  QuickSymActions,
  Select,
  SkeletonMetrics,
  interactiveRowProps,
} from "../components/ui/primitives";
import { api, streamDailyReviewAI } from "../lib/api";
import {
  buildDailyReviewMarkdown,
  downloadTextFile,
  markdownToStandaloneHtml,
} from "../lib/exportDoc";
import { formatAmount, formatPct, formatPrice, trendClass } from "../lib/format";
import type { DailyReviewResponse } from "../types/market";
import { validateSymbolCode } from "../lib/validation";
import { toast } from "../stores/toast";

const MISTAKE_TAGS = [
  "严守纪律",
  "追高打板",
  "逆势抄底",
  "卖飞主升",
  "未守止损",
  "知行合一",
];

export function DailyReviewPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [pendingDate, setPendingDate] = useState("");
  const [availableDates, setAvailableDates] = useState<string[]>([]);
  const [selectedDate, setSelectedDate] = useState<string>("");
  const [note, setNote] = useState("");
  const [cleanNote, setCleanNote] = useState("");
  const noteRequestPending = useRef(false);
  const journalRequestPending = useRef(false);
  const [savingNote, setSavingNote] = useState(false);
  const [savedAt, setSavedAt] = useState("");
  const [pushing, setPushing] = useState(false);

  const [aiText, setAiText] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [tier, setTier] = useState<"default" | "fast" | "reasoning">("default");

  // 交易日志/错题本表单
  const [jSymbol, setJSymbol] = useState("");
  const [jDirection, setJDirection] = useState<"buy" | "sell" | "observe">("observe");
  const [jTag, setJTag] = useState("严守纪律");
  const [jPnl, setJPnl] = useState("");
  const [jReflection, setJReflection] = useState("");
  const [jPlan, setJPlan] = useState("");

  const abortRef = useRef<AbortController | null>(null);
  const [draftDate, setDraftDate] = useState("");
  const currentReviewRef = useRef("");

  const reviewQuery = useQuery({
    queryKey: ["daily-review", selectedDate],
    queryFn: ({ signal }) => api.getDailyReview(selectedDate || undefined, { signal }),
  });

  // 精确日期的交互只能消费该日期的响应。无归档时不保留上一日的可写表单。
  const response = reviewQuery.data;
  const data = !selectedDate || response?.trade_date === selectedDate ? response : undefined;
  const loadedDate = data?.trade_date ?? "";
  const canEdit = Boolean(loadedDate && loadedDate === draftDate);

  const stopAI = useCallback(() => {
    const prior = abortRef.current;
    abortRef.current = null;
    prior?.abort();
    setStreaming(false);
  }, []);

  useEffect(() => () => abortRef.current?.abort(), []);

  useEffect(() => {
    currentReviewRef.current = loadedDate;
    if (!data || draftDate === loadedDate) return;
    // 首次打开时确定交易日，避免标签页恢复时默认日期自动跨日替换草稿。
    if (!selectedDate) {
      queryClient.setQueryData(["daily-review", loadedDate], data);
      setSelectedDate(loadedDate);
    }
    if (data.available_dates) setAvailableDates(data.available_dates);
    setDraftDate(loadedDate);
    setNote(data.user_note || "");
    setCleanNote(data.user_note || "");
    setAiText(data.ai_summary || "");
    setSavedAt("");
  }, [data, draftDate, loadedDate, queryClient, selectedDate]);

  const patchReviewCache = useCallback(async (
    date: string,
    change: Partial<Pick<DailyReviewResponse, "user_note" | "ai_summary">>
  ) => {
    const opts = {
      predicate: (query: { queryKey: readonly unknown[] }) =>
        query.queryKey[0] === "daily-review" &&
        (query.queryKey[1] === date || query.queryKey[1] === ""),
    };
    // 旧读取不能在保存完成后把缓存覆盖回较早版本。
    await queryClient.cancelQueries(opts);
    queryClient.setQueriesData<DailyReviewResponse>(opts, (existing) =>
      existing?.trade_date === date ? { ...existing, ...change } : existing
    );
  }, [queryClient]);

  const changeDate = (date: string) => {
    setPendingDate("");
    stopAI();
    currentReviewRef.current = "";
    setDraftDate("");
    setJSymbol("");
    setJPnl("");
    setJReflection("");
    setJPlan("");
    setSelectedDate(date);
  };

  const isDirty = canEdit && note !== cleanNote;
  const requestDate = (date: string) => {
    if (!date || date === (selectedDate || loadedDate) || noteRequestPending.current || journalRequestPending.current || pushing) return;
    if (isDirty) {
      setPendingDate(date);
      return;
    }
    changeDate(date);
  };

  // 未保存离开拦截（Data Router 原生支持）
  const blocker = useBlocker(isDirty);

  useEffect(() => {
    if (!isDirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [isDirty]);

  const handleSaveNote = useCallback(async () => {
    if (!canEdit || noteRequestPending.current) return false;
    const date = loadedDate;
    noteRequestPending.current = true;
    setSavingNote(true);
    try {
      await api.saveReviewNote({
        trade_date: date,
        user_note: note,
      });
      await patchReviewCache(date, { user_note: note });
      void queryClient.invalidateQueries({ queryKey: ["review-calendar"] });
      const nowStr = new Date().toLocaleTimeString("zh-CN", { hour12: false });
      setCleanNote(note);
      setSavedAt(nowStr);
      toast.ok(`复盘手记已保存 (${nowStr})`, { durationMs: 2200 });
      return true;
    } catch (err) {
      toast.error((err as Error).message || "保存复盘手记失败");
      return false;
    } finally {
      noteRequestPending.current = false;
      setSavingNote(false);
    }
  }, [canEdit, loadedDate, note, patchReviewCache, queryClient]);

  // 页面级 Ctrl+S / Cmd+S 保存手记
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        void handleSaveNote();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handleSaveNote]);

  const handlePushCard = async () => {
    if (!canEdit || pushing) return;
    setPushing(true);
    try {
      const res = await api.pushDailyReview(loadedDate);
      const okCnt = res.results.filter((r) => r.status === "success").length;
      if (okCnt > 0) {
        toast.ok(`复盘简报推送完成：成功 ${okCnt} / ${res.results.length} 个渠道`);
      } else {
        toast.error(`复盘推送未成功（0 / ${res.results.length}），请检查「推送通道」配置`);
      }
    } catch (err) {
      toast.error((err as Error).message || "推送失败");
    } finally {
      setPushing(false);
    }
  };

  const handleStartAI = async () => {
    if (!canEdit) return;
    const date = loadedDate;
    abortRef.current?.abort();
    let summary = "";
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setStreaming(true);
    setAiText("");

    try {
      await streamDailyReviewAI(
        { trade_date: date, tier },
        {
          onDelta: (chunk) => {
            if (abortRef.current !== ctrl) return;
            summary += chunk;
            setAiText(summary);
          },
          onDone: () => {
            if (abortRef.current !== ctrl) return;
            if (summary.trim()) void patchReviewCache(date, { ai_summary: summary.trim() });
            setStreaming(false);
          },
          onError: (msg) => {
            if (abortRef.current !== ctrl) return;
            toast.error(msg);
            setStreaming(false);
          },
        },
        ctrl.signal
      );
    } catch (err) {
      if (abortRef.current !== ctrl) return;
      if ((err as Error).name !== "AbortError") {
        toast.error((err as Error).message || "AI 复盘生成中断");
      }
      setStreaming(false);
    }
  };

  const handleAddJournal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canEdit || journalRequestPending.current) return;
    const date = loadedDate;
    const symErr = validateSymbolCode(jSymbol);
    if (symErr) {
      toast.error(symErr);
      return;
    }

    let parsedPnl: number | null = null;
    if (jPnl.trim()) {
      const n = Number(jPnl.trim());
      if (!Number.isFinite(n)) {
        toast.error("盈亏百分比请输入有效数字（如 4.5 或 -2.1）");
        return;
      }
      parsedPnl = n;
    }
    journalRequestPending.current = true;
    try {
      await api.createJournalEntry({
        trade_date: date,
        symbol: jSymbol.trim(),
        direction: jDirection,
        mistake_tag: jTag,
        pnl_pct: parsedPnl,
        reflection: jReflection.trim(),
        next_plan: jPlan.trim(),
      });
      if (currentReviewRef.current === date) {
        setJSymbol("");
        setJPnl("");
        setJReflection("");
        setJPlan("");
        await reviewQuery.refetch();
      }
      void queryClient.invalidateQueries({ queryKey: ["review-calendar"] });
      toast.ok("已记入交易错题本");
    } catch (err) {
      toast.error((err as Error).message || "新增日志失败");
    } finally {
      journalRequestPending.current = false;
    }
  };

  const handleDeleteJournal = async (id: number) => {
    if (!canEdit || journalRequestPending.current) return;
    journalRequestPending.current = true;
    try {
      await api.deleteJournalEntry(id);
      await reviewQuery.refetch();
      void queryClient.invalidateQueries({ queryKey: ["review-calendar"] });
      toast.ok("交易日志记录已删除");
    } catch (err) {
      toast.error((err as Error).message || "删除日志失败");
    } finally {
      journalRequestPending.current = false;
    }
  };

  const displayDate = selectedDate || loadedDate;
  const selectableDates = Array.from(new Set([
    ...(displayDate ? [displayDate] : []),
    ...(data?.available_dates ?? availableDates),
  ])).sort((a, b) => b.localeCompare(a));

  const s = data?.sentiment;
  const liq = data?.liquidity;

  return (
    <div className="space-y-4">
      <PageHeader
        title={
          data?.trade_date
            ? `每日复盘工作台 (${data.trade_date}${
                data.is_historical_replay ? " · 历史快照回放" : ""
              })`
            : "每日复盘工作台"
        }
        meta="支持历史任意交易日快照时空回放、次日竞价锚定与交易错题本盈亏归因"
      >
        {selectableDates.length > 0 && (
          <Select
            aria-label="选择复盘交易日"
            controlSize="sm"
            value={displayDate}
            disabled={savingNote || pushing}
            onChange={(e) => requestDate(e.target.value)}
            className="num w-36"
            title="选择已归档交易日回放当日复盘快照"
          >
            {selectableDates.map((dt) => (
              <option key={dt} value={dt}>
                {dt}
              </option>
            ))}
          </Select>
        )}
        <Button
          size="sm"
          loading={pushing}
          disabled={!canEdit}
          onClick={() => void handlePushCard()}
          title={canEdit ? `推送 ${loadedDate} 交易日市场摘要，不含个人手记` : "未加载复盘数据，暂不能推送"}
        >
          {!pushing && <Send className="h-3 w-3" />}
          推送复盘至飞书/渠道
        </Button>
        {canEdit && data && (
          <>
            <Button
              size="sm"
              onClick={() => {
                const md = buildDailyReviewMarkdown(data, aiText, note);
                downloadTextFile(
                  md,
                  `AlphaPulse_每日复盘_${data.trade_date}.md`,
                  "text/markdown;charset=utf-8"
                );
                toast.ok("已导出每日复盘 Markdown 文件");
              }}
            >
              <Download className="h-3 w-3" />
              导出 MD
            </Button>
            <Button
              size="sm"
              onClick={() => {
                const md = buildDailyReviewMarkdown(data, aiText, note);
                const html = markdownToStandaloneHtml(
                  `AlphaPulse 每日复盘 (${data.trade_date})`,
                  md
                );
                downloadTextFile(
                  html,
                  `AlphaPulse_每日复盘_${data.trade_date}.html`,
                  "text/html;charset=utf-8"
                );
                toast.ok("已导出可打印 HTML 复盘报告");
              }}
            >
              <Download className="h-3 w-3" />
              导出 HTML
            </Button>
          </>
        )}
        <Button size="sm" onClick={() => void reviewQuery.refetch()}>
          <RefreshCw
            className={`h-3 w-3 ${reviewQuery.isFetching ? "animate-spin text-accent" : ""}`}
          />
          刷新
        </Button>
      </PageHeader>

      {/* 日期切换和路由切换共享未保存保护。 */}
      {(pendingDate || blocker.state === "blocked") && (
        <div
          role="alertdialog"
          aria-labelledby="review-note-discard-warning"
          className="overlay-surface flex flex-wrap items-center justify-between gap-3 border-l-2 border-l-[var(--color-warn)] px-4 py-3 text-sm"
        >
          <span id="review-note-discard-warning" className="inline-flex items-center gap-2 text-fg-strong">
            <AlertTriangle className="h-4 w-4 shrink-0 text-warn" />
            {blocker.state === "blocked"
              ? "个人复盘手记有尚未保存的修改，是否先保存再离开？"
              : `个人复盘手记有尚未保存的修改，是否先保存再切换至 ${pendingDate}？`}
          </span>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" disabled={savingNote} onClick={() => {
              setPendingDate("");
              if (blocker.state === "blocked") blocker.reset();
            }}>
              {blocker.state === "blocked" ? "留在此页" : "留在当前日期"}
            </Button>
            <Button size="sm" variant="danger" disabled={savingNote} onClick={() => {
              if (blocker.state === "blocked") blocker.proceed();
              else changeDate(pendingDate);
            }}>
              {blocker.state === "blocked" ? "放弃修改离开" : "放弃修改并切换"}
            </Button>
            <Button size="sm" variant="primary" loading={savingNote} onClick={async () => {
              if (!(await handleSaveNote())) return;
              if (blocker.state === "blocked") blocker.proceed();
              else changeDate(pendingDate);
            }}>
              {blocker.state === "blocked" ? "保存并离开" : "保存并切换"}
            </Button>
          </div>
        </div>
      )}

      {/* v4.0 月度交易盈亏日历热力图与纪律体检：点击任意日期即可时空穿梭 */}
      <ErrorBoundary resetKey="review-calendar">
        <ReviewCalendarCard
          selectedDate={displayDate}
          onSelectDate={requestDate}
        />
      </ErrorBoundary>

      {/* v5.0 跨日大盘走势、情绪周期背离与明日双情境推演剧本（跟随所选历史日时空回放） */}
      <ErrorBoundary resetKey={`deep-insight-${displayDate}`}>
        <MarketDeepInsightCard
          tradeDate={displayDate || undefined}
          enabled={Boolean(displayDate)}
        />
      </ErrorBoundary>

      {/* OPT-25：盘前作战图一屏聚合面板（08:30–09:30 自动展开，其余时段一键切换） */}
      {displayDate && <PreMarketBattlePlanPanel tradeDate={displayDate} />}

      {/* 盘后分时联动复盘（等待 displayDate 就绪后挂载并单次加载，消除首屏竞态取消与空态占位） */}
      {displayDate && (
        <ErrorBoundary resetKey={`post-replay-${displayDate}`}>
          <PostMarketReplayPanel tradeDate={displayDate} enabled={Boolean(displayDate)} />
        </ErrorBoundary>
      )}

      <DataState
        loading={reviewQuery.isLoading && !data}
        error={!data ? reviewQuery.error || (response ? "响应日期与所选复盘交易日不一致" : null) : null}
        onRetry={() => void reviewQuery.refetch()}
        skeleton={<SkeletonMetrics cols={5} />}
      >
        {s && liq && (
          <section className="panel-hero overflow-hidden">
            <div className="grid grid-cols-2 gap-px bg-line @[720px]/main:grid-cols-3 @[1020px]/main:grid-cols-5">
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">情绪周期定位</div>
                <div className="mt-1 text-md font-semibold text-fg-strong">
                  {s.stage} <span className="num text-accent">({s.score}分)</span>
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">
                  {data?.session === "post_market" || data?.session === "closed"
                    ? "全天实际成交额"
                    : "预计全天成交额"}
                </div>
                <div className="num mt-1 text-md font-semibold text-fg-strong">
                  {formatAmount(liq.predicted_full_day_amount)}{" "}
                  <span className={`text-xs ${trendClass(liq.vs_baseline_pct)}`}>
                    ({formatPct(liq.vs_baseline_pct)})
                  </span>
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">最高连板 / 涨跌停比</div>
                <div className="num mt-1 text-md font-semibold">
                  <span className="text-accent">{s.max_continuous_board}板</span> ·{" "}
                  <span className="up">{s.limit_up_count}</span> /{" "}
                  <span className="down">{s.limit_down_count}</span>
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">昨日涨停溢价 / 炸板率</div>
                <div className="num mt-1 text-md font-semibold">
                  <span className={trendClass(s.prev_zt_premium)}>
                    {formatPct(s.prev_zt_premium)}
                  </span>{" "}
                  · <span className="text-muted">{s.broken_board_rate}%</span>
                </div>
              </div>
              <div className="col-span-2 bg-panel px-3.5 py-2.5 @[720px]/main:col-span-2 @[1020px]/main:col-span-1">
                <div className="text-xs text-faint">建议仓位纪律</div>
                <div className="mt-1 text-sm leading-snug font-medium text-fg-strong">
                  {s.position_advice}
                </div>
              </div>
            </div>
          </section>
        )}

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <div className="space-y-4 xl:col-span-7">
            <Panel title="次日竞价锚定观察池" meta="空间高标 + 容量主力核心">
              <div className="overflow-x-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th>标的 / 题材</th>
                      <th>梯队角色</th>
                      <th className="text-right">今日表现</th>
                      <th>次日竞价锚定纪律</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(data?.next_day_watch_pool || []).map((w) => (
                      <tr
                        key={w.symbol}
                        {...interactiveRowProps(() =>
                          navigate(`/technical/${encodeURIComponent(w.symbol)}`)
                        )}
                        className="group cursor-pointer"
                      >
                        <td className="whitespace-nowrap">
                          <div className="relative flex items-center gap-1.5">
                            <div>
                              <div className="flex items-center gap-1.5">
                                <span className="font-medium text-fg-strong">{w.name}</span>
                                <span className="num text-2xs text-faint">{w.symbol}</span>
                              </div>
                              <div className="text-2xs text-muted">{w.theme}</div>
                            </div>
                            <QuickSymActions symbol={w.symbol} overlay />
                          </div>
                        </td>
                        <td className="whitespace-nowrap">
                          <span className="tag text-accent">{w.role}</span>
                        </td>
                        <td
                          className={`num whitespace-nowrap text-right font-medium ${trendClass(
                            w.pct_chg
                          )}`}
                        >
                          {formatPrice(w.price)} ({formatPct(w.pct_chg)})
                        </td>
                        <td
                          className="max-w-[240px] py-1.5 text-xs leading-snug text-muted whitespace-normal break-words"
                          title={w.anchor_rule}
                        >
                          <div className="line-clamp-3">{w.anchor_rule}</div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>

            {/* OPT-25：上一交易日观察池在当日的实盘兑现追踪闭环 */}
            {data?.prev_watch_pool_realization &&
              data.prev_watch_pool_realization.items.length > 0 && (
                <Panel
                  title={`昨日观察池实盘兑现追踪 (${data.prev_watch_pool_realization.source_trade_date})`}
                  meta={`达标 ${data.prev_watch_pool_realization.matched_count}/${data.prev_watch_pool_realization.total_count} · 胜率 ${data.prev_watch_pool_realization.win_rate_pct.toFixed(0)}% · 均开 ${formatPct(data.prev_watch_pool_realization.avg_open_pct)} · 现均 ${formatPct(data.prev_watch_pool_realization.avg_current_pct)}`}
                >
                  <div className="overflow-x-auto">
                    <table className="dt">
                      <thead>
                        <tr>
                          <th>标的 / 角色</th>
                          <th className="text-right">今开%</th>
                          <th className="text-right">最高%</th>
                          <th className="text-right">现涨%</th>
                          <th>锚定核验</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.prev_watch_pool_realization.items.map((rw) => {
                          const tagColor =
                            rw.rule_matched === true
                              ? "var(--color-ok)"
                              : rw.rule_matched === false
                                ? "var(--color-danger)"
                                : "var(--color-muted)";
                          return (
                            <tr
                              key={rw.symbol}
                              {...interactiveRowProps(() =>
                                navigate(`/technical/${encodeURIComponent(rw.symbol)}`)
                              )}
                              className="cursor-pointer"
                            >
                              <td className="whitespace-nowrap">
                                <span className="font-medium text-fg-strong">{rw.name}</span>
                                <span className="num ml-1.5 text-2xs text-faint">{rw.symbol}</span>
                                <span className="ml-1.5 text-2xs text-muted">{rw.role}</span>
                              </td>
                              <td className={`num text-right ${trendClass(rw.open_pct)}`}>
                                {formatPct(rw.open_pct)}
                              </td>
                              <td className={`num text-right ${trendClass(rw.high_pct)}`}>
                                {formatPct(rw.high_pct)}
                              </td>
                              <td
                                className={`num text-right font-medium ${trendClass(
                                  rw.current_pct
                                )}`}
                              >
                                {formatPct(rw.current_pct)}
                              </td>
                              <td className="whitespace-nowrap">
                                <span
                                  className="tag text-2xs"
                                  style={{ borderColor: tagColor, color: tagColor }}
                                >
                                  {rw.verdict_tag}
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </Panel>
              )}

            <Panel
              title="个人复盘手记"
              meta={
                isDirty ? (
                  <span className="text-warn">有未保存修改 · 按 Ctrl+S 保存</span>
                ) : savedAt ? (
                  `已保存于 ${savedAt}`
                ) : (
                  <span className="inline-flex items-center gap-1">
                    支持 <Kbd>Ctrl+S</Kbd> 快捷保存
                  </span>
                )
              }
              actions={
                <Button
                  size="sm"
                  variant="primary"
                  loading={savingNote}
                  disabled={!canEdit}
                  onClick={() => void handleSaveNote()}
                >
                  {!savingNote && <Save className="h-3 w-3" />}
                  保存笔记
                </Button>
              }
              bodyClassName="p-3"
            >
              <textarea
                rows={5}
                aria-label="个人复盘手记"
                disabled={!canEdit || savingNote}
                value={canEdit ? note : ""}
                onChange={(e) => setNote(e.target.value)}
                placeholder="记录今日主线演变、情绪拐点判断、次日开仓条件与风控底线（按 Ctrl+S 随时保存）…"
                className="input"
              />
            </Panel>
          </div>

          {/* 右侧：AI 每日深度复盘生成 */}
          <Panel
            fill
            className="min-h-[420px] xl:col-span-5 xl:max-h-[520px]"
            title="AI 深度复盘综述"
            actions={
              <div className="flex items-center gap-2">
                <Select
                  aria-label="复盘模型档位"
                  controlSize="sm"
                  value={tier}
                  onChange={(e) => setTier(e.target.value as "default" | "fast" | "reasoning")}
                  className="w-auto"
                >
                  <option value="default">主力模型</option>
                  <option value="fast">快速模型</option>
                  <option value="reasoning">推理模型</option>
                </Select>
                {streaming ? (
                  <Button
                    size="sm"
                    onClick={stopAI}
                  >
                    <Square className="h-3 w-3 text-danger" />
                    停止
                  </Button>
                ) : (
                  <Button size="sm" variant="primary" disabled={!canEdit} onClick={() => void handleStartAI()}>
                    <Play className="h-3 w-3" />
                    生成复盘
                  </Button>
                )}
              </div>
            }
            bodyClassName="p-3.5 text-base leading-[1.7] text-fg"
          >
            {canEdit && aiText ? (
              <div>
                <MarkdownLite text={aiText} />
                {streaming && <span className="caret" />}
              </div>
            ) : (
              <div className="flex h-full min-h-[260px] items-center justify-center px-4 text-center text-sm text-faint">
                点击「生成复盘」，基于当日真实指数、量能、0–100 情绪周期、连板梯队与主线板块自动撰写复盘报告并落库保存。
              </div>
            )}
          </Panel>
        </div>

        {/* 底部：个人交易日志与错题本盈亏归因 */}
        <section className="panel">
          <div className="panel-head flex-wrap gap-2">
            <span className="panel-title">个人交易日志与错题本归因</span>
            <div className="num flex flex-wrap items-center gap-3 text-xs text-muted">
              <span>当日 {data?.journals.length ?? 0} 条</span>
              {data?.journal_attribution && data.journal_attribution.closed_trades > 0 && (
                <>
                  <span className="text-line-strong">·</span>
                  <span>
                    历史实盘归因 ({data.journal_attribution.closed_trades}笔)：总胜率{" "}
                    <strong className="text-accent">{data.journal_attribution.win_rate}%</strong> ·
                    均盈亏{" "}
                    <strong className={trendClass(data.journal_attribution.avg_pnl_pct)}>
                      {formatPct(data.journal_attribution.avg_pnl_pct)}
                    </strong>
                  </span>
                  {data.journal_attribution.by_tag.slice(0, 3).map((t) => (
                    <span key={t.tag} className="tag">
                      {t.tag}: {formatPct(t.cum_pnl_pct)} ({t.count}笔)
                    </span>
                  ))}
                </>
              )}
            </div>
          </div>

          <form
            onSubmit={(e) => void handleAddJournal(e)}
            className="grid grid-cols-1 gap-2.5 border-b border-line p-3.5 sm:grid-cols-2 lg:grid-cols-6"
          >
            <Input
              mono
              value={jSymbol}
              onChange={(e) => setJSymbol(e.target.value)}
              placeholder="代码，如 688981"
              aria-label="日志证券代码"
            />
            <Select
              aria-label="交易方向"
              value={jDirection}
              onChange={(e) => setJDirection(e.target.value as "buy" | "sell" | "observe")}
            >
              <option value="buy">买入开仓</option>
              <option value="sell">卖出平仓</option>
              <option value="observe">空仓观察</option>
            </Select>
            <Select
              aria-label="纪律或错题标签"
              value={jTag}
              onChange={(e) => setJTag(e.target.value)}
            >
              {MISTAKE_TAGS.map((t) => (
                <option key={t} value={t}>
                  标签：{t}
                </option>
              ))}
            </Select>
            <NumberInput
              step={0.5}
              value={jPnl}
              onChange={setJPnl}
              placeholder="盈亏%，如 4.5 或 -2.1"
              aria-label="盈亏百分比"
            />
            <Input
              value={jReflection}
              onChange={(e) => setJReflection(e.target.value)}
              placeholder="交易复盘反思 / 核心归因"
              aria-label="交易复盘反思"
              className="sm:col-span-2"
            />
            <div className="flex items-center justify-between gap-2 sm:col-span-2 lg:col-span-6">
              <Input
                value={jPlan}
                onChange={(e) => setJPlan(e.target.value)}
                placeholder="次日执行纪律（如：竞价不及预期无条件止损）"
                aria-label="次日执行纪律"
                className="flex-1"
              />
              <Button type="submit" variant="primary" disabled={!canEdit} className="shrink-0">
                <Plus className="h-3.5 w-3.5" />
                记入日志
              </Button>
            </div>
          </form>

          <div className="overflow-x-auto">
            <table className="dt">
              <thead>
                <tr>
                  <th>标的</th>
                  <th>方向</th>
                  <th>纪律 / 错题标签</th>
                  <th className="text-right">盈亏%</th>
                  <th>复盘反思</th>
                  <th>次日计划</th>
                  <th className="w-12 text-right">操作</th>
                </tr>
              </thead>
              <tbody>
                {(data?.journals || []).length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-6 text-center text-faint">
                      今日暂无交易日志记录
                    </td>
                  </tr>
                ) : (
                  (data?.journals || []).map((j) => (
                    <tr
                      key={j.id}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(j.symbol)}`)
                      )}
                      className="group cursor-pointer"
                    >
                      <td className="whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span className="font-medium text-fg-strong">{j.name}</span>
                          <span className="num text-xs text-faint">{j.symbol}</span>
                          <QuickSymActions symbol={j.symbol} />
                        </div>
                      </td>
                      <td className="whitespace-nowrap">
                        <span
                          className={
                            j.direction === "buy"
                              ? "up"
                              : j.direction === "sell"
                                ? "down"
                                : "text-muted"
                          }
                        >
                          {j.direction === "buy"
                            ? "买入"
                            : j.direction === "sell"
                              ? "卖出"
                              : "观察"}
                        </span>
                      </td>
                      <td className="whitespace-nowrap">
                        <span className="tag">{j.mistake_tag}</span>
                      </td>
                      <td className={`num text-right font-medium ${trendClass(j.pnl_pct)}`}>
                        {j.pnl_pct !== null && j.pnl_pct !== undefined
                          ? formatPct(j.pnl_pct)
                          : "—"}
                      </td>
                      <td className="text-fg">{j.reflection || "—"}</td>
                      <td className="text-muted">{j.next_plan || "—"}</td>
                      <td className="text-right" onClick={(e) => e.stopPropagation()}>
                        <ConfirmPopover
                          title={`删除 ${j.name} 的交易日志？`}
                          description="删除后该笔错题归因统计将同步重算。"
                          onConfirm={() => handleDeleteJournal(j.id)}
                        >
                          {(triggerProps) => (
                            <button
                              type="button"
                              {...triggerProps}
                              aria-label={`删除 ${j.name} 日志`}
                              className="p-1 text-faint hover:text-danger"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          )}
                        </ConfirmPopover>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* V4 模拟买卖流水账本、账户净值曲线 vs 沪深300 与 MAE/MFE 行为诊断 */}
        <PortfolioAnalyticsPanel />
      </DataState>
    </div>
  );
}
