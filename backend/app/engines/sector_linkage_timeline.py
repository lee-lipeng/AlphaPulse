from __future__ import annotations

import asyncio
import math
import statistics
from collections import defaultdict
from datetime import datetime
from typing import Any

from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import (
    calc_limit_prices,
    is_index_symbol,
    normalize_symbol,
)
from app.engines.universe import (
    compute_adaptive_vwap,
)
from app.operations.scope import public_only

from .sector_linkage_common import (
    _bar_field,
    _extract_hhmm,
    is_current_quote_day,
    minute_reference_price,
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
    ) -> tuple[list[dict[str, Any]], float]:
        """返回归一化分时点及其对应的昨收，避免曲线和摘要采用不同基准。"""
        pts: list[dict[str, Any]] = []
        # 盘中临时归档可能只有半天，不能盖住后续实时行情。
        if archived_rows and (is_historical or archived_rows[-1].get("hhmm") == "15:00"):
            prev_close = minute_reference_price(archived_rows[0], prev_close)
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
            return pts, prev_close

        if is_historical:
            return [], prev_close

        bar_cache_key = f"linkage:1m_pts:{target_td}:{trading_calendar.get_session().value}:{sym}"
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
            return [], prev_close

        filtered = [
            b
            for b in bars
            if str(_bar_field(b, "time", "")).strip().replace("T", " ")[:10] == target_td
            and float(_bar_field(b, "close", 0.0) or 0.0) > 0
        ]
        if not filtered:
            return [], prev_close
        ref_prev = minute_reference_price(filtered[0], prev_close)
        if ref_prev <= 0:
            return [], 0.0
        cum_vol = 0.0
        cum_amt = 0.0
        by_hhmm_pt: dict[str, dict[str, Any]] = {}
        for b in filtered:
            hhmm = _extract_hhmm(str(_bar_field(b, "time", "")))
            if not hhmm or hhmm < "09:30" or hhmm > "15:00" or ("11:30" < hhmm < "13:00"):
                continue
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
            pct_v = round((c_px - ref_prev) / ref_prev * 100.0, 2)
            vw_pct = round((vwap_px - ref_prev) / ref_prev * 100.0, 2)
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
            await self._cache.set(bar_cache_key, (pts, ref_prev), ttl_seconds=ttl_1m)
        return pts, ref_prev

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
        is_historical = not is_current_quote_day(target_td, dt_now)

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

        # 分时曲线只需要证券名称，实时快照完整时连名称目录也无需另取。
        name_map: dict[str, str] = {}
        if is_historical:
            name_map, _ = await self._universe.get_name_and_industry_maps()
            quote_map = await self._load_historical_quote_map(target_td, norm_syms, name_map)
        else:
            quote_map = await self._ensure_quote_map()
            if any(not (quote_map.get(sym) and quote_map[sym].name) for sym in norm_syms):
                name_map, _ = await self._universe.get_name_and_industry_maps()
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
            pts, prev_close = await self._load_symbol_1m_points(
                sym,
                prev_close=prev_close,
                target_td=target_td,
                is_historical=is_historical,
                archived_rows=archived.get(sym),
                sem=sem,
                is_index=is_index_symbol(sym),
            )
            last_pt = pts[-1] if pts else None
            price = float(q.price) if (q and q.price > 0) else (float(last_pt["price"]) if last_pt else 0.0)
            if last_pt and last_pt["hhmm"] == "15:00" and (is_historical or archived.get(sym)):
                # 收盘快照和涨跌幅取同一归档，避免与复权日线口径混用。
                price = float(last_pt["price"])
                pct_chg = float(last_pt["pct"])
            else:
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
            idx_pts, _ = await self._load_symbol_1m_points(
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
            pts, prev_close = await self._load_symbol_1m_points(
                sym,
                prev_close=prev_close,
                target_td=target_td,
                is_historical=is_historical,
                archived_rows=archived.get(sym),
                sem=sem,
                is_index=is_index_symbol(sym),
            )
            up_lim, _ = calc_limit_prices(prev_close, sym, item.get("name") or sym) if prev_close > 0 else (0.0, 0.0)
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
    async def get_sector_minute_samples(self, trade_date: str) -> dict[str, Any]:
        """实采稀疏时按需查询同日板块指数和成分样本。独立缓存，绝不写回实采表或参与雷达评分。"""
        now = datetime.now(CN_TZ)
        moment = trading_calendar.effective_quote_datetime(now)
        empty = {"trade_date": trade_date, "sectors": [], "breadth": []}
        if not is_current_quote_day(trade_date, now) or moment.strftime("%H:%M") < "09:31":
            return empty
        radar = await self.get_intraday_radar(trade_date)
        nodes = {entry["theme"]: entry.get("board_code") or "" for entry in radar["sector_race_series"][:8]}
        if not nodes or radar["trade_date"] != trade_date:
            return empty
        cutoff = moment.strftime("%H:%M")
        need_breadth = len(radar["sentiment_intraday_curve"]) < 2
        missing = {r["theme"] for r in radar["sector_race_series"][:8] if len(r["points"]) < 2}
        if not missing and not need_breadth:
            return empty

        async def load():
            _, concept_syms, _, _ = await self._load_concept_members_and_map()
            quotes = self._universe.get_latest_quotes_map()
            sem = asyncio.Semaphore(4)
            indices: dict[str, list[dict[str, Any]]] = {}

            async def members(name: str, code: str) -> list[str]:
                # 同一板块有指数分时就直接用指数，样本只用于补充对照，不能和实采点拼接。
                source = self._router.get_provider("eastmoney" if code.startswith("BK") else "sina") if code else None
                if source and name in missing and hasattr(source, "fetch_sector_minutes"):
                    try:
                        async with sem:
                            rows = await source.fetch_sector_minutes(code, trade_date)
                        points = [row for row in rows if row["tick_time"] <= cutoff]
                        if len(points) >= 2:
                            indices[name] = points
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"{name} 板块分时暂不可用: {exc}")
                if not need_breadth and (name not in missing or name in indices):
                    return []
                if source and hasattr(source, "fetch_sector_members"):
                    try:
                        async with sem:
                            symbols = await source.fetch_sector_members(code)
                        if len(symbols) >= 2:
                            return symbols[:4]
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"{name} 成分查询暂不可用: {exc}")
                # 本地只取精确同名的成分，不按相似简称猜测映射。
                peers = (sym for sym in concept_syms.get(name, []) if sym in quotes and quotes[sym].amount > 0)
                return sorted(peers, key=lambda sym: quotes[sym].amount, reverse=True)[:4]

            groups = dict(zip(nodes, await asyncio.gather(*(members(k, v) for k, v in nodes.items())), strict=True))
            # 最多 8 个板块，每个 4 只，跨板块去重后共用已有 32 只批量分时接口。
            symbols = list(dict.fromkeys(sym for group in groups.values() if len(group) >= 2 for sym in group))
            result = empty
            if symbols:
                curves = await self.get_batch_intraday_1m(symbols, trade_date=trade_date, now=now)
                if curves["trade_date"] == trade_date:
                    result = _aggregate_minute_samples(groups, curves, cutoff)
            samples = {row["theme"]: row for row in result["sectors"]}
            for name, points in indices.items():
                samples[name] = {"theme": name, "source": "index", "symbols": [], "points": points}
            return {**result, "sectors": [samples[name] for name in nodes if name in samples]}

        # 同组板块仅名次变化可复用。同日实采的缺口变化、时段切换则重新核对。
        key = (
            f"linkage:samples:{trade_date}:{trading_calendar.get_session(now).value}:"
            f"{need_breadth}:{sorted(missing)}:{sorted(nodes.items())}"
        )

        def complete(result):
            # 暂缺成分或某条指数时可以展示已返回部分，不能把缺测锁进休市长缓存。
            return (not need_breadth or len(result["breadth"]) >= 2) and missing.issubset(
                row["theme"] for row in result["sectors"] if len(row["points"]) >= 2
            )

        return await self._cache.get_or_swr(
            key, load, ttl_seconds=60 if trading_calendar.is_market_live(now) else 1800,
            validator=complete,
        )

    async def get_intraday_radar(
        self, trade_date: str | None = None, now: datetime | None = None
    ) -> dict[str, Any]:
        """聚合全天板块强度赛跑、进攻/退潮双翼、跷跷板、电风扇轮动、情绪轨、对齐官方四池的负反馈墙与决策指引（SWR 单飞保护）。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        effective_td = trading_calendar.effective_data_trading_day(dt_now).isoformat()
        target_td = (trade_date or effective_td).strip()[:10]
        is_live = trading_calendar.is_market_live(dt_now) and target_td == effective_td

        radar_cache_key = f"linkage:radar:{target_td}:{effective_td}:{trading_calendar.get_session(dt_now).value}"
        if public_only.get():
            # 公共快照不计算本机风控和决策建议，不能覆盖终端使用的缓存。
            radar_cache_key += ":public"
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

def _aggregate_minute_samples(
    groups: dict[str, list[str]], curves: dict[str, Any], cutoff: str
) -> dict[str, Any]:
    """板块内固定样本等权，跨板块去重。某分钟未成交或缺测时不前填、不外推。"""
    values: dict[str, dict[str, float]] = {}
    for symbol, item in curves["series"].items():
        if not item.get("prev_close") or item["prev_close"] <= 0:
            continue
        minutes = {
            p["hhmm"]: p["pct"] for p in item["points"]
            if "09:30" <= p["hhmm"] <= min("15:00", cutoff)
            and not "11:30" < p["hhmm"] < "13:00"
            and p.get("pct") is not None and math.isfinite(p["pct"])
        }
        if len(minutes) > 1:
            values[symbol] = minutes
    sectors = []
    used: set[str] = set()
    for name, members in groups.items():
        symbols = list(dict.fromkeys(sym for sym in members if sym in values))
        if len(symbols) < 2:
            continue
        common = set.intersection(*(set(values[sym]) for sym in symbols))
        if len(common) < 2:
            continue
        sectors.append({
            "theme": name,
            "source": "members",
            "symbols": symbols,
            "points": [
                {"tick_time": tick, "avg_pct": round(statistics.fmean(values[s][tick] for s in symbols), 2)}
                for tick in sorted(common)
            ],
        })
        used.update(symbols)

    by_minute: dict[str, list[float]] = defaultdict(list)
    for symbol in used:
        for tick, pct in values[symbol].items():
            by_minute[tick].append(pct)
    breadth = [
        {
            "tick_time": tick,
            "up_ratio": round(sum(v > 0 for v in vals) / len(vals) * 100, 1),
            "median_pct": round(statistics.median(vals), 2),
            "count": len(vals),
        }
        for tick, vals in sorted(by_minute.items()) if len(vals) == len(used)
    ]
    return {"trade_date": curves["trade_date"], "sectors": sectors, "breadth": breadth}
