from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

from app.core.symbol import (
    normalize_theme_name,
)
from app.engines.sector_linkage import _bar_field, _extract_hhmm
from app.engines.universe import is_noise_concept


class SentimentReplayEngineSectorsMixin:
    def _analyze_sector_intraday_evolution(
        self,
        sec_timeline_raw: list[dict[str, Any]],
        dual_sectors: list[dict[str, Any]],
        limit_up_pool: list[dict[str, Any]],
        broken_pool: list[dict[str, Any]],
        limit_down_pool: list[dict[str, Any]],
        sym_concepts: dict[str, list[str]],
        concept_syms: dict[str, list[str]],
        quote_map: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """板块全天四时段强弱演变复盘（无分时采样时使用真实收盘均涨+四池资金定性，绝不显示虚假 0.00%）。"""
        tl_by_sec: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in sec_timeline_raw:
            tl_by_sec[r["sector_name"]].append(r)

        lu_by_th: dict[str, list[dict[str, Any]]] = defaultdict(list)
        zb_by_th: dict[str, int] = defaultdict(int)
        dt_by_th: dict[str, int] = defaultdict(int)
        for item in limit_up_pool:
            ths = list(sym_concepts.get(item["symbol"]) or [])
            base = normalize_theme_name(str(item.get("theme") or ""))
            if base and base not in ths:
                ths.insert(0, base)
            for th in ths[:3]:
                lu_by_th[th].append(item)
        for item in broken_pool:
            ths = list(sym_concepts.get(item["symbol"]) or [])
            base = normalize_theme_name(str(item.get("theme") or ""))
            if base and base not in ths:
                ths.insert(0, base)
            for th in ths[:3]:
                zb_by_th[th] += 1
        for item in limit_down_pool:
            base = normalize_theme_name(str(item.get("theme") or ""))
            if base:
                dt_by_th[base] += 1

        flow_map = {s["theme"]: s for s in dual_sectors}
        all_themes = list(dict.fromkeys([*lu_by_th.keys(), *tl_by_sec.keys(), *[s["theme"] for s in dual_sectors[:15]]]))

        def _window_avg(pts: list[dict[str, Any]], t_start: str, t_end: str) -> float | None:
            vals = [p["avg_pct"] for p in pts if t_start <= p["tick_time"] <= t_end]
            return round(vals[-1], 2) if vals else None

        evolution: list[dict[str, Any]] = []
        for th in all_themes:
            if is_noise_concept(th):
                continue
            lu_items = lu_by_th.get(th) or []
            zb_cnt = zb_by_th.get(th, 0)
            dt_cnt = dt_by_th.get(th, 0)
            pts = tl_by_sec.get(th) or []
            sf = flow_map.get(th) or {}
            if len(lu_items) == 0 and zb_cnt == 0 and not pts and abs(float(sf.get("main_net_inflow") or 0.0)) < 2e8:
                continue

            p_open = _window_avg(pts, "09:30", "10:00")
            p_mid = _window_avg(pts, "10:01", "11:30")
            p_pm = _window_avg(pts, "13:00", "14:30")
            p_tail = _window_avg(pts, "14:31", "15:05")

            # 收盘真实均涨：依次取 尾盘帧 -> 板块资金流均涨 -> 板块成分股实时均涨
            if p_tail is not None:
                end_pct = p_tail
            elif sf.get("avg_pct_chg") is not None:
                end_pct = round(float(sf["avg_pct_chg"]), 2)
            else:
                _, peer_s = self._linkage._resolve_peer_symbols(th, concept_syms)
                m_pcts = [float(quote_map[s].pct_chg) for s in peer_s if s in quote_map and quote_map[s].price > 0]
                end_pct = round(sum(m_pcts) / len(m_pcts), 2) if m_pcts else (p_pm if p_pm is not None else 0.0)

            net_yi = round(float(sf.get("main_net_inflow") or (pts[-1]["main_net_inflow"] if pts else 0.0)) / 1e8, 2)
            max_board = max((int(x.get("continuous_boards") or 1) for x in lu_items), default=0)

            if len(lu_items) >= 3 and net_yi >= 0 and zb_cnt <= max(1, len(lu_items) // 3):
                if p_open is not None and p_mid is not None and p_pm is not None and p_mid < p_open - 0.5 and p_pm > p_mid + 0.6:
                    pattern = "分歧转一致回流"
                    cycle_tag = "主升加强"
                else:
                    pattern = "全天主升一致"
                    cycle_tag = "主升/发酵"
            elif p_open is not None and end_pct < p_open - 1.2 and (zb_cnt >= 2 or net_yi < -1.5):
                pattern = "冲高回落一日游"
                cycle_tag = "退潮兑现"
            elif p_pm is not None and p_mid is not None and p_pm - p_mid >= 1.2 and end_pct > 0.5:
                pattern = "午后资金抢筹切换"
                cycle_tag = "新发酵/轮动"
            elif zb_cnt >= 2 or dt_cnt >= 1 or (net_yi <= -3.0 and end_pct < 0):
                pattern = "高位分歧/退潮"
                cycle_tag = "退潮防守"
            elif len(lu_items) >= 2 and end_pct > 0:
                pattern = "温和震荡轮动"
                cycle_tag = "支线试盘"
            elif end_pct > 0.5 and net_yi > 1.0:
                pattern = "资金逆势流入"
                cycle_tag = "防守/轮动"
            else:
                pattern = "弱势随波逐流"
                cycle_tag = "弱势观察"

            leader_item = sorted(
                lu_items,
                key=lambda x: (int(x.get("continuous_boards") or 1), float(x.get("seal_amount") or 0.0)),
                reverse=True,
            )[0] if lu_items else None

            evolution.append(
                {
                    "theme": th,
                    "pattern": pattern,
                    "cycle_tag": cycle_tag,
                    "limit_up_count": len(lu_items),
                    "broken_count": zb_cnt,
                    "limit_down_count": dt_cnt,
                    "max_board": max_board,
                    "main_net_yi": net_yi,
                    "end_pct": round(end_pct, 2),
                    "phase_open_pct": p_open,
                    "phase_mid_pct": p_mid,
                    "phase_pm_pct": p_pm,
                    "phase_tail_pct": p_tail,
                    "leader_symbol": leader_item["symbol"] if leader_item else "",
                    "leader_name": leader_item["name"] if leader_item else str(sf.get("leader_name") or "—"),
                    "leader_boards": int(leader_item.get("continuous_boards") or 0) if leader_item else 0,
                    "points_count": len(pts),
                }
            )

        evolution.sort(
            key=lambda e: (e["limit_up_count"] * 4.0 + e["max_board"] * 2.5 + abs(e["main_net_yi"])),
            reverse=True,
        )
        return evolution

    def _detect_takeover_events(
        self,
        limit_up_pool: list[dict[str, Any]],
        broken_pool: list[dict[str, Any]],
        prev_lu_pool: list[dict[str, Any]],
        sym_concepts: dict[str, list[str]],
    ) -> list[dict[str, Any]]:
        lu_by_th: dict[str, list[dict[str, Any]]] = defaultdict(list)
        weak_old_by_th: dict[str, list[dict[str, Any]]] = defaultdict(list)

        for it in limit_up_pool:
            ths = list(sym_concepts.get(it["symbol"]) or [])
            base = normalize_theme_name(str(it.get("theme") or ""))
            if base and base not in ths:
                ths.insert(0, base)
            for th in ths[:2]:
                lu_by_th[th].append(it)

        lu_syms = {it["symbol"] for it in limit_up_pool}
        for zb in broken_pool:
            ths = list(sym_concepts.get(zb["symbol"]) or [])
            base = normalize_theme_name(str(zb.get("theme") or ""))
            if base and base not in ths:
                ths.insert(0, base)
            for th in ths[:2]:
                weak_old_by_th[th].append(
                    {
                        "symbol": zb["symbol"],
                        "name": zb["name"],
                        "status": f"盘中炸板回落({zb.get('pct_chg', 0):+.1f}%)",
                        "prev_boards": int(zb.get("continuous_boards") or 1),
                    }
                )
        for p in prev_lu_pool:
            if p["symbol"] in lu_syms or int(p.get("prev_boards") or 1) < 2:
                continue
            if float(p.get("current_pct") or 0.0) <= 3.0:
                ths = list(sym_concepts.get(p["symbol"]) or [])
                base = normalize_theme_name(str(p.get("theme") or ""))
                if base and base not in ths:
                    ths.insert(0, base)
                for th in ths[:2]:
                    weak_old_by_th[th].append(
                        {
                            "symbol": p["symbol"],
                            "name": p["name"],
                            "status": f"昨{p.get('prev_boards', 2)}板今日断板({p.get('current_pct', 0):+.1f}%)",
                            "prev_boards": int(p.get("prev_boards") or 2),
                        }
                    )

        events: list[dict[str, Any]] = []
        seen_pair: set[tuple[str, str]] = set()
        for th, lu_list in lu_by_th.items():
            lu_sorted = sorted(
                lu_list,
                key=lambda x: (
                    str(x.get("first_seal_time") or "15:00:00"),
                    -int(x.get("continuous_boards") or 1),
                ),
            )
            if not lu_sorted:
                continue
            challenger = lu_sorted[0]

            weak_olds = weak_old_by_th.get(th) or []
            if weak_olds:
                old = sorted(weak_olds, key=lambda x: x["prev_boards"], reverse=True)[0]
                if old["symbol"] != challenger["symbol"] and (th, challenger["symbol"]) not in seen_pair:
                    seen_pair.add((th, challenger["symbol"]))
                    events.append(
                        {
                            "theme": th,
                            "type": "断板/炸板卡位",
                            "challenger_symbol": challenger["symbol"],
                            "challenger_name": challenger["name"],
                            "challenger_boards": int(challenger.get("continuous_boards") or 1),
                            "challenger_seal_time": str(challenger.get("first_seal_time") or ""),
                            "old_leader_symbol": old["symbol"],
                            "old_leader_name": old["name"],
                            "old_leader_status": old["status"],
                            "evidence": f"同主线旧核心 {old['name']} {old['status']}，{challenger['name']}({challenger.get('continuous_boards', 1)}板) 于 {str(challenger.get('first_seal_time') or '')[:5]} 率先封死完成卡位。",
                        }
                    )
                    continue

            if len(lu_list) >= 2:
                by_boards = sorted(
                    lu_list, key=lambda x: int(x.get("continuous_boards") or 1), reverse=True
                )
                top_b = by_boards[0]
                fast_c = lu_sorted[0]
                if (
                    fast_c["symbol"] != top_b["symbol"]
                    and str(fast_c.get("first_seal_time") or "15:00") < str(top_b.get("first_seal_time") or "09:30")
                    and int(top_b.get("broken_count") or 0) >= 1
                    and (th, fast_c["symbol"]) not in seen_pair
                ):
                    seen_pair.add((th, fast_c["symbol"]))
                    events.append(
                        {
                            "theme": th,
                            "type": "早封换手卡位",
                            "challenger_symbol": fast_c["symbol"],
                            "challenger_name": fast_c["name"],
                            "challenger_boards": int(fast_c.get("continuous_boards") or 1),
                            "challenger_seal_time": str(fast_c.get("first_seal_time") or ""),
                            "old_leader_symbol": top_b["symbol"],
                            "old_leader_name": top_b["name"],
                            "old_leader_status": f"{top_b.get('continuous_boards', 1)}板烂板(炸{top_b.get('broken_count', 1)}次)",
                            "evidence": f"{fast_c['name']}({str(fast_c.get('first_seal_time') or '')[:5]}首封) 早于原高标 {top_b['name']}(开板{top_b.get('broken_count', 1)}次) 率先封板夺得盘口主动权。",
                        }
                    )
        return events

    async def _analyze_resonance_and_propagation(
        self,
        target_td: str,
        limit_up_pool: list[dict[str, Any]],
        sec_timeline_raw: list[dict[str, Any]],
        sym_concepts: dict[str, list[str]],
    ) -> list[dict[str, Any]]:
        tl_by_sec: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in sec_timeline_raw:
            tl_by_sec[r["sector_name"]].append(r)

        lu_by_th: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for it in limit_up_pool:
            ths = list(sym_concepts.get(it["symbol"]) or [])
            base = normalize_theme_name(str(it.get("theme") or ""))
            if base and base not in ths:
                ths.insert(0, base)
            for th in ths[:2]:
                lu_by_th[th].append(it)

        events: list[dict[str, Any]] = []
        for th, lu_list in lu_by_th.items():
            if len(lu_list) < 2:
                continue
            lu_sorted = sorted(lu_list, key=lambda x: str(x.get("first_seal_time") or "15:00:00"))
            pioneer = lu_sorted[0]
            seal_hm = str(pioneer.get("first_seal_time") or "09:35:00")[:5]

            def _to_min(hhmm: str) -> int:
                try:
                    return int(hhmm[:2]) * 60 + int(hhmm[3:5])
                except (ValueError, IndexError):
                    return 0

            p_min = _to_min(seal_hm)
            followers_20m = [
                f
                for f in lu_sorted[1:]
                if 0 <= (_to_min(str(f.get("first_seal_time") or "15:00")[:5]) - p_min) <= 25
            ]

            pts = tl_by_sec.get(th) or []
            sec_delta_15m: float | None = None
            if len(pts) >= 3:
                before = [p["avg_pct"] for p in pts if _to_min(p["tick_time"]) <= p_min]
                after = [
                    p["avg_pct"]
                    for p in pts
                    if p_min < _to_min(p["tick_time"]) <= p_min + 20
                ]
                if before and after:
                    sec_delta_15m = round(max(after) - before[-1], 2)

            if len(followers_20m) >= 2 or (sec_delta_15m is not None and sec_delta_15m >= 0.8):
                role_verdict = "真·阵眼带动龙"
            elif len(followers_20m) >= 1:
                role_verdict = "早盘共振先锋"
            else:
                role_verdict = "独立领涨(带动偏弱)"

            events.append(
                {
                    "theme": th,
                    "symbol": pioneer["symbol"],
                    "name": pioneer["name"],
                    "continuous_boards": int(pioneer.get("continuous_boards") or 1),
                    "first_seal_time": seal_hm,
                    "followers_20m_count": len(followers_20m),
                    "followers_names": [f["name"] for f in followers_20m[:4]],
                    "total_theme_lu": len(lu_list),
                    "sector_delta_15m_pct": sec_delta_15m,
                    "verdict": role_verdict,
                    "summary": (
                        f"{pioneer['name']} 于 {seal_hm} 率先封板，25分钟内带动 {len(followers_20m)} 只同主线助攻涨停"
                        + (f"（板块联动推升 {sec_delta_15m:+.2f}%）" if sec_delta_15m is not None else "")
                    ),
                }
            )

        events.sort(
            key=lambda x: (x["followers_20m_count"] * 3 + x["total_theme_lu"]), reverse=True
        )
        return events

    def _detect_panic_reversals(
        self,
        limit_up_pool: list[dict[str, Any]],
        sym_concepts: dict[str, list[str]],
        ind_map: dict[str, str],
        quote_map: dict[str, Any],
    ) -> list[dict[str, Any]]:
        micro_map = self._universe.get_microstructure_map()
        lu_syms = {it["symbol"]: it for it in limit_up_pool}
        hits: list[dict[str, Any]] = []

        for sym, q in quote_map.items():
            if q.price <= 0 or q.prev_close <= 0 or q.low <= 0 or "ST" in (q.name or "").upper():
                continue
            if q.amount < 2e8:
                continue
            low_pct = (q.low - q.prev_close) / q.prev_close * 100.0
            rebound_pct = (q.price - q.low) / q.low * 100.0
            m = micro_map.get(sym)
            dist_vwap = m.dist_vwap_pct if m else 0.0

            if low_pct <= -5.0 and rebound_pct >= 8.0 and q.pct_chg >= 1.5 and dist_vwap >= -0.3:
                lu_it = lu_syms.get(sym)
                tag = "地天反核封板" if lu_it else "深水反核大长腿"
                th = (sym_concepts.get(sym) or [ind_map.get(sym, "A股")])[0]
                hits.append(
                    {
                        "symbol": sym,
                        "name": q.name or sym,
                        "theme": normalize_theme_name(th),
                        "low_pct": round(low_pct, 2),
                        "pct_chg": round(q.pct_chg, 2),
                        "rebound_amplitude_pct": round(rebound_pct, 2),
                        "amount_yi": round(q.amount / 1e8, 2),
                        "tag": tag,
                        "is_limit_up": lu_it is not None,
                    }
                )
        hits.sort(key=lambda x: (1 if x["is_limit_up"] else 0, x["rebound_amplitude_pct"]), reverse=True)
        return hits

    async def _load_index_1m_curve(
        self, target_td: str, *, is_historical: bool
    ) -> list[dict[str, Any]]:
        """加载上证指数 1m 归一化涨幅曲线（修复 count=260 与 dict 读取）。"""
        try:
            archived = await self._lake.run_async(
                self._lake.get_intraday_focus_bars, target_td, ["000001.SH"]
            )
            if archived.get("000001.SH"):
                return [
                    {"hhmm": b["hhmm"], "pct": b["pct_chg"], "price": b["close"]}
                    for b in archived["000001.SH"]
                ]
        except Exception:  # noqa: BLE001
            pass

        if is_historical:
            return []

        idx_cache_key = f"replay:idx_1m:{target_td}"
        cached = await self._cache.get(idx_cache_key)
        if cached is not None:
            return cached

        try:
            bars, _ = await asyncio.wait_for(
                self._router.fetch_period_bars("000001.SH", period="1m", count=260, is_index=True),
                timeout=5.5,
            )
            if not bars:
                return []
            day_dates = sorted(
                {
                    str(_bar_field(b, "time", "")).strip().replace("T", " ")[:10]
                    for b in bars
                    if _bar_field(b, "time")
                }
            )
            latest_d = day_dates[-1] if day_dates else target_td
            filtered = [
                b
                for b in bars
                if str(_bar_field(b, "time", "")).strip().replace("T", " ")[:10] == latest_d
                and float(_bar_field(b, "close", 0.0) or 0.0) > 0
            ]
            if not filtered:
                return []
            q_idx = self._universe.get_latest_quotes_map().get("000001.SH")
            ref_prev = (
                float(q_idx.prev_close)
                if (q_idx and q_idx.prev_close > 0)
                else float(_bar_field(filtered[0], "open", 0.0) or _bar_field(filtered[0], "close", 0.0))
            )
            by_hh: dict[str, dict[str, Any]] = {}
            for b in filtered:
                hhmm = _extract_hhmm(str(_bar_field(b, "time", "")))
                if not hhmm or hhmm < "09:30" or hhmm > "15:00" or ("11:30" < hhmm < "13:00"):
                    continue
                if hhmm == "13:00":
                    hhmm = "13:01"
                c_px = float(_bar_field(b, "close", 0.0) or 0.0)
                by_hh[hhmm] = {
                    "hhmm": hhmm,
                    "pct": round((c_px - ref_prev) / ref_prev * 100.0, 2) if ref_prev > 0 else 0.0,
                    "price": round(c_px, 2),
                }
            out = [by_hh[k] for k in sorted(by_hh.keys())]
            if out:
                await self._cache.set(idx_cache_key, out, ttl_seconds=60.0)
            return out
        except Exception:  # noqa: BLE001
            return []
