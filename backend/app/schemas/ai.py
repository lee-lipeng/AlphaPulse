"""ai 业务域响应契约。"""

from typing import Any

from app.schemas.response import ResponsePayload


class GetLlmConfigResponse(ResponsePayload):
    config: dict[str, Any] | None = None
    presets: list[dict[str, Any]] | None = None


class UpdateLlmConfigResponse(ResponsePayload):
    saved: bool | None = None
    config: dict[str, Any] | None = None


class ProbeMagpieGatewayResponse(ResponsePayload):
    online: bool | None = None
    gateway_url: str | None = None
    v1_url: str | None = None
    models: list[str] | None = None
    message: str | None = None
    activated: None | bool = None
    config: None | dict[str, Any] = None


class TestLlmConnectionResponse(ResponsePayload):
    ok: bool | None = None
    model: str | None = None
    gateway_mode: str | None = None
    content: str | None = None
