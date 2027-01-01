"""AlphaPulse 超短线实战改造三批次核心回归单元测试套件（P0止血 / 盘中改单 / 超短新生态）。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.calendar import CN_TZ, TradingCalendar
from app.core.crypto import SecretCipher
from app.core.plugin_manager import PluginManager
from app.core.symbol import get_regulatory_benchmark, normalize_symbol
from app.engines.intraday_strategy import IntradayStrategyEngine
from app.engines.portfolio_analytics import PortfolioAnalyticsEngine
from app.engines.risk_radar import RiskRadarEngine
from app.engines.short_term import ShortTermEngine
from app.engines.universe import MarketUniverseEngine
from app.engines.workbench_hub import get_review_calendar
from app.notifiers.dispatcher import NotifierDispatcher
from app.providers.base import OrderBookLevel, QuoteSnapshot
from app.providers.builtin.tencent import TencentQuoteProvider
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import TradeJournalEntry


class _OfflineRouter:
    """零外网桩路由，按传入快照列表返回行情。"""

    def __init__(self, quotes: list[QuoteSnapshot] | None = None) -> None:
        self._quotes = list(quotes or [])

    def set_quotes(self, quotes: list[QuoteSnapshot]) -> None:
        self._quotes = list(quotes)

    def get_provider(self, _name: str) -> None:
        return None

    async def fetch_spot_quotes(self, symbols: list[str]) -> tuple[list[QuoteSnapshot], str]:
        if not symbols:
            return list(self._quotes), "stub"
        sym_set = set(symbols)
        matched = [q for q in self._quotes if q.symbol in sym_set]
        return matched, "stub"


def _quote(
    symbol: str,
    name: str,
    price: float,
    prev_close: float,
    *,
    bids: list[OrderBookLevel] | None = None,
    asks: list[OrderBookLevel] | None = None,
    has_orderbook: bool = True,
    amount: float = 50_000_000.0,
    circ_mv: float = 80.0,
) -> QuoteSnapshot:
    pct = round((price - prev_close) / prev_close * 100.0, 2) if prev_close > 0 else 0.0
    return QuoteSnapshot(
        symbol=symbol,
        name=name,
        price=price,
        prev_close=prev_close,
        open=price,
        high=price,
        low=min(price, prev_close),
        change=round(price - prev_close, 4),
        pct_chg=pct,
        volume=1_000_000.0,
        amount=amount,
        turnover_rate=6.0,
        volume_ratio=2.2,
        circ_mv=circ_mv,
        total_mv=circ_mv * 1.2,
        bids=list(bids or []),
        asks=list(asks or []),
        has_orderbook=has_orderbook,
        source="stub",
        updated_at=datetime(2026, 11, 27, 10, 0, tzinfo=CN_TZ),
    )


async def _make_env(
    tmp_path: Path, quotes: list[QuoteSnapshot] | None = None
) -> dict[str, Any]:
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    cache = MemoryTTLCache()
    router = _OfflineRouter(quotes)
    pm = PluginManager()
    cipher = SecretCipher(tmp_path / "master.key")
    notifier = NotifierDispatcher(pm, db, cipher)
    uni = MarketUniverseEngine(router, lake, db, None, cache)  # type: ignore[arg-type]
    st = ShortTermEngine(
        router,  # type: ignore[arg-type]
        lake,
        db,
        cache,
        notifier,
        fuyao_mcp=None,
        universe_engine=uni,
        market_sync=None,
    )
    risk = RiskRadarEngine(router, lake, db, cache)  # type: ignore[arg-type]
    intraday = IntradayStrategyEngine(
        router,  # type: ignore[arg-type]
        lake,
        db,
        cache,
        uni,
        st,
        None,  # type: ignore[arg-type]
        risk,
    )
    pa = PortfolioAnalyticsEngine(db, lake, risk, router)
    return {
        "db": db,
        "lake": lake,
        "cache": cache,
        "router": router,
        "universe": uni,
        "short_term": st,
        "risk": risk,
        "intraday": intraday,
        "portfolio_analytics": pa,
    }


def test_tencent_auction_virtual_match_unmatched_star_and_native_limits() -> None:
    """09:15-09:24 腾讯 raw_price=0 应回退虚拟撮合价，正确解析科创板手数、二档未匹配量与原生涨跌停价。"""
    provider = TencentQuoteProvider()
    norm = normalize_symbol("688981.SH")
    parts = ["0"] * 52
    parts[0] = "1"
    parts[1] = "中芯国际"
    parts[2] = "688981"
    parts[3] = "0.00"
    parts[4] = "50.00"
    parts[5] = "0.00"
    parts[6] = "0"
    parts[9] = "55.00"
    parts[10] = "20000"
    parts[11] = "0.00"
    parts[12] = "5000"
    parts[19] = "55.00"
    parts[20] = "20000"
    parts[21] = "0.00"
    parts[22] = "0"
    parts[30] = "20261127091930"
    parts[47] = "60.00"
    parts[48] = "40.00"
    payload = f'v_sh688981="{"~".join(parts)}";'

    snaps = provider._parse_quote_chunk(payload, {"sh688981": norm})
    assert len(snaps) == 1
    q = snaps[0]
    assert q.price == pytest.approx(55.0)
    assert q.pct_chg == pytest.approx(10.0)
    assert q.has_orderbook is True
    assert len(q.bids) == 1
    # 腾讯科创板五档/竞价挂单量(parts[9..28])已按手(100股)返回，直接保留原手数不再除以 100
    assert q.bids[0].volume_lots == pytest.approx(20000.0)
    assert q.auction_unmatched_bid_lots == pytest.approx(5000.0)
    assert q.up_limit == pytest.approx(60.0)
    assert q.down_limit == pytest.approx(40.0)


def test_tencent_and_sina_auction_unmatched_when_raw_price_populated() -> None:
    """集合竞价实盘交叉验证回归：虚拟成交价已写入 raw_price(>0) 时仍须提取二档未匹配量，且连续竞价绝不误判。"""
    from app.providers.builtin.sina import SinaQuoteProvider

    norm = normalize_symbol("688981.SH")

    # 1. 腾讯：中芯国际 09:20 集合竞价 raw_price=107.00（非 0），卖二价=0、量=280 手
    tencent = TencentQuoteProvider()
    parts = ["0"] * 52
    parts[0] = "1"
    parts[1] = "中芯国际"
    parts[2] = "688981"
    parts[3] = "107.00"
    parts[4] = "105.00"
    parts[5] = "0.00"
    parts[6] = "0"
    parts[9] = "107.00"
    parts[10] = "1500"
    parts[11] = "0.00"
    parts[12] = "0"
    parts[19] = "107.00"
    parts[20] = "1500"
    parts[21] = "0.00"
    parts[22] = "280"
    parts[30] = "20261230092015"
    q_tx = tencent._parse_quote_chunk(f'v_sh688981="{"~".join(parts)}";', {"sh688981": norm})[0]
    assert q_tx.price == pytest.approx(107.0)
    assert q_tx.auction_unmatched_bid_lots is None
    assert q_tx.auction_unmatched_ask_lots == pytest.approx(280.0)

    # 2. 腾讯：14:58 尾盘集合竞价 raw_price>0 且买二价=0、量=420 手
    parts_close = list(parts)
    parts_close[12] = "420"
    parts_close[22] = "0"
    parts_close[30] = "20261230145830"
    q_tx_close = tencent._parse_quote_chunk(
        f'v_sh688981="{"~".join(parts_close)}";', {"sh688981": norm}
    )[0]
    assert q_tx_close.auction_unmatched_bid_lots == pytest.approx(420.0)
    assert q_tx_close.auction_unmatched_ask_lots is None

    # 3. 腾讯连续竞价负向保护：10:15 正常价差下即使二档出现畸形价=0/量>0，也绝不误判为竞价未匹配量
    parts_cont = list(parts)
    parts_cont[9] = "106.99"
    parts_cont[19] = "107.01"
    parts_cont[30] = "20261230101500"
    q_tx_cont = tencent._parse_quote_chunk(
        f'v_sh688981="{"~".join(parts_cont)}";', {"sh688981": norm}
    )[0]
    assert q_tx_cont.auction_unmatched_bid_lots is None
    assert q_tx_cont.auction_unmatched_ask_lots is None

    # 4. 新浪交叉验证：raw_price=107.00 时卖二 28020 股仍应解析为 280.2 手，连续竞价同样不误判
    sina = SinaQuoteProvider()
    sina_auction = (
        'var hq_str_sh688981="中芯国际,0.00,105.00,107.00,0.00,0.00,107.00,107.00,'
        "0,0.00,150000,107.00,0,0.00,0,0.00,0,0.00,0,0.00,"
        '150000,107.00,28020,0.00,0,0.00,0,0.00,0,0.00,2026-12-30,09:20:15,00";'
    )
    q_sina = sina._parse_hq_lines(sina_auction, {"sh688981": norm})[0]
    assert q_sina.price == pytest.approx(107.0)
    assert q_sina.auction_unmatched_bid_lots is None
    assert q_sina.auction_unmatched_ask_lots == pytest.approx(280.2)

    sina_cont = (
        'var hq_str_sh688981="中芯国际,107.00,105.00,107.00,108.00,106.00,106.99,107.01,'
        "100000,10700000.00,150000,106.99,0,0.00,0,0.00,0,0.00,0,0.00,"
        '150000,107.01,28020,0.00,0,0.00,0,0.00,0,0.00,2026-12-30,10:15:00,00";'
    )
    q_sina_cont = sina._parse_hq_lines(sina_cont, {"sh688981": norm})[0]
    assert q_sina_cont.auction_unmatched_bid_lots is None
    assert q_sina_cont.auction_unmatched_ask_lots is None


@pytest.mark.asyncio
async def test_cross_source_missing_orderbook_no_false_seal_decay(tmp_path: Path) -> None:
    """盘口快照与无五档全市场快照交替刷新时，绝不能产生 -100% 虚假封单撤单告警。"""
    env = await _make_env(tmp_path)
    uni: MarketUniverseEngine = env["universe"]
    db: DatabaseManager = env["db"]

    sym = "000001.SZ"
    q1 = _quote(
        sym,
        "平安银行",
        11.00,
        10.00,
        bids=[OrderBookLevel(price=11.00, volume_lots=50000.0)],
        asks=[],
        has_orderbook=True,
    )
    t1 = datetime(2026, 11, 27, 10, 0, 0, tzinfo=CN_TZ)
    uni.push_snapshot_frame([q1], wall_dt=t1)

    q2 = _quote(sym, "平安银行", 11.00, 10.00, bids=[], asks=[], has_orderbook=False)
    t2 = datetime(2026, 11, 27, 10, 1, 5, tzinfo=CN_TZ)
    uni.push_snapshot_frame([q2], wall_dt=t2)

    micro = uni._latest_micro_map
    assert sym in micro
    assert micro[sym].has_orderbook is False
    assert micro[sym].seal_delta_1m_pct == 0.0
    await db.close()


@pytest.mark.asyncio
async def test_official_regulatory_benchmark_and_5d_redline_sandbox(tmp_path: Path) -> None:
    """官方异动基准映射与未来 5 日滚动基数压异动沙盘精确计算。"""
    assert get_regulatory_benchmark("000001.SZ") == "399107.SZ"
    assert get_regulatory_benchmark("300750.SZ") == "399102.SZ"
    assert get_regulatory_benchmark("600519.SH") == "000002.SH"
    assert get_regulatory_benchmark("688981.SH") == "000688.SH"
    assert get_regulatory_benchmark("830799.BJ") == "899050.BJ"

    env = await _make_env(tmp_path)
    lake: MarketDataLake = env["lake"]
    st: ShortTermEngine = env["short_term"]
    db: DatabaseManager = env["db"]

    sym = "300750.SZ"
    bench = "399102.SZ"
    base_d = date(2026, 11, 2)
    stock_rows: list[dict[str, Any]] = []
    bench_rows: list[dict[str, Any]] = []
    px = 10.0
    for i in range(15):
        td = (base_d + timedelta(days=i)).isoformat()
        px = round(px * (1.18 if i >= 11 else 1.01), 2)
        stock_rows.append(
            {
                "symbol": sym,
                "trade_date": td,
                "open": px * 0.99,
                "high": px * 1.01,
                "low": px * 0.98,
                "close": px,
                "volume": 1_000_000.0,
                "amount": px * 1_000_000.0,
                "turnover_rate": 5.0,
            }
        )
        b_close = 3000.0 + i * 2.0
        bench_rows.append(
            {
                "symbol": bench,
                "trade_date": td,
                "open": b_close - 2.0,
                "high": b_close + 10.0,
                "low": b_close - 10.0,
                "close": b_close,
                "volume": 1e9,
                "amount": 1e11,
                "pct_chg": 0.07,
            }
        )
    lake.upsert_daily_bars(stock_rows, is_index=False)
    lake.upsert_daily_bars(bench_rows, is_index=True)

    sandbox = await st.compute_abnormal_fluctuation_sandbox(sym, hypothetical_bench_pct=1.0)
    assert sandbox["data_status"] == "live"
    assert sandbox["benchmark"] == bench
    assert sandbox["actual_benchmark"] == bench
    assert len(sandbox["projections"]) == 5
    first_proj = sandbox["projections"][0]
    assert first_proj["safe_max_close"] < first_proj["binding_trigger_price"]
    base_dates = [p["binding_base_date_10d"] for p in sandbox["projections"]]
    assert base_dates[0] < base_dates[-1]
    await db.close()


@pytest.mark.asyncio
async def test_live_override_blacklist_signal_action_and_compare_groups(tmp_path: Path) -> None:
    """盘中临盘覆写总控条、信号处置、全局黑名单与自定义跨板块联盯分组完整 CRUD 闭环。"""
    env = await _make_env(tmp_path)
    eng: IntradayStrategyEngine = env["intraday"]
    db: DatabaseManager = env["db"]

    ov = await eng.set_live_override(
        {
            "gate_mode_override": "OFFENSIVE",
            "ignore_vix_discount": True,
            "unlock_strategies": True,
            "max_dist_vwap_override": 4.2,
            "min_confidence_override": 58.0,
            "note": "早盘情绪强分歧转一致",
        }
    )
    assert ov["active"] is True
    assert ov["gate_mode_override"] == "OFFENSIVE"
    assert ov["max_dist_vwap_override"] == pytest.approx(4.2)

    cleared = await eng.clear_live_override()
    assert cleared["active"] is False
    assert cleared["gate_mode_override"] == "auto"

    bl = await eng.add_blacklist("000001.SZ", name="平安银行", reason="跟风坑票", days=3)
    assert bl["symbol"] == "000001.SZ"
    assert (await eng.add_blacklist("000001.SZ", days=3))["reason"] == "跟风坑票"
    assert (await eng.add_blacklist("000001.SZ", reason="", days=3))["reason"] == ""
    bl_items = await eng.list_blacklist()
    assert any(x["symbol"] == "000001.SZ" for x in bl_items)
    assert await eng.remove_blacklist("000001.SZ") is True

    act = await eng.set_signal_action("sig-1", symbol="600519.SH", action="entered", note="已上车")
    assert act["action"] == "entered"

    saved_groups = await eng.save_compare_groups(
        [{"id": "g1", "name": "算力vs证券", "symbols": ["600519.SH", "300750.SZ"]}]
    )
    assert len(saved_groups) == 1
    loaded_groups = await eng.get_compare_groups()
    assert loaded_groups[0]["symbols"] == ["600519.SH", "300750.SZ"]
    await db.close()


@pytest.mark.asyncio
async def test_battle_plan_journal_and_positive_tag_excluded_from_mistakes(tmp_path: Path) -> None:
    """作战计划单 CRUD、交易日志编辑，以及复盘日历不把「严守纪律/知行合一」计为错题。"""
    env = await _make_env(tmp_path)
    st: ShortTermEngine = env["short_term"]
    db: DatabaseManager = env["db"]

    created = await st.upsert_battle_plan_item(
        {
            "trade_date": "2026-11-27",
            "symbol": "300750.SZ",
            "name": "宁德时代",
            "theme": "新能源",
            "role": "容量中军",
            "entry_price": 240.0,
            "stop_loss": 230.0,
            "target_price": 265.0,
            "entry_trigger": "高开1~3%缩量回踩均线低吸",
        }
    )
    assert created["id"] > 0
    plan_res = await st.list_battle_plan("2026-11-27")
    assert len(plan_res["items"]) == 1
    assert plan_res["items"][0]["symbol"] == "300750.SZ"

    patched = await st.patch_battle_plan_item(created["id"], {"status": "entered", "stop_loss": 232.0})
    assert patched["status"] == "entered"
    assert await st.delete_battle_plan_item(created["id"]) is True

    async with db.session() as sess:
        j1 = TradeJournalEntry(
            trade_date="2026-11-27",
            symbol="300750.SZ",
            name="宁德时代",
            direction="buy",
            entry_pattern="核心低吸",
            market_stage="发酵主升",
            mistake_tag="严守纪律",
            pnl_pct=3.5,
            reflection="按计划执行",
            next_plan="守住止盈",
        )
        j2 = TradeJournalEntry(
            trade_date="2026-11-27",
            symbol="000001.SZ",
            name="平安银行",
            direction="buy",
            entry_pattern="打板",
            market_stage="强分歧",
            mistake_tag="追高打板",
            pnl_pct=-4.2,
            reflection="情绪退潮追后排",
            next_plan="只做前排",
        )
        sess.add_all([j1, j2])
        await sess.flush()
        j1_id = j1.id

    upd = await st.update_journal_entry(j1_id, {"entry_pattern": "弱转强", "pnl_pct": 4.8})
    assert upd["updated"] is True

    cal = await get_review_calendar(SimpleNamespace(db=db), year=2026, month=11)  # type: ignore[arg-type]
    day_27 = next(d for d in cal["days"] if d["date"] == "2026-11-27")
    assert day_27["mistake_count"] == 1
    insight_titles = " ".join(x["title"] for x in cal["insights"])
    assert "严守纪律" not in insight_titles
    assert "追高打板" in insight_titles
    await db.close()


@pytest.mark.asyncio
async def test_position_preserve_target_price_and_t1_available_shares(tmp_path: Path) -> None:
    """更新持仓未传 target_price 时不得清空原目标价；股票严格拦截当日 T+1 卖出，ETF 允许 T+0。"""
    env = await _make_env(tmp_path, [_quote("600519.SH", "贵州茅台", 1500.0, 1480.0)])
    risk: RiskRadarEngine = env["risk"]
    pa: PortfolioAnalyticsEngine = env["portfolio_analytics"]
    db: DatabaseManager = env["db"]

    await risk.upsert_position(
        "600519.SH",
        shares=100,
        avg_cost=1480.0,
        stop_loss=1420.0,
        target_price=1650.0,
    )
    ov1 = await risk.upsert_position(
        "600519.SH",
        shares=100,
        avg_cost=1480.0,
        stop_loss=1440.0,
    )
    pos1 = next(p for p in ov1["positions"] if p["symbol"] == "600519.SH")
    assert pos1["target_price"] == pytest.approx(1650.0)
    assert pos1["stop_loss"] == pytest.approx(1440.0)

    ov2 = await risk.patch_position("600519.SH", target_price=1700.0)
    pos2 = next(p for p in ov2["positions"] if p["symbol"] == "600519.SH")
    assert pos2["stop_loss"] == pytest.approx(1440.0)
    assert pos2["target_price"] == pytest.approx(1700.0)

    cal = TradingCalendar()
    today_iso = cal.last_trading_day(datetime.now(CN_TZ).date()).isoformat()
    await pa.record_execution(
        symbol="300750.SZ",
        side="buy",
        price=200.0,
        shares=200,
        trade_date=today_iso,
        sync_position=True,
    )
    with pytest.raises(ValueError, match="T\\+1"):
        await pa.record_execution(
            symbol="300750.SZ",
            side="sell",
            price=205.0,
            shares=100,
            trade_date=today_iso,
            sync_position=True,
        )

    ov3 = await risk.get_portfolio_overview()
    catl = next(p for p in ov3["positions"] if p["symbol"] == "300750.SZ")
    assert catl["available_shares"] == 0
    assert catl["frozen_shares"] == 200

    await pa.record_execution(
        symbol="513050.SH",
        side="buy",
        price=1.20,
        shares=1000,
        trade_date=today_iso,
        sync_position=True,
    )
    etf_sell = await pa.record_execution(
        symbol="513050.SH",
        side="sell",
        price=1.22,
        shares=500,
        trade_date=today_iso,
        sync_position=True,
    )
    assert etf_sell["side"] == "sell"
    assert etf_sell["symbol"] == "513050.SH"
    await db.close()


@pytest.mark.asyncio
async def test_auction_0919_today_bucket_and_cancel_rate_curve(tmp_path: Path) -> None:
    """09:15-09:24 竞价页必须读取当日试盘切片（非昨日），且竞价微结构曲线准确计算 9:20 撤单率。"""
    sym = "000001.SZ"
    q_live = _quote(
        sym,
        "平安银行",
        10.4,
        10.0,
        bids=[OrderBookLevel(price=10.4, volume_lots=4000.0)],
        asks=[OrderBookLevel(price=10.4, volume_lots=2000.0)],
    )
    env = await _make_env(tmp_path, [q_live])
    lake: MarketDataLake = env["lake"]
    st: ShortTermEngine = env["short_term"]
    db: DatabaseManager = env["db"]

    today_dt = datetime(2026, 11, 27, 9, 21, 0, tzinfo=CN_TZ)
    td = "2026-11-27"
    prev_td = "2026-11-26"

    lake.upsert_auction_ticks(
        [
            {
                "symbol": sym,
                "trade_date": prev_td,
                "phase": "0919_trial",
                "price": 9.5,
                "prev_close": 10.0,
                "open_pct": -5.0,
                "bid1_vol": 1000.0,
                "ask1_vol": 500.0,
                "amount": 5_000_000.0,
                "unmatched_bid_vol": 0.0,
                "unmatched_ask_vol": 0.0,
            },
            {
                "symbol": sym,
                "trade_date": td,
                "phase": "0919_trial",
                "price": 10.8,
                "prev_close": 10.0,
                "open_pct": 8.0,
                "bid1_vol": 10000.0,
                "ask1_vol": 1000.0,
                "amount": 30_000_000.0,
                "unmatched_bid_vol": 4000.0,
                "unmatched_ask_vol": 0.0,
            },
        ]
    )
    lake.upsert_auction_curve_ticks(
        [
            {
                "symbol": sym,
                "trade_date": td,
                "tick_time": "09:16:00",
                "price": 10.6,
                "prev_close": 10.0,
                "open_pct": 6.0,
                "bid1_vol": 9000.0,
                "ask1_vol": 1200.0,
                "unmatched_bid_vol": 3000.0,
                "unmatched_ask_vol": 0.0,
            },
            {
                "symbol": sym,
                "trade_date": td,
                "tick_time": "09:19:40",
                "price": 10.8,
                "prev_close": 10.0,
                "open_pct": 8.0,
                "bid1_vol": 10000.0,
                "ask1_vol": 1000.0,
                "unmatched_bid_vol": 4000.0,
                "unmatched_ask_vol": 0.0,
            },
            {
                "symbol": sym,
                "trade_date": td,
                "tick_time": "09:20:10",
                "price": 10.4,
                "prev_close": 10.0,
                "open_pct": 4.0,
                "bid1_vol": 4000.0,
                "ask1_vol": 2000.0,
                "unmatched_bid_vol": 500.0,
                "unmatched_ask_vol": 0.0,
            },
            {
                "symbol": sym,
                "trade_date": td,
                "tick_time": "09:24:40",
                "price": 10.5,
                "prev_close": 10.0,
                "open_pct": 5.0,
                "bid1_vol": 4500.0,
                "ask1_vol": 1500.0,
                "unmatched_bid_vol": 800.0,
                "unmatched_ask_vol": 0.0,
            },
        ]
    )

    from app.operations import project
    from app.schemas.short_term import GetStockAuctionCurveResponse
    from app.tools.base import ChronologicalSeries

    day = date.fromisoformat(td)
    other = "600519.SH"
    sample = lake.get_auction_ticks(day, "0919_trial")[sym]
    lake.upsert_auction_ticks([{**sample, "symbol": other, "tick_time": "09:19:50"}])
    assert set(lake.get_auction_ticks(day, "0919_trial", symbol=sym)) == {sym}
    assert set(lake.get_auction_ticks(day)["0919_trial"]) == {sym, other}
    fallback = await st.get_auction_curve(other, trade_date_str=td)
    assert fallback["has_fine_curve"] is False
    assert [p["tick_time"] for p in fallback["points"]] == ["09:19:50"]
    curve = await st.get_auction_curve(sym, trade_date_str=td)
    visible = project(curve, GetStockAuctionCurveResponse.model_json_schema())
    assert isinstance(visible["points"], ChronologicalSeries)
    assert visible["points"][-1]["tick_time"] == "09:24:40"
    assert curve["has_fine_curve"] is True
    assert len(curve["points"]) == 4
    assert curve["cancel_rate_pct"] == pytest.approx(-60.0)

    analysis = await st.get_auction_analysis(now=today_dt)
    assert analysis["trade_date"] == td
    await db.close()


@pytest.mark.asyncio
async def test_live_intraday_audit_fixes_regression(tmp_path: Path) -> None:
    """盘中实战巡检修复回归：in_app 落库成功态、新闻复合题材映射、五档盘口保活。"""
    from sqlalchemy import select

    from app.core.plugin_manager import PluginManager
    from app.engines.sector_linkage import SectorLinkageEngine
    from app.notifiers.base import NotificationPayload, NotifyPriority
    from app.notifiers.dispatcher import NotifierDispatcher
    from app.providers.base import OrderBookLevel
    from app.providers.router import DataRouter
    from app.storage.models import NotifyLog

    env = await _make_env(tmp_path)
    db: DatabaseManager = env["db"]
    pm = PluginManager()
    real_router = DataRouter(pm)

    # 1. 无外部通道时，站内实时提醒必须记录 status='success'（而非 'sent' 被前端误判失败）
    dispatcher = NotifierDispatcher(plugin_mgr=pm, db=db, cipher=None)  # type: ignore[arg-type]
    await dispatcher.dispatch(
        NotificationPayload(
            topic="alert.micro",
            priority=NotifyPriority.P1,
            title="600519.SH 火箭发射测试",
            summary="盘中 3m 急拉",
        )
    )
    async with db.read_session() as sess:
        log_row = (await sess.execute(select(NotifyLog).order_by(NotifyLog.id.desc()))).scalars().first()
    assert log_row is not None
    assert log_row.channel_type == "in_app"
    assert log_row.status == "success"

    # 2. 新闻复合标签（如 AI算力/芯片、大消费/零售）能正确解析成分股，不再空白
    linkage = SectorLinkageEngine(
        db=db,
        lake=env["lake"],
        router=env["router"],
        universe_engine=env["universe"],
        cache=env["cache"],
    )
    concept_syms = {
        "算力": ["000977.SZ", "603019.SH"],
        "商业百货": ["600859.SH", "000759.SZ"],
        "光伏设备": ["601012.SH"],
    }
    _, ai_peers = linkage._resolve_peer_symbols("AI算力/芯片", concept_syms)
    _, cons_peers = linkage._resolve_peer_symbols("大消费/零售", concept_syms)
    _, split_peers = linkage._resolve_peer_symbols("新能源/光伏", concept_syms)
    assert "000977.SZ" in ai_peers
    assert "600859.SH" in cons_peers
    assert "601012.SH" in split_peers

    # 3. 跨源富化在 30s 内保留五档盘口，不被无盘口源（如 fuyao）抹空
    q_ob = QuoteSnapshot(
        symbol="002101.SZ",
        name="广东鸿图",
        price=10.66,
        prev_close=9.69,
        pct_chg=10.01,
        bids=[OrderBookLevel(price=10.66, volume_lots=450000)],
        asks=[],
        committee_ratio=100.0,
        has_orderbook=True,
        source="tencent",
    )
    real_router._enrich_and_cache_quotes([q_ob])
    q_no_ob = QuoteSnapshot(
        symbol="002101.SZ",
        name="广东鸿图",
        price=10.66,
        prev_close=9.69,
        pct_chg=10.01,
        has_orderbook=False,
        source="fuyao",
    )
    enriched = real_router._enrich_and_cache_quotes([q_no_ob])[0]
    assert enriched.has_orderbook is True
    assert len(enriched.bids) == 1
    assert enriched.bids[0].volume_lots == 450000
    assert enriched.committee_ratio == 100.0
    await db.close()

