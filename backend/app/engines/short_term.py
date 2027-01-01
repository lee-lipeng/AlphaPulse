"""短线盘中、真实主力资金流、真实涨跌停四池、监管异动红线与每日复盘核心引擎（v2.1 Zero-Fake 版）。

严格执行 ROADMAP_V2.md 零伪造红线（OPT-03, OPT-05, OPT-06, OPT-11, OPT-21）：
1. OPT-03 真实资金流与背离识别：
   - 彻底移除涨跌幅线性合成主力资金公式；接入同花顺/东财真实行业与个股主力净流，自动标注「涨价出货警示」「逆势吸筹观察」背离信号，并落盘 DuckDB；接口冷却时明确返回 `data_status="unavailable"`。
2. OPT-05 真实涨跌停四池、真晋级率、真龙虎榜与真历史情绪：
   - 优先扶摇官方 + 东财四池，降级时基于 5300+ 全市场实时快照与精确涨跌停价 + 五档买一封单额真实核算；
   - 固化每日涨停记录至 SQLite `limit_up_daily_records`，零前视偏差计算真实昨日涨停溢价与分层 $k \to k+1$ 晋级率；
   - 彻底删除龙虎榜假席位模板与指数倒推历史情绪逻辑，未出榜时段自动回显最近已披露交易日真实榜单并标注日期。
3. OPT-06 动态双基准量能预测与真实两融/陆股通/离岸人民币：
   - 读取三市指数真实昨日成交与近 5 日均量双基准，接入沪深交易所真实两融余额、陆股通成交占比与实时离岸汇率。
4. OPT-11 交易所「严重异常波动（10日+100% / 30日+200%）」区间偏离红线自动测算与亏钱效应指标补全。
5. OPT-21 每日复盘历史快照固化回放与交易日志错题本归因统计。
"""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from app.core.calendar import MarketSession, trading_calendar
from app.core.symbol import (
    CORE_INDICES,
)
from app.engines.market_sync import MarketSyncService
from app.engines.universe import MarketUniverseEngine
from app.mcp.fuyao_client import FuyaoMcpClient
from app.notifiers.dispatcher import NotifierDispatcher
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake

if TYPE_CHECKING:
    from collections.abc import Callable

    from app.engines.cross_market_fusion import CrossMarketFusionEngine
    from app.engines.macro_timing import MacroTimingEngine
    from app.engines.risk_radar import RiskRadarEngine

from .short_term_akshare import ShortTermEngineAkshareMixin
from .short_term_anomaly import ShortTermEngineAnomalyMixin
from .short_term_auction import ShortTermEngineAuctionMixin
from .short_term_capital import ShortTermEngineCapitalMixin
from .short_term_common import _THS_MINI_RACER_LOCK as _THS_MINI_RACER_LOCK
from .short_term_common import ACTIVE_UNIVERSE as ACTIVE_UNIVERSE
from .short_term_common import BROAD_ETFS as BROAD_ETFS
from .short_term_common import HOT_MONEY_SEAT_DICT as HOT_MONEY_SEAT_DICT
from .short_term_common import UNIVERSE_NAME_MAP as UNIVERSE_NAME_MAP
from .short_term_common import UNIVERSE_THEME_MAP as UNIVERSE_THEME_MAP
from .short_term_common import ReviewUnavailableError as ReviewUnavailableError
from .short_term_common import _parse_cn_money as _parse_cn_money
from .short_term_common import _to_num as _to_num
from .short_term_fuyao import ShortTermEngineFuyaoMixin
from .short_term_history import ShortTermEngineHistoryMixin
from .short_term_journal import ShortTermEngineJournalMixin
from .short_term_premarket import ShortTermEnginePremarketMixin
from .short_term_redline import ShortTermEngineRedlineMixin
from .short_term_review import ShortTermEngineReviewMixin
from .short_term_sentiment import ShortTermEngineSentimentMixin


