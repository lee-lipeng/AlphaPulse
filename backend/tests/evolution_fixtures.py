"""快慢环、版本治理和回放测试共用的隔离环境。"""

from pathlib import Path

import pytest

from app.core.event_bus import EventBus
from app.core.plugin_manager import PluginManager
from app.core.policy_registry import PolicyRegistry
from app.engines.evolution import (
    EvolutionEngine,
    IntradayReplayEvaluator,
    MarketCycleRegimeDetector,
)
from app.engines.lhb_dynamics import LhbDynamicsEngine
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake


@pytest.fixture
async def evo_env(tmp_path: Path):
    """构建完全隔离的本地 SQLite + DuckDB 进化引擎测试沙箱。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'evo.db').as_posix()}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "evo.duckdb", tmp_path / "parquet")
    lake.initialize()
    cache = MemoryTTLCache()
    bus = EventBus()
    router = DataRouter(PluginManager())
    policy_reg = PolicyRegistry(db, event_bus=bus)
    await policy_reg.hydrate_from_db()
    lhb_eng = LhbDynamicsEngine(
        router=router,
        lake=lake,
        db=db,
        cache=cache,
        policy_registry=policy_reg,
        event_bus=bus,
    )
    regime_det = MarketCycleRegimeDetector(lake, policy_reg)
    replay_eval = IntradayReplayEvaluator(lake=lake, db=db, policy_registry=policy_reg)
    evo = EvolutionEngine(
        db=db,
        lake=lake,
        policy_registry=policy_reg,
        regime_detector=regime_det,
        replay_evaluator=replay_eval,
        lhb_dynamics=lhb_eng,
        event_bus=bus,
    )
    try:
        yield {
            "db": db,
            "lake": lake,
            "bus": bus,
            "policy": policy_reg,
            "lhb": lhb_eng,
            "regime": regime_det,
            "replay": replay_eval,
            "evo": evo,
        }
    finally:
        lake.close()
        await db.close()
