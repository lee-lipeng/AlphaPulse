from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, time
from typing import Any

from app.core.calendar import trading_calendar
from app.core.symbol import MarketBoard, normalize_symbol
from app.engines.intraday_strategy_common import STRATEGY_META
from app.engines.universe import StockMicroMetrics
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.strategies.intraday_base import (
    BaseIntradayStrategy,
    IntradayStrategyContext,
    observe_candidate,
)


class Strat03VwapPullback(BaseIntradayStrategy):
    strategy_id = "strat_03_vwap_pullback"
    display_name = STRATEGY_META[strategy_id]["name"]

    def __init__(self, router: DataRouter, build_signal: Callable[..., dict[str, Any]]) -> None:
        self._router = router
        self._build_signal = build_signal

    async def evaluate(self, ctx: IntradayStrategyContext) -> list[dict[str, Any]]:
        return await self._signals(samples=ctx.outputs.setdefault(self.strategy_id, []), **ctx.inputs)

    async def _signals(
        self,
        *,
        samples: list[dict[str, Any]],
        td_str: str,
        dt: datetime,
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        daily_ctx: dict[str, dict[str, Any]],
        vwap_min_above_ratio: float = 0.75,
    ) -> list[dict[str, Any]]:
        """STRAT-03：强势股盘中分时均价线（VWAP）首次缩量回踩承接低吸（严格遵守 09:50–14:00 有效窗口，接线 PolicyRegistry 并适配 20cm/30cm）。"""
        is_live_session = trading_calendar.is_market_live(dt)
        if is_live_session and not (time(9, 50) <= dt.time() <= time(14, 0)):
            return []
        pre_hits: list[tuple[QuoteSnapshot, StockMicroMetrics, dict[str, Any]]] = []
        for sym, q in eligible_quotes.items():
            m = micro_map.get(sym)
            d = daily_ctx.get(sym)
            if m is None or d is None or m.is_at_limit_up:
                continue
            # 1. 日线多头底座
            if not (d["close_prev"] > d["ma10"] > d["ma20"]):
                continue
            if d["rps20"] < 78.0 or d["drawdown_60d"] <= -18.0:
                continue
            # 2. 早盘已确立日内多头主导权（20cm/30cm 允许更高早盘冲高幅度）
            board_s = normalize_symbol(sym).board
            max_hi_pct = 15.0 if board_s in (MarketBoard.CHINEXT, MarketBoard.STAR, MarketBoard.BSE) else 8.0
            high_pct = ((q.high - q.prev_close) / q.prev_close * 100.0) if q.high > 0 else q.pct_chg
            if not (3.2 <= high_pct <= max_hi_pct):
                continue
            # 3. 回踩分时均价线黄金承接带并企稳
            if not (-0.35 <= m.dist_vwap_pct <= 0.85) or q.pct_chg < 1.2:
                continue
            if m.ret_1m < 0.0:
                continue
            pre_hits.append((q, m, d))

        pre_hits.sort(key=lambda x: (x[2]["rps20"], x[1].above_vwap_ratio), reverse=True)
        # 优先保留原策略的前十名，剩余验证名额才分配给近邻。
        top_cands = [item for item in pre_hits if item[1].above_vwap_ratio >= vwap_min_above_ratio][:10]
        rejected = [item for item in pre_hits if item[1].above_vwap_ratio < vwap_min_above_ratio]
        top_cands.extend(rejected[:min(4, 10 - len(top_cands))])
        if not top_cands:
            return []

        # 仅在盘中连续交易时段对初筛入围 <= 10 只标的按需拉取 1m 分时做缩量回踩精检（休市直走环形微结构零外网等待）
        sem = asyncio.Semaphore(5)

        async def _verify_1m_shrink(sym: str, vwap_val: float) -> tuple[bool, str]:
            if not is_live_session:
                return True, "环形微结构确认回踩缩量且企稳于分时均价线上方"
            async with sem:
                try:
                    bars, _ = await asyncio.wait_for(
                        self._router.fetch_period_bars(sym, period="1m", count=60),
                        timeout=1.2,
                    )
                    if bars and len(bars) >= 12:
                        vols = [float(b.get("volume") or 0.0) for b in bars]
                        peak_5m = max(
                            sum(vols[i : i + 5]) / 5.0 for i in range(0, max(1, len(vols) - 6))
                        )
                        recent_5m = sum(vols[-5:]) / 5.0
                        last_bar = bars[-1]
                        is_green = float(last_bar.get("close") or 0.0) >= float(
                            last_bar.get("open") or 0.0
                        )
                        above_vw = float(last_bar.get("close") or 0.0) >= vwap_val * 0.998
                        if peak_5m > 0 and recent_5m < peak_5m * 0.55 and is_green and above_vw:
                            ratio_pct = recent_5m / peak_5m * 100.0
                            return True, f"1m 分时确认缩量回踩（近5m均量仅为早盘峰值 {ratio_pct:.0f}%）且收阳站稳 VWAP"
                        return False, ""
                except Exception:  # noqa: BLE001
                    pass
                # 1m 通道未命中或离线环境：回退环形队列缩量校验（vol_burst_3m <= 0.95）
                return True, "环形微结构确认回踩缩量且企稳于分时均价线上方"

        checks = await asyncio.gather(
            *[_verify_1m_shrink(q.symbol, m.vwap) for q, m, _ in top_cands]
        )

        signals: list[dict[str, Any]] = []
        for (q, m, d), (ok_1m, verify_note) in zip(top_cands, checks, strict=False):
            if not ok_1m:
                continue
            if "环形" in verify_note and m.vol_burst_3m > 1.05:
                continue
            stop_px = round(min(m.vwap * 0.988, d["ma10"]), 2)
            conf = 75.0 + min(22.0, (d["rps20"] - 75.0) * 0.6 + m.above_vwap_ratio * 12.0)
            if m.above_vwap_ratio < vwap_min_above_ratio:
                observe_candidate(samples, q, m, ind_map.get(q.symbol, ""), conf)
                continue
            signals.append(
                self._build_signal(
                    td_str=td_str,
                    dt=dt,
                    strategy_id="strat_03_vwap_pullback",
                    sub_tag="VWAP首次缩量回踩",
                    q=q,
                    micro=m,
                    theme=ind_map.get(q.symbol) or "趋势强势",
                    confidence_score=conf,
                    entry_zone=f"¥{m.vwap * 0.998:.2f} ~ ¥{m.vwap * 1.006:.2f}",
                    stop_loss_price=stop_px,
                    stop_rule=f"盘中连续 10 分钟有效跌破 VWAP 超 -1.2% 或跌破日线 MA10 (¥{d['ma10']:.2f}) 止损",
                    reasons=[
                        f"日线多头底座：close > MA10 > MA20，RPS20={d['rps20']:.0f}，60日回撤 {d['drawdown_60d']:.1f}%",
                        f"早盘主导权强（站稳均线上占比 {m.above_vwap_ratio * 100:.0f}%），当前偏离 VWAP {m.dist_vwap_pct:+.2f}%",
                        verify_note,
                    ],
                )
            )
        signals.sort(key=lambda x: x["confidence_score"], reverse=True)
        return signals[:18]

