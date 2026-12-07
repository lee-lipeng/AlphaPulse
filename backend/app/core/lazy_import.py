"""轻量级延迟模块代理（加速桌面端与 CLI 冷启动）。

在模块顶层替代重型科学计算库（如 `polars`、`numpy`）的立即导入，
保持原有 `pl.*` / `np.*` 调用方式不变；仅在首次实际访问属性时线程安全地加载真实模块并缓存。
"""

from __future__ import annotations

import importlib
import threading
from types import ModuleType
from typing import Any

_LOAD_LOCK = threading.Lock()


class LazyModule:
    """按需加载的线程安全模块代理对象。"""

    __slots__ = ("_name", "_mod")

    def __init__(self, name: str) -> None:
        self._name = name
        self._mod: ModuleType | None = None

    def _load(self) -> ModuleType:
        mod = self._mod
        if mod is not None:
            return mod
        with _LOAD_LOCK:
            mod = self._mod
            if mod is None:
                mod = importlib.import_module(self._name)
                self._mod = mod
            return mod

    def __getattr__(self, item: str) -> Any:
        return getattr(self._load(), item)

    def __repr__(self) -> str:
        status = "loaded" if self._mod is not None else "lazy"
        return f"<LazyModule {self._name!r} ({status})>"


def lazy_module(name: str) -> Any:
    """返回指定模块的按需加载代理对象。"""
    return LazyModule(name)
