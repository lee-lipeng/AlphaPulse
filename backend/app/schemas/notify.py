"""notify 业务域响应契约。"""

from typing import Any

from app.schemas.common import PageMeta
from app.schemas.response import ResponsePayload


class ListChannelTypesResponse(ResponsePayload):
    items: list[dict[str, Any]]


class ListChannelsResponse(ResponsePayload):
    items: list[dict[str, Any]]


class CreateChannelResponse(ResponsePayload):
    id: int | float | None = None


class UpdateChannelResponse(ResponsePayload):
    updated: bool | None = None
    id: int | float | None = None


class DeleteChannelResponse(ResponsePayload):
    deleted: bool | None = None


class TestChannelResponse(ResponsePayload):
    status: str | None = None
    error: str | None = None


class ListNotifyLogsResponse(ResponsePayload):
    items: list[dict[str, Any]]
    pagination: PageMeta


class GetAutomationStatusResponse(ResponsePayload):
    config: dict[str, Any] | None = None
    is_trading_day: bool | None = None
    is_market_live: bool | None = None
    last_runs: dict[str, Any] | None = None
    active_price_alerts: list[dict[str, Any]] | None = None
    structural_alert_rules: None | list[dict[str, Any]] = None


class UpdateAutomationConfigResponse(ResponsePayload):
    saved: bool | None = None
    config: dict[str, Any] | None = None


class ListAlertRulesResponse(ResponsePayload):
    items: list[dict[str, Any]]
    count: int | float


class UpsertAlertRuleResponse(ResponsePayload):
    saved: bool | None = None
    rule: dict[str, Any] | None = None


class DeleteAlertRuleResponse(ResponsePayload):
    deleted: bool | None = None
    id: int | float | None = None


class PreviewPersonalBriefResponse(ResponsePayload):
    job: str | None = None
    as_of: str | None = None
    market_tone: dict[str, Any] | None = None
    holdings_brief: list[dict[str, Any]] | None = None
    watchlist_brief: list[dict[str, Any]] | None = None
    risk_warnings: list[str] | None = None
    markdown_body: str | None = None
    pushed: bool | None = None


class TriggerAutomationJobResponse(ResponsePayload):
    job: str | None = None
    skipped: bool | None = None
    reason: str | None = None
