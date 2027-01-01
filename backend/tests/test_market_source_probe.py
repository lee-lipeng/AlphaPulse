"""公开行情核对工具不能将两家相同的错数或缺日当作验证通过。"""

from datetime import date, datetime

import pytest

from app.core.calendar import CN_TZ
from app.core.symbol import normalize_symbol
from app.providers.base import DailyBar, QuoteSnapshot
from app.providers.builtin.intraday_ticks import parse_eastmoney_ticks, parse_tencent_ticks
from scripts.check_market_sources import (
    _check_equity_quote,
    _equal_turnover,
    check_bars,
    check_seats,
    check_stock_history,
    check_ticks,
)

SYMBOL = "000300.SH"
END = date(2026, 12, 31)


def _bar(day: int, **updates) -> DailyBar:
    record = DailyBar(
        symbol=SYMBOL, trade_date=END.replace(day=day), open=100, high=101, low=99,
        close=100, volume=100_000, amount=10_000_000,
    )
    return record.model_copy(update=updates)


@pytest.mark.parametrize("invalid", [
    [_bar(29), _bar(31)],
    [_bar(31, high=99.99)],
    [_bar(31, amount=-1)],
    [_bar(31, amount=float("inf"))],
    [_bar(31, volume=0)],
    [_bar(31, symbol="000905.SH")],
    [_bar(31), _bar(31)],
])
def test_both_sources_share_defect(invalid):
    with pytest.raises(ValueError):
        check_bars(SYMBOL, END, invalid, invalid)


def test_check_only_shared_range_and_allow_normal_rounding():
    first = [_bar(d) for d in (25, 28, 29, 30, 31)]
    other = [_bar(d, amount=10_490_000) for d in (28, 29, 30, 31)]
    assert check_bars(SYMBOL, END, first, other) == (4, 4)
    with pytest.raises(ValueError, match="单源"):
        check_bars(SYMBOL, END, first, [other[0], *other[2:]])
    with pytest.raises(ValueError, match="成交额"):
        check_bars(SYMBOL, END, first, [_bar(31, amount=10_500_002)])


def _seats(name):
    return {
        side: [
            dict(rank=i, branch_name=name, buy_amount=20, sell_amount=10, net_amount=10,
                 is_3day_list=False)
            for i in range(1, 6)
        ]
        for side in ("buy", "sell")
    }


def test_stock_history_keeps_price_basis_and_actual_turnover_separate():
    symbol = "000028.SZ"
    adjusted = _bar(31, symbol=symbol, open=21.76, high=21.88, low=21.64, close=21.81,
                    volume=2_284_800, amount=56_103_200)
    tdx = adjusted.model_copy(update={"volume": 2_284_700, "amount": 56_103_244})
    raw = adjusted.model_copy(update={"open": 24.55, "high": 24.68, "low": 24.42, "close": 24.61})
    sina = raw.model_copy(update={"volume": 2_284_781, "amount": None})
    assert check_stock_history(symbol, END, END, [adjusted], [tdx], [raw], [sina]) == 1
    with pytest.raises(ValueError, match="前复权"):
        check_stock_history(symbol, END, END, [adjusted], [raw], [raw], [sina])
    with pytest.raises(ValueError, match="不复权"):
        check_stock_history(symbol, END, END, [adjusted], [tdx], [raw], [adjusted])
    with pytest.raises(ValueError, match="复权前后"):
        shifted = adjusted.model_copy(update={"volume": 2_513_259.1})
        check_stock_history(symbol, END, END, [shifted], [tdx], [raw], [sina])
    with pytest.raises(ValueError, match="成交额差值"):
        invalid = tdx.model_copy(update={"amount": 56_103_300})
        check_stock_history(symbol, END, END, [adjusted], [invalid], [raw], [sina])
    with pytest.raises(ValueError, match="成交量差值"):
        invalid = sina.model_copy(update={"volume": 2_284_749})
        check_stock_history(symbol, END, END, [adjusted], [tdx], [raw], [invalid])


