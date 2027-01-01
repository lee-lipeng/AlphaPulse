"""选股、T+1 验证与组合撮合的同源反例。无需网络和生产行情库。"""

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import polars as pl
import pytest

from app.core.config_center import TradingCostConfig
from app.engines.backtest import PortfolioBacktestEngine
from app.engines.screener import ScreenerEngine
from app.engines.screener_common import DSL_FIELD_CATALOG
from app.engines.screener_factors import flow_factors
from app.providers.base import QuoteSnapshot

SYMBOL = "600010.SH"
DAYS = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(100)]


def bars(price=100.0, *, split_at=None):
    """同一行情可选在指定日发生每股变为两股的除权，输入为数据湖返回的前复权价格。"""
    adj = [2.0 if split_at is not None and i >= split_at else 1.0 for i in range(len(DAYS))]
    quotes = [price / adj[-1]] * len(DAYS)
    return pl.DataFrame(
        {
            "trade_date": DAYS,
            "adj_factor": adj,
            "volume": [1e6] * len(DAYS),
            "amount": [1e8] * len(DAYS),
            **{name: quotes for name in ("open", "high", "low", "close")},
        }
    )


def signal(day, *criteria):
    return {
        "logic": "AND",
        "rules": [
            {"field": field, "op": op, "value": value}
            for field, op, value in (("bar_count", "==", day + 1), *criteria)
        ],
    }


def make_engines(frame, *, bench=None, valuations=None, flows=None):
    # 本组价格是可逆构造的合成数据。为撮合单独提供原价、前收和明确的停牌标记。
    scale = pl.col("adj_factor") / pl.col("adj_factor").last()
    execution = frame.with_columns(
        *((pl.col(k) / scale).round(2).alias("raw_" + k) for k in ("open", "high", "low", "close")),
        (pl.col("volume") == 0).alias("raw_suspended"),
    ).with_columns(pl.col("raw_close").shift(1).fill_null(pl.col("raw_open")).alias("raw_reference"))
    lake = SimpleNamespace(
        list_mature_symbols=lambda *a, **kw: [SYMBOL],
        get_daily_bars_batch=lambda *a, **kw: {SYMBOL: execution if kw.get("include_execution") else frame},
        get_daily_bars=lambda *a, **kw: bars(4000.0) if bench is None else bench,
        get_valuations_history_batch=lambda *a, **kw: valuations or {},
        get_capital_flows_history_batch=lambda *a, **kw: flows or {},
    )
    screen = ScreenerEngine.__new__(ScreenerEngine)
    screen._lake = lake
    account = PortfolioBacktestEngine(lake, screen)
    account._load_backtest_regimes = lambda *a: ({}, {}, {}, {})
    return screen, account


def validate(screen, frame, dsl):
    return screen._run_realistic_t1_validation(
        [(SYMBOL, "测试", "", frame)], dsl, None, screen._lake.get_daily_bars()
    )


async def simulate(account, dsl, *, hold=2):
    ctx = await account._prepare_context(custom_dsl=dsl, days=70)
    assert ctx["ok"]
    return account._simulate_slice(
        ctx,
        ctx["timeline"],
        max_positions=1,
        max_hold_days=hold,
        initial_capital=50000,
        slippage_bps=0,
        use_market_gate=False,
    )


async def test_future_split_does_not_reprice_past_signals_or_lots():
    # 5 万元单仓预留 2% 余额，100 元/股可买 400 股。后续除权不能把它变成 900 股。
    reference = None
    for split_at in (None, 80, 66):
        frame = bars(split_at=split_at)
        screen, account = make_engines(frame)
        result = await simulate(account, signal(64))
        if split_at == 66:
            # 持仓期间发生除权且缺少权益账本，不能以复权收益代替可成交收益。
            assert result["status"] == "insufficient_data" and "权益" in result["message"]
            assert result["summary"] is None and not result["trades"]
            continue
        assert result["trades"][0]["shares"] == 400
        assert result["trades"][0]["entry_price"] == 100.025
        assert result["trades"][0]["pnl_yuan"] == -40
        if reference is not None:
            assert result["trades"] == reference["trades"]
            assert result["equity_curve"] == reference["equity_curve"]
        reference = result
        rule = signal(64, ("boll_mid", ">=", 80), ("bbi", ">=", 80))
        assert validate(screen, frame, rule)["total_signals"] == 1
        assert (await simulate(account, rule))["summary"]["total_trades"] == 1


@pytest.mark.parametrize("day,expected", [(87, 1), (88, 1), (89, 0)])
def test_last_complete_t1_horizon(day, expected):
    # 信号日 88，89 开盘，最晚 H10 在索引 99 收盘，已具备完整验证期。
    frame = bars()
    screen, _ = make_engines(frame)
    result = validate(screen, frame, signal(day))
    assert result["total_signals"] == expected
    assert result["horizons"][-1]["samples"] == expected


