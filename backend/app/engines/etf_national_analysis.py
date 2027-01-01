from __future__ import annotations

import asyncio
from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.operations.scope import observing
from app.storage.models import NationalTeamHolding

from .etf_national_common import (
    _CTX_FORCE_REFRESH,
    BROAD_ETF_CATALOG,
)


class NationalEtfEngineAnalysisMixin:
    # =========================================================================
    # 3.5 宽基 ETF 当日成交量与过去 20 日均量实时对比及爆量排行
    # =========================================================================
    def _build_volume_surge_analysis(
        self,
        etf_rows: list[dict[str, Any]],
        *,
        as_of: str,
        session: str,
        elapsed_minutes: int,
        is_intraday_projected: bool,
        projection_factor: float,
    ) -> dict[str, Any]:
        """汇总 18 只宽基 ETF 当日实时成交量与过去 20 日日均成交量对比，并按爆量倍数降序排行。"""
        ranked_raw = sorted(
            etf_rows,
            key=lambda r: (
                float(r.get("volume_surge_ratio_20d") or 0.0),
                float(r.get("volume_ratio_actual_20d") or 0.0),
                float(r.get("volume") or 0.0),
            ),
            reverse=True,
        )

        items: list[dict[str, Any]] = []
        idx_map: dict[str, dict[str, Any]] = {}
        total_vol = 0.0
        total_proj_vol = 0.0
        total_avg_vol_20d = 0.0
        total_amt = 0.0
        total_proj_amt = 0.0
        total_proj_amt_with_base = 0.0
        total_avg_amt_20d = 0.0
        extreme_cnt = 0
        significant_cnt = 0
        expand_cnt = 0
        shrink_cnt = 0

        for rank, row in enumerate(ranked_raw, start=1):
            vol = float(row.get("volume") or 0.0)
            proj_vol = float(row.get("projected_volume") or 0.0)
            avg_vol_20d = float(row.get("avg_volume_20d") or 0.0)
            amt = float(row.get("amount") or 0.0)
            proj_amt = float(row.get("projected_amount") or 0.0)
            raw_avg_amt = row.get("avg_amount_20d")
            avg_amt_20d = float(raw_avg_amt) if (raw_avg_amt is not None and float(raw_avg_amt) > 0) else None
            surge_ratio = float(row.get("volume_surge_ratio_20d") or 0.0)
            actual_ratio = float(row.get("volume_ratio_actual_20d") or 0.0)

            total_vol += vol
            total_proj_vol += proj_vol
            total_avg_vol_20d += avg_vol_20d
            total_amt += amt
            total_proj_amt += proj_amt
            if avg_amt_20d is not None:
                total_avg_amt_20d += avg_amt_20d
                total_proj_amt_with_base += proj_amt

            if surge_ratio >= 2.5:
                extreme_cnt += 1
            if surge_ratio >= 1.8:
                significant_cnt += 1
            if surge_ratio >= 1.3:
                expand_cnt += 1
            elif 0 < surge_ratio < 0.75:
                shrink_cnt += 1

            items.append(
                {
                    "surge_rank": rank,
                    "symbol": row["symbol"],
                    "name": row["name"],
                    "index_name": row["index_name"],
                    "style": row["style"],
                    "national_core": bool(row.get("national_core")),
                    "price": row["price"],
                    "pct_chg": row["pct_chg"],
                    "volume": round(vol, 2),
                    "projected_volume": round(proj_vol, 2),
                    "avg_volume_20d": round(avg_vol_20d, 2),
                    "volume_delta_20d": float(row.get("volume_delta_20d") or 0.0),
                    "volume_ratio_actual_20d": actual_ratio,
                    "volume_surge_ratio_20d": surge_ratio,
                    "volume_surge_pct_20d": float(row.get("volume_surge_pct_20d") or 0.0),
                    "amount": round(amt, 2),
                    "projected_amount": round(proj_amt, 2),
                    "avg_amount_20d": round(avg_amt_20d, 2) if avg_amt_20d is not None else None,
                    "amount_ratio_actual_20d": row.get("amount_ratio_actual_20d"),
                    "amount_surge_ratio_20d": row.get("amount_surge_ratio_20d"),
                    "volume_baseline_days": int(row.get("volume_baseline_days") or 0),
                    "surge_level": str(row.get("surge_level") or "暂无成交"),
                    "volume_price_signal": str(row.get("volume_price_signal") or "量价平稳"),
                    "tail_surge_multiple": row.get("tail_surge_multiple"),
                }
            )

            idx_key = str(row["index_name"])
            bucket = idx_map.setdefault(
                idx_key,
                {
                    "index_name": idx_key,
                    "style": row["style"],
                    "etf_count": 0,
                    "volume": 0.0,
                    "projected_volume": 0.0,
                    "avg_volume_20d": 0.0,
                    "amount": 0.0,
                    "projected_amount": 0.0,
                    "proj_amount_with_base": 0.0,
                    "avg_amount_20d": 0.0,
                    "lead_symbol": row["symbol"],
                    "lead_name": row["name"],
                    "_lead_surge": -1.0,
                    "_pct_weighted_num": 0.0,
                    "_pct_weighted_den": 0.0,
                },
            )
            bucket["etf_count"] += 1
            bucket["volume"] += vol
            bucket["projected_volume"] += proj_vol
            bucket["avg_volume_20d"] += avg_vol_20d
            bucket["amount"] += amt
            bucket["projected_amount"] += proj_amt
            if avg_amt_20d is not None:
                bucket["avg_amount_20d"] += avg_amt_20d
                bucket["proj_amount_with_base"] += proj_amt
            weight = amt if amt > 0 else max(vol, 1.0)
            bucket["_pct_weighted_num"] += float(row.get("pct_chg") or 0.0) * weight
            bucket["_pct_weighted_den"] += weight
            if surge_ratio > bucket["_lead_surge"]:
                bucket["_lead_surge"] = surge_ratio
                bucket["lead_symbol"] = row["symbol"]
                bucket["lead_name"] = row["name"]

        by_index: list[dict[str, Any]] = []
        for b in idx_map.values():
            avg_v = b["avg_volume_20d"]
            avg_a = b["avg_amount_20d"]
            act_r = round(b["volume"] / avg_v, 2) if avg_v > 0 else 0.0
            srg_r = round(b["projected_volume"] / avg_v, 2) if avg_v > 0 else 0.0
            srg_pct = round((srg_r - 1.0) * 100.0, 1) if (avg_v > 0 and b["volume"] > 0) else 0.0
            amt_srg = round(b["proj_amount_with_base"] / avg_a, 2) if avg_a > 0 else None
            avg_pct = (
                round(b["_pct_weighted_num"] / b["_pct_weighted_den"], 2)
                if b["_pct_weighted_den"] > 0
                else 0.0
            )
            lvl, vp_sig = _classify_volume_surge(srg_r, avg_pct, b["volume"] > 0 and avg_v > 0)
            by_index.append(
                {
                    "index_name": b["index_name"],
                    "style": b["style"],
                    "etf_count": b["etf_count"],
                    "lead_symbol": b["lead_symbol"],
                    "lead_name": b["lead_name"],
                    "avg_pct_chg": avg_pct,
                    "volume": round(b["volume"], 2),
                    "projected_volume": round(b["projected_volume"], 2),
                    "avg_volume_20d": round(avg_v, 2),
                    "volume_delta_20d": round(b["projected_volume"] - avg_v, 2)
                    if (avg_v > 0 and b["volume"] > 0)
                    else 0.0,
                    "volume_ratio_actual_20d": act_r,
                    "volume_surge_ratio_20d": srg_r,
                    "volume_surge_pct_20d": srg_pct,
                    "amount": round(b["amount"], 2),
                    "projected_amount": round(b["projected_amount"], 2),
                    "avg_amount_20d": round(avg_a, 2) if avg_a > 0 else None,
                    "amount_surge_ratio_20d": amt_srg,
                    "surge_level": lvl,
                    "volume_price_signal": vp_sig,
                }
            )
        by_index.sort(
            key=lambda x: (
                float(x["volume_surge_ratio_20d"]),
                float(x["volume_ratio_actual_20d"]),
                float(x["volume"]),
            ),
            reverse=True,
        )
        for rank, item in enumerate(by_index, start=1):
            item["surge_rank"] = rank

        overall_actual_ratio = (
            round(total_vol / total_avg_vol_20d, 2) if total_avg_vol_20d > 0 else 0.0
        )
        overall_surge_ratio = (
            round(total_proj_vol / total_avg_vol_20d, 2) if total_avg_vol_20d > 0 else 0.0
        )
        overall_surge_pct = (
            round((overall_surge_ratio - 1.0) * 100.0, 1)
            if (total_avg_vol_20d > 0 and total_vol > 0)
            else 0.0
        )
        overall_amt_surge_ratio = (
            round(total_proj_amt_with_base / total_avg_amt_20d, 2)
            if total_avg_amt_20d > 0
            else None
        )
        top_item = items[0] if items else None
        progress_pct = round(elapsed_minutes / 240.0 * 100.0, 1) if elapsed_minutes > 0 else 0.0

        return {
            "as_of": as_of,
            "updated_at": datetime.now(CN_TZ).strftime("%H:%M:%S"),
            "session": session,
            "elapsed_minutes": int(elapsed_minutes),
            "total_minutes": 240,
            "intraday_progress_pct": progress_pct,
            "is_intraday_projected": bool(is_intraday_projected),
            "projection_factor": round(projection_factor, 4),
            "baseline_days": 20,
            "sort_by": "volume_surge_ratio_20d",
            "summary": {
                "total_volume": round(total_vol, 2),
                "total_projected_volume": round(total_proj_vol, 2),
                "total_avg_volume_20d": round(total_avg_vol_20d, 2),
                "overall_volume_ratio_actual_20d": overall_actual_ratio,
                "overall_volume_surge_ratio_20d": overall_surge_ratio,
                "overall_volume_surge_pct_20d": overall_surge_pct,
                "total_amount": round(total_amt, 2),
                "total_projected_amount": round(total_proj_amt, 2),
                "total_avg_amount_20d": round(total_avg_amt_20d, 2) if total_avg_amt_20d > 0 else None,
                "overall_amount_surge_ratio_20d": overall_amt_surge_ratio,
                "extreme_surge_count": extreme_cnt,
                "significant_surge_count": significant_cnt,
                "expand_count": expand_cnt,
                "shrink_count": shrink_cnt,
                "top_surge_symbol": top_item["symbol"] if top_item else "",
                "top_surge_name": top_item["name"] if top_item else "",
                "top_surge_ratio": top_item["volume_surge_ratio_20d"] if top_item else 0.0,
            },
            "items": items,
            "by_index": by_index,
        }

    # =========================================================================
    # 4. 国家队深度动向推演模型（阶段识别 · 波段成本锚 · 异常出手时间轴 · 风格结构）
    # =========================================================================
    def _build_national_team_deep_analysis(
        self,
        etf_rows: list[dict[str, Any]],
        series_by_symbol: dict[str, list[dict[str, Any]]],
        window_days: int,
        holdings_latest: list[dict[str, Any]],
        holdings_timeline: list[dict[str, Any]],
        intervention_score: float,
    ) -> dict[str, Any]:
        """基于交易所真实份额序列与多季度季报，推演模拟国家队真实仓位水位、成本锚、阶段动向与风格偏好。"""
        core_metas = [m for m in BROAD_ETF_CATALOG if m["national_core"]]
        row_map = {r["symbol"]: r for r in etf_rows}

        # 1) 核心护盘锚 ETF 逐只仓位水位与波段增持估算成本线
        cost_anchors: list[dict[str, Any]] = []
        core_flow_5d_yi = 0.0
        core_flow_20d_yi = 0.0
        core_flow_60d_yi = 0.0
        core_aum_yi = 0.0

        # 按日期汇总核心护盘锚 8 只 ETF 的每日净申赎与同步方向（用于识别疑似集体出手动向）
        core_daily: dict[str, dict[str, Any]] = {}

        for meta in core_metas:
            sym = meta["symbol"]
            row = row_map.get(sym)
            raw_series = series_by_symbol.get(sym) or []
            sliced = raw_series[-window_days:] if len(raw_series) > window_days else raw_series
            if not sliced or not row:
                continue

            core_flow_5d_yi += float(row["net_flow_5d"]) / 1e8
            core_flow_20d_yi += float(row["net_flow_20d"]) / 1e8
            core_flow_60d_yi += float(row["net_flow_60d"]) / 1e8
            core_aum_yi += float(row["aum_yi"])

            shares_list = [float(p["shares"]) for p in sliced]
            cur_sh = shares_list[-1]
            min_sh = min(shares_list)
            max_sh = max(shares_list)
            min_idx = shares_list.index(min_sh)
            max_idx = shares_list.index(max_sh)
            min_date = str(sliced[min_idx]["trade_date"])[:10]
            max_date = str(sliced[max_idx]["trade_date"])[:10]

            span = max_sh - min_sh
            pos_pct = round(((cur_sh - min_sh) / span) * 100.0, 1) if span > 1e5 else 50.0
            rebound_from_low_yi = round((cur_sh - min_sh) / 1e8, 2)
            drawdown_from_high_yi = round((cur_sh - max_sh) / 1e8, 2)

            # 本轮低点回补期（从窗口份额谷底日至今）所有净申购日的净值加权平均成本
            wave_slice = sliced[min_idx:] if min_idx < len(sliced) - 1 else sliced[-20:]
            buy_yuan = 0.0
            buy_shares = 0.0
            wave_net_yuan = 0.0
            prev_sh_w: float | None = float(sliced[min_idx]["shares"]) if min_idx < len(sliced) - 1 else None
            for pt in wave_slice[1:] if min_idx < len(sliced) - 1 else wave_slice:
                sh_v = float(pt["shares"])
                nav_v = float(pt.get("nav") or pt["close"])
                nf_v = float(pt["net_flow_yuan"])
                wave_net_yuan += nf_v
                if prev_sh_w is not None and sh_v > prev_sh_w and nav_v > 0:
                    d_sh = sh_v - prev_sh_w
                    buy_shares += d_sh
                    buy_yuan += d_sh * nav_v
                prev_sh_w = sh_v

            # 若谷底就在最新日（持续减持），退回全窗口正净申购日加权成本
            if buy_shares <= 0:
                prev_sh_all: float | None = None
                for pt in sliced:
                    sh_v = float(pt["shares"])
                    nav_v = float(pt.get("nav") or pt["close"])
                    if prev_sh_all is not None and sh_v > prev_sh_all and nav_v > 0:
                        d_sh = sh_v - prev_sh_all
                        buy_shares += d_sh
                        buy_yuan += d_sh * nav_v
                    prev_sh_all = sh_v

            cur_nav = float(row.get("nav") or row["price"] or 0.0)
            est_cost = round(buy_yuan / buy_shares, 4) if buy_shares > 0 else round(cur_nav, 4)
            floating_pnl_pct = (
                round(((cur_nav - est_cost) / est_cost) * 100.0, 2)
                if (est_cost > 0 and cur_nav > 0)
                else 0.0
            )

            # 判定单只核心锚当前动向标签
            f5 = float(row["net_flow_5d"]) / 1e8
            f20 = float(row["net_flow_20d"]) / 1e8
            if f20 >= 25.0 and f5 >= 5.0:
                action_tag = "持续回补"
            elif f20 <= -25.0 and f5 <= -5.0:
                action_tag = "有序减仓"
            elif f5 >= 10.0:
                action_tag = "近期增持"
            elif f5 <= -10.0:
                action_tag = "近期流出"
            else:
                action_tag = "横盘锁仓"

            cost_anchors.append(
                {
                    "symbol": sym,
                    "name": meta["name"],
                    "index_name": meta["index_name"],
                    "current_shares_yi": round(cur_sh / 1e8, 2),
                    "min_shares_yi": round(min_sh / 1e8, 2),
                    "max_shares_yi": round(max_sh / 1e8, 2),
                    "min_date": min_date,
                    "max_date": max_date,
                    "position_pct": pos_pct,
                    "rebound_from_low_yi": rebound_from_low_yi,
                    "drawdown_from_high_yi": drawdown_from_high_yi,
                    "wave_net_flow_yi": round(wave_net_yuan / 1e8, 1),
                    "current_nav": round(cur_nav, 4),
                    "est_cost_nav": est_cost,
                    "floating_pnl_pct": floating_pnl_pct,
                    "action_tag": action_tag,
                }
            )

            # 累加至核心锚日度行为面板
            for pt in sliced:
                dt = str(pt["trade_date"])[:10]
                nf_yi = float(pt["net_flow_yuan"]) / 1e8
                pct_v = float(pt.get("pct_chg") or 0.0)
                b = core_daily.setdefault(
                    dt,
                    {
                        "net_flow_yi": 0.0,
                        "buy_count": 0,
                        "sell_count": 0,
                        "total_count": 0,
                        "pct_sum": 0.0,
                        "top_sym": "",
                        "top_symbol": "",
                        "top_flow_yi": 0.0,
                    },
                )
                b["net_flow_yi"] += nf_yi
                b["total_count"] += 1
                b["pct_sum"] += pct_v
                if nf_yi >= 1.5:
                    b["buy_count"] += 1
                elif nf_yi <= -1.5:
                    b["sell_count"] += 1
                if abs(nf_yi) > abs(b["top_flow_yi"]):
                    b["top_flow_yi"] = nf_yi
                    b["top_sym"] = meta["name"]
                    b["top_symbol"] = sym

        # 2) 风格结构偏好拆解（5日 / 20日 / 60日）
        style_buckets = [
            ("大盘托底(300/50)", ("沪深300", "上证50")),
            ("新一代宽基(A500)", ("中证A500",)),
            ("中小盘承接(500/1000/2000)", ("中证500", "中证1000", "中证2000")),
            ("双创成长(创业板/科创50)", ("创业板指", "科创50")),
        ]
        style_preference: list[dict[str, Any]] = []
        for label, idx_tuple in style_buckets:
            matched = [r for r in etf_rows if r["index_name"] in idx_tuple]
            style_preference.append(
                {
                    "group": label,
                    "aum_yi": round(sum(float(r["aum_yi"]) for r in matched), 1),
                    "flow_1d_yi": round(sum(float(r["net_flow_1d"]) for r in matched) / 1e8, 2),
                    "flow_5d_yi": round(sum(float(r["net_flow_5d"]) for r in matched) / 1e8, 2),
                    "flow_20d_yi": round(sum(float(r["net_flow_20d"]) for r in matched) / 1e8, 2),
                    "flow_60d_yi": round(sum(float(r["net_flow_60d"]) for r in matched) / 1e8, 2),
                }
            )

        large_20d = style_preference[0]["flow_20d_yi"]
        midsmall_20d = style_preference[2]["flow_20d_yi"]
        growth_20d = style_preference[3]["flow_20d_yi"]

        # 3) 国家队核心行为阶段识别
        avg_pos_pct = (
            round(sum(x["position_pct"] for x in cost_anchors) / len(cost_anchors), 1)
            if cost_anchors
            else 50.0
        )
        avg_pnl_pct = (
            round(sum(x["floating_pnl_pct"] for x in cost_anchors) / len(cost_anchors), 2)
            if cost_anchors
            else 0.0
        )
        regime_desc, regime_phase, regime_tone, style_verdict = _intervention_regime(
            avg_pos_pct,
            core_flow_20d_yi,
            core_flow_5d_yi,
            core_flow_60d_yi,
            growth_20d,
            large_20d,
            midsmall_20d,
        )

        # 4) 异常大额集体出手事件识别（基于中位数自适应阈值，同时保证 >= 60 亿元单日必入时间轴）
        sorted_core_dates = sorted(core_daily.keys())
        daily_abs = sorted(abs(core_daily[d]["net_flow_yi"]) for d in sorted_core_dates)
        median_abs = daily_abs[len(daily_abs) // 2] if daily_abs else 15.0
        threshold_yi = min(60.0, max(25.0, median_abs * 1.8))

        intervention_events: list[dict[str, Any]] = []
        for dt in reversed(sorted_core_dates):
            info = core_daily[dt]
            nf = info["net_flow_yi"]
            if abs(nf) < threshold_yi:
                continue
            avg_pct = info["pct_sum"] / max(1, info["total_count"])
            sync_cnt = info["buy_count"] if nf > 0 else info["sell_count"]
            if nf > 0:
                if avg_pct <= -0.3:
                    ev_type = "疑似逆势强托底"
                elif sync_cnt >= 4:
                    ev_type = "疑似集体大额回补"
                else:
                    ev_type = "单品大额净申购"
            else:
                if avg_pct >= 0.5:
                    ev_type = "疑似逢高有序派发"
                elif sync_cnt >= 4:
                    ev_type = "疑似集体净赎回"
                else:
                    ev_type = "单品大额净赎回"

            intervention_events.append(
                {
                    "trade_date": dt,
                    "core_net_flow_yi": round(nf, 1),
                    "direction": "inflow" if nf > 0 else "outflow",
                    "sync_etf_count": sync_cnt,
                    "total_core_count": info["total_count"],
                    "avg_etf_pct": round(avg_pct, 2),
                    "lead_etf": info["top_sym"],
                    "lead_symbol": info["top_symbol"],
                    "lead_flow_yi": round(info["top_flow_yi"], 1),
                    "event_type": ev_type,
                }
            )
            if len(intervention_events) >= 12:
                break

        # 5) 多季度持仓动向总结（将低频季报与高频 ETF 串联）
        q_summary = "暂未获取到多季度国家队公开股东数据。"
        if holdings_timeline:
            latest_q = holdings_timeline[-1]
            prev_q = holdings_timeline[-2] if len(holdings_timeline) >= 2 else None
            mv_delta_txt = ""
            if prev_q and prev_q["total_mv_yi"] > 0:
                delta_mv = latest_q["total_mv_yi"] - prev_q["total_mv_yi"]
                mv_delta_txt = f"，较上季({prev_q['period_short']})市值变动 {delta_mv:+.1f} 亿元"
            q_summary = (
                f"最新季报({latest_q['period_short']})覆盖核心标的 {latest_q['stock_count']} 只、"
                f"参考持仓市值 {latest_q['total_mv_yi']:.1f} 亿元{mv_delta_txt}；"
                f"本期新进 {latest_q['new_count']} 次、增持 {latest_q['increase_count']} 次、"
                f"减持 {latest_q['decrease_count']} 次、持股不变 {latest_q['unchanged_count']} 次。"
            )

        # 生成可执行的深度研判要点
        insights: list[str] = [
            f"【阶段定性】{regime_phase}：{regime_desc}",
            (
                f"【成本与水位】8只核心护盘锚当前总规模 {core_aum_yi:.0f} 亿元，平均份额水位 {avg_pos_pct:.1f}%，"
                f"本轮波段净申购估算均价相对现净值浮盈约 {avg_pnl_pct:+.2f}%（负值或微盈区间通常托底意愿更强）。"
            ),
            f"【风格结构】{style_verdict}。",
            f"【季报交叉验证】{q_summary}",
        ]
        if intervention_score >= 60.0:
            insights.append(
                f"【盘面共振】当前三因子护盘监测分为 {intervention_score:.1f}，盘面量能与份额动向出现共振信号。"
            )

        return {
            "regime_phase": regime_phase,
            "regime_tone": regime_tone,
            "regime_desc": regime_desc,
            "style_verdict": style_verdict,
            "core_aum_yi": round(core_aum_yi, 1),
            "core_flow_5d_yi": round(core_flow_5d_yi, 1),
            "core_flow_20d_yi": round(core_flow_20d_yi, 1),
            "core_flow_60d_yi": round(core_flow_60d_yi, 1),
            "avg_position_pct": avg_pos_pct,
            "avg_floating_pnl_pct": avg_pnl_pct,
            "insights": insights,
            "cost_anchors": cost_anchors,
            "style_preference": style_preference,
            "intervention_events": intervention_events,
            "methodology_note": (
                "量化推演口径：基于上交所/深交所官方日度真实份额、官方单位净值及多季度公开十大流通股东数据计算。"
                "估算成本为本轮谷底回补期正净申购日的净值加权均价，反映机构增持成本锚参考，非官方持仓指令披露。"
            ),
        }

    # =========================================================================
    # 5. 尾盘放量监测（OPT-12）
    # =========================================================================
    async def _compute_late_session_surge(self, symbols: list[str]) -> dict[str, float]:
        """计算核心宽基 ETF 在 14:00–15:00 尾盘一小时成交额占近 20 日同时段均值的放量倍数（W1-15）。"""
        dt_cn = datetime.now(CN_TZ)
        # 交易日 14:00 之前尚未进入尾盘窗口，直接返回 1.0，避免把昨日尾盘放量误计入今日早盘护盘分
        if trading_calendar.is_trading_day(dt_cn.date()) and dt_cn.time() < time(14, 0):
            return {sym: 1.0 for sym in symbols}

        target_day = trading_calendar.effective_data_trading_day(dt_cn).isoformat()
        cache_key = f"etf:tail_surge_map:{target_day}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        # 受控并发拉取全部宽基 ETF 的 30m K 线，避免串行循环放大超时耗时
        sem = asyncio.Semaphore(6)

        async def _pull_one_surge(sym: str) -> tuple[str, float]:
            async with sem:
                try:
                    rows, _ = await asyncio.wait_for(
                        self._router.fetch_period_bars(sym, period="30m", count=180),
                        timeout=4.5,
                    )
                    tail_by_day: dict[str, float] = {}
                    for r in rows:
                        ts = str(r.get("time") or "")
                        if len(ts) >= 16 and ts[11:16] in ("14:30", "15:00"):
                            d_key = ts[:10]
                            tail_by_day[d_key] = tail_by_day.get(d_key, 0.0) + float(r.get("amount") or 0.0)
                    days = sorted(tail_by_day.keys())
                    if len(days) >= 3 and days[-1] == target_day:
                        latest_tail = tail_by_day[days[-1]]
                        hist_vals = [tail_by_day[d] for d in days[:-1][-20:]]
                        avg_hist = sum(hist_vals) / max(1, len(hist_vals))
                        return sym, (round(latest_tail / avg_hist, 2) if avg_hist > 0 else 1.0)
                    return sym, 1.0
                except Exception:  # noqa: BLE001
                    return sym, 1.0

        pairs_surge = await asyncio.gather(*[_pull_one_surge(s) for s in symbols])
        out = dict(pairs_surge)

        await self._cache.set(cache_key, out, ttl_seconds=60.0)
        return out

    # =========================================================================
    # 5. 国家队多季度十大流通股东真实穿透（覆盖近 8 个财报季，彻底告别单季截面）
    # =========================================================================
    async def _load_real_national_holdings(
        self, holder_category: str = "ALL"
    ) -> tuple[list[dict[str, Any]], str]:
        """从 SQLite 读取或直连东财数据中心同步近 8 个财报季的国家队真实持仓。"""
        if self._db is None:
            return [], "unavailable"

        async with self._db.session() as sess:
            rows = (
                await sess.execute(
                    select(NationalTeamHolding).order_by(
                        NationalTeamHolding.announce_date.desc(),
                        NationalTeamHolding.est_market_value_yi.desc(),
                    )
                )
            ).scalars().all()

        needs_resync = _CTX_FORCE_REFRESH.get() or not rows
        if not needs_resync and rows:
            distinct_periods = {r.report_period for r in rows}
            has_legacy_desc = any(str(r.change_desc or "").startswith("变动股数:") for r in rows)
            latest_upd = max((r.updated_at for r in rows if r.updated_at is not None), default=None)
            is_stale = (
                latest_upd is None
                or (datetime.now(UTC) - latest_upd.replace(tzinfo=UTC)).total_seconds() > 86400
            )
            # 若旧库仅存 1 个季度或含旧错配变动文案或超过 24h，自动触发多季度全量校准
            if len(distinct_periods) < 2 or has_legacy_desc or is_stale:
                needs_resync = True

        if not observing.get() and needs_resync and self._has_live_market_provider():
            async with self._holder_lock:
                synced_cnt = await self._sync_real_top10_national_holders()
                if synced_cnt > 0:
                    async with self._db.session() as sess:
                        rows = (
                            await sess.execute(
                                select(NationalTeamHolding).order_by(
                                    NationalTeamHolding.announce_date.desc(),
                                    NationalTeamHolding.est_market_value_yi.desc(),
                                )
                            )
                        ).scalars().all()

        if not rows:
            return [], "unavailable"

        filtered = [
            {
                "symbol": r.symbol,
                "name": r.name,
                "holder_name": r.holder_name,
                "holder_category": r.holder_category,
                "report_period": r.report_period,
                "announce_date": r.announce_date,
                "holding_shares_wan": round(float(r.holding_shares or 0.0) / 1e4, 2),
                "holding_ratio_pct": round(r.holding_ratio_pct, 2),
                "est_market_value_yi": round(r.est_market_value_yi, 2),
                "change_type": r.change_type,
                "change_desc": r.change_desc,
            }
            for r in rows
            if holder_category == "ALL" or r.holder_category == holder_category
        ]
        return filtered, "disclosed_quarterly"

    async def _enrich_holdings_multi_quarter(
        self,
        holdings_raw: list[dict[str, Any]],
        holder_category: str,
        requested_period: str,
    ) -> tuple[list[dict[str, Any]], list[str], str, list[dict[str, Any]]]:
        """按报告期组织多季度国家队持仓明细与跨季度持仓演变时间线。"""
        if not holdings_raw:
            return [], [], "", []

        # 汇总所有可用报告期（按时间倒序，最新在前）
        period_sort_key: dict[str, str] = {}
        for h in holdings_raw:
            rp = str(h.get("report_period") or "")
            ann = str(h.get("announce_date") or "")
            if rp:
                period_sort_key[rp] = max(period_sort_key.get(rp, ""), ann or rp)
        report_periods = sorted(
            period_sort_key.keys(), key=lambda p: period_sort_key[p], reverse=True
        )

        # 构造跨季度时间线（升序，方便时间轴展示）
        timeline_map: dict[str, dict[str, Any]] = {}
        for h in holdings_raw:
            rp = str(h.get("report_period") or "")
            if not rp:
                continue
            ann = str(h.get("announce_date") or "")
            short_lbl = rp.split(" ")[0]
            bucket = timeline_map.setdefault(
                rp,
                {
                    "report_period": rp,
                    "period_short": short_lbl,
                    "announce_date": ann,
                    "total_mv_yi": 0.0,
                    "record_count": 0,
                    "_syms": set(),
                    "increase_count": 0,
                    "decrease_count": 0,
                    "new_count": 0,
                    "unchanged_count": 0,
                    "by_category_mv_yi": {},
                },
            )
            mv = float(h.get("est_market_value_yi") or 0.0)
            bucket["total_mv_yi"] = round(bucket["total_mv_yi"] + mv, 1)
            bucket["record_count"] += 1
            bucket["_syms"].add(h.get("symbol"))
            ct = str(h.get("change_type") or "不变")
            if ct == "增持":
                bucket["increase_count"] += 1
            elif ct == "减持":
                bucket["decrease_count"] += 1
            elif ct == "新进":
                bucket["new_count"] += 1
            else:
                bucket["unchanged_count"] += 1
            cat = str(h.get("holder_category") or "其他")
            bucket["by_category_mv_yi"][cat] = round(
                float(bucket["by_category_mv_yi"].get(cat, 0.0)) + mv, 1
            )

        holdings_timeline = [
            {
                "report_period": b["report_period"],
                "period_short": b["period_short"],
                "announce_date": b["announce_date"],
                "total_mv_yi": b["total_mv_yi"],
                "record_count": b["record_count"],
                "stock_count": len(b["_syms"]),
                "increase_count": b["increase_count"],
                "decrease_count": b["decrease_count"],
                "new_count": b["new_count"],
                "unchanged_count": b["unchanged_count"],
                "by_category_mv_yi": b["by_category_mv_yi"],
            }
            for rp in reversed(report_periods)
            if (b := timeline_map.get(rp)) is not None
        ]

        # 按用户请求的报告期筛选明细
        if requested_period == "ALL":
            active_period = "ALL"
            selected = holdings_raw
        elif requested_period in report_periods:
            active_period = requested_period
            selected = [h for h in holdings_raw if h.get("report_period") == active_period]
        else:
            active_period = report_periods[0] if report_periods else ""
            selected = (
                [h for h in holdings_raw if h.get("report_period") == active_period]
                if active_period
                else holdings_raw
            )

        # 保底类别过滤（单测或直接调用时一致）
        if holder_category != "ALL":
            selected = [h for h in selected if h.get("holder_category") == holder_category]

        return selected, report_periods, active_period, holdings_timeline


def _classify_volume_surge(
    surge_ratio: float,
    pct_chg: float,
    has_volume: bool,
) -> tuple[str, str]:
    """根据相对过去 20 日均量的爆量倍数与涨跌幅判定量能等级及量价配合。"""
    if not has_volume or surge_ratio <= 0:
        return "暂无成交", "暂无成交"
    if surge_ratio >= 2.5:
        level = "极端爆量"
    elif surge_ratio >= 1.8:
        level = "显著爆量"
    elif surge_ratio >= 1.3:
        level = "温和放量"
    elif surge_ratio >= 0.75:
        level = "常态量能"
    else:
        level = "明显缩量"

    if surge_ratio >= 1.3:
        if pct_chg >= 0.3:
            signal = "放量上涨"
        elif pct_chg <= -0.3:
            signal = "放量下跌"
        else:
            signal = "放量平盘"
    elif surge_ratio < 0.75:
        if pct_chg >= 0.3:
            signal = "缩量上涨"
        elif pct_chg <= -0.3:
            signal = "缩量回调"
        else:
            signal = "缩量横盘"
    else:
        signal = "量价平稳"
    return level, signal


def _intervention_regime(
    avg_pos_pct,
    core_flow_20d_yi,
    core_flow_5d_yi,
    core_flow_60d_yi,
    growth_20d,
    large_20d,
    midsmall_20d,
):
    if core_flow_20d_yi >= 150.0 and core_flow_5d_yi >= 30.0:
        regime_phase = "大规模逆势回补期"
        regime_tone = "bullish"
        regime_desc = (
            f"8只核心护盘锚近20日合计净申购 {core_flow_20d_yi:+.1f} 亿元（近5日 {core_flow_5d_yi:+.1f} 亿元），"
            f"份额从窗口低点显著扩张，呈现典型机构左侧大规模托底建仓特征。"
        )
    elif core_flow_20d_yi >= 40.0:
        regime_phase = "稳步吸筹建仓期"
        regime_tone = "bullish"
        regime_desc = (
            f"核心宽基近20日持续净申购 {core_flow_20d_yi:+.1f} 亿元，当前仓位水位处于窗口 {avg_pos_pct:.0f}% 分位，"
            "托底资金温和承接。"
        )
    elif core_flow_20d_yi <= -150.0:
        regime_phase = "高位顺势减持期"
        regime_tone = "bearish"
        regime_desc = (
            f"核心宽基近20日净赎回 {core_flow_20d_yi:+.1f} 亿元（近60日 {core_flow_60d_yi:+.1f} 亿元），"
            "呈现典型的市场走强或阶段高点有序派发、回收弹药特征。"
        )
    elif core_flow_20d_yi <= -40.0:
        regime_phase = "温和派发降温期"
        regime_tone = "bearish"
        regime_desc = f"核心宽基近20日净流出 {core_flow_20d_yi:+.1f} 亿元，护盘资金边际退出，市场交由自然流动性博弈。"
    elif (large_20d > 30.0 and midsmall_20d < -20.0) or (large_20d < -30.0 and midsmall_20d > 20.0):
        regime_phase = "大小盘结构调仓期"
        regime_tone = "neutral"
        regime_desc = (
            f"大盘核心(300/50) 20日净流 {large_20d:+.1f} 亿 vs 中小盘(500/1000/2000) {midsmall_20d:+.1f} 亿，"
            "宽基资金出现明显风格再平衡。"
        )
    else:
        regime_phase = "锁仓静默观测期"
        regime_tone = "neutral"
        regime_desc = (
            f"核心宽基近20日净流 {core_flow_20d_yi:+.1f} 亿元，整体份额稳定在窗口 {avg_pos_pct:.0f}% 水位，"
            "暂未出现持续单边大幅进出。"
        )

    # 护盘风格定性
    if large_20d >= 30.0 and midsmall_20d >= 30.0:
        style_verdict = "全谱系联动托底（大盘权重 + 中小盘500/1000同步放量增持）"
    elif large_20d >= 30.0 and midsmall_20d < 15.0:
        style_verdict = "大盘权重单核稳盘（重心集中在沪深300/上证50）"
    elif midsmall_20d >= 30.0 and large_20d < 15.0:
        style_verdict = "中小盘流动性救助（中证500/1000/2000显著获资金承接）"
    elif growth_20d >= 30.0 and large_20d <= 0:
        style_verdict = "资金偏向双创弹性（创业板/科创50净申购占优）"
    elif large_20d <= -30.0 and midsmall_20d <= -20.0:
        style_verdict = "全宽基同步降温减仓（大盘与中小盘均呈净赎回）"
    else:
        style_verdict = "宽基风格均衡拉锯（大盘与中小盘暂未形成极端剪刀差）"
    return regime_desc, regime_phase, regime_tone, style_verdict
