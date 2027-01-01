"""策略字段消费声明。新增参数时需同时接入对应业务模块，并由测试核对引用。"""

from pydantic import BaseModel

from .policy_models import POLICY_SCHEMAS


def typed_policy[T: BaseModel](value: object, model: type[T]) -> T:
    """运行时直接使用注册表模型；独立调用使用同一模型的默认值。"""
    if isinstance(value, model):
        return value
    if value is None:
        return model()
    return model.model_validate(value, from_attributes=True)


CONSUMERS = {
    "derivatives.signal_thresholds": (
        ("cross_market_fusion_resonance",),
        frozenset("pcr_high pcr_low gex_scale".split()),
    ),
    "news.catalyst_scoring": (("news_catalyst",), frozenset("positive_min negative_min".split())),
    "automation.alert_thresholds": (("automation_micro",), frozenset("min_turnover_yuan".split())),
    "market.cycle_regime": (
        ("evolution/regime_detector",),
        frozenset(
            "bull_index_score_min bear_index_score_max hot_sentiment_min hot_broken_rate_max fan_volume_ratio_max "
            "bear_breadth_ma20_max trend_breadth_ma60_min regime_position_multiplier preferred_style preferred_strategies "
            "hysteresis_points bear_sentiment_max bear_broken_rate_min hot_index_score_min hot_min_boards hot_volume_ratio_min".split()
        ),
    ),
    "intraday.regime_gate": (
        ("intraday_strategy_common",),
        frozenset(
            "w_sentiment w_broken w_breadth w_basis w_volume offensive_score_min offensive_broken_max defensive_score_max defensive_broken_min defensive_limit_down_min offensive_position_cap_pct divergence_position_cap_pct defensive_position_cap_pct".split()
        ),
    ),
    "intraday.strategy_matrix": (
        ("intraday_strategy_overview",),
        frozenset(
            "multipliers cooled_strategies cooled_confidence_cap max_dist_vwap_pct tail_min_above_vwap_ratio tail_max_ret_5m w2s_min_open_pct w2s_max_open_pct w2s_min_auction_ratio_pct vwap_min_above_ratio seal_decay_alert_pct t0_min_net_spread_pct lhb_dump_penalty_weight lhb_lock_boost_weight min_emit_confidence".split()
        ),
    ),
    "lhb.seat_dynamics": (
        (
            "lhb_dynamics",
            "lhb_dynamics_forecast",
            "lhb_dynamics_profiles",
            "sentiment_replay_watch",
        ),
        frozenset(
            "decay_half_life_days bayes_prior_strength drift_js_threshold alliance_pmi_min alliance_same_exit_min toxic_synergy_alpha_max score_w_lock_hold score_w_add_position score_w_sell_strength score_w_intraday_t0 score_w_dump_open w_echelon w_capital w_lhb w_popularity w_sector w_catalyst".split()
        ),
    ),
    "fusion.cross_market": (
        ("cross_market_fusion_resonance",),
        frozenset(
            "w_global_cross_border w_national_etf w_derivatives_inst w_domestic_cycle w_sector_rrg w_short_term_sentiment vix_warn_level vix_high_level macro_cap_penalty_scale".split()
        ),
    ),
    "trend.left_right": (
        ("trend_sides_analysis", "trade_advisor"),
        frozenset(
            "w_left_drawdown w_left_oversold w_left_shrink w_left_support w_left_valuation knife_ret_5d_trigger knife_ma20_slope_trigger right_atr_stop_mult".split()
        ),
    ),
    "advisor.trade_plan": (
        ("trade_advisor", "trade_advisor_checklist"),
        frozenset(
            "default_stop_loss_pct trailing_trigger_pct trailing_drawdown_pct lhb_dump_checklist_warn_prob lhb_dump_checklist_block_prob max_single_position_pct checklist_min_readiness".split()
        ),
    ),
    "ai.debate_policy": (
        ("../ai/agents", "../ai/copilot"),
        frozenset(
            "w_technical w_capital_lhb w_fundamental w_macro_cycle w_bear_risk_audit regime_playbook_hint evolution_guidelines".split()
        ),
    ),
    "screener.factor_weights": (
        ("evolution/domain_replay", "screener_scoring"),
        frozenset(
            "w_momentum_rps w_capital_flow w_trend_quality w_valuation_quality w_low_volatility".split()
        ),
    ),
}


def missing_consumers() -> dict[str, list[str]]:
    missing = {}
    for domain, schema in POLICY_SCHEMAS.items():
        owners, fields = CONSUMERS.get(domain, ((), frozenset()))
        unbound = set(schema["model"].model_fields).difference(fields if owners else ())
        if unbound:
            missing[domain] = sorted(unbound)
    return missing
