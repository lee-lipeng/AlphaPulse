"""Shared test fixtures for a consistent market clock."""

import os
import uuid
from datetime import datetime

import pytest

from app.core import calendar
from app.engines import (
    auto_sync,
    market_sync,
    short_term_anomaly,
    short_term_auction,
    short_term_capital,
    short_term_journal,
    short_term_premarket,
    short_term_review,
)


@pytest.fixture
def freeze_market_clock(monkeypatch):
    """Align all market-session checks without touching the system clock."""
    current: datetime

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return current.astimezone().replace(tzinfo=None)
            return current.astimezone(tz)

    def freeze(at: datetime) -> None:
        nonlocal current
        if at.utcoffset() is None:
            raise ValueError("The market test time must include a time zone")
        current = at
        for module in (
            calendar, auto_sync, market_sync, short_term_auction, short_term_anomaly,
            short_term_capital, short_term_journal, short_term_premarket, short_term_review,
        ):
            monkeypatch.setattr(module, "datetime", FrozenDateTime)

    return freeze


@pytest.fixture
async def operation_database_url(tmp_path, monkeypatch):
    """只有显式提供验收专用连接时才运行 PG。每个用例只清理自己新建的随机 schema。"""
    url = os.getenv("ALPHAPULSE_TEST_POSTGRES_URL")
    if not url:
        yield "sqlite+aiosqlite:///" + (tmp_path / "jobs.db").as_posix()
        return

    import asyncpg
    from sqlalchemy.ext.asyncio import create_async_engine

    assert url.startswith("postgresql+asyncpg://")
    conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    schema = "ap_test_" + uuid.uuid4().hex

    def isolated_engine(dsn, **options):
        options["connect_args"]["server_settings"] = {"search_path": schema}
        return create_async_engine(dsn, **options)

    try:
        await conn.execute(f"CREATE SCHEMA {schema}")
        try:
            monkeypatch.setattr("app.storage.db.create_async_engine", isolated_engine)
            yield url
        finally:
            await conn.execute(f"DROP SCHEMA {schema} CASCADE")
    finally:
        await conn.close()
