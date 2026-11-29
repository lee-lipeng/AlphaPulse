"""异步领域事件总线（Event Bus）。

用于解耦行情采集、异动引擎、策略命中、社交推送与 WebSocket 实时广播：
发布方无需感知订阅方，单个订阅者异常不影响其他监听链路。
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from loguru import logger

from app.core.calendar import CN_TZ

EventHandler = Callable[["DomainEvent"], Awaitable[None]]


@dataclass(slots=True)
class DomainEvent:
    """标准领域事件封装。"""

    topic: str
    payload: dict[str, Any]
    source: str = "system"
    timestamp: datetime = field(default_factory=lambda: datetime.now(CN_TZ))


class EventBus:
    """基于内存 AsyncIO 的发布-订阅事件总线，支持精确主题与前缀通配符（如 `market.*`）。"""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)

    def subscribe(self, topic_pattern: str, handler: EventHandler) -> None:
        """订阅指定主题或通配符主题。"""
        if handler not in self._subscribers[topic_pattern]:
            self._subscribers[topic_pattern].append(handler)

    def unsubscribe(self, topic_pattern: str, handler: EventHandler) -> None:
        """取消订阅。"""
        handlers = self._subscribers.get(topic_pattern)
        if handlers and handler in handlers:
            handlers.remove(handler)

    async def publish(self, event: DomainEvent) -> None:
        """并发分发事件至所有匹配订阅者，隔离单点异常。"""
        matched: list[EventHandler] = []
        for pattern, handlers in self._subscribers.items():
            if self._matches(pattern, event.topic):
                matched.extend(handlers)

        if not matched:
            return

        async def _invoke(fn: EventHandler) -> None:
            try:
                await fn(event)
            except Exception as exc:  # noqa: BLE001
                logger.exception(f"事件处理器执行异常 [topic={event.topic}]: {exc}")

        await asyncio.gather(*(_invoke(fn) for fn in matched))

    @staticmethod
    def _matches(pattern: str, topic: str) -> bool:
        """支持 `*` 全局订阅与 `prefix.*` 前缀匹配。"""
        if pattern == "*" or pattern == topic:
            return True
        if pattern.endswith(".*"):
            prefix = pattern[:-1]
            return topic.startswith(prefix)
        return False


event_bus = EventBus()
