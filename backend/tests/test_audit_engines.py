"""F1b 后端量化与业务引擎数据失真及核心 BUG 修复回归测试套件。

覆盖清单（W1-02 / W1-05 / W1-06 / W1-07 / W1-08 / W1-09 / W1-11 / W1-12 / W1-13 /
W1-14 / W1-15 / W1-16 / W1-17 / W1-18 / W1-20 / W1-21 / W4-03 / W4-06 / W4-08）：
- 午休终盘防锁（short_term / sentiment_reconciler）
- ERP 历史不倒填今日国债收益率（macro_timing）
- 交割周主力连续合约移仓顺延 & ETF 份额 verified_only（macro_timing）
- trade_advisor 基准指数显式关键字调用与异常隔离
- backtest 早盘闸门与估值快照严格滞后 1 日无未来函数
- options_derivatives 公开两融方法与 QVIX 日变化字段 + automation 全局冷却行不重复写 MARKET
- intraday_strategy 盘后回放去除多余 adjust 参数
- trend_sides 分周期 MA 门槛分母 & 24 股降级池禁止覆盖数据湖
- short_term 缓存不就地篡改 & 透传 exclude_st、异动红线日期对齐与 off-by-one、试盘价跨日隔离、N/C 新股剔除
- etf_national 14:00 前尾盘放量守卫
- risk_radar 换手率为 None 不崩溃
- workbench_hub forward_days < 10 严格无 NaN 且可 JSON 序列化
- screener 盘中 spot 融合、RSI14 零跌幅区分 50/100、真实 rs_excess_20d
- portfolio_analytics 全量重演后再切片 & 扣费 pnl_pct & t_sell 摊薄成本
- news_catalyst 首屏快讯陈旧超过 10 分钟同步刷新
"""

from __future__ import annotations

import asyncio
import json
import sys
import types
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import polars as pl
import pytest
from execution_fixtures import synthetic_execution
from sqlalchemy import select

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.engines.automation import AutomationAlertEngine
from app.engines.backtest import PortfolioBacktestEngine
from app.engines.etf_national import NationalEtfEngine
from app.engines.intraday_strategy import IntradayStrategyEngine
from app.engines.macro_timing import MacroTimingEngine, _days_to_cffex_settlement
from app.engines.news_catalyst import NewsCatalystEngine
from app.engines.options_derivatives import OptionsDerivativesEngine
from app.engines.portfolio_analytics import PortfolioAnalyticsEngine
from app.engines.risk_radar import RiskRadarEngine
from app.engines.screener import ScreenerEngine
from app.engines.sentiment_reconciler import ensure_sentiment_history_fresh
from app.engines.short_term import ShortTermEngine
from app.engines.trade_advisor import TradeAdvisorEngine
from app.engines.trend_sides import TrendAndSidesEngine
from app.engines.workbench_hub import match_history_rhymes
from app.providers.base import QuoteSnapshot
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import AlertRule, IntradaySignalLog, NewsArticle, TradeExecution


def _make_lake(tmp_path: Path) -> MarketDataLake:
    return MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")


async def _make_db(tmp_path: Path) -> DatabaseManager:
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    await db.initialize()
    return db


def _trade_dates(start: date, count: int) -> list[date]:
    out: list[date] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur)
        cur += timedelta(days=1)
    return out


def _make_bars_df(
    symbol: str,
    dates: list[date],
    closes: list[float],
    *,
    opens: list[float] | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
    volume: float = 1_000_000.0,
) -> pl.DataFrame:
    n = len(dates)
    o_vals = opens if opens is not None else [c * 0.995 for c in closes]
    h_vals = highs if highs is not None else [max(o, c) * 1.01 for o, c in zip(o_vals, closes, strict=False)]
    l_vals = lows if lows is not None else [min(o, c) * 0.99 for o, c in zip(o_vals, closes, strict=False)]
    return pl.DataFrame(
        {
            "symbol": [symbol] * n,
            "trade_date": dates,
            "open": o_vals,
            "high": h_vals,
            "low": l_vals,
            "close": closes,
            "volume": [volume] * n,
            "amount": [c * volume for c in closes],
            "pct_chg": [
                round((closes[i] / closes[i - 1] - 1.0) * 100.0, 2) if i > 0 else 0.0
                for i in range(n)
            ],
            "turnover_rate": [2.5] * n,
        }
    )


def _seed_lake_bars(
    lake: MarketDataLake,
    symbol: str,
    dates: list[date],
    closes: list[float],
    *,
    is_index: bool = False,
    volume: float = 1_000_000.0,
) -> None:
    rows: list[dict[str, Any]] = []
    for i, (d, c) in enumerate(zip(dates, closes, strict=False)):
        prev = closes[i - 1] if i > 0 else c
        rows.append(
            {
                "symbol": symbol,
                "trade_date": d,
                "open": round(c * 0.998, 3),
                "high": round(c * 1.015, 3),
                "low": round(c * 0.985, 3),
                "close": round(c, 3),
                "volume": volume,
                "amount": round(c * volume, 2),
                "pct_chg": round((c / prev - 1.0) * 100.0, 2) if i > 0 and prev > 0 else 0.0,
                "turnover_rate": 2.5,
                "adj_factor": 1.0,
            }
        )
    lake.upsert_daily_bars(rows, is_index=is_index)


