import {
  Bell,
  Bot,
  ChevronDown,
  Columns2,
  Compass,
  Layers,
  PanelRightClose,
  PanelRightOpen,
  PlayCircle,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Star,
} from "lucide-react";
import { type MainOverlayMode, type SubIndicatorMode } from "../components/charts/CandlestickWorkspace";
import { Button, FreshnessBadge, NumberInput, Segmented, Select, SplitPrice, StockAvatar, TickCell } from "../components/ui/primitives";
import { boardLabel, formatAmount, formatPct, formatQuoteAmount, formatPrice, formatSigned, trendClass } from "../lib/format";
import { toast } from "../stores/toast";
import type { KlinePeriod } from "../types/market";
import { EquityTurnovers } from "./EquityTurnovers";
import { resolveResonancePeriod, StockHeaderNav } from "./TechnicalPage.shared";
import type { useTechnicalWorkspaceState } from "./TechnicalPage.state";

export function renderToolbar(state: NonNullable<ReturnType<typeof useTechnicalWorkspaceState>>) {
  const {  navigate, period, setPeriod, adjust, setAdjust, overlay, setOverlay, subChart,
    setSubChart, subChart2, setSubChart2, showChipFlame, setShowChipFlame, splitView, setSplitView,
    secondaryPeriod, setSecondaryPeriod, inspectorOpen, setInspectorOpen, replayOpen, setReplayOpen,
    setRedlineOpen, setThemeModalConcept, alertAbove, setAlertAbove, alertBelow, setAlertBelow,
    klineQuery, data, isCurrentData, fundamentals, currentSymbol, canEditAlert, q, liveQuote,
    displayName, watchlistId, watchlistItems, recentSecurities, handleForceSync, handleToggleWatchlist, handleSetPriceAlert,
    risk, priceDigits, pctCls, upLimit, isAtLimitUp, sealAmountYuan, sealToAmountPct, sealToCircPct,
    resonance, riskSemanticColor, turnoverSymbol, setTurnoverSymbol,
  } = state;
  const showTurnovers = turnoverSymbol === currentSymbol;
  const canInspect = !!q?.turnover_scope || (isCurrentData && ["main", "chinext", "star", "bse"].includes(data?.board ?? ""));
  return (<>
      {/* Fey Atelier 沉浸式精简个股头部（大号弱化小数报价 + 分组下拉收敛主副图，大幅释放 K 线高度） */}
      <section
        data-peek-symbol={currentSymbol}
        data-peek-name={displayName}
        className="panel panel-hero divide-y divide-line overflow-hidden"
      >
        {/* 第一行：渐变标徽、证券身份、大号弱化小数实时报价与跨工作台流转 */}
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5">
          <div className="flex flex-wrap items-center gap-3.5">
            <div className="flex items-center gap-2.5 min-w-0">
              <StockAvatar symbol={currentSymbol} name={displayName} size="lg" />
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-1.5">
                  <h1 className="text-md font-semibold tracking-tight text-fg-strong">{displayName}</h1>
                  <StockHeaderNav
                    symbol={currentSymbol}
                    displayName={displayName}
                    watchlist={watchlistItems}
                    recents={recentSecurities}
                    onNavigateSymbol={(sym) => navigate(`/stock/${encodeURIComponent(sym)}`)}
                  />
                  {isCurrentData && data?.board && (
                    <span className="tag">{boardLabel(data.board)}</span>
                  )}
                  {isCurrentData && data?.industry && (
                    <span className="tag">{data.industry}</span>
                  )}
                  {isCurrentData &&
                    (data?.concepts || []).slice(0, 4).map((c) => (
                      <button
                        key={c}
                        type="button"
                        onClick={() => setThemeModalConcept(c)}
                        className="tag border-accent/35 text-accent transition-colors hover:border-accent hover:bg-accent-soft"
                        title={`点击查看「${c}」同板块个股涨跌对比`}
                      >
                        {c}
                      </button>
                    ))}
                  {risk && (
                    <span
                      className="tag inline-flex items-center gap-1"
                      style={{
                        borderColor: riskSemanticColor,
                        color: riskSemanticColor,
                      }}
                      title={risk.summary}
                    >
                      {risk.risk_level === "green" ? (
                        <ShieldCheck className="h-3 w-3" />
                      ) : (
                        <ShieldAlert className="h-3 w-3" />
                      )}
                      {risk.label}
                    </span>
                  )}
                </div>
                <div className="mt-0.5 flex flex-wrap items-center gap-2 text-2xs text-faint">
                  <span>数据源：{q?.source || data?.bar_source || "—"}</span>
                  {q?.updated_at && (
                    <span className="num">
                      · {q.updated_at.replace("T", " ").slice(0, 16)}
                    </span>
                  )}
                  {data?.news_events && data.news_events.length > 0 && (
                    <span>· 叠加 {data.news_events.length} 催化</span>
                  )}
                  <FreshnessBadge
                    updatedAt={liveQuote && q?.updated_at ? Date.parse(q.updated_at) : klineQuery.dataUpdatedAt}
                    isLive={liveQuote}
                  />
                </div>
              </div>
            </div>

            {q && (
              <div className="flex flex-wrap items-baseline gap-2.5 border-l border-line pl-3.5">
                <TickCell
                  value={q.price}
                  className={`leading-none ${pctCls}`}
                >
                  <SplitPrice value={q.price} digits={priceDigits} className="text-[26px] font-medium" />
                </TickCell>
                <span
                  className={`num rounded-full px-2 py-0.5 text-xs font-semibold ${
                    q.pct_chg > 0
                      ? "bg-[var(--color-up-soft)] up"
                      : q.pct_chg < 0
                        ? "bg-[var(--color-down-soft)] down"
                        : "bg-surface text-muted"
                  }`}
                >
                  {formatSigned(q.change, priceDigits)} ({formatPct(q.pct_chg)})
                </span>
                {canInspect ? (
                  <button
                    type="button"
                    aria-label="查看盘后成交分项"
                    aria-expanded={showTurnovers}
                    aria-controls={showTurnovers ? "equity-turnovers" : undefined}
                    onClick={() => setTurnoverSymbol(showTurnovers ? "" : currentSymbol)}
                    className="num inline-flex items-center gap-0.5 whitespace-nowrap text-xs text-muted hover:text-accent"
                    title={q.after_hours ? `盘后定价 ${q.after_hours.amount.toLocaleString("zh-CN")} 元，查看成交分项` : "查看成交分项"}
                  >
                    {formatQuoteAmount(q)}
                    <ChevronDown className={`h-3 w-3 ${showTurnovers ? "rotate-180" : ""}`} />
                  </button>
                ) : <span className="num whitespace-nowrap text-xs text-muted">{formatQuoteAmount(q)}</span>}
                {q.turnover_rate != null && q.turnover_rate > 0 && (
                  <span className="num whitespace-nowrap text-xs text-muted">
                    换 {q.turnover_rate.toFixed(2)}%
                  </span>
                )}
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              size="sm"
              variant={watchlistId !== null ? "primary" : "default"}
              disabled={!canEditAlert}
              onClick={() => void handleToggleWatchlist()}
              title={watchlistId !== null ? "点击移出自选（支持撤销）" : "加入自选观察"}
            >
              <Star
                className={`h-3 w-3 ${
                  watchlistId !== null ? "fill-current text-accent" : "text-muted"
                }`}
              />
              {watchlistId !== null ? "已自选" : "+自选"}
            </Button>
            <Button
              size="sm"
              onClick={() => setRedlineOpen(true)}
              title="按交易所官方基准指数测算未来 5 日滚动压异动安全收盘价"
            >
              <ShieldAlert className="h-3 w-3 text-warn" />
              压异动
            </Button>
            <Button
              size="sm"
              onClick={() => navigate(`/trend?symbol=${encodeURIComponent(currentSymbol)}`)}
              title="前往左右侧六维评分与 ATR 止损位分析"
            >
              <Compass className="h-3 w-3 text-accent" />
              左右侧
            </Button>
            <Button
              size="sm"
              onClick={() => navigate(`/agents?symbol=${encodeURIComponent(currentSymbol)}`)}
              title="前往 7 节点多智能体多空对抗辩论"
            >
              <Bot className="h-3 w-3 text-accent" />
              多空辩论
            </Button>
            <Button size="sm" onClick={() => void handleForceSync()} title="强制拉取最新 K 线">
              <RefreshCw
                className={`h-3 w-3 ${klineQuery.isFetching ? "animate-spin text-accent" : ""}`}
              />
              同步
            </Button>
          </div>
        </div>

        {showTurnovers && canInspect && <EquityTurnovers key={currentSymbol} symbol={currentSymbol} />}
        {/* 标准十维看盘报价条（DATA-COMP-01：今开/最高/最低/均价/涨停/跌停/量比/振幅/总市值/流通市值） */}
        {q && (
          <div className="grid grid-cols-5 gap-x-3 gap-y-1 bg-canvas/35 px-3.5 py-1.5 text-2xs [&>div]:whitespace-nowrap @[880px]/main:grid-cols-10">
            <div>
              <span className="text-faint">今开 </span>
              <span className={`num font-medium ${trendClass(q.open - q.prev_close)}`}>
                {q.open > 0 ? formatPrice(q.open, priceDigits) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">最高 </span>
              <span className={`num font-medium ${trendClass(q.high - q.prev_close)}`}>
                {q.high > 0 ? formatPrice(q.high, priceDigits) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">最低 </span>
              <span className={`num font-medium ${trendClass(q.low - q.prev_close)}`}>
                {q.low > 0 ? formatPrice(q.low, priceDigits) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">均价 </span>
              <span className="num font-medium text-accent">
                {data?.vwap != null ? formatPrice(data.vwap, priceDigits) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">涨停 </span>
              <span className="num font-medium up">
                {upLimit > 0 ? formatPrice(upLimit, priceDigits) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">跌停 </span>
              <span className="num font-medium down">
                {isCurrentData && data?.down_limit ? formatPrice(data.down_limit, priceDigits) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">量比 </span>
              <span className="num font-medium text-fg">
                {q.volume_ratio != null && q.volume_ratio > 0 ? q.volume_ratio.toFixed(2) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">振幅 </span>
              <span className="num font-medium text-fg">
                {data?.amplitude_pct != null
                  ? `${data.amplitude_pct.toFixed(2)}%`
                  : q.prev_close > 0 && q.high > 0 && q.low > 0
                    ? `${(((q.high - q.low) / q.prev_close) * 100).toFixed(2)}%`
                    : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">总市值 </span>
              <span className="num font-medium text-fg">
                {q.total_mv != null && q.total_mv > 0
                  ? `${(q.total_mv < 1e7 ? q.total_mv : q.total_mv / 1e8).toFixed(1)}亿`
                  : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">流通值 </span>
              <span className="num font-medium text-fg">
                {q.circ_mv != null && q.circ_mv > 0
                  ? `${(q.circ_mv < 1e7 ? q.circ_mv : q.circ_mv / 1e8).toFixed(1)}亿`
                  : "—"}
              </span>
            </div>
          </div>
        )}

        {/* 第二行：精炼周期·复权·主副图下拉收敛控制（消灭横排 17 颗按钮拥挤溢出） */}
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-2 px-4 py-1.5 text-xs">
          <div className="flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
            <Segmented<KlinePeriod>
              size="sm"
              ariaLabel="K线周期"
              value={period}
              onChange={setPeriod}
              options={[
                { value: "1m", label: "分时" },
                { value: "5m", label: "5m" },
                { value: "15m", label: "15m" },
                { value: "30m", label: "30m" },
                { value: "60m", label: "60m" },
                { value: "day", label: "日K" },
                { value: "week", label: "周K" },
                { value: "month", label: "月K" },
              ]}
            />
            <Segmented
              size="sm"
              ariaLabel="复权方式"
              value={adjust}
              onChange={setAdjust}
              options={[
                { value: "qfq", label: "前复" },
                { value: "hfq", label: "后复" },
                { value: "none", label: "不复" },
              ]}
            />
            {period !== "1m" && (
              <Select
                controlSize="sm"
                aria-label="主图叠加"
                value={overlay}
                onChange={(e) => setOverlay(e.target.value as MainOverlayMode)}
                className="w-24"
                title="切换主图叠加指标"
              >
                <option value="ma">主图: 均线</option>
                <option value="supertrend">主图: 超级趋势</option>
                <option value="boll">主图: 布林</option>
                <option value="expma">主图: EXPMA</option>
                <option value="bbi">主图: BBI</option>
                <option value="sar">主图: SAR</option>
                <option value="none">主图: 裸K</option>
              </Select>
            )}
            <Select
              controlSize="sm"
              aria-label="副图指标"
              value={
                subChart.startsWith("plugin:") &&
                !(data?.plugin_indicators || []).some(
                  (p) => !p.overlay && `plugin:${p.plugin_id}` === subChart
                )
                  ? "macd"
                  : subChart
              }
              onChange={(e) => setSubChart(e.target.value as SubIndicatorMode)}
              className="w-28"
              title="切换副图技术指标"
            >
              <option value="macd">副图: MACD</option>
              <option value="kdj">副图: KDJ</option>
              <option value="rsi">副图: RSI</option>
              <option value="squeeze">副图: Squeeze</option>
              <option value="mfi">副图: MFI</option>
              <option value="rs">副图: RS</option>
              <option value="cci">副图: CCI</option>
              <option value="obv">副图: OBV</option>
              <option value="wr">副图: WR</option>
              <option value="dmi">副图: DMI</option>
              {(data?.plugin_indicators || [])
                .filter((p) => !p.overlay)
                .map((p) => (
                  <option key={p.plugin_id} value={`plugin:${p.plugin_id}`}>
                    副图: {p.name}
                  </option>
                ))}
            </Select>
            <button
              type="button"
              onClick={() =>
                setSubChart2((prev) =>
                  prev === "none" ? (subChart === "rsi" ? "dmi" : "rsi") : "none"
                )
              }
              className={`rounded-full border px-2.5 py-0.5 text-2xs transition-colors ${
                subChart2 !== "none"
                  ? "border-accent bg-accent-soft text-accent-strong"
                  : "border-line bg-surface/60 text-muted hover:border-line-hover hover:text-fg-strong"
              }`}
              title="增开或关闭第 4 窗格双副图对比"
            >
              {subChart2 !== "none" ? `副图2:${subChart2.toUpperCase()}` : "+双副图"}
            </button>
            {period !== "1m" && (
              <button
                type="button"
                onClick={() => setShowChipFlame((v) => !v)}
                className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-2xs transition-colors ${
                  showChipFlame
                    ? "border-accent bg-accent-soft text-accent-strong"
                    : "border-line bg-surface/60 text-muted hover:border-line-hover hover:text-fg-strong"
                }`}
                title="展开或收起右侧筹码火焰图 (CYQ) 与量价分布 (VPVR)"
              >
                <Layers className="h-3 w-3" />
                筹码
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                setSplitView((prev) => {
                  const next = !prev;
                  if (next && secondaryPeriod === period) {
                    setSecondaryPeriod(period === "day" ? "60m" : "day");
                  }
                  return next;
                });
              }}
              className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-2xs transition-colors ${
                splitView
                  ? "border-accent bg-accent-soft text-accent-strong"
                  : "border-line bg-surface/60 text-muted hover:border-line-hover hover:text-fg-strong"
              }`}
              title="开启或关闭双周期并排联屏（如 日K + 60m / 日K + 分时）"
            >
              <Columns2 className="h-3 w-3" />
              联屏
            </button>
            <button
              type="button"
              onClick={() => {
                if (period !== "day") {
                  setPeriod("day");
                  setReplayOpen(true);
                  toast.info("盲测训练基于历史日 K 运行，已自动切换至日 K 周期");
                } else {
                  setReplayOpen((v) => !v);
                }
              }}
              className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-2xs transition-colors ${
                replayOpen && period === "day"
                  ? "border-accent bg-accent-soft text-accent-strong"
                  : period !== "day"
                    ? "border-line bg-surface/40 text-faint hover:border-line-hover hover:text-muted"
                    : "border-line bg-surface/60 text-muted hover:border-line-hover hover:text-fg-strong"
              }`}
              title={
                period === "day"
                  ? "开启历史 K 线 Bar Replay 盲测盘感训练器（A股 T+1 仿真，不污染模拟账本）"
                  : "点击将自动切回日 K 并开启盲测盘感训练器"
              }
            >
              <PlayCircle className="h-3 w-3" />
              盲测
            </button>
            {splitView && (
              <Segmented<KlinePeriod>
                size="sm"
                ariaLabel="副屏联屏周期"
                value={secondaryPeriod}
                onChange={setSecondaryPeriod}
                options={[
                  { value: "1m", label: "副:分时" },
                  { value: "15m", label: "副:15m" },
                  { value: "60m", label: "副:60m" },
                  { value: "day", label: "副:日K" },
                  { value: "week", label: "副:周K" },
                ]}
              />
            )}
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {fundamentals?.valuation && (
              <div className="hidden items-center gap-2.5 xl:flex">
                <span className="num text-muted" title="滚动市盈率 PE(TTM)">
                  PE(TTM) <strong className="text-fg-strong">{fundamentals.valuation.pe_ttm ?? "—"}</strong>
                </span>
                <span className="num text-muted" title="市净率 PB">
                  PB <strong className="text-fg-strong">{fundamentals.valuation.pb_mrq ?? "—"}</strong>
                </span>
                {fundamentals.financials?.roe != null && (
                  <span
                    className="num text-muted"
                    title={
                      fundamentals.financials.report_period
                        ? `净资产收益率（报告期 ${fundamentals.financials.report_period}）`
                        : "净资产收益率"
                    }
                  >
                    ROE{" "}
                    <strong className="text-accent">
                      {Number(fundamentals.financials.roe).toFixed(1)}%
                    </strong>
                  </span>
                )}
                {fundamentals.financials?.gross_margin != null && (
                  <span className="num text-muted" title="销售毛利率">
                    毛利{" "}
                    <strong className="text-fg-strong">
                      {Number(fundamentals.financials.gross_margin).toFixed(1)}%
                    </strong>
                  </span>
                )}
                <span className="h-3 w-px bg-line-strong" />
              </div>
            )}

            <form onSubmit={(e) => void handleSetPriceAlert(e)} className="flex items-center gap-1.5">
              <Bell className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
              <NumberInput
                controlSize="sm"
                step={priceDigits === 3 ? 0.005 : 0.1}
                precision={priceDigits}
                value={alertAbove}
                onChange={setAlertAbove}
                placeholder="上破价"
                disabled={!canEditAlert}
                aria-label="盘中上破预警价"
                className="w-20"
              />
              <NumberInput
                controlSize="sm"
                step={priceDigits === 3 ? 0.005 : 0.1}
                precision={priceDigits}
                value={alertBelow}
                onChange={setAlertBelow}
                placeholder="下穿价"
                disabled={!canEditAlert}
                aria-label="盘中下穿止损价"
                className="w-20"
              />
              <Button type="submit" size="sm" disabled={!canEditAlert}>
                设预警
              </Button>
            </form>

            <Button
              size="sm"
              variant={inspectorOpen ? "default" : "primary"}
              onClick={() => setInspectorOpen((v) => !v)}
              title={inspectorOpen ? "隐藏右侧分析栏，拓宽 K 线视野" : "显示右侧相似走势与 AI 诊股栏"}
            >
              {inspectorOpen ? (
                <PanelRightClose className="h-3.5 w-3.5" />
              ) : (
                <PanelRightOpen className="h-3.5 w-3.5" />
              )}
              {inspectorOpen ? "隐藏侧栏" : "显示侧栏"}
            </Button>
          </div>
        </div>

        {/* 第三行：多周期共振状态条（FIX-08：周线趋势 / 日线结构 / 60m MACD / 15m 动能 / 分时相对 VWAP） */}
        {resonance && resonance.items.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 bg-canvas/50 px-3.5 py-1.5 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-muted">多周期共振</span>
              <span className="tag border-accent text-accent">{resonance.summary}</span>
              <div className="flex flex-wrap items-center gap-1.5">
                {resonance.items.map((it) => {
                  const targetPeriod = resolveResonancePeriod(it.period);
                  const activePeriod = targetPeriod === period;
                  return (
                    <button
                      key={it.period}
                      type="button"
                      disabled={!targetPeriod}
                      onClick={() => {
                        if (targetPeriod) setPeriod(targetPeriod);
                      }}
                      title={targetPeriod ? `点击切换主图至 ${it.period}` : undefined}
                      className={`inline-flex items-center gap-1 rounded-xs border px-2 py-0.5 text-2xs transition-colors ${
                        activePeriod
                          ? "border-accent bg-accent-soft/70"
                          : "border-line bg-panel hover:border-line-hover hover:bg-hover/70"
                      }`}
                    >
                      <span className="text-faint">{it.period}</span>
                      <span
                        className={
                          it.tone === "up"
                            ? "font-medium up"
                            : it.tone === "down"
                              ? "font-medium down"
                              : "text-muted"
                        }
                      >
                        {it.signal}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
            {isAtLimitUp && (
              <div className="num flex flex-wrap items-center gap-2.5 text-2xs">
                <span className="tag border-[var(--color-up)] text-[var(--color-up)]">
                  涨停封单 {formatAmount(sealAmountYuan)}
                </span>
                {sealToAmountPct !== null && (
                  <span className="text-muted">
                    封成比 <strong className="up">{sealToAmountPct.toFixed(1)}%</strong>
                  </span>
                )}
                {sealToCircPct !== null && (
                  <span className="text-muted">
                    封流比 <strong className="up">{sealToCircPct.toFixed(2)}%</strong>
                  </span>
                )}
              </div>
            )}
          </div>
        )}
      </section>

      </>);
}
