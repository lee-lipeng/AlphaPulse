"""Phase 2 解耦架构测试套件（RequestContext / SchedulerRegistry / EventBus 2.0 / Protocols / BFF）。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.container import AppContainer
from app.core.calendar import CN_TZ
from app.core.config import Settings
from app.core.events import DomainTopics, make_domain_event
from app.core.protocols import PolicyProvider
from app.core.request_context import RequestContext
from app.strategies.intraday_base import BaseIntradayStrategy, IntradayStrategyContext


@pytest.mark.asyncio
async def test_phase2_request_context_deduplicates_concurrent_loads() -> None:
    """RequestContext 在单次并发 BFF 请求内将同一标的重复拉取合并为 1 次。"""
    ctx = RequestContext(request_id="req-1")
    calls = 0

    async def _expensive_loader() -> dict[str, str]:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.02)
        return {"symbol": "600519.SH"}

    r1, r2, r3 = await asyncio.gather(
        ctx.get_or_load("bars:600519.SH", _expensive_loader),
        ctx.get_or_load("bars:600519.SH", _expensive_loader),
        ctx.get_or_load("bars:600519.SH", _expensive_loader),
    )
    assert calls == 1
    assert r1 == r2 == r3 == {"symbol": "600519.SH"}
    r4 = await ctx.get_or_load("bars:600519.SH", _expensive_loader)
    assert r4 == r1 and ctx.hit_count == 1 and calls == 1


@pytest.mark.asyncio
async def test_phase2_scheduler_registry_respects_runtime_config_disable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SchedulerRegistry 读取 L1 RuntimeConfigCenter 配置，支持禁用指定定时任务与热重载。"""
    settings = Settings(
        env="test",
        auto_sync_enabled=False,
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    c = AppContainer(settings=settings)
    await c.startup()
    try:
        assert isinstance(c.policy_registry, PolicyProvider)
        assert {j.id for j in c.scheduler.get_jobs()} == set(c.runtime_config.current.scheduler_jobs)
        assert c.scheduler.get_job("daily_evolution_slow_cycle") is not None

        # 禁用慢环任务并热重排
        await c.runtime_config.update_overrides(
            {"scheduler_jobs": {"daily_evolution_slow_cycle": {"enabled": False}}}
        )
        c.scheduler_registry.configure_and_start()
        assert c.scheduler.get_job("daily_evolution_slow_cycle") is None

        from app.api.v1 import system

        monkeypatch.setattr(system, "get_container", lambda: c)
        await system.update_runtime_config({
            "runtime_profiles": {"cache_max_items": 800},
            "black_swan": {"vix_warn": 33},
            "scheduler_jobs": {
                "global_macro_daily_sync": {"cron_expr": "07:10,16:30"},
                "auction_capture_0920_locked": {"cron_expr": "09:21"},
                "auto_intraday_alerts_poll": {"interval_seconds": 47},
            },
        })
        assert c.scheduler.get_job("auto_intraday_alerts_poll").trigger.interval.total_seconds() == 47
        auction = c.scheduler.get_job("auction_capture_0920_locked").trigger
        tick = auction.get_next_fire_time(None, datetime(2026, 1, 1, tzinfo=CN_TZ))
        assert (tick.hour, tick.minute, tick.second) == (9, 21, 8)
        trigger = c.scheduler.get_job("global_macro_daily_sync").trigger
        first = trigger.get_next_fire_time(None, datetime(2026, 1, 1, tzinfo=CN_TZ))
        second = trigger.get_next_fire_time(first, first)
        assert (first.hour, first.minute, second.hour, second.minute) == (7, 10, 16, 30)
        diagnostics = await system.system_diagnostics()
        scheduled = {j["id"]: j for j in diagnostics["scheduler_jobs"]}
        assert all(j["description"] and j["description"] != j["id"] for j in scheduled.values())
        assert scheduled["auction_capture_0920_locked"]["cron_expr"] == "09:21:08"
        assert scheduled["global_macro_daily_sync"]["cron_expr"] == "07:10,16:30"
        assert scheduled["auto_intraday_alerts_poll"]["interval_seconds"] == 47
        assert c.cache.stats()["max_items"] == 800
        args = dict(liquidity={"usd_net_liquidity": {}}, rates={"us10y_decomposition": {}},
                    cycle_risk={"recession_credit_radar": {"vix": 30}}, anchors=[])
        assert not c.global_macro_engine.evaluate_black_swan_alerts(**args)
        assert c.replay_evaluator._runtime_config is c.screener_engine._runtime_config is c.runtime_config
        await system.reset_runtime_config()
        assert {j.id for j in c.scheduler.get_jobs()} == set(c.runtime_config.current.scheduler_jobs)
        assert c.scheduler.get_job("daily_evolution_slow_cycle") is not None
        assert c.cache.stats()["max_items"] == 10_000
        assert c.global_macro_engine.evaluate_black_swan_alerts(**args)[0]["rule_type"] == "macro_vix_stress"

        # EventBus 2.0 响应 LAKE_EOD_SYNCED 自动清缓存
        await c.cache.set("phase3:trend_overview", {"stale": True}, ttl_seconds=60)
        await c.event_bus.publish(
            make_domain_event(DomainTopics.LAKE_EOD_SYNCED, {"reason": "test"}, source="unit")
        )
        assert await c.cache.get("phase3:trend_overview") is None
    finally:
        await c.shutdown()


def test_phase2_base_intraday_strategy_plugin_contract() -> None:
    """盘中策略可扩展抽象基类 BaseIntradayStrategy 可供外部插件继承实现。"""

    class _DemoPlugStrategy(BaseIntradayStrategy):
        strategy_id = "plug_demo_vwap"
        display_name = "自定义VWAP示范策略"

        def evaluate(self, ctx: IntradayStrategyContext) -> list[dict]:
            return [{"strategy_id": self.strategy_id, "regime": ctx.regime}]

    strat = _DemoPlugStrategy()
    ctx = IntradayStrategyContext(
        trade_date="2026-12-25",
        now=datetime(2026, 12, 25, 10, 0, tzinfo=CN_TZ),
        regime="HOT_SPECULATION",
        gate_status={"mode": "OFFENSIVE"},
        eligible_quotes={},
        micro_map={},
        ind_map={},
        concept_map={},
        daily_ctx={},
        theme_matrix=[],
    )
    out = strat.evaluate(ctx)
    assert out == [{"strategy_id": "plug_demo_vwap", "regime": "HOT_SPECULATION"}]
    _ = SimpleNamespace()
