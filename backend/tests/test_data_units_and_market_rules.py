"""行情数据单位、交易规则与聚合口径回归测试（DATA-FIX-01 ~ DATA-FIX-09）。"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from app.core.calendar import CN_TZ
from app.core.symbol import calc_limit_prices, normalize_theme_name
from app.engines.intraday_strategy import IntradayStrategyEngine
from app.engines.macro_timing import GLOBAL_EM_INDEX_CODES, GLOBAL_SINA_CODES
from app.engines.market_sync import MarketSyncService
from app.engines.news_catalyst import NewsCatalystEngine, _chinese_trigrams, _jaccard_sim
from app.engines.screener import ScreenerEngine
from app.engines.technical import TechnicalEngine
from app.engines.universe import StockMicroMetrics
from app.providers.base import ProviderUnsupportedError, QuoteSnapshot
from app.providers.builtin.fuyao import FuyaoProvider, _normalize_volume_shares
from app.providers.builtin.tencent import TencentQuoteProvider
from app.storage.lake import MarketDataLake


def test_data_fix_01_star_board_kline_unit_and_lake_guard(tmp_path: Path) -> None:
    """DATA-FIX-01：科创板(688)腾讯日K股数不乘100，且数据湖不按绝对成交额猜测股/手单位。"""
    # 科创板 688981.SH qfqday 无 row[8]：row[5] 已是股数 (91_500_000 股 ≈ 123 亿)
    star_rows = [["2026-11-27", "125.00", "134.42", "136.00", "124.00", "91500000"]]
    star_bars = TencentQuoteProvider._parse_kline_rows("688981.SH", star_rows)
    assert len(star_bars) == 1
    assert star_bars[0].volume == pytest.approx(91_500_000.0)
    assert star_bars[0].amount is None  # 六字段响应没有公布真实成交额

    # 主板 600519.SH qfqday 无 row[8]：row[5] 为手数 (40_000 手 = 4_000_000 股 ≈ 58 亿)
    main_rows = [["2026-11-27", "1450.00", "1469.00", "1475.00", "1445.00", "40000"]]
    main_bars = TencentQuoteProvider._parse_kline_rows("600519.SH", main_rows)
    assert len(main_bars) == 1
    assert main_bars[0].volume == pytest.approx(4_000_000.0)

    # 同时将量额除以 100 不能由 VWAP 判断，合法量额应予保留。
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        lake.upsert_daily_bars(
            [
                {
                    "symbol": "688981.SH",
                    "trade_date": date(2026, 11, 27),
                    "open": 125.0,
                    "high": 136.0,
                    "low": 124.0,
                    "close": 134.42,
                    "volume": 460_000_000.0,
                    "amount": 61_000_000_000.0,
                }
            ]
        )
        df = lake.get_daily_bars("688981.SH", limit=5)
        assert len(df) == 1
        assert float(df["amount"][0]) == pytest.approx(61_000_000_000.0)
        latest_dt, cnt = lake.get_bar_stats("688981.SH")
        assert latest_dt == date(2026, 11, 27)
        assert cnt == 1
    finally:
        lake.close()


def test_data_fix_02_fuse_live_quote_into_df(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """DATA-FIX-02：实时/收盘快照无缝覆写日 K 最后一根，消除同页现价与 K 线打架。"""
    monkeypatch.setattr("app.engines.market_sync.trading_calendar.is_post_close_of_day", lambda: False)
    monkeypatch.setattr("app.engines.market_sync.trading_calendar.effective_data_trading_day", lambda: date(2026, 11, 27))
    lake = MarketDataLake(tmp_path / "lake2.duckdb", tmp_path / "parquet2")
    lake.initialize()
    try:
        svc = MarketSyncService(router=None, db=None, lake=lake)  # type: ignore[arg-type]
        base_df = pl.DataFrame(
            [
                {
                    "symbol": "510300.SH",
                    "trade_date": date(2026, 11, 26),
                    "open": 3.92,
                    "high": 3.97,
                    "low": 3.91,
                    "close": 3.959,
                    "volume": 100_000_000.0,
                    "amount": 400_000_000.0,
                    "pct_chg": 0.5,
                    "turnover_rate": 1.2,
                    "adj_factor": 1.0,
                }
            ]
        )
        live_q = QuoteSnapshot(
            symbol="510300.SH",
            name="沪深300ETF",
            price=4.162,
            prev_close=3.959,
            open=3.966,
            high=4.18,
            low=3.96,
            change=0.203,
            pct_chg=5.13,
            volume=3_000_000_000.0,
            amount=12_370_000_000.0,
            turnover_rate=5.4,
            source="tencent",
            updated_at=datetime(2026, 11, 27, 14, 0, tzinfo=CN_TZ),
        )
        fused = svc.fuse_live_quote_into_df(base_df, live_q, is_index=False, persist_post_market=False)
        assert len(fused) == 2
        assert float(fused["close"][-1]) == pytest.approx(4.162)
        assert float(fused["amount"][-1]) == pytest.approx(12_370_000_000.0)

        sparse = base_df.with_columns(pl.lit(None).alias("amount"), pl.lit(None).alias("turnover_rate"))
        fused = svc.fuse_live_quote_into_df(sparse, live_q)
        assert fused["amount"].to_list() == [None, 12_370_000_000.0]
        assert fused["turnover_rate"].to_list() == [None, 5.4]
        assert fused["trade_date"].dtype == pl.Date
    finally:
        lake.close()


def test_data_fix_04_global_hxc_sox_eastmoney_routing() -> None:
    """DATA-FIX-04：移除错误的新浪 gb_hxc / gb_sox，改由东财 fltt=2 精确指数通道拉取。"""
    sina_codes = {c for c, _, _, _ in GLOBAL_SINA_CODES}
    assert "gb_hxc" not in sina_codes
    assert "gb_sox" not in sina_codes
    em_map = {code: min_pts for _, code, _, _, min_pts in GLOBAL_EM_INDEX_CODES}
    assert em_map["100.HXC"] >= 1000.0
    assert em_map["100.SOX"] >= 1000.0


def test_data_fix_06_screener_macd_matches_technical_engine() -> None:
    """DATA-FIX-06：选股器扩大 EMA 预热窗口后，MACD 柱与技术分析引擎小数级一致。"""
    closes = [100.0 + i * 0.35 + ((i % 7) - 3) * 0.6 for i in range(180)]
    opens = [c - 0.2 for c in closes]
    highs = [c + 1.0 for c in closes]
    lows = [c - 1.0 for c in closes]
    vols = [1_000_000.0] * len(closes)
    amts = [c * 1_000_000.0 for c in closes]
    turns = [2.0] * len(closes)

    snap = ScreenerEngine._fast_historical_snapshot(
        "688981.SH", "中芯国际", "半导体", opens, closes, highs, lows, vols, amts, turns, len(closes) - 1
    )
    from datetime import timedelta

    base_dt = date(2026, 3, 1)
    df = pl.DataFrame(
        [
            {
                "trade_date": base_dt + timedelta(days=i),
                "open": opens[i],
                "high": highs[i],
                "low": lows[i],
                "close": closes[i],
                "volume": vols[i],
                "amount": amts[i],
            }
            for i in range(len(closes))
        ]
    )
    tech_out = TechnicalEngine().analyze(df)
    expected_hist = float(tech_out["indicators"]["macd_hist"][-1])
    assert abs(snap["macd_hist"] - expected_hist) < 0.02


def test_data_fix_07_theme_matrix_heat_gradient_and_unique_roles() -> None:
    """DATA-FIX-07：主线热度不超过 98 且具梯度，同只标的不得重复占据三角色槽位。"""
    eng = IntradayStrategyEngine.__new__(IntradayStrategyEngine)
    lu_pool = [
        {
            "symbol": "688630.SH",
            "name": "芯碁微装",
            "theme": "专用设备",
            "continuous_boards": 2,
            "seal_amount": 3e8,
            "amount": 1.2e9,
            "first_seal_time": "09:32:00",
        },
        {
            "symbol": "300123.SZ",
            "name": "弹性先锋",
            "theme": "专用设备",
            "continuous_boards": 1,
            "seal_amount": 1e8,
            "amount": 9e8,
            "first_seal_time": "10:10:00",
        },
        {
            "symbol": "601100.SH",
            "name": "恒立液压",
            "theme": "专用设备",
            "continuous_boards": 1,
            "seal_amount": 5e7,
            "amount": 1.8e9,
            "first_seal_time": "10:30:00",
        },
    ]

    def _mk_q(sym: str, name: str, pct: float, amt: float, circ_mv: float) -> QuoteSnapshot:
        return QuoteSnapshot(
            symbol=sym,
            name=name,
            price=50.0,
            prev_close=45.0,
            open=46.0,
            high=50.0,
            low=45.5,
            change=5.0,
            pct_chg=pct,
            volume=1e7,
            amount=amt,
            circ_mv=circ_mv,
            source="test",
            updated_at=datetime.now(CN_TZ),
        )

    eq = {
        "688630.SH": _mk_q("688630.SH", "芯碁微装", 20.0, 1.2e9, 200.0),
        "300123.SZ": _mk_q("300123.SZ", "弹性先锋", 15.0, 9e8, 80.0),
        "601100.SH": _mk_q("601100.SH", "恒立液压", 6.5, 1.8e9, 600.0),
    }
    micro: dict[str, StockMicroMetrics] = {}
    ind_map = {s: "专用设备" for s in eq}
    matrix, _ = eng._build_theme_battle_matrix(
        limit_up_pool=lu_pool,
        eligible_quotes=eq,
        micro_map=micro,
        ind_map=ind_map,
        concept_map={},
        daily_ctx={},
        sector_flow_map={"专用设备": 5e8},
        dt=datetime(2026, 11, 27, 14, 0, tzinfo=CN_TZ),
    )
    assert len(matrix) == 1
    row = matrix[0]
    assert row["heat_score"] <= 98.0
    roles = {
        row["space_leader"]["symbol"],
        row["pioneer_20cm"]["symbol"] if row["pioneer_20cm"] else None,
        row["capacity_core"]["symbol"] if row["capacity_core"] else None,
    }
    roles.discard(None)
    assert len(roles) == 3  # 三个槽位完全互不重复


def test_data_fix_08_news_semantic_dedup_and_nlp_guards() -> None:
    """DATA-FIX-08：海外军事无人机屏蔽 #低空经济、海外降准不判利空、跨源 3-gram 语义去重生效。"""
    # 1. 海外军事冲突屏蔽 #低空经济
    _, _, _, _, themes_drone = NewsCatalystEngine.classify_article(
        "沙特防空部队拦截胡塞武装无人机袭击",
        "沙特军方证实拦截多架来自胡塞武装方向的导弹与无人机。",
    )
    assert "低空经济" not in themes_drone

    # 2. 印度央行下调现金准备率（含跨词下调维持比例）& 盘前要闻一览集体上涨：非利空
    _, sent_rbi, score_rbi, _, themes_rbi = NewsCatalystEngine.classify_article(
        "印度央行宣布下调现金准备率50个基点",
        "印度央行行长表示下调现金准备金率以释放银行体系流动性。",
    )
    assert sent_rbi != "bearish"
    assert score_rbi >= 0.0
    assert "银行/大金融" not in themes_rbi

    _, sent_rbi2, score_rbi2, _, _ = NewsCatalystEngine.classify_article(
        "印度央行将现金准备金率的每日维持比例从99%下调至90%",
        "印度央行宣布将现金准备金率的每日维持比例从99%下调至90%，以改善短期流动性。",
    )
    assert sent_rbi2 != "bearish"
    assert score_rbi2 >= 0.0

    _, sent_digest, score_digest, _, _ = NewsCatalystEngine.classify_article(
        "美股盘前要闻一览：美股三大股指期货集体上涨，国际金银现货走高",
        "1. 美股三大股指期货集体上涨；2. 某公司业绩下滑股价下跌；3. 国际金银现货走高。",
    )
    assert sent_digest != "bearish"
    assert score_digest >= 0.0

    # 3. 3-gram Jaccard 语义去重相似度
    g1 = _chinese_trigrams("央行今日开展2000亿元7天期逆回购操作中标利率维持1.5%不变")
    g2 = _chinese_trigrams("央行今日开展2000亿元7天期逆回购操作，中标利率维持1.5%不变。")
    assert _jaccard_sim(g1, g2) >= 0.72


