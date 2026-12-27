from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select

from app.core.calendar import CN_TZ
from app.core.symbol import normalize_symbol
from app.storage.models import LhbSeatDetail

from .lhb_dynamics_common import (
    ACTION_KEYS,
    ACTION_LABELS,
    CATEGORY_PRIORS,
    _infer_seat_category_prior,
    infer_seat_archetype,
)


class LhbDynamicsEngineForecastMixin:
    async def forecast_stock_next_day(
        self,
        raw_symbol: str,
        *,
        trade_date: str | None = None,
        buy_seats: list[dict[str, Any]] | None = None,
        sell_seats: list[dict[str, Any]] | None = None,
        regime: str | None = None,
    ) -> dict[str, Any]:
        """单股多席位博弈聚合预测：输出次日五态行为概率分布、协同/毒药同车预警与具名反制剧本（支持简称/拼音解析）。"""
        raw_q = (raw_symbol or "").strip()
        try:
            sym = normalize_symbol(raw_q).standard
        except ValueError:
            # 支持前端输入中文简称或拼音首字母自动反查证券代码
            resolved_sym = ""
            async with self._db.read_session() as sess:
                from app.storage.models import Security
                sec = await sess.scalar(
                    select(Security).where(
                        (Security.name == raw_q) | (Security.name.contains(raw_q)) | (Security.pinyin_abbr == raw_q.lower())
                    ).limit(1)
                )
                if sec is not None:
                    resolved_sym = sec.symbol
            if not resolved_sym:
                raise ValueError(f"未找到匹配的证券代码或简称: {raw_symbol!r}") from None
            sym = resolved_sym
        use_regime = str(regime or self._policy.current_regime or "ALL").strip().upper()
        policy = self._get_policy(use_regime)
        custom_labels = await self._load_custom_labels()

        # 若未传入席位列表，则从 DuckDB `lhb_seat_history` 或 SQLite `lhb_seat_details` 读取最近一次上榜席位
        resolved_date, seats_buy, seats_sell = await self._resolve_forecast_seats(
            sym, trade_date, buy_seats, sell_seats
        )

        if not seats_buy:
            return {
                "symbol": sym,
                "trade_date": resolved_date,
                "regime": use_regime,
                "has_lhb_data": False,
                "action_probs": None,
                "dominant_action": None,
                "dominant_label": "无近期龙虎榜记录",
                "risk_level": "neutral",
                "dynamics_score_adj": 0.0,
                "alliances": [],
                "toxic_pairs": [],
                "golden_pairs": [],
                "seat_breakdowns": [],
                "tactical_counterplay": "该标的近期未上龙虎榜，按常规量价与周期策略研判。",
            }

        # 批量查询买五席位的最新动态画像与协同关系
        buy_names = [str(s.get("branch_name") or "").strip() for s in seats_buy if s.get("branch_name")]

        prof_map, graph_edges = await self._lake.run_async(
            self._load_forecast_graph, buy_names, use_regime
        )

        # 净买额加权聚合五态概率（同时融入当日双向做 T 实时特征修正）
        m0 = float(policy.bayes_prior_strength)
        agg_probs = {k: 0.0 for k in ACTION_KEYS}
        total_weight = 0.0
        exp_open_sum = exp_high_sum = exp_fade_sum = 0.0
        exp_open_w = exp_high_w = exp_fade_w = 0.0
        seat_breakdowns: list[dict[str, Any]] = []
        drift_warnings: list[str] = []

        for s in seats_buy[:5]:
            bn = str(s.get("branch_name") or "").strip()
            if not bn:
                continue
            b_amt = float(s.get("buy_amount") or float(s.get("buy_wan") or 0.0) * 1e4)
            s_amt = float(s.get("sell_amount") or float(s.get("sell_wan") or 0.0) * 1e4)
            net_amt = max(b_amt - s_amt, b_amt * 0.25, 1e5)
            p_info = prof_map.get(bn)
            if p_info is not None:
                sp = dict(p_info["probs"])
                obs_n = float(p_info["observed_samples"])
                conf = round(obs_n / (obs_n + m0), 3)
                archetype = p_info["inferred_archetype"]
                drifted = bool(p_info["drift_alert_flag"])
                eo, eh, ef = p_info["exp_t1_open_pct"], p_info["exp_t1_high_pct"], p_info["exp_t1_fade_pct"]
            else:
                cat = _infer_seat_category_prior(bn, custom_labels)
                prior = CATEGORY_PRIORS.get(cat, CATEGORY_PRIORS["normal_branch"])
                sp = {k: prior[i] for i, k in enumerate(ACTION_KEYS)}
                conf = 0.0
                archetype = f"先验({infer_seat_archetype(sp)})"
                drifted = False
                eo = eh = ef = None

            # 当日即出现大幅双向做 T 时，实时抬升 intraday_t0 概率
            if max(b_amt, s_amt) >= 8e6 and min(b_amt, s_amt) >= 4e6 and (min(b_amt, s_amt) / max(b_amt, s_amt)) >= 0.35:
                sp["intraday_t0"] = min(0.75, sp["intraday_t0"] + 0.28)
                norm_s = sum(sp.values()) or 1.0
                sp = {k: round(v / norm_s, 4) for k, v in sp.items()}

            total_weight += net_amt
            for k in ACTION_KEYS:
                agg_probs[k] += net_amt * sp[k]
            if eo is not None:
                exp_open_sum += net_amt * float(eo)
                exp_open_w += net_amt
            if eh is not None:
                exp_high_sum += net_amt * float(eh)
                exp_high_w += net_amt
            if ef is not None:
                exp_fade_sum += net_amt * float(ef)
                exp_fade_w += net_amt

            if drifted:
                drift_warnings.append(f"{bn} 近期操盘风格发生显著漂移（JS={p_info['drift_js_divergence']:.2f}）")

            dom_sk = max(sp, key=lambda k: sp[k])
            seat_breakdowns.append(
                {
                    "branch_name": bn,
                    "buy_wan": round(b_amt / 1e4, 1),
                    "sell_wan": round(s_amt / 1e4, 1),
                    "net_wan": round((b_amt - s_amt) / 1e4, 1),
                    "confidence": conf,
                    "archetype": archetype,
                    "drift_alert": drifted,
                    "dominant_action": dom_sk,
                    "dominant_label": ACTION_LABELS[dom_sk],
                    "action_probs": {k: round(v, 4) for k, v in sp.items()},
                }
            )

        if total_weight > 0:
            agg_probs = {k: agg_probs[k] / total_weight for k in ACTION_KEYS}

        # 协同图谱修正项
        alliances = [e for e in graph_edges if e["relation_tag"] == "suspected_alliance"]
        toxic_pairs = [e for e in graph_edges if e["relation_tag"] == "toxic_pair"]
        golden_pairs = [e for e in graph_edges if e["relation_tag"] == "golden_synergy"]

        if toxic_pairs:
            agg_probs["dump_open"] += 0.08 * min(2, len(toxic_pairs))
        if golden_pairs:
            agg_probs["lock_hold"] += 0.06 * min(2, len(golden_pairs))
            agg_probs["add_position"] += 0.04 * min(2, len(golden_pairs))

        # 纳入卖五席位净压制分析（识别“机构/主力集中出货 + 量化/拉萨接盘”经典陷阱与买一独大风险）
        buy_top5_sum = sum(
            float(s.get("buy_amount") or float(s.get("buy_wan") or 0.0) * 1e4)
            for s in seats_buy[:5]
        )
        sell_top5_sum = sum(
            float(s.get("sell_amount") or float(s.get("sell_wan") or 0.0) * 1e4)
            for s in seats_sell[:5]
        )
        inst_buy_cnt = sum(1 for s in seats_buy[:5] if "机构专用" in str(s.get("branch_name") or ""))
        inst_sell_cnt = sum(1 for s in seats_sell[:5] if "机构专用" in str(s.get("branch_name") or ""))
        inst_sell_amt = sum(
            float(s.get("sell_amount") or float(s.get("sell_wan") or 0.0) * 1e4)
            for s in seats_sell[:5]
            if "机构专用" in str(s.get("branch_name") or "")
        )
        buy1_amt = (
            float(seats_buy[0].get("buy_amount") or float(seats_buy[0].get("buy_wan") or 0.0) * 1e4)
            if seats_buy
            else 0.0
        )
        buy1_concentration_pct = round(buy1_amt / buy_top5_sum * 100.0, 1) if buy_top5_sum > 0 else 0.0
        sell_pressure_notes: list[str] = []
        if inst_sell_cnt >= 2 and inst_sell_amt >= 3e7 and inst_buy_cnt < inst_sell_cnt:
            agg_probs["dump_open"] += 0.09
            agg_probs["sell_on_strength"] += 0.06
            sell_pressure_notes.append(f"卖五现 {inst_sell_cnt} 家机构集中兑现 {inst_sell_amt / 1e8:.2f} 亿，谨防承接不足")
        if sell_top5_sum > buy_top5_sum * 1.35 and sell_top5_sum >= 4e7:
            agg_probs["dump_open"] += 0.07
            sell_pressure_notes.append(f"龙虎榜卖五总额({sell_top5_sum / 1e8:.2f}亿)显著高于买五({buy_top5_sum / 1e8:.2f}亿)")
        if buy1_concentration_pct >= 52.0 and buy_top5_sum >= 3e7:
            agg_probs["sell_on_strength"] += 0.06
            sell_pressure_notes.append(f"买一一家独大占比 {buy1_concentration_pct:.1f}%，次日警惕砸盘兑现风险")
        if inst_buy_cnt >= 2 and inst_sell_cnt == 0:
            agg_probs["lock_hold"] += 0.08
            sell_pressure_notes.append(f"买五现 {inst_buy_cnt} 家机构合力主买且无机构卖出，中线锁仓预期增强")
        if sell_pressure_notes:
            drift_warnings.extend(sell_pressure_notes)

        norm_total = sum(agg_probs.values()) or 1.0
        agg_probs = {k: round(v / norm_total, 4) for k, v in agg_probs.items()}

        # 根据可演化权重计算连续博弈得分修正
        score_adj = round(
            agg_probs["lock_hold"] * policy.score_w_lock_hold
            + agg_probs["add_position"] * policy.score_w_add_position
            + agg_probs["sell_on_strength"] * policy.score_w_sell_strength
            + agg_probs["intraday_t0"] * policy.score_w_intraday_t0
            + agg_probs["dump_open"] * policy.score_w_dump_open
            - len(toxic_pairs) * 4.5
            + len(golden_pairs) * 4.0,
            1,
        )
        score_adj = max(-24.0, min(24.0, score_adj))

        sell_pressure_prob = round(agg_probs["dump_open"] + agg_probs["intraday_t0"], 4)
        hold_support_prob = round(agg_probs["lock_hold"] + agg_probs["add_position"], 4)
        dom_key = max(agg_probs, key=lambda k: agg_probs[k])

        counter_parts, risk_level = _forecast_risk(
            agg_probs, dom_key, hold_support_prob, seat_breakdowns, sell_pressure_prob, toxic_pairs
        )
        if alliances:
            counter_parts.append(f"侦测到 {len(alliances)} 组疑似协同/分仓军团同车，注意真实筹码集中度高于表面。")
        if toxic_pairs:
            counter_parts.append(f"触发 {len(toxic_pairs)} 组历史毒药同车预警，历史次日超额收益显著偏负。")
        if golden_pairs:
            counter_parts.append(f"命中 {len(golden_pairs)} 组黄金共振组合，历史次日溢价显著增强。")

        return {
            "symbol": sym,
            "trade_date": resolved_date,
            "regime": use_regime,
            "has_lhb_data": True,
            "action_probs": agg_probs,
            "sell_pressure_prob": sell_pressure_prob,
            "hold_support_prob": hold_support_prob,
            "dominant_action": dom_key,
            "dominant_label": ACTION_LABELS[dom_key],
            "risk_level": risk_level,
            "dynamics_score_adj": score_adj,
            "expected_t1_open_pct": round(exp_open_sum / exp_open_w, 2) if exp_open_w > 0 else None,
            "expected_t1_high_pct": round(exp_high_sum / exp_high_w, 2) if exp_high_w > 0 else None,
            "expected_t1_fade_pct": round(exp_fade_sum / exp_fade_w, 2) if exp_fade_w > 0 else None,
            "alliances": alliances,
            "toxic_pairs": toxic_pairs,
            "golden_pairs": golden_pairs,
            "drift_warnings": drift_warnings,
            "seat_breakdowns": seat_breakdowns,
            "tactical_counterplay": " ".join(counter_parts),
        }

    async def _resolve_forecast_seats(
        self,
        sym,
        trade_date: str | None,
        buy_seats: list[dict[str, Any]] | None,
        sell_seats: list[dict[str, Any]] | None,
    ):
        resolved_date = (trade_date or "").strip()[:10]
        seats_buy = list(buy_seats or [])
        seats_sell = list(sell_seats or [])

        if not seats_buy and not seats_sell:

            def _load_latest_seats() -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
                with self._lake.read_cursor() as conn:
                    if resolved_date:
                        td_use = resolved_date
                    else:
                        row = conn.execute(
                            "SELECT MAX(CAST(trade_date AS VARCHAR)) FROM lhb_seat_history WHERE symbol = ?",
                            [sym],
                        ).fetchone()
                        td_use = str(row[0]) if (row and row[0]) else ""
                    if not td_use:
                        return "", [], []
                    s_rows = conn.execute(
                        """
                        SELECT side, rank, branch_name, buy_amount, sell_amount, net_amount
                        FROM lhb_seat_history
                        WHERE symbol = ? AND CAST(trade_date AS VARCHAR) = ?
                        ORDER BY side, rank ASC
                        """,
                        [sym, td_use],
                    ).fetchall()
                b_list, s_list = [], []
                for side, rk, bn, ba, sa, na in s_rows:
                    item = {
                        "rank": int(rk or 1),
                        "branch_name": str(bn),
                        "buy_amount": float(ba or 0.0),
                        "sell_amount": float(sa or 0.0),
                        "net_amount": float(na or 0.0),
                    }
                    if side == "buy":
                        b_list.append(item)
                    else:
                        s_list.append(item)
                return td_use, b_list, s_list

            resolved_date, seats_buy, seats_sell = await self._lake.run_async(_load_latest_seats)
            if not seats_buy and not seats_sell:
                # 回退读取 SQLite LhbSeatDetail
                async with self._db.read_session() as sess:
                    q_stmt = select(LhbSeatDetail).where(LhbSeatDetail.symbol == sym)
                    if resolved_date:
                        q_stmt = q_stmt.where(LhbSeatDetail.trade_date == resolved_date)
                    rows = (
                        (
                            await sess.execute(
                                q_stmt.order_by(
                                    LhbSeatDetail.trade_date.desc(), LhbSeatDetail.rank.asc()
                                ).limit(12)
                            )
                        )
                        .scalars()
                        .all()
                    )
                if rows:
                    resolved_date = str(rows[0].trade_date)[:10]
                    for r in rows:
                        if str(r.trade_date)[:10] != resolved_date:
                            continue
                        item = {
                            "rank": r.rank,
                            "branch_name": r.branch_name,
                            "buy_amount": float(r.buy_amount or 0.0),
                            "sell_amount": float(r.sell_amount or 0.0),
                            "net_amount": float(r.net_amount or 0.0),
                        }
                        if r.side == "buy":
                            seats_buy.append(item)
                        else:
                            seats_sell.append(item)
        return resolved_date, seats_buy, seats_sell

    def _load_forecast_graph(
        self, buy_names, use_regime
    ) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        if not buy_names:
            return {}, []
        with self._lake.read_cursor() as conn:
            ph = ", ".join(["?"] * len(buy_names))
            p_rows = conn.execute(
                f"""
                SELECT branch_name, regime_scope, effective_samples, observed_samples,
                       p_dump_open, p_sell_on_strength, p_lock_hold, p_add_position, p_intraday_t0,
                       exp_t1_open_pct, exp_t1_high_pct, exp_t1_fade_pct,
                       drift_js_divergence, drift_alert_flag, inferred_archetype
                FROM lhb_seat_profiles_dynamic
                WHERE branch_name IN ({ph})
                  AND regime_scope IN ('ALL', ?)
                QUALIFY ROW_NUMBER() OVER (PARTITION BY branch_name, regime_scope ORDER BY as_of DESC) = 1
                """,
                [*buy_names, use_regime],
            ).fetchall()

            g_rows = conn.execute(
                f"""
                SELECT branch_a, branch_b, co_buy_count, pmi_score, same_exit_ratio,
                       synergy_alpha_pct, relation_tag
                FROM lhb_seat_cooccurrence
                WHERE as_of = (SELECT MAX(as_of) FROM lhb_seat_cooccurrence)
                  AND branch_a IN ({ph}) AND branch_b IN ({ph})
                """,
                [*buy_names, *buy_names],
            ).fetchall()

        pmap: dict[str, dict[str, Any]] = {}
        by_bn_scope: dict[tuple[str, str], Any] = {(str(r[0]), str(r[1])): r for r in p_rows}
        for bn in buy_names:
            # 若当前 Regime 样本 >= 4 则优先用分 Regime 画像，否则优雅回退 ALL
            chosen = by_bn_scope.get((bn, use_regime))
            if chosen is None or float(chosen[3] or 0.0) < 4.0:
                chosen = by_bn_scope.get((bn, "ALL"))
            if chosen is not None:
                pmap[bn] = {
                    "regime_scope": str(chosen[1]),
                    "effective_samples": float(chosen[2] or 0.0),
                    "observed_samples": float(chosen[3] or 0.0),
                    "probs": {
                        "dump_open": float(chosen[4]),
                        "sell_on_strength": float(chosen[5]),
                        "lock_hold": float(chosen[6]),
                        "add_position": float(chosen[7]),
                        "intraday_t0": float(chosen[8]),
                    },
                    "exp_t1_open_pct": chosen[9],
                    "exp_t1_high_pct": chosen[10],
                    "exp_t1_fade_pct": chosen[11],
                    "drift_js_divergence": float(chosen[12] or 0.0),
                    "drift_alert_flag": bool(chosen[13]),
                    "inferred_archetype": str(chosen[14] or ""),
                }
        graph = [
            {
                "branch_a": str(r[0]),
                "branch_b": str(r[1]),
                "co_buy_count": int(r[2] or 0),
                "pmi_score": round(float(r[3] or 0.0), 2),
                "same_exit_ratio": round(float(r[4] or 0.0) * 100.0, 1),
                "synergy_alpha_pct": r[5],
                "relation_tag": str(r[6] or ""),
            }
            for r in g_rows
        ]
        return pmap, graph

    async def get_drift_and_darkhorse_alerts(self, limit: int = 20) -> dict[str, Any]:
        """扫描全市场席位风格漂移告警与未打标的新晋高胜率黑马席位。"""
        profiles = await self.list_dynamic_seat_profiles(regime="ALL", limit=250)
        labels = await self._load_custom_labels()
        known_kws = [str(x.get("branch_keyword") or "") for x in labels if x.get("branch_keyword")]

        drifted = [p for p in profiles if p["drift_alert_flag"]][:limit]
        darkhorses: list[dict[str, Any]] = []
        for p in profiles:
            bn = p["branch_name"]
            if "机构专用" in bn or "股通专用" in bn or "拉萨" in bn:
                continue
            if any(kw and kw in bn for kw in known_kws):
                continue
            probs = p["action_probs"]
            if (
                p["effective_samples"] >= 4.0
                and p["avg_buy_wan"] >= 2000.0
                and (
                    (probs["lock_hold"] + probs["add_position"] >= 0.46)
                    or (p["exp_t1_open_pct"] is not None and float(p["exp_t1_open_pct"]) >= 2.2)
                )
            ):
                darkhorses.append(
                    {
                        **p,
                        "suggested_category": (
                            "quant_hf"
                            if probs["intraday_t0"] >= 0.30
                            else (
                                "pioneer_hot_money"
                                if probs["dump_open"] >= 0.32
                                else "locked_hot_money"
                            )
                        ),
                        "suggested_label": f"新晋活跃({p['inferred_archetype'][:6]})",
                    }
                )
        darkhorses.sort(
            key=lambda x: (float(x.get("exp_t1_open_pct") or 0.0), float(x["effective_samples"])),
            reverse=True,
        )

        def _query_graph_highlights() -> list[dict[str, Any]]:
            with self._lake.read_cursor() as conn:
                rows = conn.execute(
                    """
                    SELECT branch_a, branch_b, co_buy_count, pmi_score, same_exit_ratio,
                           co_t1_open_avg, co_t1_close_avg, synergy_alpha_pct, relation_tag
                    FROM lhb_seat_cooccurrence
                    WHERE as_of = (SELECT MAX(as_of) FROM lhb_seat_cooccurrence)
                      AND relation_tag IN ('suspected_alliance', 'golden_synergy', 'toxic_pair')
                    ORDER BY co_buy_count DESC, ABS(COALESCE(synergy_alpha_pct, 0)) DESC
                    LIMIT ?
                    """,
                    [limit],
                ).fetchall()
            return [
                {
                    "branch_a": str(r[0]),
                    "branch_b": str(r[1]),
                    "co_buy_count": int(r[2] or 0),
                    "pmi_score": round(float(r[3] or 0.0), 2),
                    "same_exit_ratio": round(float(r[4] or 0.0) * 100.0, 1),
                    "co_t1_open_avg": r[5],
                    "co_t1_close_avg": r[6],
                    "synergy_alpha_pct": r[7],
                    "relation_tag": str(r[8] or ""),
                }
                for r in rows
            ]

        graph_highlights = await self._lake.run_async(_query_graph_highlights)
        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "total_profiled_branches": len(profiles),
            "drift_alerts": drifted,
            "darkhorse_branches": darkhorses[:limit],
            "graph_highlights": graph_highlights,
        }


