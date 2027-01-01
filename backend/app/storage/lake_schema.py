from __future__ import annotations

import duckdb
from loguru import logger


class MarketDataLakeSchemaMixin:
    def initialize(self) -> None:
        """初始化连接并创建核心量化时序表（含 v2.1 全市场估值、真实资金流与宏观基差表）。"""
        with self._lock:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            self._parquet_dir.mkdir(parents=True, exist_ok=True)
            self._conn = duckdb.connect(str(self._db_path))
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_bars (
                    symbol        VARCHAR NOT NULL,
                    trade_date    DATE    NOT NULL,
                    open          DOUBLE  NOT NULL,
                    high          DOUBLE  NOT NULL,
                    low           DOUBLE  NOT NULL,
                    close         DOUBLE  NOT NULL,
                    volume        DOUBLE  NOT NULL,
                    amount        DOUBLE,
                    pct_chg       DOUBLE,
                    turnover_rate DOUBLE,
                    adj_factor    DOUBLE  DEFAULT 1.0,
                    turnover_settled BOOLEAN NOT NULL DEFAULT FALSE,
                    PRIMARY KEY (symbol, trade_date)
                );
                """
            )
            # 已有日线库可能尚无换手率结算标记。保留原始换手率，不能将未知状态视作已结算。
            self._conn.execute(
                "ALTER TABLE daily_bars ADD COLUMN IF NOT EXISTS turnover_settled BOOLEAN DEFAULT FALSE"
            )
            # 日线物理表也存基金等标的。宽度、情绪和覆盖率共用 A 股口径，保留北交所旧代码历史。
            self._conn.execute(
                """
                CREATE OR REPLACE VIEW equity_daily_bars AS
                SELECT * EXCLUDE (turnover_settled) FROM daily_bars
                WHERE regexp_full_match(
                    symbol, '(60|68)[0-9]{4}[.]SH|(00|30)[0-9]{4}[.]SZ|(92[0-9]{4}|[48][0-9]{5})[.]BJ'
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_execution_bars (
                    symbol VARCHAR NOT NULL, trade_date DATE NOT NULL,
                    open DOUBLE NOT NULL, high DOUBLE NOT NULL, low DOUBLE NOT NULL, close DOUBLE NOT NULL,
                    reference DOUBLE NOT NULL, suspended BOOLEAN NOT NULL, source VARCHAR NOT NULL,
                    PRIMARY KEY (symbol, trade_date)
                );
                CREATE TABLE IF NOT EXISTS daily_qfq_verified (
                    symbol           VARCHAR PRIMARY KEY,
                    last_verified    DATE NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS index_daily_bars (
                    symbol     VARCHAR NOT NULL,
                    trade_date DATE    NOT NULL,
                    open       DOUBLE  NOT NULL,
                    high       DOUBLE  NOT NULL,
                    low        DOUBLE  NOT NULL,
                    close      DOUBLE  NOT NULL,
                    volume     DOUBLE  NOT NULL,
                    amount     DOUBLE,
                    pct_chg    DOUBLE,
                    PRIMARY KEY (symbol, trade_date)
                );
                """
            )
            # Schema-only migration; historic non-null values cannot be classified without source metadata.
            for bar_table in ("daily_bars", "index_daily_bars"):
                self._conn.execute(f"ALTER TABLE {bar_table} ALTER COLUMN amount DROP NOT NULL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sentiment_daily (
                    trade_date         DATE    PRIMARY KEY,
                    score              DOUBLE  NOT NULL,
                    stage              VARCHAR NOT NULL,
                    limit_up_count     INTEGER NOT NULL,
                    limit_down_count   INTEGER NOT NULL,
                    broken_board_rate  DOUBLE  NOT NULL,
                    max_continuous     INTEGER NOT NULL,
                    prev_zt_premium    DOUBLE  NOT NULL,
                    promotion_rate     DOUBLE  NOT NULL,
                    up_ratio           DOUBLE  NOT NULL,
                    total_amount_yi    DOUBLE  NOT NULL,
                    index_pct_chg      DOUBLE  DEFAULT 0.0,
                    source             VARCHAR DEFAULT 'live'
                );
                """
            )
            # 历史旧库平滑升级：既有旧行标记为 legacy，便于真实历史校准器清洗与重算
            self._conn.execute(
                """
                ALTER TABLE sentiment_daily
                ADD COLUMN IF NOT EXISTS source VARCHAR DEFAULT 'legacy'
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS etf_share_daily (
                    symbol         VARCHAR NOT NULL,
                    trade_date     DATE    NOT NULL,
                    shares         DOUBLE  NOT NULL,
                    nav            DOUBLE  NOT NULL,
                    net_flow_yuan  DOUBLE  NOT NULL,
                    close          DOUBLE  NOT NULL,
                    amount         DOUBLE  NOT NULL,
                    pct_chg        DOUBLE  DEFAULT 0.0,
                    source         VARCHAR DEFAULT 'official',
                    PRIMARY KEY (symbol, trade_date)
                );
                """
            )
            # 历史旧库平滑升级：旧库既有记录自动标记为 legacy，待交易所官方日度回补后自动清洗
            self._conn.execute(
                """
                ALTER TABLE etf_share_daily
                ADD COLUMN IF NOT EXISTS source VARCHAR DEFAULT 'legacy'
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS market_breadth_daily (
                    trade_date       DATE    PRIMARY KEY,
                    pct_above_ma20   DOUBLE,
                    pct_above_ma60   DOUBLE,
                    pct_above_ma120  DOUBLE,
                    pct_above_ma250  DOUBLE,
                    nh_count         INTEGER NOT NULL,
                    nl_count         INTEGER NOT NULL,
                    nh_nl_diff       INTEGER NOT NULL,
                    regime           VARCHAR NOT NULL
                );
                """
            )
            # 兼容既有库：允许长周期均线宽度在样本不足时写入 NULL（W1-11）
            for _ma_col in ("pct_above_ma20", "pct_above_ma60", "pct_above_ma120", "pct_above_ma250"):
                try:
                    self._conn.execute(
                        f"ALTER TABLE market_breadth_daily ALTER COLUMN {_ma_col} DROP NOT NULL"
                    )
                except Exception:  # noqa: BLE001
                    pass
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_equity_turnover (
                    symbol        VARCHAR NOT NULL,
                    trade_date    DATE    NOT NULL,
                    segment       VARCHAR NOT NULL,
                    source        VARCHAR NOT NULL,
                    volume        DOUBLE  NOT NULL,
                    amount        DOUBLE  NOT NULL,
                    volume_step   DOUBLE  NOT NULL,
                    amount_step   DOUBLE  NOT NULL,
                    records       INTEGER NOT NULL,
                    close         DOUBLE,
                    PRIMARY KEY (symbol, trade_date, segment)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_valuation_snapshot (
                    symbol        VARCHAR NOT NULL,
                    trade_date    DATE    NOT NULL,
                    name          VARCHAR DEFAULT '',
                    close         DOUBLE  NOT NULL,
                    pct_chg       DOUBLE  DEFAULT 0.0,
                    amount        DOUBLE  DEFAULT 0.0,
                    turnover_rate DOUBLE,
                    volume_ratio  DOUBLE,
                    pe_ttm        DOUBLE,
                    pb            DOUBLE,
                    total_mv      DOUBLE,
                    circ_mv       DOUBLE,
                    is_st         BOOLEAN DEFAULT FALSE,
                    PRIMARY KEY (symbol, trade_date)
                );
                """
            )
            # 仅按报价记录成交证据。没有量额依据的行保留 NULL。
            self._conn.execute("ALTER TABLE daily_valuation_snapshot ADD COLUMN IF NOT EXISTS no_trade BOOLEAN")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS capital_flow_daily (
                    symbol          VARCHAR NOT NULL,
                    trade_date      DATE    NOT NULL,
                    name            VARCHAR DEFAULT '',
                    pct_chg         DOUBLE  DEFAULT 0.0,
                    main_net        DOUBLE  NOT NULL,
                    main_net_ratio  DOUBLE  DEFAULT 0.0,
                    super_large_net DOUBLE  DEFAULT 0.0,
                    large_net       DOUBLE  DEFAULT 0.0,
                    mid_net         DOUBLE  DEFAULT 0.0,
                    small_net       DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (symbol, trade_date)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS macro_market_daily (
                    trade_date        DATE   PRIMARY KEY,
                    cn10y_yield       DOUBLE,
                    hs300_pe          DOUBLE,
                    erp_pct           DOUBLE,
                    margin_balance_yi DOUBLE,
                    margin_net_buy_yi DOUBLE,
                    hsgt_turnover_yi  DOUBLE,
                    usd_cnh           DOUBLE,
                    if_basis          DOUBLE,
                    ic_basis          DOUBLE,
                    im_basis          DOUBLE
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS auction_ticks (
                    symbol            VARCHAR NOT NULL,
                    trade_date        DATE    NOT NULL,
                    phase             VARCHAR NOT NULL, -- '0919_trial' | '0920_locked' | '0925_final'
                    tick_time         VARCHAR NOT NULL,
                    price             DOUBLE  NOT NULL,
                    prev_close        DOUBLE  NOT NULL,
                    open_pct          DOUBLE  NOT NULL,
                    matched_vol       DOUBLE  DEFAULT 0.0,
                    matched_amount    DOUBLE  DEFAULT 0.0,
                    bid1_vol          DOUBLE  DEFAULT 0.0,
                    ask1_vol          DOUBLE  DEFAULT 0.0,
                    unmatched_bid_vol DOUBLE  DEFAULT 0.0,
                    unmatched_ask_vol DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (symbol, trade_date, phase)
                );
                """
            )
            self._conn.execute("ALTER TABLE auction_ticks ADD COLUMN IF NOT EXISTS unmatched_bid_vol DOUBLE DEFAULT 0.0;")
            self._conn.execute("ALTER TABLE auction_ticks ADD COLUMN IF NOT EXISTS unmatched_ask_vol DOUBLE DEFAULT 0.0;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS auction_curve_ticks (
                    symbol            VARCHAR NOT NULL,
                    trade_date        DATE    NOT NULL,
                    tick_time         VARCHAR NOT NULL,
                    price             DOUBLE  NOT NULL,
                    prev_close        DOUBLE  NOT NULL,
                    open_pct          DOUBLE  NOT NULL,
                    bid1_vol          DOUBLE  DEFAULT 0.0,
                    ask1_vol          DOUBLE  DEFAULT 0.0,
                    unmatched_bid_vol DOUBLE  DEFAULT 0.0,
                    unmatched_ask_vol DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (symbol, trade_date, tick_time)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS option_daily_stats (
                    underlying       VARCHAR NOT NULL,
                    trade_date       DATE    NOT NULL,
                    name             VARCHAR DEFAULT '',
                    exchange         VARCHAR DEFAULT '',
                    contract_count   INTEGER DEFAULT 0,
                    total_volume     DOUBLE  DEFAULT 0.0,
                    call_volume      DOUBLE  DEFAULT 0.0,
                    put_volume       DOUBLE  DEFAULT 0.0,
                    volume_pcr       DOUBLE  DEFAULT 0.0,
                    total_oi         DOUBLE  DEFAULT 0.0,
                    call_oi          DOUBLE  DEFAULT 0.0,
                    put_oi           DOUBLE  DEFAULT 0.0,
                    oi_pcr           DOUBLE  DEFAULT 0.0,
                    total_amount_wan DOUBLE  DEFAULT 0.0,
                    qvix             DOUBLE,
                    PRIMARY KEY (underlying, trade_date)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cffex_inst_positions (
                    product    VARCHAR NOT NULL,
                    trade_date DATE    NOT NULL,
                    broker     VARCHAR NOT NULL,
                    volume     DOUBLE  DEFAULT 0.0,
                    volume_chg DOUBLE  DEFAULT 0.0,
                    long_oi    DOUBLE  DEFAULT 0.0,
                    long_chg   DOUBLE  DEFAULT 0.0,
                    short_oi   DOUBLE  DEFAULT 0.0,
                    short_chg  DOUBLE  DEFAULT 0.0,
                    net_oi     DOUBLE  DEFAULT 0.0,
                    net_chg    DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (product, trade_date, broker)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS option_lhb_daily (
                    underlying VARCHAR NOT NULL,
                    trade_date DATE    NOT NULL,
                    trade_type VARCHAR NOT NULL,
                    broker     VARCHAR NOT NULL,
                    rank       INTEGER DEFAULT 0,
                    qty        DOUBLE  DEFAULT 0.0,
                    qty_change DOUBLE  DEFAULT 0.0,
                    net_qty    DOUBLE  DEFAULT 0.0,
                    ratio      DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (underlying, trade_date, trade_type, broker)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lake_meta (
                    key   VARCHAR PRIMARY KEY,
                    value VARCHAR NOT NULL
                );
                """
            )
            # 全球宏观经济分析模块（Phase 1 MVP + Phase 2 预留表结构，支持 Point-in-Time release_date 防前视偏差）
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS global_macro_series (
                    series_id    VARCHAR NOT NULL,
                    obs_date     DATE    NOT NULL,
                    value        DOUBLE  NOT NULL,
                    release_date DATE,
                    region       VARCHAR DEFAULT 'GLOBAL',
                    category     VARCHAR DEFAULT 'macro',
                    frequency    VARCHAR DEFAULT 'daily',
                    unit         VARCHAR DEFAULT '',
                    source       VARCHAR DEFAULT '',
                    updated_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (series_id, obs_date)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cftc_cot_weekly (
                    report_type       VARCHAR NOT NULL,
                    market_code       VARCHAR NOT NULL,
                    report_date       DATE    NOT NULL,
                    market_name       VARCHAR DEFAULT '',
                    asset_class       VARCHAR DEFAULT '',
                    open_interest     DOUBLE  DEFAULT 0.0,
                    asset_mgr_net     DOUBLE,
                    lev_funds_net     DOUBLE,
                    dealer_net        DOUBLE,
                    managed_money_net DOUBLE,
                    net_chg_1w        DOUBLE,
                    cot_pctile_52w    DOUBLE,
                    cot_zscore_156w   DOUBLE,
                    source            VARCHAR DEFAULT 'cftc',
                    PRIMARY KEY (report_type, market_code, report_date)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS global_rate_path_snapshots (
                    snapshot_date  DATE    NOT NULL,
                    central_bank   VARCHAR NOT NULL,
                    meeting_date   DATE    NOT NULL,
                    current_rate   DOUBLE,
                    implied_rate   DOUBLE,
                    prob_cut_50bp  DOUBLE,
                    prob_cut_25bp  DOUBLE,
                    prob_hold      DOUBLE,
                    prob_hike_25bp DOUBLE,
                    cum_change_bp  DOUBLE,
                    source         VARCHAR DEFAULT '',
                    PRIMARY KEY (snapshot_date, central_bank, meeting_date)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS global_economic_calendar (
                    event_id    VARCHAR PRIMARY KEY,
                    event_time  VARCHAR NOT NULL,
                    country     VARCHAR DEFAULT '',
                    event_name  VARCHAR NOT NULL,
                    importance  VARCHAR DEFAULT 'B',
                    previous    DOUBLE,
                    consensus   DOUBLE,
                    actual      DOUBLE,
                    surprise_z  DOUBLE,
                    source      VARCHAR DEFAULT '',
                    updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            # 短线情绪周期与盘中联动分时升级表（板块/情绪全天分时轨迹、核心票 1m 分时归档、全网人气榜与历史涨停基因）
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS intraday_sector_timeline (
                    trade_date       DATE    NOT NULL,
                    tick_time        VARCHAR NOT NULL,
                    sector_name      VARCHAR NOT NULL,
                    sector_type      VARCHAR DEFAULT 'concept',
                    avg_pct          DOUBLE  DEFAULT 0.0,
                    ret_3m           DOUBLE  DEFAULT 0.0,
                    main_net_inflow  DOUBLE  DEFAULT 0.0,
                    amount_share_pct DOUBLE  DEFAULT 0.0,
                    limit_up_count   INTEGER DEFAULT 0,
                    broken_count     INTEGER DEFAULT 0,
                    up_ratio         DOUBLE  DEFAULT 0.0,
                    leader_symbol    VARCHAR DEFAULT '',
                    leader_name      VARCHAR DEFAULT '',
                    leader_pct       DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (trade_date, tick_time, sector_name)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS intraday_sentiment_timeline (
                    trade_date         DATE    NOT NULL,
                    tick_time          VARCHAR NOT NULL,
                    score              DOUBLE  NOT NULL,
                    stage              VARCHAR DEFAULT '',
                    limit_up_count     INTEGER DEFAULT 0,
                    broken_count       INTEGER DEFAULT 0,
                    limit_down_count   INTEGER DEFAULT 0,
                    broken_rate        DOUBLE  DEFAULT 0.0,
                    up_ratio           DOUBLE  DEFAULT 0.0,
                    median_pct         DOUBLE  DEFAULT 0.0,
                    prev_zt_premium    DOUBLE  DEFAULT 0.0,
                    big_drawdown_count INTEGER DEFAULT 0,
                    yellow_white_diff  DOUBLE  DEFAULT 0.0,
                    total_amount_yi    DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (trade_date, tick_time)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS intraday_focus_bars_1m (
                    trade_date DATE    NOT NULL,
                    symbol     VARCHAR NOT NULL,
                    hhmm       VARCHAR NOT NULL,
                    open       DOUBLE  NOT NULL,
                    high       DOUBLE  NOT NULL,
                    low        DOUBLE  NOT NULL,
                    close      DOUBLE  NOT NULL,
                    volume     DOUBLE  DEFAULT 0.0,
                    amount     DOUBLE  DEFAULT 0.0,
                    vwap       DOUBLE,
                    pct_chg    DOUBLE  DEFAULT 0.0,
                    PRIMARY KEY (trade_date, symbol, hhmm)
                );
                """
            )
            self._conn.execute("ALTER TABLE intraday_focus_bars_1m ADD COLUMN IF NOT EXISTS prev_close DOUBLE")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hot_rank_daily (
                    trade_date  DATE    NOT NULL,
                    symbol      VARCHAR NOT NULL,
                    name        VARCHAR DEFAULT '',
                    rank        INTEGER NOT NULL,
                    prev_rank   INTEGER,
                    rank_change INTEGER DEFAULT 0,
                    price       DOUBLE  DEFAULT 0.0,
                    pct_chg     DOUBLE  DEFAULT 0.0,
                    source      VARCHAR DEFAULT 'eastmoney',
                    updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (trade_date, symbol)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS stock_gene_snapshot (
                    symbol           VARCHAR PRIMARY KEY,
                    as_of            DATE    NOT NULL,
                    lu_count_60d     INTEGER DEFAULT 0,
                    lu_count_180d    INTEGER DEFAULT 0,
                    max_streak_180d  INTEGER DEFAULT 0,
                    rebound_win_rate DOUBLE  DEFAULT 0.0,
                    avg_t1_premium   DOUBLE  DEFAULT 0.0,
                    gene_score       DOUBLE  DEFAULT 0.0,
                    gene_tag         VARCHAR DEFAULT ''
                );
                """
            )
            # v4.0 自进化智能体与龙虎榜席位动力学分析宽表
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lhb_seat_history (
                    trade_date   DATE    NOT NULL,
                    symbol       VARCHAR NOT NULL,
                    name         VARCHAR DEFAULT '',
                    reason_type  VARCHAR DEFAULT '',
                    side         VARCHAR NOT NULL,
                    rank         INTEGER NOT NULL,
                    branch_name  VARCHAR NOT NULL,
                    buy_amount   DOUBLE  DEFAULT 0.0,
                    sell_amount  DOUBLE  DEFAULT 0.0,
                    net_amount   DOUBLE  DEFAULT 0.0,
                    pct_of_total DOUBLE  DEFAULT 0.0,
                    is_3day_list BOOLEAN DEFAULT FALSE,
                    PRIMARY KEY (trade_date, symbol, side, rank)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lhb_seat_trajectories (
                    entry_date         DATE    NOT NULL,
                    symbol             VARCHAR NOT NULL,
                    branch_name        VARCHAR NOT NULL,
                    entry_buy_amount   DOUBLE  NOT NULL,
                    entry_net_amount   DOUBLE  NOT NULL,
                    entry_is_t0        BOOLEAN DEFAULT FALSE,
                    entry_boards       INTEGER DEFAULT 0,
                    entry_board_type   VARCHAR DEFAULT '',
                    entry_circ_mv_yi   DOUBLE  DEFAULT 0.0,
                    entry_regime       VARCHAR DEFAULT 'ALL',
                    t1_listed          BOOLEAN DEFAULT FALSE,
                    t1_sell_amount     DOUBLE  DEFAULT 0.0,
                    t1_buy_amount      DOUBLE  DEFAULT 0.0,
                    t2_3_sell_amount   DOUBLE  DEFAULT 0.0,
                    t1_open_ret_pct    DOUBLE,
                    t1_high_ret_pct    DOUBLE,
                    t1_low_ret_pct     DOUBLE,
                    t1_close_ret_pct   DOUBLE,
                    t1_intraday_fade   DOUBLE,
                    t1_sealed_limit_up BOOLEAN DEFAULT FALSE,
                    t3_close_ret_pct   DOUBLE,
                    observed_action    VARCHAR NOT NULL,
                    action_confidence  DOUBLE  DEFAULT 1.0,
                    PRIMARY KEY (entry_date, symbol, branch_name)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lhb_seat_profiles_dynamic (
                    branch_name         VARCHAR NOT NULL,
                    as_of               DATE    NOT NULL,
                    regime_scope        VARCHAR DEFAULT 'ALL',
                    effective_samples   DOUBLE  DEFAULT 0.0,
                    observed_samples    DOUBLE  DEFAULT 0.0,
                    avg_buy_wan         DOUBLE  DEFAULT 0.0,
                    pref_20cm_ratio     DOUBLE  DEFAULT 0.0,
                    pref_cap_mv_yi      DOUBLE  DEFAULT 0.0,
                    p_dump_open         DOUBLE  NOT NULL,
                    p_sell_on_strength  DOUBLE  NOT NULL,
                    p_lock_hold         DOUBLE  NOT NULL,
                    p_add_position      DOUBLE  NOT NULL,
                    p_intraday_t0       DOUBLE  NOT NULL,
                    exp_t1_open_pct     DOUBLE,
                    exp_t1_high_pct     DOUBLE,
                    exp_t1_fade_pct     DOUBLE,
                    exp_t1_seal_rate    DOUBLE,
                    exp_t3_ret_pct      DOUBLE,
                    drift_js_divergence DOUBLE  DEFAULT 0.0,
                    drift_alert_flag    BOOLEAN DEFAULT FALSE,
                    inferred_archetype  VARCHAR DEFAULT '',
                    PRIMARY KEY (branch_name, as_of, regime_scope)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lhb_seat_cooccurrence (
                    as_of             DATE    NOT NULL,
                    branch_a          VARCHAR NOT NULL,
                    branch_b          VARCHAR NOT NULL,
                    co_buy_count      INTEGER DEFAULT 0,
                    pmi_score         DOUBLE  DEFAULT 0.0,
                    same_exit_ratio   DOUBLE  DEFAULT 0.0,
                    co_t1_open_avg    DOUBLE,
                    co_t1_close_avg   DOUBLE,
                    solo_t1_close_avg DOUBLE,
                    synergy_alpha_pct DOUBLE,
                    relation_tag      VARCHAR DEFAULT '',
                    PRIMARY KEY (as_of, branch_a, branch_b)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS intraday_candidate_features (
                    trade_date         DATE    NOT NULL,
                    strategy_id        VARCHAR NOT NULL,
                    symbol             VARCHAR NOT NULL,
                    name               VARCHAR DEFAULT '',
                    theme              VARCHAR DEFAULT '',
                    regime             VARCHAR DEFAULT 'ALL',
                    gate_score         DOUBLE  DEFAULT 50.0,
                    price              DOUBLE  DEFAULT 0.0,
                    pct_chg            DOUBLE  DEFAULT 0.0,
                    vwap               DOUBLE  DEFAULT 0.0,
                    dist_vwap_pct      DOUBLE  DEFAULT 0.0,
                    above_vwap_ratio   DOUBLE  DEFAULT 0.5,
                    ret_1m             DOUBLE  DEFAULT 0.0,
                    ret_3m             DOUBLE  DEFAULT 0.0,
                    ret_5m             DOUBLE  DEFAULT 0.0,
                    vol_burst_3m       DOUBLE  DEFAULT 1.0,
                    seal_to_amount_pct DOUBLE  DEFAULT 0.0,
                    seal_to_circ_pct   DOUBLE  DEFAULT 0.0,
                    turnover_rate      DOUBLE  DEFAULT 0.0,
                    circ_mv_yi         DOUBLE  DEFAULT 0.0,
                    lhb_p_dump         DOUBLE,
                    lhb_p_lock         DOUBLE,
                    base_confidence    DOUBLE  DEFAULT 50.0,
                    was_emitted        BOOLEAN DEFAULT FALSE,
                    t1_open_ret_pct    DOUBLE,
                    t1_high_ret_pct    DOUBLE,
                    t1_close_ret_pct   DOUBLE,
                    t3_close_ret_pct   DOUBLE,
                    PRIMARY KEY (trade_date, strategy_id, symbol)
                );
                """
            )
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS policy_observations (
                    observed_on DATE NOT NULL, domain VARCHAR NOT NULL, regime VARCHAR NOT NULL,
                    symbol VARCHAR NOT NULL, event_key VARCHAR NOT NULL, features VARCHAR NOT NULL,
                    observed_at TIMESTAMPTZ NOT NULL, next_day DATE NOT NULL, third_day DATE NOT NULL,
                    fifth_day DATE NOT NULL, tenth_day DATE NOT NULL,
                    PRIMARY KEY (observed_on, domain, symbol, event_key)
                )
            """)
            for column in ("open_pct", "auction_ratio", "board_scale"):
                self._conn.execute(f"ALTER TABLE intraday_candidate_features ADD COLUMN IF NOT EXISTS {column} DOUBLE")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS regime_history_daily (
                    trade_date        DATE    PRIMARY KEY,
                    regime            VARCHAR NOT NULL,
                    confidence        DOUBLE  DEFAULT 0.5,
                    index_trend_score DOUBLE  DEFAULT 50.0,
                    breadth_score     DOUBLE  DEFAULT 50.0,
                    sentiment_score   DOUBLE  DEFAULT 50.0,
                    volume_ratio_ma5  DOUBLE  DEFAULT 1.0,
                    broken_board_rate DOUBLE  DEFAULT 0.0,
                    summary           VARCHAR DEFAULT ''
                );
                """
            )
            # 仅在首次升级时执行一次性历史脏数据清洗，避免每次冷启动全表扫描 3 次 daily_bars
            mig_row = self._conn.execute(
                "SELECT value FROM lake_meta WHERE key = 'migration_v31_volume_clean'"
            ).fetchone()
            if mig_row is None:
                self._conn.execute(
                    """
                    UPDATE daily_bars
                    SET volume = volume * 100.0
                    WHERE close > 0 AND amount > 0 AND volume > 0
                      AND ((amount / close) / volume) BETWEEN 80.0 AND 125.0
                      AND (amount / (volume * 100.0)) BETWEEN low * 0.95 AND high * 1.05
                    """
                )
                self._conn.execute(
                    """
                    UPDATE daily_bars
                    SET volume = volume / 100.0
                    WHERE close > 0 AND amount > 0 AND volume > 0
                      AND (volume / (amount / close)) BETWEEN 80.0 AND 125.0
                      AND (amount / (volume / 100.0)) BETWEEN low * 0.95 AND high * 1.05
                    """
                )
                self._conn.execute(
                    """
                    DELETE FROM index_daily_bars
                    WHERE symbol IN ('000001.SH', '399001.SZ') AND (amount IS NULL OR amount <= 0)
                    """
                )
                self._conn.execute(
                    "INSERT OR REPLACE INTO lake_meta (key, value) VALUES ('migration_v31_volume_clean', 'done')"
                )
            logger.info(f"DuckDB 量化数据湖初始化完成: {self._db_path}")
