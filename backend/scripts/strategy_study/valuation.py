"""独立估值实验。按同日原价核对，禁止把当前估值、名称和行业回填给过去。"""

from __future__ import annotations

import argparse
import hashlib
import json

from defensive import combinations, develop, shortlist
from portfolio import run as account
from prepare import ROOT, database
from scan import run as scan

FOLDER = ROOT / "valuation"
HASH = "0f34259467c41bebe04a47bfc86f492df1b6fd88c199a28835ed67ffeb110152"


def prepare():
    path = ROOT / "valuations.csv"
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != HASH:
            raise ValueError("估值数据版本不符")
    dest = ROOT / "valuations.parquet"
    tmp = dest.with_suffix(".tmp")
    with database() as db:
        db.execute(f"""
        COPY (
            SELECT code as symbol, date as td, open::DOUBLE as o,close::DOUBLE as c,
                prev_close::DOUBLE as pre, high_limit::DOUBLE as up, low_limit::DOUBLE as down,
                round(pe_ttm::DOUBLE,2) as pe_ttm,round(pb::DOUBLE,2) as pb,
                round(total_mv::DOUBLE/10000,2) as total_mv_yi,round(turnover_rate::DOUBLE,2) as turnover_rate
            FROM read_csv('{path}',all_varchar=true,header=true, nullstr=['','NaN','NA'])
            ORDER BY td,symbol
        ) TO '{tmp}' (FORMAT parquet, ROW_GROUP_SIZE 50000)
        """)
    check_source(tmp, dest)


def check_source(tmp, dest):
    """逐日检查同一股票的重复记录。只有全部投影字段一致才允许去重。"""
    with database() as db:
        db.execute(f"create view snapshot as from read_parquet('{tmp}')")
        db.execute("""
            create temp table duplicate_days as
            select td from snapshot group by td having count(distinct symbol)<>count(*)
        """)
        db.execute("""
            create temp table corrected as
            select distinct * from snapshot where td in (select td from duplicate_days)
        """)
        if db.execute(
            "select 1 from corrected group by symbol,td having count(*)>1 limit 1"
        ).fetchone():
            raise ValueError("同日估值存在冲突，不能任选一条")
        db.execute("""
            create view v as
            select * from snapshot where td not in (select td from duplicate_days)
            union all select * from corrected
        """)
        n, syms, days, start, end = db.execute(
            "select count(*),count(distinct symbol),count(distinct td),min(td),max(td) from v"
        ).fetchone()
        print("raw", n, syms, days, start, end, flush=True)
        if end != "2026-03-03" or start != "2005-01-04":
            raise ValueError("估值日期范围变化")
        print("duplicates", db.execute("select * from duplicate_days").fetchall(), flush=True)
        print("year,total,high_limit,turnover,pe,pb,mv", flush=True)
        for (
            row
        ) in db.execute("""select left(td,4),count(*),count(up),count(turnover_rate),count(pe_ttm),
                   count(pb),count(total_mv_yi) from v group by 1 order by 1""").fetchall():
            print(row, flush=True)
        print(
            "历史主板,同日匹配,开收盘不同,有市值,有PE,有PB",
            db.execute(f"""
            SELECT count(*),count(v.symbol), count_if(abs(p.c-v.c)>.005 or abs(p.o-v.o)>.005),
                   count(total_mv_yi),count(pe_ttm), count(pb)
            FROM '{ROOT / "pit.parquet"}' p LEFT JOIN v USING (symbol,td)
            WHERE p.td <= '2026-03-03' and left(p.symbol,2) in ('00','60')
        """).fetchone(),
            flush=True,
        )
        cleaned = dest.with_suffix(".clean")
        db.execute(f"COPY v TO '{cleaned}' (FORMAT parquet, ROW_GROUP_SIZE 50000)")
    cleaned.replace(dest)
    tmp.unlink()


