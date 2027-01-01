"""根据已收盘的指数、市场宽度、量能和情绪判定市场周期。

启动和复盘时同步生效周期，V1 只读查询仅返回诊断。盘中临时修正由 MarketPulseService 独立计算。
"""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any

from app.core.calendar import CN_TZ, latest_closed_trading_day, trading_calendar
from app.core.policy_registry import (
    REGIME_LABELS,
    MarketCycleRegimePolicy,
    PolicyRegistry,
    RegimeCode,
)
from app.engines.sentiment_reconciler import is_verified_sentiment_row
from app.operations.scope import observing
from app.storage.lake import MarketDataLake

from .market_pulse import CORE_REGIME_INDICES, MarketPulseService


def _score_single_index_closes(closes: list[float]) -> dict[str, Any]:
    """基于收盘价序列计算单指数多周期顺势结构得分 (0~100)。"""
    if len(closes) < 60:
        raise ValueError("指数趋势至少需要 60 根有效日线")
    c = closes[-1]
    ma5 = sum(closes[-5:]) / 5.0
    ma10 = sum(closes[-10:]) / 10.0
    ma20 = sum(closes[-20:]) / 20
    ma60 = sum(closes[-60:]) / 60
    prev_ma20 = sum(closes[-25:-5]) / 20
    slope20 = ((ma20 / prev_ma20) - 1.0) * 100.0 if prev_ma20 > 0 else 0.0
    base20 = closes[-21]
    ret20 = ((c / base20) - 1.0) * 100.0 if base20 > 0 else 0.0

    pts = 20.0
    for a, b, weight in ((c, ma5, 12), (ma5, ma10, 12), (c, ma20, 20), (ma20, ma60, 16)):
        pts += weight / 2 if math.isclose(a, b) else weight if a > b else 0
    pts += max(-15.0, min(15.0, slope20 * 6.0))
    pts += max(-8.0, min(10.0, ret20 * 0.8))
    return {
        "score": round(max(0.0, min(100.0, pts)), 1),
        "above_ma20": c > ma20,
        "ma20_slope_pct": round(slope20, 2),
        "ret_20d": round(ret20, 2),
    }


