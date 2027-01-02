/**
 * 多股分时同屏盯盘墙（MultiMonitorPage · /monitor）：
 * - 面向职业短线与多主线交易员，支持 2×2（4窗）/ 3×2（6窗）/ 3×3（9窗）自由网格布局与本地持久化；
 * - 共享全局单一 WebSocket 实时报价与批量 1m 分时曲线（含 VWAP 均价、分时量柱、关键事件标记与悬浮十字读数）；
 * - 支持一键导入「自选股 / 模拟持仓 / 热门连板前排 / 核心大盘宽基」，并叠加显示买卖一档、涨停封单、持仓止损距与价格预警。
 */

import { Select } from "../components/ui/FormControls";
import { ExternalLink, Eye, Grid2x2, Plus, Radar, RefreshCw, ShieldAlert, Sparkles, Trash2, X } from "lucide-react";
import { IntradaySparkline } from "../components/charts/IntradaySparkline";
import { Button, PageHeader, SecuritySearchInput, Segmented, TickCell } from "../components/ui/primitives";
import { QuickAlertPopover } from "../components/widgets/QuickAlertPopover";
import { preferSocketQuote } from "../hooks/useMarketSocket";
import { evaluatePlanLiveState } from "../lib/battlePlanEval";
import { formatAmount, formatPct, formatQuoteAmount, formatPrice, priceDigitsOf, trendClass } from "../lib/format";
import { toast } from "../stores/toast";
import { useMultiMonitorState, type GridLayoutMode, MAX_MONITORS, MONITOR_OPTIONS } from "./useMultiMonitorState";

