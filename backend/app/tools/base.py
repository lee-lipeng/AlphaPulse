"""AlphaPulse 统一数据工具（Tool）抽象契约、结果结构与智能压缩序列化器。

设计原则（单一事实源）：
- 所有面向 AI Function Calling、对外 MCP Server、以及 Open REST Tool Gateway (`/api/v1/tools/*`) 的数据能力
  均统一用 `ToolDefinition` 描述，避免重复维护多套 Schema 与调用分发逻辑；
- 第三方开发者可通过继承 `BaseDataTool` 并在 `plugins/tools/*.py` 中以 `PluginCategory.TOOL` 注册，
  零改动即可同时接入内部 AI 助手、外部 MCP 客户端与 REST 工具网关。
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Literal

ToolAccessLevel = Literal["read_only", "sandbox_simulate", "propose_mutation"]

if TYPE_CHECKING:
    from app.container import AppContainer

ToolHandler = Callable[["AppContainer", dict[str, Any]], Awaitable[dict[str, Any]]]
ToolSummarizer = Callable[[dict[str, Any]], str]


@dataclass(slots=True)
class ToolDefinition:
    """统一数据工具元数据与执行契约。"""

    name: str
    label: str
    category: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler
    pages: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    read_only: bool = True
    access_level: ToolAccessLevel = "read_only"
    timeout_sec: float = 25.0
    summarizer: ToolSummarizer | None = None
    builtin: bool = True
    version: str = "1.0.0"

    def to_openai_tool(self) -> dict[str, Any]:
        """导出为标准 OpenAI / LiteLLM Function Calling 工具定义。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_schema,
            },
        }

    def to_mcp_tool(self) -> dict[str, Any]:
        """导出为标准 MCP `tools/list` 工具定义（含只读语义注解）。"""
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": {
                "title": self.label,
                "readOnlyHint": self.read_only,
                "destructiveHint": not self.read_only,
                "idempotentHint": self.read_only,
                "openWorldHint": False,
            },
        }

    def to_catalog_dict(self) -> dict[str, Any]:
        """导出供 Open REST Tool Gateway 与前端 MCP 生态中心展示的完整元数据。"""
        return {
            "name": self.name,
            "label": self.label,
            "category": self.category,
            "description": self.description,
            "pages": list(self.pages),
            "tags": list(self.tags),
            "read_only": self.read_only,
            "access_level": self.access_level,
            "timeout_sec": self.timeout_sec,
            "builtin": self.builtin,
            "version": self.version,
            "inputSchema": self.input_schema,
        }


class BaseDataTool(ABC):
    """外部数据工具插件抽象基类（供 `plugins/tools/*.py` 继承注册）。"""

    tool_name: str = ""
    label: str = ""
    category: str = "external"
    description: str = ""
    input_schema: ClassVar[dict[str, Any]] = {"type": "object", "properties": {}}
    pages: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    read_only: bool = True
    access_level: Literal["read_only", "sandbox_simulate", "propose_mutation"] = "read_only"
    timeout_sec: float = 25.0
    version: str = "1.0.0"

    @abstractmethod
    async def execute(self, container: AppContainer, arguments: dict[str, Any]) -> dict[str, Any]:
        """执行工具逻辑并返回可 JSON 序列化的结构化字典。"""

    def summarize(self, result: dict[str, Any]) -> str:
        """可选：生成一行中文摘要，用于在 AI 助手工具调用卡片上展示。"""
        return f"{self.label or self.tool_name} 已返回数据"

    def to_definition(self) -> ToolDefinition:
        """将插件类转换为统一 `ToolDefinition`。"""
        if not self.tool_name:
            raise ValueError(f"工具插件 {type(self).__name__} 未定义 tool_name")
        resolved_access: Literal["read_only", "sandbox_simulate", "propose_mutation"] = (
            "propose_mutation"
            if (not self.read_only and self.access_level == "read_only")
            else self.access_level
        )
        return ToolDefinition(
            name=self.tool_name,
            label=self.label or self.tool_name,
            category=self.category,
            description=self.description or self.label or self.tool_name,
            input_schema=self.input_schema,
            handler=self.execute,
            pages=tuple(self.pages),
            tags=tuple(self.tags),
            read_only=self.read_only,
            access_level=resolved_access,
            timeout_sec=self.timeout_sec,
            summarizer=self.summarize,
            builtin=False,
            version=self.version,
        )


def compact_for_llm(obj: Any, *, max_list_items: int = 35, max_str_len: int = 600, depth: int = 0) -> Any:
    """结构化递归裁剪超大数组与长文本，保持输出始终是合法且信息高密度的 JSON。"""
    if depth > 6:
        return "..."
    if isinstance(obj, str):
        if len(obj) > max_str_len:
            return obj[: max_str_len - 1] + "…"
        return obj
    if isinstance(obj, list):
        trimmed = [
            compact_for_llm(item, max_list_items=max_list_items, max_str_len=max_str_len, depth=depth + 1)
            for item in obj[:max_list_items]
        ]
        if len(obj) > max_list_items:
            trimmed.append({"_omitted_count": len(obj) - max_list_items})
        return trimmed
    if isinstance(obj, dict):
        return {
            str(k): compact_for_llm(
                v, max_list_items=max_list_items, max_str_len=max_str_len, depth=depth + 1
            )
            for k, v in obj.items()
        }
    return obj


def serialize_tool_payload_for_llm(payload: dict[str, Any], max_chars: int = 12000) -> tuple[str, bool]:
    """将工具结果序列化为受控 Token 预算内的合法 JSON 字符串，返回 (text, truncated)。"""
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(raw) <= max_chars:
        return raw, False

    # 分级结构化收紧列表长度，尽量不破坏 JSON 结构与关键汇总字段
    for max_items, max_str in ((25, 420), (15, 280), (8, 180), (4, 120)):
        compacted = compact_for_llm(payload, max_list_items=max_items, max_str_len=max_str)
        if isinstance(compacted, dict):
            compacted["_compacted"] = True
        text = json.dumps(compacted, ensure_ascii=False, separators=(",", ":"), default=str)
        if len(text) <= max_chars:
            return text, True

    # 极端兜底：保留外层摘要键并显式标注截断
    fallback = {
        "_truncated": True,
        "preview": raw[: max(512, max_chars - 120)] + "…",
    }
    return json.dumps(fallback, ensure_ascii=False), True


@dataclass(slots=True)
class ToolExecutionResult:
    """统一工具调用结果封装（供 Copilot / MCP / Open REST 复用）。"""

    tool: str
    label: str
    ok: bool
    duration_ms: int
    data: dict[str, Any] | None = None
    summary: str = ""
    error: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)

    def to_public_dict(self) -> dict[str, Any]:
        """返回给 REST API / 监控日志的标准结构。"""
        out: dict[str, Any] = {
            "tool": self.tool,
            "label": self.label,
            "ok": self.ok,
            "duration_ms": self.duration_ms,
            "summary": self.summary,
        }
        if self.ok:
            out["data"] = self.data
        else:
            out["error"] = self.error or "工具执行失败"
        return out

    def to_llm_message_content(self, max_chars: int = 12000) -> str:
        """格式化为回传给大模型的 tool message 文本。"""
        if not self.ok:
            return json.dumps(
                {
                    "ok": False,
                    "tool": self.tool,
                    "error": self.error or "数据查询失败",
                },
                ensure_ascii=False,
            )
        text, _ = serialize_tool_payload_for_llm(self.data or {}, max_chars=max_chars)
        return text
