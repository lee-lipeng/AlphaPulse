"""分笔数据按原始披露解码。合并成交的末价乘手数并非实际成交金额。"""

from datetime import date
from typing import Any

from app.core.symbol import NormalizedSymbol
from app.providers.base import IntradayTape, IntradayTick


def _tick(stamp: str, price: float, lots: float, amount: float | None, side: str) -> IntradayTick:
    # 15:00 的收盘撮合可能在数秒后才报出，不归入盘后成交。
    if not "09:15:00" <= stamp <= "15:30:59":
        raise ValueError("分笔时间超出交易时段")
    return IntradayTick(
        time=stamp, price=price, volume_lots=lots, amount=amount, side=side,
        is_after_hours=stamp >= "15:01:00",
        is_large=None if amount is None else amount >= 1_000_000,
        is_super_large=None if amount is None else amount >= 5_000_000,
    )


def parse_tencent_ticks(symbol: str, payload: dict[str, Any], limit: int) -> IntradayTape:
    """腾讯明细自带日期、批次内序号和成交金额。同秒多条成交保留原序。"""
    if type(payload.get("code")) is not int or payload["code"] != 0:
        raise ValueError("腾讯分笔行情返回错误")
    data = payload["data"]
    stamp_date = data["date"]
    if not isinstance(stamp_date, str) or len(stamp_date) != 8 or not stamp_date.isdigit():
        raise ValueError("腾讯分笔日期格式异常")
    day = date.fromisoformat(stamp_date)
    rows = data["data"]
    if not isinstance(rows, list) or len(rows) > 100:
        raise ValueError("腾讯分笔数量异常")
    ticks = []
    previous = None
    for raw in rows[:limit]:
        seq, stamp, price, _, volume, amount, direction = raw.split("/")
        index = int(seq)
        if index < 0 or (previous is not None and previous - 1 != index):
            raise ValueError("腾讯分笔序号重复、乱序或缺失")
        previous = index
        ticks.append(_tick(
            stamp, float(price), float(volume), float(amount), "N" if direction == "M" else direction,
        ))
    return IntradayTape(symbol=symbol, trade_date=day, items=ticks)


def parse_eastmoney_ticks(norm: NormalizedSymbol, payload: dict[str, Any], limit: int) -> IntradayTape:
    """东财没有分笔日期和原始金额。科创板的手数可能含两位小数。"""
    data = payload["data"]
    if (
        type(payload.get("rc")) is not int or payload["rc"] != 0 or data["c"] != norm.code
        or type(data["m"]) is not int or data["m"] != int(norm.exchange == "SH")
        or not isinstance(data["data"], list)
    ):
        raise ValueError("东财分笔证券或响应结构异常")
    ticks = []
    for row in data["data"][:limit]:
        if (
            type(row["t"]) is not int or type(row["p"]) is not int
            or type(row["v"]) not in (int, float) or row["v"] < 0
        ):
            raise ValueError("东财分笔时间、价格或手数异常")
        stamp = f"{row['t']:06d}"
        ticks.append(_tick(
            f"{stamp[:2]}:{stamp[2:4]}:{stamp[4:]}", float(row["p"]) / 1000,
            round(float(row["v"]), 2), None, {1: "S", 2: "B"}.get(row.get("bs"), "N"),
        ))
    if not ticks:
        raise ValueError("东财无可核验分笔")
    return IntradayTape(symbol=norm.standard, trade_date=None, items=ticks)