async def test_suspended_sessions_count_for_holding_and_cancel_next_open():
    frame = bars().filter(pl.col("trade_date") != DAYS[66])
    screen, account = make_engines(frame)
    assert validate(screen, frame, signal(65))["total_signals"] == 0
    missing = await account.run_backtest(custom_dsl=signal(65), days=70, use_market_gate=False)
    assert missing["status"] == "insufficient_data" and DAYS[66] in missing["message"]
    # 有明确停牌状态时才允许取消次日买单、延续已有持仓。
    _, account = make_engines(adjust_day(bars(), 66, volume=0.0, amount=0.0))
    cancelled = await simulate(account, signal(65))
    assert cancelled["status"] == "ok" and not cancelled["trades"]
    trade = (await simulate(account, signal(64), hold=3))["trades"][0]
    assert trade["entry_date"] == DAYS[65] and trade["exit_date"] == DAYS[67]
    assert trade["hold_days"] == 3


@pytest.mark.parametrize("field", ["main_net_ratio", "main_net_5d_wan", "rs_excess_20d"])
async def test_missing_external_factor_never_passes_zero(field):
    frame = bars()
    screen, account = make_engines(frame, bench=pl.DataFrame())
    rule = signal(64, (field, "==", 0))
    assert not validate(screen, frame, rule)["total_signals"]
    assert not (await simulate(account, rule))["trades"]


def adjust_day(frame, day, **prices):
    return frame.with_columns(
        pl.when(pl.col("trade_date") == DAYS[day]).then(value).otherwise(pl.col(name)).alias(name)
        for name, value in prices.items()
    )


@pytest.mark.parametrize("rounded", [False, True])
async def test_price_limit_tick_before_split(rounded):
    scale = 1 / 1.01

    def price(x):
        return round(x * scale, 4) if rounded else x * scale

    frame = bars(price(10.0)).with_columns(pl.Series("adj_factor", [scale] * 80 + [1.0] * 20))
    frame = adjust_day(frame, 65, **dict.fromkeys(["open", "high", "low", "close"], price(11)))
    screen, account = make_engines(frame)
    assert validate(screen, frame, signal(64))["skipped_unbuyable_limit_up"] == 1
    assert (await simulate(account, signal(64)))["summary"]["skipped_open_limit"] == 1
    scale = 1 / 1.04
    frame = bars(price(10.0)).with_columns(pl.Series("adj_factor", [scale] * 80 + [1.0] * 20))
    frame = adjust_day(frame, 66, **dict.fromkeys(["open", "high", "low", "close"], price(9)))
    frame = adjust_day(frame, 67, **dict.fromkeys(["open", "high", "low", "close"], price(9.5)))
    screen, account = make_engines(frame)
    assert validate(screen, frame, signal(64))["horizons"][0]["gross_return"] == pytest.approx(
        -5, abs=0.01
    )
    assert (await simulate(account, signal(64)))["trades"][0]["exit_date"] == DAYS[67]


@pytest.mark.parametrize("split_at", [None, 80])
def test_t1_slippage_cannot_cross_either_price_limit(split_at):
    frame = bars(split_at=split_at)
    scale = 0.5 if split_at else 1
    for day, price in ((65, 109.99), (66, 99.00)):
        frame = adjust_day(
            frame, day, **dict.fromkeys(("open", "high", "low", "close"), price * scale)
        )
    screen, _ = make_engines(frame)
    screen._runtime_config = SimpleNamespace(
        current=SimpleNamespace(trading_cost=TradingCostConfig())
    )
    stats = validate(screen, frame, signal(64))["horizons"][0]
    # 买入最高 110，卖出最低 98.99，两次均只有一分钱可滑移。
    gross = (99 / 109.99 - 1) * 100
    assert stats["samples"] == 1
    assert stats["avg_return"] == round(gross - 0.1 - 1 / 109.99 - 1 / 99, 2)


async def test_limit_down_preserves_stop_and_handles_next_locked_open():
    frame = adjust_day(bars(), 66, **dict.fromkeys(["open", "high", "low", "close"], 90.0))
    frame = adjust_day(frame, 67, open=98.0, high=99.0, low=97.0, close=99.0)
    _, account = make_engines(frame)
    out = await simulate(account, signal(64), hold=8)
    assert out["trades"][0]["exit_date"] == DAYS[67]
    assert out["trades"][0]["exit_price"] == 98
    assert "止损" in out["trades"][0]["exit_reason"]
    # 次日开盘仍在跌停价，收盘开板。昨日已发出退出指令，收盘补卖。
    frame = adjust_day(frame, 67, open=81.0, low=81.0, high=95.0, close=93.0)
    _, account = make_engines(frame)
    trade = (await simulate(account, signal(64), hold=8))["trades"][0]
    assert (trade["exit_date"], trade["exit_price"]) == (DAYS[67], 93.0)


