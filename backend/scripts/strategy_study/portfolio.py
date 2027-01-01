"""冻结规则后重放逐日持仓。价格按交易日查找，未平仓单列，不调仓、不透支。"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np
import polars as pl
from prepare import ROOT, SLIP, STRESS_SLIP, benchmark_path, database
from scan import (
    EVENT_CAP,
    FEE,
    SPLITS,
    labels,
    load_year,
    picks,
    transaction_rates,
    universe_fields,
)

EVENT_COLUMNS = [
    "id",
    "signal",
    "symbol",
    "entry_date",
    "eligible",
    "status",
    "exit_date",
    "return_pct",
    "vs_pool",
    "vs_300",
]
DEAL_COLUMNS = [
    "id",
    "symbol",
    "buy",
    "sell",
    "qty",
    "exit",
    "deferred",
    "cost",
    "sale",
    "pnl",
    "return_pct",
]
INTERVAL_COLUMNS = ["id", "months", "max_month_share"] + [
    k + suffix
    for k in ("return_pct", "vs_pool", "vs_300", "win_pct")
    for suffix in ("", "_lo", "_hi")
]


def table(rows, columns):
    """空样本同样写出完整表头，确保后续复核可以区分无成交和文件损坏。"""
    if rows:
        return pl.DataFrame(rows, infer_schema_length=None).select(columns)
    kinds = {
        "eligible": pl.Boolean,
        "return_pct": pl.Float64,
        "vs_pool": pl.Float64,
        "vs_300": pl.Float64,
    }
    return pl.DataFrame(schema={name: kinds.get(name, pl.String) for name in columns})


@dataclass
class Position:
    opened: int
    due: int
    qty: int
    basis: float
    scale: float
    value: float
    pending_s: int = 0
    slot_units: float = 1.0


@dataclass
class Prices:
    symbols: list[str]
    opens: np.ndarray
    closes: np.ndarray
    factors: np.ndarray
    sellable: np.ndarray
    signal_s: np.ndarray | None = None
    upper: np.ndarray | None = None
    lower: np.ndarray | None = None
    delisted: dict[int, str] = field(default_factory=dict)


def get_prices(source, first, end, names):
    """只保留出现过买入候选的原价、复权倍数和收盘可卖状态。"""
    symbols = sorted(names)
    shape = (end - first + 1, len(symbols))
    prices = Prices(
        symbols,
        np.zeros(shape, dtype="f4"),
        np.zeros(shape, dtype="f4"),
        np.zeros(shape),
        np.zeros(shape, dtype=bool),
        np.zeros(shape, dtype=bool),
        np.zeros(shape, dtype="f4"),
        np.zeros(shape, dtype="f4"),
    )
    if not symbols:
        return prices
    codes = {sym: i for i, sym in enumerate(symbols)}
    if source == "pit":
        with database() as db:
            db.execute(f"ATTACH '{ROOT / 'ashare_pit.duckdb'}' AS src (READ_ONLY)")
            terminal = db.execute("""
                SELECT symbol || IF(exchange='SSE','.SH','.SZ'), delist_date::varchar
                FROM src.security_master WHERE delist_date IS NOT NULL AND exchange IN ('SSE','SZSE')
            """).fetchall()
        prices.delisted = {codes[s]: td for s, td in terminal if s in codes}
    for path in sorted((ROOT / source).glob("block_*.parquet")):
        f = (
            pl.scan_parquet(path)
            .filter(pl.col("day").is_between(first, end), pl.col("symbol").is_in(symbols))
            .select(
                "symbol",
                "day",
                "raw_open",
                "raw_close",
                "scale",
                "sellable",
                "boll_v2_sell",
                "upper",
                "lower",
            )
            .collect()
        )
        if not len(f):
            continue
        j = f["symbol"].replace_strict(codes, return_dtype=pl.Int32).to_numpy()
        k = f["day"].to_numpy() - first
        prices.opens[k, j] = f["raw_open"].to_numpy()
        prices.closes[k, j] = f["raw_close"].to_numpy()
        prices.factors[k, j] = f["scale"].to_numpy()
        prices.sellable[k, j] = f["sellable"].to_numpy()
        prices.signal_s[k, j] = f["boll_v2_sell"].to_numpy() == 1
        prices.upper[k, j] = f["upper"].to_numpy()
        prices.lower[k, j] = f["lower"].to_numpy()
    return prices


def choose_days(source, split, chosen, bench, first, end, *, quiet_first=False):
    """信号日收盘先排前十，下一交易日开盘才处理缺席与封板。保留所有候选以审计。"""
    entries = {key: defaultdict(list) for key in chosen}
    records = []
    names = set()
    rules = {key: [tuple(r) for r in row["rules"]] for key, row in chosen.items()}
    fields = universe_fields(rules)
    if quiet_first:
        fields.update(("vol_ratio_20_60", "volatility_20d"))
    dates = bench["trade_date"]
    for year in range(int(dates[first][:4]), int(dates[end][:4]) + 1):
        arr = load_year(source, year, bench, end, fields)
        if not arr:
            continue
        for h in sorted({row["hold"] for row in chosen.values()}):
            available, closed, ret, alpha, pool, _ = labels(arr, bench, end, h)
            for key, row in chosen.items():
                if row["hold"] != h:
                    continue
                idx = picks(arr, rules[key], EVENT_CAP, quiet_first=quiet_first)
                # 账户只要求次日仍在区间内。完整持有期的限制仅适用于固定期限事件统计。
                subset = (arr["day"][idx] >= first) & (arr["day"][idx] < end)
                if row["regime"] != 9:
                    subset &= arr["market_regime"][idx] == row["regime"]
                for i in idx[subset]:
                    day = int(arr["day"][i])
                    symbol = arr["symbol"][i]
                    reject = int(arr["entry"][i])
                    entries[key][day + 1 - first].append((symbol, reject))
                    if not reject:
                        names.add(symbol)
                    ok = bool(closed[i])
                    status = (
                        ("closed" if ok else "unclosed")
                        if not reject
                        else ("limit" if reject == 1 else "absent")
                    )
                    records.append(
                        {
                            "id": key,
                            "signal": dates[day],
                            "symbol": symbol,
                            "entry_date": dates[day + 1],
                            "eligible": bool(available[i]),
                            "status": status,
                            "exit_date": dates[arr[f"end{h}"][i]] if ok else None,
                            "return_pct": float(ret[i]) if ok else None,
                            "vs_pool": float(ret[i] - pool[day]) if ok else None,
                            "vs_300": float(alpha[i]) if ok else None,
                        }
                    )
        del arr
        print(source, split, year, len(records), flush=True)
    return entries, names, table(records, EVENT_COLUMNS)


def cash_flow(gross, td, sell):
    """按成交金额扣最低佣金、过户费和卖出印花税，滑点体现在成交价中。"""
    commission = max(5.0, gross * FEE)
    buy_rate, sell_rate = transaction_rates(td)
    if sell:
        return gross - commission - gross * sell_rate
    return gross + commission + gross * buy_rate


@dataclass(frozen=True)
class EntryLimit:
    """只约束新订单，不强行卖出现有持仓。零额度即暂停开仓。"""

    max_buys: int
    position_fraction: float
    gross_fraction: float


def simulate(
    prices,
    dates,
    entries,
    hold: int | dict[int, int],
    slots=10,
    slip=SLIP,
    capital=500000.0,
    *,
    video_exit=False,
    entry_limits: Mapping[int, EntryLimit] | None = None,
    weighted_slots: bool = False,
):
    """先买后卖。默认限制实际只数。研究对照可按开仓预算折算，持有期内不因涨跌改份额。"""
    cash = equity = capital
    peak_slots = 0.0
    peak_positions = extra_regular_entries = 0
    positions: dict[int, Position] = {}
    index = {s: j for j, s in enumerate(prices.symbols)}
    history = []
    trades = []
    blocked = absent = delisted = 0
    delist_cost = 0.0
    for day, td in enumerate(dates):
        restriction = entry_limits.get(day) if entry_limits else None
        budget = equity / slots if restriction is None else equity * restriction.position_fraction
        # 分市况对照中 5% 的半仓只占 0.5 份，普通 10% 仓占 1 份。弱市总敞口约束另行执行。
        unit = restriction.position_fraction * slots if weighted_slots and restriction else 1.0
        occupied = (
            sum(p.slot_units for p in positions.values()) if weighted_slots else len(positions)
        )
        fills = 0
        for symbol, reject in entries.get(day, ()):
            if occupied + unit > slots + 1e-9:
                break
            if restriction and fills >= restriction.max_buys:
                break
            if symbol in index and index[symbol] in positions:
                continue
            if reject:
                blocked += int(reject == 1)
                absent += int(reject == 2)
                continue
            j = index[symbol]
            price = round(float(prices.opens[day, j]), 2) * (1 + slip)
            if prices.upper is not None:
                price = min(price, round(float(prices.upper[day, j]), 2))
            if price <= 0:
                raise ValueError(f"{symbol} {td} 可买标记与原价不一致")
            limit = min(cash, budget)
            if restriction:
                # 买入前只知道昨日净值。已持有仓位和今日新增订单共同占用额度。
                limit = min(limit, cash - equity * (1 - restriction.gross_fraction))
                if limit <= 0:
                    break
            lots = int(limit / (100 * price))
            # 低价股、大额委托的全部费用可能超过一手金额，严格回退到含费可支付。
            while lots and cash_flow(lots * 100 * price, td, False) > limit:
                lots -= 1
            # 仍按整百股向下分配，科创板单笔买入至少 200 股。
            if lots < (2 if symbol.startswith(("688", "689")) else 1):
                continue
            qty = lots * 100
            cost = cash_flow(qty * price, td, False)
            cash -= cost
            fills += 1
            if cash < -1e-6:
                raise ValueError(f"{td} {symbol} 发生透支，成交额含费 {cost}，可用 {limit}")
            # 市况切换仅影响新开仓。持有期在买入时锁定，已有持仓沿用原计划。
            horizon = hold[day] if isinstance(hold, dict) else hold
            if horizon < 1:
                raise ValueError("入场当天不可卖出")
            if restriction is None and len(positions) >= slots:
                extra_regular_entries += 1
            positions[j] = Position(
                day, day + horizon, qty, cost, prices.factors[day, j], cost, slot_units=unit
            )
            occupied += unit
        # 先检查开盘买入后的峰值，不能让同日稍后的卖出掩盖超限。
        peak_slots = max(peak_slots, occupied)
        peak_positions = max(peak_positions, len(positions))
        for j, pos in list(positions.items()):
            close = round(float(prices.closes[day, j]), 2)
            if close <= 0:
                # 不提前排除退市股。只在已到摘牌日且不再交易时按零回收压力核销，不伪造成交。
                if j in prices.delisted and td >= prices.delisted[j]:
                    delist_cost += pos.basis
                    delisted += 1
                    del positions[j]
                continue
            qty = pos.qty * prices.factors[day, j] / pos.scale
            # S 点收盘确认，仅次日及以后开盘允许卖出。若开盘跌停，原定到期收盘仍可执行。
            lower = round(float(prices.lower[day, j]), 2) if prices.lower is not None else 0.0
            opening = round(float(prices.opens[day, j]), 2)
            by_signal = bool(pos.pending_s) and opening > lower
            pos.value = qty * close
            retry_close = bool(pos.pending_s) and day < pos.due and prices.sellable[day, j]
            if not by_signal and not retry_close and (day < pos.due or not prices.sellable[day, j]):
                if video_exit and prices.signal_s[day, j] and not pos.pending_s:
                    pos.pending_s = day + 1
                continue
            proceeds = qty * max(lower, (opening if by_signal else close) * (1 - slip))
            sale = cash_flow(proceeds, td, True)
            cash += sale
            del positions[j]
            trades.append(
                {
                    "symbol": prices.symbols[j],
                    "buy": dates[pos.opened],
                    "sell": td,
                    "qty": pos.qty,
                    "exit": "S信号开盘"
                    if by_signal
                    else "S开盘受限收盘补卖"
                    if retry_close
                    else "到期收盘",
                    "deferred": day - (pos.pending_s if by_signal or retry_close else pos.due),
                    "cost": pos.basis,
                    "sale": sale,
                    "pnl": sale - pos.basis,
                    "return_pct": (sale / pos.basis - 1) * 100,
                }
            )
        equity = cash + sum(pos.value for pos in positions.values())
        history.append(
            {
                "date": td,
                "nav": equity / capital,
                "invested": 1 - cash / equity,
                "positions": len(positions),
            }
        )
    nav = np.array([r["nav"] for r in history])
    series = np.r_[1.0, nav]
    returns = np.diff(series) / series[:-1]
    pnl = np.array([r["pnl"] for r in trades])
    ends = np.flatnonzero(
        np.r_[[d[:4] != n[:4] for d, n in zip(dates[:-1], dates[1:], strict=True)], True]
    )
    yearly = np.diff(np.r_[1.0, nav[ends]]) / np.r_[1.0, nav[ends]][:-1]
    stats = {
        "slots": slots,
        "peak_slots": peak_slots,
        "peak_positions": peak_positions,
        "extra_regular_entries": extra_regular_entries,
        "slip_bps": slip * 10000,
        "trades": len(trades),
        "win_pct": 100 * float(np.mean(pnl > 0)) if len(trades) else None,
        "total_pct": 100 * (nav[-1] - 1),
        "cagr_pct": 100 * (nav[-1] ** (242 / len(dates)) - 1),
        "sharpe": np.sqrt(242) * returns.mean() / returns.std() if returns.std() > 0 else None,
        "max_dd_pct": 100 * float(np.min(series / np.maximum.accumulate(series) - 1)),
        "invested_pct": 100 * float(np.mean([r["invested"] for r in history])),
        "blocked": blocked,
        "absent": absent,
        "unclosed": len(positions),
        "delisted": delisted,
        "delist_cost": delist_cost,
        "open_pnl": sum(pos.value - pos.basis for pos in positions.values()),
        "writeoff_pct": 100 * (cash / capital - 1),
        **{str(dates[e])[:4]: 100 * y for e, y in zip(ends, yearly, strict=True)},
    }
    return stats, history, trades


def month_intervals(events, dates):
    """按信号月整块重抽，避免将同一天的多只股票当作独立样本。区间未校正多重检验。"""
    months = sorted({td[:7] for td in dates})
    rng = np.random.default_rng(20270101)
    weights = rng.multinomial(len(months), np.ones(len(months)) / len(months), size=5000)
    data = []
    if not len(events):
        return table([], INTERVAL_COLUMNS)
    closed = events.filter(pl.col("status") == "closed")
    for (key,), sub in closed.group_by("id"):
        bins = np.searchsorted(months, [d[:7] for d in sub["signal"]])
        n = np.bincount(bins, minlength=len(months))
        samples = weights @ n
        result = {
            "id": key,
            "months": int(np.count_nonzero(n)),
            "max_month_share": 100 * n.max() / n.sum(),
        }
        for metric in ("return_pct", "vs_pool", "vs_300", "win_pct"):
            x = (
                sub[metric].to_numpy()
                if metric != "win_pct"
                else (sub["return_pct"].to_numpy() > 0) * 100
            )
            values = weights @ np.bincount(bins, weights=x, minlength=len(months))
            lo, hi = np.percentile(values[samples > 0] / samples[samples > 0], [2.5, 97.5])
            result.update({metric: float(np.mean(x)), metric + "_lo": lo, metric + "_hi": hi})
        data.append(result)
    return table(data, INTERVAL_COLUMNS).sort("id")


def run(source, split, selection="shortlist.json", *, study_dir=ROOT):
    chosen = json.loads((study_dir / selection).read_text(encoding="utf8"))
    b = pl.read_parquet(benchmark_path(source))
    bench = {k: b[k].to_numpy() for k in b.columns}
    start, stop = SPLITS[split]
    first = int(np.searchsorted(bench["trade_date"], start))
    end = int(np.searchsorted(bench["trade_date"], stop, side="right")) - 1
    dates = bench["trade_date"][first : end + 1]
    out = study_dir / f"{source}_{split}"
    out.mkdir(exist_ok=True)
    entries, names, events = choose_days(source, split, chosen, bench, first, end)
    events.write_parquet(out / "events.parquet")
    intervals = month_intervals(events, dates)
    intervals.write_csv(out / "monthly_bootstrap.csv", float_precision=6, include_bom=True)
    prices = get_prices(source, first, end, names)
    stats, nav, trades = [], [], []
    for key, row in chosen.items():
        if key in ("V_buy20", "V_screen20"):
            signal_key = key + "_S"
            stat, curve, deals = simulate(prices, dates, entries[key], row["hold"], video_exit=True)
            stats.append({"id": signal_key, **stat})
            nav.extend({"id": signal_key, **item} for item in curve)
            trades.extend({"id": signal_key, **item} for item in deals)
        for cap, slip in ((10, SLIP), (10, STRESS_SLIP), (5, SLIP)):
            stat, curve, deals = simulate(prices, dates, entries[key], row["hold"], cap, slip)
            stats.append({"id": key, **stat})
            if cap == 10 and slip == SLIP:
                nav.extend({"id": key, **item} for item in curve)
                trades.extend({"id": key, **item} for item in deals)
    table(trades, DEAL_COLUMNS).write_csv(out / "deals.csv", float_precision=6, include_bom=True)
    for filename, rows in (("portfolio", stats), ("nav", nav)):
        pl.DataFrame(rows, infer_schema_length=None).write_csv(
            out / (filename + ".csv"), float_precision=6, include_bom=True
        )
    print(out, len(stats), "portfolios", len(trades), "baseline trades", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", choices=["pit", "ths", "early"])
    parser.add_argument("split", choices=SPLITS)
    args = parser.parse_args()
    run(args.source, args.split)
