"""盘中实战巡检修复回归测试集（覆盖科创板封流比、退潮0%仓位上限、五维矩阵、买前体检兜底与宏观舍入）。"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import polars as pl
import pytest

from app.core.calendar import CN_TZ
from app.core.symbol import normalize_symbol
from app.engines.global_macro_flows import GlobalMacroEngineFlowsMixin
from app.engines.intraday_strategy_history import IntradayStrategyEngineHistoryMixin
from app.engines.risk_radar import RiskRadarEngine
from app.engines.sector_linkage_auction import SectorLinkageEngineAuctionMixin
from app.engines.technical import TechnicalEngine
from app.engines.trade_advisor_checklist import TradeAdvisorEngineChecklistMixin
from app.engines.universe_common import StockMicroMetrics
from app.providers.base import OrderBookLevel, QuoteSnapshot
from app.providers.builtin.tencent import TencentQuoteProvider
from app.storage.db import DatabaseManager
from app.strategies.strat_06_seal_quality import Strat06SealQuality


def _make_quote(
    symbol: str,
    name: str,
    price: float,
    prev_close: float,
    pct_chg: float,
    *,
    amount: float = 1e9,
    circ_mv: float = 200.0,
    bid1_lots: float = 0.0,
) -> QuoteSnapshot:
    bids = [OrderBookLevel(price=price, volume_lots=bid1_lots)] if bid1_lots > 0 else []
    return QuoteSnapshot(
        symbol=symbol,
        name=name,
        price=price,
        prev_close=prev_close,
        open=price,
        high=price,
        low=prev_close,
        change=round(price - prev_close, 2),
        pct_chg=pct_chg,
        volume=amount / max(price, 1.0),
        amount=amount,
        circ_mv=circ_mv,
        has_orderbook=bool(bids),
        bids=bids,
        asks=[],
        source="tencent",
    )


def test_tencent_star_orderbook_lots_and_strat06_seal_ratio() -> None:
    """科创板五档买一挂单按手解析不缩水 100 倍，且 Strat06 封流比与有效封单额严格对齐。"""
    provider = TencentQuoteProvider.__new__(TencentQuoteProvider)
    fields = ["0"] * 50
    for idx, val in {
        1: "奇安信-U",
        3: "37.62",
        4: "31.35",
        5: "31.50",
        6: "5000000",
        7: "3000000",
        8: "2000000",
        9: "37.62",
        10: "52100",  # 52,100 手 = 5,210,000 股 ≈ 1.96 亿元封单
        33: "37.62",
        34: "31.35",
        35: "37.62/5000000/180000000",
        44: "256.7",
    }.items():
        fields[idx] = val

    (q,) = provider._parse_quote_chunk(
        f'v_sh688561="{"~".join(fields)}";',
        {"sh688561": normalize_symbol("688561.SH")},
    )
    assert q.volume == 5_000_000
    assert q.bids and q.bids[0].volume_lots == pytest.approx(52100.0)

    # 即使微结构旧帧封单偏低，Strat06 用涨停池封单额兜底后必须同步重算封流比，绝不误报封单偏薄
    strat = Strat06SealQuality(
        build_signal=lambda **kw: kw,
        pin_triggered_at=lambda td, sid, sym, dt: "14:00:00",
    )
    micro_stale = StockMicroMetrics(
        symbol="688561.SH",
        vwap=36.0,
        dist_vwap_pct=4.5,
        above_vwap_ratio=0.9,
        ret_1m=0.0,
        ret_3m=0.0,
        ret_5m=0.0,
        amt_3m=0.0,
        vol_burst_3m=1.0,
        drawdown_from_high_pct=0.0,
        rebound_from_low_pct=19.0,
        is_at_limit_up=True,
        seal_amount=1_960_000.0,  # 模拟缩水旧帧
        seal_to_amount_pct=0.1,
        seal_to_circ_pct=0.01,
        seal_delta_1m_pct=0.0,
        first_seal_time="10:12:00",
        broken_count=0,
        has_orderbook=True,
    )
    signals, decay_alerts = strat._signals(
        td_str="2026-12-29",
        dt=datetime(2026, 12, 29, 14, 0, tzinfo=CN_TZ),
        limit_up_pool=[
            {
                "symbol": "688561.SH",
                "name": "奇安信-U",
                "theme": "网络安全",
                "seal_amount": 196_000_000.0,
                "circ_mv": 256.7,
                "seal_to_circ_pct": 0.76,
                "first_seal_time": "10:12:00",
                "broken_count": 0,
            }
        ],
        eligible_quotes={"688561.SH": q},
        micro_map={"688561.SH": micro_stale},
        ind_map={"688561.SH": "软件开发"},
        reg_by_sym={},
        held_syms=set(),
        watched_syms=set(),
    )
    # 有效封流比 0.76% >= 0.4% 且封单 1.96 亿 >= 1800 万，不应触发薄封单防炸警报
    assert decay_alerts == []
    assert len(signals) == 1
    assert "封流比 0.76%" in signals[0]["reasons"][0]


def test_sector_linkage_playbook_respects_zero_position_cap() -> None:
    """退潮防守局 position_cap_pct=0 不得被 `or 50` 误覆盖为 50%。"""
    mixin = SectorLinkageEngineAuctionMixin()
    playbook = mixin._build_intraday_decision_playbook(
        dt_now=datetime(2026, 12, 29, 14, 5, tzinfo=CN_TZ),
        gate={"mode": "DEFENSIVE_FREEZE", "position_cap_pct": 0},
        attack_sectors=[],
        retreat_sectors=[],
        seesaw_pairs=[],
        fan_rotation={"level": "normal", "advice": ""},
        negative_wall={"alert_level": "danger", "summary": "跌停 18 家"},
    )
    assert playbook["position_cap_pct"] == 0
    assert playbook["stance_level"] == "danger"


@pytest.mark.asyncio
async def test_portfolio_overview_caps_by_live_gate(tmp_path) -> None:
    """模拟持仓组合建议上限应受大盘红绿灯总闸门硬封顶，不与首页 0% 退潮局矛盾。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'pf.db'}")
    await db.initialize()
    try:
        eng = RiskRadarEngine.__new__(RiskRadarEngine)
        eng._db = db
        eng.get_total_capital = AsyncMock(return_value=500_000.0)
        eng._router = SimpleNamespace(fetch_spot_quotes=AsyncMock(return_value=([], "mock")))
        pf = await eng.get_portfolio_overview(
            sentiment_score=35.0,
            sentiment_stage="启动试错期",
            gate_cap_pct=0.0,
            gate_mode="DEFENSIVE_FREEZE",
        )
        assert pf["regime_cap_pct"] == 0.0
    finally:
        await db.close()


