/**
 * 盘中实战策略台工作台（IntradayStrategyPage · v2.2 Phase 3）：
 * - 顶部：IntradayGateStatus 大盘红绿灯总闸门（进攻 / 结构分歧 / 退潮防守）+ 连亏/回撤冷静熔断横幅；
 * - 中段左主栏（8列）：7 大 A 股 T+1 实时策略切换器（被总闸门禁用的高风险策略置灰带锁但可点开查看原因）+ 信号明细表（含 VWAP 偏离微条、3m 涨速、关联龙头、止损价、一键跳转 K 线与以损定仓弹窗）；
 * - 中段右辅栏（4列）：主线题材五维共振作战矩阵（OPT-23）+ 打板封单衰减防炸雷达 & 本地持仓做 T 降本提醒（STRAT-06 / 07）；
 * - 底部：尾盘先手及盘中策略历史信号 T+1 兑现胜率闭环验证表。
 */

import { AlertTriangle, Ban, ChevronDown, ChevronUp, RotateCcw, SlidersHorizontal, X } from "lucide-react";
import {
  AutoRefreshControl,
  Button,
  DataState,
  NumberInput,
  PageHeader,
  Segmented,
  SkeletonMetrics,
  interactiveRowProps,
} from "../components/ui/primitives";
import {
  formatAmount,
  formatPct,
  formatPrice,
  formatSessionLabel,
  priceDigitsOf,
  trendClass,
} from "../lib/format";
import { renderStrategySignals } from "./IntradayStrategyPage.StrategySignals";
import { renderRegimeGate } from "./IntradayStrategyPage.RegimeGate";
import { useIntradayStrategyPageState } from "./IntradayStrategyPage.state";

