"""system 业务域响应契约。"""

from typing import Any

from app.schemas.market import TriggerEodLakeSyncResponse
from app.schemas.response import ResponsePayload


class SystemDiagnosticsResponse(ResponsePayload):
    status: str | None = None
    version: str | None = None
    session: str | None = None
    today_cn: str | None = None
    is_trading_day: bool | None = None
    cache: dict[str, Any] | None = None
    websocket_hub: dict[str, Any] | None = None
    llm_usage: dict[str, Any] | None = None
    lake_stats: dict[str, Any] | None = None
    scheduler_running: bool | None = None
    scheduler_jobs: list[dict[str, Any]] | None = None
    plugin_load_errors: list[dict[str, Any]] | None = None


class PrepareGracefulShutdownResponse(ResponsePayload):
    ready: bool | None = None
    duckdb_checkpoint: bool | None = None


class ListProvidersResponse(ResponsePayload):
    items: list[dict[str, Any]]


class UpdateProviderConfigResponse(ResponsePayload):
    saved: bool | None = None
    providers: list[dict[str, Any]] | None = None


class ResetProviderBreakerResponse(ResponsePayload):
    reset: bool | None = None


class ListPluginsResponse(ResponsePayload):
    plugins_dir: str | None = None
    items: list[dict[str, Any]]
    load_errors: None | list[dict[str, Any]] = None


class ReloadPluginsResponse(ResponsePayload):
    reloaded: bool | None = None
    loaded: int | float | None = None
    removed: int | float | None = None
    total: int | float | None = None
    plugins_dir: str | None = None
    items: list[dict[str, Any]]
    load_errors: None | list[dict[str, Any]] = None


class TogglePluginResponse(ResponsePayload):
    updated: bool | None = None


class TriggerSecuritySyncResponse(ResponsePayload):
    listing_sources: dict[str, dict[str, Any]] | None = None
    synced: int | float | None = None
    source: str | None = None


class LakeTableHealth(ResponsePayload):
    table: str
    label: str
    row_count: int
    entity_count: int | None = None
    earliest_date: str | None = None
    latest_date: str | None = None
    status: str


class GetDataLakeHealthResponse(ResponsePayload):
    table_count: int | None = None
    db_path: str | None = None
    total_symbols: int | float | None = None
    mature_symbols_120d: int | float | None = None
    mature_ratio_pct: int | float | None = None
    tables: list[LakeTableHealth] | None = None
    gaps: list[str] | None = None


class TriggerLakeHydrateResponse(ResponsePayload):
    ok: bool | None = None
    result: dict[str, Any] | None = None
    health: GetDataLakeHealthResponse | None = None


class TriggerLakeSyncEodResponse(ResponsePayload):
    ok: bool
    result: TriggerEodLakeSyncResponse
    health: GetDataLakeHealthResponse | None = None


class ExportLocalEncryptedBackupResponse(ResponsePayload):
    filename: str | None = None
    counts: dict[str, Any] | None = None
    content: str | None = None


class RestoreLocalEncryptedBackupResponse(ResponsePayload):
    restored: bool | None = None
    mode: str | None = None
    counts: dict[str, Any] | None = None
    total_records_added: int | float | None = None
