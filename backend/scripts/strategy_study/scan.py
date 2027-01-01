"""按交易日排序、选股、计费。开发、验证、留出分别执行，禁止平仓跨过分界。"""

from __future__ import annotations

import argparse
import json
import operator

import numpy as np
import polars as pl
from prepare import HORIZONS, ROOT, benchmark_path
from rules import BASE, candidates

SPLITS = {
    "early": ("2005-01-01", "2009-12-31"),
    "train": ("2010-01-01", "2017-12-31"),
    "validation": ("2018-01-01", "2022-12-31"),
    "holdout": ("2023-01-01", "2026-09-24"),
    "value_holdout": ("2023-01-01", "2026-03-03"),
    "recent": ("2026-09-25", "2026-12-31"),
}
OPS = {"<": operator.lt, "<=": operator.le, "==": operator.eq, ">=": operator.ge, ">": operator.gt}
EVENT_CAP = 10
FEE = 0.00025
VALUE_FIELDS = {"pe_ttm", "pb", "total_mv_yi"}


def with_valuations(frame, bench, first, last):
    """只使用同日、同代码且原价相符的估值。缺少行情匹配的股票不进入估值对照池。"""
    dates = bench["trade_date"][first : last + 1]
    calendar = pl.DataFrame({"day": np.arange(first, last + 1, dtype="int16"), "td": dates})
    valuations = (
        pl.scan_parquet(ROOT / "valuations.parquet")
        .filter(pl.col("td").is_between(pl.lit(dates[0]), pl.lit(dates[-1])))
        .select("symbol", "td", "o", "c", "pe_ttm", "pb", "total_mv_yi")
        .collect()
    )
    joined = frame.join(calendar, on="day").join(
        valuations, on=["symbol", "td"], how="inner", validate="m:1"
    )
    return joined.filter(
        (pl.col("raw_close") - pl.col("c")).abs() < 0.005,
        (pl.col("raw_open") - pl.col("o")).abs() < 0.005,
        pl.col("total_mv_yi") > 0,
    ).drop("td", "o", "c")


def load_year(source, year, bench, end, fields):
    """在当年各自的全沪深截面上打分。限制前十在看次日成交和持有收益之前完成。"""
    first = int(np.searchsorted(bench["trade_date"], f"{year}-01-01"))
    last = min(end, int(np.searchsorted(bench["trade_date"], f"{year + 1}-01-01")) - 1)
    blocks = sorted((ROOT / source).glob("block_*.parquet"))
    if not blocks:
        raise FileNotFoundError(f"{source} 尚未生成研究面板")
    schema = pl.read_parquet_schema(blocks[0])
    if source == "ths" and "has_risk_record" not in schema:
        raise ValueError("同花顺面板缺少风险记录标记，请先运行 prepare.py ths")
    selected = sorted(
        fields.intersection(schema.names())
        | {"symbol", "ret_20d", "volume_ratio", "day", "entry", "amount_ma20_yi"}
        | ({"raw_open", "raw_close"} if fields & VALUE_FIELDS else set())
        | {f"{k}{h}" for h in HORIZONS for k in ("fill", "stress", "end")}
    )
    # 分批解压多年分块，避免同一时刻展开全市场全部年份。合并后才按交易日统一排名。
    f = pl.concat(
        pl.scan_parquet(blocks[i : i + 4], low_memory=True)
        .filter(
            pl.col("day").is_between(first, last),
            pl.col("age") >= 60,
            ~pl.col("st"),
            pl.col("has_risk_record") if source == "ths" else pl.lit(True),
            pl.col("raw_close") >= 1.5,
        )
        .select(selected)
        .collect()
        for i in range(0, len(blocks), 4)
    )
    if not len(f):
        return {}
    f = f.with_columns(
        (pl.col("ret_20d").rank("average").over("day") / pl.len().over("day") * 100)
        .round(1)
        .alias("rps20")
    )
    if "is_main_board" in fields:
        f = f.filter(pl.col("symbol").str.contains(r"^(60[0-9]{4}\.SH|00[0-9]{4}\.SZ)$"))
    f = f.filter(
        pl.col("amount_ma20_yi").is_finite(),
        pl.col("amount_ma20_yi") >= 0.5,
    )
    if fields & VALUE_FIELDS:
        f = with_valuations(f, bench, first, last)
    f = f.with_columns(
        (
            60
            + pl.col("rps20") * 0.22
            + (pl.col("volume_ratio").cast(pl.Float64).round(2) * 4.5).clip(upper_bound=15)
        )
        .round(1)
        .alias("score")
    )
    f = f.sort(
        ["day", "score", "rps20", "ret_20d", "symbol"], descending=[False, True, True, True, False]
    )
    if not len(f):
        return {}
    arr = {k: f[k].to_numpy() for k in f.columns}
    for k in bench:
        if k.startswith("market_"):
            arr[k] = bench[k][arr["day"]]
    return arr


