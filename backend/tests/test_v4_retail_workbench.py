"""AlphaPulse V4 散户实战策略工作台全链路自动化测试套件。

覆盖范围：
1. 高阶技术指标（SuperTrend / TTM Squeeze / VCP / MFI14 / CMF20 / 威科夫量价 / 上方套牢盘 / RS 相对强度）；
2. 选股 DSL 新增 6 因子与 3 套内置策略；
3. 四维资金画像（机构趋势锁仓 / 游资接力 / 散户杠杆接盘高危）；
4. 跨市场五维周期顶底共振灯（黄金坑 vs 过热顶背离）；
5. 盘中红绿灯总闸门融入期权 Net GEX / PCR 与中金所 IM 机构净单变动；
6. 买前 6 项反冲动风控体检；
7. 模拟买卖流水账本、净值曲线 vs 沪深300、MAE/MFE 过山车与洗盘行为诊断；
8. 组合级事件驱动 A 股 T+1 策略回测实验室；
9. DuckDB 12 表数据湖健康体检与主力资金批量聚合；
10. 复合结构/衍生品预警规则 CRUD、极端预警触发与个人专属战术简报；
11. AI 工具注册中心与 MCP 清单完整性验证。
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from execution_fixtures import seed_synthetic_raw

from app.core.calendar import CN_TZ
from app.core.plugin_manager import PluginManager
from app.core.symbol import MarketBoard
from app.engines.automation import BUILTIN_STRUCTURAL_RULES, AutomationAlertEngine
from app.engines.backtest import PortfolioBacktestEngine
from app.engines.intraday_strategy import IntradayRegimeGate
from app.engines.macro_timing import MacroTimingEngine
from app.engines.options_derivatives import classify_capital_profile
from app.engines.portfolio_analytics import PortfolioAnalyticsEngine, estimate_a_share_fee
from app.engines.risk_radar import RiskRadarEngine
from app.engines.screener import BUILTIN_STRATEGIES, DSL_FIELD_CATALOG, ScreenerEngine
from app.engines.technical import TechnicalEngine
from app.engines.trade_advisor import TradeAdvisorEngine
from app.providers.base import QuoteSnapshot
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import PortfolioPosition, WatchlistItem
from app.tools.builtin import register_builtin_tools
from app.tools.registry import PAGE_TOOL_MAPPING, AlphaPulseToolRegistry


def _make_daily_df(
    days: int = 120,
    start_price: float = 20.0,
    drift: float = 0.004,
    amp: float = 0.02,
    start_date: date = date(2026, 3, 1),
    vcp_tail: bool = False,
) -> pl.DataFrame:
    rows: list[dict[str, Any]] = []
    px = start_price
    vcp_base: float | None = None
    cur = start_date
    for i in range(days):
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        if vcp_tail and i >= days - 35:
            if vcp_base is None:
                vcp_base = px
            # 末端三段波动逐级收缩 + 缩量紧贴枢纽（温和上移）
            phase = (i - (days - 35)) / 35.0
            local_amp = 0.04 * (1.0 - 0.72 * phase)
            wave = math.sin(i * 0.7) * local_amp
            px = max(5.0, vcp_base * (1.0 + 0.08 * phase + wave))
            vol = 400_000.0 * (1.1 - 0.65 * phase)
            hi = px * (1.0 + local_amp * 0.5)
            lo = px * (1.0 - local_amp * 0.5)
        else:
            wave = math.sin(i * 0.25) * amp
            px = max(3.0, px * (1.0 + drift + wave * 0.2))
            hi = px * (1.0 + amp)
            lo = px * (1.0 - amp)
            vol = 800_000.0 + (i % 7) * 50_000.0
        rows.append(
            {
                "trade_date": cur.isoformat(),
                "open": round(px * 0.996, 3),
                "high": round(hi, 3),
                "low": round(lo, 3),
                "close": round(px, 3),
                "volume": round(vol, 1),
                "amount": round(vol * px, 2),
                "turnover_rate": 3.2,
            }
        )
        cur += timedelta(days=1)
    return pl.DataFrame(rows)


def test_technical_v4_indicators_and_rs() -> None:
    """验证 SuperTrend、TTM Squeeze、VCP、MFI14、CMF20、威科夫、套牢盘与 RS 相对强度全部产出。"""
    eng = TechnicalEngine(PluginManager())
    stock_df = _make_daily_df(days=120, start_price=20.0, drift=0.006, vcp_tail=True)
    bench_df = _make_daily_df(days=120, start_price=3800.0, drift=0.0005, amp=0.01)

    res = eng.analyze(
        stock_df,
        symbol="600519.SH",
        name="测试龙头",
        benchmark_df=bench_df,
        benchmark_symbol="000300.SH",
    )
    ind = res["indicators"]
    for key in (
        "supertrend",
        "supertrend_dir",
        "mfi14",
        "cmf20",
        "squeeze_on",
        "squeeze_mom",
        "rs_line",
        "rs_ma20",
    ):
        assert key in ind, f"缺少指标序列 {key}"
        assert any(v is not None for v in ind[key]), f"指标 {key} 全为空"

    assert res["vcp_analysis"] is not None
    assert "score" in res["vcp_analysis"]
    assert res["rs_summary"] is not None
    assert res["rs_summary"]["benchmark_symbol"] == "000300.SH"
    assert res["rs_summary"]["excess_60d_pct"] > 0
    assert isinstance(res["wyckoff_flags"], list)

    chip = res["chip_summary"]
    assert chip is not None
    assert "overhead_supply_pct" in chip
    assert isinstance(chip["overhead_pressure_level"], str) and chip["overhead_pressure_level"]


def test_screener_v4_dsl_catalog_and_snapshot() -> None:
    """验证 6 大新增选股因子与 3 套 V4 经典策略以及零未来函数历史快照。"""
    field_names = {f["field"] for f in DSL_FIELD_CATALOG}
    for req_field in (
        "overhead_supply_pct",
        "vcp_score",
        "squeeze_on",
        "rs_excess_20d",
        "main_net_5d_wan",
        "main_net_ratio",
    ):
        assert req_field in field_names

    strat_ids = {s["strategy_id"] for s in BUILTIN_STRATEGIES}
    assert "builtin_vcp_squeeze_breakout" in strat_ids
    assert "builtin_low_overhead_rs_leader" in strat_ids
    assert "builtin_main_accumulation_pullback" in strat_ids

    df = _make_daily_df(days=90, start_price=15.0, drift=0.005, vcp_tail=True)
    snap = ScreenerEngine._fast_historical_snapshot(
        "600519.SH",
        "测试龙头",
        "白酒",
        [float(x) for x in df["open"].to_list()],
        [float(x) for x in df["close"].to_list()],
        [float(x) for x in df["high"].to_list()],
        [float(x) for x in df["low"].to_list()],
        [float(x) for x in df["volume"].to_list()],
        [float(x) for x in df["amount"].to_list()],
        [float(x) for x in df["turnover_rate"].to_list()],
        len(df) - 1,
    )
    assert snap is not None
    assert "overhead_supply_pct" in snap
    assert "vcp_score" in snap
    assert snap["squeeze_on"] in (0.0, 1.0)


def test_four_dim_capital_profile_classification() -> None:
    """验证四维资金画像精准区分散户杠杆接盘高危、机构趋势锁仓与游资接力。"""
    baghold = classify_capital_profile(
        main_net_5d_wan=-4800.0,
        main_net_ratio=-9.2,
        margin_latest={"rz_net_buy_5d_wan": 5200.0, "rz_balance_ratio_pct": 9.5, "rq_net_sell_shares": 0.0},
        org_lhb_summary={"appearances": 0, "total_net_buy_yi": 0.0},
        turnover_rate=6.5,
    )
    assert baghold["profile_code"] == "retail_leverage_baghold"
    assert baghold["tone"] == "danger"
    assert baghold["risk_warning"]

    inst_lock = classify_capital_profile(
        main_net_5d_wan=3600.0,
        main_net_ratio=6.4,
        margin_latest={"rz_net_buy_5d_wan": 800.0, "rz_balance_ratio_pct": 3.1, "rq_net_sell_shares": 1000.0},
        org_lhb_summary={"appearances": 2, "total_net_buy_yi": 1.25},
        turnover_rate=4.2,
    )
    assert inst_lock["profile_code"] == "institution_trend_lock"
    assert inst_lock["tone"] == "ok"

    hot_money = classify_capital_profile(
        main_net_5d_wan=200.0,
        main_net_ratio=1.0,
        margin_latest=None,
        org_lhb_summary={"appearances": 1, "total_net_buy_yi": -0.1},
        turnover_rate=18.5,
        stock_pct_chg=9.9,
    )
    assert hot_money["profile_code"] == "hot_money_relay"
    assert hot_money["tone"] == "warn"


@pytest.mark.asyncio
async def test_five_dim_cycle_resonance_golden_pit_vs_top(tmp_path: Path) -> None:
    """验证五维顶底周期共振灯在冰点黄金坑与高位顶背离下分别给出准确温度与共振警示。"""
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    cache = MemoryTTLCache()
    try:
        # 场景一：极度冰点黄金坑（低宽度 + 高 PCR + 宽基净申购）
        lake.upsert_market_breadth(
            [
                {
                    "trade_date": date(2026, 11, 25),
                    "pct_above_ma20": 14.0,
                    "pct_above_ma60": 22.0,
                    "pct_above_ma120": 28.0,
                    "pct_above_ma250": 30.0,
                    "nh_count": 8,
                    "nl_count": 260,
                    "nh_nl_diff": -252,
                    "regime": "冰点超跌",
                }
            ]
        )
        lake.upsert_option_daily_stats(
            [
                {
                    "underlying": "510300.SH",
                    "trade_date": date(2026, 11, 25),
                    "name": "沪深300ETF",
                    "exchange": "SSE",
                    "contract_count": 100,
                    "total_volume": 1_000_000,
                    "call_volume": 480_000,
                    "put_volume": 520_000,
                    "volume_pcr": 108.3,
                    "total_oi": 2_000_000,
                    "call_oi": 980_000,
                    "put_oi": 1_020_000,
                    "oi_pcr": 104.1,
                    "total_amount_wan": 50000.0,
                }
            ]
        )
        lake.upsert_cffex_inst_positions(
            [
                {
                    "product": "IF",
                    "trade_date": date(2026, 11, 25),
                    "broker": "中信期货",
                    "volume": 20000,
                    "volume_chg": 500,
                    "long_oi": 80000,
                    "long_chg": 4200,
                    "short_oi": 75000,
                    "short_chg": -1800,
                    "net_oi": 5000,
                    "net_chg": 6000,
                }
            ]
        )
        lake.upsert_etf_shares(
            [
                {
                    "symbol": "510300.SH",
                    "trade_date": date(2026, 11, 20),
                    "shares": 800e8,
                    "nav": 4.0,
                    "net_flow_yuan": 40e8,
                    "close": 4.0,
                    "amount": 50e8,
                    "pct_chg": 0.2,
                    "source": "test",
                },
                {
                    "symbol": "510300.SH",
                    "trade_date": date(2026, 11, 25),
                    "shares": 840e8,
                    "nav": 4.0,
                    "net_flow_yuan": 120e8,
                    "close": 4.0,
                    "amount": 90e8,
                    "pct_chg": -0.5,
                    "source": "test",
                },
            ]
        )

        macro = MacroTimingEngine(router=None, lake=lake, cache=cache)  # type: ignore[arg-type]
        pit = await macro.get_five_dim_cycle_resonance()
        assert pit["temperature_score"] <= 35.0
        assert pit["regime_code"] in ("golden_pit", "accumulation")
        assert len(pit["dimensions"]) == 5
        assert any("冰点共振" in a or "国家队" in a for a in pit["resonance_alerts"])

        # 场景二：清空缓存切换至右侧高位顶背离（高宽度 + 低 PCR + 中金所机构大幅加空）
        await cache.clear()
        lake.upsert_market_breadth(
            [
                {
                    "trade_date": date(2026, 11, 26),
                    "pct_above_ma20": 84.0,
                    "pct_above_ma60": 78.0,
                    "pct_above_ma120": 70.0,
                    "pct_above_ma250": 65.0,
                    "nh_count": 320,
                    "nl_count": 5,
                    "nh_nl_diff": 315,
                    "regime": "主升过热",
                }
            ]
        )
        lake.upsert_option_daily_stats(
            [
                {
                    "underlying": "510300.SH",
                    "trade_date": date(2026, 11, 26),
                    "name": "沪深300ETF",
                    "exchange": "SSE",
                    "contract_count": 100,
                    "total_volume": 1_200_000,
                    "call_volume": 820_000,
                    "put_volume": 380_000,
                    "volume_pcr": 46.3,
                    "total_oi": 2_000_000,
                    "call_oi": 1_360_000,
                    "put_oi": 640_000,
                    "oi_pcr": 47.1,
                    "total_amount_wan": 60000.0,
                }
            ]
        )
        lake.upsert_cffex_inst_positions(
            [
                {
                    "product": "IF",
                    "trade_date": date(2026, 11, 26),
                    "broker": "中信期货",
                    "volume": 30000,
                    "volume_chg": 2000,
                    "long_oi": 60000,
                    "long_chg": -5000,
                    "short_oi": 90000,
                    "short_chg": 8000,
                    "net_oi": -30000,
                    "net_chg": -13000,
                }
            ]
        )
        lake.upsert_etf_shares(
            [
                {
                    "symbol": "510300.SH",
                    "trade_date": date(2026, 11, 26),
                    "shares": 760e8,
                    "nav": 4.2,
                    "net_flow_yuan": -260e8,
                    "close": 4.2,
                    "amount": 110e8,
                    "pct_chg": 2.4,
                    "source": "test",
                }
            ]
        )
        top = await macro.get_five_dim_cycle_resonance()
        assert top["temperature_score"] >= 70.0
        assert any("顶背离" in a or "亢奋" in a for a in top["resonance_alerts"])
    finally:
        lake.close()


def test_intraday_gate_derivatives_adjustment() -> None:
    """验证盘中红绿灯总闸门在负 Gamma + 中金所 IM 机构大幅加空时准确降分并输出风险提示。"""
    gate = IntradayRegimeGate()
    t_live = datetime(2026, 11, 27, 10, 30, tzinfo=CN_TZ)
    base = gate.evaluate(
        sentiment_score=65.0,
        broken_board_rate=22.0,
        limit_down_count=2,
        up_ratio=58.0,
        median_pct=0.8,
        yellow_white_diff=0.3,
        im_basis_annualized_pct=-4.0,
        now=t_live,
    )
    stressed = gate.evaluate(
        sentiment_score=65.0,
        broken_board_rate=22.0,
        limit_down_count=2,
        up_ratio=58.0,
        median_pct=0.8,
        yellow_white_diff=0.3,
        im_basis_annualized_pct=-4.0,
        option_oi_pcr=98.0,
        option_net_gex_yi=-1.35,
        cffex_im_net_chg=-4200.0,
        now=t_live,
    )
    assert stressed["factors"]["derivatives_adj"] == pytest.approx(-6.0)
    assert stressed["gate_score"] == pytest.approx(base["gate_score"] - 6.0)
    assert len(stressed["derivatives_context"]["notes"]) >= 2


@pytest.mark.asyncio
async def test_pre_trade_six_item_checklist(tmp_path: Path) -> None:
    """验证买前 6 项反冲动风控体检在散户杠杆接盘高危场景下正确亮出红灯阻断。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 't.db').as_posix()}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    cache = MemoryTTLCache()
    try:
        df = _make_daily_df(days=90, start_price=30.0, drift=0.003)
        lake.upsert_daily_bars(
            [
                {
                    "symbol": "600519.SH",
                    "trade_date": date.fromisoformat(r["trade_date"]),
                    "open": r["open"],
                    "high": r["high"],
                    "low": r["low"],
                    "close": r["close"],
                    "volume": r["volume"],
                    "amount": r["amount"],
                    "pct_chg": 0.5,
                    "turnover_rate": 3.0,
                }
                for r in df.to_dicts()
            ]
        )

        class _StubOptions:
            async def get_stock_derivatives_fusion(self, _sym: str) -> dict[str, Any]:
                return {
                    "fusion": {"score": 30.0, "regime": "偏空背离"},
                    "capital_profile": {
                        "profile_code": "retail_leverage_baghold",
                        "label": "散户杠杆接盘型（高危预警）",
                    },
                }

        risk_eng = RiskRadarEngine(router=None, lake=lake, db=db, cache=cache)  # type: ignore[arg-type]
        advisor = TradeAdvisorEngine(
            db=db,
            lake=lake,
            cache=cache,
            market_sync=None,  # type: ignore[arg-type]
            technical_engine=TechnicalEngine(PluginManager()),
            data_router=None,  # type: ignore[arg-type]
            risk_engine=risk_eng,
            short_term_engine=None,  # type: ignore[arg-type]
            intraday_engine=None,  # type: ignore[arg-type]
            options_engine=_StubOptions(),
        )

        async def _fake_plan(_raw: str) -> dict[str, Any]:
            return {
                "symbol": "600519.SH",
                "name": "测试标的",
                "current_price": 40.0,
                "gate_mode": "STRUCTURAL_DIVERGENCE",
                "gate_score": 58.0,
                "stop_loss_price": 38.0,
                "target_price_1": 45.0,
                "risk_reward_ratio": 2.5,
                "verdict_code": "pullback_only",
            }

        advisor.build_stock_trade_plan = _fake_plan  # type: ignore[method-assign]
        res = await advisor.run_pre_trade_checklist("600519.SH", entry_price=40.0, stop_loss=38.0, target_price=45.0)
        assert len(res["checks"]) == 6
        assert res["block_count"] >= 1
        assert res["verdict_tone"] == "danger"
        assert res["supertrend_price"] is not None
    finally:
        await db.close()
        lake.close()


