"""受信任查询插件示例。定义输入输出并登记审核指纹后，热载即可被助手发现。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.operations import Input
from app.tools.base import BaseDataTool


class Request(Input):
    symbol: str


class Result(BaseModel):
    symbol: str
    name: str


class SecurityLookup(BaseDataTool):
    """示例：按证券代码查询公开名称。审核后可显式设置 publication = "rest"。"""

    input_model = Request
    result_model = Result
    tool_name = "sample_security"
    label = "示例证券查询"
    description = "通过受限查询解析证券代码"

    async def execute(self, context: Any, arguments: dict[str, Any]) -> dict[str, Any]:
        symbol, name = await context.resolve_symbol(str(arguments["symbol"]))
        return {"symbol": symbol, "name": name}

    def summarize(self, result: dict[str, Any]) -> str:
        return str(result["symbol"])


def register(manager: PluginManager) -> None:
    tool = SecurityLookup()
    manager.register(
        PluginDescriptor(
            plugin_id=tool.tool_name,
            name=tool.label,
            category=PluginCategory.TOOL,
            version="1.0.0",
            builtin=False,
            description=tool.description,
            author="YourName",
            instance=tool,
        )
    )
