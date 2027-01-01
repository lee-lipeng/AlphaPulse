"""独立研究口径的最小反例测试。"""

import numpy as np
import polars as pl
import pytest
from defensive import hypotheses, original_selection, trend_hypotheses
from portfolio import Prices, simulate
from prepare import stock_panel
from rules import as_dsl, candidates
from scan import labels, picks, universe_fields, year_stats
from valuation import hypotheses as value_hypotheses

from app.engines.screener import ScreenerEngine


def test_fixed_grid_compiles_to_dsl():
    unique = set()
    for grid in (candidates(), hypotheses(), trend_hypotheses(), value_hypotheses()):
        assert "is_main_board" in universe_fields(grid)
        for spec in grid.values():
            signature = tuple(sorted(spec))
            assert signature not in unique, "重复的研究条件会夸大搜索规模"
            unique.add(signature)
            ScreenerEngine._validate_dsl(as_dsl(spec, -1))
    assert len(unique) == 8224
    with pytest.raises(ValueError, match="主板范围"):
        universe_fields({"主板": [("is_main_board", "==", 1)], "全市场": []})


def test_replay_refuses_rule_drift():
    with pytest.raises(ValueError, match="开发条件与原冻结版本不同"):
        original_selection("defensive", {"D10": {"hold": 6}})


def test_entry_before_exit_and_no_cross_fold_leak():
    days = np.arange("2023-08-01", "2023-11-01", dtype="datetime64[D]").astype(str)
    indices = np.delete(np.arange(len(days)), 66)
    c = np.full(len(indices), 10.0)
    c[61:64] = [11.0, 9.9, 10.1]
    o = c.copy()
    o[60] = 11.0
    df = pl.DataFrame(
        {
            "symbol": ["600000.SH"] * len(c),
            "td": days[indices],
            "o": o,
            "h": np.maximum(o, c),
            "l": np.minimum(o, c),
            "c": c,
            "v": np.ones(len(c)) * 500,
            "a": np.ones(len(c)) * 1e8,
            "pre": np.r_[10.0, c[:-1]],
            "turn": np.ones(len(c)),
            "st": np.zeros(len(c), bool),
        }
    )
    panel = stock_panel(df, days)
    # 59 信号日的次日开盘涨停，尽管收盘已打开仍不买入。
    assert panel["entry"][59] == 1
    assert panel["entry"][65] == 2
    assert panel["entry"][61] == 0
    assert panel["end1"][60] == 63
    assert panel["end1"][64] == 67
    arr = {k: panel[k].to_numpy() for k in panel.columns}
    bench = {
        "trade_date": days,
        "open": np.ones(len(days)) * 100,
        "close": np.ones(len(days)) * 100,
    }
    assert labels(arr, bench, 66, 1)[1][64] == 0
    assert labels(arr, bench, 67, 1)[1][64] == 1
    arr["market_regime"] = np.zeros(len(c))
    stats = year_stats(arr, bench, 66, {"全部": []}, 2023)
    row = stats.filter((pl.col("regime") == 9) & (pl.col("hold") == 1)).row(0, named=True)
    assert row["unclosed"] == 1
    assert row["limit_skip"] == 2
    assert row["trades"] + row["limit_skip"] + row["absent"] + row["unclosed"] == row["signals"]


def test_rank_limit_is_applied_before_execution():
    arr = {
        "day": np.array([1, 1, 1, 2, 2, 3]),
        "signal": np.array([1, 1, 1, 0, 1, 1]),
        "entry": np.array([1, 0, 0, 0, 0, 0]),
    }
    np.testing.assert_array_equal(picks(arr, [("signal", "==", 1)], 2), [0, 1, 4, 5])