@pytest.mark.asyncio
async def test_portfolio_analytics_equity_mae_mfe_diagnostics(tmp_path: Path) -> None:
    """验证买卖流水同步持仓、净值 vs 沪深300 以及『盈利坐过山车 + 止损被洗盘』精准诊断。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'pf.db').as_posix()}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    cache = MemoryTTLCache()
    try:
        # 构造两只股票的日线：
        # 600001.SH：买入后先大涨 +12%，后回吐到 +0.5% 平仓（过山车）
        # 600002.SH：买入后小跌 -3% 止损，平仓后 5 日内大涨 +11%（止损过窄被洗盘）
        dates = [date(2026, 10, 12) + timedelta(days=i) for i in range(25)]
        dates = [d for d in dates if d.weekday() < 5][:18]
        bars: list[dict[str, Any]] = []
        idx_bars: list[dict[str, Any]] = []
        p1_seq = [10.0, 10.6, 11.2, 10.9, 10.4, 10.05, 10.1, 10.2] + [10.2] * 10
        p2_seq = [20.0, 19.7, 19.4, 19.8, 20.5, 21.4, 21.9, 22.0] + [22.0] * 10
        for i, d in enumerate(dates):
            c1 = p1_seq[i]
            c2 = p2_seq[i]
            bars.append(
                {
                    "symbol": "600001.SH",
                    "trade_date": d,
                    "open": c1,
                    "high": round(c1 * 1.01, 3),
                    "low": round(c1 * 0.99, 3),
                    "close": c1,
                    "volume": 1_000_000.0,
                    "amount": 10_000_000.0,
                    "pct_chg": 0.0,
                    "turnover_rate": 2.0,
                }
            )
            bars.append(
                {
                    "symbol": "600002.SH",
                    "trade_date": d,
                    "open": c2,
                    "high": round(c2 * 1.01, 3),
                    "low": round(c2 * 0.99, 3),
                    "close": c2,
                    "volume": 1_000_000.0,
                    "amount": 20_000_000.0,
                    "pct_chg": 0.0,
                    "turnover_rate": 2.0,
                }
            )
            idx_bars.append(
                {
                    "symbol": "000300.SH",
                    "trade_date": d,
                    "open": 3900.0 + i * 4,
                    "high": 3910.0 + i * 4,
                    "low": 3890.0 + i * 4,
                    "close": 3900.0 + i * 4,
                    "volume": 1e9,
                    "amount": 2e11,
                    "pct_chg": 0.1,
                }
            )
        lake.upsert_daily_bars(bars)
        lake.upsert_daily_bars(idx_bars, is_index=True)

        risk_eng = RiskRadarEngine(router=None, lake=lake, db=db, cache=cache)  # type: ignore[arg-type]
        pa = PortfolioAnalyticsEngine(db=db, lake=lake, risk_engine=risk_eng, data_router=None)

        # 空账本态校验：确保所有数值字段齐全，防止前端空态渲染崩溃
        empty_an = await pa.get_performance_analytics(window_days=60)
        assert empty_an["has_executions"] is False
        assert empty_an["summary"]["avg_win_pct"] == 0.0
        assert empty_an["summary"]["avg_loss_pct"] == 0.0
        assert empty_an["summary"]["sharpe_ratio"] is None

        # 交易 1：过山车
        await pa.record_execution(
            symbol="600001.SH", side="buy", price=10.0, shares=10000,
            trade_date=dates[0].isoformat(), strategy_tag="主线低吸", market_stage="发酵期",
        )
        await pa.record_execution(
            symbol="600001.SH", side="sell", price=10.05, shares=10000,
            trade_date=dates[5].isoformat(), strategy_tag="主线低吸", market_stage="分歧期",
        )
        # 交易 2：小止损后 5 日强反弹洗盘
        await pa.record_execution(
            symbol="600002.SH", side="buy", price=20.0, shares=5000,
            trade_date=dates[0].isoformat(), strategy_tag="右侧突破", market_stage="分歧期",
        )
        await pa.record_execution(
            symbol="600002.SH", side="sell", price=19.4, shares=5000,
            trade_date=dates[2].isoformat(), strategy_tag="右侧突破", market_stage="分歧期",
        )

        assert estimate_a_share_fee(100_000.0, "sell", MarketBoard.MAIN) > estimate_a_share_fee(
            100_000.0, "buy", MarketBoard.MAIN
        )
        analytics = await pa.get_performance_analytics(window_days=60)
        assert analytics["has_executions"] is True
        assert analytics["summary"]["closed_trades"] == 2
        assert len(analytics["equity_curve"]) >= 5
        assert any("坐过山车" in msg for msg in analytics["behavior_diagnostics"])
        assert any("止损过窄被洗盘" in msg for msg in analytics["behavior_diagnostics"])
    finally:
        await db.close()
        lake.close()


@pytest.mark.asyncio
async def test_portfolio_backtest_engine_t1_and_lake_health(tmp_path: Path) -> None:
    """验证组合级事件回测严格执行 T+1 及 DuckDB 12 表数据湖健康体检。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'bt.db').as_posix()}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    cache = MemoryTTLCache()
    try:
        # 写入 140 天、15 只上升股票 + 沪深300 基准 + 主力资金
        all_bars: list[dict[str, Any]] = []
        cap_rows: list[dict[str, Any]] = []
        for idx in range(15):
            sym = f"6001{idx:02d}.SH"
            df = _make_daily_df(days=140, start_price=12.0 + idx, drift=0.003 + (idx % 3) * 0.001, amp=0.015)
            for r in df.to_dicts():
                td = date.fromisoformat(r["trade_date"])
                all_bars.append(
                    {
                        "symbol": sym,
                        "trade_date": td,
                        "open": r["open"],
                        "high": r["high"],
                        "low": r["low"],
                        "close": r["close"],
                        "volume": r["volume"],
                        "amount": r["amount"],
                        "pct_chg": 0.6,
                        "turnover_rate": 3.5,
                    }
                )
            cap_rows.append(
                {
                    "symbol": sym,
                    "trade_date": date.fromisoformat(df["trade_date"][-1]),
                    "main_net": 25_000_000.0,
                    "main_net_ratio": 6.2,
                    "super_large_net": 15_000_000.0,
                    "large_net": 10_000_000.0,
                    "medium_net": -10_000_000.0,
                    "small_net": -15_000_000.0,
                }
            )
        seed_synthetic_raw(lake, all_bars)
        lake.upsert_daily_bars(all_bars)
        lake.upsert_capital_flows(cap_rows)

        bench_df = _make_daily_df(days=140, start_price=3800.0, drift=0.002, amp=0.008)
        lake.upsert_daily_bars(
            [
                {
                    "symbol": "000300.SH",
                    "trade_date": date.fromisoformat(r["trade_date"]),
                    "open": r["open"],
                    "high": r["high"],
                    "low": r["low"],
                    "close": r["close"],
                    "volume": r["volume"],
                    "amount": r["amount"],
                    "pct_chg": 0.2,
                }
                for r in bench_df.to_dicts()
            ],
            is_index=True,
        )

        # 验证数据湖健康体检覆盖全量 30 表与主力资金批量聚合
        health = lake.get_health_dashboard()
        assert len(health["tables"]) == 30
        assert health["total_symbols"] == 15
        assert health["mature_symbols_120d"] == 15
        assert health["mature_ratio_pct"] == 100.0
        flows = lake.get_latest_capital_flows_batch(["600100.SH"], days=5)
        assert flows["600100.SH"]["main_net_5d_wan"] == pytest.approx(2500.0)

        # 运行组合回测（宽松测试条件确保必出成交）
        screener = ScreenerEngine(
            None,  # type: ignore[arg-type]
            lake,
            db,
            None,  # type: ignore[arg-type]
            TechnicalEngine(PluginManager()),
            PluginManager(),
            cache,
        )
        bt = PortfolioBacktestEngine(lake=lake, screener=screener)
        res = await bt.run_backtest(
            custom_dsl={"logic": "AND", "rules": [{"field": "above_ma20", "op": "==", "value": 1}]},
            days=100,
            max_positions=4,
            stop_loss_pct=-5.0,
            max_hold_days=5,
            use_market_gate=True,
            universe_limit=30,
        )
        assert res["status"] == "ok"
        assert res["summary"] is not None
        assert res["summary"]["total_trades"] >= 1
        assert len(res["equity_curve"]) >= 40
        for tr in res["trades"]:
            assert tr["exit_date"] > tr["entry_date"], "违反 A 股 T+1 交易纪律"
    finally:
        await db.close()
        lake.close()


