"""数据源适配器统一抽象契约与标准领域 DTO。

所有内置及外部扩展的数据源插件均需继承 BaseDataProvider，
声明所支持的能力矩阵 (capabilities) 与优先级 (priority)，即可自动接入 DataRouter 熔断降级体系。
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from app.core.calendar import CN_TZ
from app.core.symbol import daily_turnover_final_time


class DataCapability(StrEnum):
    """数据源能力标识枚举（支持跨 Phase 持续扩展）。"""

    SPOT_QUOTE = "spot_quote"          # 实时盘口快照（含五档盘口）
    DAILY_BAR = "daily_bar"            # 个股/ETF 日 K 线
    INDEX_DAILY_BAR = "index_daily_bar"  # 指数日 K 线
    PERIOD_BAR = "period_bar"          # 分时(VWAP)/分钟/周/月多周期 K 线（OPT-13）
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

    def is_final_for(self, trade_date: date) -> bool:
        ts = self.exchange_timestamp
        if ts is None or ts.tzinfo is None:
            return False
        local_ts = ts.astimezone(CN_TZ)
        if local_ts.date() != trade_date:
            return False
        try:
            return local_ts.time() >= daily_turnover_final_time(self.symbol, trade_date)
        except ValueError:
            return False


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
    capabilities: set[DataCapability] = set()
    requires_api_key: bool = False

    def is_available(self) -> bool:
        """检查当前适配器是否具备运行条件（如是否已配置免费 API Key）。"""
        return True

    def configure(self, config: dict[str, Any]) -> None:
        """运行时热更新适配器配置（例如保存扶摇 API Key 后立即生效）。"""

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

    async def fetch_security_list(self) -> list[SecurityInfo]:
        """获取全市场 A 股证券列表。"""
        raise NotImplementedError

    async def close(self) -> None:
        """优雅释放底层连接池资源。"""
