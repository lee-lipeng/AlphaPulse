"""global_macro 业务域响应契约。"""

from typing import Any

from pydantic import Field

from app.schemas.response import ResponsePayload


class CalendarEvent(ResponsePayload):
    event_id: str | None = None
    event_time: str | None = None
    country: str | None = None
    event_name: str | None = None
    importance: str | None = None
    previous: float | str | None = None
    consensus: float | str | None = None
    actual: float | str | None = None
    surprise_z: float | None = None
    source: str | None = None


class CotPosition(ResponsePayload):
    report_type: str | None = None
    market_code: str | None = None
    market_name: str | None = None
    report_date: str | None = None
    asset_class: str | None = None
    open_interest: float | None = None
    asset_mgr_net: float | None = None
    lev_funds_net: float | None = None
    managed_money_net: float | None = None
    dealer_net: float | None = None
    primary_net: float | None = None
    net_chg_1w: float | None = None
    cot_pctile_52w: float | None = None
    cot_zscore_156w: float | None = None
    crowding_tag: str | None = None


class GetGlobalMacroOverviewResponse(ResponsePayload):
    as_of: str | None = None
    data_mode: str | None = Field(None, json_schema_extra={"local_only": True})
    data_mode_label: str | None = Field(None, json_schema_extra={"local_only": True})
    sync_in_progress: bool | None = Field(None, json_schema_extra={"local_only": True})
    last_sync_at: str | None = Field(None, json_schema_extra={"local_only": True})
    lake_stats: dict[str, Any] | None = Field(None, json_schema_extra={"local_only": True})
    network: dict[str, Any] | None = Field(None, json_schema_extra={"private": True})
    banner: dict[str, Any] | None = None
    liquidity: dict[str, Any] | None = None
    rates: dict[str, Any] | None = None
    cycle_risk: dict[str, Any] | None = None
    flows_positioning: None | dict[str, Any] = None
    cross_asset_anchors: list[dict[str, Any]] | None = None
    playbook: dict[str, Any] | None = None
    calendar: list[CalendarEvent] | None = None
    black_swan_alerts: list[dict[str, Any]] | None = None


class ListGlobalMacroCatalogResponse(ResponsePayload):
    count: int
    items: list[dict[str, Any]]


class GetGlobalMacroSeriesResponse(ResponsePayload):
    series_id: str | None = None
    name: str | None = None
    region: str | None = None
    category: str | None = None
    frequency: str | None = None
    unit: str | None = None
    description: str | None = None
    points: list[dict[str, Any]] | None = None


class GetGlobalMacroCalendarResponse(ResponsePayload):
    count: int
    items: list[CalendarEvent]


class GetGlobalMacroCotResponse(ResponsePayload):
    yen_carry_fragility: dict[str, Any] | None = None
    as_of: str | None = None
    available: bool | None = None
    items: list[CotPosition]


class GetGlobalMacroCotHistoryResponse(ResponsePayload):
    market_code: str | None = None
    market_name: str | None = None
    count: int | float
    history: list[CotPosition] | None = Field(None, json_schema_extra={"chronological": True})


class GetGlobalMacroFedwatchResponse(ResponsePayload):
    as_of: str | None = None
    fedwatch: dict[str, Any] | None = None


class SyncGlobalMacroResponse(ResponsePayload):
    unavailable_sources: list[str] = Field(default_factory=list)
    ok: bool | None = None
    scope: str | None = None
    synced_at: str | None = None
    written_series_rows: int | float | None = None
    written_calendar_events: int | float | None = None
    written_cot_rows: None | int | float = None
    written_rate_path_rows: None | int | float = None
    lake_stats: dict[str, Any] | None = None
    source_health: dict[str, Any] | None = None


class GetGlobalMacroNetworkConfigResponse(ResponsePayload):
    direct_first: bool | None = None
    has_proxy: bool | None = None
    proxy_url_masked: str | None = None
    has_fred_api_key: bool | None = None
    fred_api_key_masked: str | None = None
    last_sync_at: str | None = None
    source_health: dict[str, Any] | None = None


class UpdateGlobalMacroNetworkConfigResponse(ResponsePayload):
    direct_first: bool | None = None
    has_proxy: bool | None = None
    proxy_url_masked: str | None = None
    has_fred_api_key: bool | None = None
    fred_api_key_masked: str | None = None
    last_sync_at: str | None = None
    source_health: dict[str, Any] | None = None


class CheckGlobalMacroBlackSwanAlertsResponse(ResponsePayload):
    job: str | None = None
    as_of: None | str = None
    skipped: None | bool = None
    reason: None | str = None
    alert_count: None | int | float = None
    alerts: list[dict[str, Any]] | None = None
    pushed_count: None | int | float = None


class ListGlobalMacroIcReportsResponse(ResponsePayload):
    count: int | float
    items: list[dict[str, Any]]


class GetGlobalMacroIcReportResponse(ResponsePayload):
    report_md: str | None = None
    nodes: list[dict[str, Any]] | None = None
    id: int | float | None = None
    as_of: str | None = None
    focus_question: str | None = None
    verdict: str | None = None
    stance: str | None = None
    confidence: None | int | float = None
    engine_mode: str | None = None
    data_mode: str | None = None
    quadrant_label: str | None = None
    open_rai_score: None | int | float = None
    risk_temperature: None | int | float = None
    created_at: str | None = None


class DeleteGlobalMacroIcReportResponse(ResponsePayload):
    ok: bool | None = None
    deleted_id: int | float | None = None
