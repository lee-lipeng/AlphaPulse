"""从冻结明细重新核算四轮研究和跨板块对照，生成便于审阅的中文 CSV。"""

from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd
import polars as pl
from cases import DEST, render
from freeze import passes_event, passes_portfolio
from prepare import ROOT, benchmark_path
from scan import SPLITS

STUDIES = {
    "": "量价与对照",
    "defensive": "防御与反转",
    "trend": "趋势与震荡",
    "valuation": "估值与量价",
    "wide": "沪深扩池复核",
}
STATES = {-1: "弱市", 0: "震荡", 1: "强市", 9: "全部"}
PERIODS = {
    "early_early": "早期压力",
    "pit_train": "开发",
    "pit_validation": "验证",
    "pit_holdout": "后段复核",
    "pit_value_holdout": "估值后段复核",
    "ths_holdout": "同花顺重叠核对",
    "ths_recent": "末季补测",
}


def close(a, b, tol=2e-6):
    np.testing.assert_allclose(a, b, atol=tol, rtol=0, equal_nan=True)


def detail(folder, period):
    """事件按信号统计，组合只按真实成交统计。无样本保持为空。"""
    directory = ROOT / folder
    p = directory / period
    source, split = period.split("_", 1)
    first, last = SPLITS[split]
    benchmark = pd.DataFrame(
        pl.read_parquet(benchmark_path(source)).to_dict(as_series=False)
    ).set_index("trade_date")
    dates = benchmark.index.to_numpy()
    days = dates[(dates >= first) & (dates <= last)]
    frozen = json.loads((directory / "shortlist.json").read_text(encoding="utf8"))
    candidates = frozen
    if folder in ("defensive", "trend", "valuation") and period in ("pit_train", "pit_validation"):
        candidates = json.loads((directory / "development.json").read_text(encoding="utf8"))
    events = pd.DataFrame(pl.read_parquet(p / "events.parquet").to_dict(as_series=False))
    stats = pd.read_csv(p / "summary.csv").set_index(["name", "regime", "hold"])
    accounts = pd.read_csv(p / "portfolio.csv")
    intervals = pd.read_csv(p / "monthly_bootstrap.csv").set_index("id")
    trades = pd.read_csv(p / "deals.csv")
    nav = pd.read_csv(p / "nav.csv")
    assert not events.duplicated(["id", "signal", "symbol"]).any()
    assert events.groupby(["id", "signal"]).size().le(10).all()
    assert (events.signal >= first).all() and (events.entry_date <= last).all()
    assert set(events.status) <= {"closed", "unclosed", "limit", "absent"}
    day = pd.Series(np.arange(len(days)), index=days)
    assert (events.entry_date.map(day) - events.signal.map(day) == 1).all()
    horizons = events.id.map({k: v["hold"] for k, v in candidates.items()})
    assert (events.eligible == (events.entry_date.map(day) + horizons < len(days))).all()
    closed = events[events.status == "closed"]
    assert closed.exit_date.between(first, last).all() and closed.return_pct.notna().all()
    assert (
        closed.exit_date.map(day) - closed.entry_date.map(day)
        >= closed.id.map({k: v["hold"] for k, v in candidates.items()})
    ).all()
    # 确认无重复持仓、同日回转、百股不足、资金超用或按信号日收盘成交。
    assert (
        (trades.buy < trades.sell).all()
        and trades.buy.ge(first).all()
        and trades.sell.le(last).all()
    )
    assert ((trades.qty > 0) & (trades.qty % 100 == 0)).all()
    assert not (trades.symbol.str.startswith(("688", "689")) & (trades.qty < 200)).any()
    previous = (
        trades.sort_values(["id", "symbol", "buy"])
        .groupby(["id", "symbol"])
        .sell.shift()
        .reindex(trades.index)
    )
    assert (previous.isna() | (previous < trades.buy)).all()
    if len(trades):
        close(trades.sale - trades.cost, trades.pnl)
        close((trades.sale / trades.cost - 1) * 100, trades.return_pct, 1e-5)
    trade_match = trades.assign(key=trades.id.str.replace(r"_S$", "", regex=True)).merge(
        events[["id", "symbol", "entry_date", "exit_date", "status"]].rename(
            columns={"id": "key", "entry_date": "buy"}
        ),
        on=["key", "symbol", "buy"],
        how="left",
        validate="m:1",
    )
    assert trade_match.status.isin(["closed", "unclosed"]).all()
    fixed = trade_match[~trade_match.id.str.endswith("_S")]
    assert (fixed.sell == fixed.exit_date).all()
    assert nav.positions.between(0, 10).all() and nav.invested.between(-1e-6, 1.000001).all()
    base = accounts[(accounts.slots == 10) & (accounts.slip_bps == 10)].set_index("id")
    assert not base.index.duplicated().any()
    expected = set(candidates)
    expected.update(key + "_S" for key in ("V_buy20", "V_screen20") if key in candidates)
    assert set(base.index) == expected, f"{p} 与冻结组合清单不一致"
    records = []
    for key, account in base.iterrows():
        sid = key.removesuffix("_S")
        item = candidates[sid]
        name, regime, h = item["name"], item["regime"], item["hold"]
        curve = nav[nav.id == key]
        np.testing.assert_array_equal(curve.date, days)
        close((curve.nav.iloc[-1] - 1) * 100, account.total_pct, 0.0001)
        close((curve.nav / curve.nav.cummax() - 1).min() * 100, account.max_dd_pct, 0.00022)
        tx = trades[trades.id == key]
        assert len(tx) == account.trades
        assert int(curve.positions.iloc[-1]) == account.unclosed
        if len(tx):
            close(100 * (tx.pnl > 0).mean(), account.win_pct)
        close(
            (tx.pnl.sum() + account.open_pnl - account.delist_cost) / 5000.0,
            account.total_pct,
            0.0001,
        )
        all_signals = events[events.id == sid]
        sub = all_signals[all_signals.eligible.astype(bool)]
        fills = sub[sub.status == "closed"]
        sub_accounts = accounts[accounts.id == key]
        record = {
            "实验": STUDIES[folder],
            "编号": key,
            "条件": name,
            "阶段": STATES[regime],
            "持有期": h,
            "退出": "S点次日开盘或到期" if key != sid else "到期收盘",
            "数据段": PERIODS[period],
            "首日": days[0],
            "末日": days[-1],
            "交易日数": len(days),
            "范围": "扩池对照"
            if folder == "wide"
            else "开发未过"
            if sid not in frozen
            else "候选"
            if item["candidate"]
            else "基准对照",
            "组合平仓数": int(account.trades),
            "组合胜率%": account.win_pct,
            "组合累计收益%": account.total_pct,
            "折年收益%": account.cagr_pct,
            "最大回撤%": account.max_dd_pct,
            "平均仓位%": account.invested_pct,
            "组合未平仓": int(account.unclosed),
            "组合未平仓浮盈亏元": account.open_pnl,
            "退市零回收核销数": int(account.delisted),
            "核销成本元": account.delist_cost,
            "仅供组合的期末信号": len(all_signals) - len(sub),
            "未平仓归零后收益%": account.writeoff_pct,
            "选股条件": " AND ".join(
                f"{r['field']} {r['op']} {r['value']}" for r in item["dsl"]["rules"]
            ),
        }
        if key != sid:
            records.append(record)
            continue
        assert len(sub_accounts) == 3
        record.update(
            {
                "滑点20基点累计%": sub_accounts.loc[
                    sub_accounts.slip_bps == 20, "total_pct"
                ].item(),
                "5仓累计%": sub_accounts.loc[sub_accounts.slots == 5, "total_pct"].item(),
                "信号数": len(sub),
                "平仓事件": len(fills),
                "开盘涨停跳过": sum(sub.status == "limit"),
                "次日缺席": sum(sub.status == "absent"),
                "未平仓事件": sum(sub.status == "unclosed"),
            }
        )
        if not len(fills):
            assert (name, regime, h) not in stats.index
            records.append(record)
            continue
        r = stats.loc[(name, regime, h)]
        iv = intervals.loc[key]
        assert r.signals == len(sub) and r.trades == len(fills) and r.days == fills.signal.nunique()
        assert (
            r.unclosed == record["未平仓事件"]
            and r.absent == record["次日缺席"]
            and r.limit_skip == record["开盘涨停跳过"]
        )
        close(100 * (fills.return_pct > 0).mean(), r.win_pct)
        close(fills.return_pct.mean(), r.mean_pct)
        close(fills.vs_pool.mean(), r.vs_pool)
        close(fills.vs_300.mean(), r.vs_300)
        close(iv.return_pct, r.mean_pct)
        per_year = fills.groupby(fills.signal.str[:4]).return_pct.mean()
        assert sum(per_year > 0) == r.positive_years
        for suffix, code in (("", "沪深300"), ("1000", "中证1000")):
            if "open" + suffix not in benchmark:
                continue
            base_return = (
                fills.exit_date.map(benchmark["close" + suffix])
                / fills.entry_date.map(benchmark["open" + suffix])
                - 1
            ) * 100
            assert np.isfinite(base_return).all()
            excess = (fills.return_pct - base_return).mean()
            if not suffix:
                close(excess, r.vs_300)
            record[f"相对{code}百分点"] = excess
        record.update(
            {
                "盈利事件": int(r.wins),
                "信号日期数": int(r.days),
                "有交易年份": int(r.years),
                "正收益年份": int(r.positive_years),
                "事件胜率%": r.win_pct,
                "均净收益%": r.mean_pct,
                "相对同日池百分点": r.vs_pool,
                "净盈利合计除以净亏损绝对值": r.profit_factor,
                "延期卖出": int(r.delays),
                "胜率区间下限%": iv.win_pct_lo,
                "胜率区间上限%": iv.win_pct_hi,
                "均净收益区间下限%": iv.return_pct_lo,
                "均净收益区间上限%": iv.return_pct_hi,
                "等权信号日均收益%": fills.groupby("signal").return_pct.mean().mean(),
                "去掉最佳月均净收益%": drop_best(fills),
            }
        )
        if source == "pit":
            record.update(
                {
                    "事件达标": int(passes_event(r, split)),
                    "组合达标": int(passes_portfolio(sub_accounts)),
                }
            )
        records.append(record)
    print(folder or "primary", period, len(events), len(trades), flush=True)
    return records


