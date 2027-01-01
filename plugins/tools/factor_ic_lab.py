"""官方数据工具插件：本地单因子 RankIC / IC_IR / 分组多空有效性检验实验室。

完全基于本地 DuckDB 历史日线运行（零外网请求、零未来函数）：
1. 按调仓步长遍历历史横截面，检验 6 类常见 A 股量价因子的未来 T+5 / T+10 预测力；
2. 计算截面 Spearman RankIC 均值、IC_IR（稳定性）、IC 正向胜率与 Top20% vs Bottom20% 均期多空差；
3. 自动区分正向有效因子、反向反转因子与无效噪音，帮助用户在多因子打分器中科学配权。
"""

from __future__ import annotations

import asyncio
import math
from datetime import datetime
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from app.core.calendar import CN_TZ
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.engines.screener import ScreenerEngine
from app.operations import Input
from app.tools.base import BaseDataTool

FACTOR_LABELS: dict[str, tuple[str, str]] = {
    "ret_20d": ("20日动量", "近20日累计涨跌幅"),
    "ret_5d": ("5日短线涨跌", "近5日涨跌幅（A股常呈负向短线反转）"),
    "bias20": ("MA20乖离率", "收盘相对20日均线偏离度"),
    "rsi14": ("RSI14强弱", "14日相对强弱指标"),
    "vol_ratio_5_20": ("5/20日量比", "近5日均量 / 近20日均量"),
    "volatility_20d": ("20日波动率", "近20日日收益标准差（低波因子）"),
}


def _average_ranks(vals: list[float]) -> list[float]:
    n = len(vals)
    indexed = sorted(enumerate(vals), key=lambda x: x[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_r = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_r
        i = j + 1
    return ranks


def spearman_rank_ic(xs: list[float], ys: list[float]) -> float | None:
    """计算两个等长横截面序列的 Spearman 等级相关系数 RankIC。"""
    n = min(len(xs), len(ys))
    if n < 6:
        return None
    rx = _average_ranks(xs[:n])
    ry = _average_ranks(ys[:n])
    mx = sum(rx) / n
    my = sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=False))
    den_x = math.sqrt(sum((a - mx) ** 2 for a in rx))
    den_y = math.sqrt(sum((b - my) ** 2 for b in ry))
    if den_x <= 1e-12 or den_y <= 1e-12:
        return None
    return num / (den_x * den_y)


