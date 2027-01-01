"""市场元数据、多周期 K 线与除权连续性守卫同步服务（MarketSyncService, OPT-02 & OPT-13）。

核心升级：
1. OPT-02 重叠窗口除权连续性自检（Overlap Continuity Guard）：
   - 增量同步时多拉取最近 10 日重叠窗口，自动比对重叠交易日收盘价与 DuckDB 已存收盘价；
   - 排除当日暂存快照后，对重叠窗口的价格变化执行全量复权重校准。
2. OPT-13 全周期 K 线支持：
   - 统一支持 `1m(分时含VWAP均价线) / 5m / 15m / 30m / 60m / day / week / month` 多周期数据获取与热缓存。
"""

from __future__ import annotations

import asyncio
import time as monotonic_time
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from loguru import logger
from sqlalchemy import delete, func, insert, select

from app.core.calendar import CN_TZ, latest_closed_trading_day, trading_calendar
from app.core.lazy_import import lazy_module
from app.operations.scope import observing

if TYPE_CHECKING:
    import polars as pl
else:
    pl = lazy_module("polars")
from app.core.symbol import (
    MarketBoard,
    daily_turnover_final_time,
    is_index_symbol,
    normalize_symbol,
)
from app.providers.base import DailyBar, SecurityInfo
from app.providers.exchange_listings import catalog_periods, fetch_exchange_listings
from app.providers.market_scan import LISTING_MARKETS
from app.providers.router import AllProvidersFailedError, DataRouter
from app.storage.cache import MemoryTTLCache, hot_cache
from app.storage.db import DatabaseManager, to_pinyin_abbr
from app.storage.lake import MarketDataLake
from app.storage.listings import merge_periods
from app.storage.models import Security, SecurityListing

# FIX-08：主流场内宽基/行业/债券/商品 ETF 基础目录种子（与全市场 A 股同步入库，杜绝 ETF 搜索/自选无中文名）
MAINSTREAM_ETFS: list[tuple[str, str, str]] = [
    ("510300.SH", "华泰柏瑞沪深300ETF", "宽基ETF"),
    ("510310.SH", "易方达沪深300ETF", "宽基ETF"),
    ("159919.SZ", "嘉实沪深300ETF", "宽基ETF"),
    ("510330.SH", "华夏沪深300ETF", "宽基ETF"),
    ("510050.SH", "华夏上证50ETF", "宽基ETF"),
    ("510100.SH", "易方达上证50ETF", "宽基ETF"),
    ("510500.SH", "南方中证500ETF", "宽基ETF"),
    ("510510.SH", "广发中证500ETF", "宽基ETF"),
    ("512100.SH", "南方中证1000ETF", "宽基ETF"),
    ("159845.SZ", "华夏中证1000ETF", "宽基ETF"),
    ("560010.SH", "广发中证1000ETF", "宽基ETF"),
    ("512050.SH", "华夏中证A500ETF", "宽基ETF"),
    ("159338.SZ", "国泰中证A500ETF", "宽基ETF"),
    ("560530.SH", "摩根中证A500ETF", "宽基ETF"),
    ("563300.SH", "华泰柏瑞中证2000ETF", "宽基ETF"),
    ("159915.SZ", "易方达创业板ETF", "宽基ETF"),
    ("159949.SZ", "华安创业板50ETF", "宽基ETF"),
    ("588000.SH", "华夏科创50ETF", "宽基ETF"),
    ("588080.SH", "易方达科创板50ETF", "宽基ETF"),
    ("588200.SH", "嘉实科创芯片ETF", "半导体ETF"),
    ("510880.SH", "华泰柏瑞红利ETF", "红利ETF"),
    ("512880.SH", "国泰证券ETF", "证券ETF"),
    ("512000.SH", "华宝券商ETF", "证券ETF"),
    ("512480.SH", "国联安半导体ETF", "半导体ETF"),
    ("159995.SZ", "华夏芯片ETF", "半导体ETF"),
    ("159819.SZ", "易方达人工智能ETF", "AI算力ETF"),
    ("515880.SH", "国泰通信ETF", "通信/CPO"),
    ("515030.SH", "华夏新能源车ETF", "新能源ETF"),
    ("512660.SH", "国泰军工ETF", "军工ETF"),
    ("512690.SH", "鹏华酒ETF", "白酒消费ETF"),
    ("512010.SH", "易方达医药ETF", "医药ETF"),
    ("512800.SH", "华宝银行ETF", "银行ETF"),
    ("512400.SH", "南方有色金属ETF", "有色ETF"),
    ("518880.SH", "华安黄金ETF", "商品ETF"),
    ("511090.SH", "鹏扬30年国债ETF", "国债ETF"),
    ("511260.SH", "国泰十年国债ETF", "国债ETF"),
    ("513050.SH", "易方达中概互联ETF", "跨境ETF"),
    ("513180.SH", "华夏恒生科技指数ETF", "跨境ETF"),
    ("513100.SH", "国泰纳指ETF", "跨境ETF"),
]


