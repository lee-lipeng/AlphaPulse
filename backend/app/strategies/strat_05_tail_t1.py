from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time
from typing import Any

from app.core.symbol import MarketBoard, normalize_symbol
from app.engines.intraday_strategy_common import (
    STRATEGY_META,
    _circ_mv_yi,
)
from app.engines.universe import StockMicroMetrics
from app.providers.base import QuoteSnapshot
from app.strategies.intraday_base import (
    BaseIntradayStrategy,
    IntradayStrategyContext,
    observe_candidate,
)


class Strat05TailT1(BaseIntradayStrategy):
    strategy_id = "strat_05_tail_t1"
    display_name = STRATEGY_META[strategy_id]["name"]

    def __init__(self, build_signal: Callable[..., dict[str, Any]]) -> None:
        self._build_signal = build_signal

    def evaluate(self, ctx: IntradayStrategyContext) -> list[dict[str, Any]]:
        signals, ctx.outputs["window_active"] = self._signals(samples=ctx.outputs.setdefault(self.strategy_id, []), **ctx.inputs)
        return signals

    def _signals(
        self,
        *,
        samples: list[dict[str, Any]],
        td_str: str,
        dt: datetime,
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        daily_ctx: dict[str, dict[str, Any]],
        im_shift: float,
        max_dist_vwap_pct: float = 3.8,
        tail_min_above_vwap_ratio: float = 0.80,
        tail_max_ret_5m: float = 2.5,
    ) -> tuple[list[dict[str, Any]], bool]:
        """STRAT-05：尾盘 14:25–14:55「T+1 先手博弈」策略（接线 PolicyRegistry 参数并适配北交 30cm）。"""
        in_window = time(14, 25) <= dt.time() <= time(14, 55)
        if not in_window or im_shift <= -4.0:
            return [], in_window

        signals: list[dict[str, Any]] = []
        for sym, q in eligible_quotes.items():
            m = micro_map.get(sym)
            d = daily_ctx.get(sym)
            if m is None or d is None or m.is_at_limit_up:
                continue
            # 1. 全天真承接防偷袭（严防 14:45 直线拉升庄股）
            # 2. 温和蓄势不透支（适配主板/20cm/北交30cm）
            board = normalize_symbol(sym).board
            if board == MarketBoard.BSE:
                if not (3.0 <= q.pct_chg <= 12.0):
                    continue
            elif board in (MarketBoard.CHINEXT, MarketBoard.STAR):
                if not (2.5 <= q.pct_chg <= 8.0):
                    continue
            else:
                if not (2.0 <= q.pct_chg <= 5.8):
                    continue
            turn = float(q.turnover_rate or 0.0)
            vr = float(q.volume_ratio or 1.5)
            cmv = _circ_mv_yi(q)
            if turn > 0 and not (3.8 <= turn <= 16.0):
                continue
            if not (1.15 <= vr <= 2.80):
                continue
            if cmv > 0 and not (35.0 <= cmv <= 800.0):
                continue
            # 3. 日线多头突破临界点
            if not (q.price >= d["ma5"] and q.price >= d["ma20"]):
                continue
            hi15 = float(d["high_15d_close"])
            dist_hi15 = ((q.price - hi15) / hi15 * 100.0) if hi15 > 0 else 0.0
            if not (-2.0 <= dist_hi15 <= 3.0):
                continue

            stop_px = round(min(m.vwap * 0.985, d["ma5"]), 2)
            if q.price > 0 and stop_px >= q.price:
                stop_px = round(q.price * 0.985, 2)
            conf = 76.0 + min(22.0, m.above_vwap_ratio * 14.0 + (2.5 - max(0.0, m.ret_5m)) * 3.0)
            if m.dist_vwap_pct > max_dist_vwap_pct or m.above_vwap_ratio < tail_min_above_vwap_ratio or m.ret_5m > tail_max_ret_5m:
                observe_candidate(samples, q, m, ind_map.get(q.symbol, ""), conf)
                continue
            signals.append(
                self._build_signal(
                    td_str=td_str,
                    dt=dt,
                    strategy_id="strat_05_tail_t1",
                    sub_tag="尾盘T+1先手",
                    q=q,
                    micro=m,
                    theme=ind_map.get(sym) or "尾盘蓄势",
                    confidence_score=conf,
                    entry_zone=f"14:35–14:50 均价线上 ¥{m.vwap:.2f} ~ ¥{q.price:.2f} 分批埋伏",
                    stop_loss_price=stop_px,
                    stop_rule=f"次日早盘低开破 ¥{stop_px:.2f} 纪律止损；冲高 +3%~+5% 止盈兑现",
                    reasons=[
                        f"全天 {m.above_vwap_ratio * 100:.0f}% 时长稳居 VWAP 上方，5m 涨速 {m.ret_5m:+.2f}%（排除尾盘偷袭庄股）",
                        f"站稳 MA5/MA20 且距近15日高点 {dist_hi15:+.1f}% 蓄势突破区，换手 {turn:.1f}% / 量比 {vr:.2f}x",
                    ],
                )
            )
        signals.sort(key=lambda x: x["confidence_score"], reverse=True)
        return signals[:15], True