@pytest.mark.parametrize("rule", ["close_below_ma20", "close_below_ma10", "rsi_overbought_80"])
async def test_all_indicator_exits_respect_entry_close_and_expiry(rule):
    for idx in (65, 66):
        p = 102.0 if rule == "rsi_overbought_80" else 98.0
        frame = adjust_day(bars(), idx, close=p, low=min(100.0, p), high=max(100.0, p))
        _, account = make_engines(frame)
        ctx = await account._prepare_context(custom_dsl=signal(64), days=70)
        result = account._simulate_slice(
            ctx,
            ctx["timeline"],
            max_hold_days=2 if idx == 66 else 10,
            slippage_bps=0,
            exit_indicator_rule=rule,
            use_market_gate=False,
        )
        trade = result["trades"][0]
        assert trade["exit_date"] == DAYS[66]
        assert trade["exit_price"] == (p if idx == 66 else 100.0)


async def test_runtime_fees_apply_to_portfolio():
    screen, account = make_engines(bars())
    screen._runtime_config = SimpleNamespace(
        current=SimpleNamespace(
            trading_cost=TradingCostConfig(
                min_commission_yuan=0, commission_rate=0, stamp_tax_rate=0
            )
        )
    )
    trade = (await simulate(account, signal(64)))["trades"][0]
    assert trade["pnl_yuan"] == 0


def test_limit_prices_round_previous_reference_before_applying_percent():
    scale = 0.50004
    up, down = ScreenerEngine.historical_limit_prices(5.0254, SYMBOL, "", DAYS[64], scale)
    assert up / scale == pytest.approx(11.06)
    assert down / scale == pytest.approx(9.05)


@pytest.mark.parametrize("today_name,today_price", [("*ST今日", 5.0), ("样本", 1.1)])
async def test_current_filters_do_not_exclude_a_valid_past_signal(today_name, today_price):
    frame = adjust_day(bars(5.0), 99, close=today_price)
    screen, _ = make_engines(frame)
    screen._resolve_universe = AsyncMock(return_value=[(SYMBOL, today_name, "")])
    screen._router = SimpleNamespace(fetch_spot_quotes=AsyncMock(return_value=([], "local")))
    screen._load_bars = AsyncMock(return_value=frame)
    screen._load_benchmark_bars = AsyncMock(return_value=bars(4000.0))
    result = await screen._run_screen_impl(
        None,
        {"rules": [{"field": "bar_count", "op": ">=", "value": 65}]},
        True,
        "watchlist",
        True,
        False,
    )
    assert not result["scanned_count"]
    assert result["validation"]["total_signals"] > 0
    assert screen._resolve_universe.call_args.kwargs["exclude_st"] is False


@pytest.mark.parametrize("px,expected", [(1.49, 0), (1.5, 1)])
async def test_apply_minimum_price_at_signal_date_before_later_split(px, expected):
    frame = bars(px, split_at=85)
    screen, account = make_engines(frame)
    assert validate(screen, frame, signal(64))["total_signals"] == expected
    assert (await simulate(account, signal(64)))["summary"]["total_trades"] == expected


def test_plugin_can_read_extended_fields_in_t1():
    frame = bars()
    screen, _ = make_engines(frame)

    def evaluate(s):
        return (
            s["bar_count"] == 65
            and s["boll_mid"] == 100
            and s["market_regime"] == 0
            and s["limit_up"] == 0,
            10,
            [],
        )

    plugin = SimpleNamespace(evaluate=evaluate)
    out = screen._run_realistic_t1_validation([(SYMBOL, "", "", frame)], None, plugin, frame)
    assert out["total_signals"] == 1


def test_flow_windows_require_matching_dates_and_distinguish_zero_from_missing():
    hist = [(DAYS[i], -10000.0, 0.0) for i in range(59, 65)]
    assert flow_factors(hist, DAYS, 64) == {"main_net_ratio": 0.0, "main_net_5d_wan": -5.0}
    assert flow_factors(hist[2:], DAYS, 64) == {"main_net_ratio": 0.0}
    assert flow_factors(hist[:2] + hist[3:], DAYS, 64) == {"main_net_ratio": 0.0}
    assert flow_factors(hist, DAYS, 65) == {}
    assert flow_factors([(DAYS[64], 0.0, None)], DAYS, 64) == {}


