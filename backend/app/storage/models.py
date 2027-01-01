"""L3 关系型业务数据库 ORM 模型定义（SQLAlchemy 2.0 异步风格）。

默认落地 SQLite，所有字段类型均兼容 PostgreSQL，确保后续可无痛平滑切换。
包含 v2.1 新增的真实涨跌停每日记录、国家队季报持仓穿透、上市公司公告排雷、本地模拟持仓账本与 AI 研报归档表。
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
    or_,
    select,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


def _utc_now() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """业务时间统一存 UTC。无时区列读回的时间已是 UTC，两种数据库使用相同约定。"""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None or value.tzinfo is None:
            return value
        return value.astimezone(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    """ORM 模型基类。"""


class SecurityListing(Base):
    """交易所最近一次完整的在市名单，独立于持仓、历史数据引用的证券字典。"""

    __tablename__ = "security_listings"

    symbol: Mapped[str] = mapped_column(String(16), primary_key=True)
    exchange: Mapped[str] = mapped_column(String(8), index=True)
    source: Mapped[str] = mapped_column(String(64))
    verified_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class Security(Base):
    """A 股与场内 ETF/指数证券基础元数据表（支持代码/名称/拼音首字母秒搜）。"""

    __tablename__ = "securities"

    symbol: Mapped[str] = mapped_column(String(16), primary_key=True)
    code: Mapped[str] = mapped_column(String(10), index=True)
    name: Mapped[str] = mapped_column(String(64), index=True)
    pinyin_abbr: Mapped[str] = mapped_column(String(32), index=True, default="")
    exchange: Mapped[str] = mapped_column(String(8), index=True)
    board: Mapped[str] = mapped_column(String(16), default="main")
    industry: Mapped[str] = mapped_column(String(64), default="")
    is_st: Mapped[bool] = mapped_column(Boolean, default=False)
    is_index: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)

    @classmethod
    def current_filter(cls):
        """只有已取得在市名单的市场才按名单筛选。保留自选与历史持仓的代码直查。"""
        from app.core.calendar import trading_calendar
        from app.storage.listings import eligible_clause

        return eligible_clause(cls.symbol, trading_calendar.today_cn()) & or_(
            cls.is_index.is_(True), cls.board == "etf",
            cls.exchange.not_in(select(SecurityListing.exchange)),
            cls.symbol.in_(select(SecurityListing.symbol)),
        )


class SecurityListingPeriod(Base):
    """交易所确认的上市区间；独立表兼容已有目录、自选与离线数据。"""

    __tablename__ = "security_listing_periods"

    symbol: Mapped[str] = mapped_column(String(16), primary_key=True)
    listed_on: Mapped[date] = mapped_column(Date, primary_key=True)
    ended_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    observed_on: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(32))


class WatchlistItem(Base):
    """用户自选股与分组监控池。"""

    __tablename__ = "watchlist_items"
    __table_args__ = (UniqueConstraint("symbol", "group_name", name="uq_watchlist_symbol_group"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    group_name: Mapped[str] = mapped_column(String(32), default="自选股", index=True)
    note: Mapped[str] = mapped_column(String(255), default="")
    alert_above: Mapped[float | None] = mapped_column(Float, nullable=True)
    alert_below: Mapped[float | None] = mapped_column(Float, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class DynamicWatchlistGroup(Base):
    """基于选股策略的动态自选分组（依据绑定策略实时刷新满足条件的标的池）。"""

    __tablename__ = "dynamic_watchlist_groups"

    group_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    strategy_id: Mapped[str] = mapped_column(String(64), unique=True)
    strategy_name: Mapped[str] = mapped_column(String(100), default="")
    strategy_source: Mapped[str] = mapped_column(String(24), default="builtin")
    universe_scope: Mapped[str] = mapped_column(String(16), default="core")
    exclude_st: Mapped[bool] = mapped_column(Boolean, default=True)
    exclude_bse: Mapped[bool] = mapped_column(Boolean, default=False)
    max_items: Mapped[int] = mapped_column(Integer, default=30)
    refresh_interval_sec: Mapped[int] = mapped_column(Integer, default=60)
    last_matches_json: Mapped[str] = mapped_column(Text, default="[]")
    last_matched_count: Mapped[int] = mapped_column(Integer, default=0)
    last_scanned_count: Mapped[int] = mapped_column(Integer, default=0)
    last_refreshed_at: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class ProviderConfig(Base):
    """数据源适配器持久化配置（敏感 API Key 使用 AES-256-GCM 密文落库）。"""

    __tablename__ = "provider_configs"

    provider_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    priority: Mapped[int] = mapped_column(Integer, default=50)
    config_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class NotifyChannel(Base):
    """第三方社交推送渠道配置表（飞书优先、微信、钉钉、邮箱等）。"""

    __tablename__ = "notify_channels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    channel_type: Mapped[str] = mapped_column(String(32), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    encrypted_config: Mapped[str] = mapped_column(Text, default="{}")
    topics_json: Mapped[str] = mapped_column(Text, default='["*"]')
    min_priority: Mapped[str] = mapped_column(String(8), default="P2")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class NotifyLog(Base):
    """推送历史与失败重试审计日志表。"""

    __tablename__ = "notify_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    channel_name: Mapped[str] = mapped_column(String(64), default="")
    channel_type: Mapped[str] = mapped_column(String(32), default="")
    topic: Mapped[str] = mapped_column(String(64), index=True)
    priority: Mapped[str] = mapped_column(String(8), default="P2")
    title: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(16), index=True)
    error_message: Mapped[str] = mapped_column(Text, default="")
    detail_json: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now, index=True)


WATCHLIST_GROUPS_SETTING_KEY = "watchlist_custom_groups"
PORTFOLIO_CAPITAL_KEY = "portfolio_total_capital"
COMPARE_GROUPS_KEY = "intraday_custom_compare_groups"


class SystemSetting(Base):
    """通用键值对系统设置表。"""

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class TradeJournalEntry(Base):
    """个人交易日志与错题本复盘表（FR-12 / OPT-21）。"""

    __tablename__ = "trade_journal_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True, default="")
    name: Mapped[str] = mapped_column(String(64), default="")
    direction: Mapped[str] = mapped_column(String(16), default="observe")
    entry_pattern: Mapped[str] = mapped_column(String(48), default="")
    market_stage: Mapped[str] = mapped_column(String(32), default="")
    mistake_tag: Mapped[str] = mapped_column(String(64), default="")
    pnl_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    reflection: Mapped[str] = mapped_column(Text, default="")
    next_plan: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class DailyReviewSnapshot(Base):
    """每日自动化复盘快照与个人复盘笔记表（支持历史任意交易日回放，OPT-21）。"""

    __tablename__ = "daily_review_snapshots"

    trade_date: Mapped[str] = mapped_column(String(16), primary_key=True)
    summary_json: Mapped[str] = mapped_column(Text, default="{}")
    watch_pool_json: Mapped[str] = mapped_column(Text, default="[]")
    user_note: Mapped[str] = mapped_column(Text, default="")
    ai_summary: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class NewsArticle(Base):
    """消息面与舆情催化剂聚合表（FR-08 / OPT-22）。"""

    __tablename__ = "news_articles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    content_hash: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    source: Mapped[str] = mapped_column(String(32), default="财联社电报", index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    importance: Mapped[str] = mapped_column(String(4), default="B", index=True)
    sentiment: Mapped[str] = mapped_column(String(16), default="neutral", index=True)
    sentiment_score: Mapped[float] = mapped_column(Float, default=0.0)
    symbols_json: Mapped[str] = mapped_column(Text, default="[]")
    themes_json: Mapped[str] = mapped_column(Text, default="[]")
    published_at: Mapped[str] = mapped_column(String(32), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class CustomStrategy(Base):
    """用户自定义可视化条件选股策略表（FR-13，含来源标识、自然语言原文与回测绩效快照）。"""

    __tablename__ = "custom_strategies"

    strategy_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(32), default="自定义策略")
    description: Mapped[str] = mapped_column(Text, default="")
    dsl_json: Mapped[str] = mapped_column(Text, default="{}")
    origin: Mapped[str] = mapped_column(String(24), default="manual")  # manual / nl_screener / ai_assistant
    nl_prompt: Mapped[str] = mapped_column(Text, default="")
    backtest_summary_json: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class LimitUpDailyRecord(Base):
    """每日真实涨停/炸板/跌停历史固化表（OPT-05 / OPT-11，用于零前视偏差核算真晋级率与昨涨停溢价）。"""

    __tablename__ = "limit_up_daily_records"
    __table_args__ = (
        UniqueConstraint("trade_date", "symbol", "pool_type", name="uq_lu_daily_date_sym_pool"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    theme: Mapped[str] = mapped_column(String(64), default="")
    pool_type: Mapped[str] = mapped_column(String(16), index=True)  # limit_up / broken / limit_down
    continuous_boards: Mapped[int] = mapped_column(Integer, default=1)
    first_seal_time: Mapped[str] = mapped_column(String(16), default="09:30:00")
    last_seal_time: Mapped[str] = mapped_column(String(16), default="")
    broken_count: Mapped[int] = mapped_column(Integer, default=0)
    board_type: Mapped[str] = mapped_column(String(24), default="")
    limit_up_reason: Mapped[str] = mapped_column(String(200), default="")
    circ_mv: Mapped[float] = mapped_column(Float, default=0.0)
    seal_amount: Mapped[float] = mapped_column(Float, default=0.0)
    price: Mapped[float] = mapped_column(Float, default=0.0)
    pct_chg: Mapped[float] = mapped_column(Float, default=0.0)
    turnover_rate: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    dev_10d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    dev_30d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class NationalTeamHolding(Base):
    """国家队季报公开披露十大流通股东/基金持仓穿透表（OPT-04）。"""

    __tablename__ = "national_team_holdings"
    __table_args__ = (
        UniqueConstraint("symbol", "report_period", "holder_name", name="uq_nt_sym_period_holder"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    report_period: Mapped[str] = mapped_column(String(24), index=True)
    announce_date: Mapped[str] = mapped_column(String(16), default="")
    holder_name: Mapped[str] = mapped_column(String(128))
    holder_category: Mapped[str] = mapped_column(String(32), index=True)
    holding_shares: Mapped[float] = mapped_column(Float, default=0.0)
    holding_ratio_pct: Mapped[float] = mapped_column(Float, default=0.0)
    est_market_value_yi: Mapped[float] = mapped_column(Float, default=0.0)
    change_type: Mapped[str] = mapped_column(String(24), default="不变")
    change_desc: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class CorporateAnnouncement(Base):
    """巨潮资讯（CNINFO）正式上市公司公告与排雷标记表（OPT-15）。"""

    __tablename__ = "corporate_announcements"

    ann_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    title: Mapped[str] = mapped_column(String(300))
    category: Mapped[str] = mapped_column(String(32), default="常规公告", index=True)
    risk_level: Mapped[str] = mapped_column(String(12), default="green", index=True)  # red / yellow / green
    publish_date: Mapped[str] = mapped_column(String(24), index=True)
    url: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class PortfolioPosition(Base):
    """本地隐私优先模拟持仓与风控纪律账本（OPT-18，绝不连接实盘交易）。"""

    __tablename__ = "portfolio_positions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    theme: Mapped[str] = mapped_column(String(64), default="")
    shares: Mapped[int] = mapped_column(Integer, default=0)
    avg_cost: Mapped[float] = mapped_column(Float, default=0.0)
    stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    thesis: Mapped[str] = mapped_column(String(255), default="")
    opened_at: Mapped[str] = mapped_column(String(16), default="")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class AiResearchReport(Base):
    """AI 多智能体对抗辩论研报归档与 T+N 胜率追踪表（OPT-22）。"""

    __tablename__ = "ai_research_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    base_price: Mapped[float] = mapped_column(Float, default=0.0)
    verdict: Mapped[str] = mapped_column(String(64), default="")
    engine_mode: Mapped[str] = mapped_column(String(16), default="quant")
    dossier_json: Mapped[str] = mapped_column(Text, default="{}")
    report_md: Mapped[str] = mapped_column(Text, default="")
    ret_t3: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t5: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t10: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now, index=True)


class GlobalMacroICReport(Base):
    """华尔街全球宏观 AI 投委会（Macro IC）策略书归档表（Phase 3）。"""

    __tablename__ = "global_macro_ic_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    as_of: Mapped[str] = mapped_column(String(32), index=True)
    focus_question: Mapped[str] = mapped_column(String(512), default="")
    verdict: Mapped[str] = mapped_column(String(96), default="")
    stance: Mapped[str] = mapped_column(String(24), default="neutral")
    confidence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    engine_mode: Mapped[str] = mapped_column(String(24), default="quant")
    data_mode: Mapped[str] = mapped_column(String(32), default="")
    quadrant_label: Mapped[str] = mapped_column(String(96), default="")
    open_rai_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_temperature: Mapped[float | None] = mapped_column(Float, nullable=True)
    report_md: Mapped[str] = mapped_column(Text, default="")
    nodes_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now, index=True)


class IntradaySignalLog(Base):
    """盘中策略实时信号持久化与次日 T+1 兑现胜率追踪表（STRAT-01 ~ STRAT-07）。"""

    __tablename__ = "intraday_signal_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    signal_id: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    strategy_id: Mapped[str] = mapped_column(String(40), index=True)
    strategy_name: Mapped[str] = mapped_column(String(64), default="")
    sub_tag: Mapped[str] = mapped_column(String(48), default="")
    triggered_at: Mapped[str] = mapped_column(String(16), default="")
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    theme: Mapped[str] = mapped_column(String(64), default="")
    trigger_price: Mapped[float] = mapped_column(Float, default=0.0)
    vwap: Mapped[float] = mapped_column(Float, default=0.0)
    dist_vwap_pct: Mapped[float] = mapped_column(Float, default=0.0)
    confidence_score: Mapped[float] = mapped_column(Float, default=0.0)
    entry_zone: Mapped[str] = mapped_column(String(120), default="")
    stop_loss_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_rule: Mapped[str] = mapped_column(String(255), default="")
    reasons_json: Mapped[str] = mapped_column(Text, default="[]")
    t1_open_ret_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    t1_high_ret_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    t1_close_ret_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    t1_calculation_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class SecurityConcept(Base):
    """个股与核心细分题材/概念多对多映射表（OPT-23，剔除宽泛噪音标签）。"""

    __tablename__ = "security_concepts"

    symbol: Mapped[str] = mapped_column(String(16), primary_key=True)
    concept_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    concept_name: Mapped[str] = mapped_column(String(64), index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class AlertRule(Base):
    """用户自定义与内置盘中动态结构预警规则及 30 分钟冷却状态表（OPT-26）。"""

    __tablename__ = "alert_rules"
    __table_args__ = (UniqueConstraint("symbol", "rule_type", name="uq_alert_rule_symbol_type"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True, default="*")
    rule_type: Mapped[str] = mapped_column(String(48), index=True)
    threshold: Mapped[float] = mapped_column(Float, default=0.0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=30)
    last_triggered_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    note: Mapped[str] = mapped_column(String(256), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class TradeExecution(Base):
    """本地模拟分批买卖/加减仓/做T成交流水表（V4 净值曲线与 MAE/MFE 行为诊断底座）。"""

    __tablename__ = "trade_executions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    side: Mapped[str] = mapped_column(String(16), index=True)  # buy / sell / t_buy / t_sell
    price: Mapped[float] = mapped_column(Float, default=0.0)
    shares: Mapped[int] = mapped_column(Integer, default=0)
    fee_yuan: Mapped[float] = mapped_column(Float, default=0.0)
    strategy_tag: Mapped[str] = mapped_column(String(64), default="常规交易")
    market_stage: Mapped[str] = mapped_column(String(32), default="")
    thesis: Mapped[str] = mapped_column(String(255), default="")
    cost_basis_before: Mapped[float | None] = mapped_column(Float, nullable=True)
    initial_stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    realized_pnl_yuan: Mapped[float | None] = mapped_column(Float, nullable=True)
    realized_pnl_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now, index=True)


class LhbSeatDetail(Base):
    """龙虎榜个股买卖前五营业部真实席位明细与游资/机构/量化/拉萨画像表。"""

    __tablename__ = "lhb_seat_details"
    __table_args__ = (
        UniqueConstraint("trade_date", "symbol", "side", "rank", name="uq_lhb_seat_date_sym_side_rank"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    side: Mapped[str] = mapped_column(String(8), index=True)  # buy / sell
    rank: Mapped[int] = mapped_column(Integer, default=1)
    branch_name: Mapped[str] = mapped_column(String(160), default="")
    source: Mapped[str] = mapped_column(String(64), default="")
    explanation: Mapped[str] = mapped_column(String(512), default="")
    is_3day_list: Mapped[bool] = mapped_column(Boolean, default=False)
    seat_category: Mapped[str] = mapped_column(String(32), default="normal_branch", index=True)
    seat_label: Mapped[str] = mapped_column(String(64), default="")
    buy_amount: Mapped[float] = mapped_column(Float, default=0.0)
    sell_amount: Mapped[float] = mapped_column(Float, default=0.0)
    net_amount: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class LhbBranchStat(Base):
    """动态龙虎榜活跃营业部近一月/近三月真实交易统计与买后胜率库（数据驱动画像，永不写死过时）。"""

    __tablename__ = "lhb_branch_stats"

    branch_name: Mapped[str] = mapped_column(String(160), primary_key=True)
    stat_period: Mapped[str] = mapped_column(String(16), default="近一月")
    buy_count: Mapped[int] = mapped_column(Integer, default=0)
    sell_count: Mapped[int] = mapped_column(Integer, default=0)
    total_buy_yi: Mapped[float] = mapped_column(Float, default=0.0)
    total_sell_yi: Mapped[float] = mapped_column(Float, default=0.0)
    avg_buy_wan: Mapped[float] = mapped_column(Float, default=0.0)
    win_rate_1d: Mapped[float | None] = mapped_column(Float, nullable=True)
    win_rate_3d: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_ret_3d: Mapped[float | None] = mapped_column(Float, nullable=True)
    style_inferred: Mapped[str] = mapped_column(String(48), default="")
    source: Mapped[str] = mapped_column(String(32), default="eastmoney")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now, index=True)


class LhbBranchLabel(Base):
    """用户可在线维护的龙虎榜席位标签映射表（支持实时追踪新晋游资/换马甲/量化席位，替代源码硬编码）。"""

    __tablename__ = "lhb_branch_labels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    branch_keyword: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    seat_category: Mapped[str] = mapped_column(String(32), default="locked_hot_money", index=True)
    seat_label: Mapped[str] = mapped_column(String(64), default="")
    note: Mapped[str] = mapped_column(String(200), default="")
    source: Mapped[str] = mapped_column(String(16), default="user")  # seed / user / agent
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class PolicyVersion(Base):
    """可演化策略参数/规则/Text-Policy 的不可变版本树（Git-like 策略版本管理）。"""

    __tablename__ = "policy_versions"

    version_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    domain: Mapped[str] = mapped_column(String(64), index=True)
    regime: Mapped[str] = mapped_column(String(32), default="ALL", index=True)
    parent_version_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(24), default="archived", index=True
    )  # active / canary / shadow / archived / rolled_back
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    diff_json: Mapped[str] = mapped_column(Text, default="{}")
    metrics_json: Mapped[str] = mapped_column(Text, default="{}")
    created_by: Mapped[str] = mapped_column(String(32), default="system")  # system / agent / user / watchdog
    reason: Mapped[str] = mapped_column(String(300), default="")
    proposal_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    activated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    canary_until_date: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now, index=True)


class EvolutionProposal(Base):
    """AI 自治进化与策略调优提案全生命周期治理表（四关验证门禁状态机）。"""

    __tablename__ = "evolution_proposals"

    proposal_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    trigger_source: Mapped[str] = mapped_column(
        String(32), default="manual", index=True
    )  # fast_drift / slow_schedule / lhb_ecology / copilot / manual
    domain: Mapped[str] = mapped_column(String(64), index=True)
    regime: Mapped[str] = mapped_column(String(32), default="ALL", index=True)
    tier: Mapped[str] = mapped_column(String(8), default="L1", index=True)  # L1 / L2 / L3
    risk_level: Mapped[str] = mapped_column(String(16), default="medium")  # low / medium / high
    title: Mapped[str] = mapped_column(String(200), default="")
    diagnosis_md: Mapped[str] = mapped_column(Text, default="")
    candidate_patch_json: Mapped[str] = mapped_column(Text, default="{}")
    guardrail_report_json: Mapped[str] = mapped_column(Text, default="{}")
    backtest_evidence_json: Mapped[str] = mapped_column(Text, default="{}")
    shadow_metrics_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(
        String(24), default="draft", index=True
    )  # draft / backtesting / shadow_running / awaiting_approval / canary_active / stable_active / rejected / rolled_back
    shadow_start_date: Mapped[str | None] = mapped_column(String(16), nullable=True)
    shadow_target_days: Mapped[int] = mapped_column(Integer, default=5)
    activated_version_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_feedback: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class ShadowEvaluationLog(Base):
    """Shadow Mode 影子双轨赛马逐信号评估账本（Champion vs Shadow）。"""

    __tablename__ = "shadow_evaluation_logs"
    __table_args__ = (
        UniqueConstraint(
            "proposal_id",
            "trade_date",
            "track",
            "strategy_id",
            "symbol",
            name="uq_shadow_eval_prop_date_track_strat_sym",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    proposal_id: Mapped[str] = mapped_column(String(64), index=True)
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    track: Mapped[str] = mapped_column(String(16), index=True)  # champion / shadow
    strategy_id: Mapped[str] = mapped_column(String(48), index=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    trigger_price: Mapped[float] = mapped_column(Float, default=0.0)
    confidence_score: Mapped[float] = mapped_column(Float, default=0.0)
    t1_open_ret_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    t1_high_ret_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    t1_close_ret_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class EvolutionAuditEvent(Base):
    """自进化系统全链路不可篡改审计事件流。"""

    __tablename__ = "evolution_audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor: Mapped[str] = mapped_column(String(32), default="system", index=True)
    action_type: Mapped[str] = mapped_column(String(48), index=True)
    domain: Mapped[str] = mapped_column(String(64), default="", index=True)
    regime: Mapped[str] = mapped_column(String(32), default="ALL")
    from_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    to_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    proposal_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    summary: Mapped[str] = mapped_column(String(360), default="")
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now, index=True)


class DailyBattlePlanItem(Base):
    """盘前/盘中可交互作战计划单（支持竞价条件、买卖锚点、失效规则与盘中状态自动流转）。"""

    __tablename__ = "daily_battle_plan_items"
    __table_args__ = (
        UniqueConstraint("trade_date", "symbol", name="uq_battle_plan_date_symbol"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    theme: Mapped[str] = mapped_column(String(64), default="")
    role: Mapped[str] = mapped_column(String(32), default="核心前排")
    auction_open_min_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    auction_open_max_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    auction_min_amount_wan: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_trigger: Mapped[str] = mapped_column(String(160), default="")
    entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    position_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    invalidation_rule: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class SymbolBlacklistItem(Base):
    """超短线全局屏蔽/拉黑池（屏蔽老庄杀猪盘、突发减持雷或当日噪音标的）。"""

    __tablename__ = "symbol_blacklist_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    reason: Mapped[str] = mapped_column(String(200), default="")
    expires_date: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class IntradaySignalAction(Base):
    """盘中策略信号人工处置状态表（忽略 / 已上车 / 追踪观察）。"""

    __tablename__ = "intraday_signal_actions"
    __table_args__ = (
        UniqueConstraint("trade_date", "signal_id", name="uq_intraday_sig_act_date_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    signal_id: Mapped[str] = mapped_column(String(80), index=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    action: Mapped[str] = mapped_column(String(24), default="watching")  # ignored / entered / watching
    note: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class DecisionSignalRecord(Base):
    """全系统推荐买卖点统一决策台账与深度复盘错因归因表（v4.1）。

    汇聚盘中策略、交易作战卡、四维卖点教练、左右侧买卖点、盘前作战计划与 AI 辩论决策，
    记录「当时为何提示买卖点」的完整上下文，盘后自动回填 T+1/T+3/T+5 走势、MFE/MAE、
    同期大盘超额 Alpha 与 7 类深度错因归因，供复盘工作台与反滞后进化时机门控消费。
    """

    __tablename__ = "decision_signal_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    decision_id: Mapped[str] = mapped_column(String(96), unique=True, index=True)
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    triggered_at: Mapped[str] = mapped_column(String(24), default="")
    source_engine: Mapped[str] = mapped_column(String(32), index=True)
    strategy_code: Mapped[str] = mapped_column(String(48), index=True)
    strategy_name: Mapped[str] = mapped_column(String(80), default="")
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    theme: Mapped[str] = mapped_column(String(64), default="")
    direction: Mapped[str] = mapped_column(String(16), default="buy", index=True)  # buy / sell / t0
    verdict_label: Mapped[str] = mapped_column(String(120), default="")
    confidence_score: Mapped[float] = mapped_column(Float, default=60.0)
    ref_price: Mapped[float] = mapped_column(Float, default=0.0)
    entry_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_loss_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    regime_at_trigger: Mapped[str] = mapped_column(String(24), default="ALL", index=True)
    policy_version_id: Mapped[str] = mapped_column(String(64), default="")
    reasons_json: Mapped[str] = mapped_column(Text, default="[]")
    context_snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    # 真实行情走势回填（全量源自 DuckDB 真实日线，绝不伪造）
    ret_t1_open: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t1_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t1_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t1_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t3_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t5_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    mfe_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mae_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    hit_stop_loss: Mapped[bool] = mapped_column(Boolean, default=False)
    hit_target: Mapped[bool] = mapped_column(Boolean, default=False)
    stop_then_rebound: Mapped[bool] = mapped_column(Boolean, default=False)
    index_ret_t1: Mapped[float | None] = mapped_column(Float, nullable=True)
    index_ret_t3: Mapped[float | None] = mapped_column(Float, nullable=True)
    excess_alpha_t1: Mapped[float | None] = mapped_column(Float, nullable=True)
    excess_alpha_t3: Mapped[float | None] = mapped_column(Float, nullable=True)
    outcome_status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    # 深度错因复盘归因
    root_cause_code: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    root_cause_label: Mapped[str] = mapped_column(String(80), default="")
    is_structural_flaw: Mapped[bool] = mapped_column(Boolean, default=False)
    postmortem_md: Mapped[str] = mapped_column(Text, default="")
    eval_horizon_days: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)


class ActionDraft(Base):
    """确认、业务变更与结果同事务持久化，重试只返回原结果。"""

    __tablename__ = "action_drafts"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner: Mapped[str] = mapped_column(String(64), index=True)
    operation: Mapped[str] = mapped_column(String(96))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    expires: Mapped[int] = mapped_column(Integer)
    arguments: Mapped[str] = mapped_column(Text)
    preview: Mapped[str] = mapped_column(Text)
    result: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utc_now, onupdate=_utc_now)


class OperationJob(Base):
    """每次提交有唯一回执，进程崩溃后的运行中任务须人工核实。"""

    __tablename__ = "operation_jobs"
    __table_args__ = (UniqueConstraint("owner", "submission"),)
    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    owner: Mapped[str] = mapped_column(String(64), index=True)
    submission: Mapped[str] = mapped_column(String(96))
    submitted_ns: Mapped[int] = mapped_column(BigInteger, index=True)
    evidence: Mapped[str] = mapped_column(String(64))
    operation: Mapped[str] = mapped_column(String(96))
    version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(20), index=True, default="queued")
    arguments: Mapped[str] = mapped_column(Text)
    result: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(String(256), default="")
    created: Mapped[int] = mapped_column(Integer)
    started: Mapped[int | None] = mapped_column(Integer)
    finished: Mapped[int | None] = mapped_column(Integer)


class OperationEvent(Base):
    """与业务事务同提交的审计记录，供断线后的页面补读刷新范围。"""

    __tablename__ = "operation_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner: Mapped[str] = mapped_column(String(64), index=True)
    operation: Mapped[str] = mapped_column(String(96))
    ref: Mapped[str] = mapped_column(String(96))
    transition: Mapped[str] = mapped_column(String(32))
    invalidates: Mapped[str] = mapped_column(Text)
    created: Mapped[int] = mapped_column(Integer)
