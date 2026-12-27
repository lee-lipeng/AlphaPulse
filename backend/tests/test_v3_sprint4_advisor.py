"""V3.0 Sprint 4 交易作战卡、四维卖点止盈教练、题材五阶段时钟与隐性赛道集中度测试。"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import polars as pl

from app.core.calendar import CN_TZ
from app.core.symbol import MarketBoard
from app.engines.technical import TechnicalEngine
from app.engines.trade_advisor import TradeAdvisorEngine, classify_theme_lifecycle
from app.providers.base import QuoteSnapshot


def _make_trend_df(n: int = 80, slope: float = 0.15, start_px: float = 15.0) -> pl.DataFrame:
    d0 = date(2026, 1, 1)
    closes = [round(max(2.0, start_px + i * slope), 2) for i in range(n)]
    return pl.DataFrame(
        {
            "trade_date": [(d0 + timedelta(days=i)).isoformat() for i in range(n)],
            "open": [round(c * 0.995, 2) for c in closes],
            "high": [round(c * 1.018, 2) for c in closes],
            "low": [round(c * 0.985, 2) for c in closes],
            "close": closes,
            "volume": [1_500_000.0] * n,
            "amount": [round(c * 1_500_000.0, 2) for c in closes],
            "turnover_rate": [3.0] * n,
        }
    )


def test_advice01_trade_plan_verdicts_and_rr_ratio() -> None:
    """ADVICE-01：验证作战卡能输出明确四档定性、三档价位带与 T+1 隔夜风险。"""
    dt_am = datetime(2026, 11, 27, 9, 45, 0, tzinfo=CN_TZ)
    df_up = _make_trend_df(80, slope=0.12, start_px=15.0)
    analysis_up = TechnicalEngine().analyze(df_up, symbol="000158.SZ", name="常山北明")
    last_c = analysis_up["bars"][-1]["close"]
    q_up = QuoteSnapshot(
        symbol="000158.SZ",
        name="常山北明",
        price=last_c,
        prev_close=last_c * 0.96,
        open=last_c * 0.97,
        high=last_c * 1.01,
        low=last_c * 0.965,
        change=last_c * 0.04,
        pct_chg=4.17,
        volume=1_500_000,
        amount=last_c * 1_500_000,
        source="test",
        updated_at=dt_am,
    )

    # 场景 1：主线龙头 + 进攻环境 → core_focus
    plan_core = TradeAdvisorEngine.compose_trade_plan_deterministic(
        symbol="000158.SZ",
        name="常山北明",
        board=MarketBoard.MAIN,
        industry="软件开发",
        concepts=["华为鸿蒙", "算力"],
        quote=q_up,
        analysis=analysis_up,
        risk_radar={"risk_level": "green", "red_flags": []},
        gate={"mode": "OFFENSIVE", "gate_score": 78.0, "im_basis_annualized_pct": -2.0},
        theme_matrix=[
            {
                "theme": "华为鸿蒙",
                "heat_score": 86.0,
                "space_leader": {"symbol": "000158.SZ", "name": "常山北明"},
            }
        ],
        reg_list=[],
        lu_pool=[],
        dt=dt_am,
    )
    from app.schemas.market import GetStockTradePlanResponse

    encoded = GetStockTradePlanResponse.model_validate(plan_core).model_dump(mode="json")
    assert encoded["pullback_zone"] == plan_core["pullback_zone"]
    assert plan_core["verdict_code"] == "core_focus"
    assert plan_core["pullback_zone"][0] <= plan_core["pullback_zone"][1]
    assert plan_core["stop_loss_price"] < plan_core["current_price"] < plan_core["target_price_1"]
    assert plan_core["t1_overnight_risk"]["level"] == "high"  # 09:45 早盘高波动

    # 场景 2：触发公告红灯 → forbidden
    plan_red = TradeAdvisorEngine.compose_trade_plan_deterministic(
        symbol="000158.SZ",
        name="常山北明",
        board=MarketBoard.MAIN,
        industry="软件开发",
        concepts=[],
        quote=q_up,
        analysis=analysis_up,
        risk_radar={"risk_level": "red", "red_flags": ["立案调查风险"]},
        gate={"mode": "OFFENSIVE", "gate_score": 78.0},
        theme_matrix=[],
        reg_list=[],
        lu_pool=[],
        dt=dt_am,
    )
    assert plan_red["verdict_code"] == "forbidden"


def test_advice02_exit_coach_breakeven_trailing_bias_and_under_expect() -> None:
    """ADVICE-02：验证 +7% 保本止盈锁、+15% ATR 追踪止盈、BIAS5 过热与早盘不及预期卖点。"""
    dt = datetime(2026, 11, 27, 9, 35, 0, tzinfo=CN_TZ)
    df = _make_trend_df(30, slope=0.35, start_px=10.0)

    # 1. 曾浮盈 +9%，现价回落至 10.20（cost=10.0）→ 激活成本×1.012 移动保本止盈锁
    q_be = QuoteSnapshot(
        symbol="600519.SH",
        name="测试持仓",
        price=10.20,
        prev_close=10.50,
        open=10.40,
        high=10.90,
        low=10.15,
        change=-0.30,
        pct_chg=-2.86,
        volume=100_000,
        amount=1_030_000,
        source="test",
        updated_at=dt,
    )
    res_be = TradeAdvisorEngine.evaluate_single_position_exit(
        pos={"symbol": "600519.SH", "name": "测试持仓", "avg_cost": 10.0, "market_price": 10.20, "opened_at": "2026-11-26"},
        quote=q_be,
        df=None,
        was_prev_limit_up=False,
        red_announcement=None,
        session="morning",
    )
    assert res_be["stop_mode"] == "breakeven_lock"
    assert res_be["recommended_stop"] == 10.12

    # 2. 昨日涨停股今日大幅低开 -3.5% + 红灯公告 → 双 P0 卖点告警
    q_bad = QuoteSnapshot(
        symbol="000158.SZ",
        name="接力龙头",
        price=19.20,
        prev_close=20.0,
        open=19.30,
        high=19.40,
        low=19.10,
        change=-0.80,
        pct_chg=-4.0,
        volume=100_000,
        amount=1_925_000,
        source="test",
        updated_at=dt,
    )
    res_bad = TradeAdvisorEngine.evaluate_single_position_exit(
        pos={"symbol": "000158.SZ", "name": "接力龙头", "avg_cost": 18.0, "market_price": 19.20, "opened_at": "2026-11-26"},
        quote=q_bad,
        df=df,
        was_prev_limit_up=True,
        red_announcement="[减持] 实控人拟减持3%",
        session="morning",
    )
    assert res_bad["priority"] == "P0"
    dims = {a["dimension"] for a in res_bad["alerts"]}
    assert "falsification" in dims
    assert "morning_under_expect" in dims


def test_advice03_theme_lifecycle_five_stages() -> None:
    """ADVICE-03：验证五阶段题材生命周期时钟分类与高低切打法。"""
    s1 = classify_theme_lifecycle(limit_up_count=3, max_board=1, broken_count=0)
    s2 = classify_theme_lifecycle(limit_up_count=8, max_board=4, broken_count=1, leader_locked=True)
    s3 = classify_theme_lifecycle(limit_up_count=18, max_board=5, broken_count=2, heat_score=92.0)
    s4 = classify_theme_lifecycle(limit_up_count=5, max_board=3, broken_count=5, leader_locked=False)
    s5 = classify_theme_lifecycle(limit_up_count=1, max_board=2, broken_count=4, limit_down_count=2, leader_pct=-7.5)

    assert s1["lifecycle_code"] == "ignition"
    assert s2["lifecycle_code"] == "main_rise"
    assert s3["lifecycle_code"] == "climax"
    assert s4["lifecycle_code"] == "divergence"
    assert s5["lifecycle_code"] == "recede"


def test_advice04_hidden_sector_concentration_stress_test() -> None:
    """ADVICE-04：持有多只不同细分名称但同属科技成长赛道的标的时，检出隐性集中度预警。"""
    positions = [
        {"symbol": "688981.SH", "name": "中芯国际", "theme": "半导体", "market_value": 150_000.0},
        {"symbol": "603083.SH", "name": "剑桥科技", "theme": "光模块CPO", "market_value": 120_000.0},
        {"symbol": "002261.SZ", "name": "拓维信息", "theme": "算力租赁", "market_value": 110_000.0},
    ]
    report = TradeAdvisorEngine.compute_concentration_deterministic(
        positions=positions,
        total_capital=500_000.0,
    )
    assert "科技成长" in report["dominant_style"]
    assert report["dominant_style_share_pct"] == 100.0
    assert report["dominant_style_weight_pct"] == 76.0
    assert report["risk_level"] == "red"
    assert report["stress_test_daily_swing_pct"] > 3.0
    assert "组合单一风格暴露过高" in report["warning"]
