"""已有宽表的公开列。强类型结果由模型直接声明。"""

# 仅限存量开放字典中已审核的公开行情列。新业务以强类型子模型声明。
QUOTE_COLUMNS = frozenset(
    """
    roe gross_margin net_margin eps pe_mrq pb_mrq ps_ttm pcf_ttm debt_to_asset operating_cf_per_share
    deduct_net_profit_yoy revenue_yoy net_profit_yoy total_mv_yi circ_mv_yi amount_yi
    total_amount ret_3m vol_burst_3m direction pinyin_abbr is_index is_after_hours is_large
    is_super_large is_big buy_amount sell_amount net_amount cum_net_wan side seat_tag
    etf_symbol index_name index_symbol multiplier product kind style national_core weight_pct
    projected_volume projected_amount avg_amount_20d avg_volume_20d volume_delta_20d
    volume_ratio_actual_20d volume_surge_ratio_20d volume_surge_pct_20d volume_baseline_days
    surge_level volume_price_signal amount_ratio_actual_20d amount_surge_ratio_20d
    vol_multiple_20d tail_surge_multiple hidden_noise all_dedup_total is_noise matched
    name symbol code exchange industry board listing_status period date time trade_date datetime timestamp
    is_focus is_limit_up gap_to_leader_pct role tone signal dimension label detail status
    bids asks volume_lots has_orderbook outer_vol inner_vol committee_ratio circ_mv total_mv sparkline
    exchange_timestamp updated_at bid1_price ask1_price up_limit down_limit pe_ttm pb
    close high low open volume amount price last last_price prev_close pct_change change_pct
    pct_chg change turnover_rate turnover volume_ratio market_cap amplitude source value
    rank sector concept count strike strike_price expiry_month call_price put_price
    underlying open_interest broker long short net long_change short_change obs_date
    long_position short_position net_position long_chg short_chg net_chg long_volume short_volume
    total_long total_short net_long top20_long top20_short top20_net long_rank short_rank
    release_date unit series_id market_code category region frequency score ma5 ma10 ma20
    ma30 ma60 ma120 ma250 expma12 expma50 bbi sar supertrend supertrend_dir mavol5 mavol10
    boll_upper boll_mid boll_lower macd_dif macd_dea macd_hist kdj_k kdj_d kdj_j rsi6 rsi12 rsi24
    cci14 obv maobv30 wr10 wr6 dmi_pdi dmi_mdi dmi_adx atr14 bias5 bias20 mfi14 cmf20
    squeeze_on squeeze_mom rs_line rs_ma20
    available fedwatch snapshot_date date_7d date_30d current_rate terminal_rate cum_12m_change_bp
    repricing_7d_bp repricing_30d_bp repricing_label next_meeting meetings meeting_date implied_rate
    implied_7d implied_30d prob_cut_50bp prob_cut_25bp prob_hold prob_hike_25bp cum_change_bp
    nav iopv shares_change_yi shares_change_1d_yi shares_change_5d_yi shares_change_20d_yi
    share_source shares_yi shares_as_of aum_yi net_flow_1d net_flow_5d net_flow_20d net_flow_60d
    net_flow_yi cum_net_flow_yi total_net_flow_5d total_aum_yi available_days latest_date
    main_net_inflow main_net_ratio sector_type avg_pct_chg leader_name leader_pct
    super_large_net large_net mid_net retail_net divergence_tag
    symbols themes live_symbols sentiment_score top_seats
    title sentiment importance published_at event actual previous forecast seq report_period
    robustness total_return_pct max_drawdown_pct win_rate_pct S A B C bullish bearish neutral total theme stage max_continuous_board broken_count board_type
    dev_10d_pct high_pct pullback_pct open_premium_pct current_pct continuous_boards
""".split()
)


WATCHLIST = frozenset("id symbol name group_name alert_above alert_below".split())
STRATEGIES = frozenset(
    """name category strategy_id source library_type origin field label unit group binary key total builtin plugin custom
    dsl logic rules op value mature_count covered_count progress_pct factors weight direction""".split()
)
EXECUTIONS = frozenset(
    "id trade_date symbol name side shares price amount_yuan fee_yuan realized_pnl_yuan realized_pnl_pct".split()
)
PLANS = frozenset(
    "symbol name theme trade_date id role status sort_order live_price live_pct_chg open_pct entry_price stop_loss target_price position_pct".split()
)
REPORTS = frozenset(
    "id as_of created_at confidence risk_temperature quadrant_label stance data_mode".split()
)

