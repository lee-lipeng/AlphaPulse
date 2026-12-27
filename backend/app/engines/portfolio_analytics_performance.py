from __future__ import annotations

import asyncio
import math
from collections import defaultdict
from datetime import datetime
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ
from app.core.symbol import normalize_symbol
from app.storage.models import TradeExecution

from .portfolio_analytics_common import (
    estimate_a_share_fee,
)


class PortfolioAnalyticsEnginePerformanceMixin:
    async def get_performance_analytics(self, window_days: int = 180) -> dict[str, Any]:
        """计算本地模拟账户净值曲线 vs 沪深300、逐笔 MAE/MFE 偏移与个人交易行为毒瘤诊断。"""
        total_cap = await self._risk.get_total_capital()
        async with self._db.session() as sess:
            execs = (
                await sess.execute(
                    select(TradeExecution).order_by(TradeExecution.trade_date.asc(), TradeExecution.id.asc())
                )
            ).scalars().all()

        if not execs:
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "initial_capital": round(total_cap, 2),
                "has_executions": False,
                "summary": {
                    "execution_count": 0,
                    "closed_trades": 0,
                    "win_rate_pct": 0.0,
                    "profit_loss_ratio": None,
                    "profit_factor": None,
                    "expectancy_pct": 0.0,
                    "avg_r_multiple": None,
                    "r_sample_count": 0,
                    "avg_win_pct": 0.0,
                    "avg_loss_pct": 0.0,
                    "total_realized_pnl_yuan": 0.0,
                    "total_return_pct": 0.0,
                    "max_drawdown_pct": 0.0,
                    "sharpe_ratio": None,
                    "avg_mae_pct": None,
                    "avg_mfe_pct": None,
                },
                "equity_curve": [],
                "closed_trade_diagnostics": [],
                "strategy_attribution": [],
                "stage_attribution": [],
                "environment_attribution": {
                    "sentiment_regime": [],
                    "breadth_regime": [],
                    "global_vix_regime": [],
                },
                "behavior_diagnostics": [
                    "尚未录入分批买卖流水。建议在下方「买卖流水记账」中记录每次买入/加减仓/做 T，系统将自动生成净值曲线与 MAE/MFE 行为体检。"
                ],
            }

        # 1. 拉取涉及标的和沪深 300 的本地日线用于逐日市值重演与 MAE/MFE 计算（卸载至 DuckDB 线程池）
        symbols = sorted({e.symbol for e in execs})
        lim_bars = max(window_days + 40, 260)
        bars_map, bench_df = await self._lake.run_async(
            lambda: (
                self._lake.get_daily_bars_batch(symbols, limit_per_symbol=lim_bars),
                self._lake.get_daily_bars("000300.SH", limit=lim_bars, is_index=True),
            )
        )

        px_by_sym_date: dict[str, dict[str, tuple[float, float, float]]] = {}
        all_dates: set[str] = {e.trade_date for e in execs}
        for sym, df in bars_map.items():
            if df.is_empty():
                continue
            dmap: dict[str, tuple[float, float, float]] = {}
            for r in df.select(["trade_date", "high", "low", "close"]).to_dicts():
                td = str(r["trade_date"])
                dmap[td] = (float(r["high"]), float(r["low"]), float(r["close"]))
                all_dates.add(td)
            px_by_sym_date[sym] = dmap

        bench_map: dict[str, float] = {}
        if not bench_df.is_empty():
            for r in bench_df.select(["trade_date", "close"]).to_dicts():
                td = str(r["trade_date"])
                bench_map[td] = float(r["close"])
                all_dates.add(td)

        first_exec_date = execs[0].trade_date
        # W1-21：先沿 first_exec_date 起完整交易日序列重演全量 cash/holdings/equity_curve，返回前再按 window_days 切片
        timeline = sorted(d for d in all_dates if d >= first_exec_date)

        # 2. 按时间轴重演每日现金、持仓市值与净值，同时追踪每笔闭环交易（含 MAE / MFE）
        closed_trades, equity_curve, max_dd, unmatched_sell_count, unmatched_sell_shares = (
            _replay_executions(execs, timeline, symbols, px_by_sym_date, bench_map, total_cap)
        )

        # 仅对返回的资金曲线按 window_days 切片，保留完整重演后的净值与闭环交易统计
        equity_curve = equity_curve[-window_days:]

        # 3. 统计与个人交易行为毒瘤诊断
        wins = [t for t in closed_trades if t["pnl_yuan"] > 0]
        losses = [t for t in closed_trades if t["pnl_yuan"] <= 0]
        win_rate = round(len(wins) / len(closed_trades) * 100.0, 1) if closed_trades else 0.0
        avg_win = sum(t["pnl_pct"] for t in wins) / len(wins) if wins else 0.0
        avg_loss = abs(sum(t["pnl_pct"] for t in losses) / len(losses)) if losses else 0.0
        pl_ratio = round(avg_win / avg_loss, 2) if avg_loss > 1e-6 else None
        total_realized = round(sum(t["pnl_yuan"] for t in closed_trades), 2)
        gross_profit = sum(t["pnl_yuan"] for t in wins)
        gross_loss = abs(sum(t["pnl_yuan"] for t in losses))
        profit_factor = (
            round(gross_profit / gross_loss, 2)
            if gross_loss > 1e-6
            else None
        )
        expectancy_pct = (
            round(sum(t["pnl_pct"] for t in closed_trades) / len(closed_trades), 2)
            if closed_trades
            else 0.0
        )
        r_vals = [float(t["r_multiple"]) for t in closed_trades if t.get("r_multiple") is not None]
        avg_r_multiple = round(sum(r_vals) / len(r_vals), 2) if r_vals else None
        avg_mae = round(sum(t["mae_pct"] for t in closed_trades) / len(closed_trades), 2) if closed_trades else None
        avg_mfe = round(sum(t["mfe_pct"] for t in closed_trades) / len(closed_trades), 2) if closed_trades else None

        # 按策略 Playbook & 大盘阶段归因（补齐 Profit Factor / 期望值 / 平均 R 倍数）
        def _group_attr(key_field: str) -> list[dict[str, Any]]:
            buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for t in closed_trades:
                buckets[str(t.get(key_field) or "未标注")].append(t)
            rows = []
            for k, arr in buckets.items():
                w = sum(1 for x in arr if x["pnl_yuan"] > 0)
                gp = sum(x["pnl_yuan"] for x in arr if x["pnl_yuan"] > 0)
                gl = abs(sum(x["pnl_yuan"] for x in arr if x["pnl_yuan"] <= 0))
                pf = round(gp / gl, 2) if gl > 1e-6 else (None if gp <= 0 else 99.0)
                r_bucket = [float(x["r_multiple"]) for x in arr if x.get("r_multiple") is not None]
                rows.append(
                    {
                        "label": k,
                        "trades": len(arr),
                        "win_rate_pct": round(w / len(arr) * 100.0, 1),
                        "avg_pnl_pct": round(sum(x["pnl_pct"] for x in arr) / len(arr), 2),
                        "expectancy_pct": round(sum(x["pnl_pct"] for x in arr) / len(arr), 2),
                        "profit_factor": pf,
                        "avg_r_multiple": round(sum(r_bucket) / len(r_bucket), 2) if r_bucket else None,
                        "avg_mae_pct": round(sum(x["mae_pct"] for x in arr) / len(arr), 2),
                        "avg_mfe_pct": round(sum(x["mfe_pct"] for x in arr) / len(arr), 2),
                        "total_pnl_yuan": round(sum(x["pnl_yuan"] for x in arr), 2),
                    }
                )
            rows.sort(key=lambda x: x["total_pnl_yuan"], reverse=True)
            return rows

        strat_attr = _group_attr("strategy_tag")
        stage_attr = _group_attr("market_stage")

        # P2：个人交易 × 市场环境交叉归因（自动按开仓日 JOIN DuckDB 情绪、宽度与全球 VIX 波动率）
        environment_attribution = await self._attribute_market_regimes(closed_trades, _group_attr)

        diagnostics: list[str] = []
        if closed_trades:
            coaster_cnt = sum(1 for t in closed_trades if t["mfe_pct"] >= 7.0 and t["pnl_pct"] <= 1.0)
            if coaster_cnt >= 1:
                diagnostics.append(
                    f"【盈利坐过山车预警】共有 {coaster_cnt} 笔交易持有期浮盈曾超 +7%，最终却回吐至微利或亏损平仓；建议严格执行「+7% 上移成本保本止盈」纪律。"
                )
            shakeout_cnt = sum(
                1
                for t in losses
                if t["post5_rebound_pct"] is not None and t["post5_rebound_pct"] >= 6.0 and t["pnl_pct"] >= -4.5
            )
            if shakeout_cnt >= 1:
                diagnostics.append(
                    f"【止损过窄被洗盘】共有 {shakeout_cnt} 笔小幅止损单在平仓后 5 日内反弹超 +6%，建议止损线参考 2×ATR14 或 SuperTrend 轨避免在正常波动内被洗出。"
                )
            if pl_ratio is not None and pl_ratio < 1.2 and len(closed_trades) >= 3:
                diagnostics.append(
                    f"【盈亏比偏低】当前平均盈亏比仅 {pl_ratio:.2f}:1（均盈 +{avg_win:.1f}% vs 均亏 -{avg_loss:.1f}%），需严控亏损单截断速度并提高开仓前盈亏比门槛至 ≥2:1。"
                )
            worst_strat = next((s for s in reversed(strat_attr) if s["trades"] >= 2 and s["total_pnl_yuan"] < 0), None)
            if worst_strat:
                diagnostics.append(
                    f"【策略失血点】「{worst_strat['label']}」共 {worst_strat['trades']} 笔，胜率仅 {worst_strat['win_rate_pct']}%（累计 {worst_strat['total_pnl_yuan']:+.0f} 元），建议暂停该模式或加严大盘闸门过滤。"
                )
            # P2 环境错配毒瘤与个人舒适区诊断
            all_env_buckets = (
                environment_attribution.get("sentiment_regime", [])
                + environment_attribution.get("breadth_regime", [])
                + environment_attribution.get("global_vix_regime", [])
            )
            worst_env = min(
                (b for b in all_env_buckets if b["trades"] >= 2 and b["total_pnl_yuan"] < 0 and b["win_rate_pct"] <= 40.0),
                key=lambda x: x["total_pnl_yuan"],
                default=None,
            )
            if worst_env:
                diagnostics.append(
                    f"【环境错配失血】你在「{worst_env['label']}」环境下交易 {worst_env['trades']} 笔，胜率仅 {worst_env['win_rate_pct']}%（累计 {worst_env['total_pnl_yuan']:+.0f} 元），建议在此类市场环境下强制降仓或空仓观望。"
                )
            best_env = max(
                (b for b in all_env_buckets if b["trades"] >= 2 and b["total_pnl_yuan"] > 0 and b["win_rate_pct"] >= 60.0),
                key=lambda x: x["total_pnl_yuan"],
                default=None,
            )
            if best_env:
                diagnostics.append(
                    f"【个人黄金舒适区】你在「{best_env['label']}」环境下胜率高达 {best_env['win_rate_pct']}%（{best_env['trades']} 笔累计 {best_env['total_pnl_yuan']:+.0f} 元），可作为重点加仓窗口。"
                )
        if not diagnostics:
            diagnostics.append("当前交易纪律整体健康，暂无显著过山车回吐或频繁洗盘异常；继续坚持每笔记录与复盘。")

        last_ret = equity_curve[-1]["return_pct"] if equity_curve else 0.0
        # 计算年化夏普近似
        sharpe: float | None = None
        if len(equity_curve) >= 10:
            daily_rets = [
                (equity_curve[i]["equity"] / equity_curve[i - 1]["equity"] - 1.0)
                for i in range(1, len(equity_curve))
                if equity_curve[i - 1]["equity"] > 0
            ]
            if daily_rets:
                mean_r = sum(daily_rets) / len(daily_rets)
                var_r = sum((r - mean_r) ** 2 for r in daily_rets) / len(daily_rets)
                std_r = math.sqrt(var_r)
                if std_r > 1e-9:
                    sharpe = round((mean_r - 0.02 / 252.0) / std_r * math.sqrt(252.0), 2)

        if unmatched_sell_count:
            diagnostics.insert(0, f"有 {unmatched_sell_count} 笔卖出缺少可对账的期初/买入流水（共 {unmatched_sell_shares} 股），未对账数量及其回款已排除，请补齐流水。")
        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "initial_capital": round(total_cap, 2),
            "has_executions": True,
            "summary": {
                "execution_count": len(execs),
                "unmatched_sell_count": unmatched_sell_count,
                "unmatched_sell_shares": unmatched_sell_shares,
                "closed_trades": len(closed_trades),
                "win_rate_pct": win_rate,
                "profit_loss_ratio": pl_ratio,
                "profit_factor": profit_factor,
                "expectancy_pct": expectancy_pct,
                "avg_r_multiple": avg_r_multiple,
                "r_sample_count": len(r_vals),
                "avg_win_pct": round(avg_win, 2),
                "avg_loss_pct": round(avg_loss, 2),
                "total_realized_pnl_yuan": total_realized,
                "total_return_pct": last_ret,
                "max_drawdown_pct": round(max_dd, 2),
                "sharpe_ratio": sharpe,
                "avg_mae_pct": avg_mae,
                "avg_mfe_pct": avg_mfe,
            },
            "equity_curve": equity_curve,
            "closed_trade_diagnostics": list(reversed(closed_trades[-40:])),
            "strategy_attribution": strat_attr,
            "stage_attribution": stage_attr,
            "environment_attribution": environment_attribution,
            "behavior_diagnostics": diagnostics,
        }

    async def _attribute_market_regimes(self, closed_trades: list[dict[str, Any]], _group_attr):
        environment_attribution: dict[str, list[dict[str, Any]]] = {
            "sentiment_regime": [],
            "breadth_regime": [],
            "global_vix_regime": [],
        }
        if closed_trades:
            try:
                run_fn = getattr(self._lake, "run_async", None)
                sent_rows, breadth_rows, gm_vix_map = await asyncio.gather(
                    run_fn(self._lake.get_sentiment_history, 400)
                    if callable(run_fn)
                    else asyncio.to_thread(self._lake.get_sentiment_history, 400),
                    run_fn(self._lake.get_market_breadth_history, 400)
                    if callable(run_fn)
                    else asyncio.to_thread(self._lake.get_market_breadth_history, 400),
                    run_fn(self._lake.get_global_macro_series_batch, ["GLOBAL_VIX"], 500)
                    if callable(run_fn)
                    else asyncio.to_thread(
                        self._lake.get_global_macro_series_batch, ["GLOBAL_VIX"], 500
                    ),
                )
                sent_by_d: dict[str, float] = {}
                for r in sent_rows or []:
                    raw_s = (
                        r.get("sentiment_score")
                        if r.get("sentiment_score") is not None
                        else r.get("score")
                    )
                    if raw_s is not None and r.get("trade_date"):
                        sent_by_d[str(r["trade_date"])[:10]] = float(raw_s)
                breadth_by_d: dict[str, float] = {}
                for r in breadth_rows or []:
                    raw_b = r.get("pct_above_ma20")
                    if raw_b is not None and r.get("trade_date"):
                        breadth_by_d[str(r["trade_date"])[:10]] = float(raw_b)
                vix_rows = (gm_vix_map or {}).get("GLOBAL_VIX") or []
                vix_dates = [
                    str(r["obs_date"])[:10] for r in vix_rows if r.get("value") is not None
                ]
                vix_vals = [float(r["value"]) for r in vix_rows if r.get("value") is not None]

                def _lookup_prev_vix(od: str) -> float | None:
                    # 严格使用开仓日前已知的隔夜美盘 VIX (d_s < od)，杜绝开仓当晚收盘前视偏差
                    val: float | None = None
                    for d_s, v_f in zip(vix_dates, vix_vals, strict=False):
                        if d_s < od:
                            val = v_f
                        else:
                            break
                    return val

                for tr in closed_trades:
                    od = str(tr.get("open_date") or "")[:10]
                    s_val = sent_by_d.get(od)
                    if s_val is None:
                        tr["env_sentiment"] = "无情绪快照"
                    elif s_val < 35.0:
                        tr["env_sentiment"] = "情绪冰点(<35)"
                    elif s_val >= 68.0:
                        tr["env_sentiment"] = "情绪亢奋(≥68)"
                    else:
                        tr["env_sentiment"] = "情绪常态(35~68)"

                    b_val = breadth_by_d.get(od)
                    if b_val is None:
                        tr["env_breadth"] = "无宽度快照"
                    elif b_val < 25.0:
                        tr["env_breadth"] = "宽度冰点(<25%)"
                    elif b_val >= 70.0:
                        tr["env_breadth"] = "宽度过热(≥70%)"
                    else:
                        tr["env_breadth"] = "宽度常态(25~70%)"

                    vx = _lookup_prev_vix(od) if od else None
                    if vx is None:
                        tr["env_vix"] = "无全球VIX快照"
                    elif vx >= 25.0:
                        tr["env_vix"] = "高波冲击(VIX≥25)"
                    elif vx < 18.0:
                        tr["env_vix"] = "低波顺风(VIX<18)"
                    else:
                        tr["env_vix"] = "常规波动(18~25)"

                environment_attribution = {
                    "sentiment_regime": [
                        r for r in _group_attr("env_sentiment") if not r["label"].startswith("无")
                    ],
                    "breadth_regime": [
                        r for r in _group_attr("env_breadth") if not r["label"].startswith("无")
                    ],
                    "global_vix_regime": [
                        r for r in _group_attr("env_vix") if not r["label"].startswith("无")
                    ],
                }
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"交易环境交叉归因降级: {exc}")
        return environment_attribution


