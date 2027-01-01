"""agents 业务域响应契约。"""

from typing import Any

from app.schemas.response import ResponsePayload


class ListArchivedReportsResponse(ResponsePayload):
    items: list[dict[str, Any]]
    calibration: None | dict[str, Any] = None


class TriggerReportsBackfillResponse(ResponsePayload):
    ok: bool | None = None
    checked: int | float | None = None
    updated: int | float | None = None
    calibration: None | dict[str, Any] = None


class ScreenCondition(ResponsePayload):
    field: str
    op: str
    value: int | float | str | list[int | float | str] | None = None


class ScreenExpression(ResponsePayload):
    logic: str | None = None
    rules: list[ScreenCondition] | None = None


class ParseNlScreenResponse(ResponsePayload):
    name: str | None = None
    explanation: str | None = None
    dsl: ScreenExpression | None = None
    parser_mode: str | None = None


class CopilotSteerResponse(ResponsePayload):
    accepted: bool
    run_id: str
    queued_count: int = 0


class CopilotStopResponse(ResponsePayload):
    stopped: bool
    run_id: str
