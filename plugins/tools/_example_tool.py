"""外部数据工具插件示例模板（复制到 `plugins/tools/my_tool.py` 并去掉前导下划线即可自动生效）。

注册后该工具会自动同时暴露给：
1. AlphaPulse 内置 AI 助手（Function Calling 自动调用）；
2. AlphaPulse 对外 MCP Server（`tools/list` & `tools/call`）；
3. AlphaPulse Open REST Tool Gateway（`GET /api/v1/tools` & `POST /api/v1/tools/{name}/invoke`）。
"""

from __future__ import annotations

from typing import Any, ClassVar

from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.tools.base import BaseDataTool


class CustomWatchSummaryTool(BaseDataTool):
    """示例：快速汇总用户自选股中涨幅居前的标的。"""

    tool_name = "ext_watchlist_top_movers"
    label = "自选异动速览（插件示例）"
    category = "external"
    description = "返回当前自选监控池中按实时涨跌幅排序的前 N 只股票。"
    input_schema: ClassVar[dict[str, Any]] = {
        "type": "object",
        "properties": {
            "top_n": {
                "type": "integer",
                "default": 5,
                "minimum": 1,
                "maximum": 20,
                "description": "返回前 N 只涨幅最高自选股",
            }
        },
    }
    pages = ("overview",)
    tags = ("watchlist", "custom")

    async def execute(self, container: Any, arguments: dict[str, Any]) -> dict[str, Any]:
        from app.tools.facade import query_watchlist

        top_n = max(1, min(int(arguments.get("top_n") or 5), 20))
        wl = await query_watchlist(container)
        items = wl.get("items") or []
        ranked = sorted(
            items,
            key=lambda x: float((x.get("quote") or {}).get("pct_chg") or -999.0),
            reverse=True,
        )[:top_n]
        return {
            "total_watchlist": len(items),
            "top_movers": [
                {
                    "symbol": it["symbol"],
                    "name": it["name"],
                    "group_name": it["group_name"],
                    "price": (it.get("quote") or {}).get("price"),
                    "pct_chg": (it.get("quote") or {}).get("pct_chg"),
                }
                for it in ranked
            ],
        }

    def summarize(self, result: dict[str, Any]) -> str:
        cnt = len(result.get("top_movers") or [])
        return f"自选池共 {result.get('total_watchlist', 0)} 只，返回前 {cnt} 只领涨标的"


def register(manager: PluginManager) -> None:
    tool = CustomWatchSummaryTool()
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
