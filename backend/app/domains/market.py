"""直读已注册行情源的公开数据，按指定交易日核对结果，不触发本机同步或席位画像。"""

from datetime import date, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.core.calendar import latest_closed_trading_day, trading_calendar
from app.core.symbol import normalize_symbol
from app.operations import Domain, Input
from app.providers.base import DailyBar, QuoteSnapshot

domain = Domain("market")


class EquityPage(Input):
    exchange: Literal["SH", "SZ", "BJ"] | None = Field(
        None, description="沪、深、北交易所，省略时返回全部"
    )
    page: int = Field(1, ge=1, description="页码，从 1 开始")
    page_size: int = Field(100, ge=1, le=150, description="每页条数")

    def select(self, rows):
        # 按标准代码固定顺序，避免行情涨跌和上游分批返回顺序改变分页位置。
        suffix = f".{self.exchange}" if self.exchange else ""
        ordered = sorted(
            (row for row in rows if row.symbol.endswith(suffix)), key=lambda row: row.symbol
        )
        start = (self.page - 1) * self.page_size
        return len(ordered), ordered[start : start + self.page_size]


class Equity(BaseModel):
    symbol: str
    name: str
    exchange: str
    board: str
    industry: str
    is_st: bool


class EquityDirectory(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[Equity]


@domain.query(
    "equity_directory", "分页读取沪深北在市 A 股代码、简称、板块、行业及 ST 标记", publish_tool=True
)
async def equity_directory(ctx, args: EquityPage) -> EquityDirectory:
    directory = await ctx.universe_engine.get_equity_directory()
    if not directory:
        raise HTTPException(503, "在市证券目录暂不可用")
    total, rows = args.select(directory)
    return EquityDirectory(
        total=total,
        page=args.page,
        page_size=args.page_size,
        items=[Equity.model_validate(row, from_attributes=True) for row in rows],
    )


class EquitySnapshot(BaseModel):
    total: int
    page: int
    page_size: int
    source: str
    session: str
    items: list[QuoteSnapshot]


@domain.query(
    "equity_snapshot",
    "按代码分页读取全市场 A 股行情，返回可用报价总数，行情时刻见各条 exchange_timestamp",
    publish_tool=True,
)
async def equity_snapshot(ctx, args: EquityPage) -> EquitySnapshot:
    quotes, source = await ctx.universe_engine.get_market_snapshot()
    if not quotes:
        raise HTTPException(503, "全市场行情暂不可用")
    total, rows = args.select(quotes)
    return EquitySnapshot(
        total=total,
        page=args.page,
        page_size=args.page_size,
        source=source,
        session=trading_calendar.get_session().value,
        items=rows,
    )


class Security(Input):
    symbol: str = Field(
        min_length=6,
        max_length=16,
        examples=["600519.SH"],
        description="证券代码，指数请带交易所后缀",
    )


class DailyWindow(Security):
    start_date: date | None = Field(
        None, description="起始日，默认取截止日前 90 个自然日，区间不超过 3 年"
    )
    end_date: date | None = Field(None, description="截止日，默认最近已收盘交易日")
    adjust: Literal["qfq", "hfq", "none"] = Field(
        "qfq", description="前复权、后复权或不复权，指数始终不复权"
    )


class DailyHistory(BaseModel):
    symbol: str
    source: str
    adjust: str
    start_date: date
    end_date: date
    bars: list[DailyBar] = Field(json_schema_extra={"chronological": True})


@domain.query(
    "daily_bars",
    "按日期区间获取个股、ETF 或指数日线，成交额单位元，按交易日升序返回",
    publish_tool=True,
)
async def daily_bars(ctx, args: DailyWindow) -> DailyHistory:
    security = normalize_symbol(args.symbol)
    latest = latest_closed_trading_day()
    end = args.end_date or latest
    start = args.start_date or end - timedelta(days=min(89, end.toordinal() - 1))
    if end > latest or not 0 <= (end - start).days < 1096:
        raise HTTPException(422, "请选择不超过三年且已收盘的日期范围")
    adjust = "none" if security.is_index else args.adjust
    rows, source = await ctx.data_router.fetch_daily_bars(
        security.standard, start, end, is_index=security.is_index, adjust=adjust
    )
    # 个别来源按根数向前多给一段历史，不能把预热区间算进用户请求的范围。
    bars = {
        r.trade_date: r
        for r in rows
        if r.symbol == security.standard and start <= r.trade_date <= end
    }
    return DailyHistory(
        symbol=security.standard,
        source=source,
        adjust=adjust,
        start_date=start,
        end_date=end,
        bars=[bars[key] for key in sorted(bars)],
    )


class TradingDay(Input):
    trade_date: date | None = Field(None, description="交易日 YYYY-MM-DD，默认最近已收盘交易日")

    def day(self) -> date:
        latest = latest_closed_trading_day()
        day = self.trade_date or latest
        if day > latest or not trading_calendar.is_trading_day(day):
            raise HTTPException(422, "请选择已收盘的交易日")
        return day


class SecurityDay(TradingDay, Security):
    pass


class Minute(BaseModel):
    time: str
    close: float
    prev_close: float | None = None
    volume: float
    vwap: float | None = None


class MinuteHistory(BaseModel):
    symbol: str
    trade_date: date
    source: str
    points: list[Minute] = Field(json_schema_extra={"chronological": True})


@domain.query(
    "historical_minutes",
    "按交易日读取近期历史分时价格、成交量和参考均价，来源未覆盖时不以最新日替代",
    publish_tool=True,
)
async def historical_minutes(ctx, args: SecurityDay) -> MinuteHistory:
    security = normalize_symbol(args.symbol)
    day = args.day()
    rows, source = await ctx.data_router.fetch_historical_minutes(
        security.standard, day, is_index=security.is_index
    )
    return MinuteHistory(symbol=security.standard, trade_date=day, source=source, points=rows)


class LeaderboardQuery(TradingDay):
    limit: int = Field(100, ge=1, le=300)


class Listing(BaseModel):
    symbol: str
    name: str
    trade_date: date
    reason: str
    seat_period: int | None = None
    price: float | None = None
    pct_chg: float | None = None
    buy_amount: float | None = None
    sell_amount: float | None = None
    net_amount: float | None = None
    total_amount: float | None = None


class Leaderboard(BaseModel):
    trade_date: date
    source: str
    items: list[Listing]


@domain.query(
    "lhb_list", "读取指定交易日的龙虎榜上榜证券、原因、榜单周期和披露金额（元）", publish_tool=True
)
async def lhb_list(ctx, args: LeaderboardQuery) -> Leaderboard:
    day = args.day()
    rows, source = await ctx.data_router.fetch_lhb_list(day, limit=args.limit)
    return Leaderboard(trade_date=day, source=source, items=rows[: args.limit])


class Seat(BaseModel):
    rank: int
    branch_name: str
    buy_amount: float
    sell_amount: float
    net_amount: float
    is_3day_list: bool
    explanation: str | None = None


class SeatReport(BaseModel):
    trade_date: date
    symbol: str
    source: str
    buy: list[Seat]
    sell: list[Seat]


@domain.query(
    "lhb_details",
    "查询龙虎榜买卖席位、营业部和净额（元），区分单日与三日榜",
    description="证券代码请取自同一交易日的 market_lhb_list 上榜名单",
    publish_tool=True,
)
async def lhb_details(ctx, args: SecurityDay) -> SeatReport:
    security = normalize_symbol(args.symbol)
    if not security.is_a_share:
        raise HTTPException(422, "仅支持 A 股代码")
    day = args.day()
    detail, source = await ctx.data_router.fetch_lhb_details(security.standard, day)
    return SeatReport(
        trade_date=day,
        symbol=security.standard,
        source=source,
        buy=detail["buy"],
        sell=detail["sell"],
    )
