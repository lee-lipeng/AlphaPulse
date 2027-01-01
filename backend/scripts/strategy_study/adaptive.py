"""将三个已查看历史表现的案例放在一个账户里。结果仅供回顾，不参与选优。"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import polars as pl
from portfolio import DEAL_COLUMNS, choose_days, get_prices, simulate, table
from prepare import ROOT, SLIP, benchmark_path
from scan import SPLITS

CHOICES = {1: ("", "S_pull"), 0: ("trend", "T02"), -1: ("defensive", "D10")}
PERIODS = [
    ("early", "early"),
    ("pit", "train"),
    ("pit", "validation"),
    ("pit", "holdout"),
    ("ths", "holdout"),
    ("ths", "recent"),
    ("pit", "continuous"),
]


def research_window(source, period):
    first, stop = (
        (SPLITS["train"][0], SPLITS["holdout"][1]) if period == "continuous" else SPLITS[period]
    )
    panel = pl.read_parquet(benchmark_path(source))
    bench = {k: panel[k].to_numpy() for k in panel.columns}
    start = int(np.searchsorted(bench["trade_date"], first))
    end = int(np.searchsorted(bench["trade_date"], stop, side="right")) - 1
    return bench, start, end


def locked_cases():
    rules = {}
    for regime, (folder, key) in CHOICES.items():
        item = json.loads((ROOT / folder / "shortlist.json").read_text(encoding="utf8"))[key]
        if item["regime"] != regime:
            raise ValueError("策略与市场阶段不符")
        rules[key] = item
    return rules


def combine(orders, rules, days, regimes):
    entries, durations, owners = {}, {}, {}
    for regime, (_, key) in CHOICES.items():
        for i, order in orders[key].items():
            if i <= 0 or i in entries or regimes[i - 1] != regime:
                raise ValueError(f"{key} 出现重复指令或市况与信号日不一致")
            entries[i] = order
            durations[i] = rules[key]["hold"]
            owners[days[i]] = key
    return entries, durations, owners


def replay(source, period):
    bench, start, end = research_window(source, period)
    days = bench["trade_date"][start : end + 1]
    # 价格指数按首尾收盘比较。组合有现金和换仓成本，不能当作同风险超额。
    benchmarks = {}
    for column, name in (("close", "csi300"), ("close1000", "csi1000")):
        if column in bench:
            prices_index = bench[column][start : end + 1]
            if not np.all(np.isfinite(prices_index) & (prices_index > 0)):
                raise ValueError(f"{name} 有无效行情，无法计算同期基准")
            benchmarks[name + "_pct"] = 100 * (prices_index[-1] / prices_index[0] - 1)
            benchmarks[name + "_dd_pct"] = (
                100 * (prices_index / np.maximum.accumulate(prices_index) - 1).min()
            )
    rules = locked_cases()
    # 连续账户重新计算跨开发、验证与后段分界的信号，不能直接拼接三段净值。
    orders, symbols, events = choose_days(source, period, rules, bench, start, end)
    prices = get_prices(source, start, end, symbols)
    entries, durations, owners = combine(
        orders, rules, days, bench["market_regime"][start : end + 1]
    )
    dates = {day: i for i, day in enumerate(days)}
    for folder, key in CHOICES.values():
        if period == "continuous":
            continue
        # 先重现原来各自的账户，防止合并时带入不同的信号、交易费用和持有期。
        path = ROOT / folder / f"{source}_{period}"
        expected = pd.read_csv(path / "portfolio.csv")
        row = expected[
            (expected.id == key) & (expected.slots == 10) & (expected.slip_bps == 10)
        ].iloc[0]
        single, _, _ = simulate(prices, days, orders[key], rules[key]["hold"])
        for name in ("trades", "total_pct", "max_dd_pct", "unclosed", "invested_pct"):
            np.testing.assert_allclose(single[name], row[name], atol=1e-6, rtol=0)
    exits = {
        (e["symbol"], e["entry_date"]): e["exit_date"]
        for e in events.filter(pl.col("status") == "closed").iter_rows(named=True)
    }
    outputs = []
    target = ROOT / "adaptive" / f"{source}_{period}"
    target.mkdir(exist_ok=True, parents=True)
    for cap, slip in ((10, SLIP), (10, 0.002), (5, SLIP)):
        stat, nav, deals = simulate(prices, days, entries, durations, slots=cap, slip=slip)
        for deal in deals:
            i = dates[deal["buy"]]
            assert deal["sell"] == exits[(deal["symbol"], deal["buy"])]
            assert dates[deal["sell"]] - i >= durations[i]
            deal["id"] = owners[deal["buy"]]
        assert all(0 <= v["positions"] <= cap and 0 <= v["invested"] <= 1 + 1e-8 for v in nav)
        realized = sum(d["pnl"] for d in deals) - stat["delist_cost"]
        np.testing.assert_allclose(
            (realized + stat["open_pnl"]) / 5000, stat["total_pct"], atol=1e-6
        )
        if cap == 10 and slip == SLIP:
            table(deals, DEAL_COLUMNS).write_csv(target / "deals.csv")
            pl.DataFrame(nav).write_csv(target / "nav.csv")
        outputs.append(
            dict(source=source, period=period, start=days[0], end=days[-1], **benchmarks, **stat)
        )
    return outputs


if __name__ == "__main__":
    results = pd.DataFrame([row for source, period in PERIODS for row in replay(source, period)])
    results.to_csv(
        ROOT / "adaptive/portfolio.csv", index=False, encoding="utf-8-sig", float_format="%.6f"
    )
    print(
        results[
            [
                "source",
                "period",
                "slots",
                "slip_bps",
                "trades",
                "win_pct",
                "total_pct",
                "csi300_pct",
                "csi1000_pct",
                "max_dd_pct",
                "invested_pct",
                "unclosed",
            ]
        ]
        .round(2)
        .to_string(index=False)
    )
