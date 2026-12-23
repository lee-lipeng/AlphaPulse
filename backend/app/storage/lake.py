"""L2 本地分析型量化数据湖（DuckDB + Parquet）。

负责高频读写全市场历史日 K 线、指数日线、估值横截面、真实主力资金流及宏观择时序列：
- 列式存储 + 向量化执行，全市场 5000+ 股票策略扫描控制在秒级；
- 内置单事务分块批量参数化写入与线程锁保障并发安全。
"""

from __future__ import annotations

import asyncio
import math
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

import duckdb
from loguru import logger

from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import polars as pl
else:
    pl = lazy_module("polars")

_T = TypeVar("_T")

# 允许动态拼接的表名白名单与合法 SQL 标识符正则（防范 SQL 注入与静态审计告警）
_ALLOWED_LAKE_TABLES: frozenset[str] = frozenset(
    {
        "daily_bars",
        "index_daily_bars",
        "sentiment_daily",
        "etf_share_daily",
        "market_breadth_daily",
        "daily_valuation_snapshot",
        "capital_flow_daily",
        "macro_market_daily",
        "global_macro_series",
        "cftc_cot_weekly",
        "global_rate_path_snapshots",
        "global_economic_calendar",
        "auction_ticks",
        "option_daily_stats",
        "cffex_inst_positions",
        "option_lhb_daily",
        "intraday_sector_timeline",
        "intraday_sentiment_timeline",
        "intraday_focus_bars_1m",
        "hot_rank_daily",
        "stock_gene_snapshot",
    }
)
_SQL_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$")


