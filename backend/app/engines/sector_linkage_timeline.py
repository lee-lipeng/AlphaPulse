from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime
from typing import Any

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import (
    calc_limit_prices,
    normalize_symbol,
)
from app.engines.universe import (
    compute_adaptive_vwap,
)

from .sector_linkage_common import (
    _bar_field,
    _extract_hhmm,
)


class SectorLinkageEngineTimelineMixin:
    async def _load_symbol_1m_points(
        self,
        sym: str,
        *,
        prev_close: float,
        target_td: str,
        is_historical: bool,
        archived_rows: list[dict[str, Any]] | None,
        sem: asyncio.Semaphore,
        is_index: bool = False,
    ) -> list[dict[str, Any]]:
        """加载单只标的当日/历史日 1m 归一化分时点（DuckDB 归档 -> 内存缓存 -> 实时分时通道）。"""
        pts: list[dict[str, Any]] = []
        if archived_rows:
            for b in archived_rows:
                close_px = float(b["close"])
                pct_v = float(b.get("pct_chg") or 0.0)
                if pct_v == 0.0 and prev_close > 0:
                    pct_v = round((close_px - prev_close) / prev_close * 100.0, 2)
                vw = b.get("vwap")
                vw_pct = (
                    round((float(vw) - prev_close) / prev_close * 100.0, 2)
                    if (vw and prev_close > 0)
                    else None
                )
                pts.append(
                    {
                        "hhmm": b["hhmm"],
                        "price": round(close_px, 3),
                        "pct": pct_v,
                        "vwap": round(float(vw), 3) if vw else None,
                        "vwap_pct": vw_pct,
                        "volume": float(b.get("volume") or 0.0),
                        "amount": float(b.get("amount") or 0.0),
                    }
                )
            return pts

        if is_historical:
            return []

        bar_cache_key = f"linkage:1m_pts:{target_td}:{sym}"
        cached_pts = await self._cache.get(bar_cache_key)
        if cached_pts is not None:
            return cached_pts

        async with sem:
            try:
                bars, _ = await asyncio.wait_for(
                    self._router.fetch_period_bars(sym, period="1m", count=260, is_index=is_index),
                    timeout=6.5,
                )
            except Exception:  # noqa: BLE001
                bars = []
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
        ref_prev = prev_close
        if ref_prev <= 0 and filtered:
            ref_prev = float(_bar_field(filtered[0], "open", 0.0) or _bar_field(filtered[0], "close", 0.0))
        cum_vol = 0.0
        cum_amt = 0.0
        by_hhmm_pt: dict[str, dict[str, Any]] = {}
        for b in filtered:
            hhmm = _extract_hhmm(str(_bar_field(b, "time", "")))
            if not hhmm or hhmm < "09:30" or hhmm > "15:00" or ("11:30" < hhmm < "13:00"):
                continue
            if hhmm == "13:00":
                hhmm = "13:01"
            c_px = float(_bar_field(b, "close", 0.0) or 0.0)
            vol = max(0.0, float(_bar_field(b, "volume", 0.0) or 0.0))
            raw_amt = _bar_field(b, "amount")
            amt = float(raw_amt) if (raw_amt is not None and float(raw_amt) > 0) else vol * c_px
            raw_vwap = _bar_field(b, "vwap")
            if raw_vwap is not None and float(raw_vwap) > 0:
                vwap_px = float(raw_vwap)
            else:
                cum_vol += vol
                cum_amt += amt
                vwap_px = compute_adaptive_vwap(c_px, cum_vol, cum_amt, c_px * 0.9, c_px * 1.1) if cum_vol > 0 else c_px
            if vwap_px < c_px * 0.7 or vwap_px > c_px * 1.3:
                vwap_px = c_px
            pct_v = round((c_px - ref_prev) / ref_prev * 100.0, 2) if ref_prev > 0 else 0.0
            vw_pct = round((vwap_px - ref_prev) / ref_prev * 100.0, 2) if ref_prev > 0 else 0.0
            by_hhmm_pt[hhmm] = {
                "hhmm": hhmm,
                "price": round(c_px, 3),
                "pct": pct_v,
                "vwap": round(vwap_px, 3),
                "vwap_pct": vw_pct,
                "volume": round(vol, 2),
                "amount": round(amt, 2),
            }
        pts = [by_hhmm_pt[k] for k in sorted(by_hhmm_pt.keys())]
        if pts:
            ttl_1m = 15.0 if trading_calendar.is_market_live() else 300.0
            await self._cache.set(bar_cache_key, pts, ttl_seconds=ttl_1m)
        return pts

    @staticmethod
    def _detect_intraday_events(
        pts: list[dict[str, Any]], up_lim: float
    ) -> list[dict[str, Any]]:
        """从 1m 分时曲线中提炼首封、炸板、回封、脉冲点火与跌破均价线关键事件节点。"""
        events: list[dict[str, Any]] = []
        sealed_once = False
        broken_once = False
        resealed_once = False
        ignited_once = False
        broke_vwap_once = False
        for idx, p in enumerate(pts):
            px = p["price"]
            if up_lim > 0 and not sealed_once and px >= up_lim - 0.004:
                sealed_once = True
                events.append({"hhmm": p["hhmm"], "type": "first_seal", "label": "首封", "pct": p["pct"]})
            elif sealed_once and not broken_once and up_lim > 0 and px < up_lim * 0.996:
                broken_once = True
                events.append({"hhmm": p["hhmm"], "type": "broken", "label": "炸板", "pct": p["pct"]})
            elif broken_once and not resealed_once and up_lim > 0 and px >= up_lim - 0.004:
                resealed_once = True
                events.append({"hhmm": p["hhmm"], "type": "reseal", "label": "回封", "pct": p["pct"]})
            if idx >= 3 and not ignited_once:
                jump3 = p["pct"] - pts[idx - 3]["pct"]
                if jump3 >= 2.8:
                    ignited_once = True
                    events.append({"hhmm": p["hhmm"], "type": "ignition", "label": "点火", "pct": p["pct"]})
            if (
                idx >= 10
                and not broke_vwap_once
                and p["vwap_pct"] is not None
                and p["pct"] < p["vwap_pct"] - 1.2
                and pts[idx - 1]["pct"] >= (pts[idx - 1]["vwap_pct"] or -99) - 0.5
            ):
                broke_vwap_once = True
                events.append({"hhmm": p["hhmm"], "type": "break_vwap", "label": "破均线", "pct": p["pct"]})
        return events[:5]

    async def get_batch_intraday_1m(
        self,
        symbols: list[str],
        *,
        trade_date: str | None = None,
        include_index: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """批量获取多只个股的 1m 归一化分时曲线（含 VWAP 均价线、量能与事件打点），供全站卡片与自由对比复用。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        effective_td = trading_calendar.effective_data_trading_day(dt_now).isoformat()
        target_td = (trade_date or effective_td).strip()[:10]
        is_historical = target_td != effective_td

        norm_syms: list[str] = []
        seen: set[str] = set()
        for raw in symbols:
            txt = str(raw or "").strip()
            if not txt:
                continue
            try:
                std = normalize_symbol(txt).standard
            except ValueError:
                continue
            if std not in seen:
                seen.add(std)
                norm_syms.append(std)
            if len(norm_syms) >= 32:
                break

        if not norm_syms and not include_index:
            return {
                "trade_date": target_td,
                "is_historical": is_historical,
                "session": trading_calendar.get_session(dt_now).value,
                "index_curve": [],
                "series": {},
            }

        _, _, name_map, _ = await self._load_concept_members_and_map()
        quote_map = (
            await self._load_historical_quote_map(target_td, norm_syms, name_map)
            if is_historical
            else await self._ensure_quote_map()
        )
        query_syms = list(norm_syms)
        if include_index and "000001.SH" not in query_syms:
            query_syms.append("000001.SH")

        archived: dict[str, list[dict[str, Any]]] = {}
        try:
            archived = await self._lake.run_async(
                self._lake.get_intraday_focus_bars, target_td, query_syms
            )
        except Exception:  # noqa: BLE001
            archived = {}

        sem = asyncio.Semaphore(8)

        async def _build_one(sym: str) -> tuple[str, dict[str, Any]]:
            q = quote_map.get(sym)
            name = (q.name if q and q.name else name_map.get(sym, sym))
            prev_close = float(q.prev_close) if (q and q.prev_close > 0) else 0.0
            pts = await self._load_symbol_1m_points(
                sym,
                prev_close=prev_close,
                target_td=target_td,
                is_historical=is_historical,
                archived_rows=archived.get(sym),
                sem=sem,
                is_index=False,
            )
            last_pt = pts[-1] if pts else None
            price = float(q.price) if (q and q.price > 0) else (float(last_pt["price"]) if last_pt else 0.0)
            pct_chg = (
                round(float(q.pct_chg), 2)
                if q is not None
                else (round(float(last_pt["pct"]), 2) if last_pt else 0.0)
            )
            dist_vwap_pct = (
                round(float(last_pt["pct"]) - float(last_pt["vwap_pct"]), 2)
                if (last_pt and last_pt.get("vwap_pct") is not None)
                else 0.0
            )
            up_lim, _ = calc_limit_prices(prev_close, sym, name) if prev_close > 0 else (0.0, 0.0)
            events = self._detect_intraday_events(pts, up_lim)
            return sym, {
                "symbol": sym,
                "name": name,
                "price": round(price, 3),
                "prev_close": round(prev_close, 3),
                "pct_chg": pct_chg,
                "dist_vwap_pct": dist_vwap_pct,
                "points": pts,
                "events": events,
            }

        async def _build_index() -> list[dict[str, Any]]:
            if not include_index:
                return []
            q_idx = quote_map.get("000001.SH")
            prev_c = float(q_idx.prev_close) if (q_idx and q_idx.prev_close > 0) else 0.0
            idx_pts = await self._load_symbol_1m_points(
                "000001.SH",
                prev_close=prev_c,
                target_td=target_td,
                is_historical=is_historical,
                archived_rows=archived.get("000001.SH"),
                sem=sem,
                is_index=True,
            )
            return [{"hhmm": p["hhmm"], "pct": p["pct"], "price": p["price"]} for p in idx_pts]

        built_items, index_curve = await asyncio.gather(
            asyncio.gather(*[_build_one(s) for s in norm_syms]),
            _build_index(),
        )
        return {
            "trade_date": target_td,
            "is_historical": is_historical,
            "session": trading_calendar.get_session(dt_now).value,
            "index_curve": index_curve,
            "series": {sym: item for sym, item in built_items},
        }

    async def _build_synced_intraday_overlay(
        self,
        targets: list[dict[str, Any]],
        *,
        target_td: str,
        is_historical: bool,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """并发拉取或读取归档 1m 分时（修复 count=260 与 dict 字段解析 + 15s/300s 单票缓存）。"""
        syms = [t["symbol"] for t in targets]
        archived: dict[str, list[dict[str, Any]]] = {}
        try:
            archived = await self._lake.run_async(
                self._lake.get_intraday_focus_bars, target_td, syms
            )
        except Exception:  # noqa: BLE001
            archived = {}

        sem = asyncio.Semaphore(6)

        async def _load_one(item: dict[str, Any]) -> dict[str, Any]:
            sym = item["symbol"]
            prev_close = float(item.get("prev_close") or 0.0)
            up_lim, _ = calc_limit_prices(prev_close, sym, item.get("name") or sym)
            pts = await self._load_symbol_1m_points(
                sym,
                prev_close=prev_close,
                target_td=target_td,
                is_historical=is_historical,
                archived_rows=archived.get(sym),
                sem=sem,
                is_index=False,
            )
            events = self._detect_intraday_events(pts, up_lim)
            return {
                "symbol": sym,
                "name": item["name"],
                "role_key": item["role_key"],
                "role_label": item["role_label"],
                "is_focus": bool(item.get("is_focus")),
                "pct_chg": item["pct_chg"],
                "dist_vwap_pct": item["dist_vwap_pct"],
                "points": pts,
                "events": events,
            }

        series_list = await asyncio.gather(*[_load_one(t) for t in targets])

        by_hhmm: dict[str, list[float]] = defaultdict(list)
        for s in series_list:
            for p in s["points"]:
                by_hhmm[p["hhmm"]].append(p["pct"])
        composite = [
            {"hhmm": hh, "pct": round(sum(vals) / len(vals), 2)}
            for hh, vals in sorted(by_hhmm.items())
            if vals
        ]
        return list(series_list), composite

    # =========================================================================
    # 3. 盘中资金进攻 vs 退潮双翼雷达 & 盘中决策指引（带 6s 缓存防高频重复遍历）
    # =========================================================================
    async def get_intraday_radar(
        self, trade_date: str | None = None, now: datetime | None = None
    ) -> dict[str, Any]:
        """聚合全天板块强度赛跑、进攻/退潮双翼、跷跷板、电风扇轮动、情绪轨、对齐官方四池的负反馈墙与决策指引（SWR 单飞保护）。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        effective_td = trading_calendar.effective_data_trading_day(dt_now).isoformat()
        target_td = (trade_date or effective_td).strip()[:10]
        is_live = trading_calendar.is_market_live(dt_now) and target_td == effective_td

        radar_cache_key = f"linkage:radar:{target_td}"
        if now is None:
            return await self._cache.get_or_swr(
                radar_cache_key,
                lambda: self._compute_intraday_radar_core(
                    dt_now=dt_now, target_td=target_td, is_live=is_live
                ),
                ttl_seconds=8.0 if is_live else 180.0,
                stale_ttl_seconds=1800.0,
            )
        return await self._compute_intraday_radar_core(
            dt_now=dt_now, target_td=target_td, is_live=is_live
        )
