"""数据源适配器统一抽象契约与标准领域 DTO。

所有内置及外部扩展的数据源插件均需继承 BaseDataProvider，
声明所支持的能力矩阵 (capabilities) 与优先级 (priority)，即可自动接入 DataRouter 熔断降级体系。
"""

from __future__ import annotations

import math
from datetime import date, datetime, time
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.calendar import CN_TZ
from app.core.symbol import MarketBoard, NormalizedSymbol, daily_turnover_final_time


class DataCapability(StrEnum):
    """数据源能力标识枚举（支持跨 Phase 持续扩展）。"""

    INTRADAY_TICKS = "intraday_ticks"  # 最新成交明细，不等同于逐单委托
    SPOT_QUOTE = "spot_quote"          # 实时盘口快照（含五档盘口）
    CLOSE_DISCLOSURE = "close_disclosure"  # 交易所盘后披露，独立于实时盘口的可用性
    DAILY_BAR = "daily_bar"            # 个股/ETF 日 K 线
    INDEX_DAILY_BAR = "index_daily_bar"  # 指数日 K 线
    PERIOD_BAR = "period_bar"          # 分时(VWAP)/分钟/周/月多周期 K 线（OPT-13）
    HISTORICAL_MINUTES = "historical_minutes"  # 指定交易日的分时归档
    SECURITY_LIST = "security_list"    # 全市场证券代码目录
    AUCTION = "auction"                # 集合竞价快照与机会
    ANOMALY = "anomaly"                # 盘中异动流
    LIMIT_UP_POOL = "limit_up_pool"    # 涨停/炸板/跌停池
    CAPITAL_FLOW = "capital_flow"      # 主力资金流向
    DRAGON_TIGER = "dragon_tiger"      # 龙虎榜与游资机构
    ETF_SHARE = "etf_share"            # 交易所宽基 ETF 份额
    TOP10_HOLDERS = "top10_holders"    # 十大流通股东/国家队持仓
    NEWS = "news"                      # 7x24 财讯快讯与公告


class OrderBookLevel(BaseModel):
    """五档微观盘口单档挂单（价格 + 挂单手数）。"""

    price: float
    volume_lots: float


def is_call_auction_unmatched_book(
    *,
    raw_price: float,
    bids: list[OrderBookLevel],
    asks: list[OrderBookLevel],
    exchange_timestamp: datetime | None,
) -> bool:
    """判断五档盘口是否处于集合竞价未匹配量揭示态（兼容虚拟成交价已填入 raw_price 的场景）。

    交易所 L1 集合竞价（09:15-09:25 / 14:57-15:00）在二档以「价=0、量>0」编码未匹配量，
    且二至五档不存在有效报价（len(bids) <= 1 且 len(asks) <= 1）。
    实盘中腾讯等数据源在竞价期可能直接将虚拟撮合价写入 raw_price（>0），故需综合判定：
    1. raw_price <= 0（经典未撮合态）；
    2. 买一价 == 卖一价 > 0（虚拟撮合锁价结构，连续竞价盘口不会出现）；
    3. 行情时间戳处于集合竞价窗口（09:15:00-09:25:00 或 14:57:00-15:00:00）。
    """
    if len(bids) > 1 or len(asks) > 1:
        return False
    if raw_price <= 0:
        return True
    if (
        len(bids) == 1
        and len(asks) == 1
        and bids[0].price > 0
        and abs(bids[0].price - asks[0].price) < 1e-6
    ):
        return True
    if exchange_timestamp is not None:
        local_t = (
            exchange_timestamp.astimezone(CN_TZ).time()
            if exchange_timestamp.tzinfo
            else exchange_timestamp.time()
        )
        if (time(9, 15) <= local_t < time(9, 25)) or (time(14, 57) <= local_t < time(15, 0)):
            return True
    return False


