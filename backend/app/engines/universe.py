"""全市场 5300+ A 股实时横截面、11 档涨跌分布、黄白线剪刀差与收盘批量落湖引擎（OPT-01 & OPT-09）。

核心设计：
- 根除原有 16~32 只硬编码样本局限，自动维护 SQLite 全市场 5300+ A 股目录；
- 盘中通过腾讯 CDN 高并发批量通道（备源东财全量快照）在 ~1.2 秒内拉取全市场实时截面并缓存；
- 实时产出：11 档涨跌分布直方图、全市场涨跌幅中位数、真实涨跌停/炸板名单、上证黄白线剪刀差及主线拥挤度；
- 收盘后一键将全市场当日 OHLCV 与估值市值单事务批量写入 DuckDB 数据湖。
"""

from __future__ import annotations

import asyncio
import statistics
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from loguru import logger
from sqlalchemy import delete, select

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.core.http import shared_http_pool
from app.core.symbol import MarketBoard, calc_limit_prices, normalize_symbol, normalize_theme_name
from app.engines.market_sync import MarketSyncService
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import Security, SecurityConcept

# OPT-23：非业务宽泛噪音概念黑名单（严禁污染主线题材五维共振矩阵）
NOISE_CONCEPTS: frozenset[str] = frozenset(
    {
        "融资融券",
        "深股通",
        "沪股通",
        "富时罗素",
        "标普道琼斯",
        "标普概念",
        "转融券标的",
        "MSCI中国",
        "证金持股",
        "央企国企改革",
        "国企改革",
        "机构重仓",
        "基金重仓",
        "社保重仓",
        "HS300_",
        "中证500",
        "上证180_",
        "深成500",
        "深证100R",
        "创业板综",
        "预盈预增",
        "预亏预减",
        "昨日涨停",
        "昨日连板",
        "昨日触板",
        "昨日涨停_含一字",
        "昨日连板_含一字",
        "百元股",
        "高价股",
        "破净股",
        "ST股",
        "注册制次新股",
        "次新股",
        "标准普尔",
        "北交所概念",
        "科创板做市商",
        "送转预期",
        "股权激励",
        "含H股",
        "含B股",
        "AH股",
        "AB股",
        "超大盘",
        "大盘股",
        "中盘股",
        "小盘股",
        "低价股",
        "绩优股",
        "ST板块",
        "证金汇金",
        "国家队",
        "上证50",
        "上证380",
        "沪深300",
        "中证100",
        "中证1000",
        "中证2000",
        "深证100",
        "创业50",
        "科创50",
    }
)

_NOISE_CONCEPT_SUBSTRINGS: tuple[str, ...] = (
    "融资融券",
    "深股通",
    "沪股通",
    "富时罗素",
    "标普",
    "MSCI",
    "转融券",
    "重仓",
    "昨日涨停",
    "昨日连板",
    "昨日触板",
    "HS300",
    "沪深300",
    "中证500",
    "中证1000",
    "中证2000",
    "上证50",
    "上证180",
    "上证380",
    "深成500",
    "深证100",
    "含H股",
    "含B股",
    "超大盘",
    "百元股",
    "高价股",
    "低价股",
    "绩优股",
    "破净",
    "预盈",
    "预亏",
)

# 离线/网络降级兜底：A 股核心跨行业炒作主线种子映射（真实产业链龙头，绝非噪音标签）
CURATED_CONCEPT_SEEDS: list[tuple[str, str, list[str]]] = [
    ("BK_HW_ASCEND", "华为算力", ["000158.SZ", "002261.SZ", "603019.SH", "000977.SZ", "300418.SZ"]),
    ("BK_CPO_OPTIC", "CPO光模块", ["300308.SZ", "300502.SZ", "300394.SZ", "601138.SH", "002281.SZ"]),
    ("BK_ROBOT", "人形机器人", ["002050.SZ", "603728.SH", "688017.SH", "002472.SZ", "300124.SZ"]),
    ("BK_LOW_ALT", "低空经济", ["000099.SZ", "002085.SZ", "002313.SZ", "300045.SZ", "600893.SH"]),
    ("BK_SEMI_CN", "国产半导体", ["688981.SH", "688256.SH", "002371.SZ", "600584.SH", "688012.SH"]),
    ("BK_SOLID_BAT", "固态电池", ["300750.SZ", "002594.SZ", "603659.SH", "002074.SZ", "300014.SZ"]),
    ("BK_AI_APP", "AI应用", ["002230.SZ", "300418.SZ", "300033.SZ", "300059.SZ", "688111.SH"]),
    ("BK_SPACE", "商业航天", ["600118.SH", "600879.SH", "002151.SZ", "600150.SH", "300045.SZ"]),
]


def is_noise_concept(concept_name: str) -> bool:
    """判断题材/概念标签是否属于应剔除的宽泛非业务噪音标签（OPT-23）。"""
    clean = str(concept_name or "").strip()
    if not clean or len(clean) <= 1:
        return True
    if clean in NOISE_CONCEPTS:
        return True
    upper = clean.upper()
    return any(sub.upper() in upper for sub in _NOISE_CONCEPT_SUBSTRINGS)

HISTOGRAM_BUCKETS: list[str] = [
    "涨停",
    ">7%",
    "5~7%",
    "3~5%",
    "0~3%",
    "平盘",
    "0~-3%",
    "-3~-5%",
    "-5~-7%",
    "<-7%",
    "跌停",
]


@dataclass(slots=True)
class SnapshotFrame:
    """全市场单帧紧凑行情切片（RING-01，单帧约 <600KB，环形缓存 24 帧）。"""

    ts: float
    wall_time: str
    trade_date: str
    prices: dict[str, float]
    pcts: dict[str, float]
    volumes: dict[str, float]
    amounts: dict[str, float]
    highs: dict[str, float]
    lows: dict[str, float]
    prev_closes: dict[str, float]
    opens: dict[str, float]
    bid1_vols: dict[str, float]
    bid1_prices: dict[str, float]
    circ_mvs: dict[str, float]
    names: dict[str, str]


