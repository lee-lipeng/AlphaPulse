"""有容量上限的 LRU 缓存。同键请求共享任务，宽限期内先返回已有值并后台刷新。

失效时解除旧任务与键的关联。旧调用方仍能收到原结果，后续请求只复用新任务。
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, TypeVar

from loguru import logger

T = TypeVar("T")


def _estimate_bytes(value: Any, _depth: int = 0) -> int:
    """快速估算缓存对象内存占用字节数（O(采样) 低开销，避免全量递归拖慢热路径）。"""
    if value is None or isinstance(value, (bool, int, float)):
        return 32
    if isinstance(value, (str, bytes, bytearray)):
        return sys.getsizeof(value)
    # Polars / Pandas DataFrame 走原生估算
    est_fn = getattr(value, "estimated_size", None)
    if callable(est_fn):
        try:
            return int(est_fn()) + 256
        except Exception:  # noqa: BLE001
            pass
    if _depth >= 2:
        return 256
    if isinstance(value, dict):
        n = len(value)
        if n == 0:
            return 64
        sample = list(value.items())[:8]
        avg_item = sum(
            _estimate_bytes(k, _depth + 1) + _estimate_bytes(v, _depth + 1) for k, v in sample
        ) / len(sample)
        return int(64 + avg_item * n)
    if isinstance(value, (list, tuple, set)):
        n = len(value)
        if n == 0:
            return 64
        sample = list(value)[:8]
        avg_item = sum(_estimate_bytes(v, _depth + 1) for v in sample) / len(sample)
        return int(64 + avg_item * n)
    return max(64, sys.getsizeof(value))


class CacheBackend(Protocol):
    """缓存后端统一异步契约。"""

    async def get(self, key: str) -> Any | None: ...

    async def set(self, key: str, value: Any, ttl_seconds: float = 30.0) -> None: ...

    async def delete(self, key: str) -> None: ...

    async def clear(self) -> None: ...


class MemoryTTLCache:
    """带真正 LRU、内存软上限、失效保护、SWR 与并发单飞保护的内存 TTL 缓存。"""

    def __init__(
        self,
        max_items: int = 10_000,
        max_memory_bytes: int = 256 * 1024 * 1024,
        *,
        ttl_provider: Callable[[], dict[str, float]] | None = None,
    ) -> None:
        self._ttl_provider = ttl_provider
        self._max_items = max(100, int(max_items))
        self._max_memory_bytes = max(8 * 1024 * 1024, int(max_memory_bytes))
        # key -> (fresh_until, stale_until, est_bytes, value)
        self._store: OrderedDict[str, tuple[float, float, int, Any]] = OrderedDict()
        self._approx_bytes: int = 0
        self._inflight: dict[str, asyncio.Task[Any]] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._hits: int = 0
        self._swr_hits: int = 0
        self._misses: int = 0
        self._evictions: int = 0

    def configure_limits(self, max_items: int, max_memory_mb: int) -> None:
        """热调整内存上限，缩容时先清过期条目，再按访问顺序淘汰。"""
        self._max_items = max(100, max_items)
        self._max_memory_bytes = max(8, max_memory_mb) * 1024 * 1024
        self._trim_to_limits()

    def _trim_to_limits(self, incoming: int = 0, est_bytes: int = 0) -> None:
        if (
            len(self._store) + incoming > self._max_items
            or (self._approx_bytes + est_bytes) > self._max_memory_bytes
        ):
            self._evict_expired()
            while self._store and (
                len(self._store) + incoming > self._max_items
                or (self._approx_bytes + est_bytes) > self._max_memory_bytes
            ):
                oldest_key, oldest_val = self._store.popitem(last=False)
                self._approx_bytes = max(0, self._approx_bytes - oldest_val[2])
                self._evictions += 1

    def _pop_entry(self, key: str) -> None:
        old = self._store.pop(key, None)
        if old is not None:
            self._approx_bytes = max(0, self._approx_bytes - old[2])

    async def get(self, key: str) -> Any | None:
        """读取仍处于新鲜期（Fresh TTL）的缓存值，并更新 LRU 热点顺位。"""
        entry = self._store.get(key)
        if entry is None:
            self._misses += 1
            return None
        fresh_until, stale_until, _, value = entry
        now = time.monotonic()
        if now < fresh_until:
            self._store.move_to_end(key)
            self._hits += 1
            return value
        if now >= stale_until:
            self._pop_entry(key)
        self._misses += 1
        return None

    async def get_stale(self, key: str) -> Any | None:
        """读取仍处于容灾宽限期（Stale Grace TTL）内的最近一次成功缓存快照。"""
        entry = self._store.get(key)
        if entry is None:
            return None
        _, stale_until, _, value = entry
        if time.monotonic() >= stale_until:
            self._pop_entry(key)
            return None
        self._store.move_to_end(key)
        return value

    async def set(
        self,
        key: str,
        value: Any,
        ttl_seconds: float = 30.0,
        *,
        stale_ttl_seconds: float | None = None,
        max_ttl_seconds: float | None = None,
    ) -> None:
        """写入缓存并同时设定新鲜窗口、容灾宽限窗口，超限时按 LRU 驱逐。"""
        est_bytes = _estimate_bytes(value)
        if key in self._store:
            self._pop_entry(key)

        if est_bytes > self._max_memory_bytes:
            return
        self._trim_to_limits(incoming=1, est_bytes=est_bytes)

        now = time.monotonic()
        fresh_ttl = max(0.1, float(ttl_seconds))
        if self._ttl_provider:
            overrides = self._ttl_provider()
            prefix = max((p for p in overrides if key.startswith(p)), key=len, default=None)
            if prefix:
                fresh_ttl = overrides[prefix]
        grace_ttl = (
            max(fresh_ttl, float(stale_ttl_seconds))
            if stale_ttl_seconds is not None
            else min(1800.0, max(fresh_ttl * 12.0, 300.0))
        )
        # 具有业务截止时刻的报价或决策不能被运行时前缀配置、容灾宽限延长。
        if max_ttl_seconds is not None:
            if max_ttl_seconds <= 0:
                return
            fresh_ttl = min(fresh_ttl, max_ttl_seconds)
            grace_ttl = min(grace_ttl, max_ttl_seconds)
        self._store[key] = (now + fresh_ttl, now + grace_ttl, est_bytes, value)
        self._approx_bytes += est_bytes

    def _start_flight(
        self, key: str, loader: Callable[[], Awaitable[T]], *, background: bool = False
    ) -> asyncio.Task[T]:
        """在让出事件循环前登记任务，避免并发命中旧值时创建多个后台刷新。"""
        running = self._inflight.get(key)
        if running is not None and not running.done():
            return running

        async def run() -> T:
            return await loader()

        def finish(done: asyncio.Task[T]) -> None:
            if self._inflight.get(key) is done:
                self._inflight.pop(key)
            self._tasks.discard(done)
            self._bg_tasks.discard(done)
            if not done.cancelled():
                error = done.exception()
                if background and error:
                    logger.debug(f"缓存后台刷新失败 [{key}]: {error}")

        task = asyncio.create_task(run())
        self._inflight[key] = task
        self._tasks.add(task)
        if background:
            self._bg_tasks.add(task)
        task.add_done_callback(finish)
        return task

    async def singleflight(self, key: str, loader: Callable[[], Awaitable[T]]) -> T:
        """单个调用方取消等待时，不中断其他调用方共享的任务。"""
        return await asyncio.shield(self._start_flight(key, loader))

    def refresh_in_background(self, key: str, loader: Callable[[], Awaitable[Any]]) -> None:
        """合并后台刷新，清空缓存时统一取消并等待资源释放。"""
        self._start_flight(key, loader, background=True)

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
        """Stale-While-Revalidate 智能读取（校验通过且任务未失效时才写入）。"""

        async def _load_and_cache() -> T:
            value = await loader()
            if self._inflight.get(key) is asyncio.current_task() and (
                validator is None or validator(value)
            ):
                await self.set(
                    key, value, ttl_seconds=ttl_seconds, stale_ttl_seconds=stale_ttl_seconds
                )
            return value

        if not force_refresh:
            entry = self._store.get(key)
            if entry is not None:
                fresh_until, stale_until, _, value = entry
                now = time.monotonic()
                if now < fresh_until:
                    self._store.move_to_end(key)
                    self._hits += 1
                    return value
                if now < stale_until:
                    self._store.move_to_end(key)
                    self._swr_hits += 1
                    self.refresh_in_background(key, _load_and_cache)
                    return value
                self._pop_entry(key)
            self._misses += 1

        try:
            return await self.singleflight(key, _load_and_cache)
        except Exception as exc:
            stale_fallback = await self.get_stale(key)
            if stale_fallback is not None:
                logger.debug(f"缓存刷新异常 [{key}]，自动回退最近有效热快照: {exc}")
                return stale_fallback
            raise

    async def delete(self, key: str) -> None:
        self._inflight.pop(key, None)
        self._pop_entry(key)

    async def invalidate_prefix(self, prefix: str) -> int:
        """同时解除尚未产生缓存条目的任务，只统计已删除的缓存条目。"""
        matched = [key for key in self._store if key.startswith(prefix)]
        for key in matched:
            self._pop_entry(key)
        for key in list(self._inflight):
            if key.startswith(prefix):
                self._inflight.pop(key)
        return len(matched)

    async def clear(self) -> None:
        self._store.clear()
        self._approx_bytes = 0
        self._inflight.clear()
        pending = self._tasks - {asyncio.current_task()}
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def stats(self) -> dict[str, Any]:
        """返回 L1 热缓存命中率、SWR 命中与估算内存水位。"""
        total = self._hits + self._swr_hits + self._misses
        hit_rate = round((self._hits + self._swr_hits) / total * 100.0, 1) if total > 0 else 0.0
        return {
            "entries": len(self._store),
            "max_items": self._max_items,
            "approx_memory_mb": round(self._approx_bytes / (1024 * 1024), 2),
            "max_memory_mb": round(self._max_memory_bytes / (1024 * 1024), 1),
            "inflight": len(self._inflight),
            "bg_tasks": len(self._bg_tasks),
            "hits": self._hits,
            "swr_hits": self._swr_hits,
            "misses": self._misses,
            "evictions": self._evictions,
            "hit_rate_pct": hit_rate,
        }

    def _evict_expired(self) -> None:
        now = time.monotonic()
        expired = [k for k, (_, stale_exp, _, _) in self._store.items() if now >= stale_exp]
        for k in expired:
            self._pop_entry(k)


hot_cache = MemoryTTLCache()
