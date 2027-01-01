"""从冻结的成交与统计文件生成可编辑研究案例。仅显式指定 --write 时更新前端样本。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd
import polars as pl
from prepare import ROOT

DEST = Path(__file__).resolve().parents[3] / "frontend/src/lib/screenerStudy.json"
EXAMPLES = [
    (
        "",
        "S_pull",
        "强市 · 强势股回调",
        "检验低波强势股的短期回调。信号较少，需结合平仓数和仓位解读。",
    ),
    (
        "trend",
        "T02",
        "震荡 · TRIX 上穿",
        "检验震荡市中的中期修复。页面的沪深 300 均线闸门可能过滤部分信号。",
    ),
    (
        "defensive",
        "D10",
        "弱市 · 单板缩量回撤",
        "弱市信号容易集中出现。请同时比较不同阶段的回撤，留意均线闸门对开仓的限制。",
    ),
    ("", "V_screen", "布林顶底 2.0 · 筛选公式", "单独检验视频筛选式，固定持有，未叠加主图 B 点。"),
    (
        "",
        "V_buy",
        "布林顶底 2.0 · 主图 B 点",
        "主图 B 点触发后固定持有。S 点离场对照另见研究报告。",
    ),
    (
        "",
        "B_first",
        "短线 · 首板",
        "首板在收盘后确认。开盘涨停的信号不假定能成交。",
    ),
    ("", "B_second", "短线 · 二连板", "仅检验二板收盘确认后次日可买入的机会。"),
    (
        "",
        "B_higher",
        "短线 · 三板及以上",
        "封板延续不代表次日追入可以获利，需结合开盘涨停跳过数解读。",
    ),
]


PERIODS = (
    ("pit_holdout", "后段复核 · 2023.01 至 2026.09.24"),
    ("pit_train", "开发 · 2010 至 2017"),
    ("pit_validation", "验证 · 2018 至 2022"),
    ("early_early", "早期压力 · 2005 至 2009"),
    ("ths_holdout", "同花顺核对 · 2023.01 至 2026.09.24"),
    ("ths_recent", "同花顺补测 · 2026.09.25 至年底"),
)


def series(root, key):
    results = []
    for period, label in PERIODS:
        data = root / period
        # 简单复算平仓统计，避免交叉读取其他参数、持有期或压力仓位的结果。
        signals = (
            pl.scan_parquet(data / "events.parquet")
            .filter(pl.col("id") == key)
            .select("return_pct", "eligible", "status")
            .collect()
        )
        eligible = signals.filter(pl.col("eligible"))
        events = eligible.filter(pl.col("status") == "closed")["return_pct"]
        accounts = pd.read_csv(data / "portfolio.csv")
        account = accounts[
            (accounts.id == key) & (accounts.slots == 10) & (accounts.slip_bps == 10)
        ].iloc[0]
        invested = bool(account.trades or account.unclosed or account.delisted)
        results.append(
            dict(
                period=period,
                label=label,
                events=len(events),
                wins=int((events > 0).sum()),
                blocked=int((eligible["status"] == "limit").sum()),
                absent=int((eligible["status"] == "absent").sum()),
                pending=int((eligible["status"] == "unclosed").sum()),
                tail=len(signals) - len(eligible),
                eventWin=round(float((events > 0).mean()) * 100, 2) if len(events) else None,
                avgNet=round(float(events.mean()), 2) if len(events) else None,
                trades=int(account.trades),
                portfolioWin=round(float(account.win_pct), 2) if account.trades else None,
                total=round(float(account.total_pct), 2) if invested else None,
                drawdown=round(float(account.max_dd_pct), 2) if invested else None,
                unclosed=int(account.unclosed),
                delisted=int(account.delisted),
                writeoff=round(float(account.writeoff_pct), 2) if invested else None,
            )
        )
    return results


def render():
    rows = []
    for directory, key, name, note in EXAMPLES:
        root = ROOT / directory
        item = json.loads((root / "shortlist.json").read_text(encoding="utf8"))[key]
        rows.append(
            dict(
                id=key,
                name=name,
                note=note,
                hold=item["hold"],
                periods=series(root, key),
                rules=item["dsl"]["rules"],
            )
        )
    return json.dumps(rows, ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    if parser.parse_args().write:
        DEST.write_text(render(), encoding="utf8")
    elif json.loads(DEST.read_text(encoding="utf8")) != json.loads(render()):
        raise ValueError("前端研究案例与回测结果不一致")
    print("复核案例", len(EXAMPLES))
