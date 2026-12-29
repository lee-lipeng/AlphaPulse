/**
 * 每日自动化复盘工作台（DailyReviewPage, FR-12 · v2.0）：
 * - 全页统一响应 Ctrl+S / Cmd+S 保存手记；手记有未保存修改时切换路由触发 useBlocker 防丢失拦截；
 * - 交易错题本删除接入 ConfirmPopover 二次确认；
 * - 原生下拉全面升级为 Select 原语，反馈收敛至全局 Toast。
 */

import { AlertTriangle, Download, RefreshCw, Send } from "lucide-react";
import { ErrorBoundary } from "../components/ui/ErrorBoundary";
import { DecisionReplayPanel } from "../components/widgets/DecisionReplayPanel";
import { MarketDeepInsightCard } from "../components/widgets/MarketDeepInsightCard";
import { PostMarketReplayPanel } from "../components/widgets/PostMarketReplayPanel";
import { PreMarketBattlePlanPanel } from "../components/widgets/PreMarketBattlePlanPanel";
import { PlanComplianceCard } from "../components/widgets/PlanComplianceCard";
import { ReviewCalendarCard } from "../components/widgets/ReviewCalendarCard";
import { Button, DataState, PageHeader, Select, SkeletonMetrics } from "../components/ui/primitives";
import { api } from "../lib/api";
import { buildDailyReviewMarkdown, downloadTextFile, markdownToStandaloneHtml } from "../lib/exportDoc";
import { formatAmount, formatPct, trendClass } from "../lib/format";
import { toast } from "../stores/toast";
import { renderAuctionWatch } from "./DailyReviewPage.AuctionWatch";
import { useDailyReviewPageState } from "./DailyReviewPage.state";

