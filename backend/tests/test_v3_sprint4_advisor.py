"""V3.0 Sprint 4 交易作战卡、四维卖点止盈教练、题材五阶段时钟与隐性赛道集中度测试。"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import polars as pl
import pytest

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


def test_stop_loss_no_buy_day_lookahead_and_atr_below_cost() -> None:
    """回归：建仓当日早盘冲高后回落低吸，不得误触发高于成本的移动止盈/追踪止损。"""
    from app.engines.automation_intraday import _compute_position_atr_stop

    # 复现 300502.SZ 实盘场景：建仓前冲高 208，建仓日 12-23 高点 175.45/收 163.45，低吸成本 162.70，
    # 建仓次日起最高仅 165.79，当前现价 161.00（浮亏 -1.04%）
    df_bars = pl.DataFrame(
        {
            "trade_date": [
                "2026-12-17",
                "2026-12-18",
                "2026-12-21",
                "2026-12-22",
                "2026-12-23",
                "2026-12-24",
                "2026-12-25",
                "2026-12-28",
                "2026-12-29",
            ],
            "open": [200.0, 207.98, 198.38, 194.88, 173.49, 164.0, 158.86, 154.0, 159.38],
            "high": [207.3, 208.0, 201.2, 196.38, 175.45, 164.88, 163.59, 162.02, 165.79],
            "low": [198.98, 196.66, 194.77, 173.8, 161.15, 158.6, 156.2, 151.08, 158.2],
            "close": [202.05, 197.49, 195.5, 173.88, 163.45, 161.8, 156.36, 157.78, 161.0],
        }
    )
    dt_today = datetime(2026, 12, 29, 15, 0, tzinfo=CN_TZ)
    q_now = QuoteSnapshot(
        symbol="300502.SZ",
        name="新易盛",
        price=161.0,
        prev_close=157.78,
        open=159.38,
        high=165.79,
        low=158.2,
        change=3.22,
        pct_chg=2.04,
        volume=100_000,
        amount=16_100_000,
        source="test",
        updated_at=dt_today,
    )
    res = TradeAdvisorEngine.evaluate_single_position_exit(
        pos={
            "symbol": "300502.SZ",
            "name": "新易盛",
            "avg_cost": 162.70,
            "market_price": 161.0,
            "stop_loss": None,
            "opened_at": "2026-12-23",
        },
        quote=q_now,
        df=df_bars,
        was_prev_limit_up=False,
        red_announcement=None,
        session="post_market",
        trailing_trigger_pct=5.0,
        atr_stop_multiplier=1.8,
        trailing_drawdown_pct=3.0,
        default_stop_loss_pct=-4.5,
        as_of_date="2026-12-29",
    )
    assert res["stop_mode"] == "initial"
    assert res["peak_price"] == 165.79
    assert res["recommended_stop"] is None
    assert res["suggested_stop_loss"] is not None
    assert 0 < res["suggested_stop_loss"] < 162.70
    assert res["suggested_stop_loss"] < 161.0
    assert res["alerts"] == []

    # 建仓当日低吸同样不得把当日早盘冲高 quote.high 误算作建仓后峰值
    q_same_day = QuoteSnapshot(
        symbol="300502.SZ",
        name="新易盛",
        price=161.0,
        prev_close=173.88,
        open=173.49,
        high=175.45,
        low=160.5,
        change=-12.88,
        pct_chg=-7.41,
        volume=100_000,
        amount=16_500_000,
        source="test",
        updated_at=datetime(2026, 12, 23, 14, 50, tzinfo=CN_TZ),
    )
    res_same = TradeAdvisorEngine.evaluate_single_position_exit(
        pos={
            "symbol": "300502.SZ",
            "name": "新易盛",
            "avg_cost": 162.70,
            "market_price": 161.0,
            "stop_loss": None,
            "opened_at": "2026-12-23",
        },
        quote=q_same_day,
        df=df_bars.head(5),
        was_prev_limit_up=False,
        red_announcement=None,
        session="afternoon",
        trailing_trigger_pct=5.0,
        atr_stop_multiplier=1.8,
        trailing_drawdown_pct=3.0,
        default_stop_loss_pct=-4.5,
        as_of_date="2026-12-23",
    )
    assert res_same["stop_mode"] == "initial"
    assert res_same["peak_price"] == 162.7
    assert res_same["recommended_stop"] is None

    # 盘中自动预警 ATR 兜底止损同样严禁引用建仓前 20 日高点（208.0）导致止损高于成本
    atr_stop, is_trail = _compute_position_atr_stop(
        avg_cost=162.70,
        opened_at="2026-12-23",
        quote_price=161.0,
        quote_high=165.79,
        df_bar=df_bars,
        atr_mult=2.0,
        today_str="2026-12-29",
    )
    assert is_trail is False
    assert atr_stop is not None and 0 < atr_stop < 162.70
    assert atr_stop < 161.0

    # 若建仓次日后真实大涨并随后回撤击穿追踪止盈线，应仅触发 P0 离场告警，不再发出互相矛盾的 P2「建议上移」告警
    df_rally = pl.DataFrame(
        {
            "trade_date": ["2026-12-23", "2026-12-24", "2026-12-25", "2026-12-28"],
            "open": [100.0, 102.0, 112.0, 118.0],
            "high": [101.0, 112.0, 122.0, 119.0],
            "low": [99.0, 101.0, 111.0, 112.0],
            "close": [100.5, 111.0, 120.0, 113.0],
        }
    )
    q_pullback = QuoteSnapshot(
        symbol="600519.SH",
        name="贵州茅台",
        price=113.0,
        prev_close=120.0,
        open=118.0,
        high=119.0,
        low=112.0,
        change=-7.0,
        pct_chg=-5.83,
        volume=100_000,
        amount=11_500_000,
        source="test",
        updated_at=datetime(2026, 12, 28, 14, 30, tzinfo=CN_TZ),
    )
    res_rally = TradeAdvisorEngine.evaluate_single_position_exit(
        pos={
            "symbol": "600519.SH",
            "name": "贵州茅台",
            "avg_cost": 100.0,
            "market_price": 113.0,
            "stop_loss": None,
            "opened_at": "2026-12-23",
        },
        quote=q_pullback,
        df=df_rally,
        was_prev_limit_up=False,
        red_announcement=None,
        session="afternoon",
        trailing_trigger_pct=15.0,
        atr_stop_multiplier=2.0,
        trailing_drawdown_pct=5.0,
        as_of_date="2026-12-28",
    )
    assert res_rally["stop_mode"] == "trailing_atr"
    assert res_rally["peak_price"] == 122.0
    assert res_rally["recommended_stop"] is not None and res_rally["recommended_stop"] > 113.0
    dims = {a["dimension"] for a in res_rally["alerts"]}
    assert "trailing_stop_hit" in dims
    assert "stop_raised" not in dims


def test_deep_drawdown_breakout_im_basis_and_macro_liquidity_regressions() -> None:
    """回归：深跌股突破位防失真、IM 期指年化贴水文案、美元净流动性等式对齐及 G5 央行计数去重。"""
    from app.engines.global_macro_liquidity import GlobalMacroEngineLiquidityMixin

    # 1. 深跌股作战卡突破位不得被半年高位筹码上沿 438.45 拉飞，且 T+1 提示明确标注「年化贴水」
    plan = TradeAdvisorEngine.compose_trade_plan_deterministic(
        symbol="300502.SZ",
        name="新易盛",
        board=MarketBoard.CHINEXT,
        industry="通信设备",
        concepts=["光模块"],
        quote=QuoteSnapshot(
            symbol="300502.SZ",
            name="新易盛",
            price=161.0,
            prev_close=157.78,
            open=159.38,
            high=165.79,
            low=158.2,
            change=3.22,
            pct_chg=2.04,
            volume=64_552_384.0,
            amount=10_443_826_905.0,
            source="test",
            updated_at=datetime(2026, 12, 29, 15, 0, tzinfo=CN_TZ),
        ),
        analysis={
            "bars": [{"close": 161.0}],
            "indicators": {"ma5": [160.08], "ma10": [176.85], "ma20": [184.03], "ma60": [219.58], "atr14": [14.11]},
            "chip_summary": {"profit_ratio": 4.4, "avg_cost": 230.99, "peak_price": 183.61, "cost_range_90": [161.92, 438.45]},
            "levels": {"support_20d": 151.08, "resistance_20d": 229.5, "resistance_60d": 407.33},
        },
        risk_radar={"risk_level": "green", "red_flags": []},
        gate={"mode": "STRUCTURAL_DIVERGENCE", "gate_score": 45.8, "im_basis_annualized_pct": -39.08},
        theme_matrix=[],
        reg_list=[],
        lu_pool=[],
        dt=datetime(2026, 12, 29, 19, 0, tzinfo=CN_TZ),
        default_stop_loss_pct=-4.5,
    )
    assert 161.0 < plan["breakout_trigger"]["price"] <= 217.35
    assert "IM 期指年化贴水 -39.1%" in plan["t1_overnight_risk"]["note"]

    # 2. 美元净流动性卡片三项必须与 net_liquidity_b 同日对齐恒等，且 G5 央行存在 PBoC 时不重复计入中国 M2
    liq_eng = GlobalMacroEngineLiquidityMixin()
    s_map = {
        "US_FED_ASSETS": [
            {"obs_date": "2026-12-16", "value": 6350.0, "source": "nyfed_soma"},
            {"obs_date": "2026-12-23", "value": 6373.67, "source": "nyfed_soma"},
        ],
        "US_TGA_BALANCE": [
            {"obs_date": "2026-12-23", "value": 873.09, "source": "treasury"},
            {"obs_date": "2026-12-28", "value": 877.33, "source": "treasury"},
        ],
        "US_ON_RRP": [
            {"obs_date": "2026-12-23", "value": 0.85, "source": "nyfed"},
            {"obs_date": "2026-12-28", "value": 1.20, "source": "nyfed"},
        ],
        "EU_ECB_ASSETS": [{"obs_date": "2026-12-18", "value": 5905.92}],
        "JP_BOJ_ASSETS": [{"obs_date": "2026-12-18", "value": 626.19}],
        "CN_PBOC_ASSETS": [{"obs_date": "2026-12-01", "value": 7532.26}],
        "GB_BOE_ASSETS": [{"obs_date": "2026-12-01", "value": 1058.43}],
        "CN_M2_YOY": [{"obs_date": "2026-11-01", "value": 7.1}],
    }
    l_map = {k: v[-1] for k, v in s_map.items()}
    liq = liq_eng._build_liquidity_panel(s_map, l_map)
    usd = liq["usd_net_liquidity"]
    assert usd["as_of"] == "2026-12-23"
    assert round(usd["fed_assets_b"] - usd["tga_b"] - usd["rrp_b"], 2) == pytest.approx(
        usd["net_liquidity_b"], abs=0.02
    )
    assert liq["cb_tracked_count"] == 5
    assert all(cb["series_id"] != "CN_M2_YOY" for cb in liq["cb_balance_pulses"])


@pytest.mark.asyncio
async def test_strat03_window_and_portfolio_cold_cache_gate_sync() -> None:
    """回归：STRAT-03 盘中严格遵守 09:50–14:00 窗口；持仓总览冷启动自动同步总闸门仓位上限。"""
    from unittest.mock import AsyncMock

    from app.strategies.strat_03_vwap_pullback import Strat03VwapPullback
    from app.tools.facade import query_enriched_portfolio

    s3 = Strat03VwapPullback(router=None, build_signal=lambda **kw: kw)  # type: ignore[arg-type]
    # 09:46 属于早盘连续竞价但早于 09:50 窗口，必须返回空列表
    out_early = await s3._signals(
        samples=[],
        td_str="2026-12-29",
        dt=datetime(2026, 12, 29, 9, 46, 0, tzinfo=CN_TZ),
        eligible_quotes={},
        micro_map={},
        ind_map={},
        daily_ctx={},
    )
    assert out_early == []

    # 持仓冷启动缓存为空时，应主动调用 intraday_strategy_engine.get_overview 获取 15% 闸门上限
    captured: dict[str, object] = {}

    class _EmptyCache:
        async def get(self, _k: str):
            return None

    class _FakeIntraday:
        async def get_overview(self, exclude_st: bool = True):
            return {"gate": {"position_cap_pct": 15, "mode": "STRUCTURAL_DIVERGENCE"}}

    class _FakeRisk:
        async def get_portfolio_overview(self, **kwargs):
            captured.update(kwargs)
            return {"positions": [], "total_capital": 500_000.0, "regime_cap_pct": kwargs.get("gate_cap_pct") or 70.0}

    class _FakeAdvisor:
        evaluate_portfolio_exits = AsyncMock(return_value=[])
        evaluate_hidden_sector_concentration = AsyncMock(return_value={})
        evaluate_portfolio_quant_risk = AsyncMock(return_value={})

    class _DummyContainer:
        cache = _EmptyCache()
        intraday_strategy_engine = _FakeIntraday()
        risk_engine = _FakeRisk()
        trade_advisor = _FakeAdvisor()
        data_router = None

    pf = await query_enriched_portfolio(_DummyContainer())  # type: ignore[arg-type]
    assert captured["gate_cap_pct"] == 15.0
    assert pf["regime_cap_pct"] == 15.0
