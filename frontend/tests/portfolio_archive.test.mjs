import assert from "node:assert/strict";
import test from "node:test";
import { makePortfolioSnapshot, portfolioArchiveLabel } from "../src/lib/portfolioArchive.ts";

const summary = { total_return_pct: 1.2, win_rate_pct: 55, total_trades: 20 };
const params = {
  signal_price_basis: "adjusted", execution_price_basis: "unadjusted_with_session_reference",
  corporate_action_basis: "no_entitlement_ledger_reject_observed_discontinuities",
  cost_basis: "configured_constant_rates_not_historical_tax_schedule", stamp_tax_rate: 0.001,
  commission_rate: 0.00025, min_commission_yuan: 5, slippage_bps: 0, days: 100,
};
test("portfolio archive saves actual assumptions, including zero slippage and non-default tax", () => {
  const bt = makePortfolioSnapshot({ status: "ok", as_of: "2026-12-30", params, summary }, 180);
  for (const [k, v] of Object.entries(params)) assert.equal(bt[k], v);
  assert.equal(bt.total_return_pct, summary.total_return_pct);
  assert.match(portfolioArchiveLabel(bt), /非历史税率/);
  assert.match(portfolioArchiveLabel({ ...bt, stamp_tax_rate: undefined }), /未核验/);
});
test("unversioned or incomplete historical archives remain readable without inheriting new assumptions", () => {
  const legacy = { total_return_pct: 7, days: 180 };
  assert.match(portfolioArchiveLabel(legacy), /未核验/);
  assert.match(portfolioArchiveLabel({ ...legacy, kind: "portfolio" }), /未核验/);
  assert.equal(legacy.total_return_pct, 7);
  const mixed = JSON.parse(JSON.stringify(makePortfolioSnapshot({status: "ok", summary}, 180)));
  assert.equal("execution_price_basis" in mixed, false);
  assert.match(portfolioArchiveLabel(mixed), /未核验/);
  assert.equal(portfolioArchiveLabel({ ...legacy, kind: "t_plus_n" }), null);
  assert.equal(makePortfolioSnapshot({status: "insufficient_data", summary}, 180), null);
});
