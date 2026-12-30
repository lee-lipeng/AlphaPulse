"""组合级事件驱动历史回测实验室引擎（V4）。

区别于传统选股器静态 T+N 截面统计，本引擎基于 DuckDB 历史日线逐日事件驱动模拟真实 A 股组合交易：
1. 严格执行 A 股 T+1 交易制度（T 日收盘触发选股信号 → T+1 开盘加滑点成交，一字涨停跳过买不进；最早 T+2 可卖）；
2. 完整计入双边佣金、卖出印花税与买卖滑点；
3. 支持大盘择时闸门开关（沪深 300 站上 MA20 允许开新仓）、最大持股上限、硬止损、移动追踪止盈与最大持有天数；
4. 输出账户资金净值曲线 vs 沪深 300、年化收益、最大回撤、夏普/卡玛比率、分行情状态胜率矩阵与逐笔模拟成交明细。
"""
from __future__ import annotations

import asyncio
from bisect import bisect_right
from typing import Any

from app.core.calendar import trading_calendar
from app.core.config_center import TradingCostConfig, runtime_config_center
from app.core.plugin_manager import PluginCategory
from app.engines.execution_prices import execution_series, observed_session_timeline
from app.engines.screener import BUILTIN_STRATEGIES, ScreenerEngine
from app.storage.lake import MarketDataLake
from app.storage.listings import load_periods, restrict_history
from app.strategies.base import BaseStrategy

from .backtest_simulation import PortfolioBacktestEngineSimulationMixin, _lookup_panel_valuation
from .backtest_validation import PortfolioBacktestEngineValidationMixin