# 部分页面复用宽表列集合。外部查询即使读到同一份缓存，也不能选出个人、账户和运维列。
LOCAL_ONLY_COLUMNS = (WATCHLIST | EXECUTIONS | PLANS | REPORTS) - QUOTE_COLUMNS | frozenset(
    """
    account positions holdings portfolio_impact portfolio_feedback holding_risk_announcements
    avg_cost cost_price cash capital total_capital position_count position_value position_weight_pct
    position_ratio_pct total_unrealized_pnl total_unrealized_pnl_pct total_realized_pnl_yuan
    already_held existing_position_count available_shares frozen_shares unrealized_pnl unrealized_pnl_pct
    stop_loss_price stop_mode stop_mode_label suggested_stop_loss total_pnl trade_count execution_count
    signals signal_id strategy_id strategy_name allowed_strategies lock_reason blocked_candidate_count
    rule_type action_type channel_type group_id proposal_id version_id entry_id mistake_tag
    style_inferred seat_label seat_category seat_tag classify_source latest_macro_ic
    backfill_in_progress hydrated_count sync_etf_count last_sync_at last_refreshed_at
    """.split()
)


READ_COLUMNS = (
    QUOTE_COLUMNS
    | WATCHLIST
    | PLANS
    | EXECUTIONS
    | REPORTS
    | frozenset(
        """
    annualized_basis_pct basis_pct basis_points contract futures_price remaining_days settlement_date spot_price spot_symbol
    label headline action risk_level impact_hint hours_away days_remaining country event_id event_name
    bull_layer_count bear_layer_count regime_code model_headline model_position_cap_pct
    im_basis_intraday_shift is_delivery_window composite_score divergence_count yellow_white_diff
    closed_trades execution_count avg_win_pct avg_loss_pct expectancy_pct r_sample_count
    position_count position_ratio_pct total_unrealized_pnl total_unrealized_pnl_pct
    market_price peak_price max_pnl_pct avg_cost stop_loss_price stop_mode stop_mode_label
    suggested_stop_loss total_realized_pnl_yuan table_count entity_count volume_ratio_req
    summary items stats quote positions holdings matches results top sectors candidates
    up_count down_count flat_count up_ratio median_pct median_pct_chg avg_pct broken_rate
    total_amount_yi max_board prev_zt_premium broken_board_rate sentiment_score sentiment_stage
    first_seal_time last_seal_time seal_amount seal_to_amount_pct last_triggered_at
    announcements structural_risks positive_catalysts valuation total_mv_yi publish_date
    upcoming_unlocks pledge_ratio_pct goodwill_ratio_pct next_earnings_date earnings_window_days
    reasons alerts dimension priority detail emotion risk_warning evidences
    gate_score effective_gate_score unadjusted_gate_score index_adjustment index_quote_as_of index_expires_at
    allowed_strategies position_cap_pct window allowed signal_count
    triggered intraday_drawdown_pct consecutive_losses blocked_candidate_count lock_reason
    sentiment_score broken_score breadth_score basis_score volume_score derivatives_adj global_macro_adj
    option_oi_pcr option_net_gex_yi cffex_im_net_chg quadrant open_rai_score real_10y_tips vix yen_carry_score black_swan_count
    event_penalty_pct level_label position_penalty_pct imminent_24h_macro_count upcoming_macro_events
    cffex_settlement holding_risk_announcements session tick_time main_net_yi points avg_pct
    white_line_pct yellow_line_pct scissors_diff structure_label top5_pct_turnover_share crowding_warning
    series_keys cost_range_90 bins_price bins_prob bins_profit contractions
    leaders indicators distribution groups entries details signals stocks profiles trades
    hydrated_count batch_size scanned_count total_count success_count failed_count
    synced_bars synced_valuations synced_count updated_count processed written saved
    accepted passed rejected proposal_id version_id eligible trade_count positions_count
    cagr sharpe sharpe_ratio annual_return_pct avg_return_pct profit_factor backtest
    enabled state status priority topic channel_type rule_type threshold cooldown_minutes action_type
    created_at updated_at captured_at expires_date as_of start_date end_date days group_id max_items
    strategy_id strategy_name matched_count last_matched_count last_refreshed_at universe_scope
    trade_date entry_id direction pnl_pct mistake_tag market_stage entry_pattern exit_price
    risk_level risk_score confidence confidence_score signal_id trade_time triggered_at trigger_price
    trade_count win_rate t1_close_ret_pct t1_high_ret_pct realized_count total_signals
    strategy_count rank_change hot_rank rank_delta net_amount net_buy_yi amount_yi
    temperature_score regime_label high_20d position_advice resonance_alerts hint verdict engine_mode
    return_pct avg_return_pct total_pnl total_value market_value current_price cost_price cost shares
    ratio exposure_pct weight_pct position_pct cash total_capital gate_mode regime domain
    sector_name branch_name seat_label seat_category net_buy_amount buy_amount sell_amount
    level red_count yellow_count green_count risk_temperature last_trade_date last_sync_at
    cn10y_yield_pct us10y_yield_pct cn_us_spread_bp hs300_pe hs300_pe_ttm pe_as_of
    sh_index_pct bond_30y_etf_price bond_30y_etf_pct bond_10y_etf_pct series_count row_count
    calendar_events cot_rows cot_markets cot_latest_date latest_date earliest_date rate_path_latest_date
    liquidity_signal cycle_quadrant cycle_quadrant_label dollar_smile_zone dollar_smile_label
    risk_regime_label available_days current_step target_date latest_closed_day indices_date
    etf_date macro_date options_date daily_bars_target_count daily_bars_full_date sentiment_date
    availability data_status index_code sector_code event_time reason_code verdict_code
    max_drawdown win_rate_pct latest count total_symbols covered_symbols mature_symbols_120d
""".split()
    )
)


