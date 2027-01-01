"""从研究目录构造点时日线和信号面板，不写入应用数据库。"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import duckdb
import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.engines.screener_factors import (  # noqa: E402
    _change,
    _rolling,
    daily_factors,
    market_factors,
)
from app.engines.technical_common import _rolling_mean  # noqa: E402

ROOT = Path(__file__).resolve().parents[3] / "data" / "strategy_research"
HORIZONS = (1, 3, 5, 10, 20)
SLIP = 0.001
STRESS_SLIP = 0.002
PIT_HASH = "95601e2f1f5b62595a80e735a52da3a64c7446ebe7f8c984e3394b96f90e4778"
FEATURES = set(
    """
    boll_v2_screen boll_v2_buy boll_v2_sell boll_pct_b boll_width_pct boll_touch_lower
    boll_reclaim_lower boll_break_upper boll_cross_mid boll_reject_upper
    bias5 bias60 ma20_slope_5d ma60_slope_5d bbi_bias bbi_cross_up above_ma120
    macd_red_growing macd_green_shrinking macd_cross_up ma5_cross_ma10
    ret_2d ret_3d ret_10d ret_60d rsi6 rsi12 kdj_j kdj_cross_up cci14 wr10
    amount_ma20_yi amount_ratio_5_20 vol_ratio_5_20 vol_ratio_prev vol_ratio_20_60
    obv_above_ma30 obv_change_5d cmf20 turnover_ma20
    volatility_5d volatility_20d volatility_60d gap_open_pct intraday_ret close_position
    lower_shadow_pct down_days_5 dist_low20_pct break_high20 amplitude_pct
    limit_up limit_down limit_up_streak limit_up_first limit_up_opened limit_up_one_price
    after_limit_up after_streak limit_up_count_10 limit_up_count_20
    psy12 psy_cross_up dma_cross_up trix12 trix_cross_up ar26 br26 vr26 cr20 sar_cross_up