def evaluate_factors_panel(
    stock_bars: dict[str, list[tuple[str, float, float]]],
    *,
    forward_days: int = 5,
    step_days: int = 5,
    lookback_days: int = 180,
) -> dict[str, Any]:
    """在内存日线面板上执行无未来函数横截面单因子 RankIC 与分组多空检验。

    `stock_bars`: `symbol -> [(trade_date, close, volume), ...]`（日期升序）。
    """
    fwd = max(1, min(int(forward_days), 20))
    step = max(1, min(int(step_days), 20))

    series_map: dict[str, dict[str, Any]] = {}
    all_dates: set[str] = set()
    for sym, rows in stock_bars.items():
        if len(rows) < 40:
            continue
        dates = [r[0] for r in rows]
        closes = [float(r[1]) for r in rows]
        vols = [float(r[2]) for r in rows]
        series_map[sym] = {
            "date_idx": {d: i for i, d in enumerate(dates)},
            "closes": closes,
            "vols": vols,
        }
        all_dates.update(dates)

    timeline = sorted(all_dates)[-max(40, min(int(lookback_days), 360)) :]
    if len(timeline) < fwd + 25 or len(series_map) < 8:
        return {
            "available": False,
            "message": f"本地日线样本不足（标的 {len(series_map)} 只 / 交易日 {len(timeline)} 天，至少需 8 股且 ≥{fwd + 25} 交易日）。",
            "factors": [],
            "periods_evaluated": 0,
            "universe_size": len(series_map),
        }

    eval_dates = timeline[22 : len(timeline) - fwd : step]
    timeline_idx = {d: i for i, d in enumerate(timeline)}
    ic_series: dict[str, list[float]] = {k: [] for k in FACTOR_LABELS}
    ls_series: dict[str, list[float]] = {k: [] for k in FACTOR_LABELS}

    for td in eval_dates:
        bucket: dict[str, list[tuple[float, float]]] = {k: [] for k in FACTOR_LABELS}
        target = timeline[timeline_idx[td] + fwd]
        for sd in series_map.values():
            idx = sd["date_idx"].get(td)
            closes = sd["closes"]
            vols = sd["vols"]
            end_idx = sd["date_idx"].get(target)
            if idx is None or idx < 21 or end_idx is None:
                continue
            c0 = closes[idx]
            cf = closes[end_idx]
            if c0 <= 0 or cf <= 0:
                continue
            fwd_ret = (cf / c0 - 1.0) * 100.0

            ret20 = (c0 / closes[idx - 20] - 1.0) * 100.0 if closes[idx - 20] > 0 else None
            ret5 = (c0 / closes[idx - 5] - 1.0) * 100.0 if closes[idx - 5] > 0 else None
            ma20 = sum(closes[idx - 19 : idx + 1]) / 20.0
            bias20 = (c0 / ma20 - 1.0) * 100.0 if ma20 > 0 else None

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

            v5 = sum(vols[idx - 4 : idx + 1]) / 5.0
            v20 = sum(vols[idx - 19 : idx + 1]) / 20.0
            vol_ratio = (v5 / v20) if v20 > 1e-6 else None

            rets_20 = [
                closes[k] / closes[k - 1] - 1.0
                for k in range(idx - 19, idx + 1)
                if closes[k - 1] > 0
            ]
            vol20 = None
            if len(rets_20) >= 15:
                m_r = sum(rets_20) / len(rets_20)
                vol20 = math.sqrt(sum((r - m_r) ** 2 for r in rets_20) / len(rets_20)) * 100.0

            vals = {
                "ret_20d": ret20,
                "ret_5d": ret5,
                "bias20": bias20,
                "rsi14": rsi14,
                "vol_ratio_5_20": vol_ratio,
                "volatility_20d": vol20,
            }
            for fk, fv in vals.items():
                if fv is not None and math.isfinite(fv):
                    bucket[fk].append((fv, fwd_ret))

        for fk, pairs in bucket.items():
            if len(pairs) < 8:
                continue
            ic = spearman_rank_ic([p[0] for p in pairs], [p[1] for p in pairs])
            if ic is None:
                continue
            ic_series[fk].append(ic)
            pairs_sorted = sorted(pairs, key=lambda x: x[0])
            q = max(1, len(pairs_sorted) // 5)
            if pairs_sorted[q - 1][0] == pairs_sorted[-q][0]:
                continue
            bottom = [p[1] for p in pairs_sorted if p[0] <= pairs_sorted[q - 1][0]]
            top = [p[1] for p in pairs_sorted if p[0] >= pairs_sorted[-q][0]]
            bot_mean = sum(bottom) / len(bottom)
            top_mean = sum(top) / len(top)
            ls_series[fk].append(top_mean - bot_mean)

    report_rows: list[dict[str, Any]] = []
    for fk, (label, desc) in FACTOR_LABELS.items():
        ics = ic_series[fk]
        lss = ls_series[fk]
        if not ics:
            continue
        mean_ic = sum(ics) / len(ics)
        var_ic = sum((x - mean_ic) ** 2 for x in ics) / len(ics)
        std_ic = math.sqrt(var_ic)
        ic_ir = (mean_ic / std_ic) if std_ic > 1e-9 else 0.0
        pos_ratio = sum(1 for x in ics if x > 0) / len(ics) * 100.0
        avg_ls = sum(lss) / len(lss) if lss else 0.0

        abs_ic = abs(mean_ic)
        if len(ics) < 5:
            verdict = "有效截面不足"
            suggested_dir = "desc" if mean_ic >= 0 else "asc"
        elif abs_ic >= 0.04 and abs(ic_ir) >= 0.35:
            verdict = "正向强因子" if mean_ic > 0 else "反向反转强因子"
            suggested_dir = "desc" if mean_ic > 0 else "asc"
        elif abs_ic >= 0.02:
            verdict = "温和有效（正向）" if mean_ic > 0 else "温和有效（反向）"
            suggested_dir = "desc" if mean_ic > 0 else "asc"
        else:
            verdict = "当前区间偏噪音"
            suggested_dir = "desc" if mean_ic >= 0 else "asc"

        report_rows.append(
            {
                "factor": fk,
                "label": label,
                "description": desc,
                "sample_periods": len(ics),
                "mean_rank_ic": round(mean_ic, 4),
                "ic_std": round(std_ic, 4),
                "ic_ir": round(ic_ir, 3),
                "ic_positive_rate_pct": round(pos_ratio, 1),
                "top_minus_bottom_pct": round(avg_ls, 2),
                "suggested_direction": suggested_dir,
                "verdict": verdict,
            }
        )

    report_rows.sort(key=lambda r: abs(r["ic_ir"]), reverse=True)
    return {
        "available": bool(report_rows),
        "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "forward_days": fwd,
        "step_days": step,
        "periods_evaluated": len(eval_dates),
        "universe_size": len(series_map),
        "date_range": f"{timeline[0]} ~ {timeline[-1]}" if timeline else "",
        "factors": report_rows,
    }


class Request(Input):
    forward_days: int = Field(5, ge=1, le=20, description="预测持有交易日数")
    lookback_days: int = Field(180, ge=60, le=360, description="历史检验窗口交易日数")
    universe_limit: int = Field(150, ge=30, le=260, description="抽样成熟标的池上限")


class FactorReport(BaseModel):
    factor: str
    label: str
    description: str
    sample_periods: int
    mean_rank_ic: float
    ic_std: float
    ic_ir: float
    ic_positive_rate_pct: float
    top_minus_bottom_pct: float
    suggested_direction: str
    verdict: str


class Result(BaseModel):
    available: bool
    message: str | None = None
    as_of: str | None = None
    forward_days: int | None = None
    step_days: int | None = None
    periods_evaluated: int | None = None
    universe_size: int | None = None
    date_range: str | None = None
    factors: list[FactorReport]


class FactorIcLabTool(BaseDataTool):
    """本地单因子横截面 RankIC / IC_IR / 分组多空有效性检验插件。"""

    tool_name: ClassVar[str] = "evaluate_factor_ic"
    label: ClassVar[str] = "本地单因子 RankIC / IC_IR 有效性实验室"
    category: ClassVar[str] = "screener"
    pages: ClassVar[tuple[str, ...]] = ("screener", "agents")
    tags: ClassVar[tuple[str, ...]] = ("因子IC", "RankIC", "IC_IR", "量化选股", "防过拟合", "插件")
    description: ClassVar[str] = (
        "基于本地 DuckDB 历史日线检验 6 类常见量价因子在未来 T+5/T+10 的横截面 Spearman RankIC、"
        "IC_IR 与 Top20%-Bottom20% 分组多空差，为多因子配权提供实证依据。"
    )
    input_model = Request
    result_model = Result
    timeout_sec: ClassVar[float] = 25.0

    grants = ('bars',)

    async def execute(self, container: Any, arguments: dict[str, Any]) -> dict[str, Any]:
        fwd = max(1, min(20, int(arguments.get("forward_days") or 5)))
        lookback = max(60, min(360, int(arguments.get("lookback_days") or 180)))
        limit_u = max(30, min(260, int(arguments.get("universe_limit") or 150)))

        lake = getattr(container, "lake", None)
        if lake is None:
            return {"available": False, "message": "数据湖未初始化", "factors": []}

        mature = await asyncio.to_thread(lake.list_mature_symbols, 60, 6000)
        if not mature:
            mature = await asyncio.to_thread(lake.list_covered_symbols)
        selected = ScreenerEngine.select_stratified_symbols(
            [s for s in mature if not s.startswith(("8", "4", "92"))], limit_u
        )
        if not selected:
            return {"available": False, "message": "本地 DuckDB 暂无成熟日线池", "factors": []}

        bars_map = await asyncio.to_thread(
            lake.get_daily_bars_batch, selected, limit_per_symbol=lookback + 40
        )

        def _convert_and_eval() -> dict[str, Any]:
            panel: dict[str, list[tuple[str, float, float]]] = {}
            for sym, df in bars_map.items():
                if df.is_empty():
                    continue
                dates = [str(d) for d in df["trade_date"].to_list()]
                closes = [float(x) for x in df["close"].to_list()]
                vols = [float(x) for x in df["volume"].to_list()]
                panel[sym] = list(zip(dates, closes, vols, strict=False))
            return evaluate_factors_panel(
                panel,
                forward_days=fwd,
                step_days=max(3, fwd),
                lookback_days=lookback,
            )

        return await asyncio.to_thread(_convert_and_eval)

    def summarize(self, result: dict[str, Any]) -> str:
        factors = result.get("factors") or []
        if not factors:
            return str(result.get("message") or "单因子 IC 检验样本不足")
        top = factors[0]
        return (
            f"本地 {result.get('universe_size', 0)} 股 T+{result.get('forward_days', 5)} 因子检验完成："
            f"最优因子「{top['label']}」RankIC={top['mean_rank_ic']:+.4f} / IC_IR={top['ic_ir']:+.2f}（{top['verdict']}）。"
        )


def register(manager: PluginManager) -> None:
    tool = FactorIcLabTool()
    manager.register(
        PluginDescriptor(
            plugin_id=tool.tool_name,
            name=tool.label,
            category=PluginCategory.TOOL,
            version="1.0.0",
            builtin=False,
            description=tool.description,
            author="AlphaPulse",
            instance=tool,
        )
    )