def picks(arr, rules, cap=EVENT_CAP, *, quiet_first=False):
    """当日信号按系统排序，买不到时在事件统计里保留拒单，绝不补用未来赢家。"""
    mask = None
    for field, op, value in rules:
        if (field, op, value) in BASE:
            continue
        x = arr[field]
        test = OPS[op](x, value) & np.isfinite(x)
        if mask is None:
            mask = test
        else:
            mask &= test
    idx = np.flatnonzero(mask) if mask is not None else np.arange(len(arr["day"]))
    if quiet_first:
        # 对照实验只改变入选顺序，保留同一日候选池。缺指标的证券排在最后。
        order = np.lexsort(
            (
                arr["symbol"][idx],
                arr["volatility_20d"][idx],
                arr["vol_ratio_20_60"][idx],
                arr["day"][idx],
            )
        )
        idx = idx[order]
    day = arr["day"][idx]
    if len(idx) <= cap:
        return idx
    take = np.r_[np.ones(cap, dtype=bool), day[cap:] != day[:-cap]]
    return idx[take]


def transaction_rates(day):
    """2008 年 9 月前双边征收印花税。早期券商费率不详，另加单边 6 个基点的成本压力。"""
    stamp = (
        0.002
        if day < "2005-01-24"
        else 0.003
        if "2007-05-30" <= day < "2008-04-24"
        else 0.001
        if day < "2023-08-28"
        else 0.0005
    )
    transfer = 0.00002 if day < "2022-04-29" else 0.00001
    if day < "2010-01-01":
        transfer += 0.0006
    return transfer + (stamp if day < "2008-09-19" else 0), transfer + stamp


def costs(bench):
    dates = bench["trade_date"]
    # 事件按等额 5 万元名义本金估计。组合另按实际整手数量和每笔最低 5 元计费。
    buy, sell = np.asarray([transaction_rates(d) for d in dates]).T
    # 滑点已在价格上下限内计入成交价。
    return 1 + FEE + buy, 1 - FEE - sell


def labels(arr, bench, end, h):
    day, entry = arr["day"], arr["entry"]
    buy, sell = costs(bench)
    exit_day = arr[f"end{h}"]
    available = day + 1 + h <= end
    closed = available & (entry == 0) & (exit_day <= end) & np.isfinite(arr[f"fill{h}"])
    i = day[closed] + 1
    j = exit_day[closed]
    ret = np.zeros(len(day))
    ret[closed] = ((1 + arr[f"fill{h}"][closed].astype(float)) * sell[j] / buy[i] - 1) * 100
    stress = np.zeros(len(day))
    stress[closed] = ((1 + arr[f"stress{h}"][closed].astype(float)) * sell[j] / buy[i] - 1) * 100
    alpha = np.zeros(len(day))
    alpha[closed] = ret[closed] - (bench["close"][j] / bench["open"][i] - 1) * 100
    group = np.bincount(day, weights=ret)
    count = np.bincount(day, weights=closed)
    pool = group / np.maximum(1, count)
    return available, closed, ret, alpha, pool, stress


def year_stats(arr, bench, end, rules, year):
    idx = [picks(arr, spec) for spec in rules.values()]
    sel = np.concatenate(idx)
    ids = np.repeat(np.arange(len(idx)), [len(x) for x in idx])
    day = arr["day"][sel]
    state = arr["market_regime"][sel].astype(int)
    keys = ids * 3 + state + 1
    n = len(rules)
    summary = []
    names = np.repeat(list(rules), 4)

    def group(values):
        counts = np.bincount(keys, weights=values, minlength=3 * n).reshape(n, 3)
        return np.column_stack((counts, counts.sum(axis=1))).ravel()

    for h in HORIZONS:
        available, closed, ret, alpha, pool, stress = labels(arr, bench, end, h)
        valid = available[sel]
        done = closed[sel]
        dates = day[done].astype(np.int64) + ids[done] * len(bench["close"])
        distinct = np.zeros(len(day), dtype=bool)
        if len(dates):
            distinct[done] = np.r_[True, dates[1:] != dates[:-1]]
        net = ret[sel]
        data = {
            "year": np.full(n * 4, year),
            "name": names,
            "regime": np.tile([-1, 0, 1, 9], n),
            "hold": np.full(n * 4, h),
            "signals": group(valid),
            "limit_skip": group(valid & (arr["entry"][sel] == 1)),
            "absent": group(valid & (arr["entry"][sel] == 2)),
            "unclosed": group(valid & (arr["entry"][sel] == 0) & ~done),
            "trades": group(done),
            "days": group(distinct),
            "wins": group(net > 0),
            "pnl": group(net),
            "stress_pnl": group(stress[sel]),
            "alpha": group(alpha[sel]),
            "relative": group(net - pool[day] * done),
            "gain": group(np.maximum(net, 0)),
            "loss": group(np.maximum(-net, 0)),
            "delays": group(done & (arr[f"end{h}"][sel] > day + 1 + h)),
        }
        summary.append(pl.DataFrame(data))
    return pl.concat(summary)


