"""options 业务域响应契约。"""

from typing import Any

from pydantic import Field

from app.schemas.response import ResponsePayload


class OptionContract(ResponsePayload):
    code: str
    name: str | None = None
    side: str | None = None
    strike: float | None = None
    is_adjusted: bool | None = None
    price: float | None = None
    bid: float | None = None
    ask: float | None = None
    prev_close: float | None = None
    pct_chg: float | None = None
    volume: float | None = None
    amount: float | None = None
    oi: float | None = None
    delta: float | None = None
    gamma: float | None = None
    theta: float | None = None
    vega: float | None = None
    iv_pct: float | None = None
    expiry_date: str | None = None
    days_left: int | None = None
    vol_oi_ratio: float | None = None
    moneyness_pct: float | None = None
    tag: str | None = None


class OptionStrike(ResponsePayload):
    strike: float
    call: OptionContract | None = None
    put: OptionContract | None = None
    call_oi: float | None = None
    put_oi: float | None = None
    call_vol: float | None = None
    put_vol: float | None = None
    call_iv: float | None = None
    put_iv: float | None = None
    net_gex_wan: float | None = None


class MaxPain(ResponsePayload):
    max_pain_price: float | None = None
    distance_pct: float | None = None
    min_payout_yi: float | None = None
    payout_curve: list[dict[str, Any]] | None = None


class InstitutionPosition(ResponsePayload):
    """中金所按会员或全品种汇总的持仓记录，数量单位为手。"""

    trade_date: str | None = None
    product: str | None = None
    broker: str | None = None
    volume: float | None = None
    volume_chg: float | None = None
    long_oi: float | None = None
    short_oi: float | None = None
    net_oi: float | None = None
    long_chg: float | None = None
    short_chg: float | None = None
    net_chg: float | None = None
    index_close: float | None = None


class InstitutionSummary(ResponsePayload):
    product: str
    broker_count: int
    top20_long_oi: float
    top20_short_oi: float
    top20_net_oi: float
    top20_long_chg: float
    top20_short_chg: float
    top20_net_chg: float
    long_short_ratio: float | None = None
    signal_label: str
    citic_net_oi: float | None = None
    citic_net_chg: float | None = None
    gtja_net_oi: float | None = None
    gtja_net_chg: float | None = None


class GetCffexInstitutionsResponse(ResponsePayload):
    as_of: str | None = None
    data_status: str | None = None
    product: str | None = None
    product_meta: dict[str, Any] | None = None
    trade_date: None | str = None
    summary: InstitutionSummary | None = None
    key_brokers: list[InstitutionPosition] | None = None
    brokers: list[InstitutionPosition] | None = None
    focus_broker: str | None = None
    top20_history: list[InstitutionPosition] | None = Field(None, json_schema_extra={"chronological": True})
    focus_broker_history: list[InstitutionPosition] | None = Field(None, json_schema_extra={"chronological": True})
    available_products: list[dict[str, Any]] | None = None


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
    max_pain: MaxPain | None = None
    call_walls: list[dict[str, Any]] | None = None
    put_walls: list[dict[str, Any]] | None = None
    atm_iv_pct: None | int | float = None
    iv_skew_pct: None | int | float = None
    net_gex_yi: int | float | None = None
    gex_regime: str | None = None
    gex_note: str | None = None
    t_chain: list[OptionStrike] | None = None
    unusual_contracts: list[OptionContract] | None = None


class GetOptionsOverviewResponse(ResponsePayload):
    as_of: str | None = None
    data_status: str | None = None
    disclosure: str | None = None
    focus_underlying: str | None = None
    focus_cffex_var: str | None = None
    stats_trade_date: None | str = None
    market_summary: dict[str, Any] | None = None
    etf_daily_stats: list[dict[str, Any]] | None = None
    focus_pcr_history: list[dict[str, Any]] | None = Field(None, json_schema_extra={"chronological": True})
    focus_qvix_history: list[dict[str, Any]] | None = Field(None, json_schema_extra={"chronological": True})
    option_chain: GetOptionChainResponse | None = None
    cffex_institutions: GetCffexInstitutionsResponse | None = None
    option_lhb: dict[str, Any] | None = None
    catalog: dict[str, Any] | None = None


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
