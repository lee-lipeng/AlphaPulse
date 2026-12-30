"""v5 跨模块回归。"""
import asyncio
from datetime import date, timedelta
from types import SimpleNamespace

import polars as pl
import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.v1.overview import PersonalOverview, _collect
from app.core.config_center import TradingCostConfig
from app.engines.backtest import PortfolioBacktestEngine
from app.engines.signal_portfolio import compare_portfolios
from app.storage.memory_index import _FIELDS, ensure_memory_indexes, matching_ids


@pytest.mark.asyncio
async def test_fts_backfill_update_delete_and_fallback():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        for table, fields in _FIELDS.items():
            await conn.exec_driver_sql(f"CREATE TABLE {table}(id INTEGER PRIMARY KEY, {','.join(fields)})")
        table = "trade_executions"
        await conn.exec_driver_sql("INSERT INTO trade_executions(name) VALUES ('沪深主板')")
        assert await ensure_memory_indexes(conn)
        assert await ensure_memory_indexes(conn)
        assert await matching_ids(conn, table, {"沪深主"}, True) == [1]
        await conn.exec_driver_sql("UPDATE trade_executions SET name='回踩确认'")
        assert not await matching_ids(conn, table, {"沪深主"}, True)
        for indexed in (True, False):
            for term in ("回踩确认", "确认"):
                assert await matching_ids(conn, table, {term}, indexed) == [1]
            assert not await matching_ids(conn, table, {"%"}, indexed)
        await conn.exec_driver_sql("DELETE FROM trade_executions")
        assert not await matching_ids(conn, table, {"回踩确认"}, True)
    await engine.dispose()


@pytest.mark.asyncio
async def test_overview_isolates_failure_and_bad_data():
    async def fail():
        raise TimeoutError

    data = await _collect(PersonalOverview, deck=fail(), watchlist=asyncio.sleep(0, {"items": []}),
                          logs=asyncio.sleep(0, {"items": "bad"}))
    assert data == {"errors": ["deck", "logs"], "watchlist": {"items": []}}


def test_replay_executes_comparable_portfolios():
    days = [date(2026, 1, 5) + timedelta(days=i) for i in range(5)]
    bars = pl.DataFrame({"trade_date": days, **{k: [10.] * 5 for k in ("open","high","low","close")}})
    bars = bars.with_columns(*(pl.col(k).alias("raw_" + k) for k in ("open", "high", "low", "close")),
                             pl.lit(10.).alias("raw_reference"), pl.lit(False).alias("raw_suspended"))
    lake = SimpleNamespace(get_daily_bars_batch=lambda symbols, **kw: {s: bars for s in symbols},
                           get_daily_bars=lambda *args, **kw: pl.DataFrame())
    simulate = PortfolioBacktestEngine(lake, None)._simulate_slice
    rows = [{"trade_date": days[0].isoformat(), "symbol": f"60000{i}.SH", "replayed_confidence": 80}
            for i in range(3)]
    result = compare_portfolios(lake, simulate, rows, rows, TradingCostConfig(), days[-1])
    assert result["passed"] and result["champion"]["total_trades"] == 3
    assert result["champion"]["total_return_pct"] < 0
    assert not compare_portfolios(lake, simulate, rows, rows[:1], TradingCostConfig(), days[-1])["passed"]


def test_auction_replay_uses_recorded_board_and_auction_ratio():
    from app.engines.evolution.replay_evaluator import _filter_candidates_under_policy

    row = dict(strategy_id="strat_02_weak_to_strong", base_confidence=80, open_pct=8.0, board_scale=1.8, auction_ratio=6)
    assert _filter_candidates_under_policy([row], {})
    assert not _filter_candidates_under_policy([{**row, "board_scale": 1}], {})
    assert not _filter_candidates_under_policy([row], {"w2s_min_auction_ratio_pct": 7})


@pytest.mark.asyncio
async def test_registered_intraday_strategies_and_observation():
    from datetime import datetime

    from app.engines.intraday_strategy import ALL_INTRADAY_STRATEGIES, IntradayStrategyEngine
    from app.strategies.intraday_base import BaseIntradayStrategy, IntradayStrategyContext

    engine = IntradayStrategyEngine(*([None] * 8))
    assert tuple(engine.strategies._strategies) == ALL_INTRADAY_STRATEGIES
    assert all(isinstance(strategy, BaseIntradayStrategy) for strategy in engine.strategies._strategies.values())
    symbol = "600000.SH"
    dt = datetime(2026, 1, 5, 14, 35)
    q = SimpleNamespace(symbol=symbol, name="样本", pct_chg=3, price=10, volume_ratio=2, turnover_rate=5, circ_mv=0)
    m = SimpleNamespace(dist_vwap_pct=1, above_vwap_ratio=0.74, ret_5m=0.8, is_at_limit_up=False, vwap=9.9)
    daily = {symbol: {"ma5":9, "ma20":8, "high_15d_close":10}}
    ctx = IntradayStrategyContext("2026-01-05", dt, "ALL", {}, {symbol:q}, {symbol:m}, {}, {}, daily, [])
    ctx.inputs = dict(td_str=ctx.trade_date, dt=dt, eligible_quotes=ctx.eligible_quotes, micro_map=ctx.micro_map,
                      ind_map={}, daily_ctx=daily, im_shift=0)
    sid = "strat_05_tail_t1"
    assert await engine.strategies.run(sid, ctx) == []
    assert ctx.outputs[sid][0]["confidence_score"] > 76
    assert ctx.outputs["window_active"] and not engine._signal_first_ts


def test_tool_budget_intent_and_schema_coverage():
    from app.ai.runtime import DynamicToolRouter
    from app.main import app
    from app.tools.builtin import register_builtin_tools
    from app.tools.registry import AlphaPulseToolRegistry

    registry = AlphaPulseToolRegistry(SimpleNamespace())
    register_builtin_tools(registry)
    tools = DynamicToolRouter.select_openai_tools(registry, page_id="overview", question="龙虎榜")
    assert len(tools) <= 15
    assert "get_stock_lhb_game_forecast" in {t["function"]["name"] for t in tools}
    for path, operations in app.openapi()["paths"].items():
        for op in operations.values():
            content = op["responses"].get("200", {}).get("content", {})
            schema = content.get("application/json", {}).get("schema", {})
            if schema.get("type") == "object":
                pytest.fail(f"未声明具体返回类型 {path}")
