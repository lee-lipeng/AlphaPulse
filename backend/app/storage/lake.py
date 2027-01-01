"""L2 本地分析型量化数据湖（DuckDB + Parquet）。

负责高频读写全市场历史日 K 线、指数日线、估值横截面、真实主力资金流及宏观择时序列：
- 列式存储 + 向量化执行，全市场 5000+ 股票策略扫描控制在秒级；
- 内置单事务分块批量参数化写入与线程锁保障并发安全。
"""
from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from pathlib import Path
from typing import Any

import duckdb
from loguru import logger

from app.operations.scope import lake_write

from .lake_bars import MarketDataLakeBarsMixin
from .lake_common import _ALLOWED_LAKE_TABLES as _ALLOWED_LAKE_TABLES
from .lake_common import _SQL_IDENT_RE as _SQL_IDENT_RE
from .lake_common import _T as _T
from .lake_common import run_lake_async as run_lake_async
from .lake_evolution import MarketDataLakeEvolutionMixin
from .lake_flows import MarketDataLakeFlowsMixin
from .lake_intraday import MarketDataLakeIntradayMixin
from .lake_macro import MarketDataLakeMacroMixin
from .lake_schema import MarketDataLakeSchemaMixin
from .lake_valuation import MarketDataLakeValuationMixin


class MarketDataLake(
    MarketDataLakeSchemaMixin,
    MarketDataLakeBarsMixin,
    MarketDataLakeValuationMixin,
    MarketDataLakeMacroMixin,
    MarketDataLakeFlowsMixin,
    MarketDataLakeIntradayMixin,
    MarketDataLakeEvolutionMixin,
):
    """基于 DuckDB 的本地量化时序数据湖。"""

    def __init__(self, db_path: Path, parquet_dir: Path) -> None:
        self._db_path = db_path
        self._parquet_dir = parquet_dir
        self._lock = threading.RLock()
        self._conn: duckdb.DuckDBPyConnection | None = None
        # 写队列保持单线程串行确保写事务安全；读池启用 4 路并发游标池消除重型查询队头阻塞
        self._executor: ThreadPoolExecutor | None = None
        self._read_workers = 4
        self._read_executor: ThreadPoolExecutor | None = None
        self._stats_cache: tuple[float, dict[str, int]] | None = None
        self._health_cache: tuple[float, dict[str, Any]] | None = None

    def _get_executor(self) -> ThreadPoolExecutor:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="duckdb-write")
        return self._executor

    def configure_read_workers(self, workers: int) -> None:
        if workers != self._read_workers:
            previous = self._read_executor
            self._read_workers = workers
            self._read_executor = None
            if previous:
                previous.shutdown(wait=False)

    def _get_read_executor(self) -> ThreadPoolExecutor:
        if self._read_executor is None:
            self._read_executor = ThreadPoolExecutor(max_workers=self._read_workers, thread_name_prefix="duckdb-read")
        return self._read_executor

    @contextmanager
    @lake_write
    def write_connection(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """串行执行需要共用主连接的读改写操作，由数据湖管理锁的生命周期。"""
        with self._lock:
            yield self.conn

    def read_cursor(self) -> duckdb.DuckDBPyConnection:
        """基于主连接派生轻量只读游标（DuckDB 官方支持多线程独立 cursor 并发读）。"""
        return self.conn.cursor()

    async def run_read_async(self, fn: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
        """在并发只读线程池执行 DuckDB 查询，避免与重型写入或统计任务发生队头阻塞。"""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._get_read_executor(), copy_context().run, lambda: fn(*args, **kwargs))

    async def run_async(self, fn: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
        """在专用工作线程上执行 DuckDB 同步查询/写入，防止阻塞 AsyncIO 主事件循环。"""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._get_executor(), copy_context().run, lambda: fn(*args, **kwargs))


    def checkpoint(self) -> bool:
        """显式执行 DuckDB CHECKPOINT 刷盘（替代外部路由直接穿透访问 _lock/_conn）。"""
        try:
            with self._lock:
                if self._conn is not None:
                    self._conn.execute("CHECKPOINT")
            return True
        except Exception:  # noqa: BLE001
            return False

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
        if self._read_executor is not None:
            self._read_executor.shutdown(wait=False)
            self._read_executor = None
        self._health_cache = None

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
        insert_mode = "IGNORE" if keep_existing else "REPLACE"

        # 大批量（>=300 行）走 DuckDB 原生 Pandas DataFrame 向量化写入（较 SQL VALUES 提速 ~13x，显著缩短持锁时间）
        if len(params_list) >= 300:
            try:
                import pandas as pd

                pdf = pd.DataFrame.from_records(params_list, columns=columns)
                tmp_name = "_ap_bulk_upsert_df"
                with self._lock:
                    self.conn.execute("BEGIN TRANSACTION")
                    try:
                        self.conn.register(tmp_name, pdf)
                        try:
                            cursor = self.conn.execute(
                                f"INSERT OR {insert_mode} INTO {table} ({col_sql}) "
                                f"SELECT {col_sql} FROM {tmp_name}"
                                + (" RETURNING 1" if keep_existing else "")
                            )
                            written = len(cursor.fetchall()) if keep_existing else len(params_list)
                        finally:
                            try:
                                self.conn.unregister(tmp_name)
                            except Exception:  # noqa: BLE001
                                pass
                        self.conn.execute("COMMIT")
                        self._stats_cache = None
                        return written
                    except Exception:
                        try:
                            self.conn.execute("ROLLBACK")
                        except Exception:  # noqa: BLE001
                            pass
                        raise
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"DuckDB 向量化批写回退参数化 SQL [{table}]: {exc}")

        row_ph = "(" + ", ".join(["?"] * len(columns)) + ")"
        chunk_size = 250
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