class Turnover(BaseModel):
    """同一来源、同一交易方式的原始成交量额。披露精度按单条源记录计。"""

    volume: float = Field(
        ge=0, allow_inf_nan=False,
        description="披露的成交量（股）。有成交额但数量取整为零时，实际量小于 volume_step。",
    )
    amount: float = Field(ge=0, allow_inf_nan=False, description="成交额（元）")
    volume_step: float = Field(gt=0, allow_inf_nan=False, description="原始量的最小披露单位（股）")
    amount_step: float = Field(gt=0, allow_inf_nan=False, description="原始额的最小披露单位（元）")
    source: str = Field(min_length=1)


class EquityTurnover(Turnover):
    """单日单项汇总，不提供成交笔数。"""

    symbol: str
    trade_date: date
    segment: Literal["auction", "after_hours", "block", "daily_total"] = Field(
        description="竞价、盘后定价、大宗、已含各分项的全天合计。仅返回实际披露的项目，不得与合计重复相加。",
    )
    close: float | None = Field(default=None, gt=0, allow_inf_nan=False, description="原始披露有收盘价时用于同价核验")


class TurnoverRecord(EquityTurnover):
    """来源行数仅供内部累计披露误差，不能当作成交笔数对外提供。"""

    records: int = Field(default=1, ge=1, description="汇总的原始记录数，不代表实际成交笔数")


def fixed_price_turnover(
    symbol: NormalizedSymbol, stamp: datetime | None, price: float, *,
    volume: object, amount: object, source: str, volume_step: int, amount_step: float,
) -> Turnover | None:
    """仅接收源端单列的盘后定价量额。以收盘价检查单位和精度，绝不反推缺失值。"""
    if (
        not stamp or not stamp.tzinfo or not math.isfinite(price) or price <= 0
        or not symbol.is_a_share or symbol.board == MarketBoard.BSE
        or stamp.astimezone(CN_TZ).time() < time(15, 5)
        or daily_turnover_final_time(symbol.standard, stamp.astimezone(CN_TZ).date()) <= time(15)
    ):
        return None
    try:
        record = Turnover(
            volume=volume, amount=amount, source=source, volume_step=volume_step, amount_step=amount_step,
        )
    except ValueError:
        return None
    if not record.volume.is_integer() or (record.volume > 0 and record.amount == 0):
        return None
    # 不足半手也可能按 0 手披露，不能丢弃仍在精度范围内的真实金额。
    if record.volume == 0 and record.amount > 0 and volume_step == 1:
        return None
    tolerance = volume_step / 2 * price if volume_step > 1 else 0.0
    if abs(record.volume * price - record.amount) > tolerance + amount_step / 2 + 1e-6:
        return None
    return record


