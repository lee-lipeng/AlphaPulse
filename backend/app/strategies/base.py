"""可插拔策略选股抽象基类（BaseStrategy, FR-13）。

用户可在项目根目录 `plugins/strategies/` 下放置自定义 Python 策略文件并继承此类，
通过 `register_plugin(manager)` 注册为 `PluginCategory.STRATEGY` 后即可在选股工厂与轻量化回测中直接调用。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BaseStrategy(ABC):
    """选股策略插件统一契约。"""

    strategy_id: str = "custom"
    name: str = "自定义策略"
    category: str = "自定义策略"
    description: str = ""

    @abstractmethod
    def evaluate(self, snapshot: dict[str, Any]) -> tuple[bool, float, list[str]]:
        """对单只标的最新因子快照进行评估。

        Returns:
            (matched, score, reasons):
            - matched: 是否命中该策略
            - score: 综合排序打分（0~100）
            - reasons: 触发的核心条件中文解释列表
        """
