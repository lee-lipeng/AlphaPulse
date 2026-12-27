"""全市场扫描的请求规范化、交易日校验和分市场覆盖判定。"""

import math
from collections import defaultdict
from datetime import date

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import Exchange, normalize_symbol
from app.providers.base import BaseDataProvider, QuoteSnapshot

MIN_MARKET_COVERAGE = 0.90
# 仅大规模目录适用北交所新旧代码并存规则，避免丢弃用户指定的小批量旧代码。
MIN_BJ_CURRENT_CODES = 200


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
            return quote.is_final_for(self.required_session)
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