class MarketDataLake:
    """基于 DuckDB 的本地量化时序数据湖。"""

    def __init__(self, db_path: Path, parquet_dir: Path) -> None:
        self._db_path = db_path
        self._parquet_dir = parquet_dir
        self._lock = threading.RLock()
        self._conn: duckdb.DuckDBPyConnection | None = None
        # 专用单线程 DuckDB 执行池：供异步路由安全卸载同步查询，彻底避免主事件循环等锁卡死
        self._executor: ThreadPoolExecutor | None = None
        self._stats_cache: tuple[float, dict[str, int]] | None = None

    def _get_executor(self) -> ThreadPoolExecutor:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="duckdb-lake")
        return self._executor

    async def run_async(self, fn: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
        """在专用工作线程上执行 DuckDB 同步查询/写入，防止阻塞 AsyncIO 主事件循环。"""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._get_executor(), lambda: fn(*args, **kwargs))

    def initialize(self) -> None:
        """初始化连接并创建核心量化时序表（含 v2.1 全市场估值、真实资金流与宏观基差表）。"""
        with self._lock:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            self._parquet_dir.mkdir(parents=True, exist_ok=True)
            self._conn = duckdb.connect(str(self._db_path))
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_bars (
                    symbol        VARCHAR NOT NULL,
                    trade_date    DATE    NOT NULL,
                    open          DOUBLE  NOT NULL,
                    high          DOUBLE  NOT NULL,
                    low           DOUBLE  NOT NULL,
                    close         DOUBLE  NOT NULL,
                    volume        DOUBLE  NOT NULL,
                    amount        DOUBLE,
                    pct_chg       DOUBLE,
                    turnover_rate DOUBLE,
                    adj_factor    DOUBLE  DEFAULT 1.0,
                    PRIMARY KEY (symbol, trade_date)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_qfq_verified (
                    symbol           VARCHAR PRIMARY KEY,
                    last_verified    DATE NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS index_daily_bars (
                    symbol     VARCHAR NOT NULL,
                    trade_date DATE    NOT NULL,
                    open       DOUBLE  NOT NULL,
                    high       DOUBLE  NOT NULL,
                    low        DOUBLE  NOT NULL,
                    close      DOUBLE  NOT NULL,
                    volume     DOUBLE  NOT NULL,
                    amount     DOUBLE,
                    pct_chg    DOUBLE,
                    PRIMARY KEY (symbol, trade_date)
                );
                """
            )
            # Schema-only migration; historic non-null values cannot be classified without source metadata.
            for bar_table in ("daily_bars", "index_daily_bars"):
                self._conn.execute(f"ALTER TABLE {bar_table} ALTER COLUMN amount DROP NOT NULL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sentiment_daily (
                    trade_date         DATE    PRIMARY KEY,
                    score              DOUBLE  NOT NULL,
                    stage              VARCHAR NOT NULL,
                    limit_up_count     INTEGER NOT NULL,
                    limit_down_count   INTEGER NOT NULL,
                    broken_board_rate  DOUBLE  NOT NULL,
                    max_continuous     INTEGER NOT NULL,
                    prev_zt_premium    DOUBLE  NOT NULL,
                    promotion_rate     DOUBLE  NOT NULL,
                    up_ratio           DOUBLE  NOT NULL,
                    total_amount_yi    DOUBLE  NOT NULL,
                    index_pct_chg      DOUBLE  DEFAULT 0.0,
                    source             VARCHAR DEFAULT 'live'
                );
                """
            )
            # 历史旧库平滑升级：既有旧行标记为 legacy，便于真实历史校准器清洗与重算
            self._conn.execute(
                """
                ALTER TABLE sentiment_daily
                ADD COLUMN IF NOT EXISTS source VARCHAR DEFAULT 'legacy'
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS etf_share_daily (
                    symbol         VARCHAR NOT NULL,
                    trade_date     DATE    NOT NULL,
                    shares         DOUBLE  NOT NULL,
                    nav            DOUBLE  NOT NULL,
                    net_flow_yuan  DOUBLE  NOT NULL,
                    close          DOUBLE  NOT NULL,
                    amount         DOUBLE  NOT NULL,
                    pct_chg        DOUBLE  DEFAULT 0.0,
                    source         VARCHAR DEFAULT 'official',
                    PRIMARY KEY (symbol, trade_date)
                );
                """
            )
            # 历史旧库平滑升级：旧库既有记录自动标记为 legacy，待交易所官方日度回补后自动清洗
            self._conn.execute(
                """
                ALTER TABLE etf_share_daily
                ADD COLUMN IF NOT EXISTS source VARCHAR DEFAULT 'legacy'
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS market_breadth_daily (
                    trade_date       DATE    PRIMARY KEY,
                    pct_above_ma20   DOUBLE,
                    pct_above_ma60   DOUBLE,
                    pct_above_ma120  DOUBLE,
                    pct_above_ma250  DOUBLE,
                    nh_count         INTEGER NOT NULL,
                    nl_count         INTEGER NOT NULL,
                    nh_nl_diff       INTEGER NOT NULL,
                    regime           VARCHAR NOT NULL
                );
                """
            )
            # 兼容既有库：允许长周期均线宽度在样本不足时写入 NULL（W1-11）
            for _ma_col in ("pct_above_ma20", "pct_above_ma60", "pct_above_ma120", "pct_above_ma250"):
                try:
                    self._conn.execute(
                        f"ALTER TABLE market_breadth_daily ALTER COLUMN {_ma_col} DROP NOT NULL"
                    )
                except Exception:  # noqa: BLE001
                    pass
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_valuation_snapshot (
                    symbol        VARCHAR NOT NULL,
                    trade_date    DATE    NOT NULL,
                    name          VARCHAR DEFAULT '',
                    close         DOUBLE  NOT NULL,
                    pct_chg       DOUBLE  DEFAULT 0.0,
                    amount        DOUBLE  DEFAULT 0.0,
                    turnover_rate DOUBLE,
                    volume_ratio  DOUBLE,
                    pe_ttm        DOUBLE,
                    pb            DOUBLE,
                    total_mv      DOUBLE,
                    circ_mv       DOUBLE,
                    is_st         BOOLEAN DEFAULT FALSE,
                    is_suspended  BOOLEAN DEFAULT FALSE,
                    PRIMARY KEY (symbol, trade_date)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS capital_flow_daily (
                    symbol          VARCHAR NOT NULL,
                    trade_date      DATE    NOT NULL,
                    name            VARCHAR DEFAULT '',
                    pct_chg         DOUBLE  DEFAULT 0.0,
                    main_net        DOUBLE  NOT NULL,
                    main_net_ratio  DOUBLE  DEFAULT 0.0,
                    super_large_net DOUBLE  DEFAULT 0.0,
                    large_net       DOUBLE  DEFAULT 0.0,
                    mid_net         DOUBLE  DEFAULT 0.0,
                    small_net       DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (symbol, trade_date)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS macro_market_daily (
                    trade_date        DATE   PRIMARY KEY,
                    cn10y_yield       DOUBLE,
                    hs300_pe          DOUBLE,
                    erp_pct           DOUBLE,
                    margin_balance_yi DOUBLE,
                    margin_net_buy_yi DOUBLE,
                    hsgt_turnover_yi  DOUBLE,
                    usd_cnh           DOUBLE,
                    if_basis          DOUBLE,
                    ic_basis          DOUBLE,
                    im_basis          DOUBLE
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS auction_ticks (
                    symbol         VARCHAR NOT NULL,
                    trade_date     DATE    NOT NULL,
                    phase          VARCHAR NOT NULL, -- '0919_trial' | '0920_locked' | '0925_final'
                    tick_time      VARCHAR NOT NULL,
                    price          DOUBLE  NOT NULL,
                    prev_close     DOUBLE  NOT NULL,
                    open_pct       DOUBLE  NOT NULL,
                    matched_vol    DOUBLE  DEFAULT 0.0,
                    matched_amount DOUBLE  DEFAULT 0.0,
                    bid1_vol       DOUBLE  DEFAULT 0.0,
                    ask1_vol       DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (symbol, trade_date, phase)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS option_daily_stats (
                    underlying       VARCHAR NOT NULL,
                    trade_date       DATE    NOT NULL,
                    name             VARCHAR DEFAULT '',
                    exchange         VARCHAR DEFAULT '',
                    contract_count   INTEGER DEFAULT 0,
                    total_volume     DOUBLE  DEFAULT 0.0,
                    call_volume      DOUBLE  DEFAULT 0.0,
                    put_volume       DOUBLE  DEFAULT 0.0,
                    volume_pcr       DOUBLE  DEFAULT 0.0,
                    total_oi         DOUBLE  DEFAULT 0.0,
                    call_oi          DOUBLE  DEFAULT 0.0,
                    put_oi           DOUBLE  DEFAULT 0.0,
                    oi_pcr           DOUBLE  DEFAULT 0.0,
                    total_amount_wan DOUBLE  DEFAULT 0.0,
                    qvix             DOUBLE,
                    PRIMARY KEY (underlying, trade_date)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cffex_inst_positions (
                    product    VARCHAR NOT NULL,
                    trade_date DATE    NOT NULL,
                    broker     VARCHAR NOT NULL,
                    volume     DOUBLE  DEFAULT 0.0,
                    volume_chg DOUBLE  DEFAULT 0.0,
                    long_oi    DOUBLE  DEFAULT 0.0,
                    long_chg   DOUBLE  DEFAULT 0.0,
                    short_oi   DOUBLE  DEFAULT 0.0,
                    short_chg  DOUBLE  DEFAULT 0.0,
                    net_oi     DOUBLE  DEFAULT 0.0,
                    net_chg    DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (product, trade_date, broker)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS option_lhb_daily (
                    underlying VARCHAR NOT NULL,
                    trade_date DATE    NOT NULL,
                    trade_type VARCHAR NOT NULL,
                    broker     VARCHAR NOT NULL,
                    rank       INTEGER DEFAULT 0,
                    qty        DOUBLE  DEFAULT 0.0,
                    qty_change DOUBLE  DEFAULT 0.0,
                    net_qty    DOUBLE  DEFAULT 0.0,
                    ratio      DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (underlying, trade_date, trade_type, broker)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lake_meta (
                    key   VARCHAR PRIMARY KEY,
                    value VARCHAR NOT NULL
                );
                """
            )
            # 全球宏观经济分析模块（Phase 1 MVP + Phase 2 预留表结构，支持 Point-in-Time release_date 防前视偏差）
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS global_macro_series (
                    series_id    VARCHAR NOT NULL,
                    obs_date     DATE    NOT NULL,
                    value        DOUBLE  NOT NULL,
                    release_date DATE,
                    region       VARCHAR DEFAULT 'GLOBAL',
                    category     VARCHAR DEFAULT 'macro',
                    frequency    VARCHAR DEFAULT 'daily',
                    unit         VARCHAR DEFAULT '',
                    source       VARCHAR DEFAULT '',
                    updated_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (series_id, obs_date)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cftc_cot_weekly (
                    report_type       VARCHAR NOT NULL,
                    market_code       VARCHAR NOT NULL,
                    report_date       DATE    NOT NULL,
                    market_name       VARCHAR DEFAULT '',
                    asset_class       VARCHAR DEFAULT '',
                    open_interest     DOUBLE  DEFAULT 0.0,
                    asset_mgr_net     DOUBLE,
                    lev_funds_net     DOUBLE,
                    dealer_net        DOUBLE,
                    managed_money_net DOUBLE,
                    net_chg_1w        DOUBLE,
                    cot_pctile_52w    DOUBLE,
                    cot_zscore_156w   DOUBLE,
                    source            VARCHAR DEFAULT 'cftc',
                    PRIMARY KEY (report_type, market_code, report_date)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS global_rate_path_snapshots (
                    snapshot_date  DATE    NOT NULL,
                    central_bank   VARCHAR NOT NULL,
                    meeting_date   DATE    NOT NULL,
                    current_rate   DOUBLE,
                    implied_rate   DOUBLE,
                    prob_cut_50bp  DOUBLE,
                    prob_cut_25bp  DOUBLE,
                    prob_hold      DOUBLE,
                    prob_hike_25bp DOUBLE,
                    cum_change_bp  DOUBLE,
                    source         VARCHAR DEFAULT '',
                    PRIMARY KEY (snapshot_date, central_bank, meeting_date)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS global_economic_calendar (
                    event_id    VARCHAR PRIMARY KEY,
                    event_time  VARCHAR NOT NULL,
                    country     VARCHAR DEFAULT '',
                    event_name  VARCHAR NOT NULL,
                    importance  VARCHAR DEFAULT 'B',
                    previous    DOUBLE,
                    consensus   DOUBLE,
                    actual      DOUBLE,
                    surprise_z  DOUBLE,
                    source      VARCHAR DEFAULT '',
                    updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            # 短线情绪周期与盘中联动分时升级表（板块/情绪全天分时轨迹、核心票 1m 分时归档、全网人气榜与历史涨停基因）
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS intraday_sector_timeline (
                    trade_date       DATE    NOT NULL,
                    tick_time        VARCHAR NOT NULL,
                    sector_name      VARCHAR NOT NULL,
                    sector_type      VARCHAR DEFAULT 'concept',
                    avg_pct          DOUBLE  DEFAULT 0.0,
                    ret_3m           DOUBLE  DEFAULT 0.0,
                    main_net_inflow  DOUBLE  DEFAULT 0.0,
                    amount_share_pct DOUBLE  DEFAULT 0.0,
                    limit_up_count   INTEGER DEFAULT 0,
                    broken_count     INTEGER DEFAULT 0,
                    up_ratio         DOUBLE  DEFAULT 0.0,
                    leader_symbol    VARCHAR DEFAULT '',
                    leader_name      VARCHAR DEFAULT '',
                    leader_pct       DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (trade_date, tick_time, sector_name)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS intraday_sentiment_timeline (
                    trade_date         DATE    NOT NULL,
                    tick_time          VARCHAR NOT NULL,
                    score              DOUBLE  NOT NULL,
                    stage              VARCHAR DEFAULT '',
                    limit_up_count     INTEGER DEFAULT 0,
                    broken_count       INTEGER DEFAULT 0,
                    limit_down_count   INTEGER DEFAULT 0,
                    broken_rate        DOUBLE  DEFAULT 0.0,
                    up_ratio           DOUBLE  DEFAULT 0.0,
                    median_pct         DOUBLE  DEFAULT 0.0,
                    prev_zt_premium    DOUBLE  DEFAULT 0.0,
                    big_drawdown_count INTEGER DEFAULT 0,
                    yellow_white_diff  DOUBLE  DEFAULT 0.0,
                    total_amount_yi    DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (trade_date, tick_time)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS intraday_focus_bars_1m (
                    trade_date DATE    NOT NULL,
                    symbol     VARCHAR NOT NULL,
                    hhmm       VARCHAR NOT NULL,
                    open       DOUBLE  NOT NULL,
                    high       DOUBLE  NOT NULL,
                    low        DOUBLE  NOT NULL,
                    close      DOUBLE  NOT NULL,
                    volume     DOUBLE  DEFAULT 0.0,
                    amount     DOUBLE  DEFAULT 0.0,
                    vwap       DOUBLE,
                    pct_chg    DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (trade_date, symbol, hhmm)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hot_rank_daily (
                    trade_date  DATE    NOT NULL,
                    symbol      VARCHAR NOT NULL,
                    name        VARCHAR DEFAULT '',
                    rank        INTEGER NOT NULL,
                    prev_rank   INTEGER,
                    rank_change INTEGER DEFAULT 0,
                    price       DOUBLE  DEFAULT 0.0,
                    pct_chg     DOUBLE  DEFAULT 0.0,
                    source      VARCHAR DEFAULT 'eastmoney',
                    updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (trade_date, symbol)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS stock_gene_snapshot (
                    symbol           VARCHAR PRIMARY KEY,
                    as_of            DATE    NOT NULL,
                    lu_count_60d     INTEGER DEFAULT 0,
                    lu_count_180d    INTEGER DEFAULT 0,
                    max_streak_180d  INTEGER DEFAULT 0,
                    rebound_win_rate DOUBLE  DEFAULT 0.0,
                    avg_t1_premium   DOUBLE  DEFAULT 0.0,
                    gene_score       DOUBLE  DEFAULT 0.0,
                    gene_tag         VARCHAR DEFAULT ''
                );
                """
            )
            # 仅在首次升级时执行一次性历史脏数据清洗，避免每次冷启动全表扫描 3 次 daily_bars
            mig_row = self._conn.execute(
                "SELECT value FROM lake_meta WHERE key = 'migration_v31_volume_clean'"
            ).fetchone()
            if mig_row is None:
                self._conn.execute(
                    """
                    UPDATE daily_bars
                    SET volume = volume * 100.0
                    WHERE close > 0 AND amount > 0 AND volume > 0
                      AND ((amount / close) / volume) BETWEEN 80.0 AND 125.0
                      AND (amount / (volume * 100.0)) BETWEEN low * 0.95 AND high * 1.05
                    """
                )
                self._conn.execute(
                    """
                    UPDATE daily_bars
                    SET volume = volume / 100.0
                    WHERE close > 0 AND amount > 0 AND volume > 0
                      AND (volume / (amount / close)) BETWEEN 80.0 AND 125.0
                      AND (amount / (volume / 100.0)) BETWEEN low * 0.95 AND high * 1.05
                    """
                )
                self._conn.execute(
                    """
                    DELETE FROM index_daily_bars
                    WHERE symbol IN ('000001.SH', '399001.SZ') AND (amount IS NULL OR amount <= 0)
                    """
                )
                self._conn.execute(
                    "INSERT OR REPLACE INTO lake_meta (key, value) VALUES ('migration_v31_volume_clean', 'done')"
                )
            logger.info(f"DuckDB 量化数据湖初始化完成: {self._db_path}")

    def close(self) -> None:
        """关闭数据库连接并回收专用工作线程池。"""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.execute("CHECKPOINT")
                except Exception:  # noqa: BLE001
                    pass
                self._conn.close()
                self._conn = None
        if self._executor is not None:
            self._executor.shutdown(wait=False)
            self._executor = None

    @property
    def conn(self) -> duckdb.DuckDBPyConnection:
        if self._conn is None:
            self.initialize()
        assert self._conn is not None
        return self._conn

    def _bulk_upsert_tx(
        self, table: str, columns: list[str], params_list: list[tuple[Any, ...]],
        *, keep_existing: bool = False,
    ) -> int:
        """在单个显式事务中使用分块多行 VALUES 参数化写入，支持 5000+ 行百毫秒级落盘。"""
        if not params_list:
            return 0
        if table not in _ALLOWED_LAKE_TABLES:
            raise ValueError(f"非法的数据湖表名: {table}")
        if not columns or any(not _SQL_IDENT_RE.match(c) for c in columns):
            raise ValueError("非法的写入列名")
        col_sql = ", ".join(columns)
        row_ph = "(" + ", ".join(["?"] * len(columns)) + ")"
        chunk_size = 250
        insert_mode = "IGNORE" if keep_existing else "REPLACE"
        written = 0
        with self._lock:
            self.conn.execute("BEGIN TRANSACTION")
            try:
                for start in range(0, len(params_list), chunk_size):
                    chunk = params_list[start : start + chunk_size]
                    values_sql = ", ".join([row_ph] * len(chunk))
                    flat_params = [v for row in chunk for v in row]
                    cursor = self.conn.execute(
                        f"INSERT OR {insert_mode} INTO {table} ({col_sql}) VALUES {values_sql}"
                        + (" RETURNING 1" if keep_existing else ""),
                        flat_params,
                    )
                    written += len(cursor.fetchall()) if keep_existing else len(chunk)
                self.conn.execute("COMMIT")
                self._stats_cache = None
            except Exception:
                try:
                    self.conn.execute("ROLLBACK")
                except Exception:  # noqa: BLE001
                    pass
                raise
        return written

    @staticmethod
    def valid_daily_bar(row: dict[str, Any]) -> bool:
        """拒绝非有限或不自洽的 OHLC/成交数据，不用金额阈值猜测单位。"""
        try:
            open_, high, low, close, volume = (
                float(row[k]) for k in ("open", "high", "low", "close", "volume")
            )
            amount = float(row["amount"]) if row.get("amount") is not None else None
            optional = (row.get(k) for k in ("pct_chg", "turnover_rate", "adj_factor"))
            return (
                all(math.isfinite(x) for x in (open_, high, low, close, volume))
                and low > 0 and low <= min(open_, close) <= max(open_, close) <= high
                and volume >= 0 and (amount is None or (math.isfinite(amount) and amount >= 0))
                and all(x is None or math.isfinite(float(x)) for x in optional)
            )
        except (KeyError, ValueError, TypeError, OverflowError):
            return False

    def get_qfq_verified_through(self, symbol: str) -> date | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT last_verified FROM daily_qfq_verified WHERE symbol = ?", [symbol]
            ).fetchone()
        return row[0] if row else None

    def mark_qfq_verified_through(self, symbol: str, trade_date: date) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO daily_qfq_verified VALUES (?, ?)
                ON CONFLICT (symbol) DO UPDATE SET
                    last_verified = GREATEST(daily_qfq_verified.last_verified, excluded.last_verified)
                """,
                [symbol, trade_date],
            )

    def upsert_daily_bars(
        self, rows: list[dict[str, Any]], is_index: bool = False, *, keep_existing: bool = False
    ) -> int:
        """幂等写入或更新日 K 线数据，自动过滤非法异常记录。"""
        if not rows:
            return 0

        valid_rows = [r for r in rows if self.valid_daily_bar(r)]
        if not valid_rows:
            return 0

        table = "index_daily_bars" if is_index else "daily_bars"

        if is_index:
            params_list = [
                (
                    str(r["symbol"]),
                    r["trade_date"],
                    float(r["open"]),
                    float(r["high"]),
                    float(r["low"]),
                    float(r["close"]),
                    float(r["volume"]),
                    float(r["amount"]) if r.get("amount") is not None else None,
                    float(r["pct_chg"]) if r.get("pct_chg") is not None else None,
                )
                for r in valid_rows
            ]
            return self._bulk_upsert_tx(
                table,
                ["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount", "pct_chg"],
                params_list,
                keep_existing=keep_existing,
            )
        else:
            # W1-04：按批次中每个标的最新交易日量纲识别已规范为『股』的 qfq 序列，避免高分红老股历史前复权因子过大时被误乘 100
            latest_by_sym: dict[str, tuple[Any, float, float, float]] = {}
            for r in valid_rows:
                sym_k = str(r["symbol"])
                td_k = r["trade_date"]
                prev_latest = latest_by_sym.get(sym_k)
                if prev_latest is None or td_k >= prev_latest[0]:
                    latest_by_sym[sym_k] = (
                        td_k,
                        float(r["close"]),
                        float(r["volume"]),
                        float(r.get("amount") or 0.0),
                    )
            batch_confirmed_shares: set[str] = set()
            for sym_k, (_, lc, lv, la) in latest_by_sym.items():
                if lc > 0 and lv > 0 and la > 0:
                    latest_ratio = (la / lc) / lv
                    if 0.5 <= latest_ratio <= 2.0:
                        batch_confirmed_shares.add(sym_k)

            params_list = []
            for r in valid_rows:
                sym_str = str(r["symbol"])
                open_v = float(r["open"])
                high_v = float(r["high"])
                low_v = float(r["low"])
                close_v = float(r["close"])
                vol_v = float(r["volume"])
                amt_v = float(r["amount"]) if r.get("amount") is not None else None
                # 仅在非已确认股数批次且量纲精确偏离 100 倍（对应换算均价落入当日 [low, high] 区间）时校准，防止高分红老股 qfq 误放大
                if sym_str not in batch_confirmed_shares and close_v > 0 and amt_v is not None and amt_v > 0 and vol_v > 0:
                    est_shares = amt_v / close_v
                    ratio = est_shares / vol_v
                    inv_ratio = vol_v / est_shares
                    if 80.0 <= ratio <= 125.0:
                        vwap_lots = amt_v / (vol_v * 100.0)
                        if low_v * 0.95 <= vwap_lots <= high_v * 1.05:
                            vol_v *= 100.0
                    elif 80.0 <= inv_ratio <= 125.0:
                        vwap_div = amt_v / (vol_v / 100.0)
                        if low_v * 0.95 <= vwap_div <= high_v * 1.05:
                            vol_v /= 100.0
                params_list.append(
                    (
                        sym_str,
                        r["trade_date"],
                        open_v,
                        high_v,
                        low_v,
                        close_v,
                        vol_v,
                        amt_v,
                        float(r["pct_chg"]) if r.get("pct_chg") is not None else None,
                        float(r["turnover_rate"]) if r.get("turnover_rate") is not None else None,
                        float(r.get("adj_factor") or 1.0),
                    )
                )
            if not params_list:
                return 0
            return self._bulk_upsert_tx(
                table,
                [
                    "symbol", "trade_date", "open", "high", "low", "close",
                    "volume", "amount", "pct_chg", "turnover_rate", "adj_factor",
                ],
                params_list,
                keep_existing=keep_existing,
            )

    def fill_missing_bar_amount(self, row: dict[str, Any], *, is_index: bool = False) -> bool:
        """原子地补同一根日K的缺失成交额，保护已存在的真实值及复权基准。"""
        if not self.valid_daily_bar(row) or not (row.get("amount") or 0) > 0:
            return False
        table = "index_daily_bars" if is_index else "daily_bars"
        with self._lock:
            result = self.conn.execute(
                f"""
                UPDATE {table} SET amount = ?
                WHERE symbol = ? AND trade_date = ? AND amount IS NULL
                  AND ABS(open - ?) <= 0.0001 AND ABS(high - ?) <= 0.0001
                  AND ABS(low - ?) <= 0.0001 AND ABS(close - ?) <= 0.0001
                  AND ABS(volume - ?) <= 1
                RETURNING 1
                """,
                [row[k] for k in ("amount", "symbol", "trade_date", "open", "high", "low", "close", "volume")],
            ).fetchone()
            if result is not None:
                self._stats_cache = None
            return result is not None

    def get_session_close_map(self, trade_date: date) -> dict[str, float]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT symbol, close FROM daily_bars WHERE trade_date = ?",
                [trade_date],
            ).fetchall()
        return {symbol: float(close) for symbol, close in rows}

    def get_close_map(self, symbol: str, limit: int = 15, is_index: bool = False) -> dict[date, float]:
        """获取指定标的最近若干交易日的日期→收盘价映射（用于 OPT-02 除权跳变连续性校验）。"""
        table = "index_daily_bars" if is_index else "daily_bars"
        with self._lock:
            rows = self.conn.execute(
                f"SELECT trade_date, close FROM {table} WHERE symbol = ? ORDER BY trade_date DESC LIMIT ?",
                [symbol, limit],
            ).fetchall()
        return {r[0]: float(r[1]) for r in rows if r and r[0] is not None and r[1] is not None}

    def get_daily_bars(
        self,
        symbol: str,
        limit: int = 360,
        start_date: date | None = None,
        end_date: date | None = None,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> pl.DataFrame:
        """查询指定标的日 K 线，支持按复权因子动态输出前复权(qfq)/后复权(hfq)/不复权(none)。"""
        table = "index_daily_bars" if is_index else "daily_bars"
        clauses = ["symbol = ?"]
        params: list[Any] = [symbol]

        if start_date is not None:
            clauses.append("trade_date >= ?")
            params.append(start_date)
        if end_date is not None:
            clauses.append("trade_date <= ?")
            params.append(end_date)

        where_sql = " AND ".join(clauses)
        query = f"""
            SELECT * FROM (
                SELECT * FROM {table}
                WHERE {where_sql}
                ORDER BY trade_date DESC
                LIMIT ?
            ) sub
            ORDER BY trade_date ASC
        """
        params.append(limit)

        with self._lock:
            cur = self.conn.execute(query, params)
            cols = [desc[0] for desc in cur.description] if cur.description else []
            rows = cur.fetchall()

        if not rows or not cols:
            return pl.DataFrame()

        typed_schema: dict[str, pl.DataType] = {}
        for col in cols:
            if col == "symbol":
                typed_schema[col] = pl.String
            elif col == "trade_date":
                typed_schema[col] = pl.Date
            else:
                typed_schema[col] = pl.Float64
        df = pl.DataFrame(rows, schema=typed_schema, orient="row")

        if df.is_empty() or is_index or adjust == "none" or "adj_factor" not in df.columns:
            return df

        factors = df["adj_factor"].fill_null(1.0)
        latest_factor = float(factors[-1]) if len(factors) > 0 and float(factors[-1]) > 0 else 1.0
        if adjust == "qfq":
            ratio = pl.col("adj_factor").fill_null(1.0) / latest_factor
        elif adjust == "hfq":
            ratio = pl.col("adj_factor").fill_null(1.0)
        else:
            return df

        return df.with_columns(
            [
                (pl.col("open") * ratio).round(4).alias("open"),
                (pl.col("high") * ratio).round(4).alias("high"),
                (pl.col("low") * ratio).round(4).alias("low"),
                (pl.col("close") * ratio).round(4).alias("close"),
            ]
        )

    def get_oldest_trade_date(self, symbol: str) -> date | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT MIN(trade_date) FROM daily_bars WHERE symbol = ?", [symbol]
            ).fetchone()
        return row[0] if row else None

    def get_latest_trade_date(self, symbol: str, is_index: bool = False) -> date | None:
        """获取指定标的在本地数据湖中的最新交易日，用于增量同步。"""
        table = "index_daily_bars" if is_index else "daily_bars"
        with self._lock:
            row = self.conn.execute(
                f"SELECT MAX(trade_date) FROM {table} WHERE symbol = ?", [symbol]
            ).fetchone()
        return row[0] if row and row[0] is not None else None

    def get_bar_stats(self, symbol: str, is_index: bool = False) -> tuple[date | None, int]:
        """返回指定标的本地数据湖中的 (最新交易日, 历史条数)，用于 DATA-FIX-02 历史深度自检。"""
        table = "index_daily_bars" if is_index else "daily_bars"
        with self._lock:
            row = self.conn.execute(
                f"SELECT MAX(trade_date), COUNT(*) FROM {table} WHERE symbol = ?", [symbol]
            ).fetchone()
        if not row:
            return None, 0
        return (row[0] if row[0] is not None else None), int(row[1] or 0)

    def get_hydration_stats(self, min_bars: int = 30) -> dict[str, int]:
        """统计数据湖中已覆盖标的数与具备完整日线历史 (>= min_bars) 的成熟标的数。"""
        with self._lock:
            row = self.conn.execute(
                """
                SELECT
                    COUNT(*) AS covered,
                    COALESCE(SUM(CASE WHEN cnt >= ? THEN 1 ELSE 0 END), 0) AS mature
                FROM (
                    SELECT symbol, COUNT(*) AS cnt FROM daily_bars GROUP BY symbol
                ) sub
                """,
                [min_bars],
            ).fetchone()
        if not row:
            return {"covered_count": 0, "mature_count": 0}
        return {"covered_count": int(row[0] or 0), "mature_count": int(row[1] or 0)}

    def list_underhydrated_symbols(self, min_bars: int = 60, limit: int = 80) -> list[str]:
        """按最近成交额降序筛选历史日线不足 min_bars 根的活跃股票，供后台渐进水合。"""
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT symbol, COUNT(*) AS cnt, MAX(amount) AS max_amt
                FROM daily_bars
                GROUP BY symbol
                HAVING COUNT(*) < ?
                ORDER BY max_amt DESC NULLS LAST
                LIMIT ?
                """,
                [min_bars, limit],
            ).fetchall()
        return [str(r[0]) for r in rows if r and r[0]]

    def list_stale_active_symbols(
        self, target_date: date, min_bars: int = 60, limit: int = 60
    ) -> list[str]:
        """优先返回历史不足 min_bars 根、或最近 10 个交易日存在断档/未更新至 target_date 的活跃标的。"""
        under = self.list_underhydrated_symbols(min_bars=min_bars, limit=limit)
        if len(under) >= limit:
            return under[:limit]

        remain = limit - len(under)
        seen = set(under)
        with self._lock:
            # 取近 10 个真实指数交易日作为连续性窗口基准
            idx_rows = self.conn.execute(
                """
                SELECT trade_date FROM index_daily_bars
                WHERE symbol = '000001.SH' AND trade_date <= ?
                ORDER BY trade_date DESC
                LIMIT 10
                """,
                [target_date],
            ).fetchall()
            if len(idx_rows) < 2:
                return under
            window_start = idx_rows[-1][0]
            expected_days = len(idx_rows)
            rows = self.conn.execute(
                """
                SELECT symbol,
                       MAX(trade_date) AS max_dt,
                       SUM(CASE WHEN trade_date >= ? AND trade_date <= ? THEN 1 ELSE 0 END) AS recent_cnt,
                       MAX(amount) AS max_amt
                FROM daily_bars
                GROUP BY symbol
                HAVING MAX(trade_date) < ?
                    OR SUM(CASE WHEN trade_date >= ? AND trade_date <= ? THEN 1 ELSE 0 END) < ?
                ORDER BY max_amt DESC NULLS LAST
                LIMIT ?
                """,
                [window_start, target_date, target_date, window_start, target_date, expected_days, remain + 20],
            ).fetchall()
        out = list(under)
        for r in rows:
            sym = str(r[0]) if r and r[0] else ""
            if sym and sym not in seen:
                seen.add(sym)
                out.append(sym)
                if len(out) >= limit:
                    break
        return out

    def list_daily_hydration_candidates(
        self, target_date: date, *, min_bars: int, after_symbol: str, limit: int
    ) -> list[str]:
        """按证券代码分页轮询，短历史、新股和临时失败不会阻塞其他股票。"""
        with self._lock:
            rows = self.conn.execute(
                """
                WITH recent AS (
                    SELECT trade_date FROM index_daily_bars
                    WHERE symbol = '000001.SH' AND trade_date <= ?
                    ORDER BY trade_date DESC LIMIT 10
                ),
                ref AS (
                    SELECT MIN(trade_date) AS first_date, COUNT(*) AS expected FROM recent
                )
                SELECT b.symbol
                FROM daily_bars b
                LEFT JOIN daily_qfq_verified q USING (symbol)
                CROSS JOIN ref
                WHERE b.symbol > ?
                GROUP BY b.symbol
                HAVING COUNT(*) < ? OR MAX(b.trade_date) < ?
                    OR COALESCE(MAX(q.last_verified), DATE '1900-01-01') < ?
                    OR SUM(CASE WHEN b.trade_date BETWEEN ref.first_date AND ? THEN 1 ELSE 0 END)
                       < MAX(ref.expected)
                ORDER BY b.symbol
                LIMIT ?
                """,
                [target_date, after_symbol, min_bars, target_date, target_date, target_date, limit],
            ).fetchall()
        return [str(row[0]) for row in rows]

    def get_lake_freshness_summary(self, target_date: date) -> dict[str, Any]:
        """单次轻量扫描各核心行情表的最新覆盖日期，供自动入库编排器决定需要补齐的环节。"""
        with self._lock:
            idx_dt = self.conn.execute(
                "SELECT MAX(trade_date) FROM index_daily_bars WHERE symbol = '000001.SH'"
            ).fetchone()
            full_bars_dt = self.conn.execute(
                """
                SELECT MAX(trade_date) FROM (
                    SELECT trade_date FROM daily_bars
                    GROUP BY trade_date
                    HAVING COUNT(DISTINCT symbol) >= 3500
                ) sub
                """
            ).fetchone()
            target_bars_cnt = self.conn.execute(
                "SELECT COUNT(DISTINCT symbol) FROM daily_bars WHERE trade_date = ?",
                [target_date],
            ).fetchone()
            breadth_dt = self.conn.execute(
                "SELECT MAX(trade_date) FROM market_breadth_daily"
            ).fetchone()
            sent_dt = self.conn.execute(
                """
                SELECT MAX(trade_date) FROM sentiment_daily
                WHERE NOT (limit_up_count = 0 AND limit_down_count = 0 AND max_continuous = 0)
                  AND NOT (COALESCE(source, 'legacy') = 'legacy' AND total_amount_yi > 500000)
                """
            ).fetchone()
            etf_dt = self.conn.execute(
                """
                SELECT MAX(trade_date) FROM etf_share_daily
                WHERE COALESCE(source, 'legacy') != 'legacy'
                """
            ).fetchone()
            opt_dt = self.conn.execute(
                "SELECT MAX(trade_date) FROM option_daily_stats"
            ).fetchone()
            macro_dt = self.conn.execute(
                "SELECT MAX(trade_date) FROM macro_market_daily"
            ).fetchone()

        def _fmt(row: Any) -> str:
            return str(row[0])[:10] if row and row[0] is not None else ""

        return {
            "target_date": target_date.isoformat(),
            "indices_date": _fmt(idx_dt),
            "daily_bars_full_date": _fmt(full_bars_dt),
            "daily_bars_target_count": int(target_bars_cnt[0]) if target_bars_cnt and target_bars_cnt[0] else 0,
            "breadth_date": _fmt(breadth_dt),
            "sentiment_date": _fmt(sent_dt),
            "etf_date": _fmt(etf_dt),
            "options_date": _fmt(opt_dt),
            "macro_date": _fmt(macro_dt),
        }

    def export_parquet_snapshot(self) -> Path:
        """将日 K 表以 ZSTD 高压缩比导出为 Parquet 归档。"""
        out_path = self._parquet_dir / "daily_bars.parquet"
        safe_posix = out_path.as_posix().replace("'", "''")
        with self._lock:
            self.conn.execute(
                f"COPY daily_bars TO '{safe_posix}' (FORMAT PARQUET, COMPRESSION ZSTD)"
            )
        return out_path

    def get_stats(self) -> dict[str, int]:
        """返回数据湖基础统计信息。"""
        with self._lock:
            bar_count = self.conn.execute("SELECT COUNT(*) FROM daily_bars").fetchone()
            symbol_count = self.conn.execute(
                "SELECT COUNT(DISTINCT symbol) FROM daily_bars"
            ).fetchone()
            idx_count = self.conn.execute("SELECT COUNT(*) FROM index_daily_bars").fetchone()
        stats = {
            "daily_bar_rows": int(bar_count[0]) if bar_count else 0,
            "covered_symbols": int(symbol_count[0]) if symbol_count else 0,
            "index_bar_rows": int(idx_count[0]) if idx_count else 0,
        }
        self._stats_cache = (time.monotonic() + 15.0, stats)
        return stats

    def get_stats_cached(self) -> dict[str, int]:
        """供 /health 高频探针使用的 15s 内存缓存统计，避免重复全表聚合扫描。"""
        if self._stats_cache is not None and time.monotonic() < self._stats_cache[0]:
            return dict(self._stats_cache[1])
        return self.get_stats()

    def list_covered_symbols(self, limit: int = 6000) -> list[str]:
        """列出本地 DuckDB 日 K 数据湖中已入库的所有股票/ETF 代码（OPT-01 放开至全市场容量）。"""
        with self._lock:
            rows = self.conn.execute(
                "SELECT DISTINCT symbol FROM daily_bars ORDER BY symbol ASC LIMIT ?",
                [limit],
            ).fetchall()
        return [str(r[0]) for r in rows if r and r[0]]

    def list_mature_symbols(self, min_bars: int = 30, limit: int = 6000) -> list[str]:
        """列出本地拥有足够历史日 K 条数（如 ≥30 根）的标的，用于计算全市场均线宽度与选股因子。"""
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT symbol FROM daily_bars
                GROUP BY symbol
                HAVING COUNT(*) >= ?
                ORDER BY symbol ASC
                LIMIT ?
                """,
                [min_bars, limit],
            ).fetchall()
        return [str(r[0]) for r in rows if r and r[0]]

    def upsert_valuation_snapshots(self, rows: list[dict[str, Any]]) -> int:
        """批量写入全市场每日估值与市值横截面快照（OPT-01）。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["symbol"]),
                r["trade_date"],
                str(r.get("name") or ""),
                float(r["close"]),
                float(r.get("pct_chg") or 0.0),
                float(r.get("amount") or 0.0),
                float(r["turnover_rate"]) if r.get("turnover_rate") is not None else None,
                float(r["volume_ratio"]) if r.get("volume_ratio") is not None else None,
                float(r["pe_ttm"]) if r.get("pe_ttm") is not None else None,
                float(r["pb"]) if r.get("pb") is not None else None,
                float(r["total_mv"]) if r.get("total_mv") is not None else None,
                float(r["circ_mv"]) if r.get("circ_mv") is not None else None,
                bool(r.get("is_st", False)),
                bool(r.get("is_suspended", False)),
            )
            for r in rows
            if r.get("close", 0) > 0
        ]
        self._bulk_upsert_tx(
            "daily_valuation_snapshot",
            [
                "symbol", "trade_date", "name", "close", "pct_chg", "amount",
                "turnover_rate", "volume_ratio", "pe_ttm", "pb", "total_mv",
                "circ_mv", "is_st", "is_suspended",
            ],
            params_list,
        )
        return len(params_list)

    def get_latest_valuations(self, symbols: list[str] | None = None) -> dict[str, dict[str, Any]]:
        """批量查询每个标的最新的估值与市值快照（PE_TTM / PB / 总市值 / ST 状态）。"""
        if symbols is not None and not symbols:
            return {}
        with self._lock:
            if symbols:
                cur = self.conn.execute(
                    """
                    SELECT symbol, trade_date, pe_ttm, pb, total_mv, circ_mv, turnover_rate, is_st
                    FROM daily_valuation_snapshot
                    WHERE symbol IN (SELECT UNNEST(?))
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) = 1
                    """,
                    [list(symbols)],
                )
            else:
                cur = self.conn.execute(
                    """
                    SELECT symbol, trade_date, pe_ttm, pb, total_mv, circ_mv, turnover_rate, is_st
                    FROM daily_valuation_snapshot
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) = 1
                    """
                )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            out[str(item["symbol"])] = item
        return out

    def get_valuation_percentile(
        self,
        symbol: str,
        *,
        current_pe: float | None = None,
        current_pb: float | None = None,
        lookback_days: int = 1250,
    ) -> dict[str, Any]:
        """计算个股 PE-TTM / PB 在本地数据湖近 N 交易日（最高约 5 年）中的真实历史分位（0~100）。"""
        with self._lock:
            cur = self.conn.execute(
                """
                SELECT pe_ttm, pb
                FROM daily_valuation_snapshot
                WHERE symbol = ?
                ORDER BY trade_date DESC
                LIMIT ?
                """,
                [symbol, max(20, int(lookback_days))],
            )
            rows = cur.fetchall()
        pe_vals = [float(r[0]) for r in rows if r[0] is not None and float(r[0]) > 0]
        pb_vals = [float(r[1]) for r in rows if r[1] is not None and float(r[1]) > 0]
        pe_pct: float | None = None
        pb_pct: float | None = None
        if len(pe_vals) >= 15 and current_pe is not None and current_pe > 0:
            pe_pct = round(sum(1 for x in pe_vals if x <= current_pe) / len(pe_vals) * 100.0, 1)
        if len(pb_vals) >= 15 and current_pb is not None and current_pb > 0:
            pb_pct = round(sum(1 for x in pb_vals if x <= current_pb) / len(pb_vals) * 100.0, 1)
        return {
            "sample_days": len(rows),
            "pe_samples": len(pe_vals),
            "pb_samples": len(pb_vals),
            "pe_percentile": pe_pct,
            "pb_percentile": pb_pct,
        }

    def get_daily_bars_batch(
        self, symbols: list[str], limit_per_symbol: int = 260
    ) -> dict[str, pl.DataFrame]:
        """利用 DuckDB 窗口函数单次查询批量拉取多标的近 N 日前复权日线（全市场宽度秒级计算）。"""
        if not symbols:
            return {}
        unique_syms = list(dict.fromkeys(symbols))
        with self._lock:
            # 统一使用 DuckDB 原生 UNNEST(?) 集合下推过滤，避免拼接海量占位符或 >400 标的时误扫全市场 5300+ 表
            cur = self.conn.execute(
                """
                SELECT symbol, trade_date, open, high, low, close, volume, amount, pct_chg, turnover_rate, adj_factor
                FROM (
                    SELECT * FROM daily_bars
                    WHERE symbol IN (SELECT UNNEST(?))
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) <= ?
                ) sub
                ORDER BY symbol ASC, trade_date ASC
                """,
                [unique_syms, limit_per_symbol],
            )
            # Fetch columns without constructing a Python tuple and boxed numbers for every row.
            columns = cur.fetchnumpy()

        if not len(columns["symbol"]):
            return {}

        # DuckDB nullable doubles arrive as masked arrays; preserve nulls (and keep unmasked
        # NaNs distinct) instead of letting the underlying masked storage become valid data.
        series = []
        for name, values in columns.items():
            if name == "trade_date":
                series.append(pl.Series(name, values.astype("datetime64[D]"), dtype=pl.Date))
            elif name == "symbol":
                series.append(pl.Series(name, values.astype(str), dtype=pl.String))
            elif hasattr(values, "mask"):
                series.append(
                    pl.Series(name, values.data, dtype=pl.Float64).set(
                        pl.Series(values.mask), None
                    )
                )
            else:
                series.append(pl.Series(name, values, dtype=pl.Float64))
        df_all = pl.DataFrame(series)

        # One vectorized adjustment per batch, preserving historical behavior: only groups
        # whose factors differ are rounded, and missing/nonpositive latest factors use 1.0.
        factor = pl.col("adj_factor").fill_null(1.0)
        last = factor.last().over("symbol")
        latest = pl.when(last > 0).then(last).otherwise(1.0)
        adjusted = (factor - latest).abs().gt(1e-6).any().over("symbol")
        ratio = factor / latest
        df_all = df_all.with_columns(
            pl.when(adjusted)
            .then((pl.col(c) * ratio).round(4))
            .otherwise(pl.col(c))
            .alias(c)
            for c in ("open", "high", "low", "close")
        )
        return {
            str(part["symbol"][0]): part
            for part in df_all.partition_by("symbol", maintain_order=True)
        }

    def upsert_capital_flows(self, rows: list[dict[str, Any]]) -> int:
        """批量持久化个股真实主力资金流（OPT-03）。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["symbol"]),
                r["trade_date"],
                str(r.get("name") or ""),
                float(r.get("pct_chg") or 0.0),
                float(r["main_net"]),
                float(r.get("main_net_ratio") or 0.0),
                float(r.get("super_large_net") or 0.0),
                float(r.get("large_net") or 0.0),
                float(r.get("mid_net") or 0.0),
                float(r.get("small_net") or 0.0),
            )
            for r in rows
        ]
        self._bulk_upsert_tx(
            "capital_flow_daily",
            [
                "symbol", "trade_date", "name", "pct_chg", "main_net",
                "main_net_ratio", "super_large_net", "large_net", "mid_net", "small_net",
            ],
            params_list,
        )
        return len(params_list)

    def upsert_sentiment_daily(self, rows: list[dict[str, Any]]) -> int:
        """写入或更新每日情绪周期量化记录（带来源标记，防空池/旧假数据污染）。"""
        if not rows:
            return 0
        params_list = [
            (
                r["trade_date"],
                float(r["score"]),
                str(r["stage"]),
                int(r["limit_up_count"]),
                int(r["limit_down_count"]),
                float(r["broken_board_rate"]),
                int(r["max_continuous"]),
                float(r["prev_zt_premium"]),
                float(r["promotion_rate"]),
                float(r["up_ratio"]),
                float(r["total_amount_yi"]),
                float(r.get("index_pct_chg") or 0.0),
                str(r.get("source") or "live"),
            )
            for r in rows
        ]
        self._bulk_upsert_tx(
            "sentiment_daily",
            [
                "trade_date", "score", "stage", "limit_up_count", "limit_down_count",
                "broken_board_rate", "max_continuous", "prev_zt_premium",
                "promotion_rate", "up_ratio", "total_amount_yi", "index_pct_chg", "source",
            ],
            params_list,
        )
        return len(params_list)

    def get_sentiment_by_date(self, trade_date: date) -> dict[str, Any] | None:
        """按单个交易日查询情绪记录。"""
        with self._lock:
            cur = self.conn.execute(
                "SELECT * FROM sentiment_daily WHERE trade_date = ?", [trade_date]
            )
            cols = [d[0] for d in cur.description] if cur.description else []
            row = cur.fetchone()
        if not row:
            return None
        item = dict(zip(cols, row, strict=False))
        item["trade_date"] = str(item["trade_date"])
        return item

    def purge_corrupt_sentiment_rows(self) -> int:
        """清除明确失真的历史脏行：旧版指数倒推遗留脏行（legacy 且 total_amount_yi > 500000）与空池全零行。"""
        with self._lock:
            cnt_row = self.conn.execute(
                """
                SELECT COUNT(*) FROM sentiment_daily
                WHERE (COALESCE(source, 'legacy') = 'legacy' AND total_amount_yi > 500000)
                   OR (limit_up_count = 0 AND limit_down_count = 0 AND max_continuous = 0)
                """
            ).fetchone()
            self.conn.execute(
                """
                DELETE FROM sentiment_daily
                WHERE (COALESCE(source, 'legacy') = 'legacy' AND total_amount_yi > 500000)
                   OR (limit_up_count = 0 AND limit_down_count = 0 AND max_continuous = 0)
                """
            )
        return int(cnt_row[0]) if cnt_row else 0

    def get_sentiment_history(self, limit: int = 60) -> list[dict[str, Any]]:
        """获取按日期升序排列的历史情绪周期序列。"""
        query = """
            SELECT * FROM (
                SELECT * FROM sentiment_daily
                ORDER BY trade_date DESC
                LIMIT ?
            ) sub
            ORDER BY trade_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [limit])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    def upsert_etf_shares(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入宽基 ETF 每日份额、净值与严格份额净申购资金流。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["symbol"]),
                r["trade_date"],
                float(r["shares"]),
                float(r["nav"]),
                float(r["net_flow_yuan"]),
                float(r["close"]),
                float(r["amount"]),
                float(r.get("pct_chg") or 0.0),
                str(r.get("source") or "official"),
            )
            for r in rows
        ]
        self._bulk_upsert_tx(
            "etf_share_daily",
            [
                "symbol",
                "trade_date",
                "shares",
                "nav",
                "net_flow_yuan",
                "close",
                "amount",
                "pct_chg",
                "source",
            ],
            params_list,
        )
        return len(params_list)

    def get_etf_share_history(
        self, symbol: str, limit: int = 60, *, verified_only: bool = False
    ) -> list[dict[str, Any]]:
        """查询单只宽基 ETF 按交易日升序排列的份额与净流历史。"""
        where_clause = "WHERE symbol = ? AND COALESCE(source, 'legacy') != 'legacy'" if verified_only else "WHERE symbol = ?"
        query = f"""
            SELECT * FROM (
                SELECT * FROM etf_share_daily
                {where_clause}
                ORDER BY trade_date DESC
                LIMIT ?
            ) sub
            ORDER BY trade_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [symbol, limit])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    def purge_legacy_etf_shares(self, symbol: str | None = None) -> int:
        """清除旧版本未核验/平线插值残留的 `legacy` 份额记录，避免与交易所官方数据拼接产生假断崖。"""
        with self._lock:
            if symbol:
                cnt_row = self.conn.execute(
                    "SELECT COUNT(*) FROM etf_share_daily WHERE symbol = ? AND COALESCE(source, 'legacy') = 'legacy'",
                    [symbol],
                ).fetchone()
                self.conn.execute(
                    "DELETE FROM etf_share_daily WHERE symbol = ? AND COALESCE(source, 'legacy') = 'legacy'",
                    [symbol],
                )
            else:
                cnt_row = self.conn.execute(
                    "SELECT COUNT(*) FROM etf_share_daily WHERE COALESCE(source, 'legacy') = 'legacy'"
                ).fetchone()
                self.conn.execute(
                    "DELETE FROM etf_share_daily WHERE COALESCE(source, 'legacy') = 'legacy'"
                )
        return int(cnt_row[0]) if cnt_row else 0

    def delete_etf_shares(self, symbol: str | None = None) -> None:
        """强制清空指定或全部宽基 ETF 本地份额缓存，用于全量重新校准。"""
        with self._lock:
            if symbol:
                self.conn.execute("DELETE FROM etf_share_daily WHERE symbol = ?", [symbol])
            else:
                self.conn.execute("DELETE FROM etf_share_daily")

    def upsert_market_breadth(self, rows: list[dict[str, Any]]) -> int:
        """写入或更新每日市场宽度指标快照。"""
        if not rows:
            return 0
        params_list = [
            (
                r["trade_date"],
                float(r["pct_above_ma20"]) if r.get("pct_above_ma20") is not None else None,
                float(r["pct_above_ma60"]) if r.get("pct_above_ma60") is not None else None,
                float(r["pct_above_ma120"]) if r.get("pct_above_ma120") is not None else None,
                float(r["pct_above_ma250"]) if r.get("pct_above_ma250") is not None else None,
                int(r["nh_count"]),
                int(r["nl_count"]),
                int(r["nh_nl_diff"]),
                str(r["regime"]),
            )
            for r in rows
        ]
        self._bulk_upsert_tx(
            "market_breadth_daily",
            [
                "trade_date", "pct_above_ma20", "pct_above_ma60", "pct_above_ma120",
                "pct_above_ma250", "nh_count", "nl_count", "nh_nl_diff", "regime",
            ],
            params_list,
        )
        return len(params_list)

    def get_market_breadth_history(self, limit: int = 60) -> list[dict[str, Any]]:
        """获取按日期升序排列的市场宽度历史曲线。"""
        query = """
            SELECT * FROM (
                SELECT * FROM market_breadth_daily
                ORDER BY trade_date DESC
                LIMIT ?
            ) sub
            ORDER BY trade_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [limit])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    def upsert_auction_ticks(self, rows: list[dict[str, Any]]) -> int:
        """批量幂等写入全市场集合竞价三时点定格切片（0919_trial / 0920_locked / 0925_final, FIX-01）。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["symbol"]),
                r["trade_date"],
                str(r["phase"]),
                str(r.get("tick_time") or ""),
                float(r["price"]),
                float(r["prev_close"]),
                float(r["open_pct"]),
                float(r.get("matched_vol") or 0.0),
                float(r.get("matched_amount") or 0.0),
                float(r.get("bid1_vol") or 0.0),
                float(r.get("ask1_vol") or 0.0),
            )
            for r in rows
            if r.get("symbol") and r.get("prev_close", 0) > 0 and r.get("price", 0) > 0
        ]
        if not params_list:
            return 0
        self._bulk_upsert_tx(
            "auction_ticks",
            [
                "symbol", "trade_date", "phase", "tick_time", "price", "prev_close",
                "open_pct", "matched_vol", "matched_amount", "bid1_vol", "ask1_vol",
            ],
            params_list,
        )
        return len(params_list)

    def get_auction_ticks(
        self, trade_date: date, phase: str | None = None
    ) -> dict[str, Any]:
        """读取指定交易日集合竞价切片：传 phase 返回 {symbol: row}，不传返回 {phase: {symbol: row}}。"""
        with self._lock:
            if phase is not None:
                cur = self.conn.execute(
                    "SELECT * FROM auction_ticks WHERE trade_date = ? AND phase = ?",
                    [trade_date, phase],
                )
            else:
                cur = self.conn.execute(
                    "SELECT * FROM auction_ticks WHERE trade_date = ?",
                    [trade_date],
                )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()

        if phase is not None:
            out_single: dict[str, dict[str, Any]] = {}
            for row in rows:
                item = dict(zip(cols, row, strict=False))
                item["trade_date"] = str(item["trade_date"])
                out_single[str(item["symbol"])] = item
            return out_single

        out_grouped: dict[str, dict[str, dict[str, Any]]] = {}
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            ph = str(item["phase"])
            out_grouped.setdefault(ph, {})[str(item["symbol"])] = item
        return out_grouped

    def upsert_macro_market_daily(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入宏观择时日频序列（中债10Y / 沪深300真实滚动PE / ERP，FIX-07）。"""
        if not rows:
            return 0
        params_list = [
            (
                r["trade_date"],
                float(r["cn10y_yield"]) if r.get("cn10y_yield") is not None else None,
                float(r["hs300_pe"]) if r.get("hs300_pe") is not None else None,
                float(r["erp_pct"]) if r.get("erp_pct") is not None else None,
                float(r["margin_balance_yi"]) if r.get("margin_balance_yi") is not None else None,
                float(r["margin_net_buy_yi"]) if r.get("margin_net_buy_yi") is not None else None,
                float(r["hsgt_turnover_yi"]) if r.get("hsgt_turnover_yi") is not None else None,
                float(r["usd_cnh"]) if r.get("usd_cnh") is not None else None,
                float(r["if_basis"]) if r.get("if_basis") is not None else None,
                float(r["ic_basis"]) if r.get("ic_basis") is not None else None,
                float(r["im_basis"]) if r.get("im_basis") is not None else None,
            )
            for r in rows
            if r.get("trade_date") is not None
        ]
        if not params_list:
            return 0
        self._bulk_upsert_tx(
            "macro_market_daily",
            [
                "trade_date", "cn10y_yield", "hs300_pe", "erp_pct",
                "margin_balance_yi", "margin_net_buy_yi", "hsgt_turnover_yi",
                "usd_cnh", "if_basis", "ic_basis", "im_basis",
            ],
            params_list,
        )
        return len(params_list)

    def get_macro_pe_history(self, limit: int = 1300) -> list[dict[str, Any]]:
        """获取按日期升序排列的沪深300真实 PE_TTM 与中债收益率历史序列（FIX-07）。"""
        query = """
            SELECT * FROM (
                SELECT trade_date, cn10y_yield, hs300_pe, erp_pct
                FROM macro_market_daily
                WHERE hs300_pe IS NOT NULL AND hs300_pe > 0
                ORDER BY trade_date DESC
                LIMIT ?
            ) sub
            ORDER BY trade_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [limit])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    # =========================================================================
    # 全球宏观经济分析模块时序与财经日历读写（Point-in-Time）
    # =========================================================================
    def upsert_global_macro_series(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入全球宏观通用时序窄表（带 release_date 发布日防前视偏差）。"""
        if not rows:
            return 0
        dedup: dict[tuple[str, date], tuple[Any, ...]] = {}
        for r in rows:
            sid = str(r.get("series_id") or "").strip()
            obs = r.get("obs_date")
            val = r.get("value")
            if not sid or obs is None or val is None:
                continue
            if isinstance(obs, str):
                try:
                    obs = date.fromisoformat(obs[:10])
                except ValueError:
                    continue
            try:
                fval = float(val)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(fval):
                continue
            rel = r.get("release_date")
            if isinstance(rel, str):
                try:
                    rel = date.fromisoformat(rel[:10])
                except ValueError:
                    rel = None
            dedup[(sid, obs)] = (
                sid,
                obs,
                fval,
                rel,
                str(r.get("region") or "GLOBAL")[:16],
                str(r.get("category") or "macro")[:32],
                str(r.get("frequency") or "daily")[:16],
                str(r.get("unit") or "")[:32],
                str(r.get("source") or "")[:32],
            )
        if not dedup:
            return 0
        return self._bulk_upsert_tx(
            "global_macro_series",
            [
                "series_id", "obs_date", "value", "release_date",
                "region", "category", "frequency", "unit", "source",
            ],
            list(dedup.values()),
        )

    def get_global_macro_series(self, series_id: str, limit: int = 500) -> list[dict[str, Any]]:
        """按观测日期升序读取单条全球宏观时间序列。"""
        query = """
            SELECT * FROM (
                SELECT series_id, obs_date, value, release_date, region, category, frequency, unit, source
                FROM global_macro_series
                WHERE series_id = ?
                ORDER BY obs_date DESC
                LIMIT ?
            ) sub
            ORDER BY obs_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [series_id, max(1, min(int(limit), 5000))])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["obs_date"] = str(item["obs_date"])[:10]
            item["release_date"] = str(item["release_date"])[:10] if item.get("release_date") else None
            out.append(item)
        return out

    def get_global_macro_series_batch(
        self, series_ids: list[str], limit_per_series: int = 260
    ) -> dict[str, list[dict[str, Any]]]:
        """批量查询多条全球宏观历史序列（单次窗口查询，供量化引擎毫秒级计算）。"""
        clean_ids = [s.strip() for s in series_ids if s and s.strip()]
        if not clean_ids:
            return {}
        placeholders = ", ".join(["?"] * len(clean_ids))
        query = f"""
            WITH ranked AS (
                SELECT
                    series_id, obs_date, value, release_date, region, category, frequency, unit, source,
                    ROW_NUMBER() OVER (PARTITION BY series_id ORDER BY obs_date DESC) AS rn
                FROM global_macro_series
                WHERE series_id IN ({placeholders})
            )
            SELECT series_id, obs_date, value, release_date, region, category, frequency, unit, source
            FROM ranked
            WHERE rn <= ?
            ORDER BY series_id ASC, obs_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [*clean_ids, max(1, min(int(limit_per_series), 2500))])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["obs_date"] = str(item["obs_date"])[:10]
            item["release_date"] = str(item["release_date"])[:10] if item.get("release_date") else None
            grouped.setdefault(str(item["series_id"]), []).append(item)
        return grouped

    def get_global_macro_latest(
        self, series_ids: list[str] | None = None
    ) -> dict[str, dict[str, Any]]:
        """获取每条全球宏观序列的最新观测值与前一期值。"""
        where_clause = ""
        params: list[Any] = []
        if series_ids:
            clean = [s.strip() for s in series_ids if s and s.strip()]
            if not clean:
                return {}
            where_clause = f"WHERE series_id IN ({', '.join(['?'] * len(clean))})"
            params.extend(clean)
        query = f"""
            WITH ranked AS (
                SELECT
                    series_id, obs_date, value, release_date, region, category, frequency, unit, source,
                    ROW_NUMBER() OVER (PARTITION BY series_id ORDER BY obs_date DESC) AS rn
                FROM global_macro_series
                {where_clause}
            )
            SELECT series_id, obs_date, value, release_date, region, category, frequency, unit, source, rn
            FROM ranked
            WHERE rn <= 2
            ORDER BY series_id ASC, rn ASC
        """
        with self._lock:
            cur = self.conn.execute(query, params)
            rows = cur.fetchall()
        out: dict[str, dict[str, Any]] = {}
        for sid, obs, val, rel, reg, cat, freq, unit, src, rn in rows:
            sid_s = str(sid)
            if int(rn) == 1:
                out[sid_s] = {
                    "series_id": sid_s,
                    "obs_date": str(obs)[:10],
                    "value": float(val),
                    "prev_value": None,
                    "prev_date": None,
                    "release_date": str(rel)[:10] if rel else None,
                    "region": str(reg or ""),
                    "category": str(cat or ""),
                    "frequency": str(freq or ""),
                    "unit": str(unit or ""),
                    "source": str(src or ""),
                }
            elif int(rn) == 2 and sid_s in out:
                out[sid_s]["prev_value"] = float(val)
                out[sid_s]["prev_date"] = str(obs)[:10]
        return out

    def upsert_global_economic_calendar(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入全球重磅宏观财经日历事件。"""
        if not rows:
            return 0
        dedup: dict[str, tuple[Any, ...]] = {}
        for r in rows:
            eid = str(r.get("event_id") or "").strip()
            etime = str(r.get("event_time") or "").strip()
            ename = str(r.get("event_name") or "").strip()
            if not eid or not etime or not ename:
                continue

            def _opt_f(v: Any) -> float | None:
                if v is None or v == "":
                    return None
                try:
                    fv = float(v)
                    return fv if math.isfinite(fv) else None
                except (TypeError, ValueError):
                    return None

            dedup[eid] = (
                eid[:96],
                etime[:32],
                str(r.get("country") or "")[:32],
                ename[:240],
                str(r.get("importance") or "B")[:4],
                _opt_f(r.get("previous")),
                _opt_f(r.get("consensus")),
                _opt_f(r.get("actual")),
                _opt_f(r.get("surprise_z")),
                str(r.get("source") or "")[:32],
            )
        if not dedup:
            return 0
        return self._bulk_upsert_tx(
            "global_economic_calendar",
            [
                "event_id", "event_time", "country", "event_name", "importance",
                "previous", "consensus", "actual", "surprise_z", "source",
            ],
            list(dedup.values()),
        )

    def get_global_economic_calendar(
        self,
        *,
        start_iso: str | None = None,
        end_iso: str | None = None,
        limit: int = 120,
    ) -> list[dict[str, Any]]:
        """读取全球重磅宏观事件日历（按时间升序）。"""
        conds: list[str] = []
        params: list[Any] = []
        if start_iso:
            conds.append("event_time >= ?")
            params.append(start_iso)
        if end_iso:
            conds.append("event_time <= ?")
            params.append(end_iso)
        where_sql = f"WHERE {' AND '.join(conds)}" if conds else ""
        query = f"""
            SELECT event_id, event_time, country, event_name, importance,
                   previous, consensus, actual, surprise_z, source
            FROM global_economic_calendar
            {where_sql}
            ORDER BY event_time ASC
            LIMIT ?
        """
        params.append(max(1, min(int(limit), 500)))
        with self._lock:
            cur = self.conn.execute(query, params)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        return [dict(zip(cols, r, strict=False)) for r in rows]

    def upsert_cftc_cot_weekly(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入 CFTC COT 周度机构持仓（TFF 金融期货 + Disaggregated 商品期货）。"""
        if not rows:
            return 0
        dedup: dict[tuple[str, str, date], tuple[Any, ...]] = {}

        def _opt_f(v: Any) -> float | None:
            if v is None or v == "":
                return None
            try:
                fv = float(v)
                return fv if math.isfinite(fv) else None
            except (TypeError, ValueError):
                return None

        for r in rows:
            rtype = str(r.get("report_type") or "").strip()[:16]
            mcode = str(r.get("market_code") or "").strip()[:24]
            rdate = r.get("report_date")
            if not rtype or not mcode or not rdate:
                continue
            if isinstance(rdate, str):
                try:
                    rdate = date.fromisoformat(rdate[:10])
                except ValueError:
                    continue
            dedup[(rtype, mcode, rdate)] = (
                rtype,
                mcode,
                rdate,
                str(r.get("market_name") or "")[:96],
                str(r.get("asset_class") or "")[:32],
                float(_opt_f(r.get("open_interest")) or 0.0),
                _opt_f(r.get("asset_mgr_net")),
                _opt_f(r.get("lev_funds_net")),
                _opt_f(r.get("dealer_net")),
                _opt_f(r.get("managed_money_net")),
                _opt_f(r.get("net_chg_1w")),
                _opt_f(r.get("cot_pctile_52w")),
                _opt_f(r.get("cot_zscore_156w")),
                str(r.get("source") or "cftc")[:32],
            )
        if not dedup:
            return 0
        return self._bulk_upsert_tx(
            "cftc_cot_weekly",
            [
                "report_type", "market_code", "report_date", "market_name", "asset_class",
                "open_interest", "asset_mgr_net", "lev_funds_net", "dealer_net",
                "managed_money_net", "net_chg_1w", "cot_pctile_52w", "cot_zscore_156w", "source",
            ],
            list(dedup.values()),
        )

    def get_cftc_cot_latest(self) -> list[dict[str, Any]]:
        """读取每个追踪期货品种最新一期 CFTC COT 持仓分位与 Z-Score。"""
        query = """
            WITH ranked AS (
                SELECT
                    report_type, market_code, report_date, market_name, asset_class,
                    open_interest, asset_mgr_net, lev_funds_net, dealer_net,
                    managed_money_net, net_chg_1w, cot_pctile_52w, cot_zscore_156w, source,
                    ROW_NUMBER() OVER (PARTITION BY report_type, market_code ORDER BY report_date DESC) AS rn
                FROM cftc_cot_weekly
            )
            SELECT
                report_type, market_code, report_date, market_name, asset_class,
                open_interest, asset_mgr_net, lev_funds_net, dealer_net,
                managed_money_net, net_chg_1w, cot_pctile_52w, cot_zscore_156w, source
            FROM ranked
            WHERE rn = 1
            ORDER BY asset_class ASC, market_code ASC
        """
        with self._lock:
            cur = self.conn.execute(query)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["report_date"] = str(item["report_date"])[:10]
            out.append(item)
        return out

    def get_cftc_cot_history(self, market_code: str, limit: int = 156) -> list[dict[str, Any]]:
        """按日期升序查询单个期货品种近 N 周 CFTC COT 持仓历史。"""
        query = """
            SELECT * FROM (
                SELECT
                    report_type, market_code, report_date, market_name, asset_class,
                    open_interest, asset_mgr_net, lev_funds_net, dealer_net,
                    managed_money_net, net_chg_1w, cot_pctile_52w, cot_zscore_156w, source
                FROM cftc_cot_weekly
                WHERE market_code = ?
                ORDER BY report_date DESC
                LIMIT ?
            ) sub
            ORDER BY report_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [market_code.strip(), max(1, min(int(limit), 520))])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["report_date"] = str(item["report_date"])[:10]
            out.append(item)
        return out

    def upsert_global_rate_path_snapshots(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入央行市场隐含利率路径快照（支持 T-0 / T-7D / T-30D 鹰鸽再定价对比）。"""
        if not rows:
            return 0
        dedup: dict[tuple[date, str, date], tuple[Any, ...]] = {}

        def _opt_f(v: Any) -> float | None:
            if v is None or v == "":
                return None
            try:
                fv = float(v)
                return fv if math.isfinite(fv) else None
            except (TypeError, ValueError):
                return None

        for r in rows:
            sdate = r.get("snapshot_date")
            cb = str(r.get("central_bank") or "FED").strip().upper()[:16]
            mdate = r.get("meeting_date")
            if not sdate or not mdate:
                continue
            if isinstance(sdate, str):
                try:
                    sdate = date.fromisoformat(sdate[:10])
                except ValueError:
                    continue
            if isinstance(mdate, str):
                try:
                    mdate = date.fromisoformat(mdate[:10])
                except ValueError:
                    continue
            dedup[(sdate, cb, mdate)] = (
                sdate,
                cb,
                mdate,
                _opt_f(r.get("current_rate")),
                _opt_f(r.get("implied_rate")),
                _opt_f(r.get("prob_cut_50bp")),
                _opt_f(r.get("prob_cut_25bp")),
                _opt_f(r.get("prob_hold")),
                _opt_f(r.get("prob_hike_25bp")),
                _opt_f(r.get("cum_change_bp")),
                str(r.get("source") or "")[:32],
            )
        if not dedup:
            return 0
        return self._bulk_upsert_tx(
            "global_rate_path_snapshots",
            [
                "snapshot_date", "central_bank", "meeting_date", "current_rate", "implied_rate",
                "prob_cut_50bp", "prob_cut_25bp", "prob_hold", "prob_hike_25bp", "cum_change_bp", "source",
            ],
            list(dedup.values()),
        )

    def get_global_rate_path_snapshots(self, central_bank: str = "FED") -> dict[str, Any]:
        """读取最新一期及 T-7D / T-30D 市场隐含利率路径快照用于再定价分析。"""
        cb = central_bank.strip().upper()
        with self._lock:
            dt_rows = self.conn.execute(
                """
                SELECT DISTINCT snapshot_date
                FROM global_rate_path_snapshots
                WHERE central_bank = ?
                ORDER BY snapshot_date DESC
                LIMIT 60
                """,
                [cb],
            ).fetchall()
            if not dt_rows:
                return {"latest_date": None, "date_7d": None, "date_30d": None, "latest": [], "snap_7d": [], "snap_30d": []}

            dates = [r[0] for r in dt_rows]
            latest_dt = dates[0]
            dt_7d = next((d for d in dates[1:] if (latest_dt - d).days >= 6), dates[1] if len(dates) > 1 else None)
            dt_30d = next((d for d in dates[1:] if (latest_dt - d).days >= 25), dates[-1] if len(dates) > 1 else None)

            def _fetch(target_dt: date | None) -> list[dict[str, Any]]:
                if target_dt is None:
                    return []
                cur = self.conn.execute(
                    """
                    SELECT snapshot_date, central_bank, meeting_date, current_rate, implied_rate,
                           prob_cut_50bp, prob_cut_25bp, prob_hold, prob_hike_25bp, cum_change_bp, source
                    FROM global_rate_path_snapshots
                    WHERE central_bank = ? AND snapshot_date = ?
                    ORDER BY meeting_date ASC
                    """,
                    [cb, target_dt],
                )
                cols = [d[0] for d in cur.description] if cur.description else []
                res = []
                for row in cur.fetchall():
                    item = dict(zip(cols, row, strict=False))
                    item["snapshot_date"] = str(item["snapshot_date"])[:10]
                    item["meeting_date"] = str(item["meeting_date"])[:10]
                    res.append(item)
                return res

            return {
                "latest_date": str(latest_dt)[:10],
                "date_7d": str(dt_7d)[:10] if dt_7d else None,
                "date_30d": str(dt_30d)[:10] if dt_30d else None,
                "latest": _fetch(latest_dt),
                "snap_7d": _fetch(dt_7d),
                "snap_30d": _fetch(dt_30d),
            }

    def get_global_macro_stats(self) -> dict[str, Any]:
        """返回全球宏观数据湖覆盖统计（总行数、指标数、来源分布、COT 与利率路径快照数）。"""
        with self._lock:
            row = self.conn.execute(
                "SELECT COUNT(*), COUNT(DISTINCT series_id), MIN(obs_date), MAX(obs_date) FROM global_macro_series"
            ).fetchone()
            src_rows = self.conn.execute(
                "SELECT source, COUNT(DISTINCT series_id), MAX(obs_date) FROM global_macro_series GROUP BY source"
            ).fetchall()
            cal_cnt = self.conn.execute("SELECT COUNT(*) FROM global_economic_calendar").fetchone()
            cot_row = self.conn.execute(
                "SELECT COUNT(*), COUNT(DISTINCT market_code), MAX(report_date) FROM cftc_cot_weekly"
            ).fetchone()
            rp_row = self.conn.execute(
                "SELECT COUNT(DISTINCT snapshot_date), MAX(snapshot_date) FROM global_rate_path_snapshots"
            ).fetchone()
        return {
            "row_count": int(row[0] or 0) if row else 0,
            "series_count": int(row[1] or 0) if row else 0,
            "earliest_date": str(row[2])[:10] if (row and row[2]) else None,
            "latest_date": str(row[3])[:10] if (row and row[3]) else None,
            "calendar_events": int(cal_cnt[0] or 0) if cal_cnt else 0,
            "cot_rows": int(cot_row[0] or 0) if cot_row else 0,
            "cot_markets": int(cot_row[1] or 0) if cot_row else 0,
            "cot_latest_date": str(cot_row[2])[:10] if (cot_row and cot_row[2]) else None,
            "rate_path_snapshots": int(rp_row[0] or 0) if rp_row else 0,
            "rate_path_latest_date": str(rp_row[1])[:10] if (rp_row and rp_row[1]) else None,
            "sources": [
                {"source": str(s or ""), "series_count": int(c or 0), "latest_date": str(d)[:10] if d else None}
                for s, c, d in src_rows
            ],
        }

    # =========================================================================
    # 股票期权日度统计、中金所机构多空单与期权龙虎榜落湖读写
    # =========================================================================
    def upsert_option_daily_stats(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入上交所/深交所股票期权每日统计与 QVIX。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["underlying"]),
                r["trade_date"],
                str(r.get("name") or ""),
                str(r.get("exchange") or ""),
                int(r.get("contract_count") or 0),
                float(r.get("total_volume") or 0.0),
                float(r.get("call_volume") or 0.0),
                float(r.get("put_volume") or 0.0),
                float(r.get("volume_pcr") or 0.0),
                float(r.get("total_oi") or 0.0),
                float(r.get("call_oi") or 0.0),
                float(r.get("put_oi") or 0.0),
                float(r.get("oi_pcr") or 0.0),
                float(r.get("total_amount_wan") or 0.0),
                float(r["qvix"]) if r.get("qvix") is not None else None,
            )
            for r in rows
            if r.get("underlying") and r.get("trade_date") is not None
        ]
        if not params_list:
            return 0
        self._bulk_upsert_tx(
            "option_daily_stats",
            [
                "underlying",
                "trade_date",
                "name",
                "exchange",
                "contract_count",
                "total_volume",
                "call_volume",
                "put_volume",
                "volume_pcr",
                "total_oi",
                "call_oi",
                "put_oi",
                "oi_pcr",
                "total_amount_wan",
                "qvix",
            ],
            params_list,
        )
        return len(params_list)

    def get_option_daily_stats_history(
        self,
        underlying: str | None = None,
        limit: int = 60,
    ) -> list[dict[str, Any]]:
        """获取按日期升序排列的股票期权日度统计历史序列。"""
        with self._lock:
            if underlying:
                cur = self.conn.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM option_daily_stats
                        WHERE underlying = ?
                        ORDER BY trade_date DESC
                        LIMIT ?
                    ) sub
                    ORDER BY trade_date ASC
                    """,
                    [underlying, limit],
                )
            else:
                cur = self.conn.execute(
                    """
                    SELECT * FROM option_daily_stats
                    WHERE trade_date IN (
                        SELECT DISTINCT trade_date FROM option_daily_stats
                        ORDER BY trade_date DESC
                        LIMIT ?
                    )
                    ORDER BY trade_date ASC, underlying ASC
                    """,
                    [limit],
                )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    def get_option_daily_stats_by_date(
        self, trade_date: date | None = None
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """读取指定交易日或各标的各自最新可用日的股票期权日度统计（避免沪深披露时间差导致部分标的缺失）。"""
        with self._lock:
            if trade_date is None:
                cur = self.conn.execute(
                    """
                    SELECT
                        underlying, trade_date, name, exchange, contract_count,
                        total_volume, call_volume, put_volume, volume_pcr,
                        total_oi, call_oi, put_oi, oi_pcr, total_amount_wan, qvix
                    FROM (
                        SELECT *, ROW_NUMBER() OVER (PARTITION BY underlying ORDER BY trade_date DESC) AS rn
                        FROM option_daily_stats
                    ) sub
                    WHERE rn = 1
                    ORDER BY total_oi DESC, total_volume DESC
                    """
                )
            else:
                cur = self.conn.execute(
                    """
                    SELECT * FROM option_daily_stats
                    WHERE trade_date = ?
                    ORDER BY total_oi DESC, total_volume DESC
                    """,
                    [trade_date],
                )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        if not rows:
            return None, []
        out: list[dict[str, Any]] = []
        dates_seen: list[str] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            td_str = str(item["trade_date"])
            item["trade_date"] = td_str
            dates_seen.append(td_str)
            out.append(item)
        latest_d = max(dates_seen)
        return latest_d, out

    def upsert_cffex_inst_positions(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入中金所股指期货/股指期权每日机构合并多空持仓。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["product"]).upper(),
                r["trade_date"],
                str(r["broker"]),
                float(r.get("volume") or 0.0),
                float(r.get("volume_chg") or 0.0),
                float(r.get("long_oi") or 0.0),
                float(r.get("long_chg") or 0.0),
                float(r.get("short_oi") or 0.0),
                float(r.get("short_chg") or 0.0),
                float(r.get("net_oi") or 0.0),
                float(r.get("net_chg") or 0.0),
            )
            for r in rows
            if r.get("product") and r.get("broker") and r.get("trade_date") is not None
        ]
        if not params_list:
            return 0
        self._bulk_upsert_tx(
            "cffex_inst_positions",
            [
                "product",
                "trade_date",
                "broker",
                "volume",
                "volume_chg",
                "long_oi",
                "long_chg",
                "short_oi",
                "short_chg",
                "net_oi",
                "net_chg",
            ],
            params_list,
        )
        return len(params_list)

    def get_cffex_inst_positions_by_date(
        self,
        product: str,
        trade_date: date | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """读取指定品种及日期（或最新可用日）的中金所机构合并多空持仓明细。"""
        prod = product.strip().upper()
        with self._lock:
            if trade_date is None:
                latest_row = self.conn.execute(
                    "SELECT MAX(trade_date) FROM cffex_inst_positions WHERE product = ?",
                    [prod],
                ).fetchone()
                if not latest_row or latest_row[0] is None:
                    return None, []
                target_d = latest_row[0]
            else:
                target_d = trade_date
            cur = self.conn.execute(
                """
                SELECT * FROM cffex_inst_positions
                WHERE product = ? AND trade_date = ?
                ORDER BY (long_oi + short_oi) DESC
                """,
                [prod, target_d],
            )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return str(target_d), out

    def get_cffex_net_history(
        self,
        product: str,
        broker: str | None = None,
        limit: int = 45,
    ) -> list[dict[str, Any]]:
        """获取中金所指定品种的前20机构合计或单一头部机构（如中信期货）历史净多空曲线。"""
        prod = product.strip().upper()
        with self._lock:
            if broker:
                cur = self.conn.execute(
                    """
                    SELECT * FROM (
                        SELECT trade_date, long_oi, long_chg, short_oi, short_chg, net_oi, net_chg, volume
                        FROM cffex_inst_positions
                        WHERE product = ? AND broker = ?
                        ORDER BY trade_date DESC
                        LIMIT ?
                    ) sub
                    ORDER BY trade_date ASC
                    """,
                    [prod, broker, limit],
                )
            else:
                cur = self.conn.execute(
                    """
                    SELECT * FROM (
                        SELECT
                            trade_date,
                            SUM(long_oi) AS long_oi,
                            SUM(long_chg) AS long_chg,
                            SUM(short_oi) AS short_oi,
                            SUM(short_chg) AS short_chg,
                            SUM(net_oi) AS net_oi,
                            SUM(net_chg) AS net_chg,
                            SUM(volume) AS volume
                        FROM cffex_inst_positions
                        WHERE product = ?
                        GROUP BY trade_date
                        ORDER BY trade_date DESC
                        LIMIT ?
                    ) sub
                    ORDER BY trade_date ASC
                    """,
                    [prod, limit],
                )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    def upsert_option_lhb_daily(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入 ETF 股票期权经营机构每日龙虎榜明细。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["underlying"]),
                r["trade_date"],
                str(r["trade_type"]),
                str(r["broker"]),
                int(r.get("rank") or 0),
                float(r.get("qty") or 0.0),
                float(r.get("qty_change") or 0.0),
                float(r.get("net_qty") or 0.0),
                float(r.get("ratio") or 0.0),
            )
            for r in rows
            if r.get("underlying")
            and r.get("trade_date") is not None
            and r.get("trade_type")
            and r.get("broker")
        ]
        if not params_list:
            return 0
        self._bulk_upsert_tx(
            "option_lhb_daily",
            [
                "underlying",
                "trade_date",
                "trade_type",
                "broker",
                "rank",
                "qty",
                "qty_change",
                "net_qty",
                "ratio",
            ],
            params_list,
        )
        return len(params_list)

    def get_option_lhb_by_date(
        self,
        underlying: str | None = None,
        trade_date: date | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """读取指定 ETF 标的与日期（或最新可用日）的期权经营机构龙虎榜。"""
        with self._lock:
            if trade_date is None:
                if underlying:
                    latest_row = self.conn.execute(
                        "SELECT MAX(trade_date) FROM option_lhb_daily WHERE underlying = ?",
                        [underlying],
                    ).fetchone()
                else:
                    latest_row = self.conn.execute(
                        "SELECT MAX(trade_date) FROM option_lhb_daily"
                    ).fetchone()
                if not latest_row or latest_row[0] is None:
                    return None, []
                target_d = latest_row[0]
            else:
                target_d = trade_date

            if underlying:
                cur = self.conn.execute(
                    """
                    SELECT * FROM option_lhb_daily
                    WHERE underlying = ? AND trade_date = ?
                    ORDER BY trade_type ASC, rank ASC
                    """,
                    [underlying, target_d],
                )
            else:
                cur = self.conn.execute(
                    """
                    SELECT * FROM option_lhb_daily
                    WHERE trade_date = ?
                    ORDER BY underlying ASC, trade_type ASC, rank ASC
                    """,
                    [target_d],
                )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return str(target_d), out

    def get_stock_capital_flow_history(
        self, symbol: str, limit: int = 10
    ) -> list[dict[str, Any]]:
        """读取单只个股最近 N 个交易日落湖主力资金流明细（按日期升序）。"""
        with self._lock:
            cur = self.conn.execute(
                """
                SELECT * FROM (
                    SELECT trade_date, main_net, main_net_ratio, super_large_net, large_net, mid_net, small_net
                    FROM capital_flow_daily
                    WHERE symbol = ?
                    ORDER BY trade_date DESC
                    LIMIT ?
                ) sub
                ORDER BY trade_date ASC
                """,
                [symbol, limit],
            )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    def get_latest_capital_flows_batch(
        self, symbols: list[str], days: int = 5
    ) -> dict[str, dict[str, float]]:
        """批量聚合多只个股最近 N 日主力资金净流入总额（万元）与最新主力净流占比（%）。"""
        if not symbols:
            return {}
        with self._lock:
            cur = self.conn.execute(
                """
                WITH ranked AS (
                    SELECT
                        symbol,
                        main_net,
                        main_net_ratio,
                        ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) AS rn
                    FROM capital_flow_daily
                    WHERE symbol IN (SELECT UNNEST(?))
                )
                SELECT
                    symbol,
                    SUM(main_net) AS main_net_sum,
                    MAX(CASE WHEN rn = 1 THEN main_net_ratio END) AS latest_ratio
                FROM ranked
                WHERE rn <= ?
                GROUP BY symbol
                """,
                [list(symbols), max(1, int(days))],
            )
            rows = cur.fetchall()
        return {
            str(r[0]): {
                "main_net_5d_wan": round(float(r[1] or 0.0) / 1e4, 2),
                "main_net_ratio": round(float(r[2] or 0.0), 2),
            }
            for r in rows
        }

    def get_valuations_history_batch(
        self, symbols: list[str], start_date: str | None = None
    ) -> dict[str, list[tuple[str, dict[str, Any]]]]:
        """批量拉取多标的估值历史序列（按日期升序，供无未来函数组合回测按日对齐）。"""
        if not symbols:
            return {}
        with self._lock:
            params: list[Any] = [list(symbols)]
            date_clause = ""
            if start_date:
                date_clause = " AND trade_date >= ?"
                params.append(start_date)
            cur = self.conn.execute(
                f"""
                SELECT symbol, trade_date, pe_ttm, pb, total_mv, circ_mv, is_st
                FROM daily_valuation_snapshot
                WHERE symbol IN (SELECT UNNEST(?)){date_clause}
                ORDER BY symbol ASC, trade_date ASC
                """,
                params,
            )
            rows = cur.fetchall()
        out: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for r in rows:
            sym = str(r[0])
            td = str(r[1])
            total_mv = float(r[4]) if r[4] is not None else None
            total_mv_yi = (
                round(total_mv / 1e8, 2)
                if (total_mv is not None and total_mv > 1e6)
                else (round(total_mv, 2) if total_mv is not None else None)
            )
            out.setdefault(sym, []).append(
                (
                    td,
                    {
                        "pe_ttm": round(float(r[2]), 2) if r[2] is not None else None,
                        "pb": round(float(r[3]), 2) if r[3] is not None else None,
                        "total_mv_yi": total_mv_yi,
                        "is_st": bool(r[6]) if r[6] is not None else False,
                    },
                )
            )
        return out

    def get_capital_flows_history_batch(
        self, symbols: list[str], start_date: str | None = None
    ) -> dict[str, list[tuple[str, float, float]]]:
        """批量拉取多标的主力资金日度历史（按日期升序，供回测无未来函数计算滚动 5 日净流）。"""
        if not symbols:
            return {}
        with self._lock:
            params: list[Any] = [list(symbols)]
            date_clause = ""
            if start_date:
                date_clause = " AND trade_date >= ?"
                params.append(start_date)
            cur = self.conn.execute(
                f"""
                SELECT symbol, trade_date, main_net, main_net_ratio
                FROM capital_flow_daily
                WHERE symbol IN (SELECT UNNEST(?)){date_clause}
                ORDER BY symbol ASC, trade_date ASC
                """,
                params,
            )
            rows = cur.fetchall()
        out: dict[str, list[tuple[str, float, float]]] = {}
        for r in rows:
            out.setdefault(str(r[0]), []).append(
                (str(r[1]), float(r[2] or 0.0), float(r[3] or 0.0))
            )
        return out

    def get_session_prices(
        self, sessions: list[tuple[str, str]]
    ) -> dict[tuple[str, str], tuple[float, float, float, float | None]]:
        """Fetch exact sessions and their stored adjustment factors, never a substitute date."""
        if not sessions:
            return {}
        symbols, dates = zip(*dict.fromkeys(sessions), strict=True)
        with self._lock:
            rows = self.conn.execute(
                """
                WITH requested AS (
                    SELECT UNNEST(?::VARCHAR[]) AS symbol, UNNEST(?::DATE[]) AS trade_date
                )
                SELECT b.symbol, b.trade_date, b.open, b.high, b.close, b.adj_factor
                FROM daily_bars b JOIN requested r USING (symbol, trade_date)
                """,
                [list(symbols), list(dates)],
            ).fetchall()
        return {
            (str(sym), str(td)): (float(op), float(hi), float(cl), float(factor) if factor else None)
            for sym, td, op, hi, cl, factor in rows
        }

    def get_qfq_closes_from_date(
        self, symbols: list[str], start_date: str
    ) -> dict[str, list[tuple[str, float]]]:
        """批量拉取指定日期起的前复权收盘序列（按日期升序，用于 AI 研报 T+3/5/10 真实收益回填）。"""
        if not symbols:
            return {}
        with self._lock:
            sym_list = list(symbols)
            cur = self.conn.execute(
                """
                WITH latest_adj AS (
                    SELECT symbol, adj_factor AS latest_factor
                    FROM daily_bars
                    WHERE symbol IN (SELECT UNNEST(?))
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) = 1
                )
                SELECT
                    b.symbol,
                    b.trade_date,
                    CASE
                        WHEN COALESCE(l.latest_factor, 1.0) > 1e-6
                        THEN b.close * (COALESCE(b.adj_factor, 1.0) / COALESCE(l.latest_factor, 1.0))
                        ELSE b.close
                    END AS qfq_close
                FROM daily_bars b
                LEFT JOIN latest_adj l ON b.symbol = l.symbol
                WHERE b.symbol IN (SELECT UNNEST(?)) AND b.trade_date >= ?
                ORDER BY b.symbol ASC, b.trade_date ASC
                """,
                [sym_list, sym_list, start_date],
            )
            rows = cur.fetchall()
        out: dict[str, list[tuple[str, float]]] = {}
        for r in rows:
            px = float(r[2] or 0.0)
            if px > 0:
                out.setdefault(str(r[0]), []).append((str(r[1]), round(px, 4)))
        return out

    def get_health_dashboard(self) -> dict[str, Any]:
        """汇总数据湖各核心时序表的覆盖度、最新日期与成熟度体检报告。"""
        table_specs: list[tuple[str, str, str | None, str]] = [
            ("daily_bars", "全市场个股日K线", "symbol", "trade_date"),
            ("index_daily_bars", "核心指数日K线", "symbol", "trade_date"),
            ("daily_valuation_snapshot", "全市场估值横截面", "symbol", "trade_date"),
            ("capital_flow_daily", "个股主力资金流", "symbol", "trade_date"),
            ("sentiment_daily", "情绪周期日度史", None, "trade_date"),
            ("market_breadth_daily", "市场宽度日度史", None, "trade_date"),
            ("etf_share_daily", "宽基ETF官方份额", "symbol", "trade_date"),
            ("macro_market_daily", "宏观ERP与基差史", None, "trade_date"),
            ("global_macro_series", "全球宏观时序序列", "series_id", "obs_date"),
            ("global_economic_calendar", "全球宏观重磅日历", None, "event_time"),
            ("auction_ticks", "集合竞价三时点切片", "symbol", "trade_date"),
            ("option_daily_stats", "9大股票期权日统计", "underlying", "trade_date"),
            ("cffex_inst_positions", "中金所机构多空单", "product", "trade_date"),
            ("option_lhb_daily", "ETF期权机构龙虎榜", "underlying", "trade_date"),
            ("intraday_sector_timeline", "盘中板块强度分时轨", "sector_name", "trade_date"),
            ("intraday_sentiment_timeline", "盘中情绪微观分时轨", None, "trade_date"),
            ("intraday_focus_bars_1m", "核心梯队1m分时归档", "symbol", "trade_date"),
            ("hot_rank_daily", "全网人气与飙升榜", "symbol", "trade_date"),
            ("stock_gene_snapshot", "全市场涨停股性基因", "symbol", "as_of"),
        ]
        tables: list[dict[str, Any]] = []
        with self._lock:
            for tbl, label, entity_col, date_col in table_specs:
                if tbl not in _ALLOWED_LAKE_TABLES:
                    continue
                if entity_col:
                    row = self.conn.execute(
                        f"SELECT COUNT(*), COUNT(DISTINCT {entity_col}), MIN({date_col}), MAX({date_col}) FROM {tbl}"
                    ).fetchone()
                else:
                    row = self.conn.execute(
                        f"SELECT COUNT(*), COUNT(DISTINCT {date_col}), MIN({date_col}), MAX({date_col}) FROM {tbl}"
                    ).fetchone()
                cnt = int(row[0] or 0) if row else 0
                entities = int(row[1] or 0) if row else 0
                min_d = str(row[2]) if (row and row[2] is not None) else None
                max_d = str(row[3]) if (row and row[3] is not None) else None
                status = "healthy" if cnt > 0 else "empty"
                tables.append(
                    {
                        "table": tbl,
                        "label": label,
                        "row_count": cnt,
                        "entity_count": entities,
                        "earliest_date": min_d,
                        "latest_date": max_d,
                        "status": status,
                    }
                )

            hyd = self.get_hydration_stats(min_bars=120)
            total_syms = int(hyd.get("covered_count") or 0)
            mature_syms = int(hyd.get("mature_count") or 0)
            mature_pct = round(mature_syms / total_syms * 100.0, 1) if total_syms > 0 else 0.0

        gaps: list[str] = []
        for t in tables:
            if t["row_count"] == 0:
                gaps.append(f"{t['label']} ({t['table']}) 尚未同步入库")
        if total_syms > 0 and mature_pct < 40.0:
            gaps.append(f"日线成熟池（≥120根K线）覆盖率仅 {mature_pct}%，建议保持后台水合或触发日线同步")

        return {
            "db_path": str(self._db_path),
            "total_symbols": total_syms,
            "mature_symbols_120d": mature_syms,
            "mature_ratio_pct": mature_pct,
            "tables": tables,
            "gaps": gaps,
        }

    # =========================================================================
    # 短线情绪周期与盘中联动分时升级：时序落湖与极速查询接口
    # =========================================================================
    def upsert_intraday_sector_timeline(self, rows: list[dict[str, Any]]) -> int:
        """批量写入盘中板块强弱与资金流分时轨迹点。"""
        if not rows:
            return 0
        cols = [
            "trade_date",
            "tick_time",
            "sector_name",
            "sector_type",
            "avg_pct",
            "ret_3m",
            "main_net_inflow",
            "amount_share_pct",
            "limit_up_count",
            "broken_count",
            "up_ratio",
            "leader_symbol",
            "leader_name",
            "leader_pct",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            td = str(r.get("trade_date") or "").strip()[:10]
            tt = str(r.get("tick_time") or "").strip()[:8]
            sname = str(r.get("sector_name") or "").strip()
            if not td or not tt or not sname:
                continue
            params.append(
                (
                    td,
                    tt,
                    sname,
                    str(r.get("sector_type") or "concept"),
                    float(r.get("avg_pct") or 0.0),
                    float(r.get("ret_3m") or 0.0),
                    float(r.get("main_net_inflow") or 0.0),
                    float(r.get("amount_share_pct") or 0.0),
                    int(r.get("limit_up_count") or 0),
                    int(r.get("broken_count") or 0),
                    float(r.get("up_ratio") or 0.0),
                    str(r.get("leader_symbol") or ""),
                    str(r.get("leader_name") or ""),
                    float(r.get("leader_pct") or 0.0),
                )
            )
        return self._bulk_upsert_tx("intraday_sector_timeline", cols, params)

    def get_intraday_sector_timeline(
        self,
        trade_date: str,
        sector_names: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """读取指定交易日全天板块分时强弱与资金流轨迹（按时间升序）。"""
        td = str(trade_date or "").strip()[:10]
        if not td:
            return []
        with self._lock:
            if sector_names:
                clean = [s.strip() for s in sector_names if s and s.strip()]
                if not clean:
                    return []
                ph = ", ".join(["?"] * len(clean))
                rows = self.conn.execute(
                    f"""
                    SELECT trade_date, tick_time, sector_name, sector_type, avg_pct, ret_3m,
                           main_net_inflow, amount_share_pct, limit_up_count, broken_count,
                           up_ratio, leader_symbol, leader_name, leader_pct
                    FROM intraday_sector_timeline
                    WHERE trade_date = ? AND sector_name IN ({ph})
                    ORDER BY tick_time ASC, sector_name ASC
                    """,
                    [td, *clean],
                ).fetchall()
            else:
                rows = self.conn.execute(
                    """
                    SELECT trade_date, tick_time, sector_name, sector_type, avg_pct, ret_3m,
                           main_net_inflow, amount_share_pct, limit_up_count, broken_count,
                           up_ratio, leader_symbol, leader_name, leader_pct
                    FROM intraday_sector_timeline
                    WHERE trade_date = ?
                    ORDER BY tick_time ASC, sector_name ASC
                    """,
                    [td],
                ).fetchall()
        return [
            {
                "trade_date": str(r[0]),
                "tick_time": str(r[1]),
                "sector_name": str(r[2]),
                "sector_type": str(r[3] or "concept"),
                "avg_pct": round(float(r[4] or 0.0), 2),
                "ret_3m": round(float(r[5] or 0.0), 2),
                "main_net_inflow": round(float(r[6] or 0.0), 2),
                "amount_share_pct": round(float(r[7] or 0.0), 2),
                "limit_up_count": int(r[8] or 0),
                "broken_count": int(r[9] or 0),
                "up_ratio": round(float(r[10] or 0.0), 1),
                "leader_symbol": str(r[11] or ""),
                "leader_name": str(r[12] or ""),
                "leader_pct": round(float(r[13] or 0.0), 2),
            }
            for r in rows
        ]

    def upsert_intraday_sentiment_timeline(self, rows: list[dict[str, Any]]) -> int:
        """批量写入盘中情绪微观分时曲线切片。"""
        if not rows:
            return 0
        cols = [
            "trade_date",
            "tick_time",
            "score",
            "stage",
            "limit_up_count",
            "broken_count",
            "limit_down_count",
            "broken_rate",
            "up_ratio",
            "median_pct",
            "prev_zt_premium",
            "big_drawdown_count",
            "yellow_white_diff",
            "total_amount_yi",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            td = str(r.get("trade_date") or "").strip()[:10]
            tt = str(r.get("tick_time") or "").strip()[:8]
            if not td or not tt:
                continue
            params.append(
                (
                    td,
                    tt,
                    float(r.get("score") or 0.0),
                    str(r.get("stage") or ""),
                    int(r.get("limit_up_count") or 0),
                    int(r.get("broken_count") or 0),
                    int(r.get("limit_down_count") or 0),
                    float(r.get("broken_rate") or 0.0),
                    float(r.get("up_ratio") or 0.0),
                    float(r.get("median_pct") or 0.0),
                    float(r.get("prev_zt_premium") or 0.0),
                    int(r.get("big_drawdown_count") or 0),
                    float(r.get("yellow_white_diff") or 0.0),
                    float(r.get("total_amount_yi") or 0.0),
                )
            )
        return self._bulk_upsert_tx("intraday_sentiment_timeline", cols, params)

    def get_intraday_sentiment_timeline(self, trade_date: str) -> list[dict[str, Any]]:
        """查询指定交易日盘中情绪微观分时曲线（按时间升序）。"""
        td = str(trade_date or "").strip()[:10]
        if not td:
            return []
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT trade_date, tick_time, score, stage, limit_up_count, broken_count,
                       limit_down_count, broken_rate, up_ratio, median_pct, prev_zt_premium,
                       big_drawdown_count, yellow_white_diff, total_amount_yi
                FROM intraday_sentiment_timeline
                WHERE trade_date = ?
                ORDER BY tick_time ASC
                """,
                [td],
            ).fetchall()
        return [
            {
                "trade_date": str(r[0]),
                "tick_time": str(r[1]),
                "score": round(float(r[2] or 0.0), 1),
                "stage": str(r[3] or ""),
                "limit_up_count": int(r[4] or 0),
                "broken_count": int(r[5] or 0),
                "limit_down_count": int(r[6] or 0),
                "broken_rate": round(float(r[7] or 0.0), 1),
                "up_ratio": round(float(r[8] or 0.0), 1),
                "median_pct": round(float(r[9] or 0.0), 2),
                "prev_zt_premium": round(float(r[10] or 0.0), 2),
                "big_drawdown_count": int(r[11] or 0),
                "yellow_white_diff": round(float(r[12] or 0.0), 2),
                "total_amount_yi": round(float(r[13] or 0.0), 1),
            }
            for r in rows
        ]

    def upsert_intraday_focus_bars(self, rows: list[dict[str, Any]]) -> int:
        """批量归档当日核心梯队/龙头/中军/异动股 1m 分时数据（供盘后卡位共振回放）。"""
        if not rows:
            return 0
        cols = [
            "trade_date",
            "symbol",
            "hhmm",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "amount",
            "vwap",
            "pct_chg",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            td = str(r.get("trade_date") or "").strip()[:10]
            sym = str(r.get("symbol") or "").strip()
            hhmm = str(r.get("hhmm") or "").strip()[:5]
            c = float(r.get("close") or 0.0)
            if not td or not sym or not hhmm or c <= 0:
                continue
            v_raw = r.get("vwap")
            vwap_v = float(v_raw) if (v_raw is not None and math.isfinite(float(v_raw))) else None
            params.append(
                (
                    td,
                    sym,
                    hhmm,
                    float(r.get("open") or c),
                    float(r.get("high") or c),
                    float(r.get("low") or c),
                    c,
                    float(r.get("volume") or 0.0),
                    float(r.get("amount") or 0.0),
                    vwap_v,
                    float(r.get("pct_chg") or 0.0),
                )
            )
        return self._bulk_upsert_tx("intraday_focus_bars_1m", cols, params)

    def get_intraday_focus_bars(
        self, trade_date: str, symbols: list[str]
    ) -> dict[str, list[dict[str, Any]]]:
        """批量读取指定交易日一组标的已归档的 1m 分时序列。"""
        td = str(trade_date or "").strip()[:10]
        clean = [s.strip() for s in symbols if s and s.strip()]
        if not td or not clean:
            return {}
        ph = ", ".join(["?"] * len(clean))
        with self._lock:
            rows = self.conn.execute(
                f"""
                SELECT symbol, hhmm, open, high, low, close, volume, amount, vwap, pct_chg
                FROM intraday_focus_bars_1m
                WHERE trade_date = ? AND symbol IN ({ph})
                ORDER BY symbol ASC, hhmm ASC
                """,
                [td, *clean],
            ).fetchall()
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(str(r[0]), []).append(
                {
                    "time": f"{td} {r[1]}",
                    "hhmm": str(r[1]),
                    "open": round(float(r[2] or 0.0), 4),
                    "high": round(float(r[3] or 0.0), 4),
                    "low": round(float(r[4] or 0.0), 4),
                    "close": round(float(r[5] or 0.0), 4),
                    "volume": round(float(r[6] or 0.0), 2),
                    "amount": round(float(r[7] or 0.0), 2),
                    "vwap": round(float(r[8]), 4) if r[8] is not None else None,
                    "pct_chg": round(float(r[9] or 0.0), 2),
                }
            )
        return out

    def list_focus_bar_dates(self, limit: int = 30) -> list[str]:
        """列出数据湖中已归档核心 1m 分时或板块分时的交易日列表（降序）。"""
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT DISTINCT d FROM (
                    SELECT trade_date AS d FROM intraday_focus_bars_1m
                    UNION
                    SELECT trade_date AS d FROM intraday_sector_timeline
                ) ORDER BY d DESC LIMIT ?
                """,
                [int(limit)],
            ).fetchall()
        return [str(r[0]) for r in rows if r and r[0] is not None]

    def upsert_hot_rank_daily(self, rows: list[dict[str, Any]]) -> int:
        """批量写入全网个股人气榜与排名跃升快照。"""
        if not rows:
            return 0
        cols = [
            "trade_date",
            "symbol",
            "name",
            "rank",
            "prev_rank",
            "rank_change",
            "price",
            "pct_chg",
            "source",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            td = str(r.get("trade_date") or "").strip()[:10]
            sym = str(r.get("symbol") or "").strip()
            rk = int(r.get("rank") or 0)
            if not td or not sym or rk <= 0:
                continue
            prev_r = r.get("prev_rank")
            params.append(
                (
                    td,
                    sym,
                    str(r.get("name") or sym),
                    rk,
                    int(prev_r) if prev_r is not None else None,
                    int(r.get("rank_change") or 0),
                    float(r.get("price") or 0.0),
                    float(r.get("pct_chg") or 0.0),
                    str(r.get("source") or "eastmoney"),
                )
            )
        return self._bulk_upsert_tx("hot_rank_daily", cols, params)

    def get_hot_rank_daily(self, trade_date: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        """读取指定交易日（默认最新有效日）全网人气榜快照。"""
        with self._lock:
            td = str(trade_date or "").strip()[:10]
            if not td:
                row = self.conn.execute("SELECT MAX(trade_date) FROM hot_rank_daily").fetchone()
                td = str(row[0]) if (row and row[0] is not None) else ""
            if not td:
                return []
            rows = self.conn.execute(
                """
                SELECT trade_date, symbol, name, rank, prev_rank, rank_change, price, pct_chg, source
                FROM hot_rank_daily
                WHERE trade_date = ?
                ORDER BY rank ASC
                LIMIT ?
                """,
                [td, int(limit)],
            ).fetchall()
        return [
            {
                "trade_date": str(r[0]),
                "symbol": str(r[1]),
                "name": str(r[2] or r[1]),
                "rank": int(r[3]),
                "prev_rank": int(r[4]) if r[4] is not None else None,
                "rank_change": int(r[5] or 0),
                "price": round(float(r[6] or 0.0), 2),
                "pct_chg": round(float(r[7] or 0.0), 2),
                "source": str(r[8] or "eastmoney"),
            }
            for r in rows
        ]

    def upsert_stock_gene_snapshot(self, rows: list[dict[str, Any]]) -> int:
        """批量写入全市场历史涨停股性基因宽表。"""
        if not rows:
            return 0
        cols = [
            "symbol",
            "as_of",
            "lu_count_60d",
            "lu_count_180d",
            "max_streak_180d",
            "rebound_win_rate",
            "avg_t1_premium",
            "gene_score",
            "gene_tag",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            sym = str(r.get("symbol") or "").strip()
            as_of = str(r.get("as_of") or "").strip()[:10]
            if not sym or not as_of:
                continue
            params.append(
                (
                    sym,
                    as_of,
                    int(r.get("lu_count_60d") or 0),
                    int(r.get("lu_count_180d") or 0),
                    int(r.get("max_streak_180d") or 0),
                    float(r.get("rebound_win_rate") or 0.0),
                    float(r.get("avg_t1_premium") or 0.0),
                    float(r.get("gene_score") or 0.0),
                    str(r.get("gene_tag") or ""),
                )
            )
        return self._bulk_upsert_tx("stock_gene_snapshot", cols, params)

    def get_stock_gene_map(self, symbols: list[str] | None = None) -> dict[str, dict[str, Any]]:
        """按标的列表或全量读取历史涨停股性基因映射。"""
        with self._lock:
            if symbols:
                clean = [s.strip() for s in symbols if s and s.strip()]
                if not clean:
                    return {}
                ph = ", ".join(["?"] * len(clean))
                rows = self.conn.execute(
                    f"""
                    SELECT symbol, as_of, lu_count_60d, lu_count_180d, max_streak_180d,
                           rebound_win_rate, avg_t1_premium, gene_score, gene_tag
                    FROM stock_gene_snapshot
                    WHERE symbol IN ({ph})
                    """,
                    clean,
                ).fetchall()
            else:
                rows = self.conn.execute(
                    """
                    SELECT symbol, as_of, lu_count_60d, lu_count_180d, max_streak_180d,
                           rebound_win_rate, avg_t1_premium, gene_score, gene_tag
                    FROM stock_gene_snapshot
                    """
                ).fetchall()
        return {
            str(r[0]): {
                "symbol": str(r[0]),
                "as_of": str(r[1]),
                "lu_count_60d": int(r[2] or 0),
                "lu_count_180d": int(r[3] or 0),
                "max_streak_180d": int(r[4] or 0),
                "rebound_win_rate": round(float(r[5] or 0.0), 1),
                "avg_t1_premium": round(float(r[6] or 0.0), 2),
                "gene_score": round(float(r[7] or 0.0), 1),
                "gene_tag": str(r[8] or ""),
            }
            for r in rows
        }