def _forecast_risk(
    agg_probs,
    dom_key,
    hold_support_prob,
    seat_breakdowns: list[dict[str, Any]],
    sell_pressure_prob,
    toxic_pairs,
):
    if sell_pressure_prob >= 0.50 or agg_probs["dump_open"] >= 0.34 or len(toxic_pairs) >= 1:
        risk_level = "danger"
    elif sell_pressure_prob >= 0.38 or agg_probs["sell_on_strength"] >= 0.42:
        risk_level = "warn"
    elif hold_support_prob >= 0.48:
        risk_level = "bullish"
    else:
        risk_level = "neutral"

    # 生成具名席位反制操作剧本
    lead_seat = seat_breakdowns[0]["branch_name"] if seat_breakdowns else "买一席位"
    lead_arch = seat_breakdowns[0]["archetype"] if seat_breakdowns else ""
    counter_parts: list[str] = []
    if risk_level == "danger":
        counter_parts.append(
            f"次日抛压警戒（砸盘+量化做T合力概率 {sell_pressure_prob * 100:.0f}%，买一「{lead_seat}」偏{lead_arch}）：严防竞价或早盘前15分钟集中兑现，持仓冲高不板宜减仓，新开仓须等 09:45 后放量站稳 VWAP 再确认。"
        )
    elif risk_level == "bullish":
        counter_parts.append(
            f"主力锁仓/加仓占优（格局+加仓概率 {hold_support_prob * 100:.0f}%，买一「{lead_seat}」偏{lead_arch}）：筹码锁定意愿较强，次日若平开或温和分歧回踩 VWAP 缩量承接可顺势博弈。"
        )
    elif risk_level == "warn":
        counter_parts.append(
            f"冲高兑现特征明显（冲高兑现 {agg_probs['sell_on_strength'] * 100:.0f}% / 做T {agg_probs['intraday_t0'] * 100:.0f}%）：切忌远离均价线追高接力，优先围绕分时低吸或冲高止盈做差价。"
        )
    else:
        counter_parts.append(
            f"席位多空博弈相对均衡（主导行为：{ACTION_LABELS[dom_key]} {agg_probs[dom_key] * 100:.0f}%），次日以竞价承接力度与所属主线强弱定夺。"
        )
    return counter_parts, risk_level
