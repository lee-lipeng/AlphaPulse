from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from app.core.calendar import CN_TZ


class PortfolioBacktestEngineValidationMixin:
    async def run_walk_forward_validation(
        self,
        *,
        strategy_id: str | None = "builtin_right_ma_bull",
        custom_dsl: dict[str, Any] | None = None,
        custom_name: str | None = None,
        days: int = 240,
        folds: int = 3,
        max_positions: int = 5,
        trailing_trigger_pct: float = 8.0,
        trailing_drawdown_pct: float = 5.0,
        use_market_gate: bool = True,
        use_macro_vix_gate: bool = False,
        exit_indicator_rule: str = "none",
        initial_capital: float = 500_000.0,
        universe_limit: int = 160,
        slippage_bps: float = 10.0,
    ) -> dict[str, Any]:
        """滚动样本内(IS)寻优 + 样本外(OOS)盲测 Walk-Forward 防过拟合检验。"""
        ctx = await self._prepare_context(
            strategy_id=strategy_id,
            custom_dsl=custom_dsl,
            custom_name=custom_name,
            days=max(90, int(days)),
            universe_limit=universe_limit,
        )
        if not ctx.get("ok"):
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "strategy_name": ctx["strategy_name"],
                "status": "insufficient_data",
                "message": ctx["message"],
                "folds": [],
                "oos_equity_curve": [],
            }

        timeline: list[str] = ctx["timeline"]
        n_total = len(timeline)
        k_folds = max(2, min(int(folds), 5))
        if n_total < 45:
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "strategy_name": ctx["strategy_name"],
                "status": "insufficient_data",
                "message": f"Walk-Forward 样本外检验至少需要 45 个交易日，当前仅 {n_total} 日。",
                "folds": [],
                "oos_equity_curve": [],
            }

        def _run_wf() -> dict[str, Any]:
            # 将时间轴划分为 (k_folds + 1) 等段，滚动用前 2 段作样本内 IS、后 1 段作样本外 OOS
            seg_len = max(15, n_total // (k_folds + 1))
            param_grid = [(-5.0, 6), (-5.0, 10), (-7.0, 10), (-7.0, 15), (-9.0, 10), (-9.0, 15)]

            fold_reports: list[dict[str, Any]] = []
            oos_curve: list[dict[str, Any]] = []
            compounded_nav = 1.0
            peak_nav = 1.0
            global_bench_base: float | None = None
            cap_init = max(10_000.0, float(initial_capital))

            prev_oos_end = -1
            for f_idx in range(k_folds):
                is_start = f_idx * seg_len
                is_end = min(n_total - 10, is_start + max(25, int(seg_len * 1.4)))
                oos_start = max(is_end, prev_oos_end)
                oos_end = n_total if f_idx == k_folds - 1 else min(n_total, oos_start + seg_len)
                if is_end - is_start < 15 or oos_end - oos_start < 10 or oos_start < prev_oos_end:
                    continue
                prev_oos_end = oos_end

                is_slice = timeline[is_start:is_end]
                oos_slice = timeline[oos_start:oos_end]

                best_params = (-6.0, 10)
                best_is_summary: dict[str, Any] | None = None
                best_score = -1e9
                for sl, hd in param_grid:
                    is_res = self._simulate_slice(
                        ctx,
                        is_slice,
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
                    if is_res["status"] != "ok":
                        return {k: is_res[k] for k in ("as_of", "strategy_name", "status", "message")} | {
                            "folds": [], "oos_equity_curve": [],
                        }
                    sm = is_res["summary"]
                    sh = sm["sharpe_ratio"] if sm["sharpe_ratio"] is not None else 0.0
                    score = sh * 10.0 + sm["total_return_pct"] * 0.5
                    if score > best_score:
                        best_score = score
                        best_params = (sl, hd)
                        best_is_summary = sm

                oos_res = self._simulate_slice(
                    ctx,
                    oos_slice,
                    max_positions=max_positions,
                    stop_loss_pct=best_params[0],
                    trailing_trigger_pct=trailing_trigger_pct,
                    trailing_drawdown_pct=trailing_drawdown_pct,
                    max_hold_days=best_params[1],
                    use_market_gate=use_market_gate,
                    use_macro_vix_gate=use_macro_vix_gate,
                    exit_indicator_rule=exit_indicator_rule,
                    initial_capital=initial_capital,
                    slippage_bps=slippage_bps,
                )
                if oos_res["status"] != "ok":
                    return {k: oos_res[k] for k in ("as_of", "strategy_name", "status", "message")} | {
                        "folds": [], "oos_equity_curve": [],
                    }
                oos_sm = oos_res["summary"]

                base_nav = compounded_nav
                if not oos_curve:
                    global_bench_base = ctx["bench_close_map"].get(oos_slice[0])
                for pt in oos_res["equity_curve"]:
                    cur_nav = base_nav * (pt["equity"] / cap_init)
                    bench_px = ctx["bench_close_map"].get(pt["trade_date"])
                    bench_ret = (
                        round((bench_px / global_bench_base - 1.0) * 100.0, 2)
                        if bench_px and bench_px > 0 and global_bench_base and global_bench_base > 0
                        else None
                    )
                    if cur_nav > peak_nav:
                        peak_nav = cur_nav
                    dd = (cur_nav / max(peak_nav, 1e-6) - 1.0) * 100.0
                    oos_curve.append(
                        {
                            "trade_date": pt["trade_date"],
                            "equity": round(cap_init * cur_nav, 2),
                            "return_pct": round((cur_nav - 1.0) * 100.0, 2),
                            "drawdown_pct": round(dd, 2),
                            "benchmark_return_pct": bench_ret,
                        }
                    )
                if oos_res["equity_curve"]:
                    compounded_nav = base_nav * (oos_sm["final_equity"] / cap_init)

                fold_reports.append(
                    {
                        "fold": f_idx + 1,
                        "is_range": f"{is_slice[0]} ~ {is_slice[-1]}",
                        "oos_range": f"{oos_slice[0]} ~ {oos_slice[-1]}",
                        "best_stop_loss_pct": best_params[0],
                        "best_max_hold_days": best_params[1],
                        "is_return_pct": best_is_summary["total_return_pct"] if best_is_summary else 0.0,
                        "oos_return_pct": oos_sm["total_return_pct"],
                        "is_sharpe": best_is_summary["sharpe_ratio"] if best_is_summary else None,
                        "oos_sharpe": oos_sm["sharpe_ratio"],
                        "oos_max_drawdown_pct": oos_sm["max_drawdown_pct"],
                        "oos_win_rate_pct": oos_sm["win_rate_pct"],
                        "oos_trades": oos_sm["total_trades"],
                    }
                )

            avg_is = round(sum(f["is_return_pct"] for f in fold_reports) / max(1, len(fold_reports)), 2)
            avg_oos = round(sum(f["oos_return_pct"] for f in fold_reports) / max(1, len(fold_reports)), 2)
            total_oos_ret = round((compounded_nav - 1.0) * 100.0, 2)
            oos_max_dd = round(min((pt["drawdown_pct"] for pt in oos_curve), default=0.0), 2)
            traded_folds = [f for f in fold_reports if f["oos_trades"] > 0]
            oos_win_folds = sum(1 for f in traded_folds if f["oos_return_pct"] > 0)

            if len(traded_folds) < 2:
                overfit_risk = "insufficient_evidence"
                verdict = f"【样本不足】仅 {len(traded_folds)} 折出现已平仓交易，无法判断样本外稳健性。"
            elif total_oos_ret > 0 and oos_max_dd >= -15.0 and avg_oos > 0 and (avg_is <= 0 or avg_oos >= avg_is * 0.5):
                overfit_risk = "low"
                verdict = (
                    f"【样本外稳健通过】{len(fold_reports)} 折滚动 OOS 累计收益 {total_oos_ret:+.2f}%（均折 IS {avg_is:+.2f}% → OOS {avg_oos:+.2f}%），"
                    "样本外收益保留度良好，未发现明显参数过拟合衰减。"
                )
            elif total_oos_ret >= -2.0 and oos_max_dd >= -20.0 and oos_win_folds >= max(1, len(traded_folds) // 2):
                overfit_risk = "medium"
                verdict = (
                    f"【存在温和衰减】样本内均折 {avg_is:+.2f}%，样本外均折 {avg_oos:+.2f}%（OOS 累计 {total_oos_ret:+.2f}%），"
                    "建议收紧选股过滤或叠加大盘闸门控制回撤。"
                )
            else:
                overfit_risk = "high"
                verdict = (
                    f"【样本外未通过】OOS 累计 {total_oos_ret:+.2f}%、最大回撤 {oos_max_dd:.2f}%"
                    f"（样本内均折 {avg_is:+.2f}% → 样本外均折 {avg_oos:+.2f}%）。"
                    "该结果不能单独证明参数过拟合。"
                )

            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "strategy_id": ctx["strategy_id"],
                "strategy_name": ctx["strategy_name"],
                "status": "ok",
                "message": self._gate_coverage(ctx, timeline, use_macro_vix_gate),
                "summary": {
                    "folds_completed": len(fold_reports),
                    "avg_is_return_pct": avg_is,
                    "avg_oos_return_pct": avg_oos,
                    "oos_compounded_return_pct": total_oos_ret,
                    "oos_max_drawdown_pct": oos_max_dd,
                    "overfit_risk": overfit_risk,
                    "verdict": verdict,
                },
                "folds": fold_reports,
                "oos_equity_curve": oos_curve,
            }

        return await asyncio.to_thread(_run_wf)