def test_theme_battle_matrix_20cm_and_member_flow_fallback() -> None:
    """五维共振矩阵归一化成员题材名、不漏判 20cm 龙头先锋并能聚合真实成分股主力净流。"""
    mixin = IntradayStrategyEngineHistoryMixin()
    q_qax = _make_quote("688561.SH", "奇安信-U", 37.62, 31.35, 20.0, amount=19.2e8, circ_mv=256.7)
    q_main = _make_quote("002268.SZ", "电科网安", 22.0, 20.0, 10.0, amount=8.5e8, circ_mv=180.0)
    matrix, _ = mixin._build_theme_battle_matrix(
        limit_up_pool=[
            {
                "symbol": "688561.SH",
                "name": "奇安信-U",
                "theme": "IT服务Ⅱ",
                "continuous_boards": 1,
                "seal_amount": 1.96e8,
                "amount": 19.2e8,
                "first_seal_time": "10:15:00",
            },
            {
                "symbol": "002268.SZ",
                "name": "电科网安",
                "theme": "IT服务",
                "continuous_boards": 1,
                "seal_amount": 0.6e8,
                "amount": 8.5e8,
                "first_seal_time": "10:30:00",
            },
        ],
        eligible_quotes={"688561.SH": q_qax, "002268.SZ": q_main},
        micro_map={},
        ind_map={"688561.SH": "IT服务Ⅱ", "002268.SZ": "IT服务"},
        concept_map={"688561.SH": ["IT服务Ⅱ"], "002268.SZ": ["IT服务"]},
        daily_ctx={},
        sector_flow_map={},  # 模拟细分概念未命中行业资金流表
        stock_flow_map={"688561.SH": 3.2e8, "002268.SZ": 1.5e8},
        dt=datetime(2026, 12, 29, 14, 5, tzinfo=CN_TZ),
    )
    assert len(matrix) == 1
    row = matrix[0]
    assert row["pioneer_20cm"] is not None
    assert row["pioneer_20cm"]["symbol"] == "688561.SH"
    assert row["main_net_inflow"] == pytest.approx(4.7e8)


