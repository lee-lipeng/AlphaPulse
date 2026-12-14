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
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import polars as pl
else:
    pl = lazy_module("polars")
from app.core.symbol import CORE_INDICES, MarketBoard, normalize_symbol
from app.engines.market_sync import MarketSyncService
from app.engines.risk_radar import RiskRadarEngine
from app.engines.short_term import ACTIVE_UNIVERSE, UNIVERSE_NAME_MAP, UNIVERSE_THEME_MAP
from app.engines.technical import TechnicalEngine
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.lake import MarketDataLake

if TYPE_CHECKING:
    from app.engines.macro_timing import MacroTimingEngine
    from app.engines.universe import MarketUniverseEngine

# 风格轮动代表 ETF 矩阵（全零付费通道可毫秒级拉取历史与实时数据，覆盖大小盘/成长/价值/小微盘/红利）
STYLE_PROXIES: list[tuple[str, str, str]] = [
    ("510050.SH", "大盘价值", "上证50ETF"),
    ("510300.SH", "大盘均衡", "沪深300ETF"),
    ("512100.SH", "中小盘成长", "中证1000ETF"),
    ("563300.SH", "小微盘弹性", "中证2000ETF"),
    ("588000.SH", "科创硬科技", "科创50ETF"),
    ("159915.SZ", "创业板成长", "创业板ETF"),
    ("510880.SH", "红利防御", "红利ETF"),
]


