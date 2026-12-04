"""官方数据工具插件：个人历史交易反思记忆与错题召回（plugins/tools/）。

供 AI Copilot 副驾驶与外部 MCP 客户端直接检索用户在相似标的、题材、大盘环境或策略标签下的
历史真实胜率、高频亏损错题标签与 AI 历史 T+5 误判教训，辅助出手前自我纠偏。
"""

from __future__ import annotations

from typing import Any, ClassVar

from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.tools.base import BaseDataTool


class ReflectiveMemoryTool(BaseDataTool):
    """召回个人本地交易流水、错题本与历史 AI 研报误判教训。"""

    tool_name = "recall_trading_lessons"
    label = "历史交易反思记忆召回"
    category = "review"
    description = (
        "检索本地模拟交易流水、个人错题本与历史 AI 研报 T+5 回填记录，"
        "返回同类标的/题材/大盘环境下的真实胜率、高频失血错题与防再犯教训。"
    )
    input_schema: ClassVar[dict[str, Any]] = {
        "type": "object",
        "properties": {
            "symbol": {
                "type": "string",
                "default": "",
                "description": "可选：证券代码或简称，检索该标的专属历史教训",
            },
            "theme": {
                "type": "string",
                "default": "",
                "description": "可选：所属板块或题材名称（如 半导体、算力）",
            },
            "market_stage": {
                "type": "string",
                "default": "",
                "description": "可选：大盘情绪或闸门阶段（如 分歧、退潮、主升）",
            },
            "strategy_tag": {
                "type": "string",
                "default": "",
                "description": "可选：交易策略标签（如 弱转强、回踩低吸）",
            },
        },
    }
    pages = ("technical", "agents", "review", "overview")
    tags = ("memory", "journal", "mistakes", "reflection", "plugin")

    async def execute(self, container: Any, arguments: dict[str, Any]) -> dict[str, Any]:
        from app.tools.facade import resolve_symbol_or_name

        mem_svc = getattr(container, "memory_service", None)
        if mem_svc is None:
            from app.ai.memory import ReflectiveMemoryService

            mem_svc = ReflectiveMemoryService(getattr(container, "db", None))

        raw_sym = str(arguments.get("symbol") or "").strip()
        resolved = ""
        if raw_sym:
            try:
                resolved, _ = await resolve_symbol_or_name(container, raw_sym)
            except Exception:  # noqa: BLE001
                resolved = raw_sym

        return await mem_svc.recall_context(
            symbol=resolved,
            theme=str(arguments.get("theme") or ""),
            market_stage=str(arguments.get("market_stage") or ""),
            strategy_tag=str(arguments.get("strategy_tag") or ""),
            max_lessons=6,
        )

    def summarize(self, result: dict[str, Any]) -> str:
        stats = result.get("matched_trade_stats") or {}
        cnt = int(stats.get("sample_count") or 0)
        wr = stats.get("win_rate_pct")
        warn = result.get("risk_bias_warning") or ""
        if warn:
            return warn
        if cnt > 0 and wr is not None:
            return f"匹配历史交易 {cnt} 笔（胜率 {wr}%），召回 {len(result.get('lessons') or [])} 条教训"
        return f"已召回 {len(result.get('lessons') or [])} 条历史反思记忆"


def register(manager: PluginManager) -> None:
    tool = ReflectiveMemoryTool()
    manager.register(
        PluginDescriptor(
            plugin_id=tool.tool_name,
            name=tool.label,
            category=PluginCategory.TOOL,
            version="1.0.0",
            builtin=False,
            description=tool.description,
            author="AlphaPulse",
            instance=tool,
        )
    )
