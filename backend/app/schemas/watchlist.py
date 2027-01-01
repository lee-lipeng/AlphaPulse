"""watchlist 业务域响应契约。"""

from typing import Any

from app.providers.base import QuoteSnapshot
from app.schemas.response import ResponsePayload


class WatchlistEntry(ResponsePayload):
    id: int
    symbol: str
    name: str
    group_name: str
    alert_above: float | None = None
    alert_below: float | None = None
    quote: QuoteSnapshot | None = None


class ListWatchlistResponse(ResponsePayload):
    quote_source: str | None = None
    items: list[WatchlistEntry]
    groups: list[str] | None = None


class WatchlistGroupsResponse(ResponsePayload):
    default_group: str
    groups: list[str]


class CreateWatchlistGroupResponse(ResponsePayload):
    created: bool
    name: str
    groups: list[str]


class RenameWatchlistGroupResponse(ResponsePayload):
    renamed: bool
    old_name: str
    new_name: str
    groups: list[str]


class DeleteWatchlistGroupResponse(ResponsePayload):
    deleted: bool
    group_name: str
    moved_count: int
    deleted_items_count: int
    groups: list[str]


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


class DynamicGroup(ResponsePayload):
    group_id: str
    name: str
    is_dynamic: bool
    strategy_id: str
    strategy_name: str
    strategy_source: str
    library_type: str
    origin: str | None = None
    origin_label: str | None = None
    strategy_exists: bool
    universe_scope: str
    universe_scope_label: str
    exclude_st: bool
    exclude_bse: bool
    max_items: int
    refresh_interval_sec: int
    last_matched_count: int
    last_scanned_count: int
    last_refreshed_at: str
    created_at: str | None = None
    updated_at: str | None = None


class DynamicEntry(ResponsePayload):
    id: int
    symbol: str
    name: str
    group_name: str
    is_dynamic: bool
    in_static_watchlist: bool
    theme: str
    score: float | None = None
    reasons: list[str]
    ret_5d: float | None = None
    ret_20d: float | None = None
    rps20: float | None = None
    volume_ratio: float | None = None
    rsi14: float | None = None
    bias20: float | None = None
    # 缓存选股结果可能没有昨收，不得强行补成完整的实时报价。
    quote: dict[str, Any]


class DynamicWatchlistGroupListResponse(ResponsePayload):
    items: list[DynamicGroup]
    count: int


class DynamicWatchlistGroupDetailResponse(ResponsePayload):
    pending_job: dict[str, Any] | None = None
    group: DynamicGroup
    quote_source: str | None = None
    refreshed: bool | None = None
    strategy_exists: bool | None = None
    items: list[DynamicEntry]


class DeleteDynamicWatchlistGroupResponse(ResponsePayload):
    deleted: bool | None = None
    group_id: str | None = None
