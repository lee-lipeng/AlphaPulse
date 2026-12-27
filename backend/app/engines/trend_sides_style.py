from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.core.calendar import trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import polars as pl

else:
    pl = lazy_module("polars")


class TrendAndSidesEngineStyleMixin:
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