OPTION_COLUMNS = READ_COLUMNS | frozenset(
    """
    contract_count contract_unit max_pain qvix_chg qvix_cols qvix_percentile_1y total_amount_wan underlying_name
    payout_yi distance_pct oi volume_pcr oi_pcr total_oi etf_option_count total_volume
    put_volume call_volume put_oi call_oi sentiment_tag rows trade_type qty qty_change net_qty ratio
    etf_options cffex_products key_institutions product broker_count top20_long_oi top20_short_oi
    top20_long_chg top20_short_chg top20_net_oi top20_net_chg long_short_ratio signal_label
    citic_net_oi citic_net_chg gtja_net_oi gtja_net_chg call_walls put_walls net_gex_yi gex_regime
    atm_iv_pct iv_skew_pct qvix spot_price spot_pct_chg selected_expiry_month days_left max_pain_distance_pct
    match_mode match_reason anchor_etf anchor_etf_name anchor_index cffex_futures cffex_option style
    beta_20d corr_20d beta_60d corr_60d sample_days_60d bull_factors bear_factors divergence_alerts
    key_brokers volume_chg long_oi short_oi net_oi appearances total_buy_yi total_sell_yi total_net_buy_yi
    profile_code tone evidences is_margin_eligible history records stock_margin stock_org_lhb
    rz_balance_yi rz_buy_wan rz_repay_wan rz_net_buy_wan rz_net_buy_3d_wan rz_net_buy_5d_wan
    rz_net_buy_10d_wan rz_balance_ratio_pct rq_balance_wan rq_remain_shares rq_sell_shares
    rq_repay_shares rq_net_sell_shares rq_net_sell_5d_shares rz_rq_diff_yi
""".split()
)


