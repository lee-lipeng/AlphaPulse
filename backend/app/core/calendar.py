"""中国 A 股交易日历与盘面时段状态机。

用于交易日历感知调度：
- 非交易日与午休时段自动暂停高频外部轮询，保护免费接口免遭限流；
- 精准识别 09:15-09:20（可撤单试盘）与 09:20-09:25（不可撤单真实竞价）两阶段。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

CN_TZ = ZoneInfo("Asia/Shanghai")


class MarketSession(StrEnum):
    """A 股盘面运行阶段。"""

    CLOSED = "closed"                  # 休市（周末/节假日/夜盘前）
    PRE_MARKET = "pre_market"          # 盘前准备 (08:30 - 09:15)
    AUCTION_CANCEL = "auction_cancel"  # 集合竞价可撤单试盘 (09:15 - 09:20)
    AUCTION_LOCKED = "auction_locked"  # 集合竞价不可撤单真实博弈 (09:20 - 09:25)
    AUCTION_MATCH = "auction_match"    # 竞价撮合定盘等待开盘 (09:25 - 09:30)
    MORNING = "morning"                # 上午连续竞价 (09:30 - 11:30)
    LUNCH_BREAK = "lunch_break"        # 午间休市 (11:30 - 13:00)
    AFTERNOON = "afternoon"            # 下午连续竞价 (13:00 - 14:57)
    CLOSING_AUCTION = "closing_auction"  # 尾盘集合竞价 (14:57 - 15:00)
    POST_MARKET = "post_market"        # 盘后清算与复盘窗口 (15:00 - 20:00)


# 内置常见法定节假日休市集合（支持启动时从外部免费源热更新覆盖）
_DEFAULT_HOLIDAYS: set[date] = {
    # 2025-2026 核心法定休市示例，运行时可通过 calendar.update_holidays() 动态同步
    date(2025, 1, 1),
    date(2025, 1, 28), date(2025, 1, 29), date(2025, 1, 30), date(2025, 1, 31),
    date(2025, 2, 3), date(2025, 2, 4),
    date(2025, 4, 4),
    date(2025, 5, 1), date(2025, 5, 2), date(2025, 5, 5),
    date(2025, 6, 2),
    date(2025, 10, 1), date(2025, 10, 2), date(2025, 10, 3),
    date(2025, 10, 6), date(2025, 10, 7), date(2025, 10, 8),
    date(2026, 1, 1), date(2026, 1, 2),
    date(2026, 2, 16), date(2026, 2, 17), date(2026, 2, 18),
    date(2026, 2, 19), date(2026, 2, 20), date(2026, 2, 23),
    date(2026, 4, 6),
    date(2026, 5, 1), date(2026, 5, 4), date(2026, 5, 5),
    date(2026, 6, 19),
    date(2026, 9, 25),
    date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 5),
    date(2026, 10, 6), date(2026, 10, 7),
    # 2027 基准法定节假日（运行时可通过 load_exact_trade_days / update_holidays 覆盖）
    date(2027, 1, 1),
    date(2027, 2, 5), date(2027, 2, 8), date(2027, 2, 9),
    date(2027, 2, 10), date(2027, 2, 11),
    date(2027, 4, 5),
    date(2027, 5, 3), date(2027, 5, 4), date(2027, 5, 5),
    date(2027, 6, 9),
    date(2027, 9, 15),
    date(2027, 10, 1), date(2027, 10, 4), date(2027, 10, 5),
    date(2027, 10, 6), date(2027, 10, 7),
}


class TradingCalendar:
    """中国 A 股交易日历管理器。"""

    def __init__(self, holidays: set[date] | None = None) -> None:
        self._holidays: set[date] = set(holidays or _DEFAULT_HOLIDAYS)
        # 若同步到了权威交易日集合，则优先以精确集合为准
        self._exact_trade_days: set[date] | None = None

    def update_holidays(self, holidays: set[date]) -> None:
        """动态补充节假日列表。"""
        self._holidays.update(holidays)

    def load_exact_trade_days(self, trade_days: set[date]) -> None:
        """从免费交易日历接口加载权威交易日集合。"""
        if trade_days:
            self._exact_trade_days = set(trade_days)

    def known_trade_days(self, start: date, end: date) -> set[date]:
        """Return only positive session evidence, not weekdays guessed by the fallback."""
        return {d for d in (self._exact_trade_days or ()) if start <= d <= end}

    def known_closed_day(self, day: date) -> bool:
        """Return negative session evidence; absence from an out-of-range calendar is unknown."""
        exact = self._exact_trade_days
        if exact and day in exact:
            return False
        if day.weekday() >= 5 or day in self._holidays:
            return True
        return bool(exact and min(exact) <= day <= max(exact))

    @staticmethod
    def today_cn(now: datetime | None = None) -> date:
        """返回北京时间（Asia/Shanghai）当日日期，避免 UTC 容器早间跨日错位。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        return dt.date()

    def is_post_close_of_day(self, now: datetime | None = None) -> bool:
        """判断当前是否已过当日 15:00 收盘（用于保护午休 11:30-13:00 不误写日 K 线）。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        if not self.is_trading_day(dt.date()):
            return True
        return dt.time() >= time(15, 0)

    def is_trading_day(self, d: date | None = None) -> bool:
        """判断指定日期是否为 A 股交易日。"""
        target = d or datetime.now(CN_TZ).date()
        if self._exact_trade_days is not None:
            return target in self._exact_trade_days
        if target.weekday() >= 5:
            return False
        return target not in self._holidays

    def last_trading_day(self, d: date | None = None) -> date:
        """返回不晚于 d 的最近一个交易日（纯日期语义）。"""
        cursor = d or datetime.now(CN_TZ).date()
        for _ in range(30):
            if self.is_trading_day(cursor):
                return cursor
            cursor -= timedelta(days=1)
        return cursor

    def previous_trading_day(self, d: date | None = None) -> date:
        """返回严格早于 d 的上一交易日。"""
        base = d or datetime.now(CN_TZ).date()
        return self.last_trading_day(base - timedelta(days=1))

    def effective_data_trading_day(self, now: datetime | None = None) -> date:
        """盘面有效数据交易日（FIX-04）：
        - 交易日北京时间 < 09:25:00（尚未产生当日竞价定盘数据）返回上一交易日；
        - 交易日 >= 09:25:00 返回今日；非交易日返回最近交易日。
        """
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        d = dt.date()
        if not self.is_trading_day(d):
            return self.last_trading_day(d)
        if dt.time() < time(9, 25):
            return self.previous_trading_day(d)
        return d

    def latest_completed_trading_day(self, now: datetime | None = None) -> date:
        """最近已收盘完成交易日（FIX-04）：
        - 交易日北京时间 < 15:00:00 返回上一交易日（防止盘前/盘中误归档或对齐 T-1 份额串位）；
        - 交易日 >= 15:00:00 返回今日；非交易日返回最近交易日。
        """
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        d = dt.date()
        if not self.is_trading_day(d):
            return self.last_trading_day(d)
        if dt.time() < time(15, 0):
            return self.previous_trading_day(d)
        return d

    def get_session(self, now: datetime | None = None) -> MarketSession:
        """根据北京时间返回当前盘面运行阶段。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        if not self.is_trading_day(dt.date()):
            return MarketSession.CLOSED

        t = dt.time()
        if t < time(8, 30):
            return MarketSession.CLOSED
        if t < time(9, 15):
            return MarketSession.PRE_MARKET
        if t < time(9, 20):
            return MarketSession.AUCTION_CANCEL
        if t < time(9, 25):
            return MarketSession.AUCTION_LOCKED
        if t < time(9, 30):
            return MarketSession.AUCTION_MATCH
        if t < time(11, 30):
            return MarketSession.MORNING
        if t < time(13, 0):
            return MarketSession.LUNCH_BREAK
        if t < time(14, 57):
            return MarketSession.AFTERNOON
        if t < time(15, 0):
            return MarketSession.CLOSING_AUCTION
        if t < time(20, 0):
            return MarketSession.POST_MARKET
        return MarketSession.CLOSED

    def is_market_live(self, now: datetime | None = None) -> bool:
        """判断当前是否处于需要高频刷新行情的实时交易阶段。"""
        return self.get_session(now) in {
            MarketSession.AUCTION_CANCEL,
            MarketSession.AUCTION_LOCKED,
            MarketSession.AUCTION_MATCH,
            MarketSession.MORNING,
            MarketSession.AFTERNOON,
            MarketSession.CLOSING_AUCTION,
        }

    def elapsed_trading_minutes(self, now: datetime | None = None) -> int:
        """计算当前交易日已完成的连续竞价分钟数（0~240），休市及收盘后返回 240。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        if not self.is_trading_day(dt.date()):
            return 240
        t = dt.time()
        if t < time(9, 30):
            return 0
        if t <= time(11, 30):
            return max(1, min(120, (t.hour * 60 + t.minute) - 570))
        if t < time(13, 0):
            return 120
        if t < time(15, 0):
            return 120 + max(1, min(120, (t.hour * 60 + t.minute) - 780))
        return 240

    def add_trading_days(self, base: date, offset: int) -> date:
        """基于 A 股交易日历向前或向后偏移指定交易日数（跳过周末与法定节假日）。"""
        step = 1 if offset >= 0 else -1
        remaining = abs(int(offset))
        cur = base
        guard = 0
        while remaining > 0 and guard < 400:
            cur = cur + timedelta(days=step)
            if self.is_trading_day(cur):
                remaining -= 1
            guard += 1
        return cur

    def effective_quote_datetime(self, now: datetime | None = None) -> datetime:
        """返回行情快照的有效交易时刻：盘中返回当前时间，午休返回当日 11:30，休市/盘后返回有效交易日 15:00 收盘时刻。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        if self.is_market_live(dt):
            return dt
        if self.get_session(dt) == MarketSession.LUNCH_BREAK:
            return datetime(dt.year, dt.month, dt.day, 11, 30, 0, tzinfo=CN_TZ)
        eff_d = self.effective_data_trading_day(dt)
        return datetime(eff_d.year, eff_d.month, eff_d.day, 15, 0, 0, tzinfo=CN_TZ)


trading_calendar = TradingCalendar()


def latest_closed_trading_day(now: datetime | None = None) -> date:
    """返回日线总量可完整结算的最近交易日；部分板块盘后定价交易至 15:30。"""
    dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
    if trading_calendar.is_trading_day(dt.date()) and dt.time() < time(15, 30):
        return trading_calendar.previous_trading_day(dt.date())
    return trading_calendar.last_trading_day(dt.date())
