"""AlphaPulse 对外暴露的标准量化 MCP Server（JSON-RPC 2.0 协议，兼容 2024-11-05 / 2025-03-26）。

核心升级：
1. 与内部 AI 助手共享唯一事实源 `AlphaPulseToolRegistry`：自动暴露全部内置数据工具及 `plugins/tools/*.py` 外部插件工具；
2. 完整实现 MCP 三大原语：
   - **Tools** (`tools/list` / `tools/call`)：返回标准 `content` 文本与现代 `structuredContent`；
   - **Resources** (`resources/list` / `resources/templates/list` / `resources/read`)：URI 直读市场全景、连板情绪、个股档案与任意页面快照；
   - **Prompts** (`prompts/list` / `prompts/get`)：内置个股深度研判、连板复盘、每日简报与持仓体检四套投研 Prompt 模板；
3. 兼容 JSON-RPC 2.0 通知帧（`notifications/initialized` 等）与批处理数组，支持 Streamable HTTP 与 stdio 双传输通道。
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from app import __version__
from app.tools.registry import AlphaPulseToolRegistry

if TYPE_CHECKING:
    from app.container import AppContainer

MCP_PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")


# 静态只读 MCP Resources（映射到对应数据工具）
MCP_STATIC_RESOURCES: list[dict[str, Any]] = [
    {
        "uri": "alphapulse://market/overview",
        "name": "市场全景与全市场涨跌分布",
        "description": "核心指数快照、沪深北 A 股涨跌分布、分市场样本数、实际来源和黄白线剪刀差",
        "mimeType": "application/json",
        "_tool": "get_market_overview",
        "_args": {},
    },
    {
        "uri": "alphapulse://market/sentiment",
        "name": "连板天梯与短线情绪全景",
        "description": "0-100 情绪周期、完整连板天梯、涨停/炸板/跌停/昨涨停四池与龙虎榜",
        "mimeType": "application/json",
        "_tool": "get_sentiment_cycle",
        "_args": {"include_pools": True, "pool_limit": 30},
    },
    {
        "uri": "alphapulse://market/auction",
        "name": "集合竞价全景雷达",
        "description": "竞价风向标、爆量抢筹、真弱转强、核按钮预警与竞价板块排行",
        "mimeType": "application/json",
        "_tool": "get_auction_radar",
        "_args": {"tab": "all", "limit": 20},
    },
    {
        "uri": "alphapulse://market/anomaly",
        "name": "盘中异动与主力资金流",
        "description": "两市量能预测、后北向宏观资金、板块共振与主力净流入/流出排行",
        "mimeType": "application/json",
        "_tool": "get_anomaly_and_capital",
        "_args": {"limit": 20},
    },
    {
        "uri": "alphapulse://market/intraday",
        "name": "盘中实战策略与红绿灯总闸门",
        "description": "GATE-01 大盘总闸门、七大盘中实战策略信号、题材五维共振与封单防炸雷达",
        "mimeType": "application/json",
        "_tool": "get_intraday_strategies",
        "_args": {"limit": 25},
    },
    {
        "uri": "alphapulse://market/news",
        "name": "四源财经快讯与催化流",
        "description": "财联社 + 金十数据 + 上市公司公告 + 同花顺扶摇四源去重快讯与 S/A/B/C 分级",
        "mimeType": "application/json",
        "_tool": "get_news_catalyst",
        "_args": {"limit": 30},
    },
    {
        "uri": "alphapulse://market/macro",
        "name": "宏观择时与跨市场映射",
        "description": "隔夜外盘映射、沪深300 ERP、IF/IH/IC/IM 期指基差与股债跷跷板",
        "mimeType": "application/json",
        "_tool": "get_macro_timing",
        "_args": {},
    },
    {
        "uri": "alphapulse://market/national-etf",
        "name": "国家队与宽基 ETF 资金流",
        "description": "18 大宽基 ETF 严格份额净申购、国家队护盘三因子与多季度持仓穿透",
        "mimeType": "application/json",
        "_tool": "get_national_etf_flow",
        "_args": {"focus_symbol": "510300.SH"},
    },
    {
        "uri": "alphapulse://market/daily-review",
        "name": "每日全景复盘与次日锚定池",
        "description": "最近交易日指数、量能、情绪、连板、次日观察池与个人交易日志归因",
        "mimeType": "application/json",
        "_tool": "get_daily_review",
        "_args": {},
    },
    {
        "uri": "alphapulse://user/watchlist",
        "name": "自选监控池",
        "description": "用户分组自选股、备注、价格预警线与最新实时盘口",
        "mimeType": "application/json",
        "_tool": "get_watchlist",
        "_args": {},
    },
    {
        "uri": "alphapulse://user/portfolio",
        "name": "本地模拟持仓与风控体检",
        "description": "模拟持仓实时盈亏、移动止盈教练与隐性赛道集中度体检",
        "mimeType": "application/json",
        "_tool": "get_portfolio_overview",
        "_args": {},
    },
    {
        "uri": "alphapulse://system/data-sources",
        "name": "多源路由健康与开放网关状态",
        "description": "已注册数据源优先级、整板扫描范围（scan_markets）、熔断状态、调用耗时、push2 限流守卫与工具网关遥测",
        "mimeType": "application/json",
        "_tool": "get_system_overview",
        "_args": {},
    },
]

MCP_RESOURCE_TEMPLATES: list[dict[str, Any]] = [
    {
        "uriTemplate": "alphapulse://stock/{symbol}/profile",
        "name": "个股全维度量化档案",
        "description": "聚合单只标的 K 线技术指标、五档盘口、多周期共振、估值财报、公告排雷、左右侧评测、交易作战卡与关联快讯（支持代码或中文名）",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "alphapulse://page/{page_id}",
        "name": "AlphaPulse 页面全景快照",
        "description": "一键读取指定页面（overview/sentiment/auction/anomaly/intraday/trend/global-macro/national/options/news/technical/screener/review/agents）当前展示的全部核心数据",
        "mimeType": "application/json",
    },
]

MCP_PROMPTS: list[dict[str, Any]] = [
    {
        "name": "deep_stock_analysis",
        "description": "对单只 A 股或场内 ETF 执行技术面 + 左右侧 + 估值财报 + 公告排雷 + 消息面 + 交易计划全维度深度分析",
        "arguments": [
            {
                "name": "symbol",
                "description": "股票代码或中文名称，如 600519.SH 或 寒武纪",
                "required": True,
            }
        ],
    },
    {
        "name": "limit_up_ladder_review",
        "description": "基于实时连板天梯、涨跌停四池、炸板率、监管红线与龙虎榜席位，拆解当前短线接力生态与主线龙头",
        "arguments": [
            {
                "name": "theme",
                "description": "可选：重点聚焦的题材或行业关键词",
                "required": False,
            }
        ],
    },
    {
        "name": "daily_market_brief",
        "description": "结合大盘指数、全市场涨跌分布、主力资金、全球宏观、国家队 ETF 与四源快讯，生成全市场盘中/盘后全景简报",
        "arguments": [],
    },
    {
        "name": "portfolio_health_check",
        "description": "对本地模拟持仓与自选股结合大盘情绪周期、移动止盈教练、隐性赛道集中度与隔夜公告做全面风控体检",
        "arguments": [],
    },
]

_STOCK_URI_RE = re.compile(r"^alphapulse://stock/([^/]+)/profile$")
_PAGE_URI_RE = re.compile(r"^alphapulse://page/([^/]+)$")


class AlphaPulseMcpServer:
    """AlphaPulse 标准 MCP JSON-RPC 2.0 协议分发器（共享统一 ToolRegistry）。"""

    def __init__(
        self,
        container: AppContainer,
        registry: AlphaPulseToolRegistry | None = None,
    ) -> None:
        self._c = container
        if registry is not None:
            self._registry = registry
        elif getattr(container, "tool_registry", None) is not None:
            self._registry = container.tool_registry
        else:
            # 兼容测试或轻量容器未预先挂载 tool_registry 的场景（延迟导入避免循环依赖）
            from app.tools.builtin import register_builtin_tools

            reg = AlphaPulseToolRegistry(container)
            register_builtin_tools(reg)
            self._registry = reg

    @property
    def registry(self) -> AlphaPulseToolRegistry:
        return self._registry

    def list_tools(self) -> list[dict[str, Any]]:
        """返回标准 MCP 工具定义列表。"""
        return self._registry.to_mcp_tools()

    def list_resources(self) -> list[dict[str, Any]]:
        """返回标准 MCP 静态资源清单（剔除内部路由键）。"""
        return [
            {
                "uri": r["uri"],
                "name": r["name"],
                "description": r["description"],
                "mimeType": r["mimeType"],
            }
            for r in MCP_STATIC_RESOURCES
        ]

    def list_resource_templates(self) -> list[dict[str, Any]]:
        """返回标准 MCP 动态资源 URI 模板列表。"""
        return list(MCP_RESOURCE_TEMPLATES)

    def list_prompts(self) -> list[dict[str, Any]]:
        """返回标准 MCP 投研提示词模板列表。"""
        return list(MCP_PROMPTS)

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """执行指定统一数据工具并返回结构化字典结果（外部 MCP 禁止直接触发策略提案写工具）。"""
        defn = self._registry.get_definition(name)
        if defn is None:
            raise ValueError(f"未知的 MCP 工具: {name}")
        if defn.access_level == "propose_mutation":
            raise PermissionError(f"安全边界拦截：外部 MCP 不允许直接执行变更提案工具 [{name}]，请在本地终端操作")
        res = await self._registry.execute(name, arguments or {})
        if not res.ok:
            raise RuntimeError(res.error or f"工具 {name} 执行失败")
        return res.data or {}

    async def read_resource(self, uri: str) -> dict[str, Any]:
        """读取指定 `alphapulse://...` 资源并返回 MCP `resources/read` 负载。"""
        clean_uri = (uri or "").strip()
        for item in MCP_STATIC_RESOURCES:
            if item["uri"] == clean_uri:
                data = await self.call_tool(item["_tool"], dict(item["_args"]))
                return {
                    "contents": [
                        {
                            "uri": clean_uri,
                            "mimeType": "application/json",
                            "text": json.dumps(data, ensure_ascii=False, indent=2, default=str),
                        }
                    ]
                }

        m_stock = _STOCK_URI_RE.match(clean_uri)
        if m_stock:
            sym = unquote(m_stock.group(1)).strip()
            data = await self.call_tool(
                "get_page_snapshot", {"page": "technical", "focus_symbol": sym}
            )
            return {
                "contents": [
                    {
                        "uri": clean_uri,
                        "mimeType": "application/json",
                        "text": json.dumps(data, ensure_ascii=False, indent=2, default=str),
                    }
                ]
            }

        m_page = _PAGE_URI_RE.match(clean_uri)
        if m_page:
            page_id = unquote(m_page.group(1)).strip()
            data = await self.call_tool("get_page_snapshot", {"page": page_id})
            return {
                "contents": [
                    {
                        "uri": clean_uri,
                        "mimeType": "application/json",
                        "text": json.dumps(data, ensure_ascii=False, indent=2, default=str),
                    }
                ]
            }

        raise ValueError(f"未知的 MCP Resource URI: {clean_uri}")

    def get_prompt(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """渲染标准 MCP 投研提示词模板，引导外部客户端依次调用对应工具获取真实数据。"""
        args = arguments or {}
        if name == "deep_stock_analysis":
            sym = str(args.get("symbol") or "").strip()
            if not sym:
                raise ValueError("deep_stock_analysis 必须提供 symbol 参数")
            text = (
                f"请使用 AlphaPulse 工具对【{sym}】进行深度全景投研分析：\n"
                f"1. 先调用 `get_stock_kline_analysis`、`get_stock_intraday_detail`、`analyze_left_right` 获取实时盘口、技术指标、筹码、多周期共振与左右侧评分；\n"
                f"2. 调用 `get_stock_fundamentals_and_risk`、`get_stock_trade_plan` 与 `get_news_catalyst(symbol='{sym}')` 获取估值财报、公告排雷、交易作战卡与最新催化消息；\n"
                f"3. 结合 `get_sentiment_cycle` 当前大盘情绪，输出：核心结论 / 技术量价与筹码 / 基本面与排雷 / 消息面催化 / 左右侧策略与关键价位（严禁编造未返回数据）。"
            )
            return {
                "description": f"{sym} 全维度深度分析模板",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        if name == "limit_up_ladder_review":
            theme = str(args.get("theme") or "").strip()
            theme_clause = f"重点聚焦【{theme}】方向，" if theme else ""
            text = (
                f"请调用 `get_sentiment_cycle`（含四池与连板天梯）、`get_anomaly_and_capital` 与 `get_news_catalyst`，{theme_clause}"
                "深入拆解当前短线情绪周期阶段、最高连板空间与各梯队晋级率、涨停/炸板/跌停结构、龙虎榜主力动向与监管异动红线，并给出接力性价比评估与风控纪律。"
            )
            return {
                "description": "连板梯队与短线情绪深度复盘模板",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        if name == "daily_market_brief":
            text = (
                "请并行调用 `get_market_overview`、`get_sentiment_cycle`、`get_anomaly_and_capital`、"
                "`get_macro_timing`、`get_national_etf_flow` 与 `get_news_catalyst`，"
                "基于真实数据撰写一份全市场深度全景简报：1) 指数与全市场涨跌分布/黄白线；2) 两市量能与主力资金主线；"
                "3) 连板情绪与主线生命周期；4) 国家队宽基与外盘宏观信号；5) 重要消息面催化与次日重点观察方向。"
            )
            return {
                "description": "A 股全市场全景简报模板",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        if name == "portfolio_health_check":
            text = (
                "请并行调用 `get_portfolio_overview`、`get_watchlist`、`get_sentiment_cycle` 与 `get_intraday_strategies`，"
                "对当前持仓与自选池做全面体检：仓位暴露是否匹配当前情绪周期、逐票移动止盈/防守位、隐性赛道集中度风险、盘中做T机会及需重点盯防的弱势/排雷标的。"
            )
            return {
                "description": "模拟持仓与自选风控体检模板",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        raise ValueError(f"未知的 MCP Prompt: {name}")

    async def handle_jsonrpc(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        """处理单个标准 JSON-RPC 2.0 请求帧（通知帧无 id 时返回 None）。"""
        has_id = "id" in payload
        req_id = payload.get("id")
        method = str(payload.get("method") or "")
        params = payload.get("params") or {}

        # MCP JSON-RPC 通知帧（如 notifications/initialized）无需返回响应体
        if method.startswith("notifications/"):
            if not has_id:
                return None
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        try:
            if method == "initialize":
                req_ver = str(params.get("protocolVersion") or MCP_PROTOCOL_VERSION)
                chosen_ver = (
                    req_ver if req_ver in SUPPORTED_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSION
                )
                result: Any = {
                    "protocolVersion": chosen_ver,
                    "capabilities": {
                        "tools": {"listChanged": True},
                        "resources": {"subscribe": False, "listChanged": True},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {
                        "name": "alphapulse-mcp",
                        "version": __version__,
                    },
                    "instructions": (
                        "AlphaPulse A股全维度投研数据 MCP Server。"
                        "遇到中文股票名称可先调用 search_securities 或直接传中文名给个股工具；"
                        "分析全市场/连板/消息/竞价/持仓时请优先调用对应实时工具并严禁编造数据。"
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.list_tools()}
            elif method == "tools/call":
                tool_name = str(params.get("name") or "")
                tool_args = params.get("arguments") or {}
                defn = self._registry.get_definition(tool_name)
                if defn is None:
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32602, "message": f"未知的 MCP 工具: {tool_name}"},
                    }
                if defn.access_level == "propose_mutation":
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {
                            "code": -32602,
                            "message": f"安全边界拦截：外部 MCP 不允许直接执行变更提案工具 [{tool_name}]，请在本地终端操作",
                        },
                    }
                exec_res = await self._registry.execute(
                    tool_name, tool_args if isinstance(tool_args, dict) else {}
                )
                if exec_res.ok:
                    from app.api.sse_utils import safe_json_dumps, sanitize_json_value

                    tool_out = sanitize_json_value(exec_res.data or {})
                    result = {
                        "content": [
                            {
                                "type": "text",
                                "text": safe_json_dumps(tool_out),
                            }
                        ],
                        "structuredContent": tool_out,
                        "meta": {
                            "tool": exec_res.tool,
                            "label": exec_res.label,
                            "duration_ms": exec_res.duration_ms,
                            "summary": exec_res.summary,
                        },
                        "isError": False,
                    }
                else:
                    result = {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {"error": exec_res.error, "tool": tool_name},
                                    ensure_ascii=False,
                                ),
                            }
                        ],
                        "isError": True,
                    }
            elif method == "resources/list":
                result = {"resources": self.list_resources()}
            elif method == "resources/templates/list":
                result = {"resourceTemplates": self.list_resource_templates()}
            elif method == "resources/read":
                uri = str(params.get("uri") or "")
                result = await self.read_resource(uri)
            elif method == "prompts/list":
                result = {"prompts": self.list_prompts()}
            elif method == "prompts/get":
                p_name = str(params.get("name") or "")
                p_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                result = self.get_prompt(p_name, p_args)
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }

            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except ValueError as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": str(exc)},
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }

    async def handle_jsonrpc_payload(
        self, payload: dict[str, Any] | list[dict[str, Any]]
    ) -> dict[str, Any] | list[dict[str, Any]] | None:
        """处理单个对象或 JSON-RPC 2.0 批处理数组（批内并发执行并保持原顺序）。"""
        if isinstance(payload, list):
            dict_items = [item for item in payload if isinstance(item, dict)]
            if not dict_items:
                return None
            raw_res = await asyncio.gather(*(self.handle_jsonrpc(it) for it in dict_items))
            responses = [r for r in raw_res if r is not None]
            return responses if responses else None
        return await self.handle_jsonrpc(payload)
