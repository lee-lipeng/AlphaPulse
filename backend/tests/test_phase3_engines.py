"""Phase 3 核心引擎单元测试（FR-06, FR-08, FR-09, FR-10, FR-11, FR-13）。"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import polars as pl
import pytest

from app.core.calendar import trading_calendar
from app.core.plugin_manager import PluginManager
from app.engines.etf_national import BROAD_ETF_CATALOG, NationalEtfEngine
from app.engines.news_catalyst import NewsCatalystEngine
from app.engines.screener import ScreenerEngine
from app.engines.technical import TechnicalEngine
from app.engines.trend_sides import TrendAndSidesEngine
from app.providers.base import DailyBar, QuoteSnapshot
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake


class _StubRouter:
    """确定性离线数据源桩，覆盖日 K 线与实时快照。"""

    def __init__(self, mode: str = "uptrend") -> None:
        self._mode = mode

    async def fetch_spot_quotes(self, symbols: list[str]) -> tuple[list[QuoteSnapshot], str]:
        out: list[QuoteSnapshot] = []
        # 保持实时价格与 110 日连续日线的最新收盘价一致（uptrend≈16.4, crash≈7.4）
        cur_p = 16.5 if self._mode == "uptrend" else 7.1
        prev_p = 16.1 if self._mode == "uptrend" else 7.5
        for sym in symbols:
            out.append(
                QuoteSnapshot(
                    symbol=sym,
                    name=f"测试-{sym}",
                    price=cur_p,
                    prev_close=prev_p,
                    open=cur_p * 0.995,
                    high=cur_p * 1.01,
                    low=cur_p * 0.99,
                    pct_chg=round((cur_p - prev_p) / prev_p * 100.0, 2),
                    volume=2_500_000.0,
                    amount=3_200_000_000.0,
                )
            )
        return out, "stub"

    async def fetch_daily_bars(
        self, symbol: str, start_date: date, end_date: date, is_index: bool = False, adjust: str = "qfq"
    ) -> tuple[list[DailyBar], str]:
        bars: list[DailyBar] = []
        base = date.today() - timedelta(days=140)
        price = 10.0
        for i in range(110):
            dt = base + timedelta(days=i)
            if self._mode == "uptrend":
                price = round(price * 1.0045, 4)
                vol = 1_000_000.0 * (1.4 if i >= 105 else 1.0)
            else:
                # 前 95 日横盘震荡，最后 15 日放量急跌，用于触发防接飞刀熔断
                price = round(price * (0.975 if i >= 95 else 1.001), 4)
                vol = 1_000_000.0 * (1.8 if i >= 100 else 1.0)
            bars.append(
                DailyBar(
                    symbol=symbol,
                    trade_date=dt,
                    open=round(price * 0.995, 4),
                    high=round(price * 1.012, 4),
                    low=round(price * 0.988, 4),
                    close=price,
                    volume=vol,
                    amount=round(price * vol, 2),
                    pct_chg=0.45 if self._mode == "uptrend" else (-2.5 if i >= 95 else 0.1),
                )
            )
        return bars, "stub"


class _StubMarketSync:
    def __init__(self, router: _StubRouter) -> None:
        self._router = router

    async def ensure_daily_bars(
        self,
        symbol: str,
        lookback_days: int = 420,
        limit: int = 360,
        adjust: str = "qfq",
        force_refresh: bool = False,
    ) -> tuple[pl.DataFrame, str]:
        bars, src = await self._router.fetch_daily_bars(
            symbol, date.today() - timedelta(days=lookback_days), date.today(), False, adjust
        )
        return pl.DataFrame([b.model_dump() for b in bars]).tail(limit), src


def test_duckdb_phase3_tables(tmp_path: Path) -> None:
    """验证 DuckDB 宽基 ETF 份额表与市场宽度表幂等写入与升序查询。"""
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        cnt = lake.upsert_etf_shares(
            [
                {
                    "symbol": "510300.SH",
                    "trade_date": date(2026, 11, 20),
                    "shares": 89_000_000_000.0,
                    "nav": 4.0,
                    "net_flow_yuan": 1_200_000_000.0,
                    "close": 4.0,
                    "amount": 5_500_000_000.0,
                    "pct_chg": 0.8,
                }
            ]
        )
        assert cnt == 1
        hist = lake.get_etf_share_history("510300.SH")
        assert len(hist) == 1
        assert hist[0]["net_flow_yuan"] == pytest.approx(1_200_000_000.0)

        bcnt = lake.upsert_market_breadth(
            [
                {
                    "trade_date": date(2026, 11, 20),
                    "pct_above_ma20": 62.5,
                    "pct_above_ma60": 54.0,
                    "pct_above_ma120": 48.0,
                    "pct_above_ma250": 41.0,
                    "nh_count": 5,
                    "nl_count": 1,
                    "nh_nl_diff": 4,
                    "regime": "健康多头宽度",
                }
            ]
        )
        assert bcnt == 1
        bhist = lake.get_market_breadth_history()
        assert len(bhist) == 1
        assert bhist[0]["regime"] == "健康多头宽度"
    finally:
        lake.close()


@pytest.mark.asyncio
async def test_left_right_analyzer_uptrend_vs_falling_knife(tmp_path: Path) -> None:
    """验证右侧趋势识别与左侧「防接飞刀」硬熔断逻辑。"""
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    pm = PluginManager()
    tech = TechnicalEngine(pm)
    cache = MemoryTTLCache()

    try:
        up_router = _StubRouter(mode="uptrend")
        up_engine = TrendAndSidesEngine(up_router, lake, _StubMarketSync(up_router), tech, cache)
        res_up = await up_engine.analyze_left_right("688981.SH")
        assert res_up["right_side"]["score"] >= 70.0
        assert res_up["left_side"]["knife_risk_triggered"] is False
        assert res_up["right_side"]["risk_reward_ratio"] > 0

        dn_router = _StubRouter(mode="crash")
        dn_engine = TrendAndSidesEngine(dn_router, lake, _StubMarketSync(dn_router), tech, cache)
        res_dn = await dn_engine.analyze_left_right("688981.SH")
        assert res_dn["left_side"]["knife_risk_triggered"] is True
        assert res_dn["left_side"]["score"] <= 42.0
        assert len(res_dn["left_side"]["knife_warnings"]) >= 1
    finally:
        lake.close()


@pytest.mark.asyncio
async def test_national_etf_strict_flow_and_intervention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证 18 大宽基 ETF 严格真实份额净流与国家队三因子（含尾盘/IOPV）护盘监测模型。"""
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        # 预先写入 12 日真实交易所披露份额测试样本（锚定最新已收盘交易日，避免周一盘中或长假后落入 T-1 截断窗口外）
        end_dt = trading_calendar.latest_completed_trading_day()
        sample_days = [trading_calendar.add_trading_days(end_dt, -d) for d in range(11, -1, -1)]
        lake.upsert_etf_shares(
            [
                {
                    "symbol": "510300.SH",
                    "trade_date": dt,
                    "shares": (80_000_000_000.0 + i * 200_000_000.0),
                    "nav": 4.0 + i * 0.01,
                    "net_flow_yuan": 800_000_000.0,
                    "close": 4.0 + i * 0.01,
                    "amount": 5_000_000_000.0,
                    "pct_chg": 0.5,
                }
                for i, dt in enumerate(sample_days)
            ]
        )
        router = _StubRouter(mode="uptrend")
        engine = NationalEtfEngine(router, lake, _StubMarketSync(router), MemoryTTLCache())

        async def _no_ext_shares(_syms):
            return {}

        async def _no_ext_iopv(_syms):
            return {}

        async def _no_ext_holders(_cat):
            return (
                [
                    {
                        "symbol": "601318.SH",
                        "name": "中国平安",
                        "holder_name": "中央汇金资产管理有限责任公司",
                        "holder_category": "中央汇金",
                        "report_period": "2025三季报",
                        "holding_ratio_pct": 4.7,
                        "est_market_value_yi": 260.0,
                        "change_type": "不变",
                        "change_desc": "季报公开披露",
                    }
                ],
                "live",
            )

        monkeypatch.setattr(engine, "_fetch_official_exchange_shares", _no_ext_shares)
        monkeypatch.setattr(engine, "_fetch_live_etf_iopv_map", _no_ext_iopv)
        monkeypatch.setattr(engine, "_load_real_national_holdings", _no_ext_holders)

        res = await engine.get_overview(focus_symbol="510300.SH", holder_category="中央汇金")
        assert len(res["etf_matrix"]) == len(BROAD_ETF_CATALOG)
        assert len(res["index_aggregates"]) >= 6
        assert len(res["focus_series"]) >= 11
        assert res["intervention_monitor"]["weights"] == {
            "volume_and_tail": 50,
            "direction_and_iopv": 20,
            "share": 30,
        }
        assert 0.0 <= res["intervention_monitor"]["overall_score"] <= 100.0
        assert all(h["holder_category"] == "中央汇金" for h in res["national_holdings"])
    finally:
        lake.close()


