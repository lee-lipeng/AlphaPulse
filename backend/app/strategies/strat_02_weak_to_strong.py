from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time
from typing import Any

from app.core.symbol import MarketBoard, normalize_symbol
from app.engines.intraday_strategy_common import (
    STRATEGY_META,
)
from app.engines.universe import StockMicroMetrics
from app.providers.base import QuoteSnapshot
from app.strategies.intraday_base import (
    BaseIntradayStrategy,
    IntradayStrategyContext,
    observe_candidate,
)


class Strat02WeakToStrong(BaseIntradayStrategy):
    strategy_id = "strat_02_weak_to_strong"
    display_name = STRATEGY_META[strategy_id]["name"]

    def __init__(self, build_signal: Callable[..., dict[str, Any]]) -> None:
        self._build_signal = build_signal

    async def evaluate(self, ctx: IntradayStrategyContext) -> list[dict[str, Any]]:
        return await self._signals(samples=ctx.outputs.setdefault(self.strategy_id, []), **ctx.inputs)

    async def _signals(
        self,
        *,
        samples: list[dict[str, Any]],
        td_str: str,
        dt: datetime,
        auction_data: dict[str, Any],
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        reg_by_sym: dict[str, dict[str, Any]],
        max_dist_vwap_pct: float = 3.8,
        w2s_min_open_pct: float = 1.5,
        w2s_max_open_pct: float = 6.8,
        w2s_min_auction_ratio_pct: float = 6.0,
    ) -> list[dict[str, Any]]:
        """STRAT-02：早盘 09:25–09:50「真·竞价弱转强」开盘承接确认策略（接线 PolicyRegistry 参数并适配 20cm/30cm）。"""
        w2s_rows = (auction_data.get("tabs") or {}).get("weak_to_strong") or []
        if not w2s_rows:
            return []

        is_prep_window = time(9, 25) <= dt.time() < time(9, 30)
        signals: list[dict[str, Any]] = []

        auction_features = {}
        for row in w2s_rows[:15]:
            sym = row["symbol"]
            q = eligible_quotes.get(sym)
            m = micro_map.get(sym)
            if q is None or m is None or m.is_at_limit_up:
                continue
            open_pct = float(row.get("open_pct_0925") or 0.0)
            auc_ratio = row.get("auction_ratio_prev")
            auc_amt = row.get("auction_amount")
            slope = float(row.get("phase2_slope") or 0.0)
            reg_info = reg_by_sym.get(sym) or {}
            dev10 = float(reg_info.get("dev_10d_pct") or 0.0)

            board_s = normalize_symbol(sym).board
            scale_b = 1.8 if board_s in (MarketBoard.CHINEXT, MarketBoard.STAR) else (2.4 if board_s == MarketBoard.BSE else 1.0)
            if auc_ratio is None:
                continue
            if auc_amt is not None and float(auc_amt) < 15_000_000.0:
                continue
            if slope < -0.8 or dev10 >= 85.0:
                continue

            if is_prep_window:
                sub_tag = "竞价预备待确认"
                conf = 72.0 + min(18.0, float(auc_ratio) * 1.2)
                stop_px = round(q.open * 0.982, 2)
                reasons = [
                    f"昨日真分歧标的，今日 09:25 竞价高开 {open_pct:+.2f}%、占昨成交 {float(auc_ratio):.1f}%",
                    "处于 09:25–09:30 预备态，等待 09:31 后开盘承接不破低且站稳 VWAP 确认",
                ]
            else:
                # 09:31 之后必须经开盘真实承接确认（拒绝瀑布杀）
                floor_px = max(q.prev_close * 0.995, q.open * 0.982)
                if q.low > 0 and q.low < floor_px:
                    continue
                if q.price < q.open or q.price < m.vwap:
                    continue
                sub_tag = "开盘承接已确认"
                conf = 80.0 + min(18.0, float(auc_ratio) * 1.0 + max(0.0, m.ret_3m) * 2.0)
                stop_px = round(q.low if q.low > 0 else floor_px, 2)
                if q.price > 0 and stop_px >= q.price:
                    stop_px = round(q.price * 0.985, 2)
                reasons = [
                    f"昨日分歧 + 今日 09:25 竞价爆量（占昨量 {float(auc_ratio):.1f}%，开盘 {open_pct:+.2f}%）",
                    f"开盘承接确认：最低价 {q.low:.2f} 守住强支撑且现价站稳开盘价与 VWAP (¥{m.vwap:.2f})",
                ]

            if m.dist_vwap_pct > max_dist_vwap_pct or not (w2s_min_open_pct <= open_pct <= w2s_max_open_pct * scale_b) or float(auc_ratio) < w2s_min_auction_ratio_pct:
                observe_candidate(samples, q, m, ind_map.get(q.symbol, ""), conf, open_pct=open_pct, auction_ratio=float(auc_ratio), board_scale=scale_b)
                continue
            auction_features[q.symbol] = dict(open_pct=open_pct, auction_ratio=float(auc_ratio), board_scale=scale_b)
            signals.append(
                self._build_signal(
                    td_str=td_str,
                    dt=dt,
                    strategy_id="strat_02_weak_to_strong",
                    sub_tag=sub_tag,
                    q=q,
                    micro=m,
                    theme=str(row.get("theme") or ind_map.get(sym) or "竞价热点"),
                    confidence_score=conf,
                    entry_zone=f"站稳开盘价 ¥{q.open:.2f} 与 VWAP ¥{m.vwap:.2f} 上方介入",
                    stop_loss_price=stop_px,
                    stop_rule=f"硬止损严格锚定今日开盘最低价 ¥{stop_px:.2f}，次日低开破位无条件止损",
                    reasons=reasons,
                )
            )
        signals.sort(key=lambda x: x["confidence_score"], reverse=True)
        for signal in signals:
            signal.update(auction_features[signal["symbol"]])
        return signals[:15]

