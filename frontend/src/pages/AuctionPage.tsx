/**
 * 集合竞价两阶段分析工作台（AuctionPage, FR-01 · v2.0）：
 * - 竞价时段（09:15–09:25）自动切换 3 秒高频轮询，顶部同步显示禁撤/撮合倒计时；
 * - 轮询过程中新冲入榜单的证券自动挂载「新」高亮角标，盘口异动一眼锁定；
 * - 全表格支持键盘 ↑/↓/Enter 行导航与列头排序记忆。
 */

import { Activity, X } from "lucide-react";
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
} from "../components/ui/primitives";
import { PreMarketBattlePlanPanel } from "../components/widgets/PreMarketBattlePlanPanel";
import { formatAmount, formatPct, formatPrice, formatSessionLabel, trendClass } from "../lib/format";
import { type TabKey, AuctionCountdownBadge, AuctionCurveEChart, AuctionMiniTrajectory } from "./AuctionPage.state";
import { useAuctionPageState } from "./AuctionPage.state";

export function AuctionPage() {
  const state = useAuctionPageState();
  const { navigate, tab, setTab, selectedSector, setSelectedSector, freshSymbols, curveTarget, setCurveTarget,
    auctionQuery, curveQuery, data, session, bm, sortedRows, sortKey, sortDir, toggleSort,
    maxRatioPrev,
  } = state;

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
          <div className="rounded-sm border border-[var(--color-warn)] bg-panel px-3.5 py-2 text-xs text-warn">
            {data.status_note}
          </div>
        )}

        {bm && (
          <section className="panel overflow-hidden">
            <div className="grid grid-cols-2 gap-px bg-line @[480px]/main:grid-cols-3 @[840px]/main:grid-cols-6">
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

        {((data?.fuyao_benchmark?.length ?? 0) > 0 || (data?.fuyao_opportunities?.length ?? 0) > 0) && (
          <section className="panel">
            <div className="panel-head py-1.5">
              <span className="panel-title">同花顺扶摇 · 短线风向标与官方竞价机会</span>
              <span className="panel-meta">
                风向标 {data?.fuyao_benchmark?.length ?? 0} 只 · 机会信号 {data?.fuyao_opportunities?.length ?? 0} 条
              </span>
            </div>
            <div className="space-y-2 px-3.5 py-2 text-xs">
              {(data?.fuyao_benchmark?.length ?? 0) > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-2xs font-medium text-muted">风向标：</span>
                  {data!.fuyao_benchmark!.slice(0, 10).map((b) => (
                    <button
                      key={b.symbol}
                      type="button"
                      onClick={() => navigate(`/technical/${encodeURIComponent(b.symbol)}`)}
                      className="inline-flex items-center gap-1 rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs hover:border-accent"
                    >
                      <span className="font-medium text-fg-strong">{b.name}</span>
                      <span className={`num ${trendClass(b.auction_pct)}`}>{formatPct(b.auction_pct)}</span>
                      {b.tags.slice(0, 2).map((t) => (
                        <span key={t} className="text-2xs text-accent">#{t}</span>
                      ))}
                    </button>
                  ))}
                </div>
              )}
              {(data?.fuyao_opportunities?.length ?? 0) > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-2xs font-medium text-muted">竞价机会：</span>
                  {data!.fuyao_opportunities!.slice(0, 10).map((op, i) => (
                    <button
                      key={`${op.symbol}-${op.warn_type}-${i}`}
                      type="button"
                      onClick={() => navigate(`/technical/${encodeURIComponent(op.symbol)}`)}
                      className="inline-flex items-center gap-1 rounded-xs border border-accent/40 bg-canvas px-1.5 py-0.5 text-2xs hover:border-accent"
                      title={`${op.warn_time} ${op.warn_name} · 竞价额 ${formatAmount(op.bid_amount)}`}
                    >
                      <span className="text-accent">[{op.warn_name}]</span>
                      <span className="font-medium text-fg-strong">{op.name}</span>
                      {op.bid_change_pct != null && (
                        <span className={`num ${trendClass(op.bid_change_pct)}`}>
                          {formatPct(op.bid_change_pct)}
                        </span>
                      )}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </section>
        )}

        <div className="grid grid-cols-1 gap-4 @[1080px]/main:grid-cols-12">
          {/* 左侧两阶段竞价异动榜单 */}
          <section className="panel min-w-0 @[1080px]/main:col-span-8">
            <div className="panel-head flex-wrap gap-2 py-1.5">
              <div className="flex items-center gap-2">
                <span className="panel-title">两阶段竞价明细</span>
                {selectedSector && (
                  <button
                    type="button"
                    onClick={() => setSelectedSector(null)}
                    className="inline-flex items-center gap-1 rounded-xs border border-accent bg-accent-deep/50 px-1.5 py-0.5 text-2xs font-medium text-accent-strong hover:bg-accent-deep"
                    title="点击取消行业过滤，恢复展示全部标的"
                  >
                    行业：{selectedSector} ×
                  </button>
                )}
              </div>
              <Segmented<TabKey>
                size="sm"
                ariaLabel="竞价信号分类"
                value={tab}
                onChange={setTab}
                options={[
                  {
                    value: "volume_burst",
                    label:
                      bm && bm.burst_count > (data?.tabs.volume_burst.length ?? 0)
                        ? `竞价爆量榜 (前${data?.tabs.volume_burst.length ?? 0}/共${bm.burst_count})`
                        : `竞价爆量榜 (${data?.tabs.volume_burst.length ?? 0})`,
                  },
                  {
                    value: "weak_to_strong",
                    label:
                      bm && bm.weak_to_strong_count > (data?.tabs.weak_to_strong.length ?? 0)
                        ? `弱转强 (前${data?.tabs.weak_to_strong.length ?? 0}/共${bm.weak_to_strong_count})`
                        : `弱转强 (${data?.tabs.weak_to_strong.length ?? 0})`,
                  },
                  {
                    value: "rush_buy",
                    label: `9:20后抢筹 (${data?.tabs.rush_buy.length ?? 0})`,
                  },
                  {
                    value: "nuclear_drop",
                    label:
                      bm && bm.nuclear_count > (data?.tabs.nuclear_drop.length ?? 0)
                        ? `核按钮风险 (前${data?.tabs.nuclear_drop.length ?? 0}/共${bm.nuclear_count})`
                        : `核按钮风险 (${data?.tabs.nuclear_drop.length ?? 0})`,
                  },
                ]}
              />
            </div>

            <div className="min-h-[380px] overflow-x-auto">
              <table className="dt [&_th]:px-1 [&_td]:px-1 @[680px]/main:[&_th]:px-1.5 @[680px]/main:[&_td]:px-1.5">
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
                      label="现价 / 承接"
                      field="current_pct"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <SortableTh
                      label="占昨比 / 竞价·未匹配"
                      field="ratio_prev"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <th className="border-l border-line text-right">
                      定性 / 操作
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {sortedRows.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="py-8 text-center text-faint">
                        当前榜单暂无符合条件的竞价标的
                      </td>
                    </tr>
                  ) : (
                    sortedRows.map((r) => {
                      const isNew = freshSymbols.has(r.symbol);
                      const postAuctionDelta =
                        r.current_pct != null && r.open_pct_0925 != null
                          ? Number((r.current_pct - r.open_pct_0925).toFixed(2))
                          : null;
                      const normCancel =
                        r.cancel_rate_pct != null
                          ? Math.abs(r.cancel_rate_pct) < 0.5
                            ? 0
                            : r.cancel_rate_pct
                          : null;
                      return (
                        <tr
                          key={r.symbol}
                          {...interactiveRowProps(() =>
                            navigate(`/technical/${encodeURIComponent(r.symbol)}`)
                          )}
                          className={`group cursor-pointer ${isNew ? "animate-tick-up" : ""}`}
                        >
                          <td className="max-w-[112px] whitespace-nowrap">
                            <div className="flex items-center gap-1">
                              {isNew && (
                                <span className="shrink-0 rounded-xs bg-accent-deep px-1 text-2xs font-semibold text-accent-strong">
                                  新
                                </span>
                              )}
                              <div className="min-w-0">
                                <div className="truncate font-medium leading-tight text-fg-strong">
                                  {r.name}
                                </div>
                                <div className="truncate text-2xs leading-tight text-faint" title={`${r.symbol} · ${r.theme}`}>
                                  {r.theme}
                                  {r.fuyao_opportunities && r.fuyao_opportunities.length > 0 && (
                                    <span className="ml-1 text-accent">· {r.fuyao_opportunities[0]}</span>
                                  )}
                                </div>
                              </div>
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
                            <div>
                              {r.trial_pct_0919 != null ? (
                                <span className={trendClass(r.trial_pct_0919)}>
                                  {formatPct(r.trial_pct_0919)}
                                </span>
                              ) : (
                                <span className="text-faint">—</span>
                              )}
                              <span className="mx-0.5 text-faint">→</span>
                              <span className={`font-medium ${trendClass(r.open_pct_0925)}`}>
                                {formatPct(r.open_pct_0925)}
                              </span>
                            </div>
                            <div className="flex items-center justify-end gap-1.5">
                              <AuctionMiniTrajectory
                                p0919={r.trial_pct_0919}
                                p0925={r.open_pct_0925}
                                pNow={r.current_pct}
                              />
                              <span
                                className={`text-2xs ${
                                  r.phase2_slope != null ? trendClass(r.phase2_slope) : "text-faint"
                                }`}
                              >
                                斜率 {r.phase2_slope != null ? formatPct(r.phase2_slope) : "—"}
                              </span>
                            </div>
                          </td>
                          <td className="num whitespace-nowrap text-right">
                            <div className={`font-medium ${trendClass(r.current_pct)}`}>
                              {formatPrice(r.current_price)}{" "}
                              <span>{formatPct(r.current_pct)}</span>
                            </div>
                            {postAuctionDelta != null && (
                              <div
                                className={`text-2xs ${
                                  postAuctionDelta >= 0.5
                                    ? "up"
                                    : postAuctionDelta <= -1.5
                                      ? "down font-medium"
                                      : "text-faint"
                                }`}
                                title="当前涨幅减去 09:25 竞价开盘涨幅（正=开盘强承接，负=竞价兑现回落）"
                              >
                                {postAuctionDelta >= 0 ? "承接" : "兑现"}{" "}
                                {formatPct(postAuctionDelta, 1)}
                              </div>
                            )}
                          </td>
                          <td className="num whitespace-nowrap text-right text-fg">
                            {r.auction_ratio_prev != null ? (
                              <MicroBar value={r.auction_ratio_prev} max={maxRatioPrev} tone="accent">
                                {r.auction_ratio_prev.toFixed(1)}%
                              </MicroBar>
                            ) : (
                              <span className="text-faint">—</span>
                            )}
                            <div className="flex items-center justify-end gap-1 text-2xs text-muted">
                              <span>{r.auction_amount != null ? formatAmount(r.auction_amount) : "—"}</span>
                              {(r.unmatched_bid_wan ?? 0) >= 0.5 && (
                                <span className="up">买+{Math.round(r.unmatched_bid_wan!)}万</span>
                              )}
                              {(r.unmatched_ask_wan ?? 0) >= 0.5 && (
                                <span className="down">卖-{Math.round(r.unmatched_ask_wan!)}万</span>
                              )}
                              {normCancel != null && (
                                <span
                                  className={
                                    normCancel <= -50
                                      ? "font-semibold text-danger"
                                      : normCancel <= -25
                                        ? "text-warn"
                                        : normCancel >= 25
                                          ? "up"
                                          : "text-faint"
                                  }
                                >
                                  量{normCancel > 0 ? "+" : ""}
                                  {normCancel.toFixed(0)}%
                                </span>
                              )}
                            </div>
                          </td>
                          <td
                            className="border-l border-line whitespace-nowrap text-right"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <div className="inline-flex items-center justify-end gap-1">
                              <span
                                className="tag px-1 text-[11px]"
                                style={{
                                  borderColor:
                                    r.signal_type === "bullish"
                                      ? "var(--color-up)"
                                      : r.signal_type === "bearish"
                                        ? "var(--color-down)"
                                        : r.signal_type === "warning"
                                          ? "var(--color-warn)"
                                          : undefined,
                                  color:
                                    r.signal_type === "bullish"
                                      ? "var(--color-up)"
                                      : r.signal_type === "bearish"
                                        ? "var(--color-down)"
                                        : r.signal_type === "warning"
                                          ? "var(--color-warn)"
                                          : undefined,
                                }}
                              >
                                {r.signal}
                              </span>
                              <button
                                type="button"
                                onClick={() => setCurveTarget({ symbol: r.symbol, name: r.name })}
                                className={`inline-flex items-center rounded-xs border p-1 transition-colors ${
                                  curveTarget?.symbol === r.symbol
                                    ? "border-accent bg-accent-deep text-accent"
                                    : "border-line bg-canvas text-muted hover:border-accent hover:text-accent"
                                }`}
                                title="展开 09:15–09:25 竞价微结构与 09:20 撤单红线曲线"
                                aria-label="展开竞价曲线"
                              >
                                <Activity className="h-3 w-3" />
                              </button>
                              <QuickSymActions
                                symbol={r.symbol}
                                name={r.name}
                                price={r.current_price}
                                theme={r.theme}
                                alwaysVisible
                                compactIconsOnly
                              />
                            </div>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>

            {curveTarget && (
              <div className="border-t border-line bg-canvas/55 p-3">
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <Activity className="h-3.5 w-3.5 text-accent" />
                    <span className="font-semibold text-fg-strong">
                      09:15–09:25 竞价微结构与撤单曲线 · {curveTarget.name}{" "}
                      <span className="num font-normal text-faint">{curveTarget.symbol}</span>
                    </span>
                    {curveQuery.data?.cancel_rate_pct != null && (
                      <span
                        className={`tag num text-2xs ${
                          curveQuery.data.cancel_rate_pct <= -50
                            ? "border-danger text-danger"
                            : curveQuery.data.cancel_rate_pct <= -25
                              ? "border-warn text-warn"
                              : "text-ok"
                        }`}
                      >
                        9:20 买单变化 {curveQuery.data.cancel_rate_pct > 0 ? "+" : ""}
                        {curveQuery.data.cancel_rate_pct.toFixed(1)}%
                      </span>
                    )}
                    {curveQuery.data?.last_30s_delta_pct != null && (
                      <span
                        className={`tag num text-2xs ${trendClass(curveQuery.data.last_30s_delta_pct)}`}
                      >
                        最后30s抢筹/砸盘 {formatPct(curveQuery.data.last_30s_delta_pct)}
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => setCurveTarget(null)}
                    className="rounded p-0.5 text-faint hover:bg-raised hover:text-fg-strong"
                    aria-label="收起竞价微结构曲线"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
                {curveQuery.isLoading && !curveQuery.data ? (
                  <div className="py-8 text-center text-xs text-faint">正在加载竞价微结构采样…</div>
                ) : (curveQuery.data?.points?.length ?? 0) === 0 ? (
                  <div className="py-6 text-center text-xs text-faint">
                    当日 09:15–09:25 竞价采样尚未累积（实盘开盘前每 10 秒自动落库买一/卖一及未匹配量）
                  </div>
                ) : (
                  <AuctionCurveEChart points={curveQuery.data!.points} />
                )}
              </div>
            )}
          </section>

          {/* 右侧板块竞价强度排行 */}
          <section className="panel min-w-0 @[1080px]/main:col-span-4">
            <div className="panel-head">
              <span className="panel-title">板块竞价强度</span>
              <span className="panel-meta">按均值排序</span>
            </div>
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                    <tr>
                      <th className="max-w-[90px]">主线题材</th>
                      <th className="text-right">均开%</th>
                      <th className="text-right">高开率</th>
                      <th className="text-right">竞价先锋</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(data?.sectors || []).map((s) => {
                      const activeSec = selectedSector === s.theme;
                      return (
                      <tr
                        key={s.theme}
                        {...interactiveRowProps(() =>
                          setSelectedSector((prev) => (prev === s.theme ? null : s.theme))
                        )}
                        className={`cursor-pointer ${activeSec ? "bg-accent-deep/40" : ""}`}
                        title="点击按该行业双向过滤左侧竞价明细（再次点击取消）"
                      >
                        <td className="max-w-[96px] truncate font-medium text-fg-strong" title={s.theme}>
                          {s.theme}
                        </td>
                        <td className={`num whitespace-nowrap text-right font-medium ${trendClass(s.avg_open_pct)}`}>
                          {formatPct(s.avg_open_pct)}
                        </td>
                        <td className="num whitespace-nowrap text-right text-muted">
                          {s.high_open_ratio.toFixed(0)}%
                        </td>
                        <td
                          className="whitespace-nowrap text-right text-xs"
                          onClick={(e) => {
                            e.stopPropagation();
                            navigate(`/technical/${encodeURIComponent(s.leader_symbol)}`);
                          }}
                          title={`点击查看竞价先锋 ${s.leader_name} 完整 K 线`}
                        >
                          <span className="inline-block max-w-[68px] truncate align-bottom text-fg hover:text-accent hover:underline">
                            {s.leader_name}
                          </span>{" "}
                          <span className={`num ${trendClass(s.leader_open_pct)}`}>
                            {formatPct(s.leader_open_pct)}
                          </span>
                        </td>
                      </tr>
                      );
                    })}
                  </tbody>
              </table>
            </div>
          </section>
        </div>
      </DataState>
    </div>
  );
}
