from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import (
    MarketBoard,
    calc_limit_prices,
    normalize_symbol,
    normalize_theme_name,
)
from app.engines.sector_linkage_common import is_current_quote_day
from app.engines.universe import (
    compute_adaptive_vwap,
)
from app.storage.models import LimitUpDailyRecord

from .sector_linkage_common import (
    _circ_mv_yi,
    _order_book_pressure,
)


class SectorLinkageEngineCompareMixin:
    async def get_sector_compare_cockpit(
        self,
        *,
        concept: str = "",
        symbol: str = "",
        trade_date: str | None = None,
        include_bars: bool = True,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """返回同板块五类核心角色（前排/中军/20cm/低位补涨/拖累锚）的同步分时叠加、带动性评分与诱多诊断。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        effective_td = trading_calendar.effective_data_trading_day(dt_now).isoformat()
        target_td = (trade_date or effective_td).strip()[:10]
        is_historical = not is_current_quote_day(target_td, dt_now)

        sym_concepts, concept_syms, name_map, ind_map = await self._load_concept_members_and_map()

        focus_sym, related_concepts, clean_concept = self._resolve_focus_concept(
            symbol, concept, name_map, sym_concepts, concept_syms
        )

        quote_map = await self._ensure_quote_map() if not is_historical else {}
        micro_map = self._universe.get_microstructure_map() if not is_historical else {}
        dual_sectors, stock_flow_map, flow_src = (
            await self._fetch_dual_sector_flows(ind_map, now=dt_now)
            if not is_historical
            else ([], {}, "historical_archive")
        )
        sector_flow_by_name = {s["theme"]: s for s in dual_sectors}

        if not clean_concept and related_concepts:
            def _concept_rank(c_name: str) -> tuple[float, int]:
                sf = sector_flow_by_name.get(c_name)
                mems = [quote_map[s] for s in concept_syms.get(c_name, []) if s in quote_map]
                lu = sum(
                    1
                    for q in mems
                    if q.prev_close > 0
                    and calc_limit_prices(q.prev_close, q.symbol, q.name)[0] > 0
                    and q.price >= calc_limit_prices(q.prev_close, q.symbol, q.name)[0] - 0.01
                )
                net = float(sf["main_net_inflow"]) / 1e8 if sf else 0.0
                return (lu * 3.0 + net, len(mems))

            clean_concept = max(related_concepts, key=_concept_rank)

        peer_syms = []
        if not clean_concept and dual_sectors and not symbol.strip():
            clean_concept, peer_syms = self._leading_sector_members(dual_sectors, concept_syms)
        if not peer_syms:
            if not clean_concept and dual_sectors:
                clean_concept = dual_sectors[0]["theme"]
            if not clean_concept and concept_syms:
                clean_concept = next(iter(concept_syms))
            resolved_concept, peer_syms = self._resolve_peer_symbols(clean_concept, concept_syms)
            clean_concept = resolved_concept or clean_concept

        if focus_sym and focus_sym not in peer_syms:
            peer_syms.insert(0, focus_sym)
        peer_syms = list(dict.fromkeys(peer_syms))[:140]

        quote_map = await self._load_peer_quotes(
            is_historical, target_td, peer_syms, name_map, quote_map
        )

        lu_info, zb_info, dt_info = await self._load_sector_limit_pools(is_historical, target_td)

        hot_rows = (
            await self.sync_hot_rank(now=dt_now, force=False)
            if not is_historical
            else await self._lake.run_async(self._lake.get_hot_rank_daily, target_td, 100)
        )
        hot_map = {r["symbol"]: r for r in hot_rows}
        gene_map, ret20_map = await self._load_peer_returns(peer_syms, target_td, clean_concept)

        members: list[dict[str, Any]] = []
        up_cnt = 0
        gt3_cnt = 0
        sync_pulse_cnt = 0
        lu_cnt = 0
        zb_cnt = 0
        dt_cnt = 0
        ret3_list: list[float] = []

        for sym in peer_syms:
            q = quote_map.get(sym)
            if q is None or q.price <= 0:
                continue
            name = str(q.name or name_map.get(sym) or sym)
            if ("ST" in name.upper() or "退市" in name or name.endswith("退")) and sym != focus_sym:
                continue
            pct = round(float(q.pct_chg or 0.0), 2)
            amt = float(q.amount or 0.0)
            mv_yi = _circ_mv_yi(q)
            norm = normalize_symbol(sym)
            is_20cm = norm.board in (MarketBoard.CHINEXT, MarketBoard.STAR)
            up_lim, dn_lim = calc_limit_prices(q.prev_close, sym, name)
            is_lu = sym in lu_info or (up_lim > 0 and q.price >= up_lim - 0.01 and pct > 0)
            is_zb = sym in zb_info or (
                not is_lu and up_lim > 0 and q.high >= up_lim - 0.01 and q.price < up_lim - 0.03
            )
            is_dt = sym in dt_info or (dn_lim > 0 and q.price <= dn_lim + 0.01 and pct < 0)

            m = micro_map.get(sym)
            vwap = (
                m.vwap
                if m is not None
                else compute_adaptive_vwap(q.price, q.volume, q.amount, q.low, q.high)
            )
            dist_vwap = (
                m.dist_vwap_pct
                if m is not None
                else (round((q.price - vwap) / vwap * 100.0, 2) if vwap > 0 else 0.0)
            )
            ret_3m = m.ret_3m if m is not None else 0.0
            vol_burst = m.vol_burst_3m if m is not None else 1.0
            dd_high = m.drawdown_from_high_pct if m is not None else (
                round((q.price - q.high) / q.high * 100.0, 2) if q.high > 0 else 0.0
            )
            above_vwap_ratio = m.above_vwap_ratio if m is not None else (1.0 if dist_vwap >= 0 else 0.0)

            lu_row = lu_info.get(sym) or {}
            boards = int(lu_row.get("continuous_boards") or (1 if is_lu else 0))
            first_seal = str(lu_row.get("first_seal_time") or (m.first_seal_time if m else ""))
            seal_amt = max(
                float(lu_row.get("seal_amount") or 0.0),
                float(m.seal_amount) if m else 0.0,
            )
            seal_delta_1m = float(m.seal_delta_1m_pct) if m else 0.0
            broken_cnt = int(
                lu_row.get("broken_count")
                or (zb_info.get(sym) or {}).get("broken_count")
                or (m.broken_count if m else 0)
            )

            sf = stock_flow_map.get(sym) or {}
            main_net = float(sf.get("main_net_inflow") or 0.0)
            main_ratio = float(sf.get("main_net_ratio") or 0.0)
            super_net = float(sf.get("super_large_net") or 0.0)
            _, _, ask_bid_ratio = _order_book_pressure(q)
            hot = hot_map.get(sym)
            gene = gene_map.get(sym)
            ret_20d = ret20_map.get(sym)

            if pct > 0:
                up_cnt += 1
            if pct >= 3.0:
                gt3_cnt += 1
            if ret_3m >= 0.6 or (is_lu and pct > 0):
                sync_pulse_cnt += 1
            if is_lu:
                lu_cnt += 1
            if is_zb:
                zb_cnt += 1
            if is_dt:
                dt_cnt += 1
            if m is not None:
                ret3_list.append(ret_3m)

            members.append(
                {
                    "symbol": sym,
                    "name": name,
                    "board": norm.board.value,
                    "is_20cm": is_20cm,
                    "price": round(float(q.price), 2),
                    "prev_close": round(float(q.prev_close), 2),
                    "pct_chg": pct,
                    "amount": round(amt, 2),
                    "circ_mv_yi": mv_yi,
                    "turnover_rate": round(float(q.turnover_rate or 0.0), 2),
                    "vwap": round(vwap, 3),
                    "dist_vwap_pct": round(dist_vwap, 2),
                    "above_vwap_ratio": round(above_vwap_ratio, 2),
                    "ret_3m": round(ret_3m, 2),
                    "vol_burst_3m": round(vol_burst, 2),
                    "drawdown_from_high_pct": round(dd_high, 2),
                    "is_limit_up": is_lu,
                    "is_broken": is_zb,
                    "is_limit_down": is_dt,
                    "continuous_boards": boards,
                    "first_seal_time": first_seal,
                    "seal_amount_yi": round(seal_amt / 1e8, 2),
                    "seal_delta_1m_pct": round(seal_delta_1m, 1),
                    "broken_count": broken_cnt,
                    "main_net_inflow": round(main_net, 2),
                    "main_net_ratio": round(main_ratio, 2),
                    "super_large_net": round(super_net, 2),
                    "ask_bid_ratio": ask_bid_ratio,
                    "hot_rank": int(hot["rank"]) if hot else None,
                    "hot_rank_change": int(hot["rank_change"]) if hot else None,
                    "ret_20d": ret_20d,
                    "gene_tag": str(gene.get("gene_tag") or "") if gene else "",
                    "lu_count_60d": int(gene.get("lu_count_60d") or 0) if gene else 0,
                    "is_focus": sym == focus_sym,
                    "role_key": "follower",
                    "role_label": "板块跟随",
                }
            )

        roles: dict[str, list[dict[str, Any]]] = {
            "front_leader": [],
            "capacity_core": [],
            "pioneer_20cm": [],
            "low_catchup": [],
            "drag_anchor": [],
        }

        # Zero-Fake 守卫：当该板块无任何有效成分股时如实返回空态，绝不伪造 15.0 分「失血退潮」
        if not members:
            return {
                "as_of": dt_now.isoformat(timespec="seconds"),
                "trade_date": target_td,
                "session": trading_calendar.get_session(dt_now).value,
                "is_historical": is_historical,
                "flow_source": flow_src,
                "concept": clean_concept,
                "focus_symbol": focus_sym,
                "related_concepts": related_concepts[:8],
                "sector_summary": {
                    "total_peers": 0,
                    "up_ratio_pct": 0.0,
                    "gt3_ratio_pct": 0.0,
                    "avg_pct_chg": 0.0,
                    "avg_ret_3m": 0.0,
                    "limit_up_count": 0,
                    "broken_count": 0,
                    "limit_down_count": 0,
                    "main_net_inflow": 0.0,
                },
                "drive_assessment": {
                    "score": None,
                    "grade": "暂无成分股映射",
                    "sub_scores": {
                        "diffusion": 0.0,
                        "sync_pulse": 0.0,
                        "echelon": 0.0,
                        "seal_stability": 0.0,
                        "capital_resonance": 0.0,
                    },
                },
                "trap_diagnosis": {
                    "target_symbol": focus_sym,
                    "target_name": name_map.get(focus_sym, ""),
                    "risk_level": "caution",
                    "verdict": "暂缺板块成分股映射",
                    "flags": [],
                    "action_guidance": f"当前本地概念库未匹配到「{clean_concept}」成分股，可切换上方细粒度概念或在收盘后同步细分概念映射。",
                },
                "roles": roles,
                "overlay_series": [],
                "sector_composite_curve": [],
                "sector_timeline": [],
                "members": [],
            }

        # 五类核心角色严格去重分配
        _assign_sector_roles(members, roles)

        total_m = max(1, len(members))
        up_ratio = round(up_cnt / total_m * 100.0, 1)
        gt3_ratio = round(gt3_cnt / total_m * 100.0, 1)
        sync_ratio = round(sync_pulse_cnt / total_m * 100.0, 1)
        avg_ret3 = round(sum(ret3_list) / len(ret3_list), 2) if ret3_list else 0.0
        sector_flow = sector_flow_by_name.get(clean_concept) or {}
        sec_net_inflow = float(sector_flow.get("main_net_inflow") or 0.0)
        sec_avg_pct = (
            float(sector_flow["avg_pct_chg"])
            if sector_flow.get("avg_pct_chg") is not None
            else round(sum(m["pct_chg"] for m in members) / total_m, 2)
        )

        diffusion_score = round(min(100.0, up_ratio * 0.65 + min(35.0, gt3_ratio * 1.4)), 1)
        sync_pulse_score = round(
            min(100.0, max(0.0, sync_ratio * 1.2 + max(-15.0, min(25.0, avg_ret3 * 12.0)))), 1
        )
        has_locked_front = any(m["is_limit_up"] for m in roles["front_leader"])
        has_strong_cap = any(
            m["pct_chg"] >= 1.5 and m["dist_vwap_pct"] >= -0.4 for m in roles["capacity_core"]
        )
        has_strong_20 = any(m["pct_chg"] >= 4.0 for m in roles["pioneer_20cm"])
        has_low_follow = any(m["pct_chg"] >= 1.5 for m in roles["low_catchup"])
        echelon_score = round(
            (35.0 if has_locked_front else (15.0 if roles["front_leader"] and roles["front_leader"][0]["pct_chg"] >= 4 else 0.0))
            + (25.0 if has_strong_cap else 0.0)
            + (22.0 if has_strong_20 else 0.0)
            + (18.0 if has_low_follow else 0.0),
            1,
        )
        sec_broken_rate = zb_cnt / max(1, lu_cnt + zb_cnt) * 100.0
        seal_stability_score = round(
            max(
                0.0,
                min(
                    100.0,
                    (60.0 + min(40.0, lu_cnt * 7.0) - sec_broken_rate * 0.85 - dt_cnt * 18.0)
                    if (lu_cnt + zb_cnt) > 0
                    else (50.0 + sec_avg_pct * 8.0 - dt_cnt * 15.0),
                ),
            ),
            1,
        )
        core_nets = [
            m["main_net_inflow"]
            for grp in ("front_leader", "capacity_core", "pioneer_20cm")
            for m in roles[grp]
            if m["main_net_inflow"] != 0
        ]
        core_net_pos_ratio = (
            sum(1 for x in core_nets if x > 0) / len(core_nets) if core_nets else 0.5
        )
        capital_resonance_score = round(
            max(
                0.0,
                min(
                    100.0,
                    50.0
                    + max(-30.0, min(30.0, sec_net_inflow / 3e8 * 15.0))
                    + (core_net_pos_ratio - 0.5) * 40.0,
                ),
            ),
            1,
        )

        drive_score = round(
            diffusion_score * 0.25
            + sync_pulse_score * 0.20
            + echelon_score * 0.25
            + seal_stability_score * 0.15
            + capital_resonance_score * 0.15,
            1,
        )
        drive_grade = (
            "强共振主攻"
            if drive_score >= 72
            else ("结构联动" if drive_score >= 52 else ("孤军弱联动" if drive_score >= 35 else "失血退潮"))
        )

        # 5 大防拉高诱多 / 主力出货红灯诊断
        target_member = next((m for m in members if m["is_focus"]), None) or (
            roles["front_leader"][0] if roles["front_leader"] else members[0]
        )
        trap_flags = _detect_sector_traps(target_member, roles, avg_ret3, lu_cnt, up_ratio)

        danger_cnt = sum(1 for f in trap_flags if f["severity"] == "danger")
        if danger_cnt >= 2 or (danger_cnt >= 1 and len(trap_flags) >= 2):
            trap_level = "danger"
            trap_verdict = "高危诱多/出货嫌疑"
            action_guidance = "严禁追高接力；若已持仓且无法快速放量封板，趁脉冲反抽果断减仓兑现。"
        elif len(trap_flags) >= 1 or drive_score < 52:
            trap_level = "caution"
            trap_verdict = "结构分歧·防独狼拉高回落"
            action_guidance = "板块协同不充分（联动分 < 52 或存在异动警示），只观察回踩 VWAP 缩量承接或等前排重新加强，绝不半路追高。"
        else:
            trap_level = "safe"
            trap_verdict = "板块真共振进攻"
            action_guidance = (
                "前排、中军与 20cm 形成良性联动；前排买不到时优先看 20cm 弹性先锋或容量中军回踩 VWAP 承接点。"
                if has_locked_front
                else "板块多角色同步走强，围绕前排核心与放量低位补涨顺势博弈，以 VWAP 为日内风控锚。"
            )

        compare_targets = _select_compare_targets(roles, target_member)

        overlay_series: list[dict[str, Any]] = []
        sector_composite_points: list[dict[str, Any]] = []
        if include_bars and compare_targets:
            overlay_series, sector_composite_points = await self._build_synced_intraday_overlay(
                compare_targets, target_td=target_td, is_historical=is_historical
            )

        sector_timeline: list[dict[str, Any]] = []
        try:
            sector_timeline = await self._lake.run_async(
                self._lake.get_intraday_sector_timeline, target_td, [clean_concept]
            )
        except Exception:  # noqa: BLE001
            pass

        role_order = {
            "front_leader": 0,
            "pioneer_20cm": 1,
            "capacity_core": 2,
            "low_catchup": 3,
            "follower": 4,
            "drag_anchor": 5,
        }
        members.sort(key=lambda m: (role_order.get(m["role_key"], 9), -m["pct_chg"], -m["amount"]))

        return {
            "as_of": dt_now.isoformat(timespec="seconds"),
            "trade_date": target_td,
            "session": trading_calendar.get_session(dt_now).value,
            "is_historical": is_historical,
            "flow_source": flow_src,
            "concept": clean_concept,
            "focus_symbol": focus_sym,
            "related_concepts": related_concepts[:8],
            "sector_summary": {
                "total_peers": len(members),
                "up_ratio_pct": up_ratio,
                "gt3_ratio_pct": gt3_ratio,
                "avg_pct_chg": round(sec_avg_pct, 2),
                "avg_ret_3m": avg_ret3,
                "limit_up_count": lu_cnt,
                "broken_count": zb_cnt,
                "limit_down_count": dt_cnt,
                "main_net_inflow": round(sec_net_inflow, 2),
            },
            "drive_assessment": {
                "score": drive_score,
                "grade": drive_grade,
                "sub_scores": {
                    "diffusion": diffusion_score,
                    "sync_pulse": sync_pulse_score,
                    "echelon": echelon_score,
                    "seal_stability": seal_stability_score,
                    "capital_resonance": capital_resonance_score,
                },
            },
            "trap_diagnosis": {
                "target_symbol": target_member["symbol"] if target_member else "",
                "target_name": target_member["name"] if target_member else "",
                "risk_level": trap_level,
                "verdict": trap_verdict,
                "flags": trap_flags,
                "action_guidance": action_guidance,
            },
            "roles": roles,
            "overlay_series": overlay_series,
            "sector_composite_curve": sector_composite_points,
            "sector_timeline": sector_timeline,
            "members": members[:40],
        }

    def _resolve_focus_concept(
        self, symbol: str, concept: str, name_map, sym_concepts, concept_syms
    ):
        focus_sym = ""
        if symbol and symbol.strip():
            raw = symbol.strip()
            try:
                focus_sym = normalize_symbol(raw).standard
            except ValueError:
                for s_code, s_name in name_map.items():
                    if s_name == raw or raw in s_name:
                        focus_sym = s_code
                        break

        related_concepts = list(sym_concepts.get(focus_sym) or []) if focus_sym else []
        clean_concept = normalize_theme_name(concept.strip()) if concept else ""

        # 若用户通过统一搜索框同时传入了个股简称（concept == symbol）且命中的是真实股票而非板块名，自动回退到该股所属最强板块
        if clean_concept and focus_sym and related_concepts:
            _, probe_peers = self._resolve_peer_symbols(clean_concept, concept_syms)
            if not probe_peers:
                clean_concept = ""
        return focus_sym, related_concepts, clean_concept

    async def _load_peer_quotes(self, is_historical, target_td, peer_syms, name_map, quote_map):
        if is_historical:
            quote_map = await self._load_historical_quote_map(target_td, peer_syms, name_map)
        else:
            missing_q = [s for s in peer_syms if s not in quote_map][:30]
            if missing_q:
                try:
                    fetched, _ = await self._router.fetch_spot_quotes(missing_q)
                    for q in fetched:
                        if q.price > 0:
                            quote_map[q.symbol] = q
                except Exception:  # noqa: BLE001
                    pass
        return quote_map

    async def _load_sector_limit_pools(self, is_historical, target_td):
        lu_info: dict[str, dict[str, Any]] = {}
        zb_info: dict[str, dict[str, Any]] = {}
        dt_info: dict[str, dict[str, Any]] = {}
        if is_historical:
            try:
                async with self._db.read_session() as sess:
                    recs = (
                        (
                            await sess.execute(
                                select(LimitUpDailyRecord).where(
                                    LimitUpDailyRecord.trade_date == target_td
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                for r in recs:
                    row_d = {
                        "symbol": r.symbol,
                        "name": r.name,
                        "continuous_boards": r.continuous_boards,
                        "first_seal_time": r.first_seal_time,
                        "seal_amount": r.seal_amount,
                        "broken_count": 0,
                    }
                    if r.pool_type == "limit_up":
                        lu_info[r.symbol] = row_d
                    elif r.pool_type == "broken":
                        zb_info[r.symbol] = row_d
                    elif r.pool_type == "limit_down":
                        dt_info[r.symbol] = row_d
            except Exception:  # noqa: BLE001
                pass
        elif self._short_term is not None:
            try:
                sl = await self._short_term.get_sentiment_and_ladder(exclude_st=True)
                pools = sl.get("pools") or {}
                for it in pools.get("limit_up") or []:
                    lu_info[it["symbol"]] = it
                for it in pools.get("broken") or []:
                    zb_info[it["symbol"]] = it
                for it in pools.get("limit_down") or []:
                    dt_info[it["symbol"]] = it
            except Exception:  # noqa: BLE001
                pass
        return lu_info, zb_info, dt_info

    async def _load_peer_returns(self, peer_syms, target_td, clean_concept):
        gene_map: dict[str, dict[str, Any]] = {}
        ret20_map: dict[str, float] = {}
        ret20_cache_key = f"linkage:ret20:{target_td}:{clean_concept}"
        cached_ret20 = await self._cache.get(ret20_cache_key)
        try:
            gene_map = await self._lake.run_async(self._lake.get_stock_gene_map, peer_syms)
            if cached_ret20 is not None:
                ret20_map = cached_ret20
            elif peer_syms:
                bars_batch = await self._lake.run_async(
                    self._lake.get_daily_bars_batch, peer_syms[:100], 25
                )
                for s, df_b in bars_batch.items():
                    if df_b is not None and not df_b.is_empty() and df_b.height >= 5:
                        closes = df_b["close"].to_list()
                        c0 = float(closes[0] or 0.0)
                        c1 = float(closes[-1] or 0.0)
                        if c0 > 0 and c1 > 0:
                            ret20_map[s] = round((c1 - c0) / c0 * 100.0, 2)
                await self._cache.set(ret20_cache_key, ret20_map, ttl_seconds=300.0)
        except Exception:  # noqa: BLE001
            pass
        return gene_map, ret20_map


def _assign_sector_roles(
    members: list[dict[str, Any]], roles: dict[str, list[dict[str, Any]]]
) -> None:
    used: set[str] = set()

    cands_front = sorted(
        [m for m in members if m["is_limit_up"]],
        key=lambda m: (
            m["continuous_boards"],
            1 if (m["first_seal_time"] and m["first_seal_time"] <= "09:40:00") else 0,
            m["seal_amount_yi"],
            m["pct_chg"],
        ),
        reverse=True,
    )
    if not cands_front:
        # 允许 20cm 绝对领涨龙头在无涨停板块中担任前排情绪龙
        cands_front = sorted(
            members,
            key=lambda m: (m["pct_chg"], m["ret_3m"], m["amount"]),
            reverse=True,
        )
    for item in cands_front[:2]:
        item["role_key"] = "front_leader"
        item["role_label"] = (
            f"前排情绪龙({item['continuous_boards']}板)"
            if item["continuous_boards"] >= 2
            else ("20cm前排先锋" if item.get("is_20cm") else "前排情绪龙")
        )
        roles["front_leader"].append(item)
        used.add(item["symbol"])

    mv_sorted = sorted([m["circ_mv_yi"] for m in members if m["circ_mv_yi"] > 0], reverse=True)
    mv_threshold = min(150.0, mv_sorted[max(0, len(mv_sorted) // 5)] if mv_sorted else 120.0)
    # 严格把关百亿容量中军：排除流通市值 < 60 亿的小盘高换手妖股冒充中军
    cands_cap = [
        m
        for m in members
        if m["symbol"] not in used
        and (
            m["circ_mv_yi"] >= max(120.0, mv_threshold)
            or (m["circ_mv_yi"] >= 60.0 and m["amount"] >= 15e8)
        )
    ]
    cands_cap.sort(key=lambda m: (m["amount"], m["circ_mv_yi"], m["pct_chg"]), reverse=True)
    for item in cands_cap[:2]:
        item["role_key"] = "capacity_core"
        item["role_label"] = "容量中军"
        roles["capacity_core"].append(item)
        used.add(item["symbol"])

    cands_20 = [m for m in members if m["symbol"] not in used and m["is_20cm"]]
    cands_20.sort(key=lambda m: (m["pct_chg"], m["ret_3m"], m["amount"]), reverse=True)
    for item in cands_20[:2]:
        item["role_key"] = "pioneer_20cm"
        item["role_label"] = "20cm 弹性套利"
        roles["pioneer_20cm"].append(item)
        used.add(item["symbol"])

    cands_low = [
        m
        for m in members
        if m["symbol"] not in used
        and not m["is_limit_up"]
        and not m["is_broken"]
        and not m["is_limit_down"]
        and 0.3 <= m["pct_chg"] <= 7.8
        and (m["ret_20d"] is None or m["ret_20d"] <= 18.0)
    ]
    cands_low.sort(
        key=lambda m: (
            1 if m["dist_vwap_pct"] >= -0.3 else 0,
            m["ret_3m"],
            -(m["ret_20d"] if m["ret_20d"] is not None else 5.0),
            m["amount"],
        ),
        reverse=True,
    )
    for item in cands_low[:2]:
        item["role_key"] = "low_catchup"
        item["role_label"] = "低位补涨"
        roles["low_catchup"].append(item)
        used.add(item["symbol"])

    cands_drag = [
        m
        for m in members
        if m["symbol"] not in used
        and (
            m["is_broken"]
            or m["is_limit_down"]
            or m["drawdown_from_high_pct"] <= -4.5
            or m["pct_chg"] <= -3.0
        )
    ]
    cands_drag.sort(
        key=lambda m: (
            2 if m["is_limit_down"] else (1 if m["is_broken"] else 0),
            abs(m["drawdown_from_high_pct"]),
            -m["pct_chg"],
        ),
        reverse=True,
    )
    for item in cands_drag[:2]:
        item["role_key"] = "drag_anchor"
        item["role_label"] = (
            "炸板/负反馈锚" if (item["is_broken"] or item["is_limit_down"]) else "走弱拖累"
        )
        roles["drag_anchor"].append(item)
        used.add(item["symbol"])

    for m in members:
        if m["symbol"] not in used:
            if m["is_limit_up"]:
                m["role_key"] = "front_leader"
                m["role_label"] = "涨停助攻"
            elif m["pct_chg"] >= 2.0:
                m["role_key"] = "follower"
                m["role_label"] = "前排跟随"
            elif m["pct_chg"] >= 0:
                m["role_key"] = "low_catchup"
                m["role_label"] = "后排跟涨"
            else:
                m["role_key"] = "drag_anchor"
                m["role_label"] = "弱势掉队"


def _detect_sector_traps(
    target_member, roles: dict[str, list[dict[str, Any]]], avg_ret3, lu_cnt, up_ratio
):
    trap_flags: list[dict[str, Any]] = []
    if target_member is not None:
        if (
            (
                target_member["ret_3m"] >= 2.8
                or (target_member["pct_chg"] >= 4.0 and target_member["vol_burst_3m"] >= 2.2)
            )
            and avg_ret3 < 0.35
            and up_ratio < 38.0
            and lu_cnt <= 1
        ):
            trap_flags.append(
                {
                    "code": "lone_wolf_spike",
                    "severity": "danger",
                    "title": "独狼脉冲·板块无响应",
                    "detail": f"{target_member['name']} 快速拉升(3m {target_member['ret_3m']:+.2f}%)，但板块红盘仅 {up_ratio:.0f}%、均速 {avg_ret3:+.2f}%，谨防借板块名义独立诱多。",
                }
            )
        if target_member["pct_chg"] >= 2.5 and (
            target_member["main_net_inflow"] < -1.5e7 or target_member["main_net_ratio"] <= -4.0
        ):
            trap_flags.append(
                {
                    "code": "price_flow_divergence",
                    "severity": "danger",
                    "title": "拉高出货·主力资金顶背离",
                    "detail": f"{target_member['name']} 涨 {target_member['pct_chg']:+.2f}%，但主力净流出 {target_member['main_net_inflow'] / 1e8:+.2f} 亿({target_member['main_net_ratio']:+.1f}%)，典型拉高派发特征。",
                }
            )
        weak_cap = next(
            (
                c
                for c in roles["capacity_core"]
                if c["symbol"] != target_member["symbol"]
                and (c["dist_vwap_pct"] <= -1.0 or c["ret_3m"] <= -1.2 or c["pct_chg"] <= -2.0)
            ),
            None,
        )
        if weak_cap is not None and target_member["pct_chg"] >= 2.0:
            # 精准区分「跌破均价线」与「承压走弱」，消除 +0.75% 却说跌破均价线的自相矛盾
            cap_state = (
                "跌破均价线"
                if weak_cap["dist_vwap_pct"] <= -0.8
                else ("急跌跳水" if weak_cap["ret_3m"] <= -1.2 else "大幅走弱承压")
            )
            trap_flags.append(
                {
                    "code": "capacity_core_betrayal",
                    "severity": "warn",
                    "title": "中军背刺·大资金未配合",
                    "detail": f"容量中军 {weak_cap['name']} {cap_state}(现 {weak_cap['pct_chg']:+.2f}%, 偏离VWAP {weak_cap['dist_vwap_pct']:+.2f}%)，缺乏大资金护盘承接。",
                }
            )
        front_warn = next(
            (
                f
                for f in roles["front_leader"]
                if f["symbol"] != target_member["symbol"]
                and (
                    f["is_broken"]
                    or f["seal_delta_1m_pct"] <= -40.0
                    or f["drawdown_from_high_pct"] <= -3.5
                )
            ),
            None,
        )
        if front_warn is not None and target_member["pct_chg"] >= 1.5:
            trap_flags.append(
                {
                    "code": "leader_seal_retreat",
                    "severity": "danger",
                    "title": "前排松动/炸板·警惕后排接飞刀",
                    "detail": f"锚定前排 {front_warn['name']} 出现炸板或封单衰减({front_warn['seal_delta_1m_pct']:+.0f}%)，后排切勿借余温追高。",
                }
            )
        if target_member["dist_vwap_pct"] >= 4.2 and not target_member["is_limit_up"]:
            extra_wall = (
                f"且卖五/买五挂单比达 {target_member['ask_bid_ratio']:.1f}x"
                if target_member["ask_bid_ratio"] >= 2.0
                else "乖离过大"
            )
            trap_flags.append(
                {
                    "code": "vwap_overstretch",
                    "severity": "warn",
                    "title": "分时偏离均价线过冲",
                    "detail": f"{target_member['name']} 偏离 VWAP 达 {target_member['dist_vwap_pct']:+.2f}%，{extra_wall}，追高盈亏比极差。",
                }
            )
    return trap_flags


def _select_compare_targets(roles: dict[str, list[dict[str, Any]]], target_member):
    compare_targets: list[dict[str, Any]] = []
    picked_syms: set[str] = set()

    def _pick(item: dict[str, Any] | None) -> None:
        if item is None or item["symbol"] in picked_syms or len(compare_targets) >= 6:
            return
        picked_syms.add(item["symbol"])
        compare_targets.append(item)

    if target_member is not None and target_member["is_focus"]:
        _pick(target_member)
    for grp in ("front_leader", "capacity_core", "pioneer_20cm", "low_catchup", "drag_anchor"):
        if roles[grp]:
            _pick(roles[grp][0])
    if len(compare_targets) < 6 and len(roles["front_leader"]) > 1:
        _pick(roles["front_leader"][1])
    return compare_targets
