"""第三方 AI 投研分析师插件模板（复制并去掉前缀 `_` 后在设置页点击「热重载插件」生效）。"""

from __future__ import annotations

from typing import Any

from app.ai.base_agent import BaseAnalystAgent
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager


class ExampleCustomAnalyst(BaseAnalystAgent):
    """自定义多智能体分析师示例。"""

    agent_id = "ext_example_analyst"
    name = "自定义风险收益审计师"
    mandate = "评估当前盈亏比与大盘情绪共振度"

    def deterministic_report(self, dossier: dict[str, Any]) -> str:
        lr = dossier.get("left_right") or {}
        rs = lr.get("right_side") or {}
        rr = rs.get("risk_reward_ratio")
        stage = (dossier.get("sentiment") or {}).get("stage", "未知")
        return (
            f"- **盈亏比核验**：当前理论盈亏比 {rr if rr is not None else '—'}:1。\n"
            f"- **环境适配**：大盘情绪处于【{stage}】，严守单笔止损纪律。"
        )


def register(manager: PluginManager) -> None:
    agent = ExampleCustomAnalyst()
    manager.register(
        PluginDescriptor(
            plugin_id=agent.agent_id,
            name=agent.name,
            category=PluginCategory.AGENT,
            version="1.0.0",
            builtin=False,
            description="示例 AI 分析师插件模板",
            author="YourName",
            instance=agent,
        )
    )
