"""自进化各模块共用的策略名称、周期研判提示与时间格式。"""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.calendar import CN_TZ
from app.core.policy_models import REGIME_LABELS, MarketCycleRegimePolicy
from app.core.policy_registry import PolicyRegistry

STRATEGY_DISPLAY_NAMES: dict[str, str] = {
    "strat_01_leader_arb": "主线龙头联动套利",
    "strat_02_weak_to_strong": "真·竞价弱转强",
    "strat_03_vwap_pullback": "分时 VWAP 首踩低吸",
    "strat_04_first_yin_rebound": "强势首阴反包",
    "strat_05_tail_t1": "14:30 尾盘 T+1 先手",
    "strat_06_seal_quality": "封单质量与打板雷达",
    "strat_07_holding_t0": "持仓正/倒 T 降本",
}


def cycle_guidance(registry: PolicyRegistry | None) -> str:
    """同一份周期偏好用于辩论与副驾驶，不能据此放宽交易约束。"""
    if registry is None:
        return ""
    regime = registry.current_regime
    policy = registry.get_policy("market.cycle_regime", regime=regime)
    if not isinstance(policy, MarketCycleRegimePolicy):
        return ""
    style = "均衡" if policy.preferred_style == "balanced" else policy.preferred_style[:120]
    names = [STRATEGY_DISPLAY_NAMES[sid] for sid in policy.preferred_strategies if sid in STRATEGY_DISPLAY_NAMES]
    return (
        f"{REGIME_LABELS.get(regime, regime)}，风格偏好为{style}。"
        + (f"优先核验{'、'.join(names)}的适用条件。" if names else "")
        + f"仓位参考系数 {policy.regime_position_multiplier:g} 倍，仅供研判，须遵守闸门、冷却和仓位上限。"
    )


def _fmt_cn_dt(dt: datetime | None) -> str:
    """将数据库 UTC 时间规范化为北京时间（YYYY-MM-DD HH:MM:SS）。"""
    if dt is None:
        return ""
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
    return aware.astimezone(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
