import { AlertTriangle, ArrowRight, Compass, Globe, Star } from "lucide-react";
import { formatPct, trendClass } from "../../lib/format";
import { DataState, Panel, QuickSymActions, Segmented, SkeletonTable, interactiveRowProps } from "../ui/primitives";
import { useMultiAssetToolboxPanelState } from "./MultiAssetToolboxPanel.state";

export function renderEtfRotation(state: ReturnType<typeof useMultiAssetToolboxPanelState>) {
  const {
    navigate, subTool, etfClassFilter, setEtfClassFilter, addingSym, handleQuickAddWatchlist,
    etfQuery, etfData, filteredEtfItems,
  } = state;
  if (subTool !== "etf") return null;

  return (
    <DataState
      loading={etfQuery.isLoading && !etfData}
      error={!etfData ? etfQuery.error : null}
      onRetry={() => void etfQuery.refetch()}
      skeleton={<SkeletonTable rows={8} cols={8} />}
    >
      {etfData && (
        <div className="space-y-3">
          {/* 顶部轮动状态与跨境溢价告警条 */}
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
            <div className="panel p-3 lg:col-span-8">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-fg-strong">
                  <Compass className="h-4 w-4 text-accent" />
                  {etfData.regime}
                </span>
                <span className="num text-2xs text-faint">
                  插件 `get_etf_momentum_rotation` · {etfData.as_of}
                </span>
              </div>
              <p className="mt-1.5 text-xs leading-relaxed text-fg">{etfData.allocation_hint}</p>
              {etfData.top_picks.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {etfData.top_picks.map((p, idx) => (
                    <button
                      key={p.symbol}
                      type="button"
                      onClick={() => navigate(`/technical/${encodeURIComponent(p.symbol)}`)}
                      className="inline-flex items-center gap-1.5 rounded-sm border border-accent/40 bg-accent/10 px-2 py-1 text-xs text-fg-strong transition-colors hover:border-accent"
                    >
                      <span className="num font-semibold text-accent">#{idx + 1}</span>
                      <span>{p.name}</span>
                      {p.macro_badge && (
                        <span
                          className={`rounded-xs px-1 py-0.5 text-2xs font-medium ${
                            p.macro_fit === "tailwind"
                              ? "bg-up/15 text-up"
                              : p.macro_fit === "headwind"
                                ? "bg-down/15 text-down"
                                : "bg-surface text-muted"
                          }`}
                        >
                          {p.macro_badge}
                        </span>
                      )}
                      <span className="num text-2xs text-muted">
                        动量 {p.momentum_score != null ? p.momentum_score.toFixed(1) : "—"} · R²{" "}
                        {p.r2 != null ? p.r2.toFixed(2) : "—"}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="panel p-3 lg:col-span-4">
              <div className="inline-flex items-center gap-1.5 text-xs font-medium text-fg-strong">
                <AlertTriangle className="h-3.5 w-3.5 text-warn" />
                跨境 ETF 溢价风险监控
              </div>
              {etfData.cross_border_alerts.length === 0 ? (
                <div className="mt-2 text-2xs leading-relaxed text-muted">
                  当前纳指/标普/恒生互联等跨境 ETF 未检测到 ≥2% 显著高溢价（或净值估值暂未披露）。
                </div>
              ) : (
                <div className="mt-2 space-y-1.5">
                  {etfData.cross_border_alerts.map((a) => (
                    <div
                      key={a.symbol}
                      className="flex items-center justify-between rounded-sm border border-warn/40 bg-canvas px-2 py-1 text-2xs"
                    >
                      <span className="font-medium text-fg-strong">{a.name}</span>
                      <span className="num font-semibold text-warn">
                        溢价 +{a.premium_pct?.toFixed(2)}% ({a.premium_tag})
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Phase 3: 全球宏观象限 Top-Down × ETF 动量 Bottom-Up 双共振横幅 */}
          {etfData.macro_overlay?.available && (
            <div className="panel flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="inline-flex items-center gap-1.5 font-semibold text-fg-strong">
                  <Globe className="h-3.5 w-3.5 text-accent" />
                  全球宏观象限共振
                </span>
                <span className="rounded-xs border border-accent/40 bg-accent/10 px-1.5 py-0.5 text-2xs font-medium text-accent">
                  {(etfData.macro_overlay.quadrant_label || "").split("（")[0]}
                </span>
                {etfData.macro_overlay.real_10y_tips != null && (
                  <span className="num text-2xs text-muted">
                    10Y TIPS {etfData.macro_overlay.real_10y_tips.toFixed(2)}%
                  </span>
                )}
                {etfData.macro_overlay.open_rai_score != null && (
                  <span className="num text-2xs text-muted">
                    Open-RAI {etfData.macro_overlay.open_rai_score > 0 ? "+" : ""}
                    {etfData.macro_overlay.open_rai_score.toFixed(2)}
                  </span>
                )}
                {(etfData.macro_overlay.resonance_picks?.length ?? 0) > 0 ? (
                  <span className="text-2xs text-up">
                    宏观×动量双共振：
                    {etfData.macro_overlay.resonance_picks!.map((r) => r.name).join(" · ")}
                  </span>
                ) : (
                  <span className="text-2xs text-muted">
                    象限占优：{(etfData.macro_overlay.favored_assets || []).join(" · ")}
                  </span>
                )}
              </div>
              <button
                type="button"
                onClick={() => navigate("/global-macro")}
                className="inline-flex items-center gap-1 text-2xs text-accent hover:underline"
              >
                查看全球宏观终端
                <ArrowRight className="h-3 w-3" />
              </button>
            </div>
          )}

          {/* 17 只全天候 ETF 排行表 */}
          <Panel
            title="全天候多资产 ETF 动量评分榜（对数斜率 × R² · RSRS / MA20 择时）"
            meta="公式：年化回归斜率 × R² × 100；剔除高波动毛刺，兼顾宽基、红利、行业、黄金、国债与跨境全球"
            actions={
              <Segmented
                size="sm"
                ariaLabel="ETF 资产类别筛选"
                value={etfClassFilter}
                onChange={setEtfClassFilter}
                options={[
                  { value: "ALL", label: "全部" },
                  { value: "A股宽基", label: "A股宽基" },
                  { value: "成长主线", label: "行业成长" },
                  { value: "防御", label: "红利/黄金/国债" },
                  { value: "跨境", label: "跨境全球" },
                ]}
              />
            }
          >
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的 / 类别</th>
                    <th className="text-right">现价 / 今日</th>
                    <th className="text-right">动量分 (斜率×R²)</th>
                    <th className="text-right">趋势平滑 R²</th>
                    <th className="text-right">5日 / 20日</th>
                    <th className="text-right">20日波动率</th>
                    <th className="text-right">RSRS斜率</th>
                    <th className="text-right">跨境溢价</th>
                    <th>择时状态</th>
                    <th className="text-right">自选</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredEtfItems.map((it) => (
                    <tr
                      key={it.symbol}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(it.symbol)}`)
                      )}
                      className="group cursor-pointer"
                    >
                      <td className="whitespace-nowrap">
                        <div className="relative flex items-center gap-2">
                          <div>
                            <div className="flex items-center gap-1.5">
                              <span className="font-medium text-fg-strong">{it.name}</span>
                              <span className="num text-2xs text-faint">{it.symbol}</span>
                              {it.macro_badge && (
                                <span
                                  title={it.macro_reason || it.macro_badge}
                                  className={`rounded-xs px-1.5 py-0.5 text-2xs font-medium ${
                                    it.macro_fit === "tailwind"
                                      ? "bg-up/15 text-up"
                                      : it.macro_fit === "headwind"
                                        ? "bg-down/15 text-down"
                                        : "bg-surface text-muted"
                                  }`}
                                >
                                  {it.macro_badge}
                                </span>
                              )}
                            </div>
                            <div className="text-2xs text-muted">{it.asset_class}</div>
                          </div>
                          <QuickSymActions symbol={it.symbol} overlay />
                        </div>
                      </td>
                      <td className="num whitespace-nowrap text-right">
                        <div className="text-fg-strong">
                          {it.price != null ? it.price.toFixed(3) : "—"}
                        </div>
                        <div className={`text-2xs ${trendClass(it.pct_chg)}`}>
                          {it.pct_chg != null ? formatPct(it.pct_chg) : "—"}
                        </div>
                      </td>
                      <td
                        className={`num text-right font-semibold ${trendClass(it.momentum_score)}`}
                      >
                        {it.momentum_score != null ? it.momentum_score.toFixed(2) : "—"}
                      </td>
                      <td className="num text-right text-muted">
                        {it.r2 != null ? it.r2.toFixed(3) : "—"}
                      </td>
                      <td className="num whitespace-nowrap text-right text-xs">
                        <span className={trendClass(it.ret_5d_pct)}>
                          {it.ret_5d_pct != null ? formatPct(it.ret_5d_pct) : "—"}
                        </span>
                        {" / "}
                        <span className={trendClass(it.ret_20d_pct)}>
                          {it.ret_20d_pct != null ? formatPct(it.ret_20d_pct) : "—"}
                        </span>
                      </td>
                      <td className="num text-right text-muted">
                        {it.vol_20d_pct != null ? `${it.vol_20d_pct.toFixed(1)}%` : "—"}
                      </td>
                      <td className="num text-right text-muted">
                        {it.rsrs_slope != null ? it.rsrs_slope.toFixed(2) : "—"}
                      </td>
                      <td
                        className="num whitespace-nowrap text-right"
                        title={
                          it.ref_nav != null
                            ? `参考单位净值 ${it.ref_nav.toFixed(4)}${it.nav_time ? ` (${it.nav_time})` : ""}`
                            : undefined
                        }
                      >
                        {it.is_cross_border ? (
                          <div>
                            <span
                              className={
                                it.premium_pct != null && it.premium_pct >= 5
                                  ? "font-semibold text-danger"
                                  : it.premium_pct != null && it.premium_pct >= 2
                                    ? "font-medium text-warn"
                                    : it.premium_pct != null && it.premium_pct <= -1.5
                                      ? "font-medium text-ok"
                                      : "text-fg"
                              }
                            >
                              {it.premium_pct != null
                                ? `${it.premium_pct >= 0 ? "+" : ""}${it.premium_pct.toFixed(2)}%`
                                : it.premium_tag}
                            </span>
                            {it.ref_nav != null && (
                              <div className="text-2xs text-faint">
                                净 {it.ref_nav.toFixed(3)}
                              </div>
                            )}
                          </div>
                        ) : (
                          <span className="text-faint">—</span>
                        )}
                      </td>
                      <td className="whitespace-nowrap">
                        <span
                          className={`tag ${
                            it.timing_state === "强势可配"
                              ? "border-[var(--color-up)]/40 up"
                              : it.timing_state === "趋势走弱"
                                ? "border-[var(--color-down)]/40 down"
                                : "text-muted"
                          }`}
                        >
                          {it.timing_state}
                        </span>
                      </td>
                      <td className="text-right">
                        <button
                          type="button"
                          disabled={addingSym === it.symbol}
                          onClick={(e) =>
                            void handleQuickAddWatchlist(e, it.symbol, it.name, "ETF轮动")
                          }
                          className="rounded p-1 text-faint transition-colors hover:bg-raised hover:text-accent"
                          title={`将 ${it.name} 加入自选分组「ETF轮动」`}
                          aria-label={`将 ${it.name} 加入自选`}
                        >
                          <Star className="h-3.5 w-3.5" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        </div>
      )}
    </DataState>
  );
}
