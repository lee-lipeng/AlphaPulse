"""对固定的 S_pull、T02、D10 做排序与新仓风险对照。所有区间均为回顾性实验。"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd
import polars as pl
from adaptive import PERIODS, combine, locked_cases, research_window
from portfolio import EntryLimit, choose_days, get_prices, simulate
from prepare import ROOT, SLIP, STRESS_SLIP

# 先固定对照组，不从后段网格寻优。弱市方案同时检验实际持股上限和预算折算上限。
VARIANTS = (
    ("原排序", False, "base"),
    ("低波缩量排序", True, "base"),
    ("弱市只减半", False, "half"),
    ("弱市限仓", False, "limited"),
    ("弱市限仓并暂停深跌", False, "pause"),
    ("低波缩量加限仓暂停", True, "pause"),
)
COMBINED = "分市况组合"


def restrictions(bench, start, end, policy):
    """交易日 i 的新买单仅使用 i-1 收盘时已知的指数和账户数据。"""
    if policy == "base":
        return {}
    if policy not in {"half", "limited", "pause"}:
        raise ValueError("未知的开仓限制")
    limits = {}
    for day in range(start, end):
        if bench["market_regime"][day] != -1:
            continue
        skip = (
            policy == "pause"
            and bench["market_above_ma60"][day] == 0
            and bench["market_ret_20d"][day] <= -8
        )
        cap = 0 if skip else (10 if policy == "half" else 2)
        limits[day + 1 - start] = EntryLimit(cap, 0.05, 0.5)
    return limits


def paired_months(dates, ref, nav):
    """逐月配对重抽净值的对数收益差，报告年化相对增长区间。未校正多策略比较。"""
    if len(dates) < 242:
        return None, None
    _, groups = np.unique([d[:7] for d in dates], return_inverse=True)
    diff = np.diff(np.log(np.r_[1.0, nav / ref]))
    by_month = np.bincount(groups, weights=diff)
    if len(by_month) < 12:
        return None, None
    rng = np.random.default_rng(20270101)
    boot = rng.choice(by_month, size=(3000, len(by_month)), replace=True)
    return tuple(100 * np.expm1(np.percentile(boot.mean(axis=1) * 12, [2.5, 97.5])))


def experiment(source, period):
    rules = locked_cases()
    bench, start, end = research_window(source, period)
    dates = bench["trade_date"][start : end + 1]
    regimes = bench["market_regime"][start : end + 1]
    parts = {}
    all_symbols = set()
    for quiet in (False, True):
        orders, names, events = choose_days(
            source, period, rules, bench, start, end, quiet_first=quiet
        )
        combined, horizons, _ = combine(orders, rules, dates, regimes)
        all_symbols.update(names)
        closed = events.filter(pl.col("status") == "closed")
        parts[quiet] = (orders, combined, horizons, closed)
    prices = get_prices(source, start, end, all_symbols)
    refs = {}
    outputs = []
    variants = [(name, quiet, policy, False) for name, quiet, policy in VARIANTS]
    variants += [
        (name, quiet, policy, True) for name, quiet, policy in VARIANTS if policy != "base"
    ]
    fixed_accounts = {}
    for name, quiet, policy, weighted in variants:
        limits = restrictions(bench, start, end, policy)
        orders, combined, horizons, closed = parts[quiet]
        for key in (COMBINED, *rules):
            if policy != "base" and key not in {COMBINED, "D10"}:
                continue
            entries = combined if key == COMBINED else orders[key]
            hold = horizons if key == COMBINED else rules[key]["hold"]
            signals = closed if key == COMBINED else closed.filter(pl.col("id") == key)
            event_win = float((signals["return_pct"] > 0).mean()) * 100 if len(signals) else None
            for slip in (SLIP, STRESS_SLIP):
                sm, curve, deals = simulate(
                    prices,
                    dates,
                    entries,
                    hold,
                    slip=slip,
                    entry_limits=limits,
                    weighted_slots=weighted,
                )
                nav = np.array([v["nav"] for v in curve])
                assert all(-1e-8 <= p["invested"] <= 1 + 1e-8 for p in curve)
                assert sm["peak_slots"] <= 10 and sm["peak_positions"] <= (20 if weighted else 10)
                total = sum(d["pnl"] for d in deals) + sm["open_pnl"] - sm["delist_cost"]
                np.testing.assert_allclose(total / 5000, sm["total_pct"], atol=1e-7, rtol=0)
                if name == "原排序":
                    refs[key, slip] = nav
                lower, upper = paired_months(dates, refs[key, slip], nav)
                if not weighted:
                    fixed_accounts[name, key, slip] = nav
                paired = fixed_accounts[name, key, slip]
                slot_low, slot_high = (
                    paired_months(dates, paired, nav) if weighted else (None, None)
                )
                outputs.append(
                    {
                        "样本": f"{source}_{period}",
                        "策略": key,
                        "方案": name + ("（折算）" if weighted else ""),
                        "持仓上限口径": "10份预算" if weighted else "10只股票",
                        "持仓只数峰值": sm["peak_positions"],
                        "占用份数峰值": sm["peak_slots"],
                        "已满10只后非弱市买入": sm["extra_regular_entries"],
                        "相对同方案10只累计差百分点": (nav[-1] - paired[-1]) * 100
                        if weighted
                        else None,
                        "相对同方案10只年增长区间下限%": slot_low,
                        "相对同方案10只年增长区间上限%": slot_high,
                        "单边滑点基点": int(slip * 10000),
                        "交易日": len(dates),
                        "平仓事件": len(signals),
                        "事件胜率%": event_win,
                        "组合平仓": sm["trades"],
                        "组合胜率%": sm["win_pct"],
                        "平均仓位%": sm["invested_pct"],
                        "累计收益%": sm["total_pct"],
                        "折年收益%": sm["cagr_pct"] if len(dates) >= 242 else None,
                        "最大回撤%": sm["max_dd_pct"],
                        "卡玛比率": sm["cagr_pct"] / -sm["max_dd_pct"]
                        if len(dates) >= 242 and sm["max_dd_pct"] < 0
                        else None,
                        "期末仓数": sm["unclosed"],
                        "期末仓归零收益%": sm["writeoff_pct"],
                        "退市核销": sm["delisted"],
                        "相对原排序年增长区间下限%": lower,
                        "相对原排序年增长区间上限%": upper,
                    }
                )
    return outputs


def main(write):
    rows = []
    for source, period in PERIODS:
        rows += experiment(source, period)
    df = pd.DataFrame(rows)
    # 用已独立回放的组合校准两种滑点，防止在对照时改动了基础策略。
    accounts = pd.read_csv(ROOT / "adaptive" / "portfolio.csv")
    ref = accounts[accounts.slots == 10].copy()
    ref["样本"] = ref.source + "_" + ref.period
    base = df[(df["方案"] == "原排序") & (df["策略"] == COMBINED)]
    check = base.merge(
        ref, left_on=["样本", "单边滑点基点"], right_on=["样本", "slip_bps"], validate="1:1"
    )
    assert len(check) == len(PERIODS) * 2
    for field, key in (
        ("累计收益%", "total_pct"),
        ("最大回撤%", "max_dd_pct"),
        ("组合平仓", "trades"),
    ):
        np.testing.assert_allclose(check[field], check[key], rtol=0, atol=1e-6)
    path = ROOT / "sensitivity.csv"
    df.to_csv(path, index=False, float_format="%.4f", encoding="utf-8-sig", lineterminator="\n")
    if write:
        (ROOT.parents[1] / "docs" / "STRATEGY_SENSITIVITY.csv").write_bytes(path.read_bytes())
    print(path, len(df), "组对照，基础账户逐段一致", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="同时写入项目研究对照表")
    main(parser.parse_args().write)
