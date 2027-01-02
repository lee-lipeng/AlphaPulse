/**
 * 国家队深度动向推演、多季度持仓穿透与 18 大宽基 ETF 交易所真实份额长周期工作台（NationalEtfPage）：
 * - 对齐沪深交易所 T-1 官方真实份额 × 官方单位净值（与东财/同花顺口径一致）；
 * - 支持近 3 月 / 半年 / 1 年 / 2 年长周期时间线自由切换、可调显示范围以及单品/同指数合并/全宽基三视角；
 * - 新增国家队深度动向推演模块（阶段周期识别、核心宽基波段成本锚与水位分位、疑似集体大额出手时间轴、风格结构拆解）；
 * - 国家队季报持仓穿透升级为近 8 季度多报告期切换 + 跨季持仓演变趋势图。
 */

import { BarChart3, Compass, RefreshCw } from "lucide-react";
import { MultiAssetToolboxPanel } from "../components/widgets/MultiAssetToolboxPanel";
import {
  AutoRefreshControl,
  Button,
  DataState,
  MicroBar,
  PageHeader,
  Panel,
  Segmented,
  SkeletonMetrics,
  SortableTh,
  interactiveRowProps,
} from "../components/ui/primitives";
import { preferSocketQuote } from "../hooks/useMarketSocket";
import { formatAmount, formatPct, trendClass } from "../lib/format";
import { type ChartPerspective, type WindowOption, EtfLongTimelineChart } from "./NationalEtfPage.state";
import { renderFlowAnalysis } from "./NationalEtfPage.FlowAnalysis";
import { VolumeAnalysisSection } from "./NationalEtfPage.VolumeAnalysis";
import { useNationalEtfPageState } from "./NationalEtfPage.state";

