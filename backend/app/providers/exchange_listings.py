"""沪深交易所上市/终止名录。目录彼此独立，只合并肯定记录，不按缺席推断退市。"""

from __future__ import annotations

import asyncio
import re
from datetime import date
from typing import Any

import httpx

from app.core.calendar import trading_calendar
from app.core.http import create_direct_async_client
from app.providers.base import SecurityInfo
from app.providers.builtin.exchange_reports import xlsx_table
from app.storage.listings import ListingFact

_FIELDS = {
    "szse_ended": ("证券代码", "上市日期", "终止上市日期"),
    "szse_listed": ("A股代码", "A股上市日期", None),
    "sse_ended": ("COMPANY_CODE", "LIST_DATE", "DELIST_DATE"),
    "sse_listed": ("A_STOCK_CODE", "LIST_DATE", None),
}


_ACTIVE_REPORTS = {"SH": "sse_listed", "SZ": "szse_listed", "BJ": "bse_listed"}


def catalog_periods(items: list[SecurityInfo], day: date):
    """复用完整在市目录内的上市日。补充字典只提供名称，不作为上市区间证据。"""
    facts: list[ListingFact] = []
    reports = {}
    missing = []
    for market, source in _ACTIVE_REPORTS.items():
        rows = [item for item in items if item.exchange == market]
        verified = [
            ListingFact(row.symbol, row.listed_on, None, day, source)
            for row in rows
            if row.listing_source and row.listed_on and row.listed_on <= day
        ]
        if rows and len(verified) < len(rows) and source in _FIELDS:
            missing.append(source)
        facts.extend(verified)
        status = "received" if len(verified) == len(rows) else "partial"
        reports[source] = {
            "status": status if verified else "unavailable",
            "accepted": len(verified),
        }
    return facts, reports, missing


def _read_szse(content: bytes) -> list[dict[str, Any]]:
    rows = iter(xlsx_table(content))
    header = next(rows, ())
    return [dict(zip(header, row, strict=False)) for row in rows]


def _parse(rows: list[dict[str, Any]], source: str, day: date) -> tuple[list[ListingFact], int]:
    code_key, start_key, end_key = _FIELDS[source]
    sh = source.startswith("sse")
    facts: dict[tuple[str, date], ListingFact] = {}
    conflicted: set[tuple[str, date]] = set()
    rejected = 0
    for row in rows:
        try:
            code = str(row[code_key]).strip()
            if not re.fullmatch(r"[0-9]{6}", code):
                raise ValueError("invalid code")
            if not code.startswith(("6",) if sh else ("0", "3")):
                continue  # B 股等不在本策略集合
            start = date.fromisoformat(str(row[start_key]).split(" ")[0])
            end = date.fromisoformat(str(row[end_key]).split(" ")[0]) if end_key else None
            if start > day or (end is not None and end <= start):
                raise ValueError("invalid interval")
        except (KeyError, ValueError, TypeError):
            rejected += 1
            continue
        key = code, start
        fact = ListingFact(f"{code}.{'SH' if sh else 'SZ'}", start, end, day, source)
        if key in conflicted:
            rejected += 1
        elif key in facts and facts[key] != fact:
            del facts[key]
            conflicted.add(key)
            rejected += 2
        else:
            facts[key] = fact
    return list(facts.values()), rejected


async def _fetch(client: httpx.AsyncClient, source: str) -> list[dict[str, Any]]:
    ended = source.endswith("_ended")
    if source.startswith("szse"):
        resp = await client.get(
            "https://www.szse.cn/api/report/ShowReport",
            params={
                "SHOWTYPE": "xlsx",
                "CATALOGID": "1793_ssgs" if ended else "1110",
                "TABKEY": "tab2" if ended else "tab1",
            },
            headers={"Referer": "https://www.szse.cn/"},
        )
        resp.raise_for_status()
        return await asyncio.to_thread(_read_szse, resp.content)

    path = "commonQuery.do" if ended else "sseQuery/commonQuery.do"
    resp = await client.get(
        f"https://query.sse.com.cn/{path}",
        headers={"Referer": "https://www.sse.com.cn/"},
        params={
            "sqlId": "COMMON_SSE_CP_GPJCTPZ_GPLB_GP_L",
            "type": "inParams",
            "isPagination": "true",
            "STOCK_TYPE": "1,8",
            "COMPANY_STATUS": "3" if ended else "2,4,5,7,8",
            "pageHelp.pageSize": "10000",
            "pageHelp.pageNo": "1",
            "pageHelp.cacheSize": "1",
            "pageHelp.endPage": "1",
            "pageHelp.beginPage": "1",
        },
    )
    resp.raise_for_status()
    payload = resp.json()
    rows = payload["result"]
    if not isinstance(rows, list):
        raise ValueError("invalid SSE result")
    total = (payload.get("pageHelp") or {}).get("total")
    if total is not None and int(total) > len(rows):
        raise ValueError("truncated SSE report")
    return rows


async def fetch_exchange_listings(
    sources: tuple[str, ...] = ("sse_ended", "szse_ended"),
) -> tuple[list[ListingFact], dict[str, dict[str, Any]]]:
    day = trading_calendar.today_cn()
    async with create_direct_async_client(timeout_sec=6, connect_timeout_sec=2) as client:

        async def collect(source: str):
            try:
                rows = await asyncio.wait_for(_fetch(client, source), timeout=8)
                facts, skipped = _parse(rows, source, day)
                status = ("partial" if skipped else "received") if facts else "unavailable"
                return facts, {"status": status, "accepted": len(facts), "rejected": skipped}
            except Exception as exc:
                # 上游不可用时不得撤销已核验的历史记录。
                return [], {"status": "unavailable", "accepted": 0, "reason": type(exc).__name__}

        results = await asyncio.gather(*(collect(source) for source in sources))
    return (
        [f for facts, _ in results for f in facts],
        {source: report for source, (_, report) in zip(sources, results, strict=True)},
    )
