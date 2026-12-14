"""Deterministic regressions for public AlphaPulse quantitative features (no network)."""

from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import polars as pl
import pytest
from sqlalchemy import select

from app.ai.agents import DISCLAIMER, MultiAgentResearchService
from app.core.calendar import trading_calendar
from app.engines.backtest import PortfolioBacktestEngine
from app.engines.intraday_strategy import IntradayRegimeGate, IntradayStrategyEngine
from app.engines.portfolio_analytics import PortfolioAnalyticsEngine
from app.engines.screener import BUILTIN_STRATEGIES, ScreenerEngine
from app.engines.technical import TechnicalEngine
from app.engines.trade_advisor import TradeAdvisorEngine
from app.engines.trend_sides import TrendAndSidesEngine
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import AiResearchReport, IntradaySignalLog

SYMBOL = "600000.SH"
DATES = [
    (date(2025, 3, 3) + timedelta(days=i)).isoformat()
    for i in range(200)
    if (date(2025, 3, 3) + timedelta(days=i)).weekday() < 5
]
ALWAYS = {"logic": "AND", "rules": [{"field": "price", "op": ">", "value": 0}]}


def bars(closes: list[float]) -> pl.DataFrame:
    n = len(closes)
    return pl.DataFrame({
        "trade_date": DATES[:n], "open": closes, "close": closes, "high": closes, "low": closes,
        "volume": [10_000.] * n, "amount": [1e8] * n,
    })


@pytest.mark.parametrize("missing", ["none", "entry_day", "all"])
def test_alpha_uses_only_matched_benchmark_prices(missing: str) -> None:
    stock = bars([10.] * 75)
    bench = bars([4_000.] * 75)
    if missing == "entry_day":
        bench = bench.filter(pl.col("trade_date") != DATES[61])
    elif missing == "all":
        bench = pl.DataFrame()
    result = ScreenerEngine.__new__(ScreenerEngine)._run_realistic_t1_validation(
        [(SYMBOL, "", "", stock)], ALWAYS, None, bench,
    )["horizons"][0]
    assert result["samples"] == 1
    assert result["alpha_vs_hs300"] == (-0.19 if missing == "none" else None)
    assert result["benchmark_samples"] == (1 if missing == "none" else 0)


def test_screener_drawdown_and_open_at_end() -> None:
    eng = ScreenerEngine.__new__(ScreenerEngine)
    tape = bars([10.] * 62 + [11., 10.] + [10.] * 11)
    drawdown = eng._run_realistic_t1_validation([(SYMBOL, "", "", tape)], ALWAYS, None, pl.DataFrame())
    assert drawdown["horizons"][1]["max_drawdown"] == pytest.approx(-9.09)
    locked = bars([10.] * 71 + [9., 8.1, 7.29, 6.56])
    final = eng._run_realistic_t1_validation([(SYMBOL, "", "", locked)], ALWAYS, None, pl.DataFrame())
    assert final["horizons"][-1]["unclosed_samples"] == 1
    assert final["horizons"][-1]["samples"] == 0


def test_historical_rank_and_valuation_as_of() -> None:
    eng = ScreenerEngine.__new__(ScreenerEngine)
    winner = bars([10.] * 60 + [10.8] * 15)
    flat = bars([10.] * 75)
    bundle = [(SYMBOL, "", "", winner), ("600001.SH", "", "", flat)]
    momentum = next(s["dsl"] for s in BUILTIN_STRATEGIES if s["strategy_id"] == "builtin_low_overhead_rs_leader")
    assert eng._run_realistic_t1_validation(bundle, momentum, None, bars([4_000.] * 75))["total_signals"] == 1
    pe = {"logic": "AND", "rules": [{"field": "pe_ttm", "op": ">", "value": 0}]}
    for day, expected in [(DATES[60], 1), (DATES[62], 0)]:
        result = eng._run_realistic_t1_validation(
            bundle, pe, None, pl.DataFrame(),
            valuation_history={SYMBOL: [(day, {"pe_ttm": 10.})]},
        )
        assert result["total_signals"] == expected
    scores = eng._average_rank_scores([("first", 5.), ("second", 5.)])
    assert scores == {"first": 50., "second": 50.}


