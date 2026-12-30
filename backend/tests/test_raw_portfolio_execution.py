from datetime import date, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from app.api.v1 import research
from app.engines.backtest import PortfolioBacktestEngine
from app.engines.execution_history import _FIELDS, import_execution_history
from app.engines.screener import ScreenerEngine
from app.storage.lake import MarketDataLake

SYMBOL = "600519.SH"
SCALE = 0.6963785911795675
# Unadjusted daily OHLC, Kweichow Moutai, 2014-10-27..31, public Sina A-share daily bars.
# Only these five prices are market observations; warmup, signal and no-action references
# below are controlled fixture inputs. Not an estimate of historical taxes or actual returns.
OHLC = [
    (156.97, 159.1, 154.89, 157.5),
    (157.32, 159.1, 157.18, 158.74),
    (158.8, 159.56, 157.48, 158.3),
    (158.0, 158.0, 155.1, 155.42),
    (155.47, 156.9, 154.35, 156.68),
]
DSL = {"rules": [{"field": "turnover_rate", "op": "==", "value": 8.88}]}


class ReplayResponse:
    fields = _FIELDS.split(",")
    error_code = "0"

    def __init__(self, rows):
        self.rows = iter(rows)

    def next(self):
        self.value = next(self.rows, None)
        return self.value is not None

    def get_row_data(self):
        return self.value


@pytest.fixture
def lake(tmp_path):
    store = MarketDataLake(tmp_path / "bars.duckdb", tmp_path / "pq")
    yield store
    store.close()


def seed(lake, scale=SCALE, *, symbol=SYMBOL):
    rows, tape = [], []
    start = date(2014, 10, 27)
    last = 155.0
    for i in range(-100, 5):
        day = start + timedelta(days=i)
        o, h, low, c = OHLC[i] if i >= 0 else (155.0, 156.0, 154.0, 155.0)
        rows.append(
            dict(
                symbol=symbol,
                trade_date=day,
                open=o * scale,
                high=h * scale,
                low=low * scale,
                close=c * scale,
                volume=10000,
                adj_factor=1.0,
                turnover_rate=8.88 if i == 1 else 0.0,
            )
        )
        tape.append(
            [
                str(day),
                "sh." + symbol[:6],
                str(o),
                str(h),
                str(low),
                str(c),
                "10000",
                str(last),
                "3",
                "1",
            ]
        )
        last = c
    lake.upsert_daily_bars(rows)
    return tape


def load(lake, tape, symbol=SYMBOL):
    def fetch(code, fields, **kwargs):
        assert code == "sh." + symbol[:6] and fields == _FIELDS and kwargs["adjustflag"] == "3"
        return ReplayResponse(tape)

    return import_execution_history(
        lake,
        SimpleNamespace(query_history_k_data_plus=fetch),
        symbol,
        date(2014, 1, 1),
        date(2014, 10, 31),
    )


async def post(lake, monkeypatch, suffix="run", **params):
    app = FastAPI()
    app.include_router(research.router, prefix="/api/v1")
    bt = PortfolioBacktestEngine(lake, ScreenerEngine)
    monkeypatch.setattr(research, "get_container", lambda: SimpleNamespace(backtest_engine=bt))
    args = dict(custom_dsl=DSL, days=100, max_positions=5, use_market_gate=False, slippage_bps=20)
    if suffix == "run":
        args.update(
            max_hold_days=3, stop_loss_pct=-20, trailing_trigger_pct=30, trailing_drawdown_pct=20
        )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        result = await c.post("/api/v1/research/backtest/" + suffix, json={**args, **params})
        assert result.status_code == 200, result.text
        return result.json()


