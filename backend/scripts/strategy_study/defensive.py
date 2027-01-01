"""分组研究。开发期仅用 2010 至 2022 年，每项实验单独冻结。"""

from __future__ import annotations

import argparse
import hashlib
import json

import pandas as pd
from freeze import passes_event, passes_portfolio
from portfolio import run as simulate
from prepare import ROOT
from rules import BASE, as_dsl, candidates
from scan import run as scan

STUDY = ROOT / "defensive"

# 首次打开复核段时的开发清单摘要和入选编号。修正成交模型后仍复跑同一批，
# 以便识别哪些旧候选已失效。不得用新结果挑选替补进入原留出段。
ORIGINAL_SELECTION = {
    "defensive": (
        "646d528a4405987e8ea693c957122e467d9a1295ff47877cb7b56efdb31efa5b",
        ("D01", "D02", "D04", "D07", "D08", "D10"),
    ),
    "trend": (
        "ab177626f363c7f3141f753b8c40194f49e2b73ed8e563180f0cee6ec5ac00dd",
        ("T01", "T02", "T03"),
    ),
    "valuation": (
        "763b6b11c5bb7c9da316dead7d245665e7367cacf137094bd500f4ea1488d081",
        ("V01", "V02", "V03", "V05", "V10", "V12", "V16", "V21"),
    ),
}


def original_selection(name, development):
    digest, keys = ORIGINAL_SELECTION[name]
    if hashlib.sha256(json.dumps(development, sort_keys=True).encode()).hexdigest() != digest:
        raise ValueError(f"{name} 开发条件与原冻结版本不同，无法作同批复核")
    return {key: development[key] for key in keys}


