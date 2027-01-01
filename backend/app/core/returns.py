"""统一信号、候选和研报的复权收益口径，缺失或异常价格不产生兑现标签。"""

import math
from typing import TypeGuard


def positive_price(value: float | None) -> TypeGuard[float]:
    """价格和复权因子须为有限正数。"""
    return value is not None and math.isfinite(value) and value > 0


def valid_return(value: float | None) -> TypeGuard[float]:
    """零价会产生伪造的 -100% 收益，不能计入开仓信号的兑现结果。"""
    return value is not None and math.isfinite(value) and value > -100


def adjusted_return_pct(
    reference: float | None, base_factor: float | None, price: float | None, factor: float | None,
) -> float | None:
    if not positive_price(reference) or not positive_price(base_factor):
        return None
    if not positive_price(price) or not positive_price(factor):
        return None
    base = reference * base_factor
    if not positive_price(base):
        return None
    change = round((price * factor / base - 1) * 100, 2)
    return change if valid_return(change) else None