@pytest.mark.asyncio
async def test_automation_v4_rules_derivatives_alerts_and_personal_brief(tmp_path: Path) -> None:
    """验证 10 类复合预警规则 CRUD、衍生品极端预警触发与个人专属战术简报生成。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'auto.db').as_posix()}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        async with db.session() as sess:
            sess.add(
                PortfolioPosition(
                    symbol="600519.SH",
                    name="贵州茅台",
                    theme="白酒",
                    shares=100,
                    avg_cost=1500.0,
                    stop_loss=1420.0,
                    target_price=1700.0,
                )
            )
            sess.add(WatchlistItem(symbol="300750.SZ", name="宁德时代", group_name="核心"))

        dispatched: list[str] = []

        class _StubNotifier:
            async def dispatch(self, payload: Any) -> list[dict[str, Any]]:
                dispatched.append(payload.topic)
                return [{"status": "success"}]

        alert_time = datetime(2026, 11, 27, 10, 0, tzinfo=CN_TZ)

        class _StubRouter:
            async def fetch_verified_spot_quotes(self, symbols, *, accept):
                quotes, source = await self.fetch_spot_quotes(symbols)
                return [q for q in quotes if accept(q)], source

            async def fetch_spot_quotes(self, symbols: list[str]) -> tuple[list[QuoteSnapshot], str]:
                out = []
                for sym in symbols:
                    px = 1400.0 if sym == "600519.SH" else 220.0
                    out.append(
                        QuoteSnapshot(
                            symbol=sym,
                            name="贵州茅台" if sym == "600519.SH" else "宁德时代",
                            price=px,
                            prev_close=px * 1.02,
                            open=px,
                            high=px * 1.01,
                            low=px * 0.99,
                            change=-10.0,
                            pct_chg=-1.5,
                            volume=100_000.0,
                            amount=1e8,
                            source="stub",
                            updated_at=alert_time,
                            exchange_timestamp=alert_time,
                        )
                    )
                return out, "stub"

        class _StubShortTerm:
            _lake = lake

            async def get_sentiment_and_ladder(self) -> dict[str, Any]:
                return {"sentiment": {"score": 50.0, "broken_board_rate": 15.0, "limit_up_count": 30}}

        class _StubNational:
            async def get_overview(self, focus_symbol: str = "510300.SH") -> dict[str, Any]:
                return {"intervention_monitor": {"overall_score": 40.0, "alert_level": "常态", "summary": "", "disclaimer": ""}}

        class _StubOptions:
            async def fetch_stock_margin_history(self, _sym: str, limit: int = 3) -> dict[str, Any]:
                return {"latest": None}

            async def get_intraday_derivatives_pulse(self) -> dict[str, Any]:
                return {
                    "oi_pcr": 98.5,
                    "net_gex_yi": -1.2,
                    "qvix_value": 24.5,
                    "qvix_chg_pct": 12.8,
                    "cffex_im_net_chg": -4200.0,
                    "cffex_if_net_chg": -1500.0,
                }

        class _StubMacro:
            async def get_macro_overview(self) -> dict[str, Any]:
                return {"futures_basis": []}

            async def get_five_dim_cycle_resonance(self, options_engine: Any = None) -> dict[str, Any]:
                return {
                    "temperature_score": 28.5,
                    "regime_label": "偏低估蓄势区",
                    "position_advice": "建议 55%~75% 逢分歧低吸",
                    "resonance_alerts": [],
                }

        auto = AutomationAlertEngine(
            router=_StubRouter(),  # type: ignore[arg-type]
            db=db,
            short_term=_StubShortTerm(),  # type: ignore[arg-type]
            national_etf=_StubNational(),  # type: ignore[arg-type]
            notifier=_StubNotifier(),  # type: ignore[arg-type]
            macro_engine=_StubMacro(),  # type: ignore[arg-type]
            options_engine=_StubOptions(),  # type: ignore[arg-type]
        )

        rules = await auto.list_alert_rules()
        assert len(rules) == len(BUILTIN_STRUCTURAL_RULES)
        assert {(r["symbol"], r["rule_type"]) for r in rules} == {
            (r["symbol"], r["rule_type"]) for r in BUILTIN_STRUCTURAL_RULES
        }
        rule_types = {r["rule_type"] for r in rules}
        for rt in (
            "breakout_20d",
            "supertrend_break",
            "margin_surge",
            "option_pcr_extreme",
            "qvix_spike",
            "cffex_short_surge",
        ):
            assert rt in rule_types

        # 修改阈值与启停
        updated = await auto.upsert_alert_rule(
            rule_type="qvix_spike", symbol="*", threshold=8.0, enabled=True, cooldown_minutes=60
        )
        assert updated["threshold"] == 8.0

        # 运行盘中巡检：验证 3 类衍生品极端告警与持仓止损均被触发
        alert_res = await auto.run_intraday_alerts(force=True, now=alert_time)
        hit_types = {x["type"] for x in alert_res["triggered"]}
        assert "option_pcr_extreme" in hit_types
        assert "qvix_spike" in hit_types
        assert "cffex_short_surge" in hit_types
        assert "holding_stop_or_atr" in hit_types

        # 生成个人专属战术简报（预览不推送）
        brief = await auto.run_personal_brief(push=False, force=True)
        assert len(brief["holdings_brief"]) == 1
        assert len(brief["watchlist_brief"]) >= 1
        assert any(w["symbol"] == "300750.SZ" for w in brief["watchlist_brief"])
        assert len(brief["risk_warnings"]) >= 1
        assert "贵州茅台" in brief["markdown_body"]
    finally:
        await db.close()
        lake.close()


def test_v4_ai_tools_and_page_mapping_registered() -> None:
    """验证 V4 新增 5 项工具已纳入统一工具注册表，且页面映射维持 15 页。"""
    class _DummyContainer:
        plugin_manager = None

    reg = AlphaPulseToolRegistry(_DummyContainer())  # type: ignore[arg-type]
    register_builtin_tools(reg)
    names = {t.name for t in reg.list_definitions()}
    for tool_name in (
        "get_market_cycle_resonance",
        "run_pre_trade_checklist",
        "get_portfolio_performance_analytics",
        "run_strategy_backtest",
        "get_data_lake_health",
    ):
        assert tool_name in names, f"缺少 V4 工具: {tool_name}"
    assert len(PAGE_TOOL_MAPPING) >= 18
    assert "linkage" in PAGE_TOOL_MAPPING
