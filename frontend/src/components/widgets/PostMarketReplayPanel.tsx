/**
 * 盘后分时联动复盘与六维高辨识度次日推演工作台（PostMarketReplayPanel）：
 * - 无缝嵌入「每日复盘 DailyReviewPage」，随历史交易日选择器时空穿梭回放；
 * - 涵盖：六维核心观察股与一票一策三情景剧本、板块全天四时段强弱演进与多股+上证指数分时复盘、
 *   三层动态龙虎榜营业部席位画像（含近一月真实胜率同步 + 在线自定义游资/量化席位打标管理）、
 *   以及交易所 3日/10日/30日精准偏离与主动压异动控盘雷达。
 */

import { Archive, Check, ClipboardPlus, Layers, Plus, ShieldAlert, Sparkles } from "lucide-react";
import { formatPct, formatPrice, trendClass } from "../../lib/format";
import { IntradaySparkline } from "../charts/IntradaySparkline";
import { ErrorBoundary } from "../ui/ErrorBoundary";
import { Button, DataState, Panel, Segmented, SkeletonMetrics } from "../ui/primitives";
import { MultiStockIntradayCompare } from "./MultiStockIntradayCompare";
import { renderSectorReplay } from "./PostMarketReplayPanel.SectorReplay";
import { usePostMarketReplayPanelState } from "./PostMarketReplayPanel.state";

