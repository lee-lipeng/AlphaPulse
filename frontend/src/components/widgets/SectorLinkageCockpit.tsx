/**
 * 板块联动与五类角色同屏分时对比舱（SectorLinkageCockpit）：
 * - 复用于「短线联动作战页」「全局联动抽屉」与「每日复盘盘后分时回放」；
 * - 同屏对比同主线「前排情绪龙 / 百亿容量中军 / 20cm 弹性套利 / 低位补涨 / 负反馈拖累锚」；
 * - 支持「归一化同轴分时叠加（含首封/炸板/点火/破均线打点）」与「2×3 微型分时联屏（各带 VWAP 黄线）」双视图；
 * - 实时输出板块整体带动性 5 维评分与 5 大拉高诱多/主力出货红灯诊断。
 */

import {
  AlertTriangle,
  Check,
  Crown,
  ExternalLink,
  Eye,
  Flame,
  Plus,
  ShieldAlert,
  ShieldCheck,
  TrendingDown,
  Zap,
} from "lucide-react";
import { formatAmount, formatPct, formatPrice, priceDigitsOf, trendClass } from "../../lib/format";
import { IntradaySparkline } from "../charts/IntradaySparkline";
import { Panel, Segmented } from "../ui/primitives";
import { ROLE_META, SyncedOverlayChart, MiniRoleIntradayCard } from "./SectorLinkageCockpit.state";
import { useSectorLinkageCockpitState } from "./SectorLinkageCockpit.state";