def test_single_field_projection_agrees_with_full_snapshot():
    closes = [10.0 + i * 0.01 + ((i * 7) % 19) * 0.03 for i in range(100)]
    args = (
        SYMBOL,
        "",
        "",
        closes,
        closes,
        [x + 0.1 for x in closes],
        [x - 0.1 for x in closes],
        [1e5 + i * 5000 for i in range(100)],
        [1e8] * 100,
        [0.8] * 100,
        92,
    )
    full = ScreenerEngine._fast_historical_snapshot(*args)
    for field in [item["field"] for item in DSL_FIELD_CATALOG]:
        one = ScreenerEngine._fast_historical_snapshot(*args, fields={field})
        assert one.get(field) == full.get(field), field
        assert one["volume_ratio"] == full["volume_ratio"]


def test_cross_sectional_ranks_require_same_day_and_full_warmup():
    frames = [
        bars(),
        adjust_day(bars(), 99, close=101.0),
        adjust_day(bars(), 99, close=104.0).tail(30),
        bars().head(99),
    ]
    syms = [(f"60001{i}.SH", "测试", "") for i in range(4)]
    screen, _ = make_engines(frames[0])
    for fields in ({"rps60"}, {"rps60", "ret_60d"}):
        rows = screen._scan_factor_rows(syms, frames, {}, True, fields)
        assert [item[0] for item in rows] == [s[0] for s in syms[:3]]
        assert [item[-1]["rps60"] for item in rows] == [50.0, 100.0, None]
        assert [item[-1]["rps20"] for item in rows] == [33.3, 66.7, 100.0]
        assert all(
            rows[2][-1].get(k) is None
            for k in ("ret_60d", "above_ma60", "drawdown_60d", "vcp_score")
        )


@pytest.mark.parametrize(
    "rule",
    [
        None,
        {},
        {"field": []},
        {"field": "rps60", "op": ">", "value": None},
        {"field": "rps60", "op": ">", "value": "nan"},
        {"field": "rps60", "op": "<", "value": "inf"},
    ],
)
def test_invalid_rule_is_rejected_as_validation_error(rule):
    with pytest.raises(ValueError):
        ScreenerEngine._validate_dsl({"rules": [rule]})
    assert not ScreenerEngine.evaluate_dsl({}, {"rules": []})[0]


def quote(day, **kw):
    params = dict(
        symbol=SYMBOL,
        name="样本",
        price=101.0,
        prev_close=100.0,
        exchange_timestamp=datetime.fromisoformat(day + "T14:00:00"),
        source="test",
    )
    return QuoteSnapshot(**{**params, **kw})


def test_no_phantom_bar_or_phantom_limit_from_zero_trade_spot():
    frame = bars()
    screen, _ = make_engines(frame)
    q = quote("2025-04-11", price=110.0, pct_chg=10.0)
    row = screen._extract_factor_snapshot(SYMBOL, "样本", "", frame, q)
    assert (row["bar_count"], row["price"], row["signal_date"], row["limit_up"]) == (
        100,
        100.0,
        DAYS[-1],
        0.0,
    )


@pytest.mark.parametrize(
    "name,is_st,expected",
    [("*ST样本", False, 1), ("S样本", False, 1), ("退市样本", False, None), ("样本", True, 1)],
)
def test_date_valuation_never_strips_a_live_risk_prefix(name, is_st, expected):
    frame = adjust_day(bars(10.0), 99, high=10.5, close=10.5)
    screen, _ = make_engines(frame)
    s = screen._extract_factor_snapshot(
        SYMBOL,
        name,
        "",
        frame,
        None,
        fields={"limit_up"},
        valuation_history=[(DAYS[-1], {"is_st": is_st})],
    )
    assert s["limit_up"] == expected


@pytest.mark.parametrize(
    "stamp,symbol,expected",
    [
        ("2025-04-11", "000300.SH", 1),
        ("2025-04-10", "000300.SH", 0),
        ("2025-04-11", "000300.SZ", 0),
    ],
)
async def test_live_benchmark_only_uses_the_adjacent_traded_index_and_never_mutates_history(
    stamp, symbol, expected
):
    frame = bars()
    bench = bars(4000.0)
    screen, _ = make_engines(frame)
    qmap = {SYMBOL: quote("2025-04-11", volume=1e6)}
    index = quote(stamp, symbol=symbol, price=4200.0, volume=1e8)
    fetch = AsyncMock(return_value=([index], "local"))
    screen._router = SimpleNamespace(fetch_spot_quotes=fetch)
    assert await screen._live_benchmark(bench, qmap, {"price"}) is bench
    assert await screen._live_benchmark(bench.head(98), qmap, {"market_regime"}) is not None
    fetch.assert_not_awaited()
    current = await screen._live_benchmark(bench, qmap, {"market_regime"})
    row = screen._scan_factor_rows(
        [(SYMBOL, "样本", "")], [frame], qmap, True, {"market_regime"}, current
    )[0][-1]
    assert row.get("market_regime") == (1 if expected else None)
    assert bench.height == 100 and current.height == 100 + expected
    fetch.assert_awaited_once_with(["000300.SH"])


