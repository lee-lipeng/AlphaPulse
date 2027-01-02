"""向量化技术指标、筹码分布近似与基础形态识别引擎。

设计特点：
- 基于 Polars / NumPy 向量化计算，单只标的 1000 根 K 线全指标计算耗时 < 20ms；
- 抽象 BaseIndicator 插件契约，支持从 PluginManager 动态挂载外部自定义技术指标；
- 输出指标口径严格对齐 A 股主流软件（同花顺/通达信）：EMA 递推、MACD(12,26,9)、KDJ(9,3,3)、RSI(6/12/24)、BOLL(20,2)。
"""
from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from loguru import logger

from app.core.lazy_import import lazy_module
from app.core.plugin_manager import PluginCategory, PluginManager
from app.core.symbol import CORE_INDICES, calc_limit_prices, is_index_symbol
from app.operations.scope import public_only

if TYPE_CHECKING:
    import numpy as np
    import polars as pl
else:
    np = lazy_module("numpy")
    pl = lazy_module("polars")

from .technical_common import BaseIndicator as BaseIndicator
from .technical_common import _ema as _ema
from .technical_common import _rolling_mean as _rolling_mean
from .technical_common import _rolling_std as _rolling_std
from .technical_common import _sma_cn as _sma_cn
from .technical_common import _to_json_series as _to_json_series
from .technical_divergence import TechnicalEngineDivergenceMixin


class TechnicalEngine(
    TechnicalEngineDivergenceMixin,
):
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
        if self._plugin_mgr is not None and not public_only.get():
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
