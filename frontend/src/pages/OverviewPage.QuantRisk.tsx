import { trendClass } from "../lib/format";
import type { useOverviewPageState } from "./OverviewPage.state";

export function renderQuantRisk(state: NonNullable<ReturnType<typeof useOverviewPageState>>) {
  const { portfolio } = state;
  if (!portfolio?.quant_risk) return null;

  return (
    <div className="space-y-2 border-b border-line bg-canvas/40 px-3.5 py-2.5 text-xs">
      <div className="grid grid-cols-2 gap-2 @[760px]/main:grid-cols-4">
        <div className="rounded-sm border border-line bg-panel px-2.5 py-1.5">
          <div className="text-2xs text-faint">总在险风险 (Portfolio Heat)</div>
          <div
            className={`num mt-0.5 text-sm font-semibold ${
              portfolio.quant_risk.heat_level === "red"
                ? "text-danger"
                : portfolio.quant_risk.heat_level === "yellow"
                  ? "text-warn"
                  : "text-ok"
            }`}
          >
            {portfolio.quant_risk.portfolio_heat_pct.toFixed(2)}%
            <span className="ml-1.5 text-2xs font-normal text-muted">
              (¥{Math.round(portfolio.quant_risk.total_risk_yuan).toLocaleString("zh-CN")})
            </span>
          </div>
          <div className="text-2xs text-faint">
            {portfolio.quant_risk.stop_missing_count > 0
              ? `${portfolio.quant_risk.stop_missing_count} 只未设止损(按7%计提)`
              : "全持仓已设硬止损 · 红线 6%"}
          </div>
        </div>
        <div className="rounded-sm border border-line bg-panel px-2.5 py-1.5">
          <div className="text-2xs text-faint">渐进式暴露建议</div>
          <div
            className={`mt-0.5 text-xs font-semibold ${
              portfolio.quant_risk.progressive_exposure.tone === "danger"
                ? "text-danger"
                : portfolio.quant_risk.progressive_exposure.tone === "warn"
                  ? "text-warn"
                  : portfolio.quant_risk.progressive_exposure.tone === "ok"
                    ? "text-ok"
                    : "text-accent"
            }`}
          >
            {portfolio.quant_risk.progressive_exposure.stage_label}
          </div>
          <div className="num text-2xs text-muted">
            建议上限 {portfolio.quant_risk.progressive_exposure.recommended_max_exposure_pct}% · 可扩{" "}
            +{portfolio.quant_risk.progressive_exposure.incremental_budget_pct}%
          </div>
        </div>
        <div className="rounded-sm border border-line bg-panel px-2.5 py-1.5">
          <div className="text-2xs text-faint">95% 历史单日 VaR</div>
          <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
            {portfolio.quant_risk.var_95_pct != null
              ? `-${portfolio.quant_risk.var_95_pct.toFixed(2)}%`
              : "—"}
          </div>
          <div className="num text-2xs text-faint">
            日波 {portfolio.quant_risk.daily_vol_pct != null ? `${portfolio.quant_risk.daily_vol_pct.toFixed(2)}%` : "待补日线"}
          </div>
        </div>
        <div className="rounded-sm border border-line bg-panel px-2.5 py-1.5">
          <div className="text-2xs text-faint">组合 Realized Beta</div>
          <div className="num mt-0.5 text-sm font-semibold text-accent">
            {portfolio.quant_risk.portfolio_beta != null
              ? portfolio.quant_risk.portfolio_beta.toFixed(2)
              : "—"}
          </div>
          <div className="text-2xs text-faint">
            相对沪深300（{portfolio.quant_risk.window_days}日实算）
          </div>
        </div>
      </div>

      <div className="text-2xs text-muted">
        {portfolio.quant_risk.progressive_exposure.guidance}
      </div>

      {portfolio.quant_risk.correlation_matrix.symbols.length >= 2 && (
        <div className="space-y-1">
          <div className="flex flex-wrap items-center justify-between gap-2 text-2xs">
            <span className="font-medium text-fg-strong">
              持仓近 60 日真实收益率相关性矩阵（DuckDB）
            </span>
            {portfolio.quant_risk.high_corr_pairs.length > 0 && (
              <span className="text-warn">
                高相关共振对：
                {portfolio.quant_risk.high_corr_pairs
                  .slice(0, 3)
                  .map((p) => `${p.name_a}↔${p.name_b}(${p.corr.toFixed(2)})`)
                  .join("、")}
              </span>
            )}
          </div>
          <div className="overflow-x-auto">
            <table className="num w-full border-collapse text-center text-2xs">
              <thead>
                <tr className="border-b border-line text-faint">
                  <th className="py-1 pr-2 text-left font-normal">标的</th>
                  {portfolio.quant_risk.correlation_matrix.names.map((nm, idx) => (
                    <th
                      key={`corr-h-${portfolio.quant_risk!.correlation_matrix.symbols[idx]}`}
                      className="px-1.5 py-1 font-normal"
                    >
                      {nm.slice(0, 4)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {portfolio.quant_risk.correlation_matrix.matrix.map((row, ri) => (
                  <tr
                    key={`corr-r-${portfolio.quant_risk!.correlation_matrix.symbols[ri]}`}
                    className="border-b border-line/50"
                  >
                    <td className="py-1 pr-2 text-left font-medium text-fg">
                      {portfolio.quant_risk!.correlation_matrix.names[ri].slice(0, 5)}
                    </td>
                    {row.map((val, ci) => {
                      const cellCls =
                        ri === ci
                          ? "bg-raised/60 text-faint"
                          : val != null && val >= 0.72
                            ? "bg-danger/15 font-semibold text-danger"
                            : val != null && val >= 0.45
                              ? "bg-warn/10 text-warn"
                              : val != null && val <= -0.1
                                ? "bg-ok/10 text-ok"
                                : "text-muted";
                      return (
                        <td key={`c-${ri}-${ci}`} className={`px-1.5 py-1 ${cellCls}`}>
                          {val != null ? val.toFixed(2) : "—"}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* P2：组合全球宏观因子敞口与 4 大极端情景压力测试 */}
      {portfolio.quant_risk.macro_stress_test &&
        portfolio.quant_risk.macro_stress_test.available && (
          <div className="space-y-2 rounded-xs border border-line bg-panel px-2.5 py-2">
            <div className="flex flex-wrap items-center justify-between gap-2 text-2xs">
              <span className="font-semibold text-fg-strong">
                组合全球宏观因子敞口 & 极端情景压力测试（120D 跨市场回归）
              </span>
              {portfolio.quant_risk.macro_stress_test.dominant_bet && (
                <span className="text-muted">
                  {portfolio.quant_risk.macro_stress_test.dominant_bet}
                </span>
              )}
            </div>
            {portfolio.quant_risk.macro_stress_test.stress_scenarios.length > 0 && (
              <div className="grid grid-cols-2 gap-1.5 lg:grid-cols-4">
                {portfolio.quant_risk.macro_stress_test.stress_scenarios.map((sc) => (
                  <div
                    key={sc.scenario_id}
                    className={`rounded-xs border bg-canvas px-2 py-1.5 text-2xs ${
                      sc.severity === "danger"
                        ? "border-warn/60"
                        : "border-line/80"
                    }`}
                    title={sc.description}
                  >
                    <div className="truncate text-muted">{sc.name}</div>
                    <div className={`num mt-0.5 text-xs font-semibold ${trendClass(sc.est_pnl_pct)}`}>
                      {sc.est_pnl_pct > 0 ? "+" : ""}
                      {sc.est_pnl_pct.toFixed(2)}%
                      <span className="ml-1 font-normal text-faint">
                        ({sc.est_pnl_yuan >= 0 ? "+" : ""}
                        ¥{Math.round(sc.est_pnl_yuan).toLocaleString("zh-CN")})
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}
            {portfolio.quant_risk.macro_stress_test.factor_exposures.length > 0 && (
              <div className="flex flex-wrap gap-1.5 text-2xs">
                {portfolio.quant_risk.macro_stress_test.factor_exposures.map((fx) => (
                  <span
                    key={fx.series_id}
                    className="num rounded-xs border border-line bg-canvas px-1.5 py-0.5 text-muted"
                  >
                    {fx.label} r={fx.corr >= 0 ? "+" : ""}
                    {fx.corr.toFixed(2)} ({fx.unit_label}→
                    <strong className={trendClass(fx.impact_pct_per_unit)}>
                      {fx.impact_pct_per_unit > 0 ? "+" : ""}
                      {fx.impact_pct_per_unit.toFixed(2)}%
                    </strong>
                    )
                  </span>
                ))}
              </div>
            )}
            {portfolio.quant_risk.macro_stress_test.hedge_suggestions[0] && (
              <div className="text-2xs text-accent">
                对冲建议：{portfolio.quant_risk.macro_stress_test.hedge_suggestions[0]}
              </div>
            )}
          </div>
        )}
    </div>
  );
}
