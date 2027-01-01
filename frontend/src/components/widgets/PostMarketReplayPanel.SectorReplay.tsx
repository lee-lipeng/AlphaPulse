import { Select } from "../ui/FormControls";
import { AlertTriangle, ChevronDown, ChevronUp, Plus, RefreshCw, Tag, Trash2 } from "lucide-react";
import { trendClass } from "../../lib/format";
import type { LhbBranchLabelItem } from "../../types/market";
import { IntradaySparkline } from "../charts/IntradaySparkline";
import { Button, Panel } from "../ui/primitives";
import { SEAT_CATEGORY_OPTIONS, SOURCE_BADGE } from "./PostMarketReplayPanel.state";
import type { usePostMarketReplayPanelState } from "./PostMarketReplayPanel.state";
import { renderSectorTimeline } from "./PostMarketReplayPanel.SectorTimeline";

export function renderSectorReplay(state: NonNullable<ReturnType<typeof usePostMarketReplayPanelState>>) {
  const {
    navigate, subTab, expandedLhb, setExpandedLhb, syncingStats, showLabelMgr, setShowLabelMgr,
    labelKw, setLabelKw, labelCat, setLabelCat, labelText, setLabelText, savingLabel,
    labelsQuery, data, tabCurves, tabCurvesLoading, handleSyncBranchStats,
    handleQuickTagBranch, handleSaveBranchLabel, handleDeleteBranchLabel, renderLhbBadgeColor,
  } = state;
  return (<>

        {/* Tab 2：板块全天四时段强弱演进 + 卡位/共振/恐慌反核 + 多股&上证指数同步分时复盘 */}
        {renderSectorTimeline(state)}

        {/* Tab 3：三层动态龙虎榜营业部画像（实时胜率同步 + 在线自定义游资/量化席位标签库） */}
        {subTab === "lhb" && data && (
          <div className="space-y-3">
            <Panel
              title={`动态龙虎榜席位画像${data.lhb_trade_date ? ` (${data.lhb_trade_date})` : ""}`}
              meta="融合近一月营业部真实胜率统计 + 做T/量化行为指纹 + 可编辑席位标签库（告别过时硬编码）"
              actions={
                <div className="flex flex-wrap items-center gap-1.5">
                  <Button
                    size="sm"
                    onClick={() => void handleSyncBranchStats()}
                    disabled={syncingStats}
                    title="从东财数据中心同步近一月活跃营业部上榜次数与买后3日胜率"
                  >
                    <RefreshCw className={`h-3 w-3 ${syncingStats ? "animate-spin" : ""}`} />
                    {syncingStats ? "同步胜率库…" : "同步最新营业部胜率库"}
                  </Button>
                  <Button
                    size="sm"
                    onClick={() => setShowLabelMgr((v) => !v)}
                  >
                    <Tag className="h-3 w-3" />
                    {showLabelMgr ? "收起标签管理" : "管理/新增席位标签"}
                  </Button>
                </div>
              }
            >
              {/* 可在线编辑的游资/量化席位标签管理区 */}
              {showLabelMgr && (
                <div className="border-b border-line bg-canvas/70 p-3 space-y-2.5">
                  <div className="text-xs font-semibold text-fg-strong">
                    在线维护游资/量化席位标签（发现新晋游资或换马甲营业部时随时录入，立即全局生效）
                  </div>
                  <form
                    onSubmit={handleSaveBranchLabel}
                    className="grid grid-cols-1 gap-2 sm:grid-cols-12"
                  >
                    <input
                      type="text"
                      value={labelKw}
                      onChange={(e) => setLabelKw(e.target.value)}
                      placeholder="营业部关键词（如 深圳湾科技生态园）"
                      className="input input-sm text-xs sm:col-span-4"
                    />
                    <Select
                      value={labelCat}
                      onChange={(e) =>
                        setLabelCat(e.target.value as LhbBranchLabelItem["seat_category"])
                      }
                      className="select select-sm text-xs sm:col-span-3"
                    >
                      {SEAT_CATEGORY_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </Select>
                    <input
                      type="text"
                      value={labelText}
                      onChange={(e) => setLabelText(e.target.value)}
                      placeholder="自定义标签名（如 新晋格局大游资）"
                      className="input input-sm text-xs sm:col-span-3"
                    />
                    <Button
                      type="submit"
                      size="sm"
                      disabled={savingLabel}
                      className="sm:col-span-2"
                    >
                      <Plus className="h-3 w-3" />
                      {savingLabel ? "保存中…" : "保存生效"}
                    </Button>
                  </form>

                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {(labelsQuery.data?.items || []).map((lbl) => (
                      <span
                        key={lbl.id}
                        className="inline-flex items-center gap-1 rounded border border-line-strong bg-panel px-2 py-0.5 text-2xs"
                        title={lbl.note || lbl.branch_keyword}
                      >
                        <span className="font-medium text-fg-strong">{lbl.seat_label}</span>
                        <span className="text-faint">({lbl.branch_keyword})</span>
                        <button
                          type="button"
                          onClick={() => void handleDeleteBranchLabel(lbl.id)}
                          className="ml-0.5 text-faint hover:text-danger"
                          title="删除此标签"
                        >
                          <Trash2 className="h-2.5 w-2.5" />
                        </button>
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {data.lhb_seat_profiles.length === 0 ? (
                <div className="p-8 text-center text-xs text-faint">
                  今日龙虎榜通常于 17:30 后披露；披露后将自动穿透前五席位动态画像
                </div>
              ) : (
                <div className="divide-y divide-line">
                  {data.lhb_seat_profiles.map((p) => {
                    const isExp = expandedLhb === p.symbol;
                    const cVar = renderLhbBadgeColor(p.profile_level);
                    const lhbCurve = tabCurves[p.symbol];
                    return (
                      <div key={p.symbol} className="p-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              onClick={() => navigate(`/technical/${encodeURIComponent(p.symbol)}`)}
                              className="font-semibold text-fg-strong hover:text-accent"
                            >
                              {p.name}{" "}
                              <span className="num text-2xs text-faint">{p.symbol}</span>
                            </button>
                            <IntradaySparkline
                              points={lhbCurve?.points}
                              events={lhbCurve?.events}
                              pctChg={lhbCurve?.pct_chg}
                              width={84}
                              height={26}
                              loading={tabCurvesLoading && !lhbCurve}
                            />
                            <span
                              className="rounded border px-1.5 py-0.5 text-2xs font-semibold"
                              style={{ borderColor: cVar, color: cVar }}
                            >
                              {p.profile_tag}
                            </span>
                            <span className="text-2xs text-faint">
                              {p.source_name} · {p.trade_date} · {p.is_3day_list ? "三日榜" : "单日榜"}
                            </span>
                            {p.reason && (
                              <span className="text-2xs text-faint">{p.reason}</span>
                            )}
                            {p.highlight_seats.map((hs, idx) => (
                              <span key={idx} className="tag text-2xs">
                                {hs}
                              </span>
                            ))}
                          </div>
                          <div className="num flex flex-wrap items-center gap-3 text-xs">
                            <span>
                              机构{" "}
                              <strong className={trendClass(p.inst_net_yi)}>
                                {p.inst_net_yi >= 0 ? "+" : ""}
                                {p.inst_net_yi.toFixed(2)}亿
                              </strong>
                            </span>
                            <span>
                              游资{" "}
                              <strong className={trendClass(p.hot_money_net_yi)}>
                                {p.hot_money_net_yi >= 0 ? "+" : ""}
                                {p.hot_money_net_yi.toFixed(2)}亿
                              </strong>
                            </span>
                            <span
                              className={
                                p.quant_buy_ratio_pct >= 30 ? "font-semibold text-warn" : "text-muted"
                              }
                            >
                              量化/做T占买五 {p.quant_buy_ratio_pct.toFixed(0)}%
                            </span>
                            <span
                              className={
                                p.lhasa_buy_ratio_pct >= 30 ? "font-semibold text-danger" : "text-muted"
                              }
                            >
                              拉萨占买五 {p.lhasa_buy_ratio_pct.toFixed(0)}%
                            </span>
                            <button
                              type="button"
                              onClick={() => setExpandedLhb(isExp ? null : p.symbol)}
                              className="inline-flex items-center gap-0.5 text-2xs text-accent hover:underline"
                            >
                              {isExp ? "收起席位" : "买卖前五"}
                              {isExp ? (
                                <ChevronUp className="h-3 w-3" />
                              ) : (
                                <ChevronDown className="h-3 w-3" />
                              )}
                            </button>
                          </div>
                        </div>

                        {p.next_day_forecast?.has_lhb_data && p.next_day_forecast.action_probs && (
                          <div className="mt-2 rounded-sm border border-line bg-canvas px-2.5 py-2">
                            <div className="flex flex-wrap items-center justify-between gap-2 text-2xs">
                              <span className="font-semibold text-fg-strong">
                                次日席位五态博弈预测：{p.next_day_forecast.dominant_label}
                              </span>
                              <div className="num flex flex-wrap items-center gap-2.5 text-faint">
                                <span className="text-up">
                                  格局+加仓{" "}
                                  <strong>
                                    {(
                                      (p.next_day_forecast.action_probs.lock_hold +
                                        p.next_day_forecast.action_probs.add_position) *
                                      100
                                    ).toFixed(0)}
                                    %
                                  </strong>
                                </span>
                                <span className="text-warn">
                                  冲高兑现{" "}
                                  <strong>
                                    {(p.next_day_forecast.action_probs.sell_on_strength * 100).toFixed(0)}%
                                  </strong>
                                </span>
                                <span className="text-down">
                                  核砸+做T{" "}
                                  <strong>
                                    {(
                                      (p.next_day_forecast.action_probs.dump_open +
                                        p.next_day_forecast.action_probs.intraday_t0) *
                                      100
                                    ).toFixed(0)}
                                    %
                                  </strong>
                                </span>
                              </div>
                            </div>
                            <div className="mt-1.5 flex h-1.5 w-full overflow-hidden rounded-xs bg-raised">
                              <div
                                title={`加仓 ${(p.next_day_forecast.action_probs.add_position * 100).toFixed(0)}%`}
                                style={{
                                  width: `${p.next_day_forecast.action_probs.add_position * 100}%`,
                                  backgroundColor: "var(--color-up)",
                                }}
                              />
                              <div
                                title={`锁仓格局 ${(p.next_day_forecast.action_probs.lock_hold * 100).toFixed(0)}%`}
                                style={{
                                  width: `${p.next_day_forecast.action_probs.lock_hold * 100}%`,
                                  backgroundColor: "var(--color-accent)",
                                }}
                              />
                              <div
                                title={`冲高兑现 ${(p.next_day_forecast.action_probs.sell_on_strength * 100).toFixed(0)}%`}
                                style={{
                                  width: `${p.next_day_forecast.action_probs.sell_on_strength * 100}%`,
                                  backgroundColor: "var(--color-warn)",
                                }}
                              />
                              <div
                                title={`高频做T ${(p.next_day_forecast.action_probs.intraday_t0 * 100).toFixed(0)}%`}
                                style={{
                                  width: `${p.next_day_forecast.action_probs.intraday_t0 * 100}%`,
                                  backgroundColor: "var(--color-muted)",
                                }}
                              />
                              <div
                                title={`核砸 ${(p.next_day_forecast.action_probs.dump_open * 100).toFixed(0)}%`}
                                style={{
                                  width: `${p.next_day_forecast.action_probs.dump_open * 100}%`,
                                  backgroundColor: "var(--color-down)",
                                }}
                              />
                            </div>
                            <p className="mt-1.5 text-2xs leading-relaxed text-muted">
                              {p.next_day_forecast.tactical_counterplay}
                            </p>
                          </div>
                        )}

                        {(() => {
                          const counterplay = p.next_day_forecast?.tactical_counterplay || "";
                          const uniqueFlags = p.risk_flags.filter(
                            (rf) => !counterplay || !counterplay.startsWith(rf)
                          );
                          return uniqueFlags.length > 0 ? (
                            <div className="mt-1.5 flex flex-wrap gap-2 text-2xs text-warn">
                              {uniqueFlags.map((rf, i) => (
                                <span key={i} className="inline-flex items-center gap-1">
                                  <AlertTriangle className="h-3 w-3 shrink-0" />
                                  {rf}
                                </span>
                              ))}
                            </div>
                          ) : null;
                        })()}

                        {isExp && (
                          <div className="mt-2.5 grid grid-cols-1 gap-3 md:grid-cols-2">
                            {(
                              [
                                ["买入前五营业部", p.buy_seats, "buy"],
                                ["卖出前五营业部", p.sell_seats, "sell"],
                              ] as const
                            ).map(([title, list, side]) => (
                              <div key={side} className="rounded border border-line bg-canvas p-2">
                                <div
                                  className={`mb-1 text-2xs font-semibold ${
                                    side === "buy" ? "text-up" : "text-down"
                                  }`}
                                >
                                  {title} ({list.length})
                                </div>
                                <table className="dt">
                                  <tbody>
                                    {list.map((s) => (
                                      <tr key={`${side}-${s.rank}-${s.branch_name}`}>
                                        <td className="text-2xs">
                                          <div className="text-fg">{s.branch_name}</div>
                                          <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                                            <span className="text-accent">{s.seat_label}</span>
                                            {s.classify_source && SOURCE_BADGE[s.classify_source] && (
                                              <span className="rounded bg-panel px-1 text-2xs text-faint">
                                                {SOURCE_BADGE[s.classify_source]}
                                              </span>
                                            )}
                                            {s.month_buy_count != null && s.month_buy_count > 0 && (
                                              <span className="num text-faint">
                                                近月{s.month_buy_count}次
                                              </span>
                                            )}
                                            {s.win_rate_3d != null && (
                                              <span className="num text-muted">
                                                3日胜率{s.win_rate_3d.toFixed(0)}%
                                              </span>
                                            )}
                                          </div>
                                        </td>
                                        <td className="num whitespace-nowrap text-right text-2xs">
                                          <div className={side === "buy" ? "text-up" : "text-down"}>
                                            {side === "buy"
                                              ? `+${s.buy_wan.toFixed(0)}万`
                                              : `-${s.sell_wan.toFixed(0)}万`}
                                          </div>
                                          <button
                                            type="button"
                                            onClick={() => handleQuickTagBranch(s)}
                                            className="mt-0.5 text-2xs text-faint hover:text-accent"
                                            title="为此营业部自定义游资/量化标签"
                                          >
                                            打标
                                          </button>
                                        </td>
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </Panel>
          </div>
        )}

        {/* Tab 4：3日/10日/30日交易所异动红线与「主动压异动控盘」雷达 */}
        </>);
}
