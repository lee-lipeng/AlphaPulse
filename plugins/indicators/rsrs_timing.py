"""官方技术指标插件：RSRS 阻力支撑相对强度择时指标（副图）。

原理（光大证券经典 A 股择时模型）：
1. 对近 N=18 根 K 线的最高价 High 对最低价 Low 做线性回归，斜率 beta 衡量支撑相对阻力的强弱；
2. 对斜率序列做近 M=60 根滚动标准化得到 Z-Score，并乘以拟合优度 R² 得到修正标准分（rsrs_mod）；
3. rsrs_mod > +0.7 视为支撑强劲右侧看多信号，rsrs_mod < -0.7 视为阻力压制防守信号。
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


class RsrsTimingIndicator(BaseIndicator):
    """RSRS(18, 60) 阻力支撑相对强度副图指标。"""

    indicator_id = "rsrs"
    name = "RSRS 择时强度"
    overlay = False

    def __init__(self, reg_window: int = 18, z_window: int = 60) -> None:
        self._reg_n = max(8, int(reg_window))
        self._z_m = max(20, int(z_window))

    def compute(self, df: pl.DataFrame) -> dict[str, list[float | None]]:
        highs = df["high"].to_numpy().astype(np.float64)
        lows = df["low"].to_numpy().astype(np.float64)
        n = len(highs)
        beta = np.full(n, np.nan, dtype=np.float64)
        r2 = np.full(n, np.nan, dtype=np.float64)

        for i in range(self._reg_n - 1, n):
            x = lows[i - self._reg_n + 1 : i + 1]
            y = highs[i - self._reg_n + 1 : i + 1]
            x_mean = float(np.mean(x))
            y_mean = float(np.mean(y))
            dx = x - x_mean
            dy = y - y_mean
            var_x = float(np.sum(dx * dx))
            var_y = float(np.sum(dy * dy))
            if var_x <= 1e-12 or var_y <= 1e-12:
                continue
            cov = float(np.sum(dx * dy))
            b = cov / var_x
            beta[i] = b
            r2[i] = (cov * cov) / (var_x * var_y)

        rsrs_mod = np.full(n, np.nan, dtype=np.float64)
        rsrs_z = np.full(n, np.nan, dtype=np.float64)
        min_z_samples = min(20, self._z_m)

        for i in range(self._reg_n - 1, n):
            if np.isnan(beta[i]):
                continue
            seg = beta[max(0, i - self._z_m + 1) : i + 1]
            valid = seg[~np.isnan(seg)]
            if len(valid) < min_z_samples:
                continue
            std = float(np.std(valid, ddof=0))
            if std <= 1e-9:
                continue
            z = (beta[i] - float(np.mean(valid))) / std
            rsrs_z[i] = z
            rsrs_mod[i] = z * (r2[i] if not np.isnan(r2[i]) else 1.0)

        def _fmt(arr: np.ndarray) -> list[float | None]:
            return [None if np.isnan(v) or np.isinf(v) else round(float(v), 3) for v in arr]

        return {
            "rsrs_mod": _fmt(rsrs_mod),
            "rsrs_z": _fmt(rsrs_z),
        }


def register(manager: PluginManager) -> None:
    ind = RsrsTimingIndicator()
    manager.register(
        PluginDescriptor(
            plugin_id=ind.indicator_id,
            name=ind.name,
            category=PluginCategory.INDICATOR,
            version="1.0.0",
            builtin=False,
            description="RSRS(18,60) 阻力支撑相对强度修正标准分，捕捉右侧强支撑与阻力拐点",
            author="AlphaPulse",
            instance=ind,
        )
    )
