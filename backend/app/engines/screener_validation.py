from __future__ import annotations

import asyncio
import math
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any

from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.config_center import runtime_config_center
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import polars as pl

else:
    pl = lazy_module("polars")
from app.core.symbol import MarketBoard, normalize_symbol
from app.strategies.base import BaseStrategy

from .screener_factors import (
    FLOW_FIELDS,
    HISTORY_FIELDS,
    MARKET_FIELDS,
    VALUATION_FIELDS,
    daily_factors,
    factor_row,
    flow_factors,
    market_factors,
    requested_fields,
)


class ScreenerEngineValidationMixin:
    @staticmethod
    def _traded_bars(df: pl.DataFrame) -> pl.DataFrame:
        """量额均为零的占位日不生成信号、不参与指标预热，交易日历由调用方另行保留。"""
        if df.is_empty() or "volume" not in df.columns:
            return df
        volume = df["volume"]
        if not volume.null_count() and (volume.min() or 0) > 0:
            return df
        active = volume.fill_null(0) > 0
        if "amount" in df.columns:
            active = active | (df["amount"].fill_null(0) > 0)
        bars = df.filter(active)
        if not active[-1] and len(bars) and "adj_factor" in df.columns:
            # 数据湖的前复权基准是原末行。删掉末尾停牌日后，恢复到最后有成交日的价格尺度。
            last = df["adj_factor"][-1] or 1.0
            traded = bars["adj_factor"][-1] or 1.0
            if last != traded and last > 0 and traded > 0 and math.isfinite(last / traded):
                bars = bars.with_columns(pl.col("open", "high", "low", "close") * (last / traded))
        return bars

    def _run_realistic_t1_validation(
        self,
        bundles: list[tuple[str, str, str, pl.DataFrame]],
        dsl: dict[str, Any] | None,
        plugin_strategy: BaseStrategy | None,
        bench_df: pl.DataFrame,
        *,
        valuation_history: dict[str, Any] | None = None,
        capital_flow_history: dict[str, Any] | None = None,
        exclude_st: bool = True,
    ) -> dict[str, Any]:
        """执行 A 股真实撮合与摩擦成本历史回测验证（OPT-17）：
        - T 日收盘出信号，下一交易日停牌或开盘涨停则跳过；
        - 买入后 h 个交易日收盘卖出，停牌或收盘跌停则顺延；
        - 佣金、双边滑点、印花税按运行配置估算，场内 ETF 免印花税；
        - 对照同期沪深300指数精确核算超额收益 Alpha 与分行情环境表现。
        """
        horizons = (1, 3, 5, 10)
        net_rets: dict[int, list[float]] = {h: [] for h in horizons}
        gross_rets: dict[int, list[float]] = {h: [] for h in horizons}
        alphas: dict[int, list[float]] = {h: [] for h in horizons}
        drawdowns: dict[int, list[float]] = {h: [] for h in horizons}
        regime_rets5: dict[str, list[float]] = {"上升趋势期": [], "震荡分化期": [], "下跌退潮期": []}

        fields = requested_fields(dsl)
        market = market_factors(bench_df)
        bench_map: dict[str, tuple[float, float, str]] = {}
        if not bench_df.is_empty():
            b_dates = [str(x)[:10] for x in bench_df["trade_date"].to_list()]
            b_opens = [float(x) for x in bench_df["open"].to_list()]
            b_closes = [float(x) for x in bench_df["close"].to_list()]
            for bi, d_str in enumerate(b_dates):
                reg = {1: "上升趋势期", 0: "震荡分化期", -1: "下跌退潮期"}.get(
                    market[d_str]["market_regime"], "未知行情"
                )
                bench_map[d_str] = (b_opens[bi], b_closes[bi], reg)

        # 先锁定市场开市日。即使基准缺行，停牌占位日也要占用隔日委托和持有期。
        trading_days = set(bench_map)
        cleaned = []
        for sym, name, theme, df in bundles:
            bars = self._traded_bars(df)
            if len(bars) != len(df):
                trading_days.update(str(td)[:10] for td in df["trade_date"].to_list())
            cleaned.append((sym, name, theme, bars))
        bundles = cleaned
        if valuation_history is None and capital_flow_history is None and hasattr(self, "_lake"):
            valuation_history, capital_flow_history = self._load_validation_histories(bundles, dsl, plugin_strategy)
        valuation_history = valuation_history or {}
        capital_flow_history = capital_flow_history or {}
        val_dates = {sym: [item[0] for item in history] for sym, history in valuation_history.items()}
        ranks = self._historical_ranks(
            (
                (sym, [str(x)[:10] for x in df["trade_date"].to_list()],
                 df["close"].to_list(), self.historical_price_scales(df))
                for sym, _, _, df in bundles if not df.is_empty()
            ),
            valuation_history, exclude_st=exclude_st,
        )
        sample_signals = 0
        skipped_unbuyable = 0
        skipped_absent = 0
        unclosed: dict[int, int] = dict.fromkeys(horizons, 0)

        cost_cfg = getattr(self, "_runtime_config", runtime_config_center).current.trading_cost
        commission_pct = cost_cfg.commission_rate * 2.0 * 100.0
        slip_pct = cost_cfg.default_slippage_bps / 100.0
        stamp_pct = cost_cfg.stamp_tax_rate * 100.0

        for sym, name, theme, df in bundles:
            if len(df) < 61:
                continue
            is_etf = normalize_symbol(sym).board == MarketBoard.ETF
            fees_pct = commission_pct + (0.0 if is_etf else stamp_pct)

            dates = [str(x)[:10] for x in df["trade_date"].to_list()]
            # 基准提供个股停牌期间的交易日。基准缺行时保留个股自身交易日。
            sessions = sorted(set(dates).union(trading_days))
            session_idx = {d: k for k, d in enumerate(sessions)}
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
            panel = daily_factors(
                sym, opens, closes, highs, lows, vols, amounts, turns, fields=fields,
                dates=dates, scales=scales, valuation_history=valuation_history.get(sym, ()),
            )

            # 各持有期共用同一批信号。最晚可入选日须完整覆盖次日入场和最长持有期。
            start_i = max(60, bisect_left(dates, sessions[-180]) if len(sessions) >= 180 else 0)
            end_i = bisect_right(dates, sessions[-max(horizons) - 2])
            last_hit = -10
            for i in range(start_i, end_i):
                if i - last_hit < 5 or closes[i] <= 0:
                    continue
                td = dates[i]
                rank20, rank60 = ranks.get(td, ({}, {}))
                if sym not in rank20:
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
                    bench_ret20=market.get(dates[i], {}).get("market_ret_20d"),
                    price_scale=scales[i],
                    panel=panel,
                    fields=fields,
                )
                snap.update(market.get(td, {}))
                snap["rps20"] = rank20[sym]
                snap["rps60"] = rank60.get(sym)
                val_idx = bisect_right(val_dates.get(sym, []), td) - 1
                st_name = ""
                if val_idx >= 0:
                    val = valuation_history[sym][val_idx][1]
                    if exclude_st and val.get("is_st"):
                        continue
                    if val_dates[sym][val_idx] == td:
                        snap.update({f: val.get(f) for f in VALUATION_FIELDS})
                    st_name = "ST" if val.get("is_st") else ""
                snap.update(flow_factors(capital_flow_history.get(sym, ()), dates, i))
                if plugin_strategy is not None:
                    ok, _, _ = plugin_strategy.evaluate(snap)
                else:
                    assert dsl is not None
                    ok, _, _ = self.evaluate_dsl(snap, dsl)
                if not ok:
                    continue

                # 日线不含开盘排队信息，开盘涨停保守跳过，不能使用当日最低价反推开盘可买性。
                entry_idx = i + 1
                if entry_idx >= n or session_idx[dates[entry_idx]] != session_idx[td] + 1:
                    skipped_absent += 1
                    continue
                entry_open = self.historical_quote(opens[entry_idx], scales[entry_idx], is_etf=is_etf)
                entry_val = bisect_right(val_dates.get(sym, []), dates[entry_idx]) - 1
                if entry_val >= 0:
                    st_name = "ST" if valuation_history[sym][entry_val][1].get("is_st") else ""
                up_lim_t1, _ = self.historical_limit_prices(closes[i], sym, st_name, dates[entry_idx], scales[entry_idx])
                if entry_open <= 0 or (up_lim_t1 > 0 and entry_open >= up_lim_t1 - 1e-8):
                    skipped_unbuyable += 1
                    continue

                last_hit = i
                # 快速验证按百分点扣费。滑点最多吃掉开盘价到涨停、退出价到跌停的可成交空间。
                buy_slip = min(slip_pct, 100 * (up_lim_t1 / entry_open - 1)) if up_lim_t1 > 0 else slip_pct
                sample_signals += 1
                entry_dt = dates[entry_idx]
                b_entry = bench_map.get(entry_dt)
                signal_index = bench_map.get(td)
                entry_regime = signal_index[2] if signal_index else "未知行情"

                for h in horizons:
                    due = session_idx[entry_dt] + h
                    if due >= len(sessions):
                        continue
                    # T+1 锁定期后只在可执行的收盘价平仓，末日仍封跌停则单列未平仓。
                    exit_idx = bisect_left(dates, sessions[due], lo=entry_idx + 1)
                    while exit_idx < n:
                        hist_idx = bisect_right(val_dates.get(sym, []), dates[exit_idx]) - 1
                        exit_st = st_name
                        if hist_idx >= 0:
                            exit_st = "ST" if valuation_history[sym][hist_idx][1].get("is_st") else ""
                        _, dn_lim = self.historical_limit_prices(
                            closes[exit_idx - 1], sym, exit_st, dates[exit_idx], scales[exit_idx]
                        )
                        # 无有效收盘价或收盘封跌停时，顺延至下一可成交日。
                        exit_p = self.historical_quote(closes[exit_idx], scales[exit_idx], is_etf=is_etf)
                        if exit_p <= 0 or (dn_lim > 0 and exit_p <= dn_lim + 1e-8):
                            exit_idx += 1
                        else:
                            break
                    if exit_idx >= n:
                        unclosed[h] += 1
                        continue

                    gross_r = (exit_p / entry_open - 1.0) * 100.0
                    sell_slip = min(slip_pct, 100 * (1 - dn_lim / exit_p)) if dn_lim > 0 else slip_pct
                    net_r = gross_r - round(fees_pct + buy_slip + sell_slip, 4)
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
                f"次日开盘买入，跳过 {skipped_unbuyable} 次开盘涨停或无有效开盘价、{skipped_absent} 次缺少次日行情。"
                "停牌或收盘跌停顺延卖出，期末未平仓单列。回撤按单笔收盘峰谷计算，横截面限于回测样本。"
                f"每笔按卖出印花税 {stamp_pct:g}%（ETF 免）、单边佣金 {cost_cfg.commission_rate * 100:g}%"
                f" 和单边滑点 {cost_cfg.default_slippage_bps:g} 基点估算，滑点受涨跌停价限制。"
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

    @staticmethod
    def _quote_time(quote: Any) -> datetime | None:
        stamp = getattr(quote, "exchange_timestamp", None)
        if stamp is None:
            return None
        return stamp.astimezone(CN_TZ) if stamp.tzinfo else stamp.replace(tzinfo=CN_TZ)

    @classmethod
    def _latest_quote_time(cls, quotes: dict[str, Any]) -> datetime | None:
        return max(
            (stamp for q in quotes.values() if (stamp := cls._quote_time(q)) and cls._has_trade(q)),
            default=None,
        )

    async def _live_benchmark(
        self, bench: pl.DataFrame, quotes: dict[str, Any], fields: set[str] | None
    ) -> pl.DataFrame:
        """实时筛选刷新同日指数或衔接上一交易日。原始日线仍独立供历史回测使用。"""
        if bench.is_empty() or (
            fields is not None and not fields & MARKET_FIELDS and "rs_excess_20d" not in fields
        ):
            return bench
        latest = self._latest_quote_time(quotes)
        if latest is None:
            return bench
        target = latest.date().isoformat()
        last = str(bench["trade_date"][-1])[:10]
        same_day = last == target
        if not same_day and trading_calendar.previous_trading_day(latest.date()).isoformat() != last:
            return bench
        # 盘中跨源取价允许相差一个交易分钟。午休不计时，收盘后不能用尾盘未收盘价格。
        minute = trading_calendar.elapsed_trading_minutes(latest)
        earliest = minute if minute == 240 else max(0, minute - 1)

        def valid(q: Any) -> bool:
            stamp = self._quote_time(q)
            return bool(
                stamp and stamp.date().isoformat() == target
                and getattr(q, "symbol", None) == "000300.SH" and self._has_trade(q)
                and trading_calendar.elapsed_trading_minutes(stamp) >= earliest
            )

        index = quotes.get("000300.SH")
        if not valid(index):
            try:
                rows, _ = await self._router.fetch_spot_quotes(["000300.SH"])
                index = next((q for q in rows if valid(q)), None)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"沪深300实时快照暂不可用，今日大盘因子留空: {exc}")
                index = None
        if index is None:
            # 当天已有早盘快照也不能在取价失败时当成最新指数混用。
            return bench.head(len(bench) - 1) if same_day else bench
        if same_day:
            prices = bench["close"].to_list()
            prices[-1] = float(index.price)
            return bench.with_columns(pl.Series("close", prices, dtype=pl.Float64))
        return pl.DataFrame({
            "trade_date": [str(x)[:10] for x in bench["trade_date"].to_list()] + [target],
            "close": [float(x) for x in bench["close"].to_list()] + [float(index.price)],
        })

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

    @staticmethod
    def _has_trade(spot: Any) -> bool:
        """停牌、集合竞价前可能仅有昨收占位，量额全空时不得拼出今天的 K 线。"""
        return bool(
            spot is not None and math.isfinite(spot.price) and spot.price > 0
            and any(math.isfinite(x) and x > 0 for x in
                    (getattr(spot, "volume", 0) or 0, getattr(spot, "amount", 0) or 0))
        )

    def _extract_factor_snapshot(
        self, symbol: str, name: str, theme: str, df: pl.DataFrame, spot: Any,
        *, fields: set[str] | None = None, market: dict[str, dict[str, float | None]] | None = None,
        valuation_history: Sequence[tuple[str, dict[str, Any]]] = (),
        flow_history: Sequence[tuple[str, float, float | None]] = (),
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
        signal_date = str(df["trade_date"][-1])[:10] if "trade_date" in df.columns and len(df) else ""
        prior_scale = 1.0
        if not self._has_trade(spot):
            spot = None
        # W1-18：盘中存在有效 spot 时，先将当日实时价格/成交融合进局部序列再算技术指标，避免今日新价配昨日旧指标
        if spot is not None and spot.price > 0 and closes:
            stamp = self._quote_time(spot)
            eff_td_str = (stamp.date() if stamp else trading_calendar.effective_data_trading_day()).isoformat()
            last_dt = signal_date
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
                if s_open_raw > 0:
                    opens[-1] = s_open
                closes[-1] = s_px
                highs[-1] = max(highs[-1], s_high)
                lows[-1] = min(lows[-1], s_low) if lows[-1] > 0 else s_low
                if s_vol > 0:
                    vols[-1] = s_vol
                if s_amt > 0:
                    amounts[-1] = s_amt
                if s_turn is not None and s_turn > 0:
                    turns[-1] = s_turn
            elif not last_dt or last_dt < eff_td_str:
                # 今日尚未落库时，除权日的行情昨收才是今日参考价。只衔接紧邻的上一交易日，
                # 保持历史价格和判板用的还原倍数同步，不能把漏掉的交易日当作除权。
                ref = float(getattr(spot, "prev_close", 0.0) or 0.0)
                if (
                    stamp and math.isfinite(ref) and ref > 0 and closes[-1] > 0
                    and abs(closes[-1] - ref) > 0.005
                    and trading_calendar.previous_trading_day(stamp.date()).isoformat() == last_dt
                ):
                    prior_scale = ref / closes[-1]
                    opens, closes, highs, lows = (
                        [x * prior_scale for x in series] for series in (opens, closes, highs, lows)
                    )
                signal_date = eff_td_str
                opens.append(s_open)
                closes.append(s_px)
                highs.append(s_high)
                lows.append(s_low)
                vols.append(s_vol)
                amounts.append(s_amt)
                turns.append(s_turn if s_turn is not None else 0.0)
            else:
                spot = None

        dates: list[str] = []
        scales = None
        if (fields is None or fields & (HISTORY_FIELDS | FLOW_FIELDS)) and "trade_date" in df.columns:
            dates = [str(td)[:10] for td in df["trade_date"].to_list()]
            scales = self.historical_price_scales(df)
            if len(closes) > len(dates):
                dates.append(signal_date)
                if prior_scale != 1.0:
                    scales = [s * prior_scale for s in scales]
                scales.append(1.0)
        panel = daily_factors(
            symbol, opens, closes, highs, lows, vols, amounts, turns, fields=fields,
            dates=dates, scales=scales, name=getattr(spot, "name", "") or name, valuation_history=valuation_history,
            latest_only=True,
        )
        snap = self._fast_historical_snapshot(
            symbol, name, theme, opens, closes, highs, lows, vols, amounts, turns, len(closes) - 1,
            bench_ret20=(market or {}).get(signal_date, {}).get("market_ret_20d"),
            panel=panel,
        )
        snap["signal_date"] = signal_date
        if flow_history:
            snap.update(flow_factors(flow_history, dates, len(dates) - 1))
        if market:
            snap.update(market.get(signal_date, {}))
        if valuation_history and (fields is None or fields & VALUATION_FIELDS):
            # 本地收盘选股也能读取估值。新交易日缺快照时不混用昨日的市值和估值倍数。
            for td, info in reversed(valuation_history):
                if td <= signal_date:
                    if td == signal_date:
                        snap.update({key: info.get(key) for key in VALUATION_FIELDS})
                    break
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
            if spot.turnover_rate is not None and spot.turnover_rate > 0:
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
        bench_ret20: float | None = None,
        price_scale: float = 1.0,
        panel: dict[str, Any] | None = None,
        fields: set[str] | None = None,
    ) -> dict[str, Any]:
        """批量回放只计算 DSL 所需的重型指标，实时展示与 Python 插件默认保留完整快照。"""
        if panel is None:
            panel = daily_factors(
                symbol, opens[:idx+1], closes[:idx+1], highs[:idx+1], lows[:idx+1],
                vols[:idx+1], amounts[:idx+1], turns[:idx+1],
                fields=fields,
            )
        c = closes[idx]
        prev = closes[idx - 1] if idx >= 1 else c
        pct_chg = round((c - prev) / prev * 100.0, 2) if prev > 0 else 0.0
        ret_5d = round((c / closes[idx - 5] - 1.0) * 100.0, 2) if idx >= 5 and closes[idx - 5] > 0 else 0.0
        ret_20d = round((c / closes[idx - 20] - 1.0) * 100.0, 2) if idx >= 20 and closes[idx - 20] > 0 else 0.0
        ret_60d = round((c / closes[idx - 60] - 1.0) * 100.0, 2) if idx >= 60 and closes[idx - 60] > 0 else None

        def _ma(n: int) -> float:
            seg = closes[max(0, idx - n + 1) : idx + 1]
            return sum(seg) / len(seg) if seg else c

        ma5, ma10, ma20, ma60 = _ma(5), _ma(10), _ma(20), _ma(60)
        bias20 = round((c - ma20) / ma20 * 100.0, 2) if ma20 > 0 else 0.0

        rsi14 = None
        if fields is None or "rsi14" in fields:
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

        macd_hist = None
        if fields is None or "macd_hist" in fields:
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
            macd_hist = round((dif - dea) * 2.0 / price_scale, 4)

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

        is_pocket = None
        if fields is None or "pocket_pivot" in fields:
            # 欧奈尔口袋支点 (Pocket Pivot)：当日收阳且成交量大于过去 10 个交易日内所有下跌日的最高成交量
            max_down_vol10 = 0.0
            for k in range(max(1, idx - 10), idx):
                if closes[k] < closes[k - 1] or closes[k] < opens[k]:
                    max_down_vol10 = max(max_down_vol10, vols[k])
            is_pocket = 1.0 if (c > prev and c >= opens[idx] and max_down_vol10 > 0 and vols[idx] > max_down_vol10) else 0.0

        profit_ratio = overhead_supply_pct = chip_conc90 = None
        if fields is None or not fields.isdisjoint(("chip_conc90", "profit_ratio", "overhead_supply_pct")):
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
        if idx >= 54 and (fields is None or "vcp_score" in fields):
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
        if idx >= 20 and (fields is None or "squeeze_on" in fields):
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
        rps60_est = min(99.0, max(1.0, 50.0 + ret_60d * 1.4)) if ret_60d is not None else None

        return {
            "symbol": symbol,
            "name": name,
            "theme": theme,
            "price": round(c / price_scale, 2),
            "pct_chg": pct_chg,
            "ret_5d": ret_5d,
            "ret_20d": ret_20d,
            "ret_60d": ret_60d,
            "rps20": round(rps20_est, 1),
            "rps60": round(rps60_est, 1) if rps60_est is not None else None,
            "rs_excess_20d": round(ret_20d - bench_ret20, 2) if bench_ret20 is not None else None,
            "drawdown_60d": drawdown_60d if idx >= 59 else None,
            "volume_ratio": vol_ratio,
            "turnover_rate": round(turns[idx], 2) if idx < len(turns) else 0.0,
            "pocket_pivot": is_pocket,
            "rsi14": rsi14,
            "bias20": bias20,
            "macd_hist": macd_hist,
            "above_ma20": 1.0 if c >= ma20 else 0.0,
            "above_ma60": float(c >= ma60) if idx >= 59 else None,
            "ma_bullish": 1.0 if (c >= ma5 and ma5 >= ma10 and ma10 >= ma20) else 0.0,
            "dist_high20_pct": dist_high20_pct,
            "chip_conc90": chip_conc90,
            "profit_ratio": profit_ratio,
            "overhead_supply_pct": overhead_supply_pct,
            "vcp_score": round(vcp_score, 1) if idx >= 59 else None,
            "squeeze_on": squeeze_on,
            "main_net_5d_wan": None,
            "main_net_ratio": None,
            "amount_yi": round(amounts[idx] / 1e8, 2),
            "total_mv_yi": None,
            "pe_ttm": None,
            "pb": None,
            **factor_row(panel, idx, price_scale=price_scale),
        }
