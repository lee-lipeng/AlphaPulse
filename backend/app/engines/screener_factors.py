"""选股和历史回放共用的日线因子。按需要的分组计算，每只证券一次，按日期取值。"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence
from datetime import date
from operator import itemgetter
from typing import TYPE_CHECKING, Any

from app.core.lazy_import import lazy_module
from app.core.symbol import MarketBoard, calc_limit_prices, normalize_symbol

from .technical import TechnicalEngine
from .technical_common import _ema, _rolling_mean, _sma_cn

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")


# 按用途组织，标签给出输入阈值的单位。数值型信号 1 表示触发，0 表示未触发。
_GROUPS = {
    "布林顶底 2.0": {
        "boll_v2_screen": "筛选公式 2.0 · 选中 (1/0)",
        "boll_v2_buy": "布林顶底 2.0 · B 点 (1/0)",
        "boll_v2_sell": "布林顶底 2.0 · S 点 (1/0)",
        "boll_v2_position": "BOLLB · 轨内位置 (0~1，可越界)",
        "boll_v2_width": "WIDTH · 0.6 × 带宽比 (小数)",
    },
    "布林带 BOLL(20,2)": {
        "boll_upper": "布林上轨 (元)",
        "boll_mid": "布林中轨 MA20 (元)",
        "boll_lower": "布林下轨 (元)",
        "boll_pct_b": "布林 %B (0~1，可越界)",
        "boll_width_pct": "布林带宽 (%)",
        "boll_width_change_5d": "布林带宽 5 日变化率 (%)",
        "boll_touch_lower": "最低触及布林下轨 (1/0)",
        "boll_touch_upper": "最高触及布林上轨 (1/0)",
        "boll_reclaim_lower": "昨收下轨外，今收回轨内 (1/0)",
        "boll_reject_upper": "昨收上轨外，今退回轨内 (1/0)",
        "boll_break_upper": "收盘上穿布林上轨 (1/0)",
        "boll_break_lower": "收盘下穿布林下轨 (1/0)",
        "boll_cross_mid": "收盘上穿布林中轨 (1/0)",
    },
    "均线与趋势": {
        "bias5": "5 日乖离率 BIAS5 (%)",
        "bias10": "10 日乖离率 BIAS10 (%)",
        "bias60": "60 日乖离率 BIAS60 (%)",
        "ma20_slope_5d": "MA20 近 5 日变化率 (%)",
        "ma60_slope_5d": "MA60 近 5 日变化率 (%)",
        "ma5_cross_ma10": "MA5 上穿 MA10 (1/0)",
        "ma20_cross_ma60": "MA20 上穿 MA60 (1/0)",
        "above_ma120": "收盘高于半年线 MA120 (1/0)",
        "ma120_rising": "半年线 MA120 向上 (1/0)",
        "bbi": "多空均线 BBI(3,6,12,24) (元)",
        "bbi_bias": "收盘相对 BBI 偏离 (%)",
        "bbi_cross_up": "收盘上穿 BBI (1/0)",
        "expma_bull": "EXPMA12 高于 EXPMA50 (1/0)",
        "macd_dif": "MACD 快线 DIF",
        "macd_dea": "MACD 信号线 DEA",
        "macd_cross_up": "MACD 金叉 (1/0)",
        "macd_cross_down": "MACD 死叉 (1/0)",
        "macd_red_growing": "MACD 红柱增长 (1/0)",
        "macd_green_shrinking": "MACD 绿柱缩短 (1/0)",
        "dmi_pdi": "DMI(14,6) 正向指标 PDI",
        "dmi_mdi": "DMI(14,6) 负向指标 MDI",
        "dmi_adx": "DMI(14,6) 趋势强度 ADX",
        "dmi_cross_up": "PDI 上穿 MDI (1/0)",
    },
    "动量与摆动": {
        "ret_2d": "2 日累计涨跌幅 (%)",
        "ret_3d": "3 日累计涨跌幅 (%)",
        "ret_10d": "10 日累计涨跌幅 (%)",
        "ret_60d": "60 日累计涨跌幅 (%)",
        "ret_120d": "120 日累计涨跌幅 (%)",
        "roc12": "变动率 ROC(12) (%)",
        "rsi6": "短周期 RSI(6)",
        "rsi12": "中周期 RSI(12)",
        "rsi24": "长周期 RSI(24)",
        "rsi_cross_up": "RSI6 上穿 RSI12 (1/0)",
        "kdj_k": "KDJ(9,3,3) K 值",
        "kdj_d": "KDJ(9,3,3) D 值",
        "kdj_j": "KDJ(9,3,3) J 值",
        "kdj_cross_up": "KDJ 金叉 (1/0)",
        "kdj_cross_down": "KDJ 死叉 (1/0)",
        "cci14": "顺势指标 CCI(14)",
        "wr10": "威廉指标 WR(10) (0~100)",
        "wr6": "威廉指标 WR(6) (0~100)",
    },
    "通达信常用指标": {
        "psy12": "心理线 PSY(12) (%)",
        "psy_ma6": "心理线 6 日均值 PSYMA (%)",
        "psy_cross_up": "PSY 上穿 PSYMA (1/0)",
        "dma": "平均差 DMA(10,50) (元)",
        "dma_ma10": "DMA 10 日均线 AMA (元)",
        "dma_cross_up": "DMA 上穿 AMA (1/0)",
        "trix12": "三重指数平滑 TRIX(12) (%)",
        "trix_ma20": "TRIX 20 日均线 TRMA (%)",
        "trix_cross_up": "TRIX 上穿 TRMA (1/0)",
        "ar26": "人气指标 AR(26) (%)",
        "br26": "意愿指标 BR(26) (%)",
        "vr26": "容量比率 VR(26) · 涨量/非涨量 (%)",
        "cr20": "能量指标 CR(20) · 昨典型价 (%)",
        "sar": "抛物转向 SAR(0.02,0.20) (元)",
        "sar_cross_up": "收盘上穿 SAR (1/0)",
    },
    "量价与资金": {
        "amount_ma5_yi": "5 日均成交额 (亿元)",
        "amount_ma20_yi": "20 日均成交额 (亿元)",
        "amount_ratio_5_20": "5 日与 20 日均额比 (倍)",
        "vol_ratio_prev": "成交量比昨日 (倍)",
        "vol_ratio_5_20": "5 日与 20 日均量比 (倍)",
        "vol_ratio_20_60": "20 日与 60 日均量比 (倍)",
        "vol_double_bull": "倍量阳线 (量≥昨量 1.9 倍，1/0)",
        "vol_min20": "20 日地量 (1/0)",
        "obv_above_ma30": "OBV 高于 30 日均线 (1/0)",
        "obv_change_5d": "OBV 5 日增量占同期成交量 (%)",
        "mfi14": "资金流量 MFI(14)",
        "cmf20": "蔡金资金流 CMF(20) (-1~1)",
        "turnover_ma5": "5 日平均换手率 (%)",
        "turnover_ma20": "20 日平均换手率 (%)",
    },
    "波动与形态": {
        "bar_count": "截至当日日线根数 (已加载窗口内)",
        "atr14": "平均真实波幅 ATR(14) (元)",
        "atr14_pct": "ATR(14) 占收盘价 (%)",
        "volatility_5d": "5 日日收益标准差 (%)",
        "volatility_20d": "20 日日收益标准差 (%)",
        "volatility_60d": "60 日日收益标准差 (%)",
        "amplitude_pct": "日振幅 (%)",
        "gap_open_pct": "开盘缺口 (%)",
        "intraday_ret": "开盘至收盘涨跌幅 (%)",
        "close_position": "收盘在当日振幅中的位置 (%)",
        "upper_shadow_pct": "上影线占振幅 (%)",
        "lower_shadow_pct": "下影线占振幅 (%)",
        "up_days_5": "近 5 日上涨天数",
        "down_days_5": "近 5 日下跌天数",
        "dist_low20_pct": "收盘距 20 日低点 (%)",
        "break_high20": "收盘突破此前 20 日最高价 (1/0)",
        "break_low20": "收盘跌破此前 20 日最低价 (1/0)",
    },
    "涨停与连板": {
        "is_main_board": "沪深主板 A 股 (1/0)",
        "limit_up": "收盘涨停 (1/0)",
        "limit_down": "收盘跌停 (1/0)",
        "limit_up_streak": "连续收盘涨停天数",
        "limit_up_first": "首板 (昨日未涨停，1/0)",
        "limit_up_opened": "触板未封住 · 炸板 (1/0)",
        "limit_up_one_price": "一字涨停 (1/0)",
        "limit_up_count_10": "近 10 日收盘涨停次数",
        "limit_up_count_20": "近 20 日收盘涨停次数",
        "after_limit_up": "昨日收盘涨停 (1/0)",
        "after_streak": "昨日连板高度",
    },
    "沪深 300 环境": {
        "market_regime": "大盘阶段 (强 1 / 震荡 0 / 弱 -1)",
        "market_ret_5d": "沪深 300 近 5 日涨跌幅 (%)",
        "market_ret_20d": "沪深 300 近 20 日涨跌幅 (%)",
        "market_bias20": "沪深 300 相对 MA20 偏离 (%)",
        "market_above_ma60": "沪深 300 站上 MA60 (1/0)",
        "market_volatility_20d": "沪深 300 近 20 日日收益标准差 (%)",
    },
}


def _unit(label: str) -> str:
    return next(
        (
            unit
            for suffix, unit in (("(%)", "%"), ("(元)", "元"), ("(亿元)", "亿"), ("(倍)", "x"))
            if label.endswith(suffix)
        ),
        "",
    )


EXTRA_CATALOG = [
    {"field": field, "label": label, "unit": _unit(label), "group": group}
    for group, fields in _GROUPS.items()
    for field, label in fields.items()
]
MARKET_FIELDS = frozenset(_GROUPS["沪深 300 环境"])
LIMIT_FIELDS = frozenset(_GROUPS["涨停与连板"])
TURN_FIELDS = frozenset({"turnover_rate", "turnover_ma5", "turnover_ma20"})
VALUATION_FIELDS = frozenset({"pe_ttm", "pb", "total_mv_yi"})
FLOW_FIELDS = frozenset({"main_net_5d_wan", "main_net_ratio"})
HISTORY_FIELDS = (LIMIT_FIELDS - {"is_main_board"}) | TURN_FIELDS | VALUATION_FIELDS
DAILY_FIELDS = (frozenset(f["field"] for f in EXTRA_CATALOG) - MARKET_FIELDS) | TURN_FIELDS
# 绝对价格按信号日的股本口径展示和比较，避免将来除权改变当时的筛选阈值。
PRICE_FIELDS = frozenset(f["field"] for f in EXTRA_CATALOG if f["unit"] == "元") | {
    "macd_dif",
    "macd_dea",
}


def requested_fields(dsl: dict[str, Any] | None) -> set[str] | None:
    # Python 插件没有 DSL 声明，不能推断它不使用扩展因子。
    return {r["field"] for r in dsl.get("rules", [])} if dsl is not None else None


def flow_factors(
    history: Sequence[tuple[str, float, float | None]], dates: Sequence[str], idx: int
) -> dict[str, float]:
    """净流占比取信号日，五日累计要求最近五根 K 线均有对应资金记录。"""
    if not history or not dates:
        return {}
    pos = bisect_right(history, dates[idx], key=itemgetter(0)) - 1
    if pos < 0 or history[pos][0] != dates[idx]:
        return {}
    values = {}
    ratio = history[pos][2]
    if ratio is not None and math.isfinite(ratio):
        values["main_net_ratio"] = round(ratio, 2)
    if idx >= 4 and pos >= 4:
        rows = history[pos - 4 : pos + 1]
        if all(
            row[0] == day and row[1] is not None and math.isfinite(row[1])
            for row, day in zip(rows, dates[idx - 4 : idx + 1], strict=True)
        ):
            values["main_net_5d_wan"] = round(sum(row[1] for row in rows) / 1e4, 2)
    return values


def _ref(x: np.ndarray, n: int = 1) -> np.ndarray:
    y = np.full(len(x), np.nan)
    y[n:] = x[:-n]
    return y


def _ratio(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    return np.divide(x, y, out=np.full(len(x), np.nan), where=np.abs(y) > 1e-12)


def _change(x: np.ndarray, n: int) -> np.ndarray:
    return (_ratio(x, _ref(x, n)) - 1) * 100


def _rolling(x: np.ndarray, n: int, func: Any) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        out[n - 1 :] = func(np.lib.stride_tricks.sliding_window_view(x, n), axis=1)
    return out


def _flag(condition: np.ndarray, *inputs: np.ndarray) -> np.ndarray:
    """保留无法判断的状态，避免无数据时命中“等于 0”条件。"""
    valid = np.ones(len(condition), dtype=bool)
    for values in inputs:
        valid &= np.isfinite(values)
    return np.where(valid, condition.astype(float), np.nan)


def _cross(a: np.ndarray, b: np.ndarray | float) -> np.ndarray:
    diff = a - b
    prev = _ref(diff)
    return _flag((prev <= 0) & (diff > 0), diff, prev)


def _bollinger(c: np.ndarray, h: np.ndarray, low: np.ndarray) -> dict[str, np.ndarray]:
    mid = _rolling_mean(c, 20)
    half = 2 * _rolling(c, 20, np.std)
    top, bottom = mid + half, mid - half
    width = _ratio(2 * half, mid) * 100
    pos = _ratio(c - bottom, 2 * half)
    prev = _ref(pos)
    inside = (pos > 0) & (pos < 1)
    return {
        "boll_upper": top,
        "boll_mid": mid,
        "boll_lower": bottom,
        "boll_pct_b": pos,
        "boll_width_pct": width,
        "boll_width_change_5d": _change(width, 5),
        "boll_touch_lower": _flag(low <= bottom, pos, low),
        "boll_touch_upper": _flag(h >= top, pos, h),
        "boll_reclaim_lower": _flag((prev < 0) & inside, pos, prev),
        "boll_reject_upper": _flag((prev > 1) & inside, pos, prev),
        "boll_break_upper": _cross(pos, 1.0),
        "boll_break_lower": _cross(-pos, 0.0),
        "boll_cross_mid": _cross(c, mid),
    }


def _trend(
    c: np.ndarray, h: np.ndarray, low: np.ndarray, fields: set[str]
) -> dict[str, np.ndarray]:
    ma = {n: _rolling_mean(c, n) for n in (3, 5, 6, 10, 12, 20, 24, 60, 120)}
    bbi = (ma[3] + ma[6] + ma[12] + ma[24]) / 4
    result = {
        **{f"bias{n}": (_ratio(c, ma[n]) - 1) * 100 for n in (5, 10, 60)},
        "ma20_slope_5d": _change(ma[20], 5),
        "ma60_slope_5d": _change(ma[60], 5),
        "ma5_cross_ma10": _cross(ma[5], ma[10]),
        "ma20_cross_ma60": _cross(ma[20], ma[60]),
        "above_ma120": _flag(c > ma[120], c, ma[120]),
        "ma120_rising": _flag(ma[120] > _ref(ma[120]), ma[120], _ref(ma[120])),
        "bbi": bbi,
        "bbi_bias": (_ratio(c, bbi) - 1) * 100,
        "bbi_cross_up": _cross(c, bbi),
    }
    if "expma_bull" in fields:
        result["expma_bull"] = (_ema(c, 12) > _ema(c, 50)).astype(float)
        result["expma_bull"][:49] = np.nan
    if any(f.startswith("dmi_") for f in fields):
        pdi, mdi, adx = TechnicalEngine._calc_dmi(h, low, c)
        result.update(dmi_pdi=pdi, dmi_mdi=mdi, dmi_adx=adx, dmi_cross_up=_cross(pdi, mdi))
    return result


def _momentum(
    c: np.ndarray, h: np.ndarray, low: np.ndarray, fields: set[str]
) -> dict[str, np.ndarray]:
    result = {f"ret_{n}d": _change(c, n) for n in (2, 3, 10, 60, 120)}
    result["roc12"] = _change(c, 12)
    if any(f.startswith("rsi") for f in fields):
        for n in (6, 12, 24):
            result[f"rsi{n}"] = TechnicalEngine._calc_rsi(c, n)
        result["rsi_cross_up"] = _cross(result["rsi6"], result["rsi12"])
    if any(f.startswith("kdj") for f in fields):
        # 与技术分析页相同，起始不足 9 日时用上市以来的高低点预热，不输出预热值。
        hh, ll = _rolling(h, 9, np.max), _rolling(low, 9, np.min)
        hh[:8], ll[:8] = np.maximum.accumulate(h[:8]), np.minimum.accumulate(low[:8])
        rsv = np.where(hh > ll, _ratio(c - ll, hh - ll) * 100, 50.0)
        k = _sma_cn(rsv, 3)
        d = _sma_cn(k, 3)
        k[:8] = d[:8] = np.nan
        result.update(
            kdj_k=k,
            kdj_d=d,
            kdj_j=3 * k - 2 * d,
            kdj_cross_up=_cross(k, d),
            kdj_cross_down=_cross(d, k),
        )
    if "cci14" in fields:
        result["cci14"] = TechnicalEngine._calc_cci(h, low, c, 14)
    for n in (6, 10):
        if f"wr{n}" in fields:
            hi, lo = _rolling(h, n, np.max), _rolling(low, n, np.min)
            result[f"wr{n}"] = np.where(hi == lo, 50.0, 100 * _ratio(hi - c, hi - lo))
    return result


def _macd(c: np.ndarray) -> dict[str, np.ndarray]:
    dif = _ema(c, 12) - _ema(c, 26)
    dea = _ema(dif, 9)
    hist = (dif - dea) * 2
    prev = _ref(hist)
    return {
        "macd_dif": dif,
        "macd_dea": dea,
        "macd_cross_up": _cross(dif, dea),
        "macd_cross_down": _cross(dea, dif),
        "macd_red_growing": _flag((hist > 0) & (hist > prev), hist, prev),
        "macd_green_shrinking": _flag((hist < 0) & (hist > prev), hist, prev),
    }


def _classics(
    o: np.ndarray, h: np.ndarray, low: np.ndarray, c: np.ndarray, vol: np.ndarray, fields: set[str]
) -> dict[str, np.ndarray]:
    """采用常用日线版本。VR 的平盘量计入分母，CR 参照上一日典型价。"""
    prev = _ref(c)
    result = {}
    if fields & {"psy12", "psy_ma6", "psy_cross_up"}:
        psy = 100 * _rolling(_flag(c > prev, c, prev), 12, np.mean)
        avg = _rolling(psy, 6, np.mean)
        result.update(psy12=psy, psy_ma6=avg, psy_cross_up=_cross(psy, avg))
    if fields & {"dma", "dma_ma10", "dma_cross_up"}:
        dma = _rolling_mean(c, 10) - _rolling_mean(c, 50)
        avg = _rolling(dma, 10, np.mean)
        result.update(dma=dma, dma_ma10=avg, dma_cross_up=_cross(dma, avg))
    if fields & {"trix12", "trix_ma20", "trix_cross_up"}:
        trix = _change(_ema(_ema(_ema(c, 12), 12), 12), 1)
        avg = _rolling(trix, 20, np.mean)
        result.update(trix12=trix, trix_ma20=avg, trix_cross_up=_cross(trix, avg))

    def strength(up: np.ndarray, down: np.ndarray, n: int) -> np.ndarray:
        return 100 * _ratio(_rolling(up, n, np.sum), _rolling(down, n, np.sum))

    if "ar26" in fields:
        result["ar26"] = strength(h - o, o - low, 26)
    if "br26" in fields:
        result["br26"] = strength(np.maximum(0, h - prev), np.maximum(0, prev - low), 26)
    if "cr20" in fields:
        typical = _ref((h + low + c) / 3)
        result["cr20"] = strength(np.maximum(0, h - typical), np.maximum(0, typical - low), 20)
    if "vr26" in fields:
        v = np.where((vol > 0) & np.isfinite(prev), vol, np.nan)
        result["vr26"] = strength(v * (c > prev), v * (c <= prev), 26)
    if fields & {"sar", "sar_cross_up"}:
        sar = TechnicalEngine._calc_sar(h, low)
        sar[:4] = np.nan
        result.update(sar=sar, sar_cross_up=_cross(c, sar))
    return result


def _obv_with_mean(c: np.ndarray, volume: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    # 缺量使对应的均线窗口不可用。累计量相减时，早于窗口的常数项相互抵消。
    valid = np.isfinite(volume) & (volume > 0)
    obv = TechnicalEngine._calc_obv(c, np.where(valid, volume, 0))
    ma = _rolling_mean(obv, 30)
    ma[_rolling(valid, 30, np.sum) != 30] = np.nan
    return obv, ma


def _v2_bands(c: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """通达信 STD 使用样本标准差。"""
    mid = _rolling_mean(c, 20)
    width = 4 * _rolling(c, 20, np.std) * (20 / 19) ** 0.5
    return _ratio(c - (mid - width / 2), width), 0.6 * _ratio(width, mid)


def _v2_sell(pos: np.ndarray) -> np.ndarray:
    return _flag((_cross(-pos, -1.0) == 1) | (_cross(-pos, -0.5) == 1), pos, _ref(pos))


def boll_v2_exit_flags(closes: Sequence[float]) -> np.ndarray:
    """组合退出和条件选股共享同一个 S 点判定，不依赖成交量。"""
    pos, _ = _v2_bands(np.asarray(closes, dtype=float))
    return _v2_sell(pos)


def _bollinger_v2(
    c: np.ndarray, volume: np.ndarray, macd: dict[str, np.ndarray]
) -> dict[str, np.ndarray]:
    """视频 00:04 为筛选式，00:18 为独立的主图信号。"""
    pos, threshold = _v2_bands(c)
    hist = 2 * (macd["macd_dif"] - macd["macd_dea"])
    prev_hist = _ref(hist)
    ma60 = _rolling_mean(c, 60)
    prev_ma60 = _ref(ma60)
    falling = (_ref(c) < _ref(c, 2)) & (_ref(c, 2) < _ref(c, 3))
    entry = _cross(pos, threshold)
    screen = _flag(
        (entry == 1) & (hist >= prev_hist) & ~falling & (c > ma60) & (ma60 > prev_ma60),
        entry,
        hist,
        prev_hist,
        ma60,
        prev_ma60,
    )

    # B1 只需从下轨上穿且红柱增强，B2 上穿中轨时才需要 OBV 确认。
    strong = (hist > prev_hist) & (hist > 0)
    obv, ma_obv = _obv_with_mean(c, volume)
    lower = _cross(pos, 0.0)
    middle = _cross(pos, 0.5)
    buy = _flag(
        strong & ((lower == 1) | ((middle == 1) & (obv > ma_obv))), lower, middle, hist, prev_hist
    )
    buy[strong & (lower != 1) & (middle == 1) & ~np.isfinite(ma_obv)] = np.nan
    return {
        "boll_v2_screen": screen,
        "boll_v2_buy": buy,
        "boll_v2_sell": _v2_sell(pos),
        "boll_v2_position": pos,
        "boll_v2_width": threshold,
    }


def _liquidity(
    o: np.ndarray,
    h: np.ndarray,
    low: np.ndarray,
    c: np.ndarray,
    vol: np.ndarray,
    amount: np.ndarray,
    turns: np.ndarray,
    fields: set[str],
) -> dict[str, np.ndarray]:
    # 成交额、换手率缺数不能变成“缩量”信号。仅对应窗口失效，后面的完整窗口仍可用。
    result = {}
    if fields & {"amount_ma5_yi", "amount_ma20_yi", "amount_ratio_5_20"}:
        amt = np.where(amount > 0, amount / 1e8, np.nan)
        if fields & {"amount_ma5_yi", "amount_ratio_5_20"}:
            result["amount_ma5_yi"] = _rolling(amt, 5, np.mean)
        if fields & {"amount_ma20_yi", "amount_ratio_5_20"}:
            result["amount_ma20_yi"] = _rolling(amt, 20, np.mean)
        if "amount_ratio_5_20" in fields:
            result["amount_ratio_5_20"] = _ratio(result["amount_ma5_yi"], result["amount_ma20_yi"])
    for n in (5, 20):
        key = f"turnover_ma{n}"
        if key in fields:
            result[key] = _rolling(np.where(turns > 0, turns, np.nan), n, np.mean)
    if not (fields.intersection(_GROUPS["量价与资金"]) - result.keys()):
        return result
    v = np.where(vol > 0, vol, np.nan)
    if fields & {"vol_ratio_prev", "vol_double_bull"}:
        prev = _ref(v)
        result["vol_ratio_prev"] = _ratio(v, prev)
        result["vol_double_bull"] = _flag((v >= 1.9 * prev) & (c >= o), v, prev, c, o)
    if fields & {"vol_ratio_5_20", "vol_ratio_20_60", "cmf20"}:
        v20 = _rolling(v, 20, np.mean)
        if "vol_ratio_5_20" in fields:
            result["vol_ratio_5_20"] = _ratio(_rolling(v, 5, np.mean), v20)
        if "vol_ratio_20_60" in fields:
            result["vol_ratio_20_60"] = _ratio(v20, _rolling(v, 60, np.mean))
    if "vol_min20" in fields:
        vmin = _rolling(v, 20, np.min)
        result["vol_min20"] = _flag(v <= vmin, v, vmin)
    if fields & {"obv_above_ma30", "obv_change_5d"}:
        obv, ma_obv = _obv_with_mean(c, vol)
        result["obv_above_ma30"] = _flag(obv > ma_obv, obv, ma_obv)
        result["obv_change_5d"] = _ratio(obv - _ref(obv, 5), _rolling(v, 5, np.sum)) * 100
    if "mfi14" in fields:
        result["mfi14"] = TechnicalEngine._calc_mfi(h, low, c, vol)
        result["mfi14"][~np.isfinite(_rolling(v, 14, np.sum))] = np.nan
    if "cmf20" in fields:
        result["cmf20"] = TechnicalEngine._calc_cmf(h, low, c, vol)
        result["cmf20"][~np.isfinite(v20)] = np.nan
    return result


def _shape(
    o: np.ndarray,
    h: np.ndarray,
    low: np.ndarray,
    c: np.ndarray,
    fields: set[str],
) -> dict[str, np.ndarray]:
    if fields.intersection(_GROUPS["波动与形态"]) == {"bar_count"}:
        return {"bar_count": np.arange(1, len(c) + 1, dtype=float)}
    spread = h - low
    prev = _ref(c)
    returns = _change(c, 1)
    hi20, lo20 = _rolling(h, 20, np.max), _rolling(low, 20, np.min)
    result = {
        "bar_count": np.arange(1, len(c) + 1, dtype=float),
        "amplitude_pct": _ratio(spread, prev) * 100,
        "gap_open_pct": (_ratio(o, prev) - 1) * 100,
        "intraday_ret": (_ratio(c, o) - 1) * 100,
        "close_position": _ratio(c - low, spread) * 100,
        "upper_shadow_pct": _ratio(h - np.maximum(o, c), spread) * 100,
        "lower_shadow_pct": _ratio(np.minimum(o, c) - low, spread) * 100,
        "up_days_5": _rolling(_flag(returns > 0, returns), 5, np.sum),
        "down_days_5": _rolling(_flag(returns < 0, returns), 5, np.sum),
        "dist_low20_pct": (_ratio(c, lo20) - 1) * 100,
        "break_high20": _flag(c > _ref(hi20), c, _ref(hi20)),
        "break_low20": _flag(c < _ref(lo20), c, _ref(lo20)),
    }
    for n in (5, 20, 60):
        if f"volatility_{n}d" in fields:
            result[f"volatility_{n}d"] = _rolling(returns, n, np.std)
    if fields & {"atr14", "atr14_pct"}:
        atr = TechnicalEngine._calc_atr(h, low, c, 14)
        atr[:13] = np.nan
        result.update(atr14=atr, atr14_pct=_ratio(atr, c) * 100)
    return result


def _boards(
    symbol: str,
    dates: Sequence[str],
    h: np.ndarray,
    low: np.ndarray,
    c: np.ndarray,
    scales: Sequence[float] | None,
    valuation_history: Sequence[tuple[str, dict[str, Any]]],
    name: str,
    fields: set[str] | frozenset[str],
    latest_only: bool,
) -> dict[str, np.ndarray]:
    """在各交易日的原价尺度判板。历史 ST 只查当时已知的状态，禁止沿用今日简称。"""
    norm = normalize_symbol(symbol)
    n = len(c)
    missing = np.full(n, np.nan)
    if not norm.is_a_share:
        return {key: missing for key in LIMIT_FIELDS}
    upper = np.zeros(n)
    lower = np.zeros(n)
    touched = np.zeros(n)
    sealed = np.zeros(n)
    st_dates = [d for d, _ in valuation_history]
    # 价格远离边界时无需逐根计算涨跌停价。无有效参考价、上市前五根不猜测。
    prev = _ref(c)
    valid = np.isfinite(c) & (c > 0) & (prev > 0) & (low > 0) & (h >= low)
    valid[:5] = False
    possible = (h if fields & {"limit_up_opened", "limit_up_one_price"} else c) >= prev * 1.04
    if "limit_down" in fields:
        possible |= c <= prev * 0.96
    if latest_only:
        # 只需要末日快照时，次数保留完整回看期，连板另向前延伸到第一个断点。
        lookback = (
            20 if "limit_up_count_20" in fields else 10 if "limit_up_count_10" in fields else 2
        )
        if fields & {"limit_up_streak", "after_streak"}:
            while lookback < n and possible[-lookback]:
                lookback += 1
        valid[:-lookback] = False
    for i in np.flatnonzero(valid & possible):
        td = dates[i]
        j = bisect_right(st_dates, td) - 1
        title = name if i == n - 1 else ""
        if j >= 0 and valuation_history[j][1].get("is_st"):
            # 当日风险标记可以补缺。普通标记不能覆盖实时简称中的 *ST、S、退市等信息。
            if not title or title == symbol:
                title = "ST"
            elif st_dates[j] == td and not title.strip().upper().startswith(
                ("S", "*ST", "N", "C", "退市")
            ):
                title = "ST"
        scale = scales[i] if scales is not None else 1.0
        if not math.isfinite(scale) or scale <= 0:
            valid[i] = False
            continue
        base = round(float(prev[i]) / float(scale) + 1e-8, 2)
        up, down = calc_limit_prices(base, symbol, title, trade_date=date.fromisoformat(td))
        if up <= 0 or down <= 0:
            valid[i] = False
            continue
        # 日线前复权可能只保留四位小数，按还原后的最小报价单位比较。
        high, close, bottom = (round(x[i] / scale, 2) for x in (h, c, low))
        upper[i] = close == up
        lower[i] = close == down
        touched[i] = high == up and close < up
        sealed[i] = bottom == high == up
    for series in (upper, lower, touched, sealed):
        series[~valid] = np.nan
    idx = np.arange(n)
    run = idx - np.maximum.accumulate(np.where(upper == 1, -1, idx))
    streak = np.where(valid, run, np.nan)
    yesterday = _ref(upper)
    return {
        "is_main_board": np.full(n, float(norm.board == MarketBoard.MAIN)),
        "limit_up": upper,
        "limit_down": lower,
        "limit_up_streak": streak,
        "limit_up_first": _flag((upper == 1) & (yesterday == 0), upper, yesterday),
        "limit_up_opened": touched,
        "limit_up_one_price": sealed,
        "limit_up_count_10": _rolling(upper, 10, np.sum),
        "limit_up_count_20": _rolling(upper, 20, np.sum),
        "after_limit_up": yesterday,
        "after_streak": _ref(streak),
    }


def daily_factors(
    symbol: str,
    opens: Sequence[float],
    closes: Sequence[float],
    highs: Sequence[float],
    lows: Sequence[float],
    volumes: Sequence[float],
    amounts: Sequence[float],
    turns: Sequence[float],
    *,
    fields: set[str] | None = None,
    dates: Sequence[str] = (),
    scales: Sequence[float] | None = None,
    valuation_history: Sequence[tuple[str, dict[str, Any]]] = (),
    name: str = "",
    latest_only: bool = False,
) -> dict[str, np.ndarray]:
    """只做向后看的序列运算。没有交易日期时不推断涨停，不用自然日代替。"""
    wanted = DAILY_FIELDS if fields is None else DAILY_FIELDS.intersection(fields)
    if not wanted or not len(closes):
        return {}

    def aligned(x: Sequence[float]) -> np.ndarray:
        if len(x) != len(closes):
            return np.full(len(closes), np.nan)
        return np.asarray(x, dtype=float)

    o, c, h, low, v, a, t = map(aligned, (opens, closes, highs, lows, volumes, amounts, turns))
    out: dict[str, np.ndarray] = {}
    if wanted.intersection(_GROUPS["布林带 BOLL(20,2)"]):
        out.update(_bollinger(c, h, low))
    if wanted.intersection(_GROUPS["布林顶底 2.0"]) or any(f.startswith("macd_") for f in wanted):
        macd = _macd(c)
        out.update(macd)
        if wanted.intersection(_GROUPS["布林顶底 2.0"]):
            out.update(_bollinger_v2(c, v, macd))
    if any(f in _GROUPS["均线与趋势"] and not f.startswith("macd_") for f in wanted):
        out.update(_trend(c, h, low, wanted))
    if wanted.intersection(_GROUPS["动量与摆动"]):
        out.update(_momentum(c, h, low, wanted))
    if wanted.intersection(_GROUPS["通达信常用指标"]):
        out.update(_classics(o, h, low, c, v, wanted))
    if wanted & TURN_FIELDS and valuation_history and len(dates) == len(t):
        # 日线换手率可能为空，只允许同日估值快照补缺。不得沿用上一个有数据的交易日。
        by_date = {td: row.get("turnover_rate") for td, row in valuation_history}
        same_day = np.asarray([by_date.get(td) for td in dates], dtype=float)
        t = np.where(np.isfinite(t) & (t > 0), t, same_day)
    if "turnover_rate" in wanted:
        out["turnover_rate"] = np.where(t > 0, np.round(t, 2), np.nan)
    if wanted.intersection(_GROUPS["量价与资金"]):
        out.update(_liquidity(o, h, low, c, v, a, t, wanted))
    if wanted.intersection(_GROUPS["波动与形态"]):
        out.update(_shape(o, h, low, c, wanted))
    if "is_main_board" in wanted and (
        wanted & LIMIT_FIELDS == {"is_main_board"} or len(dates) != len(c)
    ):
        norm = normalize_symbol(symbol)
        out["is_main_board"] = np.full(
            len(c), float(norm.board == MarketBoard.MAIN) if norm.is_a_share else np.nan
        )
    elif wanted & LIMIT_FIELDS and len(dates) == len(c):
        out.update(
            _boards(symbol, dates, h, low, c, scales, valuation_history, name, wanted, latest_only)
        )
    return {key: values for key, values in out.items() if key in wanted}


def factor_row(
    panel: dict[str, np.ndarray], idx: int, *, price_scale: float = 1.0
) -> dict[str, float | None]:
    return {
        key: (float(values[idx]) / price_scale if key in PRICE_FIELDS else float(values[idx]))
        if math.isfinite(values[idx])
        else None
        for key, values in panel.items()
    }


def market_factors(bench_df: Any) -> dict[str, dict[str, float | None]]:
    """沪深 300 收盘信号按交易日精确连接，缺日不回填。阶段阈值与组合回测一致。"""
    if bench_df.is_empty():
        return {}
    c = np.asarray(bench_df["close"].to_list(), dtype=float)
    ma20, ma60 = _rolling_mean(c, 20), _rolling_mean(c, 60)
    ret20 = _change(c, 20)
    regime = np.select(
        [(c >= ma20) & (ret20 >= 2.5), (c < ma20) & (ret20 <= -2.5)], [1.0, -1.0], 0.0
    )
    regime[~np.isfinite(ret20) | ~np.isfinite(ma20)] = np.nan
    series = {
        "market_regime": regime,
        "market_ret_5d": _change(c, 5),
        "market_ret_20d": ret20,
        "market_bias20": (_ratio(c, ma20) - 1) * 100,
        "market_above_ma60": _flag(c >= ma60, c, ma60),
        "market_volatility_20d": _rolling(_change(c, 1), 20, np.std),
    }
    return {
        str(td)[:10]: factor_row(series, i) for i, td in enumerate(bench_df["trade_date"].to_list())
    }
