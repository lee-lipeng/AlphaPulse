"""标准 REST API 响应信封、元信息、错误模型与分页工具。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.calendar import CN_TZ, trading_calendar


class ResponseMeta(BaseModel):
    """统一接口元信息区块，明确回答“何时的数据、来自哪、是否降级”。"""

    request_id: str = ""
    as_of: str = Field(
        default_factory=lambda: datetime.now(CN_TZ).isoformat(timespec="seconds"),
        description="ISO-8601 带时区时间戳 (+08:00)",
    )
    trade_date: str | None = Field(default=None, description="有效交易日 (YYYY-MM-DD)")
    data_mode: Literal["live", "post_market", "replay", "cached", "fallback"] = "live"
    degraded: bool = False
    source: str | None = None
    latency_ms: int = 0


class PageMeta(BaseModel):
    """统一分页元信息。"""

    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1, le=500)
    total: int = Field(default=0, ge=0)
    has_more: bool = False


class PaginationParams(BaseModel):
    """通用分页查询参数模型。"""

    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1, le=500)


class ApiResponse[T](BaseModel):
    """AlphaPulse v2 标准统一响应信封。"""

    ok: bool = True
    code: str = "OK"
    message: str = ""
    data: T
    meta: ResponseMeta = Field(default_factory=ResponseMeta)
    pagination: PageMeta | None = None


class ApiErrorResponse(BaseModel):
    """标准机器可读错误响应模型。"""

    ok: bool = False
    code: str = "INTERNAL_ERROR"
    detail: str
    request_id: str = ""


def make_response_meta(
    *,
    request_id: str = "",
    trade_date: str | None = None,
    source: str | None = None,
    degraded: bool = False,
    latency_ms: int = 0,
    data_mode: Literal["live", "post_market", "replay", "cached", "fallback"] | None = None,
) -> ResponseMeta:
    """按当前交易时段快速构造统一 ResponseMeta。"""
    resolved_mode = data_mode or (
        "fallback"
        if degraded
        else ("live" if trading_calendar.is_market_live() else "post_market")
    )
    return ResponseMeta(
        request_id=request_id,
        as_of=datetime.now(CN_TZ).isoformat(timespec="seconds"),
        trade_date=trade_date or trading_calendar.effective_data_trading_day().isoformat(),
        data_mode=resolved_mode,
        degraded=degraded,
        source=source,
        latency_ms=max(0, int(latency_ms)),
    )


def paginate_sequence(
    items: Sequence[Any],
    *,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[Any], PageMeta]:
    """对任意序列执行安全切片并返回标准 PageMeta。"""
    safe_page = max(1, int(page))
    safe_size = max(1, min(500, int(page_size)))
    total = len(items)
    start = (safe_page - 1) * safe_size
    end = start + safe_size
    sliced = list(items[start:end])
    return sliced, PageMeta(
        page=safe_page,
        page_size=safe_size,
        total=total,
        has_more=end < total,
    )
