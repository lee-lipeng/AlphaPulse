"""短线盘中、真实主力资金流、真实涨跌停四池、监管异动红线与每日复盘核心引擎（v2.1 Zero-Fake 版）。

严格执行 ROADMAP_V2.md 零伪造红线（OPT-03, OPT-05, OPT-06, OPT-11, OPT-21）：
1. OPT-03 真实资金流与背离识别：
   - 彻底移除涨跌幅线性合成主力资金公式；接入同花顺/东财真实行业与个股主力净流，自动标注「涨价出货警示」「逆势吸筹观察」背离信号，并落盘 DuckDB；接口冷却时明确返回 `data_status="unavailable"`。
2. OPT-05 真实涨跌停四池、真晋级率、真龙虎榜与真历史情绪：
   - 优先扶摇官方 + 东财四池，降级时基于 5300+ 全市场实时快照与精确涨跌停价 + 五档买一封单额真实核算；
   - 固化每日涨停记录至 SQLite `limit_up_daily_records`，零前视偏差计算真实昨日涨停溢价与分层 $k \to k+1$ 晋级率；
   - 彻底删除龙虎榜假席位模板与指数倒推历史情绪逻辑，未出榜时段自动回显最近已披露交易日真实榜单并标注日期。
3. OPT-06 动态双基准量能预测与真实两融/陆股通/离岸人民币：
   - 读取三市指数真实昨日成交与近 5 日均量双基准，接入沪深交易所真实两融余额、陆股通成交占比与实时离岸汇率。
4. OPT-11 交易所「严重异常波动（10日+100% / 30日+200%）」区间偏离红线自动测算与亏钱效应指标补全。
5. OPT-21 每日复盘历史快照固化回放与交易日志错题本归因统计。
"""

from __future__ import annotations

import asyncio
import json
import math
import threading
from bisect import bisect_right
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

import httpx
from loguru import logger
from sqlalchemy import delete, select

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.core.http import shared_http_pool
from app.core.symbol import (
    CORE_INDICES,
    MarketBoard,
    calc_limit_prices,
    get_limit_pct,
    get_regulatory_benchmark,
    normalize_symbol,
    normalize_theme_name,
)
from app.engines.market_sync import MarketSyncService
from app.engines.sentiment_reconciler import is_corrupt_sentiment_row
from app.engines.trade_advisor import classify_theme_lifecycle
from app.engines.universe import MarketUniverseEngine, compute_adaptive_vwap
from app.mcp.fuyao_client import FuyaoMcpClient
from app.notifiers.base import MetricItem, NotificationPayload, NotifyPriority
from app.notifiers.dispatcher import NotifierDispatcher
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import (
    CorporateAnnouncement,
    DailyReviewSnapshot,
    LimitUpDailyRecord,
    PortfolioPosition,
    TradeJournalEntry,
    WatchlistItem,
)

if TYPE_CHECKING:
    from app.engines.macro_timing import MacroTimingEngine
    from app.engines.risk_radar import RiskRadarEngine

class ReviewUnavailableError(LookupError):
    """所选日期没有可核验的复盘快照。"""


# 著名游资营业部开源映射字典（用于对真实龙虎榜营业部做客观标签归类）
HOT_MONEY_SEAT_DICT: dict[str, str] = {
    "拉萨团结路": "东财散户大本营",
    "拉萨东环路": "东财散户大本营",
    "拉萨金融城": "东财散户大本营",
    "上海江苏路": "章盟主常用席位",
    "杭州延安路": "章盟主常用席位",
    "西安朱雀大街": "方新侠常用席位",
    "宁波桑田路": "桑田路游资",
    "上海溧阳路": "溧阳路游资",
    "南京太平南路": "作手新一常用席位",
    "杭州上塘路": "上塘路游资",
    "深圳益田路": "深圳游资",
    "上海分公司": "量化/高频集中席位",
    "华鑫证券上海": "量化高频席位",
    "中金公司上海": "量化/外资关联席位",
}

BROAD_ETFS: list[tuple[str, str]] = [
    ("510300.SH", "沪深300ETF"),
    ("510310.SH", "沪深300ETF易方达"),
    ("510050.SH", "上证50ETF"),
    ("510500.SH", "中证500ETF"),
    ("512100.SH", "中证1000ETF"),
    ("159915.SZ", "创业板ETF"),
    ("588000.SH", "科创50ETF"),
    ("512050.SH", "中证A500ETF"),
]

# 核心行业龙头代表池（仅作为全市场冷启动种子与核心龙头池快捷筛选，不再用于全局统计替代）
ACTIVE_UNIVERSE: list[tuple[str, str, str]] = [
    ("688981.SH", "中芯国际", "半导体/芯片"),
    ("688256.SH", "寒武纪", "AI算力/芯片"),
    ("603019.SH", "中科曙光", "AI算力/服务器"),
    ("002230.SZ", "科大讯飞", "AI大模型"),
    ("601138.SH", "工业富联", "AI硬件/服务器"),
    ("300308.SZ", "中际旭创", "CPO/光模块"),
    ("300502.SZ", "新易盛", "CPO/光模块"),
    ("002475.SZ", "立讯精密", "消费电子"),
    ("300750.SZ", "宁德时代", "固态电池/锂电"),
    ("002594.SZ", "比亚迪", "智能驾驶/整车"),
    ("601127.SH", "赛力斯", "华为汽车"),
    ("002050.SZ", "三花智控", "人形机器人"),
    ("603728.SH", "鸣志电器", "人形机器人"),
    ("000099.SZ", "中信海直", "低空经济"),
    ("002085.SZ", "万丰奥威", "低空经济"),
    ("300059.SZ", "东方财富", "互联网金融"),
    ("600030.SH", "中信证券", "证券/多元金融"),
    ("601919.SH", "中远海控", "航运/高股息"),
    ("600900.SH", "长江电力", "电力/高股息"),
    ("600519.SH", "贵州茅台", "白酒/消费"),
    ("000858.SZ", "五粮液", "白酒/消费"),
    ("601318.SH", "中国平安", "保险/大金融"),
    ("600036.SH", "招商银行", "银行/大金融"),
    ("000001.SZ", "平安银行", "银行/大金融"),
    ("600276.SH", "恒瑞医药", "创新药"),
    ("300760.SZ", "迈瑞医疗", "医疗器械"),
    ("601899.SH", "紫金矿业", "有色金属/黄金"),
    ("600150.SH", "中国船舶", "军工装备"),
    ("000977.SZ", "浪潮信息", "AI算力/服务器"),
    ("300418.SZ", "昆仑万维", "AI应用"),
    ("600584.SH", "长电科技", "半导体/芯片"),
    ("002371.SZ", "北方华创", "半导体/芯片"),
]
UNIVERSE_THEME_MAP: dict[str, str] = {sym: theme for sym, _, theme in ACTIVE_UNIVERSE}
UNIVERSE_NAME_MAP: dict[str, str] = {sym: name for sym, name, _ in ACTIVE_UNIVERSE}
_THS_MINI_RACER_LOCK = threading.Lock()


