"""按代码拉取沪深北大批量报价，限制并发并保留正常返回的分片。"""

import asyncio
from collections.abc import Awaitable, Callable

import httpx
from loguru import logger

from app.providers.base import QuoteSnapshot

# 市场前缀、代码与分隔符合计 9 字节，为网关和查询参数预留请求行空间。
SCAN_BATCH_SIZE = 750
MAX_IN_FLIGHT = 5
SHORT_BATCH_SIZE = 90


async def scan_batches(
    codes: list[str],
    fetch: Callable[[list[str]], Awaitable[str]],
    parse: Callable[[str], list[QuoteSnapshot]],
) -> list[QuoteSnapshot]:
    slots = asyncio.Semaphore(MAX_IN_FLIGHT)

    async def pull(chunk: list[str]) -> list[QuoteSnapshot]:
        async with slots:
            try:
                body = await fetch(chunk)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 414:
                    raise
                # 仅在网关明确拒绝长请求时退回短批次，不重试限流响应。
                body = "\n".join(
                    [
                        await fetch(chunk[i : i + SHORT_BATCH_SIZE])
                        for i in range(0, len(chunk), SHORT_BATCH_SIZE)
                    ]
                )
            return await asyncio.to_thread(parse, body)

    parts = await asyncio.gather(
        *(pull(codes[i : i + SCAN_BATCH_SIZE]) for i in range(0, len(codes), SCAN_BATCH_SIZE)),
        return_exceptions=True,
    )
    quotes = []
    for part in parts:
        if isinstance(part, BaseException):
            if not isinstance(part, Exception):
                raise part
            logger.debug(f"全市场分片失败，交给路由核对覆盖率: {type(part).__name__}")
        else:
            quotes.extend(part)
    return quotes
