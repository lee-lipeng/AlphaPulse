"""tools 业务域响应契约。"""

from typing import Any

from app.schemas.response import ResponsePayload


class ListDataToolsResponse(ResponsePayload):
    count: int | float
    total_registered: int | float | None = None
    categories: dict[str, Any] | None = None
    items: list[dict[str, Any]]


class ExportOpenaiToolsSchemaResponse(ResponsePayload):
    count: int
    invoke_endpoint_template: str | None = None
    batch_endpoint: str | None = None
    tools: list[dict[str, Any]] | None = None


class ListPageToolMappingsResponse(ResponsePayload):
    items: list[dict[str, Any]]


class InvokeToolsBatchResponse(ResponsePayload):
    total: int | float | None = None
    ok_count: int | float | None = None
    failed_count: int | float | None = None
    results: list[dict[str, Any]] | None = None


class InvokeSingleToolResponse(ResponsePayload):
    tool: str | None = None
    label: str | None = None
    ok: bool | None = None
    duration_ms: int | float | None = None
    summary: str | None = None
    data: None | dict[str, Any] = None
    error: None | str = None