def drop_best(fills):
    months = fills.signal.str[:7]
    if months.nunique() < 2:
        return None
    top = fills.groupby(months).return_pct.sum().idxmax()
    return fills.loc[months != top, "return_pct"].mean()


def main(*, write=False):
    rows = []
    for folder in STUDIES:
        for period in PERIODS:
            if folder == "valuation":
                if period in {"pit_holdout", "ths_holdout", "ths_recent"}:
                    continue
            elif period == "pit_value_holdout":
                continue
            rows.extend(detail(folder, period))
    df = pd.DataFrame(rows)
    df["选股条件"] = df.pop("选股条件")
    assert json.loads(render()) == json.loads(DEST.read_text(encoding="utf8"))
    target = ROOT / "evidence.csv"
    df.to_csv(target, index=False, encoding="utf-8-sig", float_format="%.4f", lineterminator="\n")
    if write:
        (ROOT.parents[1] / "docs/STRATEGY_RESULTS.csv").write_bytes(target.read_bytes())
    base = df[df["范围"].isin(["候选", "扩池对照"]) & df["事件达标"].notna()]
    gates = base.groupby(["实验", "编号"])[["事件达标", "组合达标"]].agg(["sum", "count"])
    print(
        "主样本三段全部达标",
        gates[(gates[("事件达标", "sum")] == 3) & (gates[("组合达标", "sum")] == 3)].index.tolist(),
    )
    print(len(df), "rows", int(df["组合平仓数"].sum()), "verified exits")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="同时更新项目文档中的汇总结果")
    main(write=parser.parse_args().write)