def classify_market_cycle_regime(
    *,
    index_trend_score: float,
    breadth_ma20_pct: float | None,
    breadth_ma60_pct: float | None,
    sentiment_score: float | None,
    broken_board_rate: float | None,
    volume_ratio_ma5: float | None,
    max_continuous_board: int | None = 0,
    policy: MarketCycleRegimePolicy | None = None,
    prev_regime: str | None = None,
) -> dict[str, Any]:
    """纯函数：根据多维指数、宽度、量能与情绪客观指标判定四大顺指数周期状态（含迟滞带防边界抖动）。"""
    pol = policy or MarketCycleRegimePolicy()
    boards = max_continuous_board or 0
    idx_s = float(index_trend_score)
    b20, b60 = breadth_ma20_pct, breadth_ma60_pct
    sent, br, vr = sentiment_score, broken_board_rate, volume_ratio_ma5
    band = pol.hysteresis_points
    bear_idx = pol.bear_index_score_max + (band if prev_regime == "BEAR_DEFENSIVE" else 0.0)
    hot_sent = pol.hot_sentiment_min - (band if prev_regime == "HOT_SPECULATION" else 0.0)
    bull_idx = pol.bull_index_score_min - (band if prev_regime == "TREND_BULL" else 0.0)

    reasons: list[str] = []
    regime: RegimeCode
    if idx_s <= bear_idx:
        reasons.append(f"指数趋势 {idx_s:.1f} 分不高于防守线 {bear_idx:.1f} 分")
    if b20 is not None and b20 <= pol.bear_breadth_ma20_max:
        reasons.append(f"MA20 宽度 {b20:.1f}% 不高于防守线 {pol.bear_breadth_ma20_max:g}%")
    if sent is not None and br is not None and sent <= pol.bear_sentiment_max and br >= pol.bear_broken_rate_min:
        reasons.append(f"短线情绪仅 {sent:.1f} 分，炸板率升至 {br:.1f}%")
    if reasons:
        regime = "BEAR_DEFENSIVE"
        conf = min(0.95, 0.62 + max(0.0, bear_idx - idx_s) * 0.015
                   + (0.12 if b20 is not None and b20 <= pol.bear_breadth_ma20_max else 0.0))
    elif (
        sent is not None and sent >= hot_sent
        and br is not None and br <= pol.hot_broken_rate_max
        and idx_s >= pol.hot_index_score_min
        and (boards >= pol.hot_min_boards or (vr is not None and vr >= pol.hot_volume_ratio_min))
    ):
        regime = "HOT_SPECULATION"
        conf = min(0.94, 0.65 + (sent - hot_sent) * 0.012
                   + (0.08 if boards > pol.hot_min_boards else 0.0))
        reasons.append(f"短线情绪 {sent:.1f} 分，炸板率 {br:.1f}%，指数趋势 {idx_s:.1f} 分")
        if boards >= pol.hot_min_boards:
            reasons.append(f"最高 {max_continuous_board} 连板达到高度门槛")
        elif vr is not None:
            reasons.append(f"量能比 {vr:.2f} 倍达到放量门槛")
    elif (
        idx_s >= bull_idx and b60 is not None and b60 >= pol.trend_breadth_ma60_min
        and vr is not None and vr >= pol.fan_volume_ratio_max * 0.96
    ):
        regime = "TREND_BULL"
        conf = min(0.94, 0.66 + (idx_s - bull_idx) * 0.012 + (b60 - pol.trend_breadth_ma60_min) * 0.005)
        reasons.append(f"指数趋势 {idx_s:.1f} 分，MA60 宽度 {b60:.1f}%，量能比 {vr:.2f} 倍")
    else:
        regime = "ROTATION_FAN"
        conf = 0.68 + (0.12 if vr is not None and vr <= pol.fan_volume_ratio_max else 0.0)
        conf += 0.08 if br is not None and br >= 30.0 else 0.0
        reasons.append(f"指数趋势 {idx_s:.1f} 分，现有数据未触发防守或主升条件")

    # 缺失值不参与比较，也不将默认中性值展示为实测数据。
    metrics = {
        "breadth_ma20_pct": b20, "breadth_ma60_pct": b60, "sentiment_score": sent,
        "broken_board_rate": br, "volume_ratio_ma5": vr,
    }
    missing = sum(v is None for v in metrics.values())
    if missing:
        reasons.append(f"缺少 {missing} 项同日辅助指标，已降低置信度")
    return {
        "regime": regime,
        "regime_label": REGIME_LABELS[regime],
        "confidence": round(conf * (1 - 0.10 * missing), 3),
        "index_trend_score": round(idx_s, 1),
        **metrics,
        "max_continuous_board": max_continuous_board,
        "reasons": reasons,
        "summary": "；".join(reasons),
    }