@pytest.mark.parametrize("scale", [1.0, SCALE, 0.23])
async def test_real_raw_lot_cash_and_mark_independent_of_signal_scale(lake, monkeypatch, scale):
    tape = seed(lake, scale)
    assert load(lake, tape) == len(tape)
    result = await post(lake, monkeypatch)
    assert result["status"] == "ok", result
    (trade,) = result["trades"]
    buy, sell = 158.8 * 1.002, 156.68 * 0.998
    qty = int(100000 / buy / 100) * 100
    cost = buy * qty + max(5, buy * qty * 0.00025)
    proceeds = sell * qty - max(5, sell * qty * 0.00025) - sell * qty * 0.0005
    assert result["params"]["cost_basis"] == "configured_constant_rates_not_historical_tax_schedule"
    assert trade["entry_date"] == "2014-10-29" and trade["exit_date"] == "2014-10-31"
    assert trade["shares"] == qty == 600
    assert trade["pnl_yuan"] == round(proceeds - cost, 2) == -1744.81
    equity = {x["trade_date"]: x["equity"] for x in result["equity_curve"]}
    assert equity["2014-10-29"] == round(500000 - cost + qty * 158.30, 2)
    assert result["summary"]["final_equity"] == 500000 + trade["pnl_yuan"]


@pytest.mark.parametrize("suffix,key", [("run", "trades"), ("heatmap", "cells")])
async def test_legacy_adjusted_only_is_not_raw_or_profitable(lake, monkeypatch, suffix, key):
    seed(lake)
    res = await post(lake, monkeypatch, suffix)
    assert res["status"] == "insufficient_data" and "backfill-execution" in res["message"]
    assert res.get("summary") is None and not res[key]


async def test_unresolved_entitlement_blocks_hold_not_flat_ex_date_entry(lake, monkeypatch):
    tape = seed(lake)
    tape[-3][7] = "150"  # exchange reference at T+1; portfolio did not hold before the event
    load(lake, tape)
    assert (await post(lake, monkeypatch))["status"] == "ok"
    tape[-2][7] = (
        "130.70"  # differs by 27.60; must not credit that difference or infer split shares
    )
    load(lake, tape)
    blocked = await post(lake, monkeypatch)
    assert blocked["status"] == "insufficient_data" and blocked["summary"] is None
    assert "2014-10-30" in blocked["message"] and not blocked["trades"]


@pytest.mark.parametrize(
    "symbol,capital,expected",
    [
        ("688981.SH", 125000.0, 0),
        ("600519.SH", 125000.0, 100),
        ("688981.SH", 175000.0, 219),
    ],
)
async def test_star_minimum_order_and_one_share_increment(
    lake, monkeypatch, symbol, capital, expected
):
    load(lake, seed(lake, symbol=symbol), symbol)
    res = await post(lake, monkeypatch, initial_capital=capital)
    assert res["status"] == "ok"
    assert sum(t["shares"] for t in res["trades"]) == expected


def test_malformed_raw_source_does_not_partially_overwrite(lake):
    tape = seed(lake)
    tape[-1][8] = "2"
    with pytest.raises(ValueError, match="复权口径"):
        load(lake, tape)
    assert lake.conn.execute("select count(*) from daily_execution_bars").fetchone() == (0,)


async def test_raw_reference_is_not_a_substitute_for_an_action_ledger(lake, monkeypatch):
    tape = seed(lake)
    load(lake, tape)
    # A dated change in the signal factor independently flags an event, even
    # when a source reports unchanged preclose. Do not mint shares or cash.
    lake.conn.execute("UPDATE daily_bars SET adj_factor=2 WHERE trade_date >= DATE '2014-10-30'")
    result = await post(lake, monkeypatch)
    assert result["summary"] is None and "2014-10-30" in result["message"]


async def test_walk_forward_and_promotion_with_missing_raw_evidence(lake, monkeypatch):
    from app.core.config_center import TradingCostConfig
    from app.engines.signal_portfolio import compare_portfolios

    seed(lake)
    lake.conn.execute("UPDATE daily_bars SET turnover_rate=8.88")
    wf = await post(lake, monkeypatch, "walk-forward", folds=2)
    assert wf["status"] == "insufficient_data" and wf["folds"] == [] and wf.get("summary") is None
    rows = [{"symbol": SYMBOL, "trade_date": "2014-10-28", "replayed_confidence": 80}]
    res = compare_portfolios(
        lake,
        PortfolioBacktestEngine(lake, ScreenerEngine)._simulate_slice,
        rows,
        rows,
        TradingCostConfig(),
        date(2014, 10, 31),
    )
    assert res["status"] == "insufficient_data" and res["passed"] is False and "message" in res


