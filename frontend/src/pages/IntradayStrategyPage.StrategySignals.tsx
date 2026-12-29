import { Ban, Calculator, Check, EyeOff, Lock, Radar } from "lucide-react";
import { MicroBar, QuickSymActions, SortableTh, interactiveRowProps } from "../components/ui/primitives";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../lib/format";
import type { useIntradayStrategyPageState } from "./IntradayStrategyPage.state";
import { renderStrategySidebar } from "./IntradayStrategyPage.StrategySidebar";

export function renderStrategySignals(state: NonNullable<ReturnType<typeof useIntradayStrategyPageState>>) {
  const {
    openLinkage, openPeek, activeStrategy, setActiveStrategy, userPickedStrategyRef, data,
    handleSignalAction, tabs, activeTabMeta, activeSignals, sortedRows, sortKey, sortDir,
    toggleSort, openSizerModal,
  } = state;
  return (<>

        {/* 中段 8+4 布局（容器查询自适应，展开 AI 副驾时自动纵向堆叠避免表格挤压） */}
        <div className="grid grid-cols-1 gap-4 @[1080px]/main:grid-cols-12">
          {/* 左主栏 8 列 */}
          <div className="space-y-3 @[1080px]/main:col-span-8">
            {/* 7 大策略切换条（4+3 两行舒适排布保证策略全称清晰不截断；禁用策略置灰带锁仍可点开查看原因） */}
            <section className="panel p-2.5">
              <div className="grid grid-cols-2 gap-1.5 @[560px]/main:grid-cols-3 @[860px]/main:grid-cols-4">
                {tabs.map((t) => {
                  const selected = t.strategy_id === activeStrategy;
                  return (
                    <button
                      key={t.strategy_id}
                      type="button"
                      onClick={() => {
                        userPickedStrategyRef.current = true;
                        setActiveStrategy(t.strategy_id);
                      }}
                      title={t.lock_reason || t.summary}
                      className={`flex flex-col justify-between rounded-xs border px-2.5 py-2 text-left transition-colors ${
                        selected
                          ? "border-accent bg-raised text-fg-strong"
                          : "border-line bg-canvas/50 text-muted hover:border-line-strong hover:text-fg"
                      } ${!t.allowed ? "opacity-65" : ""}`}
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <span className="text-xs font-semibold leading-snug">{t.name}</span>
                        {!t.allowed && <Lock className="h-3 w-3 shrink-0 text-warn" />}
                      </div>
                      <div className="mt-1 flex items-center justify-between text-2xs">
                        <span className="truncate text-faint">{t.window.split(" ")[0]}</span>
                        {!t.allowed && (t.blocked_candidate_count ?? 0) > 0 ? (
                          <span className="num font-semibold text-warn" title="已被大盘总闸门拦截的潜在候选数">
                            拦 {t.blocked_candidate_count}
                          </span>
                        ) : (
                          <span className="num font-semibold text-accent">{t.signal_count}</span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
              {activeTabMeta && (
                <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2 text-xs">
                  <div className="text-muted">
                    <strong className="text-fg-strong">{activeTabMeta.name}</strong>
                    <span className="mx-1.5 text-faint">·</span>
                    <span>{activeTabMeta.summary}</span>
                  </div>
                  <span className="num text-2xs text-faint">窗口：{activeTabMeta.window}</span>
                </div>
              )}
              {activeTabMeta && activeTabMeta.lock_reason && (
                <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 rounded-xs border border-[var(--color-warn)] bg-canvas px-2.5 py-1.5 text-xs text-warn">
                  <div className="flex items-center gap-1.5">
                    <Lock className="h-3 w-3 shrink-0" />
                    <span>{activeTabMeta.lock_reason}</span>
                    {(activeTabMeta.blocked_candidate_count ?? 0) > 0 && (
                      <span className="num font-semibold text-fg-strong">
                        · 当前拦截 {activeTabMeta.blocked_candidate_count} 只候选
                        {activeTabMeta.blocked_preview && activeTabMeta.blocked_preview.length > 0 && (
                          <span className="ml-1 font-normal text-muted">
                            （
                            {activeTabMeta.blocked_preview
                              .map(
                                (p) =>
                                  `${p.name}${p.pct_chg != null ? ` ${formatPct(p.pct_chg)}` : ""}`
                              )
                              .join("、")}
                            ）
                          </span>
                        )}
                      </span>
                    )}
                  </div>
                  {(data?.shadow_blocked_total ?? 0) > 0 && (
                    <span className="num text-2xs text-muted">
                      全策略共拦截 {data?.shadow_blocked_total} 只 · 可在上方「盘中临盘总控」按需切分歧控仓或解锁
                    </span>
                  )}
                </div>
              )}
            </section>

            {/* 策略实时信号明细表 */}
            <section className="panel min-h-[320px]">
              <div className="panel-head">
                <span className="panel-title">
                  {activeTabMeta?.name || "策略实时信号"}
                </span>
                <span className="num panel-meta">
                  {data?.eod_review_only
                    ? `${data.trade_date} 收盘候选 ${activeSignals.length} 只`
                    : data?.replay_mode
                      ? `${data.trade_date} 当日触发 ${activeSignals.length} 只`
                      : `当日实时命中 ${activeSignals.length} 只`}
                  {activeStrategy === "strat_05_tail_t1" && data?.tail_t1_stats
                    ? ` · 近20日 T+1 收盘胜率 ${data.tail_t1_stats.t1_close_win_rate.toFixed(1)}% / 冲高均值 ${formatPct(data.tail_t1_stats.avg_t1_high_ret_pct)}`
                    : ""}
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="dt [&_th]:px-2 [&_td]:px-2">
                  <thead>
                    <tr>
                      <th>首触 / 标的</th>
                      <th>子标签 / 锚定龙头</th>
                      <SortableTh
                        label="现价 / 涨幅"
                        field="pct_chg"
                        activeKey={sortKey}
                        direction={sortDir}
                        onToggle={toggleSort}
                      />
                      <SortableTh
                        label="VWAP 偏离"
                        field="dist_vwap"
                        activeKey={sortKey}
                        direction={sortDir}
                        onToggle={toggleSort}
                      />
                      <SortableTh
                        label="3m涨速 / 量比"
                        field="ret_3m"
                        activeKey={sortKey}
                        direction={sortDir}
                        onToggle={toggleSort}
                      />
                      <SortableTh
                        label="换手 / 成交额"
                        field="turnover"
                        activeKey={sortKey}
                        direction={sortDir}
                        onToggle={toggleSort}
                      />
                      <th className="whitespace-nowrap text-right">硬止损 / 盈亏比</th>
                      <SortableTh
                        label="置信分"
                        field="confidence"
                        activeKey={sortKey}
                        direction={sortDir}
                        onToggle={toggleSort}
                      />
                      <th className="whitespace-nowrap border-l border-line bg-panel text-right 2xl:sticky 2xl:right-0 2xl:z-10">
                        风控联动
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {sortedRows.length === 0 ? (
                      <tr>
                        <td colSpan={9} className="py-10 text-center text-xs text-faint">
                          {activeTabMeta?.lock_reason
                            ? `当前无有效触发（${activeTabMeta.lock_reason}）`
                            : "当前暂无同时满足日线底座、分时 VWAP 与排雷绿灯的实时信号。"}
                        </td>
                      </tr>
                    ) : (
                      sortedRows.map((sig) => {
                        const digits = priceDigitsOf(sig.symbol);
                        const isIgnored = sig.user_action === "ignored";
                        const isEntered = sig.user_action === "entered";
                        const sigPeekList = sortedRows.map((r) => ({
                          symbol: r.symbol,
                          name: r.name,
                        }));
                        return (
                          <tr
                            key={sig.signal_id}
                            {...interactiveRowProps(() =>
                              openPeek(sig.symbol, sig.name, sigPeekList)
                            )}
                            className={`group cursor-pointer ${
                              isIgnored ? "opacity-45" : isEntered ? "bg-accent-deep/20" : ""
                            }`}
                          >
                            <td className="min-w-[180px] max-w-[240px]">
                              <div className="flex items-center gap-1.5 whitespace-nowrap">
                                <span className="num text-2xs text-faint">{sig.triggered_at}</span>
                                <span className="font-medium text-fg-strong">{sig.name}</span>
                                <span className="num text-2xs text-muted">{sig.symbol}</span>
                                {isEntered && (
                                  <span className="rounded-xs border border-ok/60 bg-ok/10 px-1 text-2xs font-medium text-ok">
                                    已上车
                                  </span>
                                )}
                                {isIgnored && (
                                  <span className="rounded-xs border border-line px-1 text-2xs text-faint">
                                    已忽略
                                  </span>
                                )}
                              </div>
                              <div
                                className="mt-0.5 line-clamp-2 text-2xs leading-snug text-faint"
                                title={sig.reasons.join("；")}
                              >
                                {sig.theme} · {sig.reasons[0] || sig.entry_zone}
                              </div>
                            </td>
                            <td className="max-w-[155px]">
                              <div className="flex items-center gap-1">
                                <span
                                  className="tag text-2xs"
                                  style={{
                                    borderColor:
                                      sig.risk_level === "yellow"
                                        ? "var(--color-warn)"
                                        : "var(--color-accent)",
                                    color:
                                      sig.risk_level === "yellow"
                                        ? "var(--color-warn)"
                                        : "var(--color-accent)",
                                  }}
                                >
                                  {sig.sub_tag}
                                </span>
                              </div>
                              {sig.linked_leader && (
                                <div className="mt-0.5 truncate text-2xs text-muted" title={sig.linked_leader}>
                                  锚：{sig.linked_leader}
                                </div>
                              )}
                            </td>
                            <td className="num whitespace-nowrap text-right">
                              <div className="text-fg">
                                {data?.replay_mode && sig.close_price != null ? (
                                  <>
                                    <span className="text-2xs text-muted" title="当日首次触发价">
                                      触 {formatPrice(sig.trigger_price ?? sig.price, digits)}
                                    </span>
                                    <span className="mx-1 text-2xs text-faint">→</span>
                                    <span>收 {formatPrice(sig.close_price, digits)}</span>
                                  </>
                                ) : sig.trigger_price != null && sig.trigger_price !== sig.price ? (
                                  <>
                                    <span>{formatPrice(sig.price, digits)}</span>
                                    <span className="ml-1 text-2xs text-faint" title="当日首次触发价">
                                      (触 {formatPrice(sig.trigger_price, digits)})
                                    </span>
                                  </>
                                ) : (
                                  formatPrice(sig.price, digits)
                                )}
                              </div>
                              <div
                                className={`text-2xs font-medium ${trendClass(
                                  sig.post_trigger_pnl_pct != null
                                    ? sig.post_trigger_pnl_pct
                                    : sig.pct_chg
                                )}`}
                              >
                                {sig.post_trigger_pnl_pct != null
                                  ? `触发后 ${formatPct(sig.post_trigger_pnl_pct)} (日 ${formatPct(sig.pct_chg)})`
                                  : `当日 ${formatPct(sig.pct_chg)}`}
                              </div>
                            </td>
                            <td className="num whitespace-nowrap text-right">
                              <MicroBar
                                value={Math.min(4, Math.abs(sig.dist_vwap_pct))}
                                max={4}
                                tone={sig.dist_vwap_pct >= 0 ? "up" : "down"}
                              >
                                <span className={trendClass(sig.dist_vwap_pct)}>
                                  {formatPct(sig.dist_vwap_pct)}
                                </span>
                              </MicroBar>
                              <div className="text-2xs text-faint">均 {formatPrice(sig.vwap, digits)}</div>
                            </td>
                            <td className="num whitespace-nowrap text-right">
                              {data?.replay_mode && sig.ret_3m === 0 && sig.vol_burst_3m <= 0 ? (
                                <span
                                  className="text-faint"
                                  title="盘后历史回放不保留盘中实时 3 分钟脉冲涨速与量比"
                                >
                                  —
                                </span>
                              ) : (
                                <>
                                  <div className={trendClass(sig.ret_3m)}>{formatPct(sig.ret_3m)}</div>
                                  <div className="text-2xs text-faint">
                                    {sig.vol_burst_3m > 0 ? `${sig.vol_burst_3m.toFixed(1)}x 量` : "—"}
                                  </div>
                                </>
                              )}
                            </td>
                            <td className="num whitespace-nowrap text-right">
                              <div className="text-fg">
                                {sig.turnover_rate > 0 ? `${sig.turnover_rate.toFixed(1)}%` : "—"}
                              </div>
                              <div className="text-2xs text-faint">
                                {sig.amount_yi > 0 ? `${sig.amount_yi.toFixed(1)}亿` : "—"}
                              </div>
                            </td>
                            <td
                              className="num whitespace-nowrap text-right text-xs text-warn"
                              title={sig.stop_rule}
                            >
                              {(() => {
                                if (sig.stop_loss_price == null || sig.price <= 0) return "—";
                                const riskPct = ((sig.price - sig.stop_loss_price) / sig.price) * 100;
                                const rr = riskPct > 0.2 ? 8.0 / riskPct : null;
                                return (
                                  <>
                                    <div>{formatPrice(sig.stop_loss_price, digits)}</div>
                                    <div className="text-2xs text-faint">
                                      -{Math.max(0, riskPct).toFixed(1)}%
                                      {rr != null && (
                                        <span className={`ml-1 ${rr >= 2 ? "text-ok" : "text-muted"}`}>
                                          · {rr.toFixed(1)}:1
                                        </span>
                                      )}
                                    </div>
                                  </>
                                );
                              })()}
                            </td>
                            <td className="num whitespace-nowrap text-right font-semibold text-accent">
                              <MicroBar value={sig.confidence_score} max={100} tone="accent">
                                {sig.confidence_score.toFixed(0)}
                              </MicroBar>
                            </td>
                            <td
                              className="border-l border-line whitespace-nowrap bg-panel text-right group-hover:bg-raised 2xl:sticky 2xl:right-0 2xl:z-10"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <div className="inline-flex items-center justify-end gap-1">
                                <button
                                  type="button"
                                  onClick={() =>
                                    void handleSignalAction(sig, isEntered ? "clear" : "entered")
                                  }
                                  className={`inline-flex items-center gap-0.5 rounded-xs border px-1.5 py-0.5 text-2xs font-medium transition-colors ${
                                    isEntered
                                      ? "border-ok bg-ok/15 text-ok"
                                      : "border-line bg-canvas text-muted hover:border-ok hover:text-ok"
                                  }`}
                                  title={isEntered ? "点击撤销已上车标记" : "标记为已上车执行"}
                                >
                                  <Check className="h-3 w-3" />
                                  {isEntered ? "已买" : "上车"}
                                </button>
                                <button
                                  type="button"
                                  onClick={() =>
                                    void handleSignalAction(sig, isIgnored ? "clear" : "ignored")
                                  }
                                  className={`inline-flex items-center rounded-xs border p-1 text-2xs transition-colors ${
                                    isIgnored
                                      ? "border-accent text-accent"
                                      : "border-line text-faint hover:border-line-strong hover:text-fg"
                                  }`}
                                  title={isIgnored ? "取消忽略该信号" : "忽略本次信号（置灰折叠）"}
                                >
                                  <EyeOff className="h-3 w-3" />
                                </button>
                                <button
                                  type="button"
                                  onClick={() => void handleSignalAction(sig, "blacklisted")}
                                  className="inline-flex items-center rounded-xs border border-line p-1 text-2xs text-faint transition-colors hover:border-danger hover:text-danger"
                                  title="拉黑该股 3 个交易日（屏蔽后续盘中信号）"
                                >
                                  <Ban className="h-3 w-3" />
                                </button>
                                <button
                                  type="button"
                                  onClick={() =>
                                    openLinkage({ concept: sig.theme, symbol: sig.symbol })
                                  }
                                  className="inline-flex items-center gap-0.5 rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs font-medium text-fg transition-colors hover:border-accent hover:text-accent"
                                  title="打开同板块前排/中军/20cm同步分时对比与防诱多诊断"
                                >
                                  <Radar className="h-3 w-3" />
                                  联动
                                </button>
                                <button
                                  type="button"
                                  onClick={() => openSizerModal(sig)}
                                  className="inline-flex items-center gap-0.5 rounded-xs border border-accent bg-canvas px-1.5 py-0.5 text-2xs font-medium text-accent transition-colors hover:bg-raised"
                                  title="打开以损定仓头寸测算弹窗"
                                >
                                  <Calculator className="h-3 w-3" />
                                  定仓
                                </button>
                                <QuickSymActions symbol={sig.symbol} name={sig.name} price={sig.price} theme={sig.theme} alwaysVisible />
                              </div>
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </section>
          </div>

          {/* 右辅栏 4 列：上半区主线五维矩阵 + 下半区防炸雷达与持仓做 T */}
          {renderStrategySidebar(state)}
        </div>

        {/* 底部：历史信号 T+1 兑现闭环追踪表 */}
        </>);
}
