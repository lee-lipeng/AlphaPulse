import { Radar } from "lucide-react";
import { DataState, MicroBar, Panel, SkeletonMetrics, Tooltip, interactiveRowProps } from "../components/ui/primitives";
import { MarketCycleResonanceCard } from "../components/widgets/MarketCycleResonanceCard";
import { formatPct, trendClass } from "../lib/format";
import { BreadthHistoryChart, RRG_QUADRANT_LABEL, IndustryRrgChart } from "./TrendSidesPage.state";
import type { useTrendSidesPageState } from "./TrendSidesPage.state";
import { renderSideComparison } from "./TrendSidesPage.SideComparison";

export function renderTrendAnalysis(state: NonNullable<ReturnType<typeof useTrendSidesPageState>>) {
  const { navigate, openLinkage, trendQuery, selectTargetSymbol, trend, lrData, b } = state;
  return (<>

      <DataState
        loading={trendQuery.isLoading && !trend}
        error={!trend ? trendQuery.error : null}
        onRetry={() => void trendQuery.refetch()}
        skeleton={<SkeletonMetrics cols={6} />}
      >
        {trend && b && (
          <section className="panel panel-hero overflow-hidden">
            <div className="grid grid-cols-2 gap-px bg-line @[580px]/main:grid-cols-3 @[960px]/main:grid-cols-6">
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">大盘周期定调</div>
                <div className="mt-1 text-md font-semibold text-fg-strong">
                  {trend.market_regime}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">上证趋势阶段</div>
                <div className="mt-1 text-md font-semibold text-accent">{trend.sh_phase}</div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">当前领涨风格</div>
                <div className="mt-1 text-md font-semibold text-fg-strong">
                  {trend.leading_style}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">
                  站上 MA20 宽度 {b.sample_count ? `(${b.sample_count}只)` : ""}
                </div>
                <div className="num mt-1 text-lg font-semibold text-fg-strong">
                  {b.pct_above_ma20 != null ? `${b.pct_above_ma20.toFixed(1)}%` : "—"}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">站上 MA60 / MA250</div>
                <div className="num mt-1 text-md font-semibold text-fg">
                  {b.pct_above_ma60 != null ? `${b.pct_above_ma60.toFixed(0)}%` : "—"} /{" "}
                  {b.pct_above_ma250 != null ? `${b.pct_above_ma250.toFixed(0)}%` : "—"}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">20日新高-新低 (NH-NL)</div>
                <div className={`num mt-1 text-lg font-semibold ${trendClass(b.nh_nl_diff)}`}>
                  {b.nh_nl_diff > 0 ? `+${b.nh_nl_diff}` : b.nh_nl_diff}{" "}
                  <span className="text-xs font-normal text-faint">
                    ({b.nh_count}/{b.nl_count})
                  </span>
                </div>
              </div>
            </div>

            {trend.macro_overview && (
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line bg-canvas px-3.5 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-4">
                  {trend.macro_overview.erp?.erp_pct != null && (
                    <span>
                      沪深300 ERP：
                      <strong className="num text-accent">
                        {trend.macro_overview.erp.erp_pct.toFixed(2)}%
                      </strong>
                      {trend.macro_overview.erp.percentile_5y != null && (
                        <span className="num ml-1 text-muted">
                          (近5年 {trend.macro_overview.erp.percentile_5y.toFixed(0)}% 分位 ·{" "}
                          {trend.macro_overview.erp.regime})
                        </span>
                      )}
                    </span>
                  )}
                  <span className="text-muted">
                    跨资产：
                    <strong className="text-fg-strong">
                      {trend.macro_overview.stock_bond_seesaw.regime}
                    </strong>
                  </span>
                </div>
                {trend.macro_overview.futures_basis.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2.5">
                    {trend.macro_overview.futures_basis.map((fb) => (
                      <span
                        key={fb.contract}
                        className="num text-xs"
                        title={`${fb.name}: 期指 ${fb.futures_price} vs 现货 ${fb.spot_price} (${fb.status})`}
                      >
                        <span className="text-muted">{fb.contract}</span>{" "}
                        <span className={trendClass(fb.basis_points)}>
                          {fb.basis_points > 0 ? `+${fb.basis_points}` : fb.basis_points} (年化
                          {fb.annualized_basis_pct > 0 ? "+" : ""}
                          {fb.annualized_basis_pct}%)
                        </span>
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}
          </section>
        )}

        {/* 跨市场五维周期顶底共振温度计 */}
        <MarketCycleResonanceCard />

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <Panel
            className="xl:col-span-7"
            title="核心指数趋势周期坐标"
            meta="MA20 / MA60 / MA250 结构与 20 日乖离"
          >
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>指数</th>
                    <th className="text-right">最新点位</th>
                    <th className="text-right">5日 / 20日</th>
                    <th className="text-right">MA20</th>
                    <th className="text-right">MA60</th>
                    <th className="text-right">BIAS20</th>
                    <th>趋势周期</th>
                  </tr>
                </thead>
                <tbody>
                  {(trend?.index_trends || []).map((idx) => {
                    const missingBars = idx.close <= 0;
                    return (
                      <tr
                        key={idx.symbol}
                        {...interactiveRowProps(() =>
                          navigate(`/technical/${encodeURIComponent(idx.symbol)}`)
                        )}
                        className="cursor-pointer"
                      >
                        <td className="whitespace-nowrap">
                          <span className="font-medium text-fg-strong">{idx.name}</span>{" "}
                          <span className="num text-xs text-faint">{idx.symbol}</span>
                        </td>
                        <td className="num text-right font-medium text-fg-strong">
                          {missingBars ? <span className="text-faint">—</span> : idx.close.toFixed(2)}
                        </td>
                        <td className="num whitespace-nowrap text-right text-xs">
                          {missingBars ? (
                            <span className="text-faint">—</span>
                          ) : (
                            <>
                              <span className={trendClass(idx.ret_5d)}>{formatPct(idx.ret_5d)}</span>
                              <span className="mx-1 text-faint">/</span>
                              <span className={trendClass(idx.ret_20d)}>{formatPct(idx.ret_20d)}</span>
                            </>
                          )}
                        </td>
                        <td className="num text-right text-muted">
                          {missingBars ? "—" : idx.ma20.toFixed(1)}
                        </td>
                        <td className="num text-right text-muted">
                          {missingBars ? "—" : idx.ma60.toFixed(1)}
                        </td>
                        <td
                          className={`num text-right ${
                            missingBars ? "text-faint" : trendClass(idx.bias20)
                          }`}
                        >
                          {missingBars ? "—" : formatPct(idx.bias20)}
                        </td>
                        <td className="whitespace-nowrap">
                          {missingBars ? (
                            <span className="inline-flex items-center gap-1">
                              <span className="tag text-faint">{idx.phase}</span>
                              <Tooltip
                                align="right"
                                content="该指数历史日线样本不足 20 根，暂无法计算 MA20/MA60 趋势分期；可点击进入个股分析触发强制同步或前往市场全景执行全市场落湖。"
                              />
                            </span>
                          ) : (
                            <span className="tag">{idx.phase}</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Panel>

          <Panel
            className="xl:col-span-5"
            title="市场宽度演进"
            meta={b?.regime || "近30交易日站上均线占比"}
            bodyClassName="p-3"
          >
            <BreadthHistoryChart history={trend?.breadth_history || []} />
          </Panel>
        </div>

        {/* 四大风格轮动矩阵 */}
        <Panel title="市场风格轮动矩阵" meta="点击或按 Enter 立即在下方展开该宽基左右侧评测">
          <div className="overflow-x-auto">
            <table className="dt">
              <thead>
                <tr>
                  <th>风格类别</th>
                  <th>代表宽基 ETF</th>
                  <th className="text-right">现价</th>
                  <th className="text-right">5日涨跌</th>
                  <th className="text-right">20日涨跌</th>
                  <th className="text-right">60日涨跌</th>
                  <th className="text-right">20日相对沪深300超额</th>
                  <th>动量状态</th>
                </tr>
              </thead>
              <tbody>
                {(trend?.style_matrix || []).map((st) => (
                  <tr
                    key={st.symbol}
                    {...interactiveRowProps(() => selectTargetSymbol(st.symbol))}
                    className={`cursor-pointer ${
                      lrData?.symbol === st.symbol ? "bg-raised/80" : ""
                    }`}
                  >
                    <td className="whitespace-nowrap font-medium text-fg-strong">{st.style}</td>
                    <td className="whitespace-nowrap text-muted">
                      {st.name} <span className="num text-xs text-faint">{st.symbol}</span>
                    </td>
                    <td className="num text-right text-fg">{st.price.toFixed(3)}</td>
                    <td className={`num text-right ${trendClass(st.ret_5d)}`}>
                      {formatPct(st.ret_5d)}
                    </td>
                    <td className={`num text-right font-medium ${trendClass(st.ret_20d)}`}>
                      {formatPct(st.ret_20d)}
                    </td>
                    <td className={`num text-right ${trendClass(st.ret_60d)}`}>
                      {formatPct(st.ret_60d)}
                    </td>
                    <td className={`num text-right ${trendClass(st.rel_vs_hs300_20d)}`}>
                      {formatPct(st.rel_vs_hs300_20d)}
                    </td>
                    <td className="whitespace-nowrap">
                      <span className="tag">{st.momentum_tag}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>

        {/* OPT-24：30+ 核心行业 ECharts RRG 相对轮动四象限轨迹图 + 行业宽度与拥挤度排序表 */}
        {trend?.industry_rrg && trend.industry_rrg.length > 0 && (
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
            <Panel
              className="xl:col-span-6"
              title="行业 RRG 相对轮动四象限图（近5日轨迹）"
              meta="相对沪深300标准化强弱 · ★ 高亮刚从左上「改善」切入右上「领涨」新主线"
              bodyClassName="p-2"
            >
              <IndustryRrgChart items={trend.industry_rrg} />
            </Panel>

            <Panel
              className="xl:col-span-6"
              title="核心行业宽度与拥挤度排序"
              meta={`覆盖 ${trend.industry_rrg.length} 个行业 · 宽度 >85% 且成交占比处近60日极值提示「高拥挤防兑现」`}
            >
              <div className="max-h-[356px] overflow-y-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th>行业 (家数)</th>
                      <th className="text-right">站上 MA20 宽度</th>
                      <th className="text-right">成交占比 / 60日分位</th>
                      <th className="text-right">20日涨跌</th>
                      <th>RRG 象限 / 提示</th>
                    </tr>
                  </thead>
                  <tbody>
                    {trend.industry_rrg.map((row) => {
                      const qColor =
                        row.is_entering_leading
                          ? "var(--color-accent)"
                          : row.quadrant === "Leading"
                            ? "var(--color-up)"
                            : row.quadrant === "Weakening"
                              ? "var(--color-warn)"
                              : row.quadrant === "Improving"
                                ? "var(--color-ok)"
                                : "var(--color-muted)";
                      return (
                        <tr key={row.industry}>
                          <td className="whitespace-nowrap">
                            <span className="font-medium text-fg-strong">{row.industry}</span>
                            <span className="num ml-1 text-2xs text-faint">({row.stock_count})</span>
                          </td>
                          <td className="num whitespace-nowrap text-right">
                            <MicroBar
                              value={row.pct_above_ma20}
                              max={100}
                              tone={row.pct_above_ma20 > 85 ? "up" : "accent"}
                            >
                              {row.pct_above_ma20.toFixed(1)}%
                            </MicroBar>
                          </td>
                          <td className="num whitespace-nowrap text-right text-xs text-muted">
                            {row.turnover_share_pct > 0 ? (
                              <>
                                {row.turnover_share_pct.toFixed(2)}%{" "}
                                <span
                                  className={`text-2xs ${
                                    row.turnover_share_pct_rank_60d >= 95
                                      ? "font-semibold text-danger"
                                      : "text-faint"
                                  }`}
                                  title={
                                    row.turnover_share_pct_rank_60d >= 95
                                      ? "近60日成交占比处于极值高位（≥95%分位），谨防短线拥挤踩踏"
                                      : undefined
                                  }
                                >
                                  ({row.turnover_share_pct_rank_60d.toFixed(0)}%)
                                </span>
                              </>
                            ) : (
                              <span className="text-faint">—</span>
                            )}
                          </td>
                          <td className={`num whitespace-nowrap text-right ${trendClass(row.ret_20d)}`}>
                            {formatPct(row.ret_20d)}
                          </td>
                          <td className="whitespace-nowrap">
                            <div className="flex flex-wrap items-center gap-1">
                              <span
                                className="tag text-2xs"
                                style={{ borderColor: qColor, color: qColor }}
                              >
                                {row.is_entering_leading
                                  ? "★新切入领涨"
                                  : RRG_QUADRANT_LABEL[row.quadrant]}
                              </span>
                              {row.crowding_alert && (
                                <span
                                  className="tag text-2xs font-medium"
                                  style={{
                                    borderColor: "var(--color-warn)",
                                    color: "var(--color-warn)",
                                  }}
                                >
                                  {row.crowding_label || "高拥挤防兑现"}
                                </span>
                              )}
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  openLinkage({ concept: row.industry });
                                }}
                                className="inline-flex items-center gap-0.5 rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
                                title={`一键打开「${row.industry}」盘中五类角色分时联动对比抽屉`}
                              >
                                <Radar className="h-2.5 w-2.5" />
                                联动
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </Panel>
          </div>
        )}
      </DataState>

      {/* 左侧交易 vs 右侧交易双视角分析器 */}
      {renderSideComparison(state)}
    </>);
}