def test_global_macro_cio_headline_half_up_rounding() -> None:
    """风险温度 18.5 在 CIO 摘要中按标准四舍五入输出 19/100，与前端 toFixed(0) 完全一致。"""
    mixin = GlobalMacroEngineFlowsMixin()
    out = mixin._build_two_tier_equity_playbook(
        liquidity={
            "regime": "neutral",
            "signal": "中性平衡",
            "china_credit_pulse": {"m1_m2_scissors": -2.0, "lpr_1y": 3.1},
        },
        rates={
            "us10y_decomposition": {"real_10y_tips": 1.9, "real_chg_20d_bp": 0.0},
            "spreads": {"cn_us_10y_spread_bp": -200.0},
            "cb_diffusion": {"net_cutting": 2},
            "curve_regime": {"label": "正常陡峭"},
        },
        cycle_risk={
            "risk_temperature": 18.5,
            "quadrant": {"code": "goldilocks", "label": "温和复苏（金发姑娘）"},
            "dollar_smile": {"zone": "neutral_range", "label": "中枢震荡"},
            "recession_credit_radar": {"hy_oas_pct": 3.1, "sahm_rule": 0.2, "cn_pmi_mfg": 50.3},
        },
        anchors=[],
        a_share_res=None,
    )
    assert "风险温度 19/100" in out["cio_headline"]


@pytest.mark.asyncio
async def test_pre_trade_checklist_falls_back_to_local_lake_on_sync_timeout() -> None:
    """远端日线同步超时时，买前风控体检自动回退本地数据湖已水合日 K，不误报 K 线/筹码数据不足。"""
    days = [f"2026-06-{i:02d}" for i in range(1, 31)] + [f"2026-07-{i:02d}" for i in range(1, 31)]
    closes = [1500.0 + i * 0.8 for i in range(len(days))]
    df = pl.DataFrame(
        {
            "trade_date": days,
            "open": [c - 2.0 for c in closes],
            "high": [c + 6.0 for c in closes],
            "low": [c - 5.0 for c in closes],
            "close": closes,
            "volume": [2_000_000.0] * len(days),
            "amount": [3_000_000_000.0] * len(days),
            "turnover_rate": [0.35] * len(days),
        }
    )

    class _FakeLake:
        async def run_async(self, fn, *args, **kwargs):
            return fn(*args, **kwargs)

        def get_daily_bars(self, symbol, limit=150, is_index=False):
            return df

    class _FakeCache:
        async def get(self, key):
            if key == "intraday:overview:v2:ALL:1":
                return {
                    "gate": {"mode": "STRUCTURAL_DIVERGENCE", "position_cap_pct": 40},
                    "tilt_alert": {"triggered": False},
                }
            return None

    class _DummyAdvisor(TradeAdvisorEngineChecklistMixin):
        def __init__(self) -> None:
            self._market_sync = SimpleNamespace(
                ensure_period_bars=AsyncMock(side_effect=TimeoutError("remote timeout"))
            )
            self._lake = _FakeLake()
            self._tech = TechnicalEngine()
            self._cache = _FakeCache()
            self._risk = SimpleNamespace(
                get_portfolio_overview=AsyncMock(return_value={"total_capital": 500_000.0, "positions": []})
            )
            self._options = SimpleNamespace(
                get_stock_derivatives_fusion=AsyncMock(
                    return_value={
                        "fusion": {"score": 62.0, "regime": "偏多"},
                        "capital_profile": {"profile_code": "inst_accum", "label": "机构温和增配"},
                    }
                )
            )
            self._memory = None
            self._lhb_dynamics = None
            self._policy = None

        async def build_stock_trade_plan(self, symbol: str):
            return {
                "symbol": symbol,
                "name": "贵州茅台",
                "theme": "白酒",
                "current_price": 1540.0,
                "stop_loss_price": 1490.0,
                "target_price_1": 1640.0,
                "risk_level": "green",
                "gate_mode": "STRUCTURAL_DIVERGENCE",
            }

        def compute_concentration_deterministic(self, *, positions, total_capital):
            return {
                "risk_level": "green",
                "dominant_style": "核心消费",
                "dominant_style_weight_pct": 15.0,
                "dominant_style_share_pct": 100.0,
                "stress_test_daily_swing_pct": 1.8,
            }

        async def evaluate_portfolio_quant_risk(self, sim_positions, total_cap, regime_cap_pct=40.0):
            return {"portfolio_heat_pct": 1.2, "max_corr_pair": None}

    adv = _DummyAdvisor()
    res = await adv.run_pre_trade_checklist("600519.SH")
    rr_check = next(c for c in res["checks"] if c["id"] == "rr_overhead")
    deriv_check = next(c for c in res["checks"] if c["id"] == "derivatives_capital")
    assert "数据不足" not in rr_check["summary"]
    assert deriv_check["status"] == "pass"
