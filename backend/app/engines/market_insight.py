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

import json
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
from app.engines.sentiment_reconciler import (
    ensure_sentiment_history_fresh,
    is_corrupt_sentiment_row,
)
from app.storage.models import DailyReviewSnapshot

if TYPE_CHECKING:
    from app.container import AppContainer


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


async def build_deep_market_insight(
    container: AppContainer,
    *,
    trade_date: str | None = None,
    lookback_days: int = 25,
) -> dict[str, Any]:
    """构建跨日大盘趋势、情绪周期演化、主线延续性与明日双剧本深度研判报告。"""
    target_dt = _parse_iso_date(trade_date)
    win = max(10, min(int(lookback_days), 60))
    cache_key = f"market:deep_insight:{target_dt.isoformat() if target_dt else 'latest'}:{win}"
    cached = await container.cache.get(cache_key)
    if cached is not None:
        return cached

    # 0. 按需轻量自检：如发现旧版脏行、空池全零行或近期已收盘日缺口，自动基于官方四池+本地全市场日线真实校准
    try:
        await ensure_sentiment_history_fresh(container, lookback_days=max(win, 45))
    except Exception:  # noqa: BLE001
        pass

    # 1. 一次性在 DuckDB 单线程执行器内并行提取多维历史序列（零阻塞事件循环）
    def _load_lake_bundle() -> dict[str, Any]:
        idx_symbols = ("000001.SH", "399006.SZ", "000300.SH", "000852.SH", "000688.SH")
        index_rows: dict[str, list[dict[str, Any]]] = {}
        for sym in idx_symbols:
            df = container.lake.get_daily_bars(
                sym, limit=65, end_date=target_dt, is_index=True, adjust="none"
            )
            if not df.is_empty():
                index_rows[sym] = df.to_dicts()

        sent_all = [
            r
            for r in container.lake.get_sentiment_history(limit=65)
            if not is_corrupt_sentiment_row(r)
        ]
        if target_dt is not None:
            t_str = target_dt.isoformat()
            sent_all = [r for r in sent_all if str(r.get("trade_date", ""))[:10] <= t_str]

        breadth_all = container.lake.get_market_breadth_history(limit=60)
        if target_dt is not None:
            t_str = target_dt.isoformat()
            breadth_all = [r for r in breadth_all if str(r.get("trade_date", ""))[:10] <= t_str]

        # 汇总近 12 个交易日全部宽基 ETF 每日净申购资金流
        etf_daily: list[dict[str, Any]] = []
        with container.lake._lock:
            date_clause = "AND trade_date <= ?" if target_dt is not None else ""
            params: list[Any] = [target_dt] if target_dt is not None else []
            cur = container.lake.conn.execute(
                f"""
                SELECT trade_date,
                       SUM(net_flow_yuan) / 1e8 AS net_flow_yi,
                       COUNT(DISTINCT symbol) AS etf_count
                FROM etf_share_daily
                WHERE COALESCE(source, 'legacy') != 'legacy' {date_clause}
                GROUP BY trade_date
                ORDER BY trade_date DESC
                LIMIT 12
                """,
                params,
            )
            rows = cur.fetchall()
            if not rows:
                cur = container.lake.conn.execute(
                    f"""
                    SELECT trade_date,
                           SUM(net_flow_yuan) / 1e8 AS net_flow_yi,
                           COUNT(DISTINCT symbol) AS etf_count
                    FROM etf_share_daily
                    WHERE 1=1 {date_clause}
                    GROUP BY trade_date
                    ORDER BY trade_date DESC
                    LIMIT 12
                    """,
                    params,
                )
                rows = cur.fetchall()
            for r in reversed(rows):
                etf_daily.append(
                    {
                        "trade_date": str(r[0])[:10],
                        "net_flow_yi": round(float(r[1] or 0.0), 2),
                        "etf_count": int(r[2] or 0),
                    }
                )

        # 期权 PCR 近期均值变化（若已有同步数据）
        opt_rows = container.lake.get_option_daily_stats_history(limit=15)
        if target_dt is not None:
            t_str = target_dt.isoformat()
            opt_rows = [r for r in opt_rows if str(r.get("trade_date", ""))[:10] <= t_str]

        return {
            "index_rows": index_rows,
            "sentiment": sent_all,
            "breadth": breadth_all,
            "etf_daily": etf_daily,
            "options": opt_rows,
        }

    bundle = await container.lake.run_async(_load_lake_bundle)

    # 2. 读取最近 7 个交易日复盘快照（提取主线板块延续性，纯本地 SQLite 毫秒级）
    async with container.db.read_session() as sess:
        stmt = select(DailyReviewSnapshot).order_by(DailyReviewSnapshot.trade_date.desc()).limit(10)
        if target_dt is not None:
            stmt = (
                select(DailyReviewSnapshot)
                .where(DailyReviewSnapshot.trade_date <= target_dt.isoformat())
                .order_by(DailyReviewSnapshot.trade_date.desc())
                .limit(10)
            )
        review_snaps = (await sess.execute(stmt)).scalars().all()

    # 3. 计算大盘多周期量价趋势与大小盘风格演进
    idx_rows_map: dict[str, list[dict[str, Any]]] = bundle["index_rows"]
    sh_m = _index_metrics(idx_rows_map.get("000001.SH", []))
    cyb_m = _index_metrics(idx_rows_map.get("399006.SZ", []))
    hs300_m = _index_metrics(idx_rows_map.get("000300.SH", []))
    zz1000_m = _index_metrics(idx_rows_map.get("000852.SH", []))
    kc50_m = _index_metrics(idx_rows_map.get("000688.SH", []))

    style_rotation: dict[str, Any] = {
        "label": "大小盘均衡轮动",
        "small_vs_large_5d": 0.0,
        "small_vs_large_20d": 0.0,
        "growth_vs_main_5d": 0.0,
        "switch_signal": "",
    }
    if zz1000_m and hs300_m:
        s_vs_l_5d = round(zz1000_m["ret_5d"] - hs300_m["ret_5d"], 2)
        s_vs_l_20d = round(zz1000_m["ret_20d"] - hs300_m["ret_20d"], 2)
        g_vs_m_5d = round((cyb_m["ret_5d"] - sh_m["ret_5d"]), 2) if (cyb_m and sh_m) else 0.0
        switch_sig = ""
        if s_vs_l_20d >= 2.0 and s_vs_l_5d <= -1.2:
            switch_sig = "风格正从中小盘向大盘权重切换（高低切换）"
        elif s_vs_l_20d <= -2.0 and s_vs_l_5d >= 1.2:
            switch_sig = "风格正从权重防御切回小盘成长活跃"

        if s_vs_l_5d >= 1.5:
            s_label = "中小盘活跃占优"
        elif s_vs_l_5d <= -1.5:
            s_label = "大盘权重护盘占优"
        else:
            s_label = "大小盘均衡轮动"
        style_rotation = {
            "label": s_label,
            "small_vs_large_5d": s_vs_l_5d,
            "small_vs_large_20d": s_vs_l_20d,
            "growth_vs_main_5d": g_vs_m_5d,
            "switch_signal": switch_sig,
        }

    # 4. 计算情绪周期动态斜率、30日历史分位、连板空间演化与「指数 vs 情绪」背离
    sent_hist: list[dict[str, Any]] = bundle["sentiment"]
    sent_cycle: dict[str, Any] = {
        "available": False,
        "days_count": len(sent_hist),
        "latest_date": "",
        "score": 50.0,
        "stage": "数据积累中",
        "score_delta_1d": 0.0,
        "score_delta_3d": 0.0,
        "score_delta_5d": 0.0,
        "score_percentile_30d": 50.0,
        "score_streak_days": 0,
        "max_board_latest": 0,
        "max_board_5d_peak": 0,
        "ladder_trend_label": "样本积累中",
        "cycle_inflection": "样本积累中",
        "prev_zt_premium_3d_avg": 0.0,
        "broken_rate_3d_avg": 0.0,
        "limit_up_3d_avg": 0.0,
        "limit_down_3d_avg": 0.0,
    }
    divergence: dict[str, Any] = {
        "type": "neutral",
        "label": "指数与情绪节奏基本同步",
        "tone": "info",
        "detail": "近3个交易日大盘涨跌与短线情绪温度方向一致，未出现明显顶底背离。",
    }

    if sent_hist:
        scores = [_safe_float(r.get("score"), 50.0) for r in sent_hist]
        boards = [int(_safe_float(r.get("max_continuous"), 0)) for r in sent_hist]
        lus = [int(_safe_float(r.get("limit_up_count"), 0)) for r in sent_hist]
        lds = [int(_safe_float(r.get("limit_down_count"), 0)) for r in sent_hist]
        brokens = [_safe_float(r.get("broken_board_rate"), 0.0) for r in sent_hist]
        prems = [_safe_float(r.get("prev_zt_premium"), 0.0) for r in sent_hist]

        cur_score = scores[-1]
        d1 = round(cur_score - scores[-2], 1) if len(scores) >= 2 else 0.0
        d3 = round(cur_score - scores[-min(4, len(scores))], 1) if len(scores) >= 2 else 0.0
        d5 = round(cur_score - scores[-min(6, len(scores))], 1) if len(scores) >= 2 else 0.0
        recent30 = scores[-30:]
        pct_rank = round(sum(1 for x in recent30 if x <= cur_score) / max(1, len(recent30)) * 100.0, 1)
        s_streak = _compute_delta_streak(scores[-8:], eps=0.8)

        cur_board = boards[-1]
        peak_3d = max(boards[-min(4, len(boards)) : -1], default=cur_board) if len(boards) >= 2 else cur_board
        peak_5d = max(boards[-min(5, len(boards)) :], default=cur_board)
        prev_5d_peak = max(boards[-min(6, len(boards)) : -1], default=cur_board) if len(boards) >= 2 else cur_board

        if cur_board >= 4 and cur_board > prev_5d_peak:
            ladder_trend = f"连板高度突破（打开至 {cur_board} 板）"
        elif peak_3d - cur_board >= 2:
            ladder_trend = f"高位连板断层（由 {peak_3d} 板回落至 {cur_board} 板）"
        elif peak_5d <= 3:
            ladder_trend = f"高度受压（近5日最高仅 {peak_5d} 板，宜低吸忌追高）"
        elif cur_board >= 4:
            ladder_trend = f"梯队稳定承接（维持 {cur_board} 板高度）"
        else:
            ladder_trend = f"低位试错酝酿（当前 {cur_board} 板）"

        recent_min_3d = min(scores[-min(4, len(scores)) :])
        lu_3d_avg = round(float(np.mean(lus[-3:])), 1)
        ld_3d_avg = round(float(np.mean(lds[-3:])), 1)
        prem_3d_avg = round(float(np.mean(prems[-3:])), 2)
        broken_3d_avg = round(float(np.mean(brokens[-3:])), 1)

        if recent_min_3d <= 35.0 and d1 >= 5.0 and (len(lds) < 2 or lds[-1] <= lds[-2]):
            inflection = "冰点后迎来修复拐点"
        elif cur_score <= 32.0 and d3 <= -6.0:
            inflection = "情绪下探冰点区间（酝酿左侧反转）"
        elif d3 <= -10.0 and (s_streak <= -2 or prem_3d_avg < 0):
            inflection = "连续退潮释放风险（忌盲目接飞刀）"
        elif cur_score >= 62.0 and d3 >= 7.0 and cur_board >= peak_3d:
            inflection = "情绪与连板同步升温（主升窗口）"
        elif cur_score >= 74.0 and (d1 < 2.0 or brokens[-1] >= 32.0):
            inflection = "情绪高位钝化/分歧加剧（防补跌）"
        elif d3 >= 6.0:
            inflection = "短线赚钱效应温和回暖"
        elif d3 <= -6.0:
            inflection = "短线赚钱效应逐步降温"
        else:
            inflection = "情绪围绕中枢拉锯震荡"

        sent_cycle = {
            "available": True,
            "days_count": len(sent_hist),
            "latest_date": str(sent_hist[-1].get("trade_date", ""))[:10],
            "score": round(cur_score, 1),
            "stage": str(sent_hist[-1].get("stage") or ""),
            "score_delta_1d": d1,
            "score_delta_3d": d3,
            "score_delta_5d": d5,
            "score_percentile_30d": pct_rank,
            "score_streak_days": s_streak,
            "max_board_latest": cur_board,
            "max_board_5d_peak": peak_5d,
            "ladder_trend_label": ladder_trend,
            "cycle_inflection": inflection,
            "prev_zt_premium_3d_avg": prem_3d_avg,
            "broken_rate_3d_avg": broken_3d_avg,
            "limit_up_3d_avg": lu_3d_avg,
            "limit_down_3d_avg": ld_3d_avg,
        }

        # 独家「指数 vs 情绪」3日背离识别
        idx_ret_3d = sh_m["ret_3d"] if sh_m else sum(_safe_float(r.get("index_pct_chg")) for r in sent_hist[-3:])
        if idx_ret_3d <= -0.5 and d3 >= 6.0:
            divergence = {
                "type": "bullish_divergence",
                "label": "指数弱、情绪先修复（底背离信号）",
                "tone": "up",
                "detail": (
                    f"近3日上证累计 {idx_ret_3d:+.2f}%，但短线情绪逆势回升 {d3:+.1f} 分（今日涨停 {lus[-1]} 家 / 跌停 {lds[-1]} 家），"
                    "说明活跃游资已先于指数止跌试错，通常领先大盘企稳半步。"
                ),
            }
        elif idx_ret_3d >= 0.5 and d3 <= -7.0:
            divergence = {
                "type": "bearish_divergence",
                "label": "指数强、情绪在退潮（顶背离警示）",
                "tone": "danger",
                "detail": (
                    f"近3日上证走强 {idx_ret_3d:+.2f}%，但短线情绪反降 {d3:+.1f} 分、近3日均炸板率 {broken_3d_avg:.1f}%，"
                    "呈现典型“权重护盘、题材派发”的赚指数不赚钱格局，高位接力风险显著放大。"
                ),
            }
        elif idx_ret_3d >= 0.8 and d3 >= 7.0:
            divergence = {
                "type": "bullish_resonance",
                "label": "指数与情绪同步走强（共振上攻）",
                "tone": "up",
                "detail": (
                    f"近3日上证涨 {idx_ret_3d:+.2f}% 且情绪升温 {d3:+.1f} 分，指数权重与连板赚钱效应形成正向共振，"
                    "是短线胜率最高的做多窗口。"
                ),
            }
        elif idx_ret_3d <= -0.8 and d3 <= -7.0:
            divergence = {
                "type": "bearish_resonance",
                "label": "指数与情绪双杀退潮（共振防守）",
                "tone": "danger",
                "detail": (
                    f"近3日上证跌 {idx_ret_3d:+.2f}% 且情绪下滑 {d3:+.1f} 分，指数与赚钱效应同步走弱，"
                    "务必严控仓位，耐心等待情绪触及冰点后再看左侧修复。"
                ),
            }

    # 5. 5 日题材主线延续性追踪（识别真主线 vs 电风扇一日游）
    theme_days: dict[str, list[str]] = {}
    recent_snaps_chron = list(reversed(review_snaps[:6]))
    latest_snap_themes: set[str] = set()
    for snap_idx, snap in enumerate(recent_snaps_chron):
        td = str(snap.trade_date)[:10]
        try:
            sm = json.loads(snap.summary_json or "{}")
        except json.JSONDecodeError:
            sm = {}
        day_themes: set[str] = set()
        for sec in (sm.get("top_sectors") or [])[:5]:
            nm = str(sec.get("name") or sec.get("theme") or "").strip()
            if nm and nm not in ("A股标的", "活跃标的", "A股涨停"):
                day_themes.add(nm)
        for grp in (sm.get("ladder_summary") or [])[:4]:
            for st in (grp.get("stocks") or [])[:3]:
                nm = str(st.get("theme") or "").strip()
                if nm and nm not in ("A股标的", "活跃标的", "A股涨停"):
                    day_themes.add(nm)
        for th in day_themes:
            theme_days.setdefault(th, []).append(td)
        if snap_idx == len(recent_snaps_chron) - 1:
            latest_snap_themes = day_themes

    snap_days_cnt = len(recent_snaps_chron)
    persistent: list[dict[str, Any]] = []
    emerging: list[dict[str, Any]] = []
    fading: list[dict[str, Any]] = []
    for th, d_list in sorted(theme_days.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        in_latest = th in latest_snap_themes
        cnt = len(d_list)
        item = {"theme": th, "days": cnt, "in_latest": in_latest, "last_date": d_list[-1]}
        if cnt >= 3 and in_latest:
            persistent.append(item)
        elif cnt <= 2 and in_latest:
            emerging.append(item)
        elif cnt >= 2 and not in_latest:
            fading.append(item)

    if snap_days_cnt < 2:
        rotation_label = "主线跟踪样本积累中（需至少2个复盘日）"
    elif len(persistent) >= 2:
        rotation_label = "主线清晰持续（资金抱团核心方向）"
    elif len(persistent) == 1:
        rotation_label = f"单主线领衔（{persistent[0]['theme']}）+ 支线轮动"
    else:
        rotation_label = "快速轮动（电风扇行情，切忌追高当日高潮板块）"

    theme_continuity = {
        "window_days": snap_days_cnt,
        "rotation_label": rotation_label,
        "persistent": persistent[:5],
        "emerging": emerging[:5],
        "fading": fading[:4],
    }

    # 6. 聪明钱与全市场宽度多日暗线印证
    etf_daily: list[dict[str, Any]] = bundle["etf_daily"]
    etf_net_5d = round(sum(x["net_flow_yi"] for x in etf_daily[-5:]), 2) if etf_daily else 0.0
    etf_net_10d = round(sum(x["net_flow_yi"] for x in etf_daily[-10:]), 2) if etf_daily else 0.0
    etf_inflow_days = sum(1 for x in etf_daily[-5:] if x["net_flow_yi"] > 0)

    breadth_hist: list[dict[str, Any]] = bundle["breadth"]
    b_ma20 = round(_safe_float(breadth_hist[-1].get("pct_above_ma20")), 1) if breadth_hist else None
    breadth_as_of = str(breadth_hist[-1].get("trade_date", ""))[:10] if breadth_hist else ""
    ref_latest_dt = (
        sent_cycle["latest_date"]
        or (sh_m["as_of"] if sh_m else "")
        or trading_calendar.today_cn().isoformat()
    )
    sh_dates_ordered = [str(r.get("trade_date", ""))[:10] for r in idx_rows_map.get("000001.SH", [])]
    breadth_lag_days = 0
    if breadth_as_of and ref_latest_dt and breadth_as_of < ref_latest_dt:
        if breadth_as_of in sh_dates_ordered and ref_latest_dt in sh_dates_ordered:
            breadth_lag_days = max(
                0, sh_dates_ordered.index(ref_latest_dt) - sh_dates_ordered.index(breadth_as_of)
            )
        else:
            b_d = _parse_iso_date(breadth_as_of)
            r_d = _parse_iso_date(ref_latest_dt)
            if b_d and r_d:
                breadth_lag_days = max(0, (r_d - b_d).days)
    breadth_is_stale = bool(breadth_as_of and breadth_lag_days >= 2)
    b_ma20_5d_delta = (
        round(_safe_float(breadth_hist[-1].get("pct_above_ma20")) - _safe_float(breadth_hist[-min(6, len(breadth_hist))].get("pct_above_ma20")), 1)
        if len(breadth_hist) >= 2
        else 0.0
    )
    nh_nl_latest = int(_safe_float(breadth_hist[-1].get("nh_nl_diff"), 0)) if breadth_hist else 0

    # 期权隐波/PCR 多日暗线印证（优先 510050 / 510300，无数据自动略过）
    opt_rows: list[dict[str, Any]] = bundle.get("options") or []
    opt_pcr_latest: float | None = None
    opt_qvix_latest: float | None = None
    opt_qvix_delta_5d: float | None = None
    if opt_rows:
        preferred = [r for r in opt_rows if str(r.get("underlying") or "").startswith(("510050", "510300"))]
        src_opt = preferred or opt_rows
        by_dt_pcr: dict[str, list[float]] = {}
        by_dt_qvix: dict[str, list[float]] = {}
        for r in src_opt:
            td_o = str(r.get("trade_date", ""))[:10]
            pcr_v = _safe_float(r.get("volume_pcr"), -1.0)
            if pcr_v > 0:
                by_dt_pcr.setdefault(td_o, []).append(pcr_v)
            if r.get("qvix") is not None:
                qv = _safe_float(r.get("qvix"), -1.0)
                if qv > 0:
                    by_dt_qvix.setdefault(td_o, []).append(qv)
        if by_dt_pcr:
            last_pcr_dt = sorted(by_dt_pcr.keys())[-1]
            opt_pcr_latest = round(float(np.mean(by_dt_pcr[last_pcr_dt])), 2)
        if by_dt_qvix:
            q_dates = sorted(by_dt_qvix.keys())
            opt_qvix_latest = round(float(np.mean(by_dt_qvix[q_dates[-1]])), 2)
            if len(q_dates) >= 2:
                prev_qvix = float(np.mean(by_dt_qvix[q_dates[-min(6, len(q_dates))]]))
                opt_qvix_delta_5d = round(opt_qvix_latest - prev_qvix, 2)

    smart_money_note_parts: list[str] = []
    if etf_daily:
        if etf_net_5d >= 30.0:
            smart_money_note_parts.append(
                f"宽基 ETF 近5日累计净申购 {etf_net_5d:+.1f} 亿（{etf_inflow_days}/5日净流入），长线托底资金持续进场"
            )
        elif etf_net_5d <= -30.0:
            smart_money_note_parts.append(
                f"宽基 ETF 近5日累计净赎回 {etf_net_5d:+.1f} 亿，大资金阶段性兑现偏谨慎"
            )
        else:
            smart_money_note_parts.append(
                f"宽基 ETF 近5日净变动 {etf_net_5d:+.1f} 亿，机构权重仓位保持平稳"
            )
    if b_ma20 is not None:
        zone_txt = (
            "处于历史超跌区间（易触发反弹）"
            if b_ma20 <= 25.0
            else "处于过热高位（防广度见顶）"
            if b_ma20 >= 78.0
            else "位于健康震荡带"
        )
        stale_note = (
            f"（截至 {breadth_as_of}，已滞后 {breadth_lag_days} 个交易日，后台正在自动补齐最新全市场日线）"
            if breadth_is_stale
            else f"（近5日变化 {b_ma20_5d_delta:+.1f}%）"
        )
        smart_money_note_parts.append(
            f"站上20日线个股占比 {b_ma20:.1f}%{stale_note}，{zone_txt}"
        )
    if opt_qvix_latest is not None:
        q_delta_txt = f"（近5日 {opt_qvix_delta_5d:+.2f}）" if opt_qvix_delta_5d is not None else ""
        pcr_txt = f"、成交 PCR {opt_pcr_latest:.2f}" if opt_pcr_latest is not None else ""
        smart_money_note_parts.append(f"期权恐慌指数 QVIX {opt_qvix_latest:.2f}{q_delta_txt}{pcr_txt}")

    smart_money = {
        "etf_net_5d_yi": etf_net_5d,
        "etf_net_10d_yi": etf_net_10d,
        "etf_inflow_days_5d": etf_inflow_days,
        "pct_above_ma20": b_ma20,
        "pct_above_ma20_as_of": breadth_as_of,
        "breadth_is_stale": breadth_is_stale,
        "pct_above_ma20_delta_5d": b_ma20_5d_delta,
        "nh_nl_diff": nh_nl_latest,
        "option_volume_pcr": opt_pcr_latest,
        "option_qvix": opt_qvix_latest,
        "option_qvix_delta_5d": opt_qvix_delta_5d,
        "summary": "；".join(smart_money_note_parts) if smart_money_note_parts else "中线资金与市场宽度序列持续积累中。",
    }

    # 7. 合成独到定调（headline）、4 条跨日深研看点与明日双情境条件剧本
    insights: list[dict[str, Any]] = []

    if sh_m:
        streak_txt = (
            f"连涨 {sh_m['streak_days']} 日"
            if sh_m["streak_days"] >= 2
            else f"连跌 {abs(sh_m['streak_days'])} 日"
            if sh_m["streak_days"] <= -2
            else f"今日 {sh_m['ret_1d']:+.2f}%"
        )
        idx_tone = (
            "up"
            if sh_m["trend_phase"] == "多头趋势延续" and sh_m["vol_vs_ma5_pct"] >= -5
            else "danger"
            if sh_m["trend_phase"] == "中期破位承压"
            else "warn"
            if "分歧" in sh_m["vol_price_label"] or "缺量" in sh_m["vol_price_label"]
            else "accent"
        )
        style_extra = f"；{style_rotation['switch_signal']}" if style_rotation["switch_signal"] else f"；近5日{style_rotation['label']}（中证1000 相对 沪深300 {style_rotation['small_vs_large_5d']:+.2f}%）"
        insights.append(
            {
                "category": "大盘趋势与量价",
                "title": f"{sh_m['trend_phase']} · {sh_m['vol_price_label']}",
                "verdict": f"上证 {streak_txt}（近5日 {sh_m['ret_5d']:+.2f}% / 近20日 {sh_m['ret_20d']:+.2f}%），距20日线 {sh_m['dist_ma20_pct']:+.2f}%。",
                "evidence": f"{sh_m['vol_price_note'].rstrip('。；')}{style_extra}。",
                "action_hint": (
                    "趋势与量能共振向好，回踩5日/10日线分歧可积极参与主线核心。"
                    if idx_tone == "up"
                    else "破位弱势下降低出手机会成本，只盯强抗跌品种或等待放量反包。"
                    if idx_tone == "danger"
                    else "切勿在无量反抽或放量滞涨段盲目追高，优先做回踩低吸与高低切。"
                ),
                "tone": idx_tone,
            }
        )

    if sent_cycle["available"]:
        sc_tone = (
            "up"
            if divergence["type"] in ("bullish_divergence", "bullish_resonance")
            or "拐点" in sent_cycle["cycle_inflection"]
            or "主升" in sent_cycle["cycle_inflection"]
            else "danger"
            if divergence["type"] in ("bearish_divergence", "bearish_resonance")
            or "退潮" in sent_cycle["cycle_inflection"]
            else "warn"
            if "钝化" in sent_cycle["cycle_inflection"]
            else "accent"
        )
        insights.append(
            {
                "category": "连板梯队与情绪周期",
                "title": f"{sent_cycle['cycle_inflection']} · {sent_cycle['ladder_trend_label']}",
                "verdict": (
                    f"情绪温度 {sent_cycle['score']} 分（近30日 {sent_cycle['score_percentile_30d']:.0f}% 分位，"
                    f"近3日变化 {sent_cycle['score_delta_3d']:+.1f} 分），近3日昨涨停平均溢价 {sent_cycle['prev_zt_premium_3d_avg']:+.2f}%。"
                ),
                "evidence": divergence["detail"],
                "action_hint": (
                    "短线容错率偏低，放弃中位跟风杂毛，紧盯空间最高标或等情绪重新回暖。"
                    if sc_tone == "danger"
                    else "高标情绪已热，去弱留强、只做前排核心换手板，防缩量一致后次日闷杀。"
                    if sc_tone == "warn"
                    else "短线资金正在回流或试错，可围绕新启动题材的 1进2 / 核心换手龙头布局。"
                ),
                "tone": sc_tone,
            }
        )

    th_names = "、".join(x["theme"] for x in persistent[:3]) if persistent else "暂无连续3日霸榜方向"
    em_names = "、".join(x["theme"] for x in emerging[:3]) if emerging else "无明显新发酵支线"
    fade_names = "、".join(x["theme"] for x in fading[:2]) if fading else "暂无明显退潮旧主线"
    insights.append(
        {
            "category": "板块主线延续性",
            "title": rotation_label,
            "verdict": f"近 {snap_days_cnt} 个复盘日持续活跃：{th_names}；新发酵：{em_names}。",
            "evidence": f"前期活跃但今日掉出前排方向：{fade_names}。主线持续天数决定了是否值得做波段接力。",
            "action_hint": (
                "真主线持续性确立，分歧回调日低吸主线容量中军或前排龙头胜率最高。"
                if persistent
                else "电风扇快速轮动期忌追当日高潮板块，更适合埋伏低位异动或等新主线走出持续性。"
            ),
            "tone": "up" if len(persistent) >= 2 else "warn" if snap_days_cnt >= 2 and not persistent else "accent",
        }
    )

    sm_tone = (
        "up"
        if (etf_net_5d >= 30.0 or (b_ma20 is not None and b_ma20 <= 25.0 and etf_net_5d >= 0))
        else "danger"
        if (etf_net_5d <= -30.0 and b_ma20_5d_delta < -5.0)
        else "accent"
    )
    insights.append(
        {
            "category": "大资金与市场宽度",
            "title": (
                "大资金逆势托底吸筹"
                if etf_net_5d >= 30.0 and sh_m and sh_m["ret_5d"] <= 0
                else "机构资金稳步流入"
                if etf_net_5d >= 30.0
                else "机构资金偏谨慎兑现"
                if etf_net_5d <= -30.0
                else "筹码结构温和拉锯"
            ),
            "verdict": smart_money["summary"],
            "evidence": (
                f"近10日宽基 ETF 累计净流 {etf_net_10d:+.1f} 亿；全市场创新高-创新低差值 {nh_nl_latest:+d} 只。"
            ),
            "action_hint": (
                "指数虽弱但长线宽基托底明显，非理性急跌往往是优质趋势股的左侧低吸良机。"
                if etf_net_5d >= 30.0 and sh_m and sh_m["ret_5d"] <= 0
                else "留意中线广度回落风险，仓位向业绩扎实或高辨识度核心集中。"
                if sm_tone == "danger"
                else "维持均衡仓位，以个股自身量价结构与止损纪律为主。"
            ),
            "tone": sm_tone,
        }
    )

    # 综合定调与立场标签
    if divergence["type"] == "bullish_resonance" and sh_m and sh_m["trend_phase"] == "多头趋势延续":
        stance_tag, stance_tone = "共振偏多", "up"
    elif divergence["type"] == "bullish_divergence":
        stance_tag, stance_tone = "左侧试错", "up"
    elif divergence["type"] in ("bearish_resonance", "bearish_divergence") or (
        sh_m and sh_m["trend_phase"] == "中期破位承压"
    ):
        stance_tag, stance_tone = "防守控仓", "danger"
    elif sent_cycle["available"] and sent_cycle["score"] >= 74.0:
        stance_tag, stance_tone = "高位防分歧", "warn"
    else:
        stance_tag, stance_tone = "精选结构", "accent"

    if sh_m and sent_cycle["available"]:
        headline = (
            f"大盘处于「{sh_m['trend_phase']}·{sh_m['vol_price_label']}」，"
            f"短线情绪「{sent_cycle['cycle_inflection']}」——{divergence['label']}。"
        )
    elif sh_m:
        headline = f"大盘近5日 {sh_m['ret_5d']:+.2f}%（{sh_m['trend_phase']}），量价呈现「{sh_m['vol_price_label']}」。"
    else:
        headline = "本地多日历史数据持续沉淀中，同步完整指数与情绪序列后将自动生成跨日深度研判。"

    # 明日双情境推演剧本（具体可量化触发条件）
    ma20_ref = f"{sh_m['ma20']:.1f}" if sh_m else "20日均线"
    board_ref = max(3, sent_cycle["max_board_latest"])
    playbook = {
        "bull_case": {
            "title": "转强确认剧本（满足条件再加仓）",
            "trigger": (
                f"明日早盘前 30 分钟两市量能同比放量 ≥10%，上证稳守 {ma20_ref} 上方，"
                f"且连板空间维持 ≥{board_ref} 板、跌停家数收敛至 10 家以内。"
            ),
            "action": (
                f"顺势聚焦持续主线（{th_names}）的前排换手核心或回踩 5 日线的趋势中军，拒绝后排补涨杂毛。"
                if persistent
                else "紧盯早盘 09:25 竞价最先放量走强的新题材前排 1–2 只核心龙头，快进快出不恋战。"
            ),
        },
        "bear_case": {
            "title": "走弱防守剧本（触发证伪即降仓）",
            "trigger": (
                f"若明日早盘继续缩量或高标龙头竞价直接核按钮低开，跌停家数快速扩大且上证跌破 {ma20_ref} 无法收回。"
            ),
            "action": "管住手不接高位分歧盘，对持仓中跌破预设止损线或放量破 5 日线的弱势股果断减仓，保留现金等情绪回踩冰点。",
        },
    }

    # 8. 组装近 N 日多维联动走势图序列（大盘 + 情绪 + 连板高度 + 广度）
    sh_by_dt = {str(r.get("trade_date", ""))[:10]: r for r in idx_rows_map.get("000001.SH", [])}
    sent_by_dt = {str(r.get("trade_date", ""))[:10]: r for r in sent_hist}
    breadth_by_dt = {str(r.get("trade_date", ""))[:10]: r for r in breadth_hist}
    all_dates = sorted(set(sh_by_dt.keys()) | set(sent_by_dt.keys()))[-win:]

    series: list[dict[str, Any]] = []
    source_breakdown: dict[str, int] = {}
    missing_sentiment_dates: list[str] = []
    for dt_s in all_dates:
        sr = sh_by_dt.get(dt_s)
        se = sent_by_dt.get(dt_s)
        br = breadth_by_dt.get(dt_s)
        se_src = str(se.get("source") or "live") if se else ""
        if se:
            source_breakdown[se_src] = source_breakdown.get(se_src, 0) + 1
        else:
            missing_sentiment_dates.append(dt_s)
        raw_up = _safe_float(se.get("up_ratio"), -1.0) if se else -1.0
        series.append(
            {
                "trade_date": dt_s,
                "sh_close": round(_safe_float(sr.get("close")), 2) if sr else None,
                "sh_pct_chg": round(_safe_float(sr.get("pct_chg")), 2)
                if sr
                else (round(_safe_float(se.get("index_pct_chg")), 2) if se else None),
                "sh_amount_yi": round(_safe_float(sr.get("amount")) / 1e8, 1) if sr and _safe_float(sr.get("amount")) > 0 else None,
                "sentiment_score": round(_safe_float(se.get("score")), 1) if se else None,
                "sentiment_stage": str(se.get("stage") or "") if se else "",
                "sentiment_source": se_src,
                "max_board": int(_safe_float(se.get("max_continuous"), 0)) if se else None,
                "limit_up": int(_safe_float(se.get("limit_up_count"), 0)) if se else None,
                "limit_down": int(_safe_float(se.get("limit_down_count"), 0)) if se else None,
                "broken_rate": round(_safe_float(se.get("broken_board_rate")), 1) if se else None,
                "up_ratio": round(raw_up, 1) if raw_up >= 0.0 else None,
                "pct_above_ma20": round(_safe_float(br.get("pct_above_ma20")), 1) if br else None,
            }
        )

    as_of_date = (
        sent_cycle["latest_date"]
        or (sh_m["as_of"] if sh_m else "")
        or trading_calendar.today_cn().isoformat()
    )
    payload = {
        "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "trade_date": as_of_date,
        "lookback_days": len(series),
        "stance_tag": stance_tag,
        "stance_tone": stance_tone,
        "headline": headline,
        "divergence": divergence,
        "index_trend": {
            "sh": sh_m,
            "cyb": cyb_m,
            "hs300": hs300_m,
            "zz1000": zz1000_m,
            "kc50": kc50_m,
            "style_rotation": style_rotation,
        },
        "sentiment_cycle": sent_cycle,
        "theme_continuity": theme_continuity,
        "smart_money": smart_money,
        "insights": insights,
        "playbook": playbook,
        "series": series,
        "data_quality": {
            "verified_sentiment_days": len(series) - len(missing_sentiment_dates),
            "window_trading_days": len(series),
            "missing_sentiment_dates": missing_sentiment_dates,
            "source_breakdown": source_breakdown,
            "breadth_as_of": breadth_as_of,
            "breadth_is_stale": breadth_is_stale,
        },
    }
    ttl = 15.0 if trading_calendar.is_market_live() else 45.0
    await container.cache.set(cache_key, payload, ttl_seconds=ttl)
    return payload
