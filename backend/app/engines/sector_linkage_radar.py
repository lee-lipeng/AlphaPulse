from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime
from typing import Any

from loguru import logger

from app.core.calendar import trading_calendar
from app.core.symbol import (
    calc_limit_prices,
    normalize_theme_name,
)
from app.engines.universe import (
    StockMicroMetrics,
    is_noise_concept,
)
from app.operations.scope import public_only
from app.providers.base import QuoteSnapshot

from .sector_linkage_common import (
    _circ_mv_yi,
    _pearson,
    is_current_quote_day,
)


class SectorLinkageEngineRadarMixin:
    async def _compute_intraday_radar_core(
        self, *, dt_now: datetime, target_td: str, is_live: bool
    ) -> dict[str, Any]:
        _, concept_syms, name_map, ind_map = await self._load_concept_members_and_map()

        current_day = is_current_quote_day(target_td, dt_now)

        async def _safe_gate() -> dict[str, Any] | None:
            if self._intraday is None:
                return None
            try:
                return await self._intraday.evaluate_live_gate()
            except Exception:  # noqa: BLE001
                return None

        (
            (dual_sectors, _, flow_src),
            quote_map,
            sec_timeline_raw,
            sent_timeline,
            hot_rows,
            auction_sector_matrix,
            gate_info,
        ) = await asyncio.gather(
            self._fetch_dual_sector_flows(ind_map, now=dt_now)
            if current_day else asyncio.sleep(0, result=([], {}, "historical_archive")),
            self._ensure_quote_map() if current_day else asyncio.sleep(0, result={}),
            self._lake.run_async(self._lake.get_intraday_sector_timeline, target_td, None),
            self._lake.run_async(self._lake.get_intraday_sentiment_timeline, target_td),
            self.sync_hot_rank(now=dt_now, force=False) if current_day else asyncio.sleep(0, result=[]),
            self._build_auction_sector_matrix(target_td, concept_syms, name_map),
            _safe_gate() if current_day and not public_only.get() else asyncio.sleep(0),
        )
        micro_map = self._universe.get_microstructure_map() if current_day else {}

        tl_by_sector: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in sec_timeline_raw:
            tl_by_sector[row["sector_name"]].append(row)

        total_mkt_amt = sum(q.amount for q in quote_map.values() if q.amount > 0) or 1.0
        quote_by_name: dict[str, QuoteSnapshot] = {
            q.name: q for q in quote_map.values() if q.name and q.price > 0
        }
        sector_cards: list[dict[str, Any]] = []
        for sf in dual_sectors:
            th = sf["theme"]
            if is_noise_concept(th):
                continue
            _, peer_s = self._resolve_peer_symbols(th, concept_syms)
            mems = [quote_map[s] for s in peer_s if s in quote_map and quote_map[s].price > 0]
            lu_cnt = 0
            zb_cnt = 0
            dt_cnt = 0
            up_cnt = 0
            ret3_vals: list[float] = []
            sec_amt = 0.0
            cap_below_vwap = 0
            cap_total = 0
            leader_q: QuoteSnapshot | None = None
            for q in mems:
                if "退市" in (q.name or "") or (q.name or "").endswith("退"):
                    continue
                if q.pct_chg > 0:
                    up_cnt += 1
                sec_amt += max(0.0, q.amount)
                up_lim, dn_lim = calc_limit_prices(q.prev_close, q.symbol, q.name)
                if up_lim > 0 and q.price >= up_lim - 0.01 and q.pct_chg > 0:
                    lu_cnt += 1
                elif up_lim > 0 and q.high >= up_lim - 0.01 and q.price < up_lim - 0.03:
                    zb_cnt += 1
                if dn_lim > 0 and q.price <= dn_lim + 0.01 and q.pct_chg < 0:
                    dt_cnt += 1
                m = micro_map.get(q.symbol)
                if m is not None:
                    ret3_vals.append(m.ret_3m)
                if _circ_mv_yi(q) >= 120.0 or q.amount >= 10e8:
                    cap_total += 1
                    if m is not None and m.dist_vwap_pct < -0.5:
                        cap_below_vwap += 1
                if leader_q is None or (q.pct_chg, q.amount) > (leader_q.pct_chg, leader_q.amount):
                    leader_q = q

            hist = tl_by_sector.get(th) or []
            net_now = float(sf.get("main_net_inflow") or 0.0)
            net_delta_15m = (
                round(net_now - float(hist[max(0, len(hist) - 10)]["main_net_inflow"]), 2)
                if len(hist) >= 2
                else 0.0
            )
            if sf.get("avg_pct_chg") is None and not mems:
                # 没有板块报价或可计算的成分股，不用虚构的平盘报价参与排行。
                continue
            pct_now = (
                float(sf["avg_pct_chg"])
                if sf.get("avg_pct_chg") is not None
                else round(sum(q.pct_chg for q in mems) / len(mems), 2)
            )
            pct_delta_15m = (
                round(pct_now - float(hist[max(0, len(hist) - 10)]["avg_pct"]), 2)
                if len(hist) >= 2
                else 0.0
            )
            up_ratio = round(up_cnt / len(mems) * 100.0, 1) if mems else None
            # 保持原有评分权重。无成分报价时的强势加分只参与排序，绝不冒充实测红盘率。
            breadth_strength = (
                max(0.0, up_ratio - 50.0) if up_ratio is not None
                else (15.0 if pct_now > 0.5 else 0.0)
            )
            avg_ret3 = round(sum(ret3_vals) / len(ret3_vals), 2) if ret3_vals else 0.0
            # 当板块未匹配成分股微结构或均值为 0 且分时序列已采样多帧时，按近 2~5 分钟板块自身涨幅差兜底 3m 涨速
            if avg_ret3 == 0.0 and len(hist) >= 2:
                now_min = dt_now.hour * 60 + dt_now.minute
                best_ref_pct: float | None = None
                best_gap = 999
                for h_row in reversed(hist[:-1]):
                    tk = str(h_row.get("tick_time") or "")[:5]
                    if len(tk) == 5 and ":" in tk:
                        try:
                            hm = int(tk[:2]) * 60 + int(tk[3:5])
                        except ValueError:
                            continue
                        diff_m = now_min - hm
                        if 2 <= diff_m <= 6 and abs(diff_m - 3) < best_gap:
                            best_gap = abs(diff_m - 3)
                            best_ref_pct = float(h_row.get("avg_pct") or 0.0)
                if best_ref_pct is None:
                    ref_idx = max(0, len(hist) - 3)
                    best_ref_pct = float(hist[ref_idx].get("avg_pct") or 0.0)
                avg_ret3 = round(pct_now - best_ref_pct, 2)
            amt_share = round(sec_amt / total_mkt_amt * 100.0, 2) if sec_amt > 0 else 0.0

            attack_score = round(
                max(0.0, net_now / 1e8) * 3.5
                + max(0.0, net_delta_15m / 1e8) * 5.0
                + lu_cnt * 4.2
                + max(0.0, pct_now) * 4.5
                + max(0.0, avg_ret3) * 6.0
                + breadth_strength * 0.25
                - zb_cnt * 2.5
                - dt_cnt * 6.0,
                1,
            )
            retreat_score = round(
                max(0.0, -net_now / 1e8) * 3.5
                + max(0.0, -net_delta_15m / 1e8) * 5.0
                + zb_cnt * 5.5
                + dt_cnt * 9.0
                + max(0.0, -pct_now) * 5.0
                + max(0.0, -pct_delta_15m) * 4.5
                + (cap_below_vwap / max(1, cap_total)) * 12.0,
                1,
            )

            if lu_cnt >= 3 and net_now > 0 and zb_cnt <= max(1, lu_cnt // 3):
                phase_tag = "主线强攻"
            elif pct_delta_15m >= 0.8 and net_delta_15m > 0:
                phase_tag = "资金抢筹回流"
            elif lu_cnt >= 2 and zb_cnt >= 2 and (net_now >= 0 or attack_score > retreat_score):
                phase_tag = "放量分歧"
            elif pct_now >= 1.0 and net_now < -1e8:
                phase_tag = "拉高分歧/兑现"
            elif (zb_cnt >= 2 and attack_score <= retreat_score) or dt_cnt >= 1 or (net_now < -3e8 and pct_now < 0):
                phase_tag = "退潮失血"
            elif pct_now > 0.3:
                phase_tag = "温和轮动"
            else:
                phase_tag = "弱势承压"

            fallback_leader_name = str(sf.get("leader_name") or "—")
            if leader_q is None and fallback_leader_name and fallback_leader_name != "—":
                leader_q = quote_by_name.get(fallback_leader_name)
            sector_cards.append(
                {
                    "theme": th,
                    "sector_type": sf.get("sector_type", "concept"),
                    "avg_pct_chg": round(pct_now, 2),
                    "ret_3m": avg_ret3,
                    "pct_delta_15m": pct_delta_15m,
                    "main_net_inflow": round(net_now, 2),
                    "main_net_ratio": round(float(sf.get("main_net_ratio") or 0.0), 2),
                    "net_delta_15m": net_delta_15m,
                    "amount_share_pct": amt_share,
                    "limit_up_count": lu_cnt,
                    "broken_count": zb_cnt,
                    "limit_down_count": dt_cnt,
                    "up_ratio_pct": up_ratio,
                    "leader_symbol": leader_q.symbol if leader_q else "",
                    "leader_name": leader_q.name if leader_q else fallback_leader_name,
                    "leader_pct": round(leader_q.pct_chg, 2) if leader_q else round(float(sf.get("leader_pct") or 0.0), 2),
                    "attack_score": attack_score,
                    "retreat_score": retreat_score,
                    "phase_tag": phase_tag,
                }
            )

        attack_sectors = sorted(
            [
                c
                for c in sector_cards
                if c["phase_tag"] not in ("退潮失血", "弱势承压")
                and c["attack_score"] > c["retreat_score"]
                and (c["up_ratio_pct"] is None or c["up_ratio_pct"] >= 35.0 or c["limit_up_count"] >= 2)
                and (c["main_net_inflow"] > 0 or c["avg_pct_chg"] > 0.3 or c["limit_up_count"] >= 2)
            ],
            key=lambda c: (
                bool(c["leader_symbol"]) and (c["up_ratio_pct"] is None or c["up_ratio_pct"] > 0),
                c["attack_score"],
            ),
            reverse=True,
        )[:12]
        attack_themes_set = {c["theme"] for c in attack_sectors}
        retreat_sectors = sorted(
            [
                c
                for c in sector_cards
                if c["theme"] not in attack_themes_set
                and c["phase_tag"] not in ("主线强攻", "资金抢筹回流")
                and (
                    c["main_net_inflow"] < 0
                    or c["avg_pct_chg"] < -0.3
                    or c["broken_count"] >= 2
                    or c["limit_down_count"] >= 1
                )
            ],
            key=lambda c: c["retreat_score"],
            reverse=True,
        )[:10]

        race_names = list(
            dict.fromkeys(
                [c["theme"] for c in attack_sectors[:5]] + [c["theme"] for c in retreat_sectors[:3]]
            )
        )
        race_series = _build_sector_races(
            tl_by_sector, race_names, attack_themes_set, sector_cards, dt_now, target_td
        )

        # 保留本帧对应的源代码，后续读取分时时不再重新拉榜，防止跨数据源串板块。
        nodes = {s["theme"]: s.get("sina_node") or s.get("concept_code") for s in dual_sectors}
        for series in race_series:
            if nodes.get(series["theme"]):
                series["board_code"] = nodes[series["theme"]]

        seesaw_pairs = self._detect_seesaw_pairs(tl_by_sector, attack_sectors[:8], retreat_sectors[:8])
        fan_rotation = self._compute_fan_rotation(sec_timeline_raw, attack_sectors) if current_day else None
        negative_wall = await self._build_negative_feedback_wall(quote_map, micro_map, ind_map) if current_day else None

        hot_top = hot_rows[:25]
        hot_surges = sorted(
            [r for r in hot_rows if int(r.get("rank_change") or 0) > 0],
            key=lambda r: (int(r.get("rank_change") or 0), -int(r.get("rank") or 999)),
            reverse=True,
        )[:15]
        if not hot_surges:
            hot_surges = hot_rows[:12]

        playbook = self._build_intraday_decision_playbook(
            dt_now=dt_now,
            gate=gate_info,
            attack_sectors=attack_sectors,
            retreat_sectors=retreat_sectors,
            seesaw_pairs=seesaw_pairs,
            fan_rotation=fan_rotation,
            negative_wall=negative_wall,
        ) if current_day and not public_only.get() else None

        return {
            "as_of": dt_now.isoformat(timespec="seconds"),
            "trade_date": target_td,
            "session": trading_calendar.get_session(dt_now).value,
            "flow_source": flow_src,
            "timeline_points_count": len(sent_timeline),
            "gate": gate_info,
            "decision_playbook": playbook,
            "fan_rotation": fan_rotation,
            "seesaw_pairs": seesaw_pairs,
            "sector_race_series": race_series,
            "attack_sectors": attack_sectors,
            "retreat_sectors": retreat_sectors,
            "sentiment_intraday_curve": sent_timeline,
            "negative_feedback_wall": negative_wall,
            "hot_rank_top": hot_top,
            "hot_rank_surges": hot_surges,
            "auction_sector_matrix": auction_sector_matrix,
        }

    def _detect_seesaw_pairs(
        self,
        tl_by_sector: dict[str, list[dict[str, Any]]],
        attacks: list[dict[str, Any]],
        retreats: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        pairs: list[dict[str, Any]] = []
        for a in attacks[:6]:
            hist_a = {h["tick_time"]: h["avg_pct"] for h in (tl_by_sector.get(a["theme"]) or [])}
            for r in retreats[:6]:
                if a["theme"] == r["theme"]:
                    continue
                hist_r = {h["tick_time"]: h["avg_pct"] for h in (tl_by_sector.get(r["theme"]) or [])}
                common_ts = sorted(set(hist_a.keys()) & set(hist_r.keys()))[-20:]
                if len(common_ts) >= 7:
                    # 对非平稳累计涨幅取一阶差分（分钟级 Δavg_pct）算 Pearson 相关，消除单边走势伪负相关
                    dxs = [hist_a[common_ts[i]] - hist_a[common_ts[i - 1]] for i in range(1, len(common_ts))]
                    dys = [hist_r[common_ts[i]] - hist_r[common_ts[i - 1]] for i in range(1, len(common_ts))]
                    corr = _pearson(dxs, dys)
                    if corr is not None and corr <= -0.45:
                        pairs.append(
                            {
                                "from_sector": r["theme"],
                                "to_sector": a["theme"],
                                "correlation": corr,
                                "from_pct": r["avg_pct_chg"],
                                "to_pct": a["avg_pct_chg"],
                                "from_net_yi": round(r["main_net_inflow"] / 1e8, 2),
                                "to_net_yi": round(a["main_net_inflow"] / 1e8, 2),
                                "note": f"近{len(dxs)}帧分钟增量负相关({corr:.2f})：资金从【{r['theme']}】切换至【{a['theme']}】",
                            }
                        )
        if not pairs and attacks and retreats:
            top_a = attacks[0]
            top_r = retreats[0]
            if (
                top_a["theme"] != top_r["theme"]
                and top_a["main_net_inflow"] >= 3e8
                and top_r["main_net_inflow"] <= -3e8
                and top_a["avg_pct_chg"] >= 0.8
                and top_r["avg_pct_chg"] <= -0.5
            ):
                pairs.append(
                    {
                        "from_sector": top_r["theme"],
                        "to_sector": top_a["theme"],
                        "correlation": None,
                        "from_pct": top_r["avg_pct_chg"],
                        "to_pct": top_a["avg_pct_chg"],
                        "from_net_yi": round(top_r["main_net_inflow"] / 1e8, 2),
                        "to_net_yi": round(top_a["main_net_inflow"] / 1e8, 2),
                        "note": f"资金流显著对冲：【{top_r['theme']}】流出 {top_r['main_net_inflow']/1e8:.1f}亿，【{top_a['theme']}】流入 +{top_a['main_net_inflow']/1e8:.1f}亿",
                    }
                )
        pairs.sort(key=lambda p: (p["correlation"] if p["correlation"] is not None else -0.5))
        return pairs[:4]

    def _compute_fan_rotation(
        self,
        sec_timeline_raw: list[dict[str, Any]],
        attack_sectors: list[dict[str, Any]],
    ) -> dict[str, Any]:
        by_tick: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in sec_timeline_raw:
            by_tick[r["tick_time"]].append(r)

        ticks = sorted(by_tick.keys())
        switches = 0
        prev_leader = ""
        unique_leaders: list[str] = []
        # 引入 0.30% 领涨超越滞后带（hysteresis）防抖，避免前两名差 0.05% 反复交替误判电风扇
        for tk in ticks:
            rows = by_tick[tk]
            best = max(rows, key=lambda x: (x["avg_pct"], x["main_net_inflow"]))
            if not prev_leader:
                prev_leader = best["sector_name"]
            elif best["sector_name"] != prev_leader:
                prev_row = next((r for r in rows if r["sector_name"] == prev_leader), None)
                if prev_row is None or (best["avg_pct"] - prev_row["avg_pct"]) >= 0.30:
                    switches += 1
                    prev_leader = best["sector_name"]
            if prev_leader not in unique_leaders:
                unique_leaders.append(prev_leader)

        top3_share = round(sum(c["amount_share_pct"] for c in attack_sectors[:3]), 1)
        top_lu = attack_sectors[0]["limit_up_count"] if attack_sectors else 0

        if switches >= 5 or (len(unique_leaders) >= 4 and top_lu <= 2):
            regime = "电风扇高速轮动"
            level = "danger"
            advice = "主线无持续性、盘中频繁换领涨板块，严禁追高打板，仅适合潜伏低吸或减仓观望。"
        elif switches >= 3 or (top_lu <= 3 and len(unique_leaders) >= 3):
            regime = "多线轮动分化"
            level = "warn"
            advice = "题材轮动偏快，严控追涨仓位，仅聚焦有涨停梯队与中军配合的前 2 条核心主线。"
        else:
            regime = "主线聚焦共振"
            level = "ok"
            advice = "资金聚焦度良好，围绕主线前排核心、20cm 弹性先锋与容量中军顺势做多。"

        return {
            "regime": regime,
            "level": level,
            "leader_switches": switches,
            "unique_leaders_count": len(unique_leaders),
            "unique_leaders": unique_leaders[:6],
            "sampled_ticks": len(ticks),
            "top3_amount_share_pct": top3_share,
            "advice": advice,
        }

    async def _build_negative_feedback_wall(
        self,
        quote_map: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
    ) -> dict[str, Any]:
        """构建与官方四池严格口径对齐的负反馈监控墙（杜绝跌停 24 家却报 0 家安全的严重错位）。"""
        items_by_sym: dict[str, dict[str, Any]] = {}
        limit_down_seal_yi = 0.0
        big_drawdown_cnt = 0
        limit_down_cnt = 0
        broken_cnt = 0
        prev_high_board_avg: float | None = None
        prev_lu_syms: dict[str, int] = {}

        # 1. 优先对接官方四池真实统计作为底盘（保证与 /sentiment 与总闸门 100% 一致）
        if self._short_term is not None:
            try:
                sl = await self._short_term.get_sentiment_and_ladder(exclude_st=True)
                sent = sl.get("sentiment") or {}
                pools = sl.get("pools") or {}
                prev_high_board_avg = sent.get("prev_multi_board_premium")
                limit_down_cnt = int(sent.get("limit_down_count") or len(pools.get("limit_down") or []))
                big_drawdown_cnt = int(sent.get("big_drawdown_count") or 0)
                broken_cnt = len(pools.get("broken") or [])
                if sent.get("limit_down_seal_amount_yi"):
                    limit_down_seal_yi = float(sent["limit_down_seal_amount_yi"])

                for p in pools.get("prev_limit_up") or []:
                    sym = p["symbol"]
                    pb = int(p.get("prev_boards") or 1)
                    prev_lu_syms[sym] = pb
                    cur_pct = float(p.get("current_pct") or 0.0)
                    if pb >= 2 and cur_pct <= -4.5:
                        items_by_sym[sym] = {
                            "symbol": sym,
                            "name": p.get("name") or sym,
                            "theme": normalize_theme_name(p.get("theme") or ind_map.get(sym, "A股")),
                            "price": round(float(p.get("price") or 0.0), 2),
                            "pct_chg": round(cur_pct, 2),
                            "drawdown_pct": round(min(0.0, cur_pct), 2),
                            "amount": round(float(p.get("amount") or 0.0), 2),
                            "prev_boards": pb,
                            "tag": f"昨{pb}板高标核按钮",
                            "severity": 4,
                        }

                for dt_it in (pools.get("limit_down") or [])[:12]:
                    sym = dt_it["symbol"]
                    if sym not in items_by_sym:
                        items_by_sym[sym] = {
                            "symbol": sym,
                            "name": dt_it.get("name") or sym,
                            "theme": normalize_theme_name(dt_it.get("theme") or ind_map.get(sym, "A股")),
                            "price": round(float(dt_it.get("price") or 0.0), 2),
                            "pct_chg": round(float(dt_it.get("pct_chg") or -10.0), 2),
                            "drawdown_pct": round(-float(dt_it.get("pullback_pct") or 0.0) or round(float(dt_it.get("pct_chg") or -10.0), 2), 2),
                            "amount": round(float(dt_it.get("amount") or 0.0), 2),
                            "prev_boards": prev_lu_syms.get(sym, 0),
                            "tag": "跌停按死",
                            "severity": 3,
                        }

                for zb_it in (pools.get("broken") or [])[:12]:
                    sym = zb_it["symbol"]
                    pb_val = float(zb_it.get("pullback_pct") or 0.0)
                    if sym not in items_by_sym and pb_val >= 6.0:
                        items_by_sym[sym] = {
                            "symbol": sym,
                            "name": zb_it.get("name") or sym,
                            "theme": normalize_theme_name(zb_it.get("theme") or ind_map.get(sym, "A股")),
                            "price": round(float(zb_it.get("price") or 0.0), 2),
                            "pct_chg": round(float(zb_it.get("pct_chg") or 0.0), 2),
                            "drawdown_pct": round(-pb_val, 2),
                            "amount": round(float(zb_it.get("amount") or 0.0), 2),
                            "prev_boards": prev_lu_syms.get(sym, 0),
                            "tag": "炸板大回撤",
                            "severity": 2 if pb_val < 10.0 else 3,
                        }
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"负反馈墙融合官方四池跳过: {exc}")

        # 2. 用全市场快照交叉补充盘中大面与跌停封单
        snap_dt = 0
        snap_zb = 0
        snap_dd = 0
        for sym, q in quote_map.items():
            if q.price <= 0 or q.prev_close <= 0 or "ST" in (q.name or "").upper():
                continue
            up_lim, dn_lim = calc_limit_prices(q.prev_close, sym, q.name)
            # 剔除上市前5日无涨跌幅限制的新股（N/C 开头且仍大幅上涨），避免剧烈换手回撤被误判为「日内大面」
            raw_nm_upper = (q.name or "").strip().upper()
            if raw_nm_upper.startswith(("N", "C")) and q.pct_chg > 25.0:
                continue
            dd_pct = round((q.price - q.high) / q.high * 100.0, 2) if q.high > 0 else 0.0
            is_dt = dn_lim > 0 and q.price <= dn_lim + 0.01 and q.pct_chg < 0
            is_zb = up_lim > 0 and q.high >= up_lim - 0.01 and q.price < up_lim - 0.03
            prev_b = prev_lu_syms.get(sym, 0)

            if dd_pct <= -10.0:
                snap_dd += 1
            if is_zb:
                snap_zb += 1
            if is_dt:
                snap_dt += 1
                if limit_down_seal_yi <= 0 and q.asks:
                    limit_down_seal_yi += (q.asks[0].price * q.asks[0].volume_lots * 100.0) / 1e8

            if sym in items_by_sym:
                if dd_pct < items_by_sym[sym]["drawdown_pct"]:
                    items_by_sym[sym]["drawdown_pct"] = dd_pct
                continue

            tag = ""
            severity = 0
            if prev_b >= 2 and q.pct_chg <= -5.0:
                tag = f"昨{prev_b}板高标核按钮"
                severity = 4
            elif is_dt and q.amount >= 1e8:
                tag = "放量跌停按死"
                severity = 3
            elif dd_pct <= -10.0 and q.amount >= 1.5e8:
                tag = f"日内大面({dd_pct:.1f}%)"
                severity = 3
            elif is_zb and dd_pct <= -6.0 and q.amount >= 2e8:
                tag = "天地板/深水炸板"
                severity = 2

            if severity > 0:
                items_by_sym[sym] = {
                    "symbol": sym,
                    "name": q.name or sym,
                    "theme": normalize_theme_name(ind_map.get(sym, "A股")),
                    "price": round(q.price, 2),
                    "pct_chg": round(q.pct_chg, 2),
                    "drawdown_pct": dd_pct,
                    "amount": round(q.amount, 2),
                    "prev_boards": prev_b,
                    "tag": tag,
                    "severity": severity,
                }

        limit_down_cnt = max(limit_down_cnt, snap_dt)
        broken_cnt = max(broken_cnt, snap_zb)
        big_drawdown_cnt = max(big_drawdown_cnt, snap_dd)

        items = sorted(
            items_by_sym.values(),
            key=lambda x: (x["severity"], abs(x["drawdown_pct"]), x["amount"]),
            reverse=True,
        )
        high_risk_cnt = sum(1 for x in items if x["severity"] >= 3)
        alert_level = (
            "danger"
            if (limit_down_cnt >= 15 or big_drawdown_cnt >= 20 or high_risk_cnt >= 8)
            else ("warn" if (limit_down_cnt >= 6 or big_drawdown_cnt >= 8 or high_risk_cnt >= 3) else "ok")
        )
        summary = (
            f"跌停 {limit_down_cnt} 家 · 日内大面(≥10%回撤) {big_drawdown_cnt} 家 · 炸板 {broken_cnt} 家"
            + (f" · 昨连板均溢价 {prev_high_board_avg:+.2f}%" if prev_high_board_avg is not None else "")
        )
        return {
            "alert_level": alert_level,
            "summary": summary,
            "limit_down_count": limit_down_cnt,
            "limit_down_seal_yi": round(limit_down_seal_yi, 2),
            "big_drawdown_count": big_drawdown_cnt,
            "broken_count": broken_cnt,
            "prev_multi_board_premium": prev_high_board_avg,
            "items": items[:16],
        }


def _build_sector_races(
    timeline: dict[str, list[dict[str, Any]]],
    race_names: list[str],
    attacks: set[str],
    cards: list[dict[str, Any]],
    now: datetime,
    trade_date: str,
) -> list[dict[str, Any]]:
    """只用同名、同日数据。行业别名可用于查成分股，不能替换另一板块的分时。"""
    moment = trading_calendar.effective_quote_datetime(now)
    by_name = {c["theme"]: c for c in cards}
    if not race_names or moment.date().isoformat() != trade_date:
        # 历史日或资金源暂不可用时，按归档末帧资金方向回放，不借用今天的排行榜。
        by_name = {}
        last_tick = max((rows[-1]["tick_time"] for rows in timeline.values() if rows), default=None)
        ranked = sorted(
            (name for name, rows in timeline.items() if rows and rows[-1]["tick_time"] == last_tick),
            key=lambda name: timeline[name][-1]["main_net_inflow"],
            reverse=True,
        )
        inflow = [name for name in ranked if timeline[name][-1]["main_net_inflow"] >= 0][:5]
        outflow = [name for name in reversed(ranked) if timeline[name][-1]["main_net_inflow"] < 0][:3]
        race_names = inflow + outflow
        attacks = set(inflow)

    series = []
    for name in race_names:
        card = by_name.get(name)
        points = [
            {
                "tick_time": h["tick_time"],
                "avg_pct": h["avg_pct"],
                "main_net_yi": round(h["main_net_inflow"] / 1e8, 2),
                "limit_up_count": h["limit_up_count"],
            }
            for h in timeline.get(name, [])
        ]
        if not points and card:
            points = [{
                "tick_time": moment.strftime("%H:%M"),
                "avg_pct": card["avg_pct_chg"],
                "main_net_yi": round(card["main_net_inflow"] / 1e8, 2),
                "limit_up_count": card["limit_up_count"],
            }]
        if points:
            series.append({
                "theme": name,
                "side": "attack" if name in attacks else "retreat",
                "latest_pct": card["avg_pct_chg"] if card else points[-1]["avg_pct"],
                "latest_net_yi": round(card["main_net_inflow"] / 1e8, 2) if card else points[-1]["main_net_yi"],
                "points": points,
            })
    return series