class ShortTermEngine(
    ShortTermEngineAuctionMixin,
    ShortTermEngineAnomalyMixin,
    ShortTermEngineSentimentMixin,
    ShortTermEngineReviewMixin,
    ShortTermEnginePremarketMixin,
    ShortTermEngineJournalMixin,
    ShortTermEngineCapitalMixin,
    ShortTermEngineAkshareMixin,
    ShortTermEngineRedlineMixin,
    ShortTermEngineHistoryMixin,
    ShortTermEngineFuyaoMixin,
):
    """短线竞价、盘中异动、真实主力资金、连板天梯、监管红线、情绪周期与每日复盘引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        db: DatabaseManager,
        cache: MemoryTTLCache,
        notifier: NotifierDispatcher,
        fuyao_mcp: FuyaoMcpClient | None = None,
        universe_engine: MarketUniverseEngine | None = None,
        market_sync: MarketSyncService | None = None,
        macro_engine: MacroTimingEngine | None = None,
        risk_engine: RiskRadarEngine | None = None,
        fusion_provider: Callable[[], CrossMarketFusionEngine] | None = None,
    ) -> None:
        self._fusion_provider = fusion_provider
        self._router = router
        self._lake = lake
        self._db = db
        self._cache = cache
        self._notifier = notifier
        self._fuyao_mcp = fuyao_mcp
        self._universe = universe_engine
        self._market_sync = market_sync
        self._macro = macro_engine
        self._risk = risk_engine
        self._trial_auction_cache: dict[tuple[str, str], QuoteSnapshot] = {}
        # FIX-02：盘中异动首次触发时间戳与 10 分钟冷却去重字典 (trade_date, symbol, event_type) -> (HH:MM:SS, epoch_ts)
        self._anomaly_events: dict[tuple[str, str, str], tuple[str, float]] = {}
        # 并发单飞锁：避免并发请求重复穿透慢速外网资金流与两融接口
        self._cap_flow_lock = asyncio.Lock()
        self._nb_macro_lock = asyncio.Lock()
        self._review_write_lock = asyncio.Lock()
        self._pool_write_lock = asyncio.Lock()
        self._verified_pool_day = ""

    def _get_fuyao_rest(self) -> Any | None:
        """获取可用的扶摇直连 REST 适配器（尊重单测禁用 `_fuyao_mcp = None` 的隔离约定）。"""
        if self._fuyao_mcp is None or not self._fuyao_mcp.is_configured:
            return None
        prov = self._router.get_provider("fuyao")
        if prov is not None and prov.is_available():
            return prov
        return None

    async def _get_name_industry_maps(self) -> tuple[dict[str, str], dict[str, str]]:
        if self._universe is not None:
            return await self._universe.get_name_and_industry_maps()
        return {}, {}

    async def _fetch_active_pool_quotes(self) -> tuple[list[QuoteSnapshot], list[QuoteSnapshot], list[QuoteSnapshot], str]:
        """获取核心指数 + 全市场活跃股票截面 + 宽基 ETF 实时行情。"""
        idx_syms = list(CORE_INDICES.keys())
        etf_syms = [s for s, _ in BROAD_ETFS]
        core_quotes, source = await self._router.fetch_spot_quotes(idx_syms + etf_syms)
        idx_set = set(idx_syms)
        idx_quotes = [q for q in core_quotes if q.symbol in idx_set]
        etf_quotes = [q for q in core_quotes if q.symbol not in idx_set]

        stock_quotes: list[QuoteSnapshot] = []
        if self._universe is not None:
            full_quotes, u_src = await self._universe.get_market_snapshot()
            if full_quotes:
                stock_quotes = full_quotes
                source = u_src

        if trading_calendar.get_session() == MarketSession.AUCTION_CANCEL:
            today_iso = trading_calendar.today_cn().isoformat()
            if self._trial_auction_cache and next(iter(self._trial_auction_cache))[0] != today_iso:
                self._trial_auction_cache.clear()
            for q in stock_quotes:
                self._trial_auction_cache[(today_iso, q.symbol)] = q

        return idx_quotes, stock_quotes, etf_quotes, source
