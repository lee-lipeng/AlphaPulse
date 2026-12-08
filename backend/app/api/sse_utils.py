"""SSE 流式事件 RFC 8259 安全 JSON 序列化工具。

用于消除量化/估值/衍生品计算在停牌、次新或除零边界下产出的 `NaN` / `Inf` / `-Inf`
及 numpy 标量导致的非法 JSON 帧（前端 `JSON.parse` 抛错静默丢帧）。
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from decimal import Decimal
from typing import Any


def sanitize_json_value(obj: Any) -> Any:
    """递归将非有限浮点数（NaN/Inf/-Inf）转为 None，并将 numpy 标量/数组还原为 Python 原生类型。"""
    if obj is None or isinstance(obj, (str, bool, int)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, Decimal):
        return float(obj) if obj.is_finite() else None
    if isinstance(obj, Mapping):
        return {
            (k if isinstance(k, str) else str(k)): sanitize_json_value(v)
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [sanitize_json_value(v) for v in obj]

    mod_name = type(obj).__module__
    if mod_name.startswith("numpy"):
        if hasattr(obj, "item") and callable(obj.item):
            try:
                return sanitize_json_value(obj.item())
            except Exception:  # noqa: BLE001
                pass
        if hasattr(obj, "tolist") and callable(obj.tolist):
            try:
                return sanitize_json_value(obj.tolist())
            except Exception:  # noqa: BLE001
                pass

    return obj


def safe_json_dumps(payload: Any) -> str:
    """将任意事件载荷清洗后序列化为严格符合 RFC 8259 的单行 JSON 字符串。"""
    cleaned = sanitize_json_value(payload)
    return json.dumps(cleaned, ensure_ascii=False, allow_nan=False, default=str)
