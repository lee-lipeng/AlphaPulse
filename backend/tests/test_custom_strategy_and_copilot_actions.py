"""自定义策略库分区标识、AI 自动入库、回测分析与全站确认执行卡综合测试。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.ai.copilot import CopilotAgentService
from app.ai.runtime import DynamicToolRouter
from app.container import AppContainer
from app.core.config import Settings
from app.main import create_app


@pytest.mark.asyncio
async def test_custom_strategy_library_separation_metadata_and_api(tmp_path: Path) -> None:
    """验证自定义策略库与系统模块策略库标识隔离、来源元数据与回测快照落库及内置保护。"""
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    try:
        # 1. 保存自然语言编译来源的自定义策略（附带回测摘要）
        saved = await container.screener_engine.save_custom_strategy(
            {
                "name": "缩量回踩60日线启动",
                "category": "短线波段",
                "description": "自然语言编译并验证通过的回踩低吸策略",
                "dsl": {
                    "logic": "AND",
                    "rules": [
                        {"field": "above_ma60", "op": "==", "value": 1},
                        {"field": "volume_ratio", "op": "<=", "value": 1.0},
                    ],
                },
                "origin": "nl_screener",
                "nl_prompt": "站上60日线且缩量回踩",
                "backtest_summary": {
                    "kind": "portfolio",
                    "days": 180,
                    "total_return_pct": 16.8,
                    "max_drawdown_pct": -5.4,
                    "win_rate_pct": 61.5,
                    "sharpe_ratio": 1.42,
                },
            }
        )
        assert saved["saved"] is True
        assert saved["updated"] is False
        assert saved["source"] == "custom"
        assert saved["library_type"] == "custom"
        assert saved["origin"] == "nl_screener"
        assert saved["origin_label"] == "自然语言选股"
        assert saved["strategy_id"].startswith("custom_")
        assert saved["backtest_summary"]["total_return_pct"] == 16.8

        # 2. 列出策略库，核验 custom vs module 分区标识与计数准确
        listed = await container.screener_engine.list_strategies()
        counts = listed["counts"]
        assert counts["custom"] == 1
        assert counts["builtin"] >= 8
        assert counts["module"] == counts["builtin"] + counts["plugin"]
        assert counts["total"] == counts["custom"] + counts["module"]

        custom_row = next(s for s in listed["strategies"] if s["strategy_id"] == saved["strategy_id"])
        builtin_row = next(s for s in listed["strategies"] if s["source"] == "builtin")
        assert custom_row["library_type"] == "custom"
        assert custom_row["library_label"] == "我的自定义策略"
        assert custom_row["nl_prompt"] == "站上60日线且缩量回踩"
        assert custom_row["backtest_summary"]["sharpe_ratio"] == 1.42
        assert builtin_row["library_type"] == "module"
        assert builtin_row["library_label"] == "系统模块策略"

        # 3. 严禁覆盖系统内置模块策略
        with pytest.raises(ValueError, match="内置系统模块策略不可覆盖"):
            await container.screener_engine.save_custom_strategy(
                {
                    "strategy_id": "builtin_right_ma_bull",
                    "name": "非法覆盖",
                    "dsl": {"logic": "AND", "rules": [{"field": "above_ma20", "op": "==", "value": 1}]},
                }
            )

        # 4. 更新同名自定义策略保留原 origin/nl_prompt，更新回测快照
        updated = await container.screener_engine.save_custom_strategy(
            {
                "strategy_id": saved["strategy_id"],
                "name": "缩量回踩60日线启动 v2",
                "category": "短线波段",
                "description": "优化止损后的版本",
                "dsl": saved["dsl"],
                "backtest_summary": {"kind": "portfolio", "total_return_pct": 21.2, "win_rate_pct": 64.0},
            }
        )
        assert updated["updated"] is True
        assert updated["origin"] == "nl_screener"
        assert updated["nl_prompt"] == "站上60日线且缩量回踩"
        assert updated["backtest_summary"]["total_return_pct"] == 21.2
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_copilot_strategy_tools_routing_and_sse_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证新增 AI 助手策略/回测/工作台工具注册、动态路由修复及 Copilot SSE strategy_saved 事件。"""
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    try:
        # 1. 验证全部新增工具均已注册至统一工具中心
        reg_names = {t.name for t in container.tool_registry.list_definitions()}
        expected_tools = {
            "compile_natural_language_strategy",
            "save_custom_strategy",
            "delete_custom_strategy",
            "run_strategy_screener",
            "run_multifactor_screener",
            "run_strategy_backtest",
            "run_strategy_robustness_check",
            "match_stock_history_rhymes",
            "get_theme_leader_matrix",
            "get_monthly_review_calendar",
            "propose_workbench_action",
        }
        assert expected_tools.issubset(reg_names)

        # 2. 验证 run_strategy_backtest Schema 已完整开放 dsl / natural_query / max_hold_days / exit_indicator_rule
        bt_def = container.tool_registry.get_definition("run_strategy_backtest")
        assert bt_def is not None
        bt_props = bt_def.input_schema["properties"]
        assert {"strategy_id", "dsl", "natural_query", "strategy_name", "max_hold_days", "exit_indicator_rule"}.issubset(
            bt_props.keys()
        )

        # 3. 验证 DynamicToolRouter 修复后能精准命中选股/回测/入库工具（即使在非选股页面提问）
        routed = DynamicToolRouter.select_openai_tools(
            container.tool_registry,
            page_id="overview",
            question="帮我生成一个自定义选股策略，做一下回测和参数热力图分析，然后保存到我的策略库",
            max_tools=18,
        )
        routed_names = {t["function"]["name"] for t in routed}
        assert {
            "list_screener_strategies",
            "compile_natural_language_strategy",
            "save_custom_strategy",
            "run_strategy_screener",
            "run_strategy_backtest",
            "run_strategy_robustness_check",
        }.issubset(routed_names)

        # 4. 验证自然语言编译（不硬截断关键数值）+ AI 自动入库 + 安全删除确认卡
        compiled = await container.tool_registry.execute(
            "compile_natural_language_strategy",
            {"prompt": "站上20日线且均线多头排列、量比大于1.2", "use_llm": False},
        )
        assert compiled.ok is True
        assert compiled.data["valid"] is True
        assert "大于1.2" in compiled.data["name"]
        assert len(compiled.data["dsl"]["rules"]) >= 2

        saved_tool_res = await container.tool_registry.execute(
            "save_custom_strategy",
            {
                "name": "AI均线多头放量策略",
                "category": "AI自定义",
                "natural_query": "站上20日线且均线多头排列、量比大于1.2",
            },
        )
        assert saved_tool_res.ok is True
        sid = saved_tool_res.data["strategy_id"]
        assert saved_tool_res.data["origin"] == "ai_assistant"
        assert saved_tool_res.data["strategy_saved_card"]["library_type"] == "custom"

        # 删除自定义策略默认生成确认卡而非直接删库
        del_card_res = await container.tool_registry.execute(
            "delete_custom_strategy", {"strategy_id": sid}
        )
        assert del_card_res.ok is True
        assert del_card_res.data["action_card"]["action_type"] == "delete_custom_strategy"
        assert del_card_res.data["action_card"]["payload"]["strategy_id"] == sid

        # 禁止删除系统内置策略
        del_builtin_res = await container.tool_registry.execute(
            "delete_custom_strategy", {"strategy_id": "builtin_right_ma_bull"}
        )
        assert del_builtin_res.ok is False

        # 5. 验证全站工作台批量加自选确认卡自动规范化证券代码与名称
        wb_res = await container.tool_registry.execute(
            "propose_workbench_action",
            {
                "action_type": "batch_add_watchlist",
                "title": "批量加入 AI 精选自选",
                "summary": "将筛选出的 2 只核心标的加入自选",
                "payload": {
                    "group_name": "AI精选",
                    "items": [{"symbol": "600519", "note": "趋势强势"}, {"symbol": "300750"}],
                },
            },
        )
        assert wb_res.ok is True
        ac = wb_res.data["action_card"]
        assert ac["action_type"] == "batch_add_watchlist"
        assert ac["payload"]["items"][0]["symbol"] == "600519.SH"
        assert ac["payload"]["items"][1]["symbol"] == "300750.SZ"

        # 6. 验证 run_strategy_backtest 与 run_strategy_robustness_check 桩调用透传自定义 DSL 与名称
        captured_bt_kwargs: list[dict[str, Any]] = []

        async def _fake_run_backtest(**kwargs: Any) -> dict[str, Any]:
            captured_bt_kwargs.append(kwargs)
            return {
                "as_of": "2026-12-29 11:30:00",
                "strategy_id": kwargs.get("strategy_id") or "custom_dsl",
                "strategy_name": kwargs.get("custom_name") or "测试策略",
                "strategy_source": "custom_dsl",
                "status": "ok",
                "params": {"days": kwargs.get("days", 180)},
                "summary": {
                    "total_return_pct": 14.5,
                    "annualized_return_pct": 21.0,
                    "excess_return_pct": 8.2,
                    "max_drawdown_pct": -5.1,
                    "sharpe_ratio": 1.35,
                    "win_rate_pct": 58.3,
                    "total_trades": 24,
                },
                "regime_breakdown": [],
                "multi_regime_breakdown": {"breadth": [], "sentiment": [], "global_vix": []},
                "trades": [],
            }

        async def _fake_run_heatmap(**kwargs: Any) -> dict[str, Any]:
            return {
                "as_of": "2026-12-29 11:30:00",
                "strategy_id": kwargs.get("strategy_id") or "custom_dsl",
                "strategy_name": kwargs.get("custom_name") or "测试策略",
                "status": "ok",
                "robustness": "high",
                "diagnosis": "【稳健参数高原】80% 组合录得正收益",
                "positive_cell_ratio_pct": 80.0,
                "avg_return_pct": 12.1,
                "best_cell": {"stop_loss_pct": -6.0, "max_hold_days": 10, "total_return_pct": 16.0},
                "cells": [],
            }

        monkeypatch.setattr(container.backtest_engine, "run_backtest", _fake_run_backtest)
        monkeypatch.setattr(container.backtest_engine, "run_parameter_heatmap", _fake_run_heatmap)

        bt_res = await container.tool_registry.execute(
            "run_strategy_backtest",
            {
                "dsl": {"logic": "AND", "rules": [{"field": "above_ma20", "op": "==", "value": 1}]},
                "strategy_name": "AI回测测试策略",
                "days": 120,
                "max_hold_days": 8,
                "exit_indicator_rule": "close_below_ma20",
            },
        )
        assert bt_res.ok is True
        assert bt_res.data["strategy_name"] == "AI回测测试策略"
        assert captured_bt_kwargs[0]["max_hold_days"] == 8
        assert captured_bt_kwargs[0]["exit_indicator_rule"] == "close_below_ma20"

        hm_res = await container.tool_registry.execute(
            "run_strategy_robustness_check",
            {
                "mode": "heatmap",
                "dsl": {"logic": "AND", "rules": [{"field": "above_ma20", "op": "==", "value": 1}]},
                "strategy_name": "AI稳健性测试",
            },
        )
        assert hm_res.ok is True
        assert hm_res.data["heatmap"]["robustness"] == "high"

        # 7. 验证 Copilot Function Calling 调用 save_custom_strategy 时，SSE 实时推送 strategy_saved 事件
        class _StrategyCreatorGateway:
            def __init__(self) -> None:
                self.calls = 0

            async def stream_chat_round(
                self,
                messages: list[dict[str, Any]],
                *,
                tools: list[dict[str, Any]] | None = None,
                tier: str = "default",
                model_override: str | None = None,
                temperature: float = 0.25,
            ) -> AsyncIterator[dict[str, Any]]:
                self.calls += 1
                if self.calls == 1:
                    yield {
                        "type": "round_end",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "tc_save_1",
                                "type": "function",
                                "function": {
                                    "name": "save_custom_strategy",
                                    "arguments": json.dumps(
                                        {
                                            "name": "AI低套牢VCP动量",
                                            "category": "AI自定义",
                                            "description": "站稳60日线且VCP收缩、低套牢盘",
                                            "dsl": {
                                                "logic": "AND",
                                                "rules": [
                                                    {"field": "above_ma60", "op": "==", "value": 1},
                                                    {"field": "vcp_score", "op": ">=", "value": 60},
                                                    {"field": "overhead_supply_pct", "op": "<=", "value": 18},
                                                ],
                                            },
                                            "backtest_summary": {
                                                "total_return_pct": 19.4,
                                                "max_drawdown_pct": -4.8,
                                                "win_rate_pct": 62.0,
                                                "sharpe_ratio": 1.58,
                                            },
                                        },
                                        ensure_ascii=False,
                                    ),
                                },
                            }
                        ],
                        "finish_reason": "tool_calls",
                        "model": "mock/strategy-creator",
                    }
                else:
                    reply = "已为您设计并自动将「AI低套牢VCP动量」添加到我的自定义策略库。"
                    yield {"type": "text", "content": reply}
                    yield {
                        "type": "round_end",
                        "content": reply,
                        "tool_calls": [],
                        "finish_reason": "stop",
                        "model": "mock/strategy-creator",
                    }

        copilot = CopilotAgentService(container, _StrategyCreatorGateway(), container.tool_registry)  # type: ignore[arg-type]
        events = [
            ev
            async for ev in copilot.stream_chat_events(
                question="帮我生成一套低套牢VCP策略并自动添加到策略库",
                page_context="选股与回测",
            )
        ]
        saved_events = [e for e in events if e["type"] == "strategy_saved"]
        assert len(saved_events) == 1
        card = saved_events[0]["strategy"]
        assert card["name"] == "AI低套牢VCP动量"
        assert card["origin"] == "ai_assistant"
        assert card["library_type"] == "custom"
        assert card["backtest_summary"]["total_return_pct"] == 19.4

        # 确认真实已落库且可通过策略库接口查询
        listed_after = await container.screener_engine.list_strategies()
        assert any(
            s["strategy_id"] == card["strategy_id"] and s["source"] == "custom"
            for s in listed_after["strategies"]
        )
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_screener_custom_strategy_http_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 HTTP /api/v1/research/screener/strategies 完整保存、分区列表与删除链路。"""
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    monkeypatch.setattr("app.api.v1.research.get_container", lambda: container)
    app = create_app()
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r_save = await client.post(
                "/api/v1/research/screener/strategies",
                json={
                    "name": "API测试自定义策略",
                    "category": "自定义策略",
                    "description": "测试 HTTP 完整链路",
                    "origin": "nl_screener",
                    "nl_prompt": "站上20日线且放量",
                    "dsl": {
                        "logic": "AND",
                        "rules": [
                            {"field": "above_ma20", "op": "==", "value": 1},
                            {"field": "volume_ratio", "op": ">=", "value": 1.2},
                        ],
                    },
                    "backtest_summary": {"total_return_pct": 12.3, "win_rate_pct": 57.5},
                },
            )
            assert r_save.status_code == 200
            body = r_save.json()
            assert body["saved"] is True
            assert body["library_type"] == "custom"
            assert body["origin"] == "nl_screener"
            sid = body["strategy_id"]

            r_list = await client.get("/api/v1/research/screener/strategies")
            assert r_list.status_code == 200
            list_body = r_list.json()
            assert list_body["counts"]["custom"] == 1
            assert any(s["strategy_id"] == sid and s["library_type"] == "custom" for s in list_body["strategies"])

            r_del = await client.delete(f"/api/v1/research/screener/strategies/{sid}")
            assert r_del.status_code == 200
            assert r_del.json()["deleted"] is True
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_dynamic_strategy_watchlist_groups_http_and_ai_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证策略动态自选分组全链路（创建/列表/实时刷新/切换股票池/删除 + AI 助手订阅工具）。"""
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    monkeypatch.setattr("app.api.v1.watchlist.get_container", lambda: container)

    scan_calls: list[dict[str, Any]] = []

    async def _fake_run_screen(**kwargs: Any) -> dict[str, Any]:
        scan_calls.append(kwargs)
        return {
            "as_of": "2026-12-29",
            "source": "stub_live",
            "universe_scope": kwargs.get("universe_scope", "core"),
            "strategy_id": kwargs.get("strategy_id") or "builtin_right_ma_bull",
            "strategy_name": "测试动态策略",
            "strategy_description": "",
            "dsl": None,
            "scanned_count": 32,
            "matched_count": 2,
            "matches": [
                {
                    "symbol": "600519.SH",
                    "name": "贵州茅台",
                    "theme": "白酒",
                    "price": 1688.0,
                    "pct_chg": 2.35,
                    "ret_5d": 4.2,
                    "ret_20d": 9.8,
                    "rps20": 86.0,
                    "volume_ratio": 1.35,
                    "turnover_rate": 0.65,
                    "rsi14": 62.0,
                    "bias20": 2.1,
                    "amount_yi": 45.2,
                    "score": 88.5,
                    "reasons": ["均线多头", "站上60日线"],
                },
                {
                    "symbol": "300750.SZ",
                    "name": "宁德时代",
                    "theme": "电池",
                    "price": 238.5,
                    "pct_chg": 3.12,
                    "ret_5d": 5.1,
                    "ret_20d": 12.4,
                    "rps20": 91.0,
                    "volume_ratio": 1.52,
                    "turnover_rate": 1.4,
                    "rsi14": 66.0,
                    "bias20": 3.4,
                    "amount_yi": 62.8,
                    "score": 92.0,
                    "reasons": ["均线多头", "放量突破"],
                },
            ],
            "validation": None,
        }

    async def _fake_spot_quotes(symbols: list[str]) -> tuple[list[Any], str]:
        return [], "stub_live"

    monkeypatch.setattr(container.screener_engine, "run_screen", _fake_run_screen)
    monkeypatch.setattr(container.data_router, "fetch_spot_quotes", _fake_spot_quotes)

    app = create_app()
    transport = ASGITransport(app=app)
    try:
        # 1. 先建一套自定义策略用于动态自选绑定
        custom = await container.screener_engine.save_custom_strategy(
            {
                "name": "动态自选验证策略",
                "category": "AI自定义",
                "origin": "ai_assistant",
                "dsl": {"logic": "AND", "rules": [{"field": "above_ma20", "op": "==", "value": 1}]},
            }
        )
        sid = custom["strategy_id"]

        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 2. 通过 HTTP 创建动态自选分组并立即扫描
            r_create = await client.post(
                "/api/v1/watchlist/dynamic-groups",
                json={
                    "strategy_id": sid,
                    "name": "我的VCP动态观察",
                    "universe_scope": "core",
                    "run_immediately": True,
                },
            )
            assert r_create.status_code == 200
            body = r_create.json()
            gid = body["group"]["group_id"]
            assert body["group"]["is_dynamic"] is True
            assert body["group"]["library_type"] == "custom"
            assert body["group"]["last_matched_count"] == 2
            assert len(body["items"]) == 2
            assert body["items"][0]["is_dynamic"] is True
            assert body["items"][0]["symbol"] == "600519.SH"
            assert body["items"][0]["in_static_watchlist"] is True  # 默认种子自选含贵州茅台

            # 3. 列表查询 & 强制刷新 & 切换股票池自动重扫
            r_list = await client.get("/api/v1/watchlist/dynamic-groups")
            assert r_list.status_code == 200
            assert r_list.json()["count"] == 1

            prev_calls = len(scan_calls)
            r_refresh = await client.get(f"/api/v1/watchlist/dynamic-groups/{gid}/items?refresh=true")
            assert r_refresh.status_code == 200
            assert r_refresh.json()["refreshed"] is True
            assert len(scan_calls) == prev_calls + 1

            r_patch = await client.patch(
                f"/api/v1/watchlist/dynamic-groups/{gid}",
                json={"universe_scope": "lake"},
            )
            assert r_patch.status_code == 200
            assert r_patch.json()["group"]["universe_scope"] == "lake"
            assert scan_calls[-1]["universe_scope"] == "lake"

            # 4. 通过 AI 助手工具订阅系统模块策略为动态自选分组，并核验 get_watchlist 返回 dynamic_groups
            tool_res = await container.tool_registry.execute(
                "subscribe_dynamic_watchlist_group",
                {"strategy_id": "builtin_right_ma_bull", "universe_scope": "core"},
            )
            assert tool_res.ok is True
            assert tool_res.data["matched_count"] == 2
            assert tool_res.data["dynamic_group_saved_card"]["is_dynamic"] is True

            wl_tool = await container.tool_registry.execute("get_watchlist", {})
            assert wl_tool.ok is True
            assert len(wl_tool.data["dynamic_groups"]) == 2

            # 5. 验证动态路由包含 subscribe_dynamic_watchlist_group
            routed = DynamicToolRouter.select_openai_tools(
                container.tool_registry,
                page_id="screener",
                question="把这个策略添加到自选动态分组实时刷新",
                max_tools=18,
            )
            assert "subscribe_dynamic_watchlist_group" in {t["function"]["name"] for t in routed}

            # 6. 删除动态分组（不删除底层策略）
            r_del = await client.delete(f"/api/v1/watchlist/dynamic-groups/{gid}")
            assert r_del.status_code == 200
            assert r_del.json()["deleted"] is True
            listed_strats = await container.screener_engine.list_strategies()
            assert any(s["strategy_id"] == sid for s in listed_strats["strategies"])
    finally:
        await container.shutdown()


def test_portfolio_archive_records_returned_cost_basis_without_upgrading_legacy_data():
    from app.tools.builtin_strategy_actions import _compact_backtest_snapshot

    basis = {
        "signal_price_basis": "adjusted",
        "execution_price_basis": "unadjusted_with_session_reference",
        "corporate_action_basis": "no_entitlement_ledger_reject_observed_discontinuities",
        "cost_basis": "configured_constant_rates_not_historical_tax_schedule",
        "commission_rate": 0.00025, "stamp_tax_rate": 0.001,
        "min_commission_yuan": 5, "slippage_bps": 0,
    }
    source = {"status": "ok", "summary": {"total_return_pct": 2.5}, "as_of": "2026-12-30"}
    new = _compact_backtest_snapshot({**source, "params": basis})
    assert new is not None and all(new[k] == v for k, v in basis.items())
    old = _compact_backtest_snapshot(source)
    assert old is not None and not basis.keys() & old.keys() and old["total_return_pct"] == 2.5
    assert _compact_backtest_snapshot({**source, "status": "insufficient_data"}) is None
