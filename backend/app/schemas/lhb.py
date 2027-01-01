"""龙虎榜席位、关系与跟踪记录的共享响应契约。"""

from app.schemas.response import CategoryKey, ResponsePayload


class SeatRelationship(ResponsePayload):
    branch_a: str | None = None
    branch_b: str | None = None
    partner_branch: str | None = None
    co_buy_count: int
    pmi_score: float
    same_exit_ratio: float
    co_t1_open_avg: float | None = None
    co_t1_close_avg: float | None = None
    synergy_alpha_pct: float | None = None
    relation_tag: str


class DynamicSeatProfile(ResponsePayload):
    branch_name: str | None = None
    as_of: str
    regime_scope: str
    effective_samples: float
    observed_samples: float
    confidence: float
    avg_buy_wan: float
    pref_20cm_ratio: float
    pref_cap_mv_yi: float
    action_probs: dict[CategoryKey, float]
    dominant_action: str | None = None
    dominant_label: str | None = None
    exp_t1_open_pct: float | None = None
    exp_t1_high_pct: float | None = None
    exp_t1_fade_pct: float | None = None
    exp_t1_seal_rate: float | None = None
    exp_t3_ret_pct: float | None = None
    drift_js_divergence: float
    drift_alert_flag: bool
    inferred_archetype: str
    suggested_category: str | None = None
    suggested_label: str | None = None


class SeatTrajectory(ResponsePayload):
    entry_date: str
    symbol: str
    entry_buy_wan: float
    entry_net_wan: float
    board_type: str
    regime: str
    t1_listed: bool
    t1_buy_wan: float
    t1_sell_wan: float
    t1_open_ret_pct: float | None = None
    t1_high_ret_pct: float | None = None
    t1_close_ret_pct: float | None = None
    t1_intraday_fade: float | None = None
    t3_close_ret_pct: float | None = None
    observed_action: str


class SeatAmounts(ResponsePayload):
    branch_name: str
    buy_wan: float
    sell_wan: float
    net_wan: float


class ListedSeat(SeatAmounts):
    rank: int
    seat_category: str
    seat_label: str
    classify_source: str
    month_buy_count: int | None = None
    win_rate_3d: float | None = None


class SeatBreakdown(SeatAmounts):
    confidence: float
    archetype: str
    drift_alert: bool
    dominant_action: str
    dominant_label: str
    action_probs: dict[CategoryKey, float]


class SeatForecast(ResponsePayload):
    symbol: str | None = None
    trade_date: str | None = None
    regime: str | None = None
    has_lhb_data: bool | None = None
    action_probs: dict[CategoryKey, float] | None = None
    sell_pressure_prob: float | None = None
    hold_support_prob: float | None = None
    dominant_action: str | None = None
    dominant_label: str | None = None
    risk_level: str | None = None
    dynamics_score_adj: float | None = None
    expected_t1_open_pct: float | None = None
    expected_t1_high_pct: float | None = None
    expected_t1_fade_pct: float | None = None
    alliances: list[SeatRelationship] | None = None
    toxic_pairs: list[SeatRelationship] | None = None
    golden_pairs: list[SeatRelationship] | None = None
    drift_warnings: list[str] | None = None
    seat_breakdowns: list[SeatBreakdown] | None = None
    tactical_counterplay: str | None = None


class StockSeatProfile(ResponsePayload):
    symbol: str
    name: str
    trade_date: str
    source: str
    source_name: str
    is_3day_list: bool
    reason: str | None = None
    profile_tag: str
    profile_level: str
    score_adj: float
    inst_net_yi: float
    hot_money_net_yi: float
    quant_net_yi: float
    northbound_net_yi: float
    quant_buy_ratio_pct: float
    lhasa_buy_ratio_pct: float
    lhasa_seat_count: int
    highlight_seats: list[str]
    risk_flags: list[str]
    buy_seats: list[ListedSeat]
    sell_seats: list[ListedSeat]
    next_day_forecast: SeatForecast | None = None
