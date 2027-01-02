import { Select } from "../components/ui/FormControls";
import { Button, Panel, QuickSymActions, Segmented, SortableTh, interactiveRowProps } from "../components/ui/primitives";
import { preferSocketQuote } from "../hooks/useMarketSocket";
import { formatAmount, formatPct, trendClass } from "../lib/format";
import { HoldingsTimelineChart } from "./NationalEtfPage.state";
import type { useNationalEtfPageState } from "./NationalEtfPage.state";

export function renderFlowAnalysis(state: NonNullable<ReturnType<typeof useNationalEtfPageState>>) {
  const { navigate, setFocusSymbol, setChartMode, rightSubTab, setRightSubTab, category, setCategory,
    reportPeriod, setReportPeriod, data, mon, deep, sharesDateFull, sharesDateShort, anchorWs,
    etfMatrixMap, showSingleEtf, activeReportPeriod, holdingsTimeline, hasHoldingsTimeline,
    holdSort, regimeColor,
  } = state;
  return (<>

        {/* 第二行：国家队深度动向推演（波段成本锚 + 风格偏好） + 疑似大额出手时间轴/三因子监测 */}
        {deep && (
          <div className="grid grid-cols-1 gap-4 @[1200px]/main:grid-cols-12">
            <Panel
              className="@container min-w-0 @[1200px]/main:col-span-7"
              title="国家队深度动向推演 · 成本锚、水位分位与风格偏好"
              meta={`核心8大护盘锚总规模 ${deep.core_aum_yi.toFixed(0)} 亿 · 平均水位 ${deep.avg_position_pct.toFixed(1)}% · 估算浮盈 ${deep.avg_floating_pnl_pct > 0 ? "+" : ""}${deep.avg_floating_pnl_pct.toFixed(2)}%`}
              bodyClassName="p-3.5 space-y-3"
            >
              {/* 阶段研判与核心要点 */}
              <div className="rounded-sm border border-line bg-canvas px-3 py-2.5 text-xs space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className={`text-sm font-semibold ${regimeColor}`}>
                      {deep.regime_phase}
                    </span>
                    <span className="tag text-2xs">{deep.style_verdict}</span>
                  </div>
                  <div className="num flex items-center gap-2.5 text-muted">
                    <span>
                      核心5日{" "}
                      <b className={trendClass(deep.core_flow_5d_yi)}>
                        {deep.core_flow_5d_yi > 0 ? "+" : ""}
                        {deep.core_flow_5d_yi.toFixed(1)}亿
                      </b>
                    </span>
                    <span>
                      20日{" "}
                      <b className={trendClass(deep.core_flow_20d_yi)}>
                        {deep.core_flow_20d_yi > 0 ? "+" : ""}
                        {deep.core_flow_20d_yi.toFixed(1)}亿
                      </b>
                    </span>
                    <span>
                      60日{" "}
                      <b className={trendClass(deep.core_flow_60d_yi)}>
                        {deep.core_flow_60d_yi > 0 ? "+" : ""}
                        {deep.core_flow_60d_yi.toFixed(1)}亿
                      </b>
                    </span>
                  </div>
                </div>
                <ul className="space-y-1 text-muted leading-relaxed">
                  {deep.insights.map((line, i) => (
                    <li key={i}>{line}</li>
                  ))}
                </ul>
              </div>

              {/* 8只核心护盘锚波段成本与水位表 */}
              <div className="overflow-x-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th className="px-1.5">核心护盘锚</th>
                      <th className="px-1 text-right">盘中实时</th>
                      <th
                        className="px-1 text-right"
                        title={
                          sharesDateFull
                            ? `沪深交易所官方份额截至 ${sharesDateFull}`
                            : "沪深交易所最新披露官方份额"
                        }
                      >
                        {sharesDateShort ? `${sharesDateShort}份额` : "官方份额"}
                      </th>
                      <th className="px-1 text-right">水位</th>
                      <th className="px-1 text-right">成本 / 现值</th>
                      <th className="px-1 text-right">浮盈亏</th>
                      <th className="px-1.5">动向</th>
                    </tr>
                  </thead>
                  <tbody>
                    {deep.cost_anchors.map((a) => {
                      const liveQ = preferSocketQuote(anchorWs.quotes[a.symbol], undefined);
                      const rowMeta = etfMatrixMap.get(a.symbol);
                      const livePct = liveQ?.pct_chg ?? rowMeta?.pct_chg;
                      const liveAmt = liveQ?.amount ?? rowMeta?.amount;
                      const liveVr = liveQ?.volume_ratio;
                      const isSurging = liveVr != null && liveVr >= 1.8;
                      return (
                      <tr
                        key={a.symbol}
                        {...interactiveRowProps(() => {
                          setFocusSymbol(a.symbol);
                          setChartMode("single");
                        })}
                        className="cursor-pointer"
                      >
                        <td className="px-1.5 whitespace-nowrap font-medium text-fg-strong">
                          <div>{a.name.replace(/ETF$/, "")}</div>
                          <div className="num text-2xs font-normal text-faint">
                            {a.symbol.slice(0, 6)}
                          </div>
                        </td>
                        <td className="num px-1 whitespace-nowrap text-right">
                          <span className={trendClass(livePct)}>
                            {livePct != null ? formatPct(livePct) : "—"}
                          </span>
                          {liveAmt != null && liveAmt > 0 && (
                            <span className="ml-1 text-2xs text-muted">
                              {formatAmount(liveAmt)}
                            </span>
                          )}
                          {liveVr != null && liveVr > 0 && (
                            <span
                              className={`ml-1 text-2xs ${
                                isSurging ? "font-semibold text-warn" : "text-faint"
                              }`}
                              title="盘中实时量比（≥1.8x 表示宽基异常放量，需留意护盘资金进场）"
                            >
                              {liveVr.toFixed(1)}x
                            </span>
                          )}
                        </td>
                        <td
                          className="num px-1 whitespace-nowrap text-right text-fg"
                          title={`谷底 ${a.min_shares_yi.toFixed(1)}亿(${a.min_date}) · 峰值 ${a.max_shares_yi.toFixed(1)}亿(${a.max_date}) · 低点以来净流 ${a.wave_net_flow_yi > 0 ? "+" : ""}${a.wave_net_flow_yi.toFixed(1)}亿`}
                        >
                          <div>{a.current_shares_yi.toFixed(1)}亿</div>
                          <div className="text-2xs text-faint">
                            [{a.min_shares_yi.toFixed(0)}~{a.max_shares_yi.toFixed(0)}]
                          </div>
                        </td>
                        <td className="num px-1 whitespace-nowrap text-right">
                          <div className="inline-flex items-center gap-1">
                            <div className="h-1.5 w-8 overflow-hidden rounded-full bg-raised">
                              <div
                                className="h-full bg-accent"
                                style={{ width: `${Math.min(100, Math.max(2, a.position_pct))}%` }}
                              />
                            </div>
                            <span className="text-fg">{a.position_pct.toFixed(0)}%</span>
                          </div>
                        </td>
                        <td className="num px-1 whitespace-nowrap text-right text-fg">
                          {a.est_cost_nav.toFixed(3)}/
                          <span className="text-muted">{a.current_nav.toFixed(3)}</span>
                        </td>
                        <td
                          className={`num px-1 whitespace-nowrap text-right font-medium ${trendClass(
                            a.floating_pnl_pct
                          )}`}
                        >
                          {a.floating_pnl_pct > 0 ? "+" : ""}
                          {a.floating_pnl_pct.toFixed(2)}%
                        </td>
                        <td className="px-1.5 whitespace-nowrap">
                          <span
                            className="tag text-2xs"
                            style={{
                              color:
                                a.action_tag === "持续回补" || a.action_tag === "近期增持"
                                  ? "var(--color-up)"
                                  : a.action_tag === "有序减仓" || a.action_tag === "近期流出"
                                    ? "var(--color-down)"
                                    : undefined,
                            }}
                          >
                            {a.action_tag}
                          </span>
                        </td>
                      </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* 风格资金结构对比 */}
              <div className="grid grid-cols-2 gap-2 @[700px]:grid-cols-4">
                {deep.style_preference.map((sp) => (
                  <div
                    key={sp.group}
                    className="min-w-0 rounded-sm border border-line bg-canvas px-2.5 py-2 text-xs"
                  >
                    <div className="truncate font-medium text-fg-strong">{sp.group}</div>
                    <div className="num mt-1 flex flex-wrap items-center justify-between gap-x-1 text-2xs text-muted">
                      <span className="whitespace-nowrap">20日净流</span>
                      <span className={`whitespace-nowrap font-semibold ${trendClass(sp.flow_20d_yi)}`}>
                        {sp.flow_20d_yi > 0 ? "+" : ""}
                        {sp.flow_20d_yi.toFixed(1)}亿
                      </span>
                    </div>
                    <div className="num flex flex-wrap items-center justify-between gap-x-1 text-2xs text-faint">
                      <span className="whitespace-nowrap">60日/规模</span>
                      <span className="whitespace-nowrap">
                        <span className={trendClass(sp.flow_60d_yi)}>
                          {sp.flow_60d_yi > 0 ? "+" : ""}
                          {sp.flow_60d_yi.toFixed(0)}亿
                        </span>
                        /{sp.aum_yi.toFixed(0)}亿
                      </span>
                    </div>
                  </div>
                ))}
              </div>

              <p className="border-t border-line pt-2 text-2xs leading-relaxed text-faint">
                {deep.methodology_note}
              </p>
            </Panel>

            <Panel
              className="min-w-0 @[1200px]/main:col-span-5"
              title={
                rightSubTab === "events"
                  ? "疑似国家队大额出手时间轴"
                  : "三因子疑似护盘盘面监测"
              }
              actions={
                <Segmented<"events" | "factors">
                  size="sm"
                  ariaLabel="护盘监测视角"
                  value={rightSubTab}
                  onChange={setRightSubTab}
                  options={[
                    { value: "events", label: "大额出手时间轴" },
                    { value: "factors", label: "盘面三因子" },
                  ]}
                />
              }
              bodyClassName="p-3.5"
            >
              {rightSubTab === "events" ? (
                <div className="space-y-2.5">
                  <div className="text-xs text-muted">
                    自动扫描窗口内 8 只核心护盘锚单日异常净申赎事件（识别逆势托底、集体回补与逢高派发节点）。
                  </div>
                  {deep.intervention_events.length === 0 ? (
                    <div className="py-8 text-center text-xs text-faint">
                      当前观察窗口内暂未检测到超阈值集体大额异常申赎日。
                    </div>
                  ) : (
                    <div className="max-h-[360px] overflow-y-auto">
                      <table className="dt">
                        <thead>
                          <tr>
                            <th>日期</th>
                            <th>事件判定</th>
                            <th className="text-right">核心净流(亿)</th>
                            <th className="text-right">同步/涨跌</th>
                            <th>主力标的</th>
                          </tr>
                        </thead>
                        <tbody>
                          {deep.intervention_events.map((ev) => (
                            <tr
                              key={ev.trade_date}
                              {...(ev.lead_symbol
                                ? interactiveRowProps(() => showSingleEtf(ev.lead_symbol!))
                                : {})}
                              className={ev.lead_symbol ? "cursor-pointer" : undefined}
                              title={
                                ev.lead_symbol
                                  ? `点击切换主图至当日主力标的 ${ev.lead_etf} (${ev.lead_symbol})`
                                  : undefined
                              }
                            >
                              <td className="num whitespace-nowrap text-xs text-fg">
                                {ev.trade_date}
                              </td>
                              <td className="whitespace-nowrap">
                                <span
                                  className="tag text-2xs"
                                  style={{
                                    color:
                                      ev.direction === "inflow"
                                        ? "var(--color-up)"
                                        : "var(--color-down)",
                                    borderColor:
                                      ev.direction === "inflow"
                                        ? "var(--color-up)"
                                        : "var(--color-down)",
                                  }}
                                >
                                  {ev.event_type}
                                </span>
                              </td>
                              <td
                                className={`num whitespace-nowrap text-right font-semibold ${trendClass(
                                  ev.core_net_flow_yi
                                )}`}
                              >
                                {ev.core_net_flow_yi > 0 ? "+" : ""}
                                {ev.core_net_flow_yi.toFixed(1)}
                              </td>
                              <td className="num whitespace-nowrap text-right text-2xs text-muted">
                                {ev.sync_etf_count}/{ev.total_core_count}只 ·{" "}
                                <span className={trendClass(ev.avg_etf_pct)}>
                                  {ev.avg_etf_pct > 0 ? "+" : ""}
                                  {ev.avg_etf_pct.toFixed(1)}%
                                </span>
                              </td>
                              <td className="truncate max-w-[110px] text-2xs text-muted">
                                {ev.lead_etf}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              ) : (
                mon && (
                  <div className="space-y-3">
                    <div className="rounded-sm border border-line bg-canvas px-3 py-2.5 text-sm">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-fg-strong">{mon.alert_level}</span>
                        <span className="num text-md font-semibold text-accent">
                          综合分 {mon.overall_score.toFixed(1)} / 100
                        </span>
                      </div>
                      <p className="mt-1 text-xs text-muted">{mon.summary}</p>
                    </div>

                    <div className="overflow-x-auto">
                      <table className="dt">
                        <thead>
                          <tr>
                            <th>核心监测宽基</th>
                            <th className="text-right">量能(50%)</th>
                            <th className="text-right">方向(20%)</th>
                            <th className="text-right">份额(30%)</th>
                            <th className="text-right">综合分</th>
                          </tr>
                        </thead>
                        <tbody>
                          {mon.core_etfs.map((c) => (
                            <tr
                              key={c.symbol}
                              {...interactiveRowProps(() => showSingleEtf(c.symbol))}
                              className="cursor-pointer"
                            >
                              <td className="whitespace-nowrap font-medium text-fg-strong">
                                {c.name}{" "}
                                <span className="num text-2xs text-faint">
                                  (全天{c.vol_multiple_20d.toFixed(1)}x
                                  {c.tail_surge_multiple != null
                                    ? `·尾盘${c.tail_surge_multiple.toFixed(1)}x`
                                    : ""}
                                  )
                                </span>
                              </td>
                              <td className="num text-right text-fg">
                                {c.volume_factor.toFixed(0)}
                              </td>
                              <td className="num text-right text-fg">
                                {c.direction_factor.toFixed(0)}
                              </td>
                              <td className="num text-right text-fg">
                                {c.share_factor.toFixed(0)}
                              </td>
                              <td className="num text-right font-semibold text-accent">
                                {c.composite_score.toFixed(1)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    <p className="border-t border-line pt-2 text-2xs leading-relaxed text-faint">
                      {mon.disclaimer}
                    </p>
                  </div>
                )
              )}
            </Panel>
          </div>
        )}

        {/* 第三行：国家队多季度公开持仓穿透与跨季演变 */}
        <Panel
          title="国家队多季度公开持仓穿透（覆盖近 8 个财报季）"
          meta={
            activeReportPeriod
              ? `当前报告期：${activeReportPeriod === "ALL" ? "全部已同步报告期" : activeReportPeriod} · 共 ${holdSort.sortedRows.length} 条记录`
              : "直连东财数据中心十大流通股东多季度穿透"
          }
          actions={
            <div className="flex flex-wrap items-center gap-1.5">
              {data?.report_periods && data.report_periods.length > 0 && (
                <Select
                  aria-label="选择财报报告期"
                  value={reportPeriod === "LATEST" ? "LATEST" : activeReportPeriod ?? "LATEST"}
                  onChange={(e) => setReportPeriod(e.target.value)}
                  className="select select-sm"
                >
                  <option value="LATEST">
                    最新报告期 ({data.report_periods[0]?.split(" ")[0]})
                  </option>
                  {data.report_periods.map((rp) => (
                    <option key={rp} value={rp}>
                      {rp}
                    </option>
                  ))}
                  <option value="ALL">全部报告期汇总</option>
                </Select>
              )}
              <div className="flex flex-wrap items-center gap-1">
                {(data?.holder_categories || ["ALL"]).map((cat) => (
                  <Button
                    key={cat}
                    size="sm"
                    variant={category === cat ? "primary" : "default"}
                    onClick={() => setCategory(cat)}
                  >
                    {cat === "ALL" ? "全部机构" : cat}
                  </Button>
                ))}
              </div>
            </div>
          }
          bodyClassName="space-y-3 p-3.5"
        >
          {holdingsTimeline.length > 0 && (
            <div className="rounded-sm border border-line bg-canvas p-2.5">
              <div className="mb-1 flex flex-wrap items-center justify-between gap-1 text-xs text-muted">
                <span>{category === "ALL" ? "全部机构" : category} · 跨季度公开持仓趋势</span>
                <span className="num text-2xs text-faint">
                  {holdingsTimeline[0].period_short} 至 {holdingsTimeline[holdingsTimeline.length - 1].period_short}
                </span>
              </div>
              {hasHoldingsTimeline ? (
                <HoldingsTimelineChart timeline={holdingsTimeline} />
              ) : (
                <p className="py-4 text-center text-xs text-muted">已同步的报告期内暂无该机构的披露记录</p>
              )}
            </div>
          )}

          <div className="max-h-[380px] overflow-auto">
            <table className="dt">
              <thead>
                <tr>
                  <th>重仓标的</th>
                  <th>报告期</th>
                  <th>机构归类</th>
                  <th>公开持仓主体</th>
                  <SortableTh
                    label="持股(万股)"
                    field="shares"
                    activeKey={holdSort.sortKey}
                    direction={holdSort.sortDir}
                    onToggle={holdSort.toggleSort}
                  />
                  <SortableTh
                    label="占流通比%"
                    field="ratio"
                    activeKey={holdSort.sortKey}
                    direction={holdSort.sortDir}
                    onToggle={holdSort.toggleSort}
                  />
                  <SortableTh
                    label="参考市值(亿)"
                    field="mv"
                    activeKey={holdSort.sortKey}
                    direction={holdSort.sortDir}
                    onToggle={holdSort.toggleSort}
                  />
                  <th>季度变动明细</th>
                </tr>
              </thead>
              <tbody>
                {holdSort.sortedRows.length === 0 && (
                  <tr>
                    <td colSpan={8} className="py-6 text-center text-sm text-muted">
                      {data?.holdings_status === "unavailable"
                        ? "暂未取得公开持仓数据"
                        : "所选报告期和机构暂无披露记录"}
                    </td>
                  </tr>
                )}
                {holdSort.sortedRows.map((h, i) => (
                  <tr
                    key={`${h.symbol}-${h.report_period}-${i}`}
                    {...interactiveRowProps(() =>
                      navigate(`/technical/${encodeURIComponent(h.symbol)}`)
                    )}
                    className="group cursor-pointer"
                  >
                    <td className="whitespace-nowrap">
                      <div className="relative flex items-center gap-1.5">
                        <span className="font-medium text-fg-strong">{h.name}</span>
                        <span className="num text-xs text-faint">{h.symbol}</span>
                        <QuickSymActions symbol={h.symbol} overlay />
                      </div>
                    </td>
                    <td className="num whitespace-nowrap text-xs text-muted">
                      {h.report_period.split(" ")[0]}
                    </td>
                    <td className="whitespace-nowrap">
                      <span className="tag">{h.holder_category}</span>
                    </td>
                    <td className="max-w-[260px] text-xs leading-snug text-muted">
                      <span className="line-clamp-2" title={h.holder_name}>
                        {h.holder_name}
                      </span>
                    </td>
                    <td className="num text-right text-fg">
                      {h.holding_shares_wan ? h.holding_shares_wan.toFixed(1) : "—"}
                    </td>
                    <td className="num text-right text-fg">{h.holding_ratio_pct.toFixed(2)}%</td>
                    <td className="num text-right font-medium text-fg-strong">
                      {h.est_market_value_yi.toFixed(1)}
                    </td>
                    <td className="whitespace-nowrap">
                      <span
                        className="tag text-2xs"
                        style={{
                          color:
                            h.change_type === "新进" || h.change_type === "增持"
                              ? "var(--color-up)"
                              : h.change_type === "减持"
                                ? "var(--color-down)"
                                : undefined,
                          borderColor:
                            h.change_type === "新进" || h.change_type === "增持"
                              ? "var(--color-up)"
                              : h.change_type === "减持"
                                ? "var(--color-down)"
                                : undefined,
                        }}
                      >
                        {h.change_desc || h.change_type}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      </>);
}