def hypotheses():
    """无逐笔数据，开盘缺口和日内涨跌只刻画整根日线，不声称测到了盘中资金流。"""
    patterns = {
        "缺口修复": [("gap_open_pct", "<=", -2), ("intraday_ret", ">=", 1)],
        "低开收稳": [("gap_open_pct", "<=", -1), ("close_position", ">=", 65)],
        "跳空回落": [("gap_open_pct", ">=", 1), ("intraday_ret", "<=", -3)],
        "日内回撤": [("intraday_ret", "<=", -3), ("gap_open_pct", ">=", -0.5)],
        "日内急跌": [("intraday_ret", "<=", -5)],
        "缩量阴线": [("intraday_ret", "<=", -2), ("vol_ratio_prev", "<=", 0.8)],
        "下影承接": [("lower_shadow_pct", ">=", 45), ("ret_5d", "<=", -3)],
        "低位中阳": [("ret_20d", "<=", -8), ("intraday_ret", ">=", 2)],
        "近低缩幅": [("dist_low20_pct", "<=", 2), ("amplitude_pct", "<=", 3)],
        "下轨触碰": [("boll_touch_lower", "==", 1), ("intraday_ret", ">=", 0)],
        "下轨内侧": [("boll_pct_b", ">=", 0), ("boll_pct_b", "<=", 0.15)],
        "负乖离": [("bbi_bias", "<=", -4)],
        "多空均线": [("bbi_cross_up", "==", 1), ("ret_20d", "<=", 0)],
        "短期超卖": [("rsi6", "<=", 20)],
        "弱势摆动": [("kdj_j", "<=", 0), ("cci14", "<=", -100)],
        "心理线": [("psy12", "<=", 25), ("ret_5d", "<=", -2)],
        "威廉超卖": [("wr10", ">=", 90), ("ret_10d", "<=", -5)],
        "四日收跌": [("down_days_5", ">=", 4), ("ret_5d", "<=", -5)],
        "十日超跌": [("ret_10d", "<=", -10)],
        "中期回落": [("bias60", "<=", -12)],
        "半年线回调": [("above_ma120", "==", 1), ("ret_5d", "<=", -4)],
        "趋势整理": [("ma60_slope_5d", ">", 0), ("ret_10d", "<=", -5)],
        "偏弱缩量": [("ret_20d", "<=", -6), ("vol_ratio_5_20", "<=", 0.75)],
        "低位箱体": [("ret_60d", "<=", -10), ("boll_width_pct", "<=", 12)],
        "强势窄幅": [("rps20", ">=", 80), ("amplitude_pct", "<=", 2)],
        "均线修复": [("ma5_cross_ma10", "==", 1), ("ret_60d", ">=", 5)],
        "回踩中轨": [("boll_cross_mid", "==", 1), ("ma60_slope_5d", ">", 0)],
        "视频主图": [("boll_v2_buy", "==", 1), ("ret_5d", "<=", 0)],
        "视频筛选": [("boll_v2_screen", "==", 1), ("volume_ratio", ">=", 1)],
        "首板回调": [("limit_up_count_10", "==", 1), ("ret_3d", "<=", -3)],
        "多板降温": [("limit_up_count_20", ">=", 2), ("ret_5d", "<=", -4)],
        "涨停后休整": [("limit_up_count_10", ">=", 1), ("down_days_5", ">=", 3)],
        "炸板收阳": [("limit_up_opened", "==", 1), ("intraday_ret", ">", 0)],
        "低开续板": [("limit_up_streak", "==", 2), ("gap_open_pct", "<=", 2)],
    }
    safeguards = {
        "低波": [("volatility_20d", "<=", 1.8)],
        "中期低波": [("volatility_60d", "<=", 2.2)],
        "波动收敛": [("volatility_5d", "<=", 1.5), ("volatility_60d", "<=", 3)],
        "量能收敛": [("vol_ratio_20_60", "<=", 0.7)],
        "近期缩额": [("amount_ratio_5_20", "<=", 0.7)],
        "低波低量": [("volatility_20d", "<=", 2.5), ("volume_ratio", "<=", 1)],
        "成交平淡": [("amount_ma20_yi", "<=", 1.5), ("volume_ratio", "<=", 1.2)],
        "非放量": [("volume_ratio", "<=", 1.2), ("limit_down", "==", 0)],
        "资金承接": [("cmf20", ">=", 0), ("vol_ratio_prev", "<=", 1)],
        "无近期封板": [("limit_up_count_10", "==", 0), ("limit_down", "==", 0)],
        "相对弱势": [("rps20", "<=", 30), ("limit_down", "==", 0)],
        "低振幅": [("boll_width_pct", "<=", 10)],
    }
    filters = {
        "温和波动": [("market_volatility_20d", "<=", 1.5)],
        "低波环境": [("market_volatility_20d", "<=", 1.0)],
        "止跌": [("market_ret_5d", ">=", 0), ("market_ret_20d", "<=", 0)],
        "缓跌": [("market_ret_5d", "<=", -1), ("market_ret_5d", ">=", -4)],
        "中期偏强": [("market_above_ma60", "==", 1)],
        "短期承压": [("market_bias20", "<=", 0), ("market_ret_20d", ">=", -5)],
    }
    return combinations(patterns, safeguards, filters)


