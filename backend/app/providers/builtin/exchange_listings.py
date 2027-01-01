"""从沪深北交易所在市名单取得 A 股目录，拒绝缺页、重复和越市的结果。"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from datetime import date

import httpx

from app.core.calendar import trading_calendar
from app.core.symbol import normalize_symbol
from app.providers.base import SecurityInfo
from app.providers.builtin.exchange_reports import report_pages, xlsx_table

_Acquire = Callable[[], Awaitable[None]]


def _listing(
    market: str, code: str, name: str, industry: str, listed: str, removed: str | None = None,
) -> SecurityInfo | None:
    symbol = normalize_symbol(f"{code}.{market}")
    if not symbol.is_a_share or not name.strip() or name.strip() == "-":
        raise ValueError("交易所名单证券类型或简称异常")
    today = trading_calendar.today_cn()
    listed_on = date.fromisoformat(listed)
    if listed_on > today or (
        removed and removed != "-" and date.fromisoformat(removed) <= today
    ):
        return None
    industry = re.sub(r"^[A-Z]\s+", "", (industry or "").strip())
    return SecurityInfo(
        symbol=symbol.standard, code=code, name=name.strip(), exchange=market, listed_on=listed_on,
        board=symbol.board.value, industry=industry if industry != "-" else "", is_st="ST" in name.upper(),
    )


async def sse_listings(client: httpx.AsyncClient, acquire: _Acquire) -> list[SecurityInfo]:
    async def board(kind: str):
        async def load(page: int):
            await acquire()
            response = await client.get(
                "https://query.sse.com.cn/sseQuery/commonQuery.do",
                headers={"Referer": "https://www.sse.com.cn/assortment/stock/list/share/"},
                params={
                    "STOCK_TYPE": kind, "REG_PROVINCE": "", "CSRC_CODE": "", "STOCK_CODE": "",
                    "sqlId": "COMMON_SSE_CP_GPJCTPZ_GPLB_GP_L", "COMPANY_STATUS": "2,4,5,7,8",
                    "type": "inParams", "isPagination": "true", "pageHelp.cacheSize": 1,
                    "pageHelp.beginPage": page, "pageHelp.pageNo": page, "pageHelp.endPage": page,
                    "pageHelp.pageSize": 2000,
                }, timeout=8.0,
            )
            response.raise_for_status()
            part = response.json()["pageHelp"]
            return part["pageNo"], part["pageCount"], part["total"], part["data"]

        rows = await report_pages(load, 1)
        if not rows or any(r["STOCK_TYPE"] != kind for r in rows):
            raise ValueError("上交所目录板块不符或为空")
        return [
            _listing("SH", r["A_STOCK_CODE"], r["SEC_NAME_CN"], r["CSRC_CODE_DESC"], r["LIST_DATE"], r["DELIST_DATE"])
            for r in rows
        ]

    # 合并请求设置较大的 pageSize 也可能只返回首 2,000 条，分别校验两个板块。
    parts = await asyncio.gather(board("1"), board("8"))
    return [s for rows in parts for s in rows if s]


def _szse_listings(raw: bytes, expected: int) -> list[SecurityInfo]:
    table = xlsx_table(raw)
    if len(table) != expected + 1:
        raise ValueError("深交所代码表行数与网页公布总数不符")
    rows = iter(table)
    header = next(rows, ())
    fields = [header.index(name) for name in ("A股代码", "A股简称", "所属行业", "A股上市日期")]
    result = []
    for row in rows:
        code, name, industry, listed = (row[i] for i in fields)
        if item := _listing("SZ", code, name, industry, listed):
            result.append(item)
    return result


async def szse_listings(client: httpx.AsyncClient, acquire: _Acquire) -> list[SecurityInfo]:
    url = "https://www.szse.cn/api/report/ShowReport"
    params = {"CATALOGID": "1110", "TABKEY": "tab1"}
    await acquire()
    metadata = await client.get(url + "/data", params={**params, "SHOWTYPE": "JSON"})
    metadata.raise_for_status()
    expected = int(metadata.json()[0]["metadata"]["recordcount"])
    await acquire()
    response = await client.get(url, timeout=8.0, params={**params, "SHOWTYPE": "xlsx"})
    response.raise_for_status()
    return await asyncio.to_thread(_szse_listings, response.content, expected)


async def bse_listings(client: httpx.AsyncClient, acquire: _Acquire) -> list[SecurityInfo]:
    referer = "https://www.bse.cn/nq/listedcompany.html"
    (await client.get(referer)).raise_for_status()

    async def page(number: int):
        await acquire()
        response = await client.post(
            "https://www.bse.cn/nqxxController/nqxxCnzq.do", headers={"Referer": referer},
            data={
                "page": str(number), "typejb": "T", "xxfcbj[]": "2", "xxzqdm": "",
                "sortfield": "xxzqdm", "sorttype": "asc",
            },
        )
        response.raise_for_status()
        raw = response.text.strip().removesuffix(";")
        if raw.startswith("null(") and raw.endswith(")"):
            raw = raw[5:-1]
        part, = json.loads(raw)
        return part["number"], part["totalPages"], part["totalElements"], part["content"]

    rows = await report_pages(page, 0)
    result = []
    for row in rows:
        if row["xxfcbj"] != "2":
            raise ValueError("北交所名单类型异常")
        if item := _listing("BJ", row["xxzqdm"], row["xxzqjc"], row["xxhyzl"], row["fxssrq"]):
            result.append(item)
    return result
