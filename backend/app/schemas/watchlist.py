"""watchlist 业务域响应契约。"""

from typing import Any

from app.schemas.response import ResponsePayload


class ListWatchlistResponse(ResponsePayload):
    quote_source: str | None = None
    items: list[dict[str, Any]]


class AddWatchlistItemResponse(ResponsePayload):
    id: int | float | None = None
    symbol: str | None = None
    name: str | None = None


class UpdateWatchlistItemResponse(ResponsePayload):
    updated: bool | None = None
    id: int | float | None = None
    group_name: str | None = None
    note: str | None = None


class UpdateWatchlistAlertsResponse(ResponsePayload):
    updated: bool | None = None
    id: int | float | None = None


class ImportWatchlistBatchResponse(ResponsePayload):
    group_name: str | None = None
    parsed_count: int | float | None = None
    added_count: int | float | None = None
    skipped_count: int | float | None = None
    added: list[dict[str, Any]] | None = None


class RemoveWatchlistItemResponse(ResponsePayload):
    deleted: bool | None = None


class DynamicWatchlistGroupListResponse(ResponsePayload):
    items: list[dict[str, Any]]
    count: int


class DynamicWatchlistGroupDetailResponse(ResponsePayload):
    group: dict[str, Any]
    quote_source: str | None = None
    refreshed: bool | None = None
    strategy_exists: bool | None = None
    items: list[dict[str, Any]]


class DeleteDynamicWatchlistGroupResponse(ResponsePayload):
    deleted: bool | None = None
    group_id: str | None = None
