"""L1 双层热缓存与并发单飞（Singleflight + Stale-While-Revalidate）抽象层。

核心能力：
1. 双窗口过期（Fresh TTL + Stale Grace TTL）：
   - 新鲜期内 0.1ms 直接命中返回；
   - 刚过新鲜期但在宽限容灾期内，支持 Stale-While-Revalidate（立即返回上次真实快照 + 后台静默单飞刷新），
     并在极端断网/上游限流时由 `get_stale` 提供最后已知真实快照兜底，彻底消除前端长时间转圈超时；
2. Singleflight 请求合并：
   - 同一缓存键若有多个并发协程同时拉取，自动合并为单次上游调用并共享结果，防止缓存击穿惊群。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, TypeVar

from loguru import logger

T = TypeVar("T")


class CacheBackend(Protocol):
    """缓存后端统一异步契约。"""

    async def get(self, key: str) -> Any | None: ...

    async def set(self, key: str, value: Any, ttl_seconds: float = 30.0) -> None: ...

    async def delete(self, key: str) -> None: ...

    async def clear(self) -> None: ...


class MemoryTTLCache:
    """带惰性过期、容灾宽限期（SWR）与并发单飞保护的内存 TTL 缓存。"""

    def __init__(self, max_items: int = 10_000) -> None:
        self._max_items = max_items
        # key -> (fresh_until, stale_until, value)
        self._store: dict[str, tuple[float, float, Any]] = {}
        self._inflight: dict[str, asyncio.Task[Any]] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._hits: int = 0
        self._misses: int = 0

    async def get(self, key: str) -> Any | None:
        """读取仍处于新鲜期（Fresh TTL）的缓存值。"""
        entry = self._store.get(key)
        if entry is None:
            self._misses += 1
            return None
        fresh_until, stale_until, value = entry
        now = time.monotonic()
        if now < fresh_until:
            self._hits += 1
            return value
        if now >= stale_until:
            self._store.pop(key, None)
        self._misses += 1
        return None

    async def get_stale(self, key: str) -> Any | None:
        """读取仍处于容灾宽限期（Stale Grace TTL）内的最近一次成功缓存快照。"""
        entry = self._store.get(key)
        if entry is None:
            return None
        _, stale_until, value = entry
        if time.monotonic() >= stale_until:
            self._store.pop(key, None)
            return None
        return value

    async def set(
        self,
        key: str,
        value: Any,
        ttl_seconds: float = 30.0,
        *,
        stale_ttl_seconds: float | None = None,
    ) -> None:
        """写入缓存并同时设定新鲜窗口与容灾宽限窗口。"""
        if len(self._store) >= self._max_items:
            self._evict_expired()
            if len(self._store) >= self._max_items:
                drop_count = max(1, self._max_items // 10)
                for k in list(self._store.keys())[:drop_count]:
                    self._store.pop(k, None)
        now = time.monotonic()
        fresh_ttl = max(0.1, float(ttl_seconds))
        grace_ttl = (
            max(fresh_ttl, float(stale_ttl_seconds))
            if stale_ttl_seconds is not None
            else min(1800.0, max(fresh_ttl * 12.0, 300.0))
        )
        self._store[key] = (now + fresh_ttl, now + grace_ttl, value)

    async def singleflight(self, key: str, loader: Callable[[], Awaitable[T]]) -> T:
        """合并并发重复请求：同一时刻同一 key 仅向外部发起一次调用。"""
        task = self._inflight.get(key)
        if task is None or task.done():
            async def _runner() -> T:
                try:
                    return await loader()
                finally:
                    self._inflight.pop(key, None)

            task = asyncio.create_task(_runner())
            self._inflight[key] = task
        return await asyncio.shield(task)

    async def get_or_swr(
        self,
        key: str,
        loader: Callable[[], Awaitable[T]],
        *,
        ttl_seconds: float = 30.0,
        stale_ttl_seconds: float | None = None,
        force_refresh: bool = False,
        validator: Callable[[T], bool] | None = None,
    ) -> T:
        """Stale-While-Revalidate 智能读取：
        - 新鲜命中：立即返回；
        - 宽限命中（非强制刷新）：立即返回热快照，并在后台异步单飞更新；
        - 冷未命中或强制刷新：单飞拉取并缓存；若拉取异常且存在宽限快照，回退返回宽限快照。
        """
        if not force_refresh:
            fresh = await self.get(key)
            if fresh is not None:
                return fresh

            stale = await self.get_stale(key)
            if stale is not None:
                self._trigger_background_refresh(
                    key, loader, ttl_seconds=ttl_seconds, stale_ttl_seconds=stale_ttl_seconds, validator=validator
                )
                return stale

        try:
            val = await self.singleflight(key, loader)
            if validator is None or validator(val):
                await self.set(key, val, ttl_seconds=ttl_seconds, stale_ttl_seconds=stale_ttl_seconds)
            return val
        except Exception as exc:
            stale_fallback = await self.get_stale(key)
            if stale_fallback is not None:
                logger.debug(f"缓存刷新异常 [{key}]，自动回退最近有效热快照: {exc}")
                return stale_fallback
            raise

    def _trigger_background_refresh(
        self,
        key: str,
        loader: Callable[[], Awaitable[T]],
        *,
        ttl_seconds: float,
        stale_ttl_seconds: float | None,
        validator: Callable[[T], bool] | None,
    ) -> None:
        if key in self._inflight and not self._inflight[key].done():
            return

        async def _bg() -> None:
            try:
                val = await self.singleflight(key, loader)
                if validator is None or validator(val):
                    await self.set(
                        key, val, ttl_seconds=ttl_seconds, stale_ttl_seconds=stale_ttl_seconds
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"SWR 后台静默保鲜跳过 [{key}]: {exc}")

        bg_task = asyncio.create_task(_bg())
        self._bg_tasks.add(bg_task)
        bg_task.add_done_callback(self._bg_tasks.discard)

    async def delete(self, key: str) -> None:
        self._store.pop(key, None)

    async def invalidate_prefix(self, prefix: str) -> int:
        """按前缀批量失效缓存键，返回移除数量。"""
        matched = [k for k in self._store if k.startswith(prefix)]
        for k in matched:
            self._store.pop(k, None)
        return len(matched)

    async def clear(self) -> None:
        self._store.clear()
        for t in list(self._bg_tasks):
            if not t.done():
                t.cancel()
        self._bg_tasks.clear()
        for t in list(self._inflight.values()):
            if not t.done():
                t.cancel()
        self._inflight.clear()

    def stats(self) -> dict[str, Any]:
        """返回 L1 热缓存命中率与容量诊断指标。"""
        total = self._hits + self._misses
        hit_rate = round(self._hits / total * 100.0, 1) if total > 0 else 0.0
        return {
            "entries": len(self._store),
            "max_items": self._max_items,
            "inflight": len(self._inflight),
            "bg_tasks": len(self._bg_tasks),
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate_pct": hit_rate,
        }

    def _evict_expired(self) -> None:
        now = time.monotonic()
        expired = [k for k, (_, stale_exp, _) in self._store.items() if now >= stale_exp]
        for k in expired:
            self._store.pop(k, None)


hot_cache = MemoryTTLCache()
