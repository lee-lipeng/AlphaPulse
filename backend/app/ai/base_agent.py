"""自定义 AI 投研分析师插件抽象基类（plugins/agents/ 扩展点）。

外部开发者继承 `BaseAnalystAgent` 并通过 `PluginCategory.AGENT` 注册后，
`MultiAgentResearchService` 将在多空对抗辩论的第一阶段并发调度该分析师，
并将结论注入后续多头/空头辩论席与首席策略官终审上下文。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Literal


class BaseAnalystAgent(ABC):
    """第三方/自定义 AI 投研分析师插件基类。"""

    agent_id: str = "ext_custom_analyst"
    name: str = "自定义投研分析师"
    mandate: str = "基于确定性事实底座输出专业维度研判"
    phase: Literal["analyst"] = "analyst"

    def slice_dossier(self, dossier: dict[str, Any]) -> dict[str, Any]:
        """提取该分析师关注的事实底座字段（默认提供标的摘要、估值财报、排雷与左右侧指标）。"""
        return {
            "symbol": dossier.get("symbol"),
            "name": dossier.get("name"),
            "theme": dossier.get("theme"),
            "price": dossier.get("price"),
            "pct_chg": dossier.get("pct_chg"),
            "fundamentals": dossier.get("fundamentals"),
            "risk_radar": dossier.get("risk_radar"),
            "left_right": {
                "verdict": (dossier.get("left_right") or {}).get("verdict"),
                "metrics": (dossier.get("left_right") or {}).get("metrics"),
            },
            "options_fusion": dossier.get("options_fusion"),
        }

    def build_system_prompt(self, dossier: dict[str, Any]) -> str:
        """构建该角色的系统提示词（子类可按需覆写定制更精细的审视框架）。"""
        _ = dossier
        return (
            f"你是 AlphaPulse 投研团队的扩展专家【{self.name}】，职责：{self.mandate}。\n"
            "要求：严格只使用给定 JSON 数据，禁止编造任何未提供的价格或财务数字；"
            "用 3-4 条简洁中文要点输出，控制在 200 字以内。"
        )

    @abstractmethod
    def deterministic_report(self, dossier: dict[str, Any]) -> str:
        """极速量化模式（0 Token）或大模型降级时的确定性研报输出。"""
