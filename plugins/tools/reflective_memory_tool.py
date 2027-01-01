"""官方数据工具插件：个人历史交易反思记忆与错题召回（plugins/tools/）。

供 AI Copilot 副驾驶与外部 MCP 客户端直接检索用户在相似标的、题材、大盘环境或策略标签下的
历史真实胜率、高频亏损错题标签与 AI 历史 T+5 误判教训，辅助出手前自我纠偏。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.operations import Input
from app.tools.base import BaseDataTool


class Request(Input):
    symbol: str = Field("", max_length=32, description="证券代码或简称")
    theme: str = Field("", max_length=64, description="交易题材")
    market_stage: str = Field("", max_length=64, description="市场阶段")
    strategy_tag: str = Field("", max_length=64, description="策略标签")


class MatchedTradeStats(BaseModel):
    sample_count: int
    win_rate_pct: float | None
    avg_pnl_pct: float | None


class Result(BaseModel):
    """只向助手投影统计和状态，流水金额、日志和复盘原文保留在本机。"""

    has_memory: bool
    status: str
    matched_trade_stats: MatchedTradeStats
    lesson_count: int


class ReflectiveMemoryTool(BaseDataTool):
    """召回个人本地交易流水、错题本与历史 AI 研报误判教训。"""

    tool_name = "recall_trading_lessons"
    label = "历史交易反思记忆召回"
    category = "review"
    description = (
        "检索本地模拟交易流水、个人错题本与历史 AI 研报 T+5 回填记录，"
        "返回同类情景的样本量、真实胜率、平均盈亏比例、风险状态和反思数量，不返回个人原文。"
    )
    input_model = Request
    result_model = Result
    pages = ("technical", "agents", "review", "overview")
    tags = ("memory", "journal", "mistakes", "reflection", "plugin")

    grants = ('reflection',)

    async def execute(self, container: Any, arguments: dict[str, Any]) -> dict[str, Any]:

        mem_svc = getattr(container, "memory_service", None)
        if mem_svc is None:
            raise RuntimeError("当前环境未提供复盘查询权限")

        raw_sym = str(arguments.get("symbol") or "").strip()
        resolved = ""
        if raw_sym:
            try:
                resolved, _ = await container.resolve_symbol(raw_sym)
            except Exception:  # noqa: BLE001
                resolved = raw_sym

        context = await mem_svc.recall_context(
            symbol=resolved,
            theme=str(arguments.get("theme") or ""),
            market_stage=str(arguments.get("market_stage") or ""),
            strategy_tag=str(arguments.get("strategy_tag") or ""),
            max_lessons=6,
        )
        return {**context, "lesson_count": len(context.get("lessons") or [])}

    def summarize(self, result: dict[str, Any]) -> str:
        stats = result.get("matched_trade_stats") or {}
        cnt = int(stats.get("sample_count") or 0)
        wr = stats.get("win_rate_pct")
        warn = result.get("risk_bias_warning") or ""
        if warn:
            return warn
        lesson_count = result.get("lesson_count", 0)
        if cnt > 0 and wr is not None:
            return f"匹配历史交易 {cnt} 笔（胜率 {wr}%），召回 {lesson_count} 条教训"
        return f"已召回 {lesson_count} 条历史反思记忆"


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
