"""将两组策略命中记录转换为共享、按交易日推进的组合撮合输入。"""

from collections import defaultdict
from collections.abc import Callable
from datetime import date
from typing import Any

from app.core.config_center import TradingCostConfig
from app.core.policy_models import HOLDING_T0_STRATEGY
from app.engines.execution_prices import execution_series, observed_session_timeline
from app.engines.screener import ScreenerEngine
from app.storage.lake import MarketDataLake
from app.storage.listings import ListingFact, restrict_history


def compare_portfolios(
    lake: MarketDataLake, simulate: Callable[..., dict[str, Any]],
    champion: list[dict[str, Any]], candidate: list[dict[str, Any]],
    costs: TradingCostConfig, end: date, listing_periods: dict[str, list[ListingFact]] | None = None,
) -> dict[str, Any]:
    # 正/倒 T 是持仓内的双向操作，不能当作次日开盘买入指令。
    champion = [row for row in champion if row.get("strategy_id") != HOLDING_T0_STRATEGY]
    candidate = [row for row in candidate if row.get("strategy_id") != HOLDING_T0_STRATEGY]
    observations = champion + candidate
    missing = {"status": "insufficient_data", "passed": False, "execution": "next_open"}
    if not champion or not candidate:
        return missing
    start = min(str(row["trade_date"]) for row in observations)
    symbols = sorted({row["symbol"] for row in observations})
    frames = lake.get_daily_bars_batch(symbols, limit_per_symbol=(end - date.fromisoformat(start)).days + 10, include_execution=True)
    series = {}
    dates: set[str] = set()
    for symbol, frame in frames.items():
        try:
            frame, listing_end = restrict_history(frame, (listing_periods or {}).get(symbol, ()))
        except ValueError as exc:
            return {**missing, "message": str(exc)}
        days = [str(d)[:10] for d in frame["trade_date"]]
        dates.update(d for d in days if start <= d <= end.isoformat())
        series[symbol] = {
            "execution": execution_series(frame),
            "date_idx": {d: i for i, d in enumerate(days)},
            "listing_end": listing_end,
            "price_scales": ScreenerEngine.historical_price_scales(frame),
            **{key + "s": frame[key].to_list() for key in ("open", "high", "low", "close")},
        }
    if len(dates) < 3 or any(
        r["symbol"] not in series or r["trade_date"] not in series[r["symbol"]]["date_idx"]
        for r in observations
    ):
        return missing
    benchmark = lake.get_daily_bars(
        "000300.SH", start_date=date.fromisoformat(start), end_date=end,
        limit=(end - date.fromisoformat(start)).days + 1, is_index=True,
    )
    benchmark_days = (str(day) for day in benchmark["trade_date"]) if not benchmark.is_empty() else ()
    timeline = observed_session_timeline(dates, benchmark_days, start, end.isoformat())
    missing_sessions = [d for d in timeline if d not in dates]
    if missing_sessions:
        return {**missing, "message": f"{missing_sessions[0]}：已确认交易日但全部对照标的缺少指标行情，无法可靠地次日撮合。"}

    def run(rows: list[dict[str, Any]]) -> dict[str, Any]:
        by_date: dict[str, dict[str, float]] = defaultdict(dict)
        valuations: dict[str, dict[str, bool]] = defaultdict(dict)
        for row in rows:
            sym, day = row["symbol"], row["trade_date"]
            by_date[day][sym] = max(by_date[day].get(sym, 0.0), float(row["replayed_confidence"]))
            valuations[sym][day] = "ST" in str(row.get("name") or "").upper()
        context = {
            "stock_series": series, "costs": costs, "strategy_id": "intraday.strategy_matrix",
            "strategy_name": "盘中信号次日验证", "strategy_source": "replay",
            "bench_close_map": {}, "bench_regime_map": {}, "bench_gate_allow": {}, "flow_hist_map": {},
            "val_dates_map": {s: sorted(v) for s, v in valuations.items()},
            "val_hist_map": {s: [(d, {"is_st": v[d]}) for d in sorted(v)] for s, v in valuations.items()},
            "daily_candidates": {
                day: sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
                for day, scores in by_date.items()
            },
        }
        return simulate(context, timeline, max_hold_days=2, use_market_gate=False,
                        slippage_bps=costs.default_slippage_bps)

    baseline, trial = run(champion), run(candidate)
    for result in (baseline, trial):
        if result["status"] != "ok":
            return {**missing, "message": result["message"]}
    baseline, trial = baseline["summary"], trial["summary"]
    complete = min(baseline["total_trades"], trial["total_trades"]) >= 3
    return {
        "status": "evaluated" if complete else "insufficient_data",
        "execution": "next_open", "start": start, "end": timeline[-1],
        "champion": baseline, "candidate": trial,
        "passed": complete and trial["total_return_pct"] >= baseline["total_return_pct"]
        and trial["max_drawdown_pct"] >= baseline["max_drawdown_pct"],
    }