class PortfolioBacktestEngine(
    PortfolioBacktestEngineSimulationMixin,
    PortfolioBacktestEngineValidationMixin,
):
    """基于本地 DuckDB 数据湖的 A 股组合级事件驱动回测引擎。"""

    def __init__(self, lake: MarketDataLake, screener: ScreenerEngine) -> None:
        self._lake = lake
        self._screener = screener

    async def _listing_periods(self, symbols: list[str]):
        db = getattr(self._screener, "_db", None)
        if db is None:
            return {}  # 离线仅有 K 线的调用没有上市状态证据
        async with db.read_session() as sess:
            return await load_periods(sess, symbols)

    async def compare_signal_portfolios(
        self, champion: list[dict[str, Any]], candidate: list[dict[str, Any]], cost: TradingCostConfig,
    ) -> dict[str, Any]:
        """同一行情窗口对照撮合。使用信号次日开盘入场，不能代替盘中逐笔成交验证。"""
        from app.engines.signal_portfolio import compare_portfolios

        periods = await self._listing_periods(sorted({row["symbol"] for row in [*champion, *candidate]}))
        return await self._lake.run_read_async(
            compare_portfolios, self._lake, self._simulate_slice, champion, candidate, cost,
            trading_calendar.latest_completed_trading_day(), periods,
        )

    async def _prepare_context(
        self,
        *,
        strategy_id: str | None = "builtin_right_ma_bull",
        custom_dsl: dict[str, Any] | None = None,
        custom_name: str | None = None,
        days: int = 180,
        universe_limit: int = 180,
    ) -> dict[str, Any]:
        """加载历史日线/估值/资金流并一次性预计算每日策略候选池，供单次回测、热力图与 Walk-Forward 共享。"""
        dsl: dict[str, Any] | None = custom_dsl
        plugin_strategy: BaseStrategy | None = None
        strategy_source = "custom_dsl" if custom_dsl is not None else "builtin"
        strategy_name = (custom_name or "").strip() or "自定义条件组合"
        resolved_strategy_id = strategy_id
        if dsl is not None:
            self._screener._validate_dsl(dsl)
        if dsl is None and strategy_id:
            lookup_key = strategy_id.strip()
            builtin = next(
                (
                    s
                    for s in BUILTIN_STRATEGIES
                    if s["strategy_id"] == lookup_key or s["name"] == lookup_key
                ),
                None,
            )
            if builtin:
                dsl = builtin["dsl"]
                strategy_name = builtin["name"]
                strategy_source = "builtin"
                resolved_strategy_id = builtin["strategy_id"]
            else:
                plugins_mgr = getattr(self._screener, "_plugins", None)
                if plugins_mgr is not None:
                    for desc in plugins_mgr.list_by_category(
                        PluginCategory.STRATEGY, enabled_only=True
                    ):
                        inst = desc.instance
                        if isinstance(inst, BaseStrategy) and (
                            inst.strategy_id == lookup_key
                            or desc.plugin_id == lookup_key
                            or inst.name == lookup_key
                        ):
                            plugin_strategy = inst
                            strategy_name = inst.name or desc.name
                            strategy_source = "plugin"
                            resolved_strategy_id = inst.strategy_id
                            break
                if plugin_strategy is None:
                    listed = await self._screener.list_strategies()
                    found = next(
                        (
                            s
                            for s in listed.get("strategies", [])
                            if s["strategy_id"] == lookup_key or s["name"] == lookup_key
                        ),
                        None,
                    )
                    if found and found.get("dsl"):
                        dsl = found["dsl"]
                        strategy_name = found["name"]
                        strategy_source = str(found.get("source") or "custom")
                        resolved_strategy_id = str(found["strategy_id"])
        if dsl is None and plugin_strategy is None:
            raise ValueError(f"未找到可用策略 DSL 或策略插件: {strategy_id}")
        strategy_id = resolved_strategy_id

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
                limit_per_symbol=sim_days + 130, include_execution=True,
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

        listing_periods = await self._listing_periods(selected_syms)

        def _build_panel() -> dict[str, Any]:
            bench_close_map, bench_gate_allow, bench_regime_map, bench_ret20_map = (
                _benchmark_regimes(bench_df)
            )

            val_dates_map: dict[str, list[str]] = {
                sym: [entry[0] for entry in entries] for sym, entries in val_hist_map.items()
            }
            flow_dates_map: dict[str, list[str]] = {
                sym: [entry[0] for entry in entries] for sym, entries in flow_hist_map.items()
            }

            stock_series: dict[str, dict[str, Any]] = {}
            all_dates_set: set[str] = set()
            for sym, df in bars_map.items():
                try:
                    df, listing_end = restrict_history(df, listing_periods.get(sym, ()))
                except ValueError as exc:
                    return {"ok": False, "strategy_id": strategy_id, "strategy_name": strategy_name,
                            "strategy_source": strategy_source, "message": str(exc)}
                if df.is_empty() or len(df) < 80:
                    continue
                dates = [str(d) for d in df["trade_date"].to_list()]
                stock_series[sym] = {
                    "dates": dates,
                    "execution": execution_series(df),
                    "date_idx": {d: i for i, d in enumerate(dates)},
                    "listing_end": listing_end,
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

            timeline = (
                observed_session_timeline(
                    all_dates_set, bench_close_map, min(all_dates_set),
                    max(max(all_dates_set), max(bench_close_map, default="")),
                )[-sim_days:]
                if all_dates_set else []
            )
            missing_sessions = [d for d in timeline if d not in all_dates_set]
            if missing_sessions:
                return {
                    "ok": False,
                    "strategy_id": strategy_id or "custom_dsl",
                    "strategy_name": strategy_name,
                    "strategy_source": strategy_source,
                    "message": f"{missing_sessions[0]}：已确认交易日但全部入选标的缺少指标行情，无法可靠地生成信号及进行次日撮合。",
                }
            if len(timeline) < 15:
                return {
                    "ok": False,
                    "strategy_id": strategy_id or "custom_dsl",
                    "strategy_name": strategy_name,
                    "strategy_source": strategy_source,
                    "message": "可用历史交易日不足 15 天，请补充日线后再试。",
                }

            # 预计算每日横截面 RPS20 / RPS60 与策略命中候选列表（与退出参数无关，热力图/WF 可 100% 复用）
            rps20_by_date, rps60_by_date = _cross_sectional_rps(stock_series, timeline)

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
                    val_info = _lookup_panel_valuation(val_dates_map, val_hist_map, sym, td)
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
                    flow_info = _lookup_panel_flow(flow_dates_map, flow_hist_map, sym, td)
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
            breadth_regime_map, sent_regime_map, vix_regime_map, macro_vix_gate_allow = (
                self._load_backtest_regimes(sim_days, timeline)
            )

            return {
                "ok": True,
                "strategy_id": strategy_id or "custom_dsl",
                "strategy_name": strategy_name,
                "strategy_source": strategy_source,
                "sim_days": sim_days,
                "timeline": timeline,
                "stock_series": stock_series,
                "costs": getattr(self._screener, "_runtime_config", runtime_config_center).current.trading_cost.model_copy(),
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

    def _load_backtest_regimes(self, sim_days, timeline):
        breadth_regime_map: dict[str, str] = {}
        sent_regime_map: dict[str, str] = {}
        vix_regime_map: dict[str, str] = {}
        macro_vix_gate_allow: dict[str, bool] = {}
        try:
            b_rows = self._lake.get_market_breadth_history(limit=sim_days + 120) or []
            s_rows = self._lake.get_sentiment_history(limit=sim_days + 120) or []
            gm_vix = (
                self._lake.get_global_macro_series_batch(
                    ["GLOBAL_VIX"], limit_per_series=sim_days + 160
                )
                or {}
            ).get("GLOBAL_VIX") or []
            b_by_d: dict[str, float] = {}
            for r in b_rows:
                raw_b = r.get("pct_above_ma20")
                if raw_b is not None and r.get("trade_date"):
                    b_by_d[str(r["trade_date"])[:10]] = float(raw_b)
            s_by_d: dict[str, float] = {}
            for r in s_rows:
                raw_s = (
                    r.get("sentiment_score")
                    if r.get("sentiment_score") is not None
                    else r.get("score")
                )
                if raw_s is not None and r.get("trade_date"):
                    s_by_d[str(r["trade_date"])[:10]] = float(raw_s)
            vix_pts = [
                (str(r["obs_date"])[:10], float(r["value"]))
                for r in gm_vix
                if r.get("value") is not None
            ]
            v_ptr = 0
            cur_vix: float | None = None
            for td in timeline:
                # 严格取美盘 < td 的隔夜已知 VIX，避免 A 股收盘早于美盘 13h 的同日未来函数
                while v_ptr < len(vix_pts) and vix_pts[v_ptr][0] < td:
                    cur_vix = vix_pts[v_ptr][1]
                    v_ptr += 1
                bv = b_by_d.get(td)
                if bv is not None:
                    breadth_regime_map[td] = (
                        "宽度冰点(<25%)"
                        if bv < 25.0
                        else ("宽度过热(≥70%)" if bv >= 70.0 else "宽度常态(25~70%)")
                    )
                sv = s_by_d.get(td)
                if sv is not None:
                    sent_regime_map[td] = (
                        "情绪冰点(<35)"
                        if sv < 35.0
                        else ("情绪亢奋(≥68)" if sv >= 68.0 else "情绪常态(35~68)")
                    )
                if cur_vix is not None:
                    vix_regime_map[td] = (
                        "全球高波(VIX≥25)"
                        if cur_vix >= 25.0
                        else ("全球低波(VIX<18)" if cur_vix < 18.0 else "全球常规(18~25)")
                    )
                # 跨市场宏观闸门：若全球 VIX >= 26 冲击或国内情绪极端退潮 (<25) 则拦截新开仓
                vix_bad = cur_vix is not None and cur_vix >= 26.0
                sent_bad = sv is not None and sv < 25.0
                macro_vix_gate_allow[td] = not (vix_bad or sent_bad)
        except Exception:  # noqa: BLE001
            pass
        return breadth_regime_map, sent_regime_map, vix_regime_map, macro_vix_gate_allow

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


def _benchmark_regimes(bench_df):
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
    return bench_close_map, bench_gate_allow, bench_regime_map, bench_ret20_map


def _lookup_panel_flow(
    flow_dates_map: dict[str, list[str]], flow_hist_map, sym: str, td: str
) -> tuple[float, float] | None:
    f_dates = flow_dates_map.get(sym)
    if not f_dates:
        return None
    pos = bisect_right(f_dates, td) - 1
    if pos < 0:
        return None
    entries = flow_hist_map[sym]
    window = entries[max(0, pos - 4) : pos + 1]
    return round(sum(x[1] for x in window) / 1e4, 2), round(entries[pos][2], 2)


def _cross_sectional_rps(stock_series: dict[str, dict[str, Any]], timeline):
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
    return rps20_by_date, rps60_by_date
