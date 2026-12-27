"""交易所公开快照，支持沪深小批量查询和沪北整板恢复。"""

import asyncio
import json
import math
from datetime import datetime, timedelta

from app.core.calendar import CN_TZ, trading_calendar
from app.core.http import create_direct_async_client
from app.core.symbol import Exchange, NormalizedSymbol, normalize_symbol
from app.providers.base import (
    BaseDataProvider,
    DataCapability,
    OrderBookLevel,
    ProviderUnsupportedError,
    QuoteSnapshot,
)
from app.providers.circuit_breaker import AsyncTokenBucket


def _number(value: object) -> float:
    number = float(str(value))
    if not math.isfinite(number) or number < 0:
        raise ValueError("交易所行情数值异常")
    return number


def _snapshot(
    symbol: NormalizedSymbol, name: str, fields: list, stamp: datetime, source: str
) -> QuoteSnapshot:
    now = datetime.now(CN_TZ)
    effective = trading_calendar.effective_quote_datetime(now)
    if stamp.date() != effective.date() or stamp > now + timedelta(seconds=30):
        raise ValueError("交易所行情日期不符或时间超前")
    if effective - stamp > timedelta(seconds=90):
        raise ValueError("交易所行情已过期")
    price, previous, opening, high, low, volume, amount = map(_number, fields)
    if min(price, previous) <= 0 or not name or (high and low and not low <= price <= high):
        raise ValueError("交易所行情价格或名称无效")
    # 深市快照及沪市指数以手计量，沪市股票和 ETF 已按股/份计量。
    if symbol.exchange == Exchange.SZ or symbol.is_index:
        volume *= 100
    return QuoteSnapshot(
        symbol=symbol.standard, name=name, price=price, prev_close=previous,
        open=opening, high=high, low=low, volume=volume, amount=amount,
        change=round(price - previous, 4), pct_chg=round((price - previous) / previous * 100, 2),
        source=source, updated_at=min(effective, stamp),
        # 沪北整板更新时间不作为单只股票的归档凭证。
        exchange_timestamp=stamp if symbol.exchange == Exchange.SZ else None,
    )


class _ExchangeQuotes(BaseDataProvider):
    capabilities = {DataCapability.SPOT_QUOTE}
    exchange: Exchange
    batch_limit: int

    def __init__(self) -> None:
        self._bucket = AsyncTokenBucket(rate_per_sec=2, capacity=2, jitter_sec=0.02)
        self._client = create_direct_async_client(
            timeout_sec=2.5, connect_timeout_sec=1.5, max_connections=2, max_keepalive_connections=2,
        )

    def _symbols(self, symbols: list[str]) -> dict[str, NormalizedSymbol]:
        if not symbols or len(symbols) > self.batch_limit:
            raise ProviderUnsupportedError("超出交易所公开快照批量范围")
        result = {}
        for raw in symbols:
            symbol = normalize_symbol(raw)
            if symbol.exchange != self.exchange:
                raise ProviderUnsupportedError("交易所不支持跨市场查询")
            result[symbol.code] = symbol
        return result

    async def close(self) -> None:
        await self._client.aclose()


class SseQuoteProvider(_ExchangeQuotes):
    provider_id = "sse"
    short_name = "上交所"
    has_exchange_time = False
    scan_markets = ("SH",)
    display_name = "上交所公开行情"
    description = "沪市股票、ETF 与部分指数小批量快照及沪市股票全板恢复"
    priority = 22
    exchange = Exchange.SH
    batch_limit = 20

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        if len(symbols) >= 1000 and all(s.endswith(".SH") for s in symbols):
            await self._bucket.acquire()
            response = await self._client.get(
                "https://yunhq.sse.com.cn:32042/v1/sh1/list/exchange/equity",
                params={"select": "code,name,last,prev_close,open,high,low,volume,amount",
                        "begin": 0, "end": 4000},
            )
            response.raise_for_status()
            payload = response.json()
            if payload["total"] != len(payload["list"]):
                raise ValueError("沪市股票全板响应不完整")
            return await asyncio.to_thread(self._parse, payload, {s[:6]: normalize_symbol(s) for s in symbols})
        requested = self._symbols(symbols)
        await self._bucket.acquire()
        response = await self._client.get(
            "https://yunhq.sse.com.cn:32042/v1/sh1/list/self/" + "_".join(requested),
            params={"select": "code,name,last,prev_close,open,high,low,volume,amount"},
        )
        response.raise_for_status()
        return self._parse(response.json(), requested)

    def _parse(self, payload: dict, requested: dict[str, NormalizedSymbol]) -> list[QuoteSnapshot]:
        stamp = datetime.strptime(
            f"{payload['date']}{int(payload['time']):06d}", "%Y%m%d%H%M%S"
        ).replace(tzinfo=CN_TZ)
        quotes = {}
        for code, name, *fields in payload["list"]:
            if code in requested and fields[0] and fields[1]:
                quotes[code] = _snapshot(requested[code], name, fields, stamp, self.provider_id)
        if not quotes:
            raise ProviderUnsupportedError("上交所未覆盖请求代码")
        return [quotes[code] for code in requested if code in quotes]


