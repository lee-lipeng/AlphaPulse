"""交易所与指数编制机构公开日线，按各自披露单位归一化到股和元。"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Any

from app.core.calendar import CN_TZ, trading_calendar
from app.core.http import create_direct_async_client
from app.core.symbol import CORE_INDICES, normalize_symbol
from app.providers.base import BaseDataProvider, DailyBar, DataCapability, ProviderUnsupportedError
from app.providers.circuit_breaker import AsyncTokenBucket


def _daily(
    symbol: str, start: date, end: date,
    rows: Iterable[tuple[Any, ...]], *, volume_scale: int, amount_scale: int,
) -> list[DailyBar]:
    """拒绝无效价格和冲突的重复记录。不得跨越缺失的交易日计算涨幅。"""
    result: dict[date, DailyBar] = {}
    for raw_day, o, h, low, c, vol, amount, pct in rows:
        try:
            day = date.fromisoformat(str(raw_day))
            if not start <= day <= end or not trading_calendar.is_trading_day(day):
                continue
            values = [float(value) for value in (o, h, low, c, vol, amount)]
            change = float(pct) if pct is not None else None
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(value) and value > 0 for value in values):
            continue
        opening, high, bottom, close, volume, turnover = values
        if not bottom <= min(opening, close) <= max(opening, close) <= high:
            continue
        bar = DailyBar(
            symbol=symbol, trade_date=day, open=opening, high=high, low=bottom, close=close,
            volume=volume * volume_scale, amount=round(turnover * amount_scale, 2),
            pct_chg=change if change is not None and math.isfinite(change) else None,
        )
        if day in result and result[day] != bar:
            raise ValueError(f"{symbol} 在 {day} 的日线存在冲突")
        result[day] = bar
    bars = [result[d] for d in sorted(result)]
    for prev, bar in zip(bars, bars[1:], strict=False):
        if bar.pct_chg is None and trading_calendar.previous_trading_day(bar.trade_date) == prev.trade_date:
            bar.pct_chg = round(100 * (bar.close / prev.close - 1), 2)
    return bars


def exchange_daily(payload: dict, symbol: str, start: date, end: date) -> list[DailyBar]:
    """沪市日线返回开高低收，深市日线返回开收低高。两者成交量均为手。"""
    code, market = symbol.split(".")
    if market == "SH":
        if payload.get("code") != code:
            raise ValueError("上交所日线代码不符")
        rows = ((*r, None) for r in payload.get("kline") or [] if len(r) == 7)
    else:
        data = payload.get("data") or {}
        if str(payload.get("code")) != "0" or data.get("code") != code:
            raise ValueError("深交所日线代码不符")
        rows = (
            (r[0], r[1], r[4], r[3], r[2], r[7], r[8], r[6])
            for r in data.get("picupdata") or [] if len(r) == 9
        )
    return _daily(symbol, start, end, rows, volume_scale=100, amount_scale=1)


class CsIndexProvider(BaseDataProvider):
    """中证指数官网日线，含中证红利和北证 50。"""

    provider_id = "csindex"
    short_name = "中证指数"
    display_name = "中证指数公开行情"
    description = "沪市核心指数及北证 50 历史日线，成交额按官网披露精度换算"
    priority = 25
    capabilities = {DataCapability.INDEX_DAILY_BAR}
    index_amount_step = 1_000_000

    def __init__(self) -> None:
        self._bucket = AsyncTokenBucket(rate_per_sec=2, capacity=2, jitter_sec=0.02)
        self._client = create_direct_async_client(
            timeout_sec=4, connect_timeout_sec=2, max_connections=2, max_keepalive_connections=2,
        )

    async def fetch_daily_bars(
        self, symbol: str, start_date: date, end_date: date,
        is_index: bool = False, adjust: str = "none",
    ) -> list[DailyBar]:
        norm = normalize_symbol(symbol, is_index=is_index)
        if not is_index or norm.standard not in CORE_INDICES or norm.standard.endswith(".SZ"):
            raise ProviderUnsupportedError("中证指数不支持该标的")
        await self._bucket.acquire()
        # 官网可能在请求开始日插入一条非交易日的占位记录，将边界移出返回区间。
        response = await self._client.get(
            "https://www.csindex.com.cn/csindex-home/perf/index-perf",
            params={
                "indexCode": norm.code,
                "startDate": (start_date - timedelta(days=1)).strftime("%Y%m%d"),
                "endDate": end_date.strftime("%Y%m%d"),
            },
        )
        response.raise_for_status()
        payload = response.json()
        if str(payload.get("code")) != "200":
            raise ValueError("中证指数日线请求未成功")
        data = payload.get("data") or []
        if any(row.get("indexCode") != norm.code for row in data):
            raise ValueError("中证指数日线代码不符")
        rows = (
            (r.get("tradeDate"), r.get("open"), r.get("high"), r.get("low"), r.get("close"),
             r.get("tradingVol"), r.get("tradingValue"), r.get("changePct"))
            for r in data
        )
        # tradingVol 已为股，tradingValue 单位亿元，公开数据保留两位小数。
        return _daily(norm.standard, start_date, end_date, rows, volume_scale=1, amount_scale=100_000_000)

    async def close(self) -> None:
        await self._client.aclose()


class CniIndexProvider(BaseDataProvider):
    """国证指数官网日线。只启用与交易所成交统计范围一致的指数。"""

    provider_id = "cnindex"
    short_name = "国证指数"
    display_name = "国证指数公开行情"
    description = "国证 2000 历史日线，原始成交单位为股和元"
    priority = 24
    capabilities = {DataCapability.INDEX_DAILY_BAR}
    # 深证成指、创业板指即使点位相同，官网量额也与深交所行情口径不同。
    published_indices = frozenset({"399303.SZ"})

    def __init__(self) -> None:
        self._bucket = AsyncTokenBucket(rate_per_sec=1, capacity=1, jitter_sec=0.03)
        self._client = create_direct_async_client(
            timeout_sec=4, connect_timeout_sec=2, max_connections=2, max_keepalive_connections=2,
        )

    async def fetch_daily_bars(
        self, symbol: str, start_date: date, end_date: date,
        is_index: bool = False, adjust: str = "none",
    ) -> list[DailyBar]:
        norm = normalize_symbol(symbol, is_index=is_index)
        if not is_index or norm.standard not in self.published_indices:
            raise ProviderUnsupportedError("国证量额口径未核验")
        await self._bucket.acquire()
        response = await self._client.get(
            "https://www.cnindex.com.cn/market/market/getIndexDailyData",
            params={"indexCode": norm.code, "startDate": start_date.isoformat(), "endDate": end_date.isoformat()},
        )
        response.raise_for_status()
        payload = response.json()
        data = payload.get("data") or {}
        if str(payload.get("code")) != "200" or data.get("indexCode") != norm.code:
            raise ValueError("国证日线代码或状态异常")
        fields = data["item"]
        if len(fields) != len(set(fields)):
            raise ValueError("国证日线列名重复")
        rows = []
        for record in data.get("data") or []:
            row = dict(zip(fields, record, strict=True))
            day = datetime.fromtimestamp(row["timestamp"] / 1000, CN_TZ).date()
            pct = round(row["percent"] * 100, 2) if row.get("percent") is not None else None
            rows.append((
                day, row["open"], row["high"], row["low"], row["close"], row["volume"], row["amount"], pct,
            ))
        return _daily(norm.standard, start_date, end_date, rows, volume_scale=1, amount_scale=1)

    async def close(self) -> None:
        await self._client.aclose()


class SohuIndexProvider(BaseDataProvider):
    """补足深交所日线窗口以外的指数历史，成交量按手、金额按万元披露。"""

    provider_id = "sohu_index"
    short_name = "搜狐指数"
    display_name = "搜狐财经指数日线"
    description = "深市核心指数历史补采，已披露的交易所日线优先"
    priority = 28
    capabilities = {DataCapability.INDEX_DAILY_BAR}
    supplemental_indices = frozenset(s for s in CORE_INDICES if s.endswith(".SZ"))
    index_volume_step = 100
    index_amount_step = 10_000

    def __init__(self) -> None:
        self._bucket = AsyncTokenBucket(rate_per_sec=1, capacity=1, jitter_sec=0.03)
        self._client = create_direct_async_client(
            timeout_sec=4, connect_timeout_sec=2, max_connections=2, max_keepalive_connections=2,
        )

    async def fetch_daily_bars(
        self, symbol: str, start_date: date, end_date: date,
        is_index: bool = False, adjust: str = "none",
    ) -> list[DailyBar]:
        norm = normalize_symbol(symbol, is_index=is_index)
        if not is_index or norm.standard not in self.supplemental_indices:
            raise ProviderUnsupportedError("搜狐仅补采已核验的深市核心指数")
        await self._bucket.acquire()
        code = "zs_" + norm.code
        response = await self._client.get(
            "https://q.stock.sohu.com/hisHq",
            params={
                "code": code, "start": start_date.strftime("%Y%m%d"), "end": end_date.strftime("%Y%m%d"),
                "stat": 1, "order": "D", "period": "d", "rt": "json",
            },
            headers={"Referer": "https://q.stock.sohu.com/"},
        )
        response.raise_for_status()
        try:
            data = response.json()
        except UnicodeDecodeError:
            # 汇总字段可能带有 GBK 编码的日期描述。
            data = json.loads(response.content.decode("gb18030"))
        if not isinstance(data, list) or len(data) != 1 or data[0].get("code") != code or data[0].get("status") != 0:
            raise ValueError("搜狐日线代码或响应状态异常")
        rows = (
            (r[0], r[1], r[6], r[5], r[2], r[7], r[8], str(r[4]).removesuffix("%") if str(r[4]).endswith("%") else None)
            for r in data[0].get("hq") or [] if isinstance(r, list) and len(r) >= 9
        )
        return _daily(norm.standard, start_date, end_date, rows, volume_scale=100, amount_scale=10_000)

    async def close(self) -> None:
        await self._client.aclose()