MARKET_COLUMNS = READ_COLUMNS | frozenset(
    """
    score_delta_1d score_delta_3d score_delta_5d score_percentile_30d score_streak_days
    limit_down_3d_avg limit_up_3d_avg max_board_5d_peak max_board_latest prev_zt_premium_3d_avg
    ladder_trend_label nuclear_drop_count sky_to_floor_count official_eod stance_label
    overhead_pressure_level overhead_supply_pct pivot_price profit_ratio vol_dry_ratio
    sh_amount_yi sh_close sh_pct_chg ret_t3 ret_t5 ret_t10 short_name severity
    latest_close support_20d resistance_20d support_60d resistance_60d start_time end_time start_price
    end_price start_ind end_ind indicator kind benchmark_symbol latest_rs excess_20d_pct excess_60d_pct
    rs_60d_new_high above_rs_ma20 histogram window_days rotation_label persistent emerging fading
    small_vs_large_5d small_vs_large_20d growth_vs_main_5d switch_signal live_intraday verified history
    type tone detail sh cyb hs300 zz1000 kc50 style_rotation ret_1d ret_3d ret_5d ret_10d ret_20d
    dist_ma20_pct dd_from_20d_high_pct streak_days vol_vs_ma5_pct vol_vs_ma20_pct vol_streak_days
    trend_phase vol_price_label vol_price_note etf_net_5d_yi etf_net_10d_yi etf_inflow_days_5d
    pct_above_ma20 pct_above_ma20_as_of breadth_is_stale pct_above_ma20_delta_5d nh_nl_diff
    option_volume_pcr option_qvix option_qvix_delta_5d bull_case bear_case title trigger action
    verified_sentiment_days window_trading_days missing_sentiment_dates source_breakdown breadth_as_of
    match_date similarity_pct snapshot vix tips_10y erp_pct gold_gld median_ret_pct
    samples avg_ret_pct pattern_path forward_path sample_count win_rate_t3_pct win_rate_t5_pct
    win_rate_t10_pct median_t3_pct median_t5_pct median_t10_pct mean_forward_path p25_forward_path
    p75_forward_path bucket planned_amount_yuan planned_weight_pct estimated_heat_delta_pct
    existing_position_count already_held avg_corr_with_portfolio max_corr_position post_same_industry_pct
    macro_profile portfolio_impact dimensions technicals fundamentals sentiment stage quadrant open_rai
    real_10y_tips yen_carry_score fxi_20d_pct kweb_20d_pct black_swan_count
""".split()
)


SESSION_COLUMNS = READ_COLUMNS | frozenset(
    """
    active amount_share_pct attack_score retreat_score avg_buy_wan avg_current_pct avg_high_pct
    avg_open_pct avg_pnl_pct avg_ret_3m benchmark big_drawdown_count board_hits board_level boards
    up_ratio_pct board_code is_attack win_rate_1d avg_ret_3d seat_period is_3day_list reason
    burst_count buy_count sell_count challenger_boards challenger_name challenger_seal_time
    challenger_symbol cycle_tag dev_30d_pct dev_3d_pct end_pct flow_source followers_20m_count
    gap_to_severe_pct gt3_ratio_pct hhmm high_open_ratio hot_money_net_yi hot_rank_change
    inst_net_yi is_historical is_limit_up is_suppressing latest_net_yi latest_pct leader_boards
    leader_open_pct leader_symbol lhasa_buy_ratio_pct lhasa_seat_count lifecycle_action lifecycle_tone
    limit_down_count limit_down_seal_yi limit_up_count low_pct net_delta_15m northbound_net_yi
    nuclear_count old_leader_name old_leader_status old_leader_symbol pattern pct pct_delta_15m
    phase_mid_pct phase_pm_pct phase_tag points_count prev_base_count prev_multi_board_premium
    profile_level profile_tag promotion_rate quant_buy_ratio_pct quant_net_yi rebound_amplitude_pct
    recognition_score reg_status reg_trigger_price room_to_100_pct safe_gain_from_now_pct
    safe_max_close sample_count scanned_symbols score_adj seal_amount_yi seal_delta_1m_pct
    seal_to_circ_pct seat_breakdowns risk_flags stat_period style_inferred
    binding_base_close_10d binding_base_date_10d binding_trigger_price total_buy_yi
    diffusion sync_pulse echelon seal_stability capital_resonance dimension_scores scenarios
    echelon_cycle capital_strength lhb_seat popularity_gene sector_drive catalyst_risk position_hint strong weak divergence
    sub_scores grade target_name target_symbol verdict flags action_guidance risk_level
    window_label stance_level stance actions regime leader_switches unique_leaders_count unique_leaders
    sampled_ticks top3_amount_share_pct advice drawdown_pct prev_boards tag severity row_key n_day_m_board
    space_leader fast_leader pioneer_20cm capacity_core heat_score lifecycle_code lifecycle_stage
    trial_pct_0919 open_price_0925 open_pct_0925 phase2_slope auction_ratio_prev auction_amount
    unmatched_bid_wan unmatched_ask_wan cancel_rate_pct signal signal_type has_prev_divergence is_new_unlimited
    current_total_amount predicted_full_day_amount prev_day_total_amount ma5_total_amount vs_baseline_pct
    vs_prev_day_pct sh_amount sz_amount bj_amount core_main_net_inflow broad_etf_turnover margin_balance_est_yi
    margin_net_buy_est_yi margin_as_of northbound_turnover_share_est_pct offshore_rmb_ref macro_status
    highlight_seats buy_seats sell_seats next_day_forecast followers_names sector_summary drive_assessment
    trap_diagnosis badges classify_source buy_wan sell_wan net_wan month_buy_count win_rate_3d
    has_lhb_data action_probs dump_open sell_on_strength lock_hold add_position intraday_t0 sell_pressure_prob
    hold_support_prob dominant_action dominant_label dynamics_score_adj expected_t1_open_pct expected_t1_high_pct
    expected_t1_fade_pct global_anchors mapping_hints stock_bond_seesaw im_basis_warning bullets global_macro
    latest_macro_ic event_risk_guard cross_layer_resonance
""".split()
)


