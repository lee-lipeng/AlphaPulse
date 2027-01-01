"""盘中大盘环境「红绿灯总闸门（GATE-01）」与七大 A 股 T+1 盘中实战策略独立引擎（STRAT-01 ~ STRAT-07）。

严格遵守 ROADMAP_V2_2_INTRADAY.md 第 0 节工程红线：
1. 独立拆分模块，严禁向 `short_term.py` 堆砌新策略；
2. 零付费数据源与防封禁：全市场扫描 100% 复用 `MarketUniverseEngine` 的 24 帧内存环形队列与实时 `VWAP`，仅对初筛入围的小样本候选标的（<= 30 只）按需拉取 `1m` 分时 K 线确认；
3. 合规与本地辅助边界：所有买点、做 T、封单衰减与止损提示均为本地研究与风控辅助决策，绝不接入任何实盘自动交易通道。
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.core.calendar import CN_TZ

if TYPE_CHECKING:

    from app.core.policy_registry import PolicyRegistry
    from app.engines.cross_market_fusion import CrossMarketFusionEngine
    from app.engines.evolution.market_pulse import MarketPulseService
    from app.engines.lhb_dynamics import LhbDynamicsEngine
from app.engines.macro_timing import MacroTimingEngine
from app.engines.risk_radar import RiskRadarEngine
from app.engines.short_term import ShortTermEngine
from app.engines.universe import MarketUniverseEngine
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import (
    SystemSetting,
)
from app.strategies.intraday_base import IntradayRegistry
from app.strategies.strat_01_leader_arb import Strat01LeaderArb
from app.strategies.strat_02_weak_to_strong import Strat02WeakToStrong
from app.strategies.strat_03_vwap_pullback import Strat03VwapPullback
from app.strategies.strat_04_first_yin_rebound import Strat04FirstYinRebound
from app.strategies.strat_05_tail_t1 import Strat05TailT1
from app.strategies.strat_06_seal_quality import Strat06SealQuality
from app.strategies.strat_07_holding_t0 import Strat07HoldingT0

from .intraday_strategy_common import ALL_INTRADAY_STRATEGIES as ALL_INTRADAY_STRATEGIES
from .intraday_strategy_common import DEFENSIVE_ALLOWED_STRATEGIES as DEFENSIVE_ALLOWED_STRATEGIES
from .intraday_strategy_common import DIVERGENCE_ALLOWED_STRATEGIES as DIVERGENCE_ALLOWED_STRATEGIES
from .intraday_strategy_common import STRATEGY_META as STRATEGY_META
from .intraday_strategy_common import IntradayRegimeGate as IntradayRegimeGate
from .intraday_strategy_common import IntradayRegimeMode as IntradayRegimeMode
from .intraday_strategy_common import _circ_mv_yi as _circ_mv_yi
from .intraday_strategy_common import _total_mv_yi as _total_mv_yi
from .intraday_strategy_filters import IntradayStrategyEngineFiltersMixin
from .intraday_strategy_history import IntradayStrategyEngineHistoryMixin
from .intraday_strategy_overview import IntradayStrategyEngineOverviewMixin


class IntradayStrategyEngine(
    IntradayStrategyEngineFiltersMixin,
    IntradayStrategyEngineOverviewMixin,
    IntradayStrategyEngineHistoryMixin,
):
    """盘中红绿灯总闸门与七大 A 股 T+1 实时实战策略引擎（STRAT-01 ~ STRAT-07）。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        db: DatabaseManager,
        cache: MemoryTTLCache,
        universe_engine: MarketUniverseEngine,
        short_term_engine: ShortTermEngine,
        macro_engine: MacroTimingEngine,
        risk_engine: RiskRadarEngine,
        options_engine: Any | None = None,
        fusion_engine: CrossMarketFusionEngine | None = None,
        policy_registry: PolicyRegistry | None = None,
        lhb_dynamics_engine: LhbDynamicsEngine | None = None,
        market_pulse: MarketPulseService | None = None,
    ) -> None:
        self._fusion = fusion_engine
        self._policy = policy_registry
        self._market_pulse = market_pulse
        self._lhb_dynamics = lhb_dynamics_engine
        self._router = router
        self._lake = lake
        self._db = db
        self._cache = cache
        self._universe = universe_engine
        self._short_term = short_term_engine
        self._macro = macro_engine
        self._risk = risk_engine
        self._options = options_engine
        self.gate = IntradayRegimeGate()
        self.strategies = IntradayRegistry()
        self.strategies.register(Strat01LeaderArb(self._build_signal))
        self.strategies.register(Strat02WeakToStrong(self._build_signal))
        self.strategies.register(Strat03VwapPullback(self._router, self._build_signal))
        self.strategies.register(Strat04FirstYinRebound(self._build_signal))
        self.strategies.register(Strat05TailT1(self._build_signal))
        self.strategies.register(Strat06SealQuality(self._build_signal, self._pin_triggered_at))
        self.strategies.register(Strat07HoldingT0(self._db, self._router, self._build_signal))

        # 当日首次触发时间戳与首次触发价全天锁定缓存：(trade_date, strategy_id, symbol) -> (HH:MM:SS, epoch_ts)
        self._emitted_signals: dict[str, str] = {}
        self._signal_first_ts: dict[tuple[str, str, str], tuple[str, float]] = {}
        self._signal_first_price: dict[tuple[str, str, str], float] = {}
        self._hydrated_trigger_dates: set[str] = set()
        self._overview_lock = asyncio.Lock()
        self._backfill_lock = asyncio.Lock()
        self._signal_write_lock = asyncio.Lock()

    # =========================================================================
    # 盘中临盘覆写总控条、全局黑名单、信号处置与自定义联盯分组（当日有效、收盘自动复位）
    # =========================================================================
    _OVERRIDE_KEY = "intraday_live_tactical_override"

    async def get_live_override(self, today_str: str | None = None) -> dict[str, Any]:
        """读取当日盘中临盘覆写配置（跨交易日自动失效复位）。"""
        td = today_str or datetime.now(CN_TZ).date().isoformat()
        default_ov: dict[str, Any] = {
            "active": False,
            "trade_date": td,
            "gate_mode_override": "auto",  # auto | OFFENSIVE | STRUCTURAL_DIVERGENCE | DEFENSIVE_FREEZE
            "ignore_vix_discount": False,
            "unlock_strategies": False,
            "max_dist_vwap_override": None,
            "min_confidence_override": None,
            "note": "",
            "updated_at": "",
        }
        async with self._db.read_session() as sess:
            row = await sess.get(SystemSetting, self._OVERRIDE_KEY)
            if not row or not row.value:
                return default_ov
            try:
                loaded = json.loads(row.value)
            except json.JSONDecodeError:
                return default_ov
        if str(loaded.get("trade_date") or "") != td:
            return default_ov
        merged = {**default_ov, **loaded}
        merged["active"] = (
            merged["gate_mode_override"] != "auto"
            or bool(merged["ignore_vix_discount"])
            or bool(merged["unlock_strategies"])
            or merged["max_dist_vwap_override"] is not None
            or merged["min_confidence_override"] is not None
        )
        return merged
