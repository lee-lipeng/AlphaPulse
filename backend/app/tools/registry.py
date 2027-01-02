"""统一操作注册与请求合并。"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from loguru import logger

from app.core.calendar import CN_TZ
from app.core.plugin_manager import PluginCategory
from app.operations.scope import public_only
from app.tools.base import BaseDataTool, ToolDefinition, ToolExecutionResult

if TYPE_CHECKING:
    from app.container import AppContainer


class AlphaPulseToolRegistry:
    """统一数据工具注册表与执行调度引擎。"""

    def __init__(self, container: AppContainer) -> None:
        self._c = container
        self._builtin_tools: dict[str, ToolDefinition] = {}
        self._inflight: dict[str, asyncio.Task[ToolExecutionResult]] = {}
        self._plugins: dict[str, tuple[BaseDataTool, ToolDefinition]] = {}
        self._conflicts: set[tuple[str, str]] = set()
        self._metrics: dict[str, dict[str, Any]] = {}

    def register(self, definition: ToolDefinition) -> None:
        """注册一个内置或动态数据工具（同名覆盖，支持热更新）。"""
        if definition.name in self._builtin_tools:
            raise ValueError(f"重复操作 {definition.name}")
        self._builtin_tools[definition.name] = definition

    def unregister(self, name: str) -> bool:
        """注销指定工具。"""
        return self._builtin_tools.pop(name, None) is not None

    def _collect_all_definitions(self) -> dict[str, ToolDefinition]:
        """合并内置工具与 PluginManager 中处于启用状态的 `PluginCategory.TOOL` 外部插件工具。"""
        merged: dict[str, ToolDefinition] = dict(self._builtin_tools)
        active: dict[str, tuple[BaseDataTool, ToolDefinition]] = {}
        conflicts: set[tuple[str, str]] = set()
        pm = getattr(self._c, "plugin_manager", None)
        if pm is not None:
            for desc in pm.list_by_category(PluginCategory.TOOL, enabled_only=True):
                inst = desc.instance
                try:
                    if not isinstance(inst, BaseDataTool) or not inst.read_only:
                        continue
                    key = inst.tool_name
                    if key in merged:
                        conflict = (desc.plugin_id, key)
                        if conflict not in self._conflicts:
                            logger.warning(f"跳过同名数据工具 [{desc.plugin_id}]: {key}")
                        conflicts.add(conflict)
                        continue
                    cached = self._plugins.get(key)
                    if cached is None or cached[0] is not inst:
                        cached = inst, inst.to_definition(bundled=desc.bundled)
                    active[key] = cached
                    merged[key] = cached[1]
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"跳过无效外部工具插件 [{desc.plugin_id}]: {exc}")
        self._plugins = active
        self._conflicts = conflicts
        return merged

    def list_definitions(
        self,
        *,
        category: str | None = None,
        page: str | None = None,
        tag: str | None = None,
    ) -> list[ToolDefinition]:
        """按分类、页面或标签筛选当前全部可用工具定义。"""
        items = list(self._collect_all_definitions().values())
        if category and category.upper() != "ALL":
            cat_low = category.strip().lower()
            items = [t for t in items if t.category.lower() == cat_low]
        if page and page.upper() != "ALL":
            items = [t for t in items if page in t.pages or t.category == page]
        if tag:
            tag_low = tag.strip().lower()
            items = [t for t in items if any(tag_low == tg.lower() for tg in t.tags)]
        return items

    def get_definition(self, name: str) -> ToolDefinition | None:
        """按名称获取已注册的可用工具定义。"""
        return self._collect_all_definitions().get(name)

    def data_catalog(
        self, *, interactive: bool = False, extension_access: bool = False,
        category: str | None = None, page: str | None = None, tag: str | None = None,
    ) -> list[ToolDefinition]:
        """从同一批启用的定义生成各通道的可见目录，不跨请求缓存授权结果。"""
        return [
            t for t in self.list_definitions(category=category, page=page, tag=tag)
            if t.data_readable and (
                t.mcp_readable or (extension_access if t.gateway_readable else interactive)
            )
        ]

    def to_mcp_tools(self, *, include_mutations: bool = False) -> list[dict[str, Any]]:
        """导出供 MCP `tools/list` 使用的工具列表（默认隔离策略变更提案工具以保护外部边界）。"""
        return [
            t.to_mcp_tool()
            for t in self.data_catalog(interactive=False, extension_access=False)
        ]

    def to_openai_tools(
        self, *, category: str | None = None, page: str | None = None
    ) -> list[dict[str, Any]]:
        """导出供 OpenAI / LiteLLM Function Calling 使用的标准 `tools` 数组。"""
        return [t.to_openai_tool() for t in self.data_catalog(category=category, page=page)]

    def to_catalog_items(
        self,
        *,
        category: str | None = None,
        page: str | None = None,
        tag: str | None = None,
    ) -> list[dict[str, Any]]:
        """导出公开只读工具目录（含分类、适用页面与标签）。"""
        return [
            t.to_catalog_dict()
            for t in self.data_catalog(category=category, page=page, tag=tag)
        ]

    def _record_metric(
        self,
        tool_name: str,
        *,
        ok: bool,
        duration_ms: int,
        coalesced: bool = False,
    ) -> None:
        m = self._metrics.get(tool_name)
        if m is None:
            m = {
                "calls": 0,
                "ok_count": 0,
                "error_count": 0,
                "coalesced_count": 0,
                "total_duration_ms": 0,
                "last_duration_ms": 0,
                "last_ok": True,
                "last_called_at": "",
            }
            self._metrics[tool_name] = m
        m["calls"] += 1
        if ok:
            m["ok_count"] += 1
        else:
            m["error_count"] += 1
        if coalesced:
            m["coalesced_count"] += 1
        m["total_duration_ms"] += max(0, int(duration_ms))
        m["last_duration_ms"] = max(0, int(duration_ms))
        m["last_ok"] = ok
        m["last_called_at"] = datetime.now(CN_TZ).strftime("%H:%M:%S")

    def get_runtime_stats(self) -> dict[str, Any]:
        """返回统一工具网关运行期调用遥测（总次数、单飞合并数、工具级均耗与最近耗时）。"""
        total_calls = 0
        ok_calls = 0
        error_calls = 0
        coalesced_calls = 0
        total_ms = 0
        by_tool: dict[str, dict[str, Any]] = {}
        for tname, m in self._metrics.items():
            c = int(m["calls"])
            total_calls += c
            ok_calls += int(m["ok_count"])
            error_calls += int(m["error_count"])
            coalesced_calls += int(m["coalesced_count"])
            total_ms += int(m["total_duration_ms"])
            by_tool[tname] = {
                "calls": c,
                "ok_count": int(m["ok_count"]),
                "error_count": int(m["error_count"]),
                "coalesced_count": int(m["coalesced_count"]),
                "avg_duration_ms": round(m["total_duration_ms"] / c, 1) if c else 0.0,
                "last_duration_ms": int(m["last_duration_ms"]),
                "last_ok": bool(m["last_ok"]),
                "last_called_at": str(m["last_called_at"]),
            }
        return {
            "total_calls": total_calls,
            "ok_calls": ok_calls,
            "error_calls": error_calls,
            "coalesced_calls": coalesced_calls,
            "avg_duration_ms": round(total_ms / total_calls, 1) if total_calls else 0.0,
            "by_tool": by_tool,
        }

    async def _run_definition(
        self, defn: ToolDefinition, args: dict[str, Any], timeout: float
    ) -> ToolExecutionResult:
        t0 = time.perf_counter()
        try:
            raw_data = await asyncio.wait_for(defn.handler(self._c, args), timeout=timeout)
            data = raw_data if isinstance(raw_data, dict) else {"value": raw_data}
            duration_ms = int((time.perf_counter() - t0) * 1000)
            summary = ""
            if defn.summarizer is not None:
                try:
                    summary = defn.summarizer(data)
                except Exception:  # noqa: BLE001
                    summary = ""
            if not summary:
                summary = "已生成草案，等待确认" if isinstance(data,dict) and "action_card" in data else f"{defn.label} 查询完成"
            return ToolExecutionResult(
                tool=defn.name,
                label=defn.label,
                ok=True,
                duration_ms=duration_ms,
                data=data,
                summary=summary,
                arguments=args,
            )
        except TimeoutError:
            duration_ms = int((time.perf_counter() - t0) * 1000)
            logger.warning(f"数据工具执行超时 [{defn.name}] ({timeout:.1f}s)")
            return ToolExecutionResult(
                tool=defn.name,
                label=defn.label,
                ok=False,
                duration_ms=duration_ms,
                error=f"工具 {defn.label} 查询超时（>{timeout:.0f}s）",
                arguments=args,
            )
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.perf_counter() - t0) * 1000)
            logger.warning(f"数据工具执行异常 [{defn.name}]: {exc}")
            error = "数据暂不可用，请检查参数或数据状态"
            if isinstance(exc, HTTPException) and exc.status_code < 500:
                # 业务层可能把上游异常包装成 4xx，原始消息只留在终端。
                error = "请检查查询参数或数据范围" if public_only.get() else exc.detail
            return ToolExecutionResult(
                tool=defn.name,
                label=defn.label,
                ok=False,
                duration_ms=duration_ms,
                error=error,
                arguments=args,
            )

    async def execute_public(
        self,
        definition: ToolDefinition,
        arguments: dict[str, Any],
        *,
        timeout_override: float | None = None,
    ) -> ToolExecutionResult:
        """桌面试调也按外部身份执行，不能复用同一会话内助手的私有结果。"""
        if not definition.gateway_readable:
            raise HTTPException(403, "未知或未授权的开放数据工具")
        token = public_only.set(True)
        try:
            return await self.execute(
                definition.name, arguments, timeout_override=timeout_override, expected=definition
            )
        finally:
            public_only.reset(token)

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout_override: float | None = None,
        expected: ToolDefinition | None = None,
    ) -> ToolExecutionResult:
        """安全执行指定工具，对只读工具自动启用并发单飞合并（Singleflight）并记录运行遥测。"""
        args = arguments if isinstance(arguments, dict) else {}
        defn = self.get_definition(name)
        # 授权与实际执行之间可能隔着助手并发调度或批量限流，不能把原授权移交同名新插件。
        if expected is not None and defn is not expected:
            return ToolExecutionResult(
                tool=name, label=expected.label, ok=False, duration_ms=0,
                error="工具已变更，请刷新目录后重试", arguments=args,
            )
        if defn is None:
            return ToolExecutionResult(
                tool=name,
                label=name,
                ok=False,
                duration_ms=0,
                error=f"未知或未启用的数据工具: {name}",
                arguments=args,
            )

        timeout = float(timeout_override or defn.timeout_sec or 25.0)

        # 对只读工具按 (tool_name, canonical_args) 合并并发重复请求，防止 MCP / REST Batch 惊群打穿透上游
        if defn.read_only and defn.access_level == "read_only":
            try:
                canon_args = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
            except Exception:  # noqa: BLE001
                canon_args = str(args)
            from app.operations.actions import current_owner
            sf_key = f"{public_only.get()}:{current_owner.get()}:{id(defn)}:{defn.name}:{canon_args}"
            existing = self._inflight.get(sf_key)
            if existing is not None and not existing.done():
                t_wait = time.perf_counter()
                try:
                    shared_res = await asyncio.wait_for(asyncio.shield(existing), timeout=timeout)
                    wait_ms = int((time.perf_counter() - t_wait) * 1000)
                    self._record_metric(
                        defn.name, ok=shared_res.ok, duration_ms=wait_ms, coalesced=True
                    )
                    return shared_res
                except TimeoutError:
                    wait_ms = int((time.perf_counter() - t_wait) * 1000)
                    self._record_metric(defn.name, ok=False, duration_ms=wait_ms, coalesced=True)
                    return ToolExecutionResult(
                        tool=defn.name,
                        label=defn.label,
                        ok=False,
                        duration_ms=wait_ms,
                        error=f"工具 {defn.label} 查询超时（>{timeout:.0f}s）",
                        arguments=args,
                    )

            inner_timeout = max(timeout, float(defn.timeout_sec or 25.0))

            async def _leader() -> ToolExecutionResult:
                try:
                    return await self._run_definition(defn, args, inner_timeout)
                finally:
                    self._inflight.pop(sf_key, None)

            task = asyncio.create_task(_leader())
            self._inflight[sf_key] = task
            t_wait = time.perf_counter()
            try:
                res = await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
            except TimeoutError:
                wait_ms = int((time.perf_counter() - t_wait) * 1000)
                self._record_metric(defn.name, ok=False, duration_ms=wait_ms)
                return ToolExecutionResult(
                    tool=defn.name,
                    label=defn.label,
                    ok=False,
                    duration_ms=wait_ms,
                    error=f"工具 {defn.label} 查询超时（>{timeout:.0f}s）",
                    arguments=args,
                )
            self._record_metric(defn.name, ok=res.ok, duration_ms=res.duration_ms)
            return res

        res = await self._run_definition(defn, args, timeout)
        self._record_metric(defn.name, ok=res.ok, duration_ms=res.duration_ms)
        return res

    async def execute_batch(
        self,
        calls: list[dict[str, Any]],
        *,
        max_concurrency: int = 6,
        authorized: dict[str, ToolDefinition] | None = None,
    ) -> list[ToolExecutionResult]:
        """并发批量执行多个工具调用（带并发上限保护）。"""
        if not calls:
            return []
        sem = asyncio.Semaphore(max(1, min(max_concurrency, 12)))

        async def _run_one(item: dict[str, Any]) -> ToolExecutionResult:
            tool_name = str(item.get("tool") or item.get("name") or "").strip()
            tool_args = item.get("arguments")
            async with sem:
                args = tool_args if isinstance(tool_args, dict) else {}
                if authorized is not None:
                    return await self.execute_public(authorized[tool_name], args)
                return await self.execute(tool_name, args)

        return list(await asyncio.gather(*[_run_one(c) for c in calls]))
