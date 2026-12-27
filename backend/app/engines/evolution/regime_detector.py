"""顺指数同周期市场环境感知器（MarketCycleRegimeDetector · AEE v4.0）。

从每次复盘、全市场指数趋势结构、市场宽度、成交量能与短线情绪炸板反馈中实时判定当前所处的大周期阶段：
- `HOT_SPECULATION`（情绪主升 · 连板进攻期）
- `TREND_BULL`（顺指数主升 · 趋势中军期）
- `ROTATION_FAN`（缩量电风扇 · 结构轮动期）
- `BEAR_DEFENSIVE`（退潮防守 · 流动性收缩期）

自动同步 `PolicyRegistry.current_regime`，确保全站盘中策略、选股风控、龙虎榜权重与 AI 辩论
能够做出与“顺指数同周期”高度一致的协同决策。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.calendar import CN_TZ, trading_calendar
from app.core.policy_registry import (
    REGIME_LABELS,
    MarketCycleRegimePolicy,
    PolicyRegistry,
    RegimeCode,
)
from app.storage.lake import MarketDataLake

CORE_REGIME_INDICES: tuple[tuple[str, str, float], ...] = (
    ("000001.SH", "上证指数", 0.30),
    ("000300.SH", "沪深300", 0.30),
    ("000852.SH", "中证1000", 0.25),
    ("399006.SZ", "创业板指", 0.15),
)


def _score_single_index_closes(closes: list[float]) -> dict[str, Any]:
    """基于收盘价序列计算单指数多周期顺势结构得分 (0~100)。"""
    if len(closes) < 10:
        return {"score": 50.0, "above_ma20": False, "ma20_slope_pct": 0.0, "ret_20d": 0.0}
    c = closes[-1]
    ma5 = sum(closes[-5:]) / 5.0
    ma10 = sum(closes[-10:]) / 10.0
    ma20 = sum(closes[-20:]) / min(20, len(closes))
    ma60 = sum(closes[-60:]) / min(60, len(closes))
    prev_ma20 = (
        sum(closes[-25:-5]) / 20.0 if len(closes) >= 25 else ma20
    )
    slope20 = ((ma20 / prev_ma20) - 1.0) * 100.0 if prev_ma20 > 0 else 0.0
    base20 = closes[-21] if len(closes) >= 21 else closes[0]
    ret20 = ((c / base20) - 1.0) * 100.0 if base20 > 0 else 0.0

    pts = 20.0
    if c > ma5:
        pts += 12.0
    if ma5 > ma10:
        pts += 12.0
    if c > ma20:
        pts += 20.0
    if ma20 > ma60:
        pts += 16.0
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
    max_continuous_board: int = 0,
    policy: MarketCycleRegimePolicy | None = None,
    prev_regime: str | None = None,
) -> dict[str, Any]:
    """纯函数：根据多维指数、宽度、量能与情绪客观指标判定四大顺指数周期状态（含迟滞带防边界抖动）。"""
    pol = policy or MarketCycleRegimePolicy()
    idx_s = float(index_trend_score)
    b20 = float(breadth_ma20_pct) if breadth_ma20_pct is not None else 50.0
    b60 = float(breadth_ma60_pct) if breadth_ma60_pct is not None else 50.0
    sent_s = float(sentiment_score) if sentiment_score is not None else 50.0
    br = float(broken_board_rate) if broken_board_rate is not None else 25.0
    vr = float(volume_ratio_ma5) if volume_ratio_ma5 is not None else 1.0

    # 迟滞防抖带（Hysteresis Band）：已在某周期内时放宽退出门槛 ±3.5 分，避免阈值边缘日间频繁来回跳变
    bear_idx_th = pol.bear_index_score_max + (3.5 if prev_regime == "BEAR_DEFENSIVE" else 0.0)
    hot_sent_th = pol.hot_sentiment_min - (3.5 if prev_regime == "HOT_SPECULATION" else 0.0)
    bull_idx_th = pol.bull_index_score_min - (3.5 if prev_regime == "TREND_BULL" else 0.0)

    reasons: list[str] = []
    regime: RegimeCode
    conf = 0.65

    # 1. 退潮防守期：指数空头压制 或 市场宽度塌方 或 极端情绪退潮
    if (
        idx_s <= bear_idx_th
        or b20 <= pol.bear_breadth_ma20_max
        or (sent_s <= 34.0 and br >= 40.0)
    ):
        regime = "BEAR_DEFENSIVE"
        conf = min(0.95, 0.62 + max(0.0, bear_idx_th - idx_s) * 0.015 + (0.12 if b20 <= pol.bear_breadth_ma20_max else 0.0))
        reasons.append(f"指数多周期趋势分 {idx_s:.1f}（防守线 ≤{bear_idx_th:.1f}），MA20 宽度 {b20:.1f}%")
        if br >= 38.0:
            reasons.append(f"盘面炸板率升至 {br:.1f}%，接力负反馈显著")
    # 2. 情绪主升 · 连板进攻期：情绪强势、炸板率可控、指数不拆台且连板有高度
    elif (
        sent_s >= hot_sent_th
        and br <= pol.hot_broken_rate_max
        and idx_s >= 48.0
        and (max_continuous_board >= 4 or vr >= 1.02)
    ):
        regime = "HOT_SPECULATION"
        conf = min(0.94, 0.65 + (sent_s - hot_sent_th) * 0.012 + (0.08 if max_continuous_board >= 5 else 0.0))
        reasons.append(f"短线情绪 {sent_s:.1f} 分且炸板率仅 {br:.1f}%，最高 {max_continuous_board} 连板打开空间")
        reasons.append(f"指数趋势 {idx_s:.1f} 分配合量能比 {vr:.2f}x，情绪与指数同频共振")
    # 3. 顺指数主升 · 趋势中军期：核心指数多头排列、MA60 宽度健康、放量或稳量上行
    elif (
        idx_s >= bull_idx_th
        and b60 >= pol.trend_breadth_ma60_min
        and vr >= pol.fan_volume_ratio_max * 0.96
    ):
        regime = "TREND_BULL"
        conf = min(0.94, 0.66 + (idx_s - bull_idx_th) * 0.012 + (b60 - pol.trend_breadth_ma60_min) * 0.005)
        reasons.append(f"核心指数共振多头（趋势分 {idx_s:.1f}），MA60 宽度 {b60:.1f}% 显示趋势扩散健康")
        reasons.append(f"量能比 {vr:.2f}x 支撑趋势中军与行业核心资产走强")
    # 4. 缩量电风扇 · 结构轮动期：其余震荡缩量/高炸板/快轮动行情
    else:
        regime = "ROTATION_FAN"
        conf = 0.68 + (0.12 if vr <= pol.fan_volume_ratio_max else 0.0) + (0.08 if br >= 30.0 else 0.0)
        conf = min(0.92, conf)
        reasons.append(f"指数趋势 {idx_s:.1f} 分呈震荡拉锯，量能比 {vr:.2f}x / 炸板率 {br:.1f}% 呈典型存量电风扇轮动特征")
        reasons.append("追高接力性价比下降，策略自动向分时 VWAP 低吸、尾盘先手与持仓做 T 倾斜")

    return {
        "regime": regime,
        "regime_label": REGIME_LABELS.get(regime, regime),
        "confidence": round(conf, 3),
        "index_trend_score": round(idx_s, 1),
        "breadth_ma20_pct": round(b20, 1),
        "breadth_ma60_pct": round(b60, 1),
        "sentiment_score": round(sent_s, 1),
        "broken_board_rate": round(br, 1),
        "volume_ratio_ma5": round(vr, 2),
        "max_continuous_board": int(max_continuous_board),
        "reasons": reasons,
        "summary": "；".join(reasons),
    }


class MarketCycleRegimeDetector:
    """结合 DuckDB 历史指数、宽度与情绪数据实时判定并归档顺指数大周期。"""

    def __init__(self, lake: MarketDataLake, policy_registry: PolicyRegistry) -> None:
        self._lake = lake
        self._policy = policy_registry

    async def detect_and_sync(self, *, persist: bool = True) -> dict[str, Any]:
        """从本地数据湖实时评估当前顺指数周期，更新 `PolicyRegistry.current_regime` 并可选归档。"""
        base_pol = self._policy.get_policy("market.cycle_regime", regime="ALL")
        assert isinstance(base_pol, MarketCycleRegimePolicy)

        def _load_metrics() -> dict[str, Any]:
            with self._lake.read_cursor() as conn:
                index_details: list[dict[str, Any]] = []
                w_sum = 0.0
                score_sum = 0.0
                latest_td = ""
                for sym, nm, w in CORE_REGIME_INDICES:
                    rows = conn.execute(
                        """
                        SELECT CAST(trade_date AS VARCHAR), close
                        FROM index_daily_bars
                        WHERE symbol = ?
                        ORDER BY trade_date DESC
                        LIMIT 70
                        """,
                        [sym],
                    ).fetchall()
                    if rows:
                        rows_asc = list(reversed(rows))
                        latest_td = max(latest_td, str(rows_asc[-1][0]))
                        closes = [float(r[1]) for r in rows_asc if r[1] and float(r[1]) > 0]
                        st = _score_single_index_closes(closes)
                        score_sum += st["score"] * w
                        w_sum += w
                        index_details.append({"symbol": sym, "name": nm, **st})

                idx_trend = round(score_sum / w_sum, 1) if w_sum > 0 else 50.0

                b_row = conn.execute(
                    """
                    SELECT CAST(trade_date AS VARCHAR), pct_above_ma20, pct_above_ma60
                    FROM market_breadth_daily
                    ORDER BY trade_date DESC
                    LIMIT 1
                    """
                ).fetchone()
                b20 = float(b_row[1]) if (b_row and b_row[1] is not None) else None
                b60 = float(b_row[2]) if (b_row and b_row[2] is not None) else None

                s_rows = conn.execute(
                    """
                    SELECT CAST(trade_date AS VARCHAR), score, broken_board_rate, max_continuous, total_amount_yi
                    FROM sentiment_daily
                    ORDER BY trade_date DESC
                    LIMIT 6
                    """
                ).fetchall()
                sent_score = broken_rate = vol_ratio = None
                max_board = 0
                if s_rows:
                    latest_td = max(latest_td, str(s_rows[0][0]))
                    sent_score = float(s_rows[0][1]) if s_rows[0][1] is not None else None
                    broken_rate = float(s_rows[0][2]) if s_rows[0][2] is not None else None
                    max_board = int(s_rows[0][3] or 0)
                    today_amt = float(s_rows[0][4] or 0.0)
                    prev_amts = [float(r[4]) for r in s_rows[1:6] if r[4] and float(r[4]) > 0]
                    if today_amt > 0 and prev_amts:
                        vol_ratio = round(today_amt / (sum(prev_amts) / len(prev_amts)), 2)

            return {
                "trade_date": latest_td or trading_calendar.latest_completed_trading_day().isoformat(),
                "index_trend_score": idx_trend,
                "index_details": index_details,
                "breadth_ma20_pct": b20,
                "breadth_ma60_pct": b60,
                "sentiment_score": sent_score,
                "broken_board_rate": broken_rate,
                "volume_ratio_ma5": vol_ratio,
                "max_continuous_board": max_board,
            }

        metrics = await self._lake.run_async(_load_metrics)
        previous = await self._lake.run_read_async(self._lake.get_recent_regime_history, 5)
        prior = next((r["regime"] for r in previous if str(r["trade_date"]) < metrics["trade_date"]), None)
        inputs = dict(
            index_trend_score=metrics["index_trend_score"],
            breadth_ma20_pct=metrics["breadth_ma20_pct"],
            breadth_ma60_pct=metrics["breadth_ma60_pct"],
            sentiment_score=metrics["sentiment_score"],
            broken_board_rate=metrics["broken_board_rate"],
            volume_ratio_ma5=metrics["volume_ratio_ma5"],
            max_continuous_board=metrics["max_continuous_board"],
            prev_regime=prior,
        )
        verdict = classify_market_cycle_regime(**inputs, policy=base_pol)
        detected_regime: RegimeCode = verdict["regime"]
        self._policy.set_current_regime(detected_regime)

        # 读取匹配当前周期的顺势作战策略配置
        regime_pol = self._policy.get_policy("market.cycle_regime", regime=detected_regime)
        assert isinstance(regime_pol, MarketCycleRegimePolicy)

        if persist:
            from .ledger import observe
            if metrics["index_details"] and all(inputs[k] is not None for k in (
                "breadth_ma20_pct", "breadth_ma60_pct", "sentiment_score", "broken_board_rate", "volume_ratio_ma5"
            )):
                await observe(self._policy, "market.cycle_regime", [("000300.SH", "cycle", inputs)])
            await self._lake.run_async(
                self._lake.upsert_regime_history_daily,
                {
                    "trade_date": metrics["trade_date"],
                    "regime": detected_regime,
                    "confidence": verdict["confidence"],
                    "index_trend_score": verdict["index_trend_score"],
                    "breadth_score": verdict["breadth_ma20_pct"],
                    "sentiment_score": verdict["sentiment_score"],
                    "volume_ratio_ma5": verdict["volume_ratio_ma5"],
                    "broken_board_rate": verdict["broken_board_rate"],
                    "summary": verdict["summary"],
                },
            )

        history = await self._lake.run_async(self._lake.get_recent_regime_history, 20)
        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "trade_date": metrics["trade_date"],
            **verdict,
            "index_details": metrics["index_details"],
            "aligned_decision": {
                "preferred_style": regime_pol.preferred_style,
                "position_multiplier": regime_pol.regime_position_multiplier,
                "preferred_strategies": list(regime_pol.preferred_strategies),
            },
            "recent_history": history,
        }