class QuoteSnapshot(BaseModel):
    """标准实时行情快照模型（OPT-14 扩展五档微观盘口、内外盘与委比）。"""

    symbol: str
    name: str
    price: float
    prev_close: float
    open: float = 0.0
    high: float = 0.0
    low: float = 0.0
    change: float = 0.0
    pct_chg: float = 0.0
    volume: float = 0.0        # 成交量（股）
    amount: float = 0.0        # 成交额（元）
    turnover_rate: float | None = None
    volume_ratio: float | None = None
    pe_ttm: float | None = None
    pb: float | None = None
    total_mv: float | None = None     # 总市值（亿元）
    circ_mv: float | None = None      # 流通市值（亿元）
    bid1_price: float | None = None
    ask1_price: float | None = None
    outer_vol: float | None = None    # 外盘主动买（手）
    inner_vol: float | None = None    # 内盘主动卖（手）
    committee_ratio: float | None = None  # 五档委比 (%)
    up_limit: float | None = None     # 上游原生涨停价（可选）
    down_limit: float | None = None   # 上游原生跌停价（可选）
    auction_unmatched_bid_lots: float | None = None  # 集合竞价未匹配买量（手）
    auction_unmatched_ask_lots: float | None = None  # 集合竞价未匹配卖量（手）
    has_orderbook: bool = False       # 是否真实包含五档盘口挂单量（区分无盘口源，防跨源假炸板警报）
    bids: list[OrderBookLevel] = Field(default_factory=list)
    asks: list[OrderBookLevel] = Field(default_factory=list)
    source: str = ""
    updated_at: datetime = Field(default_factory=lambda: datetime.now(CN_TZ))
    # 上游明确返回的行情时刻（不接受抓取时间或推算交易时刻作为收盘凭证）。
    exchange_timestamp: datetime | None = None

    turnover_scope: Literal["auction_only", "daily_total"] | None = Field(
        default=None, description="volume/amount 口径。auction_only 仅竞价，daily_total 已含盘后，空值表示未核定。",
    )
    volume_step: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    amount_step: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    after_hours: Turnover | None = Field(default=None, description="单列盘后定价成交，缺失不代表零成交")

    # 交易所全板量额的发布时间，不能覆盖或代替原始证券行情时刻。
    turnover_published_at: datetime | None = None

    @property
    def has_trade_data(self) -> bool:
        """量或额任一为正即有成交证据，两者都缺失或非正时不能推断停牌。"""
        return self.volume > 0 or self.amount > 0

    def has_closing_price_for(self, trade_date: date) -> bool:
        ts = self.exchange_timestamp
        if ts is None or ts.tzinfo is None:
            return False
        ts = ts.astimezone(CN_TZ)
        return ts.date() == trade_date and ts.time() >= time(15, 0)

    def needs_turnover_check(self, trade_date: date) -> bool:
        return (
            self.turnover_scope == "auction_only" and self.has_closing_price_for(trade_date)
            and not self.is_final_for(trade_date)
        )

    def is_final_for(self, trade_date: date) -> bool:
        """检查能否归档到行情日线。沪深日线沿用竞价口径，北交所日线含大宗。"""
        if not self.has_closing_price_for(trade_date):
            return False
        if self.turnover_scope == "auction_only" and self.symbol.endswith(".BJ"):
            return False
        ts = self.turnover_published_at or self.exchange_timestamp
        if ts is None or ts.tzinfo is None:
            return False
        ts = ts.astimezone(CN_TZ)
        try:
            return ts.date() == trade_date and ts.time() >= daily_turnover_final_time(self.symbol, trade_date)
        except ValueError:
            return False


class IntradayTick(BaseModel):
    """分笔行情可能合并多笔交易。数量按源端的手数精度披露。"""

    time: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d$")
    price: float = Field(gt=0, allow_inf_nan=False)
    volume_lots: float = Field(ge=0, allow_inf_nan=False, description="成交手数，零值可能是零股取整")
    amount: float | None = Field(gt=0, allow_inf_nan=False, description="原始成交额（元），未披露时为空")
    side: Literal["B", "S", "N"]
    is_after_hours: bool = Field(description="仅表示在收盘撮合后报出，不代表任何特定交易方式")
    is_large: bool | None
    is_super_large: bool | None


class IntradayTape(BaseModel):
    """同一证券的一批连续分笔。缺交易日的来源不能补写正式成交金额。"""

    symbol: str
    trade_date: date | None
    items: list[IntradayTick]


class DailyBar(BaseModel):
    """标准日 K 线数据模型。"""

    symbol: str
    trade_date: date
    open: float
    high: float
    low: float
    close: float
    volume: float
    amount: float | None = None  # 元，未知时缺失而非价格乘成交量的估算
    pct_chg: float | None = None
    turnover_rate: float | None = None
    adj_factor: float = 1.0


class SecurityInfo(BaseModel):
    """证券基础元数据模型。"""

    symbol: str
    code: str
    name: str
    exchange: str
    board: str = "main"
    industry: str = ""
    is_st: bool = False
    is_index: bool = False
    # 仅由通过完整性校验的在市目录填充。历史证券字典不能解除退市或在市限制。
    listing_source: str | None = None
    listed_on: date | None = None


class ProviderUnsupportedError(NotImplementedError):
    """当前数据源不支持特定标的品种或复权参数时抛出（路由器将静默移交下一候选源，不计入故障熔断）。"""