class BseQuoteProvider(_ExchangeQuotes):
    provider_id = "bse"
    short_name = "北交所"
    has_exchange_time = False
    scan_markets = ("BJ",)
    display_name = "北交所全板行情"
    description = "北交所股票整板备用快照，逐页核验交易日、总量和证券代码"
    priority = 24
    exchange = Exchange.BJ
    batch_limit = 1200

    def __init__(self) -> None:
        super().__init__()
        self._bucket = AsyncTokenBucket(rate_per_sec=4, capacity=2, jitter_sec=0.02)

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        if len(symbols) < 200:
            raise ProviderUnsupportedError("北交所整板接口仅用于大批量请求")
        requested = self._symbols(symbols)
        referer = "https://www.bse.cn/nq/quotation.html"
        (await self._client.get(referer)).raise_for_status()

        async def page(number: int) -> dict:
            await self._bucket.acquire()
            response = await self._client.post(
                "https://www.bse.cn/nqhqController/nqhq_en.do",
                headers={"Referer": referer},
                data={"page": str(number), "type_en": '["B"]', "sortfield": "hqzqdm",
                      "sorttype": "asc", "xxfcbj_en": "[2]", "zqdm": ""},
            )
            response.raise_for_status()
            # 只解码已知的 JSON 包装，不执行远端脚本。
            raw = response.text.strip().removesuffix(";")
            if raw.startswith("null(") and raw.endswith(")"):
                raw = raw[5:-1]
            result, = json.loads(raw)
            if result["number"] != number:
                raise ValueError("北交所行情页码错误")
            return result

        first = await page(0)
        count = first["totalPages"]
        if not 1 <= count <= 60:
            raise ValueError("北交所行情页数异常")
        # 每次只并发两页，响应异常时不再调度后续页面。
        pages = [first]
        for i in range(1, count, 2):
            pages.extend(await asyncio.gather(*(page(j) for j in range(i, min(i + 2, count)))))
        rows = {row["hqzqdm"]: row for part in pages for row in part["content"]}
        if sum(len(part["content"]) for part in pages) != len(rows) or any(
            part["totalElements"] != len(rows) or part["totalPages"] != count for part in pages
        ):
            raise ValueError("北交所行情分页缺失或重复")
        quotes = []
        for code, symbol in requested.items():
            row = rows.get(code)
            if not row or not row["hqzjcj"] or not row["hqzrsp"]:
                continue
            stamp = datetime.strptime(
                f"{row['hqjsrq']}{int(row['hqgxsj']):06d}", "%Y%m%d%H%M%S"
            ).replace(tzinfo=CN_TZ)
            quotes.append(_snapshot(
                symbol, row["hqzqjc"],
                [row[k] for k in ("hqzjcj", "hqzrsp", "hqjrkp", "hqzgcj", "hqzdcj", "hqcjsl", "hqcjje")],
                stamp, self.provider_id,
            ))
        return quotes


class SzseQuoteProvider(_ExchangeQuotes):
    provider_id = "szse"
    short_name = "深交所"
    has_exchange_time = True
    scan_limit = 0
    display_name = "深交所公开行情"
    description = "深市股票、ETF 和指数快照，含可用五档盘口，单批最多 3 只"
    priority = 23
    exchange = Exchange.SZ
    batch_limit = 3

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        requested = self._symbols(symbols)
        return await asyncio.gather(*(self._fetch(symbol) for symbol in requested.values()))

    async def _fetch(self, symbol: NormalizedSymbol) -> QuoteSnapshot:
        await self._bucket.acquire()
        response = await self._client.get(
            "https://www.szse.cn/api/market/ssjjhq/getTimeData",
            params={"marketId": "1", "code": symbol.code},
        )
        response.raise_for_status()
        payload = response.json()
        item = payload.get("data") or {}
        if str(payload.get("code")) != "0" or item.get("code") != symbol.code:
            raise ValueError("深交所未返回目标证券")
        stamp = datetime.strptime(item["marketTime"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=CN_TZ)
        quote = _snapshot(
            symbol, item["name"],
            [item[k] for k in ("now", "close", "open", "high", "low", "volume", "amount")],
            stamp, self.provider_id,
        )
        levels = item.get("sellbuy5") or []
        if len(levels) == 10 and not symbol.is_index:
            for side, rows in ((quote.asks, levels[:5]), (quote.bids, levels[5:])):
                for row in rows:
                    if row.get("price") in (None, "", "-") or not row.get("volume"):
                        continue
                    price, volume = _number(row["price"]), _number(row["volume"])
                    if price and volume:
                        side.append(OrderBookLevel(price=price, volume_lots=volume))
            quote.bid1_price = quote.bids[0].price if quote.bids else None
            quote.ask1_price = quote.asks[0].price if quote.asks else None
            quote.has_orderbook = bool(quote.bids or quote.asks)
        return quote
