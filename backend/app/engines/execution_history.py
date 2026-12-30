"""Explicit backfill of raw exchange daily prices; never re-label existing qfq rows."""

from __future__ import annotations

import argparse
from datetime import date
from typing import Any

from app.core.calendar import trading_calendar
from app.core.config import get_settings
from app.core.symbol import normalize_symbol
from app.storage.lake import MarketDataLake

_FIELDS = "date,code,open,high,low,close,volume,preclose,adjustflag,tradestatus"


def import_execution_history(
    lake: MarketDataLake, client: Any, symbol: str, start: date, end: date
) -> int:
    """Import completed sessions of one security. Bad identity/basis rejects the batch."""
    norm = normalize_symbol(symbol)
    if start > end or end >= trading_calendar.today_cn():
        raise ValueError("仅支持已结束的历史日期，结束日期必须早于今日")
    response = client.query_history_k_data_plus(
        norm.baostock_code,
        _FIELDS,
        start_date=start.isoformat(),
        end_date=end.isoformat(),
        frequency="d",
        adjustflag="3",
    )
    rows = []
    seen = set()
    if response.error_code != "0" or list(response.fields) != _FIELDS.split(","):
        raise ValueError("原始行情源未返回所请求的字段")
    while response.next():
        day, code, op, hi, lo, cl, volume, reference, flag, status = response.get_row_data()
        td = date.fromisoformat(day)
        if (
            code.lower() != norm.baostock_code.lower()
            or flag != "3"
            or status not in ("0", "1")
            or td in seen
            or not start <= td <= end
        ):
            raise ValueError("原始行情代码、复权口径、交易状态或交易日不符")
        seen.add(td)
        rows.append(
            dict(
                symbol=norm.standard,
                trade_date=td,
                open=op,
                high=hi,
                low=lo,
                close=cl,
                volume=volume,
                reference=reference,
                suspended=status == "0",
            )
        )
    if response.error_code != "0" or not rows:
        raise ValueError("没有取得可用原始日线；未写入")
    return lake.upsert_execution_bars(rows, source="baostock:history_k_data_plus:adjustflag=3")


def main(argv: list[str]) -> None:
    import baostock as bs

    parser = argparse.ArgumentParser(
        prog="alphapulse backfill-execution",
        description="补录回测原始执行日线（请先停止使用同一 DuckDB 的后端）",
    )
    parser.add_argument("symbols", nargs="+", help="标的标准代码，例如 600519.SH")
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    args = parser.parse_args(argv)
    settings = get_settings()
    lake = MarketDataLake(settings.duckdb_path, settings.parquet_dir)
    try:
        if bs.login().error_code != "0":
            raise RuntimeError("BaoStock 登录失败")
        for symbol in dict.fromkeys(args.symbols):
            count = import_execution_history(lake, bs, symbol, args.start, args.end)
            print(f"{symbol}：已写入 {count} 个不复权交易日")
    finally:
        bs.logout()
        lake.close()
