"""市场元数据、多周期 K 线与除权连续性守卫同步服务（MarketSyncService, OPT-02 & OPT-13）。

核心升级：
1. OPT-02 重叠窗口除权连续性自检（Overlap Continuity Guard）：
   - 增量同步时多拉取最近 10 日重叠窗口，自动比对重叠交易日收盘价与 DuckDB 已存收盘价；
   - 若误差 > 0.15%（判定发生分红派息/送转除权），自动升级为全窗口幂等重拉覆盖，彻底根除前复权拼接断崖假缺口！
2. OPT-13 全周期 K 线支持：
   - 统一支持 `1m(分时含VWAP均价线) / 5m / 15m / 30m / 60m / day / week / month` 多周期数据获取与热缓存。
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import polars as pl
else:
    pl = lazy_module("polars")
from app.core.symbol import MarketBoard, is_index_symbol, normalize_symbol
from app.providers.base import SecurityInfo
from app.providers.router import AllProvidersFailedError, DataRouter
from app.storage.cache import MemoryTTLCache, hot_cache
from app.storage.db import DatabaseManager, to_pinyin_abbr
from app.storage.lake import MarketDataLake
from app.storage.models import Security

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

    async def sync_security_directory(self) -> dict[str, object]:
        """同步全市场 A 股与主流场内 ETF 代码、名称与拼音首字母缩写至 SQLite（FIX-08）。"""
        items, source = await self._router.fetch_security_list()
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

        now = datetime.now(UTC)
        async with self._db.session() as sess:
            existing_rows = (await sess.execute(select(Security))).scalars().all()
            existing_map = {row.symbol: row for row in existing_rows}

            for item in merged_items:
                abbr = to_pinyin_abbr(item.name)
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
                    sess.add(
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
        logger.info(f"全市场证券与场内 ETF 目录同步完成: {len(merged_items)} 条 [source={source}]")
        return {"synced": len(merged_items), "source": source}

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
        latest_local, row_count = await self._lake.run_async(
            lambda: self._lake.get_bar_stats(norm.standard, is_index=norm.is_index)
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

        need_sync = force_refresh or latest_local is None or latest_local < target_end or needs_history_backfill
        if need_sync:
            is_full_pull = latest_local is None or force_refresh or needs_history_backfill
            start_dt = (
                today_cn - timedelta(days=lookback_days)
                if is_full_pull
                else latest_local - timedelta(days=12)
            )
            old_closes = (
                {}
                if is_full_pull
                else await self._lake.run_async(
                    lambda: self._lake.get_close_map(norm.standard, limit=15, is_index=norm.is_index)
                )
            )

            try:
                bars, source_used = await self._router.fetch_daily_bars(
                    norm.standard,
                    start_date=start_dt,
                    end_date=target_end,
                    is_index=norm.is_index,
                    adjust="qfq",
                )
                # 若全量回拉返回条数依然少于预期，说明系次新股，缓存标记 6 小时避免重复全拉
                if is_full_pull and bars and len(bars) < min_expected:
                    await self._cache.set(young_marker_key, True, ttl_seconds=21600.0)
                # OPT-02 重叠窗口除权跳变守卫：若历史重叠日收盘价偏差 > 0.15%，说明期间发生除权派息，立即触发全量重拉覆盖
                if bars and old_closes and not norm.is_index:
                    today_dt = today_cn
                    discontinuity_detected = False
                    for b in bars:
                        if b.trade_date < today_dt and b.trade_date in old_closes:
                            old_c = old_closes[b.trade_date]
                            if old_c > 0 and abs(b.close - old_c) / old_c > 0.0015:
                                discontinuity_detected = True
                                logger.info(
                                    f"[OPT-02 除权守卫] {norm.standard} 在 {b.trade_date} 检测到复权基准变化 "
                                    f"(旧={old_c:.4f}, 新={b.close:.4f})，自动执行全窗口历史幂等重同步"
                                )
                                break
                    if discontinuity_detected:
                        bars, source_used = await self._router.fetch_daily_bars(
                            norm.standard,
                            start_date=today_cn - timedelta(days=lookback_days),
                            end_date=target_end,
                            is_index=False,
                            adjust="qfq",
                        )
                        source_used = f"{source_used}(recalibrated)"

                # W1-01：非盘后严格过滤当日未收盘半日 K 线，仅将已收盘历史日线写入 DuckDB
                bars_to_persist = (
                    bars
                    if is_post_close
                    else [b for b in bars if b.trade_date < today_cn]
                )
                if bars_to_persist:
                    bar_dicts = [b.model_dump() for b in bars_to_persist]
                    await self._lake.run_async(
                        lambda: self._lake.upsert_daily_bars(bar_dicts, is_index=norm.is_index)
                    )
            except AllProvidersFailedError as exc:
                if latest_local is None:
                    raise exc
                logger.warning(f"增量拉取 {norm.standard} 失败，回退本地历史缓存: {exc}")
                source_used = "local_duckdb_fallback"

        df = await self._lake.run_async(
            lambda: self._lake.get_daily_bars(
                norm.standard,
                limit=limit,
                is_index=norm.is_index,
                adjust=adjust if not norm.is_index else "none",
            )
        )
        return df, source_used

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
        row_dict: dict[str, Any] = {
            "symbol": sym,
            "trade_date": eff_td,
            "open": round(op, 4),
            "high": round(hi, 4),
            "low": round(lo, 4),
            "close": round(px, 4),
            "volume": vol,
            "amount": amt,
            "pct_chg": round(pct, 2),
        }
        if not is_index:
            row_dict["turnover_rate"] = round(float(turn), 2) if turn is not None else None
            row_dict["adj_factor"] = 1.0

        # 仅在当日 15:00 收盘定格后（严禁在 11:30-13:00 午休时段）回写 DuckDB，防止半日量价永久污染日线
        if persist_post_market and trading_calendar.is_post_close_of_day() and amt > 0 and sym:
            try:
                self._lake.upsert_daily_bars([row_dict], is_index=is_index)
            except Exception:  # noqa: BLE001
                pass

        if df.is_empty():
            return pl.DataFrame([row_dict])

        cols = df.columns
        new_row_aligned = {c: row_dict.get(c, None) for c in cols}
        # 确保已有列类型严格对齐
        existing = df.filter(pl.col("trade_date") != eff_td)
        schema_map = dict(zip(df.columns, df.dtypes, strict=False))
        typed_row: dict[str, Any] = {}
        for c, dtype in schema_map.items():
            v = new_row_aligned.get(c)
            if v is None:
                typed_row[c] = None
            elif dtype == pl.Date and isinstance(v, date):
                typed_row[c] = v
            elif dtype == pl.String:
                typed_row[c] = str(v)
            else:
                typed_row[c] = float(v)
        today_df = pl.DataFrame([typed_row], schema=schema_map)
        return pl.concat([existing, today_df], how="vertical").sort("trade_date")

    async def hydrate_lake_batch(self, batch_size: int = 60) -> int:
        """DATA-FIX-02：后台渐进式历史日线水合，自动补齐不足 60 根或近期存在断档的活跃标的日线。"""
        now_t = datetime.now(CN_TZ).time()
        # 避开 09:15-09:35 竞价高峰，优先把通道留给盘前与开盘行情
        if time(9, 15) <= now_t <= time(9, 35):
            return 0
        today_cn = trading_calendar.today_cn()
        target_dt = (
            trading_calendar.last_trading_day(today_cn)
            if trading_calendar.is_post_close_of_day()
            else trading_calendar.previous_trading_day(today_cn)
        )
        candidates = await self._lake.run_async(
            lambda: self._lake.list_stale_active_symbols(
                target_date=target_dt, min_bars=60, limit=batch_size
            )
        )
        if not candidates:
            return 0
        sem = asyncio.Semaphore(6)
        hydrated = 0

        async def _sync_one(sym: str) -> bool:
            async with sem:
                try:
                    await self.ensure_daily_bars(
                        sym, lookback_days=360, limit=180, adjust="qfq", force_refresh=True
                    )
                    return True
                except Exception:  # noqa: BLE001
                    return False

        results = await asyncio.gather(*[_sync_one(s) for s in candidates])
        hydrated = sum(1 for ok in results if ok)
        if hydrated > 0:
            logger.info(f"[后台自动水合] 本批次静默补齐 {hydrated}/{len(candidates)} 只股票完整日线")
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
                "amount": float(r.get("amount") or 0.0),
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
                    pl.col("amount").sum().alias("amount"),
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
