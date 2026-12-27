
"""跨日行情深度研判引擎（MarketInsightEngine · v5.0）。

产品差异化核心：
告别“单日数字复读机”，综合本地 DuckDB 沉淀的多日历史数据（近 5/10/20/60 日大盘量价、
情绪周期曲线、连板空间天花板演化、5 日题材主线延续性、宽基 ETF 资金流与市场宽度），
自动识别：
1. 大盘均线结构、量价异象（放量滞涨 / 缩量企稳 / 无量反抽 / 放量突破）与大小盘风格切换；
2. 情绪周期斜率、30 日历史分位、连板高度断层/扩张与「指数 vs 情绪」顶底背离；
3. 5 日题材主线延续度（真主线发酵 vs 电风扇一日游轮动）；
4. 宽基 ETF 与全市场宽度暗线印证；
5. 结合上述多日脉络输出独到一句话定调、4 条结构化深研看点与明日双情境条件剧本。
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        v = float(val)
        return v if np.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw.strip()[:10])
    except ValueError:
        return None


def _compute_streak(values: list[float], *, positive_threshold: float = 0.0) -> int:
    """计算序列尾部的连续上涨(>0)或连续下跌(<0)天数（正数=连涨，负数=连跌）。"""
    if not values:
        return 0
    last = values[-1]
    if last > positive_threshold:
        cnt = 0
        for v in reversed(values):
            if v > positive_threshold:
                cnt += 1
            else:
                break
        return cnt
    if last < -positive_threshold:
        cnt = 0
        for v in reversed(values):
            if v < -positive_threshold:
                cnt += 1
            else:
                break
        return -cnt
    return 0


def _compute_delta_streak(series: list[float], eps: float = 0.5) -> int:
    """计算数值序列尾部连续上升/下降天数（基于相邻差分）。"""
    if len(series) < 2:
        return 0
    diffs = [series[i] - series[i - 1] for i in range(1, len(series))]
    return _compute_streak(diffs, positive_threshold=eps)


def _index_metrics(df_rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """基于单只宽基指数近 N 日 K 线计算趋势、均线、量价与回撤结构。"""
    if len(df_rows) < 5:
        return None
    closes = np.array([_safe_float(r.get("close")) for r in df_rows], dtype=np.float64)
    highs = np.array([_safe_float(r.get("high")) for r in df_rows], dtype=np.float64)
    lows = np.array([_safe_float(r.get("low")) for r in df_rows], dtype=np.float64)
    amounts = np.array([_safe_float(r.get("amount")) for r in df_rows], dtype=np.float64)
    pcts = [_safe_float(r.get("pct_chg")) for r in df_rows]

    valid_mask = closes > 0
    if not np.all(valid_mask):
        return None

    last_close = float(closes[-1])
    last_high = float(highs[-1])
    last_low = float(lows[-1])
    last_amt = float(amounts[-1])
    ret_1d = float(pcts[-1])

    def _cum_ret(days: int) -> float:
        if len(closes) <= days:
            base = float(closes[0])
        else:
            base = float(closes[-1 - days])
        return round((last_close / base - 1.0) * 100.0, 2) if base > 0 else 0.0

    ret_3d = _cum_ret(3)
    ret_5d = _cum_ret(5)
    ret_10d = _cum_ret(10)
    ret_20d = _cum_ret(20)

    ma5 = float(np.mean(closes[-5:]))
    ma10 = float(np.mean(closes[-min(10, len(closes)) :]))
    ma20 = float(np.mean(closes[-min(20, len(closes)) :]))
    ma60 = float(np.mean(closes[-min(60, len(closes)) :]))

    dist_ma20_pct = round((last_close / ma20 - 1.0) * 100.0, 2) if ma20 > 0 else 0.0
    high_20d = float(np.max(highs[-min(20, len(highs)) :]))
    dd_20d_pct = round((last_close / high_20d - 1.0) * 100.0, 2) if high_20d > 0 else 0.0

    # 量能比较（剔除今日计算前 5 日 / 前 20 日均量，避免自我稀释）
    prev_amts = amounts[:-1]
    prev_pos = prev_amts[prev_amts > 0]
    ma5_amt = float(np.mean(prev_pos[-5:])) if len(prev_pos) >= 1 else 0.0
    ma20_amt = float(np.mean(prev_pos[-20:])) if len(prev_pos) >= 1 else 0.0
    vol_vs_ma5_pct = round((last_amt / ma5_amt - 1.0) * 100.0, 1) if (ma5_amt > 0 and last_amt > 0) else 0.0
    vol_vs_ma20_pct = round((last_amt / ma20_amt - 1.0) * 100.0, 1) if (ma20_amt > 0 and last_amt > 0) else 0.0
    vol_streak = _compute_delta_streak([float(x) for x in amounts[-6:] if x > 0], eps=0.0)

    span = max(last_high - last_low, 1e-6)
    upper_shadow_ratio = (last_high - last_close) / span
    lower_shadow_ratio = (last_close - last_low) / span

    # 均线与趋势结构定性
    if last_close >= ma5 >= ma10 >= ma20:
        trend_phase = "多头趋势延续"
    elif last_close >= ma20 and last_close < ma5:
        trend_phase = "上涨回踩均线"
    elif last_close < ma20 and last_close < ma60 and ma5 < ma20:
        trend_phase = "中期破位承压"
    elif last_close < ma20 and last_close >= ma60:
        trend_phase = "跌破20日线震荡寻支撑"
    else:
        trend_phase = "箱体震荡整固"

    # 量价配合异象诊断
    if last_amt <= 0 or ma5_amt <= 0:
        vol_price_label = "量能数据待同步"
        vol_price_note = "暂缺多日指数成交额基准，以价格均线结构为主参考。"
    elif vol_vs_ma5_pct >= 12.0 and ret_1d >= 0.45 and upper_shadow_ratio < 0.45:
        vol_price_label = "放量上攻确认"
        vol_price_note = f"成交额较近5日均量放大 {vol_vs_ma5_pct:+.1f}% 且收盘扎实，增量资金主动进场。"
    elif vol_vs_ma5_pct >= 12.0 and (ret_1d < 0.35 or upper_shadow_ratio >= 0.48) and ret_1d > -0.45:
        vol_price_label = "放量滞涨/上影分歧"
        vol_price_note = f"较近5日均量放量 {vol_vs_ma5_pct:+.1f}% 但涨幅受阻，上方抛压与获利盘兑现明显。"
    elif vol_vs_ma5_pct >= 12.0 and ret_1d <= -0.45:
        vol_price_label = "放量杀跌出清"
        vol_price_note = f"放量 {vol_vs_ma5_pct:+.1f}% 下挫，筹码集中恐慌抛售，短期忌急于接飞刀。"
    elif vol_vs_ma5_pct <= -10.0 and ret_1d >= 0.35:
        vol_price_label = "缩量反抽（缺量待确认）"
        vol_price_note = f"指数反弹但成交额较5日均量萎缩 {vol_vs_ma5_pct:.1f}%，若明日不补量易冲高回落。"
    elif vol_vs_ma5_pct <= -10.0 and ret_1d <= -0.35:
        vol_price_label = "缩量回调洗盘"
        vol_price_note = f"回调伴随缩量 {vol_vs_ma5_pct:.1f}%，杀跌动能趋缓，关注20日线({ma20:.1f})附近承接。"
    elif vol_vs_ma20_pct <= -18.0:
        vol_price_label = "地量窄幅磨底"
        vol_price_note = f"成交额已回落至20日均量 {100 + vol_vs_ma20_pct:.0f}%，交投清淡临近变盘窗口。"
    else:
        if lower_shadow_ratio >= 0.55 and ret_1d > -0.3:
            vol_price_label = "探底回升有承接"
            vol_price_note = "盘中下探后拉出较长下影线，下方买盘护盘意愿较强。"
        else:
            vol_price_label = "量价温和震荡"
            vol_price_note = f"量能与近5日均值基本持平({vol_vs_ma5_pct:+.1f}%)，存量资金以板块轮动为主。"

    return {
        "as_of": str(df_rows[-1].get("trade_date") or "")[:10],
        "close": round(last_close, 2),
        "ret_1d": round(ret_1d, 2),
        "ret_3d": ret_3d,
        "ret_5d": ret_5d,
        "ret_10d": ret_10d,
        "ret_20d": ret_20d,
        "ma5": round(ma5, 2),
        "ma10": round(ma10, 2),
        "ma20": round(ma20, 2),
        "ma60": round(ma60, 2),
        "dist_ma20_pct": dist_ma20_pct,
        "dd_from_20d_high_pct": dd_20d_pct,
        "streak_days": _compute_streak(pcts, positive_threshold=0.02),
        "vol_vs_ma5_pct": vol_vs_ma5_pct,
        "vol_vs_ma20_pct": vol_vs_ma20_pct,
        "vol_streak_days": vol_streak,
        "trend_phase": trend_phase,
        "vol_price_label": vol_price_label,
        "vol_price_note": vol_price_note,
    }
