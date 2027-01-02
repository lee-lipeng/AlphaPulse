"""mcp 业务域响应契约。"""

from typing import Any

from app.schemas.response import ResponsePayload


class GetMcpStatusResponse(ResponsePayload):
    server_name: str | None = None
    protocol_version: str | None = None
    supported_protocol_versions: None | list[str] = None
    rpc_endpoint: str | None = None
    tools_rest_endpoint: None | str = None
    auth_required: None | bool = None
    data_sources_summary: None | dict[str, Any] = None
    tool_runtime: None | dict[str, Any] = None
    fuyao_mcp: None | dict[str, Any] = None
    tools: list[dict[str, Any]] | None = None
    extension_tools: list[dict[str, Any]]
    extension_access: bool
    local_tools: list[dict[str, Any]] | None = None
    resources: None | list[dict[str, Any]] = None
    resource_templates: None | list[dict[str, Any]] = None
    prompts: None | list[dict[str, Any]] = None
    pages: None | list[dict[str, Any]] = None
    client_snippet: dict[str, Any] | None = None
    stdio_snippet: None | dict[str, Any] = None
    rest_examples: None | dict[str, Any] = None


class ProbeFuyaoMcpResponse(ResponsePayload):
    configured: bool | None = None
    online: bool | None = None
    endpoint: str | None = None
    tools: list[dict[str, Any]] | None = None
    domains: None | dict[str, Any] = None
    domain_latencies_ms: None | dict[str, Any] = None
    total_duration_ms: None | int | float = None
    message: str | None = None