def trend_hypotheses():
    """单独检验强市和震荡市的价量配合，避免与前两批使用同一组条件。"""
    patterns = {
        "主图回升": [("boll_v2_buy", "==", 1)],
        "选股回升": [("boll_v2_screen", "==", 1)],
        "中轨上穿": [("boll_cross_mid", "==", 1)],
        "下轨收复": [("boll_reclaim_lower", "==", 1)],
        "上轨放量": [("boll_break_upper", "==", 1), ("volume_ratio", ">=", 1.5)],
        "抛物转强": [("sar_cross_up", "==", 1)],
        "均线差转强": [("dma_cross_up", "==", 1)],
        "三重平滑转强": [("trix_cross_up", "==", 1)],
        "心理线转强": [("psy_cross_up", "==", 1)],
        "分歧转强": [("after_limit_up", "==", 1), ("intraday_ret", ">=", 1)],
        "首次连板": [("limit_up_streak", "==", 2), ("limit_up_one_price", "==", 0)],
        "缩量首板": [("limit_up_first", "==", 1), ("vol_ratio_prev", "<=", 1)],
        "低开翻红": [("gap_open_pct", "<=", -1), ("pct_chg", ">", 0)],
        "回落十字": [
            ("ret_3d", "<=", -3),
            ("intraday_ret", ">=", -0.5),
            ("intraday_ret", "<=", 0.5),
        ],
        "短期超跌": [("bias5", "<=", -4), ("down_days_5", ">=", 3)],
        "中期回调": [("ret_5d", "<=", -5), ("ma20_slope_5d", ">", 0)],
        "强势回调": [("ret_60d", ">=", 15), ("ret_3d", "<=", -3)],
        "回撤缩量": [("drawdown_60d", "<=", -15), ("vol_ratio_5_20", "<=", 0.8)],
        "低位回撤": [("dist_low20_pct", "<=", 3), ("ret_3d", "<=", -6)],
        "缩量连阴": [("down_days_5", ">=", 4), ("volume_ratio", "<=", 0.75)],
        "量价背离": [("obv_above_ma30", "==", 1), ("ret_10d", "<=", -3)],
        "绿柱修复": [("macd_green_shrinking", "==", 1), ("ret_5d", "<=", -3)],
        "三线同向": [
            ("bbi_bias", ">", 0),
            ("macd_red_growing", "==", 1),
            ("ma60_slope_5d", ">", 0),
        ],
        "震荡转强": [("kdj_cross_up", "==", 1), ("kdj_j", "<=", 35)],
    }
    filters = {
        "趋势有序": [("ma60_slope_5d", ">", 0), ("volatility_20d", "<=", 2.5)],
        "高位低波": [("rps20", ">=", 75), ("volatility_20d", "<=", 2)],
        "低位低波": [("rps20", "<=", 30), ("volatility_60d", "<=", 2.5)],
        "半年支撑": [("above_ma120", "==", 1), ("volume_ratio", "<=", 1)],
        "季线支撑": [("above_ma60", "==", 1), ("volatility_60d", "<=", 2)],
        "短期回落": [("rps20", "<=", 25), ("ret_60d", ">=", 0)],
        "季内强势": [("ret_60d", ">=", 10), ("vol_ratio_5_20", "<=", 1)],
        "低量低波": [("volatility_20d", "<=", 2), ("vol_ratio_20_60", "<=", 0.9)],
        "平量窄幅": [("boll_width_pct", "<=", 15), ("vol_ratio_prev", "<=", 1.1)],
        "量能承接": [("cmf20", ">=", 0), ("volatility_20d", "<=", 2)],
        "平稳放量": [("vol_ratio_20_60", ">=", 1.1), ("volatility_20d", "<=", 2.5)],
        "活跃主板": [("amount_ma20_yi", ">=", 2), ("volume_ratio", "<=", 1.25)],
        "成交收缩": [("amount_ma20_yi", "<=", 2), ("amount_ratio_5_20", "<=", 0.85)],
        "低位放量": [("rps20", "<=", 35), ("volume_ratio", ">=", 1.4)],
    }
    market = {
        "未过热": [("market_ret_5d", "<=", 2)],
        "指数回调": [("market_ret_5d", "<=", 0)],
        "窄幅上行": [("market_volatility_20d", "<=", 1), ("market_ret_5d", ">=", 0)],
        "偏离均线": [("market_bias20", "<=", -1)],
        "季线上方": [("market_above_ma60", "==", 1), ("market_bias20", "<=", 2)],
        "波动温和": [("market_volatility_20d", "<=", 1.25)],
        "指数平稳": [("market_ret_5d", ">=", -1), ("market_ret_5d", "<=", 1)],
    }
    earlier = {tuple(sorted(r)) for g in (candidates(), hypotheses()) for r in g.values()}
    return {
        k: v
        for k, v in combinations(patterns, filters, market).items()
        if tuple(sorted(v)) not in earlier
    }


def combinations(patterns, safeguards, filters):
    grid = {}
    seen = set()
    for name, pattern in patterns.items():
        for gate, safety in safeguards.items():
            for state, env in filters.items():
                rules = list(dict.fromkeys(BASE + pattern + safety + env))
                sig = tuple(sorted(rules))
                if sig in seen or not consistent(rules):
                    continue
                seen.add(sig)
                grid[f"{name}.{gate}.{state}"] = rules
    return grid


