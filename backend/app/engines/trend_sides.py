"""Phase 3 趋势周期、市场宽度、风格轮动与左侧/右侧双视角交易分析引擎（FR-06 & FR-09）。

覆盖两大核心投研能力：
1. FR-06 趋势周期与市场宽度分析：
   - 核心宽基指数趋势阶段识别（吸筹筑底 / 上升趋势 / 高位派发 / 下跌趋势 / 震荡整理）；
   - 市场宽度量化：核心标的池站上 MA20 / MA60 / MA120 / MA250 占比与新高-新低差值（NH-NL）；
   - 四大风格轮动矩阵（大盘价值、大盘均衡、中小盘成长、科创双创、红利防御）5/20/60 日相对强弱对比。
2. FR-09 左侧交易 vs 右侧交易双视角交易分析：
   - 左侧视角：安全边际、超跌偏离度（BIAS20/RSI14）、缩量企稳特征、支撑位距离，内置「防接飞刀」硬熔断；
   - 右侧视角：均线多头排列、20/60日关键位突破、相对强弱（RPS 代理）、量价确认及基于 ATR14 的止损与盈亏比测算；
   - 输出 6 维雷达对照数据与客观决策结论。
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.core.calendar import trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
    import polars as pl

    from app.core.policy_registry import PolicyRegistry
    from app.engines.evolution.postmortem import DecisionPostMortemEngine
else:
    pl = lazy_module("polars")
from app.core.symbol import CORE_INDICES, normalize_symbol
from app.engines.market_sync import MarketSyncService
from app.engines.risk_radar import RiskRadarEngine
from app.engines.short_term import ACTIVE_UNIVERSE, UNIVERSE_THEME_MAP
from app.engines.technical import TechnicalEngine
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.lake import MarketDataLake

if TYPE_CHECKING:
    from app.engines.macro_timing import MacroTimingEngine
    from app.engines.universe import MarketUniverseEngine

from .trend_sides_analysis import TrendAndSidesEngineAnalysisMixin
from .trend_sides_common import STYLE_PROXIES as STYLE_PROXIES
from .trend_sides_style import TrendAndSidesEngineStyleMixin

_RRG_WINDOW = 70
_RRG_MAX_ABS_RETURN = 0.35
_RRG_EXCLUDED_INDUSTRIES = frozenset({"", "A股标的", "活跃标的", "指数/ETF", "未知"})


class TrendAndSidesEngine(
    TrendAndSidesEngineAnalysisMixin,
    TrendAndSidesEngineStyleMixin,
):
    """趋势周期（FR-06）与左右侧双视角分析（FR-09）核心引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        market_sync: MarketSyncService,
        technical_engine: TechnicalEngine,
        cache: MemoryTTLCache,
        universe_engine: MarketUniverseEngine | None = None,
        macro_engine: MacroTimingEngine | None = None,
        risk_engine: RiskRadarEngine | None = None,
        policy_registry: PolicyRegistry | None = None,
        postmortem_engine: DecisionPostMortemEngine | None = None,
    ) -> None:
        self._policy = policy_registry
        self._postmortem = postmortem_engine
        self._router = router
        self._lake = lake
        self._market_sync = market_sync
        self._technical = technical_engine
        self._cache = cache
        self._universe = universe_engine
        self._macro = macro_engine
        self._risk = risk_engine

    # =========================================================================
    # FR-06: 趋势周期、市场宽度与四大风格轮动矩阵
    # =========================================================================
    async def get_trend_overview(self) -> dict[str, Any]:
        """计算多指数趋势周期、市场宽度曲线与风格轮动矩阵（SWR 单飞 + DuckDB 原生聚合）。"""
        ttl = 60.0 if trading_calendar.is_market_live() else 1800.0
        return await self._cache.get_or_swr(
            "phase3:trend_overview",
            self._compute_trend_overview,
            ttl_seconds=ttl,
            stale_ttl_seconds=7200.0,
        )

    async def _compute_trend_overview(self) -> dict[str, Any]:
        """趋势周期与全市场宽度内部计算（并发执行指数/风格/宏观/拥挤度/DuckDB 宽度聚合）。"""
        index_items = list(CORE_INDICES.items())
        all_spot_syms = [sym for sym, _ in index_items] + [sym for sym, _, _ in STYLE_PROXIES]

        async def _fetch_trend_spots() -> dict[str, Any]:
            try:
                snaps, _ = await self._router.fetch_spot_quotes(all_spot_syms)
                return {q.symbol: q for q in snaps}
            except Exception:  # noqa: BLE001
                return {}

        async def _safe_macro() -> dict[str, Any] | None:
            if self._macro is None:
                return None
            try:
                res = await self._macro.get_macro_overview()
                return res if isinstance(res, dict) else None
            except Exception:  # noqa: BLE001
                return None

        async def _safe_crowding() -> dict[str, Any] | None:
            if self._universe is None:
                return None
            try:
                res = await self._universe.get_market_breadth_distribution()
                if isinstance(res, dict):
                    return {
                        "sample_count": res.get("sample_count", 0),
                        "median_pct": res.get("median_pct", 0.0),
                        "yellow_white_scissors": res.get("yellow_white_scissors"),
                        "crowding": res.get("crowding"),
                    }
            except Exception:  # noqa: BLE001
                pass
            return None

        async def _compute_breadth_fast() -> tuple[dict[str, Any], list[dict[str, Any]], str, dict[str, pl.DataFrame] | None]:
            is_post_close = trading_calendar.is_post_close_of_day()
            if hasattr(self._lake, "compute_market_breadth_sql") and hasattr(
                self._lake, "get_latest_daily_bar_date"
            ):
                def _breadth_from_lake() -> tuple[list[dict[str, Any]], int, bool]:
                    latest_bar_d = self._lake.get_latest_daily_bar_date()
                    if latest_bar_d:
                        hist_cached = self._lake.get_market_breadth_history(limit=30)
                        if (
                            len(hist_cached) >= 20
                            and str(hist_cached[-1].get("trade_date") or "")[:10] >= latest_bar_d
                        ):
                            hyd_info = self._lake.get_hydration_stats(min_bars=30)
                            if int(hyd_info.get("mature_count") or 0) >= 20:
                                return hist_cached, int(hyd_info["mature_count"]), True
                    sql_rows, m_cnt = self._lake.compute_market_breadth_sql(
                        limit_days=30, min_bars=30
                    )
                    if m_cnt >= 20 and sql_rows:
                        if is_post_close:
                            persistable = [
                                r
                                for r in sql_rows
                                if r["pct_above_ma20"] is not None
                                and r["pct_above_ma60"] is not None
                                and r["pct_above_ma120"] is not None
                                and r["pct_above_ma250"] is not None
                            ]
                            if persistable:
                                self._lake.upsert_market_breadth(persistable)
                        fmt_rows = [
                            {**r, "trade_date": r["trade_date"].isoformat()} for r in sql_rows
                        ]
                        return fmt_rows, m_cnt, False
                    return [], m_cnt, False

                hist_sql, mature_cnt, _ = await self._lake.run_async(_breadth_from_lake)
                if mature_cnt >= 20 and hist_sql:
                    latest_b = dict(hist_sql[-1])
                    latest_b["sample_count"] = mature_cnt
                    scope = f"本地数据湖全样本 ({mature_cnt}只)"
                    latest_b["scope_label"] = scope
                    return latest_b, hist_sql, scope, None

            # 兼容冷启动少样本或精简单测夹具的回退计算
            mature_syms = await self._lake.run_async(
                lambda: self._lake.list_mature_symbols(min_bars=30, limit=5500)
            )
            is_full_sample = len(mature_syms) >= 20
            if is_full_sample:
                b_map = await self._lake.run_async(
                    lambda: self._lake.get_daily_bars_batch(mature_syms, limit_per_symbol=260)
                )
                uni_dfs = list(b_map.values())
                scope = f"本地数据湖全样本 ({len(uni_dfs)}只)"
            else:
                sample_universe = ACTIVE_UNIVERSE[:24]
                uni_dfs = list(
                    await asyncio.gather(
                        *[self._load_bars_safe(sym, is_index=False, limit=260) for sym, _, _ in sample_universe]
                    )
                )
                b_map = {
                    sym: df
                    for (sym, _, _), df in zip(sample_universe, uni_dfs, strict=False)
                    if not df.is_empty()
                }
                scope = f"代表样本池 ({len([d for d in uni_dfs if not d.is_empty()])}只，执行收盘同步后自动扩展全市场)"

            b_now, b_hist = self._compute_market_breadth(
                uni_dfs, persist=is_full_sample and is_post_close
            )
            b_now["sample_count"] = len([d for d in uni_dfs if not d.is_empty() and len(d) >= 30])
            b_now["scope_label"] = scope
            return b_now, b_hist, scope, b_map

        (
            index_dfs_raw,
            style_dfs_raw,
            spot_map,
            breadth_bundle,
            macro_data,
            crowding_data,
            hyd,
        ) = await asyncio.gather(
            asyncio.gather(*[self._load_bars_safe(sym, is_index=True, limit=280) for sym, _ in index_items]),
            asyncio.gather(*[self._load_bars_safe(sym, is_index=False, limit=140) for sym, _, _ in STYLE_PROXIES]),
            _fetch_trend_spots(),
            _compute_breadth_fast(),
            _safe_macro(),
            _safe_crowding(),
            self._lake.run_async(lambda: self._lake.get_hydration_stats(min_bars=30)),
        )
        breadth_now, breadth_history, _, fallback_batch_map = breadth_bundle

        index_trends: list[dict[str, Any]] = []
        csi300_ret20 = 0.0
        csi300_df: pl.DataFrame | None = None
        for (sym, name), raw_df in zip(index_items, index_dfs_raw, strict=False):
            spot_q = spot_map.get(sym)
            df = (
                self._market_sync.fuse_live_quote_into_df(
                    raw_df, spot_q, is_index=True, persist_post_market=True
                )
                if spot_q is not None
                else raw_df
            )
            info = self._classify_index_trend(sym, name, df)
            index_trends.append(info)
            if sym == "000300.SH":
                csi300_ret20 = info["ret_20d"]
                csi300_df = df

        style_matrix: list[dict[str, Any]] = []
        for (sym, style_label, etf_name), raw_df in zip(STYLE_PROXIES, style_dfs_raw, strict=False):
            spot_q = spot_map.get(sym)
            df = (
                self._market_sync.fuse_live_quote_into_df(
                    raw_df, spot_q, is_index=False, persist_post_market=True
                )
                if spot_q is not None
                else raw_df
            )
            style_matrix.append(
                self._calc_style_metrics(sym, style_label, etf_name, df, benchmark_ret20=csi300_ret20)
            )
        style_matrix.sort(key=lambda x: x["ret_20d"], reverse=True)

        # 3a. OPT-24：按行业聚合 30+ 核心行业宽度、成交额拥挤度与相对沪深300的 RRG 四象限轨迹
        industry_rrg = await self.compute_industry_rrg_and_breadth(
            batch_map=fallback_batch_map,
            csi300_df=csi300_df,
        )

        # 4. 综合大盘趋势定调
        sh_trend = next((x for x in index_trends if x["symbol"] == "000001.SH"), None)
        leading_style = style_matrix[0]["style"] if style_matrix else "均衡轮动"
        up_idx_count = sum(1 for x in index_trends if x["phase"] in ("上升趋势期", "吸筹筑底期"))
        market_regime = (
            "多头趋势主导"
            if up_idx_count >= max(4, len(index_trends) // 2) and (breadth_now.get("pct_above_ma20") or 0.0) >= 55.0
            else "结构分化震荡"
            if (breadth_now.get("pct_above_ma20") or 0.0) >= 35.0
            else "弱势防守磨底"
        )

        cov = max(hyd["covered_count"], hyd["mature_count"], 1)
        return {
            "as_of": trading_calendar.effective_data_trading_day().isoformat(),
            "market_regime": market_regime,
            "leading_style": leading_style,
            "sh_phase": sh_trend["phase"] if sh_trend else "震荡整理期",
            "breadth": breadth_now,
            "breadth_history": breadth_history,
            "index_trends": index_trends,
            "style_matrix": style_matrix,
            "industry_rrg": industry_rrg,
            "macro_overview": macro_data,
            "crowding_overview": crowding_data,
            "lake_hydration": {
                "mature_count": hyd["mature_count"],
                "covered_count": hyd["covered_count"],
                "progress_pct": round(hyd["mature_count"] / cov * 100.0, 1) if hyd["covered_count"] > 0 else 0.0,
            },
        }

    async def compute_industry_rrg_and_breadth(
        self,
        batch_map: dict[str, pl.DataFrame] | None = None,
        csi300_df: pl.DataFrame | None = None,
    ) -> list[dict[str, Any]]:
        """计算 30+ 核心行业宽度（站上 MA20 占比）、成交拥挤度与相对沪深300的 RRG 四象限 5 日轨迹（OPT-24）。"""
        if batch_map is None:
            ttl = 120.0 if trading_calendar.is_market_live() else 1800.0
            return await self._cache.get_or_swr(
                "trend_sides:industry_rrg",
                lambda: self._compute_industry_rrg_core(batch_map=None, csi300_df=csi300_df),
                ttl_seconds=ttl,
                stale_ttl_seconds=7200.0,
                validator=bool,
            )
        rows = await self._compute_industry_rrg_core(batch_map=batch_map, csi300_df=csi300_df)
        if rows:
            ttl = 120.0 if trading_calendar.is_market_live() else 1800.0
            await self._cache.set(
                "trend_sides:industry_rrg", rows, ttl_seconds=ttl, stale_ttl_seconds=7200.0
            )
        return rows

    async def _compute_industry_rrg_core(
        self,
        batch_map: dict[str, pl.DataFrame] | None = None,
        csi300_df: pl.DataFrame | None = None,
    ) -> list[dict[str, Any]]:
        """行业 RRG 底层计算：优先使用 DuckDB+Polars 向量化聚合（~150ms），回退兼容批处理路径。"""
        import numpy as np

        ind_map: dict[str, str] = {}
        if self._universe is not None:
            try:
                _, ind_map = await self._universe.get_name_and_industry_maps()
            except Exception:  # noqa: BLE001
                ind_map = {}

        if csi300_df is None or csi300_df.is_empty():
            csi300_df = await self._lake.run_async(
                lambda: self._lake.get_daily_bars("000300.SH", limit=120, is_index=True)
            )

        # 基准沪深300收盘价映射（date_str -> close）
        bench_close_by_dt: dict[str, float] = {}
        if csi300_df is not None and not csi300_df.is_empty():
            for d_val, c_val in zip(
                csi300_df["trade_date"].to_list(),
                csi300_df["close"].to_list(),
                strict=False,
            ):
                if float(c_val or 0.0) > 0:
                    bench_close_by_dt[str(d_val)[:10]] = float(c_val)

        # 1. 按行业分组收集个股日收益均值、成交额与最新站上 MA20 状态
        stats = _IndustryStatistics()
        use_fast_sql = batch_map is None and hasattr(self._lake, "get_rrg_daily_panel")
        if use_fast_sql:
            panel = await self._lake.run_async(self._lake.get_rrg_daily_panel, _RRG_WINDOW, 30)
            if panel.is_empty():
                return []

            # 构建 symbol -> 有效行业 映射表，在 Polars 内向量化 join 与 group_by
            merged_ind: dict[str, str] = {}
            for s, v in UNIVERSE_THEME_MAP.items():
                sv = str(v or "").strip()
                if sv not in _RRG_EXCLUDED_INDUSTRIES:
                    merged_ind[s] = sv
            for s, v in ind_map.items():
                sv = str(v or "").strip()
                if sv not in _RRG_EXCLUDED_INDUSTRIES:
                    merged_ind[s] = sv
            if not merged_ind:
                return []

            ind_df = pl.DataFrame(
                {
                    "symbol": list(merged_ind.keys()),
                    "industry": list(merged_ind.values()),
                }
            )
            joined = panel.join(ind_df, on="symbol", how="inner")
            if joined.is_empty():
                return []

            # 行业成分股计数与最新一日站上 MA20 占比
            latest_df = joined.filter(pl.col("rn_desc") == 1)
            ma_agg = latest_df.group_by("industry").agg(
                pl.len().alias("cnt"),
                pl.col("above_ma20").mean().alias("ma20_ratio"),
            )
            for row in ma_agg.iter_rows(named=True):
                ind_n = str(row["industry"])
                stats.ind_stock_counts[ind_n] = int(row["cnt"] or 0)
                ratio_v = row["ma20_ratio"]
                stats.ind_pct_above_ma20[ind_n] = (
                    round(float(ratio_v) * 100.0, 1) if ratio_v is not None else 0.0
                )

            # 过滤有效日收益（与原逻辑 |ret| <= 0.35 对齐）并按 (industry, trade_date) 向量化聚合
            valid_ret = joined.filter(
                pl.col("ret").is_not_null() & (pl.col("ret").abs() <= _RRG_MAX_ABS_RETURN)
            )
            daily_agg = valid_ret.group_by(["industry", "trade_date"]).agg(
                pl.col("ret").mean().alias("mean_ret"),
                pl.col("ret").sum().alias("sum_ret"),
                pl.len().alias("ret_cnt"),
                pl.col("amount").sum().alias("sum_amt"),
            )
            for row in daily_agg.iter_rows(named=True):
                ind_n = str(row["industry"])
                d_str = str(row["trade_date"])[:10]
                stats.ind_daily_ret_mean.setdefault(ind_n, {})[d_str] = float(
                    row["mean_ret"] or 0.0
                )
                a_v = max(0.0, float(row["sum_amt"] or 0.0))
                stats.ind_daily_amts.setdefault(ind_n, {})[d_str] = a_v
                stats.add_market_sample(
                    d_str, a_v, float(row["sum_ret"] or 0.0), int(row["ret_cnt"] or 0)
                )
        else:
            if batch_map is None:
                def _load_rrg_batch() -> dict[str, pl.DataFrame]:
                    syms_m = self._lake.list_mature_symbols(min_bars=30, limit=5500)
                    return (
                        self._lake.get_daily_bars_batch(syms_m, limit_per_symbol=120)
                        if syms_m
                        else {}
                    )

                batch_map = await self._lake.run_async(_load_rrg_batch)
            if not batch_map:
                return []

            _aggregate_industry_bars(batch_map, ind_map, stats)

        # 过滤孤立尾部日期（防止个别标的比全市场多 1 个交易日导致其余行业末日成交占比掉成 0.00%）
        sorted_dates = _common_rrg_dates(stats.ind_daily_amts, stats.all_dates_set)
        if len(sorted_dates) < 10:
            return []

        # 若无沪深300基准（如纯离线单测夹具），使用全样本等权市场指数作为相对强弱基准
        bench_series = np.ones(len(sorted_dates), dtype=np.float64)
        _fill_rrg_benchmark(
            bench_series,
            sorted_dates,
            bench_close_by_dt,
            stats.day_weighted_ret_cnt,
            stats.day_weighted_ret_sum,
        )

        min_members = 2 if len(stats.ind_stock_counts) >= 15 else 1
        rows: list[dict[str, Any]] = []

        for ind_name, cnt in stats.ind_stock_counts.items():
            if cnt < min_members:
                continue
            rets_mean_bkt = stats.ind_daily_ret_mean.get(ind_name) or {}
            amts_bucket = stats.ind_daily_amts.get(ind_name) or {}

            # 合成行业等权净值曲线与成交额占比曲线
            ind_nav = np.ones(len(sorted_dates), dtype=np.float64)
            shares = np.zeros(len(sorted_dates), dtype=np.float64)
            for idx, d in enumerate(sorted_dates):
                day_r = rets_mean_bkt.get(d, 0.0)
                ind_nav[idx] = (ind_nav[idx - 1] if idx > 0 else 1.0) * (1.0 + day_r)
                m_amt = stats.mkt_daily_amts.get(d, 0.0)
                shares[idx] = (amts_bucket.get(d, 0.0) / m_amt * 100.0) if m_amt > 0 else 0.0

            # 相对强弱 RS(t) = ind_nav / bench_series
            rs_raw = ind_nav / np.maximum(bench_series, 1e-6)
            ema_fast = _rrg_ema(rs_raw, 8)
            ema_slow = _rrg_ema(rs_raw, 24)
            rs_rel = ema_fast / np.maximum(ema_slow, 1e-6)

            # 滚动标准化到中心 100（保留近 5 日轨迹）
            win_len = min(30, len(rs_rel))
            mean_rel = float(np.mean(rs_rel[-win_len:]))
            std_rel = float(np.std(rs_rel[-win_len:]))
            ratio_series = np.clip(
                100.0 + ((rs_rel - 1.0) * 120.0 + ((rs_rel - mean_rel) / max(std_rel, 0.008)) * 1.4) * 0.55,
                90.0,
                110.0,
            )

            mom_raw = np.zeros_like(ratio_series)
            step = min(5, max(1, len(ratio_series) - 1))
            for idx in range(len(ratio_series)):
                prev_idx = max(0, idx - step)
                mom_raw[idx] = ratio_series[idx] - ratio_series[prev_idx]
            std_mom = float(np.std(mom_raw[-win_len:]))
            mom_series = np.clip(
                100.0 + (mom_raw * 1.6 + (mom_raw / max(std_mom, 0.35)) * 1.2) * 0.55,
                90.0,
                110.0,
            )

            trail_len = min(5, len(sorted_dates))
            trail = [
                {
                    "trade_date": sorted_dates[k],
                    "rs_ratio": round(float(ratio_series[k]), 2),
                    "rs_momentum": round(float(mom_series[k]), 2),
                }
                for k in range(len(sorted_dates) - trail_len, len(sorted_dates))
            ]
            cur_ratio = trail[-1]["rs_ratio"]
            cur_mom = trail[-1]["rs_momentum"]
            cur_quad = _rrg_quadrant(cur_ratio, cur_mom)
            prev_quads = [_rrg_quadrant(pt["rs_ratio"], pt["rs_momentum"]) for pt in trail[:-1]]
            is_entering_leading = cur_quad == "Leading" and ("Improving" in prev_quads)

            pct_above_ma20 = stats.ind_pct_above_ma20.get(ind_name, 0.0)
            share_now = round(float(shares[-1]), 2)
            share_hist = shares[-60:]
            valid_shares = share_hist[share_hist > 0]
            if len(valid_shares) >= 3:
                share_rank_60d = round(
                    float(np.sum(valid_shares <= shares[-1])) / len(valid_shares) * 100.0,
                    1,
                )
            else:
                share_rank_60d = 50.0

            crowding_alert = pct_above_ma20 > 85.0 and share_rank_60d >= 85.0
            ret_20d = (
                round((float(ind_nav[-1]) / float(ind_nav[-21]) - 1.0) * 100.0, 2)
                if len(ind_nav) >= 21 and ind_nav[-21] > 0
                else round((float(ind_nav[-1]) / float(ind_nav[0]) - 1.0) * 100.0, 2)
            )

            rows.append(
                {
                    "industry": ind_name,
                    "stock_count": cnt,
                    "pct_above_ma20": pct_above_ma20,
                    "turnover_share_pct": share_now,
                    "turnover_share_pct_rank_60d": share_rank_60d,
                    "crowding_alert": crowding_alert,
                    "crowding_label": "高拥挤防兑现" if crowding_alert else "",
                    "ret_20d": ret_20d,
                    "rs_ratio": cur_ratio,
                    "rs_momentum": cur_mom,
                    "quadrant": cur_quad,
                    "is_entering_leading": is_entering_leading,
                    "trail": trail,
                }
            )

        rows.sort(
            key=lambda r: (r["is_entering_leading"], r["turnover_share_pct"], r["pct_above_ma20"]),
            reverse=True,
        )
        return rows[:36]

    # =========================================================================
    # FR-09: 左侧交易 vs 右侧交易双视角量化分析引擎
    # =========================================================================
    async def analyze_left_right(self, raw_symbol: str) -> dict[str, Any]:
        """对指定 A 股或场内 ETF 执行左侧安全边际 vs 右侧趋势动量双视角深度评测（带 SWR 单飞热缓存）。"""
        sym_info = normalize_symbol(raw_symbol)
        symbol = sym_info.standard
        if self._cache is None:
            return await self._analyze_left_right_core(sym_info)
        ttl = 25.0 if trading_calendar.is_market_live() else 300.0
        return await self._cache.get_or_swr(
            f"phase3:left_right:{id(self._router)}:{symbol}",
            lambda: self._analyze_left_right_core(sym_info),
            ttl_seconds=ttl,
            stale_ttl_seconds=1800.0,
        )


@dataclass(slots=True)
class _IndustryStatistics:
    """向量化查询与逐股回放共用的行业及全市场日统计。"""

    ind_daily_ret_mean: dict[str, dict[str, float]] = field(default_factory=dict)
    ind_daily_amts: dict[str, dict[str, float]] = field(default_factory=dict)
    ind_pct_above_ma20: dict[str, float] = field(default_factory=dict)
    ind_stock_counts: dict[str, int] = field(default_factory=dict)
    mkt_daily_amts: dict[str, float] = field(default_factory=dict)
    day_weighted_ret_sum: dict[str, float] = field(default_factory=dict)
    day_weighted_ret_cnt: dict[str, int] = field(default_factory=dict)
    all_dates_set: set[str] = field(default_factory=set)

    def add_market_sample(self, day: str, amount: float, return_sum: float, count: int) -> None:
        self.all_dates_set.add(day)
        self.mkt_daily_amts[day] = self.mkt_daily_amts.get(day, 0.0) + amount
        self.day_weighted_ret_sum[day] = self.day_weighted_ret_sum.get(day, 0.0) + return_sum
        self.day_weighted_ret_cnt[day] = self.day_weighted_ret_cnt.get(day, 0) + count


def _aggregate_industry_bars(
    batch_map: dict[str, pl.DataFrame],
    ind_map: dict[str, str],
    stats: _IndustryStatistics,
) -> None:
    import numpy as np

    ind_daily_rets: dict[str, dict[str, list[float]]] = {}
    ind_latest_ma20: dict[str, list[bool]] = {}
    for sym, df in batch_map.items():
        if df is None or df.is_empty() or len(df) < 20:
            continue
        ind_name = str(ind_map.get(sym) or UNIVERSE_THEME_MAP.get(sym) or "").strip()
        if ind_name in _RRG_EXCLUDED_INDUSTRIES:
            continue

        dates_s = [str(x)[:10] for x in df["trade_date"].to_list()[-_RRG_WINDOW:]]
        closes = [float(x or 0.0) for x in df["close"].to_list()[-_RRG_WINDOW:]]
        amts = [float(x or 0.0) for x in df["amount"].to_list()[-_RRG_WINDOW:]]
        if len(closes) < 20 or closes[-1] <= 0:
            continue

        ma20_now = sum(closes[-20:]) / 20.0
        ind_latest_ma20.setdefault(ind_name, []).append(closes[-1] >= ma20_now)
        stats.ind_stock_counts[ind_name] = stats.ind_stock_counts.get(ind_name, 0) + 1

        rets_bucket = ind_daily_rets.setdefault(ind_name, {})
        amts_bucket = stats.ind_daily_amts.setdefault(ind_name, {})
        for i in range(1, len(closes)):
            d_str = dates_s[i]
            prev_c = closes[i - 1]
            cur_c = closes[i]
            if prev_c <= 0 or cur_c <= 0:
                continue
            ret = (cur_c - prev_c) / prev_c
            if abs(ret) > _RRG_MAX_ABS_RETURN:
                continue
            rets_bucket.setdefault(d_str, []).append(ret)
            a_v = max(0.0, amts[i])
            amts_bucket[d_str] = amts_bucket.get(d_str, 0.0) + a_v
            stats.add_market_sample(d_str, a_v, ret, 1)

    for ind_name, flags in ind_latest_ma20.items():
        stats.ind_pct_above_ma20[ind_name] = (
            round(sum(1 for f in flags if f) / len(flags) * 100.0, 1) if flags else 0.0
        )
    for ind_name, r_bkt in ind_daily_rets.items():
        stats.ind_daily_ret_mean[ind_name] = {
            d: float(np.mean(vals)) for d, vals in r_bkt.items() if vals
        }


def _common_rrg_dates(ind_daily_amts: dict[str, dict[str, float]], all_dates_set: set[str]):
    date_ind_coverage: dict[str, int] = {}
    for amts_bucket in ind_daily_amts.values():
        for d_s, a_v in amts_bucket.items():
            if a_v > 0:
                date_ind_coverage[d_s] = date_ind_coverage.get(d_s, 0) + 1
    min_ind_cov = max(1, int(len(ind_daily_amts) * 0.4))
    common_dates = sorted(d for d in all_dates_set if date_ind_coverage.get(d, 0) >= min_ind_cov)
    sorted_dates = (common_dates or sorted(all_dates_set))[-65:]
    return sorted_dates


def _fill_rrg_benchmark(
    bench_series,
    sorted_dates,
    bench_close_by_dt: dict[str, float],
    day_weighted_ret_cnt: dict[str, int],
    day_weighted_ret_sum: dict[str, float],
) -> None:
    if len(bench_close_by_dt) >= 10:
        last_b = next(
            (bench_close_by_dt[d] for d in sorted_dates if d in bench_close_by_dt),
            1.0,
        )
        first_b = max(1e-6, last_b)
        for idx, d in enumerate(sorted_dates):
            val = bench_close_by_dt.get(d, last_b)
            last_b = val
            bench_series[idx] = val / first_b
    else:
        for idx, d in enumerate(sorted_dates):
            c_d = day_weighted_ret_cnt.get(d, 0)
            mean_r = (day_weighted_ret_sum.get(d, 0.0) / c_d) if c_d > 0 else 0.0
            bench_series[idx] = (bench_series[idx - 1] if idx > 0 else 1.0) * (1.0 + mean_r)


def _rrg_ema(arr: np.ndarray, span: int) -> np.ndarray:
    import numpy as np

    alpha = 2.0 / (span + 1.0)
    out_arr = np.empty_like(arr, dtype=np.float64)
    out_arr[0] = arr[0]
    for k in range(1, len(arr)):
        out_arr[k] = alpha * arr[k] + (1.0 - alpha) * out_arr[k - 1]
    return out_arr


def _rrg_quadrant(ratio_v: float, mom_v: float) -> str:
    if ratio_v >= 100.0 and mom_v >= 100.0:
        return "Leading"
    if ratio_v >= 100.0 and mom_v < 100.0:
        return "Weakening"
    if ratio_v < 100.0 and mom_v < 100.0:
        return "Lagging"
    return "Improving"
