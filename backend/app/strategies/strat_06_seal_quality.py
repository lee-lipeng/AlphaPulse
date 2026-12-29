from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from app.core.symbol import calc_limit_prices
from app.engines.intraday_strategy_common import (
    STRATEGY_META,
)
from app.engines.universe import StockMicroMetrics
from app.providers.base import QuoteSnapshot
from app.strategies.intraday_base import BaseIntradayStrategy, IntradayStrategyContext


class Strat06SealQuality(BaseIntradayStrategy):
    strategy_id = "strat_06_seal_quality"
    display_name = STRATEGY_META[strategy_id]["name"]

    def __init__(self, build_signal: Callable[..., dict[str, Any]], pin_triggered_at: Callable[..., Any]) -> None:
        self._build_signal = build_signal
        self._pin_triggered_at = pin_triggered_at

    def evaluate(self, ctx: IntradayStrategyContext) -> list[dict[str, Any]]:
        signals, ctx.outputs["seal_decay_alerts"] = self._signals(**ctx.inputs)
        return signals

    def _signals(
        self,
        *,
        td_str: str,
        dt: datetime,
        limit_up_pool: list[dict[str, Any]],
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        reg_by_sym: dict[str, dict[str, Any]],
        held_syms: set[str],
        watched_syms: set[str],
        seal_decay_alert_pct: float = -45.0,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """STRAT-06：打板/排板「封单质量评估」与已涨停「防炸撤单雷达」。"""
        theme_lu_counts: dict[str, int] = {}
        lu_meta_map: dict[str, dict[str, Any]] = {}
        for item in limit_up_pool:
            th = str(item.get("theme") or ind_map.get(item["symbol"]) or "")
            if th:
                theme_lu_counts[th] = theme_lu_counts.get(th, 0) + 1
            lu_meta_map[item["symbol"]] = item

        quality_signals: list[dict[str, Any]] = []
        decay_alerts: list[dict[str, Any]] = []

        for sym, q in eligible_quotes.items():
            m = micro_map.get(sym)
            if m is None:
                continue
            up_lim, _ = calc_limit_prices(q.prev_close, sym, q.name)
            if up_lim <= 0:
                continue
            dist_to_lu_pct = (up_lim - q.price) / up_lim * 100.0
            th = str((lu_meta_map.get(sym) or {}).get("theme") or ind_map.get(sym) or "打板热点")
            lu_meta = lu_meta_map.get(sym) or {}
            reg = reg_by_sym.get(sym) or {}
            dev10 = float(reg.get("dev_10d_pct") or 0.0)
            high_reg_risk = dev10 >= 82.0

            # 统一对齐有效封单额、封成比与封流比，杜绝封单额取自涨停池而封流比仍沿用微结构旧值导致的量级割裂
            seal_amt = max(m.seal_amount, float(lu_meta.get("seal_amount") or 0.0))
            eff_seal_to_amt = m.seal_to_amount_pct
            if seal_amt > 0 and q.amount > 0:
                eff_seal_to_amt = max(eff_seal_to_amt, round(seal_amt / q.amount * 100.0, 2))
            eff_seal_to_circ = m.seal_to_circ_pct
            lu_circ_pct = float(lu_meta.get("seal_to_circ_pct") or 0.0)
            if lu_circ_pct > eff_seal_to_circ:
                eff_seal_to_circ = round(lu_circ_pct, 2)
            raw_cmv = float(q.circ_mv or lu_meta.get("circ_mv") or 0.0)
            cmv_yuan = raw_cmv * 1e8 if 0 < raw_cmv < 1e7 else raw_cmv
            if seal_amt > 0 and cmv_yuan > 0:
                eff_seal_to_circ = max(eff_seal_to_circ, round(seal_amt / cmv_yuan * 100.0, 2))

            # 子模块 B：已封死涨停标的防炸撤单雷达（仅具备真实五档盘口时启用封单骤降预警）
            if m.is_at_limit_up and getattr(m, "has_orderbook", True):
                thin_seal = (0 < seal_amt < 18_000_000.0) or (0 < eff_seal_to_circ < 0.4)
                rapid_decay = m.seal_delta_1m_pct <= seal_decay_alert_pct
                if thin_seal or rapid_decay:
                    severity = "critical" if rapid_decay else "warning"
                    alert_msg = (
                        f"封单急剧衰减 {m.seal_delta_1m_pct:+.1f}% · 防炸板撤单"
                        if rapid_decay
                        else f"封单偏薄（{seal_amt / 1e4:.0f}万 / 封流比 {eff_seal_to_circ:.2f}%）· 警惕开板"
                    )
                    decay_alerts.append(
                        {
                            "symbol": sym,
                            "name": q.name,
                            "theme": th,
                            "price": q.price,
                            "seal_amount": round(seal_amt, 2),
                            "seal_to_amount_pct": eff_seal_to_amt,
                            "seal_to_circ_pct": eff_seal_to_circ,
                            "seal_delta_1m_pct": m.seal_delta_1m_pct,
                            "severity": severity,
                            "alert_label": alert_msg,
                            "is_held": sym in held_syms,
                            "is_watched": sym in watched_syms,
                            "triggered_at": self._pin_triggered_at(td_str, "strat_06_decay", sym, dt),
                        }
                    )

            # 子模块 A：冲板攻板（距涨停 <= 1.8% 且 1m 放量上攻）或首板/连板回封优选打分
            is_attacking = (not m.is_at_limit_up) and (0.0 < dist_to_lu_pct <= 1.8) and m.ret_1m > 0.0
            is_quality_sealed = m.is_at_limit_up and int(lu_meta.get("broken_count") or m.broken_count) <= 1
            if not (is_attacking or is_quality_sealed):
                continue

            raw_lu_fst = str(lu_meta.get("first_seal_time") or "").strip()
            raw_m_fst = str(m.first_seal_time or "").strip()
            valid_m_fst = raw_m_fst if ("09:25:00" <= raw_m_fst <= "15:05:00") else ""
            fst = raw_lu_fst or valid_m_fst or "盘中封板"
            if fst == "盘中封板":
                s_time = 62.0
            else:
                s_time = 100.0 if fst <= "09:40:00" else (82.0 if fst <= "10:15:00" else (62.0 if fst <= "13:30:00" else 42.0))
            s_amt = min(100.0, (eff_seal_to_amt / 25.0) * 100.0) if m.is_at_limit_up else min(85.0, m.vol_burst_3m * 30.0)
            s_circ = min(100.0, (eff_seal_to_circ / 2.0) * 100.0) if m.is_at_limit_up else 65.0
            s_theme = min(100.0, theme_lu_counts.get(th, 1) * 25.0)
            s_reg = 100.0 if dev10 < 60.0 else (60.0 if dev10 < 82.0 else 10.0)
            score = s_time * 0.25 + s_amt * 0.25 + s_circ * 0.20 + s_theme * 0.20 + s_reg * 0.10
            if high_reg_risk:
                score = max(15.0, score - 35.0)

            sub_tag = "高危监管压制·慎接力" if high_reg_risk else ("放量冲板" if is_attacking else "高质量封板/回封")
            stop_px = round(m.vwap * 0.985, 2)
            reasons = [
                f"封单质量评分 {score:.1f}（封成比 {eff_seal_to_amt:.1f}% · 封流比 {eff_seal_to_circ:.2f}% · 题材共振 {theme_lu_counts.get(th, 1)} 家）",
                f"首封 {fst}，距涨停 {dist_to_lu_pct:.2f}% / 1m 封单变化 {m.seal_delta_1m_pct:+.1f}%",
            ]
            if high_reg_risk:
                reasons.insert(0, f"严重异常波动红线预警：10日偏离已达 {dev10:.1f}%（≥82%），严控接力风险")

            quality_signals.append(
                self._build_signal(
                    td_str=td_str,
                    dt=dt,
                    strategy_id="strat_06_seal_quality",
                    sub_tag=sub_tag,
                    q=q,
                    micro=m,
                    theme=th,
                    confidence_score=score,
                    entry_zone=f"涨停价 ¥{up_lim:.2f} 排板/扫板确认（封成比 ≥25% 优）",
                    stop_loss_price=stop_px,
                    stop_rule="若 1 分钟买一封单衰减 ≥45% 立即撤单防炸板；次日低开破 VWAP 止损",
                    risk_level="yellow" if high_reg_risk else "green",
                    reasons=reasons,
                )
            )

        decay_alerts.sort(
            key=lambda x: (x["is_held"] or x["is_watched"], x["severity"] == "critical", -x["seal_delta_1m_pct"]),
            reverse=True,
        )
        quality_signals.sort(key=lambda x: x["confidence_score"], reverse=True)
        return quality_signals[:20], decay_alerts