def test_portfolio_lots_corporate_action_and_locked_exit():
    days = np.arange("2023-09-01", "2023-09-07", dtype="datetime64[D]").astype(str)
    prices = Prices(
        ["甲", "乙"],
        np.full((6, 2), 10.0),
        np.full((6, 2), 10.0),
        np.ones((6, 2)),
        np.ones((6, 2), bool),
    )
    prices.closes[2:, 0] = 5.0
    prices.factors[2:, 0] = 2.0
    prices.sellable[2, 0] = False
    entries = {1: [("甲", 0)], 2: [("甲", 0)], 3: [("乙", 0)], 4: [("乙", 1)]}
    stats, history, trades = simulate(prices, days, entries, 1, slots=1, capital=10000, slip=0)
    assert len(trades) == 1
    trade = trades[0]
    assert trade["qty"] == 900
    assert trade["buy"] == days[1] and trade["sell"] == days[3] and trade["deferred"] == 1
    assert trade["pnl"] == pytest.approx(-5 * 2 - 9000 * (0.0005 + 2 * 0.00001))
    assert stats["blocked"] == 1 and stats["unclosed"] == 0
    assert history[1]["nav"] == history[2]["nav"]
    assert stats["total_pct"] == pytest.approx(trade["pnl"] / 100)


def test_regime_switch_keeps_original_horizon_and_shares_cash():
    days = np.arange("2024-01-02", "2024-01-08", dtype="datetime64[D]").astype(str)
    prices = Prices(
        ["甲", "乙"],
        np.full((6, 2), 10.0),
        np.full((6, 2), 10.0),
        np.ones((6, 2)),
        np.ones((6, 2), bool),
    )
    entries = {1: [("甲", 0)], 2: [("乙", 0), ("甲", 0)]}
    horizons = {1: 4, 2: 1}
    _, history, trades = simulate(prices, days, entries, horizons, slots=2)
    assert history[2]["positions"] == 2
    assert [(t["symbol"], t["sell"]) for t in trades] == [("乙", days[3]), ("甲", days[5])]
    assert [t["symbol"] for t in simulate(prices, days, entries, horizons, slots=1)[2]] == ["甲"]
    assert simulate(prices, days, entries, 1) == simulate(prices, days, entries, {1: 1, 2: 1})
    with pytest.raises(ValueError, match="入场当天"):
        simulate(prices, days, entries, {1: 0})


def test_large_order_commission_and_star_minimum():
    days = np.arange("2024-01-02", "2024-01-05", dtype="datetime64[D]").astype(str)
    prices = Prices(
        ["688001.SH"],
        np.full((3, 1), 2.0),
        np.full((3, 1), 2.0),
        np.ones((3, 1)),
        np.ones((3, 1), bool),
    )
    entries = {1: [("688001.SH", 0)]}
    assert not simulate(prices, days, entries, 1, slots=1, capital=350, slip=0)[2]
    _, _, deals = simulate(prices, days, entries, 1, slots=1, capital=2000000, slip=0)
    assert deals[0]["qty"] == 999700 and deals[0]["cost"] <= 2000000


def test_synthetic_clipped_slippage_and_known_delisting():
    from portfolio import cash_flow

    days = np.arange("2025-01-02", "2025-01-07", dtype="datetime64[D]").astype(str)
    prices = Prices(
        ["600010.SH"],
        np.full((5, 1), 10.0),
        np.full((5, 1), 10.0),
        np.ones((5, 1)),
        np.ones((5, 1), bool),
        upper=np.full((5, 1), 11.0),
        lower=np.full((5, 1), 9.0),
    )
    prices.opens[1, 0] = 10.99
    prices.closes[2, 0] = 9.01
    entries = {1: [("600010.SH", 0)]}
    result, _, trades = simulate(prices, days, entries, 1, slots=1, slip=0.002)
    t = trades[0]
    assert t["cost"] == pytest.approx(cash_flow(11 * t["qty"], days[1], False))
    assert t["sale"] == pytest.approx(cash_flow(9 * t["qty"], days[2], True))
    assert result["delisted"] == 0
    prices.closes[2:, 0] = 0
    prices.delisted = {0: days[3]}
    result, curve, trades = simulate(prices, days, entries, 1, slots=1, slip=0.002)
    assert [row["positions"] for row in curve] == [0, 1, 1, 0, 0]
    assert result["delisted"] == 1 and not trades and result["unclosed"] == 0
    assert result["total_pct"] == pytest.approx(-t["cost"] / 5000)


