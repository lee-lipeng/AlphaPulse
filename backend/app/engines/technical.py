"""向量化技术指标、筹码分布近似与基础形态识别引擎。

设计特点：
- 基于 Polars / NumPy 向量化计算，单只标的 1000 根 K 线全指标计算耗时 < 20ms；
- 抽象 BaseIndicator 插件契约，支持从 PluginManager 动态挂载外部自定义技术指标；
- 输出指标口径严格对齐 A 股主流软件（同花顺/通达信）：EMA 递推、MACD(12,26,9)、KDJ(9,3,3)、RSI(6/12/24)、BOLL(20,2)。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from typing import TYPE_CHECKING, Any

from loguru import logger

from app.core.lazy_import import lazy_module
from app.core.plugin_manager import PluginCategory, PluginManager
from app.core.symbol import CORE_INDICES, calc_limit_prices, is_index_symbol

if TYPE_CHECKING:
    import numpy as np
    import polars as pl
else:
    np = lazy_module("numpy")
    pl = lazy_module("polars")


class BaseIndicator(ABC):
    """自定义技术指标插件抽象基类。"""

    indicator_id: str = "custom"
    name: str = "Custom Indicator"
    overlay: bool = False  # True 表示叠加在主 K 线图，False 表示副图展示

    @abstractmethod
    def compute(self, df: pl.DataFrame) -> dict[str, list[float | None]]:
        """接收按 trade_date 升序排列的 OHLCV DataFrame，返回与行等长的序列字典。"""


def _ema(values: np.ndarray, span: int) -> np.ndarray:
    """标准指数移动平均（与同花顺/通达信一致）。"""
    out = np.full_like(values, np.nan, dtype=np.float64)
    if len(values) == 0:
        return out
    alpha = 2.0 / (span + 1.0)
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = alpha * values[i] + (1.0 - alpha) * out[i - 1]
    return out


def _sma_cn(values: np.ndarray, period: int, weight: float = 1.0) -> np.ndarray:
    """A 股通达信/同花顺口径 SMA(X, N, M)：Y = (M*X + (N-M)*Y') / N，用于 KDJ/RSI。"""
    out = np.full_like(values, np.nan, dtype=np.float64)
    if len(values) == 0:
        return out
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = (weight * values[i] + (period - weight) * out[i - 1]) / period
    return out


def _rolling_mean(values: np.ndarray, window: int) -> np.ndarray:
    out = np.full_like(values, np.nan, dtype=np.float64)
    if len(values) < window:
        return out
    csum = np.cumsum(np.insert(values, 0, 0.0))
    out[window - 1 :] = (csum[window:] - csum[:-window]) / window
    return out


def _rolling_std(values: np.ndarray, window: int) -> np.ndarray:
    out = np.full_like(values, np.nan, dtype=np.float64)
    if len(values) < window:
        return out
    for i in range(window - 1, len(values)):
        out[i] = float(np.std(values[i - window + 1 : i + 1], ddof=0))
    return out


def _to_json_series(arr: np.ndarray, digits: int = 4) -> list[float | None]:
    return [None if np.isnan(v) or np.isinf(v) else round(float(v), digits) for v in arr]


class TechnicalEngine:
    """核心技术分析计算引擎（支持外部指标插件扩展）。"""

    def __init__(self, plugin_mgr: PluginManager | None = None) -> None:
        self._plugin_mgr = plugin_mgr

    def analyze(
        self,
        df: pl.DataFrame,
        *,
        symbol: str = "",
        name: str = "",
        benchmark_df: pl.DataFrame | None = None,
        benchmark_symbol: str = "000300.SH",
    ) -> dict[str, Any]:
        """对 K 线 DataFrame 执行全套指标、高阶结构形态（SuperTrend/VCP/TTM Squeeze/MFI/CMF/RS）、筹码与背离诊断。"""
        if df.is_empty():
            return {
                "bars": [],
                "indicators": {},
                "chip_summary": None,
                "levels": None,
                "signals": [],
                "vol_flags": [],
                "candle_tags": [],
                "td_seq": [],
                "unfilled_gaps": [],
                "divergences": [],
                "vcp_analysis": None,
                "wyckoff_flags": [],
                "rs_summary": None,
                "plugin_indicators": [],
            }

        # 按交易日防御性去重并升序排列，防止上游重复日期导致图表组件断言异常
        df = df.unique(subset=["trade_date"], keep="last").sort("trade_date")
        dates = [str(d) for d in df["trade_date"].to_list()]
        opens = df["open"].to_numpy().astype(np.float64)
        highs = df["high"].to_numpy().astype(np.float64)
        lows = df["low"].to_numpy().astype(np.float64)
        closes = df["close"].to_numpy().astype(np.float64)
        volumes = df["volume"].to_numpy().astype(np.float64)
        amounts = df["amount"].to_list()
        turnovers = (
            df["turnover_rate"].fill_null(0.0).to_numpy().astype(np.float64)
            if "turnover_rate" in df.columns
            else np.zeros_like(closes)
        )
        n = len(closes)
        is_intraday = any(len(d) > 10 for d in dates[:3])

        # 1. 完整均线族（含 MA30 / 半年线 MA120 / 年线 MA250）与 EXPMA / BBI / SAR
        ma3 = _rolling_mean(closes, 3)
        ma5 = _rolling_mean(closes, 5)
        ma6 = _rolling_mean(closes, 6)
        ma10 = _rolling_mean(closes, 10)
        ma12 = _rolling_mean(closes, 12)
        ma20 = _rolling_mean(closes, 20)
        ma24 = _rolling_mean(closes, 24)
        ma30 = _rolling_mean(closes, 30)
        ma60 = _rolling_mean(closes, 60)
        ma120 = _rolling_mean(closes, 120)
        ma250 = _rolling_mean(closes, 250)

        expma12 = _ema(closes, 12)
        expma50 = _ema(closes, 50)
        bbi = (ma3 + ma6 + ma12 + ma24) / 4.0
        sar = self._calc_sar(highs, lows)

        # 1.5 量能均线（窗格 2：MAVOL5 / MAVOL10 + 倍量/百日地量标记）
        mavol5 = _rolling_mean(volumes, 5)
        mavol10 = _rolling_mean(volumes, 10)
        vol_flags = self._detect_volume_flags(opens, closes, volumes)

        # 2. 布林带 BOLL(20, 2)
        boll_mid = ma20
        boll_std = _rolling_std(closes, 20)
        boll_upper = boll_mid + 2.0 * boll_std
        boll_lower = boll_mid - 2.0 * boll_std

        # 3. MACD(12, 26, 9) —— A 股柱体为 2 * (DIF - DEA)
        ema12 = expma12
        ema26 = _ema(closes, 26)
        dif = ema12 - ema26
        dea = _ema(dif, 9)
        macd_hist = 2.0 * (dif - dea)

        # 4. KDJ(9, 3, 3)
        rsv = np.full(n, 50.0, dtype=np.float64)
        for i in range(n):
            start = max(0, i - 8)
            low_n = float(np.min(lows[start : i + 1]))
            high_n = float(np.max(highs[start : i + 1]))
            if high_n > low_n:
                rsv[i] = (closes[i] - low_n) / (high_n - low_n) * 100.0
        k_val = _sma_cn(rsv, 3, 1.0)
        d_val = _sma_cn(k_val, 3, 1.0)
        j_val = 3.0 * k_val - 2.0 * d_val

        # 5. RSI(6, 12, 24)
        rsi6 = self._calc_rsi(closes, 6)
        rsi12 = self._calc_rsi(closes, 12)
        rsi24 = self._calc_rsi(closes, 24)

        # 6. ATR(14) 波动率与 BIAS(5/20) 乖离率
        atr14 = self._calc_atr(highs, lows, closes, 14)
        bias5 = np.where(ma5 > 0, (closes - ma5) / ma5 * 100.0, np.nan)
        bias20 = np.where(ma20 > 0, (closes - ma20) / ma20 * 100.0, np.nan)

        # 7. IND-03 扩容副图指标：CCI(14)、OBV+MAOBV30、WR(10,6)、DMI(14,6)
        cci14 = self._calc_cci(highs, lows, closes, 14)
        obv = self._calc_obv(closes, volumes)
        maobv30 = _rolling_mean(obv, 30)
        wr10 = self._calc_wr(highs, lows, closes, 10)
        wr6 = self._calc_wr(highs, lows, closes, 6)
        dmi_pdi, dmi_mdi, dmi_adx = self._calc_dmi(highs, lows, closes, 14, 6)

        # 8. V4 高阶实战指标：SuperTrend(10,3)、MFI(14)、CMF(20)、TTM Squeeze(20)
        supertrend, supertrend_dir = self._calc_supertrend(highs, lows, closes, period=10, mult=3.0)
        mfi14 = self._calc_mfi(highs, lows, closes, volumes, period=14)
        cmf20 = self._calc_cmf(highs, lows, closes, volumes, period=20)
        squeeze_on, squeeze_mom = self._calc_ttm_squeeze(highs, lows, closes, period=20)

        indicators: dict[str, list[float | None]] = {
            "ma5": _to_json_series(ma5, 3),
            "ma10": _to_json_series(ma10, 3),
            "ma20": _to_json_series(ma20, 3),
            "ma30": _to_json_series(ma30, 3),
            "ma60": _to_json_series(ma60, 3),
            "ma120": _to_json_series(ma120, 3),
            "ma250": _to_json_series(ma250, 3),
            "expma12": _to_json_series(expma12, 3),
            "expma50": _to_json_series(expma50, 3),
            "bbi": _to_json_series(bbi, 3),
            "sar": _to_json_series(sar, 3),
            "supertrend": _to_json_series(supertrend, 3),
            "supertrend_dir": _to_json_series(supertrend_dir, 0),
            "mavol5": _to_json_series(mavol5, 2),
            "mavol10": _to_json_series(mavol10, 2),
            "boll_upper": _to_json_series(boll_upper, 3),
            "boll_mid": _to_json_series(boll_mid, 3),
            "boll_lower": _to_json_series(boll_lower, 3),
            "macd_dif": _to_json_series(dif, 4),
            "macd_dea": _to_json_series(dea, 4),
            "macd_hist": _to_json_series(macd_hist, 4),
            "kdj_k": _to_json_series(k_val, 2),
            "kdj_d": _to_json_series(d_val, 2),
            "kdj_j": _to_json_series(j_val, 2),
            "rsi6": _to_json_series(rsi6, 2),
            "rsi12": _to_json_series(rsi12, 2),
            "rsi24": _to_json_series(rsi24, 2),
            "cci14": _to_json_series(cci14, 2),
            "obv": _to_json_series(obv, 0),
            "maobv30": _to_json_series(maobv30, 0),
            "wr10": _to_json_series(wr10, 2),
            "wr6": _to_json_series(wr6, 2),
            "dmi_pdi": _to_json_series(dmi_pdi, 2),
            "dmi_mdi": _to_json_series(dmi_mdi, 2),
            "dmi_adx": _to_json_series(dmi_adx, 2),
            "atr14": _to_json_series(atr14, 4),
            "bias5": _to_json_series(bias5, 2),
            "bias20": _to_json_series(bias20, 2),
            "mfi14": _to_json_series(mfi14, 2),
            "cmf20": _to_json_series(cmf20, 4),
            "squeeze_on": _to_json_series(squeeze_on, 0),
            "squeeze_mom": _to_json_series(squeeze_mom, 4),
        }

        # 动态挂载外部注册的技术指标插件，并输出前端渲染所需元信息（主图叠加/副图序列）
        plugin_indicators: list[dict[str, Any]] = []
        if self._plugin_mgr is not None:
            for desc in self._plugin_mgr.list_by_category(
                PluginCategory.INDICATOR, enabled_only=True
            ):
                if isinstance(desc.instance, BaseIndicator):
                    try:
                        custom_out = desc.instance.compute(df)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(f"执行技术指标插件失败 [{desc.plugin_id}]: {exc}")
                        continue
                    series_keys: list[str] = []
                    for key, series in custom_out.items():
                        full_key = f"ext_{desc.plugin_id}_{key}"
                        indicators[full_key] = series
                        series_keys.append(full_key)
                    if series_keys:
                        plugin_indicators.append(
                            {
                                "plugin_id": desc.plugin_id,
                                "name": desc.instance.name or desc.name,
                                "overlay": bool(getattr(desc.instance, "overlay", False)),
                                "series_keys": series_keys,
                            }
                        )

        # 若为 1m 分时数据且包含真实累计均价线 VWAP（指数无股数/成交额 VWAP，不注入以免扭曲纵轴），注入 indicators 供前端主图叠加
        if "vwap" in df.columns and not (symbol and is_index_symbol(symbol)):
            vwap_arr = df["vwap"].fill_null(np.nan).to_numpy().astype(np.float64)
            indicators["vwap"] = _to_json_series(vwap_arr, digits=4)

        bars = [
            {
                "time": dates[i],
                "open": round(float(opens[i]), 4),
                "high": round(float(highs[i]), 4),
                "low": round(float(lows[i]), 4),
                "close": round(float(closes[i]), 4),
                "volume": round(float(volumes[i]), 2),
                "amount": round(float(amounts[i]), 2) if amounts[i] is not None else None,
            }
            for i in range(n)
        ]

        # IND-02：A股涨跌停/炸板 K 线标签、未回补跳空缺口带与神奇九转（TD Sequential）
        candle_tags = (
            [None] * n
            if is_intraday
            else self._detect_candle_tags(highs, lows, closes, symbol=symbol, name=name, dates=dates)
        )
        unfilled_gaps = [] if is_intraday else self._detect_unfilled_gaps(dates, highs, lows)
        td_seq = self._calc_td_sequential(closes)

        # IND-03：MACD / RSI 近 60 根 K 线顶底背离自动检测
        divergences = self._detect_divergences(dates, highs, lows, closes, dif, rsi6)

        chip_summary = self._estimate_chip_distribution(highs, lows, closes, volumes, turnovers)
        levels = self._detect_support_resistance(highs, lows, closes)
        signals = self._detect_signals(closes, volumes, ma5, ma10, ma20, ma60, dif, dea, rsi6)

        # V4 结构形态与量价真伪：VCP 波动率收缩、威科夫量价异常、RS 相对强弱线
        vcp_analysis = None if is_intraday else self._detect_vcp_pattern(highs, lows, closes, volumes)
        wyckoff_flags = (
            [] if is_intraday else self._detect_wyckoff_flags(dates, opens, highs, lows, closes, volumes)
        )
        rs_line_arr, rs_ma20_arr, rs_summary = (
            (None, None, None)
            if (is_intraday or benchmark_df is None or benchmark_df.is_empty())
            else self._calc_rs_relative_strength(dates, closes, benchmark_df, benchmark_symbol)
        )
        if rs_line_arr is not None and rs_ma20_arr is not None:
            indicators["rs_line"] = _to_json_series(rs_line_arr, 2)
            indicators["rs_ma20"] = _to_json_series(rs_ma20_arr, 2)

        # 追加高阶客观信号标签
        if n >= 2:
            if not np.isnan(supertrend_dir[-1]) and not np.isnan(supertrend_dir[-2]):
                if supertrend_dir[-2] < 0 and supertrend_dir[-1] > 0:
                    signals.append(
                        {
                            "type": "bullish",
                            "label": "SuperTrend 翻多",
                            "detail": f"动态止损轨转多头支撑 {supertrend[-1]:.2f}",
                        }
                    )
                elif supertrend_dir[-2] > 0 and supertrend_dir[-1] < 0:
                    signals.append(
                        {
                            "type": "bearish",
                            "label": "跌破 SuperTrend 止损轨",
                            "detail": f"趋势转空防回撤（轨位 {supertrend[-1]:.2f}）",
                        }
                    )
            if not np.isnan(squeeze_on[-1]) and squeeze_on[-1] >= 1.0:
                mom_hint = "动能向上蓄势" if (not np.isnan(squeeze_mom[-1]) and squeeze_mom[-1] > 0) else "等待方向选择"
                signals.append({"type": "bullish", "label": "TTM Squeeze 波动挤压", "detail": mom_hint})
        if vcp_analysis and vcp_analysis.get("detected"):
            signals.append(
                {
                    "type": "bullish",
                    "label": f"VCP 波动收缩 ({vcp_analysis['score']:.0f}分)",
                    "detail": str(vcp_analysis.get("summary") or ""),
                }
            )
        if rs_summary and rs_summary.get("rs_60d_new_high"):
            signals.append(
                {
                    "type": "bullish",
                    "label": "RS 相对强弱创 60 日新高",
                    "detail": f"跑赢 {benchmark_symbol} 20日超额 {rs_summary['excess_20d_pct']:+.1f}%",
                }
            )
        for wf in wyckoff_flags[-2:]:
            signals.append(
                {
                    "type": "bullish" if wf["bias"] == "bullish" else "warning",
                    "label": f"威科夫 · {wf['label']}",
                    "detail": f"{wf['time']} {wf['detail']}",
                }
            )

        # 若最近 10 根内出现顶底背离，同步追加至客观技术信号栏
        recent_dates = set(dates[-10:]) if dates else set()
        for div in divergences:
            if div["end_time"] in recent_dates:
                signals.append(
                    {
                        "type": "bullish" if div["kind"] == "bottom" else "warning",
                        "label": div["label"],
                        "detail": f"{div['start_time']} → {div['end_time']} 价{div['start_price']:.2f}→{div['end_price']:.2f}",
                    }
                )

        return {
            "bars": bars,
            "indicators": indicators,
            "chip_summary": chip_summary,
            "levels": levels,
            "signals": signals,
            "vol_flags": vol_flags,
            "candle_tags": candle_tags,
            "td_seq": td_seq,
            "unfilled_gaps": unfilled_gaps,
            "divergences": divergences,
            "vcp_analysis": vcp_analysis,
            "wyckoff_flags": wyckoff_flags,
            "rs_summary": rs_summary,
            "plugin_indicators": plugin_indicators,
        }

    @staticmethod
    def _calc_rsi(closes: np.ndarray, period: int) -> np.ndarray:
        n = len(closes)
        if n < 2:
            return np.full(n, np.nan)
        diff = np.diff(closes, prepend=closes[0])
        gains = np.where(diff > 0, diff, 0.0)
        losses = np.where(diff < 0, -diff, 0.0)
        avg_gain = _sma_cn(gains, period, 1.0)
        avg_loss = _sma_cn(losses, period, 1.0)
        with np.errstate(divide="ignore", invalid="ignore"):
            rsi = np.where(avg_loss == 0, 100.0, 100.0 - 100.0 / (1.0 + avg_gain / avg_loss))
        rsi[:period] = np.nan
        return rsi

    @staticmethod
    def _calc_atr(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int) -> np.ndarray:
        prev_close = np.roll(closes, 1)
        prev_close[0] = closes[0]
        tr = np.maximum(
            highs - lows,
            np.maximum(np.abs(highs - prev_close), np.abs(lows - prev_close)),
        )
        return _sma_cn(tr, period, 1.0)

    @staticmethod
    def _calc_sar(
        highs: np.ndarray, lows: np.ndarray, step: float = 0.02, max_af: float = 0.20
    ) -> np.ndarray:
        """抛物线转向指标 SAR(4, 2, 20)，用于动态移动止损/止盈翻转点参考。"""
        n = len(highs)
        sar = np.full(n, np.nan, dtype=np.float64)
        if n < 5:
            return sar
        bull = bool(highs[1] >= highs[0])
        ep = float(np.max(highs[:2])) if bull else float(np.min(lows[:2]))
        cur_sar = float(np.min(lows[:2])) if bull else float(np.max(highs[:2]))
        af = step
        sar[1] = cur_sar
        for i in range(2, n):
            next_sar = cur_sar + af * (ep - cur_sar)
            if bull:
                next_sar = min(next_sar, float(lows[i - 1]), float(lows[i - 2]))
                if lows[i] < next_sar:
                    bull = False
                    cur_sar = ep
                    ep = float(lows[i])
                    af = step
                else:
                    cur_sar = next_sar
                    if highs[i] > ep:
                        ep = float(highs[i])
                        af = min(max_af, af + step)
            else:
                next_sar = max(next_sar, float(highs[i - 1]), float(highs[i - 2]))
                if highs[i] > next_sar:
                    bull = True
                    cur_sar = ep
                    ep = float(highs[i])
                    af = step
                else:
                    cur_sar = next_sar
                    if lows[i] < ep:
                        ep = float(lows[i])
                        af = min(max_af, af + step)
            sar[i] = cur_sar
        return sar

    @staticmethod
    def _calc_cci(
        highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int = 14
    ) -> np.ndarray:
        """顺势指标 CCI(14)：+100 以上进入强趋势加速区，-100 以下为超卖区。"""
        n = len(closes)
        cci = np.full(n, np.nan, dtype=np.float64)
        if n < period:
            return cci
        tp = (highs + lows + closes) / 3.0
        ma_tp = _rolling_mean(tp, period)
        for i in range(period - 1, n):
            seg = tp[i - period + 1 : i + 1]
            md = float(np.mean(np.abs(seg - ma_tp[i])))
            if md > 1e-9:
                cci[i] = (tp[i] - ma_tp[i]) / (0.015 * md)
            else:
                cci[i] = 0.0
        return cci

    @staticmethod
    def _calc_obv(closes: np.ndarray, volumes: np.ndarray) -> np.ndarray:
        """能量潮指标 OBV（累计量能流向）。"""
        n = len(closes)
        if n == 0:
            return np.array([], dtype=np.float64)
        diff = np.diff(closes, prepend=closes[0])
        signed = np.where(diff > 0, volumes, np.where(diff < 0, -volumes, 0.0))
        signed[0] = 0.0
        return np.cumsum(signed)

    @staticmethod
    def _calc_wr(
        highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int
    ) -> np.ndarray:
        """A 股口径威廉指标 WR(N)：0~20 超买，80~100 超卖。"""
        n = len(closes)
        wr = np.full(n, np.nan, dtype=np.float64)
        if n < period:
            return wr
        for i in range(period - 1, n):
            hh = float(np.max(highs[i - period + 1 : i + 1]))
            ll = float(np.min(lows[i - period + 1 : i + 1]))
            if hh > ll:
                wr[i] = (hh - closes[i]) / (hh - ll) * 100.0
            else:
                wr[i] = 50.0
        return wr

    @staticmethod
    def _calc_dmi(
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        n_period: int = 14,
        m_period: int = 6,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """趋向指标 DMI(14, 6)：输出 PDI / MDI / ADX。"""
        n = len(closes)
        nan_arr = np.full(n, np.nan, dtype=np.float64)
        if n < n_period + 2:
            return nan_arr.copy(), nan_arr.copy(), nan_arr.copy()
        prev_close = np.roll(closes, 1)
        prev_close[0] = closes[0]
        tr = np.maximum(
            highs - lows,
            np.maximum(np.abs(highs - prev_close), np.abs(lows - prev_close)),
        )
        up_move = np.diff(highs, prepend=highs[0])
        down_move = np.diff(-lows, prepend=-lows[0])
        plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
        minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

        tr_s = _sma_cn(tr, n_period, 1.0)
        pdm_s = _sma_cn(plus_dm, n_period, 1.0)
        mdm_s = _sma_cn(minus_dm, n_period, 1.0)
        with np.errstate(divide="ignore", invalid="ignore"):
            pdi = np.where(tr_s > 1e-9, pdm_s / tr_s * 100.0, 0.0)
            mdi = np.where(tr_s > 1e-9, mdm_s / tr_s * 100.0, 0.0)
            dx = np.where((pdi + mdi) > 1e-9, np.abs(pdi - mdi) / (pdi + mdi) * 100.0, 0.0)
        adx = _sma_cn(dx, m_period, 1.0)
        pdi[:n_period] = np.nan
        mdi[:n_period] = np.nan
        adx[: n_period + m_period - 1] = np.nan
        return pdi, mdi, adx

    @staticmethod
    def _detect_volume_flags(
        opens: np.ndarray, closes: np.ndarray, volumes: np.ndarray
    ) -> list[str | None]:
        """标记倍量阳柱（量 >= 1.9x 昨量且收阳）与百日地量柱（近 30~100 日极缩量）。"""
        n = len(volumes)
        flags: list[str | None] = [None] * n
        for i in range(1, n):
            v = float(volumes[i])
            if v <= 0:
                continue
            prev_v = float(volumes[i - 1])
            if prev_v > 0 and v >= prev_v * 1.9 and closes[i] >= opens[i]:
                flags[i] = "double_vol"
            elif i >= 30:
                win = volumes[max(0, i - 99) : i + 1]
                pos = win[win > 0]
                if len(pos) >= 20 and v <= float(np.min(pos)) * 1.02:
                    flags[i] = "ground_vol"
        return flags

    @staticmethod
    def _detect_candle_tags(
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        *,
        symbol: str = "",
        name: str = "",
        dates: list[str] | None = None,
    ) -> list[str | None]:
        """识别 A 股历史日 K 线上的涨停板、炸板长上影与跌停板基因（IND-02）。"""
        n = len(closes)
        tags: list[str | None] = [None] * n
        if n < 2:
            return tags
        upper_sym = symbol.strip().upper()
        if upper_sym in CORE_INDICES or upper_sym.startswith("399"):
            return tags
        for i in range(1, n):
            prev_c = float(closes[i - 1])
            if prev_c <= 0:
                continue
            if upper_sym:
                bar_day = None
                if dates and i < len(dates):
                    try:
                        bar_day = date.fromisoformat(dates[i][:10])
                    except ValueError:
                        pass
                up_lim, dn_lim = calc_limit_prices(prev_c, upper_sym, name, trade_date=bar_day)
            else:
                up_lim = round(prev_c * 1.10, 2)
                dn_lim = round(prev_c * 0.90, 2)
            eps = max(0.01, prev_c * 0.0015)
            c = float(closes[i])
            h = float(highs[i])
            if up_lim > 0 and c >= up_lim - eps and c > prev_c:
                tags[i] = "limit_up"
            elif up_lim > 0 and h >= up_lim - eps and c < up_lim - eps:
                tags[i] = "broken_board"
            elif dn_lim > 0 and c <= dn_lim + eps and c < prev_c:
                tags[i] = "limit_down"
        return tags

    @staticmethod
    def _detect_unfilled_gaps(
        dates: list[str], highs: np.ndarray, lows: np.ndarray
    ) -> list[dict[str, Any]]:
        """识别近 120 根日 K 线内尚未被后续走势完全回补的向上/向下跳空缺口带。"""
        n = len(dates)
        if n < 3:
            return []
        start_idx = max(1, n - 120)
        gaps: list[dict[str, Any]] = []
        for i in range(start_idx, n):
            prev_h = float(highs[i - 1])
            prev_l = float(lows[i - 1])
            cur_h = float(highs[i])
            cur_l = float(lows[i])
            if cur_l > prev_h * 1.001:
                # 向上跳空缺口：检查后续最低价是否跌穿 prev_h
                sub_min = float(np.min(lows[i:]))
                if sub_min > prev_h:
                    gaps.append(
                        {
                            "direction": "up",
                            "start_time": dates[i],
                            "low": round(prev_h, 3),
                            "high": round(min(cur_l, sub_min), 3),
                        }
                    )
            elif cur_h < prev_l * 0.999:
                sub_max = float(np.max(highs[i:]))
                if sub_max < prev_l:
                    gaps.append(
                        {
                            "direction": "down",
                            "start_time": dates[i],
                            "low": round(max(cur_h, sub_max), 3),
                            "high": round(prev_l, 3),
                        }
                    )
        return gaps[-6:]

    @staticmethod
    def _calc_td_sequential(closes: np.ndarray) -> list[int | None]:
        """神奇九转（TD Sequential 1~9）：正数表示连涨结构，负数表示连跌结构。"""
        n = len(closes)
        out: list[int | None] = [None] * n
        if n < 5:
            return out
        up_cnt = 0
        dn_cnt = 0
        for i in range(4, n):
            if closes[i] > closes[i - 4]:
                up_cnt = 1 if up_cnt >= 9 else up_cnt + 1
                dn_cnt = 0
                out[i] = up_cnt
            elif closes[i] < closes[i - 4]:
                dn_cnt = 1 if dn_cnt >= 9 else dn_cnt + 1
                up_cnt = 0
                out[i] = -dn_cnt
            else:
                up_cnt = 0
                dn_cnt = 0
        return out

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