@pytest.mark.asyncio
async def test_news_catalyst_classification_and_dedup(tmp_path: Path) -> None:
    """验证消息面重要度评级（S/A/B/C）、情绪打分、实体抽取与数据库去重。"""
    imp, sent, score, syms, themes = NewsCatalystEngine.classify_article(
        "央行宣布降准 0.5 个百分点，半导体龙头中芯国际业绩预增超预期",
        "重磅利好落地，芯片与人工智能算力板块迎来资金净流入。",
    )
    assert imp == "S"
    assert sent == "bullish"
    assert score > 0
    assert "688981.SH" in syms
    assert "半导体/芯片" in themes

    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'news.db').as_posix()}")
    await db.initialize()
    try:
        engine = NewsCatalystEngine(_StubRouter(), db, MemoryTTLCache())
        feed = await engine.get_news_feed(force_refresh=True)
        assert feed["stats"]["total"] > 0
        assert len(feed["items"]) > 0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_screener_dsl_crud_and_lightweight_backtest(tmp_path: Path) -> None:
    """验证多策略选股 DSL 评估、自定义策略落库 CRUD 与 T+1/3/5/10 轻量化历史验证。"""
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'screen.db').as_posix()}")
    await db.initialize()
    try:
        router = _StubRouter(mode="uptrend")
        pm = PluginManager()
        engine = ScreenerEngine(
            router, lake, db, _StubMarketSync(router), TechnicalEngine(pm), pm, MemoryTTLCache()
        )
        # 1. 保存并读取自定义策略
        saved = await engine.save_custom_strategy(
            {
                "name": "测试均线多头",
                "category": "自定义策略",
                "description": "单元测试验证",
                "dsl": {
                    "logic": "AND",
                    "rules": [
                        {"field": "above_ma20", "op": "==", "value": 1},
                        {"field": "ret_20d", "op": ">", "value": 0},
                    ],
                },
            }
        )
        sid = saved["strategy_id"]
        listing = await engine.list_strategies()
        assert any(s["strategy_id"] == sid for s in listing["strategies"])

        # 2. 运行扫描 + 轻量化历史验证
        run_res = await engine.run_screen(strategy_id=sid, run_backtest=True)
        assert run_res["scanned_count"] > 0
        assert run_res["matched_count"] > 0
        assert run_res["validation"] is not None
        assert len(run_res["validation"]["horizons"]) == 4

        # 3. 删除自定义策略
        assert await engine.delete_custom_strategy(sid) is True
    finally:
        await db.close()
        lake.close()