class MarketCycleRegimeDetector:
    """收盘日线决定长期策略槽，盘中报价只供本次决策修正。"""

    def __init__(
        self, lake: MarketDataLake, policy_registry: PolicyRegistry,
        market_pulse: MarketPulseService | None = None,
    ) -> None:
        self._lake = lake
        self._policy = policy_registry
        self._pulse = market_pulse

    def _load_metrics(self, target: date) -> dict[str, Any]:
        # 统一交易日窗口，避免混用盘中日线、停更指数和昨日情绪。
        days = [target]
        for _ in range(59):
            days.append(trading_calendar.previous_trading_day(days[-1]))
        symbols = [sym for sym, _, _ in CORE_REGIME_INDICES]
        with self._lake.read_cursor() as conn:
            rows = conn.execute(
                """SELECT symbol, trade_date, close FROM index_daily_bars
                   WHERE symbol IN (SELECT unnest(?)) AND trade_date BETWEEN ? AND ?
                   AND close > 0 AND isfinite(close)""",
                [symbols, days[-1], target],
            ).fetchall()
            breadth = conn.execute(
                "SELECT pct_above_ma20, pct_above_ma60 FROM market_breadth_daily WHERE trade_date = ?",
                [target],
            ).fetchone() or (None, None)
            cursor = conn.execute(
                "SELECT * FROM sentiment_daily WHERE trade_date BETWEEN ? AND ?",
                [days[5], target],
            )
            columns = [col[0] for col in cursor.description]
            sentiment = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]

        prices = {(sym, day): close for sym, day, close in rows}
        details = []
        weight_sum = score_sum = 0.0
        for sym, name, weight in CORE_REGIME_INDICES:
            closes = [prices[sym, day] for day in reversed(days) if (sym, day) in prices]
            if len(closes) != len(days):
                continue
            stats = _score_single_index_closes(closes)
            score_sum += stats["score"] * weight
            weight_sum += weight
            details.append({"symbol": sym, "name": name, **stats})

        def percent(value: float | None) -> float | None:
            return round(value, 1) if value is not None and 0 <= value <= 100 else None

        by_day = {r["trade_date"]: r for r in sentiment if is_verified_sentiment_row(r)}
        today = by_day.get(target, {})
        boards = today.get("max_continuous")
        amounts = [by_day[d]["total_amount_yi"] for d in days[:6] if d in by_day]
        ratio = None
        if len(amounts) == 6 and all(v is not None and math.isfinite(v) and v > 0 for v in amounts):
            ratio = round(amounts[0] / (sum(amounts[1:]) / 5), 2)
        return {
            "index_details": details,
            "index_trend_score": round(score_sum / weight_sum, 1) if len(details) >= 3 else None,
            "breadth_ma20_pct": percent(breadth[0]),
            "breadth_ma60_pct": percent(breadth[1]),
            "sentiment_score": percent(today.get("score")),
            "broken_board_rate": percent(today.get("broken_board_rate")),
            "volume_ratio_ma5": ratio,
            "max_continuous_board": int(boards) if boards is not None and boards >= 0 else None,
        }

    async def detect_and_sync(self, *, persist: bool = True, include_live: bool = False) -> dict[str, Any]:
        now = datetime.now(CN_TZ)
        target = latest_closed_trading_day(now)
        td = target.isoformat()
        metrics = await self._lake.run_read_async(self._load_metrics, target)
        details = metrics.pop("index_details")
        history = await self._lake.run_read_async(self._lake.get_recent_regime_history, 20)
        history = [r for r in history if r["trade_date"] <= td]
        prior_day = trading_calendar.previous_trading_day(target).isoformat()
        prior = next((r["regime"] for r in history if r["trade_date"] == prior_day), None)
        base_pol = self._policy.get_policy("market.cycle_regime", regime="ALL")
        assert isinstance(base_pol, MarketCycleRegimePolicy)
        complete = all(value is not None for value in metrics.values())
        hold_reason = None
        if metrics["index_trend_score"] is not None:
            inputs = {**metrics, "prev_regime": prior}
            verdict = classify_market_cycle_regime(**inputs, policy=base_pol)
            verdict["confidence"] = round(verdict["confidence"] * len(details) / len(CORE_REGIME_INDICES), 3)
            if not complete and verdict["regime"] != "BEAR_DEFENSIVE":
                hold_reason = f"{td} 收盘辅助数据不全，沿用生效周期，暂不放宽防守或切换风格"
        else:
            hold_reason = f"{td} 仅 {len(details)} 只指数具备连续 60 根日线，少于 3 只，沿用生效周期"
        if persist and target != trading_calendar.last_trading_day(now.date()):
            hold_reason = f"当日尚未结算，{td} 的诊断不覆盖当前生效周期"
        if hold_reason:
            current = self._policy.current_regime
            verdict = {
                **metrics, "regime": current, "regime_label": REGIME_LABELS[current],
                "confidence": 0.0, "summary": hold_reason, "reasons": [hold_reason],
            }
        detected = verdict["regime"]
        if not hold_reason and not observing.get():
            # 盘中手动触发快慢环不能把前一日收盘信息记作今天的新样本。
            if persist:
                from .ledger import observe

                if complete:
                    await observe(self._policy, "market.cycle_regime", [("000300.SH", "cycle", inputs)])
                row = {
                    "trade_date": td, "regime": detected, "confidence": verdict["confidence"],
                    "index_trend_score": metrics["index_trend_score"],
                    "breadth_score": metrics["breadth_ma20_pct"],
                    "sentiment_score": metrics["sentiment_score"],
                    "volume_ratio_ma5": metrics["volume_ratio_ma5"],
                    "broken_board_rate": metrics["broken_board_rate"],
                    "summary": verdict["summary"],
                }
                await self._lake.run_async(self._lake.upsert_regime_history_daily, row)
                history = [row, *[r for r in history if r["trade_date"] != td]][:20]
                await self._policy.set_governance_settings(current_regime=detected)

        regime_pol = self._policy.get_policy("market.cycle_regime", regime=detected)
        assert isinstance(regime_pol, MarketCycleRegimePolicy)
        result = {
            "as_of": now.strftime("%Y-%m-%d %H:%M:%S"),
            "trade_date": td,
            **verdict,
            "index_details": details,
            "aligned_decision": {
                "preferred_style": regime_pol.preferred_style,
                "position_multiplier": regime_pol.regime_position_multiplier,
                "preferred_strategies": list(regime_pol.preferred_strategies),
            },
            "recent_history": history,
        }
        if include_live and self._pulse is not None:
            result["market_pulse"] = (await self._pulse.snapshot()).model_dump()
        return result