export function PostMarketReplayPanel(props: Parameters<typeof usePostMarketReplayPanelState>[0]) {
  const state = usePostMarketReplayPanelState(props);
  const {  enabled, navigate, openLinkage, subTab, setSubTab, archiving, customCompareSyms,
    setCustomCompareSyms, replayQuery, data, tabCurves, tabCurvesLoading, watchCompareItems,
    activeCompareSymSet, toggleWatchCompare, handleAddToBattlePlan, handleArchive1m,
  } = state;

  return (
    <section className="min-w-0 space-y-4">
      <div className="panel flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <Sparkles className="h-4 w-4 text-accent" />
          <span className="text-sm font-semibold text-fg-strong">
            情绪周期深度复盘与次日剧本引擎
          </span>
          {data?.trade_date && (
            <span className="tag num text-2xs">复盘日 {data.trade_date}</span>
          )}
        </div>
        <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2">
          <Segmented<"watch" | "replay" | "lhb" | "abnormal">
            size="sm"
            wrap
            ariaLabel="深度复盘视图切换"
            value={subTab}
            onChange={setSubTab}
            options={[
              {
                value: "watch",
                label: `核心观察股与剧本 (${data?.high_recognition_watch_pool.length ?? 0})`,
              },
              {
                value: "replay",
                label: "分时强弱/卡位/共振复盘",
              },
              {
                value: "lhb",
                label: `动态龙虎榜画像 (${data?.lhb_seat_profiles.length ?? 0})`,
              },
              {
                value: "abnormal",
                label: `压异动/红线 (${data?.abnormal_suppress_radar.length ?? 0})`,
              },
            ]}
          />
          <Button
            size="sm"
            onClick={() => void handleArchive1m()}
            disabled={archiving}
            title="立即将当日涨停/炸板/中军与大盘指数的 1m 分时归档入 DuckDB，并重算历史涨停股性基因"
          >
            <Archive className="h-3.5 w-3.5" />
            {archiving ? "归档中…" : "归档核心分时"}
          </Button>
        </div>
      </div>

      <DataState
        loading={!enabled || (replayQuery.isLoading && !data)}
        error={!data ? replayQuery.error : null}
        onRetry={() => void replayQuery.refetch()}
        skeleton={<SkeletonMetrics cols={4} />}
      >
        {/* Tab 1：六维高辨识度核心观察股 + 一票一策三情景推演剧本 */}
        {subTab === "watch" && data && (
          <div className="space-y-3">
            {data.high_recognition_watch_pool.length === 0 ? (
              <div className="panel p-8 text-center text-xs text-faint">
                当日暂无满足多维辨识度门槛的重点观察股（请确认行情与涨停四池数据就绪）
              </div>
            ) : (
              <>
                {/* 核心观察池多股同步分时对比器（联屏带VWAP/量柱 + 同轴叠加含上证指数） */}
                <ErrorBoundary resetKey={`watch-compare-${data.trade_date}`}>
                  <MultiStockIntradayCompare
                    title={`核心观察池分时走势同屏对比 (${watchCompareItems.length}只)`}
                    meta="直观对比高辨识度核心票早盘强弱、分时承接与先后节奏；可在下方任意卡片勾选「+对比」替换标的"
                    items={watchCompareItems}
                    indexCurve={data.index_benchmark_curve}
                    loading={tabCurvesLoading}
                    defaultMode="grid"
                    connectGroup="review-watch-compare"
                    onOpenStock={(sym) => navigate(`/technical/${encodeURIComponent(sym)}`)}
                    extraActions={
                      customCompareSyms.length > 0 ? (
                        <button
                          type="button"
                          onClick={() => setCustomCompareSyms([])}
                          className="rounded border border-line-strong bg-canvas px-2 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
                        >
                          恢复默认 Top6
                        </button>
                      ) : undefined
                    }
                  />
                </ErrorBoundary>

                <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
                  {data.high_recognition_watch_pool.map((item) => {
                    const curve = tabCurves[item.symbol];
                    const isInCompare = activeCompareSymSet.has(item.symbol);
                    return (
                      <article key={item.symbol} className="panel min-w-0 overflow-hidden">
                        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface/50 px-3.5 py-2.5">
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              onClick={() => navigate(`/technical/${encodeURIComponent(item.symbol)}`)}
                              className="text-left hover:text-accent"
                            >
                              <span className="text-sm font-semibold text-fg-strong">{item.name}</span>
                              <span className="num ml-1.5 text-2xs text-faint">{item.symbol}</span>
                            </button>
                            <span className="rounded border border-accent bg-accent-deep/30 px-1.5 py-0.5 text-2xs font-semibold text-accent-strong">
                              {item.tactical_role}
                            </span>
                            <button
                              type="button"
                              onClick={() =>
                                openLinkage({
                                  concept: item.theme,
                                  symbol: item.symbol,
                                  tradeDate: data.trade_date,
                                })
                              }
                              className="tag text-2xs hover:border-accent hover:text-accent"
                              title="点击查看同主线五类角色分时联动对比"
                            >
                              {item.theme} · 联动分时
                            </button>
                            <button
                              type="button"
                              onClick={() => toggleWatchCompare(item.symbol)}
                              className={`inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 text-2xs transition-colors ${
                                isInCompare
                                  ? "border-accent bg-accent-deep/30 text-accent-strong"
                                  : "border-line-strong text-faint hover:border-accent hover:text-accent"
                              }`}
                              title="加入或移出上方多股同步分时对比图"
                            >
                              {isInCompare ? (
                                <Check className="h-2.5 w-2.5" />
                              ) : (
                                <Plus className="h-2.5 w-2.5" />
                              )}
                              {isInCompare ? "对比中" : "加入对比"}
                            </button>
                            <button
                              type="button"
                              onClick={() => void handleAddToBattlePlan(item)}
                              className="inline-flex items-center gap-0.5 rounded border border-accent/60 bg-canvas px-1.5 py-0.5 text-2xs font-medium text-accent hover:bg-accent-deep/30"
                              title="一键将该股及其三情景剧本写入明日作战计划单"
                            >
                              <ClipboardPlus className="h-2.5 w-2.5" />
                              +明日计划
                            </button>
                          </div>
                          <div className="num flex items-center gap-2 text-xs">
                            <span className="font-semibold text-accent">
                              辨识度 {item.recognition_score.toFixed(1)}
                            </span>
                            <span className={`font-semibold ${trendClass(item.pct_chg)}`}>
                              {formatPrice(item.price)} ({formatPct(item.pct_chg)})
                            </span>
                          </div>
                        </div>

                        <div className="space-y-2.5 p-3">
                          {/* 个股当日完整 1m 分时图（含 VWAP 均价黄线、量能柱、事件打点与悬浮读数） */}
                          <div className="space-y-1">
                            <div className="flex flex-wrap items-center justify-between gap-2 text-2xs">
                              <span className="text-faint">
                                当日分时走势（红/绿价线 · 黄线VWAP · 底部量柱，悬浮看精确分钟）
                              </span>
                              {curve && curve.events.length > 0 && (
                                <span className="num text-accent">
                                  {curve.events
                                    .slice(0, 3)
                                    .map((e) => `${e.hhmm}${e.label}`)
                                    .join(" · ")}
                                </span>
                              )}
                            </div>
                            <IntradaySparkline
                              points={curve?.points}
                              events={curve?.events}
                              pctChg={item.pct_chg}
                              height={66}
                              showVolume
                              showAxes
                              loading={tabCurvesLoading && !curve}
                            />
                          </div>

                          {item.badges.length > 0 && (
                            <div className="flex flex-wrap items-center gap-1.5">
                              {item.badges.map((b, i) => (
                                <span
                                  key={i}
                                  className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-fg"
                                >
                                  {b}
                                </span>
                              ))}
                              <span className="num ml-auto text-2xs text-faint">
                                成交 {item.amount_yi.toFixed(1)}亿 · 主力{" "}
                                <span className={item.main_net_yi !== 0 ? trendClass(item.main_net_yi) : "text-faint"}>
                                  {item.main_net_yi !== 0
                                    ? `${item.main_net_yi > 0 ? "+" : ""}${item.main_net_yi.toFixed(2)}亿`
                                    : "—"}
                                </span>
                              </span>
                            </div>
                          )}

                          <div className="grid grid-cols-3 gap-2 sm:grid-cols-6">
                            {(
                              [
                                ["梯队周期", item.dimension_scores.echelon_cycle],
                                ["资金承接", item.dimension_scores.capital_strength],
                                ["龙虎席位", item.dimension_scores.lhb_seat],
                                ["人气基因", item.dimension_scores.popularity_gene],
                                ["板块带动", item.dimension_scores.sector_drive],
                                ["消息催化", item.dimension_scores.catalyst_risk],
                              ] as const
                            ).map(([lbl, val]) => (
                              <div key={lbl} className="rounded-xs bg-canvas px-2 py-1">
                                <div className="flex items-center justify-between text-2xs">
                                  <span className="text-faint">{lbl}</span>
                                  <span className="num font-semibold text-fg">{val.toFixed(0)}</span>
                                </div>
                                <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-panel">
                                  <div
                                    className="h-full rounded-full"
                                    style={{
                                      width: `${Math.max(5, Math.min(100, val))}%`,
                                      backgroundColor:
                                        val >= 75
                                          ? "var(--color-up)"
                                          : val >= 55
                                            ? "var(--color-accent)"
                                            : "var(--color-muted)",
                                    }}
                                  />
                                </div>
                              </div>
                            ))}
                          </div>

                          {item.news_catalysts.length > 0 && (
                            <div className="text-2xs text-muted">
                              <span className="font-semibold text-accent">催化：</span>
                              {item.news_catalysts.join("；")}
                            </div>
                          )}

                          <div className="space-y-1.5 border-t border-line pt-2 text-xs">
                            <div className="flex flex-wrap items-center justify-between gap-1 text-2xs">
                              <span className="font-semibold text-fg-strong">明日三情景条件推演剧本</span>
                              <span className="text-accent">{item.scenarios.position_hint}</span>
                            </div>
                            <div className="rounded-xs border-l-2 border-[var(--color-up)] bg-canvas px-2.5 py-1.5">
                              <div className="text-2xs font-semibold text-up">
                                {item.scenarios.strong.label}
                              </div>
                              <div className="mt-0.5 text-2xs text-muted">
                                条件：{item.scenarios.strong.trigger}
                              </div>
                              <div className="mt-0.5 text-2xs text-fg">
                                应对：{item.scenarios.strong.action}
                              </div>
                            </div>
                            <div className="rounded-xs border-l-2 border-[var(--color-warn)] bg-canvas px-2.5 py-1.5">
                              <div className="text-2xs font-semibold text-warn">
                                {item.scenarios.divergence.label}
                              </div>
                              <div className="mt-0.5 text-2xs text-muted">
                                条件：{item.scenarios.divergence.trigger}
                              </div>
                              <div className="mt-0.5 text-2xs text-fg">
                                应对：{item.scenarios.divergence.action}
                              </div>
                            </div>
                            <div className="rounded-xs border-l-2 border-[var(--color-danger)] bg-canvas px-2.5 py-1.5">
                              <div className="text-2xs font-semibold text-danger">
                                {item.scenarios.weak.label}
                              </div>
                              <div className="mt-0.5 text-2xs text-muted">
                                条件：{item.scenarios.weak.trigger}
                              </div>
                              <div className="mt-0.5 text-2xs text-fg">
                                应对：{item.scenarios.weak.action}
                              </div>
                            </div>
                          </div>
                        </div>
                      </article>
                    );
                  })}
                </div>
              </>
            )}
          </div>
        )}{renderSectorReplay(state)}{subTab === "abnormal" && data && (
          <Panel
            title="监管异动红线与「主力主动压异动控盘」雷达"
            meta="对齐交易所基准指数核算 3日常规偏离（主板20%/双创30%）、10日+100%/30日+200%严重异动与压异动控盘特征"
          >
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的 / 题材</th>
                    <th>当日分时</th>
                    <th className="text-right">连板 / 涨幅</th>
                    <th className="text-right">换手率</th>
                    <th className="text-right">3日偏离</th>
                    <th className="text-right">10日偏离</th>
                    <th className="text-right">30日偏离</th>
                    <th>监管博弈研判</th>
                  </tr>
                </thead>
                <tbody>
                  {data.abnormal_suppress_radar.length === 0 ? (
                    <tr>
                      <td colSpan={8} className="py-8 text-center text-xs text-faint">
                        当前高标均处于监管异动安全区内
                      </td>
                    </tr>
                  ) : (
                    data.abnormal_suppress_radar.map((ab) => {
                      const abCurve = tabCurves[ab.symbol];
                      return (
                        <tr
                          key={ab.symbol}
                          onClick={() => openLinkage({ concept: ab.theme, symbol: ab.symbol })}
                          className="cursor-pointer"
                        >
                          <td className="whitespace-nowrap">
                            <span className="font-medium text-fg-strong">{ab.name}</span>
                            <span className="num ml-1.5 text-2xs text-faint">{ab.symbol}</span>
                            <span className="ml-1.5 text-2xs text-muted">{ab.theme}</span>
                          </td>
                          <td className="py-1" onClick={(e) => e.stopPropagation()}>
                            <IntradaySparkline
                              points={abCurve?.points}
                              pctChg={ab.pct_chg}
                              width={82}
                              height={24}
                              loading={tabCurvesLoading && !abCurve}
                            />
                          </td>
                          <td className="num whitespace-nowrap text-right">
                            {ab.continuous_boards > 0 && (
                              <span className="mr-1 text-accent">{ab.continuous_boards}板</span>
                            )}
                            <span className={trendClass(ab.pct_chg)}>{formatPct(ab.pct_chg)}</span>
                          </td>
                          <td className="num text-right text-muted">{ab.turnover_rate.toFixed(1)}%</td>
                          <td
                            className={`num text-right ${(ab.dev_3d_pct ?? 0) >= 20 ? "font-semibold text-warn" : "text-fg"}`}
                            title={ab.bench_aligned ? "已扣减对应板块基准指数同期涨跌幅" : "基准指数缺当日切片，暂为裸涨幅估算"}
                          >
                            {ab.dev_3d_pct != null ? formatPct(ab.dev_3d_pct) : "—"}
                          </td>
                          <td className={`num text-right ${(ab.dev_10d_pct ?? 0) >= 85 ? "font-semibold text-danger" : "text-fg"}`}>
                            {ab.dev_10d_pct != null ? formatPct(ab.dev_10d_pct) : "—"}
                          </td>
                          <td className={`num text-right ${(ab.dev_30d_pct ?? 0) >= 175 ? "font-semibold text-danger" : "text-fg"}`}>
                            {ab.dev_30d_pct != null ? formatPct(ab.dev_30d_pct) : "—"}
                          </td>
                          <td className="whitespace-nowrap">
                            <span
                              className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-2xs font-medium"
                              style={{
                                borderColor:
                                  ab.risk_level === "danger"
                                    ? "var(--color-danger)"
                                    : ab.is_suppressing
                                      ? "var(--color-accent)"
                                      : "var(--color-warn)",
                                color:
                                  ab.risk_level === "danger"
                                    ? "var(--color-danger)"
                                    : ab.is_suppressing
                                      ? "var(--color-accent)"
                                      : "var(--color-warn)",
                              }}
                            >
                              {ab.risk_level === "danger" ? (
                                <ShieldAlert className="h-3 w-3" />
                              ) : (
                                <Layers className="h-3 w-3" />
                              )}
                              {ab.status_tag}
                            </span>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </Panel>
        )}
      </DataState>
    </section>
  );
}