@pytest.mark.asyncio
async def test_national_etf_legacy_purge_official_nav_and_deep_analysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证旧版 legacy 脏份额自动隔离清除、官方单位净值核算、长周期合并序列与国家队深度成本/阶段推演。"""
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        # 1. 预先写入旧版模拟脏份额 (890亿份, source='legacy')
        end_dt = trading_calendar.latest_completed_trading_day()
        base_dt = end_dt - timedelta(days=45)
        lake.upsert_etf_shares(
            [
                {
                    "symbol": "510300.SH",
                    "trade_date": base_dt + timedelta(days=i),
                    "shares": 89_000_000_000.0,
                    "nav": 4.4,
                    "net_flow_yuan": 0.0,
                    "close": 4.4,
                    "amount": 4_000_000_000.0,
                    "pct_chg": 0.0,
                    "source": "legacy",
                }
                for i in range(10)
            ]
        )

        # 2. 注入官方交易所真实份额（锚定最新已收盘交易日，避免周一盘中或长假后落入 T-1 截断窗口外）
        official_days = [trading_calendar.add_trading_days(end_dt, -d) for d in range(10, -1, -1)]
        official_shares = {
            "510300.SH": [
                (dt, (250.0 + idx * 10.0) * 1e8) for idx, dt in enumerate(official_days)
            ],
            "159919.SZ": [
                (dt, (200.0 + idx * 5.0) * 1e8) for idx, dt in enumerate(official_days)
            ],
        }
        official_navs = {
            "510300.SH": {dt: round(3.90 + idx * 0.02, 4) for idx, dt in enumerate(official_days)},
            "159919.SZ": {dt: round(4.10 + idx * 0.02, 4) for idx, dt in enumerate(official_days)},
        }

        router = _StubRouter(mode="uptrend")
        engine = NationalEtfEngine(router, lake, _StubMarketSync(router), MemoryTTLCache())

        async def _stub_official_shares(_syms):
            return official_shares

        async def _stub_official_nav(_syms):
            return official_navs

        async def _stub_iopv(_syms):
            return {"510300.SH": {"iopv": 4.10, "premium_pct": 0.15, "shares": 0.0}}

        async def _stub_multi_q_holders(_cat):
            return (
                [
                    {
                        "symbol": "601398.SH",
                        "name": "工商银行",
                        "holder_name": "中央汇金投资有限责任公司",
                        "holder_category": "中央汇金",
                        "report_period": "2026Q3 (20260930)",
                        "announce_date": "20260930",
                        "holding_shares_wan": 12000000.0,
                        "holding_ratio_pct": 34.79,
                        "est_market_value_yi": 11400.0,
                        "change_type": "增持",
                        "change_desc": "增持 +500.00万股 (+0.04%)",
                    },
                    {
                        "symbol": "601398.SH",
                        "name": "工商银行",
                        "holder_name": "中央汇金投资有限责任公司",
                        "holder_category": "中央汇金",
                        "report_period": "2026Q2 (20260630)",
                        "announce_date": "20260630",
                        "holding_shares_wan": 11995000.0,
                        "holding_ratio_pct": 34.78,
                        "est_market_value_yi": 11100.0,
                        "change_type": "不变",
                        "change_desc": "持股不变",
                    },
                ],
                "disclosed_quarterly",
            )

        monkeypatch.setattr(engine, "_fetch_official_exchange_shares", _stub_official_shares)
        monkeypatch.setattr(engine, "_fetch_official_nav_history", _stub_official_nav)
        monkeypatch.setattr(engine, "_fetch_live_etf_iopv_map", _stub_iopv)
        monkeypatch.setattr(engine, "_load_real_national_holdings", _stub_multi_q_holders)

        res = await engine.get_overview(focus_symbol="510300.SH", window_days=250)

        # 旧版 890亿份 legacy 脏数据应已被彻底隔离/清除，绝不产生负向假断崖
        row_300 = next(r for r in res["etf_matrix"] if r["symbol"] == "510300.SH")
        assert row_300["shares_yi"] == pytest.approx(350.0, abs=0.01)
        assert row_300["shares_change_1d_yi"] == pytest.approx(10.0, abs=0.01)
        assert row_300["nav"] == pytest.approx(4.10, abs=1e-4)
        # 严格按 NetFlow = +10亿份 * 4.10官方净值 = +41.0亿元核算
        assert row_300["net_flow_1d"] == pytest.approx(41.0e8, rel=1e-3)
        assert row_300["net_flow_20d"] > 0
        assert row_300["premium_rate_pct"] == pytest.approx(0.15, abs=1e-3)

        # 跟踪指数合并行必须包含 lead_symbol 与 total_shares_yi
        agg_300 = next(a for a in res["index_aggregates"] if a["index_name"] == "沪深300")
        assert agg_300["lead_symbol"] == "510300.SH"
        assert agg_300["total_shares_yi"] == pytest.approx(600.0, abs=0.1)

        # 验证国家队深度分析（阶段、成本锚、事件轴、多季度时间线）
        deep = res["deep_analysis"]
        assert deep["regime_phase"] in ("大规模逆势回补期", "稳步吸筹建仓期")
        assert len(deep["cost_anchors"]) >= 2
        anchor_300 = next(a for a in deep["cost_anchors"] if a["symbol"] == "510300.SH")
        assert anchor_300["min_shares_yi"] == pytest.approx(250.0, abs=0.1)
        assert anchor_300["max_shares_yi"] == pytest.approx(350.0, abs=0.1)
        assert 3.90 < anchor_300["est_cost_nav"] <= 4.10
        assert len(deep["intervention_events"]) >= 1
        assert deep["intervention_events"][0]["lead_symbol"] in ("510300.SH", "159919.SZ")
        assert len(res["focus_index_series"]) == len(official_days)
        assert len(res["report_periods"]) == 2
        assert len(res["holdings_timeline"]) == 2

        # 验证深历史缺失日 K 线时，收盘价与当日涨跌幅自动由连续官方单位净值回推（绝不串用当日现价）
        hist_no_bars, _ = engine._sync_real_share_series(
            sym="510050.SH",
            df=pl.DataFrame(),
            spot=QuoteSnapshot(
                symbol="510050.SH",
                name="华夏上证50ETF",
                price=9.999,
                prev_close=9.9,
                open=9.9,
                high=10.0,
                low=9.8,
                pct_chg=1.0,
                volume=1e6,
                amount=1e7,
            ),
            official_history=[
                (date(2025, 1, 2), 100e8),
                (date(2025, 1, 3), 110e8),
            ],
            nav_map={
                date(2025, 1, 2): 2.5000,
                date(2025, 1, 3): 2.6000,
            },
            window_days=500,
        )
        assert len(hist_no_bars) == 2
        assert hist_no_bars[0]["close"] == pytest.approx(2.5, abs=1e-4)
        assert hist_no_bars[1]["close"] == pytest.approx(2.6, abs=1e-4)
        assert hist_no_bars[1]["pct_chg"] == pytest.approx(4.0, abs=0.05)
    finally:
        lake.close()
