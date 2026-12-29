"""AlphaPulse 全量内置数据工具集注册（覆盖全部 14 个工作台页面、个股/行情/连板/消息/持仓/复盘与远端扶摇 MCP 桥接）。

所有工具注册至 `AlphaPulseToolRegistry` 后，自动同步暴露给：
1. 内部 AI 助手（Function Calling / ReAct 降级）；
2. AlphaPulse MCP Server（Streamable HTTP + stdio）；
3. Open REST Tool Gateway（`/api/v1/tools/*`）。
"""

from __future__ import annotations

from app.tools.registry import AlphaPulseToolRegistry

from .builtin_derivatives import register_derivatives_tools
from .builtin_evolution import register_evolution_tools
from .builtin_intraday import register_intraday_tools
from .builtin_macro import register_macro_tools
from .builtin_market import register_market_tools
from .builtin_research import register_research_tools
from .builtin_strategy_actions import register_strategy_and_workbench_tools


def register_builtin_tools(registry: AlphaPulseToolRegistry) -> None:
    """向统一工具注册表注入 AlphaPulse 全维度内置数据工具。"""
    register_market_tools(registry)
    register_intraday_tools(registry)
    register_research_tools(registry)
    register_derivatives_tools(registry)
    register_macro_tools(registry)
    register_evolution_tools(registry)
    register_strategy_and_workbench_tools(registry)