def backtest_panel(frame: pl.DataFrame, signals: list[int]) -> dict:
    days = frame["trade_date"].to_list()
    series = {key + "s": frame[key].to_list() for key in ("open", "close", "high", "low")}
    series["date_idx"] = dict(zip(days, range(len(days)), strict=True))
    return {
        "ok": True, "strategy_id": "fixture", "strategy_name": "fixture", "strategy_source": "fixture",
        "timeline": days, "stock_series": {SYMBOL: series}, "bench_close_map": {d: 100 + i for i, d in enumerate(days)},
        "bench_regime_map": {}, "bench_gate_allow": dict.fromkeys(days, True), "val_hist_map": {},
        "val_dates_map": {}, "flow_hist_map": {}, "daily_candidates": {days[i]: [(SYMBOL, 80.)] for i in signals},
    }


def test_backtest_open_never_uses_future_low_and_rsi_flat() -> None:
    eng = PortfolioBacktestEngine(None, None)
    for low in (11., 10.9):
        tape = bars([10., 11., 11.]).with_columns(pl.Series("low", [10., low, 11.]))
        panel = backtest_panel(tape, [0])
        result = eng._simulate_slice(panel, panel["timeline"], max_positions=1, max_hold_days=2)
        assert result["summary"]["skipped_open_limit"] == 1
        assert result["summary"]["total_trades"] == 0
    assert eng._check_indicator_exit({"closes": [10.] * 30}, 29, "rsi_overbought_80") is None


async def test_walk_forward_consistent_benchmark_and_evidence() -> None:
    eng = PortfolioBacktestEngine(None, None)
    closes = [10.] * 90
    closes[44:52] = [9., 8.1, 7.29, 6.9, 7.5, 8.15, 8.9, 9.5]
    closes[74:78] = [10.8, 11.65, 12.58, 13.5]
    closes[78:] = [13.5] * 12
    panel = backtest_panel(bars(closes), [42, 72])
    eng._prepare_context = AsyncMock(return_value=panel)
    result = await eng.run_walk_forward_validation(folds=2, days=90, max_positions=1)
    assert result["summary"]["oos_compounded_return_pct"] < 0
    assert result["summary"]["overfit_risk"] == "high"
    assert result["oos_equity_curve"][-1]["benchmark_return_pct"] == pytest.approx(33.10)
    panel["daily_candidates"] = {}
    result = await eng.run_walk_forward_validation(folds=2, days=90, max_positions=1)
    assert result["summary"]["overfit_risk"] == "insufficient_evidence"


async def test_replay_oversell_does_not_create_cash(tmp_path: Path) -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    await db.initialize()
    lake.initialize()
    try:
        eng = PortfolioAnalyticsEngine(db, lake, SimpleNamespace(get_total_capital=AsyncMock(return_value=10_000.)))
        await eng.record_execution(symbol=SYMBOL, side="buy", price=10., shares=100, trade_date=DATES[0])
        with pytest.raises(ValueError, match="卖出数量超过"):
            await eng.record_execution(symbol=SYMBOL, side="sell", price=10., shares=200, trade_date=DATES[1])
        # A historical import may legitimately lack its opening position. Retain raw
        # broker history but do not invent the proceeds of positions we did not replay.
        await eng.record_execution(
            symbol=SYMBOL, side="sell", price=10., shares=200, trade_date=DATES[1], sync_position=False,
        )
        result = await eng.get_performance_analytics()
        assert result["summary"]["unmatched_sell_shares"] == 100
        assert result["summary"]["total_realized_pnl_yuan"] == -10.5
        assert result["equity_curve"][-1]["equity"] == 9_989.5
    finally:
        lake.close()
        await db.close()


def test_market_gate_preserves_zero_and_requires_evidence() -> None:
    eng = IntradayStrategyEngine.__new__(IntradayStrategyEngine)
    eng.gate = IntradayRegimeGate()
    unknown = eng._evaluate_gate_from_inputs({}, {}, {}, {})
    assert unknown["mode"] == "DEFENSIVE_FREEZE"
    assert unknown["position_cap_pct"] == 0
    assert not unknown["market_inputs_available"]
    data = eng._evaluate_gate_from_inputs(
        {"sentiment": {"score": 0, "broken_board_rate": 0, "limit_down_count": 0, "up_ratio": 0}},
        {"up_ratio": 0, "median_pct": -1}, {}, {},
    )
    assert data["factors"]["sentiment_score"] == data["up_ratio"] == 0


