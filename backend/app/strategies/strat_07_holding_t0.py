from __future__ import annotations

import asyncio
import math
from datetime import datetime, time
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np

else:
    np = lazy_module("numpy")
from collections.abc import Callable

from app.core.symbol import MarketBoard, calc_limit_prices, normalize_symbol
from app.engines.intraday_strategy_common import STRATEGY_META, IntradayRegimeMode
from app.engines.technical import TechnicalEngine
from app.engines.universe import StockMicroMetrics, compute_adaptive_vwap
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.db import DatabaseManager
from app.storage.models import (
    PortfolioPosition,
    TradeExecution,
)
from app.strategies.intraday_base import BaseIntradayStrategy, IntradayStrategyContext


class Strat07HoldingT0(BaseIntradayStrategy):
    strategy_id = "strat_07_holding_t0"
    display_name = STRATEGY_META[strategy_id]["name"]

    def __init__(self, db: DatabaseManager, router: DataRouter, build_signal: Callable[..., dict[str, Any]]) -> None:
        self._db = db
        self._router = router
        self._build_signal = build_signal

    async def evaluate(self, ctx: IntradayStrategyContext) -> list[dict[str, Any]]:
        return await self._signals(**ctx.inputs)

    async def _signals(
        self,
        *,
        td_str: str,
        dt: datetime,
        positions: list[PortfolioPosition],
        quote_map: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        daily_ctx: dict[str, dict[str, Any]],
        red_syms: set[str],
        gate_mode: IntradayRegimeMode,
        t0_min_net_spread_pct: float = 1.2,
    ) -> list[dict[str, Any]]:
        """STRAT-07：本地模拟持仓股盘中「正 T / 倒 T 降本辅助信号」（严格校验 A 股 T+1 可卖底仓与尾盘截止时刻）。"""
        if not positions:
            return []

        # 统计当日已买入冻结股数，严禁对当日新买锁仓股发出违背 T+1 的“倒T高抛”信号
        today_bought_map: dict[str, int] = {}
        try:
            async with self._db.read_session() as sess:
                b_rows = (
                    await sess.execute(
                        select(TradeExecution.symbol, TradeExecution.shares).where(
                            TradeExecution.trade_date == td_str,
                            TradeExecution.side.in_(["buy", "t_buy"]),
                        )
                    )
                ).all()
            for bs, bsh in b_rows:
                today_bought_map[str(bs)] = today_bought_map.get(str(bs), 0) + int(bsh or 0)
        except Exception:  # noqa: BLE001
            today_bought_map = {}

        sem = asyncio.Semaphore(5)

        async def _load_1m_stats(sym: str) -> tuple[float, float]:
            """拉取单只持仓股 1m 分时计算日内波动率标准差与 1m RSI6。"""
            async with sem:
                try:
                    bars, _ = await asyncio.wait_for(
                        self._router.fetch_period_bars(sym, period="1m", count=60),
                        timeout=1.8,
                    )
                    if bars and len(bars) >= 8:
                        closes = np.asarray([float(b["close"]) for b in bars], dtype=np.float64)
                        mean_c = float(np.mean(closes))
                        std_pct = (float(np.std(closes)) / mean_c * 100.0) if mean_c > 0 else 1.0
                        rsi6_arr = TechnicalEngine._calc_rsi(closes, 6)
                        valid_r = [float(v) for v in rsi6_arr if not math.isnan(float(v))]
                        rsi6 = valid_r[-1] if valid_r else 50.0
                        return std_pct, rsi6
                except Exception:  # noqa: BLE001
                    pass
                return 1.0, 50.0

        stats_list = await asyncio.gather(*[_load_1m_stats(p.symbol) for p in positions[:20]])
        signals: list[dict[str, Any]] = []

        for pos, (intraday_std_pct, rsi6_1m) in zip(positions[:20], stats_list, strict=False):
            q = quote_map.get(pos.symbol)
            if q is None or q.price <= 0 or q.prev_close <= 0:
                continue
            m = micro_map.get(pos.symbol)
            if m is None:
                vw = compute_adaptive_vwap(q.price, q.volume, q.amount, q.low, q.high)
                dist_v = round((q.price - vw) / vw * 100.0, 2) if vw > 0 else 0.0
                up_lim, _ = calc_limit_prices(q.prev_close, q.symbol, q.name)
                m = StockMicroMetrics(
                    symbol=q.symbol,
                    vwap=vw,
                    dist_vwap_pct=dist_v,
                    above_vwap_ratio=0.5,
                    ret_1m=0.0,
                    ret_3m=0.0,
                    ret_5m=0.0,
                    amt_3m=0.0,
                    vol_burst_3m=1.0,
                    drawdown_from_high_pct=0.0,
                    rebound_from_low_pct=0.0,
                    is_at_limit_up=(up_lim > 0 and q.price >= up_lim - 0.01 and q.pct_chg > 0),
                    seal_amount=0.0,
                    seal_to_amount_pct=0.0,
                    seal_to_circ_pct=0.0,
                    seal_delta_1m_pct=0.0,
                )

            d = daily_ctx.get(pos.symbol) or {}
            is_etf = normalize_symbol(pos.symbol).board == MarketBoard.ETF
            friction_pct = 0.08 if is_etf else 0.20
            threshold_pct = max(2.2, round(1.8 * intraday_std_pct, 2))
            expected_net_pct = round(abs(m.dist_vwap_pct) - friction_pct, 2)

            # 必须满足扣除双边交易摩擦后净降本空间 >= t0_min_net_spread_pct
            if abs(m.dist_vwap_pct) < threshold_pct or expected_net_pct < t0_min_net_spread_pct:
                continue

            avail_shares = pos.shares if is_etf else max(0, int(pos.shares) - today_bought_map.get(pos.symbol, 0))

            # 1) 倒 T 先卖后买（严格要求拥有 >=200 股可卖底仓以免 100 股直接清仓，且不卖飞硬封涨停板）
            if m.dist_vwap_pct >= threshold_pct and not m.is_at_limit_up and avail_shares >= 200:
                near_resist = (
                    (d.get("boll_upper") and q.price >= float(d["boll_upper"]) * 0.985)
                    or (d.get("high_20d") and q.price >= float(d["high_20d"]) * 0.985)
                    or rsi6_1m >= 82.0
                    or m.dist_vwap_pct >= threshold_pct + 0.6
                )
                if near_resist:
                    sell_shares = min(avail_shares - 100, max(100, (avail_shares // 3 // 100) * 100))
                    signals.append(
                        self._build_signal(
                            td_str=td_str,
                            dt=dt,
                            strategy_id="strat_07_holding_t0",
                            sub_tag="倒T高抛降本",
                            q=q,
                            micro=m,
                            theme=pos.theme or ind_map.get(pos.symbol) or "持仓标的",
                            confidence_score=78.0 + min(18.0, expected_net_pct * 4.5),
                            entry_zone=f"高抛约 {sell_shares} 股（可卖底仓 {avail_shares} 股），回落至 VWAP (¥{m.vwap:.2f}) 接回",
                            stop_loss_price=pos.stop_loss,
                            stop_rule=f"建议先高抛底仓 1/3 ~ 1/2，待回落至 VWAP (¥{m.vwap:.2f}) 附近接回（实扣摩擦 {friction_pct:.2f}%，预估净差价 +{expected_net_pct:.2f}%）",
                            reasons=[
                                f"脉冲急拉偏离分时均价线 +{m.dist_vwap_pct:.2f}%（阈值 ≥ +{threshold_pct:.2f}%），1m RSI6={rsi6_1m:.0f}",
                                f"扣除摩擦 {friction_pct:.2f}% 后具备 +{expected_net_pct:.2f}% 净降本空间，未封死涨停无卖飞硬板冲突",
                            ],
                        )
                    )
            # 2) 正 T 先买后卖（急杀低吸：需有可卖底仓还原、非尾盘 14:40 后防被动加仓、非退潮冻结且无红灯雷）
            elif (
                m.dist_vwap_pct <= -threshold_pct
                and avail_shares >= 100
                and dt.time() < time(14, 40)
                and gate_mode != "DEFENSIVE_FREEZE"
                and pos.symbol not in red_syms
            ):
                ma10 = float(d.get("ma10") or 0.0)
                ma20 = float(d.get("ma20") or 0.0)
                near_sup = (
                    (ma10 > 0 and q.price >= ma10 * 0.985)
                    or (ma20 > 0 and q.price >= ma20 * 0.985)
                    or m.ret_1m >= 0.0
                )
                if near_sup:
                    buy_shares = max(100, (pos.shares // 3 // 100) * 100)
                    signals.append(
                        self._build_signal(
                            td_str=td_str,
                            dt=dt,
                            strategy_id="strat_07_holding_t0",
                            sub_tag="正T急杀低吸",
                            q=q,
                            micro=m,
                            theme=pos.theme or ind_map.get(pos.symbol) or "持仓标的",
                            confidence_score=74.0 + min(18.0, expected_net_pct * 4.0),
                            entry_zone=f"低吸不超过 {buy_shares} 股，反弹至 VWAP (¥{m.vwap:.2f}) 卖出还原",
                            stop_loss_price=pos.stop_loss or round(q.price * 0.97, 2),
                            stop_rule=f"建议低吸不超过底仓 1/3 仓位做正 T，反弹至 VWAP (¥{m.vwap:.2f}) 或收盘前务必卖出同等股数完成仓位还原（严禁把做 T 变成被动死扛加仓）",
                            reasons=[
                                f"情绪急杀偏离分时均价线 {m.dist_vwap_pct:.2f}%（阈值 ≤ -{threshold_pct:.2f}%），排雷绿灯且大盘非退潮冻结",
                                f"扣除摩擦 {friction_pct:.2f}% 后回归 VWAP 具备 +{expected_net_pct:.2f}% 净降本空间",
                            ],
                        )
                    )

        return signals

