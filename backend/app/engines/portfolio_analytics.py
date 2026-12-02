"""本地模拟交易流水、账户净值曲线与 MAE/MFE 交易行为诊断引擎（V4）。

核心职责（纯本地记账与量化诊断，绝不连接实盘交易）：
1. 分批买卖/加减仓/做 T 流水记账，自动按加权平均法同步维护 `PortfolioPosition` 与真实 A 股印花税/佣金；
2. 结合 DuckDB 历史日线逐日重演账户净值曲线，并与沪深 300 基准对比最大回撤、年化收益、胜率与盈亏比；
3. 对每笔已完结交易计算持有期 MAE（最大不利偏移/最大浮亏%）与 MFE（最大有利偏移/最大浮盈%），
   自动诊断散户高频痛点（止损过紧被洗盘、盈利坐过山车、弱势大盘追高胜率低等）。
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import CORE_INDICES, MarketBoard, normalize_symbol
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import PortfolioPosition, Security, TradeExecution


def estimate_a_share_fee(amount_yuan: float, side: str, board: MarketBoard) -> float:
    """按 A 股现行费率估算单笔佣金与印花税（买/卖佣金万2.5最低5元，卖出非ETF收万5印花税）。"""
    amt = max(0.0, float(amount_yuan))
    if amt <= 0:
        return 0.0
    commission = max(5.0, amt * 0.00025)
    stamp_duty = amt * 0.0005 if (side in ("sell", "t_sell") and board != MarketBoard.ETF) else 0.0
    return round(commission + stamp_duty, 2)


class PortfolioAnalyticsEngine:
    """本地模拟账本流水、净值曲线与 MAE/MFE 行为诊断引擎。"""

    def __init__(
        self,
        db: DatabaseManager,
        lake: MarketDataLake,
        risk_engine: Any,
        data_router: Any | None = None,
    ) -> None:
        self._db = db
        self._lake = lake
        self._risk = risk_engine
        self._router = data_router

    async def record_execution(
        self,
        *,
        symbol: str,
        side: str,
        price: float,
        shares: int,
        trade_date: str | None = None,
        name: str = "",
        theme: str = "",
        strategy_tag: str = "常规交易",
        market_stage: str = "",
        thesis: str = "",
        stop_loss: float | None = None,
        target_price: float | None = None,
        sync_position: bool = True,
    ) -> dict[str, Any]:
        """录入一笔分批买入/卖出/做 T 流水，并自动同步本地模拟持仓表。"""
        clean_side = side.strip().lower()
        if clean_side not in ("buy", "sell", "t_buy", "t_sell"):
            raise ValueError("side 必须为 buy / sell / t_buy / t_sell")
        if price <= 0 or shares <= 0:
            raise ValueError("成交价与股数必须大于 0")

        norm = normalize_symbol(symbol)
        std = norm.standard
        td = (trade_date or trading_calendar.last_trading_day(datetime.now(CN_TZ).date()).isoformat()).strip()[:10]
        fee = estimate_a_share_fee(price * shares, clean_side, norm.board)

        realized_pnl: float | None = None
        realized_pct: float | None = None
        cost_before: float | None = None
        resolved_name = name.strip()
        resolved_theme = theme.strip()

        async with self._db.session() as sess:
            sec = await sess.get(Security, std)
            if not resolved_name:
                resolved_name = (sec.name if sec and sec.name else "") or CORE_INDICES.get(std, std)
            if not resolved_theme and sec and sec.industry:
                resolved_theme = sec.industry

            pos = await sess.scalar(
                select(PortfolioPosition).where(PortfolioPosition.symbol == std)
            )
            if pos is not None:
                cost_before = float(pos.avg_cost)

            if sync_position:
                if clean_side in ("buy", "t_buy"):
                    if pos is None:
                        eff_cost = round((price * shares + fee) / shares, 4)
                        pos = PortfolioPosition(
                            symbol=std,
                            name=resolved_name,
                            theme=resolved_theme,
                            shares=int(shares),
                            avg_cost=eff_cost,
                            stop_loss=stop_loss,
                            target_price=target_price,
                            thesis=thesis[:255],
                            opened_at=td,
                            updated_at=datetime.now(CN_TZ),
                        )
                        sess.add(pos)
                    else:
                        new_shares = int(pos.shares) + int(shares)
                        total_cost = pos.avg_cost * pos.shares + price * shares + fee
                        pos.shares = new_shares
                        pos.avg_cost = round(total_cost / max(1, new_shares), 4)
                        if resolved_name:
                            pos.name = resolved_name
                        if resolved_theme and not pos.theme:
                            pos.theme = resolved_theme
                        if stop_loss is not None:
                            pos.stop_loss = stop_loss
                        if target_price is not None:
                            pos.target_price = target_price
                        if thesis:
                            pos.thesis = thesis[:255]
                        pos.updated_at = datetime.now(CN_TZ)
                else:
                    # sell / t_sell
                    if pos is not None and pos.shares > 0:
                        sell_qty = min(int(shares), int(pos.shares))
                        realized_pnl = round((price - pos.avg_cost) * sell_qty - fee, 2)
                        denom = pos.avg_cost * sell_qty
                        realized_pct = round(realized_pnl / denom * 100.0, 2) if denom > 0 else 0.0
                        rem_shares = int(pos.shares) - sell_qty
                        if rem_shares <= 0:
                            await sess.delete(pos)
                        else:
                            # 做 T 卖出摊薄剩余持仓成本；常规减仓保持均价
                            if clean_side == "t_sell":
                                rem_cost = (pos.avg_cost * pos.shares - (price * sell_qty - fee)) / rem_shares
                                pos.avg_cost = round(max(0.01, rem_cost), 4)
                            pos.shares = rem_shares
                            pos.updated_at = datetime.now(CN_TZ)

            rec = TradeExecution(
                trade_date=td,
                symbol=std,
                name=resolved_name,
                side=clean_side,
                price=round(float(price), 4),
                shares=int(shares),
                fee_yuan=fee,
                strategy_tag=strategy_tag.strip()[:64] or "常规交易",
                market_stage=market_stage.strip()[:32],
                thesis=thesis.strip()[:255],
                cost_basis_before=round(cost_before, 4) if cost_before is not None else None,
                realized_pnl_yuan=realized_pnl,
                realized_pnl_pct=realized_pct,
            )
            sess.add(rec)
            await sess.flush()
            out_id = rec.id

        return {
            "id": out_id,
            "trade_date": td,
            "symbol": std,
            "name": resolved_name,
            "side": clean_side,
            "price": round(float(price), 4),
            "shares": int(shares),
            "fee_yuan": fee,
            "realized_pnl_yuan": realized_pnl,
            "realized_pnl_pct": realized_pct,
        }

    async def list_executions(
        self, *, limit: int = 120, symbol: str | None = None
    ) -> list[dict[str, Any]]:
        async with self._db.session() as sess:
            stmt = select(TradeExecution).order_by(
                desc(TradeExecution.trade_date), desc(TradeExecution.id)
            )
            if symbol:
                stmt = stmt.where(TradeExecution.symbol == normalize_symbol(symbol).standard)
            rows = (await sess.execute(stmt.limit(max(1, min(limit, 500))))).scalars().all()
        return [
            {
                "id": r.id,
                "trade_date": r.trade_date,
                "symbol": r.symbol,
                "name": r.name,
                "side": r.side,
                "price": r.price,
                "shares": r.shares,
                "amount_yuan": round(r.price * r.shares, 2),
                "fee_yuan": r.fee_yuan,
                "strategy_tag": r.strategy_tag,
                "market_stage": r.market_stage,
                "thesis": r.thesis,
                "cost_basis_before": r.cost_basis_before,
                "realized_pnl_yuan": r.realized_pnl_yuan,
                "realized_pnl_pct": r.realized_pnl_pct,
            }
            for r in rows
        ]

    async def delete_execution(self, exec_id: int) -> bool:
        async with self._db.session() as sess:
            row = await sess.get(TradeExecution, exec_id)
            if row is None:
                return False
            await sess.delete(row)
        return True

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
                "behavior_diagnostics": [
                    "尚未录入分批买卖流水。建议在下方「买卖流水记账」中记录每次买入/加减仓/做 T，系统将自动生成净值曲线与 MAE/MFE 行为体检。"
                ],
            }

        # 1. 拉取涉及标的和沪深 300 的本地日线用于逐日市值重演与 MAE/MFE 计算
        symbols = sorted({e.symbol for e in execs})
        bars_map = self._lake.get_daily_bars_batch(
            symbols, limit_per_symbol=max(window_days + 40, 260)
        )
        bench_df = self._lake.get_daily_bars("000300.SH", limit=max(window_days + 40, 260), is_index=True)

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
        timeline = sorted(d for d in all_dates if d >= first_exec_date)[-window_days:]

        # 2. 按时间轴重演每日现金、持仓市值与净值，同时追踪每笔闭环交易（含 MAE / MFE）
        execs_by_date: dict[str, list[TradeExecution]] = defaultdict(list)
        for e in execs:
            execs_by_date[e.trade_date].append(e)

        cash = float(total_cap)
        holdings: dict[str, dict[str, Any]] = {}  # sym -> {shares, avg_cost, open_date, strategy_tag, market_stage, name}
        last_close: dict[str, float] = {}
        closed_trades: list[dict[str, Any]] = []
        equity_curve: list[dict[str, Any]] = []
        peak_eq = float(total_cap)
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
                            "open_date": td,
                            "strategy_tag": e.strategy_tag or "常规交易",
                            "market_stage": e.market_stage or "未标注",
                            "name": e.name or sym,
                        }
                    else:
                        new_sh = h["shares"] + e.shares
                        h["avg_cost"] = (h["avg_cost"] * h["shares"] + e.price * e.shares + e.fee_yuan) / max(1, new_sh)
                        h["shares"] = new_sh
                else:
                    cash += e.price * e.shares - e.fee_yuan
                    h = holdings.get(sym)
                    if h and h["shares"] > 0:
                        sell_sh = min(e.shares, h["shares"])
                        entry_px = h["avg_cost"]
                        pnl_yuan = round((e.price - entry_px) * sell_sh - e.fee_yuan, 2)
                        pnl_pct = round((e.price - entry_px) / max(entry_px, 1e-6) * 100.0, 2)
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
                        after_bars = [
                            b[0] for d, b in sorted(s_bars.items()) if d > td
                        ][:5]
                        post5_rebound_pct = (
                            round((max(after_bars) - e.price) / max(e.price, 1e-6) * 100.0, 2)
                            if after_bars
                            else None
                        )
                        closed_trades.append(
                            {
                                "symbol": sym,
                                "name": h["name"],
                                "open_date": h["open_date"],
                                "close_date": td,
                                "entry_price": round(entry_px, 3),
                                "exit_price": round(e.price, 3),
                                "shares": sell_sh,
                                "pnl_yuan": pnl_yuan,
                                "pnl_pct": pnl_pct,
                                "mae_pct": mae_pct,
                                "mfe_pct": mfe_pct,
                                "post5_rebound_pct": post5_rebound_pct,
                                "strategy_tag": e.strategy_tag or h["strategy_tag"],
                                "market_stage": e.market_stage or h["market_stage"],
                            }
                        )
                        h["shares"] -= sell_sh
                        if h["shares"] <= 0:
                            holdings.pop(sym, None)

            mv = sum(
                h["shares"] * last_close.get(sym, h["avg_cost"])
                for sym, h in holdings.items()
            )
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

        # 3. 统计与个人交易行为毒瘤诊断
        wins = [t for t in closed_trades if t["pnl_yuan"] > 0]
        losses = [t for t in closed_trades if t["pnl_yuan"] <= 0]
        win_rate = round(len(wins) / len(closed_trades) * 100.0, 1) if closed_trades else 0.0
        avg_win = sum(t["pnl_pct"] for t in wins) / len(wins) if wins else 0.0
        avg_loss = abs(sum(t["pnl_pct"] for t in losses) / len(losses)) if losses else 0.0
        pl_ratio = round(avg_win / avg_loss, 2) if avg_loss > 1e-6 else (round(avg_win, 2) if avg_win > 0 else None)
        total_realized = round(sum(t["pnl_yuan"] for t in closed_trades), 2)
        avg_mae = round(sum(t["mae_pct"] for t in closed_trades) / len(closed_trades), 2) if closed_trades else None
        avg_mfe = round(sum(t["mfe_pct"] for t in closed_trades) / len(closed_trades), 2) if closed_trades else None

        # 按策略 & 大盘阶段归因
        def _group_attr(key_field: str) -> list[dict[str, Any]]:
            buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for t in closed_trades:
                buckets[str(t.get(key_field) or "未标注")].append(t)
            rows = []
            for k, arr in buckets.items():
                w = sum(1 for x in arr if x["pnl_yuan"] > 0)
                rows.append(
                    {
                        "label": k,
                        "trades": len(arr),
                        "win_rate_pct": round(w / len(arr) * 100.0, 1),
                        "avg_pnl_pct": round(sum(x["pnl_pct"] for x in arr) / len(arr), 2),
                        "total_pnl_yuan": round(sum(x["pnl_yuan"] for x in arr), 2),
                    }
                )
            rows.sort(key=lambda x: x["total_pnl_yuan"], reverse=True)
            return rows

        strat_attr = _group_attr("strategy_tag")
        stage_attr = _group_attr("market_stage")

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

        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "initial_capital": round(total_cap, 2),
            "has_executions": True,
            "summary": {
                "execution_count": len(execs),
                "closed_trades": len(closed_trades),
                "win_rate_pct": win_rate,
                "profit_loss_ratio": pl_ratio,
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
            "behavior_diagnostics": diagnostics,
        }
