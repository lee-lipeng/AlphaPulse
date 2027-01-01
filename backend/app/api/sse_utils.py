"""SSE 流式事件 RFC 8259 安全 JSON 序列化工具。

用于消除量化/估值/衍生品计算在停牌、次新或除零边界下产出的 `NaN` / `Inf` / `-Inf`
及 numpy 标量导致的非法 JSON 帧（前端 `JSON.parse` 抛错静默丢帧）。
"""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import AsyncIterator, Mapping
from decimal import Decimal
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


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


class SanitizedJSONResponse(JSONResponse):
    """全局 RFC 8259 安全 JSON 响应类，根除 NaN/Inf 及 NumPy 标量引发的 500 序列化异常。"""

    def render(self, content: Any) -> bytes:
        return safe_json_dumps(content).encode("utf-8")


async def sse_stream_with_heartbeat(
    source: AsyncIterator[str],
    *,
    request: Request | None = None,
    heartbeat_interval: float = 15.0,
) -> AsyncIterator[str]:
    """为任意 SSE 生成器注入周期 `: ping` 保活帧与客户端断连自动取消保护。"""
    iterator = source.__aiter__()
    shutdown = getattr(request.state, "managed_shutdown", None) if request is not None else None
    closing = asyncio.create_task(shutdown.wait()) if shutdown is not None else None
    pending: asyncio.Task[str] | None = None
    try:
        while True:
            if shutdown is not None and shutdown.is_set():
                break
            if request is not None and await request.is_disconnected():
                break
            if pending is None:
                pending = asyncio.create_task(iterator.__anext__())
            done, _ = await asyncio.wait(
                {pending, closing} if closing is not None else {pending},
                timeout=max(3.0, float(heartbeat_interval)), return_when=asyncio.FIRST_COMPLETED,
            )
            if closing in done:
                break
            if not done:
                yield ": ping\n\n"
                continue
            try:
                chunk = pending.result()
            except StopAsyncIteration:
                pending = None
                break
            pending = None
            yield chunk
    finally:
        tasks = [task for task in (closing, pending) if task is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        aclose = getattr(iterator, "aclose", None)
        if callable(aclose):
            try:
                await aclose()
            except Exception:  # noqa: BLE001
                pass
