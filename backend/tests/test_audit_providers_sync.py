"""阶段 2 精准修复专项单元测试（W1-01/02/03/04/10/11/19/20 + W4-01/02）。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import pytest

from app.core.calendar import CN_TZ, MarketSession, TradingCalendar
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.core.symbol import normalize_symbol
from app.engines.auto_sync import compute_market_breadth_from_lake
from app.engines.market_sync import MarketSyncService
from app.engines.universe import MarketUniverseEngine
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    OrderBookLevel,
    QuoteSnapshot,
)
from app.providers.builtin.akshare_provider import AkShareProvider
from app.providers.builtin.eastmoney import EastmoneyDirectProvider
from app.providers.builtin.fuyao import _normalize_volume_shares
from app.providers.builtin.sina import SinaQuoteProvider
from app.providers.builtin.tencent import TencentQuoteProvider
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake


# ---------------------------------------------------------------------------
# W1-01: market_sync.ensure_daily_bars 盘前/盘中防击穿与严禁半日 K 线落盘
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_w1_01_ensure_daily_bars_blocks_intraday_persist_and_premarket_stampede(
    tmp_path: Path, freeze_market_clock
) -> None:
    """盘中不得将当日未收盘半日 K 线写入 DuckDB，盘前/盘中已有昨日收盘数据时不得击穿缓存。"""
    lake = MarketDataLake(tmp_path / "lake_w101.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'w101.db').as_posix()}")
    await db.initialize()

    today = date(2026, 12, 8)      # 周二
    prev_td = date(2026, 12, 7)    # 周一
    older_td = date(2026, 12, 4)   # 周五

    class _StubRouter:
        def __init__(self) -> None:
            self.calls: list[tuple[date, date]] = []

        async def fetch_daily_bars(
            self,
            symbol: str,
            start_date: date,
            end_date: date,
            is_index: bool = False,
            adjust: str = "qfq",
        ) -> tuple[list[DailyBar], str]:
            self.calls.append((start_date, end_date))
            # 模拟上游忽略 end_date 仍返回当日未收盘半日 K 线
            return (
                [
                    DailyBar(
                        symbol=symbol,
                        trade_date=older_td,
                        open=10.0,
                        high=10.5,
                        low=9.9,
                        close=10.2,
                        volume=1_000_000.0,
                        amount=10_200_000.0,
                    ),
                    DailyBar(
                        symbol=symbol,
                        trade_date=prev_td,
                        open=10.2,
                        high=10.6,
                        low=10.1,
                        close=10.5,
                        volume=1_200_000.0,
                        amount=12_600_000.0,
                    ),
                    DailyBar(
                        symbol=symbol,
                        trade_date=today,
                        open=10.5,
                        high=10.7,
                        low=10.4,
                        close=10.6,
                        volume=400_000.0,
                        amount=4_240_000.0,
                    ),
                ],
                "stub_provider",
            )

    try:
        router = _StubRouter()
        cache = MemoryTTLCache()
        sync = MarketSyncService(router, lake, db, cache=cache)  # type: ignore[arg-type]

        # 1. 盘中（10:30）：首次拉取过滤掉 today 的半日 K 线，DuckDB 仅保留至 prev_td
        freeze_market_clock(datetime(2026, 12, 8, 10, 30, tzinfo=CN_TZ))

        df_intraday, _ = await sync.ensure_daily_bars("600519.SH", limit=30)
        assert len(router.calls) == 1
        assert router.calls[0][1] == prev_td
        assert lake.get_latest_trade_date("600519.SH") == prev_td
        assert today not in df_intraday["trade_date"].to_list()

        # 2. 盘中二次查询（次新股标记已写入 + latest_local == prev_td）：直接命中本地缓存不击穿外网
        df_intraday_2, src_2 = await sync.ensure_daily_bars("600519.SH", limit=30)
        assert len(router.calls) == 1
        assert src_2 == "local_duckdb"
        assert len(df_intraday_2) == 2

        # 3. 盘前（08:45，effective_data_trading_day == prev_td）：直接命中本地缓存不请求外网
        freeze_market_clock(datetime(2026, 12, 8, 8, 45, tzinfo=CN_TZ))
        _, src_pre = await sync.ensure_daily_bars("600519.SH", limit=30)
        assert len(router.calls) == 1
        assert src_pre == "local_duckdb"

        # 4. 15:05 已收盘，但盘后定价交易未结束，不能落盘当日半成品。
        freeze_market_clock(datetime(2026, 12, 8, 15, 5, tzinfo=CN_TZ))
        pending, source = await sync.ensure_daily_bars("600519.SH", limit=30)
        assert len(router.calls) == 1
        assert source == "local_duckdb"
        assert today not in pending["trade_date"].to_list()

        # 5. 15:30 定价交易结束后，才能拉取并持久化当日终盘日线。
        freeze_market_clock(datetime(2026, 12, 8, 15, 30, tzinfo=CN_TZ))
        df_post, _ = await sync.ensure_daily_bars("600519.SH", limit=30)
        assert [end for _, end in router.calls] == [prev_td, today]
        assert lake.get_latest_trade_date("600519.SH") == today
        assert today in df_post["trade_date"].to_list()
    finally:
        await db.close()
        lake.close()


# ---------------------------------------------------------------------------
# W1-02: calendar.effective_quote_datetime 午休返回当日 11:30:00
# ---------------------------------------------------------------------------
def test_w1_02_effective_quote_datetime_lunch_break() -> None:
    """午休时段应返回当日 11:30:00，严禁返回未来 15:00:00 收盘时间。"""
    cal = TradingCalendar(holidays=set())
    lunch_dt = datetime(2026, 12, 8, 12, 15, 30, tzinfo=CN_TZ)
    assert cal.get_session(lunch_dt) == MarketSession.LUNCH_BREAK
    assert cal.effective_quote_datetime(lunch_dt) == datetime(2026, 12, 8, 11, 30, 0, tzinfo=CN_TZ)

    # 盘中返回实时时刻
    morning_dt = datetime(2026, 12, 8, 10, 22, 10, tzinfo=CN_TZ)
    assert cal.effective_quote_datetime(morning_dt) == morning_dt

    # 盘前返回上一交易日 15:00:00
    pre_dt = datetime(2026, 12, 8, 8, 45, 0, tzinfo=CN_TZ)
    assert cal.effective_quote_datetime(pre_dt) == datetime(2026, 12, 7, 15, 0, 0, tzinfo=CN_TZ)

    # 盘后返回当日 15:00:00
    post_dt = datetime(2026, 12, 8, 15, 30, 0, tzinfo=CN_TZ)
    assert cal.effective_quote_datetime(post_dt) == datetime(2026, 12, 8, 15, 0, 0, tzinfo=CN_TZ)


# ---------------------------------------------------------------------------
# W1-03: 东财无挂单量不伪造占位盘口 + universe 校验真实挂单量防涨停误判炸板
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_w1_03_eastmoney_no_fake_orderbook_and_universe_limit_up_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """降级东财行情（无挂单量）时不应构造 volume_lots=0 盘口，涨停数不得归零或误归炸板。"""
    em = EastmoneyDirectProvider()
    try:
        norm = normalize_symbol("600519.SH")
        snap = em._row_to_snapshot(
            {
                "f12": "600519",
                "f14": "贵州茅台",
                "f2": 110.0,
                "f3": 10.0,
                "f4": 10.0,
                "f5": 50000,
                "f6": 550_000_000.0,
                "f15": 110.0,
                "f16": 102.0,
                "f17": 102.0,
                "f18": 100.0,
                "f31": 110.0,
                "f32": 0.0,
            },
            norm,
            datetime(2026, 12, 8, 14, 0, 0, tzinfo=CN_TZ),
        )
        assert snap is not None
        assert snap.bids == []
        assert snap.asks == []
        assert snap.bid1_price == 110.0
    finally:
        await em.close()

    # 构造 3 只触板股：
    # 1) 东财真实涨停股（无盘口） -> 计入涨停，不计炸板
    # 2) 带 volume_lots=0.0 假占位盘口的涨停股 -> 同样视为无有效挂单量，计入涨停，不计炸板
    # 3) 真实五档盘口但卖一在涨停价挂卖单（开板未封死） -> 计入炸板，不计涨停
    q_em_lu = snap
    q_zero_ob_lu = QuoteSnapshot(
        symbol="000001.SZ",
        name="平安银行",
        price=11.0,
        prev_close=10.0,
        open=10.2,
        high=11.0,
        low=10.1,
        pct_chg=10.0,
        volume=1_000_000.0,
        amount=11_000_000.0,
        bids=[OrderBookLevel(price=11.0, volume_lots=0.0)],
        asks=[OrderBookLevel(price=0.0, volume_lots=0.0)],
        source="legacy_zero_ob",
    )
    q_opened_zb = QuoteSnapshot(
        symbol="000002.SZ",
        name="万科A",
        price=11.0,
        prev_close=10.0,
        open=10.1,
        high=11.0,
        low=10.0,
        pct_chg=10.0,
        volume=1_000_000.0,
        amount=11_000_000.0,
        bids=[OrderBookLevel(price=10.99, volume_lots=500.0)],
        asks=[OrderBookLevel(price=11.0, volume_lots=1200.0)],
        source="tencent",
    )

    lake = MarketDataLake(tmp_path / "lake_w103.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'w103.db').as_posix()}")
    await db.initialize()
    try:
        pm = PluginManager()
        router = DataRouter(pm)
        cache = MemoryTTLCache()
        sync = MarketSyncService(router, lake, db, cache=cache)
        uni = MarketUniverseEngine(router, lake, db, sync, cache)

        async def _fake_snapshot(force_refresh: bool = False) -> tuple[list[QuoteSnapshot], str]:
            return [q_em_lu, q_zero_ob_lu, q_opened_zb], "eastmoney"

        async def _fake_spot(_syms: list[str]) -> tuple[list[QuoteSnapshot], str]:
            return [], "none"

        monkeypatch.setattr(uni, "get_market_snapshot", _fake_snapshot)
        monkeypatch.setattr(router, "fetch_spot_quotes", _fake_spot)

        dist = await uni.get_market_breadth_distribution(exclude_st=True)
        assert dist["limit_up_count"] == 2
        assert dist["broken_board_count"] == 1
    finally:
        await db.close()
        lake.close()


# ---------------------------------------------------------------------------
# W1-04: 对数距离与复权场景成交量量纲校准（tencent + fuyao + lake）
# ---------------------------------------------------------------------------
def test_w1_04_volume_unit_log_distance_and_qfq_guard(tmp_path: Path) -> None:
    """前复权因子 >1.99 及高分红老股 >35 时严禁将真实股数误放大 100 倍，同时保留手数误传自愈。"""
    # 1. 腾讯科创板 688981.SH qfq（P_raw/P_qfq = 2.5 与 15.0）：row[5] 已为股数，不得 ×100
    star_qfq_25 = [["2024-06-03", "20.0", "20.0", "20.5", "19.5", "1000000", {}, "0", "5000"]]  # 5000万 / 20 = 250万 (r=2.5)
    star_qfq_15 = [["2021-06-03", "10.0", "10.0", "10.5", "9.5", "1000000", {}, "0", "15000"]]  # 1.5亿 / 10 = 1500万 (r=15.0)
    b_25 = TencentQuoteProvider._parse_kline_rows("688981.SH", star_qfq_25, adjust="qfq")
    b_15 = TencentQuoteProvider._parse_kline_rows("688981.SH", star_qfq_15, adjust="qfq")
    assert b_25[0].volume == pytest.approx(1_000_000.0)
    assert b_15[0].volume == pytest.approx(1_000_000.0)

    # 2. 腾讯普通 A 股 600519.SH：qfq（手 -> 股）、hfq 高复权倍数（手 -> 股）、none 对数距离
    main_qfq = [["2024-06-03", "1500.0", "1500.0", "1520.0", "1490.0", "40000", {}, "0", "600000"]]
    assert TencentQuoteProvider._parse_kline_rows("600519.SH", main_qfq, adjust="qfq")[0].volume == pytest.approx(4_000_000.0)
    # hfq 场景下 close_p=10000（高于真实价 50 倍），est_shares/vol=2.0，仍应严格按手转股
    main_hfq = [["2024-06-03", "10000.0", "10000.0", "10100.0", "9900.0", "40000", {}, "0", "80000"]]
    assert TencentQuoteProvider._parse_kline_rows("600519.SH", main_hfq, adjust="hfq")[0].volume == pytest.approx(4_000_000.0)
    # adjust="none" 对数距离：r=2.5 (<sqrt(100)=10) 判定为股，不乘 100
    none_shares = [["2024-06-03", "10.0", "10.0", "10.5", "9.5", "100000", {}, "0", "250"]]
    assert TencentQuoteProvider._parse_kline_rows("600000.SH", none_shares, adjust="none")[0].volume == pytest.approx(100_000.0)

    # 3. 扶摇 _normalize_volume_shares：r=2.5 对数距离不误乘 100；r=95 手数正确 ×100；qfq 因子 25 直接保原股数
    assert _normalize_volume_shares(100_000.0, 2_500_000.0, 10.0) == pytest.approx(100_000.0)
    assert _normalize_volume_shares(1_000.0, 950_000.0, 10.0) == pytest.approx(100_000.0)
    assert _normalize_volume_shares(100_000.0, 25_000_000.0, 10.0, adjust="qfq") == pytest.approx(100_000.0)

    # 4. DuckDB lake.upsert_daily_bars：高分红老股前复权因子 45 及全序列中的历史 100 倍行均不得误乘 100
    lake = MarketDataLake(tmp_path / "lake_w104.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        lake.upsert_daily_bars(
            [
                # 单行高分红老股 qfq（factor=45 > 35）：严禁 ×100
                {
                    "symbol": "600519.SH",
                    "trade_date": date(2008, 6, 3),
                    "open": 3.95,
                    "high": 4.10,
                    "low": 3.90,
                    "close": 4.00,
                    "volume": 3_000_000.0,
                    "amount": 540_000_000.0,  # 5.4e8 / 4 / 3e6 = 45.0
                },
                # 完整 qfq 批次（最新行 ratio=1.0，早期行 factor=100.0）：识别为股数批次，早期行亦不误 ×100
                {
                    "symbol": "000002.SZ",
                    "trade_date": date(2001, 5, 10),
                    "open": 0.19,
                    "high": 0.21,
                    "low": 0.19,
                    "close": 0.20,
                    "volume": 5_000_000.0,
                    "amount": 100_000_000.0,  # factor=100.0
                },
                {
                    "symbol": "000002.SZ",
                    "trade_date": date(2026, 12, 8),
                    "open": 8.00,
                    "high": 8.20,
                    "low": 7.90,
                    "close": 8.10,
                    "volume": 50_000_000.0,
                    "amount": 405_000_000.0,  # ratio=1.0
                },
                # 单行上游误传『手』（ratio=100 且换算均价落入当日 [low, high]）：正常自愈 ×100
                {
                    "symbol": "000158.SZ",
                    "trade_date": date(2026, 12, 8),
                    "open": 15.0,
                    "high": 15.6,
                    "low": 14.8,
                    "close": 15.27,
                    "volume": 240_667.0,
                    "amount": 367_500_000.0,
                },
            ]
        )
        df_mt = lake.get_daily_bars("600519.SH", limit=5)
        assert float(df_mt["volume"][0]) == pytest.approx(3_000_000.0)

        df_vk = lake.get_daily_bars("000002.SZ", limit=5)
        assert float(df_vk["volume"][0]) == pytest.approx(5_000_000.0)

        df_lots = lake.get_daily_bars("000158.SZ", limit=5)
        assert float(df_lots["volume"][0]) == pytest.approx(24_066_700.0)
    finally:
        lake.close()


# ---------------------------------------------------------------------------
# W1-10: AkShareProvider._parse_index_df 兼容中英文列名且不吞 0.0
# ---------------------------------------------------------------------------
def test_w1_10_akshare_parse_index_df_zh_and_en_and_zero_preservation() -> None:
    """_parse_index_df 同时支持中英文列名，且零值 0.0 不会被 or 吞掉。"""
    df_zh = pd.DataFrame(
        [
            {
                "日期": "2026-12-07",
                "开盘": 3400.0,
                "最高": 3430.0,
                "最低": 3390.0,
                "收盘": 3420.0,
                "成交量": 0.0,
                "成交额": 0.0,
            },
            {
                "日期": "2026-12-08",
                "开盘": 3420.0,
                "最高": 3460.0,
                "最低": 3410.0,
                "收盘": 3454.2,
                "成交量": 123456.0,
                "成交额": 500_000_000_000.0,
            },
        ]
    )
    bars_zh = AkShareProvider._parse_index_df("000001.SH", df_zh)
    assert len(bars_zh) == 2
    assert bars_zh[0].trade_date == date(2026, 12, 7)
    assert bars_zh[0].close == pytest.approx(3420.0)
    assert bars_zh[0].volume == 0.0
    assert bars_zh[0].amount == 0.0
    assert bars_zh[1].pct_chg == pytest.approx(1.0)

    # 英文列名 + 0.0 不被中文备选列覆盖
    df_en = pd.DataFrame(
        [
            {
                "date": "2026-12-08",
                "open": 3420.0,
                "high": 3460.0,
                "low": 3410.0,
                "close": 3450.0,
                "volume": 0.0,
                "成交量": 999999.0,
                "amount": 0.0,
                "成交额": 888888.0,
            }
        ]
    )
    bars_en = AkShareProvider._parse_index_df("000001.SH", df_en)
    assert len(bars_en) == 1
    assert bars_en[0].volume == 0.0
    assert bars_en[0].amount == 0.0


# ---------------------------------------------------------------------------
# W1-11: auto_sync 全市场宽度分周期有效窗口样本数校验与 None 返回
# ---------------------------------------------------------------------------
def test_w1_11_auto_sync_breadth_per_window_denominators_and_none(tmp_path: Path) -> None:
    """MA20/60/120/250 分别以各自满足窗口长度的标的数为分母，无合格样本时返回 None。"""
    lake = MarketDataLake(tmp_path / "lake_w111.duckdb", tmp_path / "parquet")
    lake.initialize()

    class _DummyContainer:
        def __init__(self, lk: MarketDataLake) -> None:
            self.lake = lk

    try:
        # 构造 60 个工作日（2026-09-14 起）
        all_dates: list[date] = []
        cur = date(2026, 9, 14)
        while len(all_dates) < 60:
            if cur.weekday() < 5:
                all_dates.append(cur)
            cur += timedelta(days=1)

        rows: list[dict[str, Any]] = []
        # 2 只长历史标的（60 根 K 线）：1 只持续上涨（站上 MA20 & MA60），1 只持续下跌（跌破 MA20 & MA60）
        for idx, td in enumerate(all_dates):
            px_up = 10.0 + idx * 0.2
            px_dn = 30.0 - idx * 0.2
            rows.append(
                {
                    "symbol": "600001.SH",
                    "trade_date": td,
                    "open": px_up,
                    "high": px_up * 1.01,
                    "low": px_up * 0.99,
                    "close": px_up,
                    "volume": 100_000.0,
                    "amount": 100_000.0 * px_up,
                }
            )
            rows.append(
                {
                    "symbol": "600002.SH",
                    "trade_date": td,
                    "open": px_dn,
                    "high": px_dn * 1.01,
                    "low": px_dn * 0.99,
                    "close": px_dn,
                    "volume": 100_000.0,
                    "amount": 100_000.0 * px_dn,
                }
            )

        # 8 只短历史标的（仅最近 25 根 K 线，均持续上涨 -> 仅计入 cnt20>=15，不计入 cnt60>=50）
        short_dates = all_dates[-25:]
        for s_i in range(8):
            sym = f"60010{s_i}.SH"
            for idx, td in enumerate(short_dates):
                px = 10.0 + idx * 0.3
                rows.append(
                    {
                        "symbol": sym,
                        "trade_date": td,
                        "open": px,
                        "high": px * 1.01,
                        "low": px * 0.99,
                        "close": px,
                        "volume": 100_000.0,
                        "amount": 100_000.0 * px,
                    }
                )

        lake.upsert_daily_bars(rows)
        res = compute_market_breadth_from_lake(
            _DummyContainer(lake),  # type: ignore[arg-type]
            lookback_days=5,
            min_stocks_per_day=10,
        )
        assert res["updated_days"] == 5

        hist = lake.get_market_breadth_history(limit=5)
        latest = hist[-1]
        # MA20 合格样本 10 只（9 上涨 + 1 下跌） -> 90.0%
        assert latest["pct_above_ma20"] == pytest.approx(90.0)
        # MA60 合格样本仅 2 只（1 上涨 + 1 下跌） -> 50.0%（绝非被 8 只短历史股污染为 90.0%）
        assert latest["pct_above_ma60"] == pytest.approx(50.0)
        # MA120 与 MA250 无任何满足 >=100 / >=200 根的标的 -> 必须为 None
        assert latest["pct_above_ma120"] is None
        assert latest["pct_above_ma250"] is None
    finally:
        lake.close()


# ---------------------------------------------------------------------------
# W1-19 + W4-01 + W4-02: 东财 & 新浪资金流、跌停池封板时间修复
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_w1_19_eastmoney_leader_pct_and_dt_seal_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """东财板块资金流不以 f3 冒充领涨股涨幅；跌停池封板时间优先 lbt 且严格校验合法 HHMMSS。"""
    from app.core.http import Push2CooldownGuard

    monkeypatch.setattr("app.providers.builtin.eastmoney.push2_cooldown_guard", Push2CooldownGuard())

    em = EastmoneyDirectProvider()
    await em.close()

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "clist/get" in path:
            fs = request.url.params.get("fs", "")
            if "m:90" in fs:
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "diff": [
                                # 无 f136：leader_pct 必须为 None（不得错填 f3=2.34）
                                {"f14": "半导体", "f3": 2.34, "f6": 1e10, "f62": 5e8, "f184": 5.0, "f204": "中芯国际"},
                                # 有 f136 且领涨股一致：使用真实 f136=9.88
                                {"f14": "机器人", "f3": 1.80, "f6": 8e9, "f62": 3e8, "f184": 3.75, "f128": "埃斯顿", "f136": 9.88, "f204": "埃斯顿"},
                                # f204 与 f128 不一致：不得张冠李戴 f136，置 None
                                {"f14": "军工", "f3": 1.10, "f6": 5e9, "f62": 1e8, "f184": 2.0, "f128": "中航西飞", "f136": 10.0, "f204": "航发动力"},
                            ]
                        }
                    },
                )
            return httpx.Response(200, json={"data": {"diff": []}})
        if "getTopicDTPool" in path:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "pool": [
                            # 正常 5 位 lbt + 干扰封单额 fba=85400000
                            {"c": "000001", "n": "测试A", "p": 10000, "zdp": -10.0, "fba": 85400000, "lbt": 93005, "oc": 0, "hs": 2.0, "amount": 1e8},
                            # 正常 6 位 lbt + 6 位伪时间 fba
                            {"c": "000002", "n": "测试B", "p": 10000, "zdp": -10.0, "fba": 123456, "lbt": 145500, "oc": 1, "hs": 3.0, "amount": 2e8},
                            # 仅有非法 fba 且 lbt 非法（85:40:00） -> 必须返回空串
                            {"c": "000003", "n": "测试C", "p": 10000, "zdp": -10.0, "fba": 854000, "lbt": 854000, "oc": 0, "hs": 1.0, "amount": 5e7},
                        ]
                    }
                },
            )
        return httpx.Response(200, json={"data": {"pool": []}})

    em._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    try:
        sec_flows, _ = await em.fetch_capital_flows_fast({})
        by_th = {r["theme"]: r for r in sec_flows}
        assert by_th["半导体"]["avg_pct_chg"] == pytest.approx(2.34)
        assert by_th["半导体"]["leader_pct"] is None
        assert by_th["机器人"]["leader_pct"] == pytest.approx(9.88)
        assert by_th["军工"]["leader_pct"] is None

        pools = await em.fetch_four_pools_fast("20261208", {})
        dt_by_sym = {r["symbol"]: r for r in pools["limit_down"]}
        assert dt_by_sym["000001.SZ"]["first_seal_time"] == "09:30:05"
        assert dt_by_sym["000002.SZ"]["first_seal_time"] == "14:55:00"
        assert dt_by_sym["000003.SZ"]["first_seal_time"] == ""
    finally:
        await em.close()


@pytest.mark.asyncio
async def test_w4_01_w4_02_w1_19_sina_capital_flows_fixes() -> None:
    """新浪行业均涨优先 avg_changeratio（缺失为 None）；个股过滤 ETF、计算 r1_in-r1_out 且 amt<=0 净占比归零。"""
    sina = SinaQuoteProvider()
    await sina.close()

    def _handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if "ssl_bkzj_bk" in url_str:
            return httpx.Response(
                200,
                json=[
                    {"name": "机械行业", "avg_changeratio": "0.0325", "netamount": "5200000000", "ratioamount": "0.10", "turnover": "5e10", "ts_name": "合锻智能", "ts_changeratio": "0.1002"},
                    {"name": "回退板块", "changeratio": "-0.012", "netamount": "-100000000", "ratioamount": "-0.02", "turnover": "5e9", "ts_name": "示例A", "ts_changeratio": "0.02"},
                    {"name": "零涨幅板块", "avg_changeratio": "0", "netamount": "1000000", "ratioamount": "0.01", "turnover": "1e8"},
                    {"name": "缺失板块", "netamount": "5000000", "ratioamount": "0.01", "turnover": "5e8"},
                ],
            )
        if "ssl_bkzj_ssggzj" in url_str:
            if request.url.params.get("asc") == "1":
                return httpx.Response(200, json=[])
            return httpx.Response(
                200,
                json=[
                    # 债券/货基 ETF 必须过滤
                    {"symbol": "sh511020", "name": "国债ETF平安", "trade": "110.0", "changeratio": "0.0008", "amount": "5e9", "r0_net": "1.1e9"},
                    {"symbol": "sz159915", "name": "创业板ETF", "trade": "2.1", "changeratio": "0.01", "amount": "3e9", "r0_net": "5e8"},
                    # 缺 r1_net 但有 r1_in/r1_out：large_net = r1_in - r1_out，main_net != super_large_net
                    {"symbol": "sh600519", "name": "贵州茅台", "trade": "1500.0", "changeratio": "0.02", "amount": "5000000000", "r0_net": "300000000", "r1_in": "400000000", "r1_out": "250000000"},
                    # 大单明细全缺：super_large_net 置 None 避免两列恒等误导
                    {"symbol": "sz300750", "name": "宁德时代", "trade": "200.0", "changeratio": "0.03", "amount": "2000000000", "r0_net": "200000000"},
                    # 成交额为 0：净流入占比必须为 0.0（严禁除以 1.0 制造天价百分比）
                    {"symbol": "sh601318", "name": "中国平安", "trade": "50.0", "changeratio": "0.0", "amount": "0", "netamount": "90000000", "r0_net": "90000000", "r1_net": "10000000"},
                ],
            )
        return httpx.Response(200, json=[])

    sina._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    try:
        sec_flows, stk_flows = await sina.fetch_capital_flows_fast({})
        sec_by_th = {r["theme"]: r for r in sec_flows}
        assert sec_by_th["机械行业"]["avg_pct_chg"] == pytest.approx(3.25)
        assert sec_by_th["回退板块"]["avg_pct_chg"] == pytest.approx(-1.2)
        assert sec_by_th["零涨幅板块"]["avg_pct_chg"] == pytest.approx(0.0)
        assert sec_by_th["缺失板块"]["avg_pct_chg"] is None

        stk_by_sym = {r["symbol"]: r for r in stk_flows}
        assert "511020.SH" not in stk_by_sym
        assert "159915.SZ" not in stk_by_sym
        assert stk_by_sym["600519.SH"]["large_net"] == pytest.approx(150_000_000.0)
        assert stk_by_sym["600519.SH"]["super_large_net"] == pytest.approx(300_000_000.0)
        assert stk_by_sym["600519.SH"]["main_net_inflow"] == pytest.approx(450_000_000.0)
        assert stk_by_sym["300750.SZ"]["super_large_net"] is None
        assert stk_by_sym["300750.SZ"]["main_net_inflow"] == pytest.approx(200_000_000.0)
        assert stk_by_sym["601318.SH"]["main_net_ratio"] == 0.0
    finally:
        await sina.close()


# ---------------------------------------------------------------------------
# W1-20: router 跨日富化隔离 + 非交易日 1m 分时窗校验 + universe 缓存键 & 盘前跳过
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_w1_20_router_cross_day_enrich_and_non_trading_day_1m_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """跨日 _last_quotes 不得嫁接昨日换手率/量比；非交易日 09:30 不得放行单点残缺 1m 分时。"""
    today = date(2026, 12, 8)
    yesterday = date(2026, 12, 7)
    monkeypatch.setattr("app.providers.router.trading_calendar.today_cn", lambda _now=None: today)

    pm = PluginManager()
    router = DataRouter(pm)

    # 昨日缓存快照
    q_yest = QuoteSnapshot(
        symbol="600519.SH",
        name="贵州茅台",
        price=1500.0,
        prev_close=1490.0,
        pe_ttm=25.0,
        turnover_rate=1.88,
        volume_ratio=2.5,
        updated_at=datetime(yesterday.year, yesterday.month, yesterday.day, 15, 0, 0, tzinfo=CN_TZ),
    )
    router._enrich_and_cache_quotes([q_yest])

    # 今日开盘缺失估值/换手率的快照：不得继承昨日字段
    q_today_raw = QuoteSnapshot(
        symbol="600519.SH",
        name="600519.SH",
        price=1510.0,
        prev_close=1500.0,
        updated_at=datetime(today.year, today.month, today.day, 9, 26, 0, tzinfo=CN_TZ),
    )
    enriched_cross_day = router._enrich_and_cache_quotes([q_today_raw])[0]
    assert enriched_cross_day.turnover_rate is None
    assert enriched_cross_day.volume_ratio is None
    assert enriched_cross_day.pe_ttm is None

    # 同日缓存快照可正常跨源补全
    q_today_rich = QuoteSnapshot(
        symbol="600519.SH",
        name="贵州茅台",
        price=1512.0,
        prev_close=1500.0,
        pe_ttm=25.2,
        turnover_rate=0.42,
        volume_ratio=1.15,
        updated_at=datetime(today.year, today.month, today.day, 9, 31, 0, tzinfo=CN_TZ),
    )
    router._enrich_and_cache_quotes([q_today_rich])
    q_today_tdx = QuoteSnapshot(
        symbol="600519.SH",
        name="600519.SH",
        price=1513.0,
        prev_close=1500.0,
        updated_at=datetime(today.year, today.month, today.day, 9, 32, 0, tzinfo=CN_TZ),
    )
    enriched_same_day = router._enrich_and_cache_quotes([q_today_tdx])[0]
    assert enriched_same_day.name == "贵州茅台"
    assert enriched_same_day.turnover_rate == pytest.approx(0.42)
    assert enriched_same_day.volume_ratio == pytest.approx(1.15)

    # 非交易日（周末）上午 09:30：1m 分时应要求 >=15 根，拒绝 1 根残缺源并降级完整源
    class _StubOnePoint1m(BaseDataProvider):
        provider_id = "stub_1pt"
        priority = 10
        capabilities = {DataCapability.PERIOD_BAR}

        async def fetch_period_bars(self, symbol: str, period: str = "1m", count: int = 240, is_index: bool = False, adjust: str = "qfq") -> list[dict[str, Any]]:
            return [{"time": "09:30", "price": 10.0}]

    class _StubFull1m(BaseDataProvider):
        provider_id = "stub_full"
        priority = 20
        capabilities = {DataCapability.PERIOD_BAR}

        async def fetch_period_bars(self, symbol: str, period: str = "1m", count: int = 240, is_index: bool = False, adjust: str = "qfq") -> list[dict[str, Any]]:
            return [{"time": f"09:{30 + i:02d}", "price": 10.0 + i * 0.01} for i in range(20)]

    pm2 = PluginManager()
    pm2.register(PluginDescriptor(plugin_id="stub_1pt", name="S1", category=PluginCategory.PROVIDER, instance=_StubOnePoint1m()))
    pm2.register(PluginDescriptor(plugin_id="stub_full", name="S2", category=PluginCategory.PROVIDER, instance=_StubFull1m()))
    router2 = DataRouter(pm2)

    monkeypatch.setattr("app.providers.router.trading_calendar.is_trading_day", lambda _d=None: False)

    import datetime as dt_mod

    class _FakeDatetime(dt_mod.datetime):
        @classmethod
        def now(cls, tz: Any = None) -> dt_mod.datetime:
            return dt_mod.datetime(2026, 12, 6, 9, 30, 0, tzinfo=tz or CN_TZ)

    monkeypatch.setattr(dt_mod, "datetime", _FakeDatetime)
    bars_1m, src_1m = await router2.fetch_period_bars("600519.SH", period="1m")
    assert src_1m == "stub_full"
    assert len(bars_1m) == 20


@pytest.mark.asyncio
async def test_w1_20_universe_cache_key_by_day_and_premarket_persist_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """universe:full_a_spot 缓存键按有效交易日隔离；persist_eod_snapshot_to_lake 盘前跳过且用有效交易日。"""
    lake = MarketDataLake(tmp_path / "lake_w120.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'w120.db').as_posix()}")
    await db.initialize()
    try:
        pm = PluginManager()
        router = DataRouter(pm)
        cache = MemoryTTLCache()
        sync = MarketSyncService(router, lake, db, cache=cache)
        uni = MarketUniverseEngine(router, lake, db, sync, cache)

        d1 = date(2026, 12, 7)
        d2 = date(2026, 12, 8)
        fetch_calls = 0

        class _Sec:
            symbol = "600519.SH"

        async def _fake_dir(exclude_bse: bool = False) -> list[Any]:
            return [_Sec()]

        async def _fake_spot(_syms: list[str]) -> tuple[list[QuoteSnapshot], str]:
            nonlocal fetch_calls
            fetch_calls += 1
            return (
                [
                    QuoteSnapshot(
                        symbol="600519.SH",
                        name="贵州茅台",
                        price=1500.0 + fetch_calls,
                        prev_close=1490.0,
                        open=1495.0,
                        high=1510.0,
                        low=1490.0,
                        pct_chg=1.0,
                        volume=1_000_000.0,
                        amount=1_500_000_000.0,
                        source="stub",
                    exchange_timestamp=datetime(
                        2026, 12, 7 if fetch_calls == 1 else 8, 15, 30, tzinfo=CN_TZ
                    ),
                    )
                ],
                "stub",
            )

        monkeypatch.setattr(uni, "get_equity_directory", _fake_dir)
        monkeypatch.setattr(router, "fetch_spot_quotes", _fake_spot)
        monkeypatch.setattr("app.engines.universe.trading_calendar.is_market_live", lambda _now=None: False)

        # 固定为收盘后，午休有独立的缓存分区。
        monkeypatch.setattr("app.engines.universe.trading_calendar.get_session",lambda _now=None:MarketSession.POST_MARKET)
        # 交易日 d1 写入缓存
        monkeypatch.setattr("app.engines.universe.trading_calendar.effective_data_trading_day", lambda _now=None: d1)
        q1, _ = await uni.get_market_snapshot()
        assert fetch_calls == 1
        assert q1[0].price == pytest.approx(1501.0)
        assert await cache.get(f"universe:full_a_spot:{d1.isoformat()}") is not None

        # 切至交易日 d2：必须击穿旧日缓存重新拉取，不得返回昨日快照
        monkeypatch.setattr("app.engines.universe.trading_calendar.effective_data_trading_day", lambda _now=None: d2)
        q2, _ = await uni.get_market_snapshot()
        assert fetch_calls == 2
        assert q2[0].price == pytest.approx(1502.0)

        # 盘前（08:50 PRE_MARKET）即使 allow_intraday=True 也必须直接跳过，不得以今日日期落盘
        monkeypatch.setattr("app.engines.universe.trading_calendar.is_trading_day", lambda _d=None: True)
        monkeypatch.setattr("app.engines.universe.trading_calendar.is_post_close_of_day", lambda _now=None: False)
        monkeypatch.setattr("app.engines.universe.trading_calendar.get_session", lambda _now=None: MarketSession.PRE_MARKET)
        monkeypatch.setattr("app.engines.universe.trading_calendar.effective_data_trading_day", lambda _now=None: d1)
        pre_res = await uni.persist_eod_snapshot_to_lake(allow_intraday=True)
        assert pre_res["source"] == "skipped_pre_market"
        assert pre_res["synced_bars"] == 0
        assert pre_res["synced_valuations"] == 0
        assert lake.get_latest_trade_date("600519.SH") is None

        # 盘后（POST_MARKET）：正常落盘且 trade_date 严格使用 effective_data_trading_day()
        monkeypatch.setattr("app.engines.universe.trading_calendar.is_post_close_of_day", lambda _now=None: True)
        monkeypatch.setattr("app.engines.universe.trading_calendar.get_session", lambda _now=None: MarketSession.POST_MARKET)
        monkeypatch.setattr("app.engines.universe.trading_calendar.effective_data_trading_day", lambda _now=None: d2)
        post_res = await uni.persist_eod_snapshot_to_lake(allow_intraday=True)
        assert post_res["trade_date"] == d2.isoformat()
        assert post_res["persisted_bars"] == 1
        assert lake.get_latest_trade_date("600519.SH") == d2
    finally:
        await db.close()
        lake.close()


@pytest.mark.asyncio
async def test_intraday_1m_cache_day_isolation_and_prev_close_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """1m 分时缓存按有效交易日隔离，且实时行情缺失时通过上一交易日收盘价兜底 prev_close 与涨跌停。"""
    import polars as pl

    from app.engines.technical import TechnicalEngine
    from app.tools.facade import query_kline_with_indicators

    lake = MarketDataLake(tmp_path / "lake_1m_iso.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / '1m_iso.db').as_posix()}")
    await db.initialize()
    try:
        pm = PluginManager()
        router = DataRouter(pm)
        cache = MemoryTTLCache()
        sync = MarketSyncService(router, lake, db, cache=cache)

        d1 = date(2026, 12, 9)
        d2 = date(2026, 12, 10)
        calls = 0

        async def _fake_period_bars(
            symbol: str,
            period: str = "1m",
            count: int = 240,
            is_index: bool = False,
            adjust: str = "qfq",
        ) -> tuple[list[dict[str, Any]], str]:
            nonlocal calls
            calls += 1
            dt_prefix = d1.isoformat() if calls == 1 else d2.isoformat()
            base_px = 10.0 if calls == 1 else 10.5
            return (
                [
                    {
                        "time": f"{dt_prefix} 09:30",
                        "open": base_px,
                        "high": base_px + 0.1,
                        "low": base_px - 0.1,
                        "close": base_px + 0.05,
                        "volume": 10000.0,
                        "amount": base_px * 10000.0,
                        "vwap": base_px,
                    }
                ],
                "stub_1m",
            )

        monkeypatch.setattr(router, "fetch_period_bars", _fake_period_bars)
        monkeypatch.setattr("app.engines.market_sync.trading_calendar.is_market_live", lambda _now=None: True)

        monkeypatch.setattr("app.engines.market_sync.trading_calendar.effective_data_trading_day", lambda _now=None: d1)
        df1, _ = await sync.ensure_period_bars("000001.SZ", period="1m", limit=240)
        assert calls == 1
        assert str(df1["trade_date"][0]).startswith(d1.isoformat())

        # 跨日切到 d2：不得继续复用 d1 的 1m 缓存
        monkeypatch.setattr("app.engines.market_sync.trading_calendar.effective_data_trading_day", lambda _now=None: d2)
        df2, _ = await sync.ensure_period_bars("000001.SZ", period="1m", limit=240)
        assert calls == 2
        assert str(df2["trade_date"][0]).startswith(d2.isoformat())

        # 实时 quote 缺失时，query_kline_with_indicators 应使用上一交易日日线收盘价兜底 prev_close / up_limit / down_limit
        async def _fail_spot(_syms: list[str]) -> tuple[list[QuoteSnapshot], str]:
            raise RuntimeError("spot timeout")

        day_df = pl.DataFrame(
            [
                {
                    "trade_date": date(2026, 12, 8),
                    "open": 9.8,
                    "high": 10.1,
                    "low": 9.7,
                    "close": 9.9,
                    "volume": 100_000.0,
                    "amount": 990_000.0,
                    "pct_chg": 0.5,
                    "turnover_rate": 1.0,
                    "adj_factor": 1.0,
                },
                {
                    "trade_date": d1,
                    "open": 9.9,
                    "high": 10.2,
                    "low": 9.85,
                    "close": 10.0,
                    "volume": 120_000.0,
                    "amount": 1_200_000.0,
                    "pct_chg": 1.01,
                    "turnover_rate": 1.2,
                    "adj_factor": 1.0,
                },
                {
                    "trade_date": d2,
                    "open": 10.5,
                    "high": 10.7,
                    "low": 10.4,
                    "close": 10.6,
                    "volume": 80_000.0,
                    "amount": 848_000.0,
                    "pct_chg": 6.0,
                    "turnover_rate": 0.8,
                    "adj_factor": 1.0,
                },
            ]
        )

        async def _stub_daily(*args: Any, **kwargs: Any) -> tuple[pl.DataFrame, str]:
            return day_df, "stub_daily"

        monkeypatch.setattr(router, "fetch_spot_quotes", _fail_spot)
        monkeypatch.setattr(sync, "ensure_daily_bars", _stub_daily)

        class _MiniContainer:
            def __init__(self) -> None:
                self.data_router = router
                self.market_sync = sync
                self.technical_engine = TechnicalEngine(pm)
                self.db = db
                self.lake = None
                self.risk_engine = None
                self.news_engine = None

        res = await query_kline_with_indicators(_MiniContainer(), "000001.SZ", period="1m", limit=240)  # type: ignore[arg-type]
        assert res["quote"] is None
        assert res["prev_close"] == pytest.approx(10.0)
        assert res["up_limit"] == pytest.approx(11.0)
        assert res["down_limit"] == pytest.approx(9.0)
    finally:
        await db.close()
        lake.close()
