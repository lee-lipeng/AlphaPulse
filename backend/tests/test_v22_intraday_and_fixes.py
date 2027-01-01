"""AlphaPulse v2.2 实盘纠偏与盘中实战策略自动化单元测试套件（ROADMAP_V2_2_INTRADAY.md 第 7.2 节）。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from sqlalchemy import select

from app.core.calendar import CN_TZ, TradingCalendar
from app.core.crypto import SecretCipher
from app.core.plugin_manager import PluginManager
from app.engines.intraday_strategy import IntradayRegimeGate, IntradayStrategyEngine
from app.engines.macro_timing import MacroTimingEngine, _days_to_cffex_settlement
from app.engines.news_catalyst import NewsCatalystEngine
from app.engines.risk_radar import RiskRadarEngine
from app.engines.screener import ScreenerEngine
from app.engines.short_term import ReviewUnavailableError, ShortTermEngine
from app.engines.universe import MarketUniverseEngine, compute_adaptive_vwap
from app.notifiers.dispatcher import NotifierDispatcher
from app.providers.base import OrderBookLevel, QuoteSnapshot
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import DailyReviewSnapshot, LimitUpDailyRecord, Security


class _StubRouter:
    """离线测试路由桩：返回受控全市场快照且不触发任何外部网络请求。"""

    def __init__(self, quotes: list[QuoteSnapshot]) -> None:
        self._quotes = list(quotes)

    def set_quotes(self, quotes: list[QuoteSnapshot]) -> None:
        self._quotes = list(quotes)

    def get_provider(self, _name: str) -> None:
        return None

    async def fetch_spot_quotes(self, symbols: list[str]) -> tuple[list[QuoteSnapshot], str]:
        sym_set = set(symbols)
        matched = [q for q in self._quotes if q.symbol in sym_set]
        if matched:
            return matched, "stub"
        return list(self._quotes), "stub"


def _make_quote(
    symbol: str,
    name: str,
    price: float,
    prev_close: float,
    *,
    open_p: float | None = None,
    high: float | None = None,
    low: float | None = None,
    volume: float = 1_000_000.0,
    amount: float = 10_000_000.0,
    turnover_rate: float = 5.0,
    circ_mv: float = 80.0,
    bid1_lots: float = 0.0,
    ask1_lots: float = 0.0,
) -> QuoteSnapshot:
    op = open_p if open_p is not None else price
    hi = high if high is not None else max(price, op)
    lo = low if low is not None else min(price, op)
    pct = round((price - prev_close) / prev_close * 100.0, 2) if prev_close > 0 else 0.0
    return QuoteSnapshot(
        symbol=symbol,
        name=name,
        price=price,
        prev_close=prev_close,
        open=op,
        high=hi,
        low=lo,
        change=round(price - prev_close, 4),
        pct_chg=pct,
        volume=volume,
        amount=amount,
        turnover_rate=turnover_rate,
        volume_ratio=2.5,
        circ_mv=circ_mv,
        total_mv=circ_mv * 1.2,
        bids=[OrderBookLevel(price=price, volume_lots=bid1_lots)] if bid1_lots > 0 else [],
        asks=[OrderBookLevel(price=price, volume_lots=ask1_lots)] if ask1_lots > 0 else [],
        source="stub",
        updated_at=datetime(2026, 11, 27, 10, 0, tzinfo=CN_TZ),
    )


async def _build_env(tmp_path: Path, quotes: list[QuoteSnapshot]) -> dict[str, Any]:
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    cache = MemoryTTLCache()
    router = _StubRouter(quotes)
    pm = PluginManager()
    cipher = SecretCipher(tmp_path / "master.key")
    notifier = NotifierDispatcher(pm, db, cipher)
    universe = MarketUniverseEngine(router, lake, db, None, cache)  # type: ignore[arg-type]
    # 这些离线策略场景的全部证券由夹具定义，生产目录冷启动另有真实阈值测试。
    async def fixture_directory(exclude_bse=False):
        rows = await universe._local_equities()
        if not rows:
            rows = [
                Security(symbol=q.symbol, name=q.name, board="main", industry="")
                for q in router._quotes
            ]
        return [row for row in rows if not exclude_bse or row.board != "bse"]

    universe.get_equity_directory = fixture_directory
    short_term = ShortTermEngine(
        router,  # type: ignore[arg-type]
        lake,
        db,
        cache,
        notifier,
        fuyao_mcp=None,
        universe_engine=universe,
        market_sync=None,
    )
    return {
        "db": db,
        "lake": lake,
        "cache": cache,
        "router": router,
        "universe": universe,
        "short_term": short_term,
    }


@pytest.mark.asyncio
async def test_calendar_pre_market_isolation(tmp_path: Path) -> None:
    """用例 1（FIX-04）：验证 08:45/09:10 口径隔离及 15:00 前复盘快照写保护。"""
    cal = TradingCalendar()
    t_0845 = datetime(2026, 11, 27, 8, 45, 0, tzinfo=CN_TZ)
    t_0910 = datetime(2026, 11, 27, 9, 10, 0, tzinfo=CN_TZ)
    t_1030 = datetime(2026, 11, 27, 10, 30, 0, tzinfo=CN_TZ)
    t_1510 = datetime(2026, 11, 27, 15, 10, 0, tzinfo=CN_TZ)
    t_1535 = datetime(2026, 11, 27, 15, 35, 0, tzinfo=CN_TZ)

    assert cal.effective_data_trading_day(t_0845) == date(2026, 11, 26)
    assert cal.latest_completed_trading_day(t_0845) == date(2026, 11, 26)
    assert cal.effective_data_trading_day(t_0910) == date(2026, 11, 26)
    assert cal.latest_completed_trading_day(t_0910) == date(2026, 11, 26)
    assert cal.effective_data_trading_day(t_1030) == date(2026, 11, 27)
    assert cal.latest_completed_trading_day(t_1030) == date(2026, 11, 26)
    assert cal.latest_completed_trading_day(t_1510) == date(2026, 11, 27)

    quotes = [
        _make_quote("000001.SH", "上证指数", 3300.0, 3290.0, amount=3e11),
        _make_quote("600519.SH", "贵州茅台", 1520.0, 1500.0, amount=2e9),
    ]
    env = await _build_env(tmp_path, quotes)
    try:
        # 盘前 09:10 与盘中 10:30 调用 get_daily_review() 均禁止写入 daily_review_snapshots
        with pytest.raises(ReviewUnavailableError, match="2026-11-26"):
            await env["short_term"].get_daily_review(now=t_0910)
        res_intra = await env["short_term"].get_daily_review(now=t_1030)
        assert res_intra["trade_date"] == "2026-11-27"
        assert res_intra["is_intraday_preview"] is True

        async with env["db"].session() as sess:
            rows = (await sess.execute(select(DailyReviewSnapshot))).scalars().all()
        assert len(rows) == 0

        # 收盘价已定而盘后定价账未结时仅预览，15:30 后才正常归档。
        assert (await env["short_term"].get_daily_review(now=t_1510))["is_intraday_preview"] is True
        res_post = await env["short_term"].get_daily_review(now=t_1535)
        assert res_post["is_intraday_preview"] is False
        async with env["db"].session() as sess:
            rows_after = (await sess.execute(select(DailyReviewSnapshot))).scalars().all()
        assert len(rows_after) == 1
        assert rows_after[0].trade_date == "2026-11-27"
    finally:
        await env["db"].close()
        env["lake"].close()


@pytest.mark.asyncio
async def test_review_uses_only_saved_history_and_refreshes_only_today(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    env = await _build_env(tmp_path, [])
    engine: ShortTermEngine = env["short_term"]
    day = "2026-11-27"
    old = "2026-11-26"
    now = datetime(2026, 11, 27, 18, 30, tzinfo=CN_TZ)
    auction = AsyncMock(return_value={"benchmark": {"version": 2}})
    monkeypatch.setattr(engine, "get_auction_analysis", auction)
    monkeypatch.setattr(engine, "get_anomaly_and_capital_flow", AsyncMock(return_value={
        "liquidity_overview": {}, "post_northbound_macro": {}, "sector_flows": [], "stock_inflow_top": [],
    }))
    monkeypatch.setattr(engine, "get_sentiment_and_ladder", AsyncMock(return_value={
        "pools": {"limit_up": []}, "sentiment": {}, "ladder": [], "dragon_tiger": [],
    }))
    monkeypatch.setattr(engine, "_fetch_active_pool_quotes", AsyncMock(return_value=([], [], [], "stub")))
    monkeypatch.setattr(engine, "_evaluate_prev_watch_pool_realization", AsyncMock(return_value={}))
    try:
        await engine.save_review_note(old, "草稿不能充当历史行情")
        for target in [old, "2026-11-28", "2026-11-30", "20261127"]:
            with pytest.raises(ReviewUnavailableError):
                await engine.get_daily_review(target, now=now, force_refresh=True)
        auction.assert_not_awaited()
        await engine._upsert_review_snapshot(old, {"trade_date": old, "indices": []}, [])
        archived = await engine.get_daily_review(old, now=now, force_refresh=True)
        assert archived["is_historical_replay"] and archived["trade_date"] == old
        assert archived["user_note"] == "草稿不能充当历史行情"
        auction.assert_not_awaited()

        await engine._upsert_review_snapshot(day, {"trade_date": day, "auction_benchmark": {"version": 1}}, [])
        assert (await engine.get_daily_review(day, now=now))["auction_benchmark"] == {"version": 1}
        await engine.save_review_note(day, "今日笔记")
        refreshed = await engine.get_daily_review(now=now, force_refresh=True)
        auction.assert_awaited_once()
        assert refreshed["auction_benchmark"] == {"version": 2}
        assert refreshed["user_note"] == "今日笔记"
        assert (await engine.get_daily_review(day, now=now))["auction_benchmark"] == {"version": 2}
    finally:
        await env["db"].close()
        env["lake"].close()


@pytest.mark.asyncio
async def test_review_push_api_keeps_selected_date_and_omits_notes_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import httpx
    from fastapi import FastAPI

    from app.api.v1 import short_term

    env = await _build_env(tmp_path, [])
    engine: ShortTermEngine = env["short_term"]
    captured = AsyncMock(return_value=[{"status": "ok"}])
    monkeypatch.setattr(engine._notifier, "dispatch", captured)
    review = {
        "trade_date": "2026-11-25",
        "indices": [],
        "sentiment": {
            "stage": "中性", "score": 50, "position_advice": "观察", "limit_up_count": 0,
            "limit_down_count": 0, "max_continuous_board": 0, "broken_board_rate": 0,
            "promotion_rate": 0,
        },
        "liquidity": {"predicted_full_day_amount": 0, "vs_baseline_pct": 0},
        "top_sectors": [],
    }
    monkeypatch.setattr(short_term, "get_container", lambda: SimpleNamespace(
        short_term_engine=engine, settings=SimpleNamespace(web_base_url="http://127.0.0.1"),
    ))
    app = FastAPI()
    app.include_router(short_term.router, prefix="/api/v1")
    try:
        await engine._upsert_review_snapshot(review["trade_date"], review, [])
        await engine.save_review_note(review["trade_date"], "不可默认推送的私人笔记")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",headers={"Origin":"http://test","X-AP-Session":"a"*48}) as client:
            url = "/api/v1/short-term/review"
            response = await client.post(url + "/push", json={"trade_date": review["trade_date"]})
            assert response.status_code == 200, response.text
            payload = captured.await_args.args[0]
            assert review["trade_date"] in payload.title
            assert "私人笔记" not in payload.markdown_body
            assert (await client.post(url + "/push", json={
                "trade_date": review["trade_date"], "include_notes": True,
            })).status_code == 200
            assert "私人笔记" in captured.await_args.args[0].markdown_body
            missing = {"trade_date": "2026-11-24"}
            assert (await client.get(url, params=missing)).status_code == 404
            assert (await client.post(url + "/push", json=missing)).status_code == 404
            assert (await client.post(url + "/ai-stream", json=missing)).status_code == 404
            assert captured.await_count == 2
    finally:
        await env["db"].close()
        env["lake"].close()


@pytest.mark.asyncio
async def test_auction_no_intraday_fabrication(tmp_path: Path) -> None:
    """用例 2（FIX-01）：验证 09:30 后缺失 0925_final 严禁伪造竞价额，且真·弱转强严格检验昨日分歧基因。"""
    # 1) 09:30 之后缺失 0925_final 且无扶摇 Key：auction_amount / auction_ratio_prev 必须为 None，data_status=="partial"
    q_broken_prev = _make_quote(
        "002261.SZ", "拓维信息", 21.0, 20.0, open_p=20.8, amount=1_200_000_000.0
    )
    q_hard_prev = _make_quote(
        "000158.SZ", "常山北明", 22.0, 20.0, open_p=20.9, amount=900_000_000.0
    )
    env = await _build_env(tmp_path, [q_broken_prev, q_hard_prev])
    try:
        # 写入昨日涨跌停记录：002261 为昨日炸板分歧股，000158 为昨日一字硬板
        async with env["db"].session() as sess:
            sess.add(
                LimitUpDailyRecord(
                    trade_date="2026-11-26",
                    symbol="002261.SZ",
                    name="拓维信息",
                    theme="华为昇腾",
                    pool_type="broken",
                    continuous_boards=0,
                    amount=1_000_000_000.0,
                )
            )
            sess.add(
                LimitUpDailyRecord(
                    trade_date="2026-11-26",
                    symbol="000158.SZ",
                    name="常山北明",
                    theme="华为昇腾",
                    pool_type="limit_up",
                    continuous_boards=2,
                    amount=1_000_000_000.0,
                )
            )
        # 写入昨日 K 线以供昨日全天成交额基数计算
        env["lake"].upsert_daily_bars(
            [
                {
                    "symbol": "002261.SZ",
                    "trade_date": date(2026, 11, 26),
                    "open": 19.5,
                    "high": 21.2,
                    "low": 19.4,
                    "close": 20.0,
                    "volume": 50_000_000.0,
                    "amount": 1_000_000_000.0,
                    "pct_chg": 2.5,
                },
                {
                    "symbol": "000158.SZ",
                    "trade_date": date(2026, 11, 26),
                    "open": 20.0,
                    "high": 20.0,
                    "low": 20.0,
                    "close": 20.0,
                    "volume": 50_000_000.0,
                    "amount": 1_000_000_000.0,
                    "pct_chg": 10.0,
                },
            ]
        )

        # 场景 A：10:15 盘中缺失 0925_final -> 不得伪造竞价成交额
        res_partial = await env["short_term"].get_auction_analysis(
            now=datetime(2026, 11, 27, 10, 15, tzinfo=CN_TZ)
        )
        assert res_partial["data_status"] == "partial"
        all_rows = res_partial["tabs"]["volume_burst"]
        assert all(r["auction_amount"] is None for r in all_rows)
        assert all(r["auction_ratio_prev"] is None for r in all_rows)

        # 场景 B：写入真实 0925_final（竞价额 8000 万 = 昨日成交额 8% >= 5.5%）-> 仅昨日炸板的 002261 命中「真·弱转强抢筹」，昨日硬板 000158 绝不误判
        env["lake"].upsert_auction_ticks(
            [
                {
                    "symbol": "002261.SZ",
                    "trade_date": date(2026, 11, 27),
                    "phase": "0925_final",
                    "tick_time": "09:25:05",
                    "price": 20.8,
                    "prev_close": 20.0,
                    "open_pct": 4.0,
                    "matched_vol": 3_846_153.0,
                    "matched_amount": 80_000_000.0,
                    "bid1_vol": 500_000.0,
                    "ask1_vol": 100_000.0,
                },
                {
                    "symbol": "000158.SZ",
                    "trade_date": date(2026, 11, 27),
                    "phase": "0925_final",
                    "tick_time": "09:25:05",
                    "price": 20.9,
                    "prev_close": 20.0,
                    "open_pct": 4.5,
                    "matched_vol": 3_827_751.0,
                    "matched_amount": 80_000_000.0,
                    "bid1_vol": 500_000.0,
                    "ask1_vol": 100_000.0,
                },
            ]
        )
        res_exact = await env["short_term"].get_auction_analysis(
            now=datetime(2026, 11, 27, 10, 15, tzinfo=CN_TZ)
        )
        assert res_exact["data_status"] == "live"
        w2s_syms = [r["symbol"] for r in res_exact["tabs"]["weak_to_strong"]]
        assert "002261.SZ" in w2s_syms
        assert "000158.SZ" not in w2s_syms
    finally:
        await env["db"].close()
        env["lake"].close()


@pytest.mark.asyncio
async def test_ring_buffer_vwap_and_velocity(tmp_path: Path) -> None:
    """用例 3（RING-01 & FIX-02）：连续 6 帧全市场快照校验 VWAP 单位自适应、3m 涨速爆量、封单衰减与首触时间戳不漂移。"""
    # 验证 VWAP 单位自适应（volume 误传“手”时自动校准 100 倍落入 [low, high]）
    vw_shares = compute_adaptive_vwap(10.5, 1_000_000.0, 10_200_000.0, 10.0, 10.6)
    vw_lots_bug = compute_adaptive_vwap(10.5, 10_000.0, 10_200_000.0, 10.0, 10.6)
    assert vw_shares == pytest.approx(10.2, abs=1e-3)
    assert vw_lots_bug == pytest.approx(10.2, abs=1e-3)

    env = await _build_env(tmp_path, [])
    universe: MarketUniverseEngine = env["universe"]
    short_term: ShortTermEngine = env["short_term"]
    try:
        # 喂入连续 6 帧（间隔 60s：09:55 -> 10:00）
        # 股票 A (002261.SZ): 09:57(t=120) 价格 20.0 成交 1.2亿 -> 10:00(t=300) 急拉至 20.9 (+4.5%) 成交增至 2.4亿（3m新增1.2亿，爆量明显）
        # 股票 B (603019.SH): 涨停价 22.0，买一封单从 09:59 10000手 骤降至 10:00 3000手 (-70%)
        base_dt = datetime(2026, 11, 27, 9, 55, 0, tzinfo=CN_TZ)
        a_prices = [20.0, 20.0, 20.0, 20.2, 20.6, 20.9]
        a_amts = [1.0e8, 1.1e8, 1.2e8, 1.5e8, 1.95e8, 2.4e8]
        b_bid_lots = [12000.0, 11500.0, 11000.0, 10500.0, 10000.0, 3000.0]

        last_quotes: list[QuoteSnapshot] = []
        for idx in range(6):
            cur_dt = base_dt + timedelta(seconds=idx * 60)
            qa = _make_quote(
                "002261.SZ",
                "拓维信息",
                a_prices[idx],
                20.0,
                open_p=20.0,
                high=max(a_prices[: idx + 1]),
                low=19.9,
                volume=a_amts[idx] / max(1.0, a_prices[idx]),
                amount=a_amts[idx],
            )
            qb = _make_quote(
                "603019.SH",
                "中科曙光",
                22.0,
                20.0,
                open_p=21.5,
                high=22.0,
                low=21.5,
                volume=10_000_000.0,
                amount=2.18e8,
                bid1_lots=b_bid_lots[idx],
            )
            last_quotes = [qa, qb]
            universe.push_snapshot_frame(last_quotes, frame_ts=cur_dt.timestamp(), wall_dt=cur_dt)

        micro = universe.get_microstructure_map()
        ma = micro["002261.SZ"]
        mb = micro["603019.SH"]
        assert ma.ret_3m == pytest.approx(4.5, abs=0.05)
        assert ma.amt_3m == pytest.approx(1.2e8, abs=1e5)
        assert ma.vol_burst_3m >= 3.0
        assert mb.is_at_limit_up is True
        assert mb.seal_delta_1m_pct == pytest.approx(-70.0, abs=0.5)

        # 验证同事件 10 分钟冷却期内首次触发时间戳不漂移
        t1 = datetime(2026, 11, 27, 10, 0, 0, tzinfo=CN_TZ)
        t2 = datetime(2026, 11, 27, 10, 5, 30, tzinfo=CN_TZ)
        first_ts = short_term._resolve_anomaly_time("2026-11-27", "002261.SZ", "火箭发射", t1)
        second_ts = short_term._resolve_anomaly_time("2026-11-27", "002261.SZ", "火箭发射", t2)
        assert first_ts == "10:00:00"
        assert second_ts == "10:00:00"
    finally:
        await env["db"].close()
        env["lake"].close()


def test_news_entity_source_disambiguation() -> None:
    """用例 4（FIX-06）：验证剥离数据源前缀与平台同名证券消歧守卫。"""
    sec_dir = (
        {"002261": ("002261.SZ", "华为算力"), "300033": ("300033.SZ", "互联网金融")},
        [
            ("002261.SZ", "拓维信息", "华为算力"),
            ("300033.SZ", "同花顺", "互联网金融"),
        ],
    )
    _, _, _, syms1, themes1 = NewsCatalystEngine.classify_article(
        "【同花顺扶摇飙升异动】拓维信息(002261.SZ) 人气快速攀升",
        "同花顺扶摇飙升监测：拓维信息(002261.SZ) 资金关注度快速抬升。",
        sec_directory=sec_dir,
    )
    assert "002261.SZ" in syms1
    assert "300033.SZ" not in syms1
    assert "华为算力" in themes1

    _, _, _, syms2, _ = NewsCatalystEngine.classify_article(
        "同花顺(300033.SZ)发布三季报",
        "同花顺公告称前三季度净利润同比增长。",
        sec_directory=sec_dir,
    )
    assert "300033.SZ" in syms2


def test_cffex_exact_expiry_days() -> None:
    """用例 5（FIX-07）：验证中金所精确第三个周五交割日与交割周保底保护。"""
    # 2026-11-27 晚于 11 月第三个周五 (2026-11-20)，当月主力指向 12 月第三个周五 2026-12-18 (剩 21 天)
    settle_dt, rem_days = _days_to_cffex_settlement(date(2026, 11, 27))
    assert settle_dt == date(2026, 12, 18)
    assert rem_days == 21

    # 交割周前一日 (2026-12-17) 剩余 1 天，年化折算分母保底 max(2, remaining_days) == 2
    settle_pre, rem_pre = _days_to_cffex_settlement(date(2026, 12, 17))
    assert settle_pre == date(2026, 12, 18)
    assert rem_pre == 1
    assert max(2, rem_pre) == 2


def test_screener_stratified_sampling_no_alpha_bias() -> None:
    """用例 7（FIX-08）：验证选股回测抽样覆盖 60/00/300/688 四大板块，不再按字母序截断前 160 只。"""
    dummy_df = pl.DataFrame({"close": [10.0]})
    bundles: list[tuple[str, str, str, pl.DataFrame]] = []
    # 按字母序构造 900 只标的：前 300 只全是 00xxxx.SZ，随后 300xxx / 60xxxx / 688xxx
    for i in range(300):
        bundles.append((f"000{i:03d}.SZ", f"深主{i}", "深主板", dummy_df))
    for i in range(200):
        bundles.append((f"300{i:03d}.SZ", f"创业{i}", "创业板", dummy_df))
    for i in range(250):
        bundles.append((f"600{i:03d}.SH", f"沪主{i}", "沪主板", dummy_df))
    for i in range(150):
        bundles.append((f"688{i:03d}.SH", f"科创{i}", "科创板", dummy_df))

    sampled = ScreenerEngine.select_stratified_bundles(bundles, target_size=640)
    assert len(sampled) == 640
    syms = [x[0] for x in sampled]
    assert any(s.startswith("00") for s in syms)
    assert any(s.startswith("300") for s in syms)
    assert any(s.startswith("60") for s in syms)
    assert any(s.startswith("688") for s in syms)
    # 验证各板块抽样比例均具备显著代表性（无单一板块垄断）
    assert sum(1 for s in syms if s.startswith("60")) >= 120
    assert sum(1 for s in syms if s.startswith("300")) >= 100
    assert sum(1 for s in syms if s.startswith("688")) >= 80


def test_intraday_regime_gate_modes() -> None:
    """Phase 2（GATE-01）：验证盘中大盘红绿灯总闸门三档状态机（进攻 / 结构分歧 / 退潮防守）。"""
    gate = IntradayRegimeGate()
    t_live = datetime(2026, 11, 27, 10, 15, tzinfo=CN_TZ)

    # 1. 主升进攻局：高情绪 + 低炸板率(<28%) + 广度健康
    res_off = gate.evaluate(
        sentiment_score=74.0,
        broken_board_rate=16.5,
        limit_down_count=2,
        up_ratio=72.0,
        median_pct=1.15,
        yellow_white_diff=0.9,
        im_basis_annualized_pct=2.0,
        volume_vs_ma5_pct=18.0,
        now=t_live,
    )
    assert res_off["mode"] == "OFFENSIVE"
    assert res_off["gate_score"] >= 62.0
    assert len(res_off["allowed_strategies"]) == 7

    # 2. 结构分歧局：炸板率 36% 即使情绪中上也不得进入 OFFENSIVE
    res_div = gate.evaluate(
        sentiment_score=64.0,
        broken_board_rate=36.0,
        limit_down_count=6,
        up_ratio=46.0,
        median_pct=-0.2,
        yellow_white_diff=-0.4,
        im_basis_annualized_pct=-5.0,
        volume_vs_ma5_pct=5.0,
        now=t_live,
    )
    assert res_div["mode"] == "STRUCTURAL_DIVERGENCE"
    assert res_div["position_cap_pct"] == 50
    assert "strat_01_leader_arb" in res_div["allowed_strategies"]
    assert "strat_03_vwap_pullback" in res_div["allowed_strategies"]
    assert "strat_06_seal_quality" not in res_div["allowed_strategies"]

    # 3. 退潮防守局：跌停 >= 20 家或炸板率 >= 45% 强制冻结新开仓策略
    res_def = gate.evaluate(
        sentiment_score=32.0,
        broken_board_rate=47.0,
        limit_down_count=24,
        up_ratio=18.0,
        median_pct=-2.1,
        yellow_white_diff=-1.5,
        im_basis_annualized_pct=-12.0,
        volume_vs_ma5_pct=-10.0,
        now=t_live,
    )
    assert res_def["mode"] == "DEFENSIVE_FREEZE"
    assert res_def["allowed_strategies"] == ["strat_07_holding_t0"]


@pytest.mark.asyncio
async def test_intraday_regime_gate_and_strategies(tmp_path: Path) -> None:
    """用例 6（GATE-01 & STRAT-01/03/06）：构造『前排算力一字封死 + 全市场炸板率 36%』分歧盘面测试夹具。"""
    # 构造「算力租赁」主线 3 只涨停（含 1 只 2 板 09:25 一字封单 2.2 亿）+ 1 只 20cm 弹性套利 + 1 只容量中军 + 1 只 VWAP 首踩 + 1 只封单骤减预警
    base_dt = datetime(2026, 11, 27, 10, 0, 0, tzinfo=CN_TZ)

    def _frame_quotes(step: int) -> list[QuoteSnapshot]:
        # 5 步，每步 60 秒（09:56 -> 10:00）
        # 1) 000158.SZ 常山北明：算力龙头 2 板，涨停 22.00，买一封单 100000 手 (= 2.2亿)
        q_lead = _make_quote(
            "000158.SZ", "常山北明", 22.00, 20.00,
            open_p=22.00, high=22.00, low=22.00,
            volume=5_000_000.0, amount=1.1e8, circ_mv=120.0, bid1_lots=100_000.0,
        )
        # 2) 002197.SZ 证通电子：算力跟风涨停 11.00，但最后 1 分钟买一封单从 20000 手骤降至 6000 手 (-70%) -> 触发 STRAT-06 防炸告警
        b_lots = 6_000.0 if step == 4 else 20_000.0
        q_decay = _make_quote(
            "002197.SZ", "证通电子", 11.00, 10.00,
            open_p=10.80, high=11.00, low=10.70,
            volume=18_000_000.0, amount=1.96e8, circ_mv=60.0, bid1_lots=b_lots,
        )
        # 3) 002261.SZ 拓维信息：算力第 3 只涨停
        q_lu3 = _make_quote(
            "002261.SZ", "拓维信息", 22.00, 20.00,
            open_p=21.20, high=22.00, low=21.00,
            volume=25_000_000.0, amount=5.4e8, circ_mv=180.0, bid1_lots=60_000.0,
        )
        # 4) 300308.SZ 中际旭创（算力 20cm 弹性套利）：现价 +6.5%，站在 VWAP 上方 +1.2%，近 3m 放量爆量 -> 触发 STRAT-01 20cm
        px_20 = [104.0, 104.2, 104.8, 105.6, 106.5][step]
        amt_20 = [2.0e8, 2.2e8, 2.6e8, 3.6e8, 4.8e8][step]
        q_20cm = _make_quote(
            "300308.SZ", "中际旭创", px_20, 100.0,
            open_p=103.5, high=px_20, low=103.2,
            volume=amt_20 / 105.2, amount=amt_20, circ_mv=350.0,
        )
        # 5) 603019.SH 中科曙光（算力百亿容量趋势中军）：流通 600 亿，贴近 VWAP +0.3%，全程站稳均线上 -> 触发 STRAT-01 中军 & STRAT-03 VWAP首踩
        px_cap = [52.6, 52.4, 52.1, 51.85, 51.95][step]
        amt_cap = [1.0e9, 1.05e9, 1.08e9, 1.10e9, 1.11e9][step]
        q_cap = _make_quote(
            "603019.SH", "中科曙光", px_cap, 50.0,
            open_p=51.0, high=52.6, low=50.9,
            volume=amt_cap / 51.8, amount=amt_cap, circ_mv=600.0,
        )
        return [q_lead, q_decay, q_lu3, q_20cm, q_cap]

    final_quotes = _frame_quotes(4)
    env = await _build_env(tmp_path, final_quotes)
    try:

        async with env["db"].session() as sess:
            for sym, nm, board in (
                ("000158.SZ", "常山北明", "main"),
                ("002197.SZ", "证通电子", "main"),
                ("002261.SZ", "拓维信息", "main"),
                ("300308.SZ", "中际旭创", "chinext"),
                ("603019.SH", "中科曙光", "main"),
            ):
                sess.add(
                    Security(
                        symbol=sym,
                        code=sym.split(".")[0],
                        name=nm,
                        pinyin_abbr="",
                        exchange=sym.split(".")[1],
                        board=board,
                        industry="算力租赁",
                    )
                )

        # 写入 30 日向上趋势历史日线，满足 RPS20 >= 78 与 close > MA10 > MA20
        bar_rows: list[dict[str, Any]] = []
        for sym, start_px, end_px, avg_amt in (
            ("300308.SZ", 72.0, 100.0, 2.5e9),
            ("603019.SH", 38.0, 50.0, 2.8e9),
            ("000158.SZ", 16.0, 20.0, 1.0e9),
            ("002197.SZ", 9.0, 10.0, 6e8),
            ("002261.SZ", 18.0, 20.0, 9e8),
        ):
            for d_i in range(30):
                dt_bar = date(2026, 10, 15) + timedelta(days=d_i)
                c = start_px + (end_px - start_px) * (d_i / 29.0)
                bar_rows.append(
                    {
                        "symbol": sym,
                        "trade_date": dt_bar,
                        "open": round(c * 0.99, 2),
                        "high": round(c * 1.01, 2),
                        "low": round(c * 0.98, 2),
                        "close": round(c, 2),
                        "volume": round(avg_amt / c, 2),
                        "amount": avg_amt,
                        "pct_chg": 1.2,
                        "turnover_rate": 4.5,
                    }
                )
        env["lake"].upsert_daily_bars(bar_rows)

        # 喂入连续 5 帧快照建立环形微结构
        for idx in range(5):
            cur_dt = base_dt - timedelta(seconds=(4 - idx) * 60)
            env["universe"].push_snapshot_frame(
                _frame_quotes(idx), frame_ts=cur_dt.timestamp(), wall_dt=cur_dt
            )

        macro_eng = MacroTimingEngine(env["router"], env["lake"], env["cache"])  # type: ignore[arg-type]
        risk_eng = RiskRadarEngine(env["router"], env["lake"], env["db"], env["cache"])  # type: ignore[arg-type]

        # 构造受控「炸板率 36%」结构分歧盘面桩响应
        async def _mock_sent(exclude_st: bool = True) -> dict[str, Any]:
            return {
                "sentiment": {
                    "score": 60.0,
                    "broken_board_rate": 36.0,
                    "limit_down_count": 4,
                    "up_ratio": 48.0,
                },
                "regulatory_watch": [],
                "pools": {
                    "limit_up": [
                        {
                            "symbol": "000158.SZ",
                            "name": "常山北明",
                            "theme": "算力租赁",
                            "price": 22.0,
                            "pct_chg": 10.0,
                            "continuous_boards": 2,
                            "first_seal_time": "09:25:00",
                            "seal_amount": 2.2e8,
                            "amount": 1.1e8,
                            "broken_count": 0,
                        },
                        {
                            "symbol": "002197.SZ",
                            "name": "证通电子",
                            "theme": "算力租赁",
                            "price": 11.0,
                            "pct_chg": 10.0,
                            "continuous_boards": 1,
                            "first_seal_time": "09:40:00",
                            "seal_amount": 6.6e6,
                            "amount": 1.96e8,
                            "broken_count": 0,
                        },
                        {
                            "symbol": "002261.SZ",
                            "name": "拓维信息",
                            "theme": "算力租赁",
                            "price": 22.0,
                            "pct_chg": 10.0,
                            "continuous_boards": 1,
                            "first_seal_time": "09:42:00",
                            "seal_amount": 1.32e8,
                            "amount": 5.4e8,
                            "broken_count": 0,
                        },
                    ],
                    "broken": [],
                    "limit_down": [],
                    "prev_limit_up": [],
                },
            }

        async def _mock_macro() -> dict[str, Any]:
            return {"futures_basis": [{"contract": "IM0", "annualized_basis_pct": -5.5}]}

        async def _mock_anom(now: datetime | None = None) -> dict[str, Any]:
            return {
                "liquidity_overview": {"vs_baseline_pct": 6.5},
                "sector_flows": [{"theme": "算力租赁", "main_net_inflow": 6.5e8}],
            }

        async def _mock_auction(now: datetime | None = None) -> dict[str, Any]:
            return {"tabs": {"weak_to_strong": []}}

        env["short_term"].get_sentiment_and_ladder = _mock_sent  # type: ignore[method-assign]
        env["short_term"].get_anomaly_and_capital_flow = _mock_anom  # type: ignore[method-assign]
        env["short_term"].get_auction_analysis = _mock_auction  # type: ignore[method-assign]
        macro_eng.get_macro_overview = _mock_macro  # type: ignore[method-assign]

        strat_eng = IntradayStrategyEngine(
            env["router"],  # type: ignore[arg-type]
            env["lake"],
            env["db"],
            env["cache"],
            universe_engine=env["universe"],
            short_term_engine=env["short_term"],
            macro_engine=macro_eng,
            risk_engine=risk_eng,
        )

        ov = await strat_eng.get_overview(now=base_dt)
        # 1. 验证总闸门精准输出 STRUCTURAL_DIVERGENCE
        assert ov["gate"]["mode"] == "STRUCTURAL_DIVERGENCE"
        assert ov["gate"]["broken_board_rate"] == pytest.approx(36.0)

        # 2. 验证 STRAT-01 捕获 20cm (300308.SZ) 与百亿容量中军 (603019.SH) 且附带锚定龙头与硬止损位
        s1 = ov["signals_by_strategy"]["strat_01_leader_arb"]
        s1_syms = {x["symbol"]: x for x in s1}
        assert "300308.SZ" in s1_syms
        assert "603019.SH" in s1_syms
        assert s1_syms["300308.SZ"]["stop_loss_price"] is not None
        assert "常山北明" in (s1_syms["300308.SZ"]["linked_leader"] or "")

        # 3. 验证 STRAT-03 捕获 VWAP 首次缩量回踩低吸 (603019.SH)
        s3 = ov["signals_by_strategy"]["strat_03_vwap_pullback"]
        assert any(x["symbol"] == "603019.SH" and x["stop_loss_price"] is not None for x in s3)

        # 4. 验证 STRAT-06 防炸雷达捕获封单骤降 70% 的 002197.SZ
        decay = ov["seal_decay_radar"]
        assert any(
            x["symbol"] == "002197.SZ" and x["seal_delta_1m_pct"] <= -45.0
            for x in decay
        )
    finally:
        await env["db"].close()
        env["lake"].close()


@pytest.mark.asyncio
async def test_opt23_noise_concept_filtering_and_sync(tmp_path: Path) -> None:
    """Phase 4（OPT-23）：验证噪音概念黑名单精准拦截非业务标签，且 sync_security_concepts 离线种子落库与读取闭环。"""
    from app.engines.universe import is_noise_concept
    from app.storage.models import SecurityConcept

    assert is_noise_concept("融资融券") is True
    assert is_noise_concept("深股通") is True
    assert is_noise_concept("富时罗素") is True
    assert is_noise_concept("昨日涨停_含一字") is True
    assert is_noise_concept("华为算力") is False
    assert is_noise_concept("商业航天") is False

    env = await _build_env(tmp_path, [])
    try:
        res = await env["universe"].sync_security_concepts(allow_network=False)
        assert res["mapping_count"] > 0
        assert res["concept_count"] >= 6

        # 人为插入一条噪音标签验证策略读取层二次过滤防污染
        async with env["db"].session() as sess:
            sess.add(
                SecurityConcept(
                    symbol="002261.SZ",
                    concept_code="BK_NOISE",
                    concept_name="融资融券",
                )
            )

        macro_eng = MacroTimingEngine(env["router"], env["lake"], env["cache"])  # type: ignore[arg-type]
        risk_eng = RiskRadarEngine(env["router"], env["lake"], env["db"], env["cache"])  # type: ignore[arg-type]
        strat_eng = IntradayStrategyEngine(
            env["router"],  # type: ignore[arg-type]
            env["lake"],
            env["db"],
            env["cache"],
            universe_engine=env["universe"],
            short_term_engine=env["short_term"],
            macro_engine=macro_eng,
            risk_engine=risk_eng,
        )
        cmap = await strat_eng._load_symbol_concepts_map()
        assert "华为算力" in cmap.get("002261.SZ", [])
        assert "融资融券" not in cmap.get("002261.SZ", [])
    finally:
        await env["db"].close()
        env["lake"].close()


@pytest.mark.asyncio
async def test_opt24_industry_rrg_and_crowding(tmp_path: Path) -> None:
    """Phase 4（OPT-24）：验证行业宽度、近60日成交拥挤度预警与 ECharts RRG 四象限5日拖尾轨迹。"""
    from app.engines.technical import TechnicalEngine
    from app.engines.trend_sides import TrendAndSidesEngine

    env = await _build_env(tmp_path, [])
    try:
        async with env["db"].session() as sess:
            for sym, nm, ind in (
                ("600001.SH", "算力甲", "算力硬件"),
                ("600002.SH", "算力乙", "算力硬件"),
                ("600003.SH", "消费甲", "传统消费"),
                ("600004.SH", "消费乙", "传统消费"),
            ):
                sess.add(
                    Security(
                        symbol=sym,
                        code=sym.split(".")[0],
                        name=nm,
                        pinyin_abbr="",
                        exchange="SH",
                        board="main",
                        industry=ind,
                    )
                )

        # 构造 35 日历史行情：算力硬件持续走强且末日成交放量至 60 日极值；传统消费持续走弱
        bars: list[dict[str, Any]] = []
        idx_bars: list[dict[str, Any]] = []
        start_d = date(2026, 9, 25)
        for i in range(35):
            td = start_d + timedelta(days=i)
            idx_c = 4000.0 * (1.0 + i * 0.001)
            idx_bars.append(
                {
                    "symbol": "000300.SH",
                    "trade_date": td,
                    "open": idx_c,
                    "high": idx_c * 1.005,
                    "low": idx_c * 0.995,
                    "close": idx_c,
                    "volume": 1e8,
                    "amount": 3e11,
                    "pct_chg": 0.1,
                    "turnover_rate": 0.5,
                }
            )
            for sym in ("600001.SH", "600002.SH"):
                c = 20.0 * (1.0 + i * 0.015)
                amt = 4.0e9 if i == 34 else 8.0e8
                bars.append(
                    {
                        "symbol": sym,
                        "trade_date": td,
                        "open": c * 0.99,
                        "high": c * 1.01,
                        "low": c * 0.98,
                        "close": c,
                        "volume": amt / c,
                        "amount": amt,
                        "pct_chg": 1.5,
                        "turnover_rate": 4.0,
                    }
                )
            for sym in ("600003.SH", "600004.SH"):
                c = 20.0 * (1.0 - i * 0.008)
                amt = 3.0e8
                bars.append(
                    {
                        "symbol": sym,
                        "trade_date": td,
                        "open": c * 1.01,
                        "high": c * 1.01,
                        "low": c * 0.99,
                        "close": c,
                        "volume": amt / c,
                        "amount": amt,
                        "pct_chg": -0.8,
                        "turnover_rate": 1.5,
                    }
                )
        env["lake"].upsert_daily_bars(idx_bars, is_index=True)
        env["lake"].upsert_daily_bars(bars, is_index=False)

        pm = PluginManager()
        tech = TechnicalEngine(pm)
        trend_eng = TrendAndSidesEngine(
            env["router"],  # type: ignore[arg-type]
            env["lake"],
            None,  # type: ignore[arg-type]
            tech,
            env["cache"],
            universe_engine=env["universe"],
        )
        rrg = await trend_eng.compute_industry_rrg_and_breadth()
        by_ind = {r["industry"]: r for r in rrg}
        assert "算力硬件" in by_ind and "传统消费" in by_ind
        ai_row = by_ind["算力硬件"]
        cons_row = by_ind["传统消费"]
        assert ai_row["pct_above_ma20"] == 100.0
        assert ai_row["crowding_alert"] is True
        assert ai_row["crowding_label"] == "高拥挤防兑现"
        assert ai_row["rs_ratio"] > cons_row["rs_ratio"]
        assert len(ai_row["trail"]) == 5
        assert ai_row["quadrant"] in ("Leading", "Improving", "Weakening", "Lagging")
    finally:
        await env["db"].close()
        env["lake"].close()


@pytest.mark.asyncio
async def test_opt25_pre_market_plan_and_watch_pool_realization(tmp_path: Path) -> None:
    """Phase 4（OPT-25）：验证盘前作战图四宫格、昨日观察池实时兑现核验与持仓隔夜公告红灯告警。"""
    import json

    from app.storage.models import CorporateAnnouncement, PortfolioPosition

    # 昨日观察池 2 只：002261.SZ 今日高开 +4.2% 且站稳 VWAP (达标)；603019.SH 低开 -4.5% (核按钮放弃)
    q1 = _make_quote(
        "002261.SZ", "拓维信息", 21.10, 20.00,
        open_p=20.84, high=21.30, low=20.70, volume=10_000_000.0, amount=2.10e8,
    )
    q2 = _make_quote(
        "603019.SH", "中科曙光", 47.20, 50.00,
        open_p=47.75, high=48.10, low=47.00, volume=8_000_000.0, amount=3.80e8,
    )
    env = await _build_env(tmp_path, [q1, q2])
    try:
        async with env["db"].session() as sess:
            sess.add(
                DailyReviewSnapshot(
                    trade_date="2026-11-26",
                    summary_json="{}",
                    watch_pool_json=json.dumps(
                        [
                            {
                                "symbol": "002261.SZ",
                                "name": "拓维信息",
                                "theme": "华为算力",
                                "role": "2板空间高标",
                                "price": 20.0,
                                "pct_chg": 10.0,
                                "anchor_rule": "次日竞价高开 >2% 且不破 VWAP 确认",
                            },
                            {
                                "symbol": "603019.SH",
                                "name": "中科曙光",
                                "theme": "AI算力",
                                "role": "2板空间高标",
                                "price": 50.0,
                                "pct_chg": 10.0,
                                "anchor_rule": "次日竞价高开 >2%，低开核按钮放弃",
                            },
                        ],
                        ensure_ascii=False,
                    ),
                )
            )
            sess.add(
                PortfolioPosition(
                    symbol="603019.SH",
                    name="中科曙光",
                    shares=1000,
                    avg_cost=50.0,
                    stop_loss=48.0,
                )
            )
            sess.add(
                CorporateAnnouncement(
                    ann_id="cninfo_red_001",
                    symbol="603019.SH",
                    name="中科曙光",
                    title="关于控股股东拟减持公司股份计划的预披露公告",
                    category="减持/解禁",
                    risk_level="red",
                    publish_date="2026-11-26",
                    url="http://static.cninfo.com.cn/test.pdf",
                )
            )

        macro_eng = MacroTimingEngine(env["router"], env["lake"], env["cache"])  # type: ignore[arg-type]

        async def _mock_macro() -> dict[str, Any]:
            return {
                "global_anchors": [{"code": "hf_CHA50CFD", "name": "富时中国A50", "category": "A50期指", "price": 13500.0, "pct_chg": -0.8}],
                "mapping_hints": ["富时中国 A50 期指 -0.80%，权重蓝筹呈现承压低开预期"],
                "stock_bond_seesaw": {"regime": "债强股弱", "sh_index_pct": -0.3, "bond_30y_etf_price": 115.0, "bond_30y_etf_pct": 0.2, "bond_10y_etf_pct": 0.1},
                "im_basis_warning": "",
            }

        macro_eng.get_macro_overview = _mock_macro  # type: ignore[method-assign]
        env["short_term"]._macro = macro_eng

        dt_pre = datetime(2026, 11, 27, 9, 26, 0, tzinfo=CN_TZ)
        plan = await env["short_term"].get_pre_market_plan(trade_date_str="2026-11-27", now=dt_pre)
        assert plan["is_pre_market_window"] is True
        assert plan["overnight_announcements"]["red_count"] == 1
        assert plan["opening_tone"]["level"] == "cautious"

        wp = plan["prev_watch_pool"]
        assert wp["source_trade_date"] == "2026-11-26"
        assert wp["total_count"] == 2
        assert wp["matched_count"] == 1
        assert wp["win_rate_pct"] == pytest.approx(50.0)
        by_sym = {x["symbol"]: x for x in wp["items"]}
        assert by_sym["002261.SZ"]["rule_matched"] is True
        assert by_sym["603019.SH"]["rule_matched"] is False
    finally:
        await env["db"].close()
        env["lake"].close()


@pytest.mark.asyncio
async def test_opt26_dynamic_structural_alerts_and_tilt_breaker(tmp_path: Path) -> None:
    """Phase 4（OPT-26）：验证四大动态结构预警、30 分钟冷却防重与交易员连亏回撤冷静熔断横幅。"""
    from app.engines.automation import AutomationAlertEngine
    from app.engines.etf_national import NationalEtfEngine
    from app.storage.models import PortfolioPosition, TradeJournalEntry, WatchlistItem

    # 持仓 002261.SZ：VWAP=20.5，现价=19.4 (偏离 -5.37% <= -1.5% 且破硬止损 19.8，当日浮亏 -3.0%)
    # 自选 603019.SH：涨停 22.0，买一封单 1m 骤降 -65%
    t0 = datetime(2026, 11, 27, 10, 0, 0, tzinfo=CN_TZ)
    t1 = datetime(2026, 11, 27, 10, 12, 0, tzinfo=CN_TZ)

    q_hold_0 = _make_quote(
        "002261.SZ", "拓维信息", 19.40, 20.00,
        open_p=20.60, high=20.70, low=19.35, volume=10_000_000.0, amount=2.05e8,
    )
    q_lu_0 = _make_quote(
        "603019.SH", "中科曙光", 22.00, 20.00,
        open_p=21.60, high=22.00, low=21.50, volume=10_000_000.0, amount=2.18e8, bid1_lots=20_000.0,
    )
    q_lu_1 = _make_quote(
        "603019.SH", "中科曙光", 22.00, 20.00,
        open_p=21.60, high=22.00, low=21.50, volume=10_050_000.0, amount=2.191e8, bid1_lots=7_000.0,
    )

    env = await _build_env(tmp_path, [q_hold_0, q_lu_1])
    try:
        async with env["db"].session() as sess:
            sess.add(
                PortfolioPosition(
                    symbol="002261.SZ",
                    name="拓维信息",
                    shares=1000,
                    avg_cost=20.20,
                    stop_loss=19.80,
                )
            )
            sess.add(WatchlistItem(symbol="603019.SH", name="中科曙光", group_name="默认"))
            for idx in range(3):
                sess.add(
                    TradeJournalEntry(
                        trade_date="2026-11-26",
                        symbol="002261.SZ",
                        name="拓维信息",
                        direction="sell",
                        mistake_tag="追高打板",
                        pnl_pct=-2.5 - idx * 0.5,
                    )
                )

        # 在 t0 前喂入两帧（间距 60s），不能让 t0 的巡检看到 t1 的未来报价。
        prev = t0 - timedelta(seconds=60)
        q_hold_0.updated_at = q_hold_0.exchange_timestamp = t0
        q_lu_0.updated_at = q_lu_0.exchange_timestamp = prev
        q_lu_1.updated_at = q_lu_1.exchange_timestamp = t0
        env["universe"].push_snapshot_frame([q_hold_0, q_lu_0], wall_dt=prev)
        env["universe"].push_snapshot_frame([q_hold_0, q_lu_1], wall_dt=t0)

        # 桩：炸板率 44% 触发全市场系统性风险，国家队护盘返回低分不干扰
        async def _mock_sent(exclude_st: bool = True) -> dict[str, Any]:
            return {
                "sentiment": {
                    "score": 38.0,
                    "stage": "退潮冰点",
                    "broken_board_rate": 44.0,
                    "limit_up_count": 20,
                    "limit_down_count": 12,
                    "up_ratio": 30.0,
                    "position_advice": "空仓防守",
                }
            }

        async def _mock_etf(focus_symbol: str = "510300.SH") -> dict[str, Any]:
            return {"intervention_monitor": {"overall_score": 20.0, "summary": "", "alert_level": "低", "disclaimer": ""}}

        env["short_term"].get_sentiment_and_ladder = _mock_sent  # type: ignore[method-assign]
        nat_eng = NationalEtfEngine(env["router"], env["lake"], None, env["cache"], db=env["db"])  # type: ignore[arg-type]
        nat_eng.get_overview = _mock_etf  # type: ignore[method-assign]

        auto_eng = AutomationAlertEngine(
            env["router"],  # type: ignore[arg-type]
            env["db"],
            env["short_term"],
            nat_eng,
            env["short_term"]._notifier,
            universe_engine=env["universe"],
        )

        # 第 1 次巡检 (t0=10:00)：记录跌破 VWAP 起始时间（尚不足 10m），同时触发硬止损、封单骤降与炸板系统性预警
        res1 = await auto_eng.run_intraday_alerts(force=True, now=t0)
        types1 = {x["type"] for x in res1["triggered"]}
        assert "holding_stop_or_atr" in types1
        assert "limit_up_seal_decay" in types1
        assert "market_systemic_risk" in types1
        assert "holding_below_vwap" not in types1

        # 第 2 次巡检 (t1=10:12，已过 12 分钟)：触发持续跌破 VWAP 预警，而其余 3 项因 30 分钟冷却不重复触发
        q_hold_1 = q_hold_0.model_copy(update={"updated_at": t1, "exchange_timestamp": t1, "amount": q_hold_0.amount + 1000})
        q_lu_2 = q_lu_1.model_copy(update={"updated_at": t1, "exchange_timestamp": t1})
        env["universe"].push_snapshot_frame([q_hold_1, q_lu_2], wall_dt=t1)
        res2 = await auto_eng.run_intraday_alerts(force=True, now=t1)
        types2 = {x["type"] for x in res2["triggered"]}
        assert "holding_below_vwap" in types2
        assert "holding_stop_or_atr" not in types2
        assert "limit_up_seal_decay" not in types2
        assert "market_systemic_risk" not in types2

        # 验证交易员连亏/回撤冷静熔断（Tilt Circuit Breaker）
        macro_eng = MacroTimingEngine(env["router"], env["lake"], env["cache"])  # type: ignore[arg-type]
        risk_eng = RiskRadarEngine(env["router"], env["lake"], env["db"], env["cache"])  # type: ignore[arg-type]
        strat_eng = IntradayStrategyEngine(
            env["router"],  # type: ignore[arg-type]
            env["lake"],
            env["db"],
            env["cache"],
            universe_engine=env["universe"],
            short_term_engine=env["short_term"],
            macro_engine=macro_eng,
            risk_engine=risk_eng,
        )
        _, _, pf_list = await strat_eng._load_held_and_watched_symbols()
        tilt = await strat_eng._compute_tilt_circuit_breaker(
            gate_status={"mode": "STRUCTURAL_DIVERGENCE", "broken_board_rate": 44.0},
            positions=pf_list,
            quote_map={"002261.SZ": q_hold_0},
        )
        assert tilt["triggered"] is True
        assert tilt["intraday_drawdown_pct"] <= -2.0
        assert tilt["consecutive_losses"] >= 3
        assert "44.0%" in tilt["message"]
    finally:
        await env["db"].close()
        env["lake"].close()