def test_historical_ranks_exclude_penny_and_dated_st_without_affecting_earlier_sessions():
    syms = [f"60000{i}.SH" for i in range(3)]
    rows = [
        (s, DAYS, [10.0] * 99 + [last], [1.0] * 100)
        for s, last in zip(syms, [10.0, 1.0, 11.0], strict=True)
    ]
    val = {syms[2]: [(DAYS[99], {"is_st": True})]}
    ranks = ScreenerEngine._historical_ranks(rows, val)
    assert len(ranks[DAYS[98]][0]) == 3
    assert ranks[DAYS[99]][0] == {syms[0]: 50.0}
    assert not ranks[DAYS[59]][1]
    assert len(ranks[DAYS[60]][1]) == 3
    assert ScreenerEngine._historical_ranks(rows, val, exclude_st=False)[DAYS[99]][1] == {
        syms[0]: 50.0,
        syms[2]: 100.0,
    }


async def test_flow_and_valuation_are_exact_in_both_backtests():
    frame = bars()
    for day in (62, 64, 65):
        vals = {SYMBOL: [(DAYS[day], {"pe_ttm": 12, "is_st": False})]}
        hist = {SYMBOL: [(DAYS[i], -10000.0, 0.0) for i in range(day - 4, day + 1)]}
        screen, account = make_engines(frame, flows=hist, valuations=vals)
        rule = signal(
            64, ("pe_ttm", "==", 12), ("main_net_ratio", "==", 0), ("main_net_5d_wan", "==", -5)
        )
        assert validate(screen, frame, rule)["total_signals"] == int(day == 64)
        assert (await simulate(account, rule))["summary"]["total_trades"] == int(day == 64)


async def test_same_macro_gate_applies_to_all_risk_control_tabs():
    from app.api.v1.research import BacktestHeatmapRequest, BacktestWalkForwardRequest

    frame = bars()
    screen, account = make_engines(frame)
    context = await account._prepare_context(custom_dsl=signal(64), days=90)
    context["macro_vix_gate_allow"] = dict.fromkeys(context["timeline"], False)
    context["daily_candidates"] = {td: [(SYMBOL, 80.0)] for td in context["timeline"]}
    account._prepare_context = AsyncMock(return_value=context)
    for enabled in (True, False):
        request = dict(use_macro_vix_gate=enabled, use_market_gate=False, days=90)
        heat = await account.run_parameter_heatmap(**BacktestHeatmapRequest(**request).model_dump())
        wf = await account.run_walk_forward_validation(
            **BacktestWalkForwardRequest(**request).model_dump()
        )
        one = await account.run_backtest(**request)
        assert (one["summary"]["total_trades"] == 0) == enabled
        assert all((cell["total_trades"] == 0) == enabled for cell in heat["cells"])
        assert len(heat["cells"]) == 16
        assert len(wf["folds"]) > 0
        assert all((fold["oos_trades"] == 0) == enabled for fold in wf["folds"])
        assert all(bool(output["message"]) == enabled for output in [one, heat, wf])


def test_unavailable_breadth_does_not_silence_macro_gate_and_vix_is_lagged():
    _, account = make_engines(bars())
    lake = account._lake
    lake.get_sentiment_history = lambda **kw: [{"trade_date": DAYS[72], "score": 10.0}]
    lake.get_global_macro_series_batch = lambda *a, **kw: {
        "GLOBAL_VIX": [
            {"obs_date": DAYS[68], "value": 30.0, "release_date": DAYS[69]},
            {"obs_date": DAYS[61], "value": 15.0},
            {"obs_date": DAYS[70], "value": 24.0},
        ]
    }
    _, _, _, gates = PortfolioBacktestEngine(lake, None)._load_backtest_regimes(90, DAYS)
    assert [gates[DAYS[i]] for i in range(68, 73)] == [True, True, False, True, False]


