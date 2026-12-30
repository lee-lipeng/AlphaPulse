import type { StrategyBacktestResponse } from "../types/marketAnalytics";
import type { StrategyBacktestSnapshot } from "../types/marketMacroIndicators";

/** A snapshot records the simulator's assumptions, not proof of profitability or real fills. */
export function portfolioArchiveLabel(bt: StrategyBacktestSnapshot): string | null {
  if (bt.kind === "t_plus_n") return null; // signal-return statistics, not a portfolio ledger
  const costs = [bt.stamp_tax_rate, bt.commission_rate, bt.min_commission_yuan, bt.slippage_bps];
  if (
    bt.kind === "portfolio" && bt.execution_price_basis === "unadjusted_with_session_reference" &&
    bt.cost_basis === "configured_constant_rates_not_historical_tax_schedule" &&
    costs.every((n) => typeof n === "number" && Number.isFinite(n) && n >= 0)
  ) return "不复权模拟成交 · 配置费率（非历史税率）";
  return "成交价或费率口径未核验，请重跑组合回测";
}

export function makePortfolioSnapshot(
  result: StrategyBacktestResponse, fallbackDays: number,
): StrategyBacktestSnapshot | null {
  if (result.status !== "ok" || !result.summary) return null;
  const s = result.summary;
  const p = result.params;
  return {
    kind: "portfolio", as_of: result.as_of, days: p?.days ?? fallbackDays,
    total_return_pct: s.total_return_pct, annualized_return_pct: s.annualized_return_pct,
    excess_return_pct: s.excess_return_pct, max_drawdown_pct: s.max_drawdown_pct,
    sharpe_ratio: s.sharpe_ratio, win_rate_pct: s.win_rate_pct,
    profit_loss_ratio: s.profit_loss_ratio, total_trades: s.total_trades,
    signal_price_basis: p?.signal_price_basis, execution_price_basis: p?.execution_price_basis,
    corporate_action_basis: p?.corporate_action_basis, cost_basis: p?.cost_basis,
    stamp_tax_rate: p?.stamp_tax_rate, commission_rate: p?.commission_rate,
    min_commission_yuan: p?.min_commission_yuan, slippage_bps: p?.slippage_bps,
  };
}
