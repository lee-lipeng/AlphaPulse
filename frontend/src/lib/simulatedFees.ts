// 仅用于前端模拟试算，保留原始精度，实际交易流水由后端按市场规则计算。
const COMMISSION_RATE = 0.00025;
const MIN_COMMISSION_YUAN = 5;
const SELL_STAMP_RATE = 0.0005;

export function estimateSimulatedFee(amount: number, side: "buy" | "sell"): number {
  if (!(amount > 0)) return 0;
  const commission = Math.max(MIN_COMMISSION_YUAN, amount * COMMISSION_RATE);
  return side === "sell" ? commission + amount * SELL_STAMP_RATE : commission;
}