async def test_suspended_session_never_fills_or_skips_unexplained_gaps(lake, monkeypatch):
    tape = seed(lake)
    # Known suspension on the prospective entry session: order cannot fill.
    tape[-3][9] = "0"
    load(lake, tape)
    assert (await post(lake, monkeypatch))["trades"] == []
    tape[-3][9] = "1"
    load(lake, tape)
    lake.conn.execute("DELETE FROM daily_execution_bars WHERE trade_date=DATE '2014-10-30'")
    missing = await post(lake, monkeypatch)
    assert missing["status"] == "insufficient_data" and "2014-10-30" in missing["message"]


def test_failed_source_leaves_signal_store_and_raw_evidence_unchanged(lake):
    seed(lake)
    client = SimpleNamespace(
        query_history_k_data_plus=lambda *a, **k: SimpleNamespace(error_code="1")
    )
    with pytest.raises(ValueError, match="未返回"):
        import_execution_history(lake, client, SYMBOL, date(2014, 1, 1), date(2014, 10, 31))
    assert lake.conn.execute("select count(*) from daily_bars").fetchone() == (105,)
    assert lake.conn.execute("select count(*) from daily_execution_bars").fetchone() == (0,)


async def test_asgi_settings_cost_override_and_not_historical_tax(lake, monkeypatch):
    from app.core.config_center import RuntimeConfigCenter

    load(lake, seed(lake))
    cfg = RuntimeConfigCenter()
    cfg.current.trading_cost.stamp_tax_rate = 0.001
    monkeypatch.setattr(ScreenerEngine, "_runtime_config", cfg, raising=False)
    result = await post(lake, monkeypatch)
    assert result["params"]["stamp_tax_rate"] == 0.001
    (trade,) = result["trades"]
    assert trade["shares"] == 600 and trade["pnl_yuan"] == -1791.72


@pytest.mark.parametrize("session_evidence", ["benchmark", "exact_calendar"])
async def test_all_symbols_missing_next_session_never_move_entry_forward(
    lake, monkeypatch, session_evidence
):
    from app.core.calendar import trading_calendar
    from app.core.config_center import TradingCostConfig
    from app.engines.signal_portfolio import compare_portfolios

    tape = seed(lake)
    load(lake, tape)
    missing = date(2014, 10, 29)
    if session_evidence == "benchmark":
        lake.upsert_daily_bars(
            [
                dict(
                    symbol="000300.SH",
                    trade_date=missing,
                    open=2000.0,
                    high=2000.0,
                    low=2000.0,
                    close=2000.0,
                    volume=10000.0,
                )
            ],
            is_index=True,
        )
    else:
        monkeypatch.setattr(trading_calendar, "_exact_trade_days", {missing})
    lake.conn.execute("DELETE FROM daily_bars WHERE trade_date=?", [missing])
    lake.conn.execute("DELETE FROM daily_execution_bars WHERE trade_date=?", [missing])
    result = await post(lake, monkeypatch, max_hold_days=2)
    assert result["status"] == "insufficient_data" and result["summary"] is None
    assert str(missing) in result["message"] and result["trades"] == []
    rows = [{"symbol": SYMBOL, "trade_date": "2014-10-28", "replayed_confidence": 80}]
    res = compare_portfolios(
        lake,
        PortfolioBacktestEngine(lake, ScreenerEngine)._simulate_slice,
        rows,
        rows,
        TradingCostConfig(),
        date(2014, 10, 31),
    )
    assert res["status"] == "insufficient_data" and res["passed"] is False
    assert str(missing) in res["message"] and "champion" not in res


@pytest.mark.parametrize("listing_end", ["2014-10-29", "2014-10-30"])
async def test_no_entry_or_unevidenced_liquidation_at_listing_end(lake, listing_end):
    load(lake, seed(lake))
    bt = PortfolioBacktestEngine(lake, ScreenerEngine)
    ctx = await bt._prepare_context(custom_dsl=DSL, days=100)
    ctx["stock_series"][SYMBOL]["listing_end"] = listing_end
    result = bt._simulate_slice(ctx, ctx["timeline"], use_market_gate=False, max_hold_days=3)
    if listing_end == "2014-10-29":
        assert result["status"] == "ok" and result["summary"]["total_trades"] == 0
    else:
        assert result["status"] == "insufficient_data" and result["summary"] is None
        assert listing_end in result["message"] and "终止上市" in result["message"]


