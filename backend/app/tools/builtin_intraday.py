"""AlphaPulse 全量内置数据工具集注册（覆盖全部 14 个工作台页面、个股/行情/连板/消息/持仓/复盘与远端扶摇 MCP 桥接）。

所有工具注册至 `AlphaPulseToolRegistry` 后，自动同步暴露给：
1. 内部 AI 助手（Function Calling / ReAct 降级）；
2. AlphaPulse MCP Server（Streamable HTTP + stdio）；
3. Open REST Tool Gateway（`/api/v1/tools/*`）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.tools.base import ToolDefinition
from app.tools.registry import AlphaPulseToolRegistry

if TYPE_CHECKING:
    from app.container import AppContainer


from .tool_payloads import _compact_pool_item


def register_intraday_tools(registry: AlphaPulseToolRegistry) -> None:
    async def _get_sentiment_cycle(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        exclude_st = bool(args.get("exclude_st", True))
        include_pools = bool(args.get("include_pools", True))
        pool_limit = max(5, min(int(args.get("pool_limit") or 30), 100))
        theme_filter = str(args.get("theme") or "").strip().lower()
        min_boards = max(0, int(args.get("min_boards") or 0))

        data = await c.short_term_engine.get_sentiment_and_ladder(exclude_st=exclude_st)
        pools = data.get("pools") or {}
        lu_all = pools.get("limit_up") or []
        zb_all = pools.get("broken") or []
        dt_all = pools.get("limit_down") or []
        prev_all = pools.get("prev_limit_up") or []

        def _filter_rows(rows: list[dict[str, Any]], check_boards: bool = False) -> list[dict[str, Any]]:
            out_rows: list[dict[str, Any]] = []
            for r in rows:
                if theme_filter:
                    hay = f"{r.get('theme', '')} {r.get('industry', '')} {r.get('name', '')}".lower()
                    if theme_filter not in hay:
                        continue
                if check_boards and min_boards > 0:
                    if int(r.get("continuous_boards") or 1) < min_boards:
                        continue
                out_rows.append(_compact_pool_item(r))
            return out_rows

        lu_filtered = _filter_rows(lu_all, check_boards=True)
        zb_filtered = _filter_rows(zb_all)
        dt_filtered = _filter_rows(dt_all)
        prev_filtered = _filter_rows(prev_all)

        # 完整保留所有连板高度梯队（按连板高度降序），每个梯队保留完整/前 20 只真实连板个股
        raw_ladder = data.get("ladder") or []
        ladder_clean: list[dict[str, Any]] = []
        for grp in raw_ladder:
            lvl = int(grp.get("board_level") or grp.get("boards") or 0)
            stocks_in_grp = grp.get("stocks") or []
            if theme_filter:
                stocks_in_grp = [
                    s
                    for s in stocks_in_grp
                    if theme_filter in f"{s.get('theme', '')} {s.get('name', '')}".lower()
                ]
            if min_boards > 0 and lvl < min_boards:
                continue
            if theme_filter and not stocks_in_grp:
                continue
            ladder_clean.append(
                {
                    "board_level": lvl,
                    "boards": lvl,
                    "label": grp.get("label"),
                    "count": grp.get("count", len(stocks_in_grp)),
                    "promotion_rate": grp.get("promotion_rate"),
                    "stocks": [_compact_pool_item(s) for s in stocks_in_grp[:20]],
                }
            )

        result: dict[str, Any] = {
            "data_status": data.get("data_status"),
            "session": data.get("session"),
            "source": data.get("source"),
            "exclude_st": data.get("exclude_st", exclude_st),
            "lhb_trade_date": data.get("lhb_trade_date"),
            "sentiment": data.get("sentiment"),
            "theme_lifecycles": data.get("theme_lifecycles") or [],
            "regulatory_watch": data.get("regulatory_watch") or [],
            "ladder": ladder_clean,
            "ladder_top": ladder_clean[:5],  # 保持与历史 MCP 字段名兼容
            "limit_up_count": len(lu_all),
            "broken_count": len(zb_all),
            "limit_down_count": len(dt_all),
            "prev_limit_up_count": len(prev_all),
            "dragon_tiger": (data.get("dragon_tiger") or [])[:20],
            "sentiment_history_recent": (data.get("history") or [])[-10:],
        }
        if include_pools:
            result["pools"] = {
                "limit_up": lu_filtered[:pool_limit],
                "broken": zb_filtered[: min(pool_limit, 25)],
                "limit_down": dt_filtered[: min(pool_limit, 25)],
                "prev_limit_up": prev_filtered[: min(pool_limit, 20)],
            }
        return result

    registry.register(
        ToolDefinition(
            name="get_sentiment_cycle",
            label="连板天梯与情绪全景",
            category="short_term",
            description=(
                "获取「连板与情绪」页面全部真实数据：0-100 短线情绪周期温度、六阶段定性、仓位纪律与策略建议；"
                "完整连板天梯各高度全部真实个股与分层晋级率；涨停池、炸板池、跌停池、昨日涨停池真实股票明细；"
                "主线题材生命周期、连板异动监管红线监控、龙虎榜焦点与近期情绪历史曲线。支持按题材关键词和最低连板数过滤。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "exclude_st": {"type": "boolean", "default": True, "description": "是否剔除 ST/*ST 股"},
                    "include_pools": {"type": "boolean", "default": True, "description": "是否返回涨停/炸板/跌停/昨日涨停四池真实明细"},
                    "pool_limit": {"type": "integer", "default": 30, "minimum": 5, "maximum": 100, "description": "单池最多返回个股数量"},
                    "theme": {"type": "string", "default": "", "description": "可选：按题材或行业关键词筛选连板与涨停股"},
                    "min_boards": {"type": "integer", "default": 0, "minimum": 0, "description": "可选：最低连板数过滤（例如 2 表示仅看 2 板及以上连板股）"},
                },
            },
            handler=_get_sentiment_cycle,
            pages=("sentiment", "review"),
            tags=("sentiment", "ladder", "limit_up", "dragon_tiger", "short_term"),
            timeout_sec=30.0,
            summarizer=lambda d: (
                f"情绪 {(d.get('sentiment') or {}).get('score', '-')}分"
                f"({(d.get('sentiment') or {}).get('stage', '-')}) · "
                f"涨停 {d.get('limit_up_count', 0)} / 炸板 {d.get('broken_count', 0)} / "
                f"最高 {(d.get('sentiment') or {}).get('max_continuous_board', 0)}板"
            ),
        )
    )

    async def _get_auction_radar(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        tab = str(args.get("tab") or "all").strip().lower()
        limit = max(5, min(int(args.get("limit") or 20), 60))
        data = await c.short_term_engine.get_auction_analysis()
        tabs = data.get("tabs") or {}
        if tab in ("volume_burst", "weak_to_strong", "rush_buy", "nuclear_drop"):
            selected_tabs = {tab: (tabs.get(tab) or [])[:limit]}
        else:
            selected_tabs = {
                k: (v or [])[:limit] for k, v in tabs.items() if isinstance(v, list)
            }
        return {
            "data_status": data.get("data_status"),
            "status_note": data.get("status_note"),
            "as_of": data.get("as_of"),
            "trade_date": data.get("trade_date"),
            "session": data.get("session"),
            "source": data.get("source"),
            "sample_count": data.get("sample_count"),
            "benchmark": data.get("benchmark"),
            "tabs": selected_tabs,
            "sectors": (data.get("sectors") or [])[:15],
        }

    registry.register(
        ToolDefinition(
            name="get_auction_radar",
            label="集合竞价雷达",
            category="short_term",
            description=(
                "获取「集合竞价」页面全部真实数据：09:15试盘 vs 09:25定盘风向标、爆量抢筹(volume_burst)、"
                "真弱转强(weak_to_strong)、抢筹(rush_buy)、核按钮预警(nuclear_drop)四大榜单真实标的及竞价强势板块排行。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "tab": {
                        "type": "string",
                        "enum": ["all", "volume_burst", "weak_to_strong", "rush_buy", "nuclear_drop"],
                        "default": "all",
                        "description": "可选：只看特定竞价分榜或全部",
                    },
                    "limit": {"type": "integer", "default": 20, "minimum": 5, "maximum": 60},
                },
            },
            handler=_get_auction_radar,
            pages=("auction",),
            tags=("auction", "weak_to_strong", "nuclear", "short_term"),
            timeout_sec=25.0,
            summarizer=lambda d: (
                f"{(d.get('benchmark') or {}).get('verdict', '竞价雷达')} · "
                f"弱转强 {(d.get('benchmark') or {}).get('weak_to_strong_count', 0)}只 · "
                f"核按钮 {(d.get('benchmark') or {}).get('nuclear_count', 0)}只"
            ),
        )
    )

    async def _get_anomaly_and_capital(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        limit = max(5, min(int(args.get("limit") or 20), 40))
        theme_kw = str(args.get("theme") or "").strip().lower()
        data = await c.short_term_engine.get_anomaly_and_capital_flow()
        anomalies = data.get("anomalies") or []
        sector_flows = data.get("sector_flows") or []
        inflow_top = data.get("stock_inflow_top") or []
        outflow_top = data.get("stock_outflow_top") or []

        if theme_kw:
            anomalies = [
                a for a in anomalies
                if theme_kw in f"{a.get('theme', '')} {a.get('name', '')} {a.get('type') or a.get('event_type', '')}".lower()
            ]
            sector_flows = [
                s for s in sector_flows
                if theme_kw in f"{s.get('theme', '')} {s.get('leader_name', '')}".lower()
            ]
            inflow_top = [
                s for s in inflow_top
                if theme_kw in f"{s.get('theme', '')} {s.get('name', '')}".lower()
            ]
            outflow_top = [
                s for s in outflow_top
                if theme_kw in f"{s.get('theme', '')} {s.get('name', '')}".lower()
            ]

        return {
            "data_status": data.get("data_status"),
            "flow_source": data.get("flow_source"),
            "session": data.get("session"),
            "liquidity_overview": data.get("liquidity_overview"),
            "post_northbound_macro": data.get("post_northbound_macro"),
            "sector_resonances": data.get("sector_resonances") or [],
            "anomalies": anomalies[:limit],
            "sector_flows": sector_flows[:limit],
            "stock_inflow_top": inflow_top[:limit],
            "stock_outflow_top": outflow_top[:limit],
            "capital_divergences": (data.get("capital_divergences") or [])[:12],
        }

    registry.register(
        ToolDefinition(
            name="get_anomaly_and_capital",
            label="异动流与主力资金",
            category="short_term",
            description=(
                "获取「异动与资金」页面全部真实数据：两市成交额与全天量能预测、后北向时代两融/陆股通占比/离岸人民币汇率、"
                "盘中板块共振事件、实时个股异动流、行业板块主力资金流向排行、个股主力净流入与净流出 TOP 榜及量价资金背离警示。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "default": 20, "minimum": 5, "maximum": 40},
                    "theme": {"type": "string", "default": "", "description": "可选：按行业或题材关键词过滤"},
                },
            },
            handler=_get_anomaly_and_capital,
            pages=("anomaly", "review"),
            tags=("anomaly", "capital_flow", "liquidity", "sectors"),
            timeout_sec=25.0,
            summarizer=lambda d: (
                f"板块共振 {len(d.get('sector_resonances') or [])}个 · "
                f"异动 {len(d.get('anomalies') or [])}条 · "
                f"主力净入榜 {len(d.get('stock_inflow_top') or [])}只"
            ),
        )
    )

    async def _get_pre_market_plan(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        td = str(args.get("trade_date") or "").strip() or None
        return await c.short_term_engine.get_pre_market_plan(td)

    registry.register(
        ToolDefinition(
            name="get_pre_market_plan",
            label="盘前作战图",
            category="short_term",
            description="获取 08:45–09:25 盘前作战图：外盘跨市场映射、自选与持仓股隔夜重要公告扫雷、昨日复盘观察池实时竞价兑现统计及开盘基调建议。",
            input_schema={
                "type": "object",
                "properties": {
                    "trade_date": {"type": "string", "description": "可选交易日 YYYY-MM-DD，默认当前有效交易日"},
                },
            },
            handler=_get_pre_market_plan,
            pages=("auction", "intraday"),
            tags=("pre_market", "overnight", "battle_plan"),
            timeout_sec=25.0,
            summarizer=lambda d: (
                f"{(d.get('opening_tone') or {}).get('label', '盘前作战图')} · "
                f"隔夜红灯 {(d.get('overnight_announcements') or {}).get('red_count', 0)}条"
            ),
        )
    )

    # =========================================================================
    # 4. 盘中实战策略台（红绿灯总闸门 / 七大策略 / 封单雷达 / 持仓做T / 历史胜率）
    # =========================================================================
    async def _get_intraday_strategies(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        if getattr(c, "intraday_strategy_engine", None) is None:
            raise RuntimeError("IntradayStrategyEngine 不可用")
        strategy_id = str(args.get("strategy_id") or "").strip() or None
        exclude_st = bool(args.get("exclude_st", True))
        only_watch_and_held = bool(args.get("only_watch_and_held", False))
        limit = max(5, min(int(args.get("limit") or 25), 80))

        overview = await c.intraday_strategy_engine.get_overview(
            strategy_id=strategy_id, exclude_st=exclude_st
        )
        seal_radar = None
        if only_watch_and_held:
            try:
                seal_radar = await c.intraday_strategy_engine.get_seal_radar(
                    only_watch_and_held=True
                )
            except Exception:  # noqa: BLE001
                seal_radar = None

        return {
            "data_status": overview.get("data_status"),
            "as_of": overview.get("as_of"),
            "trade_date": overview.get("trade_date"),
            "replay_mode": overview.get("replay_mode"),
            "gate": overview.get("gate"),
            "tilt_alert": overview.get("tilt_alert"),
            "strategy_tabs": overview.get("strategy_tabs"),
            "signals": (overview.get("signals") or [])[:limit],
            "theme_matrix": overview.get("theme_matrix") or [],
            "seal_decay_radar": overview.get("seal_decay_radar") or [],
            "holding_t_signals": overview.get("holding_t_signals") or [],
            "tail_t1_stats": overview.get("tail_t1_stats"),
            "tail_t1_window_active": overview.get("tail_t1_window_active"),
            "filtered_seal_radar": seal_radar,
        }

    registry.register(
        ToolDefinition(
            name="get_intraday_strategies",
            label="盘中实战策略与总闸门",
            category="intraday",
            description=(
                "获取「盘中实战策略」页面全部真实数据：大盘红绿灯总闸门(GATE-01)、Tilt 情绪熔断提醒、"
                "7 大盘中实战策略实时命中信号、题材五维共振矩阵、冲板封单与炸板衰减雷达(STRAT-06)及持仓盘中做T信号(STRAT-07)。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "strategy_id": {
                        "type": "string",
                        "description": "可选：按具体策略 ID 过滤（如 strat_01_auction_rts / strat_05_tail_t1 / strat_06_seal_quality）",
                    },
                    "exclude_st": {"type": "boolean", "default": True},
                    "only_watch_and_held": {"type": "boolean", "default": False, "description": "是否额外返回仅限自选与持仓的封单雷达"},
                    "limit": {"type": "integer", "default": 25, "minimum": 5, "maximum": 80},
                },
            },
            handler=_get_intraday_strategies,
            pages=("intraday", "anomaly"),
            tags=("intraday", "gate", "signals", "seal_radar", "t0"),
            timeout_sec=28.0,
            summarizer=lambda d: (
                f"闸门 {(d.get('gate') or {}).get('label') or (d.get('gate') or {}).get('mode', '-')} · "
                f"命中信号 {len(d.get('signals') or [])}条 · 做T {len(d.get('holding_t_signals') or [])}条"
            ),
        )
    )

    async def _get_intraday_signal_history(c: AppContainer, args: dict[str, Any]) -> dict[str, Any]:
        if getattr(c, "intraday_strategy_engine", None) is None:
            raise RuntimeError("IntradayStrategyEngine 不可用")
        strategy_id = str(args.get("strategy_id") or "").strip() or None
        days = max(1, min(int(args.get("days") or 20), 90))
        return await c.intraday_strategy_engine.get_signal_history(
            strategy_id=strategy_id, days=days
        )

    registry.register(
        ToolDefinition(
            name="get_intraday_signal_history",
            label="盘中策略历史胜率",
            category="intraday",
            description="查询盘中七大实战策略近期历史信号触发记录以及 T+1 真实开盘、最高、收盘兑现胜率与盈亏统计。",
            input_schema={
                "type": "object",
                "properties": {
                    "strategy_id": {"type": "string", "description": "可选策略 ID 过滤"},
                    "days": {"type": "integer", "default": 20, "minimum": 1, "maximum": 90},
                },
            },
            handler=_get_intraday_signal_history,
            pages=("intraday",),
            tags=("intraday", "backtest", "win_rate"),
            timeout_sec=15.0,
            summarizer=lambda d: f"近 {d.get('days', 20)} 日历史信号 {len(d.get('items') or [])} 条",
        )
    )

    # =========================================================================
    # 5. 深度投研：趋势与轮动 / 宏观择时 / 国家队与宽基 ETF / 三源消息面催化剂
    # =========================================================================
