"""AlphaPulse 对外暴露的本地量化 MCP Server（标准 JSON-RPC 2.0 协议）。

用途：
- 允许 Claude Desktop、Cursor、Antigravity、Magpie 等外部 AI 客户端直接以标准 MCP 协议
  （Streamable HTTP `POST /api/v1/mcp/rpc`）调用 AlphaPulse 本地免费行情、左右侧交易评测、
  情绪周期、宽基 ETF 资金流、多策略选股与每日复盘工具；
- 严格遵循 MCP `2024-11-05` 规范（`initialize` / `ping` / `tools/list` / `tools/call`）。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from app import __version__

if TYPE_CHECKING:
    from app.container import AppContainer

MCP_PROTOCOL_VERSION = "2024-11-05"

MCP_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "get_spot_quote",
        "description": "获取一只或多只 A 股/场内 ETF/指数的实时盘口快照（支持 600519、688981.SH、510300 等任意格式）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "证券代码列表，如 ['600519.SH', '510300.SH']",
                }
            },
            "required": ["symbols"],
        },
    },
    {
        "name": "analyze_left_right",
        "description": "对单只 A 股或 ETF 执行左侧安全边际（含防接飞刀硬熔断）与右侧趋势动量（含 ATR 止损/目标位/盈亏比）双视角深度评测。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "证券代码，如 688981.SH 或 600519"}
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "get_sentiment_cycle",
        "description": "获取当前 A 股 0-100 短线市场情绪温度、六阶段定性（冰点/启动/发酵/高潮/分歧/退潮）、连板天梯与仓位纪律。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_national_etf_flow",
        "description": "获取 8 大宽基 ETF 严格份额净申购资金流与国家队三因子疑似护盘监测评分。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "focus_symbol": {
                    "type": "string",
                    "default": "510300.SH",
                    "description": "焦点宽基 ETF 代码，如 510300.SH",
                }
            },
        },
    },
    {
        "name": "run_strategy_screener",
        "description": "按内置策略 ID 或中文自然语言条件运行量化选股扫描，并返回命中标的与 T+1/3/5/10 历史信号胜率验证。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "strategy_id": {
                    "type": "string",
                    "description": "可选内置策略 ID（如 builtin_right_ma_bull / builtin_left_oversold_shrink）",
                },
                "natural_query": {
                    "type": "string",
                    "description": "可选中文自然语言选股条件（例如：站上20日线且放量、成交额大于20亿）",
                },
            },
        },
    },
    {
        "name": "get_daily_review",
        "description": "获取当日 A 股全景复盘摘要（大盘量能、情绪定位、主线板块资金与次日竞价锚定观察池）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class AlphaPulseMcpServer:
    """AlphaPulse 标准 MCP JSON-RPC 2.0 协议分发器。"""

    def __init__(self, container: AppContainer) -> None:
        self._c = container

    def list_tools(self) -> list[dict[str, Any]]:
        """返回标准 MCP 工具定义列表。"""
        return MCP_TOOLS_SCHEMA

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """执行指定量化工具并返回结构化字典结果。"""
        args = arguments or {}

        if name == "get_spot_quote":
            symbols = args.get("symbols") or ["000001.SH", "600519.SH"]
            if isinstance(symbols, str):
                symbols = [s.strip() for s in symbols.split(",") if s.strip()]
            quotes, src = await self._c.data_router.fetch_spot_quotes(list(symbols))
            return {
                "source": src,
                "items": [q.model_dump(mode="json") for q in quotes],
            }

        if name == "analyze_left_right":
            sym = str(args.get("symbol") or "688981.SH")
            return await self._c.trend_sides_engine.analyze_left_right(sym)

        if name == "get_sentiment_cycle":
            data = await self._c.short_term_engine.get_sentiment_and_ladder()
            return {
                "sentiment": data["sentiment"],
                "ladder_top": data["ladder"][:5],
                "limit_up_count": len(data["pools"]["limit_up"]),
            }

        if name == "get_national_etf_flow":
            focus = str(args.get("focus_symbol") or "510300.SH")
            data = await self._c.national_etf_engine.get_overview(focus_symbol=focus)
            return {
                "as_of": data["as_of"],
                "summary": data["summary"],
                "intervention_monitor": data["intervention_monitor"],
                "etf_matrix": data["etf_matrix"],
            }

        if name == "run_strategy_screener":
            nl = str(args.get("natural_query") or "").strip()
            sid = str(args.get("strategy_id") or "").strip()
            if nl:
                parsed = await self._c.agent_service.parse_natural_language_to_dsl(nl, use_llm=False)
                res = await self._c.screener_engine.run_screen(custom_dsl=parsed["dsl"], run_backtest=True)
                res["nl_explanation"] = parsed["explanation"]
                return res
            return await self._c.screener_engine.run_screen(
                strategy_id=sid or "builtin_balanced_golden", run_backtest=True
            )

        if name == "get_daily_review":
            rev = await self._c.short_term_engine.get_daily_review()
            return {
                "trade_date": rev["trade_date"],
                "liquidity": rev["liquidity"],
                "sentiment": rev["sentiment"],
                "top_sectors": rev["top_sectors"][:5],
                "next_day_watch_pool": rev["next_day_watch_pool"],
            }

        raise ValueError(f"未知的 MCP 工具: {name}")

    async def handle_jsonrpc(self, payload: dict[str, Any]) -> dict[str, Any]:
        """处理标准 JSON-RPC 2.0 请求帧并返回合规响应对象。"""
        req_id = payload.get("id")
        method = str(payload.get("method") or "")
        params = payload.get("params") or {}

        try:
            if method == "initialize":
                result: Any = {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "alphapulse-mcp", "version": __version__},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.list_tools()}
            elif method == "tools/call":
                tool_name = str(params.get("name") or "")
                tool_args = params.get("arguments") or {}
                tool_out = await self.call_tool(tool_name, tool_args)
                result = {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(tool_out, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": False,
                }
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }

            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:  # noqa: BLE001
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }
