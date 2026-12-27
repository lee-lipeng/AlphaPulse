"""保护行情取值优先级、历史时点和两条行业聚合路径的计算口径。"""

from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import polars as pl
import pytest

from app.core.calendar import MarketSession
from app.engines.backtest_simulation import _lookup_panel_valuation
from app.engines.sector_linkage import _alias_members, _matching_members
from app.engines.short_term_auction import _auction_turnover
from app.engines.trend_sides import TrendAndSidesEngine
from app.providers.base import QuoteSnapshot


def test_alias_priority_and_stable_order():
    members = {"银行": ["B", "A"], "证券": ["A", "C"], "区域银行": ["D"]}
    assert _alias_members(("银行", "证券"), members) == ["B", "A", "C"]
    assert _alias_members(("大银行",), members) == ["B", "A"]
    assert _matching_members(["银行"], {"银": ["A"]}, min_name_length=2) == []


def test_combined_peers_limit_applies_after_deduplication():
    symbols = [str(i) for i in range(150)]
    members = {"芯片": symbols[:70], "算力": symbols[40:]}
    assert _alias_members(("芯片", "算力"), members) == symbols[:120]
    assert _matching_members(["芯片", "算力"], members) == symbols[:120]


@pytest.mark.parametrize(
    ("source", "tick", "session", "previous", "expected"),
    [
        ({"auction_amount": 0}, {"matched_amount": 80}, MarketSession.MORNING, 100, (0, 0)),
        (
            {"auction_amount": 25, "auction_yesterday_ratio_pct": 12.3456},
            {"matched_amount": 80},
            MarketSession.AUCTION_MATCH,
            100,
            (25, 12.35),
        ),
        (None, {"matched_amount": 80}, MarketSession.MORNING, 200, (80, 40)),
        (None, {"matched_amount": 0}, MarketSession.AUCTION_MATCH, 0, (50, None)),
        (None, None, MarketSession.MORNING, 200, (None, None)),
    ],
)
def test_auction_turnover_sources(source, tick, session, previous, expected):
    quote = QuoteSnapshot(symbol="000001.SZ", name="样本", price=10, prev_close=9, amount=50)
    assert _auction_turnover(source, tick, quote, session, previous) == expected


def test_valuation_does_not_read_future_observations():
    dates = {"A": ["2026-01-05", "2026-01-08"]}
    history = {"A": [("2026-01-05", {"pe": 9}), ("2026-01-08", {"pe": 10})]}
    assert _lookup_panel_valuation(dates, history, "B", "2026-01-08") is None
    assert _lookup_panel_valuation(dates, history, "A", "2026-01-04") is None
    assert _lookup_panel_valuation(dates, history, "A", "2026-01-07") == {"pe": 9}
    assert _lookup_panel_valuation(dates, history, "A", "2026-01-08") == {"pe": 10}


@pytest.mark.asyncio
async def test_rrg_panel_and_batch_calculations_agree():
    days = [str(date(2026, 1, 1) + timedelta(days=i)) for i in range(70)]
    benchmark = pl.DataFrame({"trade_date": days, "close": [100 + i for i in range(70)]})
    bars = {}
    rows = []
    for symbol, step in (("A", 1), ("B", -1)):
        closes = [100 + step * i for i in range(70)]
        bars[symbol] = pl.DataFrame({"trade_date": days, "close": closes, "amount": [100] * 70})
        for i, day in enumerate(days):
            rows.append(
                {
                    "trade_date": day,
                    "symbol": symbol,
                    "rn_desc": len(days) - i,
                    "above_ma20": int(step > 0),
                    "amount": 100,
                    "ret": step / closes[i - 1] if i else None,
                }
            )

    engine = SimpleNamespace(
        _universe=SimpleNamespace(
            get_name_and_industry_maps=AsyncMock(return_value=({}, {"A": "样本", "B": "样本"}))
        ),
        _lake=SimpleNamespace(
            get_rrg_daily_panel=object(),
            run_async=AsyncMock(return_value=pl.DataFrame(rows)),
        ),
    )
    compute = TrendAndSidesEngine._compute_industry_rrg_core
    batch = await compute(engine, bars, benchmark)
    panel = await compute(engine, None, benchmark)
    assert len(batch) == 1
    assert batch[0]["pct_above_ma20"] == 50
    assert panel == batch
