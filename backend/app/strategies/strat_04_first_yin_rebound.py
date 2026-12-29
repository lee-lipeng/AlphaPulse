from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from app.engines.intraday_strategy_common import STRATEGY_META
from app.engines.universe import StockMicroMetrics
from app.providers.base import QuoteSnapshot
from app.strategies.intraday_base import (
    BaseIntradayStrategy,
    IntradayStrategyContext,
    observe_candidate,
)


class Strat04FirstYinRebound(BaseIntradayStrategy):
    strategy_id = "strat_04_first_yin_rebound"
    display_name = STRATEGY_META[strategy_id]["name"]

    def __init__(self, build_signal: Callable[..., dict[str, Any]]) -> None:
        self._build_signal = build_signal

    def evaluate(self, ctx: IntradayStrategyContext) -> list[dict[str, Any]]:
        return self._signals(samples=ctx.outputs.setdefault(self.strategy_id, []), **ctx.inputs)

    def _signals(
        self,
        *,
        samples: list[dict[str, Any]],
        td_str: str,
        dt: datetime,
        recent_6d_high: dict[str, int],
        prev_lu_map: dict[str, dict[str, Any]],
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        daily_ctx: dict[str, dict[str, Any]],
        max_dist_vwap_pct: float = 3.8,
    ) -> list[dict[str, Any]]:
        """STRAT-04：辨识度人气股「涨停首阴反包 / 断板次日分时点火」（严格校验昨日真阴线/高开低走）。"""
        signals: list[dict[str, Any]] = []
        for sym, hist_boards in recent_6d_high.items():
            if sym in prev_lu_map:
                continue  # 昨日仍涨停不算断板首阴
            q = eligible_quotes.get(sym)
            m = micro_map.get(sym)
            d = daily_ctx.get(sym)
            if q is None or m is None or d is None or m.is_at_limit_up:
                continue

            # 昨日健康真首阴洗盘校验：要求收阴（y_close < y_open）或收绿（y_pct_chg < 0），剔除收涨阳线伪首阴
            is_true_yin = (d["y_close"] < d["y_open"]) or (d["y_pct_chg"] < 0.0)
            if not is_true_yin or not (-8.5 <= d["y_pct_chg"] <= 2.5) or d["y_close"] < d["ma10"]:
                continue
            if d["y_turnover"] > 0 and not (6.0 <= d["y_turnover"] <= 45.0):
                continue

            # 今日放量点火并同步站稳 VWAP 与昨日阴线实体半分位
            if m.ret_3m < 2.2 or m.vol_burst_3m < 2.2:
                continue
            if q.price < m.vwap or q.price < d["y_mid"]:
                continue

            stop_px = round(min(m.vwap, d["ma10"]), 2)
            if q.price > 0 and stop_px >= q.price:
                stop_px = round(q.price * 0.985, 2)
            conf = 76.0 + min(22.0, m.ret_3m * 3.0 + m.vol_burst_3m * 3.5 + hist_boards * 2.0)
            if m.dist_vwap_pct > max_dist_vwap_pct:
                observe_candidate(samples, q, m, ind_map.get(q.symbol, ""), conf)
                continue
            signals.append(
                self._build_signal(
                    td_str=td_str,
                    dt=dt,
                    strategy_id="strat_04_first_yin_rebound",
                    sub_tag="首阴反包点火",
                    q=q,
                    micro=m,
                    theme=ind_map.get(sym) or "人气主线",
                    confidence_score=conf,
                    entry_zone=f"放量突破昨阴半分位 ¥{d['y_mid']:.2f} 与 VWAP ¥{m.vwap:.2f}",
                    stop_loss_price=stop_px,
                    stop_rule=f"止损锚定 min(分时 VWAP, MA10) = ¥{stop_px:.2f}，博弈反包涨停及次日溢价",
                    reasons=[
                        f"近6日高辨识度人气股（曾录得 {hist_boards} 板/20cm），昨日首阴 {d['y_pct_chg']:+.2f}% 守住 MA10",
                        f"盘中 3m 放量点火 {m.ret_3m:+.2f}%（{m.vol_burst_3m:.1f}x），同步站稳 VWAP 与昨阴半分位 ¥{d['y_mid']:.2f}",
                    ],
                )
            )
        signals.sort(key=lambda x: x["confidence_score"], reverse=True)
        return signals[:15]

