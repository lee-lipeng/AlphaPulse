"""官方技术指标插件：缠论结构引擎（K线包含处理 → 顶底分型 → 笔 → 中枢上下轨，主图叠加）。

实现说明：
- 严格采用确定性价格几何规则，零未来函数伪造；
- 输出 3 条可直接在主图叠加绘制的序列：
  1. `bi`：连接有效缠论顶/底分型笔端点的折线；
  2. `hub_zg`：有效缠论中枢上轨 ZG（区间外为 None，自动分段不连线）；
  3. `hub_zd`：有效缠论中枢下轨 ZD（区间外为 None，自动分段不连线）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from app.core.lazy_import import lazy_module
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.engines.technical import BaseIndicator

if TYPE_CHECKING:
    import numpy as np
    import polars as pl
else:
    np = lazy_module("numpy")
    pl = lazy_module("polars")


@dataclass(slots=True)
class MergedBar:
    """包含关系处理后的标准缠论 K 线单元。"""

    high: float
    low: float
    src_high_idx: int
    src_low_idx: int
    end_idx: int


@dataclass(slots=True)
class ChanFractal:
    """顶分型 (+1) 或底分型 (-1)。"""

    merged_idx: int
    raw_idx: int
    kind: int  # 1 = 顶分型, -1 = 底分型
    price: float


@dataclass(slots=True)
class ChanStroke:
    """缠论有效笔（连接交替顶底分型）。"""

    start_raw_idx: int
    end_raw_idx: int
    start_price: float
    end_price: float
    direction: int  # 1 = 向上笔, -1 = 向下笔

    @property
    def high(self) -> float:
        return max(self.start_price, self.end_price)

    @property
    def low(self) -> float:
        return min(self.start_price, self.end_price)


@dataclass(slots=True)
class ChanHub:
    """缠论中枢区间 [ZD, ZG]。"""

    start_raw_idx: int
    end_raw_idx: int
    zg: float
    zd: float
    gg: float
    dd: float
    stroke_count: int


def merge_chan_kline_inclusions(highs: list[float], lows: list[float]) -> list[MergedBar]:
    """按缠论标准规则合并相邻 K 线包含关系（向上取高高，向下取低低）。"""
    n = min(len(highs), len(lows))
    if n == 0:
        return []
    merged: list[MergedBar] = [
        MergedBar(
            high=float(highs[0]),
            low=float(lows[0]),
            src_high_idx=0,
            src_low_idx=0,
            end_idx=0,
        )
    ]
    direction = 1  # 初始默认向上，由前两根非包含 K 线确立真实方向

    for i in range(1, n):
        hi = float(highs[i])
        lo = float(lows[i])
        prev = merged[-1]
        is_included = (hi <= prev.high and lo >= prev.low) or (hi >= prev.high and lo <= prev.low)
        if is_included:
            if direction >= 0:
                if hi >= prev.high:
                    prev.high = hi
                    prev.src_high_idx = i
                if lo >= prev.low:
                    prev.low = lo
                    prev.src_low_idx = i
            else:
                if hi <= prev.high:
                    prev.high = hi
                    prev.src_high_idx = i
                if lo <= prev.low:
                    prev.low = lo
                    prev.src_low_idx = i
            prev.end_idx = i
        else:
            direction = 1 if hi > prev.high else -1
            merged.append(
                MergedBar(
                    high=hi,
                    low=lo,
                    src_high_idx=i,
                    src_low_idx=i,
                    end_idx=i,
                )
            )
    return merged


def detect_chan_fractals(merged: list[MergedBar]) -> list[ChanFractal]:
    """从合并后的 K 线序列识别顶分型 (+1) 与底分型 (-1)。"""
    fractals: list[ChanFractal] = []
    if len(merged) < 3:
        return fractals
    for i in range(1, len(merged) - 1):
        left, mid, right = merged[i - 1], merged[i], merged[i + 1]
        if mid.high > left.high and mid.high > right.high and mid.low > left.low and mid.low > right.low:
            fractals.append(
                ChanFractal(
                    merged_idx=i,
                    raw_idx=mid.src_high_idx,
                    kind=1,
                    price=mid.high,
                )
            )
        elif mid.low < left.low and mid.low < right.low and mid.high < left.high and mid.high < right.high:
            fractals.append(
                ChanFractal(
                    merged_idx=i,
                    raw_idx=mid.src_low_idx,
                    kind=-1,
                    price=mid.low,
                )
            )
    return fractals


def build_chan_strokes(
    fractals: list[ChanFractal],
    *,
    min_merged_gap: int = 4,
) -> tuple[list[ChanFractal], list[ChanStroke]]:
    """按严格交替与独立 K 线间距过滤分型，构建缠论有效笔序列。"""
    if len(fractals) < 2:
        return list(fractals), []

    pivots: list[ChanFractal] = [fractals[0]]
    for f in fractals[1:]:
        last = pivots[-1]
        if f.kind == last.kind:
            # 同向分型：顶取更高、底取更低，实现笔的延续修正
            if (f.kind == 1 and f.price >= last.price) or (f.kind == -1 and f.price <= last.price):
                pivots[-1] = f
            continue

        # 异向分型：检查合并 K 线间距（标准缠论老笔至少隔 4 根合并 K 线）且满足顶高底低
        if f.merged_idx - last.merged_idx < min_merged_gap:
            continue
        if last.kind == -1 and f.kind == 1 and f.price <= last.price:
            continue
        if last.kind == 1 and f.kind == -1 and f.price >= last.price:
            continue
        pivots.append(f)

    strokes: list[ChanStroke] = []
    for i in range(len(pivots) - 1):
        p0, p1 = pivots[i], pivots[i + 1]
        if p1.raw_idx <= p0.raw_idx:
            continue
        strokes.append(
            ChanStroke(
                start_raw_idx=p0.raw_idx,
                end_raw_idx=p1.raw_idx,
                start_price=p0.price,
                end_price=p1.price,
                direction=1 if p1.kind == 1 else -1,
            )
        )
    return pivots, strokes


def detect_chan_hubs(strokes: list[ChanStroke]) -> list[ChanHub]:
    """基于连续三笔重叠区间 [ZD, ZG] 识别缠论中枢并向后动态延伸。"""
    hubs: list[ChanHub] = []
    m = len(strokes)
    i = 0
    while i + 2 < m:
        s1, s2, s3 = strokes[i], strokes[i + 1], strokes[i + 2]
        zg = min(s1.high, s2.high, s3.high)
        zd = max(s1.low, s2.low, s3.low)
        if zg > zd:
            gg = max(s1.high, s2.high, s3.high)
            dd = min(s1.low, s2.low, s3.low)
            end_k = i + 2
            j = i + 3
            # 后续笔只要与中枢核心区间 [zd, zg] 存在重叠即视为中枢延伸
            while j < m:
                sj = strokes[j]
                if sj.low <= zg and sj.high >= zd:
                    gg = max(gg, sj.high)
                    dd = min(dd, sj.low)
                    end_k = j
                    j += 1
                else:
                    break
            hubs.append(
                ChanHub(
                    start_raw_idx=s1.start_raw_idx,
                    end_raw_idx=strokes[end_k].end_raw_idx,
                    zg=round(zg, 3),
                    zd=round(zd, 3),
                    gg=round(gg, 3),
                    dd=round(dd, 3),
                    stroke_count=end_k - i + 1,
                )
            )
            i = end_k + 1
        else:
            i += 1
    return hubs


def analyze_chan_structure(highs: list[float], lows: list[float]) -> dict[str, Any]:
    """一站式缠论结构分析（供指标插件与策略/测试复用）。"""
    merged = merge_chan_kline_inclusions(highs, lows)
    fractals = detect_chan_fractals(merged)
    pivots, strokes = build_chan_strokes(fractals)
    hubs = detect_chan_hubs(strokes)

    signal = "结构酝酿中"
    if hubs and strokes:
        last_hub = hubs[-1]
        last_stroke = strokes[-1]
        if last_stroke.direction == -1 and last_stroke.end_price > last_hub.zg:
            signal = f"三买观察：向下笔回踩低点 {last_stroke.end_price:.2f} 未破中枢上轨 ZG({last_hub.zg:.2f})"
        elif last_stroke.direction == 1 and last_stroke.end_price < last_hub.zd:
            signal = f"三卖警惕：向上笔反弹高点 {last_stroke.end_price:.2f} 受阻于中枢下轨 ZD({last_hub.zd:.2f})"
        elif last_stroke.end_price >= last_hub.zg:
            signal = f"脱离中枢上沿向上（中枢 [{last_hub.zd:.2f}, {last_hub.zg:.2f}]）"
        elif last_stroke.end_price <= last_hub.zd:
            signal = f"跌破中枢下沿（关注底背驰与一买确认，ZD={last_hub.zd:.2f}）"
        else:
            signal = f"中枢震荡中（[ZD {last_hub.zd:.2f}, ZG {last_hub.zg:.2f}]）"

    return {
        "merged_count": len(merged),
        "fractal_count": len(fractals),
        "pivots": pivots,
        "strokes": strokes,
        "hubs": hubs,
        "latest_signal": signal,
    }


class ChanStructureIndicator(BaseIndicator):
    """缠论笔与中枢上下轨（主图叠加插件）。"""

    indicator_id = "chan"
    name = "缠论笔与中枢"
    overlay = True

    def compute(self, df: pl.DataFrame) -> dict[str, list[float | None]]:
        n = len(df)
        if n < 10:
            empty: list[float | None] = [None] * n
            return {"bi": empty, "hub_zg": empty, "hub_zd": empty}

        highs = df["high"].to_numpy().astype(np.float64).tolist()
        lows = df["low"].to_numpy().astype(np.float64).tolist()
        res = analyze_chan_structure(highs, lows)
        strokes: list[ChanStroke] = res["strokes"]
        hubs: list[ChanHub] = res["hubs"]

        bi_series: list[float | None] = [None] * n
        for st in strokes:
            i0 = max(0, min(n - 1, st.start_raw_idx))
            i1 = max(0, min(n - 1, st.end_raw_idx))
            if i1 <= i0:
                continue
            span = i1 - i0
            for idx in range(i0, i1 + 1):
                ratio = (idx - i0) / span
                bi_series[idx] = round(st.start_price + (st.end_price - st.start_price) * ratio, 3)

        zg_series: list[float | None] = [None] * n
        zd_series: list[float | None] = [None] * n
        for hb in hubs:
            i0 = max(0, min(n - 1, hb.start_raw_idx))
            i1 = max(0, min(n - 1, hb.end_raw_idx))
            for idx in range(i0, i1 + 1):
                zg_series[idx] = hb.zg
                zd_series[idx] = hb.zd

        return {
            "bi": bi_series,
            "hub_zg": zg_series,
            "hub_zd": zd_series,
        }


def register(manager: PluginManager) -> None:
    ind = ChanStructureIndicator()
    manager.register(
        PluginDescriptor(
            plugin_id=ind.indicator_id,
            name=ind.name,
            category=PluginCategory.INDICATOR,
            version="1.0.0",
            builtin=False,
            description="确定性缠论结构引擎（K线包含处理→顶底分型→笔折线→中枢上下轨 ZG/ZD，主图叠加）",
            author="AlphaPulse",
            instance=ind,
        )
    )