def test_portfolio_accepts_late_orders_but_event_stats_do_not(monkeypatch):
    import portfolio

    dates = np.arange("2025-01-02", "2025-01-08", dtype="datetime64[D]").astype(str)
    bench = {"trade_date": dates, "open": np.full(6, 100.0), "close": np.full(6, 100.0)}
    arr = {
        "day": np.arange(6),
        "symbol": np.array(["600010.SH"] * 6),
        "entry": np.zeros(6),
        "end3": np.arange(6) + 4,
        "fill3": np.zeros(6),
        "stress3": np.zeros(6),
    }
    monkeypatch.setattr(portfolio, "load_year", lambda *args: arr)
    item = {"test": {"hold": 3, "rules": [], "regime": 9}}
    entries, _, events = portfolio.choose_days("pit", "train", item, bench, 0, 5)
    assert list(entries["test"]) == [1, 2, 3, 4, 5]
    assert events["eligible"].to_list() == [True, True, False, False, False]
    assert events.filter(pl.col("status") == "closed").height == 2
    assert not portfolio.month_intervals(events.filter(~pl.col("eligible")), dates).height
    assert "id" in portfolio.month_intervals(pl.DataFrame(), dates).columns
    assert "buy" in portfolio.table([], portfolio.DEAL_COLUMNS).columns


def test_weak_limits_have_no_lookahead_or_forced_sales():
    from sensitivity import restrictions

    dates = np.arange("2025-01-02", "2025-01-09", dtype="datetime64[D]").astype(str)
    bench = {
        "market_regime": [-1, -1, -1, 1, -1, -1, 1],
        "market_above_ma60": [0] * 7,
        "market_ret_20d": [-3, -8, -6, 5, -3, -4, 1],
    }
    limits = restrictions(bench, 0, 6, "pause")
    assert limits[1].max_buys == 2 and limits[2].max_buys == 0 and 4 not in limits
    syms = [f"6000{i:02d}.SH" for i in range(12)]
    prices = Prices(
        syms,
        np.full((7, 12), 10.0),
        np.full((7, 12), 10.0),
        np.ones((7, 12)),
        np.ones((7, 12), bool),
    )
    entries = {day: [(sym, 0) for sym in syms] for day in range(1, 7)}
    _, curve, _ = simulate(prices, dates, entries, 5, entry_limits=limits)
    assert [row["positions"] for row in curve[:6]] == [0, 2, 2, 4, 10, 10]
    assert curve[1]["invested"] <= 0.10 and curve[3]["invested"] <= 0.20
    _, curve, _ = simulate(
        prices, dates, entries, 5, entry_limits=restrictions(bench, 0, 6, "half")
    )
    assert curve[1]["invested"] <= 0.5


def test_quiet_ranking_changes_only_the_order_of_eligible_signals():
    arr = {
        "day": np.array([1, 1, 1, 2, 2]),
        "symbol": np.array(["c", "b", "a", "b", "a"]),
        "vol_ratio_20_60": np.array([1, 0.5, 0.5, 1.0, 1.0]),
        "volatility_20d": np.array([1, 2, 1, 1, 1]),
    }
    np.testing.assert_array_equal(picks(arr, [], 2, quiet_first=True), [2, 1, 4, 3])
    np.testing.assert_array_equal(picks(arr, [], 2), [0, 1, 3, 4])


