"""V3.0 Sprint 3 后端指标扩容、筹码火焰分布与盘后信号时间轴回放单元测试。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from app.core.calendar import CN_TZ
from app.engines.intraday_strategy import IntradayStrategyEngine
from app.engines.technical import TechnicalEngine
from app.providers.base import QuoteSnapshot
from app.storage.db import DatabaseManager
from app.storage.models import IntradaySignalLog


def _build_synthetic_bars(n: int = 260) -> pl.DataFrame:
    """构造含涨停、炸板、未回补向上缺口、倍量与底部背离特征的合成日线。"""
    start = date(2025, 1, 2)
    dates: list[str] = []
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    vols: list[float] = []
    amts: list[float] = []
    turns: list[float] = []

    px = 10.0
    for i in range(n):
        d = start + timedelta(days=i)
        dates.append(d.isoformat())
        # 温和趋势 + 阶段波动
        step = 0.04 * np.sin(i / 7.0) + 0.015
        o = px
        c = max(2.0, px * (1.0 + step))
        h = max(o, c) * 1.015
        lo = min(o, c) * 0.985
        v = 1_000_000.0

        # 构造第 210 根涨停板 + 倍量柱
        if i == 210:
            o = round(px * 1.01, 2)
            c = round(px * 1.10, 2)
            h = c
            lo = o
            v = 2_500_000.0
        # 构造第 215 根炸板长上影
        elif i == 215:
            o = round(px * 1.02, 2)
            h = round(px * 1.10, 2)
            c = round(px * 1.03, 2)
            lo = round(px * 1.00, 2)
        # 构造第 225 根未回补向上跳空缺口
        elif i == 225:
            o = round(highs[-1] * 1.03, 2)
            lo = o
            c = round(o * 1.04, 2)
            h = round(c * 1.01, 2)
        elif i > 225:
            # 维持在缺口上方确保缺口未回补
            floor_px = highs[224] * 1.02
            o = max(floor_px, px)
            c = max(floor_px + 0.1, o * (1.0 + 0.008 * np.sin(i / 3.0)))
            h = max(o, c) * 1.01
            lo = max(floor_px, min(o, c) * 0.995)

        opens.append(round(o, 2))
        highs.append(round(h, 2))
        lows.append(round(lo, 2))
        closes.append(round(c, 2))
        vols.append(v)
        amts.append(round(v * c, 2))
        turns.append(2.5)
        px = c

    return pl.DataFrame(
        {
            "trade_date": dates,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": vols,
            "amount": amts,
            "turnover_rate": turns,
        }
    )


def test_ind02_03_04_expanded_indicators_gaps_tags_and_chip_profile() -> None:
    """IND-02/03/04：验证 MA30/250、EXPMA/BBI/SAR、CCI/OBV/WR/DMI、涨停炸板标签、未补缺口与筹码火焰明细。"""
    df = _build_synthetic_bars(260)
    eng = TechnicalEngine()
    res = eng.analyze(df, symbol="600519.SH", name="测试龙头")

    inds = res["indicators"]
    for key in (
        "ma30",
        "ma250",
        "expma12",
        "expma50",
        "bbi",
        "sar",
        "mavol5",
        "mavol10",
        "cci14",
        "obv",
        "maobv30",
        "wr10",
        "wr6",
        "dmi_pdi",
        "dmi_mdi",
        "dmi_adx",
        "bias5",
    ):
        assert key in inds, f"缺少指标 {key}"
        assert len(inds[key]) == 260
        assert inds[key][-1] is not None

    # 验证倍量柱与涨停/炸板标签
    assert res["vol_flags"][210] == "double_vol"
    assert res["candle_tags"][210] == "limit_up"
    assert res["candle_tags"][215] == "broken_board"

    # 验证未回补向上跳空缺口识别
    assert any(g["direction"] == "up" for g in res["unfilled_gaps"])

    # 验证 TD Sequential 输出范围 [-9, 9]
    td_non_null = [v for v in res["td_seq"] if v is not None]
    assert len(td_non_null) > 0
    assert all(-9 <= v <= 9 and v != 0 for v in td_non_null)

    # 验证筹码分布火焰图分桶明细（IND-04）
    chip = res["chip_summary"]
    assert chip is not None
    assert len(chip["bins_price"]) == 80
    assert len(chip["bins_prob"]) == 80
    assert len(chip["bins_profit"]) == 80
    assert abs(sum(chip["bins_prob"]) - 100.0) < 1.0


def test_ind03_divergence_detection_finds_bullish_divergence() -> None:
    """IND-03：股价创新低但动量低点抬高时，能够自动检出底背离坐标。"""
    n = 70
    start = date(2026, 1, 1)
    # 构造急跌 → 反弹 → 缓跌略创新低（动量显著底背离）
    closes = [20.0] * 15
    # 第一浪急杀至 12.0
    for k in range(1, 16):
        closes.append(20.0 - k * 0.53)
    # 中继反弹至 15.5
    for _k in range(1, 11):
        closes.append(closes[-1] + 0.35)
    # 第二浪缓跌微破前低至 11.7（斜率远弱于第一浪）
    for _k in range(1, 21):
        closes.append(closes[-1] - 0.19)
    # 尾段企稳反弹
    while len(closes) < n:
        closes.append(closes[-1] + 0.30)

    c_arr = np.asarray(closes[:n], dtype=np.float64)
    df = pl.DataFrame(
        {
            "trade_date": [(start + timedelta(days=i)).isoformat() for i in range(n)],
            "open": (c_arr * 1.002).tolist(),
            "high": (c_arr * 1.015).tolist(),
            "low": (c_arr * 0.985).tolist(),
            "close": c_arr.tolist(),
            "volume": [1_000_000.0] * n,
            "amount": (c_arr * 1_000_000.0).tolist(),
        }
    )
    res = TechnicalEngine().analyze(df)
    divs = res["divergences"]
    assert any(d["kind"] == "bottom" for d in divs)


@pytest.mark.asyncio
async def test_ux04_post_market_replay_and_evening_timestamp_clamp(tmp_path: Path) -> None:
    """UX-04：休市时间戳严禁出现晚间 19:xx，且盘后可从归档表回放信号并核算收盘浮盈%。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'replay_test.db'}")
    await db.initialize()

    eng = IntradayStrategyEngine.__new__(IntradayStrategyEngine)
    eng._db = db
    eng._signal_first_ts = {}

    evening_dt = datetime(2026, 11, 27, 19, 52, 15, tzinfo=CN_TZ)
    clamped = eng._pin_triggered_at("2026-11-27", "strat_06_seal_quality", "000158.SZ", evening_dt)
    assert clamped == "15:00:00"

    async with db.session() as sess:
        sess.add(
            IntradaySignalLog(
                signal_id="2026-11-27:strat_01_leader_arb:000158.SZ",
                trade_date="2026-11-27",
                strategy_id="strat_01_leader_arb",
                strategy_name="主线龙头套利",
                sub_tag="前排助攻",
                triggered_at="09:42:10",
                symbol="000158.SZ",
                name="常山北明",
                theme="华为鸿蒙",
                trigger_price=20.0,
                vwap=19.8,
                dist_vwap_pct=1.01,
                confidence_score=88.5,
                entry_zone="¥19.80 ~ ¥20.20",
                stop_loss_price=19.2,
                stop_rule="破VWAP止损",
                reasons_json='["龙头涨停助攻"]',
            )
        )

    q_map = {
        "000158.SZ": QuoteSnapshot(
            symbol="000158.SZ",
            name="常山北明",
            price=21.2,
            prev_close=19.5,
            open=19.6,
            high=21.4,
            low=19.5,
            change=1.7,
            pct_chg=8.72,
            volume=10_000_000,
            amount=200_000_000,
            source="test",
            updated_at=evening_dt,
        )
    }
    timeline, replay_td = await eng._load_post_market_replay(
        td_str="2026-11-27", quote_map=q_map
    )
    assert replay_td == "2026-11-27"
    assert len(timeline) == 1
    assert timeline[0]["triggered_at"] == "09:42:10"
    assert timeline[0]["close_price"] == 21.2
    assert timeline[0]["post_trigger_pnl_pct"] == 6.0

    await db.close()