class TrendAndSidesEngine:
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
    ) -> None:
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
        """计算多指数趋势周期、市场宽度曲线与风格轮动矩阵。"""
        cached = await self._cache.get("phase3:trend_overview")
        if cached is not None:
            return cached

        # 1. 并行拉取 10 大核心指数 + 7 只风格 ETF 历史 K 线及实时快照（DATA-FIX-02：实时融合当日点位消除跨页不一致与北证50空白）
        index_items = list(CORE_INDICES.items())
        all_spot_syms = [sym for sym, _ in index_items] + [sym for sym, _, _ in STYLE_PROXIES]

        async def _fetch_trend_spots() -> dict[str, Any]:
            try:
                snaps, _ = await self._router.fetch_spot_quotes(all_spot_syms)
                return {q.symbol: q for q in snaps}
            except Exception:  # noqa: BLE001
                return {}

        index_dfs_raw, style_dfs_raw, spot_map = await asyncio.gather(
            asyncio.gather(*[self._load_bars_safe(sym, is_index=True, limit=280) for sym, _ in index_items]),
            asyncio.gather(*[self._load_bars_safe(sym, is_index=False, limit=140) for sym, _, _ in STYLE_PROXIES]),
            _fetch_trend_spots(),
        )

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

        # 3. 计算真实市场宽度（优先扫描 DuckDB 本地湖全量成熟标的，冷启动时自动回退核心代表池）
        mature_syms = self._lake.list_mature_symbols(min_bars=30, limit=5500)
        is_full_sample = len(mature_syms) >= 20
        if is_full_sample:
            batch_map = self._lake.get_daily_bars_batch(mature_syms, limit_per_symbol=260)
            uni_dfs = list(batch_map.values())
            breadth_scope = f"本地数据湖全样本 ({len(uni_dfs)}只)"
        else:
            sample_universe = ACTIVE_UNIVERSE[:24]
            uni_dfs = list(
                await asyncio.gather(
                    *[self._load_bars_safe(sym, is_index=False, limit=260) for sym, _, _ in sample_universe]
                )
            )
            batch_map = {
                sym: df
                for (sym, _, _), df in zip(sample_universe, uni_dfs, strict=False)
                if not df.is_empty()
            }
            breadth_scope = f"代表样本池 ({len([d for d in uni_dfs if not d.is_empty()])}只，执行收盘同步后自动扩展全市场)"
        # W1-11：仅在真实全样本模式且已收盘时才写入 market_breadth_daily，严禁 24 股降级池污染持久化宽度表
        breadth_now, breadth_history = self._compute_market_breadth(
            uni_dfs, persist=is_full_sample and trading_calendar.is_post_close_of_day()
        )
        breadth_now["sample_count"] = len([d for d in uni_dfs if not d.is_empty() and len(d) >= 30])
        breadth_now["scope_label"] = breadth_scope

        # 3a. OPT-24：按行业聚合 30+ 核心行业宽度、成交额拥挤度与相对沪深300的 RRG 四象限轨迹
        industry_rrg = await self.compute_industry_rrg_and_breadth(
            batch_map=batch_map,
            csi300_df=csi300_df,
        )

        # 3b. 并发拉取宏观择时（ERP / 期指基差 / 股债跷跷板）与全市场拥挤度指标（OPT-07/08/10）
        macro_data: dict[str, Any] | None = None
        crowding_data: dict[str, Any] | None = None
        extra_tasks: list[Any] = []
        if self._macro is not None:
            extra_tasks.append(self._macro.get_macro_overview())
        if self._universe is not None:
            extra_tasks.append(self._universe.get_market_breadth_distribution())
        if extra_tasks:
            extra_res = await asyncio.gather(*extra_tasks, return_exceptions=True)
            idx_cursor = 0
            if self._macro is not None:
                r_m = extra_res[idx_cursor]
                macro_data = r_m if isinstance(r_m, dict) else None
                idx_cursor += 1
            if self._universe is not None:
                r_u = extra_res[idx_cursor]
                if isinstance(r_u, dict):
                    crowding_data = {
                        "sample_count": r_u.get("sample_count", 0),
                        "median_pct": r_u.get("median_pct", 0.0),
                        "yellow_white_scissors": r_u.get("yellow_white_scissors"),
                        "crowding": r_u.get("crowding"),
                    }

        # 4. 综合大盘趋势定调
        sh_trend = next((x for x in index_trends if x["symbol"] == "000001.SH"), None)
        leading_style = style_matrix[0]["style"] if style_matrix else "均衡轮动"
        up_idx_count = sum(1 for x in index_trends if x["phase"] in ("上升趋势期", "吸筹筑底期"))
        market_regime = (
            "多头趋势主导"
            if up_idx_count >= max(4, len(index_trends) // 2) and breadth_now["pct_above_ma20"] >= 55.0
            else "结构分化震荡"
            if breadth_now["pct_above_ma20"] >= 35.0
            else "弱势防守磨底"
        )

        hyd = self._lake.get_hydration_stats(min_bars=30)
        cov = max(hyd["covered_count"], hyd["mature_count"], 1)
        result = {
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
        await self._cache.set("phase3:trend_overview", result, ttl_seconds=60.0)
        return result

    async def compute_industry_rrg_and_breadth(
        self,
        batch_map: dict[str, pl.DataFrame] | None = None,
        csi300_df: pl.DataFrame | None = None,
    ) -> list[dict[str, Any]]:
        """计算 30+ 核心行业宽度（站上 MA20 占比）、成交拥挤度与相对沪深300的 RRG 四象限 5 日轨迹（OPT-24）。"""
        import numpy as np

        if batch_map is None:
            mature_syms = self._lake.list_mature_symbols(min_bars=30, limit=5500)
            batch_map = (
                self._lake.get_daily_bars_batch(mature_syms, limit_per_symbol=120)
                if mature_syms
                else {}
            )
        if not batch_map:
            return []

        ind_map: dict[str, str] = {}
        if self._universe is not None:
            try:
                _, ind_map = await self._universe.get_name_and_industry_maps()
            except Exception:  # noqa: BLE001
                ind_map = {}

        if csi300_df is None or csi300_df.is_empty():
            csi300_df = self._lake.get_daily_bars("000300.SH", limit=120, is_index=True)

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

        # 1. 按行业分组收集个股日收益、成交额与最新站上 MA20 状态
        ind_daily_rets: dict[str, dict[str, list[float]]] = {}
        ind_daily_amts: dict[str, dict[str, float]] = {}
        ind_latest_ma20: dict[str, list[bool]] = {}
        ind_stock_counts: dict[str, int] = {}
        mkt_daily_amts: dict[str, float] = {}
        all_dates_set: set[str] = set()

        for sym, df in batch_map.items():
            if df is None or df.is_empty() or len(df) < 20:
                continue
            ind_name = str(ind_map.get(sym) or UNIVERSE_THEME_MAP.get(sym) or "").strip()
            if not ind_name or ind_name in ("A股标的", "活跃标的", "指数/ETF", "未知"):
                continue

            dates_s = [str(x)[:10] for x in df["trade_date"].to_list()[-70:]]
            closes = [float(x or 0.0) for x in df["close"].to_list()[-70:]]
            amts = [float(x or 0.0) for x in df["amount"].to_list()[-70:]]
            if len(closes) < 20 or closes[-1] <= 0:
                continue

            ma20_now = sum(closes[-20:]) / 20.0
            ind_latest_ma20.setdefault(ind_name, []).append(closes[-1] >= ma20_now)
            ind_stock_counts[ind_name] = ind_stock_counts.get(ind_name, 0) + 1

            rets_bucket = ind_daily_rets.setdefault(ind_name, {})
            amts_bucket = ind_daily_amts.setdefault(ind_name, {})
            for i in range(1, len(closes)):
                d_str = dates_s[i]
                prev_c = closes[i - 1]
                cur_c = closes[i]
                if prev_c <= 0 or cur_c <= 0:
                    continue
                ret = (cur_c - prev_c) / prev_c
                if abs(ret) > 0.35:
                    continue
                all_dates_set.add(d_str)
                rets_bucket.setdefault(d_str, []).append(ret)
                a_v = max(0.0, amts[i])
                amts_bucket[d_str] = amts_bucket.get(d_str, 0.0) + a_v
                mkt_daily_amts[d_str] = mkt_daily_amts.get(d_str, 0.0) + a_v

        # 过滤孤立尾部日期（防止个别标的比全市场多 1 个交易日导致其余行业末日成交占比掉成 0.00%）
        date_ind_coverage: dict[str, int] = {}
        for amts_bucket in ind_daily_amts.values():
            for d_s, a_v in amts_bucket.items():
                if a_v > 0:
                    date_ind_coverage[d_s] = date_ind_coverage.get(d_s, 0) + 1
        min_ind_cov = max(1, int(len(ind_daily_amts) * 0.4))
        common_dates = sorted(
            d for d in all_dates_set if date_ind_coverage.get(d, 0) >= min_ind_cov
        )
        sorted_dates = (common_dates or sorted(all_dates_set))[-65:]
        if len(sorted_dates) < 10:
            return []

        # 若无沪深300基准（如纯离线单测夹具），使用全样本等权市场指数作为相对强弱基准
        bench_series = np.ones(len(sorted_dates), dtype=np.float64)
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
            # 用全行业日均收益合成等权大盘基准
            for idx, d in enumerate(sorted_dates):
                day_all_rets: list[float] = []
                for bkt in ind_daily_rets.values():
                    if d in bkt:
                        day_all_rets.extend(bkt[d])
                mean_r = float(np.mean(day_all_rets)) if day_all_rets else 0.0
                bench_series[idx] = (bench_series[idx - 1] if idx > 0 else 1.0) * (1.0 + mean_r)

        def _ema(arr: np.ndarray, span: int) -> np.ndarray:
            alpha = 2.0 / (span + 1.0)
            out_arr = np.empty_like(arr, dtype=np.float64)
            out_arr[0] = arr[0]
            for k in range(1, len(arr)):
                out_arr[k] = alpha * arr[k] + (1.0 - alpha) * out_arr[k - 1]
            return out_arr

        def _quadrant(ratio_v: float, mom_v: float) -> str:
            if ratio_v >= 100.0 and mom_v >= 100.0:
                return "Leading"
            if ratio_v >= 100.0 and mom_v < 100.0:
                return "Weakening"
            if ratio_v < 100.0 and mom_v < 100.0:
                return "Lagging"
            return "Improving"

        min_members = 2 if len(ind_stock_counts) >= 15 else 1
        rows: list[dict[str, Any]] = []

        for ind_name, cnt in ind_stock_counts.items():
            if cnt < min_members:
                continue
            rets_bucket = ind_daily_rets.get(ind_name) or {}
            amts_bucket = ind_daily_amts.get(ind_name) or {}

            # 合成行业等权净值曲线与成交额占比曲线
            ind_nav = np.ones(len(sorted_dates), dtype=np.float64)
            shares = np.zeros(len(sorted_dates), dtype=np.float64)
            for idx, d in enumerate(sorted_dates):
                r_list = rets_bucket.get(d)
                day_r = float(np.mean(r_list)) if r_list else 0.0
                ind_nav[idx] = (ind_nav[idx - 1] if idx > 0 else 1.0) * (1.0 + day_r)
                m_amt = mkt_daily_amts.get(d, 0.0)
                shares[idx] = (amts_bucket.get(d, 0.0) / m_amt * 100.0) if m_amt > 0 else 0.0

            # 相对强弱 RS(t) = ind_nav / bench_series
            rs_raw = ind_nav / np.maximum(bench_series, 1e-6)
            ema_fast = _ema(rs_raw, 8)
            ema_slow = _ema(rs_raw, 24)
            rs_rel = ema_fast / np.maximum(ema_slow, 1e-6)

            # 滚动标准化到中心 100（保留近 5 日轨迹）
            win_len = min(30, len(rs_rel))
            mean_rel = float(np.mean(rs_rel[-win_len:]))
            std_rel = float(np.std(rs_rel[-win_len:]))
            # 结合绝对相对强弱偏移避免行业整体偏移归零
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
            cur_quad = _quadrant(cur_ratio, cur_mom)
            prev_quads = [_quadrant(pt["rs_ratio"], pt["rs_momentum"]) for pt in trail[:-1]]
            is_entering_leading = cur_quad == "Leading" and ("Improving" in prev_quads)

            # 行业宽度（站上 MA20 占比）与近 60 日成交拥挤度分位
            ma_flags = ind_latest_ma20.get(ind_name) or []
            pct_above_ma20 = round(sum(1 for f in ma_flags if f) / len(ma_flags) * 100.0, 1) if ma_flags else 0.0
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
        """对指定 A 股或场内 ETF 执行左侧安全边际 vs 右侧趋势动量双视角深度评测。"""
        sym_info = normalize_symbol(raw_symbol)
        symbol = sym_info.standard
        is_idx = sym_info.is_index
        is_etf = sym_info.board == MarketBoard.ETF

        df, csi300_df, quotes_tuple = await asyncio.gather(
            self._load_bars_safe(symbol, is_index=is_idx, limit=260),
            self._load_bars_safe("000300.SH", is_index=True, limit=90),
            self._router.fetch_spot_quotes([symbol]),
        )
        quotes, source = quotes_tuple
        spot = quotes[0] if quotes else None
        raw_spot_name = (spot.name or "").strip() if spot else ""
        # 若上游行情源（如扶摇精简快照）未返回中文简称或仅返回纯数字代码，自动回退中文名称映射表
        if not raw_spot_name or raw_spot_name.isdigit():
            name = UNIVERSE_NAME_MAP.get(symbol) or CORE_INDICES.get(symbol) or symbol
        else:
            name = raw_spot_name
        theme = UNIVERSE_THEME_MAP.get(symbol, "指数/ETF" if (is_idx or is_etf) else "A股标的")

        if spot and spot.price > 0 and hasattr(self._market_sync, "fuse_live_quote_into_df"):
            df = self._market_sync.fuse_live_quote_into_df(
                df, spot, is_index=is_idx, persist_post_market=False
            )

        if df.is_empty() or len(df) < 25:
            raise ValueError(f"标的 {symbol} 可用历史 K 线不足（需至少 25 根），暂无法执行左右侧分析")

        tech = self._technical.analyze(df)
        ind = tech["indicators"]

        def _last_val(key: str, default: float) -> float:
            arr = ind.get(key) or []
            for v in reversed(arr):
                if v is not None:
                    return float(v)
            return default

        closes = [float(x) for x in df["close"].to_list()]
        vols = [float(x) for x in df["volume"].to_list()]
        highs = [float(x) for x in df["high"].to_list()]
        lows = [float(x) for x in df["low"].to_list()]

        close = spot.price if (spot and spot.price > 0) else closes[-1]
        ma5 = _last_val("ma5", close)
        ma10 = _last_val("ma10", close)
        ma20 = _last_val("ma20", close)
        ma60 = _last_val("ma60", close)
        ma120 = _last_val("ma120", ma60)
        # FIX-08：使用真实 RSI(14) 而非借用 RSI(12)
        import numpy as np

        rsi14_series = self._technical._calc_rsi(np.asarray(closes, dtype=np.float64), 14)
        valid_rsi14 = [float(v) for v in rsi14_series if not np.isnan(v)]
        rsi14 = valid_rsi14[-1] if valid_rsi14 else _last_val("rsi12", 50.0)
        bias20 = _last_val("bias20", 0.0)
        atr14 = _last_val("atr14", close * 0.025)
        macd_dif = _last_val("macd_dif", 0.0)
        macd_dea = _last_val("macd_dea", 0.0)
        macd_hist = _last_val("macd_hist", 0.0)

        # 基础区间统计
        win60_high = max(highs[-60:]) if len(highs) >= 60 else max(highs)
        win60_low = min(lows[-60:]) if len(lows) >= 60 else min(lows)
        win20_high = max(highs[-20:]) if len(highs) >= 20 else max(highs)
        win20_low = min(lows[-20:]) if len(lows) >= 20 else min(lows)

        drawdown_60d = round((close - win60_high) / win60_high * 100.0, 2) if win60_high > 0 else 0.0
        ret_5d = round((close / closes[-6] - 1.0) * 100.0, 2) if len(closes) >= 6 and closes[-6] > 0 else 0.0
        ret_20d = round((close / closes[-21] - 1.0) * 100.0, 2) if len(closes) >= 21 and closes[-21] > 0 else 0.0

        # 相对强弱（对比沪深300 20日超额收益）
        bench_ret20 = 0.0
        if not csi300_df.is_empty() and len(csi300_df) >= 21:
            b_closes = [float(x) for x in csi300_df["close"].to_list()]
            if b_closes[-21] > 0:
                bench_ret20 = (b_closes[-1] / b_closes[-21] - 1.0) * 100.0
        rel_strength_20d = round(ret_20d - bench_ret20, 2)

        # 量能结构：盘中连续竞价按已交易分钟数线性折算全日预计量，与历史 20 日均量同量纲对比
        hist_vols_20 = vols[:-1][-20:] if len(vols) > 1 else vols[-20:]
        vol_ma20 = sum(hist_vols_20) / max(1, len(hist_vols_20))
        vol_ma5 = sum(vols[-5:]) / max(1, len(vols[-5:]))
        elapsed_min = trading_calendar.elapsed_trading_minutes()
        proj_today_vol = (
            vols[-1] * (240.0 / max(5, elapsed_min))
            if 0 < elapsed_min < 240 and spot is not None and spot.volume > 0
            else vols[-1]
        )
        vol_ratio_today = round(proj_today_vol / vol_ma20, 2) if vol_ma20 > 0 else 1.0
        vol_shrink_ratio = round(vol_ma5 / vol_ma20, 2) if vol_ma20 > 0 else 1.0

        # MA20 斜率（近5日变化%）
        ma20_series = ind.get("ma20", [])
        ma20_prev5 = next((float(x) for x in reversed(ma20_series[:-5]) if x is not None), ma20)
        ma20_slope_pct = round((ma20 - ma20_prev5) / ma20_prev5 * 100.0, 2) if ma20_prev5 else 0.0

        # ---------------------------------------------------------------------
        # 1. 左侧交易视角评估（安全边际 + 缩量企稳 + 防接飞刀熔断）
        # ---------------------------------------------------------------------
        left_factors: list[dict[str, Any]] = []

        # 因子 A：回撤深度（60日回撤 15%~35% 具备较好赔率，过小无安全边际）
        dd_abs = abs(drawdown_60d)
        f_drawdown = min(100.0, max(10.0, dd_abs * 3.4)) if drawdown_60d < 0 else 12.0
        left_factors.append(
            {
                "name": "60日回撤安全边际",
                "value": f"{drawdown_60d:.2f}%",
                "score": round(f_drawdown, 1),
                "status": "达标" if dd_abs >= 12.0 else "偏浅",
            }
        )

        # 因子 B：超跌指标（RSI14 < 40 & BIAS20 < -4%）
        f_oversold = max(0.0, min(100.0, (62.0 - rsi14) * 2.2 + max(0.0, -bias20) * 4.0))
        left_factors.append(
            {
                "name": "超跌偏离 (RSI/BIAS20)",
                "value": f"RSI {rsi14:.1f} / BIAS {bias20:+.1f}%",
                "score": round(f_oversold, 1),
                "status": "超跌区" if rsi14 < 40 or bias20 < -5 else "中性",
            }
        )

        # 因子 C：地量缩量企稳特征（5日均量低于20日均量 0.85 倍视为抛压衰竭）
        f_shrink = max(10.0, min(100.0, (1.35 - vol_shrink_ratio) * 115.0))
        left_factors.append(
            {
                "name": "抛压衰竭 (缩量比)",
                "value": f"5日/20日均量 {vol_shrink_ratio:.2f}x",
                "score": round(f_shrink, 1),
                "status": "地量企稳" if vol_shrink_ratio <= 0.85 else "放量博弈",
            }
        )

        # 因子 D：距 60 日低点支撑距离
        dist_sup_pct = round((close - win60_low) / close * 100.0, 2) if close > 0 else 0.0
        f_support = max(10.0, min(100.0, 100.0 - dist_sup_pct * 4.5))
        left_factors.append(
            {
                "name": "关键支撑位贴近度",
                "value": f"距60日低点 +{dist_sup_pct:.1f}%",
                "score": round(f_support, 1),
                "status": "贴近支撑" if dist_sup_pct <= 6.0 else "远离支撑",
            }
        )

        # OPT-15：基本面估值与巨潮正式公告排雷扫描
        risk_radar: dict[str, Any] | None = None
        if self._risk is not None:
            try:
                risk_radar = await self._risk.scan_stock_risk(symbol, spot=spot)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"左右侧排雷雷达扫描跳过 [{symbol}]: {exc}")

        val_pe = spot.pe_ttm if (spot and spot.pe_ttm is not None) else (
            (risk_radar or {}).get("valuation", {}).get("pe_ttm")
        )
        val_pb = spot.pb if (spot and spot.pb is not None) else (
            (risk_radar or {}).get("valuation", {}).get("pb")
        )
        val_score = 55.0
        if val_pe is not None or val_pb is not None:
            pe_str = f"PE {val_pe:.1f}" if val_pe is not None else "PE —"
            pb_str = f"PB {val_pb:.2f}" if val_pb is not None else "PB —"
            val_pct_info: dict[str, Any] = {}
            if self._lake is not None and not is_idx and not is_etf:
                try:
                    val_pct_info = self._lake.get_valuation_percentile(
                        symbol, current_pe=val_pe, current_pb=val_pb, lookback_days=1250
                    )
                except Exception:  # noqa: BLE001
                    val_pct_info = {}

            pe_pct = val_pct_info.get("pe_percentile")
            pb_pct = val_pct_info.get("pb_percentile")
            pct_list = [x for x in (pe_pct, pb_pct) if x is not None]

            if val_pe is not None and val_pe < 0:
                val_score = 20.0
                val_status = "亏损警示"
                val_display = f"{pe_str} / {pb_str}"
            elif pct_list:
                # 优先按近 5 年历史估值分位打分（消除银行与科技股静态 PE 阈值一刀切偏差）
                avg_pct = sum(pct_list) / len(pct_list)
                val_score = round(max(15.0, min(95.0, 100.0 - avg_pct * 0.85)), 1)
                val_status = (
                    "历史低估安全垫"
                    if avg_pct <= 25.0
                    else ("历史高位估值" if avg_pct >= 80.0 else "历史中性分位")
                )
                pct_note = f"历史分位 {avg_pct:.0f}%({val_pct_info.get('sample_days', 0)}日)"
                val_display = f"{pe_str} / {pb_str} · {pct_note}"
            else:
                if val_pe is not None and 0 < val_pe <= 22.0:
                    val_score = 86.0 if (val_pb is not None and 0 < val_pb <= 1.8) else 80.0
                elif val_pb is not None and 0 < val_pb <= 1.2:
                    val_score = 76.0
                else:
                    val_score = 55.0
                val_status = "低估安全垫(绝对)" if val_score >= 75 else "常规估值(绝对)"
                val_display = f"{pe_str} / {pb_str}"

            left_factors.append(
                {
                    "name": "基本面估值水位",
                    "value": val_display,
                    "score": val_score,
                    "status": val_status,
                }
            )

        # 【防接飞刀硬熔断规则（量价急跌 + 均线空头加速 + OPT-15 基本面/公告红灯一票否决）】
        knife_reasons: list[str] = []
        has_regulatory_block = (risk_radar or {}).get("risk_level") == "red"
        if has_regulatory_block:
            for rf in ((risk_radar or {}).get("red_flags") or ["近期有高风险警示"])[:2]:
                knife_reasons.append(f"公告/基本面红灯熔断：{rf}")
        if ret_5d <= -8.5 and vol_ratio_today >= 1.15:
            knife_reasons.append(f"近5日急跌 {ret_5d:.1f}% 且今日放量（{vol_ratio_today:.2f}x），恐慌盘尚未出清")
        if ma20_slope_pct <= -2.2 and close < ma5 < ma10 < ma20:
            knife_reasons.append(f"均线空头加速发散（MA20五日斜率 {ma20_slope_pct:.2f}%）")
        if rsi14 < 26 and close < lows[-2]:
            knife_reasons.append("日线仍在不断创新低，尚未出现止跌阳线或底背离确认")

        knife_risk = len(knife_reasons) > 0
        # FIX-08：将基本面估值安全垫 val_score (18%) 正式纳入左侧综合加权公式
        raw_left = (
            f_drawdown * 0.24
            + f_oversold * 0.20
            + f_shrink * 0.18
            + f_support * 0.20
            + val_score * 0.18
        )
        left_score = round(min(42.0, raw_left) if knife_risk else max(5.0, min(96.0, raw_left)), 1)

        if knife_risk:
            left_action = "触发防接飞刀熔断：严禁急跌放量阶段盲目抄底，等待缩量横盘 3 日或放量止跌底分型确认。"
            safety_level = "高风险（熔断拦截）"
        elif left_score >= 68.0:
            left_action = f"左侧赔率进入关注区：可在 {win60_low:.2f} ~ {win20_low:.2f} 支撑带分 3 批网格潜伏，跌破 {win60_low * 0.96:.2f} 无条件止损。"
            safety_level = "较高安全边际"
        elif left_score >= 48.0:
            left_action = "安全边际中等，建议小仓位观察回踩关键均线承接，不急于重仓左侧抄底。"
            safety_level = "中等安全边际"
        else:
            left_action = "当前价格未进入左侧深跌价值区，不具备高赔率左侧潜伏条件。"
            safety_level = "偏低（非左侧区）"

        # ---------------------------------------------------------------------
        # 2. 右侧交易视角评估（均线多头 + 突破 + RPS相对强弱 + ATR风控）
        # ---------------------------------------------------------------------
        right_factors: list[dict[str, Any]] = []

        # 因子 A：均线多头排列结构
        ma_pts = 0
        if close > ma5:
            ma_pts += 20
        if ma5 > ma10:
            ma_pts += 20
        if ma10 > ma20:
            ma_pts += 25
        if close > ma60:
            ma_pts += 20
        if ma20 > ma60:
            ma_pts += 15
        right_factors.append(
            {
                "name": "均线多头排列",
                "value": f"MA5 {ma5:.2f} / MA20 {ma20:.2f} / MA60 {ma60:.2f}",
                "score": float(ma_pts),
                "status": "多头排列" if ma_pts >= 80 else ("震荡缠绕" if ma_pts >= 45 else "空头压制"),
            }
        )

        # 因子 B：趋势动量（MACD 零轴上方与红柱扩张）
        f_macd = 30.0
        if macd_dif > 0 and macd_dea > 0:
            f_macd += 35.0
        elif macd_dif > macd_dea:
            f_macd += 20.0
        if macd_hist > 0:
            f_macd += 25.0
        if macd_dif < 0 and macd_hist < 0:
            f_macd = 18.0
        f_macd = min(100.0, f_macd)
        right_factors.append(
            {
                "name": "MACD 趋势动量",
                "value": f"DIF {macd_dif:.3f} / 柱 {macd_hist:+.3f}",
                "score": round(f_macd, 1),
                "status": "零轴多头" if macd_dif > 0 and macd_hist >= 0 else ("金叉修复" if macd_hist > 0 else "空头弱势"),
            }
        )

        # 因子 C：20日超额相对强弱（RPS 代理）
        f_rps = max(10.0, min(100.0, 50.0 + rel_strength_20d * 3.8))
        right_factors.append(
            {
                "name": "相对大盘强弱 (vs 沪深300)",
                "value": f"20日超额 {rel_strength_20d:+.2f}%",
                "score": round(f_rps, 1),
                "status": "领涨主线" if rel_strength_20d >= 4.0 else ("同步大盘" if rel_strength_20d >= -3.0 else "跑输大盘"),
            }
        )

        # 因子 D：关键阻力突破与量能确认
        dist_break_pct = round((close - win20_high) / win20_high * 100.0, 2) if win20_high > 0 else 0.0
        f_break = max(12.0, min(100.0, 88.0 + dist_break_pct * 4.5 + (12.0 if vol_ratio_today >= 1.2 and close > ma20 else 0.0)))
        right_factors.append(
            {
                "name": "20日平台突破确认",
                "value": f"距20日高点 {dist_break_pct:+.1f}% · 量比 {vol_ratio_today:.2f}x",
                "score": round(f_break, 1),
                "status": "逼近/突破" if dist_break_pct >= -3.0 else "箱体下方",
            }
        )

        right_score = round(
            max(5.0, min(98.0, ma_pts * 0.32 + f_macd * 0.24 + f_rps * 0.24 + f_break * 0.20)), 1
        )

        # 基于 ATR14 自动测算右侧止损、目标位与盈亏比
        stop_loss = round(max(win20_low * 0.99, close - 2.0 * atr14), 3 if is_etf else 2)
        if stop_loss >= close:
            stop_loss = round(close * 0.94, 3 if is_etf else 2)
        target_price = round(max(win60_high * 1.05, close + 3.2 * atr14), 3 if is_etf else 2)
        risk = max(0.001, close - stop_loss)
        reward = max(0.0, target_price - close)
        rr_ratio = round(reward / risk, 2)

        if has_regulatory_block:
            trend_stage = "公告/基本面红灯"
            right_action = "风险红灯优先，技术分数只描述趋势，不代表满足右侧开仓条件。"
        elif right_score >= 72.0:
            trend_stage = "右侧多头主升"
            right_action = f"右侧趋势确立：顺势依托 MA10({ma10:.2f})/MA20({ma20:.2f}) 持有或回踩低吸，硬止损设于 {stop_loss:.2f}（盈亏比 {rr_ratio}:1）。"
        elif right_score >= 52.0:
            trend_stage = "右侧蓄势待突破"
            right_action = f"趋势处于修复蓄势期，等待放量有效站稳 20 日高点 {win20_high:.2f} 后确认右侧加仓信号。"
        else:
            trend_stage = "空头/弱势结构"
            right_action = "尚未形成均线多头与动量共振，不满足右侧顺势交易入场标准。"

        # ---------------------------------------------------------------------
        # 3. 双视角综合结论与 6 维雷达对照数据
        # ---------------------------------------------------------------------
        if knife_risk:
            verdict = "红灯风险回避" if has_regulatory_block else "防飞刀观望期"
            verdict_detail = "已触发风险熔断，左右侧均不满足开仓条件。"
        elif right_score >= 70.0 and left_score < 55.0:
            verdict = "右侧趋势优选"
            verdict_detail = "量价与均线处于多头右侧通道，宜遵循趋势跟踪与移动止损纪律，不猜顶。"
        elif left_score >= 65.0 and not knife_risk and right_score < 55.0:
            verdict = "左侧高赔率潜伏"
            verdict_detail = "回撤与超跌安全边际显现且抛压趋缓，适合分批低吸潜伏，静待右侧放量拐点。"
        elif right_score >= 58.0 and left_score >= 55.0 and not knife_risk:
            verdict = "左右侧共振切换点"
            verdict_detail = "刚走出底部缩量区并初步确立多头拐点，赔率与胜率兼具，重点跟踪量能持续性。"
        else:
            verdict = "中性震荡观察"
            verdict_detail = "价格处于箱体中枢区间，上方有阻、下方安全边际一般，建议等待方向选择。"

        radar = [
            {"axis": "回撤安全边际", "value": round(f_drawdown, 1), "side": "left"},
            {"axis": "超跌偏离度", "value": round(f_oversold, 1), "side": "left"},
            {"axis": "缩量企稳度", "value": round(f_shrink, 1), "side": "left"},
            {"axis": "均线多头度", "value": float(ma_pts), "side": "right"},
            {"axis": "动量强弱(RPS)", "value": round(f_rps, 1), "side": "right"},
            {"axis": "平台突破确认", "value": round(f_break, 1), "side": "right"},
        ]

        # OPT-19：默认按 50 万参考本金与 1.5% 单笔风控预算生成「以损定仓」测算预览
        position_sizing: dict[str, Any] | None = None
        if not knife_risk and not is_idx and close > 0 and 0 < stop_loss < close:
            try:
                position_sizing = RiskRadarEngine.calculate_position_size(
                    capital=500_000.0,
                    risk_pct=1.5,
                    raw_symbol=symbol,
                    entry_price=close,
                    stop_loss_price=stop_loss,
                    target_price=target_price,
                )
            except Exception:  # noqa: BLE001
                position_sizing = None

        order_book: dict[str, Any] | None = None
        if spot and (spot.bids or spot.asks):
            order_book = {
                "bids": [{"price": lv.price, "volume_lots": lv.volume_lots} for lv in spot.bids],
                "asks": [{"price": lv.price, "volume_lots": lv.volume_lots} for lv in spot.asks],
                "committee_ratio": spot.committee_ratio,
                "outer_vol": spot.outer_vol,
                "inner_vol": spot.inner_vol,
            }

        quote_ts = getattr(spot, "exchange_timestamp", None) if spot and spot.price > 0 else None
        if quote_ts is not None and quote_ts.tzinfo is None:
            quote_ts = None
        has_live_price = bool(spot and spot.price > 0)
        bar_date = str(df["trade_date"][-1])[:10] if "trade_date" in df.columns else None
        return {
            "symbol": symbol,
            "name": name,
            "theme": theme,
            "source": (spot.source or source) if has_live_price else "local_daily_bars",
            "price_session": (quote_ts.astimezone(CN_TZ).date().isoformat() if quote_ts else None) if has_live_price else bar_date,
            "price_timestamp": quote_ts.isoformat() if quote_ts else None,
            "price_basis": "raw_quote" if has_live_price and quote_ts else ("unknown" if has_live_price else "qfq_close"),
            "price": close,
            "pct_chg": spot.pct_chg if spot else (round((closes[-1] / closes[-2] - 1.0) * 100.0, 2) if len(closes) >= 2 and closes[-2] > 0 else 0.0),
            "verdict": verdict,
            "verdict_detail": verdict_detail,
            "left_side": {
                "score": left_score,
                "safety_level": safety_level,
                "knife_risk_triggered": knife_risk,
                "knife_warnings": knife_reasons,
                "key_support": round(win60_low, 3 if is_etf else 2),
                "action_plan": left_action,
                "factors": left_factors,
            },
            "right_side": {
                "score": right_score,
                "trend_stage": trend_stage,
                "breakout_level": round(win20_high, 3 if is_etf else 2),
                "atr14": round(atr14, 3),
                "stop_loss_price": stop_loss,
                "target_price": target_price,
                "risk_reward_ratio": rr_ratio,
                "action_plan": right_action,
                "factors": right_factors,
            },
            "metrics": {
                "ma5": round(ma5, 3 if is_etf else 2),
                "ma20": round(ma20, 3 if is_etf else 2),
                "ma60": round(ma60, 3 if is_etf else 2),
                "ma120": round(ma120, 3 if is_etf else 2),
                "rsi14": round(rsi14, 1),
                "bias20": round(bias20, 2),
                "ret_5d": ret_5d,
                "ret_20d": ret_20d,
                "drawdown_60d": drawdown_60d,
                "rel_strength_20d": rel_strength_20d,
            },
            "radar": radar,
            "risk_radar": risk_radar,
            "position_sizing": position_sizing,
            "order_book": order_book,
        }

    # =========================================================================
    # 内部数据加载与指标核算辅助
    # =========================================================================
    async def _load_bars_safe(self, symbol: str, is_index: bool, limit: int = 260) -> pl.DataFrame:
        """优先命中 DuckDB 本地数据湖，不足时通过 MarketSync 自动增量补齐（单标的 8 秒超时保护）。"""
        try:
            df, _ = await asyncio.wait_for(
                self._market_sync.ensure_daily_bars(
                    symbol=symbol,
                    lookback_days=max(400, int(limit * 1.7)),
                    limit=limit,
                    adjust="qfq",
                ),
                timeout=8.0,
            )
            return df
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"加载 {symbol} 历史日线失败: {exc}")
            return self._lake.get_daily_bars(symbol, limit=limit, is_index=is_index)

    @staticmethod
    def _classify_index_trend(symbol: str, name: str, df: pl.DataFrame) -> dict[str, Any]:
        """根据 MA20/60/120/250 排列与斜率判定指数所处趋势周期阶段。"""
        if df.is_empty() or len(df) < 20:
            return {
                "symbol": symbol,
                "name": name,
                "close": 0.0,
                "pct_chg": 0.0,
                "ret_5d": 0.0,
                "ret_20d": 0.0,
                "ma20": 0.0,
                "ma60": 0.0,
                "ma120": 0.0,
                "ma250": 0.0,
                "above_ma20": False,
                "above_ma60": False,
                "above_ma250": False,
                "phase": "数据同步中",
                "bias20": 0.0,
            }

        closes = [float(x) for x in df["close"].to_list()]
        close = closes[-1]
        prev = closes[-2] if len(closes) >= 2 else close
        pct = round((close - prev) / prev * 100.0, 2) if prev > 0 else 0.0
        ret_5d = round((close / closes[-6] - 1.0) * 100.0, 2) if len(closes) >= 6 else 0.0
        ret_20d = round((close / closes[-21] - 1.0) * 100.0, 2) if len(closes) >= 21 else 0.0

        def _sma(n: int) -> float:
            seg = closes[-n:] if len(closes) >= n else closes
            return round(sum(seg) / len(seg), 2)

        ma20, ma60, ma120, ma250 = _sma(20), _sma(60), _sma(120), _sma(250)
        bias20 = round((close - ma20) / ma20 * 100.0, 2) if ma20 > 0 else 0.0

        if close > ma20 > ma60 and ret_20d > 1.5:
            phase = "高位派发期" if bias20 >= 6.5 else "上升趋势期"
        elif close < ma20 < ma60 and ret_20d < -2.0:
            phase = "吸筹筑底期" if bias20 <= -5.5 and ret_5d > -1.0 else "下跌趋势期"
        elif close >= ma60 and close < ma20:
            phase = "高位派发期" if ret_20d < -3.0 else "震荡整理期"
        elif close >= ma20 and ma20 <= ma60:
            phase = "吸筹筑底期"
        else:
            phase = "震荡整理期"

        return {
            "symbol": symbol,
            "name": name,
            "close": round(close, 2),
            "pct_chg": pct,
            "ret_5d": ret_5d,
            "ret_20d": ret_20d,
            "ma20": ma20,
            "ma60": ma60,
            "ma120": ma120,
            "ma250": ma250,
            "above_ma20": close >= ma20,
            "above_ma60": close >= ma60,
            "above_ma250": close >= ma250,
            "phase": phase,
            "bias20": bias20,
        }

    @staticmethod
    def _calc_style_metrics(
        symbol: str, style: str, name: str, df: pl.DataFrame, benchmark_ret20: float
    ) -> dict[str, Any]:
        """计算单一风格代理 ETF 的多周期收益与相对强弱。"""
        if df.is_empty() or len(df) < 6:
            return {
                "symbol": symbol,
                "style": style,
                "name": name,
                "price": 0.0,
                "ret_5d": 0.0,
                "ret_20d": 0.0,
                "ret_60d": 0.0,
                "rel_vs_hs300_20d": 0.0,
                "momentum_tag": "数据不足",
            }
        closes = [float(x) for x in df["close"].to_list()]
        c = closes[-1]
        r5 = round((c / closes[-6] - 1.0) * 100.0, 2) if len(closes) >= 6 else 0.0
        r20 = round((c / closes[-21] - 1.0) * 100.0, 2) if len(closes) >= 21 else 0.0
        r60 = round((c / closes[-61] - 1.0) * 100.0, 2) if len(closes) >= 61 else r20
        rel = round(r20 - benchmark_ret20, 2)
        tag = (
            "领涨主线"
            if r20 > 2.0 and r5 > 0
            else "短线轮动走强"
            if r5 >= 1.5
            else "相对防御"
            if rel >= 0
            else "弱势跑输"
        )
        return {
            "symbol": symbol,
            "style": style,
            "name": name,
            "price": round(c, 3),
            "ret_5d": r5,
            "ret_20d": r20,
            "ret_60d": r60,
            "rel_vs_hs300_20d": rel,
            "momentum_tag": tag,
        }

    def _compute_market_breadth(
        self,
        uni_dfs: list[pl.DataFrame],
        *,
        persist: bool = False,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """基于历史日线精确计算站上 MA20/60/120/250 占比与近 30 日宽度演进（W1-11 分周期门槛分母）。"""
        valid_dfs = [d for d in uni_dfs if not d.is_empty() and len(d) >= 30]
        if not valid_dfs:
            fallback = {
                "trade_date": trading_calendar.last_trading_day().isoformat(),
                "pct_above_ma20": 50.0,
                "pct_above_ma60": 50.0,
                "pct_above_ma120": 50.0,
                "pct_above_ma250": 50.0,
                "nh_count": 0,
                "nl_count": 0,
                "nh_nl_diff": 0,
                "regime": "中性均衡",
            }
            return fallback, [fallback]

        # 收集最近 30 个交易日截面
        date_sets = [set(d["trade_date"].to_list()[-30:]) for d in valid_dfs]
        all_dates = sorted(set().union(*date_sets))[-30:]

        # 预计算每只标的每日 MA 与 20 日高低点标志（各均线仅在历史 K 线满足对应窗口门槛时才纳入分母）
        per_stock_maps: list[
            dict[Any, tuple[bool | None, bool | None, bool | None, bool | None, bool, bool]]
        ] = []
        for df in valid_dfs:
            d_dates = df["trade_date"].to_list()
            closes = [float(x) for x in df["close"].to_list()]
            highs = [float(x) for x in df["high"].to_list()]
            lows = [float(x) for x in df["low"].to_list()]
            smap: dict[Any, tuple[bool | None, bool | None, bool | None, bool | None, bool, bool]] = {}
            n = len(closes)
            for idx in range(max(0, n - 35), n):
                c = closes[idx]
                bars_so_far = idx + 1
                w20 = closes[max(0, idx - 19) : idx + 1]
                above20 = (c >= (sum(w20) / len(w20))) if bars_so_far >= 15 else None
                if bars_so_far >= 50:
                    w60 = closes[max(0, idx - 59) : idx + 1]
                    above60: bool | None = c >= (sum(w60) / len(w60))
                else:
                    above60 = None
                if bars_so_far >= 100:
                    w120 = closes[max(0, idx - 119) : idx + 1]
                    above120: bool | None = c >= (sum(w120) / len(w120))
                else:
                    above120 = None
                if bars_so_far >= 200:
                    w250 = closes[max(0, idx - 249) : idx + 1]
                    above250: bool | None = c >= (sum(w250) / len(w250))
                else:
                    above250 = None
                w_high = max(highs[max(0, idx - 19) : idx + 1])
                w_low = min(lows[max(0, idx - 19) : idx + 1])
                is_nh = highs[idx] >= w_high * 0.995
                is_nl = lows[idx] <= w_low * 1.005
                smap[d_dates[idx]] = (above20, above60, above120, above250, is_nh, is_nl)
            per_stock_maps.append(smap)

        rows: list[dict[str, Any]] = []
        min_coverage = max(1, len(valid_dfs) // 2)
        for dt in all_dates:
            total = 0
            n20 = n60 = n120 = n250 = 0
            a20 = a60 = a120 = a250 = nh = nl = 0
            for smap in per_stock_maps:
                hit = smap.get(dt)
                if hit is None:
                    continue
                total += 1
                if hit[0] is not None:
                    n20 += 1
                    if hit[0]:
                        a20 += 1
                if hit[1] is not None:
                    n60 += 1
                    if hit[1]:
                        a60 += 1
                if hit[2] is not None:
                    n120 += 1
                    if hit[2]:
                        a120 += 1
                if hit[3] is not None:
                    n250 += 1
                    if hit[3]:
                        a250 += 1
                if hit[4]:
                    nh += 1
                if hit[5]:
                    nl += 1
            if total < min_coverage:
                continue
            p20 = round(a20 / n20 * 100.0, 1) if n20 > 0 else None
            p60 = round(a60 / n60 * 100.0, 1) if n60 > 0 else None
            p120 = round(a120 / n120 * 100.0, 1) if n120 > 0 else None
            p250 = round(a250 / n250 * 100.0, 1) if n250 > 0 else None
            regime = (
                "分化整固"
                if p20 is None
                else "宽度过热警戒"
                if p20 >= 82.0
                else "健康多头宽度"
                if p20 >= 55.0
                else "宽度冰点机会区"
                if p20 <= 22.0
                else "分化整固"
            )
            rows.append(
                {
                    "trade_date": dt if isinstance(dt, date) else date.fromisoformat(str(dt)),
                    "pct_above_ma20": p20,
                    "pct_above_ma60": p60,
                    "pct_above_ma120": p120,
                    "pct_above_ma250": p250,
                    "nh_count": nh,
                    "nl_count": nl,
                    "nh_nl_diff": nh - nl,
                    "regime": regime,
                }
            )

        if persist and rows:
            persistable_rows = [
                r
                for r in rows
                if r["pct_above_ma20"] is not None
                and r["pct_above_ma60"] is not None
                and r["pct_above_ma120"] is not None
                and r["pct_above_ma250"] is not None
            ]
            if persistable_rows:
                self._lake.upsert_market_breadth(persistable_rows)

        computed_history = [
            {**r, "trade_date": r["trade_date"].isoformat()} for r in rows
        ]
        if persist and rows:
            lake_history = self._lake.get_market_breadth_history(limit=30)
            history = lake_history if lake_history else computed_history
        else:
            history = computed_history if computed_history else self._lake.get_market_breadth_history(limit=30)
        latest = history[-1] if history else {
            "trade_date": (date.today() - timedelta(days=1)).isoformat(),
            "pct_above_ma20": 50.0,
            "pct_above_ma60": 50.0,
            "pct_above_ma120": 50.0,
            "pct_above_ma250": 50.0,
            "nh_count": 0,
            "nl_count": 0,
            "nh_nl_diff": 0,
            "regime": "分化整固",
        }
        return latest, history
