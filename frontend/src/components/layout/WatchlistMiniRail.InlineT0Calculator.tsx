import { estimateSimulatedFee } from "../../lib/simulatedFees";
import { useEffect, useState } from "react";
import { formatPrice, trendClass } from "../../lib/format";

/** 持仓行内「日内做 T 摊薄成本试算」微面板（含 A 股双边佣金 0.025% 与卖出印花税 0.05%） */
export function InlineT0Calculator({
  shares,
  availableShares,
  avgCost,
  livePrice,
  digits,
}: {
  shares: number;
  availableShares?: number | null;
  avgCost: number;
  livePrice: number;
  digits: number;
}) {
  const [mode, setMode] = useState<"forward" | "reverse">("forward");
  const maxSellable = availableShares != null ? availableShares : shares;
  const defaultQty = Math.max(100, Math.floor(Math.min(shares, Math.max(100, maxSellable)) / 100) * 100);
  const [qtyStr, setQtyStr] = useState(String(defaultQty));
  const [buyStr, setBuyStr] = useState(() =>
    livePrice > 0 ? (livePrice * 0.985).toFixed(digits) : ""
  );
  const [sellStr, setSellStr] = useState(() =>
    livePrice > 0 ? (livePrice * 1.015).toFixed(digits) : ""
  );
  const [userEditedPrices, setUserEditedPrices] = useState(false);

  useEffect(() => {
    if (userEditedPrices || livePrice <= 0) return;
    setBuyStr((livePrice * (mode === "forward" ? 0.985 : 0.98)).toFixed(digits));
    setSellStr((livePrice * (mode === "forward" ? 1.015 : 1.01)).toFixed(digits));
  }, [livePrice, mode, digits, userEditedPrices]);

  const qty = Math.max(0, Math.floor(Number(qtyStr) || 0));
  const buyPx = Number(buyStr) || 0;
  const sellPx = Number(sellStr) || 0;
  const invalidLot = qty > 0 && qty % 100 !== 0;
  const valid = qty >= 100 && buyPx > 0 && sellPx > 0 && shares > 0;
  const exceedsT1 = mode === "reverse" && qty > maxSellable;

  const buyAmt = qty * buyPx;
  const sellAmt = qty * sellPx;
  const buyFee = estimateSimulatedFee(buyAmt, "buy");
  const sellFee = estimateSimulatedFee(sellAmt, "sell");
  const netProfit = valid ? sellAmt - buyAmt - buyFee - sellFee : 0;
  const newCost = valid ? (avgCost * shares - netProfit) / shares : avgCost;
  const costDeltaPct = avgCost > 0 ? ((newCost - avgCost) / avgCost) * 100 : 0;

  return (
    <div
      className="mt-1.5 space-y-1.5 rounded-xs border border-accent/40 bg-canvas p-2 text-2xs"
      onClick={(e) => e.stopPropagation()}
    >
      <div className="flex items-center justify-between gap-1">
        <span className="font-semibold text-accent">日内做 T 摊薄试算</span>
        <div className="inline-flex gap-1">
          {(
            [
              { k: "forward", label: "正T" },
              { k: "reverse", label: "倒T" },
            ] as const
          ).map((o) => (
            <button
              key={o.k}
              type="button"
              onClick={() => setMode(o.k)}
              className={`rounded-xs border px-1.5 py-0.2 ${
                mode === o.k
                  ? "border-accent bg-accent-deep/60 text-accent-strong"
                  : "border-line text-faint hover:text-fg"
              }`}
            >
              {o.label}
            </button>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-3 gap-1">
        <label className="space-y-0.5">
          <span className="block text-2xs text-faint">做T股数</span>
          <input
            type="number"
            step={100}
            min={100}
            value={qtyStr}
            onChange={(e) => setQtyStr(e.target.value)}
            className="num w-full rounded-xs border border-line-strong bg-panel px-1.5 py-0.5 text-fg-strong outline-none focus:border-accent"
          />
        </label>
        <label className="space-y-0.5">
          <span className="block text-2xs text-faint">买入价</span>
          <input
            type="number"
            step={digits === 3 ? 0.001 : 0.01}
            value={buyStr}
            onChange={(e) => {
              setUserEditedPrices(true);
              setBuyStr(e.target.value);
            }}
            className="num w-full rounded-xs border border-line-strong bg-panel px-1.5 py-0.5 text-fg-strong outline-none focus:border-accent"
          />
        </label>
        <label className="space-y-0.5">
          <span className="block text-2xs text-faint">卖出价</span>
          <input
            type="number"
            step={digits === 3 ? 0.001 : 0.01}
            value={sellStr}
            onChange={(e) => {
              setUserEditedPrices(true);
              setSellStr(e.target.value);
            }}
            className="num w-full rounded-xs border border-line-strong bg-panel px-1.5 py-0.5 text-fg-strong outline-none focus:border-accent"
          />
        </label>
      </div>

      {invalidLot && (
        <div className="text-2xs text-warn">
          ⚠ A 股做 T 建议按 100 股（1 手）整数倍委托
        </div>
      )}
      {exceedsT1 && (
        <div className="text-2xs text-danger">
          ⚠ 倒 T 股数超出 T+1 可卖股数（可卖 {maxSellable} 股）
        </div>
      )}

      {valid && (
        <div className="num flex items-center justify-between border-t border-line pt-1">
          <span className="text-muted">
            净锁利{" "}
            <strong className={trendClass(netProfit)}>
              {netProfit >= 0 ? "+" : ""}¥{netProfit.toFixed(0)}
            </strong>
          </span>
          <span className="text-muted">
            新成本{" "}
            <strong className="text-fg-strong">{formatPrice(newCost, digits)}</strong>{" "}
            <span className={costDeltaPct <= 0 ? "text-ok" : "text-danger"}>
              ({costDeltaPct > 0 ? "+" : ""}
              {costDeltaPct.toFixed(2)}%)
            </span>
          </span>
        </div>
      )}
    </div>
  );
}
