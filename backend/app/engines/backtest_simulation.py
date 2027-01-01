from __future__ import annotations

import asyncio
import math
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.calendar import CN_TZ
from app.core.config_center import TradingCostConfig
from app.core.symbol import MarketBoard, normalize_symbol
from app.engines.execution_prices import first_unconfirmed_session
from app.engines.screener import ScreenerEngine

# 七个自然日是本项目的容忍窗口，用于覆盖周末和短期休市。按观测日计龄。
VIX_MAX_AGE_DAYS = 7


def _lookup_panel_valuation(
    val_dates_map: dict[str, list[str]], val_hist_map, sym: str, td: str, *, exact_metrics: bool = False
) -> dict[str, Any] | None:
    v_dates = val_dates_map.get(sym)
    if not v_dates:
        return None
    pos = bisect_right(v_dates, td) - 1
    if pos < 0:
        return None
    row = val_hist_map[sym][pos][1]
    # 风险警示状态沿用最后已知值，市盈率、市净率和市值随股价每日变化。
    if exact_metrics and v_dates[pos] != td:
        return {"is_st": row.get("is_st")}
    return row


@dataclass(frozen=True, slots=True)
class _ExitPolicy:
    stop_pct: float
    trail_trig: float
    trail_dd: float
    hold_cap: int
    exit_indicator_rule: str
    fixed_horizon_only: bool = False