def test_null_flow_storage_round_trip(tmp_path):
    from app.storage.lake import MarketDataLake

    lake = MarketDataLake(tmp_path / "cross.duckdb", tmp_path)
    try:
        lake.conn.execute(
            "INSERT INTO capital_flow_daily(symbol,trade_date,main_net,main_net_ratio) VALUES(?,?,0,NULL),(?,?,0,0)",
            [SYMBOL, DAYS[63], SYMBOL, DAYS[64]],
        )
        history = lake.get_capital_flows_history_batch([SYMBOL])[SYMBOL]
        assert history == [(DAYS[63], 0, None), (DAYS[64], 0, 0)]
    finally:
        lake.close()


async def test_case_fixed_horizon_keeps_full_duration_and_sells_at_first_eligible_close():
    from app.api.v1.research import StrategyBacktestRequest

    frame = adjust_day(bars(), 66, open=95.0, low=91.0, high=99.0, close=95.0)
    frame = adjust_day(frame, 67, open=85.5, high=85.5, low=85.5, close=85.5)
    frame = adjust_day(frame, 68, open=88.0, high=92.0, low=87.0, close=91.0)
    _, account = make_engines(frame)
    request = StrategyBacktestRequest(
        custom_dsl=signal(64),
        max_hold_days=3,
        fixed_horizon_only=True,
        slippage_bps=0,
        use_market_gate=False,
        exit_indicator_rule="close_below_ma10",
    )
    fixed = await account.run_backtest(**request.model_dump())
    trade = fixed["trades"][0]
    assert (
        fixed["params"]["fixed_horizon_only"] and fixed["params"]["exit_indicator_rule"] == "none"
    )
    assert (trade["hold_days"], trade["exit_date"], trade["exit_price"]) == (4, DAYS[68], 91.0)
    assert "固定持有" in trade["exit_reason"]
    request.fixed_horizon_only = False
    standard = await account.run_backtest(**request.model_dump())
    assert standard["trades"][0]["exit_date"] == DAYS[66]


@pytest.mark.parametrize("with_benchmark", [False, True])
async def test_zero_volume_placeholders_keep_calendar_but_never_trade(with_benchmark):
    # 真实反例中连续两个交易日只有昨收占位，价格却足以触发买卖。
    frame = bars()
    for i in (65, 66):
        frame = adjust_day(frame, i, volume=0.0, amount=0.0)
    screen, account = make_engines(frame, bench=bars(4000.0) if with_benchmark else pl.DataFrame())
    assert validate(screen, frame, signal(64))["total_signals"] == 0
    assert not (await simulate(account, signal(64)))["trades"]
    # T+1 到期日在停牌期间，第一天复牌才可卖出，不能把占位日收盘当成退出价。
    deal = (await simulate(account, signal(63)))["trades"][0]
    assert deal["exit_date"] == DAYS[67] and deal["hold_days"] == 4
    resumed = adjust_day(frame, 67, open=105.0, high=105.0, low=105.0, close=105.0)
    assert validate(screen, resumed, signal(63))["horizons"][0]["gross_return"] == 5.0
    clean = screen._traded_bars(frame)
    assert len(clean) == len(frame) - 2
    assert screen._traded_bars(clean) is clean
    # 历史窗口剔除占位日，实时选股也不能用过期信号冒充停牌当日命中。
    assert not screen._scan_factor_rows([(SYMBOL, "样本", "")], [frame.head(67)], {}, True)
    rows = screen._scan_factor_rows([(SYMBOL, "样本", "")], [frame], {}, True)
    assert rows[0][-1]["bar_count"] == 98


def test_suspended_last_row_does_not_shift_price_scale():
    frame = adjust_day(bars(split_at=99), 99, volume=0.0, amount=0.0)
    clean = ScreenerEngine._traded_bars(frame)
    assert len(clean) == 99 and clean["close"][-1] == 100
    assert frame["close"][-1] == 50
    assert len(ScreenerEngine._traded_bars(adjust_day(frame, 99, amount=5.0))) == 100


async def test_same_display_score_has_same_order_in_scan_and_portfolio():
    # 两种得分在页面均为 80.0。强度相同再按证券代码，不能按取数顺序分配稀缺仓位。
    symbols = ["600020.SH", "600019.SH", SYMBOL]
    quotes = [
        bars(),
        adjust_day(bars(), 99, high=105.0, close=105.0),
        adjust_day(bars(), 99, high=105.0, close=105.0),
    ]
    screen, account = make_engines(quotes[0])
    screen._lake.list_mature_symbols = lambda *a, **kw: symbols
    screen._lake.get_daily_bars_batch = lambda *a, **kw: dict(zip(symbols, quotes, strict=True))
    screen.evaluate_dsl = lambda snap, dsl: (
        True,
        80.04 if snap["symbol"] == symbols[0] else 79.99,
        [],
    )
    rule = signal(99)
    snapshots = screen._scan_factor_rows([(s, s, "") for s in symbols], quotes, {}, True)
    live = screen._match_rows(snapshots, rule, None)
    ctx = await account._prepare_context(custom_dsl=rule, days=70)
    expected = [SYMBOL, "600019.SH", "600020.SH"]
    assert [o["symbol"] for o in live] == expected
    assert [s for s, _ in ctx["daily_candidates"][DAYS[99]]] == expected


