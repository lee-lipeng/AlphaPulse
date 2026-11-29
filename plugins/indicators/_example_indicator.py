"""外部技术指标插件示例模板（去掉文件名前导下划线 `_` 即可自动加载）。"""

from __future__ import annotations

import numpy as np
import polars as pl

from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.engines.technical import BaseIndicator


class Momentum20Indicator(BaseIndicator):
    """示例插件：20 日价格动量百分比（ROC20）。"""

    indicator_id = "roc20"
    name = "20日动量 (ROC20)"
    overlay = False

    def compute(self, df: pl.DataFrame) -> dict[str, list[float | None]]:
        closes = df["close"].to_numpy().astype(np.float64)
        out: list[float | None] = []
        for i, c in enumerate(closes):
            if i < 20 or closes[i - 20] <= 0:
                out.append(None)
            else:
                out.append(round((c - closes[i - 20]) / closes[i - 20] * 100.0, 2))
        return {"roc20": out}


def register(manager: PluginManager) -> None:
    """微内核启动时自动回调的插件注册入口。"""
    manager.register(
        PluginDescriptor(
            plugin_id="roc20",
            name="20日动量指标 (示例外部插件)",
            category=PluginCategory.INDICATOR,
            version="1.0.0",
            builtin=False,
            enabled=True,
            description="计算收盘价相对 20 交易日前的涨跌幅动量",
            author="Community",
            instance=Momentum20Indicator(),
        )
    )
