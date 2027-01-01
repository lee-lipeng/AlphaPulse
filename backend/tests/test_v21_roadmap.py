"""Roadmap v2.1 实战交易能力专项单元测试（OPT-02 / OPT-09 / OPT-11 / OPT-15 / OPT-18 / OPT-19 / OPT-22）。"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from app.core.calendar import CN_TZ
from app.core.symbol import calc_limit_prices, get_regulatory_benchmark
from app.engines.market_sync import MarketSyncService
from app.engines.news_catalyst import NewsCatalystEngine
from app.engines.risk_radar import RiskRadarEngine, classify_announcement_title
from app.providers.base import DailyBar, QuoteSnapshot
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake


def test_limit_prices_and_regulatory_benchmarks() -> None:
    """验证主板10%、科创创业20%、北交30%、ST 5%及场内ETF 3位小数涨跌停价计算（OPT-09 & OPT-11）。"""
    # 主板 10%
    assert calc_limit_prices(10.00, "600519.SH", "贵州茅台") == (11.0, 9.0)
    # ST 5%
    assert calc_limit_prices(10.00, "600001.SH", "*ST测试", trade_date=date(2026, 7, 3)) == (10.5, 9.5)
    # 科创板 20%
    assert calc_limit_prices(50.00, "688981.SH", "中芯国际") == (60.0, 40.0)
    # 北交所 30%
    assert calc_limit_prices(20.00, "830799.BJ", "艾融软件") == (26.0, 14.0)
    # 场内 ETF 3位小数 10%
    assert calc_limit_prices(3.956, "510300.SH", "沪深300ETF") == (4.352, 3.56)

    # 严重异常波动官方对标指数映射（深证A指 399107 / 创业板综 399102 / 上证A指 000002 / 科创50 000688）
    assert get_regulatory_benchmark("688256.SH") == "000688.SH"
    assert get_regulatory_benchmark("300308.SZ") == "399102.SZ"
    assert get_regulatory_benchmark("600519.SH") == "000002.SH"
    assert get_regulatory_benchmark("002594.SZ") == "399107.SZ"


@pytest.mark.asyncio
async def test_opt02_ex_dividend_continuity_guard(tmp_path: Path, freeze_market_clock) -> None:
    """重叠日复权收盘价变化，且完整窗口覆盖目标日，才能重校准。"""
    freeze_market_clock(datetime(2026, 12, 16, 15, 35, tzinfo=CN_TZ))
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'sync.db').as_posix()}")
    await db.initialize()

    d1, d2 = date(2026, 12, 14), date(2026, 12, 15)
    # 先在本地写入除权前的旧前复权收盘价 100.00
    lake.upsert_daily_bars(
        [
            {
                "symbol": "600519.SH",
                "trade_date": d1,
                "open": 99.0,
                "high": 101.0,
                "low": 98.0,
                "close": 100.0,
                "volume": 10000.0,
                "amount": 1000000.0,
            },
            {
                "symbol": "600519.SH",
                "trade_date": d2,
                "open": 100.0,
                "high": 102.0,
                "low": 99.0,
                "close": 101.0,
                "volume": 10000.0,
                "amount": 1010000.0,
            },
        ]
    )

    class _ExDivRouter:
        def __init__(self) -> None:
            self.calls: list[tuple[date, date]] = []

        async def fetch_daily_bars(
            self, symbol: str, start_date: date, end_date: date, is_index: bool = False, adjust: str = "qfq"
        ):
            self.calls.append((start_date, end_date))
            # 模拟今日发生分红除权，重叠交易日 d2 的最新前复权价变为 96.00（跳变 ~4.95% > 0.15%）
            return (
                [
                    DailyBar(
                        symbol=symbol,
                        trade_date=d1,
                        open=94.0,
                        high=96.0,
                        low=93.0,
                        close=95.0,
                        volume=10000.0,
                        amount=950000.0,
                    ),
                    DailyBar(
                        symbol=symbol,
                        trade_date=d2,
                        open=95.0,
                        high=97.0,
                        low=94.0,
                        close=96.0,
                        volume=10000.0,
                        amount=960000.0,
                    ),
                    DailyBar(
                        symbol=symbol,
                        trade_date=date(2026, 12, 16),
                        open=96.0,
                        high=98.0,
                        low=95.0,
                        close=97.0,
                        volume=10000.0,
                        amount=970000.0,
                    ),
                ],
                "mock_qfq",
            )

    try:
        router = _ExDivRouter()
        sync = MarketSyncService(router, lake, db)
        # 使用增量同步模式（force_refresh=False），使 latest_local < last_trading_day 触发重叠窗口连续性检查
        df, src = await sync.ensure_daily_bars("600519.SH", lookback_days=120, limit=30, force_refresh=False)
        # 第一次增量拉取发现重叠日跳变，自动触发第二次全窗口拉取并标记 recalibrated
        assert len(router.calls) == 2
        assert "recalibrated" in src
        closes = df["close"].to_list()
        assert closes[0] == pytest.approx(95.0)
        assert closes[1] == pytest.approx(96.0)
        assert closes[2] == pytest.approx(97.0)
        assert lake.get_qfq_verified_through("600519.SH") == date(2026, 12, 16)
    finally:
        await db.close()
        lake.close()


def test_opt15_announcement_risk_and_opt22_chinese_negation() -> None:
    """验证公告红黄绿排雷分级与中文金融否定词组反转打分（OPT-15 & OPT-22）。"""
    # 公告排雷分级
    assert classify_announcement_title("关于收到中国证监会立案告知书的公告")[1] == "red"
    assert classify_announcement_title("控股股东减持股份预披露公告")[1] == "red"
    assert classify_announcement_title("关于控股股东自愿承诺不减持公司股份的公告") == (
        "回购/增持/催化",
        "green",
    )
    assert classify_announcement_title("关于收到上海证券交易所问询函的公告")[1] == "yellow"

    # 新闻中文否定语义修正：「不减持」为利好而非利空，「终止重大资产重组」为利空而非利好
    _, sent_pos, score_pos, _, _ = NewsCatalystEngine.classify_article(
        "大股东承诺未来12个月不减持公司股份",
        "公司控股股东发布自愿不减持承诺公告，彰显长期发展信心。",
    )
    assert sent_pos == "bullish"
    assert score_pos > 0

    _, sent_neg, score_neg, _, _ = NewsCatalystEngine.classify_article(
        "公司宣布终止重大资产重组事项",
        "因交易双方未能就核心条款达成一致，公司决定终止重大资产重组并取消相关方案。",
    )
    assert sent_neg == "bearish"
    assert score_neg < 0


@pytest.mark.asyncio
async def test_opt18_portfolio_and_opt19_position_sizer(tmp_path: Path) -> None:
    """验证以损定仓科创板200股起购规则及本地模拟持仓止损破位风控（OPT-18 & OPT-19）。"""
    # 1. 主板百股整手与净盈亏比测算
    res_main = RiskRadarEngine.calculate_position_size(
        capital=500_000.0,
        risk_pct=1.5,  # 最大容忍亏损 7500 元
        raw_symbol="002371.SZ",
        entry_price=100.0,
        stop_loss_price=92.0,  # 每股含摩擦风险 ≈ 8.19 元 -> ~915股 -> 整手 900 股
        target_price=124.0,
    )
    assert res_main["suggested_shares"] == 900
    assert res_main["suggested_lots"] == 9
    assert res_main["risk_reward_ratio"] is not None and res_main["risk_reward_ratio"] > 2.5

    # 2. 科创板不足 200 股门槛时自动拦截为 0 股并给出警告
    res_star_small = RiskRadarEngine.calculate_position_size(
        capital=50_000.0,
        risk_pct=1.0,  # 预算 500 元
        raw_symbol="688256.SH",
        entry_price=500.0,
        stop_loss_price=470.0,  # 每股风险 ~30.95 元 -> ~16 股 < 200 股
    )
    assert res_star_small["suggested_shares"] == 0
    assert any("200 股" in w for w in res_star_small["warnings"])

    # 3. 本地模拟持仓 CRUD 与硬止损破位红灯预警
    lake = MarketDataLake(tmp_path / "pf.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'pf.db').as_posix()}")
    await db.initialize()

    class _DropQuoteRouter:
        async def fetch_spot_quotes(self, symbols: list[str]):
            return (
                [
                    QuoteSnapshot(
                        symbol=s,
                        name="测试持仓股",
                        price=18.20,  # 低于止损价 19.00
                        prev_close=19.50,
                        open=19.20,
                        high=19.30,
                        low=18.10,
                        pct_chg=-6.67,
                        volume=100000.0,
                        amount=1820000.0,
                    )
                    for s in symbols
                ],
                "stub",
            )

    try:
        engine = RiskRadarEngine(_DropQuoteRouter(), lake, db, MemoryTTLCache())
        await engine.set_total_capital(200_000.0)
        pf = await engine.upsert_position(
            raw_symbol="300308.SZ",
            shares=2000,
            avg_cost=20.00,
            stop_loss=19.00,
            theme="CPO/光模块",
        )
        assert pf["position_count"] == 1
        assert pf["positions"][0]["stop_breached"] is True
        assert any("止损" in w for w in pf["discipline_warnings"])

        pf_after_del = await engine.delete_position("300308.SZ")
        assert pf_after_del["position_count"] == 0
    finally:
        await db.close()
        lake.close()