def test_stale_cross_sections_cannot_turn_laggards_into_leaders():
    current = [
        {"signal_date": "2026-06-15", "ret_20d": i / 100, "ret_60d": i / 100} for i in range(5000)
    ]
    lagging = [{"signal_date": "2026-06-10", "ret_20d": i, "ret_60d": i} for i in (-30, -15)]
    lagging.append({"signal_date": "2026-06-09", "ret_20d": -50, "ret_60d": -50})
    ScreenerEngine._assign_cross_sectional_rps([*current, *lagging])
    assert current[-1]["rps20"] == 100 and current[-1]["rps60"] == 100
    assert [(r["rps20"], r["rps60"]) for r in lagging] == [(None, None)] * 3


def test_benchmark_defines_session_even_when_all_stocks_are_suspended():
    screen, _ = make_engines(bars())
    old = bars().head(95)
    rows = screen._scan_factor_rows(
        [(SYMBOL, "样本", "")], [old], {}, True, {"rps20"}, bars(4000.0)
    )
    assert not rows


async def test_same_day_hs300_quote_refreshes_only_the_live_copy():
    frame = bars()
    bench = adjust_day(bars(3400.0), 99, close=3500.0, high=3500.0)
    screen, _ = make_engines(frame)
    original = bench.clone()
    current = {SYMBOL: quote(DAYS[99], volume=1e6)}
    index = quote(DAYS[99], symbol="000300.SH", price=3380.0, volume=1e8)
    screen._router = SimpleNamespace(fetch_spot_quotes=AsyncMock(return_value=([index], "local")))
    live = await screen._live_benchmark(bench, current, {"market_regime", "rs_excess_20d"})
    assert len(live) == len(bench) and live["close"][-1] == 3380.0
    screen._router.fetch_spot_quotes.assert_awaited_once_with(["000300.SH"])
    assert bench.equals(original) and live["trade_date"].to_list() == bench["trade_date"].to_list()
    assert live["close"][:-1].equals(bench["close"][:-1])

    def signal_at(mark):
        return screen._scan_factor_rows(
            [(SYMBOL, "样本", "")], [frame], current, True, {"market_regime", "rs_excess_20d"}, mark
        )[0][-1]

    assert signal_at(bench)["market_regime"] == 1
    assert signal_at(live)["market_regime"] == 0
    assert signal_at(live)["rs_excess_20d"] == pytest.approx(1.59, abs=0.01)


@pytest.mark.parametrize("value", [27.5, 15.0])
def test_vix_expires_by_observation_day_and_preserves_current_sentiment(value):
    # 达到七天仍可用。隔日过期，迟到的陈旧发布不能延长有效期。
    lake = SimpleNamespace(
        get_market_breadth_history=lambda **kw: [],
        get_sentiment_history=lambda **kw: [{"trade_date": DAYS[10], "score": 12.0}],
        get_global_macro_series_batch=lambda *a, **kw: {
            "GLOBAL_VIX": [
                {"obs_date": DAYS[0], "value": value},
                {"obs_date": DAYS[1], "release_date": DAYS[8], "value": 31.0},
                {"obs_date": DAYS[11], "release_date": DAYS[12], "value": 29.0},
            ]
        },
    )
    engine = PortfolioBacktestEngine(lake, None)
    timeline = DAYS[1:15]
    _, sent, vix, gate = engine._load_backtest_regimes(len(timeline), timeline)
    assert DAYS[7] in vix and gate[DAYS[7]] == (value < 26)
    assert DAYS[8] not in vix and gate[DAYS[8]]
    assert DAYS[9] not in vix and gate[DAYS[9]]
    assert not gate[DAYS[10]] and gate[DAYS[12]]
    assert DAYS[13] in vix and not gate[DAYS[13]]
    ctx = {"sent_regime_map": sent, "vix_regime_map": vix}
    assert "VIX 缺 5 日" in engine._gate_coverage(ctx, timeline, True)
    assert engine._gate_coverage(ctx, timeline, False) is None