def test_stock_history_requires_complete_window_and_verifiable_daily_change():
    symbol = "000029.SZ"
    rows = [_bar(d, symbol=symbol, pct_chg=0) for d in (30, 31)]
    start = END.replace(day=30)
    assert check_stock_history(symbol, start, END, rows, rows, rows, rows) == 2
    with pytest.raises(ValueError, match="首个交易日"):
        check_stock_history(symbol, start, END, *([rows[1:]] * 4))
    with pytest.raises(ValueError, match="交易日不一致"):
        check_stock_history(symbol, start, END, rows, rows, rows, rows[:1])
    with pytest.raises(ValueError, match="涨跌幅"):
        other = [rows[0], rows[1].model_copy(update={"pct_chg": 1.0})]
        check_stock_history(symbol, start, END, rows, other, rows, rows)


def test_normalize_branch_names_and_reject_matching_bad_net_amounts():
    main, other = _seats("营业部(A)"), _seats("营业部（Ａ）")
    assert check_seats(main, other) == 10
    for data in (main, other):
        data["buy"][1]["net_amount"] = 30
    with pytest.raises(ValueError, match="净额"):
        check_seats(main, other)


def test_equity_probe_rejects_shared_bad_quotes_and_checks_display_precision():
    quote = QuoteSnapshot(
        symbol="003018.SZ", name="样本", source="sina", price=24.42, prev_close=24.45,
        open=24.4, low=24.2, high=24.8, volume=20, amount=488.4, volume_step=1, amount_step=0.01,
        exchange_timestamp=datetime(2026, 12, 31, 15, 30, tzinfo=CN_TZ),
    )
    rounded = quote.model_copy(update={"volume": 0, "amount": 488, "volume_step": 100, "amount_step": 1})
    stopped = quote.model_copy(update={"volume": 0, "amount": 0, "open": 0, "high": 0, "low": 0})
    for q in (quote, rounded, stopped):
        _check_equity_quote(q, END)
    _equal_turnover(rounded, quote, quote.symbol)
    with pytest.raises(ValueError, match="披露精度"):
        _equal_turnover(rounded.model_copy(update={"amount": 489}), quote, quote.symbol)
    for bad in (
        {"high": 24.41}, {"volume": -1}, {"amount": float("inf")}, {"prev_close": 0},
        {"amount": 0}, {"volume": 0}, {"volume_step": None}, {"exchange_timestamp": None},
    ):
        with pytest.raises(ValueError):
            _check_equity_quote(quote.model_copy(update=bad), END)


def test_ticks_accept_split_trades_but_fail_on_volume_price_date_or_missing_minute():
    symbol = "920208.BJ"
    latest = parse_tencent_ticks(symbol, {"code": 0, "data": {"date": "20261231", "data": [
        "10/14:14:05/9.48/0.00/26/24648/S", "9/14:13:56/9.49/0.00/25/23725/B",
    ]}}, 100)
    other = parse_eastmoney_ticks(normalize_symbol(symbol), {"rc": 0, "data": {
        "c": "920208", "m": 0, "data": [
            {"t": 141405, "p": 9480, "v": 19}, {"t": 141402, "p": 9480, "v": 7},
            {"t": 141356, "p": 9490, "v": 25},
        ],
    }}, 100)
    assert check_ticks(symbol, END, latest, other) == (2, 3, 2)
    for change in [{"price": 9.47}, {"volume_lots": 20.0}, {"volume_lots": 19.51}]:
        bad = other.model_copy(deep=True)
        bad.items[0] = bad.items[0].model_copy(update=change)
        with pytest.raises(ValueError):
            check_ticks(symbol, END, latest, bad)
    with pytest.raises(ValueError, match="交易日"):
        check_ticks(symbol, END.replace(day=30), latest, other)
    with pytest.raises(ValueError, match="分钟"):
        check_ticks(symbol, END, latest, other.model_copy(update={"items": other.items[-1:]}))
