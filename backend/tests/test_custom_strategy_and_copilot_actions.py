"""自定义策略库分区标识、AI 自动入库、回测分析与全站确认执行卡综合测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from app.container import AppContainer
from app.core.config import Settings
from app.main import create_app
from app.operations import discover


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
                    "execution_price_basis": "unadjusted_with_session_reference",
                    "cost_basis": "configured_constant_rates_not_historical_tax_schedule",
                    "commission_rate": 0.00017,
                    "stamp_tax_rate": 0.0007,
                    "min_commission_yuan": 2.5,
                    "slippage_bps": 0,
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
        assert custom_row["backtest_summary"] == saved["backtest_summary"]
        assert custom_row["backtest_summary"]["slippage_bps"] == 0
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
        assert "commission_rate" not in updated["backtest_summary"]
        renamed = {"strategy_id": saved["strategy_id"], "name": "仅改名", "dsl": saved["dsl"]}
        assert (await container.screener_engine.save_custom_strategy(renamed))["backtest_summary"] == updated["backtest_summary"]
        changed = {**renamed, "dsl": {**saved["dsl"], "logic": "OR"}}
        assert (await container.screener_engine.save_custom_strategy(changed))["backtest_summary"] is None
        rows = (await container.screener_engine.list_strategies())["strategies"]
        assert next(x for x in rows if x["strategy_id"] == saved["strategy_id"])["backtest_summary"] is None

        # 页面允许保存引擎实际返回的成绩，助手不能创建附带虚构回测成绩的草案。
        spec = discover()["research_save_custom_strategy"]
        spec.check_budget(spec.parse(changed))
        forged = spec.parse({**changed, "backtest_summary": {"total_return_pct": 100}})
        with pytest.raises(HTTPException) as denied:
            spec.check_budget(forged)
        assert denied.value.status_code == 422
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
        # 原直写工具均不可发现或执行，运行回测不会授予策略库管理权限。
        for old in ("save_custom_strategy", "delete_custom_strategy", "propose_workbench_action"):
            assert container.tool_registry.get_definition(old) is None
            denied = await container.tool_registry.execute(old, {"confirm": True})
            assert not denied.ok
        compiled = await container.tool_registry.execute(
            "agents_parse_nl_screen", {"prompt": "站上20日线且均线多头排列、量比大于1.2", "use_llm": False})
        assert compiled.ok and compiled.data["name"] and "dsl" in compiled.data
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

        import json

        from app.operations.actions import Decision, current_owner, decide
        from app.operations.jobs import Worker
        from app.storage.models import OperationJob

        async def submit(name,args):
            token=current_owner.set("test")
            try:
                res=await container.tool_registry.execute(name,args)
            finally:
                current_owner.reset(token)
            assert res.ok,res.error
            ident=res.data["action_card"]["card_id"]
            outcome=await decide(container.db,"test",ident,"confirm",Decision(revision=1))
            ticket=outcome["result"]
            assert ticket["status"]=="queued"
            assert await Worker(container).step()
            async with container.db.read_session() as session:
                row=await session.get(OperationJob,ticket["job_id"])
                assert row.status=="succeeded",row.error
                return json.loads(row.result)
        bt_res = await submit(
            "research_run_strategy_portfolio_backtest",
            {
                "custom_dsl": {"logic": "AND", "rules": [{"field": "above_ma20", "op": "==", "value": 1}]},
                "custom_name": "AI回测测试策略",
                "days": 120,
                "max_hold_days": 8,
                "exit_indicator_rule": "close_below_ma20",
            },
        )
        assert bt_res["strategy_name"] == "AI回测测试策略"
        assert captured_bt_kwargs[0]["max_hold_days"] == 8
        assert captured_bt_kwargs[0]["exit_indicator_rule"] == "close_below_ma20"

        hm_res = await submit(
            "research_run_strategy_parameter_heatmap",
            {
                "custom_dsl": {"logic": "AND", "rules": [{"field": "above_ma20", "op": "==", "value": 1}]},
                "custom_name": "AI稳健性测试",
            },
        )
        assert hm_res["robustness"] == "high"

        # 批量和外部 MCP 不可借受限计算通道写入。
        assert not any("backtest" in t["name"] for t in container.mcp_server.list_tools())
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
    monkeypatch.setattr("app.container._container",container)
    monkeypatch.setattr("app.api.v1.research.get_container", lambda: container)
    app = create_app()
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test",headers={"Origin":"http://test","X-AP-Session":"a"*48}) as client:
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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation_database_url: str
) -> None:
    """验证策略动态自选分组全链路（创建/列表/实时刷新/切换股票池/删除 + AI 助手订阅工具）。"""
    monkeypatch.setenv("ALPHAPULSE_V1_DATABASE_URL", operation_database_url)
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    assert settings.database_url == operation_database_url
    container = AppContainer(settings=settings)
    await container.startup()
    monkeypatch.setattr("app.container._container",container)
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
                    "total_mv_yi": 22000.0,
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

        async with AsyncClient(transport=transport, base_url="http://test",headers={"Origin":"http://test","X-AP-Session":"a"*48}) as client:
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
            from app.operations.jobs import Worker
            worker=Worker(container)
            async def finished(ticket):
                assert await worker.step()
                data=(await client.get("/api/v1/jobs/"+ticket["job_id"])).json()
                assert data["status"]=="succeeded",data
                return data["result"]
            body = await finished(r_create.json()["pending_job"])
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
            cached=await client.get(f"/api/v1/watchlist/dynamic-groups/{gid}/items")
            assert cached.json()["refreshed"] is False and len(scan_calls)==prev_calls
            quote = cached.json()["items"][0]["quote"]
            assert quote["total_mv"] == 22000.0
            assert quote["amount"] == 4_520_000_000.0
            r_refresh = await client.post(f"/api/v1/watchlist/dynamic-groups/{gid}/refresh")
            assert r_refresh.status_code == 202
            assert (await finished(r_refresh.json()))["refreshed"] is True
            assert len(scan_calls) == prev_calls + 1

            r_patch = await client.patch(
                f"/api/v1/watchlist/dynamic-groups/{gid}",
                json={"universe_scope": "lake"},
            )
            assert r_patch.status_code == 200
            assert r_patch.json()["group"]["universe_scope"] == "lake"
            async def check_empty(scope):
                before_read = len(scan_calls)
                current = (await client.get(f"/api/v1/watchlist/dynamic-groups/{gid}/items")).json()
                assert current["items"] == [] and current["refreshed"] is False
                assert len(scan_calls) == before_read
                state = current["group"]
                assert state["universe_scope"] == scope and state["strategy_exists"]
                assert (state["last_refreshed_at"], state["last_matched_count"], state["last_scanned_count"]) == ("", 0, 0)

            assert r_patch.json()["group"]["strategy_exists"]
            await check_empty("lake")
            await finished(r_patch.json()["pending_job"])
            assert scan_calls[-1]["universe_scope"] == "lake"

            # 入队失败必须回滚整个变更。已入队但执行失败则保留新设置，不能回显旧命中。
            from fastapi import HTTPException

            async def reject(*args, **kwargs):
                raise HTTPException(429, "后台队列已满")

            async def offline(**kwargs):
                raise ValueError("行情未就绪")

            url = f"/api/v1/watchlist/dynamic-groups/{gid}"
            with monkeypatch.context() as scoped:
                scoped.setattr("app.operations.jobs.enqueue", reject)
                rolled = await client.patch(url, json={"universe_scope": "watchlist"})
                assert rolled.status_code == 429
            old = (await client.get(url + "/items")).json()
            assert old["group"]["universe_scope"] == "lake" and len(old["items"]) == 2
            saved = await client.patch(url, json={"universe_scope": "watchlist"})
            assert saved.status_code == 200
            with monkeypatch.context() as scoped:
                scoped.setattr(container.screener_engine, "run_screen", offline)
                assert await worker.step()
            failed_id = saved.json()["pending_job"]["job_id"]
            assert (await client.get("/api/v1/jobs/" + failed_id)).json()["status"] == "failed"
            await check_empty("watchlist")
            retried = await finished((await client.post(url + "/refresh")).json())
            assert len(retried["items"]) == 2

            # 同策略重新订阅应只在影响命中的条件变化时丢弃快照。
            upsert = {"strategy_id": sid, "universe_scope": "watchlist", "name": "新名称", "run_immediately": False}
            resub = await client.post("/api/v1/watchlist/dynamic-groups", json=upsert)
            assert resub.status_code == 200 and resub.json()["group"]["last_matched_count"] == 2
            resub = await client.post("/api/v1/watchlist/dynamic-groups", json={**upsert, "exclude_bse": True})
            assert resub.status_code == 200 and not resub.json().get("pending_job")
            await check_empty("watchlist")

            # 扫描在途修改条件，旧结果即使晚到也不能覆盖新条件。
            from app.engines.dynamic_watchlist import get_dynamic_group_items, update_dynamic_group

            async def reconfigure(**kwargs):
                await update_dynamic_group(container, gid, universe_scope="core", defer_scan=True)
                return await _fake_run_screen(**kwargs)

            with monkeypatch.context() as scoped:
                scoped.setattr(container.screener_engine, "run_screen", reconfigure)
                with pytest.raises(ValueError, match="已变更"):
                    await get_dynamic_group_items(container, gid, force_refresh=True)
            await check_empty("core")
            await finished((await client.post(url + "/refresh")).json())
            await container.screener_engine.save_custom_strategy({
                "strategy_id": sid, "name": custom["name"],
                "dsl": {"logic": "AND", "rules": [{"field": "above_ma20", "op": "==", "value": 0}]},
            })
            await check_empty("core")

            # 交易时段按订阅刷新。关闭自动同步、休市、只读上下文、未到期都不能重扫。
            import asyncio
            from types import SimpleNamespace

            from app.core.scheduler import SchedulerRegistry
            from app.engines.dynamic_watchlist import refresh_due_groups
            from app.operations.scope import observing

            schedule = SchedulerRegistry(container)
            before_tick = len(scan_calls)
            with monkeypatch.context() as scoped:
                fake_settings = SimpleNamespace(auto_sync_enabled=False, env="prod")
                scoped.setattr(container, "settings", fake_settings)
                scoped.setattr("app.core.scheduler.trading_calendar.is_market_live", lambda: True)
                await schedule._refresh_dynamic_watchlists()
                fake_settings.auto_sync_enabled = True
                scoped.setattr("app.core.scheduler.trading_calendar.is_market_live", lambda: False)
                await schedule._refresh_dynamic_watchlists()
                scoped.setattr("app.core.scheduler.trading_calendar.is_market_live", lambda: True)
                token = observing.set(True)
                try:
                    await schedule._refresh_dynamic_watchlists()
                finally:
                    observing.reset(token)
                assert len(scan_calls) == before_tick

                started, release = asyncio.Event(), asyncio.Event()

                async def slow(**kwargs):
                    started.set()
                    await release.wait()
                    return await _fake_run_screen(**kwargs)

                scoped.setattr(container.screener_engine, "run_screen", slow)
                under_way = asyncio.create_task(schedule._refresh_dynamic_watchlists())
                await asyncio.wait_for(started.wait(), 3)
                # 双方读到相同版本后再放行，验证同组只执行一次扫描。
                from app.engines import dynamic_watchlist
                joined = asyncio.Event()
                original_refresh = dynamic_watchlist._refresh

                async def on_join(*args):
                    joined.set()
                    return await original_refresh(*args)

                scoped.setattr(dynamic_watchlist, "_refresh", on_join)
                manual = asyncio.create_task(get_dynamic_group_items(container, gid, force_refresh=True))
                try:
                    await asyncio.wait_for(joined.wait(), 3)
                finally:
                    release.set()
                await under_way
                assert len((await manual)["items"]) == 2
                await refresh_due_groups(container)
                assert len(scan_calls) == before_tick + 1
            assert len((await client.get(url + "/items")).json()["items"]) == 2

            # 原自动保存并扫描路径已移除，未确认时不能多出分组。
            denied = await container.tool_registry.execute("subscribe_dynamic_watchlist_group", {})
            assert not denied.ok
            now = await client.get("/api/v1/watchlist/dynamic-groups")
            assert now.status_code == 200 and len(now.json()["items"]) == 1
            # 6. 删除动态分组（不删除底层策略）
            r_del = await client.delete(f"/api/v1/watchlist/dynamic-groups/{gid}")
            assert r_del.status_code == 200
            assert r_del.json()["deleted"] is True
            listed_strats = await container.screener_engine.list_strategies()
            assert any(s["strategy_id"] == sid for s in listed_strats["strategies"])
    finally:
        await container.shutdown()
