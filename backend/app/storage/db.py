"""L3 业务数据库引擎初始化、会话管理与默认种子数据。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import cache
from typing import Any

from loguru import logger
from sqlalchemy import event, inspect, select, text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app import SCHEMA_EPOCH
from app.core.symbol import CORE_INDICES, normalize_symbol
from app.storage.models import Base, LhbBranchLabel, Security, SystemSetting, WatchlistItem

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
        self.memory_indexed = False
        self._engine: AsyncEngine | None = None
        self._primary: AsyncConnection | None = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None

    async def initialize(self) -> None:
        """建表或创建种子失败时，也要释放数据库连接和已持有的实例锁。"""
        if self._engine is not None:
            raise RuntimeError("业务数据库已初始化")
        try:
            await self._initialize()
        except BaseException:
            await self.close()
            raise

    async def _initialize(self) -> None:
        is_sqlite = self._database_url.startswith("sqlite")
        is_sqlite_memory = is_sqlite and (
            ":memory:" in self._database_url or "mode=memory" in self._database_url
        )
        connect_args: dict[str, Any] = {"timeout": 15} if is_sqlite else {}
        engine_kwargs: dict[str, Any] = {
            "echo": False,
            "future": True,
            "connect_args": connect_args,
        }
        # SQLite 单写者收紧连接池（6+6）减少 WAL 写锁争用；PostgreSQL 保持高并发连接池（20+30）
        if not is_sqlite_memory:
            if is_sqlite:
                engine_kwargs.update(
                    pool_size=6,
                    max_overflow=6,
                    pool_timeout=30,
                    pool_recycle=1800,
                )
            else:
                engine_kwargs.update(
                    pool_size=20,
                    max_overflow=30,
                    pool_timeout=30,
                    pool_recycle=1800,
                    pool_pre_ping=True,
                )

        self._engine = create_async_engine(self._database_url, **engine_kwargs)

        # SQLite 每连接 PRAGMA：先设 busy_timeout 再设其余参数，避免新连接握手期触发写锁竞争；
        # journal_mode=WAL 持久化于文件头，在 initialize() 中单次开启即可，避免每次建连重复加锁检查。
        if is_sqlite:

            @event.listens_for(self._engine.sync_engine, "invalidate")
            def _share_sqlite_stop(_dbapi_conn, record, _error) -> None:
                # SQLAlchemy 终止查询时，二次取消会让强制终止与异步 close 分别调用
                # aiosqlite.stop()。工作线程只能处理第一个停止标记，两处必须等同一个回执。
                driver = record.driver_connection
                stop = getattr(driver, "stop", None)
                if callable(stop):
                    driver.stop = cache(stop)

            @event.listens_for(self._engine.sync_engine, "connect")
            def _set_sqlite_pragma(dbapi_conn, _conn_record) -> None:  # type: ignore[no-untyped-def]
                cursor = dbapi_conn.cursor()
                cursor.execute("PRAGMA busy_timeout=15000;")
                cursor.execute("PRAGMA synchronous=NORMAL;")
                cursor.execute("PRAGMA foreign_keys=ON;")
                cursor.execute("PRAGMA cache_size=-8000;")
                cursor.execute("PRAGMA temp_store=MEMORY;")
                cursor.close()

        self._session_factory = async_sessionmaker(
            self._engine, expire_on_commit=False, class_=AsyncSession
        )

        if self._engine.dialect.name == "postgresql":
            # 不同宿主可能指向同一业务库。本地文件锁无法阻止另一主实例误恢复本机正在执行的任务。
            # 用独立的数据库会话持锁，覆盖建表、播种、任务恢复及整个主服务生命周期。
            self._primary = await self._engine.connect()
            async with self._primary.begin():
                schema = await self._primary.scalar(text("SELECT current_schema()"))
                schemas = await self._primary.scalar(text("SELECT current_schemas(false)"))
                if not schema or schema in {"public", "pg_catalog"} or list(schemas or []) != [schema]:
                    raise RuntimeError("请为新版指定独立的 PostgreSQL schema")
                acquired = await self._primary.scalar(
                    text("SELECT pg_try_advisory_lock(hashtext('AlphaPulse.V1'), hashtext(current_schema()))")
                )
                if not acquired:
                    raise RuntimeError("该 PostgreSQL schema 已被其他 AlphaPulse 主实例占用")

        async with self._engine.begin() as conn:
            # 先验证数据代际，再开启 WAL、建表或写入种子，旧库不做任何升级。
            tables = await conn.run_sync(lambda c: set(inspect(c).get_table_names()))
            if tables:
                if "ap_instance" not in tables or await conn.scalar(
                    text("SELECT epoch FROM ap_instance WHERE product='AlphaPulse'")
                ) != SCHEMA_EPOCH:
                    raise RuntimeError("拒绝打开非 AlphaPulse V1 数据空间，请指定新的空库")
            if is_sqlite and not is_sqlite_memory:
                await conn.execute(text("PRAGMA journal_mode=WAL;"))
            if not tables:
                await conn.execute(text("CREATE TABLE ap_instance (product VARCHAR(64) PRIMARY KEY, epoch INTEGER NOT NULL)"))
                await conn.execute(
                    text("INSERT INTO ap_instance VALUES ('AlphaPulse', :epoch)"), {"epoch": SCHEMA_EPOCH}
                )
            await conn.run_sync(Base.metadata.create_all)
            if is_sqlite:
                from app.storage.memory_index import ensure_memory_indexes

                self.memory_indexed = await ensure_memory_indexes(conn)

        await self._seed_defaults()
        logger.info("AlphaPulse V1 业务库已就绪")

    async def close(self) -> None:
        """释放数据库连接池。"""
        self._session_factory = None
        if self._primary is not None:
            # 会话级 advisory lock 不能随连接返回池中。
            primary, self._primary = self._primary, None
            try:
                await primary.invalidate()
            finally:
                await primary.close()
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None

    def pool_stats(self) -> dict[str, Any]:
        """返回连接池实时诊断指标，便于排查连接占用与容量水位。"""
        if self._engine is None:
            return {"initialized": False}
        pool = self._engine.pool
        info: dict[str, Any] = {
            "initialized": True,
            "pool_class": type(pool).__name__,
            "status": pool.status(),
        }
        for attr in ("size", "checkedin", "checkedout", "overflow"):
            fn = getattr(pool, attr, None)
            if callable(fn):
                try:
                    info[attr] = fn()
                except Exception:  # noqa: BLE001
                    pass
        max_ov = getattr(pool, "_max_overflow", None)
        if isinstance(max_ov, int):
            info["max_overflow"] = max_ov
        return info

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """获取异步数据库读写会话上下文（退出自动提交）。"""
        from app.operations.scope import observing, unit_of_work

        bound = unit_of_work.get()
        if bound is not None and bound[0] is self:
            yield bound[1]
            await bound[1].flush()
            return
        if self._session_factory is None:
            raise RuntimeError("DatabaseManager 尚未初始化")
        async with self._session_factory() as sess:
            try:
                if observing.get():
                    # 只读请求使用独立会话，禁止 ORM 写入或 DML，退出时关闭读事务。
                    from sqlalchemy import event as sa_event
                    def prevent_flush(*_):
                        raise RuntimeError("查询不能写入业务库")
                    def prevent_dml(state):
                        if not state.is_select:
                            raise RuntimeError("查询不能执行变更")
                    sa_event.listen(sess.sync_session, "before_flush", prevent_flush)
                    sa_event.listen(sess.sync_session, "do_orm_execute", prevent_dml)
                    yield sess
                    if sess.new or sess.dirty or sess.deleted:
                        raise RuntimeError("查询不能修改业务记录")
                    return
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

                from app.engines.sentiment_replay_common import _INITIAL_EDITABLE_SEAT_SEEDS
                from app.storage.models import WATCHLIST_GROUPS_SETTING_KEY

                if not await sess.get(SystemSetting, WATCHLIST_GROUPS_SETTING_KEY):
                    sess.add(SystemSetting(key=WATCHLIST_GROUPS_SETTING_KEY, value="[]"))
                if await sess.scalar(select(LhbBranchLabel.id).limit(1)) is None:
                    sess.add_all([
                        LhbBranchLabel(branch_keyword=kw, seat_category=cat, seat_label=label, note=note, source="seed")
                        for kw, cat, label, note in _INITIAL_EDITABLE_SEAT_SEEDS
                    ])
                for idx, (sym, name) in enumerate(_SEED_WATCHLIST):
                    sess.add(
                        WatchlistItem(
                            symbol=sym,
                            name=name,
                            group_name="自选股",
                            sort_order=idx,
                        )
                    )
