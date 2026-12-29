import { Plus, ShieldAlert, Trash2 } from "lucide-react";
import { IntradaySparkline } from "../components/charts/IntradaySparkline";
import { Button, NumberInput, SecuritySearchInput, TickCell, interactiveRowProps } from "../components/ui/primitives";
import { formatPct, formatSigned, priceDigitsOf, trendClass } from "../lib/format";
import type { useOverviewPageState } from "./OverviewPage.state";
import { renderQuantRisk } from "./OverviewPage.QuantRisk";

export function renderPortfolioRisk(state: NonNullable<ReturnType<typeof useOverviewPageState>>) {
  const {
    navigate, posSymbol, setPosSymbol, posShares, setPosShares, posCost, setPosCost, posStop,
    setPosStop, posTarget, setPosTarget, posTouched, setPosTouched, savingPos, editingPosSym,
    setEditingPosSym, editPosStop, setEditPosStop, editPosTarget, setEditPosTarget, portfolio,
    portfolioSparkMap, portfolioSparkLoading,
    ws, posValidation, handleSavePosition, handlePatchPositionInline, handleDeletePosition,
  } = state;
  if (!portfolio) return null;
  return (<>

          {portfolio.discipline_warnings.length > 0 && (
            <div className="space-y-1 border-b border-line bg-canvas px-3.5 py-2 text-xs">
              {portfolio.discipline_warnings.map((w, idx) => (
                <div key={idx} className="flex items-center gap-1.5 text-warn">
                  <ShieldAlert className="h-3.5 w-3.5 shrink-0 text-danger" aria-hidden="true" />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}

          {/* ADVICE-04：隐性赛道共振集中度穿透与单日压力测试 */}
          {portfolio.concentration_report && portfolio.position_count > 0 && (
            <div className="space-y-1.5 border-b border-line bg-canvas/50 px-3.5 py-2 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-fg-strong">隐性风格暴露穿透</span>
                  {portfolio.concentration_report.style_breakdown.map((sb) => (
                    <span
                      key={sb.style}
                      className={`tag num text-2xs ${
                        sb.share_of_invested_pct >= 65
                          ? "border-[var(--color-warn)] text-warn"
                          : ""
                      }`}
                      title={`包含标的：${sb.members.join("、")}`}
                    >
                      {sb.style} {sb.share_of_invested_pct.toFixed(0)}% (占总资 {sb.weight_pct.toFixed(1)}%)
                    </span>
                  ))}
                </div>
                <span className="num text-2xs text-muted">
                  极端压力单日波动估算{" "}
                  <strong
                    className={
                      portfolio.concentration_report.stress_test_daily_swing_pct >= 4.0
                        ? "text-danger"
                        : "text-accent"
                    }
                  >
                    ±{portfolio.concentration_report.stress_test_daily_swing_pct.toFixed(1)}%
                  </strong>
                </span>
              </div>
              {portfolio.concentration_report.warning && (
                <div
                  className={`flex items-start gap-1.5 text-2xs font-medium ${
                    portfolio.concentration_report.risk_level === "red"
                      ? "text-danger"
                      : "text-warn"
                  }`}
                >
                  <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{portfolio.concentration_report.warning}</span>
                </div>
              )}
            </div>
          )}

          {/* P1-1：组合真·风控 2.0（Portfolio Heat / 渐进式仓位暴露 / DuckDB 60日相关性热力矩阵） */}
          {renderQuantRisk(state)}

          {/* ADVICE-02：四维卖点与移动保本/ATR追踪止盈教练提醒卡片 */}
          {portfolio.exit_coach &&
            portfolio.exit_coach.some((ec) => ec.alerts.length > 0) && (
              <div className="space-y-1.5 border-b border-line bg-panel px-3.5 py-2.5 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-fg-strong">
                    四维卖点与移动保本止盈教练（Exit Coach）
                  </span>
                  <span className="text-2xs text-faint">
                    建仓次日起统计真实浮盈 · 达标自动激活保本微利锁 / 移动追踪止盈
                  </span>
                </div>
                <div className="grid grid-cols-1 gap-2 @[760px]/main:grid-cols-2">
                  {portfolio.exit_coach
                    .filter((ec) => ec.alerts.length > 0)
                    .map((ec) => {
                      const topAlert = ec.alerts[0];
                      const toneCls =
                        topAlert.priority === "P0"
                          ? "border-[var(--color-danger)]"
                          : topAlert.priority === "P1"
                            ? "border-[var(--color-warn)]"
                            : "border-accent";
                      return (
                        <button
                          key={ec.symbol}
                          type="button"
                          onClick={() => navigate(`/technical/${encodeURIComponent(ec.symbol)}`)}
                          className={`rounded-[var(--radius-sm)] border border-l-2 bg-canvas/60 px-3 py-2 text-left transition-colors hover:bg-hover/60 ${toneCls}`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5">
                              <span
                                className={`tag text-2xs font-semibold ${
                                  topAlert.priority === "P0"
                                    ? "border-[var(--color-danger)] text-danger"
                                    : topAlert.priority === "P1"
                                      ? "border-[var(--color-warn)] text-warn"
                                      : "border-accent text-accent"
                                }`}
                              >
                                {topAlert.priority} · {topAlert.label}
                              </span>
                              <span className="font-semibold text-fg-strong">{ec.name}</span>
                            </div>
                            <span className={`num text-2xs font-medium ${trendClass(ec.pnl_pct)}`}>
                              浮盈 {formatPct(ec.pnl_pct)}
                              {ec.recommended_stop != null && (
                                <span className="ml-1.5 text-accent">
                                  保护线 ¥{ec.recommended_stop.toFixed(priceDigitsOf(ec.symbol))}
                                </span>
                              )}
                            </span>
                          </div>
                          <div className="mt-1 text-2xs leading-relaxed text-muted">
                            {topAlert.detail}
                          </div>
                        </button>
                      );
                    })}
                </div>
              </div>
            )}

          <div className="border-b border-line px-3.5 py-2">
            <form
              onSubmit={(e) => void handleSavePosition(e)}
              className="flex flex-wrap items-start gap-2 text-sm"
            >
              <div>
                <SecuritySearchInput
                  controlSize="sm"
                  invalid={Boolean(posTouched && posValidation.errors.symbol)}
                  value={posSymbol}
                  onChange={(nextSym) => setPosSymbol(nextSym)}
                  onBlur={() => {
                    if (posSymbol) setPosTouched(true);
                  }}
                  placeholder="代码 / 名称 / 拼音"
                  ariaLabel="持仓证券代码"
                  className="w-44"
                />
                {posTouched && posValidation.errors.symbol && (
                  <div className="field-error max-w-44">{posValidation.errors.symbol}</div>
                )}
              </div>

              <div>
                <NumberInput
                  controlSize="sm"
                  step={100}
                  min={1}
                  invalid={Boolean(posTouched && posValidation.errors.shares)}
                  value={posShares}
                  onChange={setPosShares}
                  placeholder="持仓股数"
                  aria-label="持仓股数"
                  className="w-24"
                />
                {posTouched && posValidation.errors.shares && (
                  <div className="field-error">{posValidation.errors.shares}</div>
                )}
              </div>

              <div>
                <NumberInput
                  controlSize="sm"
                  step={0.1}
                  min={0.01}
                  invalid={Boolean(posTouched && posValidation.errors.cost)}
                  value={posCost}
                  onChange={setPosCost}
                  placeholder="成本均价"
                  aria-label="成本均价"
                  className="w-24"
                />
                {posTouched && posValidation.errors.cost && (
                  <div className="field-error">{posValidation.errors.cost}</div>
                )}
              </div>

              <div>
                <NumberInput
                  controlSize="sm"
                  step={0.1}
                  min={0.01}
                  invalid={Boolean(posTouched && posValidation.errors.stop)}
                  value={posStop}
                  onChange={setPosStop}
                  placeholder="硬止损价(选填)"
                  aria-label="硬止损价"
                  className="w-28"
                />
                {posTouched && posValidation.errors.stop && (
                  <div className="field-error">{posValidation.errors.stop}</div>
                )}
              </div>

              <div>
                <NumberInput
                  controlSize="sm"
                  step={0.1}
                  min={0.01}
                  value={posTarget}
                  onChange={setPosTarget}
                  placeholder="止盈目标(选填)"
                  aria-label="止盈目标价"
                  className="w-28"
                />
              </div>

              <Button
                type="submit"
                size="sm"
                variant="primary"
                loading={savingPos}
                disabled={posTouched && posValidation.hasError}
              >
                {!savingPos && <Plus className="h-3 w-3" />}
                录入/更新持仓
              </Button>

              {posSymbol && posShares && posValidation.warnings.length > 0 && (
                <span className="self-center text-xs text-warn">
                  提示：{posValidation.warnings[0]}
                </span>
              )}

              <span className="ml-auto self-center text-xs text-faint">
                {portfolio.compliance_note}
              </span>
            </form>
          </div>

          {portfolio.positions.length > 0 && (
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>持仓标的</th>
                    <th>所属方向</th>
                    <th className="w-[120px] text-center @[780px]:w-[136px]">分时走势</th>
                    <th className="text-right">最新价</th>
                    <th className="text-right">涨跌幅</th>
                    <th className="text-right">成本价</th>
                    <th className="text-right">股数</th>
                    <th className="text-right">浮动盈亏</th>
                    <th className="text-right">仓位占比</th>
                    <th className="text-right">止损 / 保护位</th>
                    <th className="w-16 text-right">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {portfolio.positions.map((pos) => {
                    const liveQ = ws.quotes[pos.symbol];
                    const livePx = liveQ?.price ?? pos.market_price;
                    const todayPct = liveQ?.pct_chg ?? pos.today_pct_chg;
                    const todayCls = trendClass(todayPct);
                    const pnl = (livePx - pos.avg_cost) * pos.shares;
                    const pnlPct =
                      pos.avg_cost > 0 ? ((livePx - pos.avg_cost) / pos.avg_cost) * 100 : 0;
                    const pnlCls = trendClass(pnl);
                    const digits = priceDigitsOf(pos.symbol);
                    const spark =
                      portfolioSparkMap[pos.symbol] ??
                      portfolioSparkMap[pos.symbol.toUpperCase()];

                    return (
                      <tr
                        key={pos.symbol}
                        {...interactiveRowProps(() =>
                          navigate(`/technical/${encodeURIComponent(pos.symbol)}`)
                        )}
                        className="group cursor-pointer"
                      >
                        <td className="whitespace-nowrap">
                          <span className="font-medium text-fg-strong">{pos.name}</span>
                          <span className="num ml-1.5 text-xs text-faint">{pos.symbol}</span>
                        </td>
                        <td>
                          <span className="tag">{pos.theme}</span>
                        </td>
                        <td className="w-[120px] py-1.5 @[780px]:w-[136px]">
                          <div className="mx-auto w-[108px] @[780px]:w-[124px]">
                            <IntradaySparkline
                              points={spark?.points}
                              events={spark?.events}
                              pctChg={todayPct}
                              height={32}
                              interactive
                              loading={portfolioSparkLoading && !spark}
                            />
                          </div>
                        </td>
                        <td className={`num text-right font-medium ${todayCls}`}>
                          <TickCell value={livePx}>{livePx.toFixed(digits)}</TickCell>
                        </td>
                        <td className="num text-right">
                          <span
                            className={`inline-block min-w-[66px] rounded-full px-2 py-0.5 text-center font-medium ${
                              todayPct > 0
                                ? "bg-[var(--color-up-soft)] up"
                                : todayPct < 0
                                  ? "bg-[var(--color-down-soft)] down"
                                  : "bg-surface text-muted"
                            }`}
                          >
                            {formatPct(todayPct)}
                          </span>
                        </td>
                        <td className="num text-right text-muted">
                          {pos.avg_cost.toFixed(digits)}
                        </td>
                        <td className="num text-right">
                          <div>{pos.shares}</div>
                          {pos.available_shares != null && (
                            <div className="text-2xs text-faint">
                              {pos.is_t0_eligible ? "T+0可卖" : `可卖 ${pos.available_shares}`}
                            </div>
                          )}
                        </td>
                        <td className={`num text-right font-medium ${pnlCls}`}>
                          {formatSigned(pnl)} ({formatPct(pnlPct)})
                        </td>
                        <td className="num text-right text-fg">{pos.weight_pct.toFixed(1)}%</td>
                        <td className="num text-right" onClick={(e) => e.stopPropagation()}>
                          {editingPosSym === pos.symbol ? (
                            <div className="inline-flex items-center gap-1">
                              <input
                                type="number"
                                step="0.01"
                                value={editPosStop}
                                onChange={(e) => setEditPosStop(e.target.value)}
                                placeholder="止损"
                                className="w-16 rounded border border-danger/60 bg-canvas px-1 py-0.5 text-2xs"
                              />
                              <input
                                type="number"
                                step="0.01"
                                value={editPosTarget}
                                onChange={(e) => setEditPosTarget(e.target.value)}
                                placeholder="止盈"
                                className="w-16 rounded border border-up/60 bg-canvas px-1 py-0.5 text-2xs"
                              />
                              <button
                                type="button"
                                onClick={() =>
                                  void handlePatchPositionInline(
                                    pos.symbol,
                                    editPosStop.trim() ? Number(editPosStop) : null,
                                    editPosTarget.trim() ? Number(editPosTarget) : null
                                  )
                                }
                                className="btn btn-primary btn-sm px-1.5 text-2xs"
                              >
                                存
                              </button>
                            </div>
                          ) : (
                            (() => {
                              const ec = portfolio.exit_coach?.find((x) => x.symbol === pos.symbol);
                              const isDynamic = Boolean(ec && ec.stop_mode !== "initial");
                              const effStop = isDynamic
                                ? (ec?.recommended_stop ?? pos.stop_loss)
                                : pos.stop_loss;
                              const suggestedInit =
                                !isDynamic && pos.stop_loss == null
                                  ? (ec?.suggested_stop_loss ?? null)
                                  : null;
                              const effBreached = effStop != null && livePx > 0 && livePx <= effStop;
                              const prefixLabel = isDynamic
                                ? ec?.stop_mode === "trailing_atr"
                                  ? "移盈"
                                  : "保本"
                                : "损";
                              const syncTarget = isDynamic
                                ? ec?.recommended_stop != null &&
                                  ec.recommended_stop !== pos.stop_loss &&
                                  livePx > 0 &&
                                  ec.recommended_stop < livePx
                                  ? ec.recommended_stop
                                  : null
                                : suggestedInit != null &&
                                    livePx > 0 &&
                                    suggestedInit < livePx &&
                                    suggestedInit < pos.avg_cost
                                  ? suggestedInit
                                  : null;
                              return (
                                <div className="space-y-0.5">
                                  <div>
                                    {effStop != null ? (
                                      <span
                                        className={
                                          effBreached
                                            ? "font-semibold text-danger"
                                            : isDynamic
                                              ? "font-medium text-accent"
                                              : "text-muted"
                                        }
                                        title={ec?.stop_mode_label || "预设硬止损位"}
                                      >
                                        {prefixLabel} {effStop.toFixed(digits)}
                                        {effBreached ? " (破)" : ""}
                                      </span>
                                    ) : suggestedInit != null ? (
                                      <span
                                        className="text-faint"
                                        title={`尚未设置硬止损；按当前风控模型建议成本线下硬止损 ¥${suggestedInit.toFixed(digits)}`}
                                      >
                                        未设 · 建议 {suggestedInit.toFixed(digits)}
                                      </span>
                                    ) : (
                                      <span className="text-faint">损 —</span>
                                    )}
                                    {pos.target_price != null && (
                                      <span className="ml-1.5 text-2xs text-up">
                                        盈 {pos.target_price.toFixed(digits)}
                                      </span>
                                    )}
                                  </div>
                                  <div className="inline-flex items-center gap-1">
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setEditingPosSym(pos.symbol);
                                        setEditPosStop(
                                          pos.stop_loss != null
                                            ? String(pos.stop_loss)
                                            : suggestedInit != null
                                              ? String(suggestedInit)
                                              : ""
                                        );
                                        setEditPosTarget(
                                          pos.target_price != null ? String(pos.target_price) : ""
                                        );
                                      }}
                                      className="rounded border border-line px-1 py-0.2 text-2xs text-muted hover:border-accent hover:text-accent"
                                    >
                                      改损/盈
                                    </button>
                                    {syncTarget != null && (
                                      <button
                                        type="button"
                                        onClick={() =>
                                          void handlePatchPositionInline(
                                            pos.symbol,
                                            syncTarget,
                                            pos.target_price ?? null
                                          )
                                        }
                                        className="rounded border border-accent/60 bg-accent-deep/60 px-1 py-0.2 text-2xs text-accent hover:bg-accent-deep"
                                        title={
                                          isDynamic
                                            ? `一键将保护位同步为动态止盈位 ¥${syncTarget.toFixed(digits)}`
                                            : `一键将硬止损设为建议位 ¥${syncTarget.toFixed(digits)}（低于成本线）`
                                        }
                                      >
                                        {isDynamic ? "应用移盈" : "应用建议"}
                                      </button>
                                    )}
                                  </div>
                                </div>
                              );
                            })()
                          )}
                        </td>
                        <td className="text-right" onClick={(e) => e.stopPropagation()}>
                          <button
                            type="button"
                            onClick={() => handleDeletePosition(pos.symbol, pos.name)}
                            aria-label={`移除模拟持仓 ${pos.name}`}
                            className="p-1 text-faint opacity-65 transition-opacity hover:text-danger group-hover:opacity-100"
                            title="移除该笔模拟持仓（5秒内可撤销）"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}</>);
}
