"""Baostock 免费历史 K 线备源适配器。

特点：无需注册、免费稳定、极少封禁，作为历史日 K 线数据的终极稳定备源（priority=40）。
注意：Baostock 客户端为全局有状态同步会话，必须使用线程锁串行访问。
"""

from __future__ import annotations

import asyncio
import threading
from datetime import date
from typing import Any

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
    description = "极稳定的免费历史复权日K线备源，适合作为盘后批量补数兜底"
    priority = 35
    requires_api_key = False
    capabilities = {
        DataCapability.DAILY_BAR,
        DataCapability.INDEX_DAILY_BAR,
    }

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._logged_in = False
        self._bs: Any = None

    def _ensure_login(self) -> Any:
        if self._bs is None:
            import baostock as bs

            self._bs = bs
        if not self._logged_in:
            lg = self._bs.login()
            if lg.error_code != "0":
                raise RuntimeError(f"Baostock 登录失败: {lg.error_msg}")
            self._logged_in = True
        return self._bs

    def _fetch_sync(
        self,
        bs_code: str,
        std_symbol: str,
        start: date,
        end: date,
        is_index: bool,
        adjust: str = "qfq",
    ) -> list[DailyBar]:
        with self._lock:
            bs = self._ensure_login()
            fields = (
                "date,open,high,low,close,volume,amount,pctChg"
                if is_index
                else "date,open,high,low,close,volume,amount,pctChg,turn"
            )
            # adjustflag: "1" 后复权，"2" 前复权，"3" 不复权
            adj_flag = "3" if is_index else ("2" if adjust == "qfq" else ("1" if adjust == "hfq" else "3"))
            rs = bs.query_history_k_data_plus(
                bs_code,
                fields,
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                frequency="d",
                adjustflag=adj_flag,
            )
            if rs.error_code != "0":
                raise RuntimeError(f"Baostock 查询失败: {rs.error_msg}")

            bars: list[DailyBar] = []
            while rs.next():
                row = rs.get_row_data()
                if len(row) < 8 or not row[0] or not row[4]:
                    continue
                bars.append(
                    DailyBar(
                        symbol=std_symbol,
                        trade_date=date.fromisoformat(row[0]),
                        open=float(row[1]),
                        high=float(row[2]),
                        low=float(row[3]),
                        close=float(row[4]),
                        volume=float(row[5] or 0.0),
                        amount=float(row[6] or 0.0),
                        pct_chg=float(row[7]) if row[7] else None,
                        turnover_rate=float(row[8]) if (not is_index and len(row) > 8 and row[8]) else None,
                        adj_factor=1.0,
                    )
                )
            return bars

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
        return await asyncio.to_thread(
            self._fetch_sync,
            norm.baostock_code,
            norm.standard,
            start_date,
            end_date,
            is_index,
            adjust,
        )

    async def close(self) -> None:
        with self._lock:
            if self._logged_in and self._bs is not None:
                try:
                    self._bs.logout()
                finally:
                    self._logged_in = False
