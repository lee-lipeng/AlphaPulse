"""官方量化选股策略插件：强势多头缩量回踩 + 低套牢控回撤波段（plugins/strategies/）。

同时支持「策略选股工厂」实时全市场扫描与「组合级事件驱动回测实验室」严格 A 股 T+1 历史回测。
"""

from __future__ import annotations

from typing import Any

from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.strategies.base import BaseStrategy


class ShrinkPullbackLowRiskStrategy(BaseStrategy):
    """右侧多头趋势中的低吸控回撤波段策略（Python 策略插件）。"""

    strategy_id = "ext_shrink_pullback_low_risk"
    name = "强势回踩低阻波段 (插件)"
    category = "插件扩展"
    description = (
        "站稳 MA20/MA60 且 RPS20>=70 的强势股，乖离率回落至 -2%~+3.5%、上方套牢盘 <= 18% 且缩量企稳，"
        "兼顾趋势弹性与回撤控制。"
    )

    def evaluate(self, snapshot: dict[str, Any]) -> tuple[bool, float, list[str]]:
        above_ma20 = float(snapshot.get("above_ma20") or 0.0) == 1.0
        above_ma60 = float(snapshot.get("above_ma60") or 0.0) == 1.0
        rps20 = float(snapshot.get("rps20") or 0.0)
        bias20 = float(snapshot.get("bias20") or 0.0)
        overhead = float(snapshot.get("overhead_supply_pct") or 100.0)
        vol_ratio = float(snapshot.get("volume_ratio") or 1.0)
        rsi14 = float(snapshot.get("rsi14") or 50.0)

        if not (
            above_ma20
            and above_ma60
            and rps20 >= 70.0
            and -2.0 <= bias20 <= 3.5
            and overhead <= 18.0
            and 0.45 <= vol_ratio <= 1.25
            and 42.0 <= rsi14 <= 68.0
        ):
            return False, 0.0, []

        score = 62.0
        score += min(18.0, (rps20 - 70.0) * 0.6)
        score += min(10.0, max(0.0, (18.0 - overhead) * 0.6))
        if vol_ratio <= 0.9:
            score += 6.0
        if float(snapshot.get("vcp_score") or 0.0) >= 55.0:
            score += 4.0

        reasons = [
            f"RPS20={rps20:.0f}",
            f"BIAS20={bias20:+.1f}%",
            f"上方套牢={overhead:.1f}%",
            f"量比={vol_ratio:.2f}x",
        ]
        return True, round(min(99.0, score), 1), reasons


def register(manager: PluginManager) -> None:
    strat = ShrinkPullbackLowRiskStrategy()
    manager.register(
        PluginDescriptor(
            plugin_id=strat.strategy_id,
            name=strat.name,
            category=PluginCategory.STRATEGY,
            version="1.0.0",
            builtin=False,
            description=strat.description,
            author="AlphaPulse",
            instance=strat,
        )
    )
