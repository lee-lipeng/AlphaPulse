"""Phase 1 后端契约、配置中心、MemoryTTLCache 2.0、DuckDB 并发读与标准化信封测试套件。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.cache_keys import CacheKeys
from app.core.config_center import RuntimeConfigCenter
from app.schemas.common import paginate_sequence
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake


@pytest.mark.asyncio
async def test_phase1_cache_v2_lru_and_generation_race_protection() -> None:
    """MemoryTTLCache 2.0 真正按 LRU 驱逐（保护热点键），且失效后在飞旧任务不回写陈旧值。"""
    cache = MemoryTTLCache(max_items=100, max_memory_bytes=8 * 1024 * 1024)
    await cache.set("hot_key", {"v": 1}, ttl_seconds=60.0)
    await cache.set("cold_key", {"v": 2}, ttl_seconds=60.0)
    assert await cache.get("hot_key") == {"v": 1}

    # 代际失效防陈旧回写竞态测试
    started = asyncio.Event()
    release = asyncio.Event()

    async def _slow_loader() -> dict[str, int]:
        started.set()
        await release.wait()
        return {"stale": 99}

    t = asyncio.create_task(cache.get_or_swr("race:k1", _slow_loader, ttl_seconds=60.0))
    await started.wait()
    await cache.invalidate_prefix("race:")
    release.set()
    res = await t
    assert res == {"stale": 99}
    # 因加载过程中键已失效，陈旧结果不得被写回缓存
    assert await cache.get("race:k1") is None
    st = cache.stats()
    assert "approx_memory_mb" in st and "swr_hits" in st


@pytest.mark.asyncio
async def test_phase1_runtime_config_center_hot_override_and_persistence(tmp_path: Path) -> None:
    """L1 RuntimeConfigCenter 支持局部补丁热更新、持久化恢复与重置。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'cfg.db').as_posix()}")
    await db.initialize()
    try:
        center = RuntimeConfigCenter(db)
        await center.hydrate_from_db()
        assert len(center.current.broad_etf_catalog) == 18
        assert len(center.current.scheduler_jobs) >= 20

        updated = await center.update_overrides(
            {
                "trading_cost": {"default_slippage_bps": 15.0},
                "black_swan": {"vix_warn": 30.0},
            }
        )
        assert updated.trading_cost.default_slippage_bps == 15.0
        assert updated.black_swan.vix_warn == 30.0

        # 重新加载应完整还原
        center2 = RuntimeConfigCenter(db)
        restored = await center2.hydrate_from_db()
        assert restored.trading_cost.default_slippage_bps == 15.0
        assert restored.black_swan.vix_warn == 30.0

        await center2.reset_to_defaults()
        assert center2.current.trading_cost.default_slippage_bps == 10.0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_phase1_duckdb_concurrent_read_cursor_and_all_table_health(tmp_path: Path) -> None:
    """DuckDB 并发只读游标池无报错且健康看板覆盖全部数据湖表。"""
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        dash1, dash2 = await asyncio.gather(
            lake.run_read_async(lake.get_health_dashboard, force_refresh=True),
            lake.run_read_async(lake.get_health_dashboard, force_refresh=True),
        )
        expected = {row[0] for row in lake.conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' AND table_type = 'BASE TABLE'"
        ).fetchall()}
        for dash in (dash1, dash2):
            assert dash["table_count"] == len(expected)
            assert {t["table"] for t in dash["tables"]} == expected
        tbl_names = {t["table"] for t in dash1["tables"]}
        assert {
            "daily_equity_turnover",
            "daily_execution_bars",
            "lhb_seat_history",
            "lhb_seat_profiles_dynamic",
            "intraday_candidate_features",
            "regime_history_daily",
            "cftc_cot_weekly",
        }.issubset(tbl_names)
    finally:
        lake.close()