class _StubRouter:
    def __init__(
        self,
        quotes: dict[str, QuoteSnapshot] | None = None,
        period_bars: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        self._quotes = quotes or {}
        self._period_bars = period_bars or {}

    async def fetch_spot_quotes(self, symbols: list[str]) -> tuple[list[QuoteSnapshot], str]:
        return [self._quotes[s] for s in symbols if s in self._quotes], "stub"

    async def fetch_period_bars(
        self, symbol: str, period: str = "30m", count: int = 180, adjust: str = "qfq"
    ) -> tuple[list[dict[str, Any]], str]:
        return list(self._period_bars.get(symbol, [])), "stub"

    def get_provider(self, name: str) -> Any:
        return None


# ---------------------------------------------------------------------------
# 1. W1-02: 午休不锁死终盘情绪（short_term & sentiment_reconciler）
# ---------------------------------------------------------------------------


def test_w1_02_lunch_break_does_not_lock_eod_sentiment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lake = _make_lake(tmp_path)
    try:
        engine = ShortTermEngine(
            router=_StubRouter(),
            lake=lake,
            db=SimpleNamespace(),  # type: ignore[arg-type]
            cache=MemoryTTLCache(),
            notifier=SimpleNamespace(),  # type: ignore[arg-type]
        )
        eff_day = date(2026, 6, 10)  # 周三
        monkeypatch.setattr(trading_calendar, "effective_data_trading_day", lambda now=None: eff_day)
        monkeypatch.setattr(trading_calendar, "get_session", lambda now=None: MarketSession.LUNCH_BREAK)
        monkeypatch.setattr(trading_calendar, "is_market_live", lambda now=None: False)
        monkeypatch.setattr(trading_calendar, "is_post_close_of_day", lambda now=None: False)

        # 午休写入应为 live_intraday，而不是 live_eod
        engine._persist_and_load_real_sentiment_history(
            today_score=55.0,
            today_stage="温和修复",
            zt_cnt=32,
            dt_cnt=4,
            broken_rate=18.0,
            max_board=4,
            prev_zt_premium=1.2,
            promo_rate=25.0,
            up_ratio=62.0,
            total_amt_yi=9500.0,
            sh_pct=0.4,
        )
        row_lunch = lake.get_sentiment_by_date(eff_day)
        assert row_lunch is not None
        assert row_lunch["source"] == "live_intraday"
        assert row_lunch["limit_up_count"] == 32

        # 午后开盘再次更新，不应被锁死
        monkeypatch.setattr(trading_calendar, "get_session", lambda now=None: MarketSession.AFTERNOON)
        monkeypatch.setattr(trading_calendar, "is_market_live", lambda now=None: True)
        engine._persist_and_load_real_sentiment_history(
            today_score=72.0,
            today_stage="强势发酵",
            zt_cnt=68,
            dt_cnt=2,
            broken_rate=12.0,
            max_board=6,
            prev_zt_premium=2.8,
            promo_rate=38.0,
            up_ratio=78.0,
            total_amt_yi=16500.0,
            sh_pct=1.1,
        )
        row_pm = lake.get_sentiment_by_date(eff_day)
        assert row_pm is not None
        assert row_pm["source"] == "live_intraday"
        assert row_pm["limit_up_count"] == 68

        # 盘后收盘写入才应落为 live_eod
        monkeypatch.setattr(trading_calendar, "get_session", lambda now=None: MarketSession.POST_MARKET)
        monkeypatch.setattr(trading_calendar, "is_market_live", lambda now=None: False)
        monkeypatch.setattr(trading_calendar, "is_post_close_of_day", lambda now=None: True)
        engine._persist_and_load_real_sentiment_history(
            today_score=74.0,
            today_stage="强势发酵",
            zt_cnt=75,
            dt_cnt=2,
            broken_rate=11.0,
            max_board=6,
            prev_zt_premium=3.0,
            promo_rate=40.0,
            up_ratio=80.0,
            total_amt_yi=18200.0,
            sh_pct=1.25,
        )
        row_eod = lake.get_sentiment_by_date(eff_day)
        assert row_eod is not None
        assert row_eod["source"] == "live_eod"
        assert row_eod["limit_up_count"] == 75
    finally:
        lake.close()


@pytest.mark.asyncio
async def test_w1_02_reconciler_skips_today_during_lunch_break(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lake = _make_lake(tmp_path)
    try:
        d1, d2 = date(2026, 6, 9), date(2026, 6, 10)
        _seed_lake_bars(lake, "000001.SH", [d1, d2], [3000.0, 3020.0], is_index=True)
        # 昨日已 official_eod，今日仅 live_intraday
        lake.upsert_sentiment_daily(
            [
                {
                    "trade_date": d1,
                    "score": 60.0,
                    "stage": "震荡",
                    "limit_up_count": 40,
                    "limit_down_count": 5,
                    "broken_board_rate": 20.0,
                    "max_continuous": 4,
                    "prev_zt_premium": 1.0,
                    "promotion_rate": 25.0,
                    "up_ratio": 55.0,
                    "total_amount_yi": 10000.0,
                    "index_pct_chg": 0.2,
                    "source": "official_eod",
                },
                {
                    "trade_date": d2,
                    "score": 55.0,
                    "stage": "午休半日",
                    "limit_up_count": 20,
                    "limit_down_count": 3,
                    "broken_board_rate": 15.0,
                    "max_continuous": 3,
                    "prev_zt_premium": 0.5,
                    "promotion_rate": 20.0,
                    "up_ratio": 50.0,
                    "total_amount_yi": 5000.0,
                    "index_pct_chg": 0.1,
                    "source": "live_intraday",
                },
            ]
        )

        called = False

        async def _fake_reconcile(*args: Any, **kwargs: Any) -> dict[str, Any]:
            nonlocal called
            called = True
            return {}

        monkeypatch.setattr("app.engines.sentiment_reconciler.reconcile_sentiment_history", _fake_reconcile)
        monkeypatch.setattr(trading_calendar, "today_cn", lambda now=None: d2)
        monkeypatch.setattr(trading_calendar, "is_market_live", lambda now=None: False)
        monkeypatch.setattr(trading_calendar, "is_post_close_of_day", lambda now=None: False)

        container = SimpleNamespace(lake=lake, cache=MemoryTTLCache())
        await ensure_sentiment_history_fresh(container)  # type: ignore[arg-type]
        assert called is False, "午休时段不应把今日未终盘行误判为已收盘触发官方对账"
    finally:
        lake.close()


# ---------------------------------------------------------------------------
# 2. W1-05: ERP 不倒填今日低国债收益率至前 4 年历史
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w1_05_erp_does_not_backfill_today_bond_yield(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lake = _make_lake(tmp_path)
    try:
        # 构造跨越 3 年的 PE 数据，但国债收益率仅覆盖最近 3 天
        today = date.today()
        old_d1 = (today - timedelta(days=900)).isoformat()
        old_d2 = (today - timedelta(days=500)).isoformat()
        b_d1 = (today - timedelta(days=6)).isoformat()
        b_d2_gap = (today - timedelta(days=4)).isoformat()  # 缺失债券，应用 b_d1 ffill
        b_d3 = (today - timedelta(days=1)).isoformat()

        fake_ak = types.ModuleType("akshare")
        fake_ak.bond_zh_us_yield_em = lambda start_date="": pd.DataFrame(  # type: ignore[attr-defined]
            [
                {"日期": b_d1, "中国国债收益率10年": 2.40, "美国国债收益率10年": 4.20},
                {"日期": b_d3, "中国国债收益率10年": 1.70, "美国国债收益率10年": 4.10},
            ]
        )
        fake_ak.stock_index_pe_lg = lambda symbol="沪深300": pd.DataFrame(  # type: ignore[attr-defined]
            [
                {"日期": old_d1, "滚动市盈率": 12.5},
                {"日期": old_d2, "滚动市盈率": 12.0},
                {"日期": b_d1, "滚动市盈率": 12.5},
                {"日期": b_d2_gap, "滚动市盈率": 12.5},
                {"日期": b_d3, "滚动市盈率": 12.5},
            ]
        )
        monkeypatch.setitem(sys.modules, "akshare", fake_ak)

        engine = MacroTimingEngine(router=_StubRouter(), lake=lake, cache=MemoryTTLCache())
        res = await engine._compute_erp_valuation()
        assert res["data_status"] == "live"

        hist = {str(r["trade_date"])[:10]: r for r in lake.get_macro_pe_history(limit=100)}
        # 早于 first_bond_dt (b_d1) 的历史日期严禁倒填今日 1.70%
        assert hist[old_d1]["cn10y_yield"] is None
        assert hist[old_d1]["erp_pct"] is None
        assert hist[old_d2]["cn10y_yield"] is None
        assert hist[old_d2]["erp_pct"] is None
        # b_d2_gap 必须使用前向填充 b_d1=2.40（而不是未来今日值 1.70）
        assert hist[b_d2_gap]["cn10y_yield"] == pytest.approx(2.40, abs=1e-4)
        assert hist[b_d2_gap]["erp_pct"] == pytest.approx(100.0 / 12.5 - 2.40, abs=1e-3)
        # 最新日 b_d3 使用 1.70
        assert hist[b_d3]["cn10y_yield"] == pytest.approx(1.70, abs=1e-4)
    finally:
        lake.close()


# ---------------------------------------------------------------------------
# 3. W1-06: trade_advisor 基准指数显式关键字调用与异常隔离
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w1_06_trade_advisor_quant_risk_kwargs_and_isolation(tmp_path: Path) -> None:
    lake = _make_lake(tmp_path)
    try:
        dates = _trade_dates(date(2025, 1, 2), 80)
        c_bench = [3800.0 + i * 3.0 + (i % 5) * 8.0 for i in range(80)]
        c_a = [100.0 + i * 0.4 + (i % 5) * 0.9 for i in range(80)]
        c_b = [50.0 + i * 0.25 - (i % 4) * 0.5 for i in range(80)]
        _seed_lake_bars(lake, "000300.SH", dates, c_bench, is_index=True)
        _seed_lake_bars(lake, "600519.SH", dates, c_a)
        _seed_lake_bars(lake, "000858.SZ", dates, c_b)

        def _make_advisor(lake_obj: Any) -> TradeAdvisorEngine:
            return TradeAdvisorEngine(
                db=SimpleNamespace(),  # type: ignore[arg-type]
                lake=lake_obj,
                cache=MemoryTTLCache(),
                market_sync=SimpleNamespace(),
                technical_engine=SimpleNamespace(),  # type: ignore[arg-type]
                data_router=_StubRouter(),
                risk_engine=SimpleNamespace(),
                short_term_engine=SimpleNamespace(),
                intraday_engine=SimpleNamespace(),
            )

        advisor = _make_advisor(lake)
        positions = [
            {"symbol": "600519.SH", "name": "茅台", "shares": 100, "price": c_a[-1], "market_value": 100 * c_a[-1]},
            {"symbol": "000858.SZ", "name": "五粮液", "shares": 200, "price": c_b[-1], "market_value": 200 * c_b[-1]},
        ]
        res = await advisor.evaluate_portfolio_quant_risk(positions, total_capital=100_000.0)
        assert res["method"] != "insufficient_history"
        assert res["var_95_pct"] is not None
        assert res["portfolio_beta"] is not None
        assert len(res["correlation_matrix"]["symbols"]) == 2

        # 基准查询失败时不应清空 bars_map（个股相关性与 VaR 仍可正常计算）
        class _BrokenBenchLake:
            def get_daily_bars_batch(self, syms: list[str], limit_per_symbol: int = 80) -> dict[str, pl.DataFrame]:
                return lake.get_daily_bars_batch(syms, limit_per_symbol=limit_per_symbol)

            def get_daily_bars(self, *args: Any, **kwargs: Any) -> pl.DataFrame:
                raise RuntimeError("benchmark down")

        advisor_broken = _make_advisor(_BrokenBenchLake())
        res_iso = await advisor_broken.evaluate_portfolio_quant_risk(positions, total_capital=100_000.0)
        assert res_iso["method"] != "insufficient_history"
        assert res_iso["var_95_pct"] is not None
        assert len(res_iso["correlation_matrix"]["symbols"]) == 2
    finally:
        lake.close()


# ---------------------------------------------------------------------------
# 4. W1-07: backtest 开盘闸门与估值快照严格滞后 1 日无未来函数
# ---------------------------------------------------------------------------


def test_w1_07_backtest_no_lookahead_on_market_gate_and_val() -> None:
    engine = PortfolioBacktestEngine(lake=None, screener=None)  # type: ignore[arg-type]
    dates = [f"2026-01-{d:02d}" for d in range(1, 16)]
    # 构造场景：
    # - 第 0 日（2026-01-01）收盘通过闸门（bench_gate_allow[d0]=True），生成 pending_buys=[600519.SH]
    # - 第 1 日（2026-01-02）大盘收盘暴跌导致 bench_gate_allow[d1]=False
    # 无未来函数时，d1 早盘开盘必须按 prev_td=d0 的 gate=True 成交买入，不能偷看 d1 收盘取消交易！
    closes = [100.0] * 15
    opens = [100.0] * 15
    highs = [101.0] * 15
    lows = [99.0] * 15
    stock_series = {
        "600519.SH": {
            "dates": dates,
            "date_idx": {d: i for i, d in enumerate(dates)},
            "opens": opens,
            "highs": highs,
            "lows": lows,
            "closes": closes,
            "execution": synthetic_execution(dates, opens, highs, lows, closes),
            "vols": [1e6] * 15,
        }
    }
    bench_gate_allow = {d: (i == 0) for i, d in enumerate(dates)}
    # d1 当日新增 ST 标记，但 d0 收盘时非 ST；d1 开盘时应查 prev_td=d0，不偷看 d1 的 ST
    val_hist_map = {
        "600519.SH": [
            (dates[0], {"is_st": False}),
            (dates[1], {"is_st": True}),
        ]
    }
    ctx = {
        "strategy_id": "test_strat",
        "strategy_name": "测试策略",
        "strategy_source": "builtin",
        "timeline": dates,
        "stock_series": stock_series,
        "bench_close_map": {d: 3500.0 for d in dates},
        "bench_regime_map": {d: "强势上行" if i == 0 else "弱势回调" for i, d in enumerate(dates)},
        "bench_gate_allow": bench_gate_allow,
        "val_hist_map": val_hist_map,
        "val_dates_map": {"600519.SH": [dates[0], dates[1]]},
        "flow_hist_map": {},
        "daily_candidates": {dates[0]: [("600519.SH", 90.0)]},
    }
    res = engine._simulate_slice(
        ctx=ctx,
        timeline=dates,
        initial_capital=100_000.0,
        max_positions=2,
        max_hold_days=3,
        stop_loss_pct=-8.0,
        trailing_trigger_pct=10.0,
        trailing_drawdown_pct=5.0,
        slippage_bps=0.0,
        use_market_gate=True,
        exit_indicator_rule="none",
    )
    assert len(res["trades"]) == 1, "d1 早盘必须按 d0 闸门成交，不能偷看 d1 收盘取消交易"
    assert res["trades"][0]["entry_date"] == dates[1]
    assert res["trades"][0]["entry_regime"] == "强势上行"


# ---------------------------------------------------------------------------
# 5. W1-08 & W4-08: options_derivatives 方法/字段 & automation 全局冷却去重
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w1_08_and_w4_08_options_and_automation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lake = _make_lake(tmp_path)
    db = await _make_db(tmp_path)
    try:
        d1, d2 = date(2026, 6, 9), date(2026, 6, 10)
        lake.upsert_option_daily_stats(
            [
                {
                    "underlying": "510300.SH",
                    "trade_date": d1,
                    "name": "300ETF",
                    "exchange": "SSE",
                    "contract_count": 80,
                    "total_volume": 100000,
                    "call_volume": 55000,
                    "put_volume": 45000,
                    "volume_pcr": 81.8,
                    "total_oi": 200000,
                    "call_oi": 100000,
                    "put_oi": 100000,
                    "oi_pcr": 100.0,
                    "total_amount_wan": 5000.0,
                    "qvix": 20.0,
                },
                {
                    "underlying": "510300.SH",
                    "trade_date": d2,
                    "name": "300ETF",
                    "exchange": "SSE",
                    "contract_count": 80,
                    "total_volume": 120000,
                    "call_volume": 60000,
                    "put_volume": 60000,
                    "volume_pcr": 100.0,
                    "total_oi": 220000,
                    "call_oi": 100000,
                    "put_oi": 120000,
                    "oi_pcr": 120.0,
                    "total_amount_wan": 6000.0,
                    "qvix": 23.0,
                },
            ]
        )

        opt_engine = OptionsDerivativesEngine(
            router=_StubRouter(),
            lake=lake,
            cache=MemoryTTLCache(),
        )

        async def _fake_margin(sym: str, limit: int = 20) -> list[dict[str, Any]]:
            return [
                {"trade_date": "2026-06-09", "rz_net_buy_wan": 1200.0},
                {"trade_date": "2026-06-10", "rz_net_buy_wan": 6500.0},
            ]

        monkeypatch.setattr(opt_engine, "_fetch_stock_margin_history", _fake_margin)
        m_res = await opt_engine.fetch_stock_margin_history("600519.SH", limit=3)
        assert isinstance(m_res, dict)
        assert len(m_res["items"]) == 2
        assert m_res["latest"]["rz_net_buy_wan"] == 6500.0

        pulse = await opt_engine.get_intraday_derivatives_pulse()
        assert pulse["qvix_value"] == pytest.approx(23.0)
        assert pulse["qvix_chg_pct"] == pytest.approx(15.0)

        # W4-08：automation 冷却更新使用 symbol="*"，不写入重复 MARKET 行，且 list_alert_rules 自动去重遗留 MARKET 行
        auto = AutomationAlertEngine(
            router=_StubRouter(),
            db=db,
            short_term=SimpleNamespace(),  # type: ignore[arg-type]
            national_etf=SimpleNamespace(),  # type: ignore[arg-type]
            notifier=SimpleNamespace(),  # type: ignore[arg-type]
            options_engine=opt_engine,
        )
        await auto._ensure_builtin_alert_rules()
        # 模拟旧库遗留的重复 MARKET 行
        async with db.session() as sess:
            sess.add(
                AlertRule(
                    symbol="MARKET",
                    rule_type="market_systemic_risk",
                    threshold=40.0,
                    enabled=True,
                    cooldown_minutes=30,
                    last_triggered_at=datetime(2026, 6, 10, 5, 0, tzinfo=UTC),
                    note="legacy",
                )
            )

        listed = await auto.list_alert_rules()
        sys_rows = [r for r in listed if r["rule_type"] == "market_systemic_risk"]
        assert len(sys_rows) == 1
        assert sys_rows[0]["symbol"] == "*"

        ok_cd = await auto._check_and_mark_rule_cooldown(
            symbol="*",
            rule_type="market_systemic_risk",
            cooldown_minutes=30,
            now_utc=datetime(2026, 6, 10, 6, 0, tzinfo=UTC),
        )
        assert ok_cd is True
        async with db.read_session() as sess:
            all_sys = (
                await sess.execute(
                    select(AlertRule).where(AlertRule.rule_type == "market_systemic_risk")
                )
            ).scalars().all()
            assert sum(1 for r in all_sys if r.symbol == "*") == 1
    finally:
        await db.close()
        lake.close()


# ---------------------------------------------------------------------------
# 6. W1-09: intraday_strategy 盘后回放不传多余 adjust 参数
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w1_09_intraday_replay_loads_lake_close_without_adjust_kwarg(
    tmp_path: Path,
) -> None:
    lake = _make_lake(tmp_path)
    db = await _make_db(tmp_path)
    try:
        td = date(2026, 6, 10)
        _seed_lake_bars(lake, "600519.SH", [date(2026, 6, 9), td], [1500.0, 1560.0])
        async with db.session() as sess:
            sess.add(
                IntradaySignalLog(
                    signal_id="sig_test_1",
                    trade_date=td.isoformat(),
                    triggered_at="10:15:00",
                    strategy_id="strat_01",
                    strategy_name="测试策略",
                    symbol="600519.SH",
                    name="贵州茅台",
                    trigger_price=1500.0,
                    confidence_score=85.0,
                    reasons_json="[]",
                )
            )
        engine = IntradayStrategyEngine(
            router=_StubRouter(),  # type: ignore[arg-type]
            lake=lake,
            cache=MemoryTTLCache(),
            db=db,
            universe_engine=SimpleNamespace(),  # type: ignore[arg-type]
            short_term_engine=SimpleNamespace(),  # type: ignore[arg-type]
            macro_engine=SimpleNamespace(),  # type: ignore[arg-type]
            risk_engine=SimpleNamespace(),  # type: ignore[arg-type]
        )
        # 故意不给 quote_map，强制依赖 DuckDB 历史收盘价回补
        timeline, used_td = await engine._load_post_market_replay(
            td_str=td.isoformat(), quote_map={}
        )
        assert used_td == td.isoformat()
        assert len(timeline) == 1
        assert timeline[0]["close_price"] == pytest.approx(1560.0)
        assert timeline[0]["post_trigger_pnl_pct"] == pytest.approx(4.0)
    finally:
        await db.close()
        lake.close()


# ---------------------------------------------------------------------------
# 7. W1-11: trend_sides 分周期 MA 分母 & 降级池禁止覆盖持久化宽度表
# ---------------------------------------------------------------------------


def test_w1_11_trend_sides_per_ma_denominator_and_no_fallback_persist(tmp_path: Path) -> None:
    lake = _make_lake(tmp_path)
    try:
        engine = TrendAndSidesEngine(
            router=_StubRouter(),
            lake=lake,
            market_sync=SimpleNamespace(),  # type: ignore[arg-type]
            technical_engine=SimpleNamespace(),  # type: ignore[arg-type]
            cache=MemoryTTLCache(),
        )
        dates_long = _trade_dates(date(2025, 1, 2), 240)
        dates_short = dates_long[-40:]
        # 长标的（240 根）：持续走低，末日低于 MA20/60/120/250
        df_long = _make_bars_df("600001.SH", dates_long, [200.0 - i * 0.3 for i in range(240)])
        # 短标的（仅 40 根）：持续走高，末日高于 MA20，但不满 50/100/200 根，严禁污染 MA60/120/250
        df_short = _make_bars_df("600002.SH", dates_short, [10.0 + i * 0.2 for i in range(40)])

        latest, history = engine._compute_market_breadth([df_long, df_short], persist=False)
        assert len(history) > 0
        # 末日：MA20 两者均合格 -> 1/2 = 50%；MA60/120/250 仅 df_long 合格且低于均线 -> 0/1 = 0.0%
        assert latest["pct_above_ma20"] == pytest.approx(50.0)
        assert latest["pct_above_ma60"] == pytest.approx(0.0)
        assert latest["pct_above_ma120"] == pytest.approx(0.0)
        assert latest["pct_above_ma250"] == pytest.approx(0.0)
        # persist=False（如 24 股降级池或盘中）不得覆盖 DuckDB
        assert lake.get_market_breadth_history(limit=30) == []

        # 全为 40 根短样本时，MA60/120/250 必须为 None 而非伪值
        latest_short, _ = engine._compute_market_breadth([df_short], persist=False)
        assert latest_short["pct_above_ma20"] == pytest.approx(100.0)
        assert latest_short["pct_above_ma60"] is None
        assert latest_short["pct_above_ma120"] is None
        assert latest_short["pct_above_ma250"] is None
    finally:
        lake.close()


# ---------------------------------------------------------------------------
# 8, 9, 15, 17. short_term: W1-12 缓存不篡改 / W1-13 异动红线对齐 / W1-20 跨日试盘 / W4-03 N股剔除
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w1_12_short_term_does_not_mutate_shared_breadth_cache(tmp_path: Path) -> None:
    lake = _make_lake(tmp_path)
    db = await _make_db(tmp_path)
    try:
        shared_dist = {
            "sample_count": 100,
            "up_ratio": 55.0,
            "big_drawdown_count": 3,
            "limit_up_count": 10,
            "broken_board_count": 2,
            "limit_down_count": 1,
            "buckets": [
                {"label": "涨停", "count": 10},
                {"label": ">7%", "count": 15},
                {"label": "跌停", "count": 1},
                {"label": "<-7%", "count": 8},
            ],
        }
        seen_exclude_st: list[bool] = []

        class _StubUniverse:
            async def get_market_snapshot(self, **kwargs: Any) -> tuple[list[QuoteSnapshot], str]:
                return [], "stub"

            async def get_name_and_industry_maps(self) -> tuple[dict[str, str], dict[str, str]]:
                return {}, {}

            async def get_market_breadth_distribution(self, *, exclude_st: bool = True) -> dict[str, Any]:
                seen_exclude_st.append(exclude_st)
                return shared_dist

        engine = ShortTermEngine(
            router=_StubRouter(),
            lake=lake,
            db=db,
            cache=MemoryTTLCache(),
            notifier=SimpleNamespace(),  # type: ignore[arg-type]
            universe_engine=_StubUniverse(),  # type: ignore[arg-type]
        )
        # 模拟东财/扶摇四池为空而涨停池为 0，触发 lu_diff = -10
        await engine.get_sentiment_and_ladder(exclude_st=False)
        await engine.get_sentiment_and_ladder(exclude_st=True)

        assert seen_exclude_st == [False, True]
        # 共享缓存对象必须纹丝不动
        assert shared_dist["limit_up_count"] == 10
        assert shared_dist["buckets"][1]["count"] == 15
    finally:
        await db.close()
        lake.close()


@pytest.mark.asyncio
async def test_w1_13_regulatory_redlines_date_aligned_off_by_one_and_live_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lake = _make_lake(tmp_path)
    try:
        # 构造 12 个交易日（含今日 d11），其中个股在 d8 停牌 1 天（缺 d8），基准指数不缺
        dates = _trade_dates(date(2026, 6, 1), 12)
        today_d = dates[-1]
        prev_d = dates[-2]
        monkeypatch.setattr(trading_calendar, "effective_data_trading_day", lambda now=None: today_d)
        monkeypatch.setattr(trading_calendar, "previous_trading_day", lambda d=None: prev_d)

        # 指数本地落库截至昨日 prev_d（11 根，不含今日），今日实时涨幅 +10%（从 1000 -> 1100）
        idx_hist_dates = dates[:-1]
        idx_hist_closes = [1000.0] * len(idx_hist_dates)
        idx_hist_closes[0] = 1000.0  # d0 = 1000
        idx_hist_closes[1] = 900.0   # d1 = 900（若按错下标对齐会错取 d1=900！）
        _seed_lake_bars(lake, "000001.SH", idx_hist_dates, idx_hist_closes, is_index=True)

        # 个股 600519.SH 在 d8 停牌，历史共 10 根（d0..d7, d9, d10），融合今日 d11 后共 11 根 -> [-11] 为 d0
        stk_hist_dates = [d for i, d in enumerate(dates[:-1]) if i != 8]
        stk_hist_closes = [10.0] + [12.0] * (len(stk_hist_dates) - 1)
        _seed_lake_bars(lake, "600519.SH", stk_hist_dates, stk_hist_closes)

        live_idx_quote = QuoteSnapshot(
            symbol="000001.SH",
            name="上证指数",
            price=1100.0,
            prev_close=1000.0,
            open=1000.0,
            high=1100.0,
            low=1000.0,
            volume=1e8,
            amount=1e11,
            pct_chg=10.0,
            source="dummy",
        )
        router = _StubRouter(quotes={"000001.SH": live_idx_quote})
        engine = ShortTermEngine(
            router=router,  # type: ignore[arg-type]
            lake=lake,
            db=SimpleNamespace(),  # type: ignore[arg-type]
            cache=MemoryTTLCache(),
            notifier=SimpleNamespace(),  # type: ignore[arg-type]
        )

        # 个股今日价 21.0，相对 d0=10.0 涨 +110%；基准指数从 d0=1000 到今日实时 1100 涨 +10%
        # 严格 10 日偏离应为 110% - 10% = 100.0%
        items = await engine._compute_regulatory_redlines(
            [{"symbol": "600519.SH", "name": "贵州茅台", "continuous_boards": 3, "price": 21.0}]
        )
        assert len(items) == 1
        assert items[0]["dev_10d_pct"] == pytest.approx(100.0, abs=0.05)
        assert items[0]["actual_benchmark"] == "000001.SH"
        changed = await engine._compute_regulatory_redlines(
            [{"symbol": "600519.SH", "name": "贵州茅台", "continuous_boards": 3, "price": 20.0}]
        )
        assert changed[0]["dev_10d_pct"] == pytest.approx(90.0, abs=0.05)
    finally:
        lake.close()


@pytest.mark.asyncio
async def test_w1_20_and_w4_03_trial_cache_date_isolation_and_new_stock_exclusion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lake = _make_lake(tmp_path)
    db = await _make_db(tmp_path)
    try:
        q_normal_1 = QuoteSnapshot(
            symbol="600100.SH", name="同方股份", price=10.2, prev_close=10.0, open=10.2,
            high=10.2, low=10.0, volume=1e6, amount=1e7, pct_chg=2.0, source="stub",
        )
        q_normal_2 = QuoteSnapshot(
            symbol="600101.SH", name="明星电力", price=10.4, prev_close=10.0, open=10.4,
            high=10.4, low=10.0, volume=1e6, amount=1e7, pct_chg=4.0, source="stub",
        )
        q_new_ipo = QuoteSnapshot(
            symbol="301999.SZ", name="N猎奇智能", price=46.14, prev_close=10.0, open=46.14,
            high=46.14, low=46.14, volume=1e6, amount=4.6e7, pct_chg=361.4, source="stub",
        )

        class _StubUniverse:
            async def get_market_snapshot(self, **kwargs: Any) -> tuple[list[QuoteSnapshot], str]:
                return [q_normal_1, q_normal_2, q_new_ipo], "stub"

            async def get_name_and_industry_maps(self) -> tuple[dict[str, str], dict[str, str]]:
                return (
                    {"600100.SH": "同方股份", "600101.SH": "明星电力", "301999.SZ": "N猎奇智能"},
                    {"600100.SH": "专用设备", "600101.SH": "专用设备", "301999.SZ": "专用设备"},
                )

        engine = ShortTermEngine(
            router=_StubRouter(),
            lake=lake,
            db=db,
            cache=MemoryTTLCache(),
            notifier=SimpleNamespace(),  # type: ignore[arg-type]
            universe_engine=_StubUniverse(),  # type: ignore[arg-type]
        )
        # 注入昨日 2026-06-09 的试盘缓存，验证今日 2026-06-10 不会泄漏使用
        engine._trial_auction_cache[("2026-06-09", "600100.SH")] = QuoteSnapshot(
            symbol="600100.SH", name="同方股份", price=10.9, prev_close=10.0, open=10.9,
            high=10.9, low=10.9, volume=1e5, amount=1e6, pct_chg=9.0, source="stub",
        )

        now_dt = datetime(2026, 6, 10, 9, 26, 0, tzinfo=CN_TZ)
        res = await engine.get_auction_analysis(now=now_dt)

        # W1-20：昨日试盘价未泄漏至今日
        row_100 = next(x for x in res["tabs"]["volume_burst"] if x["symbol"] == "600100.SH")
        assert row_100["trial_pct_0919"] is None

        # W4-03：N猎奇智能 (+361.4%) 已从专用设备板块与全池 benchmark 剔除
        sec = next(s for s in res["sectors"] if s["theme"] == "专用设备")
        assert sec["stock_count"] == 2
        assert sec["avg_open_pct"] == pytest.approx(3.0, abs=0.05)
        assert sec["leader_name"] == "明星电力"
        assert res["benchmark"]["avg_open_pct"] == pytest.approx(3.0, abs=0.05)
    finally:
        await db.close()
        lake.close()


# ---------------------------------------------------------------------------
# 10. W1-14: 交割周主力连续合约移仓顺延 & ETF verified_only=True
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w1_14_settlement_roll_and_etf_verified_only(tmp_path: Path) -> None:
    # 2026-07 第三个周五是 2026-07-17（交易日）；主力连续合约在周三 2026-07-15（距交割 2 天）应顺延至 2026-08-21
    settle_wed, rem_wed = _days_to_cffex_settlement(date(2026, 7, 15), roll_delivery_week=True)
    assert settle_wed == date(2026, 8, 21)
    assert rem_wed == 37

    # 周一 2026-07-13（距交割 4 天）仍用当月交割日 2026-07-17
    settle_mon, rem_mon = _days_to_cffex_settlement(date(2026, 7, 13), roll_delivery_week=True)
    assert settle_mon == date(2026, 7, 17)
    assert rem_mon == 4

    # 验证 get_five_dim_cycle_resonance 传递 verified_only=True
    verified_calls: list[bool] = []

    class _SpyLake:
        def get_market_breadth_history(self, limit: int = 5) -> list[dict[str, Any]]:
            return []

        def get_option_daily_stats_by_date(self) -> tuple[str | None, list[dict[str, Any]]]:
            return None, []

        def get_cffex_net_history(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            return []

        def get_etf_share_history(self, sym: str, limit: int = 5, *, verified_only: bool = False) -> list[dict[str, Any]]:
            verified_calls.append(verified_only)
            return []

        def get_macro_pe_history(self, limit: int = 250) -> list[dict[str, Any]]:
            return []

    engine = MacroTimingEngine(router=_StubRouter(), lake=_SpyLake(), cache=MemoryTTLCache())  # type: ignore[arg-type]
    await engine.get_five_dim_cycle_resonance()
    assert verified_calls and all(verified_calls)


# ---------------------------------------------------------------------------
# 11. W1-15: 尾盘放量 14:00 前返回 1.0，14:00 后严格校验当日日期
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w1_15_late_session_surge_time_and_date_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lake = _make_lake(tmp_path)
    try:
        # 昨日尾盘放量 5x，今日尚未到 14:00
        bars = [
            {"time": "2026-06-05 14:30", "amount": 100.0},
            {"time": "2026-06-08 14:30", "amount": 100.0},
            {"time": "2026-06-09 14:30", "amount": 500.0},
        ]
        router = _StubRouter(period_bars={"510300.SH": bars})
        engine = NationalEtfEngine(
            router=router,  # type: ignore[arg-type]
            lake=lake,
            market_sync=SimpleNamespace(),  # type: ignore[arg-type]
            cache=MemoryTTLCache(),
        )

        # 交易日 10:30（<14:00）必须返回 1.0
        class _MorningDatetime(datetime):
            @classmethod
            def now(cls, tz: Any = None) -> datetime:
                return datetime(2026, 6, 10, 10, 30, 0, tzinfo=CN_TZ)

        monkeypatch.setattr("app.engines.etf_national.datetime", _MorningDatetime)
        res_am = await engine._compute_late_session_surge(["510300.SH"])
        assert res_am["510300.SH"] == 1.0

        # 交易日 14:35，但 30m K 线最新日期仍是昨日 2026-06-09 -> 必须返回 1.0
        class _AfternoonDatetime(datetime):
            @classmethod
            def now(cls, tz: Any = None) -> datetime:
                return datetime(2026, 6, 10, 14, 35, 0, tzinfo=CN_TZ)

        monkeypatch.setattr("app.engines.etf_national.datetime", _AfternoonDatetime)
        res_pm_stale = await engine._compute_late_session_surge(["510300.SH"])
        assert res_pm_stale["510300.SH"] == 1.0
    finally:
        lake.close()


# ---------------------------------------------------------------------------
# 12. W1-16: risk_radar 换手率为 None 时不抛 TypeError
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w1_16_risk_radar_none_turnover_no_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lake = _make_lake(tmp_path)
    db = await _make_db(tmp_path)
    try:
        q = QuoteSnapshot(
            symbol="600519.SH",
            name="贵州茅台",
            price=1400.0,
            prev_close=1550.0,
            open=1500.0,
            high=1505.0,
            low=1395.0,
            volume=1e6,
            amount=1.4e9,
            pct_chg=-9.68,
            turnover_rate=None,
            source="dummy",
        )
        engine = RiskRadarEngine(
            router=_StubRouter(quotes={"600519.SH": q}),  # type: ignore[arg-type]
            lake=lake,
            db=db,
            cache=MemoryTTLCache(),
        )

        async def _empty_anns(*args: Any, **kwargs: Any) -> tuple[list[dict[str, Any]], str]:
            return [], "live"

        async def _empty_struct(*args: Any, **kwargs: Any) -> dict[str, Any]:
            return {}

        monkeypatch.setattr(engine, "fetch_cninfo_announcements", _empty_anns)
        monkeypatch.setattr(engine, "_fetch_structural_risk_profile", _empty_struct)
        res = await engine.scan_stock_risk("600519.SH", spot=q)
        assert res["risk_level"] in ("green", "yellow", "red")
    finally:
        await db.close()
        lake.close()


# ---------------------------------------------------------------------------
# 13. W1-17: workbench_hub forward_days < 10 不产生 NaN 且 JSON 可序列化
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w1_17_history_rhymes_forward_days_lt_10_no_nan(tmp_path: Path) -> None:
    lake = _make_lake(tmp_path)
    db = await _make_db(tmp_path)
    try:
        dates = _trade_dates(date(2025, 1, 2), 120)
        # 构造强周期相似波形确保能匹配到相似窗口
        pattern = [10.0 + (i % 15) * 0.4 for i in range(120)]
        _seed_lake_bars(lake, "600519.SH", dates, pattern)
        df = lake.get_daily_bars("600519.SH", limit=120)

        class _StubMarketSync:
            async def ensure_daily_bars(self, sym: str, **kwargs: Any) -> tuple[pl.DataFrame, str]:
                return df, "lake"

        container = SimpleNamespace(
            lake=lake,
            db=db,
            cache=MemoryTTLCache(),
            market_sync=_StubMarketSync(),
        )
        res = await match_history_rhymes(
            container,  # type: ignore[arg-type]
            "600519.SH",
            window=15,
            forward_days=6,
            top_k=5,
        )
        assert res["available"] is True
        assert res["stats"]["win_rate_t10_pct"] is None
        assert res["stats"]["median_t10_pct"] is None
        assert res["stats"]["win_rate_t5_pct"] is not None
        # allow_nan=False 严格验证不存在 NaN
        serialized = json.dumps(res, allow_nan=False)
        assert "NaN" not in serialized
    finally:
        await db.close()
        lake.close()


# ---------------------------------------------------------------------------
# 14. W1-18: screener 盘中 spot 融合、RSI14 零跌幅守卫、真实 rs_excess_20d
# ---------------------------------------------------------------------------


def test_w1_18_screener_spot_fusion_rsi_and_rs_excess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lake = _make_lake(tmp_path)
    try:
        engine = ScreenerEngine(
            router=_StubRouter(),
            lake=lake,
            market_sync=SimpleNamespace(),  # type: ignore[arg-type]
            technical_engine=SimpleNamespace(),  # type: ignore[arg-type]
            cache=MemoryTTLCache(),
            db=SimpleNamespace(),  # type: ignore[arg-type]
            plugin_manager=SimpleNamespace(),  # type: ignore[arg-type]
        )
        n = 30
        # 1) RSI14 零波动横盘 -> 50.0；纯连涨 -> 100.0
        flat_c = [10.0] * n
        snap_flat = engine._fast_historical_snapshot(
            "600001.SH", "横盘", "测试", flat_c, flat_c, flat_c, flat_c, [1e5] * n, [1e6] * n, [1.0] * n, n - 1
        )
        assert snap_flat["rsi14"] == 50.0

        up_c = [10.0 + i * 0.5 for i in range(n)]
        snap_up = engine._fast_historical_snapshot(
            "600002.SH", "连涨", "测试", up_c, up_c, up_c, up_c, [1e5] * n, [1e6] * n, [1.0] * n, n - 1,
            bench_ret20=10.0,
        )
        assert snap_up["rsi14"] == 100.0
        assert snap_up["rs_excess_20d"] == pytest.approx(snap_up["ret_20d"] - 10.0, abs=0.05)

        # 2) 盘中 spot 大涨融合：昨日收盘 10.0（在 MA20=10.5 下方），今日盘中拉升至 12.0 突破 MA20 与 20 日高点
        dates = _trade_dates(date(2026, 4, 1), 25)
        monkeypatch.setattr(trading_calendar, "effective_data_trading_day", lambda now=None: dates[-1] + timedelta(days=1))
        hist_closes = [11.0] * 15 + [10.0] * 10
        df = _make_bars_df("600003.SH", dates, hist_closes, highs=hist_closes, lows=hist_closes)
        spot_surge = QuoteSnapshot(
            symbol="600003.SH", name="突破股", price=12.0, prev_close=10.0, open=10.2,
            high=12.0, low=10.1, volume=5e6, amount=5.8e7, pct_chg=20.0, source="stub",
        )
        snap_live = engine._extract_factor_snapshot("600003.SH", "突破股", "测试", df, spot_surge)
        assert snap_live["above_ma20"] == 1.0
        assert snap_live["dist_high20_pct"] == pytest.approx(0.0)
    finally:
        lake.close()


# ---------------------------------------------------------------------------
# 16. W1-21: portfolio_analytics 完整重演再切片、扣费 pnl_pct 与 t_sell 摊薄成本
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w1_21_portfolio_full_replay_net_pnl_pct_and_t_sell(tmp_path: Path) -> None:
    lake = _make_lake(tmp_path)
    db = await _make_db(tmp_path)
    try:
        dates = _trade_dates(date(2026, 1, 5), 25)
        _seed_lake_bars(lake, "600519.SH", dates, [100.0] * 25)
        _seed_lake_bars(lake, "000300.SH", dates, [3500.0] * 25, is_index=True)

        # 第 0 天买入 200 股 @100（含费 20 元 -> 均价 100.1）
        # 第 20 天做 T 卖出 100 股 @110（费 50 元 -> 净赚 (110-100.1)*100 - 50 = 940 元，pnl_pct = 940 / 10010 = 9.39%）
        # 剩余 100 股做 T 摊薄成本 = (20020 - (11000 - 50)) / 100 = 90.70 元
        # 第 22 天清仓卖出 100 股 @100（费 20 元 -> 净赚 (100-90.70)*100 - 20 = 910 元）
        async with db.session() as sess:
            sess.add_all(
                [
                    TradeExecution(
                        trade_date=dates[0].isoformat(),
                        symbol="600519.SH",
                        name="贵州茅台",
                        side="buy",
                        price=100.0,
                        shares=200,
                        fee_yuan=20.0,
                        strategy_tag="趋势",
                        market_stage="上升",
                    ),
                    TradeExecution(
                        trade_date=dates[20].isoformat(),
                        symbol="600519.SH",
                        name="贵州茅台",
                        side="t_sell",
                        price=110.0,
                        shares=100,
                        fee_yuan=50.0,
                        strategy_tag="做T",
                        market_stage="上升",
                    ),
                    TradeExecution(
                        trade_date=dates[22].isoformat(),
                        symbol="600519.SH",
                        name="贵州茅台",
                        side="sell",
                        price=100.0,
                        shares=100,
                        fee_yuan=20.0,
                        strategy_tag="趋势",
                        market_stage="上升",
                    ),
                ]
            )

        class _StubRisk:
            async def get_total_capital(self) -> float:
                return 100_000.0

        engine = PortfolioAnalyticsEngine(
            db=db,
            lake=lake,
            risk_engine=_StubRisk(),
            data_router=_StubRouter(),
        )
        # 故意传入 window_days=10（小于 25），验证早期买入不会丢失且现金不虚增
        res = await engine.get_performance_analytics(window_days=10)
        assert len(res["equity_curve"]) == 10
        assert res["summary"]["closed_trades"] == 1
        # 初始资金 100_000；净现金变化 = +10950 + 9980 - 20020 = +910；最终净值严格等于 100_910（绝非漏买虚增到 120_930）
        assert res["equity_curve"][-1]["equity"] == pytest.approx(100_910.0, abs=1.0)
        assert res["summary"]["total_realized_pnl_yuan"] == pytest.approx(910.0, abs=0.5)

        # 清仓单进场价体现 t_sell 摊薄后的 90.70 元，且 pnl_pct 为扣卖费后 910 / 9070 * 100 = 10.03%（而非未扣费 10.25%）
        final_sell_diag = [t for t in res["closed_trade_diagnostics"] if t["close_date"] == dates[22].isoformat()][0]
        assert final_sell_diag["entry_price"] == pytest.approx(90.70, abs=0.02)
        assert final_sell_diag["pnl_pct"] == pytest.approx(10.03, abs=0.02)
    finally:
        await db.close()
        lake.close()


# ---------------------------------------------------------------------------
# 18. W4-06: news_catalyst 首屏陈旧超过 10 分钟同步拉新再查库返回
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w4_06_news_feed_syncs_synchronously_when_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = await _make_db(tmp_path)
    try:
        stale_ts = (datetime.now(CN_TZ) - timedelta(hours=20)).strftime("%Y-%m-%d %H:%M:%S")
        fresh_ts = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        async with db.session() as sess:
            sess.add(
                NewsArticle(
                    content_hash="old_hash_1",
                    source="财联社电报",
                    title="昨日旧快讯",
                    content="昨日收盘后消息",
                    importance="B",
                    sentiment="neutral",
                    sentiment_score=0.0,
                    symbols_json="[]",
                    themes_json="[]",
                    published_at=stale_ts,
                )
            )

        engine = NewsCatalystEngine(router=_StubRouter(), db=db, cache=MemoryTTLCache())
        sync_called = 0

        async def _fake_sync() -> int:
            nonlocal sync_called
            sync_called += 1
            async with db.session() as sess:
                sess.add(
                    NewsArticle(
                        content_hash="new_hash_1",
                        source="财联社电报",
                        title="央行宣布降准支持实体经济",
                        content="最新盘中重磅政策消息",
                        importance="S",
                        sentiment="bullish",
                        sentiment_score=0.9,
                        symbols_json="[]",
                        themes_json="[]",
                        published_at=fresh_ts,
                    )
                )
            await engine._cache.set("phase3:news_synced", True, ttl_seconds=90.0)
            return 1

        monkeypatch.setattr(engine, "sync_latest_news", _fake_sync)
        res = await engine.get_news_feed(limit=10)
        assert sync_called == 1
        assert res["items"][0]["title"] == "央行宣布降准支持实体经济"

        # 同步超时时应安全回退本地旧库不抛异常
        await engine._cache.delete("phase3:news_synced")
        async with db.session() as sess:
            row_new = await sess.scalar(select(NewsArticle).where(NewsArticle.content_hash == "new_hash_1"))
            if row_new:
                row_new.published_at = stale_ts

        async def _slow_sync() -> int:
            await asyncio.sleep(10.0)
            return 0

        monkeypatch.setattr(engine, "sync_latest_news", _slow_sync)
        res_fallback = await engine.get_news_feed(limit=10)
        assert len(res_fallback["items"]) >= 1
    finally:
        await db.close()
