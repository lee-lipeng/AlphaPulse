from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
    import polars as pl
else:
    np = lazy_module("numpy")
    pl = lazy_module("polars")

from .technical_common import _rolling_mean, _rolling_std


class TechnicalEngineDivergenceMixin:
    @staticmethod
    def _detect_divergences(
        dates: list[str],
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        dif: np.ndarray,
        rsi6: np.ndarray,
    ) -> list[dict[str, Any]]:
        """自动扫描近 60 根 K 线的局部波峰/波谷，检测 MACD(DIF) 与 RSI6 顶底背离结构（IND-03）。"""
        n = len(closes)
        if n < 20:
            return []
        start = max(3, n - 60)
        end = n - 2
        radius = 3

        pivot_lows: list[int] = []
        pivot_highs: list[int] = []
        for i in range(start, end):
            win_l = lows[max(0, i - radius) : min(n, i + radius + 1)]
            win_h = highs[max(0, i - radius) : min(n, i + radius + 1)]
            if lows[i] <= float(np.min(win_l)) + 1e-9:
                if not pivot_lows or (i - pivot_lows[-1]) >= 5:
                    pivot_lows.append(i)
            if highs[i] >= float(np.max(win_h)) - 1e-9:
                if not pivot_highs or (i - pivot_highs[-1]) >= 5:
                    pivot_highs.append(i)

        results: list[dict[str, Any]] = []

        def _check_series(
            ind_name: str,
            arr: np.ndarray,
            min_ind_delta: float,
            cn_prefix: str,
        ) -> None:
            # 底背离：股价创新低而指标低点抬高
            if len(pivot_lows) >= 2:
                i1, i2 = pivot_lows[-2], pivot_lows[-1]
                v1, v2 = float(arr[i1]), float(arr[i2])
                if (
                    not (np.isnan(v1) or np.isnan(v2))
                    and lows[i2] < lows[i1] * 0.995
                    and v2 > v1 + min_ind_delta
                ):
                    results.append(
                        {
                            "indicator": ind_name,
                            "kind": "bottom",
                            "label": f"{cn_prefix}底背离",
                            "start_time": dates[i1],
                            "end_time": dates[i2],
                            "start_price": round(float(lows[i1]), 3),
                            "end_price": round(float(lows[i2]), 3),
                            "start_ind": round(v1, 3),
                            "end_ind": round(v2, 3),
                        }
                    )
            # 顶背离：股价创新高而指标高点走低
            if len(pivot_highs) >= 2:
                i1, i2 = pivot_highs[-2], pivot_highs[-1]
                v1, v2 = float(arr[i1]), float(arr[i2])
                if (
                    not (np.isnan(v1) or np.isnan(v2))
                    and highs[i2] > highs[i1] * 1.005
                    and v2 < v1 - min_ind_delta
                ):
                    results.append(
                        {
                            "indicator": ind_name,
                            "kind": "top",
                            "label": f"{cn_prefix}顶背离",
                            "start_time": dates[i1],
                            "end_time": dates[i2],
                            "start_price": round(float(highs[i1]), 3),
                            "end_price": round(float(highs[i2]), 3),
                            "start_ind": round(v1, 3),
                            "end_ind": round(v2, 3),
                        }
                    )

        _check_series("macd", dif, 0.01, "MACD")
        _check_series("rsi", rsi6, 3.0, "RSI")
        results.sort(key=lambda r: str(r.get("end_time") or ""))
        return results

    @staticmethod
    def _estimate_chip_distribution(
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        volumes: np.ndarray,
        turnovers: np.ndarray,
        bins: int = 80,
    ) -> dict[str, Any]:
        """基于历史换手率衰减算法近似估算筹码成本分布（近 120 交易日）。"""
        window = min(len(closes), 120)
        h = highs[-window:]
        lo = lows[-window:]
        c = closes[-window:]
        v = volumes[-window:]
        t = turnovers[-window:]

        p_min, p_max = float(np.min(lo)), float(np.max(h))
        if p_max <= p_min:
            curr = float(c[-1])
            return {
                "avg_cost": round(curr, 3),
                "profit_ratio": 50.0,
                "concentration_90": 0.0,
                "peak_price": round(curr, 3),
            }

        grid = np.linspace(p_min, p_max, bins)
        dist = np.zeros(bins, dtype=np.float64)
        mean_vol = float(np.mean(v)) if float(np.mean(v)) > 0 else 1.0

        for i in range(window):
            # 若缺少真实换手率，以当日成交量相对均量估算衰减系数（默认 2% 基准换手）
            decay = float(t[i]) / 100.0 if t[i] > 0 else min(0.35, 0.02 * (float(v[i]) / mean_vol))
            decay = max(0.005, min(0.6, decay))
            dist *= 1.0 - decay
            # 当日成交筹码以三角权重落在 [low, high] 区间，重心偏向收盘价
            in_range = (grid >= lo[i]) & (grid <= h[i])
            if not np.any(in_range):
                nearest = int(np.argmin(np.abs(grid - c[i])))
                dist[nearest] += decay
            else:
                weights = np.exp(-np.abs(grid[in_range] - c[i]) / max((h[i] - lo[i]) * 0.5, 1e-4))
                weights /= np.sum(weights)
                dist[in_range] += decay * weights

        total = float(np.sum(dist))
        if total <= 0:
            return {
                "avg_cost": round(float(c[-1]), 3),
                "profit_ratio": 50.0,
                "concentration_90": 0.0,
                "peak_price": round(float(c[-1]), 3),
            }
        prob = dist / total
        curr_price = float(c[-1])
        avg_cost = float(np.sum(grid * prob))
        profit_ratio = float(np.sum(prob[grid <= curr_price]) * 100.0)
        peak_price = float(grid[int(np.argmax(prob))])

        cdf = np.cumsum(prob)
        p05 = float(grid[int(np.searchsorted(cdf, 0.05))])
        p95 = float(grid[int(min(bins - 1, np.searchsorted(cdf, 0.95)))])
        concentration_90 = ((p95 - p05) / (p95 + p05) * 100.0) if (p95 + p05) > 0 else 0.0

        # V4 上方套牢盘阻力带（现价上方 +3% ~ +15% 区间套牢筹码占比与最大压力峰）
        overhead_mask = (grid > curr_price * 1.03) & (grid <= curr_price * 1.15)
        overhead_supply_pct = float(np.sum(prob[overhead_mask]) * 100.0) if np.any(overhead_mask) else 0.0
        above_mask = grid > curr_price * 1.01
        max_overhead_peak_price: float | None = None
        if np.any(above_mask):
            above_indices = np.where(above_mask)[0]
            peak_idx = int(above_indices[int(np.argmax(prob[above_indices]))])
            if prob[peak_idx] > 0.005:
                max_overhead_peak_price = round(float(grid[peak_idx]), 3)
        overhead_level = (
            "重度套牢压制"
            if overhead_supply_pct >= 30.0
            else ("中度套牢阻力" if overhead_supply_pct >= 15.0 else "上方抛压较轻")
        )

        return {
            "avg_cost": round(avg_cost, 3),
            "profit_ratio": round(profit_ratio, 2),
            "concentration_90": round(concentration_90, 2),
            "peak_price": round(peak_price, 3),
            "cost_range_90": [round(p05, 3), round(p95, 3)],
            "current_price": round(curr_price, 3),
            "overhead_supply_pct": round(overhead_supply_pct, 2),
            "max_overhead_peak_price": max_overhead_peak_price,
            "overhead_pressure_level": overhead_level,
            "bins_price": [round(float(p), 3) for p in grid],
            "bins_prob": [round(float(pr) * 100.0, 3) for pr in prob],
            "bins_profit": [bool(p <= curr_price) for p in grid],
        }

    @staticmethod
    def _detect_support_resistance(
        highs: np.ndarray, lows: np.ndarray, closes: np.ndarray
    ) -> dict[str, float]:
        """提取近 20/60 日结构性支撑位与压力位。"""
        w20 = min(len(closes), 20)
        w60 = min(len(closes), 60)
        return {
            "support_20d": round(float(np.min(lows[-w20:])), 3),
            "resistance_20d": round(float(np.max(highs[-w20:])), 3),
            "support_60d": round(float(np.min(lows[-w60:])), 3),
            "resistance_60d": round(float(np.max(highs[-w60:])), 3),
            "latest_close": round(float(closes[-1]), 3),
        }

    @staticmethod
    def _detect_signals(
        closes: np.ndarray,
        volumes: np.ndarray,
        ma5: np.ndarray,
        ma10: np.ndarray,
        ma20: np.ndarray,
        ma60: np.ndarray,
        dif: np.ndarray,
        dea: np.ndarray,
        rsi6: np.ndarray,
    ) -> list[dict[str, str]]:
        """检测常见客观技术信号标签（供看板展示与 AI 上下文注入）。"""
        signals: list[dict[str, str]] = []
        if len(closes) < 25:
            return signals

        i = len(closes) - 1
        # 均线排列判断
        if not np.isnan(ma60[i]):
            if ma5[i] > ma10[i] > ma20[i] > ma60[i]:
                signals.append({"type": "bullish", "label": "均线多头排列", "detail": "MA5 > MA10 > MA20 > MA60"})
            elif ma5[i] < ma10[i] < ma20[i] < ma60[i]:
                signals.append({"type": "bearish", "label": "均线空头排列", "detail": "MA5 < MA10 < MA20 < MA60"})

        # MACD 金叉 / 死叉
        if dif[i - 1] <= dea[i - 1] and dif[i] > dea[i]:
            signals.append({"type": "bullish", "label": "MACD 金叉", "detail": "DIF 上穿 DEA"})
        elif dif[i - 1] >= dea[i - 1] and dif[i] < dea[i]:
            signals.append({"type": "bearish", "label": "MACD 死叉", "detail": "DIF 下穿 DEA"})

        # RSI 超买 / 超卖
        if not np.isnan(rsi6[i]):
            if rsi6[i] <= 20:
                signals.append({"type": "bullish", "label": "RSI6 超卖区", "detail": f"RSI6={rsi6[i]:.1f} (左侧关注)"})
            elif rsi6[i] >= 80:
                signals.append({"type": "warning", "label": "RSI6 超买区", "detail": f"RSI6={rsi6[i]:.1f} (防短线获利回吐)"})

        # 放量突破 20 日高点
        vol_ma5 = float(np.mean(volumes[max(0, i - 5) : i])) if i > 0 else 0.0
        prev_20_high = float(np.max(closes[max(0, i - 20) : i]))
        if closes[i] > prev_20_high and vol_ma5 > 0 and volumes[i] >= vol_ma5 * 1.5:
            signals.append(
                {
                    "type": "bullish",
                    "label": "放量突破20日高点",
                    "detail": f"成交量达5日均量 {volumes[i] / vol_ma5:.2f} 倍",
                }
            )
        return signals

    # =========================================================================
    # V4 高阶实战技术指标：SuperTrend / MFI / CMF / TTM Squeeze / VCP / 威科夫 / RS
    # =========================================================================
    @classmethod
    def _calc_supertrend(
        cls,
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        period: int = 10,
        mult: float = 3.0,
    ) -> tuple[np.ndarray, np.ndarray]:
        """计算 SuperTrend 超级趋势动态止损轨及多空方向（1=多头支撑，-1=空头压制）。"""
        n = len(closes)
        st = np.full(n, np.nan, dtype=np.float64)
        direction = np.full(n, np.nan, dtype=np.float64)
        if n < period + 2:
            return st, direction

        atr = cls._calc_atr(highs, lows, closes, period)
        hl2 = (highs + lows) * 0.5
        basic_upper = hl2 + mult * atr
        basic_lower = hl2 - mult * atr

        final_upper = np.copy(basic_upper)
        final_lower = np.copy(basic_lower)
        start = period
        direction[start] = 1.0 if closes[start] >= hl2[start] else -1.0
        st[start] = final_lower[start] if direction[start] > 0 else final_upper[start]

        for i in range(start + 1, n):
            if np.isnan(atr[i]):
                continue
            prev_u = final_upper[i - 1]
            prev_l = final_lower[i - 1]
            final_upper[i] = (
                basic_upper[i]
                if (np.isnan(prev_u) or basic_upper[i] < prev_u or closes[i - 1] > prev_u)
                else prev_u
            )
            final_lower[i] = (
                basic_lower[i]
                if (np.isnan(prev_l) or basic_lower[i] > prev_l or closes[i - 1] < prev_l)
                else prev_l
            )
            prev_dir = direction[i - 1] if not np.isnan(direction[i - 1]) else 1.0
            if prev_dir > 0:
                if closes[i] < final_lower[i]:
                    direction[i] = -1.0
                    st[i] = final_upper[i]
                else:
                    direction[i] = 1.0
                    st[i] = final_lower[i]
            else:
                if closes[i] > final_upper[i]:
                    direction[i] = 1.0
                    st[i] = final_lower[i]
                else:
                    direction[i] = -1.0
                    st[i] = final_upper[i]
        return st, direction

    @staticmethod
    def _calc_mfi(
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        volumes: np.ndarray,
        period: int = 14,
    ) -> np.ndarray:
        """计算 MFI(14) 资金流量指数（量价结合的 RSI，识别主力资金超买超卖与背离）。"""
        n = len(closes)
        mfi = np.full(n, np.nan, dtype=np.float64)
        if n <= period:
            return mfi
        tp = (highs + lows + closes) / 3.0
        rmf = tp * np.maximum(volumes, 0.0)
        pos = np.zeros(n, dtype=np.float64)
        neg = np.zeros(n, dtype=np.float64)
        for i in range(1, n):
            if tp[i] > tp[i - 1]:
                pos[i] = rmf[i]
            elif tp[i] < tp[i - 1]:
                neg[i] = rmf[i]
        for i in range(period, n):
            p_sum = float(np.sum(pos[i - period + 1 : i + 1]))
            n_sum = float(np.sum(neg[i - period + 1 : i + 1]))
            if n_sum <= 1e-12:
                mfi[i] = 100.0 if p_sum > 0 else 50.0
            else:
                ratio = p_sum / n_sum
                mfi[i] = 100.0 - 100.0 / (1.0 + ratio)
        return mfi

    @staticmethod
    def _calc_cmf(
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        volumes: np.ndarray,
        period: int = 20,
    ) -> np.ndarray:
        """计算 CMF(20) 蔡金资金流（-1 ~ +1，正值代表收盘重心持续偏上吸筹）。"""
        n = len(closes)
        cmf = np.full(n, np.nan, dtype=np.float64)
        if n < period:
            return cmf
        hl = highs - lows
        mfm = np.divide(
            (closes - lows) - (highs - closes),
            hl,
            out=np.zeros_like(hl, dtype=np.float64),
            where=hl > 1e-9,
        )
        mfv = mfm * np.maximum(volumes, 0.0)
        for i in range(period - 1, n):
            v_sum = float(np.sum(volumes[i - period + 1 : i + 1]))
            if v_sum > 1e-9:
                cmf[i] = float(np.sum(mfv[i - period + 1 : i + 1])) / v_sum
            else:
                cmf[i] = 0.0
        return cmf

    @classmethod
    def _calc_ttm_squeeze(
        cls,
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        period: int = 20,
    ) -> tuple[np.ndarray, np.ndarray]:
        """计算 TTM Squeeze：布林带(20,2)完全缩入肯特纳通道(20,1.5*ATR)内为挤压蓄势(1.0)。"""
        n = len(closes)
        sq_on = np.full(n, np.nan, dtype=np.float64)
        sq_mom = np.full(n, np.nan, dtype=np.float64)
        if n < period + 2:
            return sq_on, sq_mom

        ma = _rolling_mean(closes, period)
        std = _rolling_std(closes, period)
        atr = cls._calc_atr(highs, lows, closes, period)
        bb_u = ma + 2.0 * std
        bb_l = ma - 2.0 * std
        kc_u = ma + 1.5 * atr
        kc_l = ma - 1.5 * atr

        valid = ~np.isnan(bb_u) & ~np.isnan(kc_u)
        sq_on[valid] = np.where((bb_u[valid] < kc_u[valid]) & (bb_l[valid] > kc_l[valid]), 1.0, 0.0)

        # 线性回归动量：close - avg(DonchianMid, SMA20) 的线性拟合末端值
        x = np.arange(period, dtype=np.float64)
        x_mean = float(np.mean(x))
        x_var = float(np.sum((x - x_mean) ** 2))
        delta_arr = np.full(n, np.nan, dtype=np.float64)
        for i in range(period - 1, n):
            hh = float(np.max(highs[i - period + 1 : i + 1]))
            ll = float(np.min(lows[i - period + 1 : i + 1]))
            mid_val = ((hh + ll) * 0.5 + ma[i]) * 0.5
            delta_arr[i] = closes[i] - mid_val
        for i in range(2 * period - 2, n):
            y = delta_arr[i - period + 1 : i + 1]
            if np.any(np.isnan(y)):
                continue
            y_mean = float(np.mean(y))
            slope = float(np.sum((x - x_mean) * (y - y_mean))) / max(x_var, 1e-9)
            sq_mom[i] = y_mean + slope * (period - 1 - x_mean)
        return sq_on, sq_mom

    @staticmethod
    def _detect_vcp_pattern(
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        volumes: np.ndarray,
    ) -> dict[str, Any]:
        """识别 Minervini VCP 波动率收缩形态（3 段振幅逐级收敛 + 末端成交量萎缩 + 紧贴枢纽位）。"""
        n = len(closes)
        if n < 50:
            return {
                "detected": False,
                "score": 0.0,
                "contractions": [],
                "vol_dry_ratio": None,
                "pivot_price": None,
                "summary": "历史 K 线不足 50 根，暂不评估 VCP 形态",
            }

        # 切分近 55 个交易日为三段：T1[-55:-30], T2[-30:-12], T3[-12:]
        segs = [
            ("第一段收缩", highs[-55:-30], lows[-55:-30]),
            ("第二段收缩", highs[-30:-12], lows[-30:-12]),
            ("末端紧致区", highs[-12:], lows[-12:]),
        ]
        ranges: list[float] = []
        contractions: list[dict[str, Any]] = []
        for label, sh, sl in segs:
            hi = float(np.max(sh))
            lo = float(np.min(sl))
            amp = round((hi - lo) / hi * 100.0, 2) if hi > 0 else 0.0
            ranges.append(amp)
            contractions.append({"stage": label, "amplitude_pct": amp, "high": round(hi, 3), "low": round(lo, 3)})

        vol_ma50 = float(np.mean(volumes[-50:])) if float(np.mean(volumes[-50:])) > 0 else 1.0
        vol_recent5 = float(np.mean(volumes[-5:]))
        vol_dry_ratio = round(vol_recent5 / vol_ma50, 2)
        pivot_price = round(float(np.max(highs[-20:])), 3)
        curr = float(closes[-1])
        dist_pivot = abs(pivot_price - curr) / pivot_price * 100.0 if pivot_price > 0 else 100.0
        ma50 = float(np.mean(closes[-50:]))

        score = 0.0
        # 1. 振幅逐级收敛（T1 > T2 > T3）
        if ranges[0] > ranges[1] > ranges[2]:
            score += 40.0
        elif ranges[0] > ranges[2] and ranges[2] <= 10.0:
            score += 22.0
        # 2. 末端波动紧致（<= 9%）
        if ranges[2] <= 7.0:
            score += 25.0
        elif ranges[2] <= 11.0:
            score += 15.0
        # 3. 末端缩量窒息（近5日均量 <= 50日均量 0.78倍）
        if vol_dry_ratio <= 0.65:
            score += 20.0
        elif vol_dry_ratio <= 0.85:
            score += 12.0
        # 4. 价格站在 MA50 上方且靠近枢纽突破位（距离 <= 6%）
        if curr >= ma50 and dist_pivot <= 6.0:
            score += 15.0
        elif curr >= ma50:
            score += 7.0

        detected = score >= 65.0 and ranges[2] <= 12.0 and curr >= ma50 * 0.97
        if detected:
            summary = (
                f"振幅由 {ranges[0]:.1f}%→{ranges[1]:.1f}%→{ranges[2]:.1f}% 逐级收敛，"
                f"近5日均量缩至50日均量 {vol_dry_ratio:.2f}x，关注枢纽位 {pivot_price:.2f} 放量突破"
            )
        else:
            summary = (
                f"近三段振幅 {ranges[0]:.1f}% / {ranges[1]:.1f}% / {ranges[2]:.1f}%，"
                f"末端量比 {vol_dry_ratio:.2f}x，尚未形成标准 VCP 紧致收敛"
            )
        return {
            "detected": detected,
            "score": round(score, 1),
            "contractions": contractions,
            "vol_dry_ratio": vol_dry_ratio,
            "pivot_price": pivot_price,
            "summary": summary,
        }

    @staticmethod
    def _detect_wyckoff_flags(
        dates: list[str],
        opens: np.ndarray,
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        volumes: np.ndarray,
    ) -> list[dict[str, Any]]:
        """检测近 15 日威科夫量价异常（放量滞涨/派发、恐慌放量止跌、缩量隐蔽吸筹）。"""
        n = len(closes)
        if n < 25:
            return []
        flags: list[dict[str, Any]] = []
        start = max(20, n - 15)
        for i in range(start, n):
            vol_ma20 = float(np.mean(volumes[i - 20 : i]))
            if vol_ma20 <= 0 or closes[i - 1] <= 0:
                continue
            v_ratio = float(volumes[i]) / vol_ma20
            ret_pct = (closes[i] - closes[i - 1]) / closes[i - 1] * 100.0
            body_pct = abs(closes[i] - opens[i]) / max(opens[i], 1e-6) * 100.0
            upper_shadow = highs[i] - max(opens[i], closes[i])
            lower_shadow = min(opens[i], closes[i]) - lows[i]
            full_range = max(highs[i] - lows[i], 1e-6)
            pos_20 = (
                (closes[i] - float(np.min(lows[i - 20 : i + 1])))
                / max(float(np.max(highs[i - 20 : i + 1]) - np.min(lows[i - 20 : i + 1])), 1e-6)
            )

            # 1. 高位放量滞涨 / 长上影派发（Effort without Result）
            if pos_20 >= 0.72 and v_ratio >= 1.9 and (
                (body_pct <= 1.6 and ret_pct < 2.5)
                or (upper_shadow / full_range >= 0.48 and ret_pct < 3.0)
            ):
                flags.append(
                    {
                        "time": dates[i],
                        "code": "effort_no_result",
                        "bias": "warning",
                        "label": "高位放量滞涨(派发嫌疑)",
                        "detail": f"量比 {v_ratio:.2f}x 但收盘涨幅仅 {ret_pct:+.2f}%",
                    }
                )
            # 2. 低位恐慌放量下影止跌（Selling Climax）
            elif pos_20 <= 0.28 and v_ratio >= 1.8 and lower_shadow / full_range >= 0.45 and closes[i] >= opens[i] * 0.995:
                flags.append(
                    {
                        "time": dates[i],
                        "code": "selling_climax",
                        "bias": "bullish",
                        "label": "低位放量长下影承接",
                        "detail": f"量比 {v_ratio:.2f}x 伴长下影线，疑似恐慌盘出清",
                    }
                )
            # 3. 缩量阳线隐蔽吸筹（No Supply Test）
            elif 0.25 <= pos_20 <= 0.75 and v_ratio <= 0.65 and ret_pct >= 1.2 and closes[i] > opens[i]:
                flags.append(
                    {
                        "time": dates[i],
                        "code": "no_supply_up",
                        "bias": "bullish",
                        "label": "无抛压缩量拉升",
                        "detail": f"仅 {v_ratio:.2f}x 均量即上涨 {ret_pct:+.2f}%，筹码锁定良好",
                    }
                )
        return flags[-6:]

    @staticmethod
    def _calc_rs_relative_strength(
        dates: list[str],
        closes: np.ndarray,
        benchmark_df: pl.DataFrame,
        benchmark_symbol: str,
    ) -> tuple[np.ndarray | None, np.ndarray | None, dict[str, Any] | None]:
        """计算个股相对宽基基准指数的 RS 相对强弱线（基期=100）及 60 日 RS 新高信号。"""
        b_map = {
            str(r["trade_date"]): float(r["close"])
            for r in benchmark_df.select(["trade_date", "close"]).to_dicts()
            if r["close"] and float(r["close"]) > 0
        }
        n = len(closes)
        rs_raw = np.full(n, np.nan, dtype=np.float64)
        base_ratio: float | None = None
        for i, d in enumerate(dates):
            bc = b_map.get(d)
            if bc and bc > 0 and closes[i] > 0:
                ratio = float(closes[i]) / bc
                if base_ratio is None:
                    base_ratio = ratio
                rs_raw[i] = ratio / base_ratio * 100.0

        valid_idx = np.where(~np.isnan(rs_raw))[0]
        if len(valid_idx) < 25:
            return None, None, None

        rs_ma20 = _rolling_mean(rs_raw, 20)
        last_i = int(valid_idx[-1])
        last_rs = float(rs_raw[last_i])

        def _excess(win: int) -> float | None:
            if len(valid_idx) <= win:
                return None
            prev_i = int(valid_idx[-1 - win])
            prev_rs = float(rs_raw[prev_i])
            return round((last_rs / prev_rs - 1.0) * 100.0, 2) if prev_rs > 0 else None

        exc20 = _excess(20)
        exc60 = _excess(60)
        tail60 = rs_raw[valid_idx[-60:]]
        rs_60_new_high = bool(len(tail60) >= 30 and last_rs >= float(np.nanmax(tail60)) * 0.998)
        above_rs_ma20 = bool(not np.isnan(rs_ma20[last_i]) and last_rs >= float(rs_ma20[last_i]))
        label = (
            "RS 创 60 日新高（主升领跑）"
            if rs_60_new_high
            else ("强于大盘（RS站上20日均线）" if above_rs_ma20 else "弱于大盘（RS受压于20日均线）")
        )
        return (
            rs_raw,
            rs_ma20,
            {
                "benchmark_symbol": benchmark_symbol,
                "latest_rs": round(last_rs, 2),
                "excess_20d_pct": exc20 if exc20 is not None else 0.0,
                "excess_60d_pct": exc60 if exc60 is not None else 0.0,
                "rs_60d_new_high": rs_60_new_high,
                "above_rs_ma20": above_rs_ma20,
                "label": label,
            },
        )
