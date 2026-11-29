"""示例外部自定义选股策略插件（以 `_` 开头默认跳过自动加载；去掉前缀 `_` 后重启即自动生效）。"""

from __future__ import annotations

from typing import Any

from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.strategies.base import BaseStrategy


class GentleUptrendStrategy(BaseStrategy):
    """示例策略：温和放量多头趋势股。"""

    strategy_id = "ext_gentle_uptrend"
    name = "温和放量多头趋势（示例插件）"
    category = "插件扩展"
    description = "价格站上20/60日线、RSI位于50~70健康区间且温和放量。"

    def evaluate(self, snapshot: dict[str, Any]) -> tuple[bool, float, list[str]]:
        ok = (
            snapshot.get("above_ma20") == 1.0
            and snapshot.get("above_ma60") == 1.0
            and 50.0 <= float(snapshot.get("rsi14", 0.0)) <= 70.0
            and float(snapshot.get("volume_ratio", 0.0)) >= 1.1
        )
        if not ok:
            return False, 0.0, []
        return True, 82.0, ["站上MA20/MA60", "RSI处于50-70强势健康区", "量比>=1.1"]


def register(manager: PluginManager) -> None:
    """微内核启动时自动回调的插件注册入口。"""
    strat = GentleUptrendStrategy()
    manager.register(
        PluginDescriptor(
            plugin_id=strat.strategy_id,
            name=strat.name,
            category=PluginCategory.STRATEGY,
            version="1.0.0",
            builtin=False,
            enabled=True,
            description=strat.description,
            author="Community",
            instance=strat,
        )
    )
