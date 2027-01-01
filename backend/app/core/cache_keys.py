"""全局 L1 缓存键集中注册表（CacheKeys）。

彻底替代全仓 200+ 处散落硬编码缓存字符串，杜绝拼写错配、幽灵键（只读不写）与死失效前缀。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.storage.cache import MemoryTTLCache


class CacheKeys:
    """AlphaPulse 全站标准缓存键与域前缀常量。"""

    # --- 市场全景与指数 ---
    UNIVERSE_PREFIX = "universe:"
    UNIVERSE_SNAPSHOT = "universe:market_snapshot"
    DEEP_INSIGHT_PREFIX = "market:deep_insight:"

    # --- 短线、竞价与情绪 ---
    SHORT_TERM_PREFIX = "short_term:"
    SENTIMENT_LADDER = "short_term:sentiment_ladder"
    SENTIMENT_LADDER_WITH_ST = "short_term:sentiment_ladder:with_st"
    FOUR_POOLS_AK = "short_term:ak_four_pools"

    @classmethod
    def four_pools(cls, trade_date: str, session: str) -> str:
        """四池数据不能跨交易日，也不能将盘前和午间的长缓存带入连续竞价。"""
        return f"{cls.FOUR_POOLS_AK}:{trade_date}:{session}"

    # --- 盘中策略与板块联动 ---
    INTRADAY_OVERVIEW_PREFIX = "intraday:overview:"
    REPLAY_PREFIX = "replay:"
    LINKAGE_PREFIX = "linkage:"

    # --- 趋势、行业轮动与左右侧 ---
    TREND_OVERVIEW = "phase3:trend_overview"
    TREND_INDUSTRY_RRG = "trend_sides:industry_rrg"
    TREND_LEFT_RIGHT_PREFIX = "phase3:left_right:"
    TREND_SIDES_PREFIX = "trend_sides:"

    # --- 宽基 ETF 与国家队 ---
    ETF_PREFIX = "etf:"
    ETF_EXCHANGE_SHARES = "etf:official_exchange_shares"
    ETF_NAV_HISTORY = "etf:official_nav_history"
    ETF_LIVE_IOPV = "etf:live_iopv_map"
    ETF_TAIL_SURGE_PREFIX = "etf:tail_surge_map:"

    # --- 全球宏观与跨市场融合 ---
    GLOBAL_MACRO_OVERVIEW = "global_macro:overview_v1"
    FUSION_PREFIX = "fusion:"
    ADVISOR_PREFIX = "advisor:"

    # --- 龙虎榜动力学 ---
    LHB_DYNAMICS_PREFIX = "lhb_dynamics:"

    @classmethod
    async def invalidate_trend_domain(cls, cache: MemoryTTLCache) -> int:
        """统一失效趋势/宽度/RRG/左右侧全部关联缓存。"""
        total = 0
        for p in (cls.TREND_OVERVIEW, cls.TREND_SIDES_PREFIX, cls.TREND_LEFT_RIGHT_PREFIX):
            total += await cache.invalidate_prefix(p)
        return total

    @classmethod
    async def invalidate_eod_domains(cls, cache: MemoryTTLCache) -> int:
        """盘后落湖或手动同步完成后统一失效全站衍生缓存。"""
        total = await cls.invalidate_trend_domain(cache)
        for p in (
            cls.DEEP_INSIGHT_PREFIX,
            cls.SHORT_TERM_PREFIX,
            cls.UNIVERSE_PREFIX,
            cls.FUSION_PREFIX,
            cls.REPLAY_PREFIX,
        ):
            total += await cache.invalidate_prefix(p)
        return total

    @classmethod
    async def invalidate_policy_domains(cls, cache: MemoryTTLCache) -> int:
        """策略参数发布或回滚后统一失效下游决策缓存。"""
        total = 0
        for p in (
            cls.INTRADAY_OVERVIEW_PREFIX,
            "intraday:gate:last",
            cls.REPLAY_PREFIX,
            cls.FUSION_PREFIX,
            cls.ADVISOR_PREFIX,
            cls.TREND_LEFT_RIGHT_PREFIX,
        ):
            total += await cache.invalidate_prefix(p)
        return total
