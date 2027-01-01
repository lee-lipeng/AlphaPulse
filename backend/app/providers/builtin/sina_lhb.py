"""新浪公开龙虎榜。列表为日期与榜别的依据，明细只作为同日独立备源。"""

from __future__ import annotations

import html
import json
import math
import re
import unicodedata
from collections import Counter
from datetime import date
from typing import Any

from app.core.http import create_direct_async_client
from app.core.symbol import normalize_symbol
from app.providers.base import BaseDataProvider, DataCapability
from app.providers.circuit_breaker import AsyncTokenBucket
from app.providers.lhb import seat_period
from app.storage.cache import MemoryTTLCache

_DETAIL = re.compile(r"showDetail\('(\d+)','(\d{6})','(\d{4}-\d{2}-\d{2})',this\)")
_BASE = "https://vip.stock.finance.sina.com.cn/q"


def parse_listing(page: str, td: str) -> dict[str, dict[str, Any]]:
    """只认带精确日期的明细链接。多次上榜时优先单日，避免混用三日榜。"""
    rows = re.split(r"<tr\b", page, flags=re.I)
    result: dict[str, dict[str, Any]] = {}
    for i, row in enumerate(rows[:-1]):
        entry = _DETAIL.search(row)
        if not entry or entry[3] != td:
            continue
        cells = [
            html.unescape(re.sub(r"<[^>]+>", "", cell)).strip()
            for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", row, flags=re.I | re.S)
        ]
        detail = rows[i + 1]
        if f'id="stock{entry[1]}_{entry[2]}"' not in detail:
            continue
        reason = re.search(r"上榜原因[：:]\s*([^<&\r\n]*)", detail)
        if len(cells) != 8 or cells[1] != entry[2] or not cells[2] or not reason:
            continue
        try:
            sym = normalize_symbol(cells[1]).standard
            amount = float(cells[6]) * 10_000
        except ValueError:
            continue
        if not math.isfinite(amount) or amount <= 0:
            continue
        description = reason[1].strip()
        # 部分科创板、创业板、北交所榜单只有榜别编号，未提供原因原文时留空。
        period = seat_period(description)
        if period is not None and entry[1] in {"38", "39", "43"}:
            period = 3
        if sym in result and (result[sym]["seat_period"] or 99) <= (period or 99):
            continue
        result[sym] = {
            "symbol": sym, "name": cells[2], "trade_date": td, "reason": description,
            "is_3day_list": period == 3, "seat_period": period, "total_amount": round(amount, 2), "list_type": entry[1],
        }
    return result


def parse_seats(body: str, item: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """页面两个数组的顺序并非榜内名次，按各自成交金额重排并核对原始记录重数。"""
    if seat_period(item["reason"]) is None:
        raise ValueError("单侧或分类汇总不属于可配对的买卖席位")
    match = re.search(r"var\s+details\s*=\s*\((\{.*\})\)\s*;?\s*$", body, re.S)
    if not match:
        raise ValueError("新浪席位响应格式错误")
    payload = json.loads(match[1])
    entries = []
    for side in ("buy", "sell"):
        rows = payload.get(side) or []
        if len(rows) != 5:
            raise ValueError("新浪席位披露不足五名")
        for row in rows:
            if row.get("SYMBOL") != item["symbol"][:6] or row.get("type") != item["list_type"]:
                raise ValueError("新浪席位标的或榜别不符")
            name = unicodedata.normalize("NFKC", str(row.get("comName") or "")).strip()
            buy, sell = (round(float(row[key]) * 10_000, 2) for key in ("buyAmount", "sellAmount"))
            if not name or not all(math.isfinite(v) and v >= 0 for v in (buy, sell)):
                raise ValueError("新浪席位名称或金额无效")
            entries.append((name, buy, sell))
    ranks = {}
    for i, side in enumerate(("buy", "sell"), start=1):
        ranks[side] = sorted(dict.fromkeys(entries), key=lambda e: -e[i])[:5]
    if Counter(ranks["buy"] + ranks["sell"]) != Counter(entries):
        raise ValueError("新浪买卖榜记录无法核对")
    return {
        side: [
            {
                "rank": rank, "branch_name": name, "buy_amount": buy, "sell_amount": sell,
                "net_amount": round(buy - sell, 2), "is_3day_list": item["is_3day_list"],
                "explanation": item["reason"],
            }
            for rank, (name, buy, sell) in enumerate(records, start=1)
        ]
        for side, records in ranks.items()
    }


class SinaLhbProvider(BaseDataProvider):
    """按交易日缓存名单，同日并发请求共享一次网页读取。"""

    provider_id = "sina_lhb"
    short_name = "新浪龙虎榜"
    display_name = "新浪财经龙虎榜"
    description = "指定交易日上榜名单及买卖前五席位，按公开万元数据换算"
    priority = 85
    capabilities = {DataCapability.DRAGON_TIGER}

    def __init__(self) -> None:
        self._bucket = AsyncTokenBucket(rate_per_sec=3, capacity=3, jitter_sec=0.02)
        self._client = create_direct_async_client(
            timeout_sec=4, connect_timeout_sec=2, max_connections=3, max_keepalive_connections=3,
        )
        self._cache = MemoryTTLCache(max_items=100)

    async def _listing(self, td: str) -> dict[str, dict[str, Any]]:
        td = date.fromisoformat(td).isoformat()

        async def load():
            await self._bucket.acquire()
            resp = await self._client.get(
                f"{_BASE}/go.php/vInvestConsult/kind/lhb/index.phtml", params={"tradedate": td}
            )
            resp.raise_for_status()
            return parse_listing(resp.content.decode("gb18030"), td)

        return await self._cache.get_or_swr(td, load, ttl_seconds=300, validator=bool)

    async def fetch_lhb_list_by_date_fast(self, trade_date_str: str, limit: int | None = None) -> list[dict]:
        items = (await self._listing(trade_date_str)).values()
        # 该源名单仅披露成交额，不臆算龙虎榜净买额。
        return sorted(items, key=lambda r: -r["total_amount"])[:limit]

    async def fetch_lhb_seat_details_fast(self, symbol: str, trade_date_str: str) -> dict[str, list]:
        item = (await self._listing(trade_date_str)).get(symbol)
        if not item or item["seat_period"] is None:
            return {"buy": [], "sell": []}
        await self._bucket.acquire()
        resp = await self._client.get(
            f"{_BASE}/api/jsonp.php/var%20details=/InvestConsultService.getLHBComBSData",
            params={"symbol": symbol[:6], "tradedate": item["trade_date"], "type": item["list_type"]},
        )
        resp.raise_for_status()
        return parse_seats(resp.content.decode("gb18030"), item)

    async def close(self) -> None:
        await self._cache.clear()
        await self._client.aclose()
