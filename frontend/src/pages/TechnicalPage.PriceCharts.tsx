import { Suspense } from "react";
import { CandlestickWorkspace } from "../components/charts/CandlestickWorkspace";
import { ChipProfileChart } from "../components/charts/ChipProfileChart";
import { ErrorBoundary } from "../components/ui/ErrorBoundary";
import { StockHologramPanel } from "../components/widgets/StockHologramPanel";
import { Button, DataState, NumberInput } from "../components/ui/primitives";
import { formatAmount, formatPrice, trendClass } from "../lib/format";
import { BarReplayTrainer, TickSourceNote, ViewportLazyMount } from "./TechnicalPage.shared";
import type { useTechnicalWorkspaceState } from "./TechnicalPage.state";
import { renderTradePlan } from "./TechnicalPage.TradePlan";

export function renderPriceCharts(state: NonNullable<ReturnType<typeof useTechnicalWorkspaceState>>) {
  const {
    period, adjust, overlay, subChart, subChart2, showChipFlame, splitView, secondaryPeriod,
    inspectorOpen, replayOpen, setReplayOpen, quickStopEdit, setQuickStopEdit, quickTargetEdit,
    setQuickTargetEdit, savingHoldingLevels, klineQuery, secondaryKlineQuery, ticksQuery,
    tradePlanQuery, data, isCurrentData, effectivePeriod, secondaryData,
    effectiveSecondaryPeriod, currentSymbol, q, matchedWatch, matchedPosition,
    handleSaveHoldingLevels, handleQuickLevelFromChart, priceDigits, asksReversed, bids,
    maxObVol, isAtLimitUp, sealAmountYuan, sealToAmountPct, sealToCircPct,
  } = state;
  return (<>
          <DataState
            loading={(klineQuery.isLoading && !data) || (!isCurrentData && klineQuery.isFetching)}
            error={!isCurrentData ? klineQuery.error : null}
            empty={Boolean(isCurrentData && data && data.bars.length === 0)}
            emptyText="当前标的暂无该周期 K 线数据"
            onRetry={() => void klineQuery.refetch()}
            skeleton={
              <div className="panel flex h-[560px] items-center justify-center text-sm text-faint">
                正在加载三窗格多周期 K 线与技术指标…
              </div>
            }
          >
            {isCurrentData && data && (
              <div className="space-y-3">
                {replayOpen && period === "day" && effectivePeriod === "day" && (
                  <Suspense
                    fallback={
                      <div className="panel flex h-40 items-center justify-center text-xs text-faint">
                        正在加载 K 线盲盘重演训练器…
                      </div>
                    }
                  >
                    <BarReplayTrainer
                      symbol={currentSymbol}
                      name={q?.name || data.name}
                      bars={data.bars}
                      precision={priceDigits}
                      onClose={() => setReplayOpen(false)}
                    />
                  </Suspense>
                )}
              <div
                className={`flex flex-col gap-3 ${
                  inspectorOpen
                    ? "@[1120px]/main:flex-row @[1120px]/main:items-start"
                    : "@[820px]/main:flex-row @[820px]/main:items-start"
                }`}
              >
                <div className="min-w-0 flex-1">
                  <ErrorBoundary resetKey={`${currentSymbol}-${effectivePeriod}-${adjust}`}>
                    <CandlestickWorkspace
                      symbol={currentSymbol}
                      bars={data.bars}
                      indicators={data.indicators}
                      pluginIndicators={data.plugin_indicators}
                      period={effectivePeriod}
                      overlay={overlay}
                      subChart={subChart}
                      subChart2={subChart2}
                      precision={priceDigits}
                      prevClose={q?.prev_close || data.quote?.prev_close || data.prev_close || undefined}
                      upLimit={data.up_limit}
                      downLimit={data.down_limit}
                      events={data.news_events}
                      volFlags={data.vol_flags}
                      candleTags={data.candle_tags}
                      tdSeq={data.td_seq}
                      unfilledGaps={data.unfilled_gaps}
                      divergences={data.divergences}
                      refreshing={klineQuery.isFetching}
                      largeOrderFlow={effectivePeriod === "1m" ? ticksQuery.data?.large_flow_curve : undefined}
                      largeOrderTicks={effectivePeriod === "1m" ? ticksQuery.data?.items : undefined}
                      tradeLevels={{
                        avgCost: matchedPosition?.avg_cost ?? null,
                        stopLoss: matchedPosition?.stop_loss ?? null,
                        targetPrice: matchedPosition?.target_price ?? null,
                        alertAbove: matchedWatch?.alert_above ?? null,
                        alertBelow: matchedWatch?.alert_below ?? null,
                      }}
                      onQuickLevelFromPrice={(kind, px) => void handleQuickLevelFromChart(kind, px)}
                    />
                  </ErrorBoundary>
                  {/* 图上价位快捷改单条（持仓止损止盈 + 预警微调，实时联动图上水平价位线） */}
                  {matchedPosition && (
                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-sm border border-line bg-panel px-3 py-1.5 text-xs">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold text-fg-strong">持仓图上改单</span>
                        <span className="num text-2xs text-muted">
                          成本 {formatPrice(matchedPosition.avg_cost, priceDigits)} · {matchedPosition.shares}股
                          {matchedPosition.available_shares != null && (
                            <span className="ml-1 text-accent">
                              (可卖 {matchedPosition.available_shares})
                            </span>
                          )}
                        </span>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-2xs text-down">止损</span>
                        <NumberInput
                          controlSize="sm"
                          value={quickStopEdit}
                          onChange={setQuickStopEdit}
                          step={priceDigits === 3 ? 0.005 : 0.1}
                          precision={priceDigits}
                          placeholder="止损价"
                          className="w-20"
                        />
                        {q?.price != null && q.price > 0 && (
                          <button
                            type="button"
                            onClick={() => setQuickStopEdit((q.price * 0.97).toFixed(priceDigits))}
                            className="rounded-xs border border-line px-1 py-0.5 text-2xs text-muted hover:text-down"
                            title="按现价 -3% 设为防守止损"
                          >
                            -3%
                          </button>
                        )}
                        <span className="ml-1 text-2xs text-up">止盈</span>
                        <NumberInput
                          controlSize="sm"
                          value={quickTargetEdit}
                          onChange={setQuickTargetEdit}
                          step={priceDigits === 3 ? 0.005 : 0.1}
                          precision={priceDigits}
                          placeholder="止盈价"
                          className="w-20"
                        />
                        {q?.price != null && q.price > 0 && (
                          <button
                            type="button"
                            onClick={() => setQuickTargetEdit((q.price * 1.05).toFixed(priceDigits))}
                            className="rounded-xs border border-line px-1 py-0.5 text-2xs text-muted hover:text-up"
                            title="按现价 +5% 设为移动止盈"
                          >
                            +5%
                          </button>
                        )}
                        <Button
                          size="sm"
                          variant="primary"
                          loading={savingHoldingLevels}
                          onClick={() => void handleSaveHoldingLevels()}
                        >
                          同步图线
                        </Button>
                      </div>
                    </div>
                  )}
                  {/* 分时封单变化曲线 & 主动大单累计净流微观条（v5.0） */}
                  {period === "1m" &&
                    ticksQuery.data &&
                    ((ticksQuery.data.seal_history?.length ?? 0) > 0 ||
                      (ticksQuery.data.large_flow_curve?.length ?? 0) > 0) && (
                      <div className="mt-2 grid grid-cols-1 gap-2 @[680px]/main:grid-cols-2">
                        {ticksQuery.data.large_net_amount != null && (
                          <div className="panel px-3 py-2 text-2xs">
                            <div className="flex items-center justify-between">
                              <span className="font-medium text-fg-strong" title={ticksQuery.data.note}>
                                近 {ticksQuery.data.items.length} 条大单净额（≥100万）
                              </span>
                              <span
                                className={`num font-semibold ${trendClass(
                                  ticksQuery.data.large_net_amount
                                )}`}
                              >
                                净 {formatAmount(ticksQuery.data.large_net_amount)}
                                <span className="ml-1.5 font-normal text-faint">
                                  (买 {formatAmount(ticksQuery.data.large_buy_amount)} / 卖{" "}
                                  {formatAmount(ticksQuery.data.large_sell_amount)})
                                </span>
                              </span>
                            </div>
                            {(() => {
                              const pts = ticksQuery.data.large_flow_curve || [];
                              if (pts.length < 2) {
                                return (
                                  <div className="mt-2 text-faint">
                                    当前仅有一条分笔，暂不绘制曲线
                                  </div>
                                );
                              }
                              const vals = pts.map((p) => p.cum_net_wan);
                              const minV = Math.min(0, ...vals);
                              const maxV = Math.max(0, ...vals);
                              const span = Math.max(1e-6, maxV - minV);
                              const zeroY = ((maxV - 0) / span) * 44 + 4;
                              const poly = pts
                                .map((p, idx) => {
                                  const x = (idx / (pts.length - 1)) * 280;
                                  const y = ((maxV - p.cum_net_wan) / span) * 44 + 4;
                                  return `${x.toFixed(1)},${y.toFixed(1)}`;
                                })
                                .join(" ");
                              const lastVal = vals[vals.length - 1];
                              return (
                                <div className="mt-1.5">
                                  <svg
                                    viewBox="0 0 280 52"
                                    className="h-[52px] w-full overflow-visible"
                                    preserveAspectRatio="none"
                                  >
                                    <line
                                      x1={0}
                                      y1={zeroY}
                                      x2={280}
                                      y2={zeroY}
                                      stroke="var(--color-line-strong)"
                                      strokeDasharray="3 3"
                                      strokeWidth={1}
                                    />
                                    <polyline
                                      fill="none"
                                      stroke={lastVal >= 0 ? "var(--color-up)" : "var(--color-down)"}
                                      strokeWidth={1.8}
                                      points={poly}
                                    />
                                  </svg>
                                  <div className="num flex justify-between text-2xs text-faint">
                                    <span>{pts[0].time.slice(0, 5)}</span>
                                    <span>{pts[pts.length - 1].time.slice(0, 5)}</span>
                                  </div>
                                </div>
                              );
                            })()}
                          </div>
                        )}

                        <div className="panel px-3 py-2 text-2xs">
                          <div className="flex items-center justify-between">
                            <span className="font-medium text-fg-strong">涨停封单实时演变轨迹</span>
                            <span className="num text-muted">
                              {(ticksQuery.data.seal_history?.length ?? 0) > 0
                                ? `最新 ${formatAmount(
                                    ticksQuery.data.seal_history![
                                      ticksQuery.data.seal_history!.length - 1
                                    ].seal_amount
                                  )}`
                                : "未封板 / 等待采样"}
                            </span>
                          </div>
                          {(() => {
                            const sh = ticksQuery.data.seal_history || [];
                            if (sh.length === 0) {
                              return (
                                <div className="mt-2 text-faint">
                                  当前标的未进入实时封单追踪（涨停封板后自动记录每分钟封单衰减）
                                </div>
                              );
                            }
                            const maxSeal = Math.max(1, ...sh.map((s) => s.seal_amount));
                            return (
                              <div className="mt-1.5">
                                <div className="flex h-[52px] items-end gap-[2px]">
                                  {sh.slice(-40).map((pt, idx) => {
                                    const hPct = Math.max(
                                      6,
                                      Math.round((pt.seal_amount / maxSeal) * 100)
                                    );
                                    return (
                                      <div
                                        key={`${pt.time}-${idx}`}
                                        className="flex-1 rounded-t-[1px]"
                                        style={{
                                          height: `${hPct}%`,
                                          background: pt.is_sealed
                                            ? "var(--color-up)"
                                            : "var(--color-warn)",
                                        }}
                                        title={`${pt.time} · ${pt.is_sealed ? "封板" : "开板"} · 封单 ${formatAmount(pt.seal_amount)}`}
                                      />
                                    );
                                  })}
                                </div>
                                <div className="num mt-0.5 flex justify-between text-2xs text-faint">
                                  <span>{sh[0].time}</span>
                                  <span>峰值 {formatAmount(maxSeal)}</span>
                                  <span>{sh[sh.length - 1].time}</span>
                                </div>
                              </div>
                            );
                          })()}
                        </div>
                      </div>
                    )}
                </div>
                {period === "1m" && (
                  <aside className="panel w-full shrink-0 overflow-hidden @[860px]/main:w-[208px]">
                    <div className="panel-head py-1.5">
                      <span className="panel-title text-xs">盘口与明细</span>
                      <span className="num panel-meta text-2xs">
                        委比{" "}
                        {q?.committee_ratio != null ? (
                          <strong className={trendClass(q.committee_ratio)}>
                            {q.committee_ratio > 0 ? "+" : ""}
                            {q.committee_ratio.toFixed(1)}%
                          </strong>
                        ) : (
                          "—"
                        )}
                      </span>
                    </div>

                    {isAtLimitUp && (
                      <div className="border-b border-line bg-canvas/70 px-2.5 py-1.5 text-2xs">
                        <div className="flex items-center justify-between">
                          <span className="text-faint">涨停封单</span>
                          <strong className="num up">{formatAmount(sealAmountYuan)}</strong>
                        </div>
                        <div className="mt-0.5 flex items-center justify-between">
                          <span className="text-faint">封成 / 封流</span>
                          <span className="num up">
                            {sealToAmountPct !== null ? `${sealToAmountPct.toFixed(1)}%` : "—"} /{" "}
                            {sealToCircPct !== null ? `${sealToCircPct.toFixed(2)}%` : "—"}
                          </span>
                        </div>
                      </div>
                    )}

                    {asksReversed.length > 0 || bids.length > 0 ? (
                      <div className="space-y-0.5 border-b border-line px-2.5 py-1.5 text-xs">
                        {asksReversed.map((lv, idx) => {
                          const rank = asksReversed.length - idx;
                          const wPct = Math.min(100, (lv.volume_lots / maxObVol) * 100);
                          return (
                            <div
                              key={`side-ask-${rank}`}
                              className="relative flex items-center justify-between py-0.5 text-2xs"
                            >
                              <span
                                className="pointer-events-none absolute inset-y-0 right-0 rounded-xs"
                                style={{ width: `${wPct}%`, background: "var(--color-down-soft)" }}
                              />
                              <span className="relative text-muted">卖{rank}</span>
                              <span
                                className={`num relative font-medium ${trendClass(
                                  lv.price - (q?.prev_close || lv.price)
                                )}`}
                              >
                                {lv.price > 0 ? formatPrice(lv.price, priceDigits) : "—"}
                              </span>
                              <span className="num relative text-fg">{lv.volume_lots}</span>
                            </div>
                          );
                        })}
                        <div className="my-1 border-t border-dashed border-line" />
                        {bids.map((lv, idx) => {
                          const wPct = Math.min(100, (lv.volume_lots / maxObVol) * 100);
                          return (
                            <div
                              key={`side-bid-${idx + 1}`}
                              className="relative flex items-center justify-between py-0.5 text-2xs"
                            >
                              <span
                                className="pointer-events-none absolute inset-y-0 right-0 rounded-xs"
                                style={{ width: `${wPct}%`, background: "var(--color-up-soft)" }}
                              />
                              <span className="relative text-muted">买{idx + 1}</span>
                              <span
                                className={`num relative font-medium ${trendClass(
                                  lv.price - (q?.prev_close || lv.price)
                                )}`}
                              >
                                {lv.price > 0 ? formatPrice(lv.price, priceDigits) : "—"}
                              </span>
                              <span className="num relative text-fg">{lv.volume_lots}</span>
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <div className="border-b border-line px-2.5 py-4 text-center text-2xs text-faint">
                        暂无五档挂单快照
                      </div>
                    )}

                    <div className="px-2.5 py-1.5">
                      <div className="mb-1 flex items-center justify-between text-2xs text-faint">
                        <span>分时明细</span>
                        <span className="num">
                          {ticksQuery.data?.items.length
                            ? `近${Math.min(24, ticksQuery.data.items.length)}条`
                            : "分笔"}
                        </span>
                      </div>
                      {ticksQuery.data && ticksQuery.data.items.length > 0 ? (
                        <div className="max-h-[210px] space-y-0.5 overflow-y-auto pr-0.5">
                          <TickSourceNote tape={ticksQuery.data} />
                          {ticksQuery.data.items.slice(0, 24).map((tk, idx) => (
                            <div
                              key={`side-tk-${tk.time}-${idx}`}
                              className="flex items-center justify-between py-0.5 text-2xs"
                            >
                              <span className="num text-faint">
                                {tk.time}
                                {tk.is_after_hours ? "后" : ""}
                              </span>
                              <span
                                className={`num font-medium ${trendClass(
                                  tk.price - (q?.prev_close || tk.price)
                                )}`}
                              >
                                {formatPrice(tk.price, priceDigits)}
                              </span>
                              <span
                                className={`num ${
                                  tk.side === "B" ? "up" : tk.side === "S" ? "down" : "text-muted"
                                }`}
                              >
                                {tk.volume_lots === 0 ? "不足1" : tk.volume_lots}手
                                {tk.side === "B" || tk.side === "S" ? ` ${tk.side}` : ""}
                              </span>
                            </div>
                          ))}
                        </div>
                      ) : (
                        <div className="py-5 text-center text-2xs text-faint">
                          {ticksQuery.isLoading ? "加载分笔…" : ticksQuery.data?.note ?? "暂时无法取得分笔明细"}
                        </div>
                      )}
                    </div>
                  </aside>
                )}
                {period !== "1m" && showChipFlame && !splitView && (
                  <aside
                    className={`panel w-full shrink-0 overflow-hidden ${
                      inspectorOpen ? "@[1120px]/main:w-[196px]" : "@[820px]/main:w-[196px]"
                    }`}
                  >
                    <div className="panel-head py-1.5">
                      <span className="panel-title text-xs">筹码 / VPVR</span>
                      <span className="panel-meta">{period === "day" ? "CYQ·VPVR" : "VPVR"}</span>
                    </div>
                    <ErrorBoundary resetKey={`chip-${currentSymbol}-${period}`}>
                      <ChipProfileChart
                        chip={period === "day" ? data.chip_summary : null}
                        bars={data.bars}
                        precision={priceDigits}
                        height={370}
                      />
                    </ErrorBoundary>
                  </aside>
                )}
                {splitView && (
                  <div className="min-w-0 flex-1">
                    {secondaryPeriod === period ? (
                      <div className="panel flex h-[540px] items-center justify-center text-xs text-faint">
                        请选择与主周期不同的副屏周期以开启联屏对照
                      </div>
                    ) : secondaryData && secondaryData.bars.length > 0 ? (
                      <CandlestickWorkspace
                        symbol={currentSymbol}
                        bars={secondaryData.bars}
                        indicators={secondaryData.indicators}
                        pluginIndicators={secondaryData.plugin_indicators}
                        period={effectiveSecondaryPeriod}
                        overlay={overlay}
                        subChart={subChart}
                        subChart2="none"
                        precision={priceDigits}
                        prevClose={q?.prev_close || secondaryData.quote?.prev_close || secondaryData.prev_close || undefined}
                        upLimit={secondaryData.up_limit}
                        downLimit={secondaryData.down_limit}
                        volFlags={secondaryData.vol_flags}
                        candleTags={secondaryData.candle_tags}
                        tdSeq={secondaryData.td_seq}
                        unfilledGaps={secondaryData.unfilled_gaps}
                        divergences={secondaryData.divergences}
                        refreshing={secondaryKlineQuery.isFetching}
                      />
                    ) : (
                      <DataState
                        loading={secondaryKlineQuery.isPending}
                        error={secondaryKlineQuery.error}
                        empty
                        emptyText="当前标的暂无该副屏周期 K 线数据"
                        onRetry={() => void secondaryKlineQuery.refetch()}
                        skeleton={
                          <div className="panel flex h-[540px] items-center justify-center text-xs text-faint">
                            正在加载副屏 ({secondaryPeriod}) K 线与技术指标…
                          </div>
                        }
                      >
                        {null}
                      </DataState>
                    )}
                  </div>
                )}
              </div>
              </div>
            )}
          </DataState>

          {/* P2：个股八维全息评分雷达 & 买前组合边际体检（待主图就绪且进入视口后懒装载，不抢占首帧带宽） */}
          {isCurrentData && (
            <ViewportLazyMount
              resetKey={`hologram-${currentSymbol}`}
              placeholder="滚动至此或主图就绪后自动加载八维全息评分雷达…"
            >
              <ErrorBoundary resetKey={`hologram-${currentSymbol}`}>
                <StockHologramPanel symbol={currentSymbol} />
              </ErrorBoundary>
            </ViewportLazyMount>
          )}

          {/* ADVICE-01：个股一站式结构化交易作战卡（融合大盘闸门 + 题材身位 + 三档价位带 + T+1 风险） */}
          {tradePlanQuery.isError && tradePlanQuery.data?.symbol !== currentSymbol && (
            <div role="alert" className="panel flex items-center justify-between gap-2 p-3 text-xs">
              <span>交易作战卡暂不可用，请稍后重试。</span>
              <button type="button" className="btn btn-sm" disabled={tradePlanQuery.isFetching}
                onClick={() => void tradePlanQuery.refetch()}>重试</button>
            </div>
          )}
          {renderTradePlan(state)}

          </>);
}