async def test_stale_entire_equity_panel_is_not_a_complete_latest_backtest(lake, monkeypatch):
    load(lake, seed(lake))
    last = date(2014, 10, 31)
    lake.upsert_daily_bars(
        [
            dict(
                symbol="000300.SH",
                trade_date=last,
                open=2000.0,
                high=2000.0,
                low=2000.0,
                close=2000.0,
                volume=10000.0,
            )
        ],
        is_index=True,
    )
    lake.conn.execute("DELETE FROM daily_bars WHERE trade_date=?", [last])
    lake.conn.execute("DELETE FROM daily_execution_bars WHERE trade_date=?", [last])
    result = await post(lake, monkeypatch)
    assert result["status"] == "insufficient_data" and result["summary"] is None
    assert str(last) in result["message"] and result["equity_curve"] == []


@pytest.mark.parametrize("gap_day", [date(2014, 10, 29), date(2014, 10, 30)])
@pytest.mark.parametrize("known_closed", [False, True])
async def test_unknown_calendar_gap_is_not_skipped_while_trading(
    lake, monkeypatch, gap_day, known_closed
):
    from app.core.calendar import trading_calendar
    from app.core.config_center import TradingCostConfig
    from app.engines.signal_portfolio import compare_portfolios

    load(lake, seed(lake))
    if known_closed:
        # An authoritative calendar marked precisely this exceptional weekday closed.
        monkeypatch.setattr(
            trading_calendar,
            "_exact_trade_days",
            {
                date(2014, 10, 28),
                date(2014, 10, 31),
                date(2014, 10, 29) if gap_day.day == 30 else date(2014, 10, 30),
            },
        )
        # The exchange reference after an actual holiday still references the
        # preceding session's close, not the missing synthetic bar.
        next_session = gap_day + timedelta(days=1)
        prior_close = float(
            lake.conn.execute(
                "SELECT close FROM daily_execution_bars WHERE trade_date=?",
                [gap_day - timedelta(days=1)],
            ).fetchone()[0]
        )
        lake.conn.execute(
            "UPDATE daily_execution_bars SET reference=? WHERE trade_date=?",
            [prior_close, next_session],
        )
    else:
        monkeypatch.setattr(trading_calendar, "_exact_trade_days", None)
    lake.conn.execute("DELETE FROM daily_bars WHERE trade_date=?", [gap_day])
    lake.conn.execute("DELETE FROM daily_execution_bars WHERE trade_date=?", [gap_day])
    res = await post(lake, monkeypatch, max_hold_days=2)
    if known_closed:
        assert res["status"] == "ok", res
        assert len(res["trades"]) == 1
    else:
        assert res["status"] == "insufficient_data", res
        assert res.get("summary") is None and str(gap_day) in res["message"]
        assert "日历覆盖不足" in res["message"]
        rows = [{"symbol": SYMBOL, "trade_date": "2014-10-28", "replayed_confidence": 80}]
        comparison = compare_portfolios(
            lake,
            PortfolioBacktestEngine(lake, ScreenerEngine)._simulate_slice,
            rows,
            rows,
            TradingCostConfig(),
            date(2014, 10, 31),
        )
        assert comparison["status"] == "insufficient_data" and not comparison["passed"]
        assert "日历覆盖不足" in comparison["message"]


def test_calendar_boundary_never_infers_uncertified_closure(monkeypatch):
    from app.core.calendar import trading_calendar
    from app.engines.execution_prices import first_unconfirmed_session

    monkeypatch.setattr(trading_calendar, "_exact_trade_days", {date(2014, 10, 28)})
    assert first_unconfirmed_session("2014-10-28", "2014-10-30") == "2014-10-29"
    assert first_unconfirmed_session("2014-10-31", "2014-11-03") is None
