"""交易所盘后披露。行情、单列成交和全天统计口径不能互相替代。"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import Decimal, InvalidOperation

import httpx
from loguru import logger

from app.core.symbol import normalize_symbol
from app.providers.base import TurnoverRecord
from app.providers.builtin.exchange_reports import report_pages, xlsx_table

_SZ_REPORT = "https://www.szse.cn/api/report/ShowReport"
_Acquire = Callable[[], Awaitable[None]]


def _number(value: object, multiplier: int = 1) -> Decimal:
    raw = str(value).strip()
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", raw):
        raise ValueError("交易所量额非有效数字")
    try:
        return Decimal(raw.replace(",", "")) * multiplier
    except InvalidOperation as exc:
        raise ValueError("交易所量额精度异常") from exc


def _stock(code: str, market: str) -> str | None:
    if not re.fullmatch(r"\d{6}", code):
        raise ValueError("交易所证券代码格式异常")
    symbol = normalize_symbol(f"{code}.{market}")
    return symbol.standard if symbol.is_a_share else None


def _blocks(
    day: date, source: str, trades: list[tuple[str, Decimal, Decimal]],
) -> list[TurnoverRecord]:
    groups: dict[str, tuple[Decimal, Decimal, int]] = {}
    for symbol, volume, amount in trades:
        if volume <= 0 or amount <= 0 or volume != volume.to_integral_value():
            raise ValueError("大宗交易量额无效")
        qty, cash, count = groups.get(symbol, (Decimal(0), Decimal(0), 0))
        groups[symbol] = qty + volume, cash + amount, count + 1
    # 沪深按万股、万元保留两位。上交所逐条披露，深交所为分证券汇总。
    return [
        TurnoverRecord(
            symbol=symbol, trade_date=day, segment="block", source=source, records=count,
            volume=qty, amount=cash, volume_step=1 if source == "bse" else 100,
            amount_step=0.01 if source == "bse" else 100,
        )
        for symbol, (qty, cash, count) in groups.items()
    ]


async def sse_blocks(client: httpx.AsyncClient, acquire: _Acquire, day: date) -> list[TurnoverRecord]:
    async def load(page: int):
        await acquire()
        response = await client.get(
            "https://query.sse.com.cn/commonQuery.do",
            headers={"Referer": "https://www.sse.com.cn/disclosure/diclosure/block/deal/dzjyxx/"},
            params={
                "isPagination": "true", "pageHelp.pageSize": 100, "pageHelp.pageNo": page,
                "pageHelp.beginPage": page, "pageHelp.cacheSize": 1, "pageHelp.endPage": page,
                "sqlId": "COMMON_SSE_XXPL_JYXXPL_DZJYXX_L_1", "stockId": "",
                "startDate": str(day), "endDate": str(day),
            },
        )
        response.raise_for_status()
        part = response.json()["pageHelp"]
        return part["pageNo"], part["pageCount"], part["total"], part["data"]

    trades = []
    # 同股同价同量乃至相同营业部可以有多笔交易，用交易所序号识别重复页。
    for n, row in enumerate(await report_pages(load, 1), start=1):
        if row["tradedate"] != str(day) or int(row["NUM"]) != n:
            raise ValueError("上交所大宗交易日期或序号异常")
        if symbol := _stock(row["stockid"], "SH"):
            trades.append((symbol, _number(row["tradeqty"], 10000), _number(row["tradeamount"], 10000)))
    return _blocks(day, "sse", trades)


async def bse_blocks(client: httpx.AsyncClient, acquire: _Acquire, day: date) -> list[TurnoverRecord]:
    referer = "https://www.bse.cn/disclosure/agreement_transfer.html"
    (await client.get(referer)).raise_for_status()

    async def load(page: int):
        await acquire()
        response = await client.post(
            "https://www.bse.cn/tnqfgkcjxxController/btcjxxList.do", headers={"Referer": referer},
            data={
                "page": str(page), "startDate": str(day), "endDate": str(day), "btzqdm": "",
                "keywords": "", "xxfcbj": "2", "xxfcbjs[]": "2", "sortfield": "hqjsrq", "sorttype": "",
            },
        )
        response.raise_for_status()
        # 接口把 JSON 页包在 null([<page>, '']) 内，只解码页对象，禁止执行脚本。
        raw = response.text.strip().removesuffix(";")
        if not raw.startswith("null([") or not raw.endswith(", ''])"):
            raise ValueError("北交所大宗交易响应包装异常")
        part, = json.loads(raw[6:-6])
        return part["number"], part["totalPages"], part["totalElements"], part["content"]

    trades = []
    seen = set()
    for row in await report_pages(load, 0):
        key = row["hqbcjhth"], row["hqscjhth"]
        if (
            row["hqjsrq"] != day.strftime("%Y%m%d") or key in seen or not all(key)
            or row["hqfcbj"] != "2" or row["xxzrlx"] != "B"
        ):
            raise ValueError("北交所大宗交易日期、类型或成交编号异常")
        seen.add(key)
        if symbol := _stock(row["hqzqdm"], "BJ"):
            volume = _number(row["hqcjsl"])
            # 北交所公开每笔实际成交价与股数，逐笔精确计价，不使用股票收盘价。
            trades.append((symbol, volume, _number(row["hqcjjg"]) * volume))
    return _blocks(day, "bse", trades)


async def _szse_blocks(client: httpx.AsyncClient, acquire: _Acquire, day: date) -> list[TurnoverRecord]:
    async def load(page: int):
        await acquire()
        response = await client.get(
            _SZ_REPORT + "/data", params={
                "CATALOGID": "1932_dzjyzqjy_after", "SHOWTYPE": "JSON", "TABKEY": "tab1",
                "txtStart": str(day), "txtEnd": str(day), "PAGENO": page,
            },
        )
        response.raise_for_status()
        part = response.json()[0]
        meta = part["metadata"]
        return int(meta["pageno"]), int(meta["pagecount"]), int(meta["recordcount"]), part["data"]

    trades = []
    seen = set()
    for row in await report_pages(load, 1):
        if row["dqrq"] != str(day) or row["zqdm"] in seen:
            raise ValueError("深交所大宗汇总日期不符或证券重复")
        seen.add(row["zqdm"])
        if symbol := _stock(row["zqdm"], "SZ"):
            trades.append((symbol, _number(row["cjsl"], 10000), _number(row["cjje"], 10000)))
    return _blocks(day, "szse", trades)


def szse_daily(raw: bytes, day: date) -> list[TurnoverRecord]:
    """一次取官方日报，避免全市场逐证券请求。只读取有明确日期、列名和单位的原始数值。"""
    rows = iter(xlsx_table(raw))
    header = next(rows, ())
    expected = {0: "交易日期", 1: "证券代码", 7: "今收", 9: "成交量(万股)", 10: "成交金额(万元)"}
    if len(header) < 11 or any(header[i] != label for i, label in expected.items()):
        raise ValueError("深交所日报列名或单位已变化")
    seen = set()
    result = []
    for row in rows:
        if len(row) < 11 or row[0] != str(day) or row[1] in seen:
            raise ValueError("深交所日报日期、行格式或证券唯一性异常")
        seen.add(row[1])
        if symbol := _stock(row[1], "SZ"):
            result.append(TurnoverRecord(
                symbol=symbol, trade_date=day, source="szse", segment="daily_total",
                close=_number(row[7]), volume=_number(row[9], 10000), amount=_number(row[10], 10000),
                volume_step=100, amount_step=100,
            ))
    return result


async def szse_disclosure(client: httpx.AsyncClient, acquire: _Acquire, day: date) -> list[TurnoverRecord]:
    async def daily():
        await acquire()
        response = await client.get(
            _SZ_REPORT, params={
                "SHOWTYPE": "xlsx", "CATALOGID": "1815_stock_snapshot",
                "txtBeginDate": str(day), "txtEndDate": str(day),
            }, timeout=7.0,
        )
        response.raise_for_status()
        return await asyncio.to_thread(szse_daily, response.content, day)

    parts = await asyncio.gather(daily(), _szse_blocks(client, acquire, day), return_exceptions=True)
    records = []
    for part in parts:
        if isinstance(part, BaseException):
            if not isinstance(part, Exception):
                raise part
            logger.warning("深交所盘后披露暂不可用，保留已核实分项 {}", type(part).__name__)
        else:
            records.extend(part)
    if not records and any(isinstance(part, Exception) for part in parts):
        raise ValueError("深交所盘后披露未取到数据")
    return records
