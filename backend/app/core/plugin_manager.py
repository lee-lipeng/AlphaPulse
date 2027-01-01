"""微内核插件注册与外部热发现管理器。

统一管理 AlphaPulse 六大扩展点：
1. provider  —— 零付费数据源适配器插件
2. indicator —— 技术指标计算插件
3. strategy  —— 多策略选股插件
4. notifier  —— 第三方社交推送渠道插件
5. agent     —— AI 分析师智能体插件
6. tool      —— 统一 AI / MCP / OpenAPI 数据工具插件

仅审核通过的模块可在 `plugins/<category>/` 下放置 Python 模块，
并在模块内实现 `register(manager)` 函数并登记指纹后可自动发现与加载，无需改动内核代码。
"""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from loguru import logger


class PluginCategory(StrEnum):
    """系统支持的核心插件扩展点分类。"""

    PROVIDER = "providers"
    INDICATOR = "indicators"
    STRATEGY = "strategies"
    NOTIFIER = "notifiers"
    AGENT = "agents"
    TOOL = "tools"


@dataclass(slots=True)
class PluginDescriptor:
    """已注册插件的元信息描述，用于前端插件管理中心展示。"""

    plugin_id: str
    name: str
    category: PluginCategory
    version: str = "1.0.0"
    builtin: bool = True
    enabled: bool = True
    description: str = ""
    author: str = "AlphaPulse"
    instance: Any = field(default=None, repr=False)
    bundled: bool = field(default=False, init=False)

    def to_public_dict(self) -> dict[str, Any]:
        """导出供前端展示的序列化结构（剔除运行时对象引用）。"""
        return {
            "plugin_id": self.plugin_id,
            "name": self.name,
            "category": self.category.value,
            "version": self.version,
            "builtin": self.builtin,
            "enabled": self.enabled,
            "description": self.description,
            "author": self.author,
        }


