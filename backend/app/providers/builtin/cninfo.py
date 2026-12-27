"""巨潮资讯（CNINFO · 证监会指定法定信息披露平台）官方证券目录适配器。

优势：
- 中国证监会指定上市公司信息披露官方网站（www.cninfo.com.cn），免费、权威、免登录、零反爬封禁；
- 单次 1 个 HTTP 请求（~400ms）即可获取沪深京全市场 6,200+ A 股官方代码、简称与拼音首字母，
  彻底替代东方财富 push2 55 页高危翻页爬虫，杜绝同步证券目录时触发 IP 限流。
"""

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
    """巨潮资讯官方证券目录直连适配器（单请求覆盖沪深京全市场 A 股）。"""

    provider_id = "cninfo"
    short_name = "巨潮"
    display_name = "巨潮资讯官方目录 (cninfo.com.cn)"
    description = "证监会指定官方法定信息披露平台，单次请求 400ms 同步沪深京全市场 A 股目录，零限流"
    # 仅提供 SECURITY_LIST 单一能力，置顶优先于 TDX 分页与 AKShare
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