def aggregate(years):
    stats = (
        years.with_columns(
            (pl.col("pnl") > 0).cast(pl.Int32).alias("positive_years"),
            (pl.col("trades") > 0).cast(pl.Int32).alias("years"),
        )
        .drop("year")
        .group_by(["name", "regime", "hold"])
        .sum()
        .filter(pl.col("trades") > 0)
    )
    return stats.with_columns(
        (pl.col("wins") / pl.col("trades") * 100).alias("win_pct"),
        (pl.col("pnl") / pl.col("trades")).alias("mean_pct"),
        (pl.col("alpha") / pl.col("trades")).alias("vs_300"),
        (pl.col("relative") / pl.col("trades")).alias("vs_pool"),
        (pl.col("gain") / pl.col("loss")).alias("profit_factor"),
        (
            (pl.col("pnl") - 100 * pl.col("unclosed")) / (pl.col("trades") + pl.col("unclosed"))
        ).alias("loss_bound"),
        (pl.col("stress_pnl") / pl.col("trades")).alias("stress_pct"),
    ).sort(["regime", "name", "hold"])


def run(source, split, *, study_dir=ROOT, spec=None, frozen_only=False):
    if (source == "early") != (split == "early") or (split == "recent" and source != "ths"):
        raise ValueError("指定时段与数据源不匹配")
    if frozen_only or split in {"holdout", "value_holdout", "recent", "early"}:
        # 留出段只运行已经冻结的策略和事先列入的对照，不在留出数据上寻优。
        frozen = json.loads((study_dir / "shortlist.json").read_text(encoding="utf8"))
        spec = {item["name"]: [tuple(rule) for rule in item["rules"]] for item in frozen.values()}
    elif spec is None:
        spec = candidates()
    start, stop = SPLITS[split]
    fields = universe_fields(spec)
    b = pl.read_parquet(benchmark_path(source))
    bench = {k: b[k].to_numpy() for k in b.columns}
    end = int(np.searchsorted(bench["trade_date"], stop, side="right")) - 1
    out = study_dir / f"{source}_{split}"
    out.mkdir(exist_ok=True)
    (out / "rules.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf8")
    stats = []
    for year in range(int(start[:4]), int(stop[:4]) + 1):
        arr = load_year(source, year, bench, end, fields)
        if not arr:
            continue
        if split == "recent":
            after = bench["trade_date"][arr["day"]] >= start
            arr = {k: v[after] for k, v in arr.items()}
        print(source, year, len(arr["day"]), flush=True)
        stats.append(year_stats(arr, bench, end, spec, year))
        del arr
    years = pl.concat(stats)
    if frozen_only or split in {"holdout", "value_holdout", "recent", "early"}:
        selected = pl.DataFrame(
            [
                {"name": item["name"], "regime": item["regime"], "hold": item["hold"]}
                for item in frozen.values()
            ]
        )
        years = years.join(selected, on=["name", "regime", "hold"], how="semi")
    years.write_parquet(out / "years.parquet")
    summary = aggregate(years)
    summary.write_csv(out / "summary.csv", float_precision=6, include_bom=True)
    print(split, len(spec), len(summary), flush=True)


def universe_fields(spec):
    """同一次比较必须共享股票池，不允许因某条规则改变其他规则的基准。"""
    if not spec:
        raise ValueError("没有待检验的规则")
    boards = {("is_main_board", "==", 1) in conditions for conditions in spec.values()}
    fields = {k for r in spec.values() for k, _, _ in r}
    if len(boards) != 1 or ("is_main_board" in fields and False in boards):
        raise ValueError("同一次实验的主板范围不一致")
    return fields


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", choices=["ths", "pit", "early"])
    parser.add_argument("split", choices=SPLITS)
    args = parser.parse_args()
    run(args.source, args.split)
