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
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime
from typing import Any

from app.core.calendar import CN_TZ
from app.core.plugin_manager import PluginCategory
from app.core.symbol import MarketBoard, normalize_symbol
from app.engines.screener import BUILTIN_STRATEGIES, ScreenerEngine
from app.storage.lake import MarketDataLake
from app.strategies.base import BaseStrategy


class PortfolioBacktestEngine:
    """基于本地 DuckDB 数据湖的 A 股组合级事件驱动回测引擎。"""

    def __init__(self, lake: MarketDataLake, screener: ScreenerEngine) -> None:
        self._lake = lake
        self._screener = screener

    async def _prepare_context(
        self,
        *,
        strategy_id: str | None = "builtin_right_ma_bull",
        custom_dsl: dict[str, Any] | None = None,
        days: int = 180,
        universe_limit: int = 180,
    ) -> dict[str, Any]:
        """加载历史日线/估值/资金流并一次性预计算每日策略候选池，供单次回测、热力图与 Walk-Forward 共享。"""
        dsl: dict[str, Any] | None = custom_dsl
        plugin_strategy: BaseStrategy | None = None
        strategy_source = "custom_dsl" if custom_dsl is not None else "builtin"
        strategy_name = "自定义条件组合"
        if dsl is None and strategy_id:
            builtin = next(
                (s for s in BUILTIN_STRATEGIES if s["strategy_id"] == strategy_id), None
            )
            if builtin:
                dsl = builtin["dsl"]
                strategy_name = builtin["name"]
                strategy_source = "builtin"
            else:
                plugins_mgr = getattr(self._screener, "_plugins", None)
                if plugins_mgr is not None:
                    for desc in plugins_mgr.list_by_category(
                        PluginCategory.STRATEGY, enabled_only=True
                    ):
                        inst = desc.instance
                        if isinstance(inst, BaseStrategy) and (
                            inst.strategy_id == strategy_id or desc.plugin_id == strategy_id
                        ):
                            plugin_strategy = inst
                            strategy_name = inst.name or desc.name
                            strategy_source = "plugin"
                            break
                if plugin_strategy is None:
                    listed = await self._screener.list_strategies()
                    found = next(
                        (s for s in listed.get("strategies", []) if s["strategy_id"] == strategy_id),
                        None,
                    )
                    if found and found.get("dsl"):
                        dsl = found["dsl"]
                        strategy_name = found["name"]
                        strategy_source = str(found.get("source") or "custom")
        if dsl is None and plugin_strategy is None:
            raise ValueError(f"未找到可用策略 DSL 或策略插件: {strategy_id}")

        sim_days = max(40, min(int(days), 500))
        mature_syms = await asyncio.to_thread(
            self._lake.list_mature_symbols, 90, 6000
        )
        if not mature_syms:
            mature_syms = await asyncio.to_thread(self._lake.list_covered_symbols)
        selected_syms = ScreenerEngine.select_stratified_symbols(
            [s for s in mature_syms if not s.startswith(("8", "4", "92"))],
            max(30, min(int(universe_limit), 300)),
        )

        if not selected_syms:
            return {
                "ok": False,
                "strategy_id": strategy_id or "custom_dsl",
                "strategy_name": strategy_name,
                "strategy_source": strategy_source,
                "message": "本地 DuckDB 日线成熟池为空，请先同步历史日线后再运行组合回测。",
            }

        bars_map, bench_df, val_hist_map, flow_hist_map = await asyncio.gather(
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
            asyncio.to_thread(self._lake.get_valuations_history_batch, selected_syms),
            asyncio.to_thread(self._lake.get_capital_flows_history_batch, selected_syms),
        )

        def _build_panel() -> dict[str, Any]:
            bench_dates: list[str] = []
            bench_closes: list[float] = []
            if not bench_df.is_empty():
                for r in bench_df.select(["trade_date", "close"]).to_dicts():
                    bench_dates.append(str(r["trade_date"]))
                    bench_closes.append(float(r["close"]))

            bench_close_map = dict(zip(bench_dates, bench_closes, strict=False))
            bench_ret20_map: dict[str, float] = {}
            bench_regime_map: dict[str, str] = {}
            bench_gate_allow: dict[str, bool] = {}
            for i, td in enumerate(bench_dates):
                if i < 20:
                    bench_regime_map[td] = "震荡"
                    bench_gate_allow[td] = False
                    continue
                ma20 = sum(bench_closes[i - 19 : i + 1]) / 20.0
                ret20 = (
                    (bench_closes[i] / bench_closes[i - 20] - 1.0) * 100.0
                    if bench_closes[i - 20] > 0
                    else 0.0
                )
                bench_ret20_map[td] = ret20
                bench_gate_allow[td] = bench_closes[i] >= ma20 * 0.995
                if bench_closes[i] >= ma20 and ret20 >= 2.5:
                    bench_regime_map[td] = "强势上行"
                elif bench_closes[i] < ma20 and ret20 <= -2.5:
                    bench_regime_map[td] = "弱势回调"
                else:
                    bench_regime_map[td] = "震荡结构"

            val_dates_map: dict[str, list[str]] = {
                sym: [entry[0] for entry in entries] for sym, entries in val_hist_map.items()
            }
            flow_dates_map: dict[str, list[str]] = {
                sym: [entry[0] for entry in entries] for sym, entries in flow_hist_map.items()
            }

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
                    "price_scales": ScreenerEngine.historical_price_scales(df),
                    "highs": [float(x) for x in df["high"].to_list()],
                    "lows": [float(x) for x in df["low"].to_list()],
                    "closes": [float(x) for x in df["close"].to_list()],
                    "vols": [float(x) for x in df["volume"].to_list()],
                    "amounts": [float(x or 0.0) for x in df["amount"].to_list()],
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
                    "ok": False,
                    "strategy_id": strategy_id or "custom_dsl",
                    "strategy_name": strategy_name,
                    "strategy_source": strategy_source,
                    "message": "可用历史交易日不足 15 天，请补充日线后再试。",
                }

            def _lookup_val(sym: str, td: str) -> dict[str, Any] | None:
                v_dates = val_dates_map.get(sym)
                if not v_dates:
                    return None
                pos = bisect_right(v_dates, td) - 1
                return val_hist_map[sym][pos][1] if pos >= 0 else None

            def _lookup_flow(sym: str, td: str) -> tuple[float, float] | None:
                f_dates = flow_dates_map.get(sym)
                if not f_dates:
                    return None
                pos = bisect_right(f_dates, td) - 1
                if pos < 0:
                    return None
                entries = flow_hist_map[sym]
                window = entries[max(0, pos - 4) : pos + 1]
                return round(sum(x[1] for x in window) / 1e4, 2), round(entries[pos][2], 2)

            # 预计算每日横截面 RPS20 / RPS60 与策略命中候选列表（与退出参数无关，热力图/WF 可 100% 复用）
            rps20_by_date: dict[str, dict[str, float]] = {}
            rps60_by_date: dict[str, dict[str, float]] = {}
            for td in timeline:
                r20_pairs: list[tuple[str, float]] = []
                r60_pairs: list[tuple[str, float]] = []
                for sym, sd in stock_series.items():
                    idx = sd["date_idx"].get(td)
                    if idx is None or idx < 20:
                        continue
                    c_now = sd["closes"][idx]
                    c_20 = sd["closes"][idx - 20]
                    if c_20 > 0:
                        r20_pairs.append((sym, (c_now / c_20 - 1.0) * 100.0))
                    if idx >= 60 and sd["closes"][idx - 60] > 0:
                        r60_pairs.append((sym, (c_now / sd["closes"][idx - 60] - 1.0) * 100.0))
                    elif c_20 > 0:
                        r60_pairs.append((sym, (c_now / c_20 - 1.0) * 100.0))

                for pairs, target_map in ((r20_pairs, rps20_by_date), (r60_pairs, rps60_by_date)):
                    n_p = len(pairs)
                    if n_p == 0:
                        continue
                    target_map[td] = ScreenerEngine._average_rank_scores(
                        [(sym, round(ret, 2)) for sym, ret in pairs], rps=True
                    )

            daily_candidates: dict[str, list[tuple[str, float]]] = {}
            for td in timeline:
                cands: list[tuple[str, float]] = []
                day_rps20 = rps20_by_date.get(td) or {}
                day_rps60 = rps60_by_date.get(td) or {}
                day_bench_ret20 = bench_ret20_map.get(td)
                for sym, sd in stock_series.items():
                    idx = sd["date_idx"].get(td)
                    if idx is None or idx < 60:
                        continue
                    val_info = _lookup_val(sym, td)
                    if val_info and val_info.get("is_st"):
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
                    if sym in day_rps20:
                        snap["rps20"] = day_rps20[sym]
                    if sym in day_rps60:
                        snap["rps60"] = day_rps60[sym]
                    if day_bench_ret20 is not None:
                        snap["rs_excess_20d"] = round(float(snap["ret_20d"]) - day_bench_ret20, 2)
                    if val_info is not None:
                        snap["pe_ttm"] = val_info.get("pe_ttm")
                        snap["pb"] = val_info.get("pb")
                        snap["total_mv_yi"] = val_info.get("total_mv_yi")
                    flow_info = _lookup_flow(sym, td)
                    if flow_info is not None:
                        snap["main_net_5d_wan"] = flow_info[0]
                        snap["main_net_ratio"] = flow_info[1]

                    if plugin_strategy is not None:
                        ok, sc, _ = plugin_strategy.evaluate(snap)
                    else:
                        assert dsl is not None
                        ok, sc, _ = self._screener.evaluate_dsl(snap, dsl)
                    if ok:
                        cands.append((sym, float(sc)))
                cands.sort(key=lambda x: x[1], reverse=True)
                daily_candidates[td] = cands[:30]

            # P3：同步读取 DuckDB 多维跨市场历史状态表（情绪/宽度/全球 VIX），严格按 prev_td 滞后查表杜绝未来函数
            breadth_regime_map: dict[str, str] = {}
            sent_regime_map: dict[str, str] = {}
            vix_regime_map: dict[str, str] = {}
            macro_vix_gate_allow: dict[str, bool] = {}
            try:
                b_rows = self._lake.get_market_breadth_history(limit=sim_days + 120) or []
                s_rows = self._lake.get_sentiment_history(limit=sim_days + 120) or []
                gm_vix = (self._lake.get_global_macro_series_batch(["GLOBAL_VIX"], limit_per_series=sim_days + 160) or {}).get("GLOBAL_VIX") or []
                b_by_d: dict[str, float] = {}
                for r in b_rows:
                    raw_b = r.get("pct_above_ma20")
                    if raw_b is not None and r.get("trade_date"):
                        b_by_d[str(r["trade_date"])[:10]] = float(raw_b)
                s_by_d: dict[str, float] = {}
                for r in s_rows:
                    raw_s = r.get("sentiment_score") if r.get("sentiment_score") is not None else r.get("score")
                    if raw_s is not None and r.get("trade_date"):
                        s_by_d[str(r["trade_date"])[:10]] = float(raw_s)
                vix_pts = [(str(r["obs_date"])[:10], float(r["value"])) for r in gm_vix if r.get("value") is not None]
                v_ptr = 0
                cur_vix: float | None = None
                for td in timeline:
                    # 严格取美盘 < td 的隔夜已知 VIX，避免 A 股收盘早于美盘 13h 的同日未来函数
                    while v_ptr < len(vix_pts) and vix_pts[v_ptr][0] < td:
                        cur_vix = vix_pts[v_ptr][1]
                        v_ptr += 1
                    bv = b_by_d.get(td)
                    if bv is not None:
                        breadth_regime_map[td] = "宽度冰点(<25%)" if bv < 25.0 else ("宽度过热(≥70%)" if bv >= 70.0 else "宽度常态(25~70%)")
                    sv = s_by_d.get(td)
                    if sv is not None:
                        sent_regime_map[td] = "情绪冰点(<35)" if sv < 35.0 else ("情绪亢奋(≥68)" if sv >= 68.0 else "情绪常态(35~68)")
                    if cur_vix is not None:
                        vix_regime_map[td] = "全球高波(VIX≥25)" if cur_vix >= 25.0 else ("全球低波(VIX<18)" if cur_vix < 18.0 else "全球常规(18~25)")
                    # 跨市场宏观闸门：若全球 VIX >= 26 冲击或国内情绪极端退潮 (<25) 则拦截新开仓
                    vix_bad = cur_vix is not None and cur_vix >= 26.0
                    sent_bad = sv is not None and sv < 25.0
                    macro_vix_gate_allow[td] = not (vix_bad or sent_bad)
            except Exception:  # noqa: BLE001
                pass

            return {
                "ok": True,
                "strategy_id": strategy_id or "custom_dsl",
                "strategy_name": strategy_name,
                "strategy_source": strategy_source,
                "sim_days": sim_days,
                "timeline": timeline,
                "stock_series": stock_series,
                "bench_close_map": bench_close_map,
                "bench_regime_map": bench_regime_map,
                "bench_gate_allow": bench_gate_allow,
                "breadth_regime_map": breadth_regime_map,
                "sent_regime_map": sent_regime_map,
                "vix_regime_map": vix_regime_map,
                "macro_vix_gate_allow": macro_vix_gate_allow,
                "val_hist_map": val_hist_map,
                "val_dates_map": val_dates_map,
                "flow_hist_map": flow_hist_map,
                "daily_candidates": daily_candidates,
            }

        return await asyncio.to_thread(_build_panel)

    @staticmethod
    def _check_indicator_exit(
        sd: dict[str, Any], idx: int, exit_rule: str
    ) -> str | None:
        """检查可选技术指标离场触发器（收盘确认，无未来函数）。"""
        if not exit_rule or exit_rule == "none":
            return None
        closes = sd["closes"]
        cl = closes[idx]
        if exit_rule == "close_below_ma20" and idx >= 20:
            ma20 = sum(closes[idx - 19 : idx + 1]) / 20.0
            if cl < ma20:
                return "跌破 MA20 趋势离场"
        elif exit_rule == "close_below_ma10" and idx >= 10:
            ma10 = sum(closes[idx - 9 : idx + 1]) / 10.0
            if cl < ma10:
                return "跌破 MA10 短线离场"
        elif exit_rule == "rsi_overbought_80" and idx >= 15:
            gains = 0.0
            losses = 0.0
            for k in range(idx - 13, idx + 1):
                diff = closes[k] - closes[k - 1]
                if diff >= 0:
                    gains += diff
                else:
                    losses += -diff
            rsi14 = (
                (100.0 if gains > 1e-12 else 50.0)
                if losses <= 1e-12
                else 100.0 - 100.0 / (1.0 + gains / losses)
            )
            if rsi14 >= 80.0:
                return "RSI14 超买(≥80) 止盈"
        return None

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
        use_market_gate: bool = True,
        use_macro_vix_gate: bool = False,
        exit_indicator_rule: str = "none",
        initial_capital: float = 500_000.0,
        slippage_bps: float = 10.0,
    ) -> dict[str, Any]:
        """基于预计算面板对任意时间切片执行高速事件驱动撮合。"""
        max_pos = max(1, min(int(max_positions), 12))
        cap_init = max(10_000.0, float(initial_capital))
        stop_pct = min(-1.0, float(stop_loss_pct))
        trail_trig = max(2.0, float(trailing_trigger_pct))
        trail_dd = max(1.0, float(trailing_drawdown_pct))
        hold_cap = max(2, min(int(max_hold_days), 60))
        slip = max(0.0, float(slippage_bps)) / 10_000.0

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
            v_dates = val_dates_map.get(sym)
            if not v_dates:
                return None
            pos = bisect_right(v_dates, td) - 1
            return val_hist_map[sym][pos][1] if pos >= 0 else None

        cash = cap_init
        positions: dict[str, dict[str, Any]] = {}
        pending_buys: list[tuple[str, float]] = []
        trades: list[dict[str, Any]] = []
        equity_curve: list[dict[str, Any]] = []
        peak_eq = cap_init
        max_dd = 0.0
        bench_base = bench_close_map.get(timeline[0]) if timeline else None
        rejected_open_limit = 0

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

            if pending_buys and open_gate_ok and len(positions) < max_pos:
                slots = max_pos - len(positions)
                # 早盘开盘估值严禁使用当日收盘价或末日未来价（停牌沿用最近已知收盘价 last_px，无前视偏差）
                cur_equity = cash
                for s, p in positions.items():
                    sd_p = stock_series.get(s)
                    if sd_p is not None:
                        idx_p = sd_p["date_idx"].get(td)
                        if idx_p is not None and idx_p > 0:
                            val_px = sd_p["opens"][idx_p] or sd_p["closes"][idx_p - 1]
                        else:
                            val_px = p.get("last_px", p["entry_px"])
                    else:
                        val_px = p.get("last_px", p["entry_px"])
                    cur_equity += p["shares"] * val_px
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
                    val_info = (
                        _lookup_val_as_of(sym, prev_td)
                        if prev_td is not None
                        else None
                    )
                    is_st_flag = bool(val_info.get("is_st")) if val_info else False
                    st_name = "ST" if is_st_flag else ""
                    scales = sd.get("price_scales")
                    up_lim, _ = ScreenerEngine.historical_limit_prices(prev_c, sym, st_name, td, scales[idx] if scales else 1.0)
                    # Cannot infer the opening queue from the future low of the session.
                    if up_lim > 0 and open_px >= up_lim - 1e-8:
                        rejected_open_limit += 1
                        continue
                    buy_px = min(up_lim, open_px * (1.0 + slip)) if up_lim > 0 else open_px * (1.0 + slip)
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
                        "last_px": sd["closes"][idx],
                        "entry_regime": entry_regime,
                        "entry_breadth_regime": entry_breadth_regime,
                        "entry_sent_regime": entry_sent_regime,
                        "entry_vix_regime": entry_vix_regime,
                        "is_st": is_st_flag,
                    }
                    slots -= 1
            pending_buys = []

            to_close: list[tuple[str, float, float, str]] = []
            for sym, pos in positions.items():
                sd = stock_series.get(sym)
                if not sd:
                    continue
                idx = sd["date_idx"].get(td)
                if idx is None:
                    continue
                pos["hold_days"] += 1
                hi, lo, cl = sd["highs"][idx], sd["lows"][idx], sd["closes"][idx]
                pos["last_px"] = cl
                # 先基于截至昨日的已知峰值检查移动止盈，避免当日 high 先更新再被当日 low 触发的日内顺序前视偏差
                prev_peak = pos["peak_px"]
                pos["peak_px"] = max(prev_peak, hi)
                if pos["hold_days"] <= 1:
                    continue
                prev_c = sd["closes"][idx - 1] if idx > 0 else cl
                current_val = _lookup_val_as_of(sym, prev_td) if prev_td else None
                is_st = current_val.get("is_st") if current_val is not None else pos.get("is_st")
                st_name = "ST" if is_st else ""
                scales = sd.get("price_scales")
                _, down_lim = ScreenerEngine.historical_limit_prices(prev_c, sym, st_name, td, scales[idx] if scales else 1.0)
                open_px = sd["opens"][idx]
                exit_reason = pos.get("pending_exit")
                if exit_reason and open_px > down_lim + 1e-8:
                    to_close.append((sym, open_px, down_lim, exit_reason))
                    continue
                if cl <= down_lim + 1e-8 and hi <= down_lim + 1e-8:
                    continue

                entry_px = pos["entry_px"]
                stop_px = entry_px * (1.0 + stop_pct / 100.0)
                peak_ret = (prev_peak / entry_px - 1.0) * 100.0
                trail_px = prev_peak * (1.0 - trail_dd / 100.0)

                trail_active = peak_ret >= trail_trig and trail_px > stop_px
                threshold = trail_px if trail_active else stop_px
                if not exit_reason and lo <= threshold and threshold > down_lim + 1e-8 and open_px > down_lim + 1e-8:
                    exit_trigger = max(down_lim, min(open_px, threshold))
                    to_close.append((sym, exit_trigger, down_lim, "移动追踪止盈" if trail_active else "硬止损离场"))
                elif not exit_reason:
                    ind_reason = self._check_indicator_exit(sd, idx, exit_indicator_rule)
                    if lo <= threshold:
                        pos["pending_exit"] = "移动追踪止盈" if trail_active else "硬止损离场"
                    elif ind_reason:
                        # Closing indicators cannot be executed at the same closing print.
                        pos["pending_exit"] = ind_reason
                    elif pos["hold_days"] >= hold_cap:
                        # Time-based execution is known in advance, unlike an indicator exit.
                        if cl > down_lim + 1e-8:
                            to_close.append((sym, cl, down_lim, f"满 {hold_cap} 日周期轮换"))
                        else:
                            pos["pending_exit"] = f"满 {hold_cap} 日周期轮换"

            for sym, raw_exit_px, down_lim, reason in to_close:
                pos = positions.pop(sym)
                exit_px = max(0.01, down_lim, raw_exit_px * (1.0 - slip))
                amt = exit_px * pos["shares"]
                is_etf = normalize_symbol(sym).board == MarketBoard.ETF
                fee = max(5.0, amt * 0.00025) + (0.0 if is_etf else amt * 0.0005)
                net_proceeds = amt - fee
                cash += net_proceeds
                cost_total = pos["entry_px"] * pos["shares"]
                pnl_yuan = round(net_proceeds - cost_total, 2)
                pnl_pct = round((net_proceeds / max(cost_total, 1e-6) - 1.0) * 100.0, 2)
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

            mv = 0.0
            for sym, pos in positions.items():
                sd = stock_series[sym]
                idx = sd["date_idx"].get(td)
                px = sd["closes"][idx] if idx is not None else pos.get("last_px", pos["entry_px"])
                mv += pos["shares"] * px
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
            "params": {
                "days": len(timeline),
                "universe_tested": len(stock_series),
                "valuation_covered_symbols": sum(1 for s in stock_series if s in val_hist_map),
                "capital_flow_covered_symbols": sum(1 for s in stock_series if s in flow_hist_map),
                "cross_sectional_rps": True,
                "universe_basis": "分层抽样当前本地覆盖池，不代表点时上市股票全量与退市历史。",
                "board_aware_limits": True,
                "max_positions": max_pos,
                "stop_loss_pct": stop_pct,
                "trailing_trigger_pct": trail_trig,
                "trailing_drawdown_pct": trail_dd,
                "max_hold_days": hold_cap,
                "use_market_gate": use_market_gate,
                "use_macro_vix_gate": use_macro_vix_gate,
                "exit_indicator_rule": exit_indicator_rule,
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
        days: int = 180,
        max_positions: int = 5,
        trailing_trigger_pct: float = 8.0,
        trailing_drawdown_pct: float = 5.0,
        use_market_gate: bool = True,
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
                        exit_indicator_rule=exit_indicator_rule,
                        initial_capital=initial_capital,
                        slippage_bps=slippage_bps,
                    )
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

    async def run_walk_forward_validation(
        self,
        *,
        strategy_id: str | None = "builtin_right_ma_bull",
        custom_dsl: dict[str, Any] | None = None,
        days: int = 240,
        folds: int = 3,
        max_positions: int = 5,
        trailing_trigger_pct: float = 8.0,
        trailing_drawdown_pct: float = 5.0,
        use_market_gate: bool = True,
        exit_indicator_rule: str = "none",
        initial_capital: float = 500_000.0,
        universe_limit: int = 160,
        slippage_bps: float = 10.0,
    ) -> dict[str, Any]:
        """滚动样本内(IS)寻优 + 样本外(OOS)盲测 Walk-Forward 防过拟合检验。"""
        ctx = await self._prepare_context(
            strategy_id=strategy_id,
            custom_dsl=custom_dsl,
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
                        exit_indicator_rule=exit_indicator_rule,
                        initial_capital=initial_capital,
                        slippage_bps=slippage_bps,
                    )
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
                    exit_indicator_rule=exit_indicator_rule,
                    initial_capital=initial_capital,
                    slippage_bps=slippage_bps,
                )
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
