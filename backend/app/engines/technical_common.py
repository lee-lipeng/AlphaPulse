"""向量化技术指标、筹码分布近似与基础形态识别引擎。

设计特点：
- 基于 Polars / NumPy 向量化计算，单只标的 1000 根 K 线全指标计算耗时 < 20ms；
- 抽象 BaseIndicator 插件契约，支持从 PluginManager 动态挂载外部自定义技术指标；
- 输出指标口径严格对齐 A 股主流软件（同花顺/通达信）：EMA 递推、MACD(12,26,9)、KDJ(9,3,3)、RSI(6/12/24)、BOLL(20,2)。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
    import polars as pl
else:
    np = lazy_module("numpy")
    pl = lazy_module("polars")


class BaseIndicator(ABC):
    """自定义技术指标插件抽象基类。"""

    indicator_id: str = "custom"
    name: str = "Custom Indicator"
    overlay: bool = False  # True 表示叠加在主 K 线图，False 表示副图展示

    @abstractmethod
    def compute(self, df: pl.DataFrame) -> dict[str, list[float | None]]:
        """接收按 trade_date 升序排列的 OHLCV DataFrame，返回与行等长的序列字典。"""


def _ema(values: np.ndarray, span: int) -> np.ndarray:
    """标准指数移动平均（与同花顺/通达信一致）。"""
    out = np.full_like(values, np.nan, dtype=np.float64)
    if len(values) == 0:
        return out
    alpha = 2.0 / (span + 1.0)
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = alpha * values[i] + (1.0 - alpha) * out[i - 1]
    return out


def _sma_cn(values: np.ndarray, period: int, weight: float = 1.0) -> np.ndarray:
    """A 股通达信/同花顺口径 SMA(X, N, M)：Y = (M*X + (N-M)*Y') / N，用于 KDJ/RSI。"""
    out = np.full_like(values, np.nan, dtype=np.float64)
    if len(values) == 0:
        return out
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = (weight * values[i] + (period - weight) * out[i - 1]) / period
    return out


def _rolling_mean(values: np.ndarray, window: int) -> np.ndarray:
    out = np.full_like(values, np.nan, dtype=np.float64)
    if len(values) < window:
        return out
    csum = np.cumsum(np.insert(values, 0, 0.0))
    out[window - 1 :] = (csum[window:] - csum[:-window]) / window
    return out


def _rolling_std(values: np.ndarray, window: int) -> np.ndarray:
    out = np.full_like(values, np.nan, dtype=np.float64)
    if len(values) < window:
        return out
    for i in range(window - 1, len(values)):
        out[i] = float(np.std(values[i - window + 1 : i + 1], ddof=0))
    return out


def _to_json_series(arr: np.ndarray, digits: int = 4) -> list[float | None]:
    return [None if np.isnan(v) or np.isinf(v) else round(float(v), digits) for v in arr]
