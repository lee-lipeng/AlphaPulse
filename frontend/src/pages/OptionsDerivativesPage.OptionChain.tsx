import { formatPct, trendClass } from "../lib/format";
import { fmtLots } from "./OptionsDerivativesPage.state";
import { useOptionsDerivativesPageState } from "./OptionsDerivativesPage.state";

export function renderOptionChain(state: ReturnType<typeof useOptionsDerivativesPageState>) {
  const { chainTab, chain } = state;
  if (chainTab !== "t_chain") return null;

  return (
    <div className="max-h-[400px] overflow-auto">
      <table className="dt w-full text-xs">
        <thead className="sticky top-0 z-10 bg-panel">
          <tr>
            <th className="text-right">认购IV</th>
            <th className="text-right">Delta</th>
            <th className="text-right">持仓OI</th>
            <th className="text-right">成交量</th>
            <th className="text-right">认购现价/涨跌</th>
            <th className="bg-canvas text-center font-semibold text-fg-strong">行权价</th>
            <th className="text-left">认沽现价/涨跌</th>
            <th className="text-right">成交量</th>
            <th className="text-right">持仓OI</th>
            <th className="text-right">Delta</th>
            <th className="text-right">认沽IV</th>
          </tr>
        </thead>
        <tbody>
          {(chain?.t_chain ?? []).map((r) => {
            const spotPx = chain?.spot_price ?? 0;
            const isAtm =
              spotPx > 0 && Math.abs(r.strike - spotPx) / spotPx <= 0.015;
            const isMaxPain =
              chain?.max_pain?.max_pain_price != null &&
              Math.abs(r.strike - chain.max_pain.max_pain_price) < 1e-4;
            return (
              <tr key={r.strike} className={isAtm ? "bg-accent/10" : undefined}>
                <td
                  className="num text-right text-muted"
                  title={
                    r.call?.iv_pct != null && r.call.iv_pct <= 0.2
                      ? "深度实值合约隐含波动率反推触底，无参考意义"
                      : undefined
                  }
                >
                  {r.call?.iv_pct != null && r.call.iv_pct > 0.2
                    ? `${r.call.iv_pct.toFixed(1)}%`
                    : "—"}
                </td>
                <td className="num text-right text-faint">
                  {r.call?.delta != null ? r.call.delta.toFixed(2) : "—"}
                </td>
                <td className="num text-right">{fmtLots(r.call_oi)}</td>
                <td className="num text-right text-muted">{fmtLots(r.call_vol)}</td>
                <td className="num text-right">
                  {r.call ? (
                    <>
                      <span className="font-medium text-fg-strong">
                        {r.call.price.toFixed(4)}
                      </span>
                      <span className={`ml-1 text-2xs ${trendClass(r.call.pct_chg)}`}>
                        {formatPct(r.call.pct_chg)}
                      </span>
                    </>
                  ) : (
                    "—"
                  )}
                </td>
                <td className="num bg-canvas text-center font-semibold text-fg-strong">
                  <span>{r.strike.toFixed(3)}</span>
                  {isMaxPain && (
                    <span className="ml-1 rounded-xs bg-warn/20 px-1 text-2xs text-warn">
                      痛点
                    </span>
                  )}
                </td>
                <td className="num text-left">
                  {r.put ? (
                    <>
                      <span className="font-medium text-fg-strong">
                        {r.put.price.toFixed(4)}
                      </span>
                      <span className={`ml-1 text-2xs ${trendClass(r.put.pct_chg)}`}>
                        {formatPct(r.put.pct_chg)}
                      </span>
                    </>
                  ) : (
                    "—"
                  )}
                </td>
                <td className="num text-right text-muted">{fmtLots(r.put_vol)}</td>
                <td className="num text-right">{fmtLots(r.put_oi)}</td>
                <td className="num text-right text-faint">
                  {r.put?.delta != null ? r.put.delta.toFixed(2) : "—"}
                </td>
                <td
                  className="num text-right text-muted"
                  title={
                    r.put?.iv_pct != null && r.put.iv_pct <= 0.2
                      ? "深度实值合约隐含波动率反推触底，无参考意义"
                      : undefined
                  }
                >
                  {r.put?.iv_pct != null && r.put.iv_pct > 0.2
                    ? `${r.put.iv_pct.toFixed(1)}%`
                    : "—"}
                </td>
              </tr>
            );
          })}
          {(chain?.t_chain ?? []).length === 0 && (
            <tr>
              <td colSpan={11} className="py-6 text-center text-faint">
                暂无期权 T 型报价数据
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