def test_v31_volume_lots_vs_shares_self_healing_and_theme_norm(tmp_path: Path) -> None:
    """核对手与股的量纲、科创板金额、题材名称与 N/C 新股涨停豁免。"""
    # 1. 扶摇手数自动校准为股数
    assert _normalize_volume_shares(968_365.0, 12_307_000_000.0, 134.42) == pytest.approx(96_836_500.0)
    assert _normalize_volume_shares(96_836_500.0, 12_307_000_000.0, 134.42) == pytest.approx(96_836_500.0)

    # 2. 4 字截断行业名与二级后缀还原
    assert normalize_theme_name("汽车零部") == "汽车零部件"
    assert normalize_theme_name("计算机设") == "计算机设备"
    assert normalize_theme_name("IT服务Ⅱ") == "IT服务"

    # 3. N/C 无涨跌幅限制新股不计涨停价
    assert calc_limit_prices(20.0, "301600.SZ", "N新股") == (0.0, 0.0)
    assert calc_limit_prices(20.0, "688999.SH", "C次新") == (0.0, 0.0)
    assert calc_limit_prices(20.0, "600519.SH", "贵州茅台") == (22.0, 18.0)

    # 4. DuckDB 不任意缩放科创板金额，仅在成交量有明确单位信号时修正。
    lake = MarketDataLake(tmp_path / "lake_v31.duckdb", tmp_path / "parquet_v31")
    lake.initialize()
    try:
        lake.upsert_daily_bars(
            [
                {
                    "symbol": "688981.SH",
                    "trade_date": date(2026, 11, 25),
                    "open": 90.0,
                    "high": 95.0,
                    "low": 89.0,
                    "close": 92.0,
                    "volume": 3_800_000_000.0,
                    "amount": 350_000_000_000.0,
                },
                {
                    "symbol": "000158.SZ",
                    "trade_date": date(2026, 11, 27),
                    "open": 15.0,
                    "high": 15.6,
                    "low": 14.8,
                    "close": 15.27,
                    "volume": 240_667.0,  # 上游误传『手』
                    "amount": 367_500_000.0,
                },
            ]
        )
        df_star = lake.get_daily_bars("688981.SH", limit=5)
        assert float(df_star["amount"][0]) == pytest.approx(350_000_000_000.0)
        assert float(df_star["volume"][0]) == pytest.approx(3_800_000_000.0)

        df_main = lake.get_daily_bars("000158.SZ", limit=5)
        assert float(df_main["volume"][0]) == pytest.approx(24_066_700.0)
    finally:
        lake.close()


@pytest.mark.asyncio
async def test_data_fix_09_fuyao_3001_raises_unsupported() -> None:
    """DATA-FIX-09：扶摇返回 code=3001 时抛出 ProviderUnsupportedError，不触发熔断扣分。"""

    class _DummyResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"code": 3001, "message": "Target not found"}

    class _DummyClient:
        async def get(self, *_args: Any, **_kwargs: Any) -> _DummyResp:
            return _DummyResp()

    prov = FuyaoProvider(api_key="test-key")
    prov._client = _DummyClient()  # type: ignore[assignment]
    with pytest.raises(ProviderUnsupportedError):
        await prov._request("/a-share/prices/snapshot", {"thscodes": "000001.SH"})
