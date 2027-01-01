"""全市场扫描的请求规范化、交易日校验和分市场覆盖判定。"""

import math
from collections import defaultdict
from datetime import date, time

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import Exchange, normalize_symbol
from app.providers.base import BaseDataProvider, QuoteSnapshot, SecurityInfo

MIN_MARKET_COVERAGE = 0.90
# 仅大规模目录适用北交所新旧代码并存规则，避免丢弃用户指定的小批量旧代码。
MIN_BJ_CURRENT_CODES = 200


# 只用于拦截截断响应和缺失整板，不据此推算具体在市数量。
LISTING_MARKETS = {"SH": 1_500, "SZ": 2_000, "BJ": MIN_BJ_CURRENT_CODES}


def valid_listing_group(market: str, rows: list[SecurityInfo]) -> bool:
    if len(rows) < LISTING_MARKETS[market] or len({r.symbol for r in rows}) != len(rows):
        return False
    return all(
        r.exchange == market and r.symbol == f"{r.code}.{market}"
        and r.name.strip() and not r.is_index and normalize_symbol(r.symbol).is_a_share
        for r in rows
    )


def is_session_quote(q: QuoteSnapshot, day: date) -> bool:
    """历史证券也可能收到当日 09:00 或 09:10 的初始化快照，不能据此判定在市。"""
    stamp = q.exchange_timestamp
    if not stamp or not stamp.tzinfo or not math.isfinite(q.price) or q.price <= 0:
        return False
    ts = stamp.astimezone(CN_TZ)
    return ts.date() == day and ts.time() >= time(9, 25)


class MarketScan:
    """每次扫描独占一份状态。只保留本次通过覆盖检查的市场，禁止跨轮次拼接。"""

    def __init__(self, symbols: list[str], required_session: date | None) -> None:
        self.required_session = required_session
        self.quote_day = required_session or trading_calendar.effective_quote_datetime().date()
        self.requested: dict[str, None] = {}
        groups: dict[str, list[str]] = defaultdict(list)
        for raw in symbols:
            try:
                symbol = normalize_symbol(raw)
            except ValueError:
                continue
            if symbol.standard not in self.requested:
                self.requested[symbol.standard] = None
                groups[symbol.exchange.value].append(symbol.standard)
        current = [s for s in groups.get(Exchange.BJ, ()) if s.startswith("92")]
        if len(current) >= MIN_BJ_CURRENT_CODES:
            groups[Exchange.BJ] = current
        self.groups = dict(groups)
        self.minimum = {
            k: math.ceil(len(codes) * MIN_MARKET_COVERAGE) for k, codes in groups.items()
        }
        self.complete: dict[str, list[QuoteSnapshot]] = {}

    def supports_request(self, provider: BaseDataProvider) -> bool:
        if provider.scan_limit is not None and len(self.requested) > provider.scan_limit:
            return False
        if self.required_session and provider.has_exchange_time is False:
            return False
        return not provider.scan_markets or self.groups.keys() <= set(provider.scan_markets)

    def _valid(self, quote: QuoteSnapshot, provider: BaseDataProvider) -> bool:
        if not (math.isfinite(quote.price) and math.isfinite(quote.prev_close)):
            return False
        if self.required_session:
            # 先核实原始时刻，路由完成量额核对后再校验最终覆盖率。
            return quote.is_final_for(self.required_session) or quote.needs_turnover_check(self.required_session)
        if not provider.has_exchange_time:
            return True
        ts = quote.exchange_timestamp
        return (
            ts is not None
            and ts.tzinfo is not None
            and ts.astimezone(CN_TZ).date() == self.quote_day
        )

    async def load(self, provider: BaseDataProvider, codes: list[str]) -> list[QuoteSnapshot]:
        expected = set(codes)
        quotes = await provider.fetch_spot_quotes(codes)
        return list(
            {
                q.symbol: q for q in quotes if q.symbol in expected and self._valid(q, provider)
            }.values()
        )

    def covered(self, quotes: list[QuoteSnapshot]) -> bool:
        by_symbol = {q.symbol: q for q in quotes}
        valid = True
        for market, codes in self.groups.items():
            rows = [by_symbol[s] for s in codes if s in by_symbol]
            if len(rows) < self.minimum[market]:
                valid = False
            else:
                self.complete.setdefault(market, rows)
        return valid