def hypotheses():
    patterns = {
        "低波": [("volatility_20d", "<=", 1.8)],
        "中期低波": [("volatility_60d", "<=", 2)],
        "低换手": [("turnover_ma20", "<=", 1.5)],
        "平淡回调": [("ret_3d", "<=", -3), ("volume_ratio", "<=", 1)],
        "缩量回撤": [("ret_5d", "<=", -5), ("vol_ratio_5_20", "<=", 0.9)],
        "量能减弱": [("vol_ratio_20_60", "<=", 0.7), ("ret_20d", "<=", 0)],
        "单日下挫": [("pct_chg", "<=", -4), ("limit_down", "==", 0)],
        "相对低位": [("rps20", "<=", 20), ("volume_ratio", "<=", 1.2)],
        "低位企稳": [("ret_20d", "<=", -10), ("intraday_ret", ">=", 0)],
        "动量回撤": [("rps20", ">=", 80), ("ret_3d", "<=", -3)],
        "中期强势": [("ret_60d", ">=", 10), ("ret_5d", "<=", -2)],
        "回踩均线": [("bias20", "<=", 0), ("ma60_slope_5d", ">", 0)],
        "负乖离": [("bias20", "<=", -6)],
        "超卖": [("rsi6", "<=", 20)],
        "布林下轨": [("boll_touch_lower", "==", 1)],
        "布林收回": [("boll_reclaim_lower", "==", 1)],
        "视频筛选": [("boll_v2_screen", "==", 1)],
        "视频主图": [("boll_v2_buy", "==", 1)],
        "DMA上穿": [("dma_cross_up", "==", 1)],
        "TRIX上穿": [("trix_cross_up", "==", 1)],
        "BBI上穿": [("bbi_cross_up", "==", 1)],
        "首板": [("limit_up_first", "==", 1)],
        "二板": [("limit_up_streak", "==", 2)],
        "板后调整": [("limit_up_count_10", ">=", 1), ("ret_5d", "<=", -3)],
    }
    value = {
        "低市盈": [("pe_ttm", ">", 0), ("pe_ttm", "<=", 15)],
        "中低市盈": [("pe_ttm", ">", 0), ("pe_ttm", "<=", 30)],
        "温和估值": [("pe_ttm", ">=", 15), ("pe_ttm", "<=", 40)],
        "低市净": [("pb", ">", 0), ("pb", "<=", 1.5)],
        "中低市净": [("pb", ">", 0), ("pb", "<=", 2.5)],
        "双低": [("pe_ttm", ">", 0), ("pe_ttm", "<=", 20), ("pb", ">", 0), ("pb", "<=", 2)],
        "盈利低换手": [("pe_ttm", ">", 0), ("turnover_ma20", "<=", 2)],
        "小盘盈利": [("total_mv_yi", "<=", 60), ("pe_ttm", ">", 0)],
        "中盘盈利": [("total_mv_yi", ">=", 60), ("total_mv_yi", "<=", 200), ("pe_ttm", ">", 0)],
        "大盘盈利": [("total_mv_yi", ">=", 200), ("pe_ttm", ">", 0)],
        "小盘低换手": [("total_mv_yi", "<=", 80), ("turnover_ma20", "<=", 2)],
        "大盘低换手": [("total_mv_yi", ">=", 200), ("turnover_ma20", "<=", 2)],
    }
    states = {
        "常态": [],
        "指数回调": [("market_ret_5d", "<=", -1)],
        "均线上方": [("market_above_ma60", "==", 1)],
        "均线下方": [("market_bias20", "<=", -1.5)],
        "温和波动": [("market_volatility_20d", "<=", 1.25)],
        "低波缩量": [("volatility_20d", "<=", 2.5), ("vol_ratio_5_20", "<=", 1)],
    }
    return combinations(patterns, value, states)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=["prepare", "development", "review", "early"])
    parser.add_argument("--replay", action="store_true", help="同批复核，沿用首次冻结编号")
    args = parser.parse_args()
    job = args.job
    if job == "prepare":
        prepare()
    elif job == "development":
        grid = hypotheses()
        print(len(grid), "rules", flush=True)
        develop(FOLDER, grid)
        shortlist(FOLDER, grid, prefix="V", replay=args.replay)
    elif json.loads((FOLDER / "shortlist.json").read_text(encoding="utf8")):
        src, split = ("pit", "value_holdout") if job == "review" else ("early", "early")
        scan(src, split, study_dir=FOLDER)
        account(src, split, study_dir=FOLDER)
    else:
        print("未通过开发或验证，不运行后续时段")