export function MultiMonitorPage() {
  const {
    navigate, openPeek, openLinkage, layout, setLayout, slots, setSlots, inputQuery,
    setInputQuery, setSelectedItem, addRes, setAddRes, adding, maxSlots, watchQuery, pfQuery,
    planBySym, visibleSlots, ws, seriesMap, curvesLoading, curvesFetching, refetch, watchBySym,
    posBySym, handleAddSymbol, applyPreset, watchGroups, hotThemes, gridCls, chartHeight,
    peekList,
  } = useMultiMonitorState();

  return (
    <div className="space-y-3">
      <PageHeader
        title={
          <span className="inline-flex items-center gap-2">
            <Grid2x2 className="h-4 w-4 text-accent" />
            多股分时同屏盯盘墙
          </span>
        }
        meta={`实时共享单一 WebSocket 报价 + 1m 分时均价曲线 · 当前展示 ${visibleSlots.length}/${maxSlots} 窗 · 双击任意格进入完整 K 线`}
      >
        <div className="flex flex-wrap items-center gap-2">
          <Segmented<GridLayoutMode>
            size="sm"
            ariaLabel="盯盘墙网格布局"
            value={layout}
            onChange={setLayout}
            options={MONITOR_OPTIONS}
          />
          <Button
            size="sm"
            loading={curvesFetching}
            onClick={() => void refetch()}
            title="立即同步全部同屏标的 1m 分时曲线"
          >
            {!curvesFetching && <RefreshCw className="h-3 w-3" />}
            刷新分时
          </Button>
        </div>
      </PageHeader>

      {/* 顶控条：极速加票 + 一键载入预设组 */}
      <section className="panel flex flex-wrap items-center justify-between gap-2 px-3 py-2">
        <form onSubmit={(e) => void handleAddSymbol(e)} className="flex min-w-0 max-w-full items-center gap-1.5">
          <SecuritySearchInput
            controlSize="sm"
            showSearchIcon
            disabled={adding}
            value={inputQuery}
            onChange={(nextSym, item) => {
              setInputQuery(nextSym);
              setSelectedItem(item ?? null);
            }}
            onResolutionChange={setAddRes}
            placeholder="代码 / 名称 / 拼音置顶上墙…"
            ariaLabel="添加盯盘墙标的"
            className="w-60"
          />
          <Button
            type="submit"
            size="sm"
            variant="primary"
            loading={adding}
            disabled={adding || !(addRes ? addRes.canSubmit : Boolean(inputQuery.trim()))}
          >
            {!adding && <Plus className="h-3 w-3" />}
            上墙
          </Button>
        </form>

        <div className="flex flex-wrap items-center gap-1.5 text-2xs">
          <span className="text-faint">一键铺满：</span>
          <Button size="sm" onClick={() => applyPreset("watch")}>
            自选股 ({watchQuery.data?.items?.length ?? 0})
          </Button>
          <Button size="sm" onClick={() => applyPreset("portfolio")}>
            当前持仓 ({pfQuery.data?.positions?.length ?? 0})
          </Button>
          <Button size="sm" onClick={() => applyPreset("leaders")}>
            <Sparkles className="h-3 w-3 text-accent" />
            连板前排
          </Button>
          <Button size="sm" onClick={() => applyPreset("indices")}>
            核心宽基
          </Button>
          {watchGroups.length > 1 && (
            <Select
              aria-label="按自选分组载入盯盘墙"
              defaultValue=""
              onChange={(e) => {
                const grp = e.target.value;
                if (!grp) return;
                const found = watchGroups.find(([g]) => g === grp);
                if (found) {
                  setSlots(found[1].slice(0, MAX_MONITORS));
                  toast.ok(`已载入自选分组「${grp}」(${Math.min(MAX_MONITORS, found[1].length)} 只)`);
                }
                e.target.value = "";
              }}
              className="h-7 rounded-xs border border-line-strong bg-canvas px-1.5 text-2xs text-fg outline-none hover:border-accent"
            >
              <option value="">按自选分组导入…</option>
              {watchGroups.map(([g, list]) => (
                <option key={g} value={g}>
                  {g} ({list.length})
                </option>
              ))}
            </Select>
          )}
          {hotThemes.length > 0 && (
            <Select
              aria-label="按今日热门主线题材载入盯盘墙"
              defaultValue=""
              onChange={(e) => {
                const th = e.target.value;
                if (!th) return;
                const found = hotThemes.find(([t]) => t === th);
                if (found) {
                  setSlots(found[1].slice(0, MAX_MONITORS));
                  toast.ok(`已载入主线「${th}」涨停前排 (${Math.min(MAX_MONITORS, found[1].length)} 只)`);
                }
                e.target.value = "";
              }}
              className="h-7 rounded-xs border border-line-strong bg-canvas px-1.5 text-2xs text-accent outline-none hover:border-accent"
            >
              <option value="">按主线题材导入…</option>
              {hotThemes.map(([th, list]) => (
                <option key={th} value={th}>
                  {th} ({list.length}涨停)
                </option>
              ))}
            </Select>
          )}
          {slots.length > 0 && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setSlots([])}
              title="清空全部盯盘槽位"
            >
              <Trash2 className="h-3 w-3 text-faint" />
              清空
            </Button>
          )}
        </div>
      </section>

      {/* 多宫格分时画布 */}
      {visibleSlots.length === 0 ? (
        <section className="panel flex flex-col items-center justify-center gap-3 py-16 text-center">
          <Grid2x2 className="h-8 w-8 text-faint" />
          <div className="text-sm font-medium text-fg-strong">盯盘墙当前为空</div>
          <p className="text-xs text-muted">
            点击上方「自选股 / 当前持仓 / 连板前排 / 核心宽基」一键铺满，或手动输入证券代码上墙。
          </p>
        </section>
      ) : (
        <div className={`grid gap-3 ${gridCls}`}>
          {visibleSlots.map((slot) => {
            const watch = watchBySym.get(slot.symbol);
            const pos = posBySym.get(slot.symbol);
            const curve = seriesMap[slot.symbol];
            const q = preferSocketQuote(ws.quotes[slot.symbol], watch?.quote);
            const digits = priceDigitsOf(slot.symbol);
            const displayName =
              (curve?.name && curve.name !== slot.symbol ? curve.name : "") ||
              (q?.name && q.name !== slot.symbol ? q.name : "") ||
              slot.name ||
              slot.symbol;
            const livePrice =
              q?.price ??
              (curve?.price != null && curve.price > 0 ? curve.price : undefined) ??
              pos?.market_price ??
              0;
            const livePct = q?.pct_chg ?? curve?.pct_chg ?? null;
            const pctCls = trendClass(livePct);
            const bid1 = q?.bids?.[0];
            const ask1 = q?.asks?.[0];
            const sealAmt =
              bid1 && (!ask1 || ask1.volume_lots === 0) && (livePct ?? 0) >= 9.5
                ? bid1.price * bid1.volume_lots * 100
                : 0;
            const distStop =
              pos?.stop_loss != null && livePrice > 0
                ? ((livePrice - pos.stop_loss) / livePrice) * 100
                : null;
            const hitAlert =
              q &&
              watch &&
              ((watch.alert_above != null && q.price >= watch.alert_above) ||
                (watch.alert_below != null && q.price <= watch.alert_below));
            const pnlPct =
              pos && pos.avg_cost > 0 && livePrice > 0
                ? ((livePrice - pos.avg_cost) / pos.avg_cost) * 100
                : pos?.unrealized_pnl_pct ?? null;
            const planItem = planBySym.get(slot.symbol);
            const planTrigger = planItem ? evaluatePlanLiveState(planItem, livePrice) : null;

            return (
              <section
                key={slot.symbol}
                onDoubleClick={() => navigate(`/technical/${encodeURIComponent(slot.symbol)}`)}
                className={`panel flex flex-col overflow-hidden transition-colors hover:border-line-hover ${
                  planTrigger?.code === "invalidated"
                    ? "border-danger/80"
                    : planTrigger?.code === "ready"
                      ? "border-accent/80"
                      : hitAlert || (distStop !== null && distStop <= 2)
                        ? "border-warn/80"
                        : ""
                }`}
              >
                {/* 卡片顶栏：名称 + 实时跳动价 + 快捷联动 */}
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-line bg-surface/50 px-2.5 py-1.5">
                  <div className="flex min-w-0 flex-wrap items-baseline gap-x-1.5 gap-y-1">
                    <button
                      type="button"
                      onClick={() => navigate(`/technical/${encodeURIComponent(slot.symbol)}`)}
                      className="truncate text-xs font-semibold text-fg-strong hover:text-accent"
                    >
                      {displayName}
                    </button>
                    <span className="num shrink-0 text-2xs text-faint">{slot.symbol}</span>
                    {pos && (
                      <span className="shrink-0 rounded-xs border border-accent/40 bg-accent-deep/40 px-1 text-2xs text-accent">
                        持仓
                      </span>
                    )}
                    {planTrigger && (
                      <span
                        className={`shrink-0 rounded-xs border px-1 text-2xs font-semibold ${
                          planTrigger.code === "invalidated"
                            ? "border-danger/60 bg-danger/15 text-danger"
                            : planTrigger.code === "target_hit"
                              ? "border-[var(--color-up)] text-up"
                              : "border-accent bg-accent-deep/60 text-accent-strong"
                        }`}
                        title={planTrigger.detail}
                      >
                        {planTrigger.label}
                      </span>
                    )}
                    {hitAlert && (
                      <ShieldAlert
                        className="h-3 w-3 shrink-0 text-warn"
                        aria-label="已触发设定预警价"
                      />
                    )}
                  </div>

                  <div className="ml-auto flex flex-wrap items-center justify-end gap-1.5">
                    <TickCell
                      value={livePrice || undefined}
                      className={`num text-xs font-semibold ${pctCls}`}
                    >
                      {livePrice > 0 ? formatPrice(livePrice, digits) : "—"}
                    </TickCell>
                    <span className={`num text-xs font-semibold ${pctCls}`}>
                      {livePct != null ? formatPct(livePct) : "—"}
                    </span>
                    <div className="ml-0.5 flex items-center gap-0.5">
                      <QuickAlertPopover
                        symbol={slot.symbol}
                        name={displayName}
                        price={livePrice || undefined}
                        watchlistId={watch?.id}
                        initialGroup={watch?.group_name}
                        initialAbove={watch?.alert_above}
                        initialBelow={watch?.alert_below}
                        compact
                      />
                      <button
                        type="button"
                        onClick={() => openLinkage({ symbol: slot.symbol })}
                        className="rounded p-0.5 text-faint hover:bg-raised hover:text-accent"
                        title="同板块五类角色分时联动对比"
                      >
                        <Radar className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => openPeek(slot.symbol, displayName, peekList)}
                        className="rounded p-0.5 text-faint hover:bg-raised hover:text-accent"
                        title="弹出五档与近60日K线速览"
                      >
                        <Eye className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => navigate(`/technical/${encodeURIComponent(slot.symbol)}`)}
                        className="rounded p-0.5 text-faint hover:bg-raised hover:text-fg-strong"
                        title="进入完整K线工作台"
                      >
                        <ExternalLink className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          setSlots((prev) => prev.filter((x) => x.symbol !== slot.symbol))
                        }
                        className="rounded p-0.5 text-faint hover:bg-raised hover:text-danger"
                        title="移出盯盘墙"
                        aria-label={`移出 ${displayName}`}
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                </div>

                {/* 分时曲线主体（含 0% 昨收虚线、VWAP 黄线、量柱与事件点） */}
                <div className="p-2">
                  <IntradaySparkline
                    points={curve?.points}
                    events={curve?.events}
                    pctChg={livePct}
                    height={chartHeight}
                    showVolume
                    showAxes
                    interactive
                    loading={curvesLoading && !curve}
                  />
                </div>

                {/* 底部盘口 & 持仓/预警风控微条 */}
                <div className="num flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5 border-t border-line bg-canvas/60 px-2.5 py-1 text-2xs text-muted">
                  <div className="flex flex-wrap items-center gap-2">
                    {q?.amount != null && q.amount > 0 && (
                      <span>{formatQuoteAmount(q)}</span>
                    )}
                    {q?.volume_ratio != null && q.volume_ratio > 0 && (
                      <span>
                        量比{" "}
                        <strong className={q.volume_ratio >= 2 ? "text-warn" : "text-fg"}>
                          {q.volume_ratio.toFixed(1)}x
                        </strong>
                      </span>
                    )}
                    {curve?.dist_vwap_pct != null && (
                      <span>
                        均偏{" "}
                        <strong className={trendClass(curve.dist_vwap_pct)}>
                          {formatPct(curve.dist_vwap_pct)}
                        </strong>
                      </span>
                    )}
                    {sealAmt > 0 && (
                      <span className="font-semibold text-up">
                        封单 {formatAmount(sealAmt)}
                      </span>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {pos && pnlPct != null && (
                      <span className={trendClass(pnlPct)}>
                        持仓盈 {formatPct(pnlPct)}
                      </span>
                    )}
                    {distStop !== null && (
                      <span className={distStop <= 2 ? "font-semibold text-danger" : "text-faint"}>
                        {distStop <= 0 ? "⚠ 破止损" : `距损+${distStop.toFixed(1)}%`}
                      </span>
                    )}
                    {!pos && watch?.alert_above != null && (
                      <span className="text-up">↑{formatPrice(watch.alert_above, digits)}</span>
                    )}
                    {!pos && watch?.alert_below != null && (
                      <span className="text-down">↓{formatPrice(watch.alert_below, digits)}</span>
                    )}
                    {bid1 && ask1 && sealAmt === 0 && !pos && watch?.alert_above == null && (
                      <span className="text-faint">
                        买一 {formatPrice(bid1.price, digits)} / 卖一 {formatPrice(ask1.price, digits)}
                      </span>
                    )}
                  </div>
                </div>
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
}
