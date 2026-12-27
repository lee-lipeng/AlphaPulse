from __future__ import annotations

import asyncio
from bisect import bisect_right
from typing import TYPE_CHECKING, Any

from loguru import logger

from app.core.calendar import trading_calendar
from app.core.config_center import runtime_config_center
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import polars as pl

else:
    pl = lazy_module("polars")
from app.core.symbol import MarketBoard, normalize_symbol
from app.strategies.base import BaseStrategy


class ScreenerEngineValidationMixin:
    def _run_realistic_t1_validation(
        self,
        bundles: list[tuple[str, str, str, pl.DataFrame]],
        dsl: dict[str, Any] | None,
        plugin_strategy: BaseStrategy | None,
        bench_df: pl.DataFrame,
        *,
        valuation_history: dict[str, Any] | None = None,
        capital_flow_history: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """执行 A 股真实撮合与摩擦成本历史回测验证（OPT-17）：
        - T 日收盘出信号 → T+1 日开盘价买入（若 T+1 一字涨停封死买不进则自动剔除并计数）；
        - 持仓 h 个交易日后收盘卖出（若当日一字跌停封死卖不出则顺延至首个开板日收盘成交）；
        - 扣除交易摩擦：A股股票 0.19%（卖出印花税 0.05% + 双向佣金 0.04% + 滑点 0.10%），场内 ETF 0.14%（免印花税）；
        - 对照同期沪深300指数精确核算超额收益 Alpha 与分行情环境表现。
        """
        horizons = (1, 3, 5, 10)
        net_rets: dict[int, list[float]] = {h: [] for h in horizons}
        gross_rets: dict[int, list[float]] = {h: [] for h in horizons}
        alphas: dict[int, list[float]] = {h: [] for h in horizons}
        drawdowns: dict[int, list[float]] = {h: [] for h in horizons}
        regime_rets5: dict[str, list[float]] = {"上升趋势期": [], "震荡分化期": [], "下跌退潮期": []}

        bench_map: dict[str, tuple[float, float, str]] = {}
        bench_ret20_map: dict[str, float] = {}
        if not bench_df.is_empty():
            b_dates = [str(x) for x in bench_df["trade_date"].to_list()]
            b_opens = [float(x) for x in bench_df["open"].to_list()]
            b_closes = [float(x) for x in bench_df["close"].to_list()]
            for bi, d_str in enumerate(b_dates):
                ma20 = sum(b_closes[max(0, bi - 19) : bi + 1]) / max(1, min(20, bi + 1))
                ma60 = sum(b_closes[max(0, bi - 59) : bi + 1]) / max(1, min(60, bi + 1))
                reg = (
                    "上升趋势期"
                    if b_closes[bi] >= ma20 and ma20 >= ma60
                    else "下跌退潮期"
                    if b_closes[bi] < ma20 and ma20 < ma60
                    else "震荡分化期"
                )
                bench_map[d_str] = (b_opens[bi], b_closes[bi], reg)
                if bi >= 20 and b_closes[bi - 20] > 0 and b_closes[bi] > 0:
                    bench_ret20_map[d_str] = round((b_closes[bi] / b_closes[bi - 20] - 1.0) * 100.0, 2)

        if valuation_history is None and capital_flow_history is None and hasattr(self, "_lake"):
            valuation_history, capital_flow_history = self._load_validation_histories(bundles, dsl, plugin_strategy)
        valuation_history = valuation_history or {}
        capital_flow_history = capital_flow_history or {}
        val_dates = {sym: [item[0] for item in history] for sym, history in valuation_history.items()}
        flow_dates = {sym: [item[0] for item in history] for sym, history in capital_flow_history.items()}
        # Build historical ranks before evaluating individual conditions. Using bars dated
        # after the signal to construct a return would change the strategy being verified.
        cross_secs: dict[str, tuple[list[tuple[str, float]], list[tuple[str, float]]]] = {}
        _build_cross_sections(bundles, cross_secs)
        ranks = {
            d: (self._average_rank_scores(short, rps=True), self._average_rank_scores(long, rps=True))
            for d, (short, long) in cross_secs.items()
        }
        sample_signals = 0
        skipped_unbuyable = 0
        unclosed: dict[int, int] = dict.fromkeys(horizons, 0)

        cost_cfg = getattr(self, "_runtime_config", runtime_config_center).current.trading_cost
        base_comm_slip_pct = (cost_cfg.commission_rate * 2.0 + cost_cfg.default_slippage_bps * 2.0 / 10_000.0) * 100.0
        stamp_pct = cost_cfg.stamp_tax_rate * 100.0

        for sym, name, theme, df in bundles:
            if len(df) < 75:
                continue
            is_etf = normalize_symbol(sym).board == MarketBoard.ETF
            friction_pct = round(base_comm_slip_pct + (0.0 if is_etf else stamp_pct), 4)

            dates = [str(x) for x in df["trade_date"].to_list()]
            opens = [float(x) for x in df["open"].to_list()]
            closes = [float(x) for x in df["close"].to_list()]
            highs = [float(x) for x in df["high"].to_list()]
            lows = [float(x) for x in df["low"].to_list()]
            vols = [float(x) for x in df["volume"].to_list()]
            amounts = [float(x or 0.0) for x in df["amount"].to_list()]
            turns = (
                [float(x) if x is not None else 0.0 for x in df["turnover_rate"].to_list()]
                if "turnover_rate" in df.columns
                else [0.0] * len(closes)
            )
            n = len(closes)
            scales = self.historical_price_scales(df)

            start_i = max(60, n - 180)
            end_i = n - 13
            last_hit = -10
            for i in range(start_i, end_i):
                if i - last_hit < 5 or closes[i] <= 0:
                    continue
                snap = self._fast_historical_snapshot(
                    sym,
                    name,
                    theme,
                    opens,
                    closes,
                    highs,
                    lows,
                    vols,
                    amounts,
                    turns,
                    i,
                    bench_ret20=bench_ret20_map.get(dates[i], 0.0),
                )
                td = dates[i]
                rank20, rank60 = ranks.get(td, ({}, {}))
                snap["rps20"] = rank20.get(sym)
                snap["rps60"] = rank60.get(sym)
                snap["rs_excess_20d"] = (
                    round(snap["ret_20d"] - bench_ret20_map[td], 2) if td in bench_ret20_map else None
                )
                val_idx = bisect_right(val_dates.get(sym, []), td) - 1
                st_name = name
                if val_idx >= 0:
                    val = valuation_history[sym][val_idx][1]
                    snap.update({f: val.get(f) for f in ("pe_ttm", "pb", "total_mv_yi")})
                    st_name = "ST" if val.get("is_st") else ""
                flow_idx = bisect_right(flow_dates.get(sym, []), td) - 1
                if flow_idx >= 0:
                    recent = capital_flow_history[sym][max(0, flow_idx - 4): flow_idx + 1]
                    snap["main_net_5d_wan"] = round(sum(x[1] for x in recent) / 1e4, 2)
                    snap["main_net_ratio"] = recent[-1][2]
                if plugin_strategy is not None:
                    ok, _, _ = plugin_strategy.evaluate(snap)
                else:
                    assert dsl is not None
                    ok, _, _ = self.evaluate_dsl(snap, dsl)
                if not ok:
                    continue

                # 日线不含开盘排队信息，开盘涨停保守跳过，不能使用当日最低价反推开盘可买性。
                entry_idx = i + 1
                entry_open = opens[entry_idx]
                up_lim_t1, _ = self.historical_limit_prices(closes[i], sym, st_name, dates[entry_idx], scales[entry_idx])
                if entry_open <= 0 or (up_lim_t1 > 0 and entry_open >= up_lim_t1 - 1e-8):
                    skipped_unbuyable += 1
                    continue

                last_hit = i
                sample_signals += 1
                entry_dt = dates[entry_idx]
                b_entry = bench_map.get(entry_dt)
                signal_index = bench_map.get(td)
                entry_regime = signal_index[2] if signal_index else "未知行情"

                for h in horizons:
                    raw_exit_idx = entry_idx + h
                    if raw_exit_idx >= n:
                        continue
                    # T+1 锁定期后只在可执行的收盘价平仓，末日仍封跌停则单列未平仓。
                    exit_idx = raw_exit_idx
                    while exit_idx < n:
                        hist_idx = bisect_right(val_dates.get(sym, []), dates[exit_idx - 1]) - 1
                        exit_st = st_name
                        if hist_idx >= 0:
                            exit_st = "ST" if valuation_history[sym][hist_idx][1].get("is_st") else ""
                        _, dn_lim = self.historical_limit_prices(
                            closes[exit_idx - 1], sym, exit_st, dates[exit_idx], scales[exit_idx]
                        )
                        # Closing execution unavailable if the closing print is pinned at limit-down.
                        if dn_lim > 0 and closes[exit_idx] <= dn_lim + 1e-8:
                            exit_idx += 1
                        else:
                            break
                    if exit_idx >= n:
                        unclosed[h] += 1
                        continue

                    exit_p = closes[exit_idx]
                    gross_r = (exit_p / entry_open - 1.0) * 100.0
                    net_r = gross_r - friction_pct
                    peak, dd = entry_open, 0.0
                    for close in closes[entry_idx: exit_idx + 1]:
                        peak = max(peak, close)
                        dd = min(dd, (close / peak - 1.0) * 100.0)

                    b_exit = bench_map.get(dates[exit_idx])
                    if b_entry and b_exit and b_entry[0] > 0 and b_exit[1] > 0:
                        alphas[h].append(net_r - (b_exit[1] / b_entry[0] - 1.0) * 100.0)

                    gross_rets[h].append(gross_r)
                    net_rets[h].append(net_r)
                    drawdowns[h].append(dd)
                    if h == 5:
                        regime_rets5.setdefault(entry_regime, []).append(net_r)

        horizon_stats: list[dict[str, Any]] = []
        for h in horizons:
            rets = net_rets[h]
            grets = gross_rets[h]
            alps = alphas[h]
            dds = drawdowns[h]
            cnt = len(rets)
            if cnt == 0:
                horizon_stats.append(
                    {
                        "horizon": f"T+{h}",
                        "days": h,
                        "samples": 0,
                        "win_rate": 0.0,
                        "avg_return": 0.0,
                        "gross_return": 0.0,
                        "alpha_vs_hs300": None,
                        "benchmark_samples": 0,
                        "unclosed_samples": unclosed[h],
                        "profit_loss_ratio": None,
                        "max_drawdown": 0.0,
                    }
                )
            else:
                wins = [r for r in rets if r > 0]
                losses = [abs(r) for r in rets if r < 0]
                avg_win = sum(wins) / len(wins) if wins else 0.0
                avg_loss = sum(losses) / len(losses) if losses else None
                plr = round(avg_win / avg_loss, 2) if avg_loss else None
                horizon_stats.append(
                    {
                        "horizon": f"T+{h}",
                        "days": h,
                        "samples": cnt,
                        "win_rate": round(len(wins) / cnt * 100.0, 1),
                        "avg_return": round(sum(rets) / cnt, 2),
                        "gross_return": round(sum(grets) / cnt, 2),
                        "alpha_vs_hs300": round(sum(alps) / len(alps), 2) if alps else None,
                        "benchmark_samples": len(alps),
                        "unclosed_samples": unclosed[h],
                        "profit_loss_ratio": plr,
                        "max_drawdown": round(min(dds), 2),
                    }
                )

        regime_breakdown = [
            {
                "regime": reg_name,
                "samples": len(vals),
                "win_rate": round(sum(1 for v in vals if v > 0) / len(vals) * 100.0, 1) if vals else 0.0,
                "avg_net_return_t5": round(sum(vals) / len(vals), 2) if vals else 0.0,
            }
            for reg_name, vals in regime_rets5.items()
        ]

        return {
            "lookback_window": "近 180 交易日（T+1开盘入场 · 5日冷却去重）",
            "total_signals": sample_signals,
            "skipped_unbuyable_limit_up": skipped_unbuyable,
            "horizons": horizon_stats,
            "regime_slices": regime_breakdown,
            "note": (
                f"保守撮合：T+1开盘买入（跳过 {skipped_unbuyable} 次开盘涨停或无开盘价信号）；收盘跌停顺延，期末未平仓单列。回撤为收盘权益峰谷跌幅。横截面来自回测样本，不代表当日全市场。"
                " 已实扣卖出印花税 0.05%(ETF免) + 双向佣金 0.04% + 滑点 0.10%。"
            ),
        }

    async def _load_benchmark_bars(self) -> pl.DataFrame:
        try:
            df, _ = await self._market_sync.ensure_daily_bars(
                "000300.SH", lookback_days=380, limit=240
            )
            return df
        except Exception:  # noqa: BLE001
            return await asyncio.to_thread(self._lake.get_daily_bars, "000300.SH", limit=240, is_index=True)

    async def _load_bars(self, symbol: str, sync_if_missing: bool = True) -> pl.DataFrame:
        local_df = await asyncio.to_thread(
            self._lake.get_daily_bars, symbol, limit=220, is_index=False, adjust="qfq"
        )
        if not sync_if_missing and not local_df.is_empty():
            return local_df
        try:
            df, _ = await asyncio.wait_for(
                self._market_sync.ensure_daily_bars(
                    symbol=symbol, lookback_days=300, limit=220, adjust="qfq"
                ),
                timeout=8.0,
            )
            return df
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"选股引擎加载 {symbol} 历史日线回退本地: {exc}")
            return local_df

    def _extract_factor_snapshot(
        self, symbol: str, name: str, theme: str, df: pl.DataFrame, spot: Any
    ) -> dict[str, Any]:
        opens = [float(x) for x in df["open"].to_list()]
        closes = [float(x) for x in df["close"].to_list()]
        highs = [float(x) for x in df["high"].to_list()]
        lows = [float(x) for x in df["low"].to_list()]
        vols = [float(x) for x in df["volume"].to_list()]
        amounts = [float(x or 0.0) for x in df["amount"].to_list()]
        turns = (
            [float(x) if x is not None else 0.0 for x in df["turnover_rate"].to_list()]
            if "turnover_rate" in df.columns
            else [0.0] * len(closes)
        )
        # W1-18：盘中存在有效 spot 时，先将当日实时价格/成交融合进局部序列再算技术指标，避免今日新价配昨日旧指标
        if spot is not None and spot.price > 0 and closes:
            eff_td_str = trading_calendar.effective_data_trading_day().isoformat()
            last_dt = str(df["trade_date"][-1])[:10] if "trade_date" in df.columns and len(df) > 0 else ""
            s_px = float(spot.price)
            s_open_raw = float(getattr(spot, "open", 0.0) or 0.0)
            s_open = s_open_raw if s_open_raw > 0 else s_px
            s_high = max(float(getattr(spot, "high", 0.0) or 0.0), s_px, s_open)
            s_low_raw = float(getattr(spot, "low", 0.0) or 0.0)
            s_low = min(s_low_raw, s_px, s_open) if s_low_raw > 0 else min(s_px, s_open)
            s_vol = float(getattr(spot, "volume", 0.0) or 0.0)
            s_amt = float(getattr(spot, "amount", 0.0) or 0.0)
            s_turn = (
                float(spot.turnover_rate)
                if getattr(spot, "turnover_rate", None) is not None
                else None
            )
            if last_dt == eff_td_str:
                opens[-1] = s_open
                closes[-1] = s_px
                highs[-1] = max(highs[-1], s_high)
                lows[-1] = min(lows[-1], s_low) if lows[-1] > 0 else s_low
                if s_vol > 0:
                    vols[-1] = s_vol
                if s_amt > 0:
                    amounts[-1] = s_amt
                if s_turn is not None:
                    turns[-1] = s_turn
            elif not last_dt or last_dt < eff_td_str:
                opens.append(s_open)
                closes.append(s_px)
                highs.append(s_high)
                lows.append(s_low)
                vols.append(s_vol)
                amounts.append(s_amt)
                turns.append(s_turn if s_turn is not None else 0.0)

        snap = self._fast_historical_snapshot(
            symbol, name, theme, opens, closes, highs, lows, vols, amounts, turns, len(closes) - 1
        )
        if spot is not None and spot.price > 0:
            snap["name"] = spot.name or name
            snap["price"] = round(spot.price, 2)
            snap["pct_chg"] = round(spot.pct_chg, 2)
            if spot.amount > 0:
                snap["amount_yi"] = round(spot.amount / 1e8, 2)
            if getattr(spot, "volume_ratio", None) is not None and float(spot.volume_ratio) > 0:
                snap["volume_ratio"] = round(float(spot.volume_ratio), 2)
            elif spot.amount > 0 and len(amounts) >= 2:
                amt_seg = [a for a in amounts[-20:] if a > 0]
                amt_ma20 = sum(amt_seg) / len(amt_seg) if amt_seg else 0.0
                if amt_ma20 > 0 and (snap["volume_ratio"] < 0.08 or snap["volume_ratio"] > 25.0):
                    snap["volume_ratio"] = round(spot.amount / amt_ma20, 2)
            if spot.turnover_rate is not None:
                snap["turnover_rate"] = round(spot.turnover_rate, 2)
            if spot.pe_ttm is not None:
                snap["pe_ttm"] = round(spot.pe_ttm, 2)
            if spot.pb is not None:
                snap["pb"] = round(spot.pb, 2)
            if spot.total_mv is not None:
                snap["total_mv_yi"] = round(spot.total_mv, 2)
        return snap

    @staticmethod
    def _fast_historical_snapshot(
        symbol: str,
        name: str,
        theme: str,
        opens: list[float],
        closes: list[float],
        highs: list[float],
        lows: list[float],
        vols: list[float],
        amounts: list[float],
        turns: list[float],
        idx: int,
        *,
        bench_ret20: float = 0.0,
    ) -> dict[str, Any]:
        """无未来函数快速计算第 idx 交易日处的 22 项选股因子。"""
        c = closes[idx]
        prev = closes[idx - 1] if idx >= 1 else c
        pct_chg = round((c - prev) / prev * 100.0, 2) if prev > 0 else 0.0
        ret_5d = round((c / closes[idx - 5] - 1.0) * 100.0, 2) if idx >= 5 and closes[idx - 5] > 0 else 0.0
        ret_20d = round((c / closes[idx - 20] - 1.0) * 100.0, 2) if idx >= 20 and closes[idx - 20] > 0 else 0.0
        ret_60d = round((c / closes[idx - 60] - 1.0) * 100.0, 2) if idx >= 60 and closes[idx - 60] > 0 else ret_20d

        def _ma(n: int) -> float:
            seg = closes[max(0, idx - n + 1) : idx + 1]
            return sum(seg) / len(seg) if seg else c

        ma5, ma10, ma20, ma60 = _ma(5), _ma(10), _ma(20), _ma(60)
        bias20 = round((c - ma20) / ma20 * 100.0, 2) if ma20 > 0 else 0.0

        gains = 0.0
        losses = 0.0
        for k in range(max(1, idx - 13), idx + 1):
            diff = closes[k] - closes[k - 1]
            if diff >= 0:
                gains += diff
            else:
                losses -= diff
        if losses > 1e-9:
            rsi14 = round(100.0 - 100.0 / (1.0 + gains / losses), 1)
        elif gains <= 1e-9:
            rsi14 = 50.0
        else:
            rsi14 = 100.0

        # DATA-FIX-06：扩大 EMA12/EMA26 递推预热窗口至 130 根日线，保证 MACD 柱与技术分析页小数级一致
        w = closes[max(0, idx - 130) : idx + 1]
        ema12 = w[0]
        ema26 = w[0]
        dea = 0.0
        dif = 0.0
        for p in w[1:]:
            ema12 = ema12 * (11 / 13) + p * (2 / 13)
            ema26 = ema26 * (25 / 27) + p * (2 / 27)
            dif = ema12 - ema26
            dea = dea * 0.8 + dif * 0.2
        macd_hist = round((dif - dea) * 2.0, 4)

        win20_high = max(highs[max(0, idx - 19) : idx + 1])
        win60_high = max(highs[max(0, idx - 59) : idx + 1])
        dist_high20_pct = round((c - win20_high) / win20_high * 100.0, 2) if win20_high > 0 else 0.0
        drawdown_60d = round((c - win60_high) / win60_high * 100.0, 2) if win60_high > 0 else 0.0

        vol_seg = vols[max(0, idx - 19) : idx + 1]
        vol_ma20 = sum(vol_seg) / max(1, len(vol_seg))
        vol_ratio = round(vols[idx] / vol_ma20, 2) if vol_ma20 > 0 else 1.0
        # 防御历史库中手/股百倍单位混用导致的量比失真（如 0.03x），自动回退成交额比口径
        if vol_ratio < 0.08 or vol_ratio > 25.0:
            amt_seg = [a for a in amounts[max(0, idx - 19) : idx + 1] if a > 0]
            amt_ma20 = sum(amt_seg) / len(amt_seg) if amt_seg else 0.0
            if amt_ma20 > 0 and amounts[idx] > 0:
                vol_ratio = round(amounts[idx] / amt_ma20, 2)

        # 欧奈尔口袋支点 (Pocket Pivot)：当日收阳且成交量大于过去 10 个交易日内所有下跌日的最高成交量
        max_down_vol10 = 0.0
        for k in range(max(1, idx - 10), idx):
            if closes[k] < closes[k - 1] or closes[k] < opens[k]:
                max_down_vol10 = max(max_down_vol10, vols[k])
        is_pocket = 1.0 if (c > prev and c >= opens[idx] and max_down_vol10 > 0 and vols[idx] > max_down_vol10) else 0.0

        # 60日成交量加权筹码获利盘、90%集中度与上方套牢盘阻力占比 (+3%~+15%)
        w_start = max(0, idx - 59)
        w_closes = closes[w_start : idx + 1]
        w_vols = vols[w_start : idx + 1]
        tot_w_vol = sum(w_vols)
        if tot_w_vol > 0:
            prof_vol = sum(v for px, v in zip(w_closes, w_vols, strict=False) if px <= c)
            profit_ratio = round(prof_vol / tot_w_vol * 100.0, 1)
            overhead_vol = sum(
                v for px, v in zip(w_closes, w_vols, strict=False) if c * 1.03 < px <= c * 1.15
            )
            overhead_supply_pct = round(overhead_vol / tot_w_vol * 100.0, 1)
            pairs = sorted(zip(w_closes, w_vols, strict=False), key=lambda x: x[0])
            cum = 0.0
            p05 = pairs[0][0]
            p95 = pairs[-1][0]
            for px, v in pairs:
                prev_r = cum / tot_w_vol
                cum += v
                cur_r = cum / tot_w_vol
                if prev_r <= 0.05 <= cur_r:
                    p05 = px
                if prev_r <= 0.95 <= cur_r:
                    p95 = px
            chip_conc90 = round((p95 - p05) / max(0.01, p95 + p05) * 100.0, 2)
        else:
            profit_ratio = 50.0
            overhead_supply_pct = 0.0
            chip_conc90 = 15.0

        # V4 快速 VCP 波动收缩评分与 TTM Squeeze 挤压检测（无未来函数）
        vcp_score = 0.0
        if idx >= 54:
            def _seg_amp(a: int, b: int) -> float:
                hi = max(highs[a:b])
                lo = min(lows[a:b])
                return (hi - lo) / hi * 100.0 if hi > 0 else 99.0

            a1 = _seg_amp(idx - 54, idx - 29)
            a2 = _seg_amp(idx - 29, idx - 11)
            a3 = _seg_amp(idx - 11, idx + 1)
            if a1 > a2 > a3:
                vcp_score += 40.0
            elif a1 > a3 and a3 <= 10.0:
                vcp_score += 22.0
            if a3 <= 7.0:
                vcp_score += 25.0
            elif a3 <= 11.0:
                vcp_score += 15.0
            v50 = sum(vols[idx - 49 : idx + 1]) / 50.0
            v5 = sum(vols[idx - 4 : idx + 1]) / 5.0
            if v50 > 0:
                vr5 = v5 / v50
                if vr5 <= 0.65:
                    vcp_score += 20.0
                elif vr5 <= 0.85:
                    vcp_score += 12.0
            if c >= ma60 and dist_high20_pct >= -6.0:
                vcp_score += 15.0

        squeeze_on = 0.0
        if idx >= 20:
            c20 = closes[idx - 19 : idx + 1]
            mean20 = sum(c20) / 20.0
            std20 = (sum((p - mean20) ** 2 for p in c20) / 20.0) ** 0.5
            tr_vals = [
                max(
                    highs[k] - lows[k],
                    abs(highs[k] - closes[k - 1]),
                    abs(lows[k] - closes[k - 1]),
                )
                for k in range(idx - 19, idx + 1)
            ]
            atr20 = sum(tr_vals) / 20.0
            if atr20 > 0 and (2.0 * std20) < (1.5 * atr20):
                squeeze_on = 1.0

        # 历史时点 RPS 代理（横截面扫描阶段会被全池精确百分位覆盖）
        rps20_est = min(99.0, max(1.0, 50.0 + ret_20d * 2.2))
        rps60_est = min(99.0, max(1.0, 50.0 + ret_60d * 1.4))

        return {
            "symbol": symbol,
            "name": name,
            "theme": theme,
            "price": round(c, 2),
            "pct_chg": pct_chg,
            "ret_5d": ret_5d,
            "ret_20d": ret_20d,
            "ret_60d": ret_60d,
            "rps20": round(rps20_est, 1),
            "rps60": round(rps60_est, 1),
            "rs_excess_20d": round(ret_20d - bench_ret20, 2),
            "drawdown_60d": drawdown_60d,
            "volume_ratio": vol_ratio,
            "turnover_rate": round(turns[idx], 2) if idx < len(turns) else 0.0,
            "pocket_pivot": is_pocket,
            "rsi14": rsi14,
            "bias20": bias20,
            "macd_hist": macd_hist,
            "above_ma20": 1.0 if c >= ma20 else 0.0,
            "above_ma60": 1.0 if c >= ma60 else 0.0,
            "ma_bullish": 1.0 if (c >= ma5 and ma5 >= ma10 and ma10 >= ma20) else 0.0,
            "dist_high20_pct": dist_high20_pct,
            "chip_conc90": chip_conc90,
            "profit_ratio": profit_ratio,
            "overhead_supply_pct": overhead_supply_pct,
            "vcp_score": round(vcp_score, 1),
            "squeeze_on": squeeze_on,
            "main_net_5d_wan": 0.0,
            "main_net_ratio": 0.0,
            "amount_yi": round(amounts[idx] / 1e8, 2),
            "total_mv_yi": None,
            "pe_ttm": None,
            "pb": None,
        }


def _build_cross_sections(
    bundles: list[tuple[str, str, str, pl.DataFrame]],
    cross_secs: dict[str, tuple[list[tuple[str, float]], list[tuple[str, float]]]],
) -> None:
    for sym, _, _, df in bundles:
        if df.is_empty():
            continue
        prev = df["close"].to_list()
        for idx, td in enumerate(df["trade_date"].to_list()):
            if idx < 20 or prev[idx - 20] <= 0:
                continue
            short, long = cross_secs.setdefault(str(td), ([], []))
            r20 = (prev[idx] / prev[idx - 20] - 1.0) * 100.0
            r60 = (
                (prev[idx] / prev[idx - 60] - 1.0) * 100.0
                if idx >= 60 and prev[idx - 60] > 0
                else r20
            )
            short.append((sym, round(r20, 2)))
            long.append((sym, round(r60, 2)))
