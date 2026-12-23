/**
 * 盘中异动雷达与主力资金全景工作台（AnomalyCapitalPage, FR-02 & FR-03 · v2.0）：
 * - 盘中 15 秒自适应轮询；当用户向下滚动浏览异动流时新消息不打断视口，顶部浮现「↑ N 条新异动」一键回顶；
 * - 弹性高度容器替代固定 215px/235px 窄窗，大屏下视野成倍扩展；
 * - 全表格支持键盘行焦点导航与列排序记忆。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowUp, Radar } from "lucide-react";
import { ThemeLeaderModal } from "../components/modals/ThemeLeaderModal";
import { useLinkageDrawer } from "../stores/linkageDrawer";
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
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { formatAmount, formatPct, formatSessionLabel, trendClass } from "../lib/format";
import type { AnomalyCapitalResponse } from "../types/market";

type AnomalyDirFilter = "ALL" | "bullish" | "bearish";
type FlowSortField = "pct_chg" | "main_net" | "main_ratio" | "super_net";
type StockFlowRow = AnomalyCapitalResponse["stock_inflow_top"][number];

export function AnomalyCapitalPage() {
  const navigate = useNavigate();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);
  const [dirFilter, setDirFilter] = useState<AnomalyDirFilter>("ALL");
  const [flowTab, setFlowTab] = useState<"inflow" | "outflow">("inflow");
  const [unseenCount, setUnseenCount] = useState(0);
  const [themeModal, setThemeModal] = useState<{ concept: string; symbol: string } | null>(null);

  const streamScrollRef = useRef<HTMLDivElement | null>(null);
  const seenKeysRef = useRef<Set<string> | null>(null);

  const policy = useRefreshPolicy("anomaly");
  const anomalyQuery = useQuery({
    queryKey: ["anomaly-capital"],
    queryFn: ({ signal }) => api.getAnomalyCapital({ signal }),
    refetchInterval: policy.intervalMs,
    placeholderData: keepPreviousData,
  });

  // OPT-23：与盘中实战策略页共享 ["intraday-overview", true] 缓存，消除重复轮询请求
  const themeMatrixQuery = useQuery({
    queryKey: ["intraday-overview", true],
    queryFn: ({ signal }) => api.getIntradayOverview(undefined, true, { signal }),
    refetchInterval: policy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const data = anomalyQuery.data;
  const themeMatrix = themeMatrixQuery.data?.theme_matrix || [];
  const liq = data?.liquidity_overview;
  const macro = data?.post_northbound_macro;

  // 监测新到达的盘口异动：若滚动条不在顶部则累计未读提示，不强跳页面
  useEffect(() => {
    if (!data?.anomalies) return;
    const nextKeys = new Set(data.anomalies.map((a) => `${a.time}-${a.symbol}-${a.type}`));
    if (seenKeysRef.current === null) {
      seenKeysRef.current = nextKeys;
      return;
    }
    let added = 0;
    for (const k of nextKeys) {
      if (!seenKeysRef.current.has(k)) added += 1;
    }
    seenKeysRef.current = nextKeys;
    if (added > 0 && streamScrollRef.current && streamScrollRef.current.scrollTop > 36) {
      setUnseenCount((prev) => prev + added);
    }
  }, [data?.anomalies]);

  const filteredAnomalies = useMemo(() => {
    const list = data?.anomalies || [];
    if (dirFilter === "ALL") return list;
    return list.filter((a) => a.direction === dirFilter);
  }, [data?.anomalies, dirFilter]);

  const stockFlowRows =
    flowTab === "inflow" ? data?.stock_inflow_top || [] : data?.stock_outflow_top || [];

  const flowExtractors = useMemo<
    Record<FlowSortField, (r: StockFlowRow) => number | null | undefined>
  >(
    () => ({
      pct_chg: (r) => r.pct_chg,
      main_net: (r) => r.main_net_inflow,
      main_ratio: (r) => r.main_net_ratio,
      super_net: (r) => r.super_large_net,
    }),
    []
  );

  const flowSort = useTableSort(
    stockFlowRows,
    flowExtractors,
    null,
    "desc",
    `anomaly-flow-${flowTab}`
  );

  const maxMainNet = useMemo(
    () => Math.max(1, ...stockFlowRows.map((s) => Math.abs(s.main_net_inflow || 0))),
    [stockFlowRows]
  );

  return (
    <div className="space-y-4">
      <PageHeader
        title="主力资金与盘中异动"
        meta={
          data
            ? `时段：${formatSessionLabel(data.session)} · 行情源：${data.source} · 资金源：${
                data.flow_source || data.data_status || "真实逐笔"
              }`
            : "盘口脉冲异动、板块共振与真实主力资金流向监控"
        }
      >
        <AutoRefreshControl
          page="anomaly"
          session={data?.session}
          updatedAt={anomalyQuery.dataUpdatedAt}
          isFetching={anomalyQuery.isFetching}
          onRefresh={() => void anomalyQuery.refetch()}
        />
      </PageHeader>

      <DataState
        loading={anomalyQuery.isLoading && !data}
        error={!data ? anomalyQuery.error : null}
        onRetry={() => void anomalyQuery.refetch()}
        skeleton={<SkeletonMetrics cols={6} />}
      >
        {liq && macro && (
          <section className="panel overflow-hidden">
            <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-3 lg:grid-cols-6">
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">三市当前总成交</div>
                <div className="num mt-1 text-lg font-semibold text-fg-strong">
                  {formatAmount(liq.current_total_amount)}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">
                  {data?.session === "post_market" || data?.session === "closed"
                    ? "全天实际成交 (较5日均)"
                    : "预计全天成交 (较5日均)"}
                </div>
                <div className="num mt-1 flex items-baseline gap-1.5">
                  <span className="text-lg font-semibold text-fg-strong">
                    {formatAmount(liq.predicted_full_day_amount)}
                  </span>
                  <span className={`text-xs ${trendClass(liq.vs_baseline_pct)}`}>
                    {formatPct(liq.vs_baseline_pct)}
                  </span>
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">核心池主力净流</div>
                <div
                  className={`num mt-1 text-lg font-semibold ${trendClass(
                    liq.core_main_net_inflow
                  )}`}
                >
                  {liq.core_main_net_inflow > 0 ? "+" : ""}
                  {formatAmount(liq.core_main_net_inflow)}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">宽基ETF成交 (机构晴雨表)</div>
                <div className="num mt-1 text-lg font-semibold text-fg-strong">
                  {formatAmount(macro.broad_etf_turnover)}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">
                  两融余额 / 融资净买 {macro.margin_as_of ? `(${macro.margin_as_of.slice(5)})` : ""}
                </div>
                <div className="num mt-1 text-md font-semibold text-fg-strong">
                  {macro.margin_balance_est_yi != null
                    ? `${macro.margin_balance_est_yi.toFixed(0)}亿`
                    : "待披露"}{" "}
                  {macro.margin_net_buy_est_yi != null && (
                    <span className={`text-xs ${trendClass(macro.margin_net_buy_est_yi)}`}>
                      ({macro.margin_net_buy_est_yi > 0 ? "+" : ""}
                      {macro.margin_net_buy_est_yi}亿)
                    </span>
                  )}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">陆股通成交占比 / 离岸RMB</div>
                <div className="num mt-1 text-md font-semibold text-fg-strong">
                  {macro.northbound_turnover_share_est_pct != null
                    ? `${macro.northbound_turnover_share_est_pct}%`
                    : "—"}{" "}
                  · {macro.offshore_rmb_ref || "—"}
                </div>
              </div>
            </div>
          </section>
        )}

        {/* OPT-23：细分主线题材五维共振作战矩阵（热度/净流 → 空间高标 → 前排核心 → 20cm先锋 → 容量中军） */}
        {themeMatrix.length > 0 && (
          <Panel
            title="主线题材五维共振作战矩阵"
            meta="跨行业细分题材热度 · 空间最高板 · 一字/秒板前排 · 20cm 弹性先锋 · 百亿容量中军"
          >
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>细分主线题材</th>
                    <th className="text-right">热度 / 主力净流</th>
                    <th>空间高标 / 前排核心</th>
                    <th>20cm 弹性先锋</th>
                    <th>百亿容量中军</th>
                  </tr>
                </thead>
                <tbody>
                  {themeMatrix.slice(0, 6).map((tm) => (
                    <tr key={tm.theme}>
                      <td className="whitespace-nowrap">
                        <button
                          type="button"
                          onClick={() =>
                            openLinkage({
                              concept: tm.theme,
                              symbol: tm.space_leader.symbol,
                            })
                          }
                          className="font-semibold text-fg-strong underline-offset-2 hover:text-accent hover:underline"
                          title="点击秒开同题材五类角色同步分时对比与防诱多诊断舱"
                        >
                          {tm.theme}
                        </button>
                        <span className="tag num ml-1.5 text-2xs">涨停 {tm.limit_up_count}</span>
                        <button
                          type="button"
                          onClick={() =>
                            setThemeModal({
                              concept: tm.theme,
                              symbol: tm.space_leader.symbol,
                            })
                          }
                          className="ml-1.5 text-2xs text-faint hover:text-accent"
                          title="查看精简身位表"
                        >
                          简表
                        </button>
                      </td>
                      <td className="num whitespace-nowrap text-right text-xs">
                        <span className="font-semibold text-accent">{tm.heat_score.toFixed(0)}分</span>
                        {tm.main_net_inflow !== 0 && (
                          <span className={`ml-1.5 ${trendClass(tm.main_net_inflow)}`}>
                            {tm.main_net_inflow > 0 ? "+" : ""}
                            {formatAmount(tm.main_net_inflow)}
                          </span>
                        )}
                      </td>
                      <td className="whitespace-nowrap">
                        <div className="inline-flex flex-wrap items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() =>
                              navigate(`/technical/${encodeURIComponent(tm.space_leader.symbol)}`)
                            }
                            className="rounded-[2px] border border-accent bg-canvas px-1.5 py-0.5 text-xs text-fg-strong hover:bg-raised"
                          >
                            {tm.space_leader.name}{" "}
                            <span className="num font-semibold text-accent">
                              {tm.space_leader.boards}板
                            </span>
                            <span className="num ml-1 text-2xs text-muted">
                              ({tm.fast_leader.first_seal_time.slice(0, 5)} · 封
                              {tm.fast_leader.seal_amount_yi.toFixed(1)}亿)
                            </span>
                          </button>
                          {tm.fast_leader.symbol !== tm.space_leader.symbol && (
                            <button
                              type="button"
                              onClick={() =>
                                navigate(`/technical/${encodeURIComponent(tm.fast_leader.symbol)}`)
                              }
                              className="rounded-[2px] border border-[var(--color-up)] bg-canvas px-1.5 py-0.5 text-xs text-fg hover:bg-raised"
                            >
                              前排 {tm.fast_leader.name}
                            </button>
                          )}
                        </div>
                      </td>
                      <td className="whitespace-nowrap">
                        {tm.pioneer_20cm ? (
                          <button
                            type="button"
                            onClick={() =>
                              navigate(`/technical/${encodeURIComponent(tm.pioneer_20cm!.symbol)}`)
                            }
                            className="rounded-[2px] border border-line-strong bg-canvas px-1.5 py-0.5 text-xs text-fg hover:border-accent"
                          >
                            {tm.pioneer_20cm.name}{" "}
                            <span className={`num ${trendClass(tm.pioneer_20cm.pct_chg)}`}>
                              {formatPct(tm.pioneer_20cm.pct_chg)}
                            </span>
                          </button>
                        ) : (
                          <span className="text-2xs text-faint">—</span>
                        )}
                      </td>
                      <td className="whitespace-nowrap">
                        {tm.capacity_core ? (
                          <button
                            type="button"
                            onClick={() =>
                              navigate(`/technical/${encodeURIComponent(tm.capacity_core!.symbol)}`)
                            }
                            className="rounded-[2px] border border-line-strong bg-canvas px-1.5 py-0.5 text-xs text-fg hover:border-accent"
                          >
                            {tm.capacity_core.name}{" "}
                            <span className={`num ${trendClass(tm.capacity_core.pct_chg)}`}>
                              {formatPct(tm.capacity_core.pct_chg)}
                            </span>
                            <span className="num ml-1 text-2xs text-faint">
                              ({tm.capacity_core.amount_yi.toFixed(1)}亿)
                            </span>
                          </button>
                        ) : (
                          <span className="text-2xs text-faint">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        )}

        {/* 板块共振异动条 */}
        {data && data.sector_resonances.length > 0 && (
          <Panel title="板块共振异动" meta="同一主线多股同步正向脉冲">
            <div className="grid grid-cols-1 gap-px bg-line md:grid-cols-3">
              {data.sector_resonances.slice(0, 3).map((res) => (
                <button
                  key={res.theme}
                  type="button"
                  onClick={() => openLinkage({ concept: res.theme, symbol: res.leader_symbol })}
                  className="bg-panel px-3.5 py-2.5 text-left transition-colors hover:bg-raised"
                  title="点击打开同板块同步分时对比与带动性诊断"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-fg-strong">{res.theme}</span>
                    <span className="num text-sm up">
                      {res.hit_count}股共振 · 均涨 {formatPct(res.avg_pct_chg)}
                    </span>
                  </div>
                  <div className="mt-1 text-xs text-muted">
                    领涨先锋：<span className="text-fg-strong">{res.leader_name}</span>{" "}
                    <span className="num up">({formatPct(res.leader_pct)})</span>
                    {res.followers.length > 0 && (
                      <span className="text-faint"> · 跟风：{res.followers.join("、")}</span>
                    )}
                  </div>
                </button>
              ))}
            </div>
          </Panel>
        )}

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* 左侧盘中异动实时流（视口自适应高度 + 浏览时不跳动提示） */}
          <section className="panel relative flex min-h-[420px] flex-col overflow-hidden xl:col-span-6 xl:h-[calc(100vh-19rem)]">
            <div className="panel-head shrink-0 flex-wrap gap-2 py-1.5">
              <div className="flex items-center gap-2">
                <span className="panel-title">盘中异动流</span>
                <span className="num panel-meta">{filteredAnomalies.length} 条</span>
              </div>
              <Segmented<AnomalyDirFilter>
                size="sm"
                ariaLabel="异动方向过滤"
                value={dirFilter}
                onChange={(next) => {
                  setDirFilter(next);
                  setUnseenCount(0);
                  if (streamScrollRef.current) streamScrollRef.current.scrollTop = 0;
                }}
                options={[
                  { value: "ALL", label: "全部" },
                  { value: "bullish", label: "多头脉冲" },
                  { value: "bearish", label: "空头风险" },
                ]}
              />
            </div>

            {unseenCount > 0 && (
              <button
                type="button"
                onClick={() => {
                  streamScrollRef.current?.scrollTo({ top: 0, behavior: "smooth" });
                  setUnseenCount(0);
                }}
                style={{ zIndex: "var(--z-sticky)" }}
                className="overlay-surface absolute top-11 left-1/2 inline-flex -translate-x-1/2 items-center gap-1 px-2.5 py-1 text-xs font-medium text-accent-strong"
              >
                <ArrowUp className="h-3 w-3" />
                {unseenCount} 条新异动，点击回顶
              </button>
            )}

            <div
              ref={streamScrollRef}
              onScroll={(e) => {
                if (e.currentTarget.scrollTop <= 16 && unseenCount > 0) {
                  setUnseenCount(0);
                }
              }}
              className="panel-scroll-stable min-h-0 flex-1 overflow-y-auto"
            >
              <table className="dt">
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>标的</th>
                    <th>异动类型</th>
                    <th className="text-right">涨跌幅</th>
                    <th>盘口明细</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredAnomalies.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="py-8 text-center text-faint">
                        当前筛选方向暂无异动记录
                      </td>
                    </tr>
                  ) : (
                    filteredAnomalies.map((a, idx) => (
                      <tr
                        key={`${a.symbol}-${a.time}-${idx}`}
                        {...interactiveRowProps(() =>
                          navigate(`/technical/${encodeURIComponent(a.symbol)}`)
                        )}
                        className="group cursor-pointer"
                      >
                        <td className="num whitespace-nowrap text-xs text-faint">{a.time}</td>
                        <td className="whitespace-nowrap">
                          <div className="relative flex items-center gap-1.5">
                            <span className="font-medium text-fg-strong">{a.name}</span>
                            <QuickSymActions symbol={a.symbol} overlay />
                          </div>
                        </td>
                        <td className="whitespace-nowrap">
                          <div className="flex items-center gap-1">
                            <span
                              className="tag"
                              style={{
                                color:
                                  a.direction === "bullish"
                                    ? "var(--color-up)"
                                    : "var(--color-down)",
                                borderColor:
                                  a.direction === "bullish"
                                    ? "var(--color-up)"
                                    : "var(--color-down)",
                              }}
                            >
                              {a.type}
                            </span>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.preventDefault();
                                e.stopPropagation();
                                openLinkage({ concept: a.theme, symbol: a.symbol });
                              }}
                              className="inline-flex items-center gap-0.5 rounded border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
                              title="秒查同板块前排/中军/20cm分时对比与防诱多诊断"
                            >
                              <Radar className="h-2.5 w-2.5" />
                              {a.theme}
                            </button>
                          </div>
                        </td>
                        <td
                          className={`num whitespace-nowrap text-right font-medium ${trendClass(
                            a.pct_chg
                          )}`}
                        >
                          {formatPct(a.pct_chg)}
                        </td>
                        <td className="text-xs text-muted">{a.detail}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>

          {/* 右侧板块与个股主力资金流向（双弹性面板平分高度） */}
          <div className="flex flex-col gap-4 xl:col-span-6 xl:h-[calc(100vh-19rem)]">
            <Panel
              fill
              className="min-h-[200px] flex-1"
              title="主线板块主力资金流向"
              meta="超大单 + 大单净额"
            >
              <table className="dt">
                <thead>
                  <tr>
                    <th>板块 / 题材</th>
                    <th className="text-right">平均涨幅</th>
                    <th className="text-right">主力净流入</th>
                    <th className="text-right">净占比</th>
                    <th>领涨股</th>
                  </tr>
                </thead>
                <tbody>
                  {(data?.sector_flows || []).map((sf, idx) => (
                    <tr
                      key={`${sf.theme}-${idx}`}
                      onClick={() => openLinkage({ concept: sf.theme })}
                      className="cursor-pointer"
                      title="点击查看该板块五类角色分时联动与防诱多诊断"
                    >
                      <td className="whitespace-nowrap font-medium text-fg-strong hover:text-accent">
                        {sf.theme}
                      </td>
                      <td className={`num text-right ${trendClass(sf.avg_pct_chg)}`}>
                        {formatPct(sf.avg_pct_chg)}
                      </td>
                      <td className={`num text-right font-medium ${trendClass(sf.main_net_inflow)}`}>
                        {sf.main_net_inflow > 0 ? "+" : ""}
                        {formatAmount(sf.main_net_inflow)}
                      </td>
                      <td className={`num text-right ${trendClass(sf.main_net_ratio)}`}>
                        {formatPct(sf.main_net_ratio)}
                      </td>
                      <td className="whitespace-nowrap text-xs">
                        <span className="text-fg">{sf.leader_name}</span>{" "}
                        <span className={`num ${trendClass(sf.leader_pct)}`}>
                          {formatPct(sf.leader_pct)}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Panel>

            <Panel
              fill
              className="min-h-[220px] flex-1"
              title="个股主力资金排行"
              actions={
                <Segmented
                  size="sm"
                  ariaLabel="主力流向榜单切换"
                  value={flowTab}
                  onChange={setFlowTab}
                  options={[
                    { value: "inflow", label: "主力净流入 TOP" },
                    { value: "outflow", label: "主力净流出 TOP" },
                  ]}
                />
              }
            >
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的</th>
                    <SortableTh
                      label="涨跌幅"
                      field="pct_chg"
                      activeKey={flowSort.sortKey}
                      direction={flowSort.sortDir}
                      onToggle={flowSort.toggleSort}
                    />
                    <SortableTh
                      label="主力净额"
                      field="main_net"
                      activeKey={flowSort.sortKey}
                      direction={flowSort.sortDir}
                      onToggle={flowSort.toggleSort}
                    />
                    <SortableTh
                      label="净占比"
                      field="main_ratio"
                      activeKey={flowSort.sortKey}
                      direction={flowSort.sortDir}
                      onToggle={flowSort.toggleSort}
                    />
                    <SortableTh
                      label="超大单净额"
                      field="super_net"
                      activeKey={flowSort.sortKey}
                      direction={flowSort.sortDir}
                      onToggle={flowSort.toggleSort}
                    />
                  </tr>
                </thead>
                <tbody>
                  {flowSort.sortedRows.map((st) => (
                    <tr
                      key={st.symbol}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(st.symbol)}`)
                      )}
                      className="group cursor-pointer"
                    >
                      <td className="whitespace-nowrap">
                        <div className="relative flex items-center gap-1.5">
                          <span className="font-medium text-fg-strong">{st.name}</span>
                          <span className="num text-xs text-faint">{st.symbol}</span>
                          {st.divergence_tag && (
                            <span
                              className="tag text-2xs"
                              style={{
                                color: st.divergence_tag.includes("出货")
                                  ? "var(--color-warn)"
                                  : "var(--color-accent)",
                              }}
                            >
                              {st.divergence_tag}
                            </span>
                          )}
                          <QuickSymActions symbol={st.symbol} overlay />
                        </div>
                      </td>
                      <td className={`num text-right ${trendClass(st.pct_chg)}`}>
                        {formatPct(st.pct_chg)}
                      </td>
                      <td className={`num text-right font-medium ${trendClass(st.main_net_inflow)}`}>
                        <MicroBar value={st.main_net_inflow} max={maxMainNet}>
                          {st.main_net_inflow > 0 ? "+" : ""}
                          {formatAmount(st.main_net_inflow)}
                        </MicroBar>
                      </td>
                      <td className={`num text-right ${trendClass(st.main_net_ratio)}`}>
                        {formatPct(st.main_net_ratio)}
                      </td>
                      <td className={`num text-right ${trendClass(st.super_large_net)}`}>
                        {st.super_large_net != null && st.super_large_net > 0 ? "+" : ""}
                        {formatAmount(st.super_large_net)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Panel>
          </div>
        </div>
      </DataState>
      <ThemeLeaderModal
        open={Boolean(themeModal)}
        concept={themeModal?.concept || ""}
        focusSymbol={themeModal?.symbol || ""}
        onClose={() => setThemeModal(null)}
      />
    </div>
  );
}
