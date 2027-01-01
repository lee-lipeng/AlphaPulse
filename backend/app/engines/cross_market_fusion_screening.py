from __future__ import annotations

import asyncio
import math
from bisect import bisect_left
from typing import Any

from .cross_market_fusion_common import _safe_float


class CrossMarketFusionEngineScreeningMixin:
    # =========================================================================
    # 7. P3 宏观-周期自适应多因子推荐配置（Macro-Adaptive Screener Profile）
    # =========================================================================
    async def build_macro_adaptive_screener_profile(self) -> dict[str, Any]:
        """基于当前全球宏观四象限、10Y TIPS、国内 5 维周期温度与行业 RRG 输出自适应选股因子权重方案。"""
        gm = await self.get_global_macro_snapshot_fast()
        fd: dict[str, Any] = {}
        if self._macro is not None:
            try:
                fd = await asyncio.wait_for(
                    self._macro.get_five_dim_cycle_resonance(options_engine=self._options),
                    timeout=3.0,
                )
            except Exception:  # noqa: BLE001
                fd = {}
        rrg: list[dict[str, Any]] = []
        cached_rrg = await self._cache.get("trend_sides:industry_rrg")
        if isinstance(cached_rrg, list):
            rrg = cached_rrg
        elif self._trend_sides is not None:
            try:
                rrg = await asyncio.wait_for(self._trend_sides.compute_industry_rrg_and_breadth(), timeout=3.5)
            except Exception:  # noqa: BLE001
                rrg = []

        banner = gm.get("banner") or {}
        quad = str(banner.get("cycle_quadrant") or "").lower()
        quad_label = str(banner.get("cycle_quadrant_label") or "宏观中性轮动")
        real_tips = _safe_float(((gm.get("rates") or {}).get("us10y_decomposition") or {}).get("real_10y_tips"))
        open_rai = _safe_float(banner.get("open_rai_score"))
        comp_temp = _safe_float(
            fd.get("temperature_score")
            if fd.get("temperature_score") is not None
            else fd.get("composite_temperature")
        )

        strong_inds = [
            str(r.get("industry"))
            for r in rrg
            if str(r.get("quadrant") or "").strip().lower() in {"leading", "improving"}
            and r.get("industry")
            and not r.get("crowding_alert")
        ]

        # 根据全球宏观 + 国内周期温度决定主导因子风格
        if any(k in quad for k in ("stagflation", "deflation", "recession")) or (real_tips is not None and real_tips >= 2.45):
            regime_style = "defensive_value_quality"
            preset_name = "宏观自适应 · 高利率防御红利低波"
            rationale = (
                f"当前「{quad_label.split('（')[0]}」"
                + (f"且 10Y TIPS 位于 {real_tips:.2f}% 高位" if real_tips is not None else "")
                + "，提高低估值、低回撤、高筹码集中度与主力净流入权重，规避高久期题材回撤。"
            )
            factors = [
                {"field": "pe_ttm", "weight": 28, "direction": "asc"},
                {"field": "pb", "weight": 17, "direction": "asc"},
                {"field": "drawdown_60d", "weight": 20, "direction": "asc"},
                {"field": "chip_conc90", "weight": 15, "direction": "asc"},
                {"field": "main_net_5d_wan", "weight": 20, "direction": "desc"},
            ]
            recommended_filters = {"exclude_red_risk": True, "only_rrg_strong": True, "macro_tailwind_boost": True}
        elif comp_temp is not None and comp_temp <= 32.0:
            regime_style = "left_side_contrarian"
            preset_name = "宏观自适应 · 冰点左侧错杀修复"
            rationale = (
                f"国内 5 维周期温度仅 {comp_temp:.1f}° 处于冰点赔率区，切换至低估值 + 筹码锁定 + 资金回补左侧修复模板。"
            )
            factors = [
                {"field": "pe_ttm", "weight": 25, "direction": "asc"},
                {"field": "drawdown_60d", "weight": 20, "direction": "desc"},
                {"field": "chip_conc90", "weight": 20, "direction": "asc"},
                {"field": "main_net_5d_wan", "weight": 20, "direction": "desc"},
                {"field": "rs_excess_20d", "weight": 15, "direction": "desc"},
            ]
            recommended_filters = {"exclude_red_risk": True, "only_rrg_strong": False, "macro_tailwind_boost": True}
        elif ("goldilocks" in quad or "recovery" in quad) or (open_rai is not None and open_rai >= 0.4):
            regime_style = "momentum_growth_leader"
            preset_name = "宏观自适应 · 顺风主升动量领袖"
            rationale = (
                f"当前「{quad_label.split('（')[0]}」与风险偏好偏暖，聚焦 RPS60 强动量、20D 超额收益、VCP 收缩与主力资金共振主线。"
            )
            factors = [
                {"field": "rps60", "weight": 30, "direction": "desc"},
                {"field": "rs_excess_20d", "weight": 25, "direction": "desc"},
                {"field": "vcp_score", "weight": 20, "direction": "desc"},
                {"field": "main_net_5d_wan", "weight": 15, "direction": "desc"},
                {"field": "overhead_supply_pct", "weight": 10, "direction": "asc"},
            ]
            recommended_filters = {"exclude_red_risk": True, "only_rrg_strong": True, "macro_tailwind_boost": True}
        else:
            regime_style = "balanced_garp_rotation"
            preset_name = "宏观自适应 · 均衡 GARP 轮动"
            rationale = (
                f"当前「{quad_label.split('（')[0]}」呈结构分化轮动，采用 RPS 强度 + 估值约束 + 主力净流入 + 低套牢盘的均衡 GARP 配置。"
            )
            factors = [
                {"field": "rps20", "weight": 25, "direction": "desc"},
                {"field": "rs_excess_20d", "weight": 20, "direction": "desc"},
                {"field": "pe_ttm", "weight": 20, "direction": "asc"},
                {"field": "main_net_5d_wan", "weight": 20, "direction": "desc"},
                {"field": "overhead_supply_pct", "weight": 15, "direction": "asc"},
            ]
            recommended_filters = {"exclude_red_risk": True, "only_rrg_strong": True, "macro_tailwind_boost": True}

        return {
            "regime_style": regime_style,
            "preset_name": preset_name,
            "global_quadrant": quad_label,
            "real_10y_tips": real_tips,
            "open_rai_score": open_rai,
            "domestic_cycle_temp": comp_temp,
            "rationale": rationale,
            "standardize": "rank",
            "industry_neutral": regime_style != "momentum_growth_leader",
            "factors": factors,
            "recommended_filters": recommended_filters,
            "strong_rrg_industries": strong_inds[:12],
        }

    # =========================================================================
    # 8. P3 多维跨市场历史状态相似窗口检索（Cross-Asset Macro-Market Analogues）
    # =========================================================================
    @staticmethod
    def find_macro_market_analogues_deterministic(
        *,
        feature_rows: list[dict[str, Any]],
        asset_series: dict[str, dict[str, float]],
        top_k: int = 5,
        forward_days: int = 20,
        min_gap_days: int = 20,
        exclude_recent_days: int = 25,
    ) -> dict[str, Any]:
        """基于多维全球宏观×国内宽度/估值/情绪联合特征向量，检索历史最相似窗口并统计后验大类收益。"""
        if len(feature_rows) < exclude_recent_days + forward_days + 10:
            return {
                "available": False,
                "reason": f"历史跨市场对齐样本仅 {len(feature_rows)} 日，需至少 {exclude_recent_days + forward_days + 10} 日以保证无重叠后验统计",
                "current_date": feature_rows[-1]["date"] if feature_rows else None,
                "active_features": [],
                "matches": [],
                "forward_days": forward_days,
                "forward_summary": {},
            }

        ordered = sorted(feature_rows, key=lambda r: str(r["date"]))
        cur_row = ordered[-1]
        cur_date = str(cur_row["date"])

        # 确定当前日有值的有效特征维度
        candidate_keys = [
            ("vix", "CBOE VIX"),
            ("tips_10y", "美债10Y实际利率"),
            ("copper_gold", "铜金比代理"),
            ("erp_pct", "沪深300 ERP"),
            ("breadth_ma20", "A股MA20宽度"),
            ("sentiment_score", "A股短线情绪"),
        ]
        # 近期才开始采集的指标即使已有 25 条，也可能没有任何能完成后验窗口的样本。
        max_hist_idx = len(ordered) - max(exclude_recent_days, forward_days)
        active_keys = [
            (k, lbl)
            for k, lbl in candidate_keys
            if _safe_float(cur_row.get(k)) is not None
            and sum(1 for r in ordered[:max_hist_idx] if _safe_float(r.get(k)) is not None) >= 25
        ]
        if len(active_keys) < 2:
            return {
                "available": False,
                "reason": "当前有效跨市场对齐维度不足 2 维，请先完成全球宏观与国内日线同步",
                "current_date": cur_date,
                "active_features": [lbl for _, lbl in active_keys],
                "matches": [],
                "forward_days": forward_days,
                "forward_summary": {},
            }

        # 计算各维度的全样本均值与标准差（Z-Score 标准化）
        stats: dict[str, tuple[float, float]] = {}
        for k, _ in active_keys:
            vals = [float(r[k]) for r in ordered if _safe_float(r.get(k)) is not None]
            mean_v = sum(vals) / len(vals)
            std_v = math.sqrt(sum((x - mean_v) ** 2 for x in vals) / max(1, len(vals)))
            stats[k] = (mean_v, std_v if std_v > 1e-9 else 1.0)

        def _zvec(row: dict[str, Any]) -> list[float] | None:
            vec: list[float] = []
            for k, _ in active_keys:
                v = _safe_float(row.get(k))
                if v is None:
                    return None
                mu, sd = stats[k]
                vec.append((v - mu) / sd)
            return vec

        cur_vec = _zvec(cur_row)
        if cur_vec is None:
            return {
                "available": False,
                "reason": "当前最新状态向量存在缺失",
                "current_date": cur_date,
                "active_features": [lbl for _, lbl in active_keys],
                "matches": [],
                "forward_days": forward_days,
                "forward_summary": {},
            }

        # 预处理后验收益查询索引
        asset_dates: dict[str, list[str]] = {
            name: sorted(series.keys()) for name, series in asset_series.items() if series
        }

        def _forward_returns(anchor: str) -> tuple[dict[str, float | None], str]:
            returns: dict[str, float | None] = dict.fromkeys(asset_series)
            last_day = anchor
            for name, dates in asset_dates.items():
                if anchor < dates[0]:
                    # 历史开始前没有可对齐的价格，不能把所有早期样本都挪到同一个首日。
                    continue
                start = bisect_left(dates, anchor)
                end = start + forward_days
                if end >= len(dates) or dates[end] > cur_date:
                    continue
                p0, p1 = asset_series[name][dates[start]], asset_series[name][dates[end]]
                if p0 and p1 and p0 > 1e-9:
                    returns[name] = round((p1 / p0 - 1.0) * 100.0, 2)
                    last_day = max(last_day, dates[end])
            return returns, last_day

        scored: list[tuple[float, int, dict[str, Any]]] = []
        for idx in range(max_hist_idx):
            row = ordered[idx]
            vec = _zvec(row)
            if vec is None:
                continue
            dist = math.sqrt(sum((a - b) ** 2 for a, b in zip(cur_vec, vec, strict=False)) / len(cur_vec))
            # 转化为 0~100 直观相似度（RMS Z-distance=0 -> 100%, =1.0 -> 60.7%, =2.0 -> 36.8%）
            sim_pct = round(math.exp(-0.5 * dist) * 100.0, 1)
            scored.append((sim_pct, idx, row))

        scored.sort(key=lambda x: x[0], reverse=True)
        windows: list[tuple[int, str, str]] = []
        matches: list[dict[str, Any]] = []
        for sim_pct, idx, row in scored:
            if any(abs(idx - prev) < max(min_gap_days, forward_days) for prev, _, _ in windows):
                continue
            d_str = str(row["date"])
            fwd, last_day = _forward_returns(d_str)
            # 各市场休市日不同，按实际最晚终点去重，相邻收益区间允许共享一个边界价。
            if last_day == d_str or any(d_str < end and start < last_day for _, start, end in windows):
                continue
            windows.append((idx, d_str, last_day))
            matches.append(
                {
                    "match_date": d_str,
                    "similarity_pct": sim_pct,
                    "snapshot": {k: round(float(row[k]), 2) for k, _ in active_keys if _safe_float(row.get(k)) is not None},
                    "forward_returns_pct": fwd,
                }
            )
            if len(matches) >= top_k:
                break

        forward_summary: dict[str, dict[str, Any]] = {}
        for asset_key in asset_series:
            vals = [m["forward_returns_pct"][asset_key] for m in matches if m["forward_returns_pct"].get(asset_key) is not None]
            if vals:
                sv = sorted(vals)
                mid = sv[len(sv) // 2] if len(sv) % 2 == 1 else round((sv[len(sv) // 2 - 1] + sv[len(sv) // 2]) / 2.0, 2)
                forward_summary[asset_key] = {
                    "samples": len(vals),
                    "win_rate_pct": round(sum(1 for x in vals if x > 0) / len(vals) * 100.0, 1),
                    "median_ret_pct": mid,
                    "avg_ret_pct": round(sum(vals) / len(vals), 2),
                }

        return {
            "available": len(matches) > 0,
            "reason": "" if matches else f"历史相似窗口暂无完整 {forward_days} 个交易日的后验价格数据",
            "current_date": cur_date,
            "forward_days": forward_days,
            "active_features": [lbl for _, lbl in active_keys],
            "current_snapshot": {k: round(float(cur_row[k]), 2) for k, _ in active_keys if _safe_float(cur_row.get(k)) is not None},
            "matches": matches,
            "forward_summary": forward_summary,
        }

    async def find_macro_market_analogues(
        self, *, top_k: int = 5, forward_days: int = 20
    ) -> dict[str, Any]:
        """在线聚合 DuckDB 全球宏观 + 国内估值/宽度/情绪序列并检索 Top-K 历史最相似窗口。"""
        top_k = max(1, min(int(top_k), 10))
        forward_days = max(5, min(int(forward_days), 60))
        cache_key = f"fusion:macro_analogues:{top_k}:{forward_days}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        def _load_sync() -> tuple[list[dict[str, Any]], dict[str, dict[str, float]]]:
            gm_batch = self._lake.get_global_macro_series_batch(
                ["GLOBAL_VIX", "US_10Y_REAL_TIPS", "US_10Y", "ETF_GLD", "ETF_SLV"],
                limit_per_series=600,
            )
            erp_rows = self._lake.get_macro_pe_history(limit=600) or []
            breadth_rows = self._lake.get_market_breadth_history(limit=600) or []
            sent_rows = self._lake.get_sentiment_history(limit=600) or []
            hs300_df = self._lake.get_daily_bars("000300.SH", limit=600, is_index=True, adjust="none")
            cyb_df = self._lake.get_daily_bars("399006.SZ", limit=600, is_index=True, adjust="none")

            def _series_map(sid: str) -> dict[str, float]:
                return {str(r["obs_date"])[:10]: float(r["value"]) for r in (gm_batch.get(sid) or []) if r.get("value") is not None}

            vix_m = _series_map("GLOBAL_VIX")
            tips_m = _series_map("US_10Y_REAL_TIPS") or _series_map("US_10Y")
            gld_m = _series_map("ETF_GLD")
            erp_m = {str(r["trade_date"])[:10]: float(r["erp_pct"]) for r in erp_rows if r.get("erp_pct") is not None}
            breadth_m = {str(r["trade_date"])[:10]: float(r["pct_above_ma20"]) for r in breadth_rows if r.get("pct_above_ma20") is not None}
            sent_m: dict[str, float] = {}
            for r in sent_rows:
                raw_s = r.get("sentiment_score") if r.get("sentiment_score") is not None else r.get("score")
                if raw_s is not None and r.get("trade_date"):
                    sent_m[str(r["trade_date"])[:10]] = float(raw_s)

            def _df_close_map(df_obj: Any) -> dict[str, float]:
                if df_obj is None or df_obj.is_empty():
                    return {}
                return {str(d)[:10]: float(c) for d, c in zip(df_obj["trade_date"].to_list(), df_obj["close"].to_list(), strict=False) if c}

            hs300_m = _df_close_map(hs300_df)
            cyb_m = _df_close_map(cyb_df)

            # 以沪深300（若无则以 VIX）日期轴作为主轴做严格无前视填充对齐（美盘严格使用 < d_str 隔夜已知值）
            base_dates = sorted(hs300_m.keys()) if len(hs300_m) >= 60 else sorted(vix_m.keys())
            last_v: dict[str, float | None] = {k: None for k in ("vix", "tips_10y", "erp_pct", "breadth_ma20", "sentiment_score")}
            us_overseas_keys = {"vix", "tips_10y"} if len(hs300_m) >= 60 else set()
            all_maps = [
                ("vix", vix_m),
                ("tips_10y", tips_m),
                ("erp_pct", erp_m),
                ("breadth_ma20", breadth_m),
                ("sentiment_score", sent_m),
            ]
            sorted_keys_map = {k: sorted(m.keys()) for k, m in all_maps}
            ptrs = {k: 0 for k, _ in all_maps}
            raw_maps = dict(all_maps)

            rows: list[dict[str, Any]] = []
            for d_str in base_dates:
                for k in sorted_keys_map:
                    ks = sorted_keys_map[k]
                    p = ptrs[k]
                    strict_prev = k in us_overseas_keys
                    while p < len(ks) and (ks[p] < d_str if strict_prev else ks[p] <= d_str):
                        last_v[k] = raw_maps[k][ks[p]]
                        p += 1
                    ptrs[k] = p
                rows.append(
                    {
                        "date": d_str,
                        "vix": last_v["vix"],
                        "tips_10y": last_v["tips_10y"],
                        "copper_gold": None,
                        "erp_pct": last_v["erp_pct"],
                        "breadth_ma20": last_v["breadth_ma20"],
                        "sentiment_score": last_v["sentiment_score"],
                    }
                )

            assets = {}
            if hs300_m:
                assets["hs300"] = hs300_m
            if cyb_m:
                assets["chinext"] = cyb_m
            if gld_m:
                assets["gold_gld"] = gld_m
            return rows, assets

        f_rows, a_series = await self._lake.run_async(_load_sync)
        res = self.find_macro_market_analogues_deterministic(
            feature_rows=f_rows,
            asset_series=a_series,
            top_k=top_k,
            forward_days=forward_days,
        )
        await self._cache.set(cache_key, res, ttl_seconds=120.0)
        return res