export function DailyReviewPage() {
  const state = useDailyReviewPageState();
  const { queryClient, pendingDate, setPendingDate, availableDates, selectedDate,
    note, savingNote, capturingSnapshot, setCapturingSnapshot, pushing, aiText, reviewQuery,
    response, data, loadedDate, canEdit, changeDate, requestDate, blocker, handleSaveNote,
    handlePushCard, displayDate, childTradeDate, selectableDates, s, liq,
  } = state;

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

      {/* 四步盘后复盘快捷导航锚点条（全幅实体背景紧贴顶栏 tab 下缘，杜绝后方卡片与边角样式泄露） */}
      <nav
        aria-label="盘后复盘四步导航"
        style={{ top: "calc(var(--hub-sticky-top, -1rem) - 1px)" }}
        className="sticky z-[15] -mx-3 border-y border-line bg-panel px-3 py-2 text-xs shadow-[0_6px_16px_rgb(0_0_0/0.24)] sm:-mx-6 sm:px-6 2xl:-mx-7 2xl:px-7"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="h-3.5 w-1 rounded-full bg-accent" aria-hidden="true" />
            <span className="font-semibold text-fg-strong">超短复盘流水线</span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {[
              ["review-step-sentiment", "① 情绪定性与大盘"],
              ["review-step-plan", "② 明日作战计划单"],
              ["review-step-replay", "③ 梯队与分时联动"],
              ["review-step-journal", "④ 错题日志与交割"],
            ].map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={(e) => {
                  const el = document.getElementById(id);
                  if (!el) return;
                  const scroller = document.querySelector("main");
                  const navEl = e.currentTarget.closest("nav");
                  const tabbarEl = document.querySelector(".hub-tabbar");
                  const stickyOffset =
                    (tabbarEl?.getBoundingClientRect().height ?? 0) +
                    (navEl?.getBoundingClientRect().height ?? 40) +
                    12;
                  if (scroller && scroller.scrollHeight > scroller.clientHeight + 20) {
                    const targetTop =
                      el.getBoundingClientRect().top -
                      scroller.getBoundingClientRect().top +
                      scroller.scrollTop -
                      stickyOffset;
                    scroller.scrollTo({ top: Math.max(0, targetTop), behavior: "smooth" });
                  } else {
                    el.scrollIntoView({ behavior: "smooth", block: "start" });
                  }
                }}
                className="rounded-full border border-line bg-canvas px-2.5 py-1 text-2xs font-medium text-muted transition-colors hover:border-accent/60 hover:bg-accent-soft/50 hover:text-fg-strong"
              >
                {label}
              </button>
            ))}
          </div>
        </div>
      </nav>

      {/* 历史日期无归档时给出优雅回退提示而非阻断整页 */}
      {reviewQuery.isError && selectedDate && (
        <div className="panel flex flex-wrap items-center justify-between gap-2 border-l-2 border-l-[var(--color-warn)] px-3.5 py-2.5 text-xs">
          <span className="text-warn">
            {selectedDate} 暂无本地完整复盘归档（可能为非交易日或当日未运行同步）。
          </span>
          <Button
            size="sm"
            variant="primary"
            onClick={() => changeDate(availableDates[0] || "")}
          >
            返回最近已归档交易日
          </Button>
        </div>
      )}

      {/* 盘中或 15:08 自动归档前空窗提示：避免当日归档数据未落库时误以为系统空白 */}
      {data && !data.is_historical_replay && (data.next_day_watch_pool?.length ?? 0) === 0 && (
        <div className="panel flex flex-wrap items-center justify-between gap-2 border-l-2 border-l-accent px-3.5 py-2 text-xs">
          <span className="text-muted">
            当日完整盘后归档（含核心观察股剧本、龙虎榜画像与压异动红线）将于交易日{" "}
            <strong className="num text-fg-strong">15:08</strong> 自动落库；也可立即手动抓取当日临时快照。
          </span>
          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              size="sm"
              variant="primary"
              loading={capturingSnapshot}
              onClick={async () => {
                setCapturingSnapshot(true);
                try {
                  const res = await api.captureDailyReviewSnapshot();
                  await Promise.all([
                    queryClient.invalidateQueries({ queryKey: ["daily-review"] }),
                    queryClient.invalidateQueries({ queryKey: ["post-market-replay"] }),
                  ]);
                  toast.ok(
                    `当日临时复盘快照已生成（观察池 ${res.watch_pool_count} 只 · 归档分时 ${res.archived_focus_symbols} 只）`
                  );
                } catch (err) {
                  toast.error((err as Error).message || "生成当日临时快照失败");
                } finally {
                  setCapturingSnapshot(false);
                }
              }}
            >
              立即生成当日临时复盘快照
            </Button>
            {availableDates.length > 1 && (
              <Button size="sm" onClick={() => requestDate(availableDates[1])}>
                查看上一交易日 ({availableDates[1]})
              </Button>
            )}
          </div>
        </div>
      )}

      {/* v4.0 月度交易盈亏日历热力图与纪律体检：点击任意日期即可时空穿梭 */}
      <div id="review-step-sentiment" className="scroll-mt-24">
        <ErrorBoundary resetKey="review-calendar">
          <ReviewCalendarCard
            selectedDate={displayDate}
            onSelectDate={requestDate}
          />
        </ErrorBoundary>
      </div>

      {/* v5.0 跨日大盘走势、情绪周期背离与明日双情境推演剧本（首屏与主复盘并行启动，消除串行瀑布） */}
      <ErrorBoundary resetKey={`deep-insight-${childTradeDate || "latest"}`}>
        <MarketDeepInsightCard
          tradeDate={childTradeDate}
          enabled={true}
        />
      </ErrorBoundary>

      {/* OPT-25：盘前作战图一屏聚合面板（含可交互作战计划表 BattlePlanSheet） + 知行合一复盘闭环卡 */}
      <div id="review-step-plan" className="scroll-mt-24 space-y-4">
        <PreMarketBattlePlanPanel tradeDate={childTradeDate} disableAutoRefresh={true} />
        {displayDate && (
          <ErrorBoundary resetKey={`plan-compliance-${displayDate}`}>
            <PlanComplianceCard tradeDate={displayDate} journals={data?.journals || []} />
          </ErrorBoundary>
        )}
      </div>

      {/* 盘后分时联动复盘（首屏并行拉取默认交易日，历史切换时按 userPickedDate 精准拉取） */}
      <div id="review-step-replay" className="scroll-mt-24">
        <ErrorBoundary resetKey={`post-replay-${childTradeDate || "latest"}`}>
          <PostMarketReplayPanel tradeDate={childTradeDate} enabled={true} />
        </ErrorBoundary>
      </div>

      {/* v4.1 系统推荐买卖点走势复盘与深度错因归因（衔接反滞后进化时机门控） */}
      <div id="review-step-decisions">
        <ErrorBoundary resetKey={`decision-replay-${childTradeDate || "latest"}`}>
          <DecisionReplayPanel tradeDate={childTradeDate} />
        </ErrorBoundary>
      </div>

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
        )}{renderAuctionWatch(state)}</DataState>
    </div>
  );
}
