"""组合级事件驱动历史回测实验室引擎（V4）。

区别于传统选股器静态 T+N 截面统计，本引擎基于 DuckDB 历史日线逐日事件驱动模拟真实 A 股组合交易：
1. 严格执行 A 股 T+1 交易制度（T 日收盘触发选股信号 → T+1 开盘加滑点成交，一字涨停跳过买不进；最早 T+2 可卖）；
2. 完整计入双边佣金、卖出印花税与买卖滑点；
3. 支持大盘择时闸门开关（沪深 300 站上 MA20 允许开新仓）、最大持股上限、硬止损、移动追踪止盈与最大持有天数；
4. 输出账户资金净值曲线 vs 沪深 300、年化收益、最大回撤、夏普/卡玛比率、分行情状态胜率矩阵与逐笔模拟成交明细。
"""

from __future__ import annotations

import asyncio
import math
from collections import defaultdict
from datetime import datetime
from typing import Any

from app.core.calendar import CN_TZ
from app.core.symbol import MarketBoard, normalize_symbol
from app.engines.screener import BUILTIN_STRATEGIES, ScreenerEngine
from app.storage.lake import MarketDataLake


class PortfolioBacktestEngine:
    """基于本地 DuckDB 数据湖的 A 股组合级事件驱动回测引擎。"""

    def __init__(self, lake: MarketDataLake, screener: ScreenerEngine) -> None:
        self._lake = lake
        self._screener = screener

    async def run_backtest(
        self,
        *,
        strategy_id: str | None = "builtin_right_ma_bull",
        custom_dsl: dict[str, Any] | None = None,
        days: int = 180,
        max_positions: int = 5,
        stop_loss_pct: float = -6.0,
        trailing_trigger_pct: float = 8.0,
        trailing_drawdown_pct: float = 5.0,
        max_hold_days: int = 10,
        use_market_gate: bool = True,
        initial_capital: float = 500_000.0,
        universe_limit: int = 180,
        slippage_bps: float = 10.0,
    ) -> dict[str, Any]:
        """运行完整组合级历史回测并返回净值曲线、风控指标、分状态胜率与逐笔成交明细。"""
        # 1. 解析策略 DSL
        dsl: dict[str, Any] | None = custom_dsl
        strategy_name = "自定义条件组合"
        if dsl is None and strategy_id:
            builtin = next(
                (s for s in BUILTIN_STRATEGIES if s["strategy_id"] == strategy_id), None
            )
            if builtin:
                dsl = builtin["dsl"]
                strategy_name = builtin["name"]
            else:
                listed = await self._screener.list_strategies()
                found = next(
                    (s for s in listed.get("strategies", []) if s["strategy_id"] == strategy_id),
                    None,
                )
                if found and found.get("dsl"):
                    dsl = found["dsl"]
                    strategy_name = found["name"]
        if dsl is None:
            raise ValueError(f"未找到可用策略 DSL: {strategy_id}")

        sim_days = max(40, min(int(days), 500))
        max_pos = max(1, min(int(max_positions), 12))
        cap_init = max(10_000.0, float(initial_capital))
        stop_pct = min(-1.0, float(stop_loss_pct))
        trail_trig = max(2.0, float(trailing_trigger_pct))
        trail_dd = max(1.0, float(trailing_drawdown_pct))
        hold_cap = max(2, min(int(max_hold_days), 60))
        slip = max(0.0, float(slippage_bps)) / 10_000.0

        # 2. 选取成熟历史日线池（按板块均匀抽样，避免样本偏差且 2 秒内跑完）
        mature_syms = await asyncio.to_thread(
            self._lake.list_mature_symbols, 90, max(universe_limit * 2, 300)
        )
        if not mature_syms:
            mature_syms = await asyncio.to_thread(self._lake.list_covered_symbols)
        selected_syms = [
            s for s in mature_syms if not s.startswith(("8", "4", "92"))
        ][: max(30, min(int(universe_limit), 300))]

        if not selected_syms:
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "strategy_name": strategy_name,
                "status": "insufficient_data",
                "message": "本地 DuckDB 日线成熟池为空，请先同步历史日线后再运行组合回测。",
                "summary": None,
                "equity_curve": [],
                "regime_breakdown": [],
                "trades": [],
            }

        bars_map, bench_df = await asyncio.gather(
            asyncio.to_thread(
                self._lake.get_daily_bars_batch,
                selected_syms,
                limit_per_symbol=sim_days + 130,
            ),
            asyncio.to_thread(
                self._lake.get_daily_bars,
                "000300.SH",
                limit=sim_days + 130,
                is_index=True,
            ),
        )

        # 3. 预构建每日矩阵索引与沪深 300 行情状态（强势 / 震荡 / 弱势）
        bench_dates: list[str] = []
        bench_closes: list[float] = []
        if not bench_df.is_empty():
            for r in bench_df.select(["trade_date", "close"]).to_dicts():
                bench_dates.append(str(r["trade_date"]))
                bench_closes.append(float(r["close"]))

        bench_close_map = dict(zip(bench_dates, bench_closes, strict=False))
        bench_regime_map: dict[str, str] = {}
        bench_gate_allow: dict[str, bool] = {}
        for i, td in enumerate(bench_dates):
            if i < 20:
                bench_regime_map[td] = "震荡"
                bench_gate_allow[td] = True
                continue
            ma20 = sum(bench_closes[i - 19 : i + 1]) / 20.0
            ret20 = (bench_closes[i] / bench_closes[i - 20] - 1.0) * 100.0 if bench_closes[i - 20] > 0 else 0.0
            bench_gate_allow[td] = bench_closes[i] >= ma20 * 0.995
            if bench_closes[i] >= ma20 and ret20 >= 2.5:
                bench_regime_map[td] = "强势上行"
            elif bench_closes[i] < ma20 and ret20 <= -2.5:
                bench_regime_map[td] = "弱势回调"
            else:
                bench_regime_map[td] = "震荡结构"

        # 预处理每个标的的序列数组与日期->下标映射
        stock_series: dict[str, dict[str, Any]] = {}
        all_dates_set: set[str] = set()
        for sym, df in bars_map.items():
            if df.is_empty() or len(df) < 80:
                continue
            dates = [str(d) for d in df["trade_date"].to_list()]
            stock_series[sym] = {
                "dates": dates,
                "date_idx": {d: i for i, d in enumerate(dates)},
                "opens": [float(x) for x in df["open"].to_list()],
                "highs": [float(x) for x in df["high"].to_list()],
                "lows": [float(x) for x in df["low"].to_list()],
                "closes": [float(x) for x in df["close"].to_list()],
                "vols": [float(x) for x in df["volume"].to_list()],
                "amounts": [float(x) for x in df["amount"].to_list()],
                "turns": (
                    [float(x) if x is not None else 0.0 for x in df["turnover_rate"].to_list()]
                    if "turnover_rate" in df.columns
                    else [0.0] * len(dates)
                ),
            }
            all_dates_set.update(dates)

        timeline = sorted(all_dates_set)[-sim_days:]
        if len(timeline) < 15:
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "strategy_name": strategy_name,
                "status": "insufficient_data",
                "message": "可用历史交易日不足 15 天，请补充日线后再试。",
                "summary": None,
                "equity_curve": [],
                "regime_breakdown": [],
                "trades": [],
            }

        # 4. 逐日事件驱动撮合引擎（纯 CPU 放线程池执行）
        def _simulate() -> dict[str, Any]:
            cash = cap_init
            # sym -> {shares, entry_px, entry_date, hold_days, peak_px, entry_regime}
            positions: dict[str, dict[str, Any]] = {}
            pending_buys: list[tuple[str, float]] = []  # (sym, score)
            trades: list[dict[str, Any]] = []
            equity_curve: list[dict[str, Any]] = []
            peak_eq = cap_init
            max_dd = 0.0
            bench_base: float | None = None

            for td in timeline:
                regime_today = bench_regime_map.get(td, "震荡结构")
                gate_ok = bench_gate_allow.get(td, True) if use_market_gate else True

                # A. 开盘执行昨日生成的买入计划（T+1 开盘买入，过滤一字涨停买不进）
                if pending_buys and gate_ok and len(positions) < max_pos:
                    slots = max_pos - len(positions)
                    cur_equity = cash + sum(
                        p["shares"] * stock_series[s]["closes"][stock_series[s]["date_idx"].get(td, -1)]
                        for s, p in positions.items()
                        if s in stock_series
                    )
                    per_slot_budget = cur_equity / max_pos
                    for sym, _score in pending_buys:
                        if slots <= 0:
                            break
                        if sym in positions or sym not in stock_series:
                            continue
                        sd = stock_series[sym]
                        idx = sd["date_idx"].get(td)
                        if idx is None or idx < 1:
                            continue
                        open_px = sd["opens"][idx]
                        prev_c = sd["closes"][idx - 1]
                        if open_px <= 0 or prev_c <= 0:
                            continue
                        # 一字涨停过滤（开盘即接近涨停且全天无回落）
                        if open_px >= prev_c * 1.095 and sd["lows"][idx] >= open_px * 0.998:
                            continue
                        buy_px = open_px * (1.0 + slip)
                        budget = min(cash * 0.98, per_slot_budget)
                        lots = int(budget / (buy_px * 100.0))
                        if lots < 1:
                            continue
                        qty = lots * 100
                        amt = buy_px * qty
                        fee = max(5.0, amt * 0.00025)
                        if cash < amt + fee:
                            continue
                        cash -= amt + fee
                        positions[sym] = {
                            "shares": qty,
                            "entry_px": (amt + fee) / qty,
                            "entry_date": td,
                            "hold_days": 0,
                            "peak_px": max(buy_px, sd["highs"][idx]),
                            "entry_regime": regime_today,
                        }
                        slots -= 1
                pending_buys = []

                # B. 盘中/收盘检查持仓退出（严格 T+1：hold_days >= 1 才可卖出）
                to_close: list[tuple[str, float, str]] = []
                for sym, pos in positions.items():
                    sd = stock_series.get(sym)
                    if not sd:
                        continue
                    idx = sd["date_idx"].get(td)
                    if idx is None:
                        continue
                    pos["hold_days"] += 1
                    hi, lo, cl = sd["highs"][idx], sd["lows"][idx], sd["closes"][idx]
                    pos["peak_px"] = max(pos["peak_px"], hi)
                    if pos["hold_days"] <= 1:
                        # 当日新买入遵循 A 股 T+1 不可当日卖出
                        continue
                    # 一字跌停无法成交
                    prev_c = sd["closes"][idx - 1] if idx > 0 else cl
                    if cl <= prev_c * 0.905 and hi <= prev_c * 0.91:
                        continue

                    entry_px = pos["entry_px"]
                    stop_px = entry_px * (1.0 + stop_pct / 100.0)
                    peak_ret = (pos["peak_px"] / entry_px - 1.0) * 100.0
                    trail_px = pos["peak_px"] * (1.0 - trail_dd / 100.0)

                    if lo <= stop_px:
                        to_close.append((sym, min(sd["opens"][idx], stop_px), "硬止损离场"))
                    elif peak_ret >= trail_trig and lo <= trail_px:
                        to_close.append((sym, min(sd["opens"][idx], trail_px), "移动追踪止盈"))
                    elif pos["hold_days"] >= hold_cap:
                        to_close.append((sym, cl, f"满 {hold_cap} 日周期轮换"))

                for sym, raw_exit_px, reason in to_close:
                    pos = positions.pop(sym)
                    exit_px = max(0.01, raw_exit_px * (1.0 - slip))
                    amt = exit_px * pos["shares"]
                    is_etf = normalize_symbol(sym).board == MarketBoard.ETF
                    fee = max(5.0, amt * 0.00025) + (0.0 if is_etf else amt * 0.0005)
                    cash += amt - fee
                    pnl_yuan = round((amt - fee) - pos["entry_px"] * pos["shares"], 2)
                    pnl_pct = round((exit_px / pos["entry_px"] - 1.0) * 100.0, 2)
                    trades.append(
                        {
                            "symbol": sym,
                            "entry_date": pos["entry_date"],
                            "exit_date": td,
                            "entry_price": round(pos["entry_px"], 3),
                            "exit_price": round(exit_px, 3),
                            "shares": pos["shares"],
                            "hold_days": pos["hold_days"],
                            "pnl_yuan": pnl_yuan,
                            "pnl_pct": pnl_pct,
                            "exit_reason": reason,
                            "entry_regime": pos["entry_regime"],
                        }
                    )

                # C. 收盘扫描候选池生成明日开盘买入计划（若还有空槽位且闸门放行）
                if gate_ok and len(positions) < max_pos:
                    cands: list[tuple[str, float]] = []
                    for sym, sd in stock_series.items():
                        if sym in positions:
                            continue
                        idx = sd["date_idx"].get(td)
                        if idx is None or idx < 60:
                            continue
                        snap = ScreenerEngine._fast_historical_snapshot(
                            sym,
                            sym,
                            "",
                            sd["opens"],
                            sd["closes"],
                            sd["highs"],
                            sd["lows"],
                            sd["vols"],
                            sd["amounts"],
                            sd["turns"],
                            idx,
                        )
                        ok, sc, _ = self._screener.evaluate_dsl(snap, dsl)
                        if ok:
                            cands.append((sym, sc))
                    cands.sort(key=lambda x: x[1], reverse=True)
                    pending_buys = cands[: max_pos * 2]

                # D. 日终盯市净值核算
                mv = 0.0
                for sym, pos in positions.items():
                    sd = stock_series[sym]
                    idx = sd["date_idx"].get(td)
                    px = sd["closes"][idx] if idx is not None else pos["entry_px"]
                    mv += pos["shares"] * px
                eq = cash + mv
                if eq > peak_eq:
                    peak_eq = eq
                dd = (eq - peak_eq) / max(peak_eq, 1.0) * 100.0
                if dd < max_dd:
                    max_dd = dd

                bc = bench_close_map.get(td)
                if bc and bc > 0 and bench_base is None:
                    bench_base = bc
                b_ret = round((bc / bench_base - 1.0) * 100.0, 2) if (bc and bench_base) else None

                equity_curve.append(
                    {
                        "trade_date": td,
                        "equity": round(eq, 2),
                        "return_pct": round((eq / cap_init - 1.0) * 100.0, 2),
                        "drawdown_pct": round(dd, 2),
                        "benchmark_return_pct": b_ret,
                        "positions_count": len(positions),
                    }
                )

            # 统计汇总
            total_ret = equity_curve[-1]["return_pct"] if equity_curve else 0.0
            bench_ret = next(
                (p["benchmark_return_pct"] for p in reversed(equity_curve) if p["benchmark_return_pct"] is not None),
                0.0,
            )
            n_days = max(1, len(equity_curve))
            ann_ret = round(((1.0 + total_ret / 100.0) ** (252.0 / n_days) - 1.0) * 100.0, 2) if total_ret > -99.0 else -99.0
            wins = [t for t in trades if t["pnl_yuan"] > 0]
            losses = [t for t in trades if t["pnl_yuan"] <= 0]
            win_rate = round(len(wins) / len(trades) * 100.0, 1) if trades else 0.0
            avg_w = sum(t["pnl_pct"] for t in wins) / len(wins) if wins else 0.0
            avg_l = abs(sum(t["pnl_pct"] for t in losses) / len(losses)) if losses else 0.0
            pl_ratio = round(avg_w / avg_l, 2) if avg_l > 1e-6 else (round(avg_w, 2) if avg_w > 0 else None)

            daily_rets = [
                (equity_curve[i]["equity"] / equity_curve[i - 1]["equity"] - 1.0)
                for i in range(1, len(equity_curve))
                if equity_curve[i - 1]["equity"] > 0
            ]
            sharpe: float | None = None
            if len(daily_rets) >= 10:
                mr = sum(daily_rets) / len(daily_rets)
                vr = sum((r - mr) ** 2 for r in daily_rets) / len(daily_rets)
                sd_r = math.sqrt(vr)
                if sd_r > 1e-9:
                    sharpe = round((mr - 0.02 / 252.0) / sd_r * math.sqrt(252.0), 2)
            calmar = round(ann_ret / abs(max_dd), 2) if max_dd < -0.1 else None

            # 按大盘行情状态拆分胜率矩阵
            reg_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for t in trades:
                reg_buckets[str(t["entry_regime"])].append(t)
            regime_breakdown = [
                {
                    "regime": k,
                    "trades": len(arr),
                    "win_rate_pct": round(sum(1 for x in arr if x["pnl_yuan"] > 0) / len(arr) * 100.0, 1),
                    "avg_pnl_pct": round(sum(x["pnl_pct"] for x in arr) / len(arr), 2),
                }
                for k, arr in reg_buckets.items()
            ]

            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "strategy_id": strategy_id or "custom_dsl",
                "strategy_name": strategy_name,
                "status": "ok",
                "params": {
                    "days": sim_days,
                    "universe_tested": len(stock_series),
                    "max_positions": max_pos,
                    "stop_loss_pct": stop_pct,
                    "trailing_trigger_pct": trail_trig,
                    "trailing_drawdown_pct": trail_dd,
                    "max_hold_days": hold_cap,
                    "use_market_gate": use_market_gate,
                    "initial_capital": cap_init,
                },
                "summary": {
                    "total_return_pct": total_ret,
                    "benchmark_return_pct": bench_ret,
                    "excess_return_pct": round(total_ret - (bench_ret or 0.0), 2),
                    "annualized_return_pct": ann_ret,
                    "max_drawdown_pct": round(max_dd, 2),
                    "sharpe_ratio": sharpe,
                    "calmar_ratio": calmar,
                    "total_trades": len(trades),
                    "win_rate_pct": win_rate,
                    "profit_loss_ratio": pl_ratio,
                    "avg_win_pct": round(avg_w, 2),
                    "avg_loss_pct": round(avg_l, 2),
                    "final_equity": equity_curve[-1]["equity"] if equity_curve else cap_init,
                },
                "equity_curve": equity_curve,
                "regime_breakdown": regime_breakdown,
                "trades": list(reversed(trades[-60:])),
            }

        return await asyncio.to_thread(_simulate)