def _qfq_requires_rebase(prior: dict[date, float], incoming: dict[date, float]) -> bool:
    """校准至少需要最近一根历史日线重叠，只有当日数据不能证明基准连续。"""
    if not prior:
        return False
    return max(prior) not in incoming or any(
        abs(incoming[day] - prior[day]) > 1e-7 for day in prior.keys() & incoming.keys()
    )


class MarketSyncService:
    """行情数据同步与本地数据湖维护服务。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        db: DatabaseManager,
        cache: MemoryTTLCache | None = None,
    ) -> None:
        self._router = router
        self._lake = lake
        self._db = db
        self._cache = cache if cache is not None else hot_cache
        self._hydrate_lock = asyncio.Lock()
        self._directory_lock = asyncio.Lock()
        self._hydrate_cursor = ""
        self._hydrate_next_attempt: dict[str, float] = {}

    async def ensure_directory_for_close(self, day: date) -> None:
        """桌面端可能错过早间定时任务，在执行盘后作业前补齐当日在市名单。"""
        if self._db is None:
            return
        async with self._directory_lock:
            async with self._db.read_session() as sess:
                observed = (await sess.execute(
                    select(SecurityListing.exchange, func.min(SecurityListing.verified_at))
                    .group_by(SecurityListing.exchange)
                )).all()
            markets = {m for m, ts in observed if ts.astimezone(CN_TZ).date() >= day}
            if not markets.issuperset(LISTING_MARKETS):
                await self._sync_directory()

    async def sync_security_directory(self) -> dict[str, object]:
        """证券字典与在市范围在一个事务内更新，防止定时任务和手工同步互相覆盖。"""
        async with self._directory_lock:
            return await self._sync_directory()

    async def _sync_directory(self) -> dict[str, object]:
        catalog, lifecycle = await asyncio.gather(
            self._router.fetch_security_list(), fetch_exchange_listings(), return_exceptions=True
        )
        for result in (catalog, lifecycle):
            if isinstance(result, asyncio.CancelledError):
                raise result
        if isinstance(lifecycle, Exception):
            listing_facts, listing_sources = [], {"exchange_listings": {"status": "unavailable", "accepted": 0}}
            logger.warning("交易所上市区间未刷新，保留既有记录: {}", type(lifecycle).__name__)
        else:
            listing_facts, listing_sources = lifecycle
        if isinstance(catalog, Exception):
            # 目录失败时老目录仍可通过权威终止记录纠正；仍如实向调用方报告目录故障。
            async with self._db.session() as sess:
                await merge_periods(sess, listing_facts)
            await self._cache.invalidate_prefix("universe:")
            raise catalog
        items, source = catalog
        current, reports, missing = catalog_periods(items, trading_calendar.today_cn())
        listing_facts = [*listing_facts, *current]
        listing_sources = {**listing_sources, **reports}
        # 正常路径不再重复抓取沪深在市表。仅缺失上市日的市场追加独立来源。
        if missing:
            try:
                fallback, fallback_reports = await fetch_exchange_listings(tuple(missing))
            except Exception as exc:
                logger.warning("在市日期补录失败，保留既有区间: {}", type(exc).__name__)
            else:
                # 补查按代码填空。若两个在市报告给出不同上市日，不能拼成虚假的重新上市区间。
                verified_symbols = {fact.symbol for fact in current}
                listing_facts.extend(fact for fact in fallback if fact.symbol not in verified_symbols)
                for source_key, report in fallback_reports.items():
                    if listing_sources[source_key]["accepted"]:
                        listing_sources[source_key]["supplement"] = report
                    else:
                        listing_sources[source_key] = report
        merged_items: list[SecurityInfo] = list(items)
        seen_syms = {it.symbol for it in merged_items}

        # 合并主流场内宽基/行业/债券 ETF 目录（board="etf"）
        for sym, etf_name, etf_ind in MAINSTREAM_ETFS:
            if sym in seen_syms:
                continue
            norm = normalize_symbol(sym)
            seen_syms.add(sym)
            merged_items.append(
                SecurityInfo(
                    symbol=norm.standard,
                    code=norm.code,
                    name=etf_name,
                    exchange=norm.exchange.value,
                    board=MarketBoard.ETF.value,
                    industry=etf_ind,
                    is_st=False,
                    is_index=False,
                )
            )

        if not merged_items:
            return {"synced": 0, "source": source}

        # 先在工作线程预计算全部拼音首字母，避免在 SQLite 写事务内阻塞事件循环与长占写锁
        items_with_abbr = await asyncio.to_thread(
            lambda: [(item, to_pinyin_abbr(item.name)) for item in merged_items]
        )

        now = datetime.now(UTC)
        async with self._db.session() as sess:
            verified = [
                {"symbol": it.symbol, "exchange": it.exchange, "source": it.listing_source, "verified_at": now}
                for it in items if it.listing_source
            ]
            if verified:
                # 按已核验的市场替换派生名单。部分源不可用时，其他市场继续使用上次名单。
                markets = {r["exchange"] for r in verified}
                await sess.execute(delete(SecurityListing).where(SecurityListing.exchange.in_(markets)))
                await sess.execute(insert(SecurityListing), verified)
            existing_rows = (await sess.execute(select(Security))).scalars().all()
            existing_map = {row.symbol: row for row in existing_rows}

            new_records: list[Security] = []
            for item, abbr in items_with_abbr:
                if item.symbol in existing_map:
                    rec = existing_map[item.symbol]
                    rec.name = item.name
                    rec.pinyin_abbr = abbr
                    rec.board = item.board
                    if item.industry:
                        rec.industry = item.industry
                    rec.is_st = item.is_st
                    rec.updated_at = now
                else:
                    new_records.append(
                        Security(
                            symbol=item.symbol,
                            code=item.code,
                            name=item.name,
                            pinyin_abbr=abbr,
                            exchange=item.exchange,
                            board=item.board,
                            industry=item.industry,
                            is_st=item.is_st,
                            is_index=item.is_index,
                            updated_at=now,
                        )
                    )
            if new_records:
                sess.add_all(new_records)
            await merge_periods(sess, listing_facts)
        await self._cache.invalidate_prefix("universe:")
        logger.info(f"全市场证券与场内 ETF 目录同步完成: {len(merged_items)} 条 [source={source}]")
        return {"synced": len(merged_items), "source": source, "listing_sources": listing_sources}

    async def ensure_daily_bars(
        self,
        symbol: str,
        lookback_days: int = 420,
        limit: int = 360,
        adjust: str = "qfq",
        force_refresh: bool = False,
    ) -> tuple[pl.DataFrame, str]:
        """确保指定标的拥有最新且除权连续的历史日 K 线并返回 DataFrame（OPT-02）。"""
        is_index = is_index_symbol(symbol)
        norm = normalize_symbol(symbol, is_index=is_index)

        if not norm.is_index and adjust in ("hfq", "none"):
            cache_key = f"kline:{norm.standard}:{adjust}:{limit}"
            if not force_refresh:
                cached = await self._cache.get(cache_key)
                if cached is not None:
                    return cached
            today_cn = trading_calendar.today_cn()
            bars, source_used = await self._router.fetch_daily_bars(
                norm.standard,
                start_date=today_cn - timedelta(days=lookback_days),
                end_date=today_cn,
                is_index=False,
                adjust=adjust,
            )
            df = (
                pl.DataFrame([b.model_dump() for b in bars]).sort("trade_date").tail(limit)
                if bars
                else pl.DataFrame()
            )
            await self._cache.set(cache_key, (df, f"{source_used}({adjust})"), ttl_seconds=300.0)
            return df, f"{source_used}({adjust})"

        today_cn = trading_calendar.today_cn()
        is_post_close = trading_calendar.is_post_close_of_day()
        eff_day = trading_calendar.effective_data_trading_day()
        # W1-01：落湖目标日采用有效数据交易日，非盘后回退至前一已完成交易日，避免盘前/盘中击穿缓存且杜绝盘中半日线落盘锁死 latest_local
        target_end = (
            eff_day
            if (is_post_close or eff_day < today_cn)
            else trading_calendar.previous_trading_day(today_cn)
        )
        # 收盘价已定格，不代表盘后定价单已计入当日总量/总额。
        if (
            target_end == today_cn and not norm.is_index
            and datetime.now(CN_TZ).time() < daily_turnover_final_time(norm.standard, target_end)
        ):
            target_end = trading_calendar.previous_trading_day(today_cn)
        (latest_local, row_count), verified = await self._lake.run_async(
            lambda: (
                self._lake.get_bar_stats(norm.standard, is_index=norm.is_index),
                None if norm.is_index else self._lake.get_qfq_verified_through(norm.standard),
            )
        )
        source_used = "local_duckdb"

        # DATA-FIX-02：历史深度不足（如仅经单日 EOD 写入 1~11 根但页面需要 >=60 根长周期历史，或 latest_local 已锁死在今日）时强制全量补齐
        min_expected = min(limit, 120)
        young_marker_key = f"kline:young_ipo:{norm.standard}"
        is_known_young = (await self._cache.get(young_marker_key)) is True
        needs_history_backfill = (
            (not is_known_young)
            and row_count < min_expected
            and (limit >= 60 or (latest_local is not None and latest_local >= target_end))
        )

        unverified = not norm.is_index and (verified is None or verified < target_end)
        need_sync = (
            force_refresh or latest_local is None or latest_local < target_end
            or needs_history_backfill or unverified
        )
        if need_sync:
            is_full_pull = latest_local is None or force_refresh or needs_history_backfill
            start_dt = (
                today_cn - timedelta(days=lookback_days)
                if is_full_pull
                else latest_local - timedelta(days=12)
            )
            prior = {}
            if latest_local is not None and not norm.is_index:
                history = await self._lake.run_async(
                    self._lake.get_prior_close_maps, [norm.standard], target_end,
                )
                prior = history.get(norm.standard, {})

            try:
                bars, source_used = await self._router.fetch_daily_bars(
                    norm.standard,
                    start_date=start_dt,
                    end_date=target_end,
                    is_index=norm.is_index,
                    adjust="none" if norm.is_index else "qfq",
                )
                rows = self._valid_daily_rows(norm.standard, bars, start_dt, target_end)
                # 复权重校准必须覆盖窗口中的每个已存交易日。
                recalibrate = bool(rows) and _qfq_requires_rebase(
                    prior, {day: row["close"] for day, row in rows.items()},
                )
                if recalibrate:
                    rebase_start = min(min(prior), today_cn - timedelta(days=lookback_days))
                    if start_dt > rebase_start or not is_full_pull:
                        bars, source_used = await self._router.fetch_daily_bars(
                            norm.standard, start_date=rebase_start, end_date=target_end,
                            is_index=False, adjust="qfq",
                        )
                        rows = self._valid_daily_rows(norm.standard, bars, rebase_start, target_end)
                    if target_end not in rows or not prior.keys() <= rows.keys():
                        raise AllProvidersFailedError("复权重校准未覆盖目标日及全部已存交易日")
                    source_used = f"{source_used}(recalibrated)"

                dates = rows.keys()
                bar_dicts = list(rows.values())
                if is_full_pull and target_end in dates and len(dates) < min_expected:
                    await self._cache.set(young_marker_key, True, ttl_seconds=21600.0)
                if dates and observing.get():
                    # 只读入口在内存合并本次行情，不覆盖持久化的复权基准。
                    fresh = pl.DataFrame(bar_dicts)
                    local = await self._lake.run_async(lambda: self._lake.get_daily_bars(
                        norm.standard, limit=limit, end_date=target_end, is_index=norm.is_index,
                        adjust=adjust if not norm.is_index else "none",
                    ))
                    if local.height and not recalibrate:
                        fresh = pl.concat([local, fresh], how="diagonal_relaxed").unique("trade_date", keep="last")
                    return fresh.sort("trade_date").tail(limit), source_used if target_end in dates else f"{source_used}(incomplete)"
                if dates:
                    def _write() -> None:
                        self._lake.upsert_daily_bars(bar_dicts, is_index=norm.is_index)
                        if not norm.is_index and target_end in dates:
                            self._lake.mark_qfq_verified_through(norm.standard, target_end)

                    await self._lake.run_async(_write)
                if target_end not in dates:
                    source_used = f"{source_used}(incomplete)"
            except AllProvidersFailedError as exc:
                if latest_local is None:
                    raise exc
                logger.warning(f"增量拉取 {norm.standard} 失败，回退本地历史缓存: {exc}")
                source_used = "local_duckdb_fallback"

        df = await self._lake.run_async(
            lambda: self._lake.get_daily_bars(
                norm.standard,
                limit=limit,
                end_date=target_end,
                is_index=norm.is_index,
                adjust=adjust if not norm.is_index else "none",
            )
        )
        return df, source_used

    async def settle_dividend_closes(
        self, pending: list[dict[str, Any]], previous: date, references: dict[str, float],
    ) -> set[str]:
        """逐只查证昨收变动。网络请求不持有数据湖写锁，不完整结果留作后续重试。"""
        if not pending or observing.get():
            return set()
        gate = asyncio.Semaphore(3)
        deadline = monotonic_time.monotonic() + 15.0

        async def reconcile(snapshot: dict[str, Any]) -> str | None:
            symbol, day = snapshot["symbol"], snapshot["trade_date"]
            async with gate:
                if references[symbol] <= 0 or monotonic_time.monotonic() >= deadline:
                    return None
                start = await self._lake.run_async(self._lake.get_oldest_trade_date, symbol)
                if start is None:
                    return None
                try:
                    async with asyncio.timeout(deadline - monotonic_time.monotonic()):
                        bars, source = await self._router.fetch_daily_bars(
                            symbol, start_date=start, end_date=day, adjust="qfq",
                        )
                except (AllProvidersFailedError, TimeoutError) as exc:
                    logger.debug(f"昨收核验延后 {symbol}: {exc}")
                    return None
                rows = self._valid_daily_rows(symbol, bars, start, day)
                if len(rows) != len(bars):
                    return None
                if await self._lake.run_async(
                    self._lake.settle_dividend_close, snapshot, previous, references[symbol], rows,
                ):
                    logger.info(f"前复权完整核验后入库 {symbol} {day}，来源 {source}，核验 {len(rows)} 日")
                    return symbol
                return None

        resolved = await asyncio.gather(*(reconcile(row) for row in pending))
        return {sym for sym in resolved if sym}

    async def sync_settled_indices(self, symbols: list[str], target: date) -> set[str]:
        """用带交易所时间的完整收盘快照校准指数末根日线。整行写入，避免拼接不同口径。"""
        if not symbols:
            return set()
        quotes, _ = await self._router.fetch_verified_spot_quotes(
            symbols, accept=lambda q: q.is_final_for(target) and q.volume > 0 and q.amount > 0,
        )
        rows = []
        for q in quotes:
            if q.symbol not in symbols or not is_index_symbol(q.symbol) or not q.is_final_for(target):
                continue
            row = {
                "symbol": q.symbol, "trade_date": target,
                "open": q.open, "high": q.high, "low": q.low, "close": q.price,
                "volume": q.volume, "amount": q.amount, "pct_chg": q.pct_chg,
            }
            if q.volume > 0 and q.amount > 0 and self._lake.valid_daily_bar(row):
                rows.append(row)
        if not rows or observing.get():
            return set()
        await self._lake.run_async(lambda: self._lake.upsert_daily_bars(rows, is_index=True))
        return {r["symbol"] for r in rows}

    def fill_missing_settled_amount(
        self, df: pl.DataFrame, quote: Any, *, is_index: bool = False, persist: bool = False
    ) -> pl.DataFrame:
        """仅当行情确认为同日终盘，且价格与成交量吻合时补日线缺项。"""
        if df.is_empty() or "symbol" not in df.columns or df["amount"][-1] is not None:
            return df
        target = trading_calendar.effective_data_trading_day()
        if (
            df["trade_date"][-1] != target
            or not trading_calendar.is_post_close_of_day()
            or not getattr(quote, "is_final_for", lambda _day: False)(target)
            or df["symbol"][-1] != quote.symbol
        ):
            return df
        final_row = {
            "symbol": quote.symbol, "trade_date": target, "amount": quote.amount, "volume": quote.volume,
            "open": quote.open, "high": quote.high, "low": quote.low, "close": quote.price,
        }
        if (
            quote.amount <= 0 or quote.volume <= 0 or not self._lake.valid_daily_bar(final_row)
            or any(abs(float(df[k][-1]) - final_row[k]) > 0.0001 for k in ("open", "high", "low", "close"))
            or abs(float(df["volume"][-1]) - quote.volume) > 1
        ):
            return df
        if persist and not observing.get():
            self._lake.fill_missing_bar_amount(final_row, is_index=is_index)
        return df.with_columns(
            pl.when(pl.col("trade_date") == target)
            .then(pl.lit(quote.amount))
            .otherwise(pl.col("amount"))
            .alias("amount")
        )

    def fuse_live_quote_into_df(
        self,
        df: pl.DataFrame,
        quote: Any,
        *,
        is_index: bool = False,
        persist_post_market: bool = False,
    ) -> pl.DataFrame:
        """DATA-FIX-02：将实时/收盘快照无缝融合至日 K 线最后一根，彻底消除顶栏现价与 K 线/均线/筹码上下打架。"""
        if quote is None or float(getattr(quote, "price", 0.0) or 0.0) <= 0:
            return df
        px = float(quote.price)
        op = float(getattr(quote, "open", 0.0) or 0.0) or px
        hi = max(float(getattr(quote, "high", 0.0) or 0.0), op, px)
        lo_raw = float(getattr(quote, "low", 0.0) or 0.0)
        lo = min(lo_raw, op, px) if lo_raw > 0 else min(op, px)
        vol = float(getattr(quote, "volume", 0.0) or 0.0)
        amt = float(getattr(quote, "amount", 0.0) or 0.0)
        pct = float(getattr(quote, "pct_chg", 0.0) or 0.0)
        turn = getattr(quote, "turnover_rate", None)
        sym = str(getattr(quote, "symbol", "") or "")
        if vol <= 0 and amt <= 0:
            return df

        eff_td = trading_calendar.effective_data_trading_day()
        ts = getattr(quote, "exchange_timestamp", None) or getattr(quote, "updated_at", None)
        if ts is None or ts.tzinfo is None or ts.astimezone(CN_TZ).date() != eff_td:
            return df
        settled = trading_calendar.is_post_close_of_day()
        if settled and not getattr(quote, "is_final_for", lambda _day: False)(eff_td):
            return df
        # 已有同日历史 K 线时保留已结算数据，不让快照覆盖历史价格和真实成交额。
        if settled and not df.is_empty() and df["trade_date"][-1] >= eff_td:
            return self.fill_missing_settled_amount(
                df, quote, is_index=is_index, persist=persist_post_market
            )
        if not is_index and not df.is_empty():
            expected_prev = float(getattr(quote, "prev_close", 0.0) or 0.0)
            previous = df.filter(pl.col("trade_date") < eff_td)
            if expected_prev > 0 and not previous.is_empty():
                if abs(float(previous["close"][-1]) - expected_prev) / expected_prev > 0.0015:
                    # 不把除权基准可能不同的快照拼到历史序列中。
                    return df
        row_dict: dict[str, Any] = {
            "symbol": sym,
            "trade_date": eff_td,
            "open": round(op, 4),
            "high": round(hi, 4),
            "low": round(lo, 4),
            "close": round(px, 4),
            "volume": vol,
            "amount": amt if amt > 0 else None,
            "pct_chg": round(pct, 2),
        }
        if not is_index:
            row_dict["turnover_rate"] = round(float(turn), 2) if turn is not None else None
            row_dict["adj_factor"] = 1.0

        # 仅在当日 15:00 收盘定格后（严禁在 11:30-13:00 午休时段）回写 DuckDB，防止半日量价永久污染日线
        if not observing.get() and persist_post_market and settled and amt > 0 and sym:
            try:
                self._lake.upsert_daily_bars([row_dict], is_index=is_index, keep_existing=True)
            except Exception:  # noqa: BLE001
                pass

        if df.is_empty():
            return pl.DataFrame([row_dict])

        # 有些历史源整列不提供成交额或换手率，Polars 会推断为 Null。
        # 合并时求公共类型，保留历史空值和实时数值，不用缺失列的类型强制转换快照。
        existing = df.filter(pl.col("trade_date") != eff_td)
        today = pl.DataFrame([{column: row_dict.get(column) for column in df.columns}])
        return pl.concat([existing, today], how="vertical_relaxed").sort("trade_date")

    def _valid_daily_rows(
        self, symbol: str, bars: list[DailyBar], start: date, target: date,
    ) -> dict[date, dict[str, Any]]:
        rows = {}
        for bar in bars:
            if bar.symbol == symbol and start <= bar.trade_date <= target:
                row = bar.model_dump()
                if self._lake.valid_daily_bar(row):
                    rows[bar.trade_date] = row
        return rows

    async def _merge_daily_batch(
        self, requested: list[str], batch: dict[str, list[DailyBar]], start: date,
        target: date, *, is_index: bool = False,
    ) -> dict[str, int]:
        """只使用请求内的标的，返回已覆盖目标日的标的及本批有效天数。"""
        symbols = [s for s in dict.fromkeys(requested) if batch.get(s)]
        history = {} if is_index else await self._lake.run_async(
            self._lake.get_prior_close_maps, symbols, target,
        )
        all_rows = []
        coverage = {}
        for sym in symbols:
            rows = self._valid_daily_rows(sym, batch[sym], start, target)
            if not rows:
                continue
            prior = history.get(sym, {})
            if _qfq_requires_rebase(prior, {d: row["close"] for d, row in rows.items()}):
                # 缺失重叠日或复权窗口不完整时交给单票回补，避免批量覆盖半段历史。
                if target not in rows or not prior.keys() <= rows.keys():
                    continue
            all_rows.extend(rows.values())
            if target in rows:
                coverage[sym] = len(rows)

        if all_rows and not observing.get():
            def persist():
                self._lake.upsert_daily_bars(all_rows, is_index=is_index)
                if not is_index:
                    for sym in coverage:
                        self._lake.mark_qfq_verified_through(sym, target)

            await self._lake.run_async(persist)
        return coverage

    async def ensure_daily_bars_batch(
        self,
        symbols: list[str],
        *,
        lookback_days: int = 120,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> tuple[set[str], str]:
        """优先利用原生批量历史 K 线通道（如扶摇 10 标/次）一次性补齐多只标的日线并写入数据湖。"""
        if not is_index and adjust != "qfq":
            raise ValueError("批量股票入库只接受前复权日线")
        if not symbols or self._router is None or not hasattr(self._router, "fetch_daily_bars_batch"):
            return set(), "none"
        today_cn = trading_calendar.today_cn()
        # 股票批量通道共用一个截止日，不能把盘后定价尚未结束的半成品标为已核验。
        target_end = trading_calendar.latest_completed_trading_day() if is_index else latest_closed_trading_day()
        start_dt = today_cn - timedelta(days=lookback_days)
        batch_map, batch_src = await self._router.fetch_daily_bars_batch(
            symbols,
            start_date=start_dt,
            end_date=target_end,
            is_index=is_index,
            adjust=adjust,
        )
        if not batch_map:
            return set(), "none"

        coverage = await self._merge_daily_batch(
            symbols, batch_map, start_dt, target_end, is_index=is_index,
        )
        return set(coverage), batch_src

    async def hydrate_lake_batch(self, batch_size: int = 60) -> int:
        """分页轮询有缺口的证券，优先走原生批量日线通道（5-10x 提速），缺口回退单票并发补齐。"""
        now_t = datetime.now(CN_TZ).time()
        if time(9, 15) <= now_t <= time(9, 35) or self._hydrate_lock.locked():
            return 0
        target_dt = latest_closed_trading_day()
        async with self._hydrate_lock:
            page = await self._lake.run_async(
                self._lake.list_daily_hydration_candidates,
                target_dt, min_bars=60, after_symbol=self._hydrate_cursor, limit=batch_size,
            )
            self._hydrate_cursor = page[-1] if len(page) == batch_size else ""
            return await self._hydrate_history_page(page, target_dt)

    async def hydrate_breadth_history(self, target: date, required: int) -> None:
        """与定时回补共用锁和复权校验，按实际入库样本数决定何时停止。"""
        async with self._hydrate_lock:
            ready = await self._lake.run_async(self._lake.get_breadth_sample_count, target)
            if ready >= required:
                return
            gaps = await self._lake.run_async(self._lake.list_breadth_history_gaps, target)
            offset = 0
            batch_size = min(60, required - ready)
            while offset < len(gaps) and ready < required:
                if latest_closed_trading_day() != target:
                    break
                page = gaps[offset:offset + batch_size]
                offset += len(page)
                await self._hydrate_history_page(page, target)
                # 通用回补按 60 根计成功，宽度按 15 根，不能把下载成功数当作宽度进度。
                updated = await self._lake.run_async(self._lake.get_breadth_sample_count, target)
                # 若尾批遇到次新股或冷却中的标的，用完整批次继续找，避免逐只扫描全库。
                batch_size = min(60, required - updated) if updated > ready else 60
                ready = updated

    async def _hydrate_history_page(self, page: list[str], target_dt: date) -> int:
        now_s = monotonic_time.monotonic()
        self._hydrate_next_attempt = {
            sym: retry for sym, retry in self._hydrate_next_attempt.items() if retry > now_s
        }
        candidates = [sym for sym in page if sym not in self._hydrate_next_attempt]
        if not candidates:
            return 0

        # 过滤已知次新股，避免重复无效拉取
        active_candidates: list[str] = []
        for sym in candidates:
            if (await self._cache.get(f"kline:young_ipo:{sym}")) is True:
                continue
            active_candidates.append(sym)
        if not active_candidates:
            return 0

        hydrated_syms: set[str] = set()
        # 1. 优先尝试原生批量历史日线（扶摇 `historical-batch` 10 只/次，60 股仅需 6 次 HTTP + 1 次 DuckDB 写入）
        today_cn = trading_calendar.today_cn()
        start_dt = today_cn - timedelta(days=360)
        batch_map: dict[str, list[Any]] = {}
        batch_src = "none"
        if self._router is not None and hasattr(self._router, "fetch_daily_bars_batch"):
            batch_map, batch_src = await self._router.fetch_daily_bars_batch(
                active_candidates,
                start_date=start_dt,
                end_date=target_dt,
                is_index=False,
                adjust="qfq",
            )
        if batch_map:
            coverage = await self._merge_daily_batch(active_candidates, batch_map, start_dt, target_dt)
            for sym, count in coverage.items():
                if count >= 60:
                    hydrated_syms.add(sym)
                else:
                    await self._cache.set(f"kline:young_ipo:{sym}", True, ttl_seconds=21600.0)
            logger.debug(
                f"[批量补齐] {batch_src} 覆盖目标日 {len(coverage)} 只，"
                f"达标 {len(hydrated_syms)}/{len(active_candidates)} 只"
            )

        # 2. 对批量未命中或数据不完整的剩余标的，平滑回落原有单票并发通道
        remaining = [
            sym
            for sym in active_candidates
            if sym not in hydrated_syms and (await self._cache.get(f"kline:young_ipo:{sym}")) is not True
        ]
        sem = asyncio.Semaphore(6)

        async def _sync_one(sym: str) -> bool:
            async with sem:
                try:
                    df, source = await self.ensure_daily_bars(
                        sym, lookback_days=360, limit=180, adjust="qfq", force_refresh=True
                    )
                    return (
                        len(df) >= 60 and df["trade_date"][-1] == target_dt
                        and source != "local_duckdb_fallback" and "(incomplete)" not in source
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"历史日线补齐失败 [{sym}]: {exc}")
                    return False

        if remaining:
            results = await asyncio.gather(*[_sync_one(sym) for sym in remaining])
            for sym, ok in zip(remaining, results, strict=True):
                if ok:
                    hydrated_syms.add(sym)
                else:
                    self._hydrate_next_attempt[sym] = now_s + 900.0

        hydrated = len(hydrated_syms)
        if hydrated:
            logger.info(f"[后台自动水合] 本批次补齐 {hydrated}/{len(candidates)} 只股票日线")
        return hydrated

    async def ensure_period_bars(
        self,
        symbol: str,
        period: str = "day",
        limit: int = 240,
        adjust: str = "qfq",
        force_refresh: bool = False,
    ) -> tuple[pl.DataFrame, str]:
        """获取任意周期 K 线 DataFrame（支持 1m分时含VWAP / 5m / 15m / 30m / 60m / day / week / month）。"""
        if period == "day":
            return await self.ensure_daily_bars(
                symbol=symbol,
                lookback_days=max(420, int(limit * 1.8)),
                limit=limit,
                adjust=adjust,
                force_refresh=force_refresh,
            )

        is_index = is_index_symbol(symbol)
        norm = normalize_symbol(symbol, is_index=is_index)
        eff_day = trading_calendar.effective_data_trading_day().isoformat()
        is_live = trading_calendar.is_market_live()
        cache_key = f"period_kline:v4:{eff_day}:{norm.standard}:{period}:{adjust}:{limit}"
        ttl = 8.0 if period in ("1m", "5m", "15m") and is_live else 90.0
        stale_ttl = 45.0 if period == "1m" and is_live else 600.0

        async def _load_period() -> tuple[pl.DataFrame, str]:
            req_count = 300 if period == "1m" else limit
            rows, source = await self._router.fetch_period_bars(
                norm.standard,
                period=period,
                count=req_count,
                is_index=norm.is_index,
                adjust=adjust,
            )
            df = self._rows_to_period_df(rows, limit=limit, period=period)
            return df, f"{source}({period})"

        try:
            return await self._cache.get_or_swr(
                cache_key,
                _load_period,
                ttl_seconds=ttl,
                stale_ttl_seconds=stale_ttl,
                force_refresh=force_refresh,
                validator=lambda r: not r[0].is_empty(),
            )
        except Exception as exc:  # noqa: BLE001
            # 若周线/月线远端接口瞬时超时，直接由本地高可靠日 K 向量化重采样生成
            if period in ("week", "month"):
                daily_df, d_src = await self.ensure_daily_bars(
                    symbol=norm.standard,
                    lookback_days=1200,
                    limit=900,
                    adjust=adjust,
                )
                resampled = self._resample_daily_to_period(daily_df, period=period, limit=limit)
                return resampled, f"{d_src}(resampled_{period})"
            raise exc

    @staticmethod
    def _rows_to_period_df(
        rows: list[dict[str, Any]], limit: int = 240, period: str = "day"
    ) -> pl.DataFrame:
        if not rows:
            return pl.DataFrame()
        if period == "1m":
            # 1m 分时严格保留最新单一交易日 09:30~15:00 完整序列，严禁 .tail(240) 截掉早盘 09:30 开盘段！
            latest_date = max(str(r["time"])[:10] for r in rows if r.get("time"))
            filtered_1m: list[dict[str, Any]] = []
            for r in rows:
                t_s = str(r.get("time") or "").replace("T", " ").strip()
                if not t_s.startswith(latest_date):
                    continue
                hhmm = t_s[11:16] if len(t_s) >= 16 else ""
                if hhmm and not (("09:30" <= hhmm <= "11:30") or ("13:00" <= hhmm <= "15:00")):
                    continue
                filtered_1m.append(r)
            if filtered_1m:
                rows = sorted(filtered_1m, key=lambda x: str(x["time"]))

        has_vwap = any("vwap" in r and r["vwap"] is not None for r in rows)
        schema: dict[str, pl.DataType] = {
            "trade_date": pl.String,
            "open": pl.Float64,
            "high": pl.Float64,
            "low": pl.Float64,
            "close": pl.Float64,
            "volume": pl.Float64,
            "amount": pl.Float64,
        }
        if has_vwap:
            schema["vwap"] = pl.Float64
        norm_rows = []
        for r in rows:
            item = {
                "trade_date": str(r["time"]),
                "open": float(r["open"]),
                "high": float(r["high"]),
                "low": float(r["low"]),
                "close": float(r["close"]),
                "volume": float(r.get("volume") or 0.0),
                "amount": float(r["amount"]) if r.get("amount") is not None else None,
            }
            if has_vwap:
                item["vwap"] = float(r.get("vwap") or r["close"])
            norm_rows.append(item)
        df_out = pl.DataFrame(norm_rows, schema=schema)
        return df_out if period == "1m" else df_out.tail(limit)

    @staticmethod
    def _resample_daily_to_period(
        daily_df: pl.DataFrame, period: str, limit: int = 240
    ) -> pl.DataFrame:
        if daily_df.is_empty():
            return pl.DataFrame()
        every = "1w" if period == "week" else "1mo"
        sorted_df = daily_df.sort("trade_date")
        grouped = (
            sorted_df.group_by_dynamic("trade_date", every=every)
            .agg(
                [
                    pl.col("trade_date").last().alias("bar_date"),
                    pl.col("open").first().alias("open"),
                    pl.col("high").max().alias("high"),
                    pl.col("low").min().alias("low"),
                    pl.col("close").last().alias("close"),
                    pl.col("volume").sum().alias("volume"),
                    pl.when(pl.col("amount").null_count() == 0).then(pl.col("amount").sum()).alias("amount"),
                ]
            )
            .sort("bar_date")
            .tail(limit)
        )
        return grouped.select(
            [
                pl.col("bar_date").cast(pl.String).alias("trade_date"),
                "open",
                "high",
                "low",
                "close",
                "volume",
                "amount",
            ]
        )
