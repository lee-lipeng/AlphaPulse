/**
 * 短线连板天梯与市场情绪周期工作台（SentimentLadderPage, FR-04 & FR-05 · v2.0）：
 * - 盘中 30 秒自适应轮询，接入统一图表主题 useEChart，组件内部零硬编码色值；
 * - 交易所监管红线切换为系统语义色（danger / warn）；
 * - 四池榜单与龙虎榜全面支持键盘焦点导航与列头排序记忆。
 */

import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronUp, Radar } from "lucide-react";
import { useLinkageDrawer } from "../stores/linkageDrawer";
import { ErrorBoundary } from "../components/ui/ErrorBoundary";
import { MarketDeepInsightCard } from "../components/widgets/MarketDeepInsightCard";
import {
  AutoRefreshControl,
  DataState,
  MicroBar,
  PageHeader,
  Panel,
  QuickSymActions,
  Segmented,
  SkeletonMetrics,
  SortableTh,
  interactiveRowProps,
  useTableSort,
} from "../components/ui/primitives";
import { useEChart } from "../hooks/useEChart";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../lib/chartTheme";
import {
  formatAmount,
  formatPct,
  formatPrice,
  formatSessionLabel,
  trendClass,
} from "../lib/format";
import type { SentimentHistoryPoint, SentimentLadderResponse } from "../types/market";

type LimitUpRow = SentimentLadderResponse["pools"]["limit_up"][number];
type BrokenRow = SentimentLadderResponse["pools"]["broken"][number];
type PrevLimitUpRow = SentimentLadderResponse["pools"]["prev_limit_up"][number];
type LimitDownRow = SentimentLadderResponse["pools"]["limit_down"][number];

type PoolTab = "limit_up" | "broken" | "prev_limit_up" | "limit_down";
const LADDER_FOLD_LIMIT = 12;

function SentimentHistoryChart({ history }: { history: SentimentHistoryPoint[] }) {
  const domRef = useEChart(
    (t) => {
      if (history.length === 0) return null;
      const p = getDynamicChartPalette(t);
      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip({
          formatter: (params: unknown) => {
            const list = params as Array<{ dataIndex: number }>;
            if (!list?.length) return "";
            const pt = history[list[0].dataIndex];
            if (!pt) return "";
            const sign = pt.index_pct_chg > 0 ? "+" : "";
            return `${pt.trade_date} [${pt.stage}]<br/>情绪温度: <b>${pt.score}</b> 分<br/>涨停/跌停: ${pt.limit_up_count} / ${pt.limit_down_count}<br/>上证涨跌: ${sign}${pt.index_pct_chg.toFixed(2)}%`;
          },
        }),
        legend: {
          top: 0,
          left: 4,
          textStyle: { color: t.muted, fontSize: 11 },
          itemWidth: 14,
          itemHeight: 8,
        },
        grid: { left: 36, right: 44, top: 30, bottom: 26 },
        xAxis: {
          type: "category",
          data: history.map((h) => h.trade_date.slice(5)),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.muted, fontSize: 10 },
        },
        yAxis: [
          {
            type: "value",
            min: 0,
            max: 105,
            axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
            splitLine: { lineStyle: { color: p.gridLine } },
          },
          {
            type: "value",
            axisLabel: {
              color: t.faint,
              fontSize: 10,
              fontFamily: t.fontMono,
              formatter: "{value}%",
            },
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: "情绪得分",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.25,
            symbol: "circle",
            symbolSize: 5,
            lineStyle: { color: t.accent, width: 2 },
            itemStyle: { color: t.accent },
            areaStyle: { color: p.accentArea },
            markLine: {
              silent: true,
              symbol: "none",
              label: {
                show: true,
                position: "insideStartTop",
                distance: 4,
                color: t.faint,
                fontSize: 10,
                backgroundColor: t.panel,
                padding: [1, 4],
                borderRadius: 2,
                formatter: (pt: { value: number }) => (pt.value >= 70 ? "过热 78" : "冰点 28"),
              },
              lineStyle: { type: "dashed", color: t.lineStrong },
              data: [{ yAxis: 78 }, { yAxis: 28 }],
            },
            data: history.map((h) => h.score),
          },
          {
            name: "上证涨跌",
            type: "bar",
            yAxisIndex: 1,
            barMaxWidth: 12,
            data: history.map((h) => ({
              value: h.index_pct_chg,
              itemStyle: {
                color: h.index_pct_chg >= 0 ? p.upBarSoft : p.downBarSoft,
              },
            })),
          },
        ],
      };
    },
    [history]
  );

  return <div ref={domRef} className="h-[260px] w-full" />;
}