class PluginManager:
    """微内核插件生命周期与注册中心。"""

    def __init__(self, trusted_hashes: tuple[str, ...] = ()) -> None:
        self.trusted_hashes = frozenset(trusted_hashes)
        self._registering_bundle = False
        self._registry: dict[PluginCategory, dict[str, PluginDescriptor]] = {
            cat: {} for cat in PluginCategory
        }
        self._load_errors: list[dict[str, str]] = []

    def get_load_errors(self) -> list[dict[str, str]]:
        """返回最近一次扫描/热重载外部插件时捕获的加载异常清单。"""
        return [dict(item) for item in self._load_errors]

    def register(self, descriptor: PluginDescriptor) -> None:
        """注册插件实例（阻止外部插件覆盖内置核心插件）。"""
        existing = self._registry[descriptor.category].get(descriptor.plugin_id)
        if existing is not None and existing.builtin and not descriptor.builtin:
            raise ValueError(
                f"外部插件禁止覆盖内置核心插件 [{descriptor.category.value}:{descriptor.plugin_id}]"
            )
        descriptor.bundled = self._registering_bundle
        self._registry[descriptor.category][descriptor.plugin_id] = descriptor
        logger.info(
            f"插件已注册 [{descriptor.category.value}] {descriptor.plugin_id} "
            f"(v{descriptor.version}, builtin={descriptor.builtin})"
        )

    def get(self, category: PluginCategory, plugin_id: str) -> PluginDescriptor | None:
        """按分类与 ID 获取插件描述。"""
        return self._registry[category].get(plugin_id)

    def list_by_category(
        self, category: PluginCategory, enabled_only: bool = False
    ) -> list[PluginDescriptor]:
        """列出指定扩展点下的全部插件。"""
        items = list(self._registry[category].values())
        if enabled_only:
            return [item for item in items if item.enabled]
        return items

    def list_all(self) -> list[dict[str, Any]]:
        """导出全量插件状态清单。"""
        result: list[dict[str, Any]] = []
        for cat in PluginCategory:
            for desc in self._registry[cat].values():
                result.append(desc.to_public_dict())
        return result

    def set_enabled(self, category: PluginCategory, plugin_id: str, enabled: bool) -> bool:
        """动态启用或禁用插件。"""
        desc = self.get(category, plugin_id)
        if not desc:
            return False
        desc.enabled = enabled
        return True

    def discover_external_plugins(
        self,
        plugins_root: Path,
        *,
        fallback_roots: Sequence[Path] = (),
    ) -> int:
        """扫描插件目录动态加载外部及随包官方插件（`plugins_root` 同名文件优先覆盖 `fallback_roots`）。"""
        loaded = 0
        self._load_errors = []

        # 按“回退随包目录 -> 用户主插件目录”顺序构建最终待加载清单，确保同名文件仅执行一次且用户目录优先
        ordered_roots: list[Path] = []
        seen_resolved: set[Path] = set()
        for root in (*fallback_roots, plugins_root):
            if not root.exists():
                continue
            resolved = root.resolve()
            if resolved in seen_resolved:
                continue
            seen_resolved.add(resolved)
            ordered_roots.append(root)

        if not ordered_roots:
            return 0

        for cat in PluginCategory:
            merged_files: dict[str, tuple[Path, bytes, bool]] = {}
            for root in ordered_roots:
                cat_dir = root / cat.value
                if not cat_dir.exists():
                    continue
                for py_file in sorted(cat_dir.glob("*.py")):
                    if py_file.name.startswith("_"):
                        continue
                    # 未获授权的 Python 模块在导入阶段就可能产生副作用。
                    if py_file.is_symlink() or not py_file.resolve().is_relative_to(root.resolve()):
                        continue
                    payload = py_file.read_bytes()
                    digest = hashlib.sha256(payload.replace(b"\r\n", b"\n")).hexdigest()
                    from app.core.bundled_plugins import BUNDLED
                    bundled = BUNDLED.get(f"{cat.value}/{py_file.name}") == digest
                    if digest not in self.trusted_hashes and not bundled:
                        self._load_errors.append({"category": cat.value, "file": py_file.name,
                                                  "error": "未受信任的插件，未执行"})
                        continue
                    merged_files[py_file.name] = py_file, payload, bundled

            for filename in sorted(merged_files):
                py_file, payload, bundled = merged_files[filename]
                try:
                    module_name = f"alphapulse_ext_{cat.value}_{py_file.stem}"
                    sys.modules.pop(module_name, None)
                    spec = importlib.util.spec_from_file_location(module_name, py_file)
                    if spec is None or spec.loader is None:
                        continue
                    module = importlib.util.module_from_spec(spec)
                    sys.modules[module_name] = module
                    exec(compile(payload, str(py_file), "exec"), module.__dict__)
                    register_fn = getattr(module, "register", None) or getattr(
                        module, "register_plugin", None
                    )
                    if callable(register_fn):
                        # 只有经随包清单核验的内容可获得额外的只读上下文，不能凭作者或文件名判断。
                        self._registering_bundle = bundled
                        try:
                            register_fn(self)
                        finally:
                            self._registering_bundle = False
                        loaded += 1
                    else:
                        msg = "未定义 register(manager) 入口函数"
                        self._load_errors.append(
                            {"category": cat.value, "file": py_file.name, "error": msg}
                        )
                        logger.warning(f"跳过外部插件 {py_file}：{msg}")
                except Exception as exc:  # noqa: BLE001
                    err_str = f"{type(exc).__name__}: {exc}"
                    self._load_errors.append(
                        {"category": cat.value, "file": py_file.name, "error": err_str}
                    )
                    logger.error(f"加载外部插件失败 [{py_file}]: {err_str}")
        return loaded

    def reload_external_plugins(
        self,
        plugins_root: Path,
        *,
        fallback_roots: Sequence[Path] = (),
    ) -> dict[str, Any]:
        """热重载外部插件目录：保留用户启停状态，返回旧外部实例供调用方安全关闭资源。"""
        previous = self._registry
        self._registry = {cat: entries.copy() for cat, entries in previous.items()}
        saved_enabled: dict[tuple[PluginCategory, str], bool] = {}
        old_instances: list[Any] = []
        removed = 0
        for cat in PluginCategory:
            cat_map = self._registry[cat]
            ext_ids = [pid for pid, desc in cat_map.items() if not desc.builtin]
            for pid in ext_ids:
                saved_enabled[(cat, pid)] = cat_map[pid].enabled
                if cat_map[pid].instance is not None:
                    old_instances.append(cat_map[pid].instance)
                del cat_map[pid]
                removed += 1

        loaded = self.discover_external_plugins(plugins_root, fallback_roots=fallback_roots)
        if self._load_errors:
            self._registry = previous
            return {"loaded": 0, "removed": 0, "total": len(self.list_all()),
                    "load_errors": self.get_load_errors(), "_old_instances": []}
        for (cat, pid), was_enabled in saved_enabled.items():
            desc = self.get(cat, pid)
            if desc is not None and not desc.builtin:
                desc.enabled = was_enabled

        return {
            "loaded": loaded,
            "removed": removed,
            "total": len(self.list_all()),
            "load_errors": self.get_load_errors(),
            "_old_instances": old_instances,
        }


plugin_manager = PluginManager()
