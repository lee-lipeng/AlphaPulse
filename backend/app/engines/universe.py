"""全市场 5300+ A 股实时横截面、11 档涨跌分布、黄白线剪刀差与收盘批量落湖引擎（OPT-01 & OPT-09）。

核心设计：
- 根除原有 16~32 只硬编码样本局限，自动维护 SQLite 全市场 5300+ A 股目录；
- 腾讯和新浪分批拉取实时截面，沪北交易所补取缺失市场；
- 实时产出：11 档涨跌分布直方图、全市场涨跌幅中位数、真实涨跌停/炸板名单、上证黄白线剪刀差及主线拥挤度；
- 收盘后一键将全市场当日 OHLCV 与估值市值单事务批量写入 DuckDB 数据湖。
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.core.symbol import MarketBoard, calc_limit_prices, normalize_symbol, normalize_theme_name
from app.engines.market_sync import MarketSyncService
from app.operations.scope import observing
from app.providers.base import QuoteSnapshot, SecurityInfo
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import Security

from .universe_breadth import MarketUniverseEngineBreadthMixin
from .universe_common import _NOISE_CONCEPT_SUBSTRINGS as _NOISE_CONCEPT_SUBSTRINGS
from .universe_common import CURATED_CONCEPT_SEEDS as CURATED_CONCEPT_SEEDS
from .universe_common import HISTOGRAM_BUCKETS as HISTOGRAM_BUCKETS
from .universe_common import NOISE_CONCEPTS as NOISE_CONCEPTS
from .universe_common import SnapshotFrame as SnapshotFrame
from .universe_common import StockMicroMetrics as StockMicroMetrics
from .universe_common import _elapsed_trading_minutes as _elapsed_trading_minutes
from .universe_common import compute_adaptive_vwap as compute_adaptive_vwap
from .universe_common import is_noise_concept as is_noise_concept

# 与全市场日线覆盖判定一致，冷启动种子和残缺目录不能作为统计母体。
_MIN_EQUITY_DIRECTORY = 3_500


class MarketUniverseEngine(
    MarketUniverseEngineBreadthMixin,
):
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

    async def _local_equities(self) -> list[Security]:
        async with self._db.read_session() as sess:
            query = select(Security).where(
                Security.current_filter(), Security.is_index.is_(False), Security.board != MarketBoard.ETF.value,
            )
            return list((await sess.execute(query)).scalars())

    async def _read_equity_directory(self) -> list[SecurityInfo]:
        """全新安装的只读会话可在内存中取得证券目录，不借查询触发写库。"""
        items, _ = await self._router.fetch_security_list()
        unique = {
            item.symbol: item for item in items
            if not item.is_index and item.board != MarketBoard.ETF.value
        }
        return list(unique.values())

    async def get_equity_directory(self, exclude_bse: bool = False) -> Sequence[Security | SecurityInfo]:
        """取全市场股票目录。样本不足时返回不可用，避免把自选种子当成全市场。"""
        # 首页多个视图同时缺少目录时共用一次只读扫描。同步后的复查仍直接读库。
        equities: Sequence[Security | SecurityInfo] = await self._cache.singleflight(
            "universe:local_equities", self._local_equities,
        )
        if len(equities) < _MIN_EQUITY_DIRECTORY:
            async with self._dir_lock:
                if time.monotonic() < self._dir_retry_after:
                    return []
                try:
                    if observing.get():
                        equities = await self._cache.get_or_swr(
                            "universe:directory:preview", self._read_equity_directory,
                            ttl_seconds=300, stale_ttl_seconds=300,
                            validator=lambda rows: len(rows) >= _MIN_EQUITY_DIRECTORY,
                        )
                    else:
                        equities = await self._local_equities()
                        if len(equities) < _MIN_EQUITY_DIRECTORY:
                            await self._market_sync.sync_security_directory()
                            equities = await self._local_equities()
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"全市场证券目录暂不可用: {exc}")
                if len(equities) < _MIN_EQUITY_DIRECTORY:
                    self._dir_retry_after = time.monotonic() + 60.0
                    return []

        if exclude_bse:
            return [e for e in equities if e.board != MarketBoard.BSE.value]
        return equities

    async def get_name_and_industry_maps(self) -> tuple[dict[str, str], dict[str, str]]:
        """返回全市场 标准代码→中文名 与 标准代码→行业 映射字典。"""
        cached = await self._cache.get("universe:meta_maps")
        if cached is not None:
            return cached
        # 目录不足时观察请求只补内存，维护请求可落库，不能共用带副作用的加载任务。
        return await self._cache.singleflight(
            f"universe:meta_maps:{observing.get()}", self._build_meta_maps,
        )

    async def _build_meta_maps(self) -> tuple[dict[str, str], dict[str, str]]:
        equities = await self.get_equity_directory(exclude_bse=False)
        name_map = {e.symbol: e.name for e in equities if e.name}
        ind_map = {e.symbol: normalize_theme_name(e.industry) for e in equities if e.industry}
        if equities:
            await self._cache.set("universe:meta_maps", (name_map, ind_map), ttl_seconds=600.0)
        return name_map, ind_map

    async def get_market_snapshot(
        self, force_refresh: bool = False, *, require_settled: bool = False
    ) -> tuple[list[QuoteSnapshot], str]:
        """获取全市场 A 股实时行情快照，盘中请求共享 5 秒缓存和单次刷新。"""
        eff_day = trading_calendar.effective_data_trading_day()
        cur_session = trading_calendar.get_session()
        if cur_session in (MarketSession.AUCTION_CANCEL, MarketSession.AUCTION_LOCKED):
            eff_day = datetime.now(CN_TZ).date()
            ttl = 3.0
        elif trading_calendar.is_market_live():
            ttl = 5.0
        else:
            ttl = 300.0
        cache_key = f"universe:full_a_spot:{eff_day.isoformat()}"
        if trading_calendar.is_market_live() or cur_session == MarketSession.LUNCH_BREAK:
            cache_key += f":{cur_session.value}"

        async def _symbols() -> list[str]:
            equities = await self.get_equity_directory(exclude_bse=False)
            return [e.symbol for e in equities]

        async def _load_full_spot() -> tuple[list[QuoteSnapshot], str]:
            async with self._snap_lock:
                symbols = await self._cache.get_or_swr(
                    f"universe:scan_symbols:{eff_day}", _symbols, ttl_seconds=300,
                    stale_ttl_seconds=300, validator=lambda codes: len(codes) >= _MIN_EQUITY_DIRECTORY,
                    force_refresh=force_refresh or require_settled,
                )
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
                stale_ttl_seconds=30.0 if trading_calendar.is_market_live() else 3600.0,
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
            self._seal_history: dict[str, dict[str, list[dict[str, Any]]]] = {td_str: {}}
        elif not hasattr(self, "_seal_history") or td_str not in self._seal_history:
            self._seal_history = {td_str: {}}
        day_stats = self._intraday_stats[td_str]
        day_seal_hist = self._seal_history[td_str]

        prices: dict[str, float] = {}
        pcts: dict[str, float] = {}
        volumes: dict[str, float] = {}
        amounts: dict[str, float] = {}
        highs: dict[str, float] = {}
        lows: dict[str, float] = {}
        prev_closes: dict[str, float] = {}
        opens: dict[str, float] = {}
        bid1_vols: dict[str, float] = {}
        ask1_vols: dict[str, float] = {}
        bid1_prices: dict[str, float] = {}
        circ_mvs: dict[str, float] = {}
        names: dict[str, str] = {}
        ob_present_cnt = 0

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
            q_has_ob = bool(getattr(q, "has_orderbook", False) or q.bids or q.asks)
            if q_has_ob:
                ob_present_cnt += 1
            b1_vol = float(q.bids[0].volume_lots * 100.0) if q.bids else 0.0
            a1_vol = float(q.asks[0].volume_lots * 100.0) if q.asks else 0.0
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
            ask1_vols[sym] = a1_vol
            bid1_prices[sym] = b1_px
            circ_mvs[sym] = cmv_yuan
            names[sym] = q.name

        frame_has_ob = ob_present_cnt >= max(1, min(20, len(prices) // 10))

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
            a1_vol = ask1_vols[sym]
            b1_px = bid1_prices[sym]
            vwap = compute_adaptive_vwap(px, vol, amt, lo, hi)
            up_lim, _ = calc_limit_prices(prev_c, sym, name)
            eps = 0.001 if normalize_symbol(sym).board == MarketBoard.ETF else 0.004
            sealed_by_book = (b1_vol > 0 and a1_vol <= 0) if frame_has_ob else True
            is_lu = up_lim > 0 and px >= up_lim - eps and pcts.get(sym, 0.0) > 0 and sealed_by_book
            seal_amt = b1_px * b1_vol if is_lu else 0.0

            st = day_stats.get(sym)
            if st is None:
                st = {
                    "above_vwap_ticks": 0,
                    "total_ticks": 0,
                    "first_seal_ts": "",
                    "last_seal_ts": "",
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
                if not st["was_sealed"]:
                    st["last_seal_ts"] = wall_str
                st["was_sealed"] = True
                if seal_amt > st["peak_seal_amount"]:
                    st["peak_seal_amount"] = seal_amt
            elif st["was_sealed"]:
                # 仅当价格回落超过 0.4% 或出现有效卖一压单时计为真炸板，防 1 分钱抖动误报
                if up_lim <= 0 or px < up_lim * 0.996 or (frame_has_ob and a1_vol > 0):
                    st["broken_count"] += 1
                    st["was_sealed"] = False
            # 记录曾触及涨停/已涨停标的的分时封单金额变化曲线（供个股分时微结构副图使用）
            if frame_has_ob and up_lim > 0 and (is_lu or st["first_seal_ts"] or hi >= up_lim - eps):
                sh = day_seal_hist.setdefault(sym, [])
                if not sh or sh[-1]["time"] != wall_str[:5]:
                    sh.append({
                        "time": wall_str[:5],
                        "seal_amount": round(seal_amt, 2),
                        "is_sealed": is_lu,
                        "price": px,
                    })
                    if len(sh) > 260:
                        del sh[:-260]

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
            has_orderbook=frame_has_ob,
            ask1_vols=ask1_vols,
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
            eps = 0.001 if normalize_symbol(sym).board == MarketBoard.ETF else 0.004
            a1_vol = (cur.ask1_vols or {}).get(sym, 0.0)
            sealed_by_book = (b1_vol > 0 and a1_vol <= 0) if cur.has_orderbook else True
            is_lu = up_lim > 0 and px >= up_lim - eps and cur.pcts.get(sym, 0.0) > 0 and sealed_by_book
            seal_amt = round(b1_px * b1_vol, 2) if (is_lu and cur.has_orderbook) else 0.0
            seal_to_amt = round(seal_amt / amt * 100.0, 2) if (is_lu and cur.has_orderbook and amt > 0) else 0.0
            seal_to_circ = round(seal_amt / cmv_yuan * 100.0, 2) if (is_lu and cur.has_orderbook and cmv_yuan > 0) else 0.0

            # 严防跨源切换（如腾讯→无五档东财）产生全市场 -100% 假防炸警报：新旧两帧均须具备真实五档盘口
            seal_delta_1m = 0.0
            if ref_1m is not None and cur.has_orderbook and ref_1m.has_orderbook:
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
                has_orderbook=cur.has_orderbook,
            )
        return out

    def get_seal_history(self, symbol: str, trade_date: str | None = None) -> list[dict[str, Any]]:
        """返回指定标的当日内存记录的买一封单金额分时轨迹（用于个股分时微结构副图）。"""
        hist_map = getattr(self, "_seal_history", None) or {}
        if trade_date:
            return list(hist_map.get(trade_date, {}).get(symbol) or [])
        if hist_map:
            latest_td = max(hist_map.keys())
            return list(hist_map[latest_td].get(symbol) or [])
        return []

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
