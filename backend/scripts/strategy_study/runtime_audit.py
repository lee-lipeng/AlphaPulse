"""只读复核本机数据湖的实时选股截面、盘中指数刷新和 VIX 断更。不会同步或修改库。"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import duckdb
import polars as pl
from prepare import ROOT

from app.engines.backtest import PortfolioBacktestEngine
from app.engines.screener import ScreenerEngine
from app.engines.screener_factors import market_factors
from app.storage.lake import MarketDataLake

RULE = {"logic": "AND", "rules": [{"field": "rps20", "op": ">=", "value": 80}]}
INDEX = "000300.SH"


def live_sample(lake, screen, bench):
    """核实一张最新截面。证券简称不参与本次离线验证，按历史估值表排除 ST。"""
    symbols = lake.list_mature_symbols(90, equities_only=True)
    bars = lake.get_daily_bars_batch(symbols, limit_per_symbol=220)
    rows = screen._scan_factor_rows(
        [(s, s, "") for s in bars], list(bars.values()), {}, True, {"rps20", "rps60"}, bench
    )
    if not rows:
        raise ValueError("未找到与最新交易日一致的股票截面")
    last = max(str(df["trade_date"][-1])[:10] for df in [*bars.values(), bench])
    assert all(snap["signal_date"] == last for *_, snap in rows)
    # 独立从成交日线取收益，再由 Polars 计算同分平均秩，不调用引擎的打分函数。
    for n in (20, 60):
        returns = []
        for *_, frame, snap in rows:
            close = frame["close"]
            value = (
                round((float(close[-1]) / float(close[-n - 1]) - 1) * 100, 2)
                if len(close) > n and close[-n - 1] > 0
                else None
            )
            assert snap[f"ret_{n}d"] == value
            returns.append(value)
        series = pl.Series(returns, dtype=pl.Float64)
        size = series.len() - series.null_count()
        for row, rank in zip(rows, series.rank(method="average"), strict=True):
            expected = (
                None if rank is None else (50.0 if size == 1 else round(rank / size * 100, 1))
            )
            assert row[-1][f"rps{n}"] == expected, (row[0], n, row[-1][f"rps{n}"], expected)
        print(f"RPS{n} 逐项复核", size, flush=True)
    hits = screen._match_rows(rows, RULE, None)
    print(
        "最新行情日、成熟池、有效截面、RPS20 达到 80",
        last,
        len(symbols),
        len(rows),
        len(hits),
        flush=True,
    )


def replay(engine, ctx, macro):
    return engine._simulate_slice(
        ctx,
        ctx["timeline"],
        max_positions=10,
        max_hold_days=6,
        fixed_horizon_only=True,
        use_market_gate=False,
        use_macro_vix_gate=macro,
    )


def account_report(name, result):
    s = result["summary"]
    print(
        name,
        "平仓、累计收益%、最大回撤%",
        s["total_trades"],
        s["total_return_pct"],
        s["max_drawdown_pct"],
        flush=True,
    )


def check_vix(lake, engine, ctx):
    """只替换内存中的 VIX 输入。其他行情、情绪、订单和费用始终相同。"""
    days = ctx["timeline"]
    first = date.fromisoformat(days[0])
    expired = min(date(first.year - 1, 12, 31), first - timedelta(days=8)).isoformat()
    actual = replay(engine, ctx, True)
    print("本机 VIX 与情绪拦截信号日", sum(not ctx["macro_vix_gate_allow"][d] for d in days[:-1]))
    account_report("本机 VIX", actual)
    print("原始风控覆盖", engine._gate_coverage(ctx, days, True) or "完整")
    baseline = None
    for label, level in (("无 VIX", None), ("过期高值", 27.5), ("过期低值", 15.0)):
        points = (
            []
            if level is None
            else [{"obs_date": expired, "release_date": expired, "value": level}]
        )
        with patch.object(
            lake, "get_global_macro_series_batch", return_value={"GLOBAL_VIX": points}
        ):
            _, sent, vix, gate = engine._load_backtest_regimes(len(days), days)
        assert not vix
        test = dict(ctx, sent_regime_map=sent, vix_regime_map=vix, macro_vix_gate_allow=gate)
        result = replay(engine, test, True)
        assert f"VIX 缺 {len(days) - 1} 日" in engine._gate_coverage(test, days, True)
        print(label, "拦截信号日", sum(not gate[d] for d in days[:-1]))
        account_report(label, result)
        if baseline is None:
            baseline = result
        else:
            assert result["trades"] == baseline["trades"]
            assert result["equity_curve"] == baseline["equity_curve"]


async def check_index(screen, engine, ctx, bench):
    """用真实开盘模拟旧快照，用真实收盘模拟后续有效报价。无分时成交推断。"""
    labels = {str(td)[:10]: i for i, td in enumerate(bench["trade_date"])}
    truth = market_factors(bench)
    morning = {}
    signals = ctx["timeline"][:-1]
    for day in signals:
        idx = labels[day]
        if idx < 60:
            raise ValueError(f"{day} 指数预热不足")
        # 用一致的起始日对照全序列，避免均线前缀和的浮点误差掩盖逐项核对结果。
        history = bench.head(idx + 1)
        prices = history["close"].to_list()
        prices[-1] = float(history["open"][-1])
        cached = history.with_columns(pl.Series("close", prices, dtype=pl.Float64))
        morning[day] = market_factors(cached)[day]
        quote = SimpleNamespace(
            symbol=INDEX,
            price=float(history["close"][-1]),
            volume=1.0,
            exchange_timestamp=datetime.combine(date.fromisoformat(day), time(15)),
        )
        live = await screen._live_benchmark(cached, {INDEX: quote}, {"market_regime"})
        assert live.height == cached.height and cached["close"][-1] == prices[-1]
        assert live["close"].equals(history["close"])
        assert market_factors(live)[day] == truth[day]
    changes = Counter(
        (morning[d]["market_regime"], truth[d]["market_regime"])
        for d in signals
        if morning[d]["market_regime"] != truth[d]["market_regime"]
    )
    print("开盘至收盘的市况变化", changes.total(), "/", len(signals), dict(changes))
    for label, marks in (("开盘占位", morning), ("收盘更新", truth)):
        selected = {
            d: ctx["daily_candidates"][d] for d in signals if marks[d]["market_regime"] == 1
        }
        account_report(
            f"{label}·强市 {len(selected)} 天",
            replay(engine, dict(ctx, daily_candidates=selected), False),
        )


async def main():
    path = ROOT.parent / "lake/alphapulse.duckdb"
    with duckdb.connect(
        str(path), read_only=True, config={"threads": 3, "memory_limit": "800MB"}
    ) as db:
        # 只在本次连接定义股票临时视图，不执行会初始化业务表的数据库启动流程。
        db.execute("""
            CREATE TEMP VIEW equity_daily_bars AS SELECT * FROM daily_bars
            WHERE regexp_full_match(symbol,'(60|68)[0-9]{4}[.]SH|(00|30)[0-9]{4}[.]SZ|(92[0-9]{4}|[48][0-9]{5})[.]BJ')
        """)
        lake = MarketDataLake(path, ROOT)
        lake._conn = db
        screen = ScreenerEngine(None, lake, None, None, None, None, None)
        engine = PortfolioBacktestEngine(lake, screen)
        bench = lake.get_daily_bars(INDEX, limit=350, is_index=True)
        live_sample(lake, screen, bench)
        ctx = await engine._prepare_context(custom_dsl=RULE, days=180, universe_limit=300)
        if not ctx["ok"]:
            raise ValueError(ctx["message"])
        days = ctx["timeline"]
        print("账户样本", days[0], days[-1], len(days), "个交易日", len(ctx["stock_series"]), "只")
        costs = ctx["costs"]
        print(
            "佣金率、最低佣金元、卖出印花税率",
            costs.commission_rate,
            costs.min_commission_yuan,
            costs.stamp_tax_rate,
        )
        check_vix(lake, engine, ctx)
        await check_index(screen, engine, ctx, bench)


if __name__ == "__main__":
    asyncio.run(main())