RESEARCH_COLUMNS = READ_COLUMNS | frozenset(
    """
    above_ma20 above_ma250 above_ma60 actual_max_loss_yuan actual_risk_pct alert_level
    available_shares avg_etf_pct backfill_in_progress baseline_days breakout_level capital
    capped_by_weight change_type core_net_flow_yi current_nav current_shares_yi day
    dominant_style dominant_style_share_pct dominant_style_weight_pct drawdown_60d
    drawdown_from_high_yi elapsed_minutes est_cost_nav est_market_value_yi etf_count
    event_type expand_count expected_profit_yuan floating_pnl_pct flow_1d_yi flow_20d_yi
    flow_5d_yi flow_60d_yi friction_rate_pct frozen_shares growth_5d holding_ratio_pct
    holding_shares_wan intraday_progress_pct is_entering_leading is_intraday_projected is_t0_eligible
    key_support knife_risk_triggered large_cap_5d lead_etf lead_flow_yi lead_name lead_symbol
    live_pct_chg lot_rule max_date max_risk_budget_yuan max_shares_yi metrics mid_small_5d
    min_date min_shares_yi mistake_count momentum_tag nh_count nh_nl_diff nl_count open_pct
    opened_at overall_score pct_above_ma120 pct_above_ma20 pct_above_ma250 pct_above_ma60
    phase position_value position_weight_pct price_basis price_session price_timestamp
    projection_factor rebound_from_low_yi rel_strength_20d rel_vs_hs300_20d requested_days
    ret_20d ret_5d ret_60d risk_pct risk_reward_ratio rsi14 safety_level scope_label
    shrink_count significant_surge_count stock_count stop_breached stop_distance_pct
    stress_test_daily_swing_pct suggested_lots suggested_shares sync_etf_count target_reached
    today_pct_chg top_surge_name top_surge_ratio top_surge_symbol total_core_count total_minutes
    total_net_flow_1d total_net_flow_20d total_net_flow_60d total_shares_yi trend_stage
    turnover_share_pct turnover_share_pct_rank_60d unrealized_pnl unrealized_pnl_pct wave_net_flow_yi
    weekday win_count
    factors field weight direction warnings exclude_red_risk only_rrg_strong macro_tailwind_boost
    month_pnl_yuan win_days loss_days total_trades snapshot_days erp erp_pct percentile_5y erp_5y_percentile
    stock_bond_seesaw global_anchors mapping_hints futures_basis im_basis_warning rs_ratio rs_momentum trail
    sample_count crowding yellow_white_scissors mature_count covered_count progress_pct
    style_breakdown style weight_pct share_of_invested_pct members method window_days history_coverage_pct
    correlation_matrix names matrix invested_pct profit_cushion_pct gate_cap_pct recommended_max_exposure_pct
    incremental_budget_pct stage_label tone guidance
    portfolio_heat_pct total_risk_yuan heat_level stop_missing_count per_position_heat risk_yuan
    risk_pct_of_capital stop_missing daily_vol_pct var_95_pct portfolio_beta high_corr_pairs progressive_exposure
    macro_stress_test available reason factor_exposures stress_scenarios dominant_bet hedge_suggestions
    by_index weights core_etfs index_name volume_and_tail direction_and_iopv share vol_multiple_20d
    tail_surge_multiple premium_rate_pct iopv_premium_pct volume_factor direction_factor share_factor
    composite_score total_volume total_projected_volume total_avg_volume_20d overall_volume_ratio_actual_20d
    overall_volume_surge_ratio_20d overall_volume_surge_pct_20d total_amount total_projected_amount
    total_avg_amount_20d overall_amount_surge_ratio_20d extreme_surge_count avg_volume_20d volume_delta_20d
    volume_ratio_actual_20d volume_surge_ratio_20d volume_surge_pct_20d amount projected_amount avg_amount_20d
    amount_surge_ratio_20d surge_level volume_price_signal surge_rank regime_phase regime_tone regime_desc
    style_verdict core_aum_yi core_flow_5d_yi core_flow_20d_yi core_flow_60d_yi avg_position_pct
    avg_floating_pnl_pct insights cost_anchors style_preference intervention_events
""".split()
)