export function NationalEtfPage() {
  const state = useNationalEtfPageState();
  const { navigate, focusSymbol, setFocusSymbol, pageSection, setPageSection, windowDays, setWindowDays,
    chartMode, setChartMode, viewMode, setViewMode, queryKey, calibration, etfQuery, data,
    sum, mon, deep, cov, sharesDateFull, sharesDateShort, anchorWs, focusEtf, activeSeries,
    showSingleEtf, isRefreshing, etfSort, maxFlow1d, maxAggFlow1d, regimeColor, chartTitle,
  } = state;

  return (
    <div className="space-y-4">
      <PageHeader
        title="ETF 资金与国家队持仓"
        meta={
          data
            ? `行情截至 ${data.as_of} · 沪深交易所官方份额截至 ${data.shares_as_of || "暂无披露数据"}${
                cov?.earliest_date
                  ? ` · 时间线 ${cov.earliest_date} ~ ${cov.latest_date} (${cov.available_days}日)`
                  : ""
              }${cov?.backfill_in_progress ? " · 正在后台补齐更长交易所历史…" : ""}`
            : "上交所/深交所官方日度份额、国家队行为周期推演与多季度持仓穿透"
        }
      >
        <div className="flex flex-wrap items-center gap-2">
          <Segmented
            size="sm"
            ariaLabel="国家队与多资产工具箱切换"
            value={pageSection}
            onChange={setPageSection}
            options={[
              { value: "national", label: "国家队与18宽基" },
              { value: "toolbox", label: "全天候ETF轮动与可转债" },
            ]}
          />
          {pageSection === "national" && (
            <>
              <Button
                size="sm"
                onClick={() => calibration.mutate(queryKey)}
                disabled={isRefreshing}
                title="向沪深交易所与数据中心重新校准最新份额、净值与季报持仓"
              >
                <RefreshCw className={`h-3 w-3 ${calibration.isPending ? "animate-spin" : ""}`} />
                校准数据
              </Button>
              <AutoRefreshControl
                page="national"
                updatedAt={etfQuery.dataUpdatedAt}
                isFetching={isRefreshing}
                onRefresh={() => {
                  if (!calibration.isPending) void etfQuery.refetch();
                }}
              />
            </>
          )}
        </div>
      </PageHeader>

      {pageSection === "toolbox" ? (
        <MultiAssetToolboxPanel />
      ) : (
      <DataState
        loading={etfQuery.isLoading && !data}
        error={!data ? etfQuery.error : null}
        onRetry={() => void etfQuery.refetch()}
        skeleton={<SkeletonMetrics cols={6} />}
      >
        {sum && mon && (
          <section className="panel overflow-hidden">
            <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-3 lg:grid-cols-6">
              <div className="min-w-0 bg-panel px-3 py-2.5">
                <div className="truncate text-xs text-faint">18宽基总规模</div>
                <div className="num mt-1 whitespace-nowrap text-md font-semibold text-fg-strong">
                  {sum.total_aum_yi ? `${sum.total_aum_yi.toFixed(0)}亿` : "—"}
                </div>
              </div>
              <div
                className="min-w-0 bg-panel px-3 py-2.5"
                title={
                  sharesDateFull
                    ? `沪深交易所官方份额披露日 ${sharesDateFull} 的单日净申赎（交易所官方份额通常滞后一个交易日披露）`
                    : "沪深交易所最新官方份额披露日的单日净申赎"
                }
              >
                <div className="truncate text-xs text-faint">
                  {sharesDateFull ? `${sharesDateFull} 净申赎` : "最新披露日净申赎"}
                </div>
                <div
                  className={`num mt-1 whitespace-nowrap text-md font-semibold ${trendClass(sum.total_net_flow_1d)}`}
                >
                  {(sum.total_net_flow_1d ?? 0) > 0 ? "+" : ""}
                  {formatAmount(sum.total_net_flow_1d)}
                </div>
              </div>
              <div
                className="min-w-0 bg-panel px-3 py-2.5"
                title={sharesDateFull ? `截至官方份额披露日 ${sharesDateFull} 的近5个交易日累计净流` : undefined}
              >
                <div className="truncate text-xs text-faint">近5日净流</div>
                <div
                  className={`num mt-1 whitespace-nowrap text-md font-semibold ${trendClass(sum.total_net_flow_5d)}`}
                >
                  {(sum.total_net_flow_5d ?? 0) > 0 ? "+" : ""}
                  {formatAmount(sum.total_net_flow_5d)}
                </div>
              </div>
              <div
                className="min-w-0 bg-panel px-3 py-2.5"
                title={sharesDateFull ? `截至官方份额披露日 ${sharesDateFull} 的近20个交易日累计净流` : undefined}
              >
                <div className="truncate text-xs text-faint">近20日净流</div>
                <div
                  className={`num mt-1 whitespace-nowrap text-md font-semibold ${trendClass(sum.total_net_flow_20d || 0)}`}
                >
                  {sum.total_net_flow_20d != null
                    ? `${sum.total_net_flow_20d > 0 ? "+" : ""}${formatAmount(sum.total_net_flow_20d)}`
                    : "—"}
                </div>
              </div>
              <div className="min-w-0 bg-panel px-3 py-2">
                <div className="truncate text-xs text-faint">大盘 / 中小盘 5日</div>
                <div className="num mt-0.5 space-y-0.5 text-xs font-semibold leading-tight">
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-2xs font-normal text-faint">大盘</span>
                    <span className={trendClass(sum.large_cap_5d)}>
                      {(sum.large_cap_5d ?? 0) > 0 ? "+" : ""}
                      {formatAmount(sum.large_cap_5d)}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-2xs font-normal text-faint">中小</span>
                    <span className={trendClass(sum.mid_small_5d)}>
                      {(sum.mid_small_5d ?? 0) > 0 ? "+" : ""}
                      {formatAmount(sum.mid_small_5d)}
                    </span>
                  </div>
                </div>
              </div>
              <div className="min-w-0 bg-panel px-3 py-2.5">
                <div className="truncate text-xs text-faint">国家队行为阶段</div>
                <div className={`mt-1 truncate text-sm font-semibold ${regimeColor}`}>
                  {deep?.regime_phase || mon.alert_level}
                  <span className="num ml-1 text-2xs text-muted">
                    ({mon.overall_score.toFixed(0)}分)
                  </span>
                </div>
              </div>
            </div>
          </section>
        )}

        {/* 第一行：宽基 ETF 当日成交量与过去 20 日均量爆量实时统计分析 */}
        <VolumeAnalysisSection state={state} />

        {/* 第二行：宽基真实份额矩阵 + 长周期双轴份额与净流图 */}
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <Panel
            fill
            className="min-h-[380px] min-w-0 xl:col-span-7 xl:max-h-[455px]"
            title="宽基 ETF 交易所真实份额与资金流矩阵"
            meta={sharesDateFull ? `官方份额截至 ${sharesDateFull}` : undefined}
            actions={
              <Segmented<"items" | "index_agg">
                size="sm"
                ariaLabel="宽基汇总模式"
                value={viewMode}
                onChange={setViewMode}
                options={[
                  { value: "items", label: "18只单品明细" },
                  { value: "index_agg", label: "按跟踪指数合并" },
                ]}
              />
            }
          >
            <div className="overflow-x-auto">
            {viewMode === "index_agg" && data?.index_aggregates ? (
              <table className="dt">
                <thead>
                  <tr>
                    <th>跟踪指数</th>
                    <th>风格</th>
                    <th className="text-right">合计份额(亿份)</th>
                    <th className="text-right">合计规模(亿)</th>
                    <th
                      className="text-right"
                      title={
                        sharesDateFull
                          ? `沪深交易所官方份额披露日 ${sharesDateFull} 的单日合并净申赎`
                          : "最新交易所官方份额披露日的单日合并净申赎"
                      }
                    >
                      {sharesDateShort ? `${sharesDateShort}合并净流` : "披露日合并净流"}
                    </th>
                    <th className="text-right">5日合并净流</th>
                    <th className="text-right">20日合并净流</th>
                  </tr>
                </thead>
                <tbody>
                  {data.index_aggregates.map((ag) => (
                    <tr
                      key={ag.index_name}
                      {...interactiveRowProps(() => {
                        if (ag.lead_symbol) setFocusSymbol(ag.lead_symbol);
                        setChartMode("index");
                      })}
                      className="cursor-pointer"
                    >
                      <td className="whitespace-nowrap font-medium text-fg-strong">
                        {ag.index_name}{" "}
                        <span className="text-2xs text-faint">({ag.etf_count}只)</span>
                      </td>
                      <td className="whitespace-nowrap text-xs text-muted">{ag.style}</td>
                      <td className="num text-right text-fg">
                        {ag.total_shares_yi?.toFixed(2) ?? "—"}
                        {ag.shares_change_1d_yi != null && ag.shares_change_1d_yi !== 0 && (
                          <span
                            className={`ml-1 text-2xs ${trendClass(ag.shares_change_1d_yi)}`}
                          >
                            ({ag.shares_change_1d_yi > 0 ? "+" : ""}
                            {ag.shares_change_1d_yi.toFixed(1)})
                          </span>
                        )}
                      </td>
                      <td className="num text-right text-fg">{ag.total_aum_yi.toFixed(1)}</td>
                      <td className={`num text-right font-medium ${trendClass(ag.net_flow_1d)}`}>
                        <MicroBar value={ag.net_flow_1d} max={maxAggFlow1d}>
                          {ag.net_flow_1d > 0 ? "+" : ""}
                          {formatAmount(ag.net_flow_1d)}
                        </MicroBar>
                      </td>
                      <td className={`num text-right ${trendClass(ag.net_flow_5d)}`}>
                        {ag.net_flow_5d > 0 ? "+" : ""}
                        {formatAmount(ag.net_flow_5d)}
                      </td>
                      <td className={`num text-right ${trendClass(ag.net_flow_20d)}`}>
                        {ag.net_flow_20d > 0 ? "+" : ""}
                        {formatAmount(ag.net_flow_20d)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <table className="dt">
                <thead>
                  <tr>
                    <th className="px-2">宽基 ETF / 溢价</th>
                    <SortableTh
                      label="现价 / 涨跌"
                      field="pct_chg"
                      activeKey={etfSort.sortKey}
                      direction={etfSort.sortDir}
                      onToggle={etfSort.toggleSort}
                      className="px-1.5"
                    />
                    <SortableTh
                      label="份额(亿)"
                      field="shares_yi"
                      activeKey={etfSort.sortKey}
                      direction={etfSort.sortDir}
                      onToggle={etfSort.toggleSort}
                      className="px-1.5"
                    />
                    <SortableTh
                      label="规模"
                      field="aum_yi"
                      activeKey={etfSort.sortKey}
                      direction={etfSort.sortDir}
                      onToggle={etfSort.toggleSort}
                      className="px-1.5"
                    />
                    <SortableTh
                      label={sharesDateShort ? `${sharesDateShort}净流` : "披露日净流"}
                      field="flow_1d"
                      activeKey={etfSort.sortKey}
                      direction={etfSort.sortDir}
                      onToggle={etfSort.toggleSort}
                      className="px-1.5"
                      title={
                        sharesDateFull
                          ? `沪深交易所官方份额披露日 ${sharesDateFull} 的单日净申赎`
                          : "最新交易所官方份额披露日的单日净申赎"
                      }
                    />
                    <SortableTh
                      label="5日净流"
                      field="flow_5d"
                      activeKey={etfSort.sortKey}
                      direction={etfSort.sortDir}
                      onToggle={etfSort.toggleSort}
                      className="px-1.5"
                    />
                    <SortableTh
                      label="20日净流"
                      field="flow_20d"
                      activeKey={etfSort.sortKey}
                      direction={etfSort.sortDir}
                      onToggle={etfSort.toggleSort}
                      className="px-1.5"
                    />
                  </tr>
                </thead>
                <tbody>
                  {etfSort.sortedRows.map((row) => {
                    const selected = row.symbol === focusSymbol;
                    const prem = row.premium_rate_pct ?? row.iopv_premium_pct;
                    const shChg = row.shares_change_1d_yi;
                    const liveQ = preferSocketQuote(anchorWs.quotes[row.symbol], undefined);
                    const livePrice = liveQ && liveQ.price > 0 ? liveQ.price : row.price;
                    const livePct = liveQ ? liveQ.pct_chg : row.pct_chg;
                    const rowShareDate = row.shares_as_of || sharesDateFull;
                    return (
                      <tr
                        key={row.symbol}
                        {...interactiveRowProps(() => showSingleEtf(row.symbol))}
                        className={`cursor-pointer ${selected ? "bg-raised" : ""}`}
                      >
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <div className="flex items-center gap-1.5">
                            <span className="font-medium text-fg-strong">{row.name}</span>
                            {row.national_core && (
                              <span className="tag text-2xs text-accent">护盘锚</span>
                            )}
                          </div>
                          <div className="mt-0.5 flex items-center gap-1.5 text-2xs text-faint">
                            <span className="num">{row.symbol}</span>
                            <span>·</span>
                            <span>{row.index_name}</span>
                            {prem != null && (
                              <span className={`num ${trendClass(prem)}`}>
                                (溢{prem > 0 ? "+" : ""}
                                {prem.toFixed(2)}%)
                              </span>
                            )}
                          </div>
                        </td>
                        <td
                          className={`num px-1.5 whitespace-nowrap text-right ${trendClass(
                            livePct
                          )}`}
                        >
                          <div>{livePrice.toFixed(3)}</div>
                          <div className="text-2xs">{formatPct(livePct)}</div>
                        </td>
                        <td
                          className="num px-1.5 whitespace-nowrap text-right text-fg"
                          title={rowShareDate ? `官方份额截至 ${rowShareDate}` : undefined}
                        >
                          <div>{row.shares_yi.toFixed(2)}</div>
                          {shChg != null && (
                            <div className={`text-2xs ${trendClass(shChg)}`}>
                              {shChg > 0 ? "+" : ""}
                              {shChg.toFixed(2)}
                            </div>
                          )}
                        </td>
                        <td className="num px-1.5 whitespace-nowrap text-right text-fg">
                          {row.aum_yi.toFixed(1)}
                        </td>
                        <td
                          className={`num px-1.5 whitespace-nowrap text-right font-medium ${trendClass(
                            row.net_flow_1d
                          )}`}
                          title={rowShareDate ? `${rowShareDate} 官方份额单日净申赎` : undefined}
                        >
                          <MicroBar value={row.net_flow_1d} max={maxFlow1d}>
                            {row.net_flow_1d > 0 ? "+" : ""}
                            {formatAmount(row.net_flow_1d)}
                          </MicroBar>
                        </td>
                        <td
                          className={`num px-1.5 whitespace-nowrap text-right ${trendClass(
                            row.net_flow_5d
                          )}`}
                        >
                          {row.net_flow_5d > 0 ? "+" : ""}
                          {formatAmount(row.net_flow_5d)}
                        </td>
                        <td
                          className={`num px-1.5 whitespace-nowrap text-right ${trendClass(
                            row.net_flow_20d
                          )}`}
                        >
                          {row.net_flow_20d > 0 ? "+" : ""}
                          {formatAmount(row.net_flow_20d)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
            </div>
          </Panel>

          <Panel
            className="min-w-0 xl:col-span-5"
            title={chartTitle}
            meta={
              activeSeries.length > 0
                ? `${activeSeries[0].trade_date} ~ ${activeSeries[activeSeries.length - 1].trade_date} · ${activeSeries.length} 个交易日${
                    cov?.backfill_in_progress ? "（历史补齐中…）" : ""
                  }`
                : undefined
            }
            actions={
              <div className="flex items-center gap-1">
                <Button
                  size="sm"
                  onClick={() => navigate(`/trend?symbol=${encodeURIComponent(focusSymbol)}`)}
                >
                  <Compass className="h-3 w-3 text-accent" />
                  左右侧
                </Button>
                <Button
                  size="sm"
                  onClick={() => navigate(`/technical/${encodeURIComponent(focusSymbol)}`)}
                >
                  <BarChart3 className="h-3 w-3 text-accent" />
                  日K线
                </Button>
              </div>
            }
            bodyClassName="p-3 space-y-2.5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Segmented<ChartPerspective>
                size="sm"
                ariaLabel="图表观察维度"
                value={chartMode}
                onChange={setChartMode}
                options={[
                  { value: "single", label: "单品份额" },
                  { value: "index", label: "同指数合并" },
                  { value: "all", label: "18宽基合计" },
                ]}
              />
              <Segmented<WindowOption>
                size="sm"
                ariaLabel="历史时间窗口"
                value={windowDays}
                onChange={setWindowDays}
                options={[
                  { value: "60", label: "近3月" },
                  { value: "120", label: "近半年" },
                  { value: "250", label: "近1年" },
                  { value: "500", label: "近2年" },
                ]}
              />
            </div>
            {activeSeries.length > 0 ? (
              <EtfLongTimelineChart
                series={activeSeries}
                title={focusEtf?.index_name || focusSymbol}
                mode={chartMode}
                resetKey={windowDays}
              />
            ) : (
              <div className="grid h-[310px] place-items-center text-sm text-muted" role="status">
                {etfQuery.isFetching ? "正在加载份额时间线…" : "当前视角暂无份额历史"}
              </div>
            )}
          </Panel>
        </div>{renderFlowAnalysis(state)}</DataState>
      )}
    </div>
  );
}
