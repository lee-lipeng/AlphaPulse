"""AlphaPulse 统一数据工具注册与执行中心（Single Source of Truth）。

职责：
1. 统一纳管所有内置数据工具与 `plugins/tools/*.py` 动态加载的外部工具插件；
2. 同步为内部 AI Function Calling、外部 MCP Server（HTTP + stdio）与 Open REST Tool Gateway
   提供一致的工具清单、OpenAI/MCP Schema 导出与并发安全执行能力；
3. 维护页面 ID/中文名称到核心数据工具的映射表，支撑「当前页面展示的全部数据 AI 皆可精准获取」。
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from loguru import logger

from app.core.plugin_manager import PluginCategory
from app.tools.base import BaseDataTool, ToolDefinition, ToolExecutionResult

if TYPE_CHECKING:
    from app.container import AppContainer


# 前端 15 个工作台页面（ID / 中文标签）到后端对应工具集的权威映射
PAGE_TOOL_MAPPING: dict[str, dict[str, Any]] = {
    "overview": {
        "page_id": "overview",
        "label": "行情首页",
        "route": "/",
        "tools": [
            "get_market_overview",
            "get_deep_market_insight",
            "get_macro_timing",
            "get_market_cycle_resonance",
            "get_watchlist",
            "get_portfolio_overview",
            "get_portfolio_performance_analytics",
        ],
        "description": "核心指数、全市场5300+涨跌分布、黄白线剪刀差、五维周期顶底共振灯、宏观择时、自选股与模拟持仓",
    },
    "intraday": {
        "page_id": "intraday",
        "label": "盘中机会",
        "route": "/intraday",
        "tools": ["get_intraday_strategies", "get_intraday_signal_history", "get_pre_market_plan"],
        "description": "盘中红绿灯总闸门、七大盘中策略实时信号、题材五维共振、封单衰减防炸雷达、持仓做T与历史胜率",
    },
    "auction": {
        "page_id": "auction",
        "label": "集合竞价",
        "route": "/auction",
        "tools": ["get_auction_radar", "get_pre_market_plan"],
        "description": "09:15试盘 vs 09:25定盘、爆量抢筹、真弱转强、核按钮预警与竞价强势板块",
    },
    "anomaly": {
        "page_id": "anomaly",
        "label": "资金异动",
        "route": "/anomaly",
        "tools": ["get_anomaly_and_capital", "get_intraday_strategies", "get_intraday_sector_radar", "get_sector_linkage_compare"],
        "description": "两市成交额与预测、后北向两融/汇率宏观资金、板块共振、异动流、板块进攻退潮双翼与五类角色分时联动对比",
    },
    "linkage": {
        "page_id": "linkage",
        "label": "短线联动",
        "route": "/linkage",
        "tools": ["get_intraday_sector_radar", "get_sector_linkage_compare", "get_sentiment_cycle"],
        "description": "盘中板块强度分时赛跑、资金进攻与退潮双翼雷达、电风扇轮动与跷跷板监测、五类核心角色同步分时对比、防拉高诱多诊断、负反馈墙与全网人气飙升榜",
    },
    "sentiment": {
        "page_id": "sentiment",
        "label": "涨停连板",
        "route": "/sentiment",
        "tools": ["get_sentiment_cycle", "get_deep_market_insight"],
        "description": "0-100情绪周期状态机、完整连板天梯与分层晋级率、涨停/炸板/跌停/昨涨停四池明细、主线生命周期、监管红线与龙虎榜",
    },
    "trend": {
        "page_id": "trend",
        "label": "趋势与板块",
        "route": "/trend",
        "tools": ["get_trend_and_rotation", "get_deep_market_insight", "get_macro_timing", "get_market_cycle_resonance", "analyze_left_right"],
        "description": "多指数趋势周期、市场宽度曲线、五维顶底共振温度计、大小盘/成长价值风格轮动、申万行业RRG象限与个股左右侧评测",
    },
    "global_macro": {
        "page_id": "global_macro",
        "label": "全球宏观",
        "route": "/global-macro",
        "tools": [
            "get_global_macro_regime",
            "get_global_liquidity_pulse",
            "get_central_bank_rates_and_curves",
            "get_global_macro_equity_playbook",
            "get_macro_timing",
        ],
        "description": "华尔街五层全球宏观分析驾驶舱：美元净流动性管道、G4扩表脉冲、全球央行利率矩阵、美债三因子拆解、桥水四象限、美元微笑、全球股市传导与黑天鹅预警",
    },
    "national": {
        "page_id": "national",
        "label": "ETF与国家队",
        "route": "/national-etf",
        "tools": ["get_national_etf_flow"],
        "description": "18大宽基ETF严格份额净申购资金流、国家队三因子疑似护盘评分与多季度持仓穿透",
    },
    "options": {
        "page_id": "options",
        "label": "期权与期指",
        "route": "/options",
        "tools": ["get_options_market_overview", "get_cffex_institution_positions"],
        "description": "9大A股场内股票期权每日PCR与QVIX恐慌指数、期权链T型报价/Max Pain最大痛点/持仓墙/Net GEX、中金所IF/IH/IC/IM/IO/MO/HO每日机构多空单与ETF期权龙虎榜",
    },
    "news": {
        "page_id": "news",
        "label": "资讯与公告",
        "route": "/news",
        "tools": ["get_news_catalyst"],
        "description": "财联社电报 + 金十数据 + 上市公司公告 + 同花顺扶摇四源去重快讯流、S/A/B/C催化分级与个股/题材关联",
    },
    "technical": {
        "page_id": "technical",
        "label": "个股分析",
        "route": "/technical",
        "tools": [
            "get_stock_kline_analysis",
            "get_stock_intraday_detail",
            "get_stock_fundamentals_and_risk",
            "get_stock_trade_plan",
            "run_pre_trade_checklist",
            "get_stock_options_fusion",
            "analyze_left_right",
            "get_news_catalyst",
        ],
        "description": "多周期K线与全套技术指标（含SuperTrend/TTM Squeeze/VCP/MFI/CMF/RS相对强度/套牢盘）、买前6项风控体检、四维资金画像、五档盘口、多周期共振、估值排雷与交易作战卡",
    },
    "screener": {
        "page_id": "screener",
        "label": "条件选股",
        "route": "/screener",
        "tools": ["list_screener_strategies", "run_strategy_screener", "run_strategy_backtest"],
        "description": "内置/自定义/外部插件选股策略清单、量化因子DSL、实时选股、T+1/3/5/10胜率与组合级事件回测实验室",
    },
    "agents": {
        "page_id": "agents",
        "label": "AI 深度研报",
        "route": "/agents",
        "tools": ["get_archived_research_reports", "get_system_overview"],
        "description": "已归档AI多空辩论研报与发布后真实收益回溯、双向MCP生态与数据工具状态",
    },
    "review": {
        "page_id": "review",
        "label": "每日复盘",
        "route": "/review",
        "tools": [
            "get_daily_review",
            "get_post_market_sentiment_replay",
            "get_deep_market_insight",
            "get_portfolio_performance_analytics",
            "get_sentiment_cycle",
            "get_anomaly_and_capital",
        ],
        "description": "指定交易日大盘量能、情绪、板块四时段强弱/卡位/共振分时复盘、龙虎榜席位画像、压异动雷达、六维核心观察池与次日三情景剧本、模拟账户净值曲线与MAE/MFE交易行为错题归因",
    },
    "notifications": {
        "page_id": "notifications",
        "label": "预警与推送",
        "route": "/notifications",
        "tools": ["get_system_overview"],
        "description": "定时推送自动化任务配置、自选股价格预警线与系统运行状态",
    },
    "settings": {
        "page_id": "settings",
        "label": "系统设置",
        "route": "/settings",
        "tools": ["get_system_overview", "get_data_lake_health"],
        "description": "系统健康状态、DuckDB 12表数据湖健康度与补齐、数据源熔断健康矩阵、已加载插件清单与模型网关状态",
    },
}

_LEGACY_PAGE_ALIASES: dict[str, str] = {
    "市场全景": "overview",
    "盘中实战策略": "intraday",
    "异动与资金": "anomaly",
    "连板与情绪": "sentiment",
    "趋势与左右侧": "trend",
    "全球宏观": "global_macro",
    "global-macro": "global_macro",
    "国家队与宽基": "national",
    "national_etf": "national",
    "national-etf": "national",
    "期权与机构多空": "options",
    "消息与公告": "news",
    "策略选股工厂": "screener",
    "多角色投研": "agents",
    "AI深度研报": "agents",
    "推送通道": "notifications",
    "系统配置": "settings",
}

_PAGE_LABEL_TO_ID: dict[str, str] = {
    **_LEGACY_PAGE_ALIASES,
    **{meta["label"]: pid for pid, meta in PAGE_TOOL_MAPPING.items()},
}


def resolve_page_id(page: str) -> str:
    """将页面中文名、路由或 page_id 规范化为标准 page_id。"""
    clean = (page or "").strip()
    if not clean:
        return "overview"
    low = clean.lower()
    if low in PAGE_TOOL_MAPPING:
        return low
    if clean in _PAGE_LABEL_TO_ID:
        return _PAGE_LABEL_TO_ID[clean]
    if low in _PAGE_LABEL_TO_ID:
        return _PAGE_LABEL_TO_ID[low]
    if low.startswith("/technical"):
        return "technical"
    for pid, meta in PAGE_TOOL_MAPPING.items():
        route = str(meta["route"])
        if route != "/" and low.startswith(route):
            return pid
        if clean in str(meta["label"]):
            return pid
    return "overview"


class AlphaPulseToolRegistry:
    """统一数据工具注册表与执行调度引擎。"""

    def __init__(self, container: AppContainer) -> None:
        self._c = container
        self._builtin_tools: dict[str, ToolDefinition] = {}

    def register(self, definition: ToolDefinition) -> None:
        """注册一个内置或动态数据工具（同名覆盖，支持热更新）。"""
        self._builtin_tools[definition.name] = definition

    def unregister(self, name: str) -> bool:
        """注销指定工具。"""
        return self._builtin_tools.pop(name, None) is not None

    def _collect_all_definitions(self) -> dict[str, ToolDefinition]:
        """合并内置工具与 PluginManager 中处于启用状态的 `PluginCategory.TOOL` 外部插件工具。"""
        merged: dict[str, ToolDefinition] = dict(self._builtin_tools)
        pm = getattr(self._c, "plugin_manager", None)
        if pm is not None:
            for desc in pm.list_by_category(PluginCategory.TOOL, enabled_only=True):
                inst = desc.instance
                try:
                    if isinstance(inst, ToolDefinition):
                        merged[inst.name] = inst
                    elif isinstance(inst, BaseDataTool):
                        merged[inst.tool_name] = inst.to_definition()
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"跳过无效外部工具插件 [{desc.plugin_id}]: {exc}")
        return merged

    def list_definitions(
        self,
        *,
        category: str | None = None,
        page: str | None = None,
        tag: str | None = None,
    ) -> list[ToolDefinition]:
        """按分类、页面或标签筛选当前全部可用工具定义。"""
        items = list(self._collect_all_definitions().values())
        if category and category.upper() != "ALL":
            cat_low = category.strip().lower()
            items = [t for t in items if t.category.lower() == cat_low]
        if page and page.upper() != "ALL":
            pid = resolve_page_id(page)
            items = [
                t
                for t in items
                if pid in t.pages
                or page in t.pages
                or any(resolve_page_id(tp) == pid for tp in t.pages)
                or not t.pages
            ]
        if tag:
            tag_low = tag.strip().lower()
            items = [t for t in items if any(tag_low == tg.lower() for tg in t.tags)]
        return items

    def get_definition(self, name: str) -> ToolDefinition | None:
        """按名称获取已注册的可用工具定义。"""
        return self._collect_all_definitions().get(name)

    def to_mcp_tools(self) -> list[dict[str, Any]]:
        """导出供 MCP `tools/list` 使用的工具列表。"""
        return [t.to_mcp_tool() for t in self.list_definitions()]

    def to_openai_tools(
        self, *, category: str | None = None, page: str | None = None
    ) -> list[dict[str, Any]]:
        """导出供 OpenAI / LiteLLM Function Calling 使用的标准 `tools` 数组。"""
        return [t.to_openai_tool() for t in self.list_definitions(category=category, page=page)]

    def to_catalog_items(
        self,
        *,
        category: str | None = None,
        page: str | None = None,
        tag: str | None = None,
    ) -> list[dict[str, Any]]:
        """导出完整工具目录（含分类、适用页面与标签）。"""
        return [
            t.to_catalog_dict()
            for t in self.list_definitions(category=category, page=page, tag=tag)
        ]

    def list_page_mappings(self) -> list[dict[str, Any]]:
        """返回全终端页面与数据工具映射清单。"""
        return list(PAGE_TOOL_MAPPING.values())

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout_override: float | None = None,
    ) -> ToolExecutionResult:
        """安全执行指定工具，统一处理超时、异常隔离、耗时统计与人类可读摘要。"""
        t0 = time.perf_counter()
        args = arguments if isinstance(arguments, dict) else {}
        defn = self.get_definition(name)
        if defn is None:
            return ToolExecutionResult(
                tool=name,
                label=name,
                ok=False,
                duration_ms=0,
                error=f"未知或未启用的数据工具: {name}",
                arguments=args,
            )

        timeout = float(timeout_override or defn.timeout_sec or 25.0)
        try:
            raw_data = await asyncio.wait_for(defn.handler(self._c, args), timeout=timeout)
            data = raw_data if isinstance(raw_data, dict) else {"value": raw_data}
            duration_ms = int((time.perf_counter() - t0) * 1000)
            summary = ""
            if defn.summarizer is not None:
                try:
                    summary = defn.summarizer(data)
                except Exception:  # noqa: BLE001
                    summary = ""
            if not summary:
                summary = f"{defn.label} 查询完成"
            return ToolExecutionResult(
                tool=defn.name,
                label=defn.label,
                ok=True,
                duration_ms=duration_ms,
                data=data,
                summary=summary,
                arguments=args,
            )
        except TimeoutError:
            duration_ms = int((time.perf_counter() - t0) * 1000)
            logger.warning(f"数据工具执行超时 [{defn.name}] ({timeout:.1f}s)")
            return ToolExecutionResult(
                tool=defn.name,
                label=defn.label,
                ok=False,
                duration_ms=duration_ms,
                error=f"工具 {defn.label} 查询超时（>{timeout:.0f}s）",
                arguments=args,
            )
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.perf_counter() - t0) * 1000)
            logger.warning(f"数据工具执行异常 [{defn.name}]: {exc}")
            return ToolExecutionResult(
                tool=defn.name,
                label=defn.label,
                ok=False,
                duration_ms=duration_ms,
                error=f"{type(exc).__name__}: {exc}",
                arguments=args,
            )

    async def execute_batch(
        self,
        calls: list[dict[str, Any]],
        *,
        max_concurrency: int = 6,
    ) -> list[ToolExecutionResult]:
        """并发批量执行多个工具调用（带并发上限保护）。"""
        if not calls:
            return []
        sem = asyncio.Semaphore(max(1, min(max_concurrency, 12)))

        async def _run_one(item: dict[str, Any]) -> ToolExecutionResult:
            tool_name = str(item.get("tool") or item.get("name") or "").strip()
            tool_args = item.get("arguments")
            async with sem:
                return await self.execute(
                    tool_name,
                    tool_args if isinstance(tool_args, dict) else {},
                )

        return list(await asyncio.gather(*[_run_one(c) for c in calls]))