export function IntradayStrategyPage() {
  const state = useIntradayStrategyPageState();
  const { navigate, excludeSt, setExcludeSt, tiltCollapsed, setTiltCollapsed, overrideVwap, setOverrideVwap,
    overrideConf, setOverrideConf, overrideBusy, showBlacklist, setShowBlacklist, sizerSignal,
    setSizerSignal, sizerCapital, setSizerCapital, sizerRiskPct, setSizerRiskPct, sizerEntry,
    setSizerEntry, sizerStop, setSizerStop, sizerTarget, setSizerTarget, sizerError, sizerBusy,
    sizerResult, overviewQuery, historyQuery, data, liveOverride, blacklistItems, handlePatchOverride,
    handleResetOverride, handleRemoveBlacklist, gate, tilt, handleRunSizer, handleSaveSizerToPortfolio,
  } = state;

  return (
    <div className="space-y-4">
      <PageHeader
        title="盘中买卖机会"
        meta={
          data
            ? `交易日：${data.trade_date} · 时段：${formatSessionLabel(data.gate.session)} · 刷新于 ${data.as_of.slice(11, 19)}（仅供参考，不自动下单）`
            : "大盘环境提示 + 七类 A 股盘中异动与低吸突破机会监测"
        }
      >
        <label className="inline-flex cursor-pointer items-center gap-1 text-xs text-muted">
          <input
            type="checkbox"
            checked={excludeSt}
            onChange={(e) => setExcludeSt(e.target.checked)}
            className="accent-[var(--color-accent)]"
          />
          剔除ST
        </label>
        <AutoRefreshControl
          page="intraday"
          session={data?.gate.session}
          updatedAt={overviewQuery.dataUpdatedAt}
          isFetching={overviewQuery.isFetching}
          onRefresh={() => void overviewQuery.refetch()}
        />
      </PageHeader>

      {/* OPT-26：交易员日内回撤/连亏冷静熔断可折叠风控横幅 */}
      {tilt?.triggered && (
        <section
          role="alert"
          className="rounded-sm border bg-panel px-3.5 py-2 text-xs"
          style={{ borderColor: "var(--color-warn)" }}
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 font-medium text-warn">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              <span>交易员冷静熔断提醒（Tilt Circuit Breaker）</span>
            </div>
            <button
              type="button"
              onClick={() => setTiltCollapsed((v) => !v)}
              className="inline-flex items-center gap-1 text-muted hover:text-fg-strong"
            >
              {tiltCollapsed ? "展开" : "收起"}
              {tiltCollapsed ? <ChevronDown className="h-3 w-3" /> : <ChevronUp className="h-3 w-3" />}
            </button>
          </div>
          {!tiltCollapsed && (
            <p className="mt-1.5 leading-relaxed text-fg">{tilt.message}</p>
          )}
        </section>
      )}

      <DataState
        loading={overviewQuery.isLoading && !data}
        error={!data ? overviewQuery.error : null}
        onRetry={() => void overviewQuery.refetch()}
        skeleton={<SkeletonMetrics cols={6} />}
      >
        {/* UX-04：盘后/休市当日真实触发信号回放横幅 vs 未挂机收盘形态复盘说明 */}
        {data?.replay_mode && (
          <section
            className="panel flex flex-wrap items-center justify-between gap-2 border-l-2 px-3.5 py-2 text-xs"
            style={{ borderLeftColor: "var(--color-accent)" }}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="tag border-accent text-accent">当日盘后回放</span>
              <span className="font-medium text-fg-strong">
                已收盘 · 仅展示 {data.trade_date} 当天盘中真实触发信号（共{" "}
                {data.replay_timeline?.length ?? 0} 条）
              </span>
            </div>
            <span className="text-2xs text-faint">
              严格剔除跨日历史信号，下表核算「当日首触价 → 当日收盘价」真实日内涨跌
            </span>
          </section>
        )}
        {data?.eod_review_only && (
          <section
            className="panel flex flex-wrap items-center justify-between gap-2 border-l-2 px-3.5 py-2 text-xs"
            style={{ borderLeftColor: "var(--color-muted)" }}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="tag text-muted">收盘截面复盘</span>
              <span className="font-medium text-fg-strong">
                当前休市（最近交易日 {data.trade_date}）· 本机在 {data.trade_date} 盘中未运行实时归档
              </span>
            </div>
            <span className="text-2xs text-faint">
              下方展示 {data.trade_date} 收盘形态候选（无盘中触发时间与触发后涨幅）；过往交易日记录见底部「历史信号 T+1 兑现追踪」
            </span>
          </section>
        )}

        {/* 顶部横幅：GATE-01 盘中大盘环境红绿灯总闸门 */}
        {gate && (
          <section className="panel panel-hero overflow-hidden">{renderRegimeGate(state)}</section>
        )}

        {/* v5.0 盘中临盘总控条（Live Tactical Override Bar：秒级切换闸门/豁免VIX/解锁策略/调阈值/管黑名单） */}
        {gate && (
          <section
            className="panel px-3 py-2 text-xs"
            style={
              liveOverride?.active
                ? { borderColor: "var(--color-warn)" }
                : undefined
            }
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1 font-semibold text-fg-strong">
                  <SlidersHorizontal className="h-3.5 w-3.5 text-accent" />
                  盘中临盘总控
                </span>
                {liveOverride?.active && (
                  <span className="tag border-warn text-warn">临盘覆写生效中</span>
                )}
                <Segmented<"auto" | "OFFENSIVE" | "STRUCTURAL_DIVERGENCE" | "DEFENSIVE_FREEZE">
                  size="sm"
                  ariaLabel="临盘闸门模式覆写"
                  value={liveOverride?.gate_mode_override || "auto"}
                  onChange={(mode) =>
                    void handlePatchOverride(
                      { gate_mode_override: mode },
                      mode === "auto" ? "已切回模型自动闸门" : `已临盘强制切换闸门为 ${mode}`
                    )
                  }
                  options={[
                    { value: "auto", label: "跟随模型" },
                    { value: "OFFENSIVE", label: "强行进攻" },
                    { value: "STRUCTURAL_DIVERGENCE", label: "分歧控仓" },
                    { value: "DEFENSIVE_FREEZE", label: "强制防守" },
                  ]}
                />
                <label className="inline-flex cursor-pointer items-center gap-1 text-muted">
                  <input
                    type="checkbox"
                    disabled={overrideBusy}
                    checked={Boolean(liveOverride?.ignore_vix_discount)}
                    onChange={(e) =>
                      void handlePatchOverride({ ignore_vix_discount: e.target.checked })
                    }
                    className="accent-[var(--color-accent)]"
                  />
                  豁免VIX折扣
                </label>
                <label className="inline-flex cursor-pointer items-center gap-1 text-muted">
                  <input
                    type="checkbox"
                    disabled={overrideBusy}
                    checked={Boolean(liveOverride?.unlock_strategies)}
                    onChange={(e) =>
                      void handlePatchOverride({ unlock_strategies: e.target.checked })
                    }
                    className="accent-[var(--color-accent)]"
                  />
                  解锁全部策略
                </label>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-2xs text-faint">追高VWAP≤%</span>
                <NumberInput
                  controlSize="sm"
                  value={overrideVwap}
                  onChange={setOverrideVwap}
                  placeholder="默认"
                  step={0.5}
                  precision={1}
                  className="w-16"
                />
                <span className="text-2xs text-faint">置信≥</span>
                <NumberInput
                  controlSize="sm"
                  value={overrideConf}
                  onChange={setOverrideConf}
                  placeholder="默认"
                  step={5}
                  precision={0}
                  className="w-14"
                />
                <Button
                  size="sm"
                  disabled={overrideBusy}
                  onClick={() =>
                    void handlePatchOverride({
                      max_dist_vwap_override: overrideVwap.trim() ? Number(overrideVwap) : null,
                      min_confidence_override: overrideConf.trim() ? Number(overrideConf) : null,
                    })
                  }
                >
                  应用阈值
                </Button>
                {liveOverride?.active && (
                  <Button size="sm" disabled={overrideBusy} onClick={() => void handleResetOverride()}>
                    <RotateCcw className="h-3 w-3" />
                    复位
                  </Button>
                )}
                <button
                  type="button"
                  onClick={() => setShowBlacklist((v) => !v)}
                  className={`inline-flex items-center gap-1 rounded-xs border px-2 py-0.5 text-2xs transition-colors ${
                    blacklistItems.length > 0
                      ? "border-warn/60 text-warn hover:bg-raised"
                      : "border-line text-muted hover:text-fg"
                  }`}
                >
                  <Ban className="h-3 w-3" />
                  黑名单 ({blacklistItems.length})
                </button>
              </div>
            </div>

            {showBlacklist && (
              <div className="mt-2 flex flex-wrap items-center gap-1.5 border-t border-line pt-2 text-2xs">
                <span className="text-faint">当前屏蔽标的（盘中策略与信号自动跳过）：</span>
                {blacklistItems.length === 0 ? (
                  <span className="text-muted">暂无黑名单标的，可在下方信号行点击「拉黑」屏蔽坑票</span>
                ) : (
                  blacklistItems.map((b) => (
                    <span
                      key={b.symbol}
                      className="inline-flex items-center gap-1 rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-fg"
                      title={b.reason || "盘中手工屏蔽"}
                    >
                      <span>{b.name || b.symbol}</span>
                      <span className="num text-faint">{b.symbol}</span>
                      {b.expires_date && (
                        <span className="num text-faint">至{b.expires_date.slice(5, 10)}</span>
                      )}
                      <button
                        type="button"
                        onClick={() => void handleRemoveBlacklist(b.symbol, b.name)}
                        className="ml-0.5 text-faint hover:text-danger"
                        title="移出黑名单"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  ))
                )}
              </div>
            )}
          </section>
        )}{renderStrategySignals(state)}{historyQuery.data && historyQuery.data.items.length > 0 && (
          <section className="panel">
            <div className="panel-head flex-wrap gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="panel-title">盘中策略历史信号 T+1 兑现追踪</span>
                {(() => {
                  const dates = Array.from(
                    new Set(historyQuery.data.items.slice(0, 12).map((x) => x.trade_date).filter(Boolean))
                  );
                  if (dates.length === 0) return null;
                  const latestD = dates[0];
                  const isCrossDay = Boolean(data?.trade_date && latestD !== data.trade_date);
                  return (
                    <span
                      className={`num rounded-xs border px-1.5 py-0.5 text-2xs ${
                        isCrossDay
                          ? "border-warn/40 bg-warn/10 text-warn"
                          : "border-line bg-canvas text-muted"
                      }`}
                      title="仅展示已完成或跨交易日归档的历史触发记录，用于复盘验证次日 T+1 兑现胜率"
                    >
                      {isCrossDay ? `跨日历史归档 · 最新 ${latestD}` : `归档至 ${latestD}`}
                    </span>
                  );
                })()}
              </div>
              <span className="num panel-meta">
                已结算 {historyQuery.data.stats.realized_count} / {historyQuery.data.stats.total_signals} 笔 ·
                次日收盘胜率 {historyQuery.data.stats.t1_close_win_rate.toFixed(1)}% ·
                次日最高冲高均值 {formatPct(historyQuery.data.stats.avg_t1_high_ret_pct)}
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>触发日期</th>
                    <th>策略 / 子标签</th>
                    <th>标的</th>
                    <th className="text-right">触发价</th>
                    <th className="text-right">T+1 开盘%</th>
                    <th className="text-right">T+1 最高%</th>
                    <th className="text-right">T+1 收盘%</th>
                  </tr>
                </thead>
                <tbody>
                  {historyQuery.data.items.slice(0, 12).map((h) => (
                    <tr
                      key={h.signal_id}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(h.symbol)}`)
                      )}
                      className="cursor-pointer"
                    >
                      <td className="num whitespace-nowrap text-xs text-muted">
                        {h.trade_date} {h.triggered_at}
                      </td>
                      <td className="whitespace-nowrap text-xs">
                        {h.strategy_name} <span className="text-faint">· {h.sub_tag}</span>
                      </td>
                      <td className="whitespace-nowrap font-medium text-fg-strong">
                        {h.name} <span className="num text-2xs text-faint">{h.symbol}</span>
                      </td>
                      <td className="num text-right">{formatPrice(h.trigger_price)}</td>
                      <td className={`num text-right ${trendClass(h.t1_open_ret_pct)}`}>
                        {formatPct(h.t1_open_ret_pct)}
                      </td>
                      <td className={`num text-right ${trendClass(h.t1_high_ret_pct)}`}>
                        {formatPct(h.t1_high_ret_pct)}
                      </td>
                      <td className={`num text-right font-medium ${trendClass(h.t1_close_ret_pct)}`}>
                        {formatPct(h.t1_close_ret_pct)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </DataState>

      {/* 一键「以损定仓」测算弹窗 */}
      {sizerSignal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="sizer-modal-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
          onClick={() => setSizerSignal(null)}
        >
          <section
            className="panel w-full max-w-md overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="panel-head">
              <span id="sizer-modal-title" className="panel-title">
                以损定仓测算 · {sizerSignal.name} ({sizerSignal.symbol})
              </span>
              <button
                type="button"
                onClick={() => setSizerSignal(null)}
                aria-label="关闭以损定仓弹窗"
                className="text-faint hover:text-fg-strong"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={(e) => void handleRunSizer(e)} className="space-y-3 p-3.5 text-xs">
              <div className="rounded-xs border border-line bg-canvas px-2.5 py-1.5 text-2xs text-muted">
                止损纪律：{sizerSignal.stop_rule}
              </div>
              <div className="grid grid-cols-2 gap-2">
                <label className="space-y-1">
                  <span className="text-faint">账户总本金 (元)</span>
                  <NumberInput
                    controlSize="sm"
                    value={sizerCapital}
                    onChange={setSizerCapital}
                    step={50000}
                    precision={0}
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-faint">单笔最大风险 (%)</span>
                  <NumberInput
                    controlSize="sm"
                    value={sizerRiskPct}
                    onChange={setSizerRiskPct}
                    step={0.5}
                    precision={1}
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-faint">参考入场价</span>
                  <NumberInput
                    controlSize="sm"
                    value={sizerEntry}
                    onChange={setSizerEntry}
                    step={0.1}
                    precision={priceDigitsOf(sizerSignal.symbol)}
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-faint">硬止损价</span>
                  <NumberInput
                    controlSize="sm"
                    value={sizerStop}
                    onChange={setSizerStop}
                    step={0.1}
                    precision={priceDigitsOf(sizerSignal.symbol)}
                  />
                </label>
              </div>
              <label className="block space-y-1">
                <span className="text-faint">参考目标价（可选，核算赔率）</span>
                <NumberInput
                  controlSize="sm"
                  value={sizerTarget}
                  onChange={setSizerTarget}
                  step={0.1}
                  precision={priceDigitsOf(sizerSignal.symbol)}
                />
              </label>
              {sizerError && <div className="text-danger">{sizerError}</div>}
              <div className="flex items-center justify-end gap-2 pt-1">
                <Button type="button" size="sm" onClick={() => setSizerSignal(null)}>
                  取消
                </Button>
                <Button type="submit" size="sm" variant="primary" loading={sizerBusy}>
                  计算建议股数
                </Button>
              </div>
              {sizerResult && (
                <div className="space-y-2 rounded-xs border border-line bg-canvas p-2.5">
                  <div className="num flex items-center justify-between">
                    <span className="text-muted">建议开仓股数 ({sizerResult.lot_rule})</span>
                    <strong className="text-md text-accent">
                      {sizerResult.suggested_shares} 股 ({sizerResult.position_weight_pct.toFixed(1)}%)
                    </strong>
                  </div>
                  <div className="num flex items-center justify-between text-2xs text-muted">
                    <span>预计市值 {formatAmount(sizerResult.position_value)}</span>
                    <span>最大亏损 {formatAmount(sizerResult.actual_max_loss_yuan)}</span>
                    <span>
                      盈亏比{" "}
                      {sizerResult.risk_reward_ratio != null
                        ? `${sizerResult.risk_reward_ratio}:1`
                        : "—"}
                    </span>
                  </div>
                  <Button
                    type="button"
                    size="sm"
                    variant="primary"
                    onClick={() => void handleSaveSizerToPortfolio()}
                    className="w-full justify-center"
                  >
                    记入本地模拟持仓（含止损红线）
                  </Button>
                </div>
              )}
            </form>
          </section>
        </div>
      )}
    </div>
  );
}
