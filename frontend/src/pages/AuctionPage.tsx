/**
 * 集合竞价两阶段分析工作台（AuctionPage, FR-01 · v2.0）：
 * - 竞价时段（09:15–09:25）自动切换 3 秒高频轮询，顶部同步显示禁撤/撮合倒计时；
 * - 轮询过程中新冲入榜单的证券自动挂载「新」高亮角标，盘口异动一眼锁定；
 * - 全表格支持键盘 ↑/↓/Enter 行导航与列头排序记忆。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  AutoRefreshControl,
  DataState,
  MicroBar,
  PageHeader,
  QuickSymActions,
  Segmented,
  SkeletonMetrics,
  SortableTh,
  interactiveRowProps,
  useTableSort,
} from "../components/ui/primitives";
import { PreMarketBattlePlanPanel } from "../components/widgets/PreMarketBattlePlanPanel";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import {
  computeSessionCountdown,
  formatAmount,
  formatPct,
  formatPrice,
  formatSessionLabel,
  trendClass,
} from "../lib/format";
import type { AuctionStockItem } from "../types/market";

type TabKey = "volume_burst" | "weak_to_strong" | "rush_buy" | "nuclear_drop";
type AuctionSortField = "open_pct" | "slope" | "ratio_prev" | "auction_amount" | "current_pct";

/** 独立 1s 倒计时叶组件：隔离竞价每秒重绘，避免整张集合竞价大表每秒重渲染 */
function AuctionCountdownBadge({ session }: { session: string }) {
  const [nowMs, setNowMs] = useState(() => Date.now());

  useEffect(() => {
    if (!session.startsWith("auction") && session !== "pre_market") return;
    const t = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [session]);

  const countdown = computeSessionCountdown(session, nowMs);
  if (!countdown) return null;
  return (
    <span className="num rounded-[2px] border border-accent bg-accent-deep px-2 py-0.5 text-xs font-medium text-accent-strong">
      {countdown.label}
    </span>
  );
}

export function AuctionPage() {
  const navigate = useNavigate();
  const [tab, setTab] = useState<TabKey>("volume_burst");
  const [freshSymbols, setFreshSymbols] = useState<Set<string>>(new Set());
  const prevSymbolsRef = useRef<Set<string> | null>(null);

  const prelimPolicy = useRefreshPolicy("auction");
  const auctionQuery = useQuery({
    queryKey: ["auction-analysis"],
    queryFn: ({ signal }) => api.getAuctionAnalysis({ signal }),
    refetchInterval: prelimPolicy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const data = auctionQuery.data;
  const session = data?.session || "closed";

  const rows = data?.tabs[tab] || [];
  const bm = data?.benchmark;

  // 识别盘中轮询新上榜标的并保持 5 秒「新」角标提示
  useEffect(() => {
    if (!data) return;
    const allCurrent = new Set<string>();
    Object.values(data.tabs).forEach((list) => list.forEach((item) => allCurrent.add(item.symbol)));
    if (prevSymbolsRef.current === null) {
      prevSymbolsRef.current = allCurrent;
      return;
    }
    const added = new Set<string>();
    for (const sym of allCurrent) {
      if (!prevSymbolsRef.current.has(sym)) added.add(sym);
    }
    prevSymbolsRef.current = allCurrent;
    if (added.size > 0) {
      setFreshSymbols(added);
      const timer = window.setTimeout(() => setFreshSymbols(new Set()), 5000);
      return () => window.clearTimeout(timer);
    }
  }, [data]);

  const extractors = useMemo<
    Record<AuctionSortField, (r: AuctionStockItem) => number | null | undefined>
  >(
    () => ({
      open_pct: (r) => r.open_pct_0925,
      slope: (r) => r.phase2_slope,
      ratio_prev: (r) => r.auction_ratio_prev,
      auction_amount: (r) => r.auction_amount,
      current_pct: (r) => r.current_pct,
    }),
    []
  );

  const { sortedRows, sortKey, sortDir, toggleSort } = useTableSort(
    rows,
    extractors,
    null,
    "desc",
    `auction-${tab}`
  );

  const maxRatioPrev = useMemo(
    () => Math.max(1, ...rows.map((r) => r.auction_ratio_prev || 0)),
    [rows]
  );

  return (
    <div className="space-y-4">
      <PageHeader
        title={
          <span className="inline-flex flex-wrap items-center gap-2.5">
            <span>集合竞价</span>
            <AuctionCountdownBadge session={session} />
          </span>
        }
        meta={
          data
            ? `时段：${formatSessionLabel(data.session)} · 数据源：${data.source} · 09:19:50 试盘切片 vs 09:25:00 定盘切片`
            : "09:15–09:25 两阶段集合竞价量化监测"
        }
      >
        <AutoRefreshControl
          page="auction"
          session={data?.session}
          updatedAt={auctionQuery.dataUpdatedAt}
          isFetching={auctionQuery.isFetching}
          onRefresh={() => void auctionQuery.refetch()}
        />
      </PageHeader>

      {/* OPT-25：08:45–09:25 盘前作战图（08:30–09:30 自动展开，含昨日观察池实时竞价核验） */}
      <PreMarketBattlePlanPanel />

      <DataState
        loading={auctionQuery.isLoading && !data}
        error={!data ? auctionQuery.error : null}
        onRetry={() => void auctionQuery.refetch()}
        skeleton={<SkeletonMetrics cols={6} />}
      >
        {data?.data_status === "partial" && data.status_note && (
          <div className="rounded-[3px] border border-[var(--color-warn)] bg-panel px-3.5 py-2 text-xs text-warn">
            {data.status_note}
          </div>
        )}

        {bm && (
          <section className="panel overflow-hidden">
            <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-3 lg:grid-cols-6">
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">早盘竞价定调</div>
                <div className="mt-1 text-md font-semibold text-fg-strong">{bm.verdict}</div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">核心池平均开盘</div>
                <div className={`num mt-1 text-lg font-semibold ${trendClass(bm.avg_open_pct)}`}>
                  {formatPct(bm.avg_open_pct)}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">红盘高开率</div>
                <div className="num mt-1 text-lg font-semibold text-fg-strong">
                  {bm.high_open_ratio.toFixed(1)}%
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">竞价爆量高开</div>
                <div className="num mt-1 text-lg font-semibold up">{bm.burst_count} 家</div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">弱转强信号</div>
                <div className="num mt-1 text-lg font-semibold text-accent">
                  {bm.weak_to_strong_count} 家
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">竞价核按钮风险</div>
                <div
                  className={`num mt-1 text-lg font-semibold ${
                    bm.nuclear_count > 0 ? "text-danger" : "text-ok"
                  }`}
                >
                  {bm.nuclear_count} 家
                </div>
              </div>
            </div>
          </section>
        )}

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* 左侧两阶段竞价异动榜单 */}
          <section className="panel xl:col-span-8">
            <div className="panel-head flex-wrap gap-2 py-1.5">
              <span className="panel-title">两阶段竞价明细</span>
              <Segmented<TabKey>
                size="sm"
                ariaLabel="竞价信号分类"
                value={tab}
                onChange={setTab}
                options={[
                  {
                    value: "volume_burst",
                    label: `竞价爆量榜 (${data?.tabs.volume_burst.length ?? 0})`,
                  },
                  {
                    value: "weak_to_strong",
                    label: `弱转强 (${data?.tabs.weak_to_strong.length ?? 0})`,
                  },
                  {
                    value: "rush_buy",
                    label: `9:20后抢筹 (${data?.tabs.rush_buy.length ?? 0})`,
                  },
                  {
                    value: "nuclear_drop",
                    label: `核按钮风险 (${data?.tabs.nuclear_drop.length ?? 0})`,
                  },
                ]}
              />
            </div>

            <div className="min-h-[380px] overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的 / 题材</th>
                    <SortableTh
                      label="09:19→09:25"
                      field="open_pct"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <SortableTh
                      label="9:20斜率"
                      field="slope"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <SortableTh
                      label="占昨量比"
                      field="ratio_prev"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <SortableTh
                      label="竞价额"
                      field="auction_amount"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <SortableTh
                      label="现价 / 涨幅"
                      field="current_pct"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <th>定性</th>
                  </tr>
                </thead>
                <tbody>
                  {sortedRows.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="py-8 text-center text-faint">
                        当前榜单暂无符合条件的竞价标的
                      </td>
                    </tr>
                  ) : (
                    sortedRows.map((r) => {
                      const isNew = freshSymbols.has(r.symbol);
                      return (
                        <tr
                          key={r.symbol}
                          {...interactiveRowProps(() =>
                            navigate(`/technical/${encodeURIComponent(r.symbol)}`)
                          )}
                          className={`group cursor-pointer ${isNew ? "animate-tick-up" : ""}`}
                        >
                          <td className="whitespace-nowrap">
                            <div className="relative flex items-center gap-1.5">
                              {isNew && (
                                <span className="rounded-[2px] bg-accent-deep px-1 text-2xs font-semibold text-accent-strong">
                                  新
                                </span>
                              )}
                              <div>
                                <div className="font-medium leading-tight text-fg-strong">{r.name}</div>
                                <div className="text-2xs leading-tight text-faint">{r.theme}</div>
                              </div>
                              <QuickSymActions symbol={r.symbol} overlay />
                            </div>
                          </td>
                          <td
                            className="num whitespace-nowrap text-right text-xs"
                            title={
                              r.trial_pct_0919 == null
                                ? "需在 09:15–09:25 开机捕获 09:19 试盘切片，当前展示真实 09:25 竞价开盘涨幅"
                                : undefined
                            }
                          >
                            {r.trial_pct_0919 != null ? (
                              <span className={trendClass(r.trial_pct_0919)}>
                                {formatPct(r.trial_pct_0919)}
                              </span>
                            ) : (
                              <span className="text-faint">—</span>
                            )}
                            <span className="mx-1 text-faint">→</span>
                            <span className={`font-medium ${trendClass(r.open_pct_0925)}`}>
                              {formatPct(r.open_pct_0925)}
                            </span>
                          </td>
                          <td
                            className={`num whitespace-nowrap text-right ${
                              r.phase2_slope != null ? trendClass(r.phase2_slope) : "text-faint"
                            }`}
                            title={
                              r.phase2_slope == null
                                ? "需在 09:15–09:25 实时运行捕获 09:19 试盘切片"
                                : undefined
                            }
                          >
                            {r.phase2_slope != null ? formatPct(r.phase2_slope) : "—"}
                          </td>
                          <td className="num whitespace-nowrap text-right text-fg">
                            {r.auction_ratio_prev != null ? (
                              <MicroBar value={r.auction_ratio_prev} max={maxRatioPrev} tone="accent">
                                {r.auction_ratio_prev.toFixed(1)}%
                              </MicroBar>
                            ) : (
                              <span className="text-faint">—</span>
                            )}
                          </td>
                          <td className="num whitespace-nowrap text-right text-muted">
                            {r.auction_amount != null ? formatAmount(r.auction_amount) : "—"}
                          </td>
                          <td
                            className={`num whitespace-nowrap text-right ${trendClass(
                              r.current_pct
                            )}`}
                          >
                            {formatPrice(r.current_price)} ({formatPct(r.current_pct)})
                          </td>
                          <td className="whitespace-nowrap">
                            <span
                              className="tag"
                              style={{
                                borderColor:
                                  r.signal_type === "bullish"
                                    ? "var(--color-up)"
                                    : r.signal_type === "bearish"
                                      ? "var(--color-danger)"
                                      : r.signal_type === "warning"
                                        ? "var(--color-warn)"
                                        : undefined,
                                color:
                                  r.signal_type === "bullish"
                                    ? "var(--color-up)"
                                    : r.signal_type === "bearish"
                                      ? "var(--color-danger)"
                                      : r.signal_type === "warning"
                                        ? "var(--color-warn)"
                                        : undefined,
                              }}
                            >
                              {r.signal}
                            </span>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </section>

          {/* 右侧板块竞价强度排行 */}
          <section className="panel xl:col-span-4">
            <div className="panel-head">
              <span className="panel-title">板块竞价强度</span>
              <span className="panel-meta">按均值排序</span>
            </div>
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>主线题材</th>
                    <th className="text-right">平均高开</th>
                    <th className="text-right">高开率</th>
                    <th>竞价先锋</th>
                  </tr>
                </thead>
                <tbody>
                  {(data?.sectors || []).map((s) => (
                    <tr
                      key={s.theme}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(s.leader_symbol)}`)
                      )}
                      className="cursor-pointer"
                    >
                      <td className="whitespace-nowrap font-medium text-fg-strong">{s.theme}</td>
                      <td className={`num text-right font-medium ${trendClass(s.avg_open_pct)}`}>
                        {formatPct(s.avg_open_pct)}
                      </td>
                      <td className="num text-right text-muted">{s.high_open_ratio.toFixed(0)}%</td>
                      <td className="whitespace-nowrap text-xs">
                        <span className="text-fg">{s.leader_name}</span>{" "}
                        <span className={`num ${trendClass(s.leader_open_pct)}`}>
                          {formatPct(s.leader_open_pct)}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      </DataState>
    </div>
  );
}