class ShortTermEngine:
    """短线竞价、盘中异动、真实主力资金、连板天梯、监管红线、情绪周期与每日复盘引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        db: DatabaseManager,
        cache: MemoryTTLCache,
        notifier: NotifierDispatcher,
        fuyao_mcp: FuyaoMcpClient | None = None,
        universe_engine: MarketUniverseEngine | None = None,
        market_sync: MarketSyncService | None = None,
        macro_engine: MacroTimingEngine | None = None,
        risk_engine: RiskRadarEngine | None = None,
    ) -> None:
        self._router = router
        self._lake = lake
        self._db = db
        self._cache = cache
        self._notifier = notifier
        self._fuyao_mcp = fuyao_mcp
        self._universe = universe_engine
        self._market_sync = market_sync
        self._macro = macro_engine
        self._risk = risk_engine
        self._fusion: Any | None = None
        self._trial_auction_cache: dict[tuple[str, str], QuoteSnapshot] = {}
        # FIX-02：盘中异动首次触发时间戳与 10 分钟冷却去重字典 (trade_date, symbol, event_type) -> (HH:MM:SS, epoch_ts)
        self._anomaly_events: dict[tuple[str, str, str], tuple[str, float]] = {}
        # 并发单飞锁：避免并发请求重复穿透慢速外网资金流与两融接口
        self._cap_flow_lock = asyncio.Lock()
        self._nb_macro_lock = asyncio.Lock()
        self._review_write_lock = asyncio.Lock()

    async def _get_name_industry_maps(self) -> tuple[dict[str, str], dict[str, str]]:
        if self._universe is not None:
            return await self._universe.get_name_and_industry_maps()
        return {}, {}

    async def _fetch_active_pool_quotes(self) -> tuple[list[QuoteSnapshot], list[QuoteSnapshot], list[QuoteSnapshot], str]:
        """获取核心指数 + 全市场活跃股票截面 + 宽基 ETF 实时行情。"""
        idx_syms = list(CORE_INDICES.keys())
        etf_syms = [s for s, _ in BROAD_ETFS]
        core_quotes, source = await self._router.fetch_spot_quotes(idx_syms + etf_syms)
        idx_set = set(idx_syms)
        idx_quotes = [q for q in core_quotes if q.symbol in idx_set]
        etf_quotes = [q for q in core_quotes if q.symbol not in idx_set]

        stock_quotes: list[QuoteSnapshot] = []
        if self._universe is not None:
            full_quotes, u_src = await self._universe.get_market_snapshot()
            if full_quotes:
                stock_quotes = full_quotes
                source = u_src

        if trading_calendar.get_session() == MarketSession.AUCTION_CANCEL:
            today_iso = trading_calendar.today_cn().isoformat()
            if self._trial_auction_cache and next(iter(self._trial_auction_cache))[0] != today_iso:
                self._trial_auction_cache.clear()
            for q in stock_quotes:
                self._trial_auction_cache[(today_iso, q.symbol)] = q

        return idx_quotes, stock_quotes, etf_quotes, source

    # =========================================================================
    # FR-01 & FIX-01: 全市场集合竞价三时点定格与零伪造两阶段分析雷达
    # =========================================================================
    async def capture_auction_phase(
        self, phase: str, quotes: list[QuoteSnapshot] | None = None, now: datetime | None = None
    ) -> dict[str, Any]:
        """定格全市场集合竞价指定时点快照并幂等写入 DuckDB `auction_ticks`（FIX-01）。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        td = dt.date()
        tick_time = dt.strftime("%H:%M:%S")

        if quotes is None:
            if self._universe is None:
                return {"phase": phase, "saved": 0, "trade_date": td.isoformat()}
            quotes, _ = await self._universe.get_market_snapshot(force_refresh=True)

        rows: list[dict[str, Any]] = []
        for q in quotes:
            if q.prev_close <= 0:
                continue
            ref_price = (
                q.open
                if (phase == "0925_final" and q.open > 0)
                else (
                    q.price
                    if q.price > 0
                    else (q.bids[0].price if q.bids and q.bids[0].price > 0 else q.open)
                )
            )
            if ref_price <= 0:
                continue
            open_pct = round((ref_price - q.prev_close) / q.prev_close * 100.0, 2)
            bid1_vol = float(q.bids[0].volume_lots * 100.0) if q.bids else 0.0
            ask1_vol = float(q.asks[0].volume_lots * 100.0) if q.asks else 0.0
            rows.append(
                {
                    "symbol": q.symbol,
                    "trade_date": td,
                    "phase": phase,
                    "tick_time": tick_time,
                    "price": round(ref_price, 4),
                    "prev_close": round(q.prev_close, 4),
                    "open_pct": open_pct,
                    "matched_vol": float(q.volume) if phase == "0925_final" else 0.0,
                    "matched_amount": float(q.amount) if phase == "0925_final" else 0.0,
                    "bid1_vol": bid1_vol,
                    "ask1_vol": ask1_vol,
                }
            )

        saved = await self._lake.run_async(lambda: self._lake.upsert_auction_ticks(rows))
        logger.info(f"[FIX-01 竞价定格] {td.isoformat()} {phase} ({tick_time}): 落库 {saved} 只")
        return {"phase": phase, "saved": saved, "trade_date": td.isoformat(), "tick_time": tick_time}

    async def _load_auction_prev_context(
        self, eff_td: date
    ) -> tuple[dict[str, dict[str, Any]], set[str], set[str], set[str], set[str]]:
        """加载昨日涨停/炸板/跌停记录、近5日曾涨停人气池以及用户自选/持仓代码集合（FIX-01）。"""
        eff_str = eff_td.isoformat()
        prev_lu_map: dict[str, dict[str, Any]] = {}
        prev_broken_set: set[str] = set()
        prev_ld_set: set[str] = set()
        recent_5d_lu_syms: set[str] = set()
        user_focus_syms: set[str] = set()

        async with self._db.session() as sess:
            recent_dates = (
                await sess.execute(
                    select(LimitUpDailyRecord.trade_date)
                    .where(LimitUpDailyRecord.trade_date < eff_str)
                    .distinct()
                    .order_by(LimitUpDailyRecord.trade_date.desc())
                    .limit(5)
                )
            ).scalars().all()
            if recent_dates:
                prev_dt_str = recent_dates[0]
                prev_rows = (
                    await sess.execute(
                        select(LimitUpDailyRecord).where(
                            LimitUpDailyRecord.trade_date == prev_dt_str
                        )
                    )
                ).scalars().all()
                for r in prev_rows:
                    if r.pool_type == "limit_up":
                        prev_lu_map[r.symbol] = {
                            "symbol": r.symbol,
                            "name": r.name,
                            "theme": r.theme,
                            "continuous_boards": int(r.continuous_boards or 1),
                            "amount": float(r.amount or 0.0),
                            "turnover_rate": float(r.turnover_rate or 0.0),
                        }
                    elif r.pool_type == "broken":
                        prev_broken_set.add(r.symbol)
                    elif r.pool_type == "limit_down":
                        prev_ld_set.add(r.symbol)

                rec5_rows = (
                    await sess.execute(
                        select(LimitUpDailyRecord.symbol).where(
                            LimitUpDailyRecord.trade_date.in_(list(recent_dates)),
                            LimitUpDailyRecord.pool_type == "limit_up",
                        )
                    )
                ).scalars().all()
                recent_5d_lu_syms.update(str(s) for s in rec5_rows)

            wl_syms = (await sess.execute(select(WatchlistItem.symbol))).scalars().all()
            pf_syms = (await sess.execute(select(PortfolioPosition.symbol))).scalars().all()
            user_focus_syms.update(str(s) for s in wl_syms)
            user_focus_syms.update(str(s) for s in pf_syms)

        return prev_lu_map, prev_broken_set, prev_ld_set, recent_5d_lu_syms, user_focus_syms

    async def get_auction_analysis(self, now: datetime | None = None) -> dict[str, Any]:
        """基于 DuckDB 三时点竞价定格切片 + 扶摇官方竞价快照计算零伪造集合竞价雷达（FIX-01）。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        session = trading_calendar.get_session(dt_now)
        eff_td = trading_calendar.effective_data_trading_day(dt_now)

        _, stock_quotes, _, source = await self._fetch_active_pool_quotes()
        _, ind_map = await self._get_name_industry_maps()
        prev_lu_map, prev_broken_set, prev_ld_set, recent_5d_lu_syms, user_focus_syms = (
            await self._load_auction_prev_context(eff_td)
        )

        # 若正处于 09:25:00-09:29:59 撮合定盘窗口且尚未落库 0925_final，利用当前单次全市场快照自动定格
        ticks_by_phase = await self._lake.run_async(lambda: self._lake.get_auction_ticks(eff_td))
        if (
            session == MarketSession.AUCTION_MATCH
            and "0925_final" not in ticks_by_phase
            and stock_quotes
        ):
            await self.capture_auction_phase("0925_final", quotes=stock_quotes, now=dt_now)
            ticks_by_phase = await self._lake.run_async(lambda: self._lake.get_auction_ticks(eff_td))

        ticks_0919: dict[str, dict[str, Any]] = ticks_by_phase.get("0919_trial") or {}
        ticks_0920: dict[str, dict[str, Any]] = ticks_by_phase.get("0920_locked") or {}
        ticks_0925: dict[str, dict[str, Any]] = ticks_by_phase.get("0925_final") or {}

        non_st_stocks = [
            q
            for q in stock_quotes
            if q.prev_close > 0
            and (q.open > 0 or q.price > 0 or q.bids or q.asks)
            and "ST" not in q.name.upper()
        ]
        priority_syms = (
            set(prev_lu_map.keys())
            | prev_broken_set
            | prev_ld_set
            | recent_5d_lu_syms
            | user_focus_syms
        )

        # 分时段候选池构建：09:15-09:24 未撮合期严禁按 q.amount==0 截取导致漏标
        if session in (MarketSession.AUCTION_CANCEL, MarketSession.AUCTION_LOCKED):
            def _trial_score(q: QuoteSnapshot) -> tuple[bool, float, float]:
                ref_p = q.price if q.price > 0 else (q.bids[0].price if q.bids else q.prev_close)
                abs_gap = abs((ref_p - q.prev_close) / q.prev_close * 100.0) if q.prev_close > 0 else 0.0
                b1 = q.bids[0].volume_lots * 100.0 if q.bids else 0.0
                a1 = q.asks[0].volume_lots * 100.0 if q.asks else 0.0
                book_val = max(b1, a1) * ref_p
                return (q.symbol in priority_syms, abs_gap, book_val)

            non_st_stocks.sort(key=_trial_score, reverse=True)
            focus_candidates = non_st_stocks[:300]
        else:
            # 09:25 之后优先纳入昨日核心池 + 自选持仓 + 当日成交额/竞价额活跃前 260 只
            q_by_sym = {q.symbol: q for q in non_st_stocks}
            picked: dict[str, QuoteSnapshot] = {}
            for s in priority_syms:
                if s in q_by_sym:
                    picked[s] = q_by_sym[s]
            by_activity = sorted(
                non_st_stocks,
                key=lambda q: (
                    float((ticks_0925.get(q.symbol) or {}).get("matched_amount") or 0.0),
                    q.amount,
                ),
                reverse=True,
            )
            for q in by_activity:
                if len(picked) >= 280:
                    break
                picked.setdefault(q.symbol, q)
            focus_candidates = list(picked.values())

        # 批量读取候选标的近 3 日本地日 K 线，精准计算昨日全天成交额、上影线幅度与昨日涨跌幅
        cand_syms = [q.symbol for q in focus_candidates]
        prev_bars_map = (
            await self._lake.run_async(
                lambda: self._lake.get_daily_bars_batch(cand_syms, limit_per_symbol=4)
            )
            if cand_syms
            else {}
        )

        # 对头部 80 只焦点股尝试叠加同花顺扶摇精确竞价切片
        fuyao_auc_map = await self._try_fetch_fuyao_auction_snapshots(cand_syms[:80])
        if fuyao_auc_map:
            source = f"fuyao+{source}"
        elif ticks_0925:
            source = f"auction_ticks+{source}"

        items: list[dict[str, Any]] = []
        sector_agg: dict[str, list[dict[str, Any]]] = {}
        has_exact_auction_amt = False
        is_post_open_missing_0925 = (
            session not in (MarketSession.AUCTION_CANCEL, MarketSession.AUCTION_LOCKED, MarketSession.AUCTION_MATCH)
            and not ticks_0925
            and not fuyao_auc_map
        )

        for q in focus_candidates:
            fa = fuyao_auc_map.get(q.symbol)
            t19 = ticks_0919.get(q.symbol)
            t20 = ticks_0920.get(q.symbol)
            t25 = ticks_0925.get(q.symbol)

            prev = (
                float(fa["pre_close_price"])
                if fa and fa.get("pre_close_price")
                else (float(t25["prev_close"]) if t25 and t25.get("prev_close") else q.prev_close)
            )
            open_p = (
                float(fa.get("auction_price") or fa.get("open_price") or 0.0)
                if fa and (fa.get("auction_price") or fa.get("open_price"))
                else (
                    float(t25["price"])
                    if t25 and t25.get("price")
                    else (q.open if q.open > 0 else q.price)
                )
            )
            if prev <= 0 or open_p <= 0:
                continue
            open_pct = (
                round(float(fa["auction_pct"]), 2)
                if fa and fa.get("auction_pct") is not None
                else round((open_p - prev) / prev * 100.0, 2)
            )

            # 09:19 试盘价与 09:20 不可撤单斜率（DATA-FIX-07 & W1-20：按交易日隔离试盘缓存防跨日泄漏）
            trial_snap = self._trial_auction_cache.get((dt_now.date().isoformat(), q.symbol))
            trial_pct: float | None = None
            phase2_delta: float | None = None
            if t19 and t19.get("open_pct") is not None:
                trial_pct = round(float(t19["open_pct"]), 2)
                phase2_delta = round(open_pct - trial_pct, 2)
            elif trial_snap and trial_snap.price > 0:
                trial_pct = round((trial_snap.price - prev) / prev * 100.0, 2)
                phase2_delta = round(open_pct - trial_pct, 2)

            locked_drop: float | None = (
                round(float(t20["open_pct"]) - trial_pct, 2)
                if (t19 and t20 and trial_pct is not None and t20.get("open_pct") is not None)
                else phase2_delta
            )

            # 解析昨日 K 线特征（昨日成交额 / 上影线 / 昨日跌幅）
            prev_day_amt = float((prev_lu_map.get(q.symbol) or {}).get("amount") or 0.0)
            y_upper_shadow_pct = 0.0
            y_pct_chg = 0.0
            bar_df = prev_bars_map.get(q.symbol)
            if bar_df is not None and not bar_df.is_empty():
                # 排除今日 K 线（若已存在），严格取上一交易日数据
                b_rows = [
                    r for r in bar_df.to_dicts() if str(r["trade_date"])[:10] < eff_td.isoformat()
                ]
                if b_rows:
                    y_bar = b_rows[-1]
                    if prev_day_amt <= 0:
                        prev_day_amt = float(y_bar.get("amount") or 0.0)
                    y_prev_c = (
                        float(b_rows[-2]["close"])
                        if len(b_rows) >= 2 and float(b_rows[-2]["close"]) > 0
                        else float(y_bar.get("open") or prev)
                    )
                    y_hi = float(y_bar.get("high") or 0.0)
                    y_cl = float(y_bar.get("close") or 0.0)
                    if y_prev_c > 0 and y_hi > y_cl:
                        y_upper_shadow_pct = (y_hi - y_cl) / y_prev_c * 100.0
                    y_pct_chg = float(y_bar.get("pct_chg") or 0.0)

            vol_ratio = (
                float(fa["auction_volume_ratio"])
                if fa and fa.get("auction_volume_ratio") is not None
                else float(q.volume_ratio or 1.0)
            )

            # 严守 Zero-Fake 红线（FIX-01）：严禁在 09:30 后用盘中累计成交额 * 0.18 或 vol_ratio * 1.6 伪造竞价数据！
            auction_amount: float | None = None
            auction_ratio_prev: float | None = None
            if fa and fa.get("auction_amount") is not None:
                auction_amount = round(float(fa["auction_amount"]), 2)
                if fa.get("auction_yesterday_ratio_pct") is not None:
                    auction_ratio_prev = round(float(fa["auction_yesterday_ratio_pct"]), 2)
                elif prev_day_amt > 0:
                    auction_ratio_prev = round(auction_amount / prev_day_amt * 100.0, 2)
                has_exact_auction_amt = True
            elif t25 and float(t25.get("matched_amount") or 0.0) > 0:
                auction_amount = round(float(t25["matched_amount"]), 2)
                if prev_day_amt > 0:
                    auction_ratio_prev = round(auction_amount / prev_day_amt * 100.0, 2)
                has_exact_auction_amt = True
            elif session == MarketSession.AUCTION_MATCH and q.amount > 0:
                auction_amount = round(float(q.amount), 2)
                if prev_day_amt > 0:
                    auction_ratio_prev = round(auction_amount / prev_day_amt * 100.0, 2)
                has_exact_auction_amt = True

            # 校准竞价信号分类（FIX-01 item 4）
            bid1_vol = (
                float(t25["bid1_vol"])
                if t25 and t25.get("bid1_vol")
                else (float(q.bids[0].volume_lots * 100.0) if q.bids else 0.0)
            )
            ask1_vol = (
                float(t25["ask1_vol"])
                if t25 and t25.get("ask1_vol")
                else (float(q.asks[0].volume_lots * 100.0) if q.asks else 0.0)
            )
            up_lim, _ = calc_limit_prices(prev, q.symbol, q.name)
            prev_lu_rec = prev_lu_map.get(q.symbol)
            prev_broken_cnt = int((prev_lu_rec or {}).get("broken_count") or 0)
            is_prev_hard_lu = prev_lu_rec is not None and prev_broken_cnt == 0
            has_prev_divergence = (
                q.symbol in prev_broken_set
                or (prev_lu_rec is not None and prev_broken_cnt >= 2)
                or y_upper_shadow_pct >= 4.0
                or (
                    q.symbol in recent_5d_lu_syms
                    and q.symbol not in prev_lu_map
                    and q.symbol not in prev_ld_set
                    and y_pct_chg > -9.5
                )
            )

            signal = "常规竞价"
            signal_type = "neutral"
            if trial_pct is not None and locked_drop is not None and trial_pct >= 5.0 and locked_drop <= -3.0:
                signal = "09:20诱多撤单警示"
                signal_type = "warning"
            elif open_pct <= -5.0 and (
                q.symbol in prev_lu_map
                or q.symbol in prev_broken_set
                or q.symbol in recent_5d_lu_syms
                or ask1_vol * open_p >= 15_000_000
            ):
                signal = "核按钮抢跑"
                signal_type = "bearish"
            elif (
                has_prev_divergence
                and 1.0 <= open_pct <= 7.0
                and auction_ratio_prev is not None
                and auction_ratio_prev >= 5.5
                and (phase2_delta is None or phase2_delta >= -0.5)
            ):
                signal = "真·弱转强抢筹"
                signal_type = "bullish"
            elif is_prev_hard_lu and (
                open_pct >= 7.5
                or (up_lim > 0 and open_p >= up_lim - 0.01 and bid1_vol > 0 and ask1_vol == 0)
            ):
                signal = "一字/巨量加速"
                signal_type = "bullish"
            elif phase2_delta is not None and phase2_delta >= 0.8 and open_pct > 0:
                signal = "9:20后抢筹"
                signal_type = "bullish"
            elif auction_ratio_prev is not None and auction_ratio_prev >= 4.0 and open_pct >= 1.0:
                signal = "竞价放量高开"
                signal_type = "bullish"

            theme = (
                ind_map.get(q.symbol)
                or str((prev_lu_rec or {}).get("theme") or "").strip()
                or UNIVERSE_THEME_MAP.get(q.symbol)
                or "活跃标的"
            )
            clean_nm = (q.name or "").strip().upper()
            is_new_unlimited = clean_nm.startswith(("N", "C")) or abs(open_pct) > 30.5
            row = {
                "symbol": q.symbol,
                "name": q.name,
                "theme": theme,
                "prev_close": prev,
                "trial_pct_0919": trial_pct,
                "open_price_0925": open_p,
                "open_pct_0925": open_pct,
                "phase2_slope": phase2_delta,
                "current_price": q.price,
                "current_pct": q.pct_chg,
                "auction_ratio_prev": auction_ratio_prev,
                "auction_amount": auction_amount,
                "volume_ratio": round(vol_ratio, 2),
                "signal": signal,
                "signal_type": signal_type,
                "has_prev_divergence": has_prev_divergence,
                "is_new_unlimited": is_new_unlimited,
            }
            items.append(row)
            if theme != "活跃标的" and not is_new_unlimited:
                sector_agg.setdefault(theme, []).append(row)

        volume_burst = sorted(
            items,
            key=lambda x: (
                x["auction_ratio_prev"] is not None,
                x["auction_ratio_prev"] if x["auction_ratio_prev"] is not None else -1.0,
                x["open_pct_0925"],
            ),
            reverse=True,
        )[:20]
        weak_to_strong = sorted(
            [x for x in items if x["signal"] == "真·弱转强抢筹"],
            key=lambda x: (x["auction_ratio_prev"] or 0.0, x["open_pct_0925"]),
            reverse=True,
        )[:20]
        rush_buy = sorted(
            items,
            key=lambda x: (
                x["phase2_slope"] is not None,
                x["phase2_slope"] if x["phase2_slope"] is not None else -999.0,
                x["open_pct_0925"],
            ),
            reverse=True,
        )[:20]
        nuclear_drop = sorted(
            items,
            key=lambda x: (
                x["open_pct_0925"],
                x["phase2_slope"] if x["phase2_slope"] is not None else 0.0,
            ),
        )[:20]

        sectors: list[dict[str, Any]] = []
        for theme, members in sector_agg.items():
            if len(members) < 2:
                continue
            avg_open = round(sum(m["open_pct_0925"] for m in members) / len(members), 2)
            up_cnt = sum(1 for m in members if m["open_pct_0925"] > 0)
            leader = max(members, key=lambda m: m["open_pct_0925"])
            total_auc = sum(
                float(m["auction_amount"]) for m in members if m["auction_amount"] is not None
            )
            sectors.append(
                {
                    "theme": theme,
                    "stock_count": len(members),
                    "avg_open_pct": avg_open,
                    "high_open_ratio": round(up_cnt / len(members) * 100.0, 1),
                    "total_auction_amount": round(total_auc, 2),
                    "leader_symbol": leader["symbol"],
                    "leader_name": leader["name"],
                    "leader_open_pct": leader["open_pct_0925"],
                }
            )
        sectors.sort(key=lambda s: s["avg_open_pct"], reverse=True)

        # W4-03：全池均开与高开率剔除上市前 5 日无涨跌幅限制新股（N/C 或 |open_pct| > 30.5%），防单票扭曲早盘定调
        bench_items = [x for x in items if not x.get("is_new_unlimited")]
        bench_pool = bench_items if bench_items else items
        avg_open_all = round(
            sum(x["open_pct_0925"] for x in bench_pool) / max(1, len(bench_pool)), 2
        )
        high_open_ratio = round(
            sum(1 for x in bench_pool if x["open_pct_0925"] > 0) / max(1, len(bench_pool)) * 100.0,
            1,
        )
        burst_count = sum(
            1
            for x in items
            if x["auction_ratio_prev"] is not None
            and x["auction_ratio_prev"] >= 4.0
            and x["open_pct_0925"] > 0
        )
        nuclear_count = sum(1 for x in items if x["signal"] == "核按钮抢跑" or x["open_pct_0925"] <= -5.0)

        verdict = (
            "竞价超预期偏强"
            if avg_open_all >= 0.45 and high_open_ratio >= 58
            else "竞价温和分化"
            if avg_open_all >= -0.35
            else "竞价承压谨慎"
        )

        if not items:
            data_status = "unavailable"
            status_note = "暂无可用竞价行情快照"
        elif is_post_open_missing_0925 or not has_exact_auction_amt:
            data_status = "partial"
            status_note = (
                "当日 09:25 集合竞价定格切片未捕获（开盘后启动或未配置扶摇），已严格保留精确开盘幅度并置空估算竞价额（Zero-Fake）。"
                if session not in (MarketSession.AUCTION_CANCEL, MarketSession.AUCTION_LOCKED)
                else "当前处于 09:15-09:24 模拟撮合阶段，成交额将在 09:25:05 自动定格落库。"
            )
        else:
            data_status = "live"
            status_note = f"已对齐 {eff_td.isoformat()} 真实 09:25 竞价定格切片"

        return {
            "data_status": data_status,
            "status_note": status_note,
            "as_of": dt_now.strftime("%Y-%m-%d %H:%M:%S"),
            "trade_date": eff_td.isoformat(),
            "sample_count": len(items),
            "session": session.value,
            "source": source,
            "benchmark": {
                "avg_open_pct": avg_open_all,
                "high_open_ratio": high_open_ratio,
                "burst_count": burst_count,
                "weak_to_strong_count": sum(1 for x in items if x["signal"] == "真·弱转强抢筹"),
                "nuclear_count": nuclear_count,
                "verdict": verdict,
            },
            "tabs": {
                "volume_burst": volume_burst,
                "weak_to_strong": weak_to_strong,
                "rush_buy": rush_buy,
                "nuclear_drop": nuclear_drop,
            },
            "sectors": sectors[:15],
        }

    def _resolve_anomaly_time(
        self, trade_date_str: str, symbol: str, event_type: str, now_dt: datetime
    ) -> str:
        """10 分钟同事件冷却去重：保留首次触发时间，休市/午间定格至收盘时间戳（严禁晚间时间伪装盘中异动）。"""
        session = trading_calendar.get_session(now_dt).value
        if session in ("post_market", "closed", "pre_market"):
            fixed_time = "15:00:00"
        elif session == "lunch_break":
            fixed_time = "11:30:00"
        else:
            fixed_time = now_dt.strftime("%H:%M:%S")

        key = (trade_date_str, symbol, event_type)
        now_ts = now_dt.timestamp()
        prev = self._anomaly_events.get(key)
        if prev is not None and (now_ts - prev[1]) <= 600.0:
            if session in ("post_market", "closed", "pre_market") and prev[0] > "15:00:05":
                return "15:00:00"
            return prev[0]
        self._anomaly_events[key] = (fixed_time, now_ts)
        # 防止跨日内存泄漏
        if len(self._anomaly_events) > 5000:
            cutoff = now_ts - 1800.0
            self._anomaly_events = {
                k: v for k, v in self._anomaly_events.items() if v[1] >= cutoff
            }
        return fixed_time

    # =========================================================================
    # FR-02 & FR-03 & FIX-02: 滑动窗口盘中异动、真实主力资金流与后北向宏观
    # =========================================================================
    async def get_anomaly_and_capital_flow(self, now: datetime | None = None) -> dict[str, Any]:
        """获取基于环形队列真实涨速的盘中异动、板块共振、真实主力资金流与后北向宏观（FIX-02）。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        td_str = trading_calendar.effective_data_trading_day(dt_now).isoformat()
        idx_quotes, stock_quotes, etf_quotes, source = await self._fetch_active_pool_quotes()
        _, ind_map = await self._get_name_industry_maps()

        # 1. OPT-06 动态双基准全天量能预测（真实昨日总成交 & 真实近 5 日均量）
        sh_amt = next((q.amount for q in idx_quotes if q.symbol == "000001.SH"), 0.0)
        sz_amt = next((q.amount for q in idx_quotes if q.symbol == "399001.SZ"), 0.0)
        bj_amt = next((q.amount for q in idx_quotes if q.symbol == "899050.BJ"), 0.0)
        current_total_amt = sh_amt + sz_amt + bj_amt

        prev_day_amt, ma5_amt = await self._get_real_turnover_baselines()
        elapsed_ratio = self._calc_intraday_volume_curve_ratio()
        predicted_full_amt = (
            round(current_total_amt / elapsed_ratio, 2) if elapsed_ratio > 0 else current_total_amt
        )
        baseline_amt = ma5_amt if ma5_amt > 0 else prev_day_amt
        vs_baseline_pct = (
            round((predicted_full_amt - baseline_amt) / baseline_amt * 100.0, 2)
            if baseline_amt > 0
            else 0.0
        )
        vs_prev_day_pct = (
            round((predicted_full_amt - prev_day_amt) / prev_day_amt * 100.0, 2)
            if prev_day_amt > 0
            else 0.0
        )

        # 2. FIX-02：分时段动态成交额门槛（非盘中实时态统一按全天 9000 万门槛，防止周末上午误套用早盘 2500 万低门槛）
        t_now = dt_now.time()
        is_live_session = trading_calendar.is_market_live(dt_now)
        if is_live_session and time(9, 30) <= t_now < time(9, 45):
            min_amt = 25_000_000.0
        elif is_live_session and time(9, 45) <= t_now < time(10, 30):
            min_amt = 50_000_000.0
        else:
            min_amt = 90_000_000.0

        micro_map = (
            self._universe.get_microstructure_map()
            if self._universe is not None
            else {}
        )
        has_ring_velocity = (
            self._universe is not None and self._universe.ring_buffer_depth >= 2
        )

        anomalies: list[dict[str, Any]] = []
        theme_positive_hits: dict[str, list[dict[str, Any]]] = {}

        liquid_stocks = sorted(
            [q for q in stock_quotes if q.amount >= min_amt and q.prev_close > 0],
            key=lambda q: q.amount,
            reverse=True,
        )[:600]

        for q in liquid_stocks:
            theme = ind_map.get(q.symbol) or UNIVERSE_THEME_MAP.get(q.symbol) or "活跃标的"
            up_lim, dn_lim = calc_limit_prices(q.prev_close, q.symbol, q.name)
            eps = 0.01
            m = micro_map.get(q.symbol)
            board = normalize_symbol(q.symbol).board
            is_high_elast = board in (MarketBoard.CHINEXT, MarketBoard.STAR, MarketBoard.BSE)

            anom_type: str | None = None
            direction = "bullish"
            detail = ""

            if m and m.is_at_limit_up and has_ring_velocity and m.seal_delta_1m_pct <= -45.0:
                anom_type = "封单骤减预警"
                direction = "bearish"
                detail = (
                    f"涨停买一封单 1 分钟骤降 {m.seal_delta_1m_pct:+.1f}%，"
                    f"当前封单 {m.seal_amount / 1e8:.2f} 亿（警惕炸板）"
                )
            elif up_lim > 0 and q.price >= up_lim - eps and q.pct_chg > 0:
                seal_yuan = (
                    m.seal_amount
                    if m
                    else (q.bids[0].price * q.bids[0].volume_lots * 100.0 if q.bids else 0.0)
                )
                anom_type = "封涨停板"
                direction = "bullish"
                detail = (
                    f"封死涨停 {q.price:.2f}，买一真实封单 {seal_yuan / 1e8:.2f} 亿"
                    if seal_yuan >= 1e7
                    else f"封涨停 {q.price:.2f} ({q.pct_chg:+.2f}%)"
                )
            elif up_lim > 0 and q.high >= up_lim - eps and q.price < up_lim - 0.03:
                anom_type = "打开涨停"
                direction = "bearish"
                detail = f"盘中触及涨停 {up_lim:.2f} 后炸板回落至 {q.pct_chg:+.2f}%"
            elif dn_lim > 0 and q.price <= dn_lim + eps and q.pct_chg < 0:
                anom_type = "封跌停板"
                direction = "bearish"
                detail = f"触及跌停 {q.price:.2f} ({q.pct_chg:+.2f}%)"
            elif (
                m
                and has_ring_velocity
                and up_lim > 0
                and 0 < (up_lim - q.price) / up_lim * 100.0 <= 1.2
                and m.ret_1m >= 1.5
            ):
                anom_type = "封板先兆"
                direction = "bullish"
                detail = f"距涨停仅 {(up_lim - q.price) / up_lim * 100.0:.2f}%，1m 急拉 {m.ret_1m:+.2f}%"
            elif (
                m
                and has_ring_velocity
                and m.ret_3m >= (4.5 if is_high_elast else 3.0)
                and m.vol_burst_3m >= 2.5
            ):
                anom_type = "火箭发射"
                direction = "bullish"
                detail = (
                    f"3m 直线拉升 {m.ret_3m:+.2f}%（3m放量 {m.vol_burst_3m:.1f}x），"
                    f"偏离VWAP {m.dist_vwap_pct:+.2f}%"
                )
            elif (
                m
                and has_ring_velocity
                and m.rebound_from_low_pct >= 3.5
                and m.ret_3m >= 2.2
                and q.price >= m.vwap
            ):
                anom_type = "快速反弹"
                direction = "bullish"
                detail = (
                    f"自日内低点回升 {m.rebound_from_low_pct:+.2f}% 且站回分时均价 {m.vwap:.2f}"
                )
            elif (
                m
                and has_ring_velocity
                and (m.ret_3m <= -3.0 or (m.drawdown_from_high_pct <= -4.5 and m.ret_5m <= -2.0))
            ):
                anom_type = "高台跳水"
                direction = "bearish"
                detail = (
                    f"3m 急跌 {m.ret_3m:+.2f}% / 自高点回撤 {m.drawdown_from_high_pct:.2f}%，"
                    f"现报 {q.pct_chg:+.2f}%"
                )
            elif q.pct_chg >= 3.0 and q.amount >= 2_500_000_000:
                anom_type = "大笔买入"
                direction = "bullish"
                detail = f"容量大票放量上攻，成交 {q.amount / 1e8:.2f} 亿"
            elif q.pct_chg <= -3.0 and q.amount >= 2_500_000_000:
                anom_type = "大笔卖出"
                direction = "bearish"
                detail = f"容量票放量承压，成交 {q.amount / 1e8:.2f} 亿"

            if anom_type:
                triggered_at = self._resolve_anomaly_time(td_str, q.symbol, anom_type, dt_now)
                evt = {
                    "time": triggered_at,
                    "symbol": q.symbol,
                    "name": q.name,
                    "theme": theme,
                    "type": anom_type,
                    "direction": direction,
                    "price": q.price,
                    "pct_chg": q.pct_chg,
                    "ret_3m": m.ret_3m if m else 0.0,
                    "vol_burst_3m": m.vol_burst_3m if m else 1.0,
                    "amount": q.amount,
                    "detail": detail,
                }
                anomalies.append(evt)
                if direction == "bullish" and theme != "活跃标的":
                    theme_positive_hits.setdefault(theme, []).append(evt)

        anomalies.sort(
            key=lambda a: (
                a["type"] in ("封单骤减预警", "封涨停板", "打开涨停", "火箭发射"),
                a["amount"],
            ),
            reverse=True,
        )

        # 3. 板块共振异动识别（同一真实行业 >= 3 只活跃股同步多头脉冲）
        sector_resonances: list[dict[str, Any]] = []
        for theme, hits in theme_positive_hits.items():
            if len(hits) >= 2:
                hits_sorted = sorted(hits, key=lambda h: h["pct_chg"], reverse=True)
                sector_resonances.append(
                    {
                        "theme": theme,
                        "hit_count": len(hits_sorted),
                        "avg_pct_chg": round(
                            sum(h["pct_chg"] for h in hits_sorted) / len(hits_sorted), 2
                        ),
                        "leader_symbol": hits_sorted[0]["symbol"],
                        "leader_name": hits_sorted[0]["name"],
                        "leader_pct": hits_sorted[0]["pct_chg"],
                        "followers": [
                            f"{h['name']}({h['pct_chg']:+.2f}%)" for h in hits_sorted[1:4]
                        ],
                    }
                )
        sector_resonances.sort(key=lambda r: (r["hit_count"], r["avg_pct_chg"]), reverse=True)

        # 4. OPT-03 真实板块与个股主力资金流（同花顺/东财异构主备 + 量价背离标签，严禁线性伪造）
        sector_flows, stock_inflow, stock_outflow, divergences, flow_status, flow_src = (
            await self._fetch_real_capital_flows(ind_map)
        )
        # 用实时全市场个股快照校准板块领涨股的真实个股涨跌幅，避免误用板块平均涨幅
        if sector_flows and stock_quotes:
            pct_by_name = {q.name: q.pct_chg for q in stock_quotes if q.name}
            sector_flows = [
                {
                    **sf,
                    "leader_pct": pct_by_name.get(str(sf.get("leader_name") or ""), sf.get("leader_pct", 0.0)),
                }
                for sf in sector_flows
            ]

        # 5. OPT-06 真实两融、陆股通成交占比与离岸人民币汇率
        macro_real = await self._fetch_real_post_northbound_macro(
            current_total_amt if current_total_amt > 0 else prev_day_amt
        )
        etf_total_amt = sum(q.amount for q in etf_quotes)
        net_inflow_sum = sum(x["main_net_inflow"] for x in sector_flows)

        return {
            "data_status": flow_status,
            "flow_source": flow_src,
            "session": trading_calendar.get_session().value,
            "source": source,
            "liquidity_overview": {
                "current_total_amount": current_total_amt,
                "predicted_full_day_amount": predicted_full_amt,
                "prev_day_total_amount": prev_day_amt,
                "ma5_total_amount": ma5_amt,
                "vs_baseline_pct": vs_baseline_pct,
                "vs_prev_day_pct": vs_prev_day_pct,
                "sh_amount": sh_amt,
                "sz_amount": sz_amt,
                "bj_amount": bj_amt,
                "core_main_net_inflow": round(net_inflow_sum, 2),
            },
            "post_northbound_macro": {
                "policy_note": "2024年8月19日起沪深港通停止披露日度北向净买卖额，以下为交易所与公开市场真实披露数据：",
                "broad_etf_turnover": round(etf_total_amt, 2),
                "margin_balance_est_yi": macro_real["margin_balance_yi"],
                "margin_net_buy_est_yi": macro_real["margin_net_buy_yi"],
                "margin_as_of": macro_real["margin_as_of"],
                "northbound_turnover_share_est_pct": macro_real["hsgt_share_pct"],
                "offshore_rmb_ref": macro_real["usd_cnh"],
                "macro_status": macro_real["status"],
            },
            "sector_resonances": sector_resonances[:6],
            "anomalies": anomalies[:40],
            "sector_flows": sector_flows[:20],
            "stock_inflow_top": stock_inflow[:20],
            "stock_outflow_top": stock_outflow[:20],
            "capital_divergences": divergences[:12],
        }

    # =========================================================================
    # FR-04 & FR-05 & FIX-03: 真实涨跌停四池、ST 隔离、真集合交集晋级率与监管红线
    # =========================================================================
    async def get_sentiment_and_ladder(self, exclude_st: bool = True) -> dict[str, Any]:
        """获取真实全市场涨跌停四池、默认隔离 ST 股的连板天梯、集合交集晋级率与监管红线（FIX-03）。"""
        idx_quotes, stock_quotes, _, source = await self._fetch_active_pool_quotes()
        name_map, ind_map = await self._get_name_industry_maps()
        quote_map = {q.symbol: q for q in stock_quotes}

        fuyao_bundle = await self._try_fetch_fuyao_short_term_pools(name_map, ind_map)
        ak_pools = await self._try_fetch_akshare_four_pools(ind_map)

        limit_up_pool: list[dict[str, Any]] = []
        broken_pool: list[dict[str, Any]] = []
        limit_down_pool: list[dict[str, Any]] = []
        prev_zt_pool: list[dict[str, Any]] = []
        dragon_tiger: list[dict[str, Any]] = []
        lhb_as_of = ""
        zt_total_market: int | None = None
        zb_total_market: int | None = None
        dt_total_market: int | None = None

        if fuyao_bundle is not None:
            source = "fuyao_official"
            limit_up_pool = list(fuyao_bundle["limit_up"])
            broken_pool = list(fuyao_bundle["broken"])
            limit_down_pool = list(fuyao_bundle["limit_down"])
            dragon_tiger = list(fuyao_bundle["dragon_tiger"])
            lhb_as_of = fuyao_bundle.get("lhb_date") or ""
            zt_total_market = fuyao_bundle["zt_total"]
            zb_total_market = fuyao_bundle["zb_total"]
            dt_total_market = fuyao_bundle["dt_total"]

        if not limit_up_pool and ak_pools["limit_up"]:
            source = "akshare_eastmoney"
            limit_up_pool = list(ak_pools["limit_up"])
        if not broken_pool and ak_pools["broken"]:
            broken_pool = list(ak_pools["broken"])
        if not limit_down_pool and ak_pools["limit_down"]:
            limit_down_pool = list(ak_pools["limit_down"])

        # FIX-03：缺日自动回补上一交易日真实涨停池（防止跳过一天未启动导致晋级率断档）
        prev_day_lu_map = await self._load_prev_trading_day_limit_ups(ind_map)
        if not limit_up_pool and stock_quotes:
            source = f"{source}_full_scan"
            for q in stock_quotes:
                if q.volume <= 0 or q.prev_close <= 0:
                    continue
                up_lim, dn_lim = calc_limit_prices(q.prev_close, q.symbol, q.name)
                eps = 0.01
                theme = ind_map.get(q.symbol) or "A股标的"
                if up_lim > 0 and q.price >= up_lim - eps and q.pct_chg > 0:
                    prev_rec = prev_day_lu_map.get(q.symbol)
                    boards = (prev_rec["continuous_boards"] + 1) if prev_rec else 1
                    seal_amt = (
                        round(q.bids[0].price * q.bids[0].volume_lots * 100.0, 2)
                        if q.bids
                        else 0.0
                    )
                    limit_up_pool.append(
                        {
                            "symbol": q.symbol,
                            "name": q.name,
                            "theme": theme,
                            "price": q.price,
                            "pct_chg": q.pct_chg,
                            "continuous_boards": boards,
                            "first_seal_time": "盘中封板",
                            "last_seal_time": "盘中封板",
                            "broken_count": 0,
                            "seal_amount": seal_amt,
                            "turnover_rate": q.turnover_rate or 0.0,
                            "amount": q.amount,
                            "circ_mv": q.circ_mv,
                        }
                    )
                elif up_lim > 0 and q.high >= up_lim - eps and q.price < up_lim - eps:
                    high_pct = round((q.high - q.prev_close) / q.prev_close * 100.0, 2)
                    broken_pool.append(
                        {
                            "symbol": q.symbol,
                            "name": q.name,
                            "theme": theme,
                            "price": q.price,
                            "pct_chg": q.pct_chg,
                            "high_pct": high_pct,
                            "pullback_pct": round(max(0.0, high_pct - q.pct_chg), 2),
                            "first_seal_time": "",
                            "broken_count": 1,
                            "turnover_rate": q.turnover_rate or 0.0,
                            "amount": q.amount,
                            "circ_mv": q.circ_mv,
                        }
                    )
                elif dn_lim > 0 and q.price <= dn_lim + eps and q.pct_chg < 0:
                    high_pct = round((q.high - q.prev_close) / q.prev_close * 100.0, 2) if q.high > 0 else q.pct_chg
                    limit_down_pool.append(
                        {
                            "symbol": q.symbol,
                            "name": q.name,
                            "theme": theme,
                            "price": q.price,
                            "pct_chg": q.pct_chg,
                            "pullback_pct": round(max(0.0, high_pct - q.pct_chg), 2),
                            "first_seal_time": "",
                            "broken_count": 0,
                            "turnover_rate": q.turnover_rate or 0.0,
                            "amount": q.amount,
                            "circ_mv": q.circ_mv,
                        }
                    )
            limit_up_pool.sort(key=lambda x: (x["continuous_boards"], x["seal_amount"], x["amount"]), reverse=True)
            broken_pool.sort(key=lambda x: x["pullback_pct"], reverse=True)
            limit_down_pool.sort(key=lambda x: x["amount"], reverse=True)

        # FIX-03：四池与全市场快照按 symbol 对齐，回填缺失的 turnover_rate / amount / circ_mv / price 并清洗脏 theme 与 -100% 异常涨跌幅
        def _hydrate_pool(
            pool: list[dict[str, Any]], fallback_theme: str, *, is_limit_up: bool = False
        ) -> None:
            for item in pool:
                sym = item["symbol"]
                live_q = quote_map.get(sym)
                if live_q is not None:
                    if not item.get("name") or item["name"] == sym:
                        item["name"] = live_q.name or sym
                    if float(item.get("price") or 0.0) <= 0 and live_q.price > 0:
                        item["price"] = live_q.price
                    if float(item.get("turnover_rate") or 0.0) <= 0 and live_q.turnover_rate:
                        item["turnover_rate"] = round(float(live_q.turnover_rate), 2)
                    if float(item.get("amount") or 0.0) <= 0 and live_q.amount > 0:
                        item["amount"] = live_q.amount
                    if live_q.circ_mv is not None:
                        item["circ_mv"] = live_q.circ_mv
                raw_pct = float(item.get("pct_chg") or 0.0)
                if raw_pct <= -50.0 or (is_limit_up and raw_pct <= 0.0):
                    repaired_pct: float | None = None
                    if live_q is not None and -40.0 < live_q.pct_chg < 40.0 and (not is_limit_up or live_q.pct_chg > 0):
                        repaired_pct = round(float(live_q.pct_chg), 2)
                    elif (
                        live_q is not None
                        and float(item.get("price") or 0.0) > 0
                        and live_q.prev_close > 0
                    ):
                        calc_pct = (float(item["price"]) - live_q.prev_close) / live_q.prev_close * 100.0
                        if -40.0 < calc_pct < 40.0 and (not is_limit_up or calc_pct > 0):
                            repaired_pct = round(calc_pct, 2)
                    if repaired_pct is not None:
                        item["pct_chg"] = repaired_pct
                    elif is_limit_up:
                        item["pct_chg"] = round(get_limit_pct(sym, str(item.get("name") or "")) * 100.0, 2)
                    elif raw_pct <= -50.0:
                        item["pct_chg"] = 0.0
                raw_theme = normalize_theme_name(str(item.get("theme") or "").strip())
                if (
                    not raw_theme
                    or raw_theme.startswith("开板")
                    or raw_theme.startswith("首封")
                    or raw_theme in ("炸板股", "跌停股", "涨停标的")
                ):
                    item["theme"] = normalize_theme_name(
                        ind_map.get(sym) or UNIVERSE_THEME_MAP.get(sym) or fallback_theme
                    )
                else:
                    item["theme"] = raw_theme

        _hydrate_pool(limit_up_pool, "A股涨停", is_limit_up=True)
        _hydrate_pool(broken_pool, "A股标的")
        _hydrate_pool(limit_down_pool, "A股标的")

        # 补齐北交所(30cm)真实封板/炸板/跌停标的，使全市场分布(/)与连板情绪页(/sentiment)统计口径完全一致
        if stock_quotes and (limit_up_pool or broken_pool or limit_down_pool):
            lu_syms = {x["symbol"] for x in limit_up_pool}
            zb_syms = {x["symbol"] for x in broken_pool}
            dt_syms = {x["symbol"] for x in limit_down_pool}
            for q in stock_quotes:
                if q.volume <= 0 or q.prev_close <= 0:
                    continue
                if normalize_symbol(q.symbol).board != MarketBoard.BSE:
                    continue
                up_lim, dn_lim = calc_limit_prices(q.prev_close, q.symbol, q.name)
                eps = 0.004
                has_ask1 = bool(q.asks and q.asks[0].volume_lots > 0 and q.asks[0].price <= up_lim and q.price < up_lim)
                th_bse = normalize_theme_name(ind_map.get(q.symbol) or "北交所")
                if up_lim > 0 and q.price >= up_lim - eps and q.pct_chg > 0 and not has_ask1:
                    if q.symbol not in lu_syms:
                        prev_rec = prev_day_lu_map.get(q.symbol)
                        seal_amt = round(q.bids[0].price * q.bids[0].volume_lots * 100.0, 2) if q.bids else 0.0
                        limit_up_pool.append(
                            {
                                "symbol": q.symbol,
                                "name": q.name,
                                "theme": th_bse,
                                "price": q.price,
                                "pct_chg": q.pct_chg,
                                "continuous_boards": (prev_rec["continuous_boards"] + 1) if prev_rec else 1,
                                "first_seal_time": "盘中封板",
                                "last_seal_time": "盘中封板",
                                "broken_count": 0,
                                "seal_amount": seal_amt,
                                "turnover_rate": q.turnover_rate or 0.0,
                                "amount": q.amount,
                                "circ_mv": q.circ_mv,
                            }
                        )
                elif up_lim > 0 and q.high >= up_lim - eps and q.price < up_lim - eps:
                    if q.symbol not in zb_syms and q.symbol not in lu_syms:
                        high_pct = round((q.high - q.prev_close) / q.prev_close * 100.0, 2)
                        broken_pool.append(
                            {
                                "symbol": q.symbol,
                                "name": q.name,
                                "theme": th_bse,
                                "price": q.price,
                                "pct_chg": q.pct_chg,
                                "high_pct": high_pct,
                                "pullback_pct": round(max(0.0, high_pct - q.pct_chg), 2),
                                "first_seal_time": "",
                                "broken_count": 1,
                                "turnover_rate": q.turnover_rate or 0.0,
                                "amount": q.amount,
                                "circ_mv": q.circ_mv,
                            }
                        )
                elif dn_lim > 0 and q.price <= dn_lim + eps and q.pct_chg < 0:
                    if q.symbol not in dt_syms:
                        high_pct = round((q.high - q.prev_close) / q.prev_close * 100.0, 2) if q.high > 0 else q.pct_chg
                        limit_down_pool.append(
                            {
                                "symbol": q.symbol,
                                "name": q.name,
                                "theme": th_bse,
                                "price": q.price,
                                "pct_chg": q.pct_chg,
                                "pullback_pct": round(max(0.0, high_pct - q.pct_chg), 2),
                                "first_seal_time": "",
                                "broken_count": 0,
                                "turnover_rate": q.turnover_rate or 0.0,
                                "amount": q.amount,
                                "circ_mv": q.circ_mv,
                            }
                        )

        # DATA-COMP-03：为每只涨停标的标注精确板型（一字板 / T字回封 / 秒板 / 烂板回封 / 换手板）
        for item in limit_up_pool:
            sym = item["symbol"]
            live_q = quote_map.get(sym)
            broken_cnt = int(item.get("broken_count") or 0)
            fst = str(item.get("first_seal_time") or "").strip()
            board_type = "换手板"
            if live_q is not None and live_q.prev_close > 0:
                up_lim, _ = calc_limit_prices(live_q.prev_close, sym, str(item.get("name") or live_q.name))
                eps = max(0.01, live_q.prev_close * 0.0015)
                opened_at_lu = up_lim > 0 and live_q.open >= up_lim - eps
                stayed_at_lu = up_lim > 0 and live_q.low >= up_lim - eps
                if opened_at_lu and stayed_at_lu and broken_cnt == 0:
                    board_type = "一字板"
                elif opened_at_lu and not stayed_at_lu:
                    board_type = f"T字回封(开{broken_cnt}次)" if broken_cnt >= 2 else "T字回封"
                elif broken_cnt >= 2:
                    board_type = f"烂板回封(开{broken_cnt}次)"
                elif "09:25:00" <= fst <= "09:35:00" and broken_cnt == 0:
                    board_type = "秒板"
                elif broken_cnt == 1:
                    board_type = "换手回封"
            else:
                if broken_cnt >= 2:
                    board_type = f"烂板回封(开{broken_cnt}次)"
                elif "09:25:00" <= fst <= "09:35:00" and broken_cnt == 0:
                    board_type = "秒板"
            item["board_type"] = board_type

        # FIX-03：单独统计 ST 涨停家数，默认隔离 ST/*ST 不进入主板/双创连板天梯与 max_continuous_board
        def _is_st_item(it: dict[str, Any]) -> bool:
            return "ST" in str(it.get("name") or "").upper()

        st_limit_up_count = sum(1 for x in limit_up_pool if _is_st_item(x))
        if exclude_st:
            limit_up_pool = [x for x in limit_up_pool if not _is_st_item(x)]
            broken_pool = [x for x in broken_pool if not _is_st_item(x)]
            limit_down_pool = [x for x in limit_down_pool if not _is_st_item(x)]
            if zt_total_market is not None:
                zt_total_market = max(len(limit_up_pool), zt_total_market - st_limit_up_count)

        # 构建昨日同口径非 ST 连板代码集合（用于严格集合交集计算 k -> k+1 晋级率，杜绝分子大于分母）
        prev_k_sets: dict[int, set[str]] = {}
        if ak_pools["prev_limit_up"]:
            raw_prev = [
                x for x in ak_pools["prev_limit_up"] if (not exclude_st or not _is_st_item(x))
            ]
            _hydrate_pool(raw_prev, "昨涨停")
            prev_zt_pool = raw_prev
            for x in raw_prev:
                yb = int(x.get("prev_boards") or 1)
                prev_k_sets.setdefault(yb, set()).add(x["symbol"])
        elif prev_day_lu_map:
            for sym, rec in prev_day_lu_map.items():
                if exclude_st and "ST" in str(rec.get("name") or "").upper():
                    continue
                b_cnt = int(rec["continuous_boards"] or 1)
                prev_k_sets.setdefault(b_cnt, set()).add(sym)
            if not prev_zt_pool:
                for sym, rec in prev_day_lu_map.items():
                    if exclude_st and "ST" in str(rec.get("name") or "").upper():
                        continue
                    b_cnt = int(rec["continuous_boards"] or 1)
                    live_q = quote_map.get(sym)
                    if live_q and live_q.prev_close > 0:
                        open_prem = (
                            round((live_q.open - live_q.prev_close) / live_q.prev_close * 100.0, 2)
                            if live_q.open > 0
                            else 0.0
                        )
                        prev_zt_pool.append(
                            {
                                "symbol": sym,
                                "name": live_q.name or rec["name"],
                                "theme": rec["theme"] or ind_map.get(sym, "昨涨停"),
                                "open_premium_pct": open_prem,
                                "current_pct": live_q.pct_chg,
                                "price": live_q.price,
                                "amount": live_q.amount,
                                "prev_boards": b_cnt,
                            }
                        )
                prev_zt_pool.sort(key=lambda x: x["current_pct"], reverse=True)

        # OPT-11 & FIX-03：连板股（>=2连板）100% 监管偏离覆盖（批量读 DuckDB + 并发补拉缺口）
        regulatory_watch = await self._compute_regulatory_redlines(limit_up_pool)
        reg_by_sym = {r["symbol"]: r for r in regulatory_watch}
        for item in limit_up_pool:
            reg = reg_by_sym.get(item["symbol"])
            if reg:
                item["dev_10d_pct"] = reg["dev_10d_pct"]
                item["dev_30d_pct"] = reg["dev_30d_pct"]
                item["reg_trigger_price"] = reg["trigger_price_10d"]
                item["reg_status"] = reg["alert_label"]

        # 固化今日真实涨跌停池至 SQLite，供次日零前视偏差计算晋级率与溢价
        await self._persist_today_limit_records(limit_up_pool, broken_pool, limit_down_pool)

        # 连板天梯按高度分组与严格集合交集分层晋级率核算（FIX-03）
        ladder_groups: dict[int, list[dict[str, Any]]] = {}
        for item in limit_up_pool:
            b = int(item["continuous_boards"])
            ladder_groups.setdefault(b, []).append(item)

        max_board = max(ladder_groups.keys(), default=0)
        ladder: list[dict[str, Any]] = []
        missing_levels: list[int] = []
        for level in range(max_board, 0, -1):
            members = ladder_groups.get(level, [])
            if not members:
                missing_levels.append(level)
            if level >= 2:
                prev_set = prev_k_sets.get(level - 1, set())
                today_set = {m["symbol"] for m in members}
                denom = len(prev_set)
                if denom > 0:
                    matched_cnt = len(today_set & prev_set)
                    # 若今日连板股票代码在昨池中存在真实交集，严格采用集合交集；防止不同源口径错位导致 >100%
                    promo_rate = round(min(matched_cnt, denom) / denom * 100.0, 1)
                else:
                    promo_rate = 0.0
            else:
                denom = 0
                promo_rate = 0.0
            ladder.append(
                {
                    "board_level": level,
                    "label": f"{level}连板" if level > 1 else "首板",
                    "count": len(members),
                    "prev_base_count": denom if level >= 2 else None,
                    "promotion_rate": promo_rate,
                    "stocks": members,
                }
            )

        # 全市场真实上涨占比与大面家数（来自 OPT-09 全市场分布；W1-12 透传 exclude_st 并拷贝防篡改共享缓存）
        raw_dist = (
            await self._universe.get_market_breadth_distribution(exclude_st=exclude_st)
            if self._universe is not None
            else None
        )
        dist = (
            {
                **raw_dist,
                "buckets": [dict(b) for b in raw_dist.get("buckets") or []],
            }
            if isinstance(raw_dist, dict)
            else None
        )
        up_ratio = float(dist["up_ratio"]) if dist and dist["sample_count"] > 0 else (
            round(sum(1 for q in stock_quotes if q.pct_chg > 0) / max(1, len(stock_quotes)) * 100.0, 1)
        )
        big_drawdown_cnt = int(dist["big_drawdown_count"]) if dist else 0

        zt_cnt = len(limit_up_pool) if exclude_st else (zt_total_market if zt_total_market is not None else len(limit_up_pool))
        dt_cnt = len(limit_down_pool) if exclude_st else (dt_total_market if dt_total_market is not None else len(limit_down_pool))
        zb_cnt = len(broken_pool) if exclude_st else (zb_total_market if zb_total_market is not None else len(broken_pool))
        if dist is not None and isinstance(dist, dict):
            lu_diff = zt_cnt - int(dist.get("limit_up_count") or 0)
            ld_diff = dt_cnt - int(dist.get("limit_down_count") or 0)
            dist["limit_up_count"] = zt_cnt
            dist["broken_board_count"] = zb_cnt
            dist["limit_down_count"] = dt_cnt
            for b_item in dist.get("buckets") or []:
                if b_item.get("label") == "涨停":
                    b_item["count"] = zt_cnt
                elif b_item.get("label") == ">7%":
                    b_item["count"] = max(0, int(b_item.get("count") or 0) - lu_diff)
                elif b_item.get("label") == "跌停":
                    b_item["count"] = dt_cnt
                elif b_item.get("label") == "<-7%":
                    b_item["count"] = max(0, int(b_item.get("count") or 0) - ld_diff)
        broken_rate = round(zb_cnt / max(1, zt_cnt + zb_cnt) * 100.0, 1)
        prev_zt_premium = (
            round(sum(x["current_pct"] for x in prev_zt_pool) / len(prev_zt_pool), 2)
            if prev_zt_pool
            else 0.0
        )
        # DATA-COMP-03：拆分昨日连板溢价 vs 昨日首板溢价，并核算跌停封单恐慌总额（亿元）
        prev_multi = [x for x in prev_zt_pool if int(x.get("prev_boards") or 1) >= 2]
        prev_first = [x for x in prev_zt_pool if int(x.get("prev_boards") or 1) == 1]
        prev_multi_board_premium = (
            round(sum(x["current_pct"] for x in prev_multi) / len(prev_multi), 2)
            if prev_multi
            else None
        )
        prev_first_board_premium = (
            round(sum(x["current_pct"] for x in prev_first) / len(prev_first), 2)
            if prev_first
            else None
        )
        ld_seal_total_yuan = 0.0
        for ld_item in limit_down_pool:
            s_amt = float(ld_item.get("seal_amount") or 0.0)
            if s_amt <= 0:
                lq = quote_map.get(ld_item["symbol"])
                if lq and lq.asks and lq.asks[0].price > 0 and lq.asks[0].volume_lots > 0:
                    s_amt = lq.asks[0].price * lq.asks[0].volume_lots * 100.0
            ld_seal_total_yuan += max(0.0, s_amt)
        limit_down_seal_amount_yi = round(ld_seal_total_yuan / 1e8, 2)
        all_prev_zt_set: set[str] = set().union(*prev_k_sets.values()) if prev_k_sets else set()
        today_promoted_set = {x["symbol"] for x in limit_up_pool if int(x["continuous_boards"]) >= 2}
        if all_prev_zt_set:
            promo_overall = round(
                len(today_promoted_set & all_prev_zt_set) / len(all_prev_zt_set) * 100.0, 1
            )
        else:
            promo_overall = 0.0

        # 0-100 情绪综合得分（融合赚钱效应、连板高度、昨涨停溢价与跌停/大面亏钱效应惩罚）
        zt_norm = min(100.0, zt_cnt * 1.1)
        loss_penalty = min(35.0, dt_cnt * 1.1 + big_drawdown_cnt * 0.35)
        raw_score = (
            up_ratio * 0.28
            + zt_norm * 0.28
            + min(100.0, max_board * 14.0) * 0.16
            + max(0.0, min(100.0, 50.0 + prev_zt_premium * 10.0)) * 0.16
            + max(0.0, 100.0 - broken_rate) * 0.12
            - loss_penalty
        )
        score = round(max(3.0, min(98.0, raw_score)), 1)
        stage, position_advice, strategy_hint = self._classify_sentiment_stage(
            score, broken_rate, prev_zt_premium, max_board
        )

        # 真实龙虎榜：若扶摇未返回，则拉取东财最近已披露交易日真实龙虎榜（绝不生成假席位！）
        if not dragon_tiger:
            dragon_tiger, lhb_as_of = await self._try_fetch_akshare_lhb(ind_map)

        sh_idx = next((q for q in idx_quotes if q.symbol == "000001.SH"), None)
        total_amt_yi = round(
            sum(q.amount for q in idx_quotes if q.symbol in ("000001.SH", "399001.SZ", "899050.BJ")) / 1e8,
            2,
        )
        history = self._persist_and_load_real_sentiment_history(
            today_score=score,
            today_stage=stage,
            zt_cnt=zt_cnt,
            dt_cnt=dt_cnt,
            broken_rate=broken_rate,
            max_board=max_board,
            prev_zt_premium=prev_zt_premium,
            promo_rate=promo_overall,
            up_ratio=up_ratio,
            total_amt_yi=total_amt_yi,
            sh_pct=sh_idx.pct_chg if sh_idx else 0.0,
        )

        # ADVICE-03：聚合当日热门题材生命周期五阶段时钟（供情绪页展示高低切指引）
        th_lu_map: dict[str, list[dict[str, Any]]] = {}
        for item in limit_up_pool:
            th = str(item.get("theme") or "").strip()
            if th and th not in ("A股涨停", "A股标的", "活跃标的"):
                th_lu_map.setdefault(th, []).append(item)
        th_zb_cnt: dict[str, int] = {}
        for b_item in broken_pool:
            th = str(b_item.get("theme") or "").strip()
            if th:
                th_zb_cnt[th] = th_zb_cnt.get(th, 0) + 1
        th_dt_cnt: dict[str, int] = {}
        for d_item in limit_down_pool:
            th = str(d_item.get("theme") or "").strip()
            if th:
                th_dt_cnt[th] = th_dt_cnt.get(th, 0) + 1

        theme_lifecycles: list[dict[str, Any]] = []
        for th, lu_list in sorted(th_lu_map.items(), key=lambda kv: len(kv[1]), reverse=True)[:8]:
            if len(lu_list) < 2:
                continue
            top_b = max((int(x.get("continuous_boards") or 1) for x in lu_list), default=1)
            lu_lead = max(lu_list, key=lambda x: (int(x.get("continuous_boards") or 1), float(x.get("seal_amount") or 0.0)))
            lead_seal = float(lu_lead.get("seal_amount") or 0.0)
            lead_amt = max(float(lu_lead.get("amount") or 0.0), 1.0)
            lead_fst = str(lu_lead.get("first_seal_time") or "09:35:00")
            is_lead_locked = (lead_fst <= "09:35:00" and lead_seal >= 1.5e8) or (
                int(lu_lead.get("continuous_boards") or 1) >= 2 and (lead_seal / lead_amt * 100.0) >= 35.0
            )
            th_heat = round(
                max(
                    12.0,
                    min(
                        98.0,
                        22.0 * math.log1p(len(lu_list))
                        + min(20.0, top_b * 3.8)
                        + min(14.0, math.log1p(max(0.0, lead_seal) / 2e7) * 3.8),
                    ),
                ),
                1,
            )
            lc = classify_theme_lifecycle(
                limit_up_count=len(lu_list),
                max_board=top_b,
                broken_count=th_zb_cnt.get(th, 0),
                limit_down_count=th_dt_cnt.get(th, 0),
                heat_score=th_heat,
                leader_locked=is_lead_locked,
            )
            theme_lifecycles.append(
                {
                    "theme": th,
                    "limit_up_count": len(lu_list),
                    "broken_count": th_zb_cnt.get(th, 0),
                    "limit_down_count": th_dt_cnt.get(th, 0),
                    "max_board": top_b,
                    "leader_name": lu_lead["name"],
                    "leader_symbol": lu_lead["symbol"],
                    **lc,
                }
            )

        eff_td_str = trading_calendar.effective_data_trading_day().isoformat()
        return {
            "data_status": "live" if (limit_up_pool or stock_quotes) else "unavailable",
            "trade_date": eff_td_str,
            "session": trading_calendar.get_session().value,
            "source": source,
            "exclude_st": exclude_st,
            "lhb_trade_date": lhb_as_of,
            "prev_zt_status": "ready" if prev_zt_pool else "awaiting_prev_day_archive",
            "theme_lifecycles": theme_lifecycles,
            "sentiment": {
                "score": score,
                "stage": stage,
                "up_ratio": up_ratio,
                "limit_up_count": zt_cnt,
                "st_limit_up_count": st_limit_up_count,
                "limit_down_count": dt_cnt,
                "broken_board_rate": broken_rate,
                "big_drawdown_count": big_drawdown_cnt,
                "max_continuous_board": max_board,
                "prev_zt_premium": prev_zt_premium,
                "prev_multi_board_premium": prev_multi_board_premium,
                "prev_first_board_premium": prev_first_board_premium,
                "limit_down_seal_amount_yi": limit_down_seal_amount_yi,
                "promotion_rate": promo_overall,
                "has_ladder_gap": len(missing_levels) > 0,
                "gap_levels": missing_levels,
                "position_advice": position_advice,
                "strategy_hint": strategy_hint,
            },
            "regulatory_watch": regulatory_watch,
            "ladder": ladder,
            "pools": {
                "limit_up": limit_up_pool,
                "broken": broken_pool,
                "limit_down": limit_down_pool,
                "prev_limit_up": prev_zt_pool,
            },
            "dragon_tiger": dragon_tiger,
            "history": history,
        }

    # =========================================================================
    # FR-12 & OPT-21 & FIX-04: 每日自动化复盘快照写保护、历史时空回放与错题本归因
    # =========================================================================
    async def get_daily_review(
        self,
        trade_date_str: str | None = None,
        now: datetime | None = None,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """今日生成，历史只读；仅在收盘缓冲期结束后归档今日。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        today = dt_now.date().isoformat()
        latest_completed = trading_calendar.latest_completed_trading_day(dt_now).isoformat()
        can_build_today = (
            trading_calendar.is_trading_day(dt_now.date()) and dt_now.time() >= time(9, 25)
        )
        target_date = (
            trade_date_str if trade_date_str is not None
            else (today if can_build_today else latest_completed)
        )
        try:
            parsed_date = date.fromisoformat(target_date)
            if parsed_date.isoformat() != target_date:
                raise ValueError
        except ValueError as exc:
            raise ReviewUnavailableError("请选择有效的交易日期（YYYY-MM-DD）。") from exc
        if target_date > today or not trading_calendar.is_trading_day(parsed_date):
            raise ReviewUnavailableError(f"{target_date} 不是可用的复盘交易日。")
        is_today = target_date == today and can_build_today
        is_intraday_preview = is_today and dt_now.time() < time(15, 30)

        async with self._db.session() as sess:
            snap = await sess.scalar(
                select(DailyReviewSnapshot).where(DailyReviewSnapshot.trade_date == target_date)
            )
            all_dates_rows = (
                await sess.execute(
                    select(DailyReviewSnapshot.trade_date)
                    .where(DailyReviewSnapshot.summary_json != "{}")
                    .order_by(DailyReviewSnapshot.trade_date.desc())
                    .limit(120)
                )
            ).scalars().all()
            journals = (
                await sess.execute(
                    select(TradeJournalEntry)
                    .where(TradeJournalEntry.trade_date == target_date)
                    .order_by(TradeJournalEntry.id.desc())
                )
            ).scalars().all()
            all_journals = (
                await sess.execute(
                    select(TradeJournalEntry).where(TradeJournalEntry.trade_date <= target_date)
                )
            ).scalars().all()

        available_dates = sorted({target_date, *all_dates_rows}, reverse=True)
        journal_attribution = self._compute_journal_attribution(all_journals)
        journal_items = [
            {
                "id": j.id,
                "trade_date": j.trade_date,
                "symbol": j.symbol,
                "name": j.name,
                "direction": j.direction,
                "mistake_tag": j.mistake_tag,
                "pnl_pct": j.pnl_pct,
                "reflection": j.reflection,
                "next_plan": j.next_plan,
                "created_at": j.created_at.isoformat(),
            }
            for j in journals
        ]

        saved_summary = None
        if snap and snap.summary_json:
            try:
                parsed_summary = json.loads(snap.summary_json)
            except json.JSONDecodeError:
                parsed_summary = None
            if isinstance(parsed_summary, dict) and parsed_summary.get("trade_date") == target_date:
                saved_summary = parsed_summary
        if not is_intraday_preview and saved_summary is not None and (not is_today or not force_refresh):
            try:
                watch_pool = json.loads(snap.watch_pool_json or "[]")
            except json.JSONDecodeError:
                watch_pool = []
            saved_watch = [
                {**w, "theme": normalize_theme_name(str(w.get("theme") or ""))}
                if isinstance(w, dict)
                else w
                for w in (watch_pool if isinstance(watch_pool, list) else [])
            ]
            prev_realization = await self._evaluate_prev_watch_pool_realization(
                target_td=target_date,
                dt_now=dt_now,
            )
            saved_summary.update(
                {
                    "trade_date": target_date,
                    "is_historical_replay": not is_today,
                    "is_intraday_preview": False,
                    "available_dates": available_dates,
                    "next_day_watch_pool": saved_watch,
                    "prev_watch_pool_realization": prev_realization,
                    "user_note": snap.user_note,
                    "ai_summary": snap.ai_summary,
                    "journals": journal_items,
                    "journal_attribution": journal_attribution,
                }
            )
            return saved_summary

        if not is_today:
            raise ReviewUnavailableError(f"{target_date} 尚无已归档的复盘快照。")

        auction_data, anom_cap_data, sent_ladder_data = await asyncio.gather(
            self.get_auction_analysis(now=dt_now),
            self.get_anomaly_and_capital_flow(now=dt_now),
            self.get_sentiment_and_ladder(),
        )
        idx_quotes, _, etf_quotes, _ = await self._fetch_active_pool_quotes()

        watch_candidates: list[dict[str, Any]] = []
        seen_syms: set[str] = set()
        for item in sent_ladder_data["pools"]["limit_up"][:4]:
            seen_syms.add(item["symbol"])
            reg_warn = f"（{item['reg_status']}）" if item.get("reg_status") else ""
            watch_candidates.append(
                {
                    "symbol": item["symbol"],
                    "name": item["name"],
                    "theme": item["theme"],
                    "role": f"{item['continuous_boards']}板空间高标{reg_warn}",
                    "price": item["price"],
                    "pct_chg": item["pct_chg"],
                    "anchor_rule": "次日竞价高开 >2% 且不破分时 VWAP 均价线视为弱转强/晋级确认；低开核按钮放弃",
                }
            )
        for item in anom_cap_data["stock_inflow_top"][:4]:
            if item["symbol"] in seen_syms:
                continue
            seen_syms.add(item["symbol"])
            watch_candidates.append(
                {
                    "symbol": item["symbol"],
                    "name": item["name"],
                    "theme": item["theme"],
                    "role": "真实主力净买核心",
                    "price": item["price"],
                    "pct_chg": item["pct_chg"],
                    "anchor_rule": "趋势容量中军，仅考虑缩量回踩 MA5/MA10 分歧低吸，忌缩量加速追高",
                }
            )

        core_payload = {
            "trade_date": target_date,
            "is_historical_replay": False,
            "is_intraday_preview": is_intraday_preview,
            "available_dates": available_dates,
            "session": trading_calendar.get_session(dt_now).value,
            "auction_benchmark": auction_data["benchmark"],
            "indices": [q.model_dump(mode="json") for q in idx_quotes],
            "liquidity": anom_cap_data["liquidity_overview"],
            "post_northbound": anom_cap_data["post_northbound_macro"],
            "sentiment": sent_ladder_data["sentiment"],
            "top_sectors": anom_cap_data["sector_flows"][:6],
            "ladder_summary": sent_ladder_data["ladder"],
            "dragon_tiger": sent_ladder_data["dragon_tiger"][:8],
            "broad_etfs": [q.model_dump(mode="json") for q in etf_quotes],
        }

        # 往日不得用当前行情补写；15:30 前的今日数据也只作预览。
        if not is_intraday_preview:
            await self._upsert_review_snapshot(target_date, core_payload, watch_candidates)

        prev_realization = await self._evaluate_prev_watch_pool_realization(
            target_td=target_date,
            dt_now=dt_now,
        )

        return {
            **core_payload,
            "next_day_watch_pool": watch_candidates,
            "prev_watch_pool_realization": prev_realization,
            "user_note": snap.user_note if snap else "",
            "ai_summary": snap.ai_summary if snap else "",
            "journals": journal_items,
            "journal_attribution": journal_attribution,
        }

    # =========================================================================
    # OPT-25：盘前作战图（08:45–09:25）与昨日复盘观察池实时竞价/盘中兑现追踪
    # =========================================================================
    async def _evaluate_prev_watch_pool_realization(
        self,
        *,
        target_td: str,
        dt_now: datetime,
        quotes_map: dict[str, QuoteSnapshot] | None = None,
    ) -> dict[str, Any]:
        """读取上一已归档交易日复盘观察池，关联当日实时开盘、09:25 竞价与盘中高低点核算胜率与溢价（OPT-25）。"""
        target_day = date.fromisoformat(target_td)
        previous_day = trading_calendar.previous_trading_day(target_day)
        async with self._db.session() as sess:
            prev_snap = await sess.get(DailyReviewSnapshot, previous_day.isoformat())
        if prev_snap is None:
            return {
                "source_trade_date": None,
                "total_count": 0,
                "tracked_count": 0,
                "matched_count": 0,
                "win_rate_pct": 0.0,
                "avg_open_pct": 0.0,
                "avg_high_pct": 0.0,
                "avg_current_pct": 0.0,
                "items": [],
            }

        try:
            raw_pool = json.loads(prev_snap.watch_pool_json or "[]")
        except json.JSONDecodeError:
            raw_pool = []
        if not isinstance(raw_pool, list) or not raw_pool:
            return {
                "source_trade_date": prev_snap.trade_date,
                "total_count": 0,
                "tracked_count": 0,
                "matched_count": 0,
                "win_rate_pct": 0.0,
                "avg_open_pct": 0.0,
                "avg_high_pct": 0.0,
                "avg_current_pct": 0.0,
                "items": [],
            }

        watch_syms = [str(x.get("symbol") or "").strip() for x in raw_pool if x.get("symbol")]
        eff_quote_td = trading_calendar.effective_data_trading_day(dt_now).isoformat()
        # 仅当盘面已进入 prev_snap 之后的真实交易日（>=09:25）时，方可评估次日竞价/盘中兑现；
        # 周末/节假日或次日 09:25 前绝不可拿昨日自身收盘行情充当“次日兑现胜率”
        has_next_td_realization = eff_quote_td > prev_snap.trade_date and target_td > prev_snap.trade_date

        q_map: dict[str, QuoteSnapshot] = {}
        if has_next_td_realization:
            if target_td == eff_quote_td:
                q_map = dict(quotes_map or {})
                missing_syms = [s for s in watch_syms if s not in q_map]
                if missing_syms:
                    if self._universe is not None:
                        latest_map = self._universe.get_latest_quotes_map()
                        for s in list(missing_syms):
                            if s in latest_map:
                                q_map[s] = latest_map[s]
                                missing_syms.remove(s)
                    if missing_syms:
                        try:
                            fetched, _ = await self._router.fetch_spot_quotes(missing_syms)
                            for q in fetched:
                                q_map[q.symbol] = q
                        except Exception:  # noqa: BLE001
                            pass
            else:
                # 截止目标日计算前复权；避免未来拆股改变历史报价或只查最近 30 天而漏掉旧复盘。
                def load_historical_quotes() -> dict[str, QuoteSnapshot]:
                    historical: dict[str, QuoteSnapshot] = {}
                    for symbol in watch_syms:
                        bars = self._lake.get_daily_bars(
                            symbol, limit=2, start_date=previous_day, end_date=target_day,
                        )
                        if bars.height != 2:
                            continue
                        previous, current = bars.to_dicts()
                        if previous["trade_date"] != previous_day or current["trade_date"] != target_day:
                            continue
                        prev_close = float(previous["close"] or 0)
                        price = float(current["close"] or 0)
                        if prev_close <= 0 or price <= 0:
                            continue
                        historical[symbol] = QuoteSnapshot(
                            symbol=symbol,
                            name=UNIVERSE_NAME_MAP.get(symbol, symbol),
                            price=price,
                            open=float(current["open"] or 0),
                            high=float(current["high"] or 0),
                            low=float(current["low"] or 0),
                            prev_close=prev_close,
                            volume=float(current["volume"] or 0),
                            amount=float(current["amount"] or 0),
                            pct_chg=round((price / prev_close - 1) * 100, 4),
                        )
                    return historical

                try:
                    q_map = await asyncio.to_thread(load_historical_quotes)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("读取历史观察池兑现行情失败: {}", exc)

        # 读取目标兑现日真实 09:25 竞价定格切片（若存在）
        auction_0925: dict[str, dict[str, Any]] = {}
        if has_next_td_realization:
            try:
                td_obj = date.fromisoformat(target_td)
                auction_0925 = self._lake.get_auction_ticks(td_obj, "0925_final")
            except Exception:  # noqa: BLE001
                auction_0925 = {}

        is_after_auction = has_next_td_realization
        items: list[dict[str, Any]] = []
        open_vals: list[float] = []
        high_vals: list[float] = []
        cur_vals: list[float] = []
        matched_cnt = 0

        for w in raw_pool:
            sym = str(w.get("symbol") or "").strip()
            if not sym:
                continue
            role = str(w.get("role") or "")
            anchor_rule = str(w.get("anchor_rule") or "")
            q = q_map.get(sym)
            a_tick = auction_0925.get(sym)

            open_pct: float | None = None
            auc_pct: float | None = None
            high_pct: float | None = None
            cur_px: float | None = None
            cur_pct: float | None = None
            vwap_val: float | None = None

            if a_tick is not None:
                raw_auc = a_tick.get("open_pct") if a_tick.get("open_pct") is not None else a_tick.get("pct_chg")
                if raw_auc is not None:
                    auc_pct = round(float(raw_auc), 2)
                    open_pct = auc_pct

            if q is not None and q.prev_close > 0 and q.price > 0:
                cur_px = round(q.price, 3)
                cur_pct = round(q.pct_chg, 2)
                if q.open > 0:
                    op_calc = round((q.open - q.prev_close) / q.prev_close * 100.0, 2)
                    if open_pct is None:
                        open_pct = op_calc
                if q.high > 0:
                    high_pct = round((q.high - q.prev_close) / q.prev_close * 100.0, 2)
                vwap_val = round(compute_adaptive_vwap(q.price, q.volume, q.amount, q.low, q.high), 3)

            rule_matched: bool | None = None
            verdict_tag = "待下个交易日竞价确认" if not has_next_td_realization else "待竞价确认"
            if has_next_td_realization and open_pct is not None and (is_after_auction or cur_pct is not None):
                is_high_board = "空间高标" in role or "板" in role
                if is_high_board:
                    # 高标锚定：高开 > 2% 且站稳 VWAP 均价线（竞价阶段只需高开 > 2%）
                    above_vwap = True if (cur_px is None or vwap_val is None or vwap_val <= 0) else (cur_px >= vwap_val * 0.996)
                    if open_pct > 2.0 and above_vwap:
                        rule_matched = True
                        verdict_tag = "竞价达标·强承接"
                    elif open_pct <= -3.0:
                        rule_matched = False
                        verdict_tag = "低开核按钮·放弃"
                    else:
                        rule_matched = False
                        verdict_tag = "竞价弱于预期"
                else:
                    # 趋势容量中军：不大幅低开破位且未失守均线
                    if open_pct >= -1.5 and (cur_pct is None or cur_pct >= -2.0):
                        rule_matched = True
                        verdict_tag = "趋势承接达标"
                    else:
                        rule_matched = False
                        verdict_tag = "承接走弱·观察"

                if rule_matched:
                    matched_cnt += 1

            if open_pct is not None:
                open_vals.append(open_pct)
            if high_pct is not None:
                high_vals.append(high_pct)
            if cur_pct is not None:
                cur_vals.append(cur_pct)

            items.append(
                {
                    "symbol": sym,
                    "name": str(w.get("name") or (q.name if q else sym)),
                    "theme": normalize_theme_name(str(w.get("theme") or "")),
                    "role": role,
                    "prev_close": round(float(w.get("price") or (q.prev_close if q else 0.0)), 3),
                    "prev_pct_chg": round(float(w.get("pct_chg") or 0.0), 2),
                    "anchor_rule": anchor_rule,
                    "open_pct": open_pct,
                    "auction_0925_pct": auc_pct,
                    "high_pct": high_pct,
                    "current_price": cur_px,
                    "current_pct": cur_pct,
                    "vwap": vwap_val,
                    "rule_matched": rule_matched,
                    "verdict_tag": verdict_tag,
                }
            )

        tracked_n = len(cur_vals) if cur_vals else len(open_vals)
        win_base = cur_vals if cur_vals else open_vals
        win_cnt = sum(1 for v in win_base if v > 0)

        return {
            "source_trade_date": prev_snap.trade_date,
            "total_count": len(items),
            "tracked_count": tracked_n,
            "matched_count": matched_cnt,
            "win_rate_pct": round(win_cnt / len(win_base) * 100.0, 1) if win_base else 0.0,
            "avg_open_pct": round(sum(open_vals) / len(open_vals), 2) if open_vals else 0.0,
            "avg_high_pct": round(sum(high_vals) / len(high_vals), 2) if high_vals else 0.0,
            "avg_current_pct": round(sum(cur_vals) / len(cur_vals), 2) if cur_vals else 0.0,
            "items": items,
        }

    async def get_pre_market_plan(
        self, trade_date_str: str | None = None, now: datetime | None = None
    ) -> dict[str, Any]:
        """聚合 08:45–09:25 盘前作战图四宫格：隔夜全球映射 + 持仓/自选隔夜公告 + 昨日观察池实时兑现 + 开盘基调（OPT-25）。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        target_td = (
            trade_date_str.strip()
            if trade_date_str and trade_date_str.strip()
            else dt_now.date().isoformat()
        )
        is_td_today = trading_calendar.is_trading_day(dt_now.date())
        is_pre_window = is_td_today and time(8, 30) <= dt_now.time() <= time(9, 30)

        # 1. 隔夜全球跨市场映射（A50 / 金龙 HXC / SOX / 恒科 / 汇率 / 商品）
        macro_data: dict[str, Any] = {}
        if self._macro is not None:
            try:
                macro_data = await self._macro.get_macro_overview()
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"盘前作战图拉取宏观映射降级: {exc}")

        global_anchors = list(macro_data.get("global_anchors") or [])
        mapping_hints = list(macro_data.get("mapping_hints") or [])
        if not mapping_hints:
            mapping_hints = ["隔夜外盘数据拉取中或暂平稳，开盘以竞价承接与主线量能为准"]

        # 2. 持仓与自选股隔夜正式公告红黄灯扫描（近 3 个自然日）
        async with self._db.session() as sess:
            pf_rows = (await sess.execute(select(PortfolioPosition))).scalars().all()
            wl_rows = (await sess.execute(select(WatchlistItem))).scalars().all()

        symbol_source_tag: dict[str, str] = {}
        symbol_name_hint: dict[str, str] = {}
        for p in pf_rows:
            symbol_source_tag[p.symbol] = "持仓"
            if p.name:
                symbol_name_hint[p.symbol] = p.name
        for w in wl_rows:
            if w.symbol not in symbol_source_tag:
                symbol_source_tag[w.symbol] = "自选"
            if w.name and w.symbol not in symbol_name_hint:
                symbol_name_hint[w.symbol] = w.name

        scan_syms = list(symbol_source_tag.keys())[:24]
        cutoff_date = (dt_now.date() - timedelta(days=3)).isoformat()
        ann_items: list[dict[str, Any]] = []
        seen_ann_ids: set[str] = set()

        if scan_syms:
            # 优先读取 SQLite 已有近期公告
            async with self._db.session() as sess:
                db_anns = (
                    await sess.execute(
                        select(CorporateAnnouncement)
                        .where(
                            CorporateAnnouncement.symbol.in_(scan_syms),
                            CorporateAnnouncement.publish_date >= cutoff_date,
                        )
                        .order_by(CorporateAnnouncement.publish_date.desc())
                        .limit(40)
                    )
                ).scalars().all()
            for a in db_anns:
                if a.ann_id in seen_ann_ids:
                    continue
                seen_ann_ids.add(a.ann_id)
                ann_items.append(
                    {
                        "ann_id": a.ann_id,
                        "symbol": a.symbol,
                        "name": a.name or symbol_name_hint.get(a.symbol, a.symbol),
                        "source_tag": symbol_source_tag.get(a.symbol, "自选"),
                        "title": a.title,
                        "category": a.category,
                        "risk_level": a.risk_level,
                        "publish_date": a.publish_date,
                        "url": a.url,
                    }
                )

            # 对本地库尚无近期记录的前 8 只核心持仓/自选实时扫描巨潮最新公告
            covered_syms = {x["symbol"] for x in ann_items}
            need_fetch = [s for s in scan_syms if s not in covered_syms][:8]
            if need_fetch and self._risk is not None:
                sem = asyncio.Semaphore(4)

                async def _scan_one(sym: str) -> list[dict[str, Any]]:
                    async with sem:
                        try:
                            rows, _ = await asyncio.wait_for(
                                self._risk.fetch_cninfo_announcements(sym, limit=4),
                                timeout=2.5,
                            )
                            return rows
                        except Exception:  # noqa: BLE001
                            return []

                fetched_batches = await asyncio.gather(*[_scan_one(s) for s in need_fetch])
                for batch in fetched_batches:
                    for a in batch:
                        aid = str(a.get("ann_id") or "")
                        pub_d = str(a.get("publish_date") or "")[:10]
                        if not aid or aid in seen_ann_ids or (pub_d and pub_d < cutoff_date):
                            continue
                        seen_ann_ids.add(aid)
                        sym = str(a.get("symbol") or "")
                        ann_items.append(
                            {
                                "ann_id": aid,
                                "symbol": sym,
                                "name": str(a.get("name") or symbol_name_hint.get(sym, sym)),
                                "source_tag": symbol_source_tag.get(sym, "自选"),
                                "title": str(a.get("title") or ""),
                                "category": str(a.get("category") or "常规公告"),
                                "risk_level": str(a.get("risk_level") or "green"),
                                "publish_date": pub_d,
                                "url": str(a.get("url") or ""),
                            }
                        )

        level_rank = {"red": 0, "yellow": 1, "green": 2}
        ann_items.sort(
            key=lambda x: (
                level_rank.get(x["risk_level"], 2),
                0 if x["source_tag"] == "持仓" else 1,
                x["publish_date"],
            )
        )
        # 仅保留高关注公告（全部红黄灯 + 最新若干绿灯）
        red_cnt = sum(1 for x in ann_items if x["risk_level"] == "red")
        yellow_cnt = sum(1 for x in ann_items if x["risk_level"] == "yellow")

        # 3. 昨日复盘观察池实时竞价/盘中兑现追踪
        prev_watch = await self._evaluate_prev_watch_pool_realization(
            target_td=target_td,
            dt_now=dt_now,
        )

        # 4. 综合生成今日开盘策略基调
        a50 = next((x for x in global_anchors if x.get("code") == "hf_CHA50CFD"), None)
        hxc = next((x for x in global_anchors if x.get("code") in ("gb_hxc", "100.HXC")), None)
        a50_pct = float(a50["pct_chg"]) if a50 else 0.0
        hxc_pct = float(hxc["pct_chg"]) if hxc else 0.0
        ext_score = a50_pct * 1.5 + hxc_pct * 0.6
        bullets: list[str] = []

        if red_cnt > 0:
            bullets.append(f"持仓/自选检测到 {red_cnt} 条隔夜红灯高危公告（减持/立案/问询/退市），开盘优先核查规避！")
        elif yellow_cnt > 0:
            bullets.append(f"持仓/自选检测到 {yellow_cnt} 条隔夜黄灯关注公告，注意开盘波动。")
        else:
            bullets.append("持仓与自选股近 3 日未见红黄灯重大利空公告，持仓安全垫正常。")

        if prev_watch["total_count"] > 0:
            if prev_watch["tracked_count"] > 0:
                bullets.append(
                    f"昨日观察池 ({prev_watch['source_trade_date']}) 共 {prev_watch['total_count']} 只，"
                    f"当前达标 {prev_watch['matched_count']} 只，均开 {prev_watch['avg_open_pct']:+.2f}% / 胜率 {prev_watch['win_rate_pct']:.0f}%。"
                )
            else:
                bullets.append(
                    f"上一交易日 ({prev_watch['source_trade_date']}) 复盘观察池共 {prev_watch['total_count']} 只，"
                    "待下个交易日 09:25 集合竞价定盘后自动核验达标率。"
                )
        else:
            bullets.append("暂未归档上一交易日复盘观察池，可在 15:30 盘后定价交易结束后进入每日复盘自动固化次日锚定池。")

        if macro_data.get("im_basis_warning"):
            bullets.append(str(macro_data["im_basis_warning"]))

        if red_cnt > 0 or ext_score <= -1.2 or (prev_watch["tracked_count"] >= 3 and prev_watch["avg_open_pct"] <= -1.5):
            tone_level = "cautious"
            tone_label = "谨慎防守开局"
            tone_headline = "外盘承压或持仓/高标竞价反馈偏弱，09:25–09:45 严禁盲目追高，优先处理持仓风险与观察承接。"
        elif ext_score >= 0.8 and (prev_watch["tracked_count"] == 0 or prev_watch["avg_open_pct"] >= 0.5):
            tone_level = "offensive"
            tone_label = "偏暖主线进攻"
            tone_headline = "外盘映射偏暖且高标竞价承接良性，围绕主线前排与 20cm/中军联动择强切入，仍需以 09:25 真实量比确认。"
        else:
            tone_level = "neutral"
            tone_label = "结构分化择优"
            tone_headline = "隔夜外盘与竞价整体中性分化，重点观察昨日观察池 09:25 达标率与主线前排封单强度，去弱留强。"

        # 5. P1 机构联席晨报融合（全球宏观四象限/TIPS/VIX + 最新 Macro IC 共识 + 72h 事件风险护栏 + 6 层资金共振）
        institutional_brief: dict[str, Any] | None = None
        if self._fusion is not None:
            try:
                gm_snap, ic_cons, ev_guard, cl_res = await asyncio.gather(
                    self._fusion.get_global_macro_snapshot_fast(),
                    self._fusion.get_latest_macro_ic_consensus(),
                    self._fusion.get_event_risk_guard(now=dt_now),
                    self._fusion.get_cross_layer_resonance(),
                )
                gm_banner = (gm_snap or {}).get("banner") or {}
                gm_rates = ((gm_snap or {}).get("rates") or {}).get("us10y_decomposition") or {}
                gm_rc = ((gm_snap or {}).get("cycle_risk") or {}).get("recession_credit_radar") or {}
                institutional_brief = {
                    "global_macro": {
                        "quadrant": gm_banner.get("cycle_quadrant_label") or "",
                        "dollar_smile": gm_banner.get("dollar_smile_label") or "",
                        "open_rai_score": gm_banner.get("open_rai_score"),
                        "real_10y_tips": gm_rates.get("real_10y_tips"),
                        "vix": gm_rc.get("vix"),
                        "yen_carry_score": gm_banner.get("yen_carry_score"),
                        "black_swan_count": len((gm_snap or {}).get("black_swan_alerts") or []),
                    },
                    "latest_macro_ic": ic_cons,
                    "event_risk_guard": ev_guard,
                    "cross_layer_resonance": {
                        "composite_score": cl_res.get("composite_score"),
                        "regime_label": cl_res.get("regime_label"),
                        "headline": cl_res.get("headline"),
                        "divergences": (cl_res.get("divergences") or [])[:2],
                        "layers": [
                            {
                                "short_name": x.get("short_name"),
                                "score": x.get("score"),
                                "stance": x.get("stance"),
                                "key_value": x.get("key_value"),
                                "available": x.get("available"),
                            }
                            for x in (cl_res.get("layers") or [])
                        ],
                    },
                }
                if ev_guard.get("level") == "high_alert":
                    bullets.append(
                        f"事件护栏触发（建议仓位折扣 -{ev_guard.get('position_penalty_pct', 0)}%）："
                        + "；".join((ev_guard.get("reasons") or [])[:2])
                    )
                    if tone_level == "offensive":
                        tone_level = "neutral"
                        tone_label = "事件窗口控仓择优"
                if cl_res.get("divergences"):
                    top_div = cl_res["divergences"][0]
                    bullets.append(f"六层资金共振提示【{top_div['title']}】：{top_div['action']}")
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"盘前作战图机构联席晨报融合降级: {exc}")

        return {
            "data_status": "live" if (global_anchors or prev_watch["total_count"] > 0 or scan_syms) else "partial",
            "as_of": (
                dt_now.strftime("%Y-%m-%d %H:%M:%S")
                if is_pre_window or trading_calendar.is_market_live(dt_now)
                else f"{trading_calendar.effective_data_trading_day(dt_now).isoformat()} 收盘"
            ),
            "trade_date": target_td,
            "session": trading_calendar.get_session(dt_now).value,
            "is_pre_market_window": is_pre_window,
            "global_mapping": {
                "global_anchors": global_anchors,
                "mapping_hints": mapping_hints,
                "stock_bond_seesaw": macro_data.get("stock_bond_seesaw"),
                "im_basis_warning": str(macro_data.get("im_basis_warning") or ""),
            },
            "overnight_announcements": {
                "scanned_symbols": len(scan_syms),
                "red_count": red_cnt,
                "yellow_count": yellow_cnt,
                "items": ann_items[:20],
            },
            "prev_watch_pool": prev_watch,
            "opening_tone": {
                "level": tone_level,
                "label": tone_label,
                "headline": tone_headline,
                "bullets": bullets,
            },
            "institutional_brief": institutional_brief,
        }

    async def _upsert_review_snapshot(
        self, trade_date_str: str, summary_obj: dict[str, Any], watch_pool: list[dict[str, Any]]
    ) -> None:
        summary_txt = json.dumps(summary_obj, ensure_ascii=False)
        watch_txt = json.dumps(watch_pool, ensure_ascii=False)
        async with self._review_write_lock, self._db.session() as sess:
            snap = await sess.scalar(
                select(DailyReviewSnapshot).where(DailyReviewSnapshot.trade_date == trade_date_str)
            )
            if snap is None:
                sess.add(
                    DailyReviewSnapshot(
                        trade_date=trade_date_str,
                        summary_json=summary_txt,
                        watch_pool_json=watch_txt,
                        updated_at=datetime.now(UTC),
                    )
                )
            else:
                snap.summary_json = summary_txt
                snap.watch_pool_json = watch_txt
                snap.updated_at = datetime.now(UTC)

    @staticmethod
    def _compute_journal_attribution(entries: list[TradeJournalEntry]) -> dict[str, Any]:
        """统计个人交易错题本按标签与方向的真实胜率、平均盈亏与累计贡献（OPT-21）。"""
        closed = [e for e in entries if e.pnl_pct is not None]
        if not closed:
            return {
                "total_records": len(entries),
                "closed_trades": 0,
                "win_rate": 0.0,
                "avg_pnl_pct": 0.0,
                "by_tag": [],
            }
        wins = [e for e in closed if (e.pnl_pct or 0.0) > 0]
        tag_buckets: dict[str, list[float]] = {}
        for e in closed:
            tag_buckets.setdefault(e.mistake_tag or "未分类", []).append(float(e.pnl_pct or 0.0))

        by_tag = []
        for tag, vals in tag_buckets.items():
            w_cnt = sum(1 for v in vals if v > 0)
            by_tag.append(
                {
                    "tag": tag,
                    "count": len(vals),
                    "win_rate": round(w_cnt / len(vals) * 100.0, 1),
                    "avg_pnl_pct": round(sum(vals) / len(vals), 2),
                    "cum_pnl_pct": round(sum(vals), 2),
                }
            )
        by_tag.sort(key=lambda x: x["cum_pnl_pct"])
        return {
            "total_records": len(entries),
            "closed_trades": len(closed),
            "win_rate": round(len(wins) / len(closed) * 100.0, 1),
            "avg_pnl_pct": round(sum(float(e.pnl_pct or 0.0) for e in closed) / len(closed), 2),
            "by_tag": by_tag,
        }

    async def save_review_note(
        self,
        trade_date_str: str,
        user_note: str | None = None,
        ai_summary: str | None = None,
    ) -> dict[str, Any]:
        """保存个人复盘笔记与 AI 复盘总结（仅更新传入的非 None 字段，防止流式 AI 覆盖最新用户笔记）。"""
        async with self._review_write_lock, self._db.session() as sess:
            snap = await sess.scalar(
                select(DailyReviewSnapshot).where(DailyReviewSnapshot.trade_date == trade_date_str)
            )
            if snap is None:
                snap = DailyReviewSnapshot(
                    trade_date=trade_date_str,
                    user_note=user_note or "",
                    ai_summary=ai_summary or "",
                    updated_at=datetime.now(UTC),
                )
                sess.add(snap)
            else:
                if user_note is not None:
                    snap.user_note = user_note
                if ai_summary is not None:
                    snap.ai_summary = ai_summary
                snap.updated_at = datetime.now(UTC)
        return {"saved": True, "trade_date": trade_date_str}

    async def add_journal_entry(self, payload: dict[str, Any]) -> dict[str, Any]:
        """新增一条个人交易日志或错题本记录。"""
        raw_sym = str(payload.get("symbol") or "").strip()
        std_sym = ""
        if raw_sym:
            try:
                std_sym = normalize_symbol(raw_sym).standard
            except ValueError:
                std_sym = raw_sym.upper()

        name_map, _ = await self._get_name_industry_maps()
        name = str(payload.get("name") or "").strip() or name_map.get(std_sym, std_sym)
        trade_date_str = str(
            payload.get("trade_date") or trading_calendar.last_trading_day().isoformat()
        )

        async with self._db.session() as sess:
            entry = TradeJournalEntry(
                trade_date=trade_date_str,
                symbol=std_sym,
                name=name,
                direction=str(payload.get("direction") or "observe"),
                mistake_tag=str(payload.get("mistake_tag") or "严守纪律"),
                pnl_pct=float(payload["pnl_pct"])
                if payload.get("pnl_pct") not in (None, "")
                else None,
                reflection=str(payload.get("reflection") or "").strip(),
                next_plan=str(payload.get("next_plan") or "").strip(),
            )
            sess.add(entry)
            await sess.flush()
            return {"id": entry.id, "trade_date": entry.trade_date, "symbol": entry.symbol}

    async def delete_journal_entry(self, entry_id: int) -> bool:
        """删除指定交易日志。"""
        async with self._db.session() as sess:
            res = await sess.execute(
                delete(TradeJournalEntry).where(TradeJournalEntry.id == entry_id)
            )
            return (res.rowcount or 0) > 0

    async def push_review_notification(
        self,
        web_base_url: str,
        *,
        trade_date: str | None = None,
        include_notes: bool = False,
    ) -> list[dict[str, Any]]:
        """推送指定交易日复盘；仅在明确选择时包含该日个人笔记。"""
        review = await self.get_daily_review(trade_date)
        sent = review["sentiment"]
        liq = review["liquidity"]
        sh = next((i for i in review["indices"] if i["symbol"] == "000001.SH"), None)
        top_sec = review["top_sectors"][0] if review["top_sectors"] else None

        md_lines = [
            f"- **情绪阶段**：{sent['stage']}（{sent['score']} 分）· 仓位建议：{sent['position_advice']}",
            f"- **涨跌停生态**：涨停 {sent['limit_up_count']} 家 / 跌停 {sent['limit_down_count']} 家 · 最高 {sent['max_continuous_board']} 板 · 炸板率 {sent['broken_board_rate']}%",
        ]
        if top_sec:
            md_lines.append(
                f"- **主力主攻方向**：{top_sec['theme']}（净流入 {top_sec['main_net_inflow'] / 1e8:+.2f} 亿，领涨：{top_sec['leader_name']}）"
            )
        if review["next_day_watch_pool"]:
            anchors = "、".join(
                f"{w['name']}({w['role']})" for w in review["next_day_watch_pool"][:3]
            )
            md_lines.append(f"- **次日锚定观察**：{anchors}")
        if include_notes and review["user_note"]:
            md_lines.append(f"\n**个人复盘笔记**：\n{review['user_note'][:300]}")

        payload = NotificationPayload(
            topic="review.daily",
            priority=NotifyPriority.P1,
            title=f"AlphaPulse 每日复盘简报 ({review['trade_date']})",
            summary=f"短线情绪处于【{sent['stage']}】，预计全天成交 {liq['predicted_full_day_amount'] / 1e8:.0f} 亿。",
            metrics=[
                MetricItem(
                    label="上证指数",
                    value=f"{sh['price']:.2f} ({sh['pct_chg']:+.2f}%)" if sh else "—",
                    trend="up" if (sh and sh["pct_chg"] >= 0) else "down",
                ),
                MetricItem(
                    label="情绪温度",
                    value=f"{sent['score']} · {sent['stage']}",
                    trend="up"
                    if sent["score"] >= 55
                    else ("down" if sent["score"] < 35 else "warn"),
                ),
                MetricItem(
                    label="连板高度 / 晋级",
                    value=f"{sent['max_continuous_board']}板 ({sent['promotion_rate']}%)",
                    trend="up",
                ),
                MetricItem(
                    label="预计全天量能",
                    value=f"{liq['predicted_full_day_amount'] / 1e8:.0f}亿 ({liq['vs_baseline_pct']:+.1f}%)",
                    trend="up" if liq["vs_baseline_pct"] >= 0 else "down",
                ),
            ],
            markdown_body="\n".join(md_lines),
            tags=[sent["stage"], "每日复盘"],
            action_url=f"{web_base_url.rstrip('/')}/review",
            action_label="打开每日复盘工作台",
        )
        return await self._notifier.dispatch(payload)

    # =========================================================================
    # 真实数据子通道与严密量化算法（Zero-Fake 核心实现）
    # =========================================================================
    async def _get_real_turnover_baselines(self) -> tuple[float, float]:
        """从 DuckDB 指数日线获取三市真实昨日总成交额与近 5 日平均总成交额（OPT-06）。"""
        cached = await self._cache.get("short_term:turnover_baselines")
        if cached is not None:
            return cached

        syms = ["000001.SH", "399001.SZ", "899050.BJ"]
        date_sums: dict[str, float] = {}
        date_markets: dict[str, set[str]] = {}
        today_iso = date.today().isoformat()

        for sym in syms:
            df = self._lake.get_daily_bars(sym, limit=10, is_index=True)
            # 自愈检查：若历史缓存中存在旧版点位估算导致的异常巨量 (>5万亿/单指数) 或全零成交额，自动强制重拉校准
            amts_raw = [float(x or 0.0) for x in df["amount"].to_list()] if not df.is_empty() else []
            has_corrupt_amt = (
                not df.is_empty()
                and (
                    any(x > 5_000_000_000_000.0 for x in amts_raw)
                    or (sym in ("000001.SH", "399001.SZ") and sum(1 for x in amts_raw if x > 0) < 3)
                )
            )
            if (df.is_empty() or has_corrupt_amt) and self._market_sync is not None:
                try:
                    df, _ = await self._market_sync.ensure_daily_bars(
                        sym, lookback_days=30, limit=10, force_refresh=has_corrupt_amt
                    )
                except Exception:  # noqa: BLE001
                    pass
            if not df.is_empty():
                for r in df.to_dicts():
                    d_str = str(r["trade_date"])[:10]
                    amt_val = float(r.get("amount") or 0.0)
                    if amt_val <= 0 or amt_val > 5_000_000_000_000.0:
                        continue
                    if d_str < today_iso or not trading_calendar.is_market_live():
                        date_sums[d_str] = date_sums.get(d_str, 0.0) + amt_val
                        date_markets.setdefault(d_str, set()).add(sym)

        # DATA-FIX-03：仅保留沪深两市主指数同时有效且合计成交额 >= 3000 亿元的完整交易日，杜绝单市场/零成交脏日拉低 5 日均量
        complete_dates = sorted(
            d
            for d, mkts in date_markets.items()
            if {"000001.SH", "399001.SZ"}.issubset(mkts) and date_sums.get(d, 0.0) >= 300_000_000_000.0
        )
        # 若本地缺少至少 2 个完整两市有效交易日，强制刷新沪深主指数日线重算基准
        if len(complete_dates) < 2 and self._market_sync is not None:
            for idx_sym in ("000001.SH", "399001.SZ"):
                try:
                    df_ref, _ = await self._market_sync.ensure_daily_bars(
                        idx_sym, lookback_days=30, limit=10, force_refresh=True
                    )
                    if not df_ref.is_empty():
                        for r in df_ref.to_dicts():
                            d_str = str(r["trade_date"])[:10]
                            amt_val = float(r.get("amount") or 0.0)
                            if amt_val <= 0 or amt_val > 5_000_000_000_000.0:
                                continue
                            if d_str < today_iso or not trading_calendar.is_market_live():
                                if idx_sym not in date_markets.get(d_str, set()):
                                    date_sums[d_str] = date_sums.get(d_str, 0.0) + amt_val
                                    date_markets.setdefault(d_str, set()).add(idx_sym)
                except Exception:  # noqa: BLE001
                    pass
            complete_dates = sorted(
                d
                for d, mkts in date_markets.items()
                if {"000001.SH", "399001.SZ"}.issubset(mkts) and date_sums.get(d, 0.0) >= 300_000_000_000.0
            )
        sorted_dates = complete_dates if complete_dates else [
            d for d in sorted(date_sums.keys()) if date_sums.get(d, 0.0) >= 300_000_000_000.0
        ]
        eff_td_iso = trading_calendar.effective_data_trading_day().isoformat()
        # 严格取小于当前有效交易日 (eff_td_iso) 的上一已完成交易日与近 5 日均值，杜绝盘前/未落湖时错取前天 T-2
        prior_dates = [d for d in sorted_dates if d < eff_td_iso]
        if prior_dates:
            prev_amt = date_sums[prior_dates[-1]]
            recent5 = [date_sums[d] for d in prior_dates[-5:]]
            ma5_amt = sum(recent5) / len(recent5)
            res = (prev_amt, ma5_amt)
            await self._cache.set("short_term:turnover_baselines", res, ttl_seconds=300.0)
            return res

        if not sorted_dates:
            return 0.0, 0.0

        prev_amt = date_sums[sorted_dates[-1]]
        recent5 = [date_sums[d] for d in sorted_dates[-5:]]
        ma5_amt = sum(recent5) / len(recent5)
        res = (prev_amt, ma5_amt)
        await self._cache.set("short_term:turnover_baselines", res, ttl_seconds=300.0)
        return res

    @staticmethod
    def _calc_intraday_volume_curve_ratio() -> float:
        """按 A 股真实 15 分钟分段 U 型累计成交经验分布曲线计算当前已成交权重（OPT-06）。"""
        now = datetime.now(CN_TZ)
        session = trading_calendar.get_session(now)
        if session not in (MarketSession.MORNING, MarketSession.LUNCH_BREAK, MarketSession.AFTERNOON):
            return 1.0
        if session == MarketSession.LUNCH_BREAK:
            return 0.575

        # 关键时间节点累计成交占比锚点 (经过开盘分钟数 -> 累计成交权重)
        knots = [
            (0, 0.03),
            (15, 0.145),   # 09:45
            (30, 0.245),   # 10:00
            (60, 0.385),   # 10:30
            (90, 0.488),   # 11:00
            (120, 0.575),  # 11:30
            (150, 0.668),  # 13:30
            (180, 0.758),  # 14:00
            (210, 0.862),  # 14:30
            (240, 1.000),  # 15:00
        ]
        t = now.time()
        elapsed_min = (
            max(1, (t.hour * 60 + t.minute) - (9 * 60 + 30))
            if t < time(11, 30)
            else 120 + max(1, (t.hour * 60 + t.minute) - (13 * 60))
        )
        elapsed_min = min(240, elapsed_min)
        for i in range(1, len(knots)):
            m0, w0 = knots[i - 1]
            m1, w1 = knots[i]
            if elapsed_min <= m1:
                ratio = (elapsed_min - m0) / max(1, m1 - m0)
                return round(w0 + (w1 - w0) * ratio, 4)
        return 1.0

    async def _fetch_real_capital_flows(
        self, ind_map: dict[str, str]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], str, str]:
        """拉取东财多节点高速直连 / 新浪真实板块与个股主力资金流，并检测量价背离（OPT-03 单飞并发保护）。"""
        cached = await self._cache.get("short_term:real_capital_flows")
        if cached is not None:
            return cached

        async with self._cap_flow_lock:
            cached = await self._cache.get("short_term:real_capital_flows")
            if cached is not None:
                return cached
            return await self._fetch_real_capital_flows_unlocked(ind_map)

    async def _fetch_real_capital_flows_unlocked(
        self, ind_map: dict[str, str]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], str, str]:

        sector_flows: list[dict[str, Any]] = []
        stock_flows: list[dict[str, Any]] = []
        sec_src = "unavailable"
        stk_src = "unavailable"

        # 通道 1（首选 · ~60ms）：新浪 MoneyFlow 免反爬 JSON 与 东财多节点直连互为异构双活
        get_prov = getattr(self._router, "get_provider", None)
        em_prov = get_prov("eastmoney") if callable(get_prov) else None
        sina_prov = get_prov("sina") if callable(get_prov) else None

        if em_prov is not None and hasattr(em_prov, "fetch_capital_flows_fast"):
            try:
                sector_flows, stock_flows = await asyncio.wait_for(
                    em_prov.fetch_capital_flows_fast(ind_map), timeout=3.5
                )
                if sector_flows:
                    sec_src = "eastmoney_direct_sector"
                if stock_flows:
                    stk_src = "eastmoney_direct_individual"
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"东财高速直连资金流降级新浪双活源: {exc}")

        if (not sector_flows or not stock_flows) and sina_prov is not None and hasattr(sina_prov, "fetch_capital_flows_fast"):
            try:
                s_sec, s_stk = await asyncio.wait_for(
                    sina_prov.fetch_capital_flows_fast(ind_map), timeout=3.5
                )
                if not sector_flows and s_sec:
                    sector_flows = s_sec
                    sec_src = "sina_moneyflow_sector"
                if not stock_flows and s_stk:
                    stock_flows = s_stk
                    stk_src = "sina_moneyflow_individual"
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"新浪高速资金流双活源降级: {exc}")

        # 通道 2（备源）：仅当首选直连未返回行业资金流且处于完整 DataRouter 环境时，短超时回退东财行业接口
        if not sector_flows and em_prov is not None:
            def _sync_sector_fallback() -> list[dict[str, Any]]:
                import akshare as ak

                df_em = ak.stock_fund_flow_sector_rank_em(indicator="今日", sector_type="行业资金流")
                if df_em is None or df_em.empty:
                    return []
                rows_em: list[dict[str, Any]] = []
                for r in df_em.to_dict(orient="records"):
                    net_val = _to_num(r.get("今日主力净流入-净额"))
                    ratio_val = _to_num(r.get("今日主力净流入-净占比"))
                    rows_em.append(
                        {
                            "theme": str(r.get("名称") or ""),
                            "avg_pct_chg": round(_to_num(r.get("今日涨跌幅")), 2),
                            "main_net_inflow": round(net_val, 2),
                            "main_net_ratio": round(ratio_val, 2),
                            "total_amount": round(abs(net_val) / max(0.01, abs(ratio_val) / 100.0), 2)
                            if ratio_val != 0
                            else 0.0,
                            "leader_name": str(r.get("今日主力净流入最大股") or "—"),
                            "leader_pct": round(_to_num(r.get("今日涨跌幅")), 2),
                        }
                    )
                rows_em.sort(key=lambda x: x["main_net_inflow"], reverse=True)
                return rows_em

            try:
                sector_flows = await asyncio.wait_for(
                    asyncio.to_thread(_sync_sector_fallback), timeout=3.5
                )
                if sector_flows:
                    sec_src = "eastmoney_sector_flow"
            except Exception:  # noqa: BLE001
                pass

        # 若全部上游瞬时不可达但存在容灾宽限期内的上次真实快照，平滑回退热快照避免空白或超时
        if not sector_flows and not stock_flows:
            stale_bundle = await self._cache.get_stale("short_term:real_capital_flows")
            if stale_bundle is not None:
                return stale_bundle

        if stock_flows:
            trade_dt = trading_calendar.effective_data_trading_day()
            try:
                self._lake.upsert_capital_flows(
                    [
                        {
                            "symbol": s["symbol"],
                            "trade_date": trade_dt,
                            "name": s["name"],
                            "pct_chg": s["pct_chg"],
                            "main_net": s["main_net_inflow"],
                            "main_net_ratio": s["main_net_ratio"],
                            "super_large_net": s["super_large_net"],
                            "large_net": s["large_net"],
                            "mid_net": s.get("mid_net", 0.0),
                            "small_net": s["retail_net"],
                        }
                        for s in stock_flows[:500]
                    ]
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"持久化个股主力资金流跳过: {exc}")

        stock_flows.sort(key=lambda x: x["main_net_inflow"], reverse=True)
        inflow_top = [x for x in stock_flows if x["main_net_inflow"] > 0][:20]
        outflow_top = sorted(
            [x for x in stock_flows if x["main_net_inflow"] < 0],
            key=lambda x: x["main_net_inflow"],
        )[:20]
        divergences = sorted(
            [x for x in stock_flows if x.get("divergence_tag")],
            key=lambda x: abs(x["main_net_inflow"]),
            reverse=True,
        )[:15]

        status = (
            "live"
            if (sector_flows or stock_flows) and trading_calendar.is_market_live()
            else ("cached" if (sector_flows or stock_flows) else "unavailable")
        )
        combined_src = f"{sec_src}+{stk_src}"
        bundle = (sector_flows, inflow_top, outflow_top, divergences, status, combined_src)
        if status != "unavailable":
            ttl = 25.0 if trading_calendar.is_market_live() else 300.0
            await self._cache.set(
                "short_term:real_capital_flows", bundle, ttl_seconds=ttl, stale_ttl_seconds=900.0
            )
        return bundle

    async def _fetch_real_post_northbound_macro(self, market_turnover: float) -> dict[str, Any]:
        """获取沪深交易所真实两融余额、陆股通成交占比与实时离岸人民币汇率（OPT-06）。"""
        cached = await self._cache.get("short_term:real_macro_nb")
        if cached is not None:
            return cached

        def _sync_margin_and_hsgt() -> dict[str, Any]:
            import akshare as ak

            margin_bal_yi: float | None = None
            margin_buy_yi: float | None = None
            margin_dt = ""
            hsgt_share: float | None = None

            try:
                # DATA-FIX-09：扩大拉取窗口并按信用交易日期升序排序后再取最新行（AKShare 上交所两融默认倒序返回！）
                start_s = (date.today() - timedelta(days=30)).strftime("%Y%m%d")
                end_s = date.today().strftime("%Y%m%d")
                df_sh = ak.stock_margin_sse(start_date=start_s, end_date=end_s)
                if df_sh is not None and not df_sh.empty:
                    if "信用交易日期" in df_sh.columns:
                        df_sh = df_sh.sort_values(by="信用交易日期", ascending=True)
                    last_sh = df_sh.iloc[-1]
                    sh_bal = _to_num(last_sh.get("融资融券余额")) / 1e8
                    sh_buy = _to_num(last_sh.get("融资买入额")) / 1e8
                    raw_dt = str(last_sh.get("信用交易日期") or "").replace("-", "")[:8]
                    margin_dt = f"{raw_dt[:4]}-{raw_dt[4:6]}-{raw_dt[6:8]}" if len(raw_dt) == 8 else raw_dt

                    sz_bal = 0.0
                    sz_buy = 0.0
                    if len(raw_dt) == 8:
                        try:
                            df_sz = ak.stock_margin_szse(date=raw_dt)
                            if df_sz is not None and not df_sz.empty:
                                raw_sz_bal = _to_num(df_sz.iloc[0].get("融资融券余额"))
                                raw_sz_buy = _to_num(df_sz.iloc[0].get("融资买入额"))
                                sz_bal = raw_sz_bal / 1e8 if raw_sz_bal > 1e6 else raw_sz_bal
                                sz_buy = raw_sz_buy / 1e8 if raw_sz_buy > 1e6 else raw_sz_buy
                        except Exception:  # noqa: BLE001
                            pass
                    margin_bal_yi = round(sh_bal + sz_bal, 1) if sh_bal > 0 else None
                    margin_buy_yi = round(sh_buy + sz_buy, 1) if sh_buy > 0 else None
            except Exception:  # noqa: BLE001
                pass

            try:
                df_hsgt = ak.stock_hsgt_fund_flow_summary_em()
                if df_hsgt is not None and not df_hsgt.empty:
                    nb_rows = df_hsgt[df_hsgt["资金方向"].astype(str).str.contains("北向")]
                    nb_amt_yi = sum(_to_num(r.get("成交总额")) for r in nb_rows.to_dict(orient="records"))
                    if nb_amt_yi > 0 and market_turnover > 0:
                        hsgt_share = round((nb_amt_yi * 1e8) / market_turnover * 100.0, 2)
            except Exception:  # noqa: BLE001
                pass

            return {
                "margin_balance_yi": margin_bal_yi,
                "margin_net_buy_yi": margin_buy_yi,
                "margin_as_of": margin_dt,
                "hsgt_share_pct": hsgt_share,
            }

        async def _fetch_fx() -> str:
            try:
                client = shared_http_pool.get_client()
                resp = await client.get(
                    "https://hq.sinajs.cn/list=fx_susdcnh",
                    headers={"Referer": "https://finance.sina.com.cn"},
                    timeout=httpx.Timeout(2.5, connect=1.5),
                )
                txt = resp.content.decode("gbk", errors="ignore")
                if '"' in txt:
                    fields = txt.split('"', 2)[1].split(",")
                    for candidate in (fields[1] if len(fields) > 1 else "", fields[8] if len(fields) > 8 else ""):
                        val = _to_num(candidate)
                        if 5.5 < val < 9.5:
                            return f"{val:.4f}"
                resp_t = await client.get(
                    "https://qt.gtimg.cn/q=whUSDCNH",
                    headers={"Referer": "https://gu.qq.com/"},
                    timeout=httpx.Timeout(2.5, connect=1.5),
                )
                parts = resp_t.content.decode("gbk", errors="ignore").split("~")
                if len(parts) > 3 and 5.5 < _to_num(parts[3]) < 9.5:
                    return f"{_to_num(parts[3]):.4f}"
            except Exception:  # noqa: BLE001
                pass
            return "—"

        get_prov = getattr(self._router, "get_provider", None)
        has_live_providers = callable(get_prov) and get_prov("eastmoney") is not None
        if not has_live_providers:
            out_offline = {
                "margin_balance_yi": None,
                "margin_net_buy_yi": None,
                "margin_as_of": "",
                "hsgt_share_pct": None,
                "usd_cnh": "—",
                "status": "partial",
            }
            return out_offline

        m_res, fx_str = await asyncio.gather(
            asyncio.wait_for(asyncio.to_thread(_sync_margin_and_hsgt), timeout=4.0),
            _fetch_fx(),
            return_exceptions=True,
        )
        m_dict = m_res if isinstance(m_res, dict) else {}
        fx_val = fx_str if isinstance(fx_str, str) else "—"
        out = {
            "margin_balance_yi": m_dict.get("margin_balance_yi"),
            "margin_net_buy_yi": m_dict.get("margin_net_buy_yi"),
            "margin_as_of": m_dict.get("margin_as_of") or "",
            "hsgt_share_pct": m_dict.get("hsgt_share_pct"),
            "usd_cnh": fx_val,
            "status": "live" if m_dict.get("margin_balance_yi") else "partial",
        }
        await self._cache.set("short_term:real_macro_nb", out, ttl_seconds=600.0, stale_ttl_seconds=7200.0)
        return out

    async def _try_fetch_akshare_four_pools(self, ind_map: dict[str, str]) -> dict[str, Any]:
        """并发拉取东财真实涨停池、炸板池、跌停池与昨日涨停今日表现（OPT-05 优先异步直连 ~80ms）。"""
        cached = await self._cache.get("short_term:ak_four_pools")
        if cached is not None:
            return cached

        trade_str = trading_calendar.effective_data_trading_day().strftime("%Y%m%d")

        # 首选通道：通过 EastmoneyDirectProvider 异步并发直连 push2ex 四池（~80ms 零阻塞）
        get_prov = getattr(self._router, "get_provider", None)
        em_prov = get_prov("eastmoney") if callable(get_prov) else None
        if em_prov is not None and hasattr(em_prov, "fetch_four_pools_fast"):
            try:
                fast_res = await asyncio.wait_for(
                    em_prov.fetch_four_pools_fast(trade_str, ind_map), timeout=4.0
                )
                if fast_res["limit_up"] or fast_res["prev_limit_up"]:
                    ak_ttl = 30.0 if trading_calendar.is_market_live() else 300.0
                    await self._cache.set(
                        "short_term:ak_four_pools", fast_res, ttl_seconds=ak_ttl, stale_ttl_seconds=900.0
                    )
                    return fast_res
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"东财高速直连四池降级备源: {exc}")

        if em_prov is None:
            return {
                "limit_up": [],
                "broken": [],
                "limit_down": [],
                "prev_limit_up": [],
                "prev_board_counts": {},
            }

        def _sync_all() -> dict[str, Any]:
            import akshare as ak

            lu_list: list[dict[str, Any]] = []
            zb_list: list[dict[str, Any]] = []
            dt_list: list[dict[str, Any]] = []
            prev_list: list[dict[str, Any]] = []
            prev_board_counts: dict[int, int] = {}

            try:
                df_zt = ak.stock_zt_pool_em(date=trade_str)
                if df_zt is not None and not df_zt.empty:
                    for r in df_zt.to_dict(orient="records"):
                        code = str(r.get("代码") or "").strip().zfill(6)
                        if not code:
                            continue
                        try:
                            std = normalize_symbol(code).standard
                        except ValueError:
                            continue
                        raw_ft = str(r.get("首次封板时间") or "093000").zfill(6)
                        ft_fmt = f"{raw_ft[:2]}:{raw_ft[2:4]}:{raw_ft[4:6]}"
                        lu_list.append(
                            {
                                "symbol": std,
                                "name": str(r.get("名称") or std),
                                "theme": str(r.get("所属行业") or ind_map.get(std, "涨停标的")),
                                "price": _to_num(r.get("最新价")),
                                "pct_chg": round(_to_num(r.get("涨跌幅")), 2),
                                "continuous_boards": int(_to_num(r.get("连板数")) or 1),
                                "first_seal_time": ft_fmt,
                                "last_seal_time": ft_fmt,
                                "broken_count": int(_to_num(r.get("炸板次数"))),
                                "seal_amount": _to_num(r.get("封板资金")),
                                "turnover_rate": round(_to_num(r.get("换手率")), 2),
                                "amount": _to_num(r.get("成交额")),
                            }
                        )
                    lu_list.sort(key=lambda x: (x["continuous_boards"], x["seal_amount"]), reverse=True)
            except Exception:  # noqa: BLE001
                pass

            try:
                df_zb = ak.stock_zt_pool_zbgc_em(date=trade_str)
                if df_zb is not None and not df_zb.empty:
                    for r in df_zb.to_dict(orient="records"):
                        code = str(r.get("代码") or "").strip().zfill(6)
                        if not code:
                            continue
                        try:
                            std = normalize_symbol(code).standard
                        except ValueError:
                            continue
                        pct = round(_to_num(r.get("涨跌幅")), 2)
                        lim_pct = get_limit_pct(std, str(r.get("名称") or "")) * 100.0
                        zb_list.append(
                            {
                                "symbol": std,
                                "name": str(r.get("名称") or std),
                                "theme": str(r.get("所属行业") or ind_map.get(std, "炸板股")),
                                "price": _to_num(r.get("最新价")),
                                "pct_chg": pct,
                                "high_pct": round(lim_pct, 2),
                                "pullback_pct": round(max(0.0, lim_pct - pct), 2),
                                "turnover_rate": round(_to_num(r.get("换手率")), 2),
                                "amount": _to_num(r.get("成交额")),
                            }
                        )
            except Exception:  # noqa: BLE001
                pass

            try:
                df_dt = ak.stock_zt_pool_dtgc_em(date=trade_str)
                if df_dt is not None and not df_dt.empty:
                    for r in df_dt.to_dict(orient="records"):
                        code = str(r.get("代码") or "").strip().zfill(6)
                        if not code:
                            continue
                        try:
                            std = normalize_symbol(code).standard
                        except ValueError:
                            continue
                        dt_list.append(
                            {
                                "symbol": std,
                                "name": str(r.get("名称") or std),
                                "theme": str(r.get("所属行业") or ind_map.get(std, "跌停股")),
                                "price": _to_num(r.get("最新价")),
                                "pct_chg": round(_to_num(r.get("涨跌幅")), 2),
                                "pullback_pct": 0.0,
                                "turnover_rate": round(_to_num(r.get("换手率")), 2),
                                "amount": _to_num(r.get("成交额")),
                            }
                        )
            except Exception:  # noqa: BLE001
                pass

            try:
                df_prev = ak.stock_zt_pool_previous_em(date=trade_str)
                if df_prev is not None and not df_prev.empty:
                    for r in df_prev.to_dict(orient="records"):
                        code = str(r.get("代码") or "").strip().zfill(6)
                        if not code:
                            continue
                        try:
                            std = normalize_symbol(code).standard
                        except ValueError:
                            continue
                        y_boards = int(_to_num(r.get("昨日连板数")) or 1)
                        prev_board_counts[y_boards] = prev_board_counts.get(y_boards, 0) + 1
                        cur_pct = round(_to_num(r.get("涨跌幅")), 2)
                        open_pct = round(_to_num(r.get("开盘涨幅") or r.get("涨跌幅")), 2)
                        prev_list.append(
                            {
                                "symbol": std,
                                "name": str(r.get("名称") or std),
                                "theme": str(r.get("所属行业") or ind_map.get(std, "昨涨停")),
                                "open_premium_pct": open_pct,
                                "current_pct": cur_pct,
                                "price": _to_num(r.get("最新价")),
                                "amount": _to_num(r.get("成交额")),
                                "prev_boards": y_boards,
                            }
                        )
                    prev_list.sort(key=lambda x: x["current_pct"], reverse=True)
            except Exception:  # noqa: BLE001
                pass

            return {
                "limit_up": lu_list,
                "broken": zb_list,
                "limit_down": dt_list,
                "prev_limit_up": prev_list,
                "prev_board_counts": prev_board_counts,
            }

        try:
            res = await asyncio.wait_for(asyncio.to_thread(_sync_all), timeout=6.0)
            if res["limit_up"] or res["prev_limit_up"]:
                await self._cache.set("short_term:ak_four_pools", res, ttl_seconds=45.0)
            return res
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"东财四池并发拉取跳过: {exc}")
            return {
                "limit_up": [],
                "broken": [],
                "limit_down": [],
                "prev_limit_up": [],
                "prev_board_counts": {},
            }

    async def _try_fetch_akshare_lhb(
        self, ind_map: dict[str, str]
    ) -> tuple[list[dict[str, Any]], str]:
        """拉取东财最近已披露交易日真实龙虎榜明细（OPT-05，绝不伪造假游资席位）。"""
        cached = await self._cache.get("short_term:real_lhb")
        if cached is not None:
            return cached

        def _sync_lhb() -> tuple[list[dict[str, Any]], str]:
            import akshare as ak

            start_s = (date.today() - timedelta(days=7)).strftime("%Y%m%d")
            end_s = date.today().strftime("%Y%m%d")
            df = ak.stock_lhb_detail_em(start_date=start_s, end_date=end_s)
            if df is None or df.empty:
                return [], ""

            # 取最近一个已披露榜单交易日
            df["日期_str"] = df["上榜日"].astype(str).str.slice(0, 10)
            latest_dt = str(df["日期_str"].max())
            sub = df[df["日期_str"] == latest_dt]

            seen: set[str] = set()
            items: list[dict[str, Any]] = []
            for r in sub.to_dict(orient="records"):
                code = str(r.get("代码") or "").strip().zfill(6)
                if not code:
                    continue
                try:
                    std = normalize_symbol(code).standard
                except ValueError:
                    continue
                if std in seen:
                    continue
                seen.add(std)
                buy_amt = _to_num(r.get("龙虎榜买入额"))
                sell_amt = _to_num(r.get("龙虎榜卖出额"))
                net_amt = _to_num(r.get("龙虎榜净买额")) or (buy_amt - sell_amt)
                reason = str(r.get("上榜原因") or "异常波动上榜")
                tag = "净买主导" if net_amt > 2e7 else ("净卖兑现" if net_amt < -2e7 else "多空均衡")
                items.append(
                    {
                        "symbol": std,
                        "name": str(r.get("名称") or std),
                        "theme": ind_map.get(std, "龙虎榜"),
                        "price": _to_num(r.get("收盘价")),
                        "pct_chg": round(_to_num(r.get("涨跌幅")), 2),
                        "reason": f"{reason} ({latest_dt})",
                        "buy_amount": buy_amt,
                        "sell_amount": sell_amt,
                        "net_amount": net_amt,
                        "top_seats": [f"上榜日 {latest_dt}", reason[:18]],
                        "seat_tag": tag,
                        "summary": f"龙虎榜净买额 {net_amt / 1e8:+.2f} 亿 · 占总成交 {_to_num(r.get('净买额占总成交比')):.1f}%",
                    }
                )
            items.sort(key=lambda x: abs(x["net_amount"]), reverse=True)
            return items[:20], latest_dt

        get_prov = getattr(self._router, "get_provider", None)
        if not (callable(get_prov) and get_prov("eastmoney") is not None):
            return [], ""

        try:
            res = await asyncio.wait_for(asyncio.to_thread(_sync_lhb), timeout=4.5)
            if res[0]:
                await self._cache.set(
                    "short_term:real_lhb", res, ttl_seconds=300.0, stale_ttl_seconds=3600.0
                )
            return res
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"真实龙虎榜拉取暂空: {exc}")
            stale = await self._cache.get_stale("short_term:real_lhb")
            return stale if stale is not None else ([], "")

    async def _compute_regulatory_redlines(
        self, limit_up_pool: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """按沪深交易所严重异常波动官方公式为全部 >=2 连板股 100% 覆盖测算 10日/30日偏离红线（FIX-03）。"""
        high_boards = [x for x in limit_up_pool if int(x.get("continuous_boards") or 1) >= 2]
        if not high_boards:
            return []

        cache_key = "short_term:reg_redline:" + ",".join(x["symbol"] for x in high_boards[:16])
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        # 1. 预拉取所涉及的基准指数近 45 交易日收盘序列（按 trade_date 映射，并融合盘中实时指数价）
        eff_td = trading_calendar.effective_data_trading_day()
        eff_td_str = eff_td.isoformat()
        prev_td_str = trading_calendar.previous_trading_day(eff_td).isoformat()

        bench_syms = sorted({get_regulatory_benchmark(x["symbol"]) for x in high_boards})
        live_bench_px: dict[str, float] = {}
        if bench_syms:
            try:
                b_quotes, _ = await self._router.fetch_spot_quotes(bench_syms)
                for bq in b_quotes:
                    if bq.price and bq.price > 0:
                        live_bench_px[bq.symbol] = float(bq.price)
            except Exception:  # noqa: BLE001
                pass

        bench_maps: dict[str, dict[str, float]] = {}
        bench_dates_sorted: dict[str, list[str]] = {}
        for b_sym in bench_syms:
            b_df = self._lake.get_daily_bars(b_sym, limit=45, is_index=True, adjust="none")
            if (b_df.is_empty() or len(b_df) < 12) and self._market_sync is not None:
                try:
                    b_df, _ = await self._market_sync.ensure_daily_bars(b_sym, lookback_days=75, limit=45)
                except Exception:  # noqa: BLE001
                    pass
            if not b_df.is_empty():
                b_map = {
                    str(r["trade_date"])[:10]: float(r["close"])
                    for r in b_df.select(["trade_date", "close"]).to_dicts()
                    if r.get("close") is not None and float(r["close"]) > 0
                }
                if b_map:
                    b_latest_dt = max(b_map.keys())
                    if b_sym in live_bench_px and b_latest_dt >= prev_td_str:
                        b_map[eff_td_str] = live_bench_px[b_sym]
                    bench_maps[b_sym] = b_map
                    bench_dates_sorted[b_sym] = sorted(b_map.keys())

        # 2. 单次 DuckDB 批量查询全部连板股日线，本地不足 12 根时并发调用 ensure_daily_bars 补齐
        hb_syms = [x["symbol"] for x in high_boards if normalize_symbol(x["symbol"]).board != MarketBoard.BSE]
        batch_dfs = self._lake.get_daily_bars_batch(hb_syms, limit_per_symbol=45) if hb_syms else {}
        missing_syms = [s for s in hb_syms if s not in batch_dfs or len(batch_dfs[s]) < 12]
        if missing_syms and self._market_sync is not None:
            sem = asyncio.Semaphore(8)

            async def _fill_bar(sym_fill: str) -> tuple[str, Any]:
                async with sem:
                    try:
                        df_new, _ = await asyncio.wait_for(
                            self._market_sync.ensure_daily_bars(sym_fill, lookback_days=75, limit=45),
                            timeout=5.0,
                        )
                        return sym_fill, df_new
                    except Exception:  # noqa: BLE001
                        return sym_fill, batch_dfs.get(sym_fill)

            filled_pairs = await asyncio.gather(*[_fill_bar(s) for s in missing_syms])
            for s_k, df_v in filled_pairs:
                if df_v is not None and not df_v.is_empty():
                    batch_dfs[s_k] = df_v

        def _lookup_bench_close(b_sym_k: str, target_dt: str) -> float | None:
            b_map_k = bench_maps.get(b_sym_k)
            b_dts_k = bench_dates_sorted.get(b_sym_k)
            if not b_map_k or not b_dts_k:
                return None
            if target_dt in b_map_k:
                return b_map_k[target_dt]
            pos = bisect_right(b_dts_k, target_dt) - 1
            if pos >= 0:
                return b_map_k[b_dts_k[pos]]
            return b_map_k[b_dts_k[0]]

        watch_items: list[dict[str, Any]] = []
        for item in high_boards:
            sym = item["symbol"]
            norm = normalize_symbol(sym)
            if norm.board == MarketBoard.BSE:
                continue
            b_sym = get_regulatory_benchmark(sym)
            b_dts = bench_dates_sorted.get(b_sym) or []
            s_df = batch_dfs.get(sym)
            if s_df is None or s_df.is_empty() or len(s_df) < 2 or len(b_dts) < 2:
                continue

            stk_map = {
                str(r["trade_date"])[:10]: float(r["close"])
                for r in s_df.select(["trade_date", "close"]).to_dicts()
                if r.get("close") is not None and float(r["close"]) > 0
            }
            if len(stk_map) < 2:
                continue

            s_latest_dt = max(stk_map.keys())
            b_latest_dt = b_dts[-1]
            cur_p_input = float(item.get("price") or 0.0)
            # 当本地 K 线已覆盖至昨收且处于当日交易/盘后时段，将当日实时价融合为末点
            if max(s_latest_dt, b_latest_dt) >= prev_td_str and cur_p_input > 0:
                cur_dt = eff_td_str
                stk_map[cur_dt] = cur_p_input
            else:
                cur_dt = s_latest_dt
                if cur_p_input > 0:
                    stk_map[cur_dt] = cur_p_input

            stk_dates = sorted(stk_map.keys())
            cur_p = stk_map[cur_dt]
            # 10 个交易日累计涨幅基准日为前第 10 个交易日收盘价（含今日共 11 点时取 [-11]）
            base10_dt = stk_dates[-11] if len(stk_dates) >= 11 else stk_dates[0]
            p_base10 = stk_map[base10_dt]
            i_cur = _lookup_bench_close(b_sym, cur_dt)
            i_base10 = _lookup_bench_close(b_sym, base10_dt)
            if i_cur is None or i_base10 is None or i_base10 <= 0 or p_base10 <= 0:
                continue

            idx_ret10 = i_cur / i_base10 - 1.0
            stk_ret10 = cur_p / p_base10 - 1.0
            dev_10d = round((stk_ret10 - idx_ret10) * 100.0, 2)
            # 触发 10 日 +100% 偏离的精确临界股价：P_trigger = P_base10 * (1 + 1.00 + idx_ret10)
            trigger_10d = round(p_base10 * (2.0 + idx_ret10), 2)

            dev_30d = 0.0
            base30_dt: str | None = None
            if len(stk_dates) >= 31:
                base30_dt = stk_dates[-31]
            elif len(stk_dates) >= 12:
                base30_dt = stk_dates[0]
            if base30_dt is not None:
                p_base30 = stk_map[base30_dt]
                i_base30 = _lookup_bench_close(b_sym, base30_dt)
                if p_base30 > 0 and i_base30 is not None and i_base30 > 0:
                    idx_ret30 = i_cur / i_base30 - 1.0
                    stk_ret30 = cur_p / p_base30 - 1.0
                    dev_30d = round((stk_ret30 - idx_ret30) * 100.0, 2)

            lim_pct = get_limit_pct(sym, item["name"])
            next_lu_price = round(cur_p * (1.0 + lim_pct), 2)
            room_10d = max(0.0, round(100.0 - dev_10d, 2))

            if dev_10d >= 98.0 or dev_30d >= 198.0:
                alert_label = "已触严重异动红线"
                severity = "red"
            elif next_lu_price >= trigger_10d or dev_30d >= 175.0:
                alert_label = "明日涨停触红线"
                severity = "yellow"
            else:
                alert_label = f"余{room_10d:.0f}%偏离空间"
                severity = "green"

            watch_items.append(
                {
                    "symbol": sym,
                    "name": item["name"],
                    "continuous_boards": item["continuous_boards"],
                    "price": cur_p,
                    "benchmark": b_sym,
                    "dev_10d_pct": dev_10d,
                    "dev_30d_pct": dev_30d,
                    "room_to_100_pct": room_10d,
                    "trigger_price_10d": trigger_10d,
                    "alert_label": alert_label,
                    "severity": severity,
                }
            )

        watch_items.sort(key=lambda x: x["dev_10d_pct"], reverse=True)
        await self._cache.set(cache_key, watch_items, ttl_seconds=60.0)
        return watch_items

    async def _load_prev_trading_day_limit_ups(
        self, ind_map: dict[str, str] | None = None
    ) -> dict[str, dict[str, Any]]:
        """从 SQLite 读取上一交易日已固化涨停名单；若缺日则自动通过东财历史池回补（FIX-03）。"""
        eff_td = trading_calendar.effective_data_trading_day()
        expected_prev_td = trading_calendar.previous_trading_day(eff_td)
        eff_str = eff_td.isoformat()
        expected_prev_str = expected_prev_td.isoformat()

        async with self._db.session() as sess:
            prev_dt = await sess.scalar(
                select(LimitUpDailyRecord.trade_date)
                .where(
                    LimitUpDailyRecord.trade_date < eff_str,
                    LimitUpDailyRecord.pool_type == "limit_up",
                )
                .order_by(LimitUpDailyRecord.trade_date.desc())
                .limit(1)
            )

        # FIX-03：若缺失上一交易日（例如跳过某交易日未启动软件），自动通过东财历史池回补该日涨停/炸板/跌停池
        if prev_dt != expected_prev_str:
            backfill_flag = f"short_term:backfill_attempted:{expected_prev_str}"
            if not await self._cache.get(backfill_flag):
                await self._cache.set(backfill_flag, True, ttl_seconds=600.0)
                get_prov = getattr(self._router, "get_provider", None)
                em_prov = get_prov("eastmoney") if callable(get_prov) else None
                if em_prov is not None and hasattr(em_prov, "fetch_four_pools_fast"):
                    try:
                        hist_res = await asyncio.wait_for(
                            em_prov.fetch_four_pools_fast(
                                expected_prev_td.strftime("%Y%m%d"), ind_map or {}
                            ),
                            timeout=4.0,
                        )
                        if hist_res.get("limit_up"):
                            await self._persist_limit_records_for_date(
                                expected_prev_str,
                                hist_res["limit_up"],
                                hist_res.get("broken") or [],
                                hist_res.get("limit_down") or [],
                            )
                            prev_dt = expected_prev_str
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"自动回补 {expected_prev_str} 涨停池跳过: {exc}")

        if not prev_dt:
            return {}

        async with self._db.session() as sess:
            rows = (
                await sess.execute(
                    select(LimitUpDailyRecord).where(
                        LimitUpDailyRecord.trade_date == prev_dt,
                        LimitUpDailyRecord.pool_type == "limit_up",
                    )
                )
            ).scalars().all()
        return {
            r.symbol: {
                "symbol": r.symbol,
                "name": r.name,
                "theme": r.theme,
                "continuous_boards": r.continuous_boards,
                "price": r.price,
                "amount": r.amount,
                "turnover_rate": r.turnover_rate,
            }
            for r in rows
        }

    async def _persist_limit_records_for_date(
        self,
        td_str: str,
        limit_up: list[dict[str, Any]],
        broken: list[dict[str, Any]],
        limit_down: list[dict[str, Any]],
    ) -> None:
        """幂等写入指定交易日的涨停/炸板/跌停池至 SQLite `limit_up_daily_records`。"""
        async with self._db.session() as sess:
            await sess.execute(
                delete(LimitUpDailyRecord).where(LimitUpDailyRecord.trade_date == td_str)
            )
            seen_keys: set[tuple[str, str]] = set()
            for r in limit_up:
                k = (r["symbol"], "limit_up")
                if k in seen_keys:
                    continue
                seen_keys.add(k)
                sess.add(
                    LimitUpDailyRecord(
                        trade_date=td_str,
                        symbol=r["symbol"],
                        name=r["name"],
                        theme=r.get("theme") or "",
                        pool_type="limit_up",
                        continuous_boards=int(r.get("continuous_boards") or 1),
                        first_seal_time=str(r.get("first_seal_time") or ""),
                        seal_amount=float(r.get("seal_amount") or 0.0),
                        price=float(r.get("price") or 0.0),
                        pct_chg=float(r.get("pct_chg") or 0.0),
                        turnover_rate=float(r.get("turnover_rate") or 0.0),
                        amount=float(r.get("amount") or 0.0),
                        dev_10d_pct=r.get("dev_10d_pct"),
                        dev_30d_pct=r.get("dev_30d_pct"),
                    )
                )
            for r in broken[:80]:
                k = (r["symbol"], "broken")
                if k in seen_keys:
                    continue
                seen_keys.add(k)
                sess.add(
                    LimitUpDailyRecord(
                        trade_date=td_str,
                        symbol=r["symbol"],
                        name=r["name"],
                        theme=r.get("theme") or "",
                        pool_type="broken",
                        continuous_boards=0,
                        first_seal_time=str(r.get("first_seal_time") or ""),
                        price=float(r.get("price") or 0.0),
                        pct_chg=float(r.get("pct_chg") or 0.0),
                        turnover_rate=float(r.get("turnover_rate") or 0.0),
                        amount=float(r.get("amount") or 0.0),
                    )
                )
            for r in limit_down[:80]:
                k = (r["symbol"], "limit_down")
                if k in seen_keys:
                    continue
                seen_keys.add(k)
                sess.add(
                    LimitUpDailyRecord(
                        trade_date=td_str,
                        symbol=r["symbol"],
                        name=r["name"],
                        theme=r.get("theme") or "",
                        pool_type="limit_down",
                        continuous_boards=0,
                        first_seal_time=str(r.get("first_seal_time") or ""),
                        price=float(r.get("price") or 0.0),
                        pct_chg=float(r.get("pct_chg") or 0.0),
                        turnover_rate=float(r.get("turnover_rate") or 0.0),
                        amount=float(r.get("amount") or 0.0),
                    )
                )

    async def _persist_today_limit_records(
        self,
        limit_up: list[dict[str, Any]],
        broken: list[dict[str, Any]],
        limit_down: list[dict[str, Any]],
    ) -> None:
        """幂等固化当日真实涨停/炸板/跌停记录至 SQLite `limit_up_daily_records`（OPT-05 & FIX-03）。"""
        if not limit_up and not broken and not limit_down:
            return
        td_str = trading_calendar.effective_data_trading_day().isoformat()
        cache_flag = f"short_term:lu_persisted:{td_str}:{len(limit_up)}"
        if await self._cache.get(cache_flag):
            return
        await self._persist_limit_records_for_date(td_str, limit_up, broken, limit_down)
        await self._cache.set(cache_flag, True, ttl_seconds=120.0)

    def _persist_and_load_real_sentiment_history(
        self,
        today_score: float,
        today_stage: str,
        zt_cnt: int,
        dt_cnt: int,
        broken_rate: float,
        max_board: int,
        prev_zt_premium: float,
        promo_rate: float,
        up_ratio: float,
        total_amt_yi: float,
        sh_pct: float,
    ) -> list[dict[str, Any]]:
        """持久化并返回真实每日情绪记录（v5.1 严守零污染守卫：拒写空池全零行与盘前未开盘行，且不降级已终盘记录）。"""
        eff_td = trading_calendar.effective_data_trading_day()
        session = trading_calendar.get_session()
        is_pre_open = session in (
            MarketSession.PRE_MARKET,
            MarketSession.AUCTION_CANCEL,
            MarketSession.AUCTION_LOCKED,
            MarketSession.AUCTION_MATCH,
        )
        is_empty_pool = zt_cnt == 0 and dt_cnt == 0 and max_board == 0
        is_final = trading_calendar.is_post_close_of_day()
        write_source = "live_eod" if is_final else "live_intraday"

        should_write = (not is_empty_pool) and (not is_pre_open)
        if should_write:
            existing = self._lake.get_sentiment_by_date(eff_td)
            existing_src = str((existing or {}).get("source") or "legacy")
            # 已由官方四池或盘后终盘核验的记录，绝不被盘中未终盘快照覆盖降级
            if existing is not None and existing_src in ("official_eod", "live_eod") and not is_final:
                should_write = False

        if should_write:
            final_sh_pct = round(sh_pct, 2)
            final_amt_yi = round(total_amt_yi, 2)
            # 当实时指数快照瞬时缺失时，自动回补 DuckDB 指数日线真实涨跌与三市成交额
            if final_sh_pct == 0.0 or final_amt_yi <= 0.0:
                sh_df = self._lake.get_daily_bars(
                    "000001.SH", limit=3, end_date=eff_td, is_index=True, adjust="none"
                )
                if not sh_df.is_empty():
                    last_r = sh_df.to_dicts()[-1]
                    if str(last_r.get("trade_date", ""))[:10] == eff_td.isoformat():
                        if final_sh_pct == 0.0:
                            final_sh_pct = round(float(last_r.get("pct_chg") or 0.0), 2)
                        if final_amt_yi <= 0.0:
                            with self._lake._lock:
                                amt_row = self._lake.conn.execute(
                                    """
                                    SELECT SUM(amount) / 1e8 FROM index_daily_bars
                                    WHERE symbol IN ('000001.SH', '399001.SZ', '899050.BJ')
                                      AND trade_date = ?
                                    """,
                                    [eff_td],
                                ).fetchone()
                                if amt_row and amt_row[0]:
                                    final_amt_yi = round(float(amt_row[0]), 2)

            self._lake.upsert_sentiment_daily(
                [
                    {
                        "trade_date": eff_td,
                        "score": today_score,
                        "stage": today_stage,
                        "limit_up_count": zt_cnt,
                        "limit_down_count": dt_cnt,
                        "broken_board_rate": broken_rate,
                        "max_continuous": max_board,
                        "prev_zt_premium": prev_zt_premium,
                        "promotion_rate": promo_rate,
                        "up_ratio": up_ratio,
                        "total_amount_yi": final_amt_yi,
                        "index_pct_chg": final_sh_pct,
                        "source": write_source,
                    }
                ]
            )

        raw_hist = self._lake.get_sentiment_history(limit=60)
        return [r for r in raw_hist if not is_corrupt_sentiment_row(r)]

    @staticmethod
    def _classify_sentiment_stage(
        score: float, broken_rate: float, prev_zt_premium: float, max_board: int
    ) -> tuple[str, str, str]:
        if score < 28.0:
            return (
                "冰点期",
                "建议轻仓或空仓试错（≤ 20%）",
                "亏钱效应集中释放，耐心等待空间压制解除后的首板破局先锋",
            )
        if score < 44.0:
            if prev_zt_premium >= 0.0:
                return (
                    "启动试错期",
                    "适度分仓试错（20% ~ 40%）",
                    "情绪自冰点温和修复，聚焦新题材首板与 1 进 2 卡位龙头",
                )
            return (
                "退潮期",
                "严格防守控仓（≤ 20%）",
                "高位股补跌与核按钮频发，规避中高位接力与跟风后排",
            )
        if score >= 78.0:
            return (
                "高潮亢奋期",
                "持筹逢高兑现，忌新开后排（50% ~ 70%）",
                "涨停潮一致性过高，次日极易出现强分歧，仅保留主线核心前排",
            )
        if broken_rate >= 35.0 or (score >= 52.0 and prev_zt_premium < -0.5):
            return (
                "分歧期",
                "去弱留强，聚焦弱转强（40% ~ 60%）",
                "盘面炸板率抬升、高低切换加剧，观察主线核心能否分歧转一致",
            )
        if score >= 56.0 and max_board >= 3:
            return (
                "发酵主升期",
                "积极围绕主线进攻（60% ~ 80%）",
                "连板晋级顺畅、赚钱效应扩散，优先锁定主线龙头与容量中军",
            )
        return (
            "混沌轮动期",
            "中等仓位快进快出（30% ~ 50%）",
            "题材高速轮动、持续性偏弱，宜买在分歧低吸、卖在脉冲一致",
        )

    # =========================================================================
    # 同花顺·扶摇官方全市场短线真数据拉取器
    # =========================================================================
    async def _try_fetch_fuyao_auction_snapshots(
        self, symbols: list[str]
    ) -> dict[str, dict[str, Any]]:
        if self._fuyao_mcp is None or not self._fuyao_mcp.is_configured or not symbols:
            return {}
        cached = await self._cache.get("short_term:fuyao_auction_map")
        if cached is not None:
            return cached
        try:
            res = await self._fuyao_mcp.call_tool(
                "a-share",
                "get_a_share_auction_snapshot",
                {"thscodes": ",".join(symbols[:80])},
                timeout=6.0,
            )
            items = ((res.get("data") or {}).get("item")) or []
            out = {str(it.get("thscode")): it for it in items if it.get("thscode")}
            if out:
                await self._cache.set("short_term:fuyao_auction_map", out, ttl_seconds=30.0)
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"扶摇集合竞价快照跳过: {exc}")
            return {}

    async def _try_fetch_fuyao_short_term_pools(
        self, name_map: dict[str, str], ind_map: dict[str, str]
    ) -> dict[str, Any] | None:
        """并发拉取同花顺扶摇全市场涨停池、炸板池、跌停池与龙虎榜官方真数据。"""
        if self._fuyao_mcp is None or not self._fuyao_mcp.is_configured:
            return None
        cached = await self._cache.get("short_term:fuyao_pools_bundle")
        if cached is not None:
            return cached

        async def _safe(tool: str, args: dict[str, Any]) -> dict[str, Any]:
            try:
                return await self._fuyao_mcp.call_tool("a-share", tool, args, timeout=6.5)  # type: ignore[union-attr]
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"扶摇短线工具 {tool} 跳过: {exc}")
                return {}

        zt_raw, zb_raw, dt_raw, lhb_raw = await asyncio.gather(
            _safe("get_a_share_special_data_limit_up_pool", {"page": 1, "size": 100}),
            _safe("get_a_share_special_data_limit_break_pool", {"page": 1, "size": 100}),
            _safe("get_a_share_special_data_limit_down_pool", {"page": 1, "size": 100}),
            _safe("get_a_share_special_data_dragon_tiger_list", {"size": 30}),
        )

        zt_data = zt_raw.get("data") or {}
        zt_items = list(zt_data.get("item") or [])
        if not zt_items:
            return None

        # 扶摇默认按单页 100 条分页且未按连板数降序，涨停潮时并发补齐后续页（最多 6 页 / 600 只），确保连板高标与炸板率零截断
        zb_data = zb_raw.get("data") or {}
        zb_items = list(zb_data.get("item") or [])
        dt_data = dt_raw.get("data") or {}
        dt_items = list(dt_data.get("item") or [])

        zt_pages = min(6, int((zt_data.get("pagination") or {}).get("pages") or 1))
        zb_pages = min(4, int((zb_data.get("pagination") or {}).get("pages") or 1))
        dt_pages = min(3, int((dt_data.get("pagination") or {}).get("pages") or 1))
        extra_tasks: list[tuple[str, Any]] = []
        for p in range(2, zt_pages + 1):
            extra_tasks.append(("zt", _safe("get_a_share_special_data_limit_up_pool", {"page": p, "size": 100})))
        for p in range(2, zb_pages + 1):
            extra_tasks.append(("zb", _safe("get_a_share_special_data_limit_break_pool", {"page": p, "size": 100})))
        for p in range(2, dt_pages + 1):
            extra_tasks.append(("dt", _safe("get_a_share_special_data_limit_down_pool", {"page": p, "size": 100})))

        if extra_tasks:
            extra_results = await asyncio.gather(*(coro for _, coro in extra_tasks))
            for (kind, _), res in zip(extra_tasks, extra_results, strict=False):
                more = (res.get("data") or {}).get("item") or []
                if kind == "zt":
                    zt_items.extend(more)
                elif kind == "zb":
                    zb_items.extend(more)
                elif kind == "dt":
                    dt_items.extend(more)

        limit_up: list[dict[str, Any]] = []
        seen_zt: set[str] = set()
        for it in zt_items:
            sym = str(it.get("thscode") or "").strip()
            if not sym or sym in seen_zt:
                continue
            seen_zt.add(sym)
            reason = str(it.get("limit_up_reason") or ind_map.get(sym) or "涨停")
            short_theme = reason.split("+")[0][:14]
            cn_name = str(it.get("name") or "").strip() or name_map.get(sym, sym)
            raw_time = str(it.get("limit_up_time") or it.get("first_seal_time") or "09:35").strip()
            seal_ts = raw_time if len(raw_time) >= 8 else f"{raw_time}:00"
            limit_up.append(
                {
                    "symbol": sym,
                    "name": cn_name,
                    "theme": short_theme,
                    "price": float(it.get("last_price") or 0.0),
                    "pct_chg": round(float(it.get("price_change_ratio_pct") or 10.0), 2),
                    "continuous_boards": int(it.get("continue_day_cnt") or 1),
                    "first_seal_time": seal_ts,
                    "last_seal_time": seal_ts,
                    "broken_count": int(it.get("open_times") or 0),
                    "seal_amount": float(it.get("seal_money") or it.get("max_seal_money") or 0.0),
                    "turnover_rate": round(float(it.get("turnover_ratio_pct") or 0.0), 2),
                    # 严禁用 max_seal_money 冒充成交额，缺省留 0 由 _hydrate_pool 回填真实全天成交额
                    "amount": float(it.get("turnover") or 0.0),
                }
            )
        limit_up.sort(key=lambda x: (x["continuous_boards"], x["seal_amount"]), reverse=True)

        broken: list[dict[str, Any]] = []
        seen_zb: set[str] = set()
        for it in zb_items:
            sym = str(it.get("thscode") or "").strip()
            if not sym or sym in seen_zb:
                continue
            seen_zb.add(sym)
            cn_name = str(it.get("name") or "").strip() or name_map.get(sym, sym)
            pct = round(float(it.get("price_change_ratio_pct") or 0.0), 2)
            limit_pct = get_limit_pct(sym, cn_name) * 100.0
            high_pct = round(max(limit_pct, pct), 2)
            broken.append(
                {
                    "symbol": sym,
                    "name": cn_name,
                    "theme": ind_map.get(sym) or UNIVERSE_THEME_MAP.get(sym) or "A股标的",
                    "price": float(it.get("last_price") or 0.0),
                    "pct_chg": pct,
                    "high_pct": high_pct,
                    "pullback_pct": round(max(0.0, high_pct - pct), 2),
                    "first_seal_time": str(it.get("first_seal_time") or it.get("first_limit_time") or ""),
                    "broken_count": int(it.get("open_times") or 1),
                    "turnover_rate": round(float(it.get("turnover_ratio_pct") or 0.0), 2),
                    "amount": float(it.get("turnover") or 0.0),
                }
            )

        limit_down: list[dict[str, Any]] = []
        seen_dt: set[str] = set()
        for it in dt_items:
            sym = str(it.get("thscode") or "").strip()
            if not sym or sym in seen_dt:
                continue
            seen_dt.add(sym)
            cn_name = str(it.get("name") or "").strip() or name_map.get(sym, sym)
            limit_down.append(
                {
                    "symbol": sym,
                    "name": cn_name,
                    "theme": ind_map.get(sym) or UNIVERSE_THEME_MAP.get(sym) or "A股标的",
                    "price": float(it.get("last_price") or 0.0),
                    "pct_chg": round(float(it.get("price_change_ratio_pct") or -10.0), 2),
                    "pullback_pct": 0.0,
                    "first_seal_time": str(it.get("first_seal_time") or it.get("first_limit_time") or ""),
                    "broken_count": int(it.get("open_times") or 0),
                    "turnover_rate": round(float(it.get("turnover_ratio_pct") or 0.0), 2),
                    "amount": float(it.get("turnover") or 0.0),
                }
            )

        lhb_data = lhb_raw.get("data") or {}
        lhb_date = str(lhb_data.get("trade_date") or "")
        dragon_tiger: list[dict[str, Any]] = []
        by_sym_idx: dict[str, int] = {}
        for it in (lhb_data.get("stock_items") or []):
            sym = str(it.get("thscode") or "").strip()
            rng_days = int(it.get("range_days") or 1)
            if not sym:
                continue
            reason_tag = f"{rng_days}日榜"
            # 同股同日因 1日/3日等多原因上榜时合并为单卡并汇总原因，消除重复卡片与重复席位
            if sym in by_sym_idx:
                exist = dragon_tiger[by_sym_idx[sym]]
                if reason_tag not in exist["reason"]:
                    exist["reason"] = f"{exist['reason']} + {reason_tag}"
                continue
            if len(dragon_tiger) >= 18:
                break
            cn_name = str(it.get("name") or "").strip() or name_map.get(sym, sym)
            concepts = [
                str(c.get("name") or "") for c in (it.get("concept_list") or []) if c.get("name")
            ]
            buy_v = float(it.get("buy_value") or 0.0)
            sell_v = float(it.get("sell_value") or 0.0)
            net_v = float(it.get("net_value") or (buy_v - sell_v))
            hot_net = float(it.get("hot_money_net_value") or 0.0)
            seat_tag = (
                "游资主买"
                if hot_net > 20_000_000
                else "游资兑现"
                if hot_net < -20_000_000
                else "机构/合力"
                if net_v > 0
                else "多空分歧"
            )
            by_sym_idx[sym] = len(dragon_tiger)
            dragon_tiger.append(
                {
                    "symbol": sym,
                    "name": cn_name,
                    "theme": concepts[0] if concepts else ind_map.get(sym, "龙虎榜"),
                    "price": 0.0,
                    "pct_chg": round(float(it.get("change") or 0.0) * 100.0, 2),
                    "reason": f"{reason_tag}（{lhb_date}）",
                    "buy_amount": buy_v,
                    "sell_amount": sell_v,
                    "net_amount": net_v,
                    "top_seats": concepts[:3] if concepts else [f"同花顺龙虎榜 {lhb_date}"],
                    "seat_tag": seat_tag,
                    "summary": f"龙虎榜净额 {net_v / 1e8:+.2f} 亿 · 知名游资净额 {hot_net / 1e8:+.2f} 亿",
                }
            )

        bundle = {
            "limit_up": limit_up,
            "broken": broken,
            "limit_down": limit_down,
            "dragon_tiger": dragon_tiger,
            "lhb_date": lhb_date,
            "zt_total": int((zt_data.get("pagination") or {}).get("total") or len(limit_up)),
            "zb_total": int((zb_data.get("pagination") or {}).get("total") or len(broken)),
            "dt_total": int((dt_data.get("pagination") or {}).get("total") or len(limit_down)),
        }
        await self._cache.set("short_term:fuyao_pools_bundle", bundle, ttl_seconds=45.0)
        return bundle


def _to_num(val: Any) -> float:
    try:
        if val in (None, "", "-", "--"):
            return 0.0
        f = float(val)
        return 0.0 if f != f else f
    except (TypeError, ValueError):
        return 0.0


def _parse_cn_money(val: Any) -> float:
    """解析同花顺资金字段（如 '3.45亿' / '-8250.2万'）为精确人民币元。"""
    if val is None:
        return 0.0
    s = str(val).strip().replace(",", "")
    if not s or s in ("-", "--"):
        return 0.0
    mult = 1.0
    if "亿" in s:
        mult = 1e8
        s = s.replace("亿", "")
    elif "万" in s:
        mult = 1e4
        s = s.replace("万", "")
    return _to_num(s) * mult