def test_half_position_slots_are_an_explicit_control():
    from portfolio import EntryLimit

    # 10 笔弱市半仓之后次日出现 6 个普通信号。前者不应挤掉剩余 5 份预算。
    dates = np.arange("2025-01-02", "2025-01-12", dtype="datetime64[D]").astype(str)
    symbols = [f"6000{i:02d}.SH" for i in range(16)]
    prices = Prices(
        symbols,
        np.full((10, 16), 10.0),
        np.full((10, 16), 10.0),
        np.ones((10, 16)),
        np.ones((10, 16), bool),
    )
    entries = {
        1: [(s, 0) for s in symbols[:10]],
        2: [(s, 0) for s in symbols],
        7: [(symbols[-1], 0)],
    }
    limits = {1: EntryLimit(10, 0.05, 0.5)}
    baseline, hard, fixed_deals = simulate(prices, dates, entries, 5, entry_limits=limits)
    assert [r["positions"] for r in hard[:3]] == [0, 10, 10]
    assert hard[1]["invested"] <= 0.5 and hard[2]["invested"] <= 0.5
    assert not [t for t in fixed_deals if t["buy"] == dates[2]]
    weighted, flex, deals = simulate(
        prices, dates, entries, 5, entry_limits=limits, weighted_slots=True
    )
    assert [r["positions"] for r in flex[:3]] == [0, 10, 15]
    assert all(0 <= r["invested"] <= 1 for r in flex)
    assert weighted["peak_slots"] == 10 and weighted["peak_positions"] == 15
    assert weighted["extra_regular_entries"] == 5
    assert [t["symbol"] for t in deals if t["buy"] == dates[2]] == symbols[10:15]
    assert len({t["symbol"] for t in deals}) == len(deals) == 15
    assert baseline["unclosed"] == weighted["unclosed"] == 1
    assert flex[7]["positions"] == 1
    # 未开弱市半仓时，两种上限必须逐笔一致。
    assert (
        simulate(prices, dates, entries, 5)[1:]
        == simulate(prices, dates, entries, 5, weighted_slots=True)[1:]
    )


def test_ths_risk_record_required_before_cross_section(tmp_path, monkeypatch):
    import scan

    monkeypatch.setattr(scan, "ROOT", tmp_path)
    folder = tmp_path / "ths"
    folder.mkdir()
    block = folder / "block_00000.parquet"
    bench = {"trade_date": np.array(["2026-12-29", "2026-12-30"])}
    frame = pl.DataFrame(
        {
            "symbol": ["600001.SH", "600002.SH", "600003.SH", "600004.SH"],
            "day": [0] * 4,
            "entry": [0] * 4,
            "age": [61] * 4,
            "raw_close": [10.0] * 4,
            "ret_20d": [2.0, 10.0, 50.0, 100.0],
            "amount_ma20_yi": [1.0] * 4,
            "volume_ratio": [1.0] * 4,
            "has_risk_record": [True, True, False, True],
            "st": [False, False, False, True],
            **{f"{key}{h}": [0] * 4 for h in scan.HORIZONS for key in ("fill", "stress", "end")},
        }
    )
    frame.write_parquet(block)
    arr = scan.load_year("ths", 2026, bench, 1, {"is_main_board"})
    assert list(arr["symbol"]) == ["600002.SH", "600001.SH"]
    assert list(arr["rps20"]) == [100.0, 50.0]
    frame.drop("has_risk_record").write_parquet(block)
    with pytest.raises(ValueError, match="风险记录"):
        scan.load_year("ths", 2026, bench, 1, {"is_main_board"})


def test_reduced_budget_carries_over_and_releases_only_after_sell():
    from portfolio import EntryLimit

    dates = np.arange("2025-01-02", "2025-01-12", dtype="datetime64[D]").astype(str)
    symbols = [f"6000{i:02d}.SH" for i in range(16)]
    prices = Prices(
        symbols,
        np.full((10, 16), 10.0),
        np.full((10, 16), 10.0),
        np.ones((10, 16)),
        np.ones((10, 16), bool),
    )
    limits = {1: EntryLimit(10, 0.05, 0.5), 3: EntryLimit(2, 0.05, 0.5)}
    entries = {
        1: [(s, 0) for s in symbols[:10]],
        2: [(s, 0) for s in symbols[10:15]],
        3: [(symbols[-1], 0)],
        4: [(symbols[-1], 0)],
        5: [(symbols[-1], 0)],
    }
    stats, curve, trades = simulate(
        prices, dates, entries, 3, entry_limits=limits, weighted_slots=True
    )
    # 2 日普通信号用尽剩余预算。3 日转弱不强卖，4 日开盘不能偷用当天收盘才释放的仓位。
    assert [r["positions"] for r in curve[1:6]] == [10, 15, 15, 5, 1]
    assert [t["buy"] for t in trades if t["symbol"] == symbols[-1]] == [dates[5]]
    assert stats["peak_slots"] == 10 and stats["peak_positions"] == 15
    assert stats["extra_regular_entries"] == 5
    assert (sum(t["pnl"] for t in trades) + stats["open_pnl"]) / 5000 == pytest.approx(
        stats["total_pct"]
    )