@dataclass(slots=True)
class StockMicroMetrics:
    """单只股票实时盘中微结构指标（RING-01，支持属性与字典下标双读取）。"""

    symbol: str
    vwap: float
    dist_vwap_pct: float
    above_vwap_ratio: float
    ret_1m: float
    ret_3m: float
    ret_5m: float
    amt_3m: float
    vol_burst_3m: float
    drawdown_from_high_pct: float
    rebound_from_low_pct: float
    is_at_limit_up: bool
    seal_amount: float
    seal_to_amount_pct: float
    seal_to_circ_pct: float
    seal_delta_1m_pct: float
    first_seal_time: str = ""
    broken_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


def compute_adaptive_vwap(
    price: float, volume: float, amount: float, low: float, high: float
) -> float:
    """计算实时分时均价线 VWAP 并执行 10 倍量纲偏差自适应校准（RING-01）。"""
    if volume <= 0 or amount <= 0:
        return round(price, 4)

    raw_vwap = amount / volume
    lo_ref = low if low > 0 else price
    hi_ref = high if (high > 0 and high >= lo_ref) else price
    lo_bound = lo_ref * 0.98
    hi_bound = hi_ref * 1.02

    if lo_bound <= raw_vwap <= hi_bound:
        return round(raw_vwap, 4)

    # 单位错位校准（如个别上游 volume 为“手”未乘 100，或 amount 为万元）
    for scale in (100.0, 0.01, 10000.0, 0.0001):
        cand = amount / (volume * scale)
        if lo_bound <= cand <= hi_bound:
            return round(cand, 4)

    # 极端异常偏离时绝不强行钳位到当日最低价/最高价冒充均价（防止共振条出现 +7% 假 VWAP 偏离），回退为现价避免失真
    return round(price, 4)


def _elapsed_trading_minutes(wall_time: str) -> float:
    """由 HH:MM:SS 计算当前处于 A 股连续竞价累计已开盘分钟数（09:30 起算，扣除午休 90 分钟）。"""
    try:
        parts = wall_time.split(":")
        hh, mm = int(parts[0]), int(parts[1])
        ss = int(parts[2]) if len(parts) >= 3 else 0
    except (ValueError, IndexError):
        return 0.0
    total_min = hh * 60.0 + mm + ss / 60.0
    if total_min < 9 * 60 + 30:
        return 0.0
    if total_min <= 11 * 60 + 30:
        return max(1.0, total_min - (9 * 60 + 30))
    if total_min < 13 * 60:
        return 120.0
    if total_min <= 15 * 60:
        return 120.0 + (total_min - 13 * 60)
    return 240.0