class BaseDataProvider:
    """零付费数据源适配器基类（按能力矩阵声明并按需覆写对应异步方法）。"""

    provider_id: str = "base"
    display_name: str = "Base Provider"
    short_name: str = ""
    description: str = ""
    # 优先级数值越小优先级越高（例如：扶摇=10，腾讯直连=20，AKShare=30，Baostock=40）
    priority: int = 50
    # 整板扫描与普通快照能力分开声明，供 MCP 与设置页读取。
    scan_markets: tuple[str, ...] = ()
    # 旧插件未声明时保留试探调用。0 表示只参与普通快照，禁止整板路由。
    scan_limit: int | None = None
    # 未声明的插件仍按实际返回的时间戳验证归档资格。
    has_exchange_time: bool | None = None
    # 可独立核验交易所收盘行情的市场，不能据此推断单只证券的成交时间。
    settled_turnover_markets: tuple[str, ...] = ()
    # 提供逐股、逐分成交数据的市场，仅用于盘后精度核验。
    precise_turnover_markets: tuple[str, ...] = ()
    disclosure_market: str = ""
    listing_market: str = ""
    includes_inactive_securities: bool = False
    # 指数日线原始成交量的最小单位（股），供交叉核验时判断精度。
    index_volume_step: int = 1
    # 直接由交易所发布日线的标的范围。收盘快照还必须带有可核验的交易所时刻。
    published_indices: frozenset[str] = frozenset()
    # 非交易所的历史补充数据，不能替换已有完整量额的日线。
    supplemental_indices: frozenset[str] = frozenset()
    # 指数成交额的披露精度（元），避免以按亿元取整的小数覆盖精确值。
    index_amount_step: int = 1
    capabilities: set[DataCapability] = set()
    requires_api_key: bool = False
    api_key_placeholder: str = ""
    api_key_hint: str = ""
    # 仅用于上游明确拒绝整个账号访问的情况。网络故障仍走按能力自动恢复的熔断器。
    access_denied_reason: str = ""

    def get_api_key(self) -> str:
        """返回当前适配器已挂载的 API Key（仅供服务端脱敏展示与状态判定，绝不直接外泄明文）。"""
        return str(getattr(self, "_api_key", "") or "").strip()

    def is_available(self) -> bool:
        """检查当前适配器是否具备运行条件（如是否已配置免费 API Key）。"""
        return True

    def configure(self, config: dict[str, Any]) -> None:
        """运行时热更新适配器配置（例如保存扶摇 API Key 后立即生效）。"""

    async def fetch_settled_turnovers(self, symbols: list[str], trade_date: date) -> list[QuoteSnapshot]:
        """返回交易所已发布的收盘行情，仅供同日同价核对。"""
        raise ProviderUnsupportedError("本源不提供独立核验的收盘成交量额")

    async def fetch_close_disclosure(self, trade_date: date) -> list[TurnoverRecord]:
        """交易所盘后单独披露的分项或全天数据，不能反向替代日线。"""
        raise ProviderUnsupportedError("本源不提供交易所盘后披露")

    async def fetch_intraday_ticks(self, symbol: str, limit: int) -> IntradayTape:
        """取单批最新成交，按时间倒序。"""
        raise ProviderUnsupportedError("本源不支持分笔成交")

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        """批量获取实时行情快照。"""
        raise NotImplementedError

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[DailyBar]:
        """获取指定标的的历史日 K 线（支持 qfq 前复权 / hfq 后复权 / none 不复权）。"""
        raise NotImplementedError

    async def fetch_daily_bars_batch(
        self,
        symbols: list[str],
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> dict[str, list[DailyBar]]:
        """批量获取多只标的在同一时间窗口的历史日 K 线（可选能力，原生支持批量接口的数据源覆写）。"""
        raise NotImplementedError

    async def fetch_period_bars(
        self,
        symbol: str,
        period: str = "5m",
        count: int = 240,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[dict[str, Any]]:
        """获取分时(1m含VWAP)或分钟/周/月多周期 K 线（OPT-13）。"""
        raise NotImplementedError

    async def fetch_historical_minutes(
        self, symbol: str, trade_date: date, *, is_index: bool = False
    ) -> list[dict[str, Any]]:
        """按指定日期获取历史分时，缺失时不使用其他交易日。"""
        raise NotImplementedError

    async def fetch_security_list(self) -> list[SecurityInfo]:
        """获取全市场 A 股证券列表。"""
        raise NotImplementedError

    async def close(self) -> None:
        """优雅释放底层连接池资源。"""
