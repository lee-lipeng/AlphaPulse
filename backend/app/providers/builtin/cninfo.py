"""巨潮证券字典含历史代码，不能单独用来判断在市资格。"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.core.http import create_direct_async_client
from app.core.symbol import normalize_symbol
from app.providers.base import BaseDataProvider, DataCapability, SecurityInfo

_CNINFO_ASHARE_URL = "https://www.cninfo.com.cn/new/data/szse_stock.json"
_CNINFO_BJ_URL = "https://www.cninfo.com.cn/new/data/bj_stock.json"


class CninfoOfficialProvider(BaseDataProvider):
    """巨潮资讯沪深北证券名称与代码字典。"""

    provider_id = "cninfo"
    short_name = "巨潮"
    display_name = "巨潮资讯官方目录 (cninfo.com.cn)"
    description = "证券代码与历史简称字典，包含已退市和变更前代码，不作为当前在市名单"
    includes_inactive_securities = True
    priority = 12
    requires_api_key = False
    capabilities = {
        DataCapability.SECURITY_LIST,
    }

    def __init__(self) -> None:
        self._client = create_direct_async_client(
            timeout_sec=8.0,
            connect_timeout_sec=3.0,
            max_connections=8,
            max_keepalive_connections=4,
            headers={
                "Referer": "https://www.cninfo.com.cn/",
                "Accept": "application/json, text/plain, */*",
            },
        )

    @staticmethod
    def _parse_stock_list(rows: list[dict[str, Any]], *, seen: set[str]) -> list[SecurityInfo]:
        items: list[SecurityInfo] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            category = str(row.get("category") or "").strip()
            # 过滤 B 股与非 A 股条目（巨潮 bj_stock.json 可能不含 category 字段或为北交所 A 股）
            if category and category not in ("A股", "北交所", "CDR"):
                continue
            code = str(row.get("code") or "").strip().zfill(6)
            name = str(row.get("zwjc") or row.get("name") or "").strip()
            if len(code) != 6 or not code.isdigit() or not name:
                continue
            # 过滤纯 B 股号段（200xxx / 900xxx）
            if code.startswith(("200", "900")):
                continue
            try:
                norm = normalize_symbol(code)
            except ValueError:
                continue
            if norm.standard in seen:
                continue
            seen.add(norm.standard)
            items.append(
                SecurityInfo(
                    symbol=norm.standard,
                    code=norm.code,
                    name=name,
                    exchange=norm.exchange.value,
                    board=norm.board.value,
                    industry="",
                    is_st="ST" in name.upper(),
                    is_index=False,
                )
            )
        return items

    async def fetch_security_list(self) -> list[SecurityInfo]:
        """并发拉取巨潮资讯沪深京官方 A 股代码表。"""

        async def _get_list(url: str) -> list[dict[str, Any]]:
            resp = await self._client.get(url, timeout=httpx.Timeout(8.0, connect=3.0))
            resp.raise_for_status()
            payload = resp.json()
            rows = payload.get("stockList") if isinstance(payload, dict) else None
            return rows if isinstance(rows, list) else []

        main_res, bj_res = await asyncio.gather(
            _get_list(_CNINFO_ASHARE_URL),
            _get_list(_CNINFO_BJ_URL),
            return_exceptions=True,
        )
        seen: set[str] = set()
        items: list[SecurityInfo] = []
        if isinstance(main_res, list):
            items.extend(self._parse_stock_list(main_res, seen=seen))
        if isinstance(bj_res, list):
            items.extend(self._parse_stock_list(bj_res, seen=seen))
        if not items and isinstance(main_res, Exception):
            raise main_res
        return items

    async def close(self) -> None:
        await self._client.aclose()
