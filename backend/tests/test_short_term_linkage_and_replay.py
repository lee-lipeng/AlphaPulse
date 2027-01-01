"""短线情绪周期与盘中联动分时升级全链路测试（Phase 1–4 核心算法、落湖、席位画像与 API 契约）。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from app.core.calendar import CN_TZ
from app.engines.sector_linkage import SectorLinkageEngine
from app.engines.sentiment_replay import SentimentReplayEngine, classify_lhb_branch
from app.engines.universe import StockMicroMetrics
from app.providers.base import OrderBookLevel, QuoteSnapshot
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import SecurityConcept


def _mk_quote(
    sym: str,
    name: str,
    price: float,
    prev_close: float,
    *,
    amount: float = 8e8,
    circ_mv: float = 80e8,
    high: float | None = None,
    low: float | None = None,
    turnover_rate: float = 8.0,
    bid1_lots: float = 0.0,
    ask5_lots: float = 0.0,
) -> QuoteSnapshot:
    pct = round((price - prev_close) / prev_close * 100.0, 2)
    bids = [OrderBookLevel(price=price, volume_lots=bid1_lots)] if bid1_lots > 0 else []
    asks = [OrderBookLevel(price=price * 1.005, volume_lots=ask5_lots)] if ask5_lots > 0 else []
    return QuoteSnapshot(
        symbol=sym,
        name=name,
        price=price,
        prev_close=prev_close,
        open=prev_close * 1.01,
        high=high if high is not None else max(price, prev_close * 1.01),
        low=low if low is not None else min(price, prev_close * 0.99),
        volume=amount / max(price, 0.01),
        amount=amount,
        pct_chg=pct,
        turnover_rate=turnover_rate,
        circ_mv=circ_mv,
        total_mv=circ_mv * 1.2,
        bids=bids,
        asks=asks,
    )


def _mk_micro(
    sym: str,
    vwap: float,
    dist_vwap_pct: float,
    *,
    ret_3m: float = 0.5,
    vol_burst_3m: float = 1.2,
    is_at_limit_up: bool = False,
    seal_amount: float = 0.0,
    seal_delta_1m_pct: float = 0.0,
    drawdown_from_high_pct: float = -0.3,
) -> StockMicroMetrics:
    return StockMicroMetrics(
        symbol=sym,
        vwap=vwap,
        dist_vwap_pct=dist_vwap_pct,
        above_vwap_ratio=0.85 if dist_vwap_pct >= 0 else 0.25,
        ret_1m=ret_3m / 2.0,
        ret_3m=ret_3m,
        ret_5m=ret_3m * 1.2,
        amt_3m=5e7,
        vol_burst_3m=vol_burst_3m,
        drawdown_from_high_pct=drawdown_from_high_pct,
        rebound_from_low_pct=1.0,
        is_at_limit_up=is_at_limit_up,
        seal_amount=seal_amount,
        seal_to_amount_pct=30.0 if seal_amount > 0 else 0.0,
        seal_to_circ_pct=2.0 if seal_amount > 0 else 0.0,
        seal_delta_1m_pct=seal_delta_1m_pct,
        first_seal_time="09:33:00" if is_at_limit_up else "",
        broken_count=0,
    )


class _DummyUniverse:
    def __init__(self, quotes: list[QuoteSnapshot], micro_map: dict[str, StockMicroMetrics]) -> None:
        self._quotes = quotes
        self._qmap = {q.symbol: q for q in quotes}
        self._micro = micro_map

    async def get_name_and_industry_maps(self):
        return ({q.symbol: q.name for q in self._quotes}, {q.symbol: "算力硬件" for q in self._quotes})

    async def get_market_snapshot(self, force_refresh: bool = False):
        return self._quotes, "mock"

    def get_latest_quotes_map(self):
        return self._qmap

    def get_microstructure_map(self):
        return self._micro

    async def get_market_breadth_distribution(self):
        return {"yellow_white_diff": 0.65}


class _DummyEastmoney:
    def __init__(self, sector_flows, stock_flows, hot_rows, seat_map) -> None:
        self._sec = sector_flows
        self._stk = stock_flows
        self._hot = hot_rows
        self._seats = seat_map

    async def fetch_concept_capital_flows_fast(self, limit: int = 80):
        return self._sec

    async def fetch_capital_flows_fast(self, ind_map):
        return self._sec, self._stk

    async def fetch_hot_rank_fast(self, limit: int = 100):
        return self._hot

    async def fetch_lhb_seat_details_fast(self, symbol: str, trade_date_str: str):
        return self._seats.get(symbol, {"buy": [], "sell": []})

    async def fetch_active_branch_stats_fast(self, period: str = "近一月", limit: int = 120):
        return [
            {
                "branch_name": "新兴游资测试营业部",
                "branch_code": "80999999",
                "period": period,
                "buy_count": 9,
                "sell_count": 4,
                "buy_amount_wan": 36000.0,
                "sell_amount_wan": 12000.0,
                "avg_buy_wan": 4000.0,
                "win_rate_1d": 68.0,
                "win_rate_3d": 63.5,
                "avg_ret_1d": 2.9,
                "avg_ret_3d": 5.4,
            }
        ]


class _DummyRouter:
    def __init__(self, em: _DummyEastmoney, bars_by_sym: dict[str, list[dict]] | None = None) -> None:
        self._em = em
        self._bars = bars_by_sym or {}

    def get_provider(self, name: str):
        return self._em if name == "eastmoney" else None

    async def fetch_lhb_details(self, symbol, trade_date):
        return await self._em.fetch_lhb_seat_details_fast(symbol, trade_date.isoformat()), "eastmoney"

    async def fetch_spot_quotes(self, symbols):
        return [], "mock"

    async def fetch_period_bars(self, symbol: str, period: str, count: int = 260, is_index: bool = False):
        return self._bars.get(symbol, [])[-count:], "mock_tdx"


class _DummyShortTerm:
    def __init__(self, pools: dict, lhb: list[dict], lhb_date: str = "2026-12-23") -> None:
        self._pools = pools
        self._lhb = lhb
        self._lhb_date = lhb_date

    async def get_sentiment_and_ladder(self, exclude_st: bool = True):
        return {
            "sentiment": {
                "score": 68.5,
                "stage": "主升发酵",
                "prev_zt_premium": 3.4,
                "prev_multi_board_premium": 4.1,
                "limit_up_count": len(self._pools.get("limit_up") or []),
                "broken_count": len(self._pools.get("broken") or []),
                "limit_down_count": len(self._pools.get("limit_down") or []),
            },
            "pools": self._pools,
            "dragon_tiger": self._lhb,
            "lhb_trade_date": self._lhb_date,
        }


def test_duckdb_new_short_term_tables_roundtrip(tmp_path: Path) -> None:
    """验证 5 张新增 DuckDB 表（板块分时、情绪分时、核心 1m 归档、人气榜、股性基因）落盘与查询。"""
    lake = MarketDataLake(tmp_path / "test.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        n1 = lake.upsert_intraday_sector_timeline(
            [
                {
                    "trade_date": "2026-12-23",
                    "tick_time": "09:35",
                    "sector_name": "华为算力",
                    "sector_type": "concept",
                    "avg_pct": 2.4,
                    "ret_3m": 0.9,
                    "main_net_inflow": 6.5e8,
                    "amount_share_pct": 8.2,
                    "limit_up_count": 4,
                    "broken_count": 0,
                    "up_ratio": 85.0,
                    "leader_symbol": "000158.SZ",
                    "leader_name": "常山北明",
                    "leader_pct": 10.0,
                }
            ]
        )
        assert n1 == 1
        got_sec = lake.get_intraday_sector_timeline("2026-12-23", ["华为算力"])
        assert len(got_sec) == 1 and got_sec[0]["limit_up_count"] == 4

        n2 = lake.upsert_intraday_sentiment_timeline(
            [
                {
                    "trade_date": "2026-12-23",
                    "tick_time": "09:35",
                    "score": 66.2,
                    "stage": "主升发酵",
                    "limit_up_count": 42,
                    "broken_count": 8,
                    "limit_down_count": 2,
                    "broken_rate": 16.0,
                    "up_ratio": 72.5,
                    "median_pct": 1.12,
                    "prev_zt_premium": 3.2,
                    "big_drawdown_count": 3,
                    "yellow_white_diff": 0.8,
                    "total_amount_yi": 4200.0,
                }
            ]
        )
        assert n2 == 1
        assert len(lake.get_intraday_sentiment_timeline("2026-12-23")) == 1

        n3 = lake.upsert_intraday_focus_bars(
            [
                {
                    "trade_date": "2026-12-23",
                    "symbol": "000158.SZ",
                    "hhmm": "09:31",
                    "open": 20.1,
                    "high": 20.6,
                    "low": 20.0,
                    "close": 20.5,
                    "volume": 500000,
                    "amount": 10200000,
                    "vwap": 20.3,
                    "pct_chg": 2.5,
                }
            ]
        )
        assert n3 == 1
        bars = lake.get_intraday_focus_bars("2026-12-23", ["000158.SZ"])
        assert len(bars["000158.SZ"]) == 1
        assert "2026-12-23" in lake.list_focus_bar_dates()

        n4 = lake.upsert_hot_rank_daily(
            [
                {
                    "trade_date": "2026-12-23",
                    "symbol": "000158.SZ",
                    "name": "常山北明",
                    "rank": 2,
                    "prev_rank": 15,
                    "rank_change": 13,
                    "price": 22.0,
                    "pct_chg": 10.0,
                    "source": "eastmoney_hot",
                }
            ]
        )
        assert n4 == 1
        hot = lake.get_hot_rank_daily("2026-12-23")
        assert hot[0]["rank_change"] == 13

        n5 = lake.upsert_stock_gene_snapshot(
            [
                {
                    "symbol": "000158.SZ",
                    "as_of": "2026-12-23",
                    "lu_count_60d": 6,
                    "lu_count_180d": 11,
                    "max_streak_180d": 5,
                    "rebound_win_rate": 66.7,
                    "avg_t1_premium": 4.2,
                    "gene_score": 88.5,
                    "gene_tag": "老妖股强基因(5板/60日6停)",
                }
            ]
        )
        assert n5 == 1
        gmap = lake.get_stock_gene_map(["000158.SZ"])
        assert gmap["000158.SZ"]["max_streak_180d"] == 5

        dash = lake.get_health_dashboard()
        tbl_names = {t["table"] for t in dash["tables"]}
        assert {
            "intraday_sector_timeline",
            "intraday_sentiment_timeline",
            "intraday_focus_bars_1m",
            "hot_rank_daily",
            "stock_gene_snapshot",
        }.issubset(tbl_names)
    finally:
        lake.close()


@pytest.mark.asyncio
async def test_sector_linkage_roles_and_bull_trap_detection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """验证同主线五类角色严格去重拆分、带动性评分，以及独狼脉冲+主力顶背离+中军跳水诱多拦截。"""
    from app.core.http import Push2CooldownGuard

    monkeypatch.setattr("app.engines.sector_linkage.push2_cooldown_guard", Push2CooldownGuard())

    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'biz.db').as_posix()}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "pq")
    lake.initialize()
    cache = MemoryTTLCache()

    try:
        async with db.session() as sess:
            for sym in ("000158.SZ", "000977.SZ", "300418.SZ", "002261.SZ", "002151.SZ", "603019.SH"):
                sess.add(SecurityConcept(symbol=sym, concept_code="BK_AI", concept_name="华为算力"))

        # 构造诱多场景：002261.SZ 独狼脉冲拉高 +5.8% 但主力净流出 -8000万、中军 000977.SZ 跌破 VWAP 跳水、前排 000158.SZ 炸板衰减
        quotes = [
            _mk_quote("000158.SZ", "常山北明", 21.1, 20.0, high=22.0, amount=22e8, circ_mv=140e8),  # 曾涨停炸板
            _mk_quote("000977.SZ", "浪潮信息", 38.6, 40.0, amount=45e8, circ_mv=580e8),  # 中军跌 -3.5%
            _mk_quote("300418.SZ", "昆仑万维", 42.4, 40.0, amount=26e8, circ_mv=420e8),  # 20cm
            _mk_quote("002261.SZ", "拓维信息", 21.16, 20.0, amount=15e8, circ_mv=110e8, bid1_lots=100, ask5_lots=450),  # 聚焦诱多股
            _mk_quote("002151.SZ", "北斗星通", 28.6, 28.0, amount=4e8, circ_mv=90e8),  # 低位小涨
            _mk_quote("603019.SH", "中科曙光", 56.5, 58.0, amount=30e8, circ_mv=800e8),  # 拖累走弱
        ]
        micro_map = {
            "000158.SZ": _mk_micro("000158.SZ", 21.4, -1.4, ret_3m=-2.1, seal_delta_1m_pct=-55.0, drawdown_from_high_pct=-4.1),
            "000977.SZ": _mk_micro("000977.SZ", 39.4, -2.0, ret_3m=-1.8),
            "300418.SZ": _mk_micro("300418.SZ", 41.2, 2.9, ret_3m=0.8),
            "002261.SZ": _mk_micro("002261.SZ", 20.2, 4.75, ret_3m=3.6, vol_burst_3m=3.1),
            "002151.SZ": _mk_micro("002151.SZ", 28.4, 0.7, ret_3m=0.4),
            "603019.SH": _mk_micro("603019.SH", 57.4, -1.5, ret_3m=-1.2),
        }
        sec_flows = [
            {
                "theme": "华为算力",
                "sector_type": "concept",
                "avg_pct_chg": -0.6,
                "main_net_inflow": -5.2e8,
                "main_net_ratio": -5.8,
                "total_amount": 90e8,
                "leader_name": "拓维信息",
                "leader_pct": 5.8,
            }
        ]
        stk_flows = [
            {
                "symbol": "002261.SZ",
                "name": "拓维信息",
                "theme": "华为算力",
                "pct_chg": 5.8,
                "main_net_inflow": -8.2e7,
                "main_net_ratio": -6.2,
                "super_large_net": -6.5e7,
            }
        ]
        em = _DummyEastmoney(sec_flows, stk_flows, [], {})
        st = _DummyShortTerm(
            pools={
                "limit_up": [],
                "broken": [{"symbol": "000158.SZ", "name": "常山北明", "theme": "华为算力", "pct_chg": 5.5, "broken_count": 2, "amount": 22e8}],
                "limit_down": [],
                "prev_limit_up": [],
            },
            lhb=[],
        )
        engine = SectorLinkageEngine(
            router=_DummyRouter(em),
            lake=lake,
            db=db,
            cache=cache,
            universe_engine=_DummyUniverse(quotes, micro_map),
            short_term_engine=st,
        )

        cockpit = await engine.get_sector_compare_cockpit(
            concept="华为算力",
            symbol="002261.SZ",
            include_bars=False,
            now=datetime(2026, 12, 23, 10, 30, tzinfo=CN_TZ),
        )
        # 验证五类角色槽位严格无重复标的
        role_syms = [
            item["symbol"]
            for grp in cockpit["roles"].values()
            for item in grp
        ]
        assert len(role_syms) == len(set(role_syms))
        # 验证诱多/出货诊断成功识别出多项红灯并升级为 danger
        diag = cockpit["trap_diagnosis"]
        flag_codes = {f["code"] for f in diag["flags"]}
        assert diag["risk_level"] == "danger"
        assert "price_flow_divergence" in flag_codes
        assert "capacity_core_betrayal" in flag_codes
        assert "vwap_overstretch" in flag_codes

        # 验证空板块 Zero-Fake 守卫（绝不伪造 15.0 分）
        empty_cockpit = await engine.get_sector_compare_cockpit(
            concept="不存在的伪板块XYZ",
            include_bars=False,
            now=datetime(2026, 12, 23, 10, 30, tzinfo=CN_TZ),
        )
        assert empty_cockpit["drive_assessment"]["score"] is None
        assert empty_cockpit["drive_assessment"]["grade"] == "暂无成分股映射"

        # 验证统一搜索框输入个股简称（同时传入 concept=symbol）自动回退到该股所属真实板块
        quick_cockpit = await engine.get_sector_compare_cockpit(
            concept="拓维信息",
            symbol="拓维信息",
            include_bars=False,
            now=datetime(2026, 12, 23, 10, 30, tzinfo=CN_TZ),
        )
        assert quick_cockpit["concept"] in ("华为算力", "算力硬件")
        assert quick_cockpit["focus_symbol"] == "002261.SZ"

        # 验证 dict 格式 1m 分时能正确提取出非空叠加曲线，且新浪大类行业别名可映射到真实细分成分股
        async with db.session() as sess:
            sess.add(SecurityConcept(symbol="000158.SZ", concept_code="BK_BANK", concept_name="银行"))
        await cache.clear()
        bars_router = _DummyRouter(
            em,
            bars_by_sym={
                "000158.SZ": [
                    {"time": "2026-12-23 09:31", "open": 20.1, "high": 20.5, "low": 20.0, "close": 20.4, "volume": 10000, "amount": 204000},
                    {"time": "2026-12-23 09:32", "open": 20.4, "high": 20.9, "low": 20.3, "close": 20.8, "volume": 12000, "amount": 249600},
                ]
            },
        )
        engine2 = SectorLinkageEngine(
            router=bars_router,
            lake=lake,
            db=db,
            cache=cache,
            universe_engine=_DummyUniverse(quotes, micro_map),
            short_term_engine=st,
        )
        fin_cockpit = await engine2.get_sector_compare_cockpit(
            concept="金融行业",
            include_bars=True,
            now=datetime(2026, 12, 23, 10, 30, tzinfo=CN_TZ),
        )
        assert len(fin_cockpit["overlay_series"]) >= 1
        assert len(fin_cockpit["overlay_series"][0]["points"]) == 2

        # 验证批量 1m 分时曲线接口（含指数参照与重复代码去重）
        batch_1m = await engine2.get_batch_intraday_1m(
            ["000158.SZ", "000158", "002261.SZ"],
            include_index=True,
            now=datetime(2026, 12, 23, 10, 30, tzinfo=CN_TZ),
        )
        assert "000158.SZ" in batch_1m["series"]
        assert len(batch_1m["series"]["000158.SZ"]["points"]) == 2
        assert batch_1m["series"]["000158.SZ"]["points"][0]["vwap_pct"] is not None

        # 验证负反馈监控墙正确融合官方短线四池跌停/炸板计数
        radar = await engine2.get_intraday_radar(now=datetime(2026, 12, 23, 10, 30, tzinfo=CN_TZ))
        assert radar["negative_feedback_wall"]["broken_count"] >= 1
    finally:
        lake.close()
        await db.close()


@pytest.mark.asyncio
async def test_lhb_seat_profiling_genes_suppress_and_post_replay(tmp_path: Path) -> None:
    """验证动态三层龙虎榜席位分类与可编辑标签库、DuckDB 股性基因、压异动雷达及盘后复盘全链路。"""
    # 1. 三层动态席位分类器校验（不依赖静态写死营业部）
    assert classify_lhb_branch("机构专用")[:1] == ("institution",)
    assert classify_lhb_branch("东方财富证券股份有限公司拉萨团结路第二证券营业部")[:1] == ("lhasa_retail",)
    # 未知新席位通过当日买卖双边大幅做 T 自动识别为量化/做T
    cat_t0, _, src_t0 = classify_lhb_branch(
        "某全新设立证券营业部", buy_amount=2.6e7, sell_amount=1.9e7
    )
    assert cat_t0 == "quant_hf" and src_t0 == "dynamic_behavior"
    # 未知新席位通过近一月高频上榜统计自动识别为高频量化通道
    cat_q, _, src_q = classify_lhb_branch(
        "某新晋量化通道营业部",
        branch_stat={"buy_count": 32, "avg_buy_wan": 1600.0, "win_rate_3d": 47.0},
    )
    assert cat_q == "quant_hf" and src_q == "dynamic_behavior"
    # 未知新晋大游资通过近一月真实胜率+均买额自动识别为实力高胜率游资
    cat_hot, lbl_hot, src_hot = classify_lhb_branch(
        "某新晋实力游资营业部",
        branch_stat={"buy_count": 8, "avg_buy_wan": 3800.0, "win_rate_3d": 62.0, "avg_ret_3d": 4.8},
    )
    assert cat_hot == "locked_hot_money" and src_hot == "dynamic_behavior" and "62%" in lbl_hot
    # 用户自定义标签拥有最高优先级
    cat_u, lbl_u, src_u = classify_lhb_branch(
        "招商证券杭州某新马甲营业部",
        custom_labels=[{"branch_keyword": "杭州某新马甲", "seat_category": "locked_hot_money", "seat_label": "新晋一线大游资", "source": "user"}],
    )
    assert cat_u == "locked_hot_money" and src_u == "user_label" and "新晋一线大游资" in lbl_u

    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'biz2.db').as_posix()}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "lake2.duckdb", tmp_path / "pq2")
    lake.initialize()
    cache = MemoryTTLCache()

    try:
        async with db.session() as sess:
            for sym in ("000158.SZ", "002261.SZ", "300418.SZ"):
                sess.add(SecurityConcept(symbol=sym, concept_code="BK_AI", concept_name="华为算力"))

        # 写入 20 天历史日 K（含连续涨停基因与临近 3 日异动压盘控盘样本）
        base_days = [f"2026-11-{d:02d}" for d in range(1, 21)]
        daily_rows = []
        idx_rows = []
        px_a = 10.0
        for idx_i, td in enumerate(base_days):
            idx_rows.append(
                {
                    "symbol": "000001.SH",
                    "trade_date": td,
                    "open": 3300.0,
                    "high": 3310.0,
                    "low": 3295.0,
                    "close": 3300.0,
                    "volume": 1e9,
                    "amount": 3e11,
                    "pct_chg": 0.0,
                }
            )
            # 000158.SZ：中间走过 4 连板老妖基因
            pct_a = 10.0 if idx_i in (6, 7, 8, 9, 18, 19) else (1.5 if idx_i == 10 else 0.5)
            px_a = round(px_a * (1.0 + pct_a / 100.0), 3)
            daily_rows.append(
                {
                    "symbol": "000158.SZ",
                    "trade_date": td,
                    "open": px_a * 0.98,
                    "high": px_a,
                    "low": px_a * 0.97,
                    "close": px_a,
                    "volume": 1e7,
                    "amount": 2e8,
                    "pct_chg": pct_a,
                    "turnover_rate": 12.0,
                }
            )
            # 002261.SZ：近 3 天累计 +17.5%（主板 3 日 20% 红线余量 2.5%，主动不涨停压异动）
            pct_b = 10.0 if idx_i == 17 else (4.5 if idx_i == 18 else (2.2 if idx_i == 19 else 0.2))
            daily_rows.append(
                {
                    "symbol": "002261.SZ",
                    "trade_date": td,
                    "open": 10.0,
                    "high": 10.0,
                    "low": 10.0,
                    "close": round(10.0 * (1.175 if idx_i == 19 else (1.15 if idx_i == 18 else (1.10 if idx_i == 17 else 1.0))), 3),
                    "volume": 1e7,
                    "amount": 3e8,
                    "pct_chg": pct_b,
                    "turnover_rate": 11.5,
                }
            )
        lake.upsert_daily_bars(daily_rows)
        lake.upsert_daily_bars(idx_rows, is_index=True)

        # 写入板块全天分时轨迹（早盘走强→盘中分歧→午后回流）
        lake.upsert_intraday_sector_timeline(
            [
                {"trade_date": "2026-12-23", "tick_time": "09:40", "sector_name": "华为算力", "avg_pct": 2.6, "main_net_inflow": 4e8, "limit_up_count": 2},
                {"trade_date": "2026-12-23", "tick_time": "11:00", "sector_name": "华为算力", "avg_pct": 1.7, "main_net_inflow": 3e8, "limit_up_count": 2},
                {"trade_date": "2026-12-23", "tick_time": "14:00", "sector_name": "华为算力", "avg_pct": 3.5, "main_net_inflow": 8e8, "limit_up_count": 4},
                {"trade_date": "2026-12-23", "tick_time": "14:55", "sector_name": "华为算力", "avg_pct": 3.8, "main_net_inflow": 9e8, "limit_up_count": 4},
            ]
        )

        quotes = [
            _mk_quote("000158.SZ", "常山北明", 22.0, 20.0, amount=18e8, circ_mv=140e8),
            _mk_quote("002261.SZ", "拓维信息", 11.75, 11.5, amount=14e8, circ_mv=180e8, turnover_rate=11.5),
            _mk_quote("300418.SZ", "昆仑万维", 48.0, 40.0, low=37.5, amount=28e8, circ_mv=420e8),  # 深水反核大长腿
        ]
        micro_map = {
            "000158.SZ": _mk_micro("000158.SZ", 21.6, 1.8, is_at_limit_up=True, seal_amount=2.6e8),
            "002261.SZ": _mk_micro("002261.SZ", 11.65, 0.85, ret_3m=0.6),
            "300418.SZ": _mk_micro("300418.SZ", 44.0, 9.0, is_at_limit_up=True, seal_amount=1.8e8),
        }
        seat_map = {
            "000158.SZ": {
                "buy": [
                    {"rank": 1, "branch_name": "国泰君安证券股份有限公司宁波桑田路证券营业部", "buy_amount": 6.5e7, "sell_amount": 0.0, "net_amount": 6.5e7},
                    {"rank": 2, "branch_name": "机构专用", "buy_amount": 4.2e7, "sell_amount": 0.5e7, "net_amount": 3.7e7},
                ],
                "sell": [
                    {"rank": 1, "branch_name": "东方财富证券股份有限公司拉萨团结路第二证券营业部", "buy_amount": 0.2e7, "sell_amount": 2.0e7, "net_amount": -1.8e7},
                ],
            }
        }
        sec_flows = [
            {
                "theme": "华为算力",
                "sector_type": "concept",
                "avg_pct_chg": 3.8,
                "main_net_inflow": 9.0e8,
                "main_net_ratio": 8.5,
                "total_amount": 110e8,
                "leader_name": "常山北明",
                "leader_pct": 10.0,
            }
        ]
        stk_flows = [
            {"symbol": "000158.SZ", "name": "常山北明", "theme": "华为算力", "pct_chg": 10.0, "main_net_inflow": 3.2e8, "main_net_ratio": 16.0, "super_large_net": 2.5e8},
        ]
        hot_rows = [
            {"symbol": "000158.SZ", "name": "常山北明", "rank": 3, "rank_change": 28, "price": 22.0, "pct_chg": 10.0, "source": "eastmoney_hot"}
        ]
        em = _DummyEastmoney(sec_flows, stk_flows, hot_rows, seat_map)
        router = _DummyRouter(em)
        uni = _DummyUniverse(quotes, micro_map)
        st = _DummyShortTerm(
            pools={
                "limit_up": [
                    {"symbol": "000158.SZ", "name": "常山北明", "theme": "华为算力", "continuous_boards": 3, "first_seal_time": "09:34:00", "seal_amount": 2.6e8, "price": 22.0, "pct_chg": 10.0, "turnover_rate": 14.0, "amount": 18e8, "broken_count": 0},
                    {"symbol": "300418.SZ", "name": "昆仑万维", "theme": "华为算力", "continuous_boards": 1, "first_seal_time": "09:50:00", "seal_amount": 1.8e8, "price": 48.0, "pct_chg": 20.0, "turnover_rate": 18.0, "amount": 28e8, "broken_count": 0},
                ],
                "broken": [
                    {"symbol": "002999.SZ", "name": "旧老龙", "theme": "华为算力", "continuous_boards": 4, "pct_chg": 1.2, "amount": 9e8, "broken_count": 3},
                ],
                "limit_down": [],
                "prev_limit_up": [],
            },
            lhb=[{"symbol": "000158.SZ", "name": "常山北明", "net_amount": 8.4e7}],
        )
        linkage = SectorLinkageEngine(router, lake, db, cache, universe_engine=uni, short_term_engine=st)
        replay_engine = SentimentReplayEngine(
            router, lake, db, cache, universe_engine=uni, sector_linkage_engine=linkage, short_term_engine=st
        )

        # 1.5 验证动态营业部胜率库同步 + 用户在线增删改席位标签全链路
        sync_res = await replay_engine.sync_active_branch_stats("近一月")
        assert sync_res["synced"] >= 1
        stats_list = await replay_engine.list_branch_stats(limit=20)
        assert any(s["branch_name"] == "新兴游资测试营业部" for s in stats_list)

        created_lbl = await replay_engine.upsert_branch_label(
            branch_keyword="测试新马甲路",
            seat_category="locked_hot_money",
            seat_label="新晋游资测试席",
            note="单元测试写入",
        )
        assert created_lbl["source"] == "user"
        all_labels = await replay_engine.list_branch_labels()
        assert any(x["branch_keyword"] == "测试新马甲路" for x in all_labels)
        assert await replay_engine.delete_branch_label(created_lbl["id"]) is True

        # 2. 历史股性基因计算
        gene_res = await replay_engine.compute_and_persist_stock_genes()
        assert gene_res["written"] >= 1
        gmap = lake.get_stock_gene_map(["000158.SZ"])
        assert gmap["000158.SZ"]["max_streak_180d"] >= 4

        # 3. 压异动雷达识别 002261.SZ 主动压 3 日异动
        abn = await replay_engine.compute_abnormal_and_suppress_radar(
            [{"symbol": "002261.SZ", "name": "拓维信息", "theme": "华为算力", "price": 11.75, "pct_chg": 2.17, "turnover_rate": 11.5}],
            {"002261.SZ": ["华为算力"]},
        )
        assert any(r["symbol"] == "002261.SZ" and r["is_suppressing"] and r["bench_aligned"] for r in abn)

        # 4. 完整盘后复盘（卡位 + 共振 + 反核大长腿 + 席位画像 + 六维核心观察池 + 次日三情景剧本）
        replay = await replay_engine.get_post_market_replay(
            trade_date="2026-12-23",
            now=datetime(2026, 12, 23, 18, 40, tzinfo=CN_TZ),
        )
        assert any(t["challenger_symbol"] == "000158.SZ" for t in replay["takeover_events"])
        assert any(r["symbol"] == "000158.SZ" for r in replay["resonance_events"])
        assert any(p["symbol"] == "300418.SZ" for p in replay["panic_reversals"])
        assert any(p["symbol"] == "000158.SZ" and p["profile_tag"] == "实力游资+机构共振" for p in replay["lhb_seat_profiles"])

        pool = replay["high_recognition_watch_pool"]
        assert len(pool) >= 1
        top_watch = next(w for w in pool if w["symbol"] == "000158.SZ")
        assert top_watch["recognition_score"] >= 70.0
        assert set(top_watch["scenarios"].keys()) >= {"position_hint", "strong", "divergence", "weak"}
    finally:
        lake.close()
        await db.close()


def test_copilot_tools_and_openapi_registered() -> None:
    """验证 3 项新增短线联动/盘后复盘工具已注册至统一工具网关且 11 条 API 路由完整挂载。"""
    from app.main import create_app
    from app.tools.builtin import register_builtin_tools
    from app.tools.registry import AlphaPulseToolRegistry

    app = create_app()
    paths = set(app.openapi()["paths"].keys())
    assert {
        "/api/v1/intraday/linkage-compare",
        "/api/v1/intraday/sector-radar",
        "/api/v1/intraday/capture-frame",
        "/api/v1/intraday/batch-1m",
        "/api/v1/short-term/post-replay",
        "/api/v1/short-term/post-replay/archive-1m",
        "/api/v1/short-term/hot-rank",
        "/api/v1/short-term/lhb-seats",
        "/api/v1/short-term/lhb-branches/stats",
        "/api/v1/short-term/lhb-branches/sync",
        "/api/v1/short-term/lhb-branches/labels",
        "/api/v1/short-term/lhb-branches/labels/{label_id}",
    }.issubset(paths)

    registry = AlphaPulseToolRegistry(None)  # type: ignore[arg-type]
    register_builtin_tools(registry)
    tool_names = {t.name for t in registry.list_definitions()}
    assert {"intraday_sector_linkage_compare", "intraday_sector_intraday_radar"} <= tool_names
    assert "get_post_market_sentiment_replay" not in tool_names  # 旧路径隐式同步
