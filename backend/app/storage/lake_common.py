"""L2 本地分析型量化数据湖（DuckDB + Parquet）。

负责高频读写全市场历史日 K 线、指数日线、估值横截面、真实主力资金流及宏观择时序列：
- 列式存储 + 向量化执行，全市场 5000+ 股票策略扫描控制在秒级；
- 内置单事务分块批量参数化写入与线程锁保障并发安全。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, TypeVar

_T = TypeVar("_T")

BREADTH_MIN_BARS = 15
BREADTH_MIN_STOCKS = 2500


def breadth_required_samples(min_stocks_per_day: int = BREADTH_MIN_STOCKS) -> int:
    """宽度计算和补齐进度共用同一有效样本门槛。"""
    return max(1, int(min_stocks_per_day * 0.8))


async def run_lake_async[T](lake: Any, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """安全卸载 DuckDB 同步调用至专用线程池；兼容轻量单测桩未实现 `run_async` 的场景。"""
    runner = getattr(lake, "run_async", None)
    if callable(runner):
        return await runner(fn, *args, **kwargs)
    return fn(*args, **kwargs)

# 允许动态拼接的表名白名单与合法 SQL 标识符正则（防范 SQL 注入与静态审计告警）
_ALLOWED_LAKE_TABLES: frozenset[str] = frozenset(
    {
        "daily_bars",
        "daily_execution_bars",
        "daily_qfq_verified",
        "index_daily_bars",
        "sentiment_daily",
        "etf_share_daily",
        "market_breadth_daily",
        "daily_valuation_snapshot",
        "daily_equity_turnover",
        "capital_flow_daily",
        "macro_market_daily",
        "global_macro_series",
        "cftc_cot_weekly",
        "global_rate_path_snapshots",
        "global_economic_calendar",
        "auction_ticks",
        "auction_curve_ticks",
        "option_daily_stats",
        "cffex_inst_positions",
        "option_lhb_daily",
        "intraday_sector_timeline",
        "intraday_sentiment_timeline",
        "intraday_focus_bars_1m",
        "hot_rank_daily",
        "stock_gene_snapshot",
        "lhb_seat_history",
        "lhb_seat_trajectories",
        "lhb_seat_profiles_dynamic",
        "lhb_seat_cooccurrence",
        "intraday_candidate_features",
        "policy_observations",
        "regime_history_daily",
        "lake_meta",
    }
)
_SQL_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