export function SectorLinkageCockpit(props: Parameters<typeof useSectorLinkageCockpitState>[0]) {
  const state = useSectorLinkageCockpitState(props);
  const { data, indexCurve, onSelectConcept, onSelectFocusSymbol, compact, openPeek, chartMode,
    setChartMode, showAllMembers, setShowAllMembers, pinnedSyms, setPinnedSyms, drive,
    trap, sum, overlayBySym, extraCurvesLoading, effectiveOverlaySeries, togglePinCompare,
    getStockCurve, trapBorderVar, driveColorVar, formatFlowSafe, formatRet3mSafe, goStock,
    peekList, roleGroups,
  } = state;

  return (
    <div className="space-y-3">
      {/* 顶栏：题材切换胶囊 + 整体带动性 vs 防诱多诊断双卡 */}
      {data.related_concepts.length > 1 && onSelectConcept && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-2xs text-faint">切换关联题材：</span>
          {data.related_concepts.map((c) => (
            <button
              key={c}
              type="button"
              onClick={() => onSelectConcept(c)}
              className={`rounded-full border px-2.5 py-0.5 text-2xs transition-colors ${
                c === data.concept
                  ? "border-accent bg-accent-deep font-semibold text-accent-strong"
                  : "border-line-strong bg-canvas text-muted hover:border-accent hover:text-fg-strong"
              }`}
            >
              {c}
            </button>
          ))}
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
        {/* 板块整体带动性 5 维仪表卡 */}
        <section className="panel p-3 lg:col-span-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Flame className="h-4 w-4 text-accent" />
              <span className="text-sm font-semibold text-fg-strong">
                {data.concept || "主线板块"} · 整体带动性
              </span>
              <span
                className="num rounded-xs border px-1.5 py-0.5 text-xs font-semibold"
                style={{ borderColor: driveColorVar, color: driveColorVar }}
              >
                {drive.score != null ? `${drive.score.toFixed(1)} 分 · ${drive.grade}` : drive.grade}
              </span>
            </div>
            <div className="num flex flex-wrap items-center gap-2 text-2xs text-muted">
              <span>红盘 {sum.up_ratio_pct.toFixed(0)}%</span>
              <span>
                涨停 <strong className="up">{sum.limit_up_count}</strong> / 炸{" "}
                <strong className="text-warn">{sum.broken_count}</strong> / 跌{" "}
                <strong className="down">{sum.limit_down_count}</strong>
              </span>
              <span className={sum.main_net_inflow !== 0 ? trendClass(sum.main_net_inflow) : "text-faint"}>
                主力 {formatFlowSafe(sum.main_net_inflow)}
              </span>
            </div>
          </div>

          <div className="mt-2.5 grid grid-cols-5 gap-2">
            {(
              [
                ["扩散广度", drive.sub_scores.diffusion],
                ["脉冲协同", drive.sub_scores.sync_pulse],
                ["梯队完整", drive.sub_scores.echelon],
                ["封板稳定", drive.sub_scores.seal_stability],
                ["资金共振", drive.sub_scores.capital_resonance],
              ] as const
            ).map(([lbl, val]) => (
              <div key={lbl} className="space-y-1">
                <div className="flex items-center justify-between text-2xs">
                  <span className="text-faint">{lbl}</span>
                  <span className="num font-medium text-fg">{val.toFixed(0)}</span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-canvas">
                  <div
                    className="h-full rounded-full transition-all"
                    style={{
                      width: `${Math.max(4, Math.min(100, val))}%`,
                      backgroundColor:
                        val >= 70
                          ? "var(--color-up)"
                          : val >= 45
                            ? "var(--color-accent)"
                            : "var(--color-down)",
                    }}
                  />
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* 防拉高诱多 / 主力出货红灯诊断卡 */}
        <section
          className="panel p-3 lg:col-span-6"
          style={{ borderLeftWidth: 3, borderLeftColor: trapBorderVar }}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              {trap.risk_level === "danger" ? (
                <ShieldAlert className="h-4 w-4 text-danger" />
              ) : trap.risk_level === "caution" ? (
                <AlertTriangle className="h-4 w-4 text-warn" />
              ) : (
                <ShieldCheck className="h-4 w-4 text-ok" />
              )}
              <span className="text-sm font-semibold text-fg-strong">
                防诱多出货诊断
                {trap.target_name ? ` · ${trap.target_name}` : ""}
              </span>
            </div>
            <span
              className="rounded-xs border px-2 py-0.5 text-xs font-semibold"
              style={{ borderColor: trapBorderVar, color: trapBorderVar }}
            >
              {trap.verdict}
            </span>
          </div>

          <p className="mt-1.5 text-xs leading-relaxed text-fg">{trap.action_guidance}</p>

          {trap.flags.length > 0 && (
            <div className="mt-2 space-y-1">
              {trap.flags.map((fl) => (
                <div
                  key={fl.code}
                  className="flex items-start gap-1.5 rounded-xs bg-canvas px-2 py-1 text-2xs"
                >
                  <span
                    className="mt-0.5 shrink-0 font-semibold"
                    style={{
                      color:
                        fl.severity === "danger" ? "var(--color-danger)" : "var(--color-warn)",
                    }}
                  >
                    [{fl.title}]
                  </span>
                  <span className="text-muted">{fl.detail}</span>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      {/* 核心区：同屏分时对比图（同轴叠加 + 2×3 同步联屏，含 VWAP 黄线与成交量柱） */}
      <Panel
        title={`五类核心角色同步分时对比 · ${data.concept}`}
        meta={
          data.is_historical
            ? `历史归档复盘 (${data.trade_date}) · 对齐 241 分钟槽`
            : `交易日 ${data.trade_date} · 悬浮同步读数 · 可在下方任意个股点击「+对比」加入同屏对比`
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {pinnedSyms.length > 0 && (
              <button
                type="button"
                onClick={() => setPinnedSyms([])}
                className="rounded border border-accent/60 bg-accent-deep/30 px-2 py-0.5 text-2xs text-accent-strong hover:border-accent"
              >
                已加对比 {pinnedSyms.length} 只 · 清空
              </button>
            )}
            <Segmented<"both" | "overlay" | "grid">
              size="sm"
              wrap
              ariaLabel="分时对比模式切换"
              value={chartMode}
              onChange={setChartMode}
              options={[
                { value: "both", label: "叠加+联屏" },
                { value: "overlay", label: "同轴叠加" },
                { value: "grid", label: "多股联屏" },
              ]}
            />
          </div>
        }
      >
        <div className="space-y-3 p-2.5">
          {(chartMode === "overlay" || chartMode === "both") &&
            (effectiveOverlaySeries.some((s) => s.points.length > 0) ? (
              <SyncedOverlayChart
                seriesList={effectiveOverlaySeries}
                compositeCurve={data.sector_composite_curve}
                indexCurve={indexCurve}
                height={compact ? 240 : chartMode === "both" ? 265 : 310}
              />
            ) : (
              <div className="flex h-[200px] items-center justify-center text-xs text-faint">
                当前标的暂无 1m 分时曲线（盘中实时通道或收盘归档就绪后自动呈现）
              </div>
            ))}
          {(chartMode === "grid" || chartMode === "both") && (
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
              {effectiveOverlaySeries.map((s) => (
                <MiniRoleIntradayCard
                  key={s.symbol}
                  series={s}
                  onSelectFocus={(sym) => onSelectFocusSymbol?.(sym)}
                  onOpenStock={goStock}
                />
              ))}
            </div>
          )}
        </div>
      </Panel>

      {/* 五类角色结构化对照矩阵 */}
      <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2 xl:grid-cols-5">
        {roleGroups.map(({ key, rows }) => {
          const meta = ROLE_META[key];
          return (
            <section key={key} className="panel flex flex-col overflow-hidden">
              <div className="border-b border-line bg-surface/50 px-2.5 py-2">
                <div className="flex items-center justify-between gap-1">
                  <span className="inline-flex items-center gap-1 text-xs font-semibold text-fg-strong">
                    {key === "front_leader" && <Crown className="h-3.5 w-3.5 text-up" />}
                    {key === "pioneer_20cm" && <Zap className="h-3.5 w-3.5 text-accent" />}
                    {key === "drag_anchor" && <TrendingDown className="h-3.5 w-3.5 text-down" />}
                    {meta.title}
                  </span>
                  <span className="num text-2xs text-faint">{rows.length}只</span>
                </div>
                <div className="mt-0.5 text-2xs text-faint">{meta.subtitle}</div>
              </div>
              <div className="divide-y divide-line">
                {rows.length === 0 ? (
                  <div className="px-2.5 py-4 text-center text-2xs text-faint">暂无达标标的</div>
                ) : (
                  rows.map((st) => {
                    const digits = priceDigitsOf(st.symbol);
                    const curve = getStockCurve(st.symbol);
                    const inCompare =
                      overlayBySym.has(st.symbol) || pinnedSyms.includes(st.symbol);
                    return (
                      <div
                        key={st.symbol}
                        className={`p-2.5 text-xs transition-colors ${
                          st.is_focus ? "bg-accent-deep/30" : "hover:bg-raised/60"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-1">
                          <button
                            type="button"
                            onClick={() =>
                              onSelectFocusSymbol ? onSelectFocusSymbol(st.symbol) : goStock(st.symbol)
                            }
                            className="min-w-0 truncate text-left hover:text-accent"
                            title="点击设为当前诱多诊断对比焦点"
                          >
                            <span className="font-semibold text-fg-strong">{st.name}</span>
                            {st.continuous_boards >= 2 && (
                              <span className="num ml-1 rounded bg-up-soft px-1 text-2xs font-semibold text-up">
                                {st.continuous_boards}板
                              </span>
                            )}
                          </button>
                          <span className={`num shrink-0 font-semibold ${trendClass(st.pct_chg)}`}>
                            {formatPct(st.pct_chg)}
                          </span>
                        </div>

                        {/* 内嵌个股 1m 分时走势迷你图（含红绿价线、VWAP黄线、底部量柱与悬浮读数） */}
                        <div className="mt-1.5">
                          <IntradaySparkline
                            points={curve.points}
                            events={curve.events}
                            pctChg={st.pct_chg}
                            height={50}
                            showVolume
                            showAxes
                            loading={extraCurvesLoading && curve.points.length === 0}
                          />
                        </div>

                        <div className="num mt-1.5 flex flex-wrap items-center justify-between gap-x-2 text-2xs text-muted">
                          <span>现 {formatPrice(st.price, digits)}</span>
                          <span className={trendClass(st.dist_vwap_pct)}>
                            VWAP {formatPct(st.dist_vwap_pct)}
                          </span>
                          <span className={st.ret_3m !== 0 ? trendClass(st.ret_3m) : "text-faint"}>
                            3m {formatRet3mSafe(st.ret_3m)}
                          </span>
                        </div>

                        <div className="num mt-1 flex flex-wrap items-center justify-between gap-x-2 text-2xs text-faint">
                          <span>额 {formatAmount(st.amount)}</span>
                          <span>流 {st.circ_mv_yi.toFixed(0)}亿</span>
                          {st.main_net_inflow !== 0 && (
                            <span className={trendClass(st.main_net_inflow)}>
                              主 {formatFlowSafe(st.main_net_inflow)}
                            </span>
                          )}
                        </div>

                        <div className="mt-1.5 flex flex-wrap items-center justify-between gap-1">
                          <div className="flex flex-wrap items-center gap-1">
                            {st.seal_amount_yi > 0 && (
                              <span className="num rounded bg-canvas px-1 py-0.2 text-2xs text-up">
                                封{st.seal_amount_yi.toFixed(1)}亿
                              </span>
                            )}
                            {st.hot_rank != null && st.hot_rank <= 80 && (
                              <span className="num rounded bg-canvas px-1 py-0.2 text-2xs text-accent">
                                人气#{st.hot_rank}
                              </span>
                            )}
                            {key === "low_catchup" && st.ret_20d != null && (
                              <span className="num rounded bg-canvas px-1 py-0.2 text-2xs text-ok">
                                20日{formatPct(st.ret_20d)}
                              </span>
                            )}
                            {st.gene_tag && (
                              <span className="rounded bg-canvas px-1 py-0.2 text-2xs text-muted">
                                {st.gene_tag.split("(")[0]}
                              </span>
                            )}
                          </div>
                          <div className="inline-flex items-center gap-1">
                            {!overlayBySym.has(st.symbol) && (
                              <button
                                type="button"
                                onClick={() => togglePinCompare(st.symbol)}
                                className={`inline-flex items-center gap-0.5 rounded border px-1 py-0.2 text-2xs transition-colors ${
                                  inCompare
                                    ? "border-accent bg-accent-deep/30 text-accent-strong"
                                    : "border-line-strong text-faint hover:border-accent hover:text-accent"
                                }`}
                                title="加入或移出上方同轴分时对比图"
                              >
                                {inCompare ? <Check className="h-2.5 w-2.5" /> : <Plus className="h-2.5 w-2.5" />}
                                对比
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => openPeek(st.symbol, st.name, peekList)}
                              className="rounded p-0.5 text-faint hover:text-accent"
                              title="速览分时与K线"
                            >
                              <Eye className="h-3 w-3" />
                            </button>
                            <button
                              type="button"
                              onClick={() => goStock(st.symbol)}
                              className="rounded p-0.5 text-faint hover:text-fg-strong"
                              title="打开个股分析"
                            >
                              <ExternalLink className="h-3 w-3" />
                            </button>
                          </div>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </section>
          );
        })}
      </div>

      {/* 可展开的同板块完整成分股身位对比表 */}
      <Panel
        title={`同板块完整成分股身位对照 (${data.members.length}只)`}
        meta="点击任意行可切换为防诱多诊断焦点"
        actions={
          <button
            type="button"
            onClick={() => setShowAllMembers((v) => !v)}
            className="text-xs text-accent hover:underline"
          >
            {showAllMembers ? "收起明细" : "展开全部"}
          </button>
        }
      >
        <div className="overflow-x-auto">
          <table className="dt">
            <thead>
              <tr>
                <th>标的</th>
                <th>当日分时 (含VWAP)</th>
                <th>角色</th>
                <th className="text-right">涨幅</th>
                <th className="text-right">3m涨速</th>
                <th className="text-right">偏离VWAP</th>
                <th className="text-right">主力净流</th>
                <th className="text-right">成交额 / 流通</th>
                <th className="text-right">20日涨幅</th>
                <th className="text-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {(showAllMembers ? data.members : data.members.slice(0, 10)).map((m) => {
                const curve = getStockCurve(m.symbol);
                const isPinned = pinnedSyms.includes(m.symbol);
                const inOverlay = overlayBySym.has(m.symbol) || isPinned;
                return (
                  <tr
                    key={m.symbol}
                    onClick={() => onSelectFocusSymbol?.(m.symbol)}
                    className={`cursor-pointer ${m.is_focus ? "bg-accent-deep/30" : ""}`}
                  >
                    <td className="whitespace-nowrap">
                      <span className="font-medium text-fg-strong">{m.name}</span>
                      <span className="num ml-1.5 text-2xs text-faint">{m.symbol}</span>
                    </td>
                    <td className="py-1" onClick={(e) => e.stopPropagation()}>
                      <IntradaySparkline
                        points={curve.points}
                        events={curve.events}
                        pctChg={m.pct_chg}
                        width={96}
                        height={28}
                        loading={extraCurvesLoading && curve.points.length === 0}
                      />
                    </td>
                    <td className="whitespace-nowrap">
                      <span className="tag text-2xs">{m.role_label}</span>
                    </td>
                    <td className={`num text-right font-semibold ${trendClass(m.pct_chg)}`}>
                      {formatPct(m.pct_chg)}
                    </td>
                    <td className={`num text-right ${m.ret_3m !== 0 ? trendClass(m.ret_3m) : "text-faint"}`}>
                      {formatRet3mSafe(m.ret_3m)}
                    </td>
                    <td className={`num text-right ${trendClass(m.dist_vwap_pct)}`}>
                      {formatPct(m.dist_vwap_pct)}
                    </td>
                    <td className={`num text-right ${m.main_net_inflow !== 0 ? trendClass(m.main_net_inflow) : "text-faint"}`}>
                      {formatFlowSafe(m.main_net_inflow)}
                    </td>
                    <td className="num text-right text-muted">
                      {formatAmount(m.amount)} / {m.circ_mv_yi.toFixed(0)}亿
                    </td>
                    <td className={`num text-right ${m.ret_20d != null ? trendClass(m.ret_20d) : "text-faint"}`}>
                      {m.ret_20d != null ? formatPct(m.ret_20d) : "—"}
                    </td>
                    <td className="whitespace-nowrap text-right" onClick={(e) => e.stopPropagation()}>
                      <div className="inline-flex items-center gap-1.5">
                        {!overlayBySym.has(m.symbol) && (
                          <button
                            type="button"
                            onClick={() => togglePinCompare(m.symbol)}
                            className={`rounded border px-1.5 py-0.5 text-2xs transition-colors ${
                              inOverlay
                                ? "border-accent bg-accent-deep/30 text-accent-strong"
                                : "border-line-strong text-muted hover:border-accent hover:text-accent"
                            }`}
                          >
                            {isPinned ? "已对比" : "+对比"}
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => goStock(m.symbol)}
                          className="text-2xs text-accent hover:underline"
                        >
                          K线
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}
