import { ShieldAlert, ShieldCheck } from "lucide-react";
import { formatPct, trendClass } from "../lib/format";
import type { useIntradayStrategyPageState } from "./IntradayStrategyPage.state";

export function renderRegimeGate(state: NonNullable<ReturnType<typeof useIntradayStrategyPageState>>) {
  const { gate, modeMeta,
  } = state;
  if (!gate) return null;
  return (<>
            <div
              className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-3.5 py-2.5"
              style={{ borderLeftWidth: 3, borderLeftColor: modeMeta.colorVar }}
            >
              <div className="flex flex-wrap items-center gap-2.5">
                <span
                  className="inline-flex items-center gap-1.5 rounded-xs border px-2 py-0.5 text-xs font-semibold"
                  style={{ borderColor: modeMeta.colorVar, color: modeMeta.colorVar }}
                >
                  {gate.mode === "OFFENSIVE" ? (
                    <ShieldCheck className="h-3.5 w-3.5" />
                  ) : (
                    <ShieldAlert className="h-3.5 w-3.5" />
                  )}
                  {modeMeta.label} · {modeMeta.badgeText}
                </span>
                <span className="num text-md font-semibold text-fg-strong">
                  总闸门 {gate.gate_score.toFixed(1)} / 100
                </span>
                {!!gate.index_adjustment && gate.unadjusted_gate_score != null && (
                  <span className="num text-xs text-muted">
                    基准 {gate.unadjusted_gate_score.toFixed(1)} 分，宽基修正 {gate.index_adjustment > 0 ? "+" : ""}{gate.index_adjustment.toFixed(1)} 分
                    {gate.index_quote_as_of && ` · 最早报价 ${gate.index_quote_as_of.slice(-8)}`}
                  </span>
                )}
                <span
                  className="tag num"
                  title="短线进攻闸门（日内/打板专用总控仓位），与「趋势与板块」的中线配置仓位口径区分"
                >
                  {gate.overridden ? "临盘生效短线仓位" : "短线进攻仓位上限"} ≤ {gate.position_cap_pct}%
                </span>
                {gate.overridden && (
                  <span className="tag border-warn text-warn">已由人工临盘覆写接管</span>
                )}
              </div>
              <p className="text-xs text-muted">{gate.action_headline}</p>
            </div>
            <div className="grid grid-cols-2 gap-px bg-line @[580px]/main:grid-cols-3 @[960px]/main:grid-cols-6">
              <div className="bg-panel px-3.5 py-2">
                <div className="text-2xs text-faint">实时炸板率</div>
                <div
                  className={`num mt-0.5 text-md font-semibold ${
                    gate.broken_board_rate >= 35 ? "down" : gate.broken_board_rate <= 22 ? "up" : "text-fg-strong"
                  }`}
                >
                  {gate.broken_board_rate.toFixed(1)}%
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2">
                <div className="text-2xs text-faint">上涨家数占比</div>
                <div className={`num mt-0.5 text-md font-semibold ${trendClass(gate.up_ratio - 50)}`}>
                  {gate.up_ratio.toFixed(1)}%
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2">
                <div className="text-2xs text-faint">全市场中位数涨幅</div>
                <div className={`num mt-0.5 text-md font-semibold ${trendClass(gate.median_pct)}`}>
                  {formatPct(gate.median_pct)}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2">
                <div className="text-2xs text-faint">黄白线剪刀差</div>
                <div className={`num mt-0.5 text-md font-semibold ${trendClass(gate.yellow_white_diff)}`}>
                  {formatPct(gate.yellow_white_diff)}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2">
                <div className="text-2xs text-faint">IM 年化基差</div>
                <div
                  className={`num mt-0.5 text-md font-semibold ${
                    gate.im_basis_annualized_pct != null
                      ? trendClass(gate.im_basis_annualized_pct)
                      : "text-faint"
                  }`}
                >
                  {gate.im_basis_annualized_pct != null
                    ? `${gate.im_basis_annualized_pct > 0 ? "+" : ""}${gate.im_basis_annualized_pct.toFixed(1)}%`
                    : "—"}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2">
                <div className="text-2xs text-faint">
                  {gate.session === "post_market" || gate.session === "closed"
                    ? "全天成交 vs 5日均"
                    : "预计量能 vs 5日均"}
                </div>
                <div className={`num mt-0.5 text-md font-semibold ${trendClass(gate.volume_vs_ma5_pct)}`}>
                  {formatPct(gate.volume_vs_ma5_pct)}
                </div>
              </div>
            </div>
            {gate.derivatives_context &&
              (gate.derivatives_context.option_oi_pcr != null ||
                gate.derivatives_context.option_net_gex_yi != null ||
                gate.derivatives_context.cffex_im_net_chg != null ||
                gate.derivatives_context.notes.length > 0) && (
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-canvas/80 px-3.5 py-1.5 text-2xs">
                  <div className="flex flex-wrap items-center gap-3">
                    <span className="font-medium text-fg-strong">衍生品总闸门校准</span>
                    {gate.derivatives_context.option_oi_pcr != null && (
                      <span className="num text-muted">
                        期权持仓PCR{" "}
                        <strong className="text-fg">
                          {gate.derivatives_context.option_oi_pcr.toFixed(1)}%
                        </strong>
                      </span>
                    )}
                    {gate.derivatives_context.option_net_gex_yi != null && (
                      <span className="num text-muted">
                        Net GEX{" "}
                        <strong
                          className={
                            gate.derivatives_context.option_net_gex_yi >= 0
                              ? "text-up"
                              : "text-down"
                          }
                        >
                          {gate.derivatives_context.option_net_gex_yi >= 0 ? "+" : ""}
                          {gate.derivatives_context.option_net_gex_yi.toFixed(2)}亿
                        </strong>
                      </span>
                    )}
                    {gate.derivatives_context.cffex_im_net_chg != null && (
                      <span className="num text-muted">
                        中金所IM机构净变{" "}
                        <strong className={trendClass(gate.derivatives_context.cffex_im_net_chg)}>
                          {gate.derivatives_context.cffex_im_net_chg > 0 ? "+" : ""}
                          {Math.round(gate.derivatives_context.cffex_im_net_chg)}手
                        </strong>
                      </span>
                    )}
                    {gate.factors?.derivatives_adj != null && gate.factors.derivatives_adj !== 0 && (
                      <span
                        className={`num font-semibold ${
                          gate.factors.derivatives_adj > 0 ? "text-up" : "text-down"
                        }`}
                      >
                        闸门微调 {gate.factors.derivatives_adj > 0 ? "+" : ""}
                        {gate.factors.derivatives_adj.toFixed(1)}分
                      </span>
                    )}
                  </div>
                  {gate.derivatives_context.notes.length > 0 && (
                    <span className="text-warn">{gate.derivatives_context.notes[0]}</span>
                  )}
                </div>
              )}
            {(gate.global_macro_context || gate.event_guard) && (
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-canvas/60 px-3.5 py-1.5 text-2xs">
                <div className="flex flex-wrap items-center gap-3">
                  <span className="font-medium text-fg-strong">四层全球宏观 & 事件护栏</span>
                  {gate.global_macro_context?.quadrant && (
                    <span className="text-muted">
                      象限 <strong className="text-fg">{gate.global_macro_context.quadrant.split("（")[0]}</strong>
                    </span>
                  )}
                  {gate.global_macro_context?.real_10y_tips != null && (
                    <span className="num text-muted">
                      10Y TIPS <strong className="text-fg">{gate.global_macro_context.real_10y_tips.toFixed(2)}%</strong>
                    </span>
                  )}
                  {gate.global_macro_context?.vix != null && (
                    <span className="num text-muted">
                      VIX <strong className="text-fg">{gate.global_macro_context.vix.toFixed(1)}</strong>
                    </span>
                  )}
                  {gate.event_guard && (
                    <span
                      className={
                        gate.event_guard.level === "high_alert"
                          ? "font-medium text-danger"
                          : gate.event_guard.level === "elevated"
                            ? "text-warn"
                            : "text-ok"
                      }
                    >
                      {gate.event_guard.level_label}
                      {gate.event_guard.position_penalty_pct > 0
                        ? ` (-${gate.event_guard.position_penalty_pct}%仓)`
                        : ""}
                    </span>
                  )}
                  {!gate.overridden &&
                    gate.base_position_cap_pct != null &&
                    gate.base_position_cap_pct > gate.position_cap_pct && (
                      <span className="num font-semibold text-warn">
                        仓位上限 {gate.base_position_cap_pct}% → {gate.position_cap_pct}%
                      </span>
                    )}
                </div>
                {gate.global_macro_context?.notes?.[0] ? (
                  <span className="text-warn">{gate.global_macro_context.notes[0]}</span>
                ) : gate.event_guard?.reasons?.[0] ? (
                  <span className="text-muted">{gate.event_guard.reasons[0]}</span>
                ) : null}
              </div>
            )}
          </>);
}