GLOBAL_MACRO_COLUMNS = READ_COLUMNS | frozenset(
    """
    CN DE GB JP US breakeven ccc_oas_pct chg_3m cn10y cn_cpi_yoy cn_gdp_yoy cn_pmi_mfg cn_ppi_yoy
    components credit_gap_pct de_ifo divergence_flag dsr_pct favored_assets fedwatch_12m_bp
    growth_score growth_signals hy_oas_5d_chg_bp hy_oas_pct hy_oas_pctile ig_oas_pct impact
    implication inflation_score inflation_signals initial_claims_4w_k jp_cpi_yoy liquidity_regime
    metric momentum_20d month nfci open_rai_label rate_path_snapshots real_tips rows sahm_rule
    scissors severity sloos_ci_tightening stlfsi term_premium trajectory us10y us10y_chg_20d_bp
    us2y_chg_20d_bp us_core_pce_yoy us_cpi_yoy us_debt_avg_rate_pct us_debt_trillions
    us_minus_row_gdp_y0 us_unrate value_b years
    sources usd_net_liquidity cb_balance_pulses cb_expanding_count cb_tracked_count bis_cross_border_usd
    china_credit_pulse us_curve cn_curve spreads curve_regime us10y_decomposition central_banks cb_diffusion
    available fed_assets_source net_liquidity_b fed_assets_b tga_b rrp_b bank_reserves_b bank_reserves_date
    srf_usage_b discount_window_b delta_4w_b delta_13w_b yoy_pct plumbing_stress_level plumbing_flags history
    momentum_3m stance usd_nonus_credit_b m2_yoy m1_yoy m1_m2_scissors social_fin_latest_yi social_fin_3m_yi
    lpr_1y lpr_5y rrr_large fx_reserves_usd_yi gold_reserves_wan_oz 3M 2Y 5Y 10Y 30Y
    us_2s10s_bp us_3m10y_bp cn_2s10s_bp cn_us_10y_spread_bp eu_10y us_effr us_sofr
    nominal_10y breakeven_10y forward_5y5y term_premium_10y real_chg_20d_bp breakeven_chg_20d_bp
    rate_pct chg_6m_bp cpi_yoy real_policy_rate cut_count hike_count hold_count net_cutting
    cot_available cot_as_of cot_positioning yen_carry_fragility global_etf_flows cross_asset_ratios
    report_type market_name asset_class report_date asset_mgr_net lev_funds_net dealer_net managed_money_net
    primary_net net_chg_1w cot_pctile_52w cot_zscore_156w crowding_tag divergence_flag
    usdjpy_price usdjpy_pct_chg jpy_cot_pctile_52w jpy_lev_net us_jp_policy_spread_bp factors diagnosis
    group ret_5d ret_20d ret_60d trend_label pair latest_ratio chg_20d_pct chg_60d_pct zscore_252d signal
    zone description dxy_price dxy_pct_chg usd_broad_20d_chg_pct
    open_rai oecd_cli imf_weo bis_debt_radar recession_credit_radar dollar_smile
    cio_headline tier1_global_matrix tier2_a_share_styles a_share_cross_verification opportunities risks
    asset_id etf_proxy driver style etf bias rationale a_share_temperature a_share_regime logic falsification
    phase role_id role_name mode
""".split()
)


