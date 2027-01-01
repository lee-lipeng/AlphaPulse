"""在打开留出段前锁定开发样本的候选和对照，不以留出段排名替换任何条件。"""

from __future__ import annotations

import json

import pandas as pd
from prepare import ROOT
from rules import as_dsl, candidates

# 人工按逻辑和市况去除大量相似参数；并非在数万个结果里展示最高胜率。
CANDIDATES = [
    ("W_shrink", "绿柱.9.缩量", -1, 5),
    ("W_turn", "绿柱.9.轻换手", -1, 5),
    ("W_macd", "ret_3d.-8.绿柱缩短", -1, 3),
    ("W_streak", "昨日连板.10.断板", -1, 1),
    ("W_quiet", "昨日连板.12.缩量", -1, 1),
    ("W_deep", "反弹.market_bias20.-3.ret_20d.-20.缩量", -1, 20),
    ("S_trend", "回踩.2.5.15.4", 1, 10),
    ("S_pull", "回踩.2.8.20.4", 1, 5),
    ("S_quiet", "回踩.2.10.4", 1, 5),
    ("N_bias", "偏离.1.5.6.1.2", 0, 5),
    ("N_quiet", "偏离.2.9.0.8", 0, 5),
    ("N_fast", "反弹.market_bias20.-2.bias20.-8.缩量", 0, 3),
    ("A_turn", "绿柱.9.轻换手", 9, 5),
    ("A_vol", "绿柱.10.温和量", 9, 5),
    ("A_shrink", "绿柱.9.缩量", 9, 5),
]

# S 点固定持有仅检查该信号之后的市场路径，实际离场另做 B→S 的次日开盘验证。
CONTROLS = [
    ("V_screen", "boll_v2_screen.原型", 9, 5),
    ("V_buy", "boll_v2_buy.原型", 9, 5),
    ("V_sell", "boll_v2_sell.原型", 9, 5),
    ("V_screen20", "boll_v2_screen.原型", 9, 20),
    ("V_buy20", "boll_v2_buy.原型", 9, 20),
    ("B_first", "首板.原型", 9, 1),
    ("B_second", "二板.原型", 9, 1),
    ("B_higher", "三板及以上.原型", 9, 1),
    ("B_break", "炸板.原型", 9, 1),
    ("B_follow", "连板后.原型", 9, 1),
    ("T_trix", "trix_cross_up.低波缩量2.5", 0, 20),
    ("T_bbi", "bbi_cross_up.原型", 9, 5),
    ("T_macd", "macd_cross_up.原型", 9, 5),
    ("T_kdj", "kdj_cross_up.原型", 9, 5),
    ("T_boll", "boll_reclaim_lower.顺势", -1, 5),
    ("T_high", "break_high20.原型", 9, 5),
]


def passes_event(row, split):
    """阈值在打开留出段前固定，验证段后不再调参。"""
    return (
        row["trades"] >= (120 if split in {"holdout", "value_holdout"} else 150)
        and row["days"] >= 40
        and row["positive_years"] >= (4 if split == "train" else 3)
        and row["win_pct"] >= 52
        and row["mean_pct"] >= 0.3
        and row["profit_factor"] >= 1.1
        and row["vs_pool"] >= 0.1
        and row["vs_300"] > 0
        and row["loss_bound"] > 0
        and row["stress_pct"] > 0
    )


def passes_portfolio(portfolios):
    # 资金曲线还要能经受单边滑点翻倍、仓位数减半。回撤按每日收盘权益计算。
    base = portfolios[(portfolios.slots == 10) & (portfolios.slip_bps == 10)]
    if len(base) != 1 or len(portfolios) != 3:
        return False
    row = base.iloc[0]
    return (
        row.trades >= 50
        and row.win_pct >= 50
        and row.max_dd_pct >= -35
        and row.writeoff_pct > 0
        and portfolios.total_pct.min() > 0
    )


def freeze():
    universe = candidates()
    chosen = {}
    for key, name, regime, hold in CANDIDATES + CONTROLS:
        spec = universe[name]
        chosen[key] = dict(
            name=name,
            regime=regime,
            hold=hold,
            rules=spec,
            dsl=as_dsl(spec, None if regime == 9 else regime),
            candidate=key in {x[0] for x in CANDIDATES},
        )
    for split in ("train", "validation"):
        df = pd.read_csv(ROOT / ("pit_" + split) / "summary.csv").set_index(
            ["name", "regime", "hold"]
        )
        for key, name, regime, hold in CANDIDATES:
            if not passes_event(df.loc[(name, regime, hold)], split):
                raise ValueError(f"开发段未通过 {key} {split}")
    path = ROOT / "shortlist.json"
    if path.exists() and json.loads(path.read_text(encoding="utf8")) != json.loads(
        json.dumps(chosen)
    ):
        raise ValueError("冻结规则已存在，请在新的研究目录中开展新的实验")
    path.write_text(json.dumps(chosen, ensure_ascii=False, indent=2), encoding="utf8")
    print(path, len(CANDIDATES), "candidates", len(CONTROLS), "controls", flush=True)


if __name__ == "__main__":
    freeze()