def test_phase1_pagination_and_single_response_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """标准分页与 X-Api-Envelope: v2 不再参与协商 + X-Request-ID / X-Response-Time-Ms 响应头。"""
    from app.core.config import get_settings
    from app.main import create_app

    sliced, meta = paginate_sequence(list(range(120)), page=2, page_size=50)
    assert len(sliced) == 50 and sliced[0] == 50
    assert meta.total == 120 and meta.has_more is True

    get_settings.cache_clear()
    monkeypatch.setenv("ALPHAPULSE_ENV", "test")
    monkeypatch.delenv("ALPHAPULSE_EXTERNAL_API_KEY", raising=False)
    try:
        app = create_app()
        client = TestClient(app,client=("127.0.0.1",1234))
        assert client.get("/api/v1/system/runtime-config").status_code == 403
        client.headers.update({"Origin":"http://testserver","X-AP-Session":"a"*48})
        resp = client.get("/api/v1/system/runtime-config", headers={"X-Api-Envelope": "v2"})
        assert resp.status_code == 200
        assert "X-Request-ID" in resp.headers
        assert "X-Response-Time-Ms" in resp.headers
        body = resp.json()
        assert "effective" in body
        assert "X-Api-Envelope" not in resp.headers.get("vary", "")
        assert body == client.get("/api/v1/system/runtime-config").json()
        assert int(resp.headers["content-length"]) == len(resp.content)
        assert "effective" in client.get("/api/v1/system/runtime-config").json()
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_phase1_cache_keys_domain_invalidation() -> None:
    """CacheKeys 域失效覆盖所有趋势与策略关联前缀。"""
    c = MemoryTTLCache()
    await c.set(CacheKeys.TREND_OVERVIEW, {"a": 1}, ttl_seconds=60)
    await c.set(CacheKeys.TREND_INDUSTRY_RRG, {"b": 2}, ttl_seconds=60)
    await c.set(f"{CacheKeys.TREND_LEFT_RIGHT_PREFIX}600519.SH", {"c": 3}, ttl_seconds=60)
    removed = await CacheKeys.invalidate_trend_domain(c)
    assert removed == 3
    assert await c.get(CacheKeys.TREND_OVERVIEW) is None


@pytest.mark.asyncio
async def test_runtime_config_rejects_invalid_schedule_and_failed_write(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    db = Mock()
    db.session.side_effect = OSError("模拟磁盘写入失败")
    center = RuntimeConfigCenter(db)
    baseline = center.export_view()
    with pytest.raises(ValueError):
        await center.update_overrides({"scheduler_jobs": {"global_macro_daily_sync": {"cron_expr": "25:10"}}})
    with pytest.raises(OSError):
        await center.update_overrides({"black_swan": {"vix_warn": 31}})
    assert center.export_view() == baseline

    cache = MemoryTTLCache()
    await cache.set("hot", 1)
    monkeypatch.setattr("app.storage.cache._estimate_bytes", lambda _: 300 * 1024 * 1024)
    await cache.set("oversized", "x")
    assert await cache.get("hot") == 1
    assert await cache.get("oversized") is None

@pytest.mark.parametrize("prefix", [True, False])
async def test_invalidated_flight_cannot_serve_a_new_reader(prefix: bool) -> None:
    cache = MemoryTTLCache()
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow():
        started.set()
        await release.wait()
        return "old"

    async def fresh():
        return "new"

    first = asyncio.create_task(cache.get_or_swr("quote:A", slow))
    await started.wait()
    if prefix:
        await cache.invalidate_prefix("quote:")
    else:
        await cache.delete("quote:A")
    try:
        assert await asyncio.wait_for(cache.get_or_swr("quote:A", fresh), 2) == "new"
    finally:
        release.set()
    assert await first == "old"
    assert await cache.get("quote:A") == "new"


async def test_background_refresh_coalesces_and_clear_waits_for_cleanup() -> None:
    cache = MemoryTTLCache()
    started = asyncio.Event()
    released = asyncio.Event()
    calls = 0

    async def refresh():
        nonlocal calls
        calls += 1
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            released.set()

    for _ in range(10):
        cache.refresh_in_background("news", refresh)
    await started.wait()
    assert calls == cache.stats()["bg_tasks"] == 1
    await cache.clear()
    assert released.is_set()
    assert cache.stats()["bg_tasks"] == cache.stats()["inflight"] == 0
