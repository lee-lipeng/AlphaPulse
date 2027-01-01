"""选股全链路的数值、时间和交易约束回归，所有样本在本地生成。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import polars as pl
import pytest
from execution_fixtures import synthetic_execution

from app.ai.agents_llm import MultiAgentResearchServiceLlmMixin
from app.core.config_center import TradingCostConfig
from app.core.symbol import get_limit_pct
from app.domains.fields import STRATEGIES
from app.engines.backtest import PortfolioBacktestEngine
from app.engines.screener import DSL_FIELD_CATALOG, ScreenerEngine
from app.engines.screener_factors import (
    DAILY_FIELDS,
    MARKET_FIELDS,
    daily_factors,
    factor_row,
    market_factors,
)
from app.operations import project
from app.schemas.research import ListScreenerStrategiesResponse
from app.storage.lake import MarketDataLake

SYM = "600000.SH"


def dsl(field, value=1, op="=="):
    return {"logic": "AND", "rules": [{"field": field, "op": op, "value": value}]}


def tape(c, *, volume=None):
    n = len(c)
    v = np.arange(n, dtype=float) + 1000 if volume is None else volume
    dates = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(n)]
    return pl.DataFrame(
        dict(
            trade_date=dates,
            open=c,
            close=c,
            high=c + 0.1,
            low=c - 0.1,
            volume=v,
            amount=1e8 + v,
            turnover_rate=1 + v / 1000,
        )
    )


def panel(df, fields=None, **extra):
    cols = ("open", "close", "high", "low", "volume", "amount", "turnover_rate")
    return daily_factors(
        SYM,
        *(df[k].to_numpy() for k in cols),
        dates=df["trade_date"].to_list(),
        fields=fields,
        **extra,
    )


def test_all_catalog_fields_available_and_projected():
    keys = {item["field"] for item in DSL_FIELD_CATALOG}
    assert len(keys) == len(DSL_FIELD_CATALOG)
    assert DAILY_FIELDS | MARKET_FIELDS <= keys
    assert len(DAILY_FIELDS) >= 110
    response = project(
        {"field_catalog": DSL_FIELD_CATALOG},
        ListScreenerStrategiesResponse.model_json_schema(),
        columns=STRATEGIES,
    )
    assert response["field_catalog"] == DSL_FIELD_CATALOG
    assert all(item["group"] and isinstance(item["binary"], bool) for item in DSL_FIELD_CATALOG)
    assert all(
        item["binary"]
        for item in DSL_FIELD_CATALOG
        if item["field"] in {"boll_v2_screen", "limit_up_first"}
    )
    for key in keys:
        ScreenerEngine._validate_dsl(dsl(key))


def test_independent_video_formulas():
    # 逐根递推 EMA，逐窗用样本标准差，独立核对视频 00:04 和 00:18 两个公式。
    rng = np.random.default_rng(4)
    c = 50 * np.exp(np.cumsum(rng.normal(0.001, 0.024, 1100)))
    v = rng.integers(10000, 900000, len(c))
    names = {"boll_v2_position", "boll_v2_width", "boll_v2_buy", "boll_v2_sell", "boll_v2_screen"}
    actual = panel(tape(c, volume=v), names)
    assert names == actual.keys()
    fast = slow = c[0]
    dea = 0.0
    obv = [0.0]
    pos = threshold = hist = 0.0
    for i, price in enumerate(c):
        fast += (price - fast) * 2 / 13
        slow += (price - slow) * 2 / 27
        dif = fast - slow
        dea += (dif - dea) * 2 / 10
        previous_hist, hist = hist, 2 * (dif - dea)
        if i:
            obv.append(obv[-1] + np.sign(price - c[i - 1]) * v[i])
        if i < 19:
            continue
        win = c[i - 19 : i + 1]
        mid = win.mean()
        w = 4 * win.std(ddof=1)
        prev, pos = pos, (price - mid) / w + 0.5
        old_width, threshold = threshold, 0.6 * w / mid
        assert actual["boll_v2_position"][i] == pytest.approx(pos)
        assert actual["boll_v2_width"][i] == pytest.approx(threshold)
        if i < 60:
            continue
        sd = c[i - 1] < c[i - 2] < c[i - 3]
        ma60 = c[i - 59 : i + 1].mean()
        screen = (
            prev <= old_width
            and pos > threshold
            and hist >= previous_hist
            and not sd
            and price > ma60
            and ma60 > c[i - 60 : i].mean()
        )
        confirm = hist > previous_hist and dif > dea
        buy = confirm and (prev <= 0 < pos or (prev <= 0.5 < pos and obv[-1] > np.mean(obv[-30:])))
        sell = (pos < 1 <= prev) or (pos < 0.5 <= prev)
        assert actual["boll_v2_screen"][i] == int(screen)
        assert actual["boll_v2_buy"][i] == int(buy)
        assert actual["boll_v2_sell"][i] == int(sell)
    assert all(
        np.nansum(actual[key]) > 0 for key in ("boll_v2_screen", "boll_v2_buy", "boll_v2_sell")
    )
    assert np.isnan(actual["boll_v2_screen"][:60]).all()


def test_warmup_zero_width_and_missing_windows():
    c = np.full(140, 10.0)
    df = tape(c)
    p = panel(df)
    assert p.keys() == DAILY_FIELDS
    assert factor_row(p, -1)["boll_v2_buy"] is None
    assert factor_row(p, -1)["boll_pct_b"] is None
    assert factor_row(p, 119)["ret_120d"] is None
    assert factor_row(p, 120)["ret_120d"] == 0
    assert not ScreenerEngine.evaluate_dsl(factor_row(p, -1), dsl("boll_v2_buy", 0))[0]
    assert p["boll_width_pct"][-1] == 0
    values = np.full(140, 1000.0)
    values[80] = 0
    raw = daily_factors(
        SYM,
        c,
        c,
        c,
        c,
        values,
        values,
        [],
        fields={"turnover_ma5", "amount_ma20_yi", "obv_above_ma30", "mfi14", "cmf20"},
    )
    assert np.isnan(raw["turnover_ma5"]).all()
    for key, window in (
        ("amount_ma20_yi", 20),
        ("obv_above_ma30", 30),
        ("mfi14", 14),
        ("cmf20", 20),
    ):
        assert np.isnan(raw[key][80 : 80 + window]).all()
        assert np.isfinite(raw[key][80 + window])


def test_turnover_fills_only_missing_values_on_exact_date():
    df = tape(np.full(30, 10.0)).with_columns(pl.lit(None).alias("turnover_rate"))
    dates = df["trade_date"].to_list()
    history = [(d, {"turnover_rate": 4}) for d in dates[-6:] if d != dates[-3]]
    fields = {"turnover_rate", "turnover_ma5", "turnover_ma20"}
    p = panel(df, fields, valuation_history=history)
    assert factor_row(p, -3)["turnover_rate"] is None
    assert p["turnover_rate"][-1] == 4
    assert np.isnan(p["turnover_ma5"][-1])
    history.append((dates[-3], {"turnover_rate": 2}))
    df = df.with_columns(
        pl.when(pl.col("trade_date") == dates[-1]).then(1.0).otherwise(None).alias("turnover_rate")
    )
    row = factor_row(panel(df, fields, valuation_history=sorted(history)), -1)
    assert row == {"turnover_rate": 1.0, "turnover_ma5": 3.0, "turnover_ma20": None}


def test_local_valuation_requires_an_exact_trading_date():
    df = tape(np.full(90, 10.0))
    days = df["trade_date"].to_list()
    rows = [(days[-3], {"pe_ttm": 10}), (days[-1], {"pe_ttm": 21, "pb": 1.25, "total_mv_yi": 200})]
    engine = object.__new__(ScreenerEngine)
    engine._lake = SimpleNamespace(get_valuations_history_batch=lambda syms: {SYM: rows})

    def run(frame):
        return engine._scan_factor_rows([(SYM, "样本", "")], [frame], {}, True, {"pe_ttm", "pb"})[
            0
        ][-1]

    assert run(df.head(89))["pe_ttm"] is None
    assert run(df)["pe_ttm"] == 21 and run(df)["pb"] == 1.25


def test_lake_initializes_with_existing_daily_turnover(tmp_path):
    import duckdb

    path = tmp_path / "existing.duckdb"
    with duckdb.connect(str(path)) as conn:
        conn.execute("""CREATE TABLE daily_bars(
            symbol VARCHAR,trade_date DATE, open DOUBLE,high DOUBLE,low DOUBLE,close DOUBLE,
            volume DOUBLE,amount DOUBLE,pct_chg DOUBLE,turnover_rate DOUBLE,adj_factor DOUBLE,
            PRIMARY KEY(symbol,trade_date))""")
        conn.execute(
            "INSERT INTO daily_bars VALUES ('600000.SH','2024-03-01',10,10,10,10,100,1000,0,2.17,1)"
        )
    lake = MarketDataLake(path, tmp_path / "parquet")
    for _ in range(2):
        try:
            lake.initialize()
            assert lake.conn.execute(
                "select turnover_rate,turnover_settled from daily_bars"
            ).fetchall() == [(2.17, False)]
            assert lake.conn.execute("select count(*) from equity_daily_bars").fetchone() == (1,)
            assert "turnover_settled" not in lake.conn.table("equity_daily_bars").columns
        finally:
            lake.close()


def test_common_tdx_indicators_and_no_future_bars():
    c = np.linspace(10, 21, 180) + np.sin(np.arange(180) / 3)
    df = tape(c)
    short = panel(df.head(145))
    full = panel(df)
    for key, series in full.items():
        np.testing.assert_allclose(series[:145], short[key], equal_nan=True, err_msg=key)
    assert full["psy12"][-1] == pytest.approx(np.sum(np.diff(c[-13:]) > 0) * 100 / 12)
    assert full["dma"][-1] == pytest.approx(c[-10:].mean() - c[-50:].mean())
    assert full["ar26"][-1] == pytest.approx(100.0)
    delta = np.diff(c[-27:])
    assert full["br26"][-1] == pytest.approx(
        np.maximum(0, delta + 0.1).sum() / np.maximum(0, 0.1 - delta).sum() * 100
    )
    vol = df["volume"].to_numpy()[-26:]
    assert full["vr26"][-1] == pytest.approx(vol[delta > 0].sum() / vol[delta <= 0].sum() * 100)
    assert full["boll_upper"][-1] == pytest.approx(c[-20:].mean() + 2 * c[-20:].std(ddof=0))
    assert full["bbi"][-1] == pytest.approx(np.mean([c[-k:].mean() for k in (3, 6, 12, 24)]))
    assert full["bar_count"][-1] == len(df)


def test_live_shortcuts_match_every_full_factor_and_long_streak():
    c = 10 + np.sin(np.arange(160) / 6)
    c[-14] = 10.00
    for i in range(len(c) - 13, len(c)):
        c[i] = round(float(c[i - 1]) * 1.1 + 1e-8, 2)
    df = tape(c).with_columns(pl.col("close").alias("high"))
    panel_all = factor_row(panel(df), -1)
    assert panel_all["limit_up_streak"] == 13
    assert panel_all["after_streak"] == 12
    for key in DAILY_FIELDS:
        out = panel(df, {key}, latest_only=True)
        assert set(out) == {key}
        assert factor_row(out, -1)[key] == panel_all[key], key
    for count in (60, 148, 153, 160):
        sample = df.head(count)
        fast = panel(sample, latest_only=True)
        assert factor_row(fast, -1) == factor_row(panel(sample), -1)


def test_boards_use_original_tick_st_and_date():
    assert get_limit_pct("300001.SZ", trade_date=date(2020, 8, 21)) == 0.1
    assert get_limit_pct("300001.SZ", trade_date=date(2020, 8, 24)) == 0.2
    assert get_limit_pct(SYM, "*ST测试", trade_date=date(2026, 7, 3)) == 0.05
    assert get_limit_pct(SYM, "*ST测试", trade_date=date(2026, 7, 6)) == 0.1
    raw = np.array([10.05] * 27 + [11.06, 12.17, 12.0, 12.60])
    scale = np.full(len(raw), 0.5)
    c = scale * raw
    h = c.copy()
    h[29] = 13.39 * 0.5
    days = tape(c)["trade_date"].to_list()
    p = daily_factors(
        SYM,
        c,
        c,
        h,
        c,
        np.ones(len(c)),
        [],
        [],
        dates=days,
        scales=scale,
        valuation_history=[(days[-1], {"is_st": True})],
        fields={
            "limit_up_first",
            "limit_up_one_price",
            "after_streak",
            "limit_up_streak",
            "limit_up_opened",
            "limit_up_count_20",
        },
    )
    np.testing.assert_array_equal(p["limit_up_streak"][-4:], [1, 2, 0, 1])
    np.testing.assert_array_equal(p["limit_up_first"][-4:], [1, 0, 0, 1])
    assert p["after_streak"][-2] == 2
    assert p["limit_up_opened"][-2] == 1
    assert p["limit_up_one_price"][-3] == 1
    assert p["limit_up_count_20"][-1] == 3
    assert np.isnan(p["limit_up_streak"][:5]).all()


@pytest.mark.parametrize(
    ("text", "key", "op", "v"),
    [
        ("布林顶底2.0 B点", "boll_v2_buy", "==", 1),
        ("布林顶底 S 点", "boll_v2_sell", "==", 1),
        ("筛选公式2.0", "boll_v2_screen", "==", 1),
        ("MACD金叉", "macd_cross_up", "==", 1),
        ("KDJ 金叉", "kdj_cross_up", "==", 1),
        ("二连板", "limit_up_streak", "==", 2),
        ("3连板及以上", "limit_up_streak", ">=", 3),
        ("昨日二连板", "after_streak", "==", 2),
        ("昨日首板", "after_streak", "==", 1),
        ("昨日连板", "after_streak", ">=", 2),
        ("排除一字板", "limit_up_one_price", "==", 0),
        ("TRIX 金叉", "trix_cross_up", "==", 1),
        ("收盘上穿 SAR", "sar_cross_up", "==", 1),
        ("DMA 上穿 AMA", "dma_cross_up", "==", 1),
        ("大盘震荡", "market_regime", "==", 0),
        ("20日平均换手率低于2", "turnover_ma20", "<", 2),
    ],
)
def test_natural_language_selects_distinct_signals(text, key, op, v):
    parsed = MultiAgentResearchServiceLlmMixin._rule_parse_nl_to_dsl(text)
    assert parsed["dsl"] == dsl(key, v, op)
    ScreenerEngine._validate_dsl(parsed["dsl"])


def test_live_snapshot_multifactor_and_exact_market_date():
    engine = object.__new__(ScreenerEngine)
    df = tape(np.linspace(10.0, 20.0, 150))
    flat = tape(np.full(150, 10.0))
    bench = tape(np.linspace(3000.0, 4500.0, 150))
    day = df["trade_date"][-1]
    info = market_factors(bench)
    assert info[day]["market_regime"] == 1
    assert info[bench["trade_date"][19]]["market_regime"] is None
    assert market_factors(flat)[day]["market_regime"] == 0
    assert market_factors(tape(np.linspace(4500.0, 3000.0, 150)))[day]["market_regime"] == -1
    fields = {"market_regime", "dma", "boll_v2_sell", "is_main_board", "bar_count"}
    rows = engine._scan_factor_rows(
        [(SYM, "样本", "甲"), ("000001.SZ", "平盘", "乙")], [df, flat], {}, True, fields, bench
    )
    snap = rows[0][-1]
    assert snap["market_regime"] == 1 and snap["is_main_board"] == 1
    assert snap["dma"] == pytest.approx(panel(df, fields)["dma"][-1])
    assert snap["bar_count"] == 150
    assert snap["boll_v2_sell"] == 0
    assert "trix12" not in snap
    result = engine.score_snapshots_multifactor(
        [r[-1] for r in rows], [{"field": "dma", "weight": 50}]
    )
    assert result[0]["symbol"] == SYM
    assert result[0]["factor_contributions"][0]["std_score"] == 100.0
    other = engine._extract_factor_snapshot(
        SYM, "样本", "甲", df, None, fields=fields, market=market_factors(bench.head(149))
    )
    assert not engine.evaluate_dsl(other, dsl("market_regime", 0))[0]
    assert not engine.evaluate_dsl(other, dsl("market_regime", 1))[0]


def test_stale_quote_and_dividend_reference_for_live_limits():
    engine = object.__new__(ScreenerEngine)
    bars = tape(np.full(60, 10.0))
    quote = SimpleNamespace(
        name="样本",
        exchange_timestamp=datetime(2024, 3, 1, 15),
        price=8.8,
        prev_close=8,
        pct_chg=10,
        amount=1e8,
        volume=1000,
        turnover_rate=None,
        pe_ttm=None,
        pb=None,
        total_mv=None,
    )
    fields = {"limit_up", "ret_3d", "limit_up_streak", "bar_count"}
    row = engine._extract_factor_snapshot(SYM, "样本", "", bars, quote, fields=fields)
    assert row["bar_count"] == 61 and row["ret_3d"] == pytest.approx(10)
    assert row["limit_up"] == row["limit_up_streak"] == 1
    quote.exchange_timestamp = datetime(2024, 2, 28, 15)
    quote.price = 1.0
    quote.name = "ST过期"
    rows = engine._scan_factor_rows([(SYM, "样本", "")], [bars], {SYM: quote}, True, fields)
    assert rows[0][-1]["price"] == 10 and rows[0][-1]["bar_count"] == 60
    fresh = engine._extract_factor_snapshot(SYM, "样本", "", bars, quote, fields=fields)
    assert fresh["price"] == 10 and fresh["name"] == "样本"
    assert ScreenerEngine.evaluate_dsl({"rps20": None, "bar_count": 60}, dsl("bar_count", 60))[0]


def test_validation_uses_only_historical_st_status():
    engine = object.__new__(ScreenerEngine)
    stock = tape(np.full(100, 10.0))
    args = ([(SYM, "现简称", "", stock)], dsl("bar_count", 61), None, stock)
    history = {SYM: [(stock["trade_date"][60], {"is_st": True})]}
    assert (
        engine._run_realistic_t1_validation(*args, valuation_history=history)["total_signals"] == 0
    )
    assert (
        engine._run_realistic_t1_validation(*args, valuation_history=history, exclude_st=False)[
            "total_signals"
        ]
        == 1
    )


def test_validation_skips_suspension_and_respects_market_clock():
    engine = object.__new__(ScreenerEngine)
    engine._runtime_config = SimpleNamespace(
        current=SimpleNamespace(
            trading_cost=TradingCostConfig(
                commission_rate=0.0002, default_slippage_bps=8, stamp_tax_rate=0.0005
            )
        )
    )
    bench = tape(np.linspace(3000.0, 3200.0, 100))
    c = np.full(100, 10.0)
    c[63] = 10.5
    stock = tape(c)
    select = dsl("bar_count", 61)

    def check(missing):
        frame = stock.filter(pl.col("trade_date") != stock["trade_date"][missing])
        return engine._run_realistic_t1_validation([(SYM, "测试", "", frame)], select, None, bench)

    skipped = check(61)
    assert skipped["total_signals"] == 0
    assert "1 次缺少次日行情" in skipped["note"]
    result = check(62)
    assert result["total_signals"] == 1
    assert result["horizons"][0]["avg_return"] == 4.75
    assert result["horizons"][1]["avg_return"] == -0.25
    assert "8 基点" in result["note"]
    assert next(x for x in result["regime_slices"] if x["samples"])["regime"] == "震荡分化期"


@pytest.mark.asyncio
async def test_portfolio_candidates_match_daily_snapshot():
    screener = object.__new__(ScreenerEngine)
    portfolio = object.__new__(PortfolioBacktestEngine)
    portfolio._screener = screener
    bars = tape(10 + np.sin(np.arange(180) / 3.0) + 0.02 * np.arange(180))
    bench = tape(np.full(len(bars), 3500.0))
    portfolio._lake = SimpleNamespace(
        list_mature_symbols=lambda *a, **kw: [SYM],
        get_daily_bars_batch=lambda *a, **kw: {SYM: bars},
        get_daily_bars=lambda *a, **kw: bench,
        get_valuations_history_batch=lambda *a: {},
        get_capital_flows_history_batch=lambda *a: {},
    )
    portfolio._load_backtest_regimes = lambda *a: ({}, {}, {}, {})
    rule = dsl("boll_v2_sell")
    rule["rules"].extend(dsl("market_regime", 0)["rules"])
    ctx = await portfolio._prepare_context(custom_dsl=rule, days=90)
    assert ctx["ok"]
    candidates = {day for day, picks in ctx["daily_candidates"].items() if picks}
    assert candidates
    ref = panel(bars, {"boll_v2_sell"})["boll_v2_sell"]
    expected = {d for i, d in enumerate(bars["trade_date"]) if ref[i] == 1 and d in ctx["timeline"]}
    assert candidates == expected
    t1 = screener._run_realistic_t1_validation([(SYM, "", "", bars)], rule, None, bench)
    assert t1["total_signals"] > 0
    assert next(x for x in t1["regime_slices"] if x["samples"])["regime"] == "震荡分化期"


def test_video_exit_cannot_trade_at_the_confirming_close():
    # 第 22 根从中轨上方下穿。入场日收盘确认，次日开盘跌停，第三天才开板。
    dates = tape(np.full(24, 10.0))["trade_date"].to_list()
    prices = [10.0] * 19 + [10.2, 10.3, 9.9, 8.91, 9.2]
    opens = prices.copy()
    opens[21] = 10.1
    opens[23] = 9.15
    sd = {
        "closes": prices,
        "opens": opens,
        "highs": [max(a, b) for a, b in zip(prices, opens, strict=True)],
        "lows": [min(a, b) for a, b in zip(prices, opens, strict=True)],
        "date_idx": dict(zip(dates, range(len(dates)), strict=True)),
    }
    sd["execution"] = synthetic_execution(dates, opens, sd["highs"], sd["lows"], prices)
    data = {
        "ok": True,
        "strategy_id": "fixture",
        "strategy_name": "fixture",
        "strategy_source": "fixture",
        "timeline": dates,
        "stock_series": {SYM: sd},
        "bench_close_map": dict.fromkeys(dates, 100.0),
        "bench_regime_map": {},
        "bench_gate_allow": dict.fromkeys(dates, True),
        "val_hist_map": {},
        "val_dates_map": {},
        "flow_hist_map": {},
        "daily_candidates": {dates[20]: [(SYM, 80.0)]},
    }
    eng = PortfolioBacktestEngine(None, None)
    result = eng._simulate_slice(
        data,
        dates,
        max_positions=1,
        max_hold_days=10,
        slippage_bps=0,
        exit_indicator_rule="boll_v2_sell",
    )
    assert len(result["trades"]) == 1
    closed = result["trades"][0]
    assert closed["exit_date"] == dates[23]
    assert closed["exit_price"] == 9.15
    assert "S 点" in closed["exit_reason"]
    # 到期日开盘仍无法卖出，预先安排的收盘退出可以成交。
    sd["closes"][22] = sd["highs"][22] = 9.45
    sd["execution"] = synthetic_execution(dates, opens, sd["highs"], sd["lows"], prices)
    scheduled = eng._simulate_slice(
        data,
        dates,
        max_positions=1,
        max_hold_days=2,
        slippage_bps=0,
        exit_indicator_rule="boll_v2_sell",
    )["trades"][0]
    assert scheduled["exit_date"] == dates[22]
    assert scheduled["exit_price"] == 9.45
    assert "周期轮换" in scheduled["exit_reason"]
    # 科创板即使买得起 100 股也不能低于 200 股的最低申报量。
    data["stock_series"] = {"688001.SH": sd}
    data["daily_candidates"] = {dates[20]: [("688001.SH", 80.0)]}
    insufficient = eng._simulate_slice(
        data,
        dates,
        max_positions=6,
        max_hold_days=2,
        initial_capital=10000,
        exit_indicator_rule="boll_v2_sell",
    )
    assert not insufficient["trades"] and insufficient["summary"]["open_positions"] == 0
