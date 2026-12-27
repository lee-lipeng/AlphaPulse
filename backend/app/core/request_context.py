"""请求级共享计算上下文（RequestContext）。

用于在单次 BFF / 个股工作台 / 深度诊股 / 持仓体检请求生命周期内共享高开销数据
（如实时盘口快照、日 K 线 DataFrame、技术指标全套分析结果），通过协程单飞去重彻底消除
单次 HTTP 请求内重复拉行情、重复算技术指标 2~3 次的浪费。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

T = TypeVar("T")


class RequestContext:
    """单次请求的轻量级内存共享与单飞去重容器（随请求结束自动 GC）。"""

    def __init__(self, request_id: str = "") -> None:
        self.request_id = request_id
        self._values: dict[str, Any] = {}
        self._inflight: dict[str, asyncio.Task[Any]] = {}
        self.hit_count: int = 0
        self.load_count: int = 0

    async def get_or_load(self, key: str, loader: Callable[[], Awaitable[T]]) -> T:
        """在同一请求上下文内按 key 复用已加载对象；并发调用自动单飞合并。"""
        if key in self._values:
            self.hit_count += 1
            return self._values[key]
        task = self._inflight.get(key)
        if task is None or task.done():
            async def _run() -> T:
                try:
                    val = await loader()
                    self._values[key] = val
                    self.load_count += 1
                    return val
                finally:
                    self._inflight.pop(key, None)

            task = asyncio.create_task(_run())
            self._inflight[key] = task
        return await asyncio.shield(task)

    def put(self, key: str, value: Any) -> None:
        self._values[key] = value

    def get(self, key: str, default: Any = None) -> Any:
        return self._values.get(key, default)