def _replay_executions(
    execs,
    timeline,
    symbols,
    px_by_sym_date: dict[str, dict[str, tuple[float, float, float]]],
    bench_map: dict[str, float],
    total_cap,
):
    execs_by_date: dict[str, list[TradeExecution]] = defaultdict(list)
    for e in execs:
        execs_by_date[e.trade_date].append(e)

    cash = float(total_cap)
    holdings: dict[
        str, dict[str, Any]
    ] = {}  # sym -> {shares, avg_cost, open_date, strategy_tag, market_stage, name}
    last_close: dict[str, float] = {}
    closed_trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    peak_eq = float(total_cap)
    unmatched_sell_count = 0
    unmatched_sell_shares = 0
    max_dd = 0.0
    bench_base: float | None = None

    for td in timeline:
        # 更新当日最新已知收盘价
        for sym in symbols:
            bar = (px_by_sym_date.get(sym) or {}).get(td)
            if bar:
                last_close[sym] = bar[2]

        for e in execs_by_date.get(td, []):
            sym = e.symbol
            last_close.setdefault(sym, e.price)
            if e.side in ("buy", "t_buy"):
                cash -= e.price * e.shares + e.fee_yuan
                h = holdings.get(sym)
                if h is None:
                    holdings[sym] = {
                        "shares": e.shares,
                        "avg_cost": (e.price * e.shares + e.fee_yuan) / max(1, e.shares),
                        "initial_stop_loss": e.initial_stop_loss,
                        "open_date": td,
                        "strategy_tag": e.strategy_tag or "常规交易",
                        "market_stage": e.market_stage or "未标注",
                        "name": e.name or sym,
                    }
                else:
                    new_sh = h["shares"] + e.shares
                    h["avg_cost"] = (
                        h["avg_cost"] * h["shares"] + e.price * e.shares + e.fee_yuan
                    ) / max(1, new_sh)
                    h["shares"] = new_sh
                    if e.initial_stop_loss is not None and e.initial_stop_loss > 0:
                        h["initial_stop_loss"] = e.initial_stop_loss
            else:
                h = holdings.get(sym)
                sell_sh = min(e.shares, h["shares"]) if h else 0
                if sell_sh < e.shares:
                    unmatched_sell_count += 1
                    unmatched_sell_shares += e.shares - sell_sh
                if h and sell_sh > 0:
                    sell_fee = (
                        e.fee_yuan
                        if sell_sh == e.shares
                        else estimate_a_share_fee(
                            e.price * sell_sh, e.side, normalize_symbol(sym).board
                        )
                    )
                    cash += e.price * sell_sh - sell_fee
                    rem_sh = h["shares"] - sell_sh
                    # 做 T 减仓（仍有底仓）将本次做 T 盈亏直接摊薄进剩余持仓成本，避免与最终清仓重复计入已实现盈亏
                    if e.side == "t_sell" and rem_sh > 0:
                        rem_cost = (
                            h["avg_cost"] * h["shares"] - (e.price * sell_sh - sell_fee)
                        ) / rem_sh
                        h["avg_cost"] = max(0.01, rem_cost)
                        h["shares"] = rem_sh
                    else:
                        entry_px = h["avg_cost"]
                        pnl_yuan = round((e.price - entry_px) * sell_sh - sell_fee, 2)
                        pnl_pct = round(pnl_yuan / max(entry_px * sell_sh, 1e-6) * 100.0, 2)
                        # 计算持有期 [open_date, td] 内的 MAE（最大浮亏%）与 MFE（最大浮盈%）
                        s_bars = px_by_sym_date.get(sym) or {}
                        hold_bars = [
                            (d, b) for d, b in sorted(s_bars.items()) if h["open_date"] <= d <= td
                        ]
                        if hold_bars:
                            min_low = min(b[1] for _, b in hold_bars)
                            max_high = max(b[0] for _, b in hold_bars)
                            mae_pct = round(min(0.0, (min_low - entry_px) / entry_px * 100.0), 2)
                            mfe_pct = round(max(0.0, (max_high - entry_px) / entry_px * 100.0), 2)
                        else:
                            mae_pct = round(min(0.0, pnl_pct), 2)
                            mfe_pct = round(max(0.0, pnl_pct), 2)

                        # 检查卖出后 5 日最高价（诊断是否被洗盘止损在地板上）
                        after_bars = [b[0] for d, b in sorted(s_bars.items()) if d > td][:5]
                        post5_rebound_pct = (
                            round((max(after_bars) - e.price) / max(e.price, 1e-6) * 100.0, 2)
                            if after_bars
                            else None
                        )
                        init_sl = h.get("initial_stop_loss")
                        r_multiple: float | None = None
                        if init_sl is not None and 0 < float(init_sl) < entry_px:
                            one_r = (entry_px - float(init_sl)) * sell_sh
                            if one_r > 1e-6:
                                r_multiple = round(pnl_yuan / one_r, 2)
                        closed_trades.append(
                            {
                                "symbol": sym,
                                "name": h["name"],
                                "open_date": h["open_date"],
                                "close_date": td,
                                "entry_price": round(entry_px, 3),
                                "exit_price": round(e.price, 3),
                                "initial_stop_loss": round(float(init_sl), 3)
                                if init_sl is not None
                                else None,
                                "shares": sell_sh,
                                "pnl_yuan": pnl_yuan,
                                "pnl_pct": pnl_pct,
                                "r_multiple": r_multiple,
                                "mae_pct": mae_pct,
                                "mfe_pct": mfe_pct,
                                "post5_rebound_pct": post5_rebound_pct,
                                "strategy_tag": e.strategy_tag or h["strategy_tag"],
                                "market_stage": e.market_stage or h["market_stage"],
                            }
                        )
                        if rem_sh <= 0:
                            holdings.pop(sym, None)
                        else:
                            h["shares"] = rem_sh

        mv = sum(h["shares"] * last_close.get(sym, h["avg_cost"]) for sym, h in holdings.items())
        equity = cash + mv
        if equity > peak_eq:
            peak_eq = equity
        dd = (equity - peak_eq) / max(peak_eq, 1.0) * 100.0
        if dd < max_dd:
            max_dd = dd

        bc = bench_map.get(td)
        if bc and bc > 0 and bench_base is None:
            bench_base = bc
        bench_ret = round((bc / bench_base - 1.0) * 100.0, 2) if (bc and bench_base) else None

        equity_curve.append(
            {
                "trade_date": td,
                "equity": round(equity, 2),
                "return_pct": round((equity / max(total_cap, 1.0) - 1.0) * 100.0, 2),
                "drawdown_pct": round(dd, 2),
                "benchmark_return_pct": bench_ret,
            }
        )
    return closed_trades, equity_curve, max_dd, unmatched_sell_count, unmatched_sell_shares