@pytest.mark.parametrize("problem", ["zero", "stale", "wrong", "offline"])
async def test_same_day_failed_index_does_not_leak_early_market_factors(problem):
    bench = adjust_day(bars(3400.0), 99, close=3500.0, high=3500.0)
    original = bench.clone()
    screen, _ = make_engines(bars())
    day = DAYS[99]
    stale = quote(
        DAYS[98] if problem == "stale" else day,
        symbol="000300.SZ" if problem == "wrong" else "000300.SH",
        volume=0 if problem == "zero" else 1e8,
        price=3310.0,
    )
    fetch = AsyncMock(return_value=([stale], "local"))
    if problem == "offline":
        fetch.side_effect = TimeoutError()
    screen._router = SimpleNamespace(fetch_spot_quotes=fetch)
    quotes = {SYMBOL: quote(day, volume=1e6)}
    fields = {"market_regime", "rs_excess_20d"}
    live = await screen._live_benchmark(bench, quotes, fields)
    snap = screen._scan_factor_rows([(SYMBOL, "样本", "")], [bars()], quotes, True, fields, live)[
        0
    ][-1]
    assert snap.get("market_regime") is None and snap["rs_excess_20d"] is None
    assert bench.equals(original)


async def test_benchmark_reuses_traded_same_day_quote_without_refetch():
    screen, _ = make_engines(bars())
    bench = bars(3400.0).with_columns(pl.col("trade_date").str.to_date())
    current = {
        SYMBOL: quote(DAYS[-1], volume=1e6),
        "000300.SH": quote(DAYS[-1], symbol="000300.SH", price=3310.0, volume=1e8),
    }
    screen._router = SimpleNamespace(fetch_spot_quotes=AsyncMock())
    live = await screen._live_benchmark(bench, current, {"market_regime"})
    screen._router.fetch_spot_quotes.assert_not_awaited()
    assert (
        live.height == 100 and live["close"][-1] == 3310.0 and live["trade_date"].dtype == pl.Date
    )


def test_one_bad_macro_row_does_not_cancel_all_gates():
    lake = SimpleNamespace(
        get_market_breadth_history=lambda **kw: [
            {"trade_date": DAYS[1], "pct_above_ma20": "—"},
            {"trade_date": DAYS[4], "pct_above_ma20": 0.0},
        ],
        get_sentiment_history=lambda **kw: [
            {"trade_date": DAYS[2], "sentiment_score": "--"},
            {"trade_date": DAYS[1], "score": 0.0},
        ],
        get_global_macro_series_batch=lambda *a, **kw: {
            "GLOBAL_VIX": [
                {"obs_date": "invalid", "value": 70},
                {"obs_date": DAYS[1], "value": 28.0},
                {"obs_date": DAYS[2], "value": "--"},
                {"obs_date": DAYS[3], "value": 0.0},
                {"obs_date": DAYS[4], "value": 16.0},
            ]
        },
    )
    breadth, sent, vix, gates = PortfolioBacktestEngine(lake, None)._load_backtest_regimes(
        60, DAYS[:6]
    )
    assert set(breadth) == {DAYS[4]} and set(sent) == {DAYS[1]}
    assert set(vix) == set(DAYS[2:6])
    assert list(gates.values()) == [True, False, False, False, False, True]


@pytest.mark.parametrize(
    "live, cached, updated, expected",
    [
        ("14:30:00", "09:40:00", "14:30:00", 3380.0),
        ("14:30:00", "09:40:00", "10:30:00", None),
        ("14:30:00", "09:40:00", "06:29:00+00:00", 3380.0),
        ("12:55:00", "09:40:00", "11:30:00", 3380.0),
        ("15:05:00", "09:40:00", "14:59:59", None),
        ("15:05:00", "09:40:00", "15:00:00", 3380.0),
    ],
)
async def test_earlier_intraday_index_does_not_reintroduce_stale_kline(
    live, cached, updated, expected
):
    bench = bars(3500.0)
    screen, _ = make_engines(bench)
    day = DAYS[-1]

    def timestamp(t):
        return datetime.fromisoformat(day + "T" + t)

    def idx(t, price):
        return quote(
            day, symbol="000300.SH", exchange_timestamp=timestamp(t), volume=1e8, price=price
        )

    quotes = {
        SYMBOL: quote(day, volume=1e6, exchange_timestamp=timestamp(live)),
        "000300.SH": idx(cached, 3500.0),
    }
    fetch = AsyncMock(return_value=([idx(updated, 3380.0)], "local"))
    screen._router = SimpleNamespace(fetch_spot_quotes=fetch)
    result = await screen._live_benchmark(bench, quotes, {"market_regime"})
    fetch.assert_awaited_once_with(["000300.SH"])
    assert bench["close"][-1] == 3500.0 and bench.height == 100
    if expected is None:
        assert result.height == 99 and result["trade_date"][-1] == DAYS[-2]
    else:
        assert result.height == 100 and result["close"][-1] == expected