EVOLUTION_COLUMNS = READ_COLUMNS | frozenset(
    """
    as_of avg_buy_wan breadth_ma20_pct breadth_ma60_pct capital_flow closed current_regime_label
    decision_id degraded_count dominant_action dominant_label drift_alert_flag drift_count
    drift_js_divergence effective_samples entry_high entry_low eval_horizon_days hit_stop_loss
    hit_target horizon_counts index_trend_score inferred_archetype is_structural_flaw left_score
    low_volatility momentum_rps necessity_score notify_duplicate_noise_pct observed_samples
    outcome_label outcome_status policy_version_id pref_20cm_ratio pref_cap_mv_yi ref_price
    regime_at_trigger regime_scope right_score rr_ratio rsi14 safety_level samples should_evolve
    source_engine source_label source_module stop_then_rebound strategy_code total_profiled_branches
    trend_stage verdict_label verdict_tone volume_ratio_ma5 wins
    checks passed key
    autonomy_level current_regime current_regime_label health_score degraded_strategies pending_proposals
    daily_token_budget adaptation adaptation_fields
    market_pulse indices weighted_change_pct gate_adjustment risk_shift_pct expires_at
    scored_samples benchmark_samples paired_avg_ret_t5 untagged_samples avg_excess_pct learning_return_pct benchmark_ret_pct
    market_misses bull_miss_count latest_trade_date processed_through
    bullish_avg_ret_t5 avoid_samples avoid_avg_ret_t5
    shadow_running canary_versions lhb_drift_alerts lhb_darkhorses profiled_lhb_branches closed_decisions
    decision_win_rate_pct strategies index_details above_ma20 ma20_slope_pct ret_20d aligned_decision
    preferred_style position_multiplier preferred_strategies sample_count avg_t1_open_pct avg_t1_high_pct
    avg_t1_close_pct current_multiplier is_cooled health_status diagnosis portfolio_feedback ai_research_calibration
    closed_trades avg_pnl_pct top_mistake_tags bullish_samples bullish_t5_hit_rate_pct recent_bull_misses
    total_records closed_records pending_records win_count deviation_count avg_t1_ret_pct avg_excess_alpha_t1
    washout_stop_count faded_win_count context_snapshot max_pnl_pct bias5 stop_mode sample_stats lag_assessment
    total_closed distinct_days deviation_rate_pct top1_loss_symbol_share_pct structural_flaw_ratio_pct
    external_beta_ratio_pct days_since_last_evolution lag_risk_score lag_risk_level is_inflection_point
    is_self_healing distinct_eval_days early_win_rate_pct recent_win_rate_pct early_avg_ret_pct recent_avg_ret_pct
    lag_reasons metadata gate1_passed gate2_passed candidate_patch guardrail_report backtest_evidence gate1_diff
    violations diff baseline_version evidence_mode paired_shadow_required unsupported_fields requires_manual_approval
    requires_shadow evidence_passed changed_samples oos_folds oos_sign_p before after tier description
    domain_label regime_label version_id payload default_payload fields type minimum maximum default current
    portfolio_behavior factor_ic ai_and_catalyst patch module avg_win_pct avg_loss_pct payoff_ratio
    battle_plan_count plan_compliance_pct connected sample_pairs factor_ics ai_bull_samples ai_bull_avg_t5_pct
    ai_avoid_samples ai_avoid_avg_t5_pct sa_catalyst_count notify_total_30d notify_failed_30d
    action_probs dump_open sell_on_strength lock_hold add_position intraday_t0
""".split()
)


REPORT_METRICS = READ_COLUMNS | frozenset(
    """
    anchor_trade_date base_price engine ret_since_report_pct
    total_reports evaluated_t3 evaluated_t5 evaluated_t10 bullish_hit_rate_t3 bullish_hit_rate_t5
    bullish_hit_rate_t10 bullish_avg_ret_t5 avoid_dodge_rate_t5 by_engine
""".split()
)


NOTIFICATION_COLUMNS = READ_COLUMNS | frozenset(
    """
    channel_type display_name builtin description config_schema key label type required
    metrics tags trend auction_brief_enabled auction_brief_time personal_brief_enabled personal_brief_time
    intraday_alert_enabled intervention_threshold daily_review_enabled daily_review_time macro_black_swan_enabled
    intraday_alerts daily_review auction_brief personal_brief macro_black_swan
""".split()
)