async def test_intraday_exact_t1_old_rows_and_corporate_action(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    await db.initialize()
    lake.initialize()
    monkeypatch.setattr(trading_calendar, "latest_completed_trading_day", lambda: date.fromisoformat(DATES[50]))
    monkeypatch.setattr(trading_calendar, "is_trading_day", lambda d: d.weekday() < 5)
    try:
        eng = IntradayStrategyEngine.__new__(IntradayStrategyEngine)
        eng._db, eng._lake = db, lake
        symbols = (SYMBOL, "600001.SH", "600002.SH")
        async with db.session() as sess:
            for symbol in symbols:
                sess.add(IntradaySignalLog(
                    signal_id=symbol, trade_date=DATES[0], strategy_id="fixture", symbol=symbol,
                    trigger_price=10., t1_close_ret_pct=-50.,
                ))

        def row(symbol: str, idx: int, price: float, factor: float = 1.) -> dict:
            return dict(
                symbol=symbol, trade_date=DATES[idx], open=price, high=price, low=price, close=price,
                volume=10_000., amount=10_000. * price, adj_factor=factor,
            )
        lake.upsert_daily_bars(
            [row(SYMBOL, i, px) for i, px in enumerate([10., 11.] + [9.] * 49)]
            + [row(symbols[1], 0, 10.), row(symbols[1], 1, 5., 2.)]
            + [row(symbols[2], 0, 10.), row(symbols[2], 2, 9.)]
        )
        assert await eng.backfill_signal_realizations() == 2
        async with db.session() as sess:
            rows = {r.symbol: r for r in (await sess.execute(select(IntradaySignalLog))).scalars().all()}
            assert rows[SYMBOL].t1_close_ret_pct == 10.
            assert rows[symbols[1]].t1_close_ret_pct == 0.
            assert rows[symbols[2]].t1_calculation_version == 0
    finally:
        lake.close()
        await db.close()


async def test_checklist_missing_data_and_invalid_plan_never_pass() -> None:
    eng = TradeAdvisorEngine.__new__(TradeAdvisorEngine)
    eng._memory = eng._market_sync = None
    eng._lake = SimpleNamespace(get_daily_bars=lambda *a, **k: pl.DataFrame(), get_daily_bars_batch=lambda *a, **k: {})
    eng._risk = SimpleNamespace(get_portfolio_overview=AsyncMock(side_effect=TimeoutError("fixture")))
    eng._options = SimpleNamespace(get_stock_derivatives_fusion=AsyncMock(side_effect=TimeoutError("fixture")))
    eng._cache = SimpleNamespace(get=AsyncMock(return_value=None))
    eng.build_stock_trade_plan = AsyncMock(return_value={"gate_mode": "OFFENSIVE", "risk_level": "green"})
    valid = await eng.run_pre_trade_checklist(SYMBOL, entry_price=10., stop_loss=9., target_price=13.)
    assert valid["warn_count"] >= 4
    invalid = await eng.run_pre_trade_checklist(SYMBOL, entry_price=10., stop_loss=11., target_price=9.)
    assert invalid["risk_reward_ratio"] is None
    assert invalid["block_count"] >= 1


def test_portfolio_risk_aggregates_duplicates_and_requires_history() -> None:
    df = bars([10., 10.5] * 30)
    risk = TradeAdvisorEngine.compute_portfolio_quant_risk_deterministic
    parts = [{"symbol": SYMBOL, "market_value": w} for w in (20_000., 1_000.)]
    combined = risk(positions=parts, total_capital=100_000., bars_map={SYMBOL: df}, bench_df=df)
    assert combined["portfolio_beta"] == pytest.approx(.21)
    assert combined["high_corr_pairs"] == []
    partial = risk(
        positions=[*parts, {"symbol": "600001.SH", "market_value": 79_000.}],
        total_capital=100_000., bars_map={SYMBOL: df}, bench_df=df,
    )
    assert partial["history_coverage_pct"] == 21
    assert partial["var_95_pct"] is None


async def test_red_flag_precedes_bullish_technical_score() -> None:
    risk = SimpleNamespace(scan_stock_risk=AsyncMock(return_value={"risk_level": "red", "red_flags": ["fixture"]}))
    router = SimpleNamespace(fetch_spot_quotes=AsyncMock(return_value=([], "fixture")))
    eng = TrendAndSidesEngine(router, None, None, TechnicalEngine(), None, risk_engine=risk)
    eng._load_bars_safe = AsyncMock(side_effect=[bars([10. + i * .1 for i in range(80)]), bars([4_000.] * 80)])
    result = await eng.analyze_left_right(SYMBOL)
    assert result["right_side"]["score"] > 70
    assert result["verdict"] == "红灯风险回避"
    assert result["position_sizing"] is None


async def test_failed_llm_chief_does_not_archive_quant_as_llm() -> None:
    async def output(messages: list[dict], **_: dict) -> dict:
        if "首席策略风控官" in messages[0]["content"]:
            raise TimeoutError("fixture")
        return {"content": "fixture"}
    service = MultiAgentResearchService(SimpleNamespace(complete_text=output), None, None, None, None, None)
    sides = {
        "verdict": "中性观察", "left_side": {"score": 0, "key_support": 9, "knife_risk_triggered": False},
        "right_side": {"score": 0, "stop_loss_price": 9, "target_price": 12, "risk_reward_ratio": 2},
    }
    service._build_grounded_dossier = AsyncMock(return_value={
        "symbol": SYMBOL, "name": "fixture", "price": 10, "theme": "", "pct_chg": 0,
        "left_right": sides, "sentiment": {"score": 0, "stage": "退潮"},
    })
    service._slice_dossier_for_role = lambda *_: {}
    service._deterministic_specialist_report = lambda *_: "fixture"
    service._deterministic_debate_report = lambda *_: "fixture"
    service._deterministic_chief_verdict = lambda *_: "fixture"
    service._archive_research_report = AsyncMock(return_value=1)
    events = [event async for event in service.stream_multi_agent_debate(SYMBOL)]
    assert events[-2]["mode"] == events[-1]["engine_mode"] == "quant_fallback"
    assert DISCLAIMER in events[-2]["content"]
    assert service._archive_research_report.await_args.args[2] == "quant_fallback"


async def test_ai_calibration_uses_captured_raw_price_and_completed_exact_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    await db.initialize()
    lake.initialize()
    monkeypatch.setattr(trading_calendar, "latest_completed_trading_day", lambda: date.fromisoformat(DATES[4]))
    monkeypatch.setattr(trading_calendar, "is_trading_day", lambda d: d.weekday() < 5)
    try:
        svc = MultiAgentResearchService(None, None, None, None, None, None, db=db, lake=lake)
        async with db.session() as sess:
            for i, basis in enumerate(("raw_quote", "qfq_close", "unknown")):
                sess.add(AiResearchReport(
                    symbol=SYMBOL, name=f"fixture-{i}", trade_date=DATES[0], base_price=10.,
                    verdict="中性", engine_mode="quant", dossier_json=f'{{"price_basis": "{basis}"}}',
                ))
        # Signal: actual intraday quote 10, same day's eventual close 11.
        # T+3: confirmed close 5.5 with factor 2; T+5 has an unfinished/future bar.
        lake.upsert_daily_bars([
            dict(symbol=SYMBOL, trade_date=DATES[i], open=px, high=px, low=px, close=px,
                 volume=10_000., amount=10_000. * px, adj_factor=fac)
            for i, px, fac in [(0, 11., 1.), (3, 5.5, 2.), (5, 6., 2.)]
        ])
        assert (await svc.backfill_research_report_returns())["updated"] == 2
        async with db.session() as sess:
            rows = (await sess.execute(select(AiResearchReport).order_by(AiResearchReport.id))).scalars().all()
            assert [r.ret_t3 for r in rows] == [10., 0., None]
            assert [r.ret_t5 for r in rows] == [None, None, None]
    finally:
        lake.close()
        await db.close()
