"""官方技术指标插件：KAMA 考夫曼自适应均线（主图叠加）。

特点：
- 利用效率系数 ER（趋势方向位移 / 期间价格总波动）自动调整平滑速度；
- 横盘震荡期走平减少假信号，单边主升/主跌期紧跟价格，适合替代传统固定周期均线作动态生命线。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.lazy_import import lazy_module
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.engines.technical import BaseIndicator

if TYPE_CHECKING:
    import numpy as np
    import polars as pl
else:
    np = lazy_module("numpy")
    pl = lazy_module("polars")


class KamaIndicator(BaseIndicator):
    """KAMA(10, 2, 30) 考夫曼自适应均线主图叠加指标。"""

    indicator_id = "kama"
    name = "KAMA 自适应均线"
    overlay = True

    def __init__(self, er_period: int = 10, fast_period: int = 2, slow_period: int = 30) -> None:
        self._er_period = max(3, int(er_period))
        self._fast_sc = 2.0 / (fast_period + 1.0)
        self._slow_sc = 2.0 / (slow_period + 1.0)

    def compute(self, df: pl.DataFrame) -> dict[str, list[float | None]]:
        closes = df["close"].to_numpy().astype(np.float64)
        n = len(closes)
        out: list[float | None] = [None] * n
        if n <= self._er_period:
            return {"kama": out}

        kama = np.full(n, np.nan, dtype=np.float64)
        kama[self._er_period - 1] = closes[self._er_period - 1]

        for i in range(self._er_period, n):
            change = abs(closes[i] - closes[i - self._er_period])
            volatility = float(np.sum(np.abs(np.diff(closes[i - self._er_period : i + 1]))))
            er = (change / volatility) if volatility > 1e-12 else 0.0
            sc = (er * (self._fast_sc - self._slow_sc) + self._slow_sc) ** 2
            prev = kama[i - 1] if not np.isnan(kama[i - 1]) else closes[i - 1]
            kama[i] = prev + sc * (closes[i] - prev)

        out = [None if np.isnan(v) or np.isinf(v) else round(float(v), 3) for v in kama]
        return {"kama": out}


def register(manager: PluginManager) -> None:
    ind = KamaIndicator()
    manager.register(
        PluginDescriptor(
            plugin_id=ind.indicator_id,
            name=ind.name,
            category=PluginCategory.INDICATOR,
            version="1.0.0",
            builtin=False,
            description="考夫曼自适应均线 KAMA(10,2,30)：震荡走平降噪、趋势加速贴合",
            author="AlphaPulse",
            instance=ind,
        )
    )