""".split()
)


def database():
    return duckdb.connect(
        config={"threads": 3, "memory_limit": "720MB", "temp_directory": str(ROOT / "tmp")}
    )


def benchmarks() -> pl.DataFrame:
    """中证指数官网按 tradeDate 对齐，以沪深 300 交易日为主日历。"""
    series = {}
    for code in ("000300", "000905", "000852"):
        data = {}
        for suffix in ("early", "csi"):
            for row in json.loads((ROOT / f"{code}.{suffix}.json").read_text()):
                if row["tradeDate"] >= "20100101":
                    assert row["indexCode"] == code
                    data[row["tradeDate"]] = row
        series[code] = data
    keys = sorted(series["000300"])
    frame = pl.DataFrame(
        {
            "trade_date": [d[:4] + "-" + d[4:6] + "-" + d[6:] for d in keys],
            "open": [series["000300"][d]["open"] for d in keys],
            "close": [series["000300"][d]["close"] for d in keys],
            "open1000": [series["000852"][d]["open"] for d in keys],
            "close1000": [series["000852"][d]["close"] for d in keys],
        }
    )
    state = market_factors(frame)
    return frame.hstack(pl.DataFrame(list(state.values())))


def early_benchmark() -> pl.DataFrame:
    """用早期独立日历，避免移动主样本已经确定的整数交易日编号。"""
    rows = json.loads((ROOT / "000300.before.json").read_text(encoding="utf8"))
    rows += json.loads((ROOT / "000300.early.json").read_text(encoding="utf8"))[:1]
    rows = [x for x in rows if "20050101" <= x["tradeDate"] <= "20091231" and x["open"]]
    session_dates = [x["tradeDate"] for x in rows]
    if len(session_dates) != 1215 or sorted(set(session_dates)) != session_dates:
        raise ValueError("2005 至 2009 年指数日历不全")
    frame = pl.DataFrame(
        {
            "trade_date": [x[:4] + "-" + x[4:6] + "-" + x[6:] for x in session_dates],
            "open": [x["open"] for x in rows],
            "close": [x["close"] for x in rows],
        }
    )
    return frame.hstack(pl.DataFrame(list(market_factors(frame).values())))


def early_source() -> None:
    """早期压力测试。成交量为手、成交额为千元，同日限价仅用于识别有凭据的窄幅限制。"""
    days = set(early_benchmark()["trade_date"])
    files = ROOT / "before_files"
    missing = [d for d in days if not (files / (d.replace("-", "") + ".parquet")).exists()]
    if missing:
        raise ValueError(f"早期日线缺少 {len(missing)} 个文件，先核对 {sorted(missing)[:4]}")
    manifest = json.loads((ROOT / "early_meta.json").read_text(encoding="utf8"))
    for day in days:
        filename = day.replace("-", "") + ".parquet"
        meta = manifest["files"][filename]
        content = (files / filename).read_bytes()
        if hashlib.sha256(content).hexdigest() != meta["lfs"]["sha256"]:
            raise ValueError(f"日线校验失败 {filename}")
    frame = (
        pl.scan_parquet(files / "*.parquet")
        .filter(
            pl.col("ts_code").str.contains(r"^(00|60|30)\d{4}\.(SH|SZ)$"),
            pl.col("vol") > 0,
            pl.col("amount") > 0,
            pl.col("low") > 0,
            pl.col("pre_close") > 0,
        )
        .select(
            pl.col("ts_code").alias("symbol"),
            pl.col("trade_date").str.to_date("%Y%m%d").dt.to_string("%Y-%m-%d").alias("td"),
            pl.col("open").alias("o"),
            pl.col("high").alias("h"),
            pl.col("low").alias("l"),
            pl.col("close").alias("c"),
            (pl.col("vol") * 100).alias("v"),
            (pl.col("amount") * 1000).alias("a"),
            pl.col("pre_close").alias("pre"),
        )
        .sort("symbol", "td")
        .collect()
    )
    if (
        set(frame["td"]) != days
        or frame.select(pl.struct("symbol", "td").is_duplicated().any()).item()
    ):
        raise ValueError("早期日线重复或交易日与指数日历不符")
    if frame.filter(
        (pl.col("o") <= 0)
        | (pl.col("c") <= 0)
        | (pl.col("l") > pl.min_horizontal("o", "c"))
        | (pl.col("h") < pl.max_horizontal("o", "c"))
    ).height:
        raise ValueError("早期日线的开收盘价无效")
    # 当日上下限都与 5% 规则相符时才保守排除。未覆盖时不能根据当前名称推断历史 ST。
    val = (
        pl.scan_parquet(ROOT / "valuations.parquet")
        .filter(pl.col("td") < "2010-01-01")
        .select("symbol", "td", "o", "c", "up", "down", "turnover_rate")
        .collect()
    )
    frame = frame.join(
        val, on=["symbol", "td", "o", "c"], how="left", validate="1:1", maintain_order="left"
    )
    narrow = ((pl.col("up") - pl.col("pre") * 1.05).abs() <= 0.00501) & (
        (pl.col("down") - pl.col("pre") * 0.95).abs() <= 0.00501
    )
    frame = frame.with_columns(
        narrow.fill_null(False).alias("st"), pl.col("turnover_rate").fill_null(0.0).alias("turn")
    )
    print(
        "early",
        len(frame),
        frame["symbol"].n_unique(),
        frame["td"].n_unique(),
        "narrow",
        frame["st"].sum(),
        "with limit",
        frame["up"].count(),
        "with turnover",
        frame["turnover_rate"].count(),
        flush=True,
    )
    frame = frame.drop("up", "down", "turnover_rate")
    frame.write_parquet(ROOT / "early.parquet")


def benchmark_path(source):
    return ROOT / ("benchmark_early.parquet" if source == "early" else "benchmark.parquet")


def pit_source() -> None:
    """校验公开快照。读取当日未复权价格和除权参考价，不按当前上市状态过滤。"""
    path = ROOT / "ashare_pit.duckdb"
    with path.open("rb") as fh:
        if hashlib.file_digest(fh, "sha256").hexdigest() != PIT_HASH:
            raise ValueError("历史库版本或校验和不符，需核实数据来源")
    target = ROOT / "pit.parquet"
    tmp = target.with_suffix(".tmp")
    with database() as db:
        db.execute(f"ATTACH '{path}' AS src (READ_ONLY)")
        db.execute(f"""
        COPY (
            SELECT symbol || CASE WHEN exchange='SSE' THEN '.SH' ELSE '.SZ' END AS symbol,
                   strftime(trade_date,'%Y-%m-%d') AS td, open AS o, high AS h, low AS l,
                   close AS c, volume AS v, amount AS a, turn, isST=1 AS st, preclose AS pre
            FROM src.bars JOIN src.security_master USING (security_id)
            WHERE tradestatus=1 AND adjustflag='3' AND volume>0 AND amount>0
                AND exchange IN ('SSE','SZSE') AND preclose>0 AND low>0
                AND high>=greatest(open,close,low) AND low<=least(open,close,high)
            ORDER BY symbol, trade_date
        ) TO '{tmp}' (FORMAT parquet, ROW_GROUP_SIZE 50000)
        """)
    tmp.replace(target)


def ths_source() -> None:
    """同花顺报价独立核对。风险警示取不晚于该日的主样本记录，保留覆盖标记。"""
    target = ROOT / "ths.parquet"
    tmp = target.with_suffix(".tmp")
    if not (ROOT / "pit.parquet").exists():
        pit_source()
    with database() as db:
        db.execute(f"""
        CREATE TEMP TABLE events AS
          SELECT thscode AS symbol, (epoch_ms(ex_date_ms)+INTERVAL 8 HOUR)::DATE AS dt,
                 sum(dividend_per_share) AS dv, sum(per_share_bonus) AS bonus,
                 sum(allotment_ratio) AS ar, sum(allotment_price*allotment_ratio) AS ap
          FROM '{ROOT / "adjustment-factors.parquet"}'
          WHERE ex_date_ms >= epoch_ms(TIMESTAMP '2017-01-01') AND NOT ends_with(thscode,'.BJ')
          GROUP BY ALL;
        CREATE TEMP VIEW quotes AS
          SELECT thscode AS symbol, (epoch_ms(date_ms)+INTERVAL 8 HOUR)::DATE AS dt,
                 open_price AS o, high_price AS h, low_price AS l, close_price AS c, volume AS v, turnover AS a
          FROM '{ROOT / "daily-k.parquet"}'
          WHERE regexp_full_match(thscode,'(60|68)[0-9]{{4}}[.]SH|(00|30)[0-9]{{4}}[.]SZ')
            AND volume>0 AND turnover>0 AND low_price>0
            AND open_price BETWEEN low_price AND high_price AND close_price BETWEEN low_price AND high_price;
        CREATE TEMP TABLE adjustment AS
          SELECT e.symbol, q.dt, count(*) AS events, sum(dv) AS dv, sum(bonus) AS bonus,
                 sum(ar) AS ar, sum(ap) AS ap
          FROM events e ASOF JOIN quotes q ON e.symbol=q.symbol AND e.dt<=q.dt GROUP BY ALL;
        -- 同一次复牌跨多次权益变动可能含股改对价。只有可核对的当日参考价才可用。
        CREATE TEMP TABLE multiple_events AS
          SELECT p.symbol, p.td::date dt, p.o, p.c, p.pre
          FROM '{ROOT / "pit.parquet"}' p JOIN adjustment a ON
            p.symbol=a.symbol AND p.td::date=a.dt WHERE a.events>1;
        CREATE TEMP TABLE st_changes AS
          SELECT symbol, td::date AS effective, st FROM '{ROOT / "pit.parquet"}'
          QUALIFY st IS DISTINCT FROM lag(st) OVER (PARTITION BY symbol ORDER BY td);
        COPY (
            WITH hist AS (SELECT *, lag(c) OVER (PARTITION BY symbol ORDER BY dt) AS prev FROM quotes),
            checked AS (
                SELECT q.*, CASE WHEN prev IS NULL THEN q.c
                    WHEN events>1 THEN IF(abs(q.o-m.o)<0.005 AND abs(q.c-m.c)<0.005 AND m.pre>0,
                                           m.pre, error('多次除权缺少可核对参考价 ' || q.symbol))
                    ELSE coalesce(round((prev - dv + ap)/(1+bonus+ar),2),prev) END AS pre
                FROM hist q LEFT JOIN adjustment USING(symbol,dt)
                LEFT JOIN multiple_events m USING(symbol,dt)
            )
            SELECT q.symbol, strftime(q.dt,'%Y-%m-%d') AS td, o,h,l,c,v,a, 0.0 AS turn,
                   coalesce(r.st,false) AS st, r.st IS NOT NULL AS has_risk_record, pre
            FROM checked q ASOF LEFT JOIN st_changes r ON q.symbol=r.symbol AND q.dt>=r.effective
            ORDER BY symbol,td
        ) TO '{tmp}' (FORMAT parquet, ROW_GROUP_SIZE 50000)
        """)
    tmp.replace(target)


def stock_panel(df: pl.DataFrame, cal: np.ndarray) -> pl.DataFrame:
    sym = df["symbol"][0]
    dates = df["td"].to_list()
    day = np.searchsorted(cal, dates)
    if not np.array_equal(cal[day], dates) or np.any(np.diff(day) <= 0):
        raise ValueError(f"{sym} 交易日重复、错序或与基准交易日不符")
    o, h, low, c, v, a, turn, pre = (
        df[k].to_numpy().astype(float) for k in ("o", "h", "l", "c", "v", "a", "turn", "pre")
    )
    st = df["st"].to_numpy().astype(bool)
    n = len(c)
    # 当日参考价与上日收盘之比只在当天及以后使用。后复权用于收益，实际限价用原价。
    if not np.all(np.isfinite(pre[1:]) & (pre[1:] > 0)):
        raise ValueError(f"{sym} 缺少有效交易参考价")
    scale = np.cumprod(np.r_[1.0, c[:-1] / pre[1:]])
    adj = c * scale
    status = [
        (dates[i], {"is_st": bool(st[i])}) for i in np.flatnonzero(np.r_[True, st[1:] != st[:-1]])
    ]
    panel = daily_factors(
        sym,
        o * scale,
        adj,
        h * scale,
        low * scale,
        v,
        a,
        turn,
        fields=FEATURES,
        dates=dates,
        scales=scale,
        valuation_history=status,
    )
    prev = np.r_[np.nan, adj[:-1]]
    delta = adj - prev
    up = _rolling(np.maximum(delta, 0), 14, np.sum)
    down = _rolling(np.maximum(-delta, 0), 14, np.sum)
    panel.update(
        pct_chg=np.round(_change(adj, 1), 2),
        ret_5d=np.round(_change(adj, 5), 2),
        ret_20d=np.round(_change(adj, 20), 2),
        drawdown_60d=np.round((adj / _rolling(h * scale, 60, np.max) - 1) * 100, 2),
        bias20=np.round((adj / _rolling_mean(adj, 20) - 1) * 100, 2),
        above_ma60=(adj >= _rolling_mean(adj, 60)).astype(float),
        volume_ratio=np.round(v / _rolling_mean(v, 20), 2),
        amount_yi=np.round(a / 1e8, 2),
        rsi14=np.round(
            np.divide(up * 100, up + down, out=np.full(n, 50.0), where=up + down > 1e-9), 1
        ),
    )
    # 股票在全市场下一交易日缺失或开盘涨停，信号作废，不允许等到复牌再买。
    pct = np.full(n, 0.1)
    if sym.startswith("30"):
        pct[cal[day] >= "2020-08-24"] = 0.2
    elif sym.startswith("68"):
        pct[:] = 0.2
    pct[st & (pct == 0.1) & (cal[day] < "2026-07-06")] = 0.05
    hi_lim = np.floor(pre * (1 + pct) * 100 + 0.500001) / 100
    lo_lim = np.floor(pre * (1 - pct) * 100 + 0.500001) / 100
    blocked = (o >= hi_lim - 1e-6) | (o <= 0)
    entry = np.r_[np.where(np.diff(day) != 1, 2, np.where(blocked[1:], 1, 0)), 2]
    exit_ok = c > lo_lim + 1e-6
    sellable = np.flatnonzero(exit_ok)
    # 事件和资金账户采用同一报价约束。先限制成交价再算费，不能把滑点加到涨跌停板之外。
    fills = {}
    for tag, slip in (("fill", SLIP), ("stress", STRESS_SLIP)):
        entry_price = np.minimum(o * (1 + slip), hi_lim) * scale
        exit_price = np.maximum(c * (1 - slip), lo_lim) * scale
        fills[tag] = (np.r_[entry_price[1:], np.nan], np.r_[exit_price, np.nan])
    extras = {}
    for hold in HORIZONS:
        # 入场日不可卖出，预定平仓日收盘仍跌停或停牌则继续顺延。
        want = day + 1 + hold
        where = np.searchsorted(day[sellable], want)
        ix = np.r_[sellable, n][where]
        extras[f"end{hold}"] = np.r_[day, 32767][ix].astype("int16")
        for tag, (buy, sell) in fills.items():
            extras[f"{tag}{hold}"] = (sell[ix] / buy - 1).astype("float32")
    result = pl.DataFrame(
        {
            "day": day.astype("int16"),
            "symbol": [sym] * n,
            "age": np.arange(n, dtype="int16"),
            "st": st,
            "raw_close": c.astype("float32"),
            "raw_open": o.astype("float32"),
            "upper": hi_lim.astype("float32"),
            "lower": lo_lim.astype("float32"),
            "scale": scale,
            "entry": entry.astype("int8"),
            "sellable": exit_ok,
            **{key: vals.astype("float32") for key, vals in panel.items()},
            **extras,
        }
    )
    if "has_risk_record" in df.columns:
        # 有些新股在补测期末已经有 61 根日线，不能靠预热长度排除未知的风险状态。
        result = result.with_columns(df["has_risk_record"])
    return result


def verified_amounts():
    """交叉复核不可能的成交均价。保留原值，仅将同日量价完全吻合的替代金额用于研究面板。"""
    artifact = ROOT / "pit_amount_corrections.csv"
    primary = ROOT / "pit.parquet"
    reference = ROOT / "ths.parquet"
    if not reference.exists():
        raise FileNotFoundError("主样本需先准备同花顺原始日线用于核对异常成交额")
    if not artifact.exists() or artifact.stat().st_mtime_ns < max(
        primary.stat().st_mtime_ns, reference.stat().st_mtime_ns
    ):
        with database() as db:
            corrections = db.execute(f"""
              WITH p AS (
                SELECT * FROM '{primary}' WHERE a/v<l*0.98 OR a/v>h*1.02
              )
              SELECT p.symbol,p.td,p.a AS original,t.a AS verified
              FROM p LEFT JOIN '{reference}' t
                ON t.symbol=p.symbol AND t.td=p.td AND t.o=p.o AND t.h=p.h AND t.l=p.l
                   AND t.c=p.c AND t.v=p.v AND t.a/t.v BETWEEN p.l-0.005 AND p.h+0.005
              ORDER BY p.symbol,p.td
            """).df()
        if (
            len(corrections) != 58
            or corrections.verified.isna().any()
            or corrections.duplicated(["symbol", "td"]).any()
        ):
            raise ValueError("异常成交额与固定快照不一致，先复核来源")
        corrections.to_csv(artifact, index=False, encoding="utf-8-sig")
    return pl.read_csv(artifact), artifact.stat().st_mtime_ns


def build(source: str, *, rebuild: bool = False) -> None:
    bench = early_benchmark() if source == "early" else benchmarks()
    bench.write_parquet(benchmark_path(source))
    cal = bench["trade_date"].to_numpy().astype(str)
    dest = ROOT / source
    dest.mkdir(exist_ok=True)
    path = ROOT / (source + ".parquet")
    symbols = pl.scan_parquet(path).select(pl.col("symbol").unique()).collect()["symbol"].sort()
    corrections, modified = verified_amounts() if source == "pit" else (None, 0)
    affected = set(corrections["symbol"]) if corrections is not None else set()
    required = FEATURES | {"upper", "lower", "fill20", "stress20"}
    if source == "ths":
        required = required | {"has_risk_record"}
    for i in range(0, len(symbols), 64):
        target = dest / f"block_{i:05}.parquet"
        apply_fix = bool(affected.intersection(symbols[i : i + 64]))
        if (
            not rebuild
            and target.exists()
            and required <= set(pl.read_parquet_schema(target))
            and target.stat().st_mtime_ns >= path.stat().st_mtime_ns
            and (not apply_fix or target.stat().st_mtime_ns >= modified)
        ):
            continue
        quotes = (
            pl.scan_parquet(path)
            .filter(
                pl.col("symbol").is_between(
                    pl.lit(symbols[i]), pl.lit(symbols[min(i + 63, len(symbols) - 1)])
                )
            )
            .collect()
        )
        if apply_fix:
            quotes = (
                quotes.join(
                    corrections,
                    on=["symbol", "td"],
                    how="left",
                    validate="1:1",
                    maintain_order="left",
                )
                .with_columns(pl.coalesce("verified", "a").alias("a"))
                .drop("verified", "original")
            )
        batch = [stock_panel(df, cal) for df in quotes.partition_by("symbol") if len(df) >= 61]
        if batch:
            tmp = target.with_suffix(".tmp")
            frame = pl.concat(batch)
            # 部分重算时统一列顺序。因子按需计算后，字典插入次序可能不同。
            first = dest / "block_00000.parquet"
            if first.exists():
                names = pl.read_parquet_schema(first).names()
                if set(names) == set(frame.columns):
                    frame = frame.select(names)
            frame.write_parquet(tmp, row_group_size=16384)
            tmp.replace(target)
        if i % 320 == 0:
            print(source, i, len(symbols), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=("early", "pit", "ths"))
    parser.add_argument("--rebuild", action="store_true", help="因子公式变更后重算所有日线分块")
    args = parser.parse_args()
    mode = args.source
    if mode == "ths" and (
        args.rebuild
        or not (ROOT / "ths.parquet").exists()
        or "has_risk_record" not in pl.read_parquet_schema(ROOT / "ths.parquet")
    ):
        ths_source()
    if mode == "pit" and not (ROOT / "pit.parquet").exists():
        pit_source()
    if mode == "early" and not (ROOT / "early.parquet").exists():
        early_source()
    build(mode, rebuild=args.rebuild)
