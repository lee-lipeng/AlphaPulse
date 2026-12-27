"""options 业务域响应契约。"""

from typing import Any

from app.schemas.response import ResponsePayload


class GetOptionsOverviewResponse(ResponsePayload):
    as_of: str | None = None
    data_status: str | None = None
    disclosure: str | None = None
    focus_underlying: str | None = None
    focus_cffex_var: str | None = None
    stats_trade_date: None | str = None
    market_summary: dict[str, Any] | None = None
    etf_daily_stats: list[dict[str, Any]] | None = None
    focus_pcr_history: list[dict[str, Any]] | None = None
    focus_qvix_history: list[dict[str, Any]] | None = None
    option_chain: dict[str, Any] | None = None
    cffex_institutions: dict[str, Any] | None = None
    option_lhb: dict[str, Any] | None = None
    catalog: dict[str, Any] | None = None


class GetOptionChainResponse(ResponsePayload):
    as_of: str | None = None
    data_status: str | None = None
    underlying: str | None = None
    name: str | None = None
    exchange: str | None = None
    style: str | None = None
    spot_price: int | float | None = None
    spot_pct_chg: int | float | None = None
    expiry_months: list[str] | None = None
    selected_expiry_month: str | None = None
    expiry_date: str | None = None
    days_left: None | int | float = None
    contract_count: int | float | None = None
    total_call_vol: int | float | None = None
    total_put_vol: int | float | None = None
    total_call_oi: int | float | None = None
    total_put_oi: int | float | None = None
    volume_pcr: int | float | None = None
    oi_pcr: int | float | None = None
    max_pain: dict[str, Any] | None = None
    call_walls: list[dict[str, Any]] | None = None
    put_walls: list[dict[str, Any]] | None = None
    atm_iv_pct: None | int | float = None
    iv_skew_pct: None | int | float = None
    net_gex_yi: int | float | None = None
    gex_regime: str | None = None
    gex_note: str | None = None
    t_chain: list[dict[str, Any]] | None = None
    unusual_contracts: list[dict[str, Any]] | None = None


class GetCffexInstitutionsResponse(ResponsePayload):
    as_of: str | None = None
    data_status: str | None = None
    product: str | None = None
    product_meta: dict[str, Any] | None = None
    trade_date: None | str = None
    summary: dict[str, Any] | None = None
    key_brokers: list[dict[str, Any]] | None = None
    brokers: list[dict[str, Any]] | None = None
    focus_broker: str | None = None
    top20_history: list[dict[str, Any]] | None = None
    focus_broker_history: list[dict[str, Any]] | None = None
    available_products: list[dict[str, Any]] | None = None


class GetStockDerivativesFusionResponse(ResponsePayload):
    as_of: str | None = None
    symbol: str | None = None
    name: str | None = None
    board: str | None = None
    price: int | float | None = None
    pct_chg: int | float | None = None
    circ_mv_yi: None | int | float = None
    disclosure: str | None = None
    mapping: dict[str, Any] | None = None
    beta_linkage: dict[str, Any] | None = None
    fusion: dict[str, Any] | None = None
    capital_profile: None | dict[str, Any] = None
    stock_margin: dict[str, Any] | None = None
    stock_org_lhb: dict[str, Any] | None = None
    anchor_option: dict[str, Any] | None = None
    anchor_cffex_futures: dict[str, Any] | None = None
    anchor_cffex_option: dict[str, Any] | None = None


class SyncDailyOptionsDataResponse(ResponsePayload):
    synced: bool | None = None
    as_of: str | None = None
    backfill_days: int | float | None = None
    option_stats_rows: int | float | None = None
    cffex_position_rows: int | float | None = None
    option_lhb_rows: int | float | None = None
    latest_option_date: None | str = None
    latest_cffex_date: None | str = None