class PortfolioBacktestEngineSimulationMixin:
    @staticmethod
    def _gate_coverage(ctx: dict[str, Any], timeline: list[str], enabled: bool) -> str | None:
        """缺失时只应用可用的风控条件，同时报告实际覆盖，避免误以为全期已过滤。"""
        if not enabled or len(timeline) < 2:
            return None
        dates = timeline[:-1]
        sentiment = ctx.get("sent_regime_map") or {}
        vix = ctx.get("vix_regime_map") or {}
        missing_s = sum(td not in sentiment for td in dates)
        missing_v = sum(td not in vix for td in dates)
        if not (missing_s or missing_v):
            return None
        return (
            f"在 {len(dates)} 个信号日中，VIX 缺 {missing_v} 日，情绪缺 {missing_s} 日。"
            f"VIX 观测超过 {VIX_MAX_AGE_DAYS} 个自然日按缺失处理。"
            "仅使用有数据的条件拦截开仓，缺失项不参与判断。"
        )

    def _simulate_slice(
        self,
        ctx: dict[str, Any],
        timeline: list[str],
        *,
        max_positions: int = 5,
        stop_loss_pct: float = -6.0,
        trailing_trigger_pct: float = 8.0,
        trailing_drawdown_pct: float = 5.0,
        max_hold_days: int = 10,
        fixed_horizon_only: bool = False,
        use_market_gate: bool = True,
        use_macro_vix_gate: bool = False,
        exit_indicator_rule: str = "none",
        initial_capital: float = 500_000.0,
        slippage_bps: float = 10.0,
    ) -> dict[str, Any]:
        """基于预计算面板对任意时间切片执行高速事件驱动撮合。"""
        max_pos = max(1, min(int(max_positions), 12))
        cap_init = max(10_000.0, float(initial_capital))
        exit_policy = _ExitPolicy(
            stop_pct=min(-1.0, float(stop_loss_pct)),
            trail_trig=max(2.0, float(trailing_trigger_pct)),
            trail_dd=max(1.0, float(trailing_drawdown_pct)),
            hold_cap=max(2, min(int(max_hold_days), 60)),
            exit_indicator_rule="none" if fixed_horizon_only else exit_indicator_rule,
            fixed_horizon_only=fixed_horizon_only,
        )
        slip = max(0.0, float(slippage_bps)) / 10_000.0

        costs = ctx.get("costs") or TradingCostConfig()
        stock_series: dict[str, dict[str, Any]] = ctx["stock_series"]
        bench_close_map: dict[str, float] = ctx["bench_close_map"]
        bench_regime_map: dict[str, str] = ctx["bench_regime_map"]
        bench_gate_allow: dict[str, bool] = ctx["bench_gate_allow"]
        breadth_regime_map: dict[str, str] = ctx.get("breadth_regime_map") or {}
        sent_regime_map: dict[str, str] = ctx.get("sent_regime_map") or {}
        vix_regime_map: dict[str, str] = ctx.get("vix_regime_map") or {}
        macro_vix_gate_allow: dict[str, bool] = ctx.get("macro_vix_gate_allow") or {}
        val_hist_map: dict[str, Any] = ctx["val_hist_map"]
        val_dates_map: dict[str, list[str]] = ctx["val_dates_map"]
        flow_hist_map: dict[str, Any] = ctx["flow_hist_map"]
        daily_candidates: dict[str, list[tuple[str, float]]] = ctx["daily_candidates"]

        def _lookup_val_as_of(sym: str, td: str) -> dict[str, Any] | None:
            return _lookup_panel_valuation(val_dates_map, val_hist_map, sym, td)

        cash = cap_init
        positions: dict[str, dict[str, Any]] = {}
        pending_buys: list[tuple[str, float]] = []
        trades: list[dict[str, Any]] = []
        equity_curve: list[dict[str, Any]] = []
        peak_eq = cap_init
        max_dd = 0.0
        bench_base = bench_close_map.get(timeline[0]) if timeline else None
        rejected_open_limit = 0

        def unavailable(symbol: str, day: str, reason: str) -> dict[str, Any]:
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "strategy_name": ctx["strategy_name"], "status": "insufficient_data",
                "message": f"{symbol} {day}：{reason}；未计算可成交收益。",
                "summary": None, "equity_curve": [], "trades": [], "regime_breakdown": [],
                "multi_regime_breakdown": {"breadth": [], "sentiment": [], "global_vix": []},
            }

        for t_i, td in enumerate(timeline):
            prev_td = timeline[t_i - 1] if t_i > 0 else None
            regime_today = bench_regime_map.get(td, "震荡结构")
            # W1-07：td 早盘开盘撮合昨日收盘生成的 pending_buys，大盘闸门与估值/ST 快照严格滞后 1 个交易日（prev_td），消除未来函数
            open_gate_ok = (
                bench_gate_allow.get(prev_td, False)
                if (use_market_gate and prev_td is not None)
                else True
            )
            if use_macro_vix_gate and prev_td is not None:
                open_gate_ok = open_gate_ok and macro_vix_gate_allow.get(prev_td, True)
            entry_regime = (
                bench_regime_map.get(prev_td, "震荡结构")
                if prev_td is not None
                else regime_today
            )
            ref_d = prev_td or td
            entry_breadth_regime = breadth_regime_map.get(ref_d, "")
            entry_sent_regime = sent_regime_map.get(ref_d, "")
            entry_vix_regime = vix_regime_map.get(ref_d, "")

            # 有持仓或待成交订单时，未证实的休市日不能跳过。
            active_entry = pending_buys and open_gate_ok and len(positions) < max_pos
            if prev_td is not None and (positions or active_entry):
                gap = first_unconfirmed_session(prev_td, td)
                if gap is not None:
                    sym = next(iter(positions)) if positions else pending_buys[0][0]
                    return unavailable(sym, gap, "日历覆盖不足，无法确认下一交易日")
            # 只核对已持有和当日拟成交的标的，避免按未来缺口提前剔除信号。
            for sym, pos in positions.items():
                sd = stock_series[sym]
                if sd.get("listing_end") and td >= sd["listing_end"]:
                    return unavailable(sym, td, "持仓跨越已确认的终止上市日，缺少退市处置或清算记录")
                bar = sd.get("execution", {}).get(td)
                if bar is None:
                    return unavailable(sym, td, "持仓日缺少不复权日线、交易状态或交易所前收参考")
                idx = sd["date_idx"].get(td)
                scales = sd.get("price_scales")
                factor_changed = (
                    scales is not None and idx is not None and idx > 0
                    and not math.isclose(scales[idx], scales[idx - 1], rel_tol=1e-9)
                )
                if factor_changed or abs(bar.reference - pos["last_px"]) > 1e-6:
                    return unavailable(sym, td, "持仓跨越除权除息或行情不连续，缺少已核实的股数和现金权益")
                if not bar.suspended and td not in sd["date_idx"]:
                    return unavailable(sym, td, "持仓日缺少指标行情")

            if pending_buys and open_gate_ok and len(positions) < max_pos:
                slots = max_pos - len(positions)
                # 早盘开盘估值严禁使用当日收盘价或末日未来价（停牌沿用最近已知收盘价 last_px，无前视偏差）
                cur_equity = cash
                for s, p in positions.items():
                    bar = stock_series[s]["execution"][td]
                    val_px = p["last_px"] if bar.suspended else bar.open
                    cur_equity += p["shares"] * val_px
                per_slot_budget = cur_equity / max_pos
                for sym, _score in pending_buys:
                    if slots <= 0:
                        break
                    if sym in positions or sym not in stock_series:
                        continue
                    sd = stock_series[sym]
                    if sd.get("listing_end") and td >= sd["listing_end"]:
                        continue
                    idx = sd["date_idx"].get(td)
                    bar = sd.get("execution", {}).get(td)
                    if bar is None:
                        return unavailable(sym, td, "缺少不复权成交价、交易状态或交易所前收参考，请用 alphapulse backfill-execution 补录")
                    if bar.suspended:
                        continue
                    if idx is None:
                        return unavailable(sym, td, "交易日缺少指标行情")
                    open_px, prev_c = bar.open, bar.reference
                    val_info = (
                        _lookup_val_as_of(sym, prev_td)
                        if prev_td is not None
                        else None
                    )
                    is_st_flag = bool(val_info.get("is_st")) if val_info else False
                    st_name = "ST" if is_st_flag else ""
                    up_lim, _ = ScreenerEngine.historical_limit_prices(prev_c, sym, st_name, td, 1.0)
                    # 不用当天之后出现的最低价反推开盘是否可成交。
                    if up_lim > 0 and open_px >= up_lim - 1e-8:
                        rejected_open_limit += 1
                        continue
                    # 原始成交价已按交易日计价，不再套用信号序列的复权倍率。
                    buy_px = open_px * (1.0 + slip)
                    if up_lim > 0:
                        buy_px = min(up_lim, buy_px)
                    if buy_px <= 0:
                        continue
                    budget = min(cash * 0.98, per_slot_budget)
                    affordable = int(budget / buy_px)
                    if normalize_symbol(sym).board == MarketBoard.STAR:
                        qty = affordable if affordable >= 200 else 0
                    else:
                        qty = affordable // 100 * 100
                    if not qty:
                        continue
                    amt = buy_px * qty
                    fee = max(costs.min_commission_yuan, amt * costs.commission_rate)
                    if cash < amt + fee:
                        continue
                    cash -= amt + fee
                    positions[sym] = {
                        "shares": qty,
                        "entry_px": (amt + fee) / qty,
                        "cost_total": amt + fee,
                        "entry_date": td,
                        "hold_days": 0,
                        "peak_px": max(buy_px, bar.high),
                        "last_px": bar.close,
                        "entry_regime": entry_regime,
                        "entry_breadth_regime": entry_breadth_regime,
                        "entry_sent_regime": entry_sent_regime,
                        "entry_vix_regime": entry_vix_regime,
                        "is_st": is_st_flag,
                    }
                    slots -= 1
            pending_buys = []

            to_close = self._daily_exit_orders(
                positions,
                stock_series,
                td,
                prev_td,
                _lookup_val_as_of,
                exit_policy,
            )

            for sym, raw_exit_px, down_lim, reason in to_close:
                pos = positions.pop(sym)
                exit_px = max(0.01, down_lim, raw_exit_px * (1.0 - slip))
                amt = exit_px * pos["shares"]
                is_etf = normalize_symbol(sym).board == MarketBoard.ETF
                fee = max(costs.min_commission_yuan, amt * costs.commission_rate) + (0.0 if is_etf else amt * costs.stamp_tax_rate)
                net_proceeds = amt - fee
                cash += net_proceeds
                cost_total = pos["cost_total"]
                pnl_yuan = round(net_proceeds - cost_total, 2)
                pnl_pct = round((net_proceeds / max(cost_total, 1e-6) - 1.0) * 100.0, 2)
                trades.append(
                    {
                        "symbol": sym,
                        "entry_date": pos["entry_date"],
                        "exit_date": td,
                        "entry_price": round(cost_total / pos["shares"], 3),
                        "exit_price": round(amt / pos["shares"], 3),
                        "shares": pos["shares"],
                        "hold_days": pos["hold_days"],
                        "pnl_yuan": pnl_yuan,
                        "pnl_pct": pnl_pct,
                        "exit_reason": reason,
                        "entry_regime": pos["entry_regime"],
                        "entry_breadth_regime": pos.get("entry_breadth_regime", ""),
                        "entry_sent_regime": pos.get("entry_sent_regime", ""),
                        "entry_vix_regime": pos.get("entry_vix_regime", ""),
                    }
                )

            close_gate_ok = bench_gate_allow.get(td, False) if use_market_gate else True
            if use_macro_vix_gate:
                close_gate_ok = close_gate_ok and macro_vix_gate_allow.get(td, True)
            if close_gate_ok and len(positions) < max_pos:
                pending_buys = [
                    (sym, sc)
                    for sym, sc in (daily_candidates.get(td) or [])
                    if sym not in positions
                ][: max_pos * 2]

            mv = sum(pos["shares"] * pos["last_px"] for pos in positions.values())
            eq = cash + mv
            if eq > peak_eq:
                peak_eq = eq
            dd = (eq - peak_eq) / max(peak_eq, 1.0) * 100.0
            if dd < max_dd:
                max_dd = dd

            bc = bench_close_map.get(td)
            b_ret = round((bc / bench_base - 1.0) * 100.0, 2) if (bc and bc > 0 and bench_base and bench_base > 0) else None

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

        total_ret = equity_curve[-1]["return_pct"] if equity_curve else 0.0
        bench_ret = equity_curve[-1]["benchmark_return_pct"] if equity_curve else None
        n_days = max(1, len(equity_curve))
        final_equity = equity_curve[-1]["equity"] if equity_curve else cap_init
        ann_ret = round(((final_equity / cap_init) ** (252.0 / n_days) - 1.0) * 100.0, 2)
        wins = [t for t in trades if t["pnl_yuan"] > 0]
        losses = [t for t in trades if t["pnl_yuan"] <= 0]
        win_rate = round(len(wins) / len(trades) * 100.0, 1) if trades else 0.0
        avg_w = sum(t["pnl_pct"] for t in wins) / len(wins) if wins else 0.0
        avg_l = abs(sum(t["pnl_pct"] for t in losses) / len(losses)) if losses else 0.0
        pl_ratio = round(avg_w / avg_l, 2) if avg_l > 1e-6 else None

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

        def _build_regime_rows(field_name: str) -> list[dict[str, Any]]:
            bkt: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for t in trades:
                lbl = str(t.get(field_name) or "").strip()
                if lbl:
                    bkt[lbl].append(t)
            return [
                {
                    "regime": k,
                    "trades": len(arr),
                    "win_rate_pct": round(sum(1 for x in arr if x["pnl_yuan"] > 0) / len(arr) * 100.0, 1),
                    "avg_pnl_pct": round(sum(x["pnl_pct"] for x in arr) / len(arr), 2),
                }
                for k, arr in bkt.items()
            ]

        regime_breakdown = _build_regime_rows("entry_regime")
        multi_regime_breakdown = {
            "breadth": _build_regime_rows("entry_breadth_regime"),
            "sentiment": _build_regime_rows("entry_sent_regime"),
            "global_vix": _build_regime_rows("entry_vix_regime"),
        }

        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "strategy_id": ctx["strategy_id"],
            "strategy_name": ctx["strategy_name"],
            "strategy_source": ctx["strategy_source"],
            "status": "ok",
            "message": self._gate_coverage(ctx, timeline, use_macro_vix_gate),
            "params": {
                "days": len(timeline),
                "universe_tested": len(stock_series),
                "valuation_covered_symbols": sum(1 for s in stock_series if s in val_hist_map),
                "capital_flow_covered_symbols": sum(1 for s in stock_series if s in flow_hist_map),
                "cross_sectional_rps": True,
                "universe_basis": "分层抽样当前本地覆盖池，不代表点时上市股票全量与退市历史。",
                "board_aware_limits": True,
                "signal_price_basis": "adjusted",
                "execution_price_basis": "unadjusted_with_session_reference",
                "corporate_action_basis": "no_entitlement_ledger_reject_observed_discontinuities",
                "session_basis": "union_of_observed_security_benchmark_and_loaded_exact_calendar_days",
                "cost_basis": "configured_constant_rates_not_historical_tax_schedule",
                "stamp_tax_rate": costs.stamp_tax_rate,
                "commission_rate": costs.commission_rate,
                "min_commission_yuan": costs.min_commission_yuan,
                "slippage_bps": slippage_bps,
                "max_positions": max_pos,
                "stop_loss_pct": exit_policy.stop_pct,
                "trailing_trigger_pct": exit_policy.trail_trig,
                "trailing_drawdown_pct": exit_policy.trail_dd,
                "max_hold_days": exit_policy.hold_cap,
                "fixed_horizon_only": exit_policy.fixed_horizon_only,
                "use_market_gate": use_market_gate,
                "use_macro_vix_gate": use_macro_vix_gate,
                "exit_indicator_rule": exit_policy.exit_indicator_rule,
                "initial_capital": cap_init,
            },
            "summary": {
                "total_return_pct": total_ret,
                "benchmark_return_pct": bench_ret,
                "excess_return_pct": round(total_ret - bench_ret, 2) if bench_ret is not None else None,
                "open_positions": len(positions),
                "skipped_open_limit": rejected_open_limit,
                "annualized_return_pct": ann_ret,
                "max_drawdown_pct": round(max_dd, 2),
                "sharpe_ratio": sharpe,
                "calmar_ratio": calmar,
                "total_trades": len(trades),
                "win_rate_pct": win_rate,
                "profit_loss_ratio": pl_ratio,
                "avg_win_pct": round(avg_w, 2),
                "avg_loss_pct": round(avg_l, 2),
                "final_equity": final_equity,
            },
            "equity_curve": equity_curve,
            "regime_breakdown": regime_breakdown,
            "multi_regime_breakdown": multi_regime_breakdown,
            "trades": list(reversed(trades[-60:])),
        }

    def _daily_exit_orders(
        self,
        positions: dict[str, dict[str, Any]],
        stock_series: dict[str, dict[str, Any]],
        td: str,
        prev_td: str | None,
        lookup_val_as_of: Callable[[str, str], dict[str, Any] | None],
        policy: _ExitPolicy,
    ) -> list[tuple[str, float, float, str]]:
        to_close: list[tuple[str, float, float, str]] = []
        for sym, pos in positions.items():
            sd = stock_series.get(sym)
            if not sd:
                continue
            # 交易所开市但个股停牌时持有期继续计时，到期后等待复牌。
            pos["hold_days"] += 1
            idx = sd["date_idx"].get(td)
            bar = sd["execution"][td]
            if bar.suspended or idx is None:
                continue
            hi, lo, cl = bar.high, bar.low, bar.close
            pos["last_px"] = cl
            # 先基于截至昨日的已知峰值检查移动止盈，避免当日 high 先更新再被当日 low 触发的日内顺序前视偏差
            prev_peak = pos["peak_px"]
            pos["peak_px"] = max(prev_peak, hi)
            if pos["hold_days"] <= 1:
                # 入场日收盘即可确认指标，成交不得早于下一交易日。
                if policy.exit_indicator_rule != "none":
                    pos["pending_exit"] = self._check_indicator_exit(sd, idx, policy.exit_indicator_rule)
                continue
            current_val = lookup_val_as_of(sym, prev_td) if prev_td else None
            is_st = current_val.get("is_st") if current_val is not None else pos.get("is_st")
            st_name = "ST" if is_st else ""
            _, down_lim = ScreenerEngine.historical_limit_prices(bar.reference, sym, st_name, td, 1.0)
            if policy.fixed_horizon_only:
                # 固定持有实验只在到期日及之后的可卖收盘成交，停牌和封跌停均顺延。
                if pos["hold_days"] >= policy.hold_cap and cl > down_lim + 1e-8:
                    to_close.append((sym, cl, down_lim, f"固定持有 {policy.hold_cap} 日"))
                continue
            open_px = bar.open
            exit_reason = pos.get("pending_exit")
            if exit_reason:
                # 退出指令在开盘前已经确定。开盘封板则等收盘再试，两次都受限时保留到下个交易日。
                if open_px > down_lim + 1e-8:
                    to_close.append((sym, open_px, down_lim, exit_reason))
                elif cl > down_lim + 1e-8:
                    if pos["hold_days"] >= policy.hold_cap:
                        exit_reason = f"满 {policy.hold_cap} 日周期轮换"
                    to_close.append((sym, cl, down_lim, exit_reason))
                continue

            entry_px = pos["entry_px"]
            stop_px = entry_px * (1.0 + policy.stop_pct / 100.0)
            peak_ret = (prev_peak / entry_px - 1.0) * 100.0
            trail_px = prev_peak * (1.0 - policy.trail_dd / 100.0)

            trail_active = peak_ret >= policy.trail_trig and trail_px > stop_px
            threshold = trail_px if trail_active else stop_px
            stop_reason = "移动追踪止盈" if trail_active else "硬止损离场"
            if lo <= threshold and threshold > down_lim + 1e-8 and open_px > down_lim + 1e-8:
                exit_trigger = max(down_lim, min(open_px, threshold))
                to_close.append((sym, exit_trigger, down_lim, stop_reason))
            elif pos["hold_days"] >= policy.hold_cap and cl > down_lim + 1e-8:
                # 到期日事先可知，不能被当日收盘才确认的指标信号推迟。
                to_close.append((sym, cl, down_lim, f"满 {policy.hold_cap} 日周期轮换"))
            elif lo <= threshold:
                pos["pending_exit"] = stop_reason
            elif pos["hold_days"] >= policy.hold_cap:
                pos["pending_exit"] = f"满 {policy.hold_cap} 日周期轮换"
            else:
                pos["pending_exit"] = self._check_indicator_exit(sd, idx, policy.exit_indicator_rule)
        return to_close

    async def run_backtest(
        self,
        *,
        strategy_id: str | None = "builtin_right_ma_bull",
        custom_dsl: dict[str, Any] | None = None,
        custom_name: str | None = None,
        days: int = 180,
        max_positions: int = 5,
        stop_loss_pct: float = -6.0,
        trailing_trigger_pct: float = 8.0,
        trailing_drawdown_pct: float = 5.0,
        max_hold_days: int = 10,
        fixed_horizon_only: bool = False,
        use_market_gate: bool = True,
        use_macro_vix_gate: bool = False,
        exit_indicator_rule: str = "none",
        initial_capital: float = 500_000.0,
        universe_limit: int = 180,
        slippage_bps: float = 10.0,
    ) -> dict[str, Any]:
        """运行完整组合级历史回测并返回净值曲线、风控指标、多维 Regime 胜率矩阵与逐笔成交明细。"""
        ctx = await self._prepare_context(
            strategy_id=strategy_id,
            custom_dsl=custom_dsl,
            custom_name=custom_name,
            days=days,
            universe_limit=universe_limit,
        )
        if not ctx.get("ok"):
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "strategy_name": ctx["strategy_name"],
                "status": "insufficient_data",
                "message": ctx["message"],
                "summary": None,
                "equity_curve": [],
                "regime_breakdown": [],
                "multi_regime_breakdown": {"breadth": [], "sentiment": [], "global_vix": []},
                "trades": [],
            }
        return await asyncio.to_thread(
            self._simulate_slice,
            ctx,
            ctx["timeline"],
            max_positions=max_positions,
            stop_loss_pct=stop_loss_pct,
            trailing_trigger_pct=trailing_trigger_pct,
            trailing_drawdown_pct=trailing_drawdown_pct,
            max_hold_days=max_hold_days,
            fixed_horizon_only=fixed_horizon_only,
            use_market_gate=use_market_gate,
            use_macro_vix_gate=use_macro_vix_gate,
            exit_indicator_rule=exit_indicator_rule,
            initial_capital=initial_capital,
            slippage_bps=slippage_bps,
        )

    async def run_parameter_heatmap(
        self,
        *,
        strategy_id: str | None = "builtin_right_ma_bull",
        custom_dsl: dict[str, Any] | None = None,
        custom_name: str | None = None,
        days: int = 180,
        max_positions: int = 5,
        trailing_trigger_pct: float = 8.0,
        trailing_drawdown_pct: float = 5.0,
        use_market_gate: bool = True,
        use_macro_vix_gate: bool = False,
        exit_indicator_rule: str = "none",
        stop_loss_values: list[float] | None = None,
        hold_days_values: list[int] | None = None,
        initial_capital: float = 500_000.0,
        universe_limit: int = 160,
        slippage_bps: float = 10.0,
    ) -> dict[str, Any]:
        """二维参数敏感性热力图（止损阈值 × 持有周期）：检验稳健参数高原 vs 过拟合孤岛。"""
        ctx = await self._prepare_context(
            strategy_id=strategy_id,
            custom_dsl=custom_dsl,
            custom_name=custom_name,
            days=days,
            universe_limit=universe_limit,
        )
        if not ctx.get("ok"):
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "strategy_name": ctx["strategy_name"],
                "status": "insufficient_data",
                "message": ctx["message"],
                "stop_loss_values": [],
                "hold_days_values": [],
                "cells": [],
            }

        sl_grid = sorted({round(min(-1.0, float(x)), 1) for x in (stop_loss_values or [-4.0, -6.0, -8.0, -10.0])}, reverse=True)[:6]
        hd_grid = sorted({max(2, min(60, int(x))) for x in (hold_days_values or [5, 10, 15, 20])})[:6]

        def _sweep() -> dict[str, Any]:
            cells: list[dict[str, Any]] = []
            for sl in sl_grid:
                for hd in hd_grid:
                    res = self._simulate_slice(
                        ctx,
                        ctx["timeline"],
                        max_positions=max_positions,
                        stop_loss_pct=sl,
                        trailing_trigger_pct=trailing_trigger_pct,
                        trailing_drawdown_pct=trailing_drawdown_pct,
                        max_hold_days=hd,
                        use_market_gate=use_market_gate,
                        use_macro_vix_gate=use_macro_vix_gate,
                        exit_indicator_rule=exit_indicator_rule,
                        initial_capital=initial_capital,
                        slippage_bps=slippage_bps,
                    )
                    if res["status"] != "ok":
                        return {k: res[k] for k in ("as_of", "strategy_name", "status", "message")} | {
                            "stop_loss_values": [], "hold_days_values": [], "cells": [],
                        }
                    sm = res["summary"]
                    cells.append(
                        {
                            "stop_loss_pct": sl,
                            "max_hold_days": hd,
                            "total_return_pct": sm["total_return_pct"],
                            "excess_return_pct": sm["excess_return_pct"],
                            "max_drawdown_pct": sm["max_drawdown_pct"],
                            "sharpe_ratio": sm["sharpe_ratio"],
                            "win_rate_pct": sm["win_rate_pct"],
                            "total_trades": sm["total_trades"],
                        }
                    )

            pos_cnt = sum(1 for c in cells if c["total_return_pct"] > 0)
            pos_ratio = round(pos_cnt / max(1, len(cells)) * 100.0, 1)
            best_cell = max(
                cells,
                key=lambda c: (
                    c["sharpe_ratio"] if c["sharpe_ratio"] is not None else -99.0,
                    c["total_return_pct"],
                ),
            )
            avg_ret = round(sum(c["total_return_pct"] for c in cells) / max(1, len(cells)), 2)
            trade_cells = sum(1 for c in cells if c["total_trades"] > 0)

            if not trade_cells:
                robustness = "insufficient_evidence"
                diagnosis = "所有网格组合均无已平仓交易，无法判断参数稳健性。"
            elif pos_ratio >= 70.0 and (best_cell["total_return_pct"] - avg_ret) <= 15.0:
                robustness = "high"
                diagnosis = (
                    f"【稳健参数高原】{pos_ratio:.0f}% 网格参数组合录得正收益（均值 {avg_ret:+.1f}%），"
                    f"最优组合（止损 {best_cell['stop_loss_pct']}% / 持有 {best_cell['max_hold_days']}日）与邻域差异温和，过拟合风险较低。"
                )
            elif pos_ratio >= 45.0:
                robustness = "medium"
                diagnosis = (
                    f"【中等敏感度】{pos_ratio:.0f}% 参数组合录得正收益（均值 {avg_ret:+.1f}%），建议优先选用收益平稳区而非极端尖峰。"
                )
            else:
                robustness = "low"
                diagnosis = (
                    f"【过拟合孤岛风险】仅 {pos_ratio:.0f}% 参数组合为正收益（均值 {avg_ret:+.1f}%），策略对止损或持有周期高度敏感，不建议盲目实盘参考。"
                )

            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "strategy_id": ctx["strategy_id"],
                "strategy_name": ctx["strategy_name"],
                "status": "ok",
                "message": self._gate_coverage(ctx, ctx["timeline"], use_macro_vix_gate),
                "stop_loss_values": sl_grid,
                "hold_days_values": hd_grid,
                "positive_cell_ratio_pct": pos_ratio,
                "avg_return_pct": avg_ret,
                "best_cell": best_cell,
                "robustness": robustness,
                "diagnosis": diagnosis,
                "cells": cells,
            }

        return await asyncio.to_thread(_sweep)
