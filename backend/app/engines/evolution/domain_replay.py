"""按真实观测日重放已支持的决策维度。评分仅用于相对比较，不能解释为实盘收益。"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime
from statistics import fmean
from typing import Any

from app.core.calendar import CN_TZ
from app.core.evolution_config import MIN_PAIRED_DAYS
from app.core.policy_models import (
    REGIME_STYLE_FIELDS,
    IntradayRegimeGatePolicy,
    MarketCycleRegimePolicy,
    ScreenerFactorWeightsPolicy,
)

DOMAINS = {
    "intraday.regime_gate",
    "market.cycle_regime",
    "screener.factor_weights",
    "trend.left_right",
    "advisor.trade_plan",
    "automation.alert_thresholds",
    "derivatives.signal_thresholds",
    "news.catalyst_scoring",
    "fusion.cross_market",
}

EXCLUDED = {
    "market.cycle_regime": REGIME_STYLE_FIELDS,
    "advisor.trade_plan": {
        "default_stop_loss_pct",
        "trailing_trigger_pct",
        "trailing_drawdown_pct",
        "max_single_position_pct",
    },
    "trend.left_right": {"right_atr_stop_mult"},
    "fusion.cross_market": {"vix_warn_level", "vix_high_level", "macro_cap_penalty_scale"},
}

FACTOR_GROUPS = {
    **dict.fromkeys(("rps20", "rps60", "rs_excess_20d", "ret_20d", "ret_5d"), "w_momentum_rps"),
    **dict.fromkeys(
        ("main_net_5d_wan", "volume_ratio", "turnover_rate", "amount_yi"), "w_capital_flow"
    ),
    **dict.fromkeys(
        ("vcp_score", "profit_ratio", "ma_bullish", "above_ma60", "macd_hist"), "w_trend_quality"
    ),
    **dict.fromkeys(("pe_ttm", "pb", "roe"), "w_valuation_quality"),
    **dict.fromkeys(
        ("drawdown_60d", "chip_conc90", "overhead_supply_pct", "atr_pct"), "w_low_volatility"
    ),
}
BASE = ScreenerFactorWeightsPolicy().model_dump()


def factor_scale(field: str, policy: dict[str, Any]) -> float:
    key = FACTOR_GROUPS.get(field)
    return policy[key] / BASE[key] if key else 1.0


def exposure(domain: str, data: dict[str, Any], policy: dict[str, Any]) -> float:
    """将策略决策转换为方向或参与度。没有触发的样本仍留在共同分母。"""
    if domain == "intraday.regime_gate":
        from app.engines.intraday_strategy_common import IntradayRegimeGate

        inputs = data.copy()
        now = datetime.fromisoformat(inputs.pop("timestamp")).replace(tzinfo=CN_TZ)
        result = IntradayRegimeGate().evaluate(
            **inputs, gate_policy=IntradayRegimeGatePolicy(**policy), now=now
        )
        return result["position_cap_pct"] / 100
    if domain == "market.cycle_regime":
        from .regime_detector import classify_market_cycle_regime

        regime = classify_market_cycle_regime(**data, policy=MarketCycleRegimePolicy(**policy))[
            "regime"
        ]
        return {"BEAR_DEFENSIVE": 0, "TREND_BULL": 1, "HOT_SPECULATION": 1, "ROTATION_FAN": 0.5}[
            regime
        ]
    if domain == "advisor.trade_plan":
        checks = list(data["checks"])
        pressure = data["pressure"]
        if pressure is not None:
            if data["toxic"] or pressure >= policy["lhb_dump_checklist_block_prob"]:
                return 0
            checks.append("warn" if pressure >= policy["lhb_dump_checklist_warn_prob"] else "pass")
        if "block" in checks or not checks:
            return 0
        score = round((checks.count("pass") * 100 + checks.count("warn") * 45) / len(checks), 0)
        return 0.5 if checks.count("warn") >= 3 or score < policy["checklist_min_readiness"] else 1
    if domain == "screener.factor_weights":
        weights = [weight * factor_scale(field, policy) for field, weight, _ in data["factors"]]
        return (
            sum(w * factor[2] for w, factor in zip(weights, data["factors"], strict=True))
            / sum(weights)
            / 100
        )
    if domain in {"fusion.cross_market", "trend.left_right"}:
        keys = [key for key in data if key.startswith("w_")]
        total = sum(policy[k] for k in keys)
        if not total:
            raise ValueError("缺少有效分层权重")
        score = sum(data[k] * policy[k] for k in keys) / total
        if domain == "fusion.cross_market":
            return score / 100
        danger = data["fixed"] or (
            data["ret"] <= policy["knife_ret_5d_trigger"] and data["volume"] >= 1.15
        )
        danger |= data["slope"] <= policy["knife_ma20_slope_trigger"] and data["descending"]
        return (min(score, 42) if danger else max(5, min(score, 96))) / 100
    if domain == "news.catalyst_scoring":
        return int(data["score"] >= policy["positive_min"]) - int(
            data["score"] <= -policy["negative_min"]
        )
    if domain == "automation.alert_thresholds":
        return (
            math.copysign(1, data["return_3m"])
            if data["amount"] >= policy["min_turnover_yuan"]
            else 0
        )
    if domain == "derivatives.signal_thresholds":
        pcr, gex = data["pcr"], data["gex"]
        points = max(-25, min(20, gex * policy["gex_scale"])) if gex is not None else 0
        if pcr is not None:
            points += 12 * (int(pcr >= policy["pcr_high"]) - int(pcr <= policy["pcr_low"]))
        return points / 37
    raise ValueError(domain)


def sign_probability(wins: int, count: int) -> float:
    """单侧精确符号检验，剔除平局后按独立交易日计数。"""
    if not count or wins <= count / 2:
        return 1.0
    return sum(math.comb(count, i) for i in range(wins, count + 1)) / (2**count)


def evaluate(
    domain: str, rows: list[dict[str, Any]], current: dict, candidate: dict, friction: float, *,
    independent: bool = False,
) -> dict:
    unsupported = sorted(k for k in EXCLUDED.get(domain, ()) if current[k] != candidate[k])
    daily: dict[str, list[tuple[float, float]]] = defaultdict(list)
    changed = 0
    for row in rows:
        old, new = (exposure(domain, row["features"], cfg) for cfg in (current, candidate))
        if not all(math.isfinite(v) for v in (old, new, row["t1"])):
            continue
        changed += int(not math.isclose(old, new))
        daily[row["day"]].append(tuple(v * row["t1"] - abs(v) * friction for v in (old, new)))

    dates = sorted(daily)
    scores = [[fmean(pair[i] for pair in daily[d]) for d in dates] for i in (0, 1)]

    def metrics(values: list[float]) -> dict:
        mean = fmean(values) if values else 0
        downside = math.sqrt(fmean(min(v, 0) ** 2 for v in values)) if values else 0
        return dict(
            sample_count=sum(map(len, daily.values())),
            trading_days=len(values),
            avg_t1_close_pct=round(mean, 6),
            risk_adjusted_score=round(mean - downside, 6),
        )

    champion, trial = map(metrics, scores)
    # 历史寻优保留前半段生成假设。影子与灰度从启动后取样，全部属于独立观察期。
    start = 0 if independent else len(dates) // 2
    diffs = [new - old for old, new in zip(*scores, strict=True)][start:]
    folds = []
    if len(diffs) >= 6:
        for i in range(3):
            a, b = i * len(diffs) // 3, (i + 1) * len(diffs) // 3
            folds.append(
                dict(
                    fold=i + 1,
                    dates=f"{dates[start + a]} ~ {dates[start + b - 1]}",
                    delta_score=round(fmean(diffs[a:b]), 6),
                )
            )
    wins = sum(v > 1e-9 for v in diffs)
    effective = wins + sum(v < -1e-9 for v in diffs)
    probability = sign_probability(wins, effective)
    enough = len(dates) >= MIN_PAIRED_DAYS and effective >= 5
    passed = (
        not unsupported
        and enough
        and probability < 0.05
        and trial["risk_adjusted_score"] > champion["risk_adjusted_score"]
    )
    passed = passed and all(f["delta_score"] >= 0 for f in folds)
    return dict(
        evidence_mode="manual_only"
        if unsupported
        else ("paired_daily_replay" if enough else "cold_start_shadow_required"),
        paired_shadow_required=not unsupported,
        unsupported_fields=unsupported,
        gate2_passed=bool(passed or not enough or unsupported),
        requires_manual_approval=True,
        requires_shadow=True,
        evidence_passed=bool(passed),
        changed_samples=changed,
        sample_count=champion["sample_count"],
        champion=champion,
        candidate=trial,
        oos_folds=folds,
        oos_sign_p=probability,
        horizon_counts={
            str(n): sum(row.get(f"t{n}") is not None for row in rows) for n in (1, 3, 5, 10)
        },
        verdict="存在未覆盖参数，仅允许人工观察"
        if unsupported
        else ("独立观察期配对验证通过" if independent else "按日配对样本外验证通过，仍需影子观察")
        if passed
        else ("有效变更日不足，仅允许人工观察" if not enough else "样本外证据未支持变更"),
    )
