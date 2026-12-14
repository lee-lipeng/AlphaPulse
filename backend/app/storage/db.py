"""L3 业务数据库引擎初始化、会话管理与默认种子数据。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from loguru import logger
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.symbol import CORE_INDICES, normalize_symbol
from app.storage.models import Base, Security, WatchlistItem

# 首次冷启动预置代表性标的与宽基 ETF，保证离线/首次打开即可搜索与体验
_SEED_SECURITIES: list[tuple[str, str, str]] = [
    ("600519.SH", "贵州茅台", "白酒"),
    ("300750.SZ", "宁德时代", "电池"),
    ("000001.SZ", "平安银行", "银行"),
    ("601318.SH", "中国平安", "保险"),
    ("600036.SH", "招商银行", "银行"),
    ("002594.SZ", "比亚迪", "汽车整车"),
    ("688981.SH", "中芯国际", "半导体"),
    ("300059.SZ", "东方财富", "证券"),
    ("000858.SZ", "五粮液", "白酒"),
    ("601138.SH", "工业富联", "消费电子"),
    ("510300.SH", "沪深300ETF", "宽基ETF"),
    ("510050.SH", "上证50ETF", "宽基ETF"),
    ("510500.SH", "中证500ETF", "宽基ETF"),
    ("512100.SH", "中证1000ETF", "宽基ETF"),
    ("159915.SZ", "创业板ETF", "宽基ETF"),
    ("588000.SH", "科创50ETF", "宽基ETF"),
    ("512050.SH", "A500ETF基金", "宽基ETF"),
]

_SEED_WATCHLIST: list[tuple[str, str]] = [
    ("600519.SH", "贵州茅台"),
    ("300750.SZ", "宁德时代"),
    ("688981.SH", "中芯国际"),
    ("300059.SZ", "东方财富"),
    ("510300.SH", "沪深300ETF"),
    ("512100.SH", "中证1000ETF"),
]


def to_pinyin_abbr(name: str) -> str:
    """将中文证券简称转为拼音首字母缩写（如 '贵州茅台' -> 'gzmt'）。"""
    from pypinyin import Style, lazy_pinyin

    letters = lazy_pinyin(name, style=Style.FIRST_LETTER)
    return "".join(ch for ch in "".join(letters).lower() if ch.isalnum())


class DatabaseManager:
    """SQLAlchemy 异步数据库管理器。"""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url
        self._engine: AsyncEngine | None = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None

    async def initialize(self) -> None:
        """创建引擎、建表并注入初始种子数据。"""
        connect_args = {"timeout": 15} if self._database_url.startswith("sqlite") else {}
        self._engine = create_async_engine(
            self._database_url,
            echo=False,
            future=True,
            connect_args=connect_args,
        )

        # SQLite 启用 WAL 模式与外键约束，显著提升读写并发能力
        if self._database_url.startswith("sqlite"):

            @event.listens_for(self._engine.sync_engine, "connect")
            def _set_sqlite_pragma(dbapi_conn, _conn_record) -> None:  # type: ignore[no-untyped-def]
                cursor = dbapi_conn.cursor()
                cursor.execute("PRAGMA journal_mode=WAL;")
                cursor.execute("PRAGMA synchronous=NORMAL;")
                cursor.execute("PRAGMA foreign_keys=ON;")
                cursor.execute("PRAGMA busy_timeout=15000;")
                cursor.execute("PRAGMA cache_size=-32000;")
                cursor.execute("PRAGMA temp_store=MEMORY;")
                cursor.close()

        self._session_factory = async_sessionmaker(
            self._engine, expire_on_commit=False, class_=AsyncSession
        )

        async with self._engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            if self._database_url.startswith("sqlite"):
                await self._ensure_sqlite_columns(conn)
            elif conn.dialect.name == "postgresql":
                await conn.execute(text(
                    "ALTER TABLE intraday_signal_logs ADD COLUMN IF NOT EXISTS "
                    "t1_calculation_version INTEGER NOT NULL DEFAULT 0"
                ))

        await self._seed_defaults()
        logger.info("SQLite/SQLAlchemy 业务数据库初始化完成")

    @staticmethod
    async def _ensure_sqlite_columns(conn: Any) -> None:
        """为存量 SQLite 数据库轻量幂等补齐新增可选列，避免升级时丢弃本地数据。"""
        migrations: list[tuple[str, str, str]] = [
            ("trade_executions", "initial_stop_loss", "REAL"),
            ("intraday_signal_logs", "t1_calculation_version", "INTEGER NOT NULL DEFAULT 0"),
        ]
        for table, col, col_type in migrations:
            res = await conn.execute(text(f"PRAGMA table_info({table})"))
            existing_cols = {row[1] for row in res.fetchall()}
            if existing_cols and col not in existing_cols:
                await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}"))
                logger.info(f"SQLite 轻量迁移：已为 {table} 补齐列 {col} ({col_type})")

        # 为高频复合过滤路径幂等建立复合索引，加速排雷、信号追踪、研报归档与交易流水查询
        composite_indexes = (
            "CREATE INDEX IF NOT EXISTS idx_corp_ann_sym_pub ON corporate_announcements (symbol, publish_date)",
            "CREATE INDEX IF NOT EXISTS idx_corp_ann_risk_pub ON corporate_announcements (risk_level, publish_date)",
            "CREATE INDEX IF NOT EXISTS idx_intraday_sig_date_strat ON intraday_signal_logs (trade_date, strategy_id)",
            "CREATE INDEX IF NOT EXISTS idx_intraday_sig_sym_date ON intraday_signal_logs (symbol, trade_date)",
            "CREATE INDEX IF NOT EXISTS idx_ai_report_sym_created ON ai_research_reports (symbol, created_at)",
            "CREATE INDEX IF NOT EXISTS idx_trade_exec_sym_date ON trade_executions (symbol, trade_date)",
            "CREATE INDEX IF NOT EXISTS idx_sec_index_sym ON securities (is_index, symbol)",
        )
        for ddl in composite_indexes:
            await conn.execute(text(ddl))

    async def close(self) -> None:
        """释放数据库连接池。"""
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """获取异步数据库读写会话上下文（退出自动提交）。"""
        if self._session_factory is None:
            raise RuntimeError("DatabaseManager 尚未初始化")
        async with self._session_factory() as sess:
            try:
                yield sess
                await sess.commit()
            except Exception:
                await sess.rollback()
                raise

    @asynccontextmanager
    async def read_session(self) -> AsyncIterator[AsyncSession]:
        """获取轻量只读会话上下文（零不必要 commit 开销，避免写锁争用）。"""
        if self._session_factory is None:
            raise RuntimeError("DatabaseManager 尚未初始化")
        async with self._session_factory() as sess:
            yield sess

    async def _seed_defaults(self) -> None:
        """首次启动时写入核心指数、代表性标的与默认自选观察池。"""
        async with self.session() as sess:
            existing = await sess.scalar(select(Security.symbol).limit(1))
            if existing is None:
                for sym, name in CORE_INDICES.items():
                    norm = normalize_symbol(sym, is_index=True)
                    sess.add(
                        Security(
                            symbol=norm.standard,
                            code=norm.code,
                            name=name,
                            pinyin_abbr=to_pinyin_abbr(name),
                            exchange=norm.exchange.value,
                            board="index",
                            industry="宽基指数",
                            is_index=True,
                        )
                    )
                for sym, name, industry in _SEED_SECURITIES:
                    norm = normalize_symbol(sym)
                    sess.add(
                        Security(
                            symbol=norm.standard,
                            code=norm.code,
                            name=name,
                            pinyin_abbr=to_pinyin_abbr(name),
                            exchange=norm.exchange.value,
                            board=norm.board.value,
                            industry=industry,
                            is_st="ST" in name.upper(),
                            is_index=False,
                        )
                    )

            existing_wl = await sess.scalar(select(WatchlistItem.id).limit(1))
            if existing_wl is None:
                for idx, (sym, name) in enumerate(_SEED_WATCHLIST):
                    sess.add(
                        WatchlistItem(
                            symbol=sym,
                            name=name,
                            group_name="核心观察",
                            sort_order=idx,
                        )
                    )
