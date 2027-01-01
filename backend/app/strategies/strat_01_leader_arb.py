from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from app.core.policy_models import LEADER_MAX_DIST_VWAP_PCT
from app.core.symbol import MarketBoard, normalize_symbol
from app.engines.intraday_strategy_common import (
    STRATEGY_META,
    _circ_mv_yi,
    _total_mv_yi,
)
from app.engines.universe import StockMicroMetrics
from app.providers.base import QuoteSnapshot
from app.strategies.intraday_base import (
    BaseIntradayStrategy,
    IntradayStrategyContext,
    observe_candidate,
)


class Strat01LeaderArb(BaseIntradayStrategy):
    strategy_id = "strat_01_leader_arb"
    display_name = STRATEGY_META[strategy_id]["name"]

    def __init__(self, build_signal: Callable[..., dict[str, Any]]) -> None:
        self._build_signal = build_signal

    def evaluate(self, ctx: IntradayStrategyContext) -> list[dict[str, Any]]:
        return self._signals(samples=ctx.outputs.setdefault(self.strategy_id, []), **ctx.inputs)

    def _signals(
        self,
        *,
        td_str: str,
        dt: datetime,
        locked_themes: list[dict[str, Any]],
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        concept_map: dict[str, list[str]],
        prev_lu_map: dict[str, dict[str, Any]],
        daily_ctx: dict[str, dict[str, Any]],
        samples: list[dict[str, Any]] | None = None,
        max_dist_vwap_pct: float = LEADER_MAX_DIST_VWAP_PCT,
    ) -> list[dict[str, Any]]:
        """STRAT-01：主线龙头锁死 → 换手卡位 / 20cm 弹性 / 容量中军联动套利。"""
        if not locked_themes:
            return []
        locked_map = {t["theme"]: t for t in locked_themes}
        signals: list[dict[str, Any]] = []

        for sym, q in eligible_quotes.items():
            m = micro_map.get(sym)
            if m is None or m.is_at_limit_up or m.dist_vwap_pct > LEADER_MAX_DIST_VWAP_PCT:
                continue

            # 匹配所属锁定主线
            cand_themes = list(concept_map.get(sym) or [])
            ind = ind_map.get(sym)
            if ind and ind not in cand_themes:
                cand_themes.append(ind)
            hit_theme_info = next((locked_map[t] for t in cand_themes if t in locked_map), None)
            if hit_theme_info is None:
                continue

            th_name = hit_theme_info["theme"]
            leader_label = hit_theme_info["leader_label"]
            d_info = daily_ctx.get(sym) or {}
            board = normalize_symbol(sym).board
            open_pct = ((q.open - q.prev_close) / q.prev_close * 100.0) if q.open > 0 else 0.0
            stop_px = round(min(q.low if q.low > 0 else q.price * 0.97, m.vwap * 0.982), 2)
            stop_rule = (
                f"锚定龙头 {hit_theme_info['leader_name']} 炸板立即降级失效；"
                f"硬止损 min(日内低点, VWAP×0.982) = ¥{stop_px:.2f}"
            )

            # A 类：前排换手卡位晋级
            if (
                sym in prev_lu_map
                and 2.0 <= open_pct <= 7.0
                and 4.0 <= q.pct_chg <= 8.8
                and q.price >= m.vwap
                and m.ret_3m >= 1.2
            ):
                conf = 76.0 + min(18.0, m.ret_3m * 3.0 + hit_theme_info["lu_count"] * 2.0)
                if m.dist_vwap_pct > max_dist_vwap_pct:
                    if samples is not None:
                        observe_candidate(samples, q, m, th_name, conf)
                    continue
                signals.append(
                    self._build_signal(
                        td_str=td_str,
                        dt=dt,
                        strategy_id="strat_01_leader_arb",
                        sub_tag="前排换手卡位",
                        q=q,
                        micro=m,
                        theme=th_name,
                        confidence_score=conf,
                        entry_zone=f"分时均价 ¥{m.vwap:.2f} 上方放量换手半路介入",
                        stop_loss_price=stop_px,
                        stop_rule=stop_rule,
                        linked_leader=leader_label,
                        reasons=[
                            f"主线【{th_name}】前排龙头已封死，同题材昨日涨停今日高开 {open_pct:+.1f}% 换手晋级",
                            f"站稳 VWAP (偏离 {m.dist_vwap_pct:+.2f}%)，3m 涨速 {m.ret_3m:+.2f}%",
                        ],
                    )
                )
                continue

            # B 类：20cm 双创弹性套利
            tot_mv = _total_mv_yi(q)
            rps20 = float(d_info.get("rps20") or 80.0)
            if (
                board in (MarketBoard.CHINEXT, MarketBoard.STAR)
                and (tot_mv == 0.0 or 40.0 <= tot_mv <= 600.0)
                and rps20 >= 75.0
                and 3.0 <= q.pct_chg <= 11.5
                and q.price >= m.vwap
                and -0.5 <= m.dist_vwap_pct <= 3.5
                and m.vol_burst_3m >= 1.6
            ):
                conf = 74.0 + min(22.0, m.vol_burst_3m * 4.5 + (rps20 - 75.0) * 0.4)
                if m.dist_vwap_pct > max_dist_vwap_pct:
                    if samples is not None:
                        observe_candidate(samples, q, m, th_name, conf)
                    continue
                signals.append(
                    self._build_signal(
                        td_str=td_str,
                        dt=dt,
                        strategy_id="strat_01_leader_arb",
                        sub_tag="20cm弹性套利",
                        q=q,
                        micro=m,
                        theme=th_name,
                        confidence_score=conf,
                        entry_zone=f"¥{m.vwap:.2f} ~ ¥{q.price * 1.008:.2f} 均线上顺势切入",
                        stop_loss_price=stop_px,
                        stop_rule=stop_rule,
                        linked_leader=leader_label,
                        reasons=[
                            f"主板龙头封死触发 20cm 补涨弹性，RPS20={rps20:.0f}，市值 {tot_mv:.0f} 亿",
                            f"3m 成交放量 {m.vol_burst_3m:.1f}x，偏离 VWAP {m.dist_vwap_pct:+.2f}%（非追高尖顶）",
                        ],
                    )
                )
                continue

            # C 类：百亿容量趋势中军低吸
            circ_mv = _circ_mv_yi(q)
            avg_amt_5d = float(d_info.get("avg_amt_5d") or 0.0)
            ma20 = float(d_info.get("ma20") or 0.0)
            if (
                circ_mv >= 150.0
                and (avg_amt_5d >= 15e8 or q.amount >= 8e8)
                and (ma20 <= 0 or q.price >= ma20)
                and 1.0 <= q.pct_chg <= 6.5
                and abs(m.dist_vwap_pct) <= 1.2
                and m.above_vwap_ratio >= 0.70
            ):
                conf = 75.0 + min(20.0, m.above_vwap_ratio * 15.0 + min(10.0, q.amount / 3e8))
                signals.append(
                    self._build_signal(
                        td_str=td_str,
                        dt=dt,
                        strategy_id="strat_01_leader_arb",
                        sub_tag="容量中军低吸",
                        q=q,
                        micro=m,
                        theme=th_name,
                        confidence_score=conf,
                        entry_zone=f"VWAP 附近 ¥{m.vwap * 0.996:.2f} ~ ¥{m.vwap * 1.006:.2f}",
                        stop_loss_price=stop_px,
                        stop_rule=stop_rule,
                        linked_leader=leader_label,
                        reasons=[
                            f"百亿容量趋势中军（流通 {circ_mv:.0f} 亿，成交 {q.amount / 1e8:.1f} 亿），站稳 MA20",
                            f"全天 {m.above_vwap_ratio * 100:.0f}% 时长居 VWAP 上方，当前贴近均价线 ({m.dist_vwap_pct:+.2f}%)",
                        ],
                    )
                )

        signals.sort(key=lambda x: x["confidence_score"], reverse=True)
        return signals[:20]

