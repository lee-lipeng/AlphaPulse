"""AlphaPulse 全量内置数据工具集注册（覆盖全部 14 个工作台页面、个股/行情/连板/消息/持仓/复盘与远端扶摇 MCP 桥接）。

所有工具注册至 `AlphaPulseToolRegistry` 后，自动同步暴露给：
1. 内部 AI 助手（Function Calling / ReAct 降级）；
2. AlphaPulse MCP Server（Streamable HTTP + stdio）；
3. Open REST Tool Gateway（`/api/v1/tools/*`）。
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from app.core.symbol import normalize_symbol
from app.tools.base import ToolDefinition
from app.tools.facade import (
    resolve_symbol_or_name,
)
from app.tools.registry import AlphaPulseToolRegistry

if TYPE_CHECKING:
    from app.container import AppContainer




def register_macro_tools(registry: AlphaPulseToolRegistry) -> None:
    async def _query_fuyao_mcp(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        fuyao = getattr(c, "fuyao_mcp", None)
        if fuyao is None or not fuyao.is_configured:
            return {
                "configured": False,
                "message": "尚未配置同花顺·扶摇免费 API Key，无法调用远端扶摇 MCP 工具。请使用本地免费工具集，或在「系统配置」中填入扶摇 Key。",
            }
        action = str(args.get("action") or "list").strip().lower()
        if action == "list":
            return await fuyao.probe()
        domain = str(args.get("domain") or "a-share").strip()
        tool_name = str(args.get("tool_name") or "").strip()
        if not tool_name:
            raise ValueError("action='call' 时必须提供 tool_name 参数")
        tool_args = args.get("arguments") if isinstance(args.get("arguments"), dict) else {}
        data = await fuyao.call_tool(domain=domain, tool_name=tool_name, arguments=tool_args, timeout=10.0)
        return {"domain": domain, "tool_name": tool_name, "result": data}

    registry.register(
        ToolDefinition(
            name="query_fuyao_mcp",
            label="同花顺扶摇 MCP 六域桥接",
            category="external",
            description=(
                "桥接调用同花顺·扶摇远端官方六域 90+ 项金融 MCP 工具"
                "（分域：a-share / a-share-index / fund / meta / futures / options）。"
                "当本地工具无法满足某些专项财务/成分股/基金回测/期货持仓基差/期权合约查询且用户已配置扶摇 Key 时，"
                "可先 action='list' 查看可用工具，再 action='call' 调用。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "call"], "default": "list"},
                    "domain": {
                        "type": "string",
                        "enum": ["a-share", "a-share-index", "fund", "meta", "futures", "options"],
                        "default": "a-share",
                    },
                    "tool_name": {"type": "string", "description": "action='call' 时目标扶摇工具名"},
                    "arguments": {"type": "object", "description": "action='call' 时传给扶摇工具的参数字典"},
                },
            },
            handler=_query_fuyao_mcp,
            pages=("agents", "settings"),
            tags=("fuyao", "mcp", "remote", "bridge"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"扶摇工具 {d.get('tool_name')} 调用完成"
                if d.get("tool_name")
                else str(d.get("message") or "扶摇 MCP 状态已查询")
            ),
        )
    )

    async def _get_fuyao_stock_intel(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        """聚合扶摇 REST 独占个股深度情报（分时新闻、公告与官方结构化解读、机构龙虎榜、异动解读与监管监控）。"""
        prov = c.data_router.get_provider("fuyao")
        if prov is None or not prov.is_available() or not hasattr(prov, "fetch_stock_notices"):
            return {
                "configured": False,
                "message": "尚未配置同花顺·扶摇 API Key 或今日额度已满，无法拉取扶摇个股深度情报。",
            }
        raw_query = str(args.get("symbol") or args.get("query") or "").strip()
        if not raw_query:
            raise ValueError("必须提供 symbol 或股票简称")
        resolved_sym, resolved_name = await resolve_symbol_or_name(c, raw_query)
        norm = normalize_symbol(resolved_sym)
        sym = norm.standard

        async def _safe(coro: Any, default: Any) -> Any:
            try:
                return await asyncio.wait_for(coro, timeout=5.0)
            except Exception:  # noqa: BLE001
                return default

        notices_raw, timeline_raw, inst_raw, anom_list, abn_raw = await asyncio.gather(
            _safe(prov.fetch_stock_notices(sym, limit=8), {}),
            _safe(prov.fetch_stock_timeline_news(sym, size=8), {}),
            _safe(prov.fetch_dragon_tiger_stock_institution(sym), {}),
            _safe(prov.fetch_anomaly_analysis_stock([sym]), []),
            _safe(prov.fetch_abnormal_monitor_list(state="current", page=1, size=30), {}),
        )

        notices = list((notices_raw.get("items") or [])[:8]) if isinstance(notices_raw, dict) else []
        latest_notice_detail: dict[str, Any] | None = None
        if notices and notices[0].get("seq"):
            latest_notice_detail = await _safe(prov.fetch_notice_detail(str(notices[0]["seq"])), None)

        abn_hit = None
        for m in (abn_raw.get("item") or []) if isinstance(abn_raw, dict) else []:
            if isinstance(m, dict) and str(m.get("thscode") or "").upper() == sym:
                abn_hit = m
                break

        return {
            "configured": True,
            "symbol": sym,
            "name": resolved_name,
            "abnormal_monitor": abn_hit,
            "anomaly_analysis": anom_list[:3] if isinstance(anom_list, list) else [],
            "dragon_tiger_institution": inst_raw if isinstance(inst_raw, dict) else {},
            "notices": [
                {
                    "seq": n.get("seq"),
                    "title": n.get("title"),
                    "date": n.get("date"),
                    "url": n.get("pc_url"),
                }
                for n in notices
            ],
            "latest_notice_interpretation": latest_notice_detail,
            "timeline_news": [
                {
                    "title": t.get("title"),
                    "source": t.get("source"),
                    "summary": str(t.get("summary") or "")[:240],
                    "url": t.get("jump_url"),
                }
                for t in ((timeline_raw.get("items") or [])[:8] if isinstance(timeline_raw, dict) else [])
            ],
        }

    registry.register(
        ToolDefinition(
            name="get_fuyao_stock_intel",
            label="扶摇个股深度情报（新闻/公告解读/机构龙虎榜）",
            category="external",
            description=(
                "直连同花顺·扶摇最新 REST 专属接口，一键并发获取个股分时新闻、最新公告列表及首条公告结构化解读、"
                "单股龙虎榜机构买卖金额、当日异动原因解读与交易所严重异动监控状态。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "A 股标准代码或股票简称，如 600519.SH 或 贵州茅台"},
                },
                "required": ["symbol"],
            },
            handler=_get_fuyao_stock_intel,
            pages=("research", "agents", "risk"),
            tags=("fuyao", "news", "notice", "dragon_tiger", "anomaly"),
            timeout_sec=12.0,
            summarizer=lambda d: (
                f"{d.get('name', d.get('symbol', ''))}：公告 {len(d.get('notices') or [])} 条 · "
                f"分时新闻 {len(d.get('timeline_news') or [])} 条"
                if d.get("configured")
                else str(d.get("message") or "未配置扶摇 Key")
            ),
        )
    )

    # =========================================================================
    # 10. 华尔街全球宏观经济与资金流向分析工具集（Copilot + MCP + REST Gateway 共享）
    # =========================================================================
    async def _get_global_macro_regime(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        ov = await c.global_macro_engine.get_overview(include_live_anchors=True, auto_bootstrap=True)
        cr = ov.get("cycle_risk") or {}
        return {
            "as_of": ov.get("as_of"),
            "data_mode": ov.get("data_mode"),
            "data_mode_label": ov.get("data_mode_label"),
            "banner": ov.get("banner"),
            "quadrant": {k: v for k, v in (cr.get("quadrant") or {}).items() if k != "trajectory"},
            "dollar_smile": cr.get("dollar_smile"),
            "recession_credit_radar": cr.get("recession_credit_radar"),
            "black_swan_alerts": ov.get("black_swan_alerts") or [],
        }

    registry.register(
        ToolDefinition(
            name="get_global_macro_regime",
            label="全球宏观周期四象限与风险雷达",
            category="macro",
            description=(
                "获取当前华尔街全球宏观状态总控台：桥水增长-通胀四象限定位、美元微笑曲线位置、"
                "萨姆规则/SLOOS银行信贷/高收益债HY OAS/NFCI风险温度计、以及活跃的全球宏观黑天鹅预警。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_global_macro_regime,
            pages=("global_macro", "overview", "trend", "agents"),
            tags=("global_macro", "cycle", "quadrant", "dollar_smile", "recession", "全球宏观"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"{(d.get('banner') or {}).get('cycle_quadrant_label', '')} · "
                f"{(d.get('banner') or {}).get('dollar_smile_label', '')} · "
                f"风险温度 {(d.get('banner') or {}).get('risk_temperature', '-')}/100"
            ),
        )
    )

    async def _get_global_liquidity_pulse(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        ov = await c.global_macro_engine.get_overview(include_live_anchors=False, auto_bootstrap=True)
        liq = dict(ov.get("liquidity") or {})
        if isinstance(liq.get("usd_net_liquidity"), dict):
            liq["usd_net_liquidity"] = {k: v for k, v in liq["usd_net_liquidity"].items() if k != "history"}
        if isinstance(liq.get("china_credit_pulse"), dict):
            liq["china_credit_pulse"] = {k: v for k, v in liq["china_credit_pulse"].items() if k != "history"}
        return {"as_of": ov.get("as_of"), "data_mode": ov.get("data_mode"), "liquidity": liq}

    registry.register(
        ToolDefinition(
            name="get_global_liquidity_pulse",
            label="全球流动性与美元管道脉冲",
            category="macro",
            description=(
                "获取美元净流动性精确拆解(WALCL - WDTGAL - RRPONTSYD)、商业银行准备金与贴现窗口/SRF管道压力、"
                "G4央行扩表扩散度、以及中国M1-M2剪刀差、社融增量、LPR与存准率脉冲。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_global_liquidity_pulse,
            pages=("global_macro", "overview", "national"),
            tags=("liquidity", "fed", "walcl", "tga", "rrp", "m2", "社融", "全球流动性"),
            timeout_sec=20.0,
            summarizer=lambda d: f"{(d.get('liquidity') or {}).get('signal', '待同步')}",
        )
    )

    async def _get_central_bank_rates_and_curves(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        ov = await c.global_macro_engine.get_overview(include_live_anchors=False, auto_bootstrap=True)
        rates = dict(ov.get("rates") or {})
        if isinstance(rates.get("us10y_decomposition"), dict):
            rates["us10y_decomposition"] = {k: v for k, v in rates["us10y_decomposition"].items() if k != "history"}
        return {"as_of": ov.get("as_of"), "rates": rates}

    registry.register(
        ToolDefinition(
            name="get_central_bank_rates_and_curves",
            label="全球央行利率矩阵与美债三因子拆解",
            category="macro",
            description=(
                "获取全球11大主要央行政策利率与加降息扩散指数、美中2Y/5Y/10Y/30Y国债收益率曲线与20日形态(牛陡/熊陡/牛平/熊平)，"
                "以及美债10Y三因子拆解(TIPS实际利率 + 盈亏平衡通胀 + Kim-Wright期限溢价)。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_central_bank_rates_and_curves,
            pages=("global_macro", "trend"),
            tags=("rates", "yield_curve", "central_bank", "tips", "term_premium", "央行利率"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"{((d.get('rates') or {}).get('cb_diffusion') or {}).get('label', '')} · "
                f"曲线 {((d.get('rates') or {}).get('curve_regime') or {}).get('label', '')}"
            ),
        )
    )

    async def _get_global_macro_equity_playbook(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        ov = await c.global_macro_engine.get_overview(include_live_anchors=True, auto_bootstrap=True)
        return {
            "as_of": ov.get("as_of"),
            "data_mode": ov.get("data_mode"),
            "banner": ov.get("banner"),
            "playbook": ov.get("playbook"),
            "cross_asset_anchors": ov.get("cross_asset_anchors") or [],
            "upcoming_calendar": (ov.get("calendar") or [])[:15],
        }

    registry.register(
        ToolDefinition(
            name="get_global_macro_equity_playbook",
            label="全球股市资金流向传导与大类配置剧本",
            category="macro",
            description=(
                "基于全球流动性、实际利率、增长-通胀周期与美元微笑，输出美股科技/标普/欧日/新兴市场/港股/A股/黄金/美债/中债/商品"
                "10大资产客观顺逆风打分，并映射至A股风格倾斜、国内全天候ETF与A股五维晴雨表内外共振诊断，附Top3机会与风险证伪红线。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_global_macro_equity_playbook,
            pages=("global_macro", "overview", "national", "agents"),
            tags=("playbook", "equity_allocation", "capital_flow", "资产配置", "股市传导"),
            timeout_sec=20.0,
            summarizer=lambda d: str((d.get("playbook") or {}).get("cio_headline") or "全球股市传导剧本已生成"),
        )
    )

    async def _get_global_capital_flows_cot(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        ov = await c.global_macro_engine.get_overview(include_live_anchors=True, auto_bootstrap=True)
        fp = ov.get("flows_positioning") or {}
        rai = dict((ov.get("cycle_risk") or {}).get("open_rai") or {})
        rai.pop("history", None)
        return {
            "as_of": ov.get("as_of"),
            "open_rai": rai,
            "dollar_smile": (ov.get("cycle_risk") or {}).get("dollar_smile"),
            "yen_carry_fragility": fp.get("yen_carry_fragility"),
            "cot_as_of": fp.get("cot_as_of"),
            "cot_positioning": fp.get("cot_positioning") or [],
            "global_etf_flows": fp.get("global_etf_flows") or [],
            "cross_asset_ratios": fp.get("cross_asset_ratios") or [],
        }

    registry.register(
        ToolDefinition(
            name="get_global_capital_flows_cot",
            label="华尔街聪明钱持仓(COT)、日元套息与跨境ETF流向",
            category="macro",
            description=(
                "获取 11 大期货品种 CFTC COT 周度机构持仓（Asset Manager / Leveraged Funds / Managed Money 52W分位与156W Z-Score）、"
                "日元套息交易脆弱度仪表盘、Open-RAI 风险偏好指数、全球 13 只核心 ETF 5D/20D/60D 动量及 5 大跨资产资金流比率。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_global_capital_flows_cot,
            pages=("global_macro", "overview", "national", "agents"),
            tags=("cot", "cftc", "yen_carry", "open_rai", "etf_flows", "聪明钱", "资金流向"),
            timeout_sec=20.0,
            summarizer=lambda d: (
                f"Open-RAI {(d.get('open_rai') or {}).get('score', '-')} · "
                f"日元套息脆弱度 {(d.get('yen_carry_fragility') or {}).get('score', '-')}/100 · "
                f"COT {len(d.get('cot_positioning') or [])} 品种"
            ),
        )
    )

    async def _get_global_macro_calendar(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        ov = await c.global_macro_engine.get_overview(include_live_anchors=False, auto_bootstrap=True)
        cr = ov.get("cycle_risk") or {}
        oecd = dict(cr.get("oecd_cli") or {})
        oecd.pop("history", None)
        return {
            "as_of": ov.get("as_of"),
            "calendar_count": len(ov.get("calendar") or []),
            "calendar": (ov.get("calendar") or [])[:30],
            "oecd_cli": oecd,
            "imf_weo": cr.get("imf_weo"),
            "bis_debt_radar": cr.get("bis_debt_radar") or [],
        }

    registry.register(
        ToolDefinition(
            name="get_global_macro_calendar",
            label="全球重磅宏观日历与 OECD/IMF/BIS 前瞻周期",
            category="macro",
            description=(
                "获取前 2 日至未来 7 日全球 S/A/B 级重磅宏观事件日历与预期差 Surprise，"
                "以及 OECD CLI 综合领先指标、IMF WEO 中长期增长/通胀/债务预测和 BIS 私营信贷缺口/偿债率雷达。"
            ),
            input_schema={"type": "object", "properties": {}},
            handler=_get_global_macro_calendar,
            pages=("global_macro", "overview", "agents"),
            tags=("calendar", "oecd_cli", "imf_weo", "bis_debt", "宏观日历", "前瞻预测"),
            timeout_sec=20.0,
            summarizer=lambda d: f"全球重点宏观事件 {d.get('calendar_count', 0)} 条 · OECD/IMF 前瞻底座已加载",
        )
    )

    async def _get_cross_layer_resonance(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        return await c.fusion_engine.get_cross_layer_resonance(
            force_refresh=bool(args.get("force_refresh", False))
        )

    registry.register(
        ToolDefinition(
            name="get_cross_layer_resonance",
            label="全市场六层资金流向共振雷达与事件风险护栏",
            category="macro",
            description=(
                "统一量化融合 L1 全球宏观与跨境外资、L2 国家队宽基 ETF、L3 期权与中金所机构、"
                "L4 国内 5 维周期与宽度、L5 行业 RRG 轮动、L6 短线情绪六层动能（-100~+100），"
                "自动识别机构左侧托底共振、高位派发背离、内外资分裂及未来 72h 重大宏观/交割/持仓事件护栏。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "force_refresh": {"type": "boolean", "description": "是否跳过热缓存实时重算"},
                },
            },
            handler=_get_cross_layer_resonance,
            pages=("overview", "global_macro", "intraday", "options", "national", "review", "agents"),
            tags=("cross_layer", "resonance", "divergence", "event_guard", "六层资金", "共振雷达"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"六层资金共振：{d.get('regime_label', '-')} ({float(d.get('composite_score') or 0):+.1f}) · "
                f"背离/共振信号 {len(d.get('divergences') or [])} 项"
            ),
        )
    )

    async def _get_stock_hologram(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        sym = str(args.get("symbol") or "").strip()
        if not sym:
            raise ValueError("缺少必填参数 symbol")
        raw_amt = args.get("planned_amount_yuan")
        planned = float(raw_amt) if raw_amt is not None else 50_000.0
        planned = max(0.0, min(planned, 100_000_000.0))
        return await c.fusion_engine.build_stock_hologram(sym, planned_amount_yuan=planned)

    registry.register(
        ToolDefinition(
            name="get_stock_hologram",
            label="个股八维全息评分雷达与买前组合边际体检",
            category="stock",
            description=(
                "打通全球宏观顺逆风、行业RRG轮动、72h新闻催化、短线情绪身位、技术筹码、排雷基本面、"
                "宽基衍生品风向与现有持仓60D边际相关性/行业集中度，给出0~100八维共振体检与买前组合压力评估。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "股票或ETF代码，如 600519.SH"},
                    "planned_amount_yuan": {"type": "number", "description": "拟买入金额（元），默认 50000"},
                },
                "required": ["symbol"],
            },
            handler=_get_stock_hologram,
            pages=("technical", "agents", "overview", "screener"),
            tags=("hologram", "pre_trade", "stock_score", "portfolio_fit", "八维全息", "组合体检"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"{d.get('name', d.get('symbol', ''))} 八维全息 {d.get('composite_score', '-')}/100 · {d.get('verdict', '')}"
            ),
        )
    )

    async def _get_macro_market_analogues(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        raw_k = args.get("top_k")
        raw_fwd = args.get("forward_days")
        top_k = max(1, min(int(raw_k) if raw_k is not None else 5, 10))
        fwd = max(5, min(int(raw_fwd) if raw_fwd is not None else 20, 60))
        return await c.fusion_engine.find_macro_market_analogues(top_k=top_k, forward_days=fwd)

    registry.register(
        ToolDefinition(
            name="get_macro_market_analogues",
            label="多维跨市场历史相似状态检索（20D后验大类胜率）",
            category="macro",
            description=(
                "联合当前全球 VIX、美债 10Y 实际利率、铜金比代理、沪深 300 股债性价比 ERP、"
                "A股 MA20 市场宽度与短线情绪特征向量，在 DuckDB 历史时间轴中检索最相似窗口，"
                "返回真实 20 日后验沪深 300/创业板/黄金胜率与中位数收益统计。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "top_k": {"type": "integer", "description": "最相似窗口数量，默认 5"},
                    "forward_days": {"type": "integer", "description": "后验统计交易日数，默认 20"},
                },
            },
            handler=_get_macro_market_analogues,
            pages=("global_macro", "overview", "screener", "agents"),
            tags=("analogues", "history_rhymes", "macro_regime", "历史相似", "后验统计"),
            timeout_sec=15.0,
            summarizer=lambda d: (
                f"历史相似跨市场窗口 {len(d.get('matches') or [])} 个（对齐 {len(d.get('active_features') or [])} 维特征）"
            ),
        )
    )