class MarketUniverseEngine:
    """全市场 5300+ A 股横截面快照、24 帧微结构环形队列与结构化广度引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        db: DatabaseManager,
        market_sync: MarketSyncService,
        cache: MemoryTTLCache,
    ) -> None:
        self._router = router
        self._lake = lake
        self._db = db
        self._market_sync = market_sync
        self._cache = cache
        self._dir_lock = asyncio.Lock()
        self._snap_lock = asyncio.Lock()
        self._dir_retry_after: float = 0.0
        self._ring_buffer: deque[SnapshotFrame] = deque(maxlen=24)
        self._intraday_stats: dict[str, dict[str, dict[str, Any]]] = {}
        self._latest_micro_map: dict[str, StockMicroMetrics] = {}
        self._latest_quotes: list[QuoteSnapshot] = []

    async def get_equity_directory(self, exclude_bse: bool = False) -> list[Security]:
        """获取全市场 A 股股票目录；若库内仅为冷启动种子（<500只），自动异步补齐 5300+ 目录。"""
        async with self._db.session() as sess:
            rows = (
                await sess.execute(select(Security).where(Security.is_index.is_(False)))
            ).scalars().all()

        equities = [r for r in rows if r.board != MarketBoard.ETF.value]
        if len(equities) < 500 and time.monotonic() >= self._dir_retry_after:
            async with self._dir_lock:
                async with self._db.session() as sess:
                    rows = (
                        await sess.execute(select(Security).where(Security.is_index.is_(False)))
                    ).scalars().all()
                equities = [r for r in rows if r.board != MarketBoard.ETF.value]
                if len(equities) < 500 and time.monotonic() >= self._dir_retry_after:
                    try:
                        await self._market_sync.sync_security_directory()
                        self._dir_retry_after = 0.0
                        async with self._db.session() as sess:
                            rows = (
                                await sess.execute(
                                    select(Security).where(Security.is_index.is_(False))
                                )
                            ).scalars().all()
                        equities = [r for r in rows if r.board != MarketBoard.ETF.value]
                    except Exception as exc:  # noqa: BLE001
                        self._dir_retry_after = time.monotonic() + 60.0
                        logger.warning(f"自动补齐全市场证券目录暂未成功，保留已有种子目录: {exc}")

        if exclude_bse:
            equities = [e for e in equities if e.board != MarketBoard.BSE.value]
        return equities

    async def get_name_and_industry_maps(self) -> tuple[dict[str, str], dict[str, str]]:
        """返回全市场 标准代码→中文名 与 标准代码→行业 映射字典。"""
        cached = await self._cache.get("universe:meta_maps")
        if cached is not None:
            return cached
        equities = await self.get_equity_directory(exclude_bse=False)
        name_map = {e.symbol: e.name for e in equities if e.name}
        ind_map = {e.symbol: normalize_theme_name(e.industry) for e in equities if e.industry}
        await self._cache.set("universe:meta_maps", (name_map, ind_map), ttl_seconds=600.0)
        return name_map, ind_map

    async def get_market_snapshot(
        self, force_refresh: bool = False, *, require_settled: bool = False
    ) -> tuple[list[QuoteSnapshot], str]:
        """获取全市场 A 股实时行情快照（采用 SWR 热缓存 + 后台静默保鲜，盘中 20s 新鲜 / 900s 容灾宽限）。"""
        eff_day = trading_calendar.effective_data_trading_day()
        cache_key = f"universe:full_a_spot:{eff_day.isoformat()}"
        ttl = 20.0 if trading_calendar.is_market_live() else 300.0

        async def _load_full_spot() -> tuple[list[QuoteSnapshot], str]:
            async with self._snap_lock:
                equities = await self.get_equity_directory(exclude_bse=False)
                symbols = [e.symbol for e in equities]
                if not symbols:
                    return [], "unavailable"
                if require_settled and len(symbols) > 200:
                    quotes, src = await self._router.fetch_full_market_snapshot(
                        symbols, required_session=eff_day
                    )
                else:
                    quotes, src = await self._router.fetch_spot_quotes(symbols)
                if quotes and not require_settled:
                    self.push_snapshot_frame(quotes)
                return quotes, src

        try:
            if require_settled:
                # 不允许收盘归档在刷新失败时回退到盘中 SWR 快照。
                return await self._cache.singleflight(f"{cache_key}:settled", _load_full_spot)
            res = await self._cache.get_or_swr(
                cache_key,
                _load_full_spot,
                ttl_seconds=ttl,
                stale_ttl_seconds=900.0 if trading_calendar.is_market_live() else 3600.0,
                force_refresh=force_refresh,
                validator=lambda r: len(r[0]) > 0,
            )
            if res[0] and not self._ring_buffer:
                self.push_snapshot_frame(res[0])
            return res
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"拉取全市场实时截面失败: {exc}")
            return [], "unavailable"

    def push_snapshot_frame(
        self,
        quotes: list[QuoteSnapshot],
        frame_ts: float | None = None,
        wall_dt: datetime | None = None,
    ) -> SnapshotFrame | None:
        """将全市场实时截面压入 24 帧环形队列并增量更新当日分时均价占比与封单状态（RING-01）。"""
        if not quotes:
            return None

        dt = wall_dt.astimezone(CN_TZ) if wall_dt else datetime.now(CN_TZ)
        ts_val = float(frame_ts) if frame_ts is not None else dt.timestamp()
        td_str = dt.date().isoformat()
        wall_str = dt.strftime("%H:%M:%S")

        # 跨日自动清理旧日内存统计，严控内存占用
        if td_str not in self._intraday_stats:
            self._intraday_stats = {td_str: {}}
        day_stats = self._intraday_stats[td_str]

        prices: dict[str, float] = {}
        pcts: dict[str, float] = {}
        volumes: dict[str, float] = {}
        amounts: dict[str, float] = {}
        highs: dict[str, float] = {}
        lows: dict[str, float] = {}
        prev_closes: dict[str, float] = {}
        opens: dict[str, float] = {}
        bid1_vols: dict[str, float] = {}
        bid1_prices: dict[str, float] = {}
        circ_mvs: dict[str, float] = {}
        names: dict[str, str] = {}

        for q in quotes:
            sym = q.symbol
            px = float(q.price)
            if px <= 0:
                continue
            vol = max(0.0, float(q.volume))
            amt = max(0.0, float(q.amount))
            hi = float(q.high) if q.high > 0 else px
            lo = float(q.low) if q.low > 0 else px
            prev_c = float(q.prev_close) if q.prev_close > 0 else px
            op = float(q.open) if q.open > 0 else px
            b1_vol = float(q.bids[0].volume_lots * 100.0) if q.bids else 0.0
            b1_px = (
                float(q.bids[0].price)
                if (q.bids and q.bids[0].price > 0)
                else float(q.bid1_price or px)
            )
            cmv = float(q.circ_mv or 0.0)
            # 统一换算流通市值为人民币元（QuoteSnapshot 默认亿元，若上游已传元则保持）
            cmv_yuan = cmv * 1e8 if 0 < cmv < 1e7 else cmv

            prices[sym] = px
            pcts[sym] = float(q.pct_chg)
            volumes[sym] = vol
            amounts[sym] = amt
            highs[sym] = hi
            lows[sym] = lo
            prev_closes[sym] = prev_c
            opens[sym] = op
            bid1_vols[sym] = b1_vol
            bid1_prices[sym] = b1_px
            circ_mvs[sym] = cmv_yuan
            names[sym] = q.name

        # 午休/收盘后/跨日盘前重复拉取同一静态截面保护：若与尾帧价格、成交额与买一封单完全一致，不压入克隆死帧冲刷微结构变化率
        if self._ring_buffer:
            prev_f = self._ring_buffer[-1]
            if (
                prev_f.prices == prices
                and prev_f.amounts == amounts
                and prev_f.bid1_vols == bid1_vols
            ):
                self._latest_quotes = list(quotes)
                return prev_f

        for sym, px in prices.items():
            vol = volumes[sym]
            amt = amounts[sym]
            hi = highs[sym]
            lo = lows[sym]
            prev_c = prev_closes[sym]
            name = names[sym]
            b1_vol = bid1_vols[sym]
            b1_px = bid1_prices[sym]
            vwap = compute_adaptive_vwap(px, vol, amt, lo, hi)
            up_lim, _ = calc_limit_prices(prev_c, sym, name)
            is_lu = up_lim > 0 and px >= up_lim - 0.01 and pcts.get(sym, 0.0) > 0
            seal_amt = b1_px * b1_vol if is_lu else 0.0

            st = day_stats.get(sym)
            if st is None:
                st = {
                    "above_vwap_ticks": 0,
                    "total_ticks": 0,
                    "first_seal_ts": "",
                    "was_sealed": False,
                    "broken_count": 0,
                    "peak_seal_amount": 0.0,
                }
                day_stats[sym] = st
            st["total_ticks"] += 1
            if px >= vwap * 0.998:
                st["above_vwap_ticks"] += 1
            if is_lu:
                if not st["first_seal_ts"]:
                    st["first_seal_ts"] = wall_str
                st["was_sealed"] = True
                if seal_amt > st["peak_seal_amount"]:
                    st["peak_seal_amount"] = seal_amt
            elif st["was_sealed"]:
                st["broken_count"] += 1
                st["was_sealed"] = False

        frame = SnapshotFrame(
            ts=ts_val,
            wall_time=wall_str,
            trade_date=td_str,
            prices=prices,
            pcts=pcts,
            volumes=volumes,
            amounts=amounts,
            highs=highs,
            lows=lows,
            prev_closes=prev_closes,
            opens=opens,
            bid1_vols=bid1_vols,
            bid1_prices=bid1_prices,
            circ_mvs=circ_mvs,
            names=names,
        )
        self._ring_buffer.append(frame)
        self._latest_quotes = list(quotes)
        self._latest_micro_map = self._rebuild_microstructure_map()
        return frame

    def _find_reference_frame(self, cur: SnapshotFrame, target_sec: float) -> SnapshotFrame | None:
        """在环形队列中寻找同交易日距离当前帧最接近 target_sec 秒之前的历史快照帧。"""
        candidates = [
            f for f in self._ring_buffer
            if f is not cur and f.trade_date == cur.trade_date and cur.ts > f.ts
        ]
        if not candidates:
            return None
        return min(candidates, key=lambda f: abs((cur.ts - f.ts) - target_sec))

    def _rebuild_microstructure_map(self) -> dict[str, StockMicroMetrics]:
        """基于 24 帧内存环形队列向量化计算全市场实时 VWAP、涨速、爆量与封单变化率（RING-01）。"""
        if not self._ring_buffer:
            return {}

        cur = self._ring_buffer[-1]
        ref_1m = self._find_reference_frame(cur, 60.0)
        ref_3m = self._find_reference_frame(cur, 180.0)
        ref_5m = self._find_reference_frame(cur, 300.0)

        day_stats = self._intraday_stats.get(cur.trade_date) or {}
        elapsed_min = _elapsed_trading_minutes(cur.wall_time)
        dt_3m = (cur.ts - ref_3m.ts) if ref_3m is not None else 0.0

        out: dict[str, StockMicroMetrics] = {}
        for sym, px in cur.prices.items():
            vol = cur.volumes.get(sym, 0.0)
            amt = cur.amounts.get(sym, 0.0)
            hi = cur.highs.get(sym, px)
            lo = cur.lows.get(sym, px)
            prev_c = cur.prev_closes.get(sym, px)
            name = cur.names.get(sym, sym)
            b1_vol = cur.bid1_vols.get(sym, 0.0)
            b1_px = cur.bid1_prices.get(sym, px)
            cmv_yuan = cur.circ_mvs.get(sym, 0.0)

            vwap = compute_adaptive_vwap(px, vol, amt, lo, hi)
            dist_vwap_pct = round((px - vwap) / vwap * 100.0, 2) if vwap > 0 else 0.0

            st = day_stats.get(sym) or {}
            total_ticks = max(1, int(st.get("total_ticks") or 1))
            above_ratio = round(int(st.get("above_vwap_ticks") or 0) / total_ticks, 3)

            def _calc_ret(
                ref: SnapshotFrame | None, cur_sym: str = sym, cur_px: float = px
            ) -> float:
                if ref is None:
                    return 0.0
                rp = ref.prices.get(cur_sym, 0.0)
                if rp <= 0:
                    return 0.0
                return round((cur_px - rp) / rp * 100.0, 2)

            ret_1m = _calc_ret(ref_1m)
            ret_3m = _calc_ret(ref_3m)
            ret_5m = _calc_ret(ref_5m)

            amt_3m = 0.0
            vol_burst_3m = 1.0
            if ref_3m is not None and dt_3m > 0:
                ref_amt = ref_3m.amounts.get(sym, amt)
                amt_3m = round(max(0.0, amt - ref_amt), 2)
                norm_3m_amt = amt_3m * (180.0 / dt_3m)
                if elapsed_min > 3.0 and amt > 0:
                    avg_3m_amt = amt / max(1.0, elapsed_min / 3.0)
                    vol_burst_3m = round(norm_3m_amt / max(1.0, avg_3m_amt), 2)
                elif amt > 0 and len(self._ring_buffer) >= 2:
                    span_min = max(1.0, (cur.ts - self._ring_buffer[0].ts) / 60.0)
                    span_amt = max(1.0, amt - self._ring_buffer[0].amounts.get(sym, 0.0))
                    avg_3m_amt = span_amt / max(1.0, span_min / 3.0)
                    vol_burst_3m = round(norm_3m_amt / max(1.0, avg_3m_amt), 2)

            dd_high = round((px - hi) / hi * 100.0, 2) if hi > 0 else 0.0
            rb_low = round((px - lo) / lo * 100.0, 2) if lo > 0 else 0.0

            up_lim, _ = calc_limit_prices(prev_c, sym, name)
            is_lu = up_lim > 0 and px >= up_lim - 0.01 and cur.pcts.get(sym, 0.0) > 0
            seal_amt = round(b1_px * b1_vol, 2) if is_lu else 0.0
            seal_to_amt = round(seal_amt / amt * 100.0, 2) if (is_lu and amt > 0) else 0.0
            seal_to_circ = round(seal_amt / cmv_yuan * 100.0, 2) if (is_lu and cmv_yuan > 0) else 0.0

            seal_delta_1m = 0.0
            if ref_1m is not None:
                ref_b1_vol = ref_1m.bid1_vols.get(sym, 0.0)
                if ref_b1_vol > 0:
                    seal_delta_1m = round((b1_vol - ref_b1_vol) / ref_b1_vol * 100.0, 2)

            out[sym] = StockMicroMetrics(
                symbol=sym,
                vwap=vwap,
                dist_vwap_pct=dist_vwap_pct,
                above_vwap_ratio=above_ratio,
                ret_1m=ret_1m,
                ret_3m=ret_3m,
                ret_5m=ret_5m,
                amt_3m=amt_3m,
                vol_burst_3m=vol_burst_3m,
                drawdown_from_high_pct=dd_high,
                rebound_from_low_pct=rb_low,
                is_at_limit_up=is_lu,
                seal_amount=seal_amt,
                seal_to_amount_pct=seal_to_amt,
                seal_to_circ_pct=seal_to_circ,
                seal_delta_1m_pct=seal_delta_1m,
                first_seal_time=str(st.get("first_seal_ts") or ""),
                broken_count=int(st.get("broken_count") or 0),
            )
        return out

    def get_microstructure_map(self) -> dict[str, StockMicroMetrics]:
        """返回全市场最新实时微结构指标映射表（零额外 HTTP 请求，RING-01）。"""
        return dict(self._latest_micro_map)

    def get_latest_quotes_map(self) -> dict[str, QuoteSnapshot]:
        """返回最近一次压入环形队列的全市场行情快照字典（零额外 HTTP 请求）。"""
        return {q.symbol: q for q in self._latest_quotes}

    @property
    def latest_snapshot_frame_time(self) -> datetime | None:
        """Timestamp of the last computed microstructure frame, not the latest REST access."""
        if not self._ring_buffer:
            return None
        return datetime.fromtimestamp(self._ring_buffer[-1].ts, tz=CN_TZ)

    @property
    def ring_buffer_depth(self) -> int:
        """当前环形缓冲区已积累的快照帧数。"""
        return len(self._ring_buffer)

    async def get_market_breadth_distribution(
        self,
        exclude_st: bool = True,
        exclude_bse: bool = False,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """计算全市场 11 档涨跌分布、涨跌幅中位数、真实涨跌停家数、黄白线剪刀差与成交集中度（OPT-09 / OPT-10 / DATA-FIX-05）。"""
        cache_key = f"universe:distribution:{exclude_st}:{exclude_bse}"
        if not force_refresh:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                return cached

        quotes, source = await self.get_market_snapshot(force_refresh=force_refresh)
        sh_quotes, _ = await self._router.fetch_spot_quotes(["000001.SH"])
        sh_pct = sh_quotes[0].pct_chg if sh_quotes else 0.0

        if not quotes:
            return {
                "data_status": "unavailable",
                "source": "unavailable",
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "sample_count": 0,
                "suspended_count": 0,
                "up_count": 0,
                "flat_count": 0,
                "down_count": 0,
                "up_ratio": 0.0,
                "total_amount_yi": 0.0,
                "median_pct": 0.0,
                "median_pct_chg": 0.0,
                "equal_weight_pct": 0.0,
                "white_line_pct": sh_pct,
                "yellow_line_pct": 0.0,
                "scissors_diff": 0.0,
                "structure_label": "全市场快照暂不可用",
                "yellow_white_scissors": {
                    "white_line_pct": round(sh_pct, 2),
                    "yellow_line_pct": 0.0,
                    "scissors_diff": 0.0,
                    "structure_label": "全市场快照暂不可用",
                },
                "limit_up_count": 0,
                "broken_board_count": 0,
                "limit_down_count": 0,
                "big_drawdown_count": 0,
                "top5_pct_turnover_share": 0.0,
                "crowding_warning": "",
                "crowding": {
                    "top5_pct_turnover_share": 0.0,
                    "crowding_warning": "",
                },
                "buckets": [{"label": b, "count": 0} for b in HISTOGRAM_BUCKETS],
            }

        is_live = trading_calendar.is_market_live()
        active: list[QuoteSnapshot] = []
        suspended_count = 0
        st_lu_cnt = 0

        for q in quotes:
            q_board = normalize_symbol(q.symbol).board
            if q_board in (MarketBoard.ETF, MarketBoard.INDEX):
                continue
            is_st_q = "ST" in q.name.upper()
            if is_st_q and q.prev_close > 0 and q.price > 0:
                st_up, _ = calc_limit_prices(q.prev_close, q.symbol, q.name)
                if st_up > 0 and q.price >= st_up - 0.004 and float(q.pct_chg) > 0:
                    st_lu_cnt += 1
            if exclude_st and is_st_q:
                continue
            if exclude_bse and q_board == MarketBoard.BSE:
                continue
            # 交易时段内成交量为 0 且今开为 0 视为停牌
            if (is_live or q.open == 0) and q.volume <= 0 and q.amount <= 0:
                suspended_count += 1
                continue
            active.append(q)

        bucket_counts = {b: 0 for b in HISTOGRAM_BUCKETS}
        up_cnt = 0
        flat_cnt = 0
        down_cnt = 0
        lu_cnt = 0
        zb_cnt = 0
        ld_cnt = 0
        big_drawdown_cnt = 0  # OPT-11 日内最高回撤 >= 10% 大面家数
        pcts: list[float] = []
        amounts: list[float] = []

        for q in active:
            pct = float(q.pct_chg)
            pcts.append(pct)
            amounts.append(max(0.0, float(q.amount)))

            if pct > 0.001:
                up_cnt += 1
            elif pct < -0.001:
                down_cnt += 1
            else:
                flat_cnt += 1

            if q.high > 0 and q.price > 0:
                intraday_dd = (q.high - q.price) / q.high * 100.0
                if intraday_dd >= 10.0:
                    big_drawdown_cnt += 1

            up_lim, dn_lim = calc_limit_prices(q.prev_close, q.symbol, q.name)
            board_q = normalize_symbol(q.symbol).board
            eps = 0.001 if board_q == MarketBoard.ETF else 0.004
            has_orderbook = any(lv.volume_lots > 0 for lv in q.bids) or any(
                lv.volume_lots > 0 for lv in q.asks
            )
            is_sealed_lu = (
                (bool(q.bids and q.bids[0].volume_lots > 0) and not (q.asks and q.asks[0].volume_lots > 0 and q.asks[0].price <= up_lim))
                if has_orderbook
                else True
            )
            is_lu = up_lim > 0 and q.price >= up_lim - eps and pct > 0 and is_sealed_lu
            is_ld = dn_lim > 0 and q.price <= dn_lim + eps and pct < 0
            is_zb = (not is_lu) and up_lim > 0 and q.high >= up_lim - eps

            if is_zb:
                zb_cnt += 1
            if is_lu:
                lu_cnt += 1
                bucket_counts["涨停"] += 1
            elif is_ld:
                ld_cnt += 1
                bucket_counts["跌停"] += 1
            elif pct > 7.0:
                bucket_counts[">7%"] += 1
            elif pct > 5.0:
                bucket_counts["5~7%"] += 1
            elif pct > 3.0:
                bucket_counts["3~5%"] += 1
            elif pct > 0.001:
                bucket_counts["0~3%"] += 1
            elif pct >= -0.001:
                bucket_counts["平盘"] += 1
            elif pct >= -3.0:
                bucket_counts["0~-3%"] += 1
            elif pct >= -5.0:
                bucket_counts["-3~-5%"] += 1
            elif pct >= -7.0:
                bucket_counts["-5~-7%"] += 1
            else:
                bucket_counts["<-7%"] += 1

        n_total = len(active)
        up_ratio = round(up_cnt / n_total * 100.0, 1) if n_total else 0.0
        median_pct = round(statistics.median(pcts), 2) if pcts else 0.0
        eq_pct = round(sum(pcts) / n_total, 2) if n_total else 0.0

        # 黄白线剪刀差：黄线（全市场等权平均涨幅） - 白线（上证总市值加权涨幅）
        scissors = round(eq_pct - sh_pct, 2)
        if scissors >= 0.85:
            structure_label = "题材中小盘显著占优（黄线大幅跑赢白线）"
        elif scissors <= -0.85:
            structure_label = "权重护盘拉指数、个股分化承压（赚指数不赚钱）"
        elif sh_pct >= 0.4 and eq_pct >= 0.4:
            structure_label = "权重与题材大小盘共振上行"
        elif sh_pct <= -0.4 and eq_pct <= -0.4:
            structure_label = "全市场普跌退潮，严控仓位防守"
        else:
            structure_label = "大小盘结构均衡震荡"

        # OPT-10 成交额前 5% 头部吸金拥挤度计算
        total_amt = sum(amounts)
        top5_share = 0.0
        crowding_warning = ""
        if total_amt > 0 and n_total >= 20:
            sorted_amts = sorted(amounts, reverse=True)
            top_k = max(1, int(n_total * 0.05))
            top5_share = round(sum(sorted_amts[:top_k]) / total_amt * 100.0, 1)
            if top5_share >= 45.0:
                crowding_warning = f"前5%大成交股吸金占比达 {top5_share}%（极度虹吸拥挤，警惕高位抱团松动与流动性失血）"
            elif top5_share >= 39.0:
                crowding_warning = f"前5%大成交股成交占比 {top5_share}%（资金向核心容量票集中）"

        # 对齐连板情绪官方四池（冷启动未缓存时并发 ~80ms 预热一次），确保首页(/)任何时刻冷/热加载均与情绪页(/sentiment)零偏差
        if not exclude_bse:
            cached_ak = await self._cache.get_stale("short_term:ak_four_pools")
            if cached_ak is None:
                get_prov = getattr(self._router, "get_provider", None)
                em_prov = get_prov("eastmoney") if callable(get_prov) else None
                if em_prov is not None and hasattr(em_prov, "fetch_four_pools_fast"):
                    try:
                        td_fmt = trading_calendar.effective_data_trading_day().strftime("%Y%m%d")
                        fast_ak = await asyncio.wait_for(
                            em_prov.fetch_four_pools_fast(td_fmt, {}), timeout=2.2
                        )
                        if fast_ak.get("limit_up") or fast_ak.get("prev_limit_up"):
                            ak_ttl = 30.0 if is_live else 300.0
                            await self._cache.set(
                                "short_term:ak_four_pools",
                                fast_ak,
                                ttl_seconds=ak_ttl,
                                stale_ttl_seconds=900.0,
                            )
                            cached_ak = fast_ak
                    except Exception:  # noqa: BLE001
                        cached_ak = None
            if isinstance(cached_ak, dict) and cached_ak.get("limit_up"):
                def _non_st(rows_p: list[dict[str, Any]]) -> list[dict[str, Any]]:
                    if not exclude_st:
                        return rows_p
                    return [x for x in rows_p if "ST" not in str(x.get("name") or "").upper()]

                ak_lu = {x["symbol"] for x in _non_st(cached_ak.get("limit_up") or [])}
                ak_zb = {x["symbol"] for x in _non_st(cached_ak.get("broken") or [])}
                ak_dt = {x["symbol"] for x in _non_st(cached_ak.get("limit_down") or [])}
                for q in active:
                    if normalize_symbol(q.symbol).board != MarketBoard.BSE:
                        continue
                    u_l, d_l = calc_limit_prices(q.prev_close, q.symbol, q.name)
                    if u_l > 0 and q.price >= u_l - 0.004 and q.pct_chg > 0:
                        ak_lu.add(q.symbol)
                    elif u_l > 0 and q.high >= u_l - 0.004 and q.price < u_l - 0.004:
                        ak_zb.add(q.symbol)
                    elif d_l > 0 and q.price <= d_l + 0.004 and q.pct_chg < 0:
                        ak_dt.add(q.symbol)
                lu_delta = len(ak_lu) - lu_cnt
                ld_delta = len(ak_dt) - ld_cnt
                lu_cnt = len(ak_lu)
                zb_cnt = len(ak_zb - ak_lu)
                ld_cnt = len(ak_dt)
                bucket_counts["涨停"] = lu_cnt
                bucket_counts[">7%"] = max(0, bucket_counts[">7%"] - lu_delta)
                bucket_counts["跌停"] = ld_cnt
                bucket_counts["<-7%"] = max(0, bucket_counts["<-7%"] - ld_delta)

        today = trading_calendar.effective_data_trading_day()
        observed_times = [
            ts.astimezone(CN_TZ) for q in active
            if (ts := q.exchange_timestamp) is not None and ts.tzinfo is not None
        ]
        oldest_observed = min(observed_times, default=None)
        last_observed = max(observed_times, default=None)
        fresh = (
            is_live and oldest_observed is not None and len(observed_times) == len(active)
            and oldest_observed.date() == today
            and 0 <= (datetime.now(CN_TZ) - oldest_observed).total_seconds() <= 90
        )
        payload = {
            "data_status": "live" if fresh else "cached",
            "source": source,
            "as_of": last_observed.strftime("%Y-%m-%d %H:%M:%S") if last_observed else "行情时间未核实",
            "sample_count": n_total,
            "suspended_count": suspended_count,
            "up_count": up_cnt,
            "flat_count": flat_cnt,
            "down_count": down_cnt,
            "up_ratio": up_ratio,
            "total_amount_yi": round(total_amt / 1e8, 2),
            "median_pct": median_pct,
            "median_pct_chg": median_pct,
            "equal_weight_pct": eq_pct,
            "white_line_pct": round(sh_pct, 2),
            "yellow_line_pct": eq_pct,
            "scissors_diff": scissors,
            "structure_label": structure_label,
            "yellow_white_scissors": {
                "white_line_pct": round(sh_pct, 2),
                "yellow_line_pct": eq_pct,
                "scissors_diff": scissors,
                "structure_label": structure_label,
            },
            "exclude_st": exclude_st,
            "st_limit_up_count": st_lu_cnt,
            "limit_up_count": lu_cnt,
            "broken_board_count": zb_cnt,
            "limit_down_count": ld_cnt,
            "big_drawdown_count": big_drawdown_cnt,
            "top5_pct_turnover_share": top5_share,
            "crowding_warning": crowding_warning,
            "crowding": {
                "top5_pct_turnover_share": top5_share,
                "crowding_warning": crowding_warning,
            },
            "buckets": [{"label": b, "count": bucket_counts[b]} for b in HISTOGRAM_BUCKETS],
        }
        ttl = 25.0 if is_live else 180.0
        await self._cache.set(cache_key, payload, ttl_seconds=ttl)
        return payload

    async def persist_eod_snapshot_to_lake(self, *, allow_intraday: bool = True) -> dict[str, Any]:
        """每日收盘后将全市场 5300+ 股票当日真实快照一次性增量写入 DuckDB 数据湖（OPT-01）。"""
        # 保留 allow_intraday 入参兼容旧客户端，但绝不把半日 K 线写入收盘表。
        if not trading_calendar.is_post_close_of_day():
            session = trading_calendar.get_session()
            return {
                "trade_date": str(trading_calendar.previous_trading_day(trading_calendar.today_cn())),
                "synced_bars": 0,
                "synced_valuations": 0,
                "persisted_bars": 0,
                "persisted_valuations": 0,
                "source": "skipped_pre_market" if session in {
                    MarketSession.CLOSED, MarketSession.PRE_MARKET, MarketSession.AUCTION_CANCEL,
                    MarketSession.AUCTION_LOCKED, MarketSession.AUCTION_MATCH,
                } else "skipped_intraday",
            }
        trade_dt = trading_calendar.effective_data_trading_day()
        quotes, source = await self.get_market_snapshot(force_refresh=True, require_settled=True)
        quotes = list({q.symbol: q for q in quotes if q.is_final_for(trade_dt)}.values())
        if not quotes:
            return {
                "trade_date": str(trade_dt),
                "synced_bars": 0,
                "synced_valuations": 0,
                "persisted_bars": 0,
                "persisted_valuations": 0,
                "source": "unavailable",
            }
        bar_rows: list[dict[str, Any]] = []
        val_rows: list[dict[str, Any]] = []

        for q in quotes:
            is_susp = q.volume <= 0 and q.amount <= 0
            val_rows.append(
                {
                    "symbol": q.symbol,
                    "trade_date": trade_dt,
                    "name": q.name,
                    "close": q.price,
                    "pct_chg": q.pct_chg,
                    "amount": q.amount,
                    "turnover_rate": q.turnover_rate,
                    "volume_ratio": q.volume_ratio,
                    "pe_ttm": q.pe_ttm,
                    "pb": q.pb,
                    "total_mv": q.total_mv,
                    "circ_mv": q.circ_mv,
                    "is_st": "ST" in q.name.upper(),
                    "is_suspended": is_susp,
                }
            )
            if not is_susp and q.open > 0 and q.high > 0 and q.low > 0 and q.price > 0:
                bar_rows.append(
                    {
                        "symbol": q.symbol,
                        "trade_date": trade_dt,
                        "open": q.open,
                        "high": q.high,
                        "low": q.low,
                        "close": q.price,
                        "volume": q.volume,
                        "amount": q.amount,
                        "pct_chg": q.pct_chg,
                        "turnover_rate": q.turnover_rate,
                        "adj_factor": 1.0,
                    }
                )

        prev_td = trading_calendar.previous_trading_day(trade_dt)
        quoted_prev = {q.symbol: q.prev_close for q in quotes}

        def _persist() -> tuple[int, int]:
            prior = self._lake.get_session_close_map(prev_td)
            compatible = [
                row for row in bar_rows
                if (sym := row["symbol"]) not in prior
                or (
                    quoted_prev[sym] > 0
                    and abs(prior[sym] - quoted_prev[sym]) / quoted_prev[sym] < 0.0015
                )
            ]
            return (
                self._lake.upsert_daily_bars(compatible, keep_existing=True),
                self._lake.upsert_valuation_snapshots(val_rows),
            )

        n_bars, n_vals = await self._lake.run_async(_persist)
        logger.info(
            f"[OPT-01 收盘全量落湖] {trade_dt}: 写入日K {n_bars} 只, 估值截面 {n_vals} 只 [source={source}]"
        )
        return {
            "trade_date": str(trade_dt),
            "synced_bars": n_bars,
            "synced_valuations": n_vals,
            "persisted_bars": n_bars,
            "persisted_valuations": n_vals,
            "source": source,
        }

    async def sync_security_concepts(
        self, max_concepts: int = 30, allow_network: bool = True
    ) -> dict[str, Any]:
        """盘后低频增量同步个股与核心细分题材/概念映射表并剔除噪音概念标签（OPT-23）。"""
        pairs: list[tuple[str, str, str]] = []  # (symbol, concept_code, concept_name)
        source = "curated_seed"

        if allow_network:
            try:
                client = shared_http_pool.get_client()
                resp = await client.get(
                    "https://push2.eastmoney.com/api/qt/clist/get",
                    params={
                        "pn": "1",
                        "pz": str(max(60, max_concepts * 2)),
                        "po": "1",
                        "np": "1",
                        "fltt": "2",
                        "invt": "2",
                        "fid": "f62",
                        "fs": "m:90+t:3+f:!50",
                        "fields": "f12,f14,f3,f62",
                    },
                    headers={"Referer": "https://quote.eastmoney.com/"},
                    timeout=httpx.Timeout(4.0, connect=2.0),
                )
                if resp.status_code == 200:
                    raw_concepts = ((resp.json().get("data") or {}).get("diff")) or []
                    picked: list[tuple[str, str]] = []
                    for item in raw_concepts:
                        c_code = str(item.get("f12") or "").strip()
                        c_name = str(item.get("f14") or "").strip()
                        if not c_code or is_noise_concept(c_name):
                            continue
                        picked.append((c_code, c_name))
                        if len(picked) >= max_concepts:
                            break

                    sem = asyncio.Semaphore(4)

                    async def _pull_members(b_code: str, b_name: str) -> list[tuple[str, str, str]]:
                        async with sem:
                            try:
                                r2 = await client.get(
                                    "https://push2.eastmoney.com/api/qt/clist/get",
                                    params={
                                        "pn": "1",
                                        "pz": "80",
                                        "po": "1",
                                        "np": "1",
                                        "fltt": "2",
                                        "invt": "2",
                                        "fid": "f6",
                                        "fs": f"b:{b_code}+f:!50",
                                        "fields": "f12,f13",
                                    },
                                    headers={"Referer": "https://quote.eastmoney.com/"},
                                    timeout=httpx.Timeout(3.0, connect=1.5),
                                )
                                if r2.status_code != 200:
                                    return []
                                diff = ((r2.json().get("data") or {}).get("diff")) or []
                                out_m: list[tuple[str, str, str]] = []
                                for m_row in diff:
                                    code_s = str(m_row.get("f12") or "").strip().zfill(6)
                                    mkt = int(m_row.get("f13") or 0)
                                    ex = "SH" if mkt == 1 else ("SZ" if mkt == 0 else "BJ")
                                    if len(code_s) == 6:
                                        out_m.append((f"{code_s}.{ex}", b_code, b_name))
                                return out_m
                            except Exception:  # noqa: BLE001
                                return []

                    if picked:
                        batches = await asyncio.gather(*[_pull_members(c, n) for c, n in picked])
                        for b in batches:
                            pairs.extend(b)
                        if pairs:
                            source = "eastmoney_concepts"
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"同步东财细分概念板块跳过，使用核心主线种子: {exc}")

        if not pairs:
            for c_code, c_name, syms in CURATED_CONCEPT_SEEDS:
                if is_noise_concept(c_name):
                    continue
                for s in syms:
                    pairs.append((s, c_code, c_name))

        # 去重并再次过噪音黑名单后入库
        dedup: dict[tuple[str, str], str] = {}
        for sym, c_code, c_name in pairs:
            if is_noise_concept(c_name):
                continue
            dedup[(sym, c_code)] = c_name

        now_utc = datetime.now(UTC)
        async with self._db.session() as sess:
            if source == "eastmoney_concepts" and dedup:
                await sess.execute(delete(SecurityConcept))
            for (sym, c_code), c_name in dedup.items():
                existing = await sess.get(SecurityConcept, (sym, c_code))
                if existing is None:
                    sess.add(
                        SecurityConcept(
                            symbol=sym,
                            concept_code=c_code,
                            concept_name=c_name,
                            updated_at=now_utc,
                        )
                    )
                else:
                    existing.concept_name = c_name
                    existing.updated_at = now_utc

        logger.info(f"[OPT-23 细分概念映射同步] 写入 {len(dedup)} 条映射 [source={source}]")
        return {
            "source": source,
            "concept_count": len({v for v in dedup.values()}),
            "mapping_count": len(dedup),
        }