def consistent(rules):
    """剔除同一字段上相互矛盾的上下界。"""
    for key in {r[0] for r in rules}:
        bounds = [(op, v) for k, op, v in rules if k == key]
        low = max((v for op, v in bounds if op in (">", ">=", "==")), default=-float("inf"))
        high = min((v for op, v in bounds if op in ("<", "<=", "==")), default=float("inf"))
        if high < low or (high == low and ((">", low) in bounds or ("<", high) in bounds)):
            return False
    return True


def develop(folder, grid):
    folder.mkdir(exist_ok=True)
    for split in ("train", "validation"):
        scan("pit", split, study_dir=folder, spec=grid)


def shortlist(folder, grid, *, trend=False, prefix="D", replay=False):
    """预先规定按最弱分段、独立信号日、净超额排序，每种市况每个形态保留一组。"""
    approved = []
    keys = ["name", "regime", "hold"]
    for split in ("train", "validation"):
        df = pd.read_csv(folder / ("pit_" + split) / "summary.csv")
        if trend:
            df = df[df.regime.isin([0, 1])]
        df = df[df.apply(passes_event, axis=1, split=split)]
        approved.append(df.set_index(keys))
    dev = pd.concat(approved, axis=1, join="inner", keys=["train", "validation"])
    floor = pd.DataFrame(
        {
            k: dev.xs(k, axis=1, level=1).min(axis=1)
            for k in ("win_pct", "mean_pct", "vs_pool", "days", "profit_factor")
        }
    ).reset_index()
    floor["family"] = floor.name.str.split(".").str[0]
    floor["score"] = floor.win_pct + floor.vs_pool.clip(upper=2) + floor.days.clip(upper=180) / 90
    selected = (
        floor.sort_values(["score", "days", "name", "hold"], ascending=[False, False, True, True])
        .drop_duplicates(["regime", "family"])
        .groupby("regime", sort=True)
        .head(8)
    )
    chosen = {}
    for row in selected.itertuples():
        name, regime, hold = row.name, row.regime, row.hold
        rules = grid[name]
        key = ("T" if trend else prefix) + f"{len(chosen) + 1:02d}"
        chosen[key] = dict(
            name=name,
            regime=regime,
            hold=hold,
            rules=rules,
            candidate=True,
            dsl=as_dsl(rules, None if regime == 9 else regime),
        )
    print("event pass", len(floor), "distinct", len(chosen), flush=True)
    original = original_selection(folder.name, chosen) if replay else None
    floor.to_csv(folder / "event_pass.csv", index=False, encoding="utf-8-sig")
    (folder / "development.json").write_text(
        json.dumps(chosen, ensure_ascii=False, indent=1), encoding="utf8"
    )
    for split in ("train", "validation"):
        if not chosen:
            break
        simulate("pit", split, selection="development.json", study_dir=folder)
        accounts = pd.read_csv(folder / ("pit_" + split) / "portfolio.csv")
        chosen = {k: v for k, v in chosen.items() if passes_portfolio(accounts[accounts.id == k])}
    print("portfolio pass", len(chosen), flush=True)
    if original is not None:
        print("原名单中不再达标", sorted(original.keys() - chosen.keys()), flush=True)
        chosen = original
    frozen = folder / "shortlist.json"
    data = json.dumps(chosen, ensure_ascii=False, indent=1)
    if frozen.exists() and frozen.read_text(encoding="utf8") != data:
        raise ValueError("不得用新参数覆盖冻结策略")
    frozen.write_text(data, encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=["development", "review", "early", "recent"])
    parser.add_argument("--trend", action="store_true", help="单独检验强市和震荡市")
    parser.add_argument("--replay", action="store_true", help="同批复核，沿用首次冻结编号")
    args = parser.parse_args()
    folder = ROOT / "trend" if args.trend else STUDY
    if args.job == "development":
        grid = trend_hypotheses() if args.trend else hypotheses()
        develop(folder, grid)
        shortlist(folder, grid, trend=args.trend, replay=args.replay)
    elif not json.loads((folder / "shortlist.json").read_text(encoding="utf8")):
        print("开发与验证未通过，无需打开后续时段")
    else:
        for src, split in {
            "review": [("pit", "holdout"), ("ths", "holdout")],
            "early": [("early", "early")],
            "recent": [("ths", "recent")],
        }[args.job]:
            scan(src, split, study_dir=folder)
            simulate(src, split, study_dir=folder)
