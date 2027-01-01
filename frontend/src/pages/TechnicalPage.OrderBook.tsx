import { Flame } from "lucide-react";
import { PreTradeChecklistCard } from "../components/widgets/PreTradeChecklistCard";
import { StockDerivativesPanel } from "../components/widgets/StockDerivativesPanel";
import { Kv, Segmented } from "../components/ui/primitives";
import { formatAmount, formatPct, formatPrice, trendClass } from "../lib/format";
import { toast } from "../stores/toast";
import { TickSourceNote, ViewportLazyMount } from "./TechnicalPage.shared";
import type { useTechnicalWorkspaceState } from "./TechnicalPage.state";

export function renderOrderBook(state: NonNullable<ReturnType<typeof useTechnicalWorkspaceState>>) {
  const {  tapeTab, setTapeTab, debouncedChecklistParams, tradePlanQuery, sizerResult, ticksQuery, data,
    fundamentals, currentSymbol, q, priceDigits, bias20, atr14, asksReversed, bids, maxObVol,
    isAtLimitUp, sealAmountYuan, sealToAmountPct, sealToCircPct,
    sizerEditedRef, setSizerEntry, resetSizerResult,
  } = state;

  const fillOrderBookPrice = (label: string, px: number) => {
    if (!Number.isFinite(px) || px <= 0) return;
    const formatted = px.toFixed(priceDigits);
    sizerEditedRef.current = true;
    resetSizerResult();
    setSizerEntry(formatted);
    toast.ok(`已将${label} ¥${formatted} 填入「以损定仓」计划买入价`, { durationMs: 1800 });
  };
  return (<>{data && (
            <div className="grid grid-cols-1 gap-4 @[760px]/main:grid-cols-3">
              {/* 五档实时盘口 / 分时分笔成交流切换卡（DATA-COMP-02） */}
              <div className="panel">
                <div className="panel-head flex-wrap gap-1.5 py-1.5">
                  <Segmented<"orderbook" | "ticks">
                    size="sm"
                    ariaLabel="盘口与分笔切换"
                    value={tapeTab}
                    onChange={setTapeTab}
                    options={[
                      { value: "orderbook", label: "五档盘口" },
                      { value: "ticks", label: "分笔成交" },
                    ]}
                  />
                  {tapeTab === "orderbook" ? (
                    <span className="num panel-meta">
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
                  ) : (
                    <span className="num panel-meta">
                      {ticksQuery.data?.items.length ? `${ticksQuery.data.items.length}条` : "—"}
                    </span>
                  )}
                </div>
                {tapeTab === "ticks" ? (
                  <div className="px-2.5 py-2 text-xs">
                    {ticksQuery.data && ticksQuery.data.items.length > 0 ? (
                      <>
                        <TickSourceNote tape={ticksQuery.data} />
                        {ticksQuery.data.large_net_amount != null && (
                          <div className="mb-1.5 flex flex-wrap items-center justify-between border-b border-line pb-1 text-2xs">
                            <span className="text-faint" title={ticksQuery.data.note}>单条 ≥100万</span>
                            <span className="text-muted">
                              大买 <strong className="num up">{formatAmount(ticksQuery.data.large_buy_amount)}</strong>
                            </span>
                            <span className="text-muted">
                              大卖 <strong className="num down">{formatAmount(ticksQuery.data.large_sell_amount)}</strong>
                            </span>
                          </div>
                        )}
                        <div className="max-h-[228px] space-y-0.5 overflow-y-auto pr-1">
                          {ticksQuery.data.items.slice(0, 40).map((tk, idx) => (
                            <div
                              key={`${tk.time}-${idx}`}
                              className={`flex items-center justify-between rounded-xs px-1 py-0.5 text-2xs ${
                                tk.is_super_large
                                  ? "bg-accent-deep/70 font-semibold"
                                  : tk.is_large
                                    ? "bg-raised/70"
                                    : ""
                              }`}
                            >
                              <span className="num text-faint">
                                {tk.time}
                                {tk.is_after_hours ? " 后" : ""}
                              </span>
                              <span
                                className={`num font-medium ${trendClass(
                                  tk.price - (q?.prev_close || tk.price)
                                )}`}
                              >
                                {formatPrice(tk.price, priceDigits)}
                              </span>
                              <span className="num inline-flex items-center gap-1 text-fg">
                                {tk.is_large && (
                                  <Flame
                                    className={`h-2.5 w-2.5 ${
                                      tk.is_super_large ? "text-accent" : "text-warn"
                                    }`}
                                  />
                                )}
                                {tk.volume_lots === 0 ? "不足1" : tk.volume_lots}手
                              </span>
                              <span
                                className={`num w-4 text-right font-semibold ${
                                  tk.side === "B" ? "up" : tk.side === "S" ? "down" : "text-faint"
                                }`}
                              >
                                {tk.side === "B" ? "B" : tk.side === "S" ? "S" : "—"}
                              </span>
                            </div>
                          ))}
                        </div>
                      </>
                    ) : (
                      <div className="py-6 text-center text-xs text-faint">
                        {ticksQuery.isLoading
                          ? "加载分笔成交明细…"
                          : ticksQuery.data?.note ?? "暂时无法取得分笔明细"}
                      </div>
                    )}
                  </div>
                ) : (
                  <>
                {isAtLimitUp && (
                  <div className="grid grid-cols-3 gap-1 border-b border-line bg-canvas/70 px-3 py-1.5 text-2xs">
                    <div>
                      <div className="text-faint">涨停封单</div>
                      <div className="num font-semibold up">{formatAmount(sealAmountYuan)}</div>
                    </div>
                    <div>
                      <div className="text-faint">封成比</div>
                      <div className="num font-semibold up">
                        {sealToAmountPct !== null ? `${sealToAmountPct.toFixed(1)}%` : "—"}
                      </div>
                    </div>
                    <div>
                      <div className="text-faint">封流比</div>
                      <div className="num font-semibold up">
                        {sealToCircPct !== null ? `${sealToCircPct.toFixed(2)}%` : "—"}
                      </div>
                    </div>
                  </div>
                )}
                {asksReversed.length > 0 || bids.length > 0 ? (
                  <div className="space-y-0.5 px-2.5 py-2 text-xs">
                    {asksReversed.map((lv, idx) => {
                      const rank = asksReversed.length - idx;
                      const wPct = Math.min(100, (lv.volume_lots / maxObVol) * 100);
                      return (
                        <button
                          key={`ask-${rank}`}
                          type="button"
                          onClick={() => fillOrderBookPrice(`卖${rank}`, lv.price)}
                          title={lv.price > 0 ? `点击将卖${rank}价填入「以损定仓」计划买入价` : undefined}
                          className="relative flex w-full items-center justify-between rounded-xs px-1 py-0.5 text-left transition-colors hover:bg-hover/80"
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
                        </button>
                      );
                    })}
                    <div className="my-1 border-t border-dashed border-line" />
                    {bids.map((lv, idx) => {
                      const wPct = Math.min(100, (lv.volume_lots / maxObVol) * 100);
                      return (
                        <button
                          key={`bid-${idx + 1}`}
                          type="button"
                          onClick={() => fillOrderBookPrice(`买${idx + 1}`, lv.price)}
                          title={lv.price > 0 ? `点击将买${idx + 1}价填入「以损定仓」计划买入价` : undefined}
                          className="relative flex w-full items-center justify-between rounded-xs px-1 py-0.5 text-left transition-colors hover:bg-hover/80"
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
                        </button>
                      );
                    })}
                    {(q?.outer_vol != null || q?.inner_vol != null) && (
                      <div className="flex items-center justify-between border-t border-line px-1 pt-1.5 text-2xs text-muted">
                        <span>
                          外盘 <strong className="num up">{q?.outer_vol ?? 0}</strong>
                        </span>
                        <span className="text-faint">点击价位填入仓位计算器</span>
                        <span>
                          内盘 <strong className="num down">{q?.inner_vol ?? 0}</strong>
                        </span>
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="px-3.5 py-6 text-center text-xs text-faint">
                    指数或休市快照暂无五档挂单数据
                  </div>
                )}
                  </>
                )}
              </div>

              {/* 筹码分布常驻卡片与关键支撑压力位（FIX-08：盘中始终可见平均成本/获利盘/90%集中度/主峰） */}
              <div className="panel">
                <div className="panel-head">
                  <span className="panel-title">筹码与关键位</span>
                  <span className="panel-meta">成本 / 支撑阻力</span>
                </div>
                <div className="px-3.5 py-2">
                  <Kv label="平均成本 / 主峰">
                    <span className="num">
                      {formatPrice(data.chip_summary?.avg_cost, priceDigits)}
                      <span className="mx-1 text-faint">/</span>
                      <strong className="text-accent">
                        {formatPrice(data.chip_summary?.peak_price, priceDigits)}
                      </strong>
                    </span>
                  </Kv>
                  <Kv label="获利盘 / 90%集中">
                    {data.chip_summary
                      ? `${data.chip_summary.profit_ratio.toFixed(1)}% / ${data.chip_summary.concentration_90.toFixed(1)}%`
                      : "—"}
                  </Kv>
                  <Kv label="20日区间">
                    <span className="up">
                      {formatPrice(data.levels?.resistance_20d, priceDigits)}
                    </span>
                    <span className="mx-1 text-faint">/</span>
                    <span className="down">
                      {formatPrice(data.levels?.support_20d, priceDigits)}
                    </span>
                  </Kv>
                  <Kv label="60日区间">
                    <span className="up">
                      {formatPrice(data.levels?.resistance_60d, priceDigits)}
                    </span>
                    <span className="mx-1 text-faint">/</span>
                    <span className="down">
                      {formatPrice(data.levels?.support_60d, priceDigits)}
                    </span>
                  </Kv>
                  <Kv label="BIAS20 / ATR14">
                    <span className="num">
                      {bias20 !== null ? `${bias20 > 0 ? "+" : ""}${bias20.toFixed(1)}%` : "—"} /{" "}
                      {atr14 !== null ? atr14.toFixed(2) : "—"}
                    </span>
                  </Kv>
                  {data.chip_summary?.overhead_supply_pct != null && (
                    <Kv label="上方套牢盘(+3~15%)">
                      <span
                        className={`num font-medium ${
                          data.chip_summary.overhead_supply_pct >= 35
                            ? "text-danger"
                            : data.chip_summary.overhead_supply_pct >= 20
                              ? "text-warn"
                              : "text-ok"
                        }`}
                      >
                        {data.chip_summary.overhead_supply_pct.toFixed(1)}%
                        {data.chip_summary.max_overhead_peak_price
                          ? ` (峰 ${formatPrice(data.chip_summary.max_overhead_peak_price, priceDigits)})`
                          : ""}
                      </span>
                    </Kv>
                  )}
                  {data.rs_summary && (
                    <Kv label={`RS 相对强度(${data.rs_summary.benchmark_symbol.slice(0, 6)})`}>
                      <span className={`num font-medium ${data.rs_summary.rs_60d_new_high ? "text-ok" : data.rs_summary.above_rs_ma20 ? "text-accent" : "text-muted"}`}>
                        20日超额 {data.rs_summary.excess_20d_pct >= 0 ? "+" : ""}
                        {data.rs_summary.excess_20d_pct.toFixed(1)}%
                        {data.rs_summary.rs_60d_new_high ? " · 60日RS新高" : ""}
                      </span>
                    </Kv>
                  )}
                  {data.vcp_analysis && (
                    <Kv label="VCP 波动收缩">
                      <span className={`num font-medium ${data.vcp_analysis.detected ? "text-ok" : "text-muted"}`}>
                        {data.vcp_analysis.score.toFixed(0)}分
                        {data.vcp_analysis.detected ? " · 形态成型" : ""}
                      </span>
                    </Kv>
                  )}
                  <Kv label="威科夫量价(近15日)">
                    {data.wyckoff_flags && data.wyckoff_flags.length > 0 ? (
                      <div className="flex flex-wrap justify-end gap-1">
                        {data.wyckoff_flags.slice(-2).map((wf, idx) => (
                          <span
                            key={`${wf.time}-${idx}`}
                            title={wf.detail}
                            className={`rounded px-1.5 py-0.5 text-2xs ${
                              wf.bias === "bullish"
                                ? "bg-up/15 text-up"
                                : wf.bias === "bearish"
                                  ? "bg-down/15 text-down"
                                  : "bg-warn/15 text-warn"
                            }`}
                          >
                            {wf.label}
                          </span>
                        ))}
                      </div>
                    ) : (
                      <span className="text-muted">量价常态</span>
                    )}
                  </Kv>
                </div>
              </div>

              <div className="panel">
                <div className="panel-head">
                  <span className="panel-title">技术信号</span>
                  <span className="num panel-meta">{data.signals.length}</span>
                </div>
                <div className="space-y-2 p-3">
                  {data.signals.length === 0 ? (
                    <div className="py-4 text-sm text-faint">当前无显著拐点信号</div>
                  ) : (
                    data.signals.map((sig, i) => (
                      <div
                        key={i}
                        className="border-l-2 pl-2.5 text-sm"
                        style={{
                          borderLeftColor:
                            sig.type === "bullish"
                              ? "var(--color-up)"
                              : sig.type === "bearish"
                                ? "var(--color-down)"
                                : "var(--color-info)",
                        }}
                      >
                        <div className="font-medium text-fg-strong">{sig.label}</div>
                        <div className="text-xs text-muted">{sig.detail}</div>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </div>
          )}

          {/* 买前 6 项反冲动风控体检（等待交易作战卡与防抖价位对齐后再触发，杜绝重复请求与盈亏比口径错位） */}
          {data && (
            <PreTradeChecklistCard
              symbol={currentSymbol}
              enabled={
                debouncedChecklistParams.symbol === currentSymbol &&
                !tradePlanQuery.isLoading
              }
              entryPrice={
                debouncedChecklistParams.symbol === currentSymbol
                  ? debouncedChecklistParams.entry
                  : undefined
              }
              stopLoss={
                debouncedChecklistParams.symbol === currentSymbol
                  ? debouncedChecklistParams.stop
                  : undefined
              }
              targetPrice={
                debouncedChecklistParams.symbol === currentSymbol
                  ? debouncedChecklistParams.target
                  : undefined
              }
              plannedAmount={sizerResult?.position_value}
            />
          )}

          {/* 个股每日机构多空与期权衍生品联动（屏下懒挂载提速切股首帧） */}
          {data && (
            <ViewportLazyMount
              resetKey={`deriv-${currentSymbol}`}
              placeholder="滚动至此或主图就绪后自动加载机构多空与期权衍生品联动…"
            >
              <StockDerivativesPanel symbol={currentSymbol} />
            </ViewportLazyMount>
          )}

          {/* 基本面估值与五维核心财务摘要（完整呈现同花顺扶摇 / F10 估值与财务指标） */}
          {data && fundamentals?.is_equity && (fundamentals.valuation || fundamentals.financials) && (
            <section className="panel">
              <div className="panel-head py-1.5">
                <span className="panel-title">基本面估值与核心财务摘要</span>
                <span className="panel-meta num">
                  {fundamentals.financials?.report_period
                    ? `报告期 ${fundamentals.financials.report_period} · `
                    : ""}
                  估值源:{fundamentals.source === "fuyao_official" ? "同花顺扶摇" : fundamentals.source}
                  {fundamentals.financials_source
                    ? ` · 财务源:${fundamentals.financials_source === "fuyao_official" ? "同花顺扶摇" : fundamentals.financials_source}`
                    : ""}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-4 lg:grid-cols-6">
                {[
                  { label: "PE (TTM)", val: fundamentals.valuation?.pe_ttm != null ? fundamentals.valuation.pe_ttm.toFixed(2) : "—" },
                  { label: "PE (MRQ)", val: fundamentals.valuation?.pe_mrq != null ? fundamentals.valuation.pe_mrq.toFixed(2) : "—" },
                  { label: "PB (MRQ)", val: fundamentals.valuation?.pb_mrq != null ? fundamentals.valuation.pb_mrq.toFixed(2) : "—" },
                  { label: "PS (TTM)", val: fundamentals.valuation?.ps_ttm != null ? fundamentals.valuation.ps_ttm.toFixed(2) : "—" },
                  { label: "PCF (TTM)", val: fundamentals.valuation?.pcf_ttm != null ? fundamentals.valuation.pcf_ttm.toFixed(2) : "—" },
                  {
                    label: "ROE",
                    val: fundamentals.financials?.roe != null ? `${fundamentals.financials.roe.toFixed(2)}%` : "—",
                    accent: true,
                  },
                  {
                    label: "销售毛利率",
                    val: fundamentals.financials?.gross_margin != null ? `${fundamentals.financials.gross_margin.toFixed(2)}%` : "—",
                  },
                  {
                    label: "销售净利率",
                    val: fundamentals.financials?.net_margin != null ? `${fundamentals.financials.net_margin.toFixed(2)}%` : "—",
                  },
                  {
                    label: "营收同比",
                    val: fundamentals.financials?.revenue_yoy != null ? formatPct(fundamentals.financials.revenue_yoy) : "—",
                    tone: fundamentals.financials?.revenue_yoy,
                  },
                  {
                    label: "净利同比",
                    val: fundamentals.financials?.net_profit_yoy != null ? formatPct(fundamentals.financials.net_profit_yoy) : "—",
                    tone: fundamentals.financials?.net_profit_yoy,
                  },
                  {
                    label: "资产负债率",
                    val: fundamentals.financials?.debt_to_asset != null ? `${fundamentals.financials.debt_to_asset.toFixed(2)}%` : "—",
                  },
                  {
                    label: fundamentals.financials?.cash_operating_index != null ? "现金营运指数" : "流动比率",
                    val:
                      fundamentals.financials?.cash_operating_index != null
                        ? fundamentals.financials.cash_operating_index.toFixed(2)
                        : fundamentals.financials?.current_ratio != null
                          ? fundamentals.financials.current_ratio.toFixed(2)
                          : "—",
                  },
                ].map((cell) => (
                  <div key={cell.label} className="bg-panel px-3 py-2">
                    <div className="text-2xs text-faint">{cell.label}</div>
                    <div
                      className={`num mt-0.5 text-sm font-semibold ${
                        cell.accent
                          ? "text-accent"
                          : cell.tone != null
                            ? trendClass(cell.tone)
                            : "text-fg-strong"
                      }`}
                    >
                      {cell.val}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* 巨潮正式公告排雷 + 以损定仓测算器双栏 */}
          </>);
}