export function SentimentLadderPage() {
  const navigate = useNavigate();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);
  const [searchParams] = useSearchParams();
  const initialTheme = searchParams.get("theme") || "";
  const [poolTab, setPoolTab] = useState<PoolTab>("limit_up");
  const [expandedLevels, setExpandedLevels] = useState<Record<number, boolean>>({});
  const [poolSearch, setPoolSearch] = useState(initialTheme);
  const [onlyMultiBoard, setOnlyMultiBoard] = useState(false);
  const [poolPage, setPoolPage] = useState(1);
  const POOL_PAGE_SIZE = 50;

  useEffect(() => {
    const t = searchParams.get("theme");
    if (t) {
      setPoolSearch(t);
      setPoolTab("limit_up");
      setPoolPage(1);
    }
  }, [searchParams]);

  const policy = useRefreshPolicy("sentiment");
  const ladderQuery = useQuery({
    queryKey: ["sentiment-ladder"],
    queryFn: ({ signal }) => api.getSentimentLadder({ signal }),
    refetchInterval: policy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const lhbSeatsQuery = useQuery({
    queryKey: ["lhb-seat-profiles"],
    queryFn: ({ signal }) => api.getLhbSeatProfiles(undefined, { signal }),
    staleTime: 180_000,
    placeholderData: keepPreviousData,
  });

  const lhbProfileMap = useMemo(() => {
    const m = new Map<string, (typeof lhbSeatsQuery.data extends { profiles: infer P } | undefined ? P : never)[number]>();
    for (const p of lhbSeatsQuery.data?.profiles || []) {
      m.set(p.symbol, p);
    }
    return m;
  }, [lhbSeatsQuery.data]);

  const data = ladderQuery.data;

  const toggleLevelExpand = (level: number) => {
    setExpandedLevels((prev) => ({ ...prev, [level]: !prev[level] }));
  };

  const limitUpSort = useTableSort<
    LimitUpRow,
    "boards" | "first_seal" | "seal_amount" | "turnover" | "amount"
  >(
    data?.pools.limit_up || [],
    useMemo(
      () => ({
        boards: (r) => r.continuous_boards,
        first_seal: (r) => r.first_seal_time,
        seal_amount: (r) => r.seal_amount,
        turnover: (r) => r.turnover_rate,
        amount: (r) => r.amount,
      }),
      []
    ),
    null,
    "desc",
    "sentiment-limit-up"
  );

  const brokenSort = useTableSort<
    BrokenRow,
    "price" | "pct_chg" | "high_pct" | "pullback" | "amount"
  >(
    data?.pools.broken || [],
    useMemo(
      () => ({
        price: (r) => r.price,
        pct_chg: (r) => r.pct_chg,
        high_pct: (r) => r.high_pct,
        pullback: (r) => r.pullback_pct,
        amount: (r) => r.amount,
      }),
      []
    ),
    null,
    "desc",
    "sentiment-broken"
  );

  const prevLuSort = useTableSort<
    PrevLimitUpRow,
    "open_prem" | "current_pct" | "price" | "amount"
  >(
    data?.pools.prev_limit_up || [],
    useMemo(
      () => ({
        open_prem: (r) => r.open_premium_pct,
        current_pct: (r) => r.current_pct,
        price: (r) => r.price,
        amount: (r) => r.amount,
      }),
      []
    ),
    null,
    "desc",
    "sentiment-prev-lu"
  );

  const limitDownSort = useTableSort<
    LimitDownRow,
    "price" | "pct_chg" | "pullback" | "amount"
  >(
    data?.pools.limit_down || [],
    useMemo(
      () => ({
        price: (r) => r.price,
        pct_chg: (r) => r.pct_chg,
        pullback: (r) => r.pullback_pct,
        amount: (r) => r.amount,
      }),
      []
    ),
    null,
    "desc",
    "sentiment-limit-down"
  );

  const maxSealAmount = useMemo(
    () => Math.max(1, ...(data?.pools.limit_up || []).map((r) => r.seal_amount || 0)),
    [data?.pools.limit_up]
  );

  const s = data?.sentiment;

  return (
    <div className="space-y-4">
      <PageHeader
        title="涨停连板与市场情绪"
        meta={
          data
            ? `${data.trade_date ? `交易日：${data.trade_date} · ` : ""}时段：${formatSessionLabel(data.session)} · 数据源：${data.source} · 0–100 多因子情绪状态机`
            : "短线连板晋级生态与市场情绪周期坐标"
        }
      >
        <AutoRefreshControl
          page="sentiment"
          session={data?.session}
          updatedAt={ladderQuery.dataUpdatedAt}
          isFetching={ladderQuery.isFetching}
          onRefresh={() => void ladderQuery.refetch()}
        />
      </PageHeader>

      <DataState
        loading={ladderQuery.isLoading && !data}
        error={!data ? ladderQuery.error : null}
        onRetry={() => void ladderQuery.refetch()}
        skeleton={<SkeletonMetrics cols={7} />}
      >
        {s && (
          <section className="panel-hero overflow-hidden">
            <div className="grid grid-cols-2 gap-px bg-line @[620px]/main:grid-cols-4 @[1060px]/main:grid-cols-8">
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">情绪温度 (0-100)</div>
                <div
                  className={`num mt-1 text-lg font-semibold ${
                    s.score >= 55 ? "up" : s.score < 35 ? "down" : "text-accent"
                  }`}
                >
                  {s.score.toFixed(1)}
                </div>
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">当前情绪阶段</div>
                <div className="mt-1 text-md font-semibold text-fg-strong">{s.stage}</div>
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">涨停 / 跌停家数</div>
                <div className="num mt-1 text-md font-semibold">
                  <span className="up">{s.limit_up_count}</span>
                  <span className="mx-1 text-faint">/</span>
                  <span className="down">{s.limit_down_count}</span>
                </div>
                {s.limit_down_seal_amount_yi != null && s.limit_down_seal_amount_yi > 0 && (
                  <div className="num mt-0.5 text-2xs text-warn">
                    跌停封单 {s.limit_down_seal_amount_yi.toFixed(1)}亿
                  </div>
                )}
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">最高连板空间</div>
                <div className="num mt-1 text-md font-semibold text-accent">
                  {s.max_continuous_board} 板
                </div>
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">昨日涨停溢价</div>
                <div className={`num mt-1 text-md font-semibold ${trendClass(s.prev_zt_premium)}`}>
                  {formatPct(s.prev_zt_premium)}
                </div>
                {(s.prev_multi_board_premium != null || s.prev_first_board_premium != null) && (
                  <div className="num mt-0.5 text-2xs text-faint">
                    连{s.prev_multi_board_premium != null ? formatPct(s.prev_multi_board_premium) : "—"} / 首
                    {s.prev_first_board_premium != null ? formatPct(s.prev_first_board_premium) : "—"}
                  </div>
                )}
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">连板晋级率</div>
                <div className="num mt-1 text-md font-semibold text-fg-strong">
                  {s.promotion_rate.toFixed(1)}%
                </div>
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">炸板率 / 赚钱广度</div>
                <div className="num mt-1 text-md font-semibold text-fg">
                  {s.broken_board_rate.toFixed(1)}% · {s.up_ratio.toFixed(0)}%红
                </div>
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">日内大面 (≥10%回撤)</div>
                <div
                  className={`num mt-1 text-md font-semibold ${
                    (s.big_drawdown_count ?? 0) >= 15
                      ? "text-danger"
                      : (s.big_drawdown_count ?? 0) > 5
                        ? "text-warn"
                        : "text-fg-strong"
                  }`}
                >
                  {s.big_drawdown_count ?? 0} 家
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-canvas px-3.5 py-2 text-sm">
              <div className="flex flex-wrap items-center gap-3">
                <span className="text-muted">
                  仓位纪律：<strong className="text-fg-strong">{s.position_advice}</strong>
                </span>
                <span className="text-line-strong">·</span>
                <span className="text-muted">{s.strategy_hint}</span>
                {s.big_drawdown_count != null && s.big_drawdown_count > 0 && (
                  <>
                    <span className="text-line-strong">·</span>
                    <span
                      className={`num font-medium ${
                        s.big_drawdown_count > 5 ? "text-danger" : "text-warn"
                      }`}
                    >
                      亏钱效应大面：{s.big_drawdown_count} 家
                    </span>
                  </>
                )}
              </div>
              {s.has_ladder_gap && (
                <span className="tag border-accent text-accent">
                  梯队断层：{s.gap_levels.join("、")}板缺失
                </span>
              )}
            </div>

            {data?.regulatory_watch && data.regulatory_watch.length > 0 && (
              <div className="flex flex-wrap items-center gap-2 border-t border-line px-3.5 py-2 text-xs">
                <span className="font-medium text-warn">严重异动监管红线监测：</span>
                {data.regulatory_watch.slice(0, 6).map((rw) => (
                  <button
                    key={rw.symbol}
                    type="button"
                    onClick={() => navigate(`/technical/${encodeURIComponent(rw.symbol)}`)}
                    className="inline-flex items-center gap-1.5 rounded-[2px] border border-line-strong bg-canvas px-2 py-0.5 transition-colors hover:border-accent"
                    title={`对标指数 ${rw.benchmark} · 30日偏离 ${rw.dev_30d_pct.toFixed(
                      1
                    )}% · 10日触发临界价 ${rw.trigger_price_10d.toFixed(2)}`}
                  >
                    <span className="font-medium text-fg-strong">
                      {rw.name}({rw.continuous_boards}板)
                    </span>
                    <span className="num text-muted">10日偏离 {rw.dev_10d_pct.toFixed(1)}%</span>
                    <span
                      className={`num font-medium ${
                        rw.severity === "red"
                          ? "text-danger"
                          : rw.severity === "yellow"
                            ? "text-warn"
                            : "text-faint"
                      }`}
                    >
                      [{rw.alert_label}·临界{rw.trigger_price_10d.toFixed(2)}]
                    </span>
                  </button>
                ))}
              </div>
            )}
          </section>
        )}

        {/* v5.0 跨日大盘与连板情绪周期深度研判（自动识别指数情绪背离、连板断层与5日真主线） */}
        <ErrorBoundary resetKey="sentiment-deep-insight">
          <MarketDeepInsightCard hideChart />
        </ErrorBoundary>

        {/* ADVICE-03：主线题材生命周期五阶段时钟与高低切导航 */}
        {data?.theme_lifecycles && data.theme_lifecycles.length > 0 && (
          <section className="panel overflow-hidden">
            <div className="panel-head py-1.5">
              <span className="panel-title">主线题材生命周期五阶段时钟</span>
              <span className="panel-meta">
                ①启动试错 → ②发酵主升 → ③高潮拥挤 → ④强分歧检验 → ⑤退潮出清
              </span>
            </div>
            <div className="grid grid-cols-1 gap-px bg-line @[620px]/main:grid-cols-2 @[1020px]/main:grid-cols-4">
              {data.theme_lifecycles.slice(0, 8).map((tl) => {
                const badgeCls =
                  tl.lifecycle_tone === "danger"
                    ? "border-[var(--color-danger)] text-danger"
                    : tl.lifecycle_tone === "warn"
                      ? "border-[var(--color-warn)] text-warn"
                      : tl.lifecycle_tone === "up"
                        ? "border-[var(--color-up)] up"
                        : "border-accent text-accent";
                return (
                  <div key={tl.theme} className="flex flex-col justify-between bg-panel px-3 py-2.5">
                    <div>
                      <div className="flex items-center justify-between gap-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            setPoolSearch(tl.theme);
                            setPoolTab("limit_up");
                            setPoolPage(1);
                          }}
                          className="truncate text-sm font-semibold text-fg-strong hover:text-accent"
                          title={`点击筛选「${tl.theme}」涨停池`}
                        >
                          {tl.theme}
                        </button>
                        <span className={`tag shrink-0 text-2xs font-medium ${badgeCls}`}>
                          {tl.lifecycle_stage}
                        </span>
                      </div>
                      <div className="num mt-1 flex flex-wrap items-center gap-2 text-2xs text-muted">
                        <span>涨停 {tl.limit_up_count}</span>
                        <span>最高 {tl.max_board}板</span>
                        {tl.broken_count > 0 && (
                          <span className="text-warn">炸 {tl.broken_count}</span>
                        )}
                        <button
                          type="button"
                          onClick={() => navigate(`/technical/${encodeURIComponent(tl.leader_symbol)}`)}
                          className="text-accent hover:underline"
                        >
                          龙:{tl.leader_name}
                        </button>
                      </div>
                    </div>
                    <div className="mt-1.5 text-2xs leading-snug text-faint">
                      {tl.lifecycle_action}
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        )}

        {/* 上半区：可视化连板天梯 + 历史情绪周期走势 */}
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <Panel
            className="xl:col-span-7"
            title="连板天梯"
            meta="按连板高度与封单强度分层（首板超12家默认折叠前排）"
          >
            <div className="divide-y divide-line">
              {(data?.ladder || []).map((group) => {
                const isExpanded = Boolean(expandedLevels[group.board_level]);
                const orderedStocks = [...group.stocks].sort(
                  (a, b) => (b.seal_amount || 0) - (a.seal_amount || 0)
                );
                const needsFold = orderedStocks.length > LADDER_FOLD_LIMIT;
                const visibleStocks =
                  needsFold && !isExpanded
                    ? orderedStocks.slice(0, LADDER_FOLD_LIMIT)
                    : orderedStocks;

                return (
                  <div key={group.board_level} className="flex items-start gap-3 px-3.5 py-2.5">
                    <div className="w-24 shrink-0 pt-0.5">
                      <div className="num text-base font-semibold text-fg-strong">
                        {group.label}
                      </div>
                      <div className="num mt-0.5 text-xs text-faint">
                        {group.count} 家 · 晋级 {group.promotion_rate}%
                      </div>
                    </div>
                    <div className="flex flex-1 flex-wrap items-center gap-2">
                      {visibleStocks.length === 0 ? (
                        <span className="py-1 text-xs text-faint">— 该层级断层 —</span>
                      ) : (
                        visibleStocks.map((st) => (
                          <button
                            key={st.symbol}
                            type="button"
                            onClick={() => navigate(`/technical/${encodeURIComponent(st.symbol)}`)}
                            className="rounded-[3px] border border-line-strong bg-canvas px-2.5 py-1.5 text-left transition-colors hover:border-line-hover hover:bg-raised"
                          >
                            <div className="flex items-center gap-1.5">
                              <span className="text-sm font-medium text-fg-strong">{st.name}</span>
                              <span className="tag text-2xs">{st.theme}</span>
                              {st.board_type && (
                                <span
                                  className={`tag text-2xs ${
                                    st.board_type === "一字板" || st.board_type === "秒板"
                                      ? "border-accent text-accent"
                                      : st.board_type.startsWith("烂板")
                                        ? "border-[var(--color-warn)] text-warn"
                                        : "text-muted"
                                  }`}
                                >
                                  {st.board_type}
                                </span>
                              )}
                            </div>
                            <div className="num mt-1 flex items-center gap-2 text-2xs text-faint">
                              <span className="up">{formatPct(st.pct_chg)}</span>
                              <span>封 {formatAmount(st.seal_amount)}</span>
                              <span>换 {st.turnover_rate.toFixed(1)}%</span>
                              <span>{st.first_seal_time.slice(0, 5)}</span>
                            </div>
                          </button>
                        ))
                      )}

                      {needsFold && (
                        <button
                          type="button"
                          onClick={() => toggleLevelExpand(group.board_level)}
                          className="btn btn-sm border-dashed text-accent"
                        >
                          {isExpanded ? (
                            <>
                              <ChevronUp className="h-3 w-3" />
                              收起至前排 {LADDER_FOLD_LIMIT} 家
                            </>
                          ) : (
                            <>
                              <ChevronDown className="h-3 w-3" />
                              展开全部 {orderedStocks.length} 家 (+
                              {orderedStocks.length - LADDER_FOLD_LIMIT})
                            </>
                          )}
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </Panel>

          <Panel
            className="xl:col-span-5"
            title="情绪周期演进"
            meta="情绪分(左轴) vs 上证涨跌%(右轴)"
            bodyClassName="p-3"
          >
            <SentimentHistoryChart history={data?.history || []} />
          </Panel>
        </div>

        {/* 下半区：涨跌停四池切换表 + 龙虎榜真实披露明细 */}
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <Panel
            fill
            className="min-h-[380px] xl:col-span-7 xl:max-h-[460px]"
            title="短线生态四池"
            actions={
              <Segmented<PoolTab>
                size="sm"
                ariaLabel="短线股票池切换"
                value={poolTab}
                onChange={(next) => {
                  setPoolTab(next);
                  setPoolPage(1);
                }}
                options={[
                  { value: "limit_up", label: `涨停池 (${data?.pools.limit_up.length ?? 0})` },
                  { value: "broken", label: `炸板池 (${data?.pools.broken.length ?? 0})` },
                  {
                    value: "prev_limit_up",
                    label: `昨日涨停 (${data?.pools.prev_limit_up.length ?? 0})`,
                  },
                  {
                    value: "limit_down",
                    label: `跌停与回撤 (${data?.pools.limit_down.length ?? 0})`,
                  },
                ]}
              />
            }
          >
            {poolTab === "limit_up" && (() => {
              const kw = poolSearch.trim().toLowerCase();
              const filteredLu = limitUpSort.sortedRows.filter((r) => {
                if (onlyMultiBoard && r.continuous_boards < 2) return false;
                if (
                  kw &&
                  !r.name.toLowerCase().includes(kw) &&
                  !r.symbol.toLowerCase().includes(kw) &&
                  !r.theme.toLowerCase().includes(kw)
                ) {
                  return false;
                }
                return true;
              });
              const totalPages = Math.max(1, Math.ceil(filteredLu.length / POOL_PAGE_SIZE));
              const safePage = Math.min(poolPage, totalPages);
              const pagedLu = filteredLu.slice(
                (safePage - 1) * POOL_PAGE_SIZE,
                safePage * POOL_PAGE_SIZE
              );
              return (
                <>
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas/50 px-3 py-1.5 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        type="text"
                        value={poolSearch}
                        onChange={(e) => {
                          setPoolSearch(e.target.value);
                          setPoolPage(1);
                        }}
                        placeholder="筛代码 / 简称 / 题材…"
                        className="input input-sm w-44"
                        aria-label="筛选涨停池标的"
                      />
                      <label className="inline-flex cursor-pointer items-center gap-1 text-muted hover:text-fg-strong">
                        <input
                          type="checkbox"
                          checked={onlyMultiBoard}
                          onChange={(e) => {
                            setOnlyMultiBoard(e.target.checked);
                            setPoolPage(1);
                          }}
                          className="h-3 w-3 accent-accent"
                        />
                        仅看连板 (≥2板)
                      </label>
                    </div>
                    <div className="num flex items-center gap-2 text-2xs text-faint">
                      <span>
                        共 {filteredLu.length} 家 · 第 {safePage}/{totalPages} 页
                      </span>
                      {totalPages > 1 && (
                        <>
                          <button
                            type="button"
                            disabled={safePage <= 1}
                            onClick={() => setPoolPage((p) => Math.max(1, p - 1))}
                            className="btn btn-sm"
                          >
                            上一页
                          </button>
                          <button
                            type="button"
                            disabled={safePage >= totalPages}
                            onClick={() => setPoolPage((p) => Math.min(totalPages, p + 1))}
                            className="btn btn-sm"
                          >
                            下一页
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="overflow-x-auto">
                  <table className="dt">
                    <thead>
                      <tr>
                        <th>标的</th>
                        <th>题材</th>
                        <SortableTh
                          label="连板"
                          field="boards"
                          activeKey={limitUpSort.sortKey}
                          direction={limitUpSort.sortDir}
                          onToggle={limitUpSort.toggleSort}
                        />
                        <SortableTh
                          label="首封"
                          field="first_seal"
                          activeKey={limitUpSort.sortKey}
                          direction={limitUpSort.sortDir}
                          onToggle={limitUpSort.toggleSort}
                        />
                        <SortableTh
                          label="封单额"
                          field="seal_amount"
                          activeKey={limitUpSort.sortKey}
                          direction={limitUpSort.sortDir}
                          onToggle={limitUpSort.toggleSort}
                        />
                        <SortableTh
                          label="换手"
                          field="turnover"
                          activeKey={limitUpSort.sortKey}
                          direction={limitUpSort.sortDir}
                          onToggle={limitUpSort.toggleSort}
                        />
                        <SortableTh
                          label="成交额"
                          field="amount"
                          activeKey={limitUpSort.sortKey}
                          direction={limitUpSort.sortDir}
                          onToggle={limitUpSort.toggleSort}
                        />
                      </tr>
                    </thead>
                    <tbody>
                      {pagedLu.map((r) => (
                        <tr
                          key={r.symbol}
                          {...interactiveRowProps(() =>
                            navigate(`/technical/${encodeURIComponent(r.symbol)}`)
                          )}
                          className="group cursor-pointer"
                        >
                          <td className="whitespace-nowrap">
                            <div className="relative flex items-center gap-1.5">
                              <span className="font-medium text-fg-strong">{r.name}</span>
                              <span className="num text-xs text-faint">{r.symbol}</span>
                              <QuickSymActions symbol={r.symbol} overlay />
                            </div>
                          </td>
                          <td className="max-w-[100px] truncate text-muted" title={r.theme}>
                            {r.theme}
                          </td>
                          <td className="num whitespace-nowrap text-right font-semibold text-accent">
                            {r.continuous_boards}板
                          </td>
                          <td className="num whitespace-nowrap text-right text-muted">
                            {r.first_seal_time.slice(0, 8)}
                          </td>
                          <td className="num whitespace-nowrap text-right up">
                            <MicroBar value={r.seal_amount} max={maxSealAmount} tone="up">
                              {formatAmount(r.seal_amount)}
                            </MicroBar>
                          </td>
                          <td className="num whitespace-nowrap text-right text-muted">
                            {r.turnover_rate.toFixed(2)}%
                          </td>
                          <td className="num whitespace-nowrap text-right text-fg">
                            {formatAmount(r.amount)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  </div>
                </>
              );
            })()}

            {poolTab === "broken" && (
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的</th>
                    <th>题材</th>
                    <SortableTh
                      label="现价"
                      field="price"
                      activeKey={brokenSort.sortKey}
                      direction={brokenSort.sortDir}
                      onToggle={brokenSort.toggleSort}
                    />
                    <SortableTh
                      label="现涨幅"
                      field="pct_chg"
                      activeKey={brokenSort.sortKey}
                      direction={brokenSort.sortDir}
                      onToggle={brokenSort.toggleSort}
                    />
                    <SortableTh
                      label="日内最高"
                      field="high_pct"
                      activeKey={brokenSort.sortKey}
                      direction={brokenSort.sortDir}
                      onToggle={brokenSort.toggleSort}
                    />
                    <SortableTh
                      label="回撤幅度"
                      field="pullback"
                      activeKey={brokenSort.sortKey}
                      direction={brokenSort.sortDir}
                      onToggle={brokenSort.toggleSort}
                    />
                    <SortableTh
                      label="成交额"
                      field="amount"
                      activeKey={brokenSort.sortKey}
                      direction={brokenSort.sortDir}
                      onToggle={brokenSort.toggleSort}
                    />
                  </tr>
                </thead>
                <tbody>
                  {brokenSort.sortedRows.map((r) => (
                    <tr
                      key={r.symbol}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(r.symbol)}`)
                      )}
                      className="group cursor-pointer"
                    >
                      <td className="whitespace-nowrap">
                        <div className="relative flex items-center gap-1.5">
                          <span className="font-medium text-fg-strong">{r.name}</span>
                          <span className="num text-xs text-faint">{r.symbol}</span>
                          <QuickSymActions symbol={r.symbol} overlay />
                        </div>
                      </td>
                      <td className="max-w-[88px] truncate text-muted" title={r.theme}>
                        {r.theme}
                      </td>
                      <td className="num whitespace-nowrap text-right text-fg">
                        {formatPrice(r.price)}
                      </td>
                      <td className={`num whitespace-nowrap text-right ${trendClass(r.pct_chg)}`}>
                        {formatPct(r.pct_chg)}
                      </td>
                      <td className="num whitespace-nowrap text-right up">
                        {formatPct(r.high_pct)}
                      </td>
                      <td className="num whitespace-nowrap text-right down">
                        -{r.pullback_pct.toFixed(2)}%
                      </td>
                      <td className="num whitespace-nowrap text-right text-muted">
                        {formatAmount(r.amount)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}

            {poolTab === "prev_limit_up" && (
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的</th>
                    <th>题材</th>
                    <SortableTh
                      label="竞价开盘溢价"
                      field="open_prem"
                      activeKey={prevLuSort.sortKey}
                      direction={prevLuSort.sortDir}
                      onToggle={prevLuSort.toggleSort}
                    />
                    <SortableTh
                      label="当前涨跌幅"
                      field="current_pct"
                      activeKey={prevLuSort.sortKey}
                      direction={prevLuSort.sortDir}
                      onToggle={prevLuSort.toggleSort}
                    />
                    <SortableTh
                      label="最新价"
                      field="price"
                      activeKey={prevLuSort.sortKey}
                      direction={prevLuSort.sortDir}
                      onToggle={prevLuSort.toggleSort}
                    />
                    <SortableTh
                      label="成交额"
                      field="amount"
                      activeKey={prevLuSort.sortKey}
                      direction={prevLuSort.sortDir}
                      onToggle={prevLuSort.toggleSort}
                    />
                  </tr>
                </thead>
                <tbody>
                  {prevLuSort.sortedRows.map((r) => (
                    <tr
                      key={r.symbol}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(r.symbol)}`)
                      )}
                      className="group cursor-pointer"
                    >
                      <td className="whitespace-nowrap">
                        <div className="relative flex items-center gap-1.5">
                          <span className="font-medium text-fg-strong">{r.name}</span>
                          <span className="num text-xs text-faint">{r.symbol}</span>
                          <QuickSymActions symbol={r.symbol} overlay />
                        </div>
                      </td>
                      <td className="max-w-[96px] truncate text-muted" title={r.theme}>
                        {r.theme}
                      </td>
                      <td
                        className={`num whitespace-nowrap text-right ${trendClass(
                          r.open_premium_pct
                        )}`}
                      >
                        {formatPct(r.open_premium_pct)}
                      </td>
                      <td
                        className={`num whitespace-nowrap text-right font-medium ${trendClass(
                          r.current_pct
                        )}`}
                      >
                        {formatPct(r.current_pct)}
                      </td>
                      <td className="num whitespace-nowrap text-right text-fg">
                        {formatPrice(r.price)}
                      </td>
                      <td className="num whitespace-nowrap text-right text-muted">
                        {formatAmount(r.amount)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}

            {poolTab === "limit_down" && (
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的</th>
                    <th>题材</th>
                    <SortableTh
                      label="最新价"
                      field="price"
                      activeKey={limitDownSort.sortKey}
                      direction={limitDownSort.sortDir}
                      onToggle={limitDownSort.toggleSort}
                    />
                    <SortableTh
                      label="涨跌幅"
                      field="pct_chg"
                      activeKey={limitDownSort.sortKey}
                      direction={limitDownSort.sortDir}
                      onToggle={limitDownSort.toggleSort}
                    />
                    <SortableTh
                      label="日内回撤"
                      field="pullback"
                      activeKey={limitDownSort.sortKey}
                      direction={limitDownSort.sortDir}
                      onToggle={limitDownSort.toggleSort}
                    />
                    <SortableTh
                      label="成交额"
                      field="amount"
                      activeKey={limitDownSort.sortKey}
                      direction={limitDownSort.sortDir}
                      onToggle={limitDownSort.toggleSort}
                    />
                  </tr>
                </thead>
                <tbody>
                  {limitDownSort.sortedRows.map((r) => (
                    <tr
                      key={r.symbol}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(r.symbol)}`)
                      )}
                      className="group cursor-pointer"
                    >
                      <td className="whitespace-nowrap">
                        <div className="relative flex items-center gap-1.5">
                          <span className="font-medium text-fg-strong">{r.name}</span>
                          <span className="num text-xs text-faint">{r.symbol}</span>
                          <QuickSymActions symbol={r.symbol} overlay />
                        </div>
                      </td>
                      <td className="max-w-[96px] truncate text-muted" title={r.theme}>
                        {r.theme}
                      </td>
                      <td className="num whitespace-nowrap text-right text-fg">
                        {formatPrice(r.price)}
                      </td>
                      <td className="num whitespace-nowrap text-right font-medium down">
                        {formatPct(r.pct_chg)}
                      </td>
                      <td className="num whitespace-nowrap text-right down">
                        -{r.pullback_pct.toFixed(2)}%
                      </td>
                      <td className="num whitespace-nowrap text-right text-muted">
                        {formatAmount(r.amount)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Panel>

          <Panel
            fill
            className="min-h-[380px] xl:col-span-5 xl:max-h-[460px]"
            title="龙虎榜真实披露明细"
            meta={data?.lhb_trade_date ? `榜单日 ${data.lhb_trade_date}` : "交易所公开席位净买"}
            bodyClassName="divide-y divide-line"
          >
            {(data?.dragon_tiger || []).length === 0 ? (
              <div className="py-10 text-center text-sm text-faint">
                当前交易日交易所龙虎榜尚未披露或外部通道冷却中（绝不生成模拟席位）
              </div>
            ) : (
              (data?.dragon_tiger || []).map((dt, idx) => {
                const prof = lhbProfileMap.get(dt.symbol);
                return (
                <div
                  key={`${dt.symbol}-${idx}`}
                  onClick={() => navigate(`/technical/${encodeURIComponent(dt.symbol)}`)}
                  className="group cursor-pointer px-3.5 py-2.5 transition-colors hover:bg-raised"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                      <span className="font-medium text-fg-strong">{dt.name}</span>
                      <span className="num text-xs text-faint">{dt.symbol}</span>
                      <span className="tag">{prof ? prof.profile_tag : dt.seat_tag}</span>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          openLinkage({ concept: dt.theme, symbol: dt.symbol });
                        }}
                        className="inline-flex items-center gap-0.5 rounded border border-line-strong bg-canvas px-1 py-0.2 text-2xs text-muted hover:border-accent hover:text-accent"
                        title="查看同板块分时联动与防诱多诊断"
                      >
                        <Radar className="h-2.5 w-2.5" />
                        联动
                      </button>
                      <QuickSymActions symbol={dt.symbol} />
                    </div>
                    <span className={`num shrink-0 whitespace-nowrap text-sm font-medium ${trendClass(dt.net_amount)}`}>
                      净额 {dt.net_amount > 0 ? "+" : ""}
                      {formatAmount(dt.net_amount)}
                    </span>
                  </div>
                  <div className="mt-1 flex items-center justify-between gap-2 text-xs text-muted">
                    <span className="truncate">{dt.summary}{dt.reason ? ` · ${dt.reason}` : ""}</span>
                    <span className="num shrink-0 whitespace-nowrap text-faint">
                      买 {formatAmount(dt.buy_amount)} / 卖 {formatAmount(dt.sell_amount)}
                    </span>
                  </div>
                  {prof && (
                    <div className="num mt-1 flex flex-wrap items-center gap-2 text-2xs">
                      <span className={prof.quant_buy_ratio_pct >= 35 ? "font-semibold text-warn" : "text-muted"}>
                        量化占买五 {prof.quant_buy_ratio_pct.toFixed(0)}%
                      </span>
                      <span className={prof.lhasa_buy_ratio_pct >= 30 ? "font-semibold text-danger" : "text-muted"}>
                        拉萨占买五 {prof.lhasa_buy_ratio_pct.toFixed(0)}%
                      </span>
                      {prof.highlight_seats.map((hs, i) => (
                        <span key={i} className="rounded-[2px] bg-canvas px-1.5 py-0.5 text-accent">
                          {hs}
                        </span>
                      ))}
                    </div>
                  )}
                  <div className="mt-1 flex flex-wrap gap-1.5 text-xs text-faint">
                    {dt.top_seats.map((seat) => (
                      <span key={seat} className="rounded-[2px] bg-canvas px-1.5 py-0.5">
                        {seat}
                      </span>
                    ))}
                  </div>
                </div>
                );
              })
            )}
          </Panel>
        </div>
      </DataState>
    </div>
  );
}
