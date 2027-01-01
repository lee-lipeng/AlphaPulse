"""Baostock 历史日线备源。串行复用专用会话，避免同步 SDK 卡住后台线程或服务退出。"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from contextlib import suppress
from datetime import date
from pathlib import Path

from app.core.symbol import normalize_symbol
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    ProviderUnsupportedError,
)


class BaostockProvider(BaseDataProvider):
    """Baostock 免费历史 K 线适配器。"""

    provider_id = "baostock"
    short_name = "Baostock"
    display_name = "Baostock 证券宝 (免注册)"
    description = "免费历史复权日 K 线备源，适用于盘后补数"
    priority = 35
    requires_api_key = False
    capabilities = {
        DataCapability.DAILY_BAR,
        DataCapability.INDEX_DAILY_BAR,
    }

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._session: asyncio.subprocess.Process | None = None
        self._closed = False

    @staticmethod
    async def _start_session() -> asyncio.subprocess.Process:
        worker = Path(__file__).with_name("_baostock_session.py")
        return await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-B", "-u", str(worker),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=16 * 1024 * 1024,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )

    async def _stop_session(self, *, graceful: bool) -> None:
        session, self._session = self._session, None
        if session is None:
            return
        if session.stdin:
            session.stdin.close()
        if graceful:
            with suppress(TimeoutError):
                await asyncio.wait_for(session.wait(), timeout=1.0)
        if session.returncode is None:
            with suppress(ProcessLookupError):
                session.kill()
            await session.wait()

    async def _query(self, params: dict[str, str]) -> list[list[str]]:
        # SDK 使用进程全局连接，且登录和 recv 均可能长时间阻塞。排队的请求不占线程，
        # 中断已发出的查询时丢弃整个会话，避免下一笔请求读取到上一笔的回包。
        async with self._lock:
            if self._closed:
                raise RuntimeError("Baostock 数据源已关闭")
            # 等待同一个登录的请求可能早已进入路由候选，拿到锁后必须再检查。
            if self.access_denied_reason:
                raise ProviderUnsupportedError(self.access_denied_reason)
            try:
                async with asyncio.timeout(8.0):
                    if self._session is None or self._session.returncode is not None:
                        self._session = await self._start_session()
                    if self._closed:
                        raise RuntimeError("Baostock 数据源已关闭")
                    session = self._session
                    assert session.stdin is not None and session.stdout is not None
                    session.stdin.write(json.dumps(params).encode() + b"\n")
                    await session.stdin.drain()
                    line = await session.stdout.readline()
                    if not line:
                        raise RuntimeError("Baostock 会话已断开")
                    result = json.loads(line)
                    if "error" in result:
                        if result.get("access_denied"):
                            self.access_denied_reason = result["error"]
                        raise RuntimeError(result["error"])
                    return result["rows"]
            except (asyncio.CancelledError, Exception):
                await self._stop_session(graceful=False)
                raise

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[DailyBar]:
        norm = normalize_symbol(symbol, is_index=is_index)
        if norm.exchange.value == "BJ":
            raise ProviderUnsupportedError("Baostock 暂不支持北交所标的，自动交由其他免费源处理")
        fields = "date,open,high,low,close,volume,amount,pctChg"
        rows = await self._query({
            "code": norm.baostock_code,
            "fields": fields if is_index else fields + ",turn",
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "frequency": "d",
            "adjustflag": "3" if is_index else {"qfq": "2", "hfq": "1"}.get(adjust, "3"),
        })
        bars: list[DailyBar] = []
        for row in rows:
            if len(row) < 8 or not row[0] or not row[4]:
                continue
            bars.append(
                DailyBar(
                    symbol=norm.standard,
                    trade_date=date.fromisoformat(row[0]),
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[5] or 0.0),
                    amount=float(row[6] or 0.0),
                    pct_chg=float(row[7]) if row[7] else None,
                    turnover_rate=float(row[8]) if not is_index and len(row) > 8 and row[8] else None,
                    adj_factor=1.0,
                )
            )
        return bars

    async def close(self) -> None:
        self._closed = True
        await self._stop_session(graceful=not self._lock.locked())
