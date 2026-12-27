from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.storage.models import (
    CorporateAnnouncement,
    PortfolioPosition,
    WatchlistItem,
)


class ShortTermEnginePremarketMixin:
    async def get_pre_market_plan(
        self, trade_date_str: str | None = None, now: datetime | None = None
    ) -> dict[str, Any]:
        """聚合 08:45–09:25 盘前作战图四宫格：隔夜全球映射 + 持仓/自选隔夜公告 + 昨日观察池实时兑现 + 开盘基调（OPT-25）。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        target_td = (
            trade_date_str.strip()
            if trade_date_str and trade_date_str.strip()
            else dt_now.date().isoformat()
        )
        is_td_today = trading_calendar.is_trading_day(dt_now.date())
        is_pre_window = is_td_today and time(8, 30) <= dt_now.time() <= time(9, 30)

        if now is None:
            ttl = (
                15.0
                if is_pre_window
                else (60.0 if trading_calendar.is_market_live(dt_now) else 300.0)
            )
            return await self._cache.get_or_swr(
                f"short_term:pre_market_plan:{target_td}",
                lambda: self._compute_pre_market_plan_core(
                    target_td=target_td, dt_now=dt_now, is_pre_window=is_pre_window
                ),
                ttl_seconds=ttl,
                stale_ttl_seconds=1800.0,
            )
        return await self._compute_pre_market_plan_core(
            target_td=target_td, dt_now=dt_now, is_pre_window=is_pre_window
        )

    async def _compute_pre_market_plan_core(
        self, *, target_td: str, dt_now: datetime, is_pre_window: bool
    ) -> dict[str, Any]:
        async def _load_macro() -> dict[str, Any]:
            if self._macro is None:
                return {}
            try:
                return await self._macro.get_macro_overview()
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"盘前作战图拉取宏观映射降级: {exc}")
                return {}

        async def _load_fusion_bundle() -> tuple[Any, Any, Any, Any] | None:
            if self._fusion_provider is None:
                return None
            try:
                fusion = self._fusion_provider()
                return await asyncio.gather(
                    fusion.get_global_macro_snapshot_fast(),
                    fusion.get_latest_macro_ic_consensus(),
                    fusion.get_event_risk_guard(now=dt_now),
                    fusion.get_cross_layer_resonance(),
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"盘前作战图机构联席晨报融合降级: {exc}")
                return None

        # 并发执行宏观映射、公告扫描、昨日观察池兑现与机构联席晨报（端到端压降 >65%）
        macro_data, (scan_syms, ann_items), prev_watch, fusion_bundle = await asyncio.gather(
            _load_macro(),
            self._load_premarket_announcements(dt_now),
            self._evaluate_prev_watch_pool_realization(target_td=target_td, dt_now=dt_now),
            _load_fusion_bundle(),
        )

        global_anchors = list(macro_data.get("global_anchors") or [])
        mapping_hints = list(macro_data.get("mapping_hints") or [])
        if not mapping_hints:
            mapping_hints = ["隔夜外盘数据拉取中或暂平稳，开盘以竞价承接与主线量能为准"]

        level_rank = {"red": 0, "yellow": 1, "green": 2}
        ann_items.sort(
            key=lambda x: (
                level_rank.get(x["risk_level"], 2),
                0 if x["source_tag"] == "持仓" else 1,
                x["publish_date"],
            )
        )
        red_cnt = sum(1 for x in ann_items if x["risk_level"] == "red")
        yellow_cnt = sum(1 for x in ann_items if x["risk_level"] == "yellow")

        # 4. 综合生成今日开盘策略基调
        a50 = next((x for x in global_anchors if x.get("code") == "hf_CHA50CFD"), None)
        hxc = next((x for x in global_anchors if x.get("code") in ("gb_hxc", "100.HXC")), None)
        a50_pct = float(a50["pct_chg"]) if a50 else 0.0
        hxc_pct = float(hxc["pct_chg"]) if hxc else 0.0
        ext_score = a50_pct * 1.5 + hxc_pct * 0.6
        bullets: list[str] = []

        if red_cnt > 0:
            bullets.append(f"持仓/自选检测到 {red_cnt} 条隔夜红灯高危公告（减持/立案/问询/退市），开盘优先核查规避！")
        elif yellow_cnt > 0:
            bullets.append(f"持仓/自选检测到 {yellow_cnt} 条隔夜黄灯关注公告，注意开盘波动。")
        else:
            bullets.append("持仓与自选股近 3 日未见红黄灯重大利空公告，持仓安全垫正常。")

        if prev_watch["total_count"] > 0:
            if prev_watch["tracked_count"] > 0:
                bullets.append(
                    f"昨日观察池 ({prev_watch['source_trade_date']}) 共 {prev_watch['total_count']} 只，"
                    f"当前达标 {prev_watch['matched_count']} 只，均开 {prev_watch['avg_open_pct']:+.2f}% / 胜率 {prev_watch['win_rate_pct']:.0f}%。"
                )
            else:
                bullets.append(
                    f"上一交易日 ({prev_watch['source_trade_date']}) 复盘观察池共 {prev_watch['total_count']} 只，"
                    "待下个交易日 09:25 集合竞价定盘后自动核验达标率。"
                )
        else:
            bullets.append("暂未归档上一交易日复盘观察池，可在 15:30 盘后定价交易结束后进入每日复盘自动固化次日锚定池。")

        if macro_data.get("im_basis_warning"):
            bullets.append(str(macro_data["im_basis_warning"]))

        if red_cnt > 0 or ext_score <= -1.2 or (prev_watch["tracked_count"] >= 3 and prev_watch["avg_open_pct"] <= -1.5):
            tone_level = "cautious"
            tone_label = "谨慎防守开局"
            tone_headline = "外盘承压或持仓/高标竞价反馈偏弱，09:25–09:45 严禁盲目追高，优先处理持仓风险与观察承接。"
        elif ext_score >= 0.8 and (prev_watch["tracked_count"] == 0 or prev_watch["avg_open_pct"] >= 0.5):
            tone_level = "offensive"
            tone_label = "偏暖主线进攻"
            tone_headline = "外盘映射偏暖且高标竞价承接良性，围绕主线前排与 20cm/中军联动择强切入，仍需以 09:25 真实量比确认。"
        else:
            tone_level = "neutral"
            tone_label = "结构分化择优"
            tone_headline = "隔夜外盘与竞价整体中性分化，重点观察昨日观察池 09:25 达标率与主线前排封单强度，去弱留强。"

        # 5. P1 机构联席晨报融合
        institutional_brief: dict[str, Any] | None = None
        if fusion_bundle is not None:
            gm_snap, ic_cons, ev_guard, cl_res = fusion_bundle
            gm_banner = (gm_snap or {}).get("banner") or {}
            gm_rates = ((gm_snap or {}).get("rates") or {}).get("us10y_decomposition") or {}
            gm_rc = ((gm_snap or {}).get("cycle_risk") or {}).get("recession_credit_radar") or {}
            institutional_brief = {
                "global_macro": {
                    "quadrant": gm_banner.get("cycle_quadrant_label") or "",
                    "dollar_smile": gm_banner.get("dollar_smile_label") or "",
                    "open_rai_score": gm_banner.get("open_rai_score"),
                    "real_10y_tips": gm_rates.get("real_10y_tips"),
                    "vix": gm_rc.get("vix"),
                    "yen_carry_score": gm_banner.get("yen_carry_score"),
                    "black_swan_count": len((gm_snap or {}).get("black_swan_alerts") or []),
                },
                "latest_macro_ic": ic_cons,
                "event_risk_guard": ev_guard,
                "cross_layer_resonance": {
                    "composite_score": cl_res.get("composite_score"),
                    "regime_label": cl_res.get("regime_label"),
                    "headline": cl_res.get("headline"),
                    "divergences": (cl_res.get("divergences") or [])[:2],
                    "layers": [
                        {
                            "short_name": x.get("short_name"),
                            "score": x.get("score"),
                            "stance": x.get("stance"),
                            "key_value": x.get("key_value"),
                            "available": x.get("available"),
                        }
                        for x in (cl_res.get("layers") or [])
                    ],
                },
            }
            if ev_guard.get("level") == "high_alert":
                bullets.append(
                    f"事件护栏触发（建议仓位折扣 -{ev_guard.get('position_penalty_pct', 0)}%）："
                    + "；".join((ev_guard.get("reasons") or [])[:2])
                )
                if tone_level == "offensive":
                    tone_level = "neutral"
                    tone_label = "事件窗口控仓择优"
            if cl_res.get("divergences"):
                top_div = cl_res["divergences"][0]
                bullets.append(f"六层资金共振提示【{top_div['title']}】：{top_div['action']}")

        return {
            "data_status": "live" if (global_anchors or prev_watch["total_count"] > 0 or scan_syms) else "partial",
            "as_of": (
                dt_now.strftime("%Y-%m-%d %H:%M:%S")
                if is_pre_window or trading_calendar.is_market_live(dt_now)
                else f"{trading_calendar.effective_data_trading_day(dt_now).isoformat()} 收盘"
            ),
            "trade_date": target_td,
            "session": trading_calendar.get_session(dt_now).value,
            "is_pre_market_window": is_pre_window,
            "global_mapping": {
                "global_anchors": global_anchors,
                "mapping_hints": mapping_hints,
                "stock_bond_seesaw": macro_data.get("stock_bond_seesaw"),
                "im_basis_warning": str(macro_data.get("im_basis_warning") or ""),
            },
            "overnight_announcements": {
                "scanned_symbols": len(scan_syms),
                "red_count": red_cnt,
                "yellow_count": yellow_cnt,
                "items": ann_items[:20],
            },
            "prev_watch_pool": prev_watch,
            "opening_tone": {
                "level": tone_level,
                "label": tone_label,
                "headline": tone_headline,
                "bullets": bullets,
            },
            "institutional_brief": institutional_brief,
        }

    async def _load_premarket_announcements(
        self, dt_now: datetime
    ) -> tuple[list[str], list[dict[str, Any]]]:
        async with self._db.read_session() as sess:
            pf_rows = (await sess.execute(select(PortfolioPosition))).scalars().all()
            wl_rows = (await sess.execute(select(WatchlistItem))).scalars().all()

        symbol_source_tag: dict[str, str] = {}
        symbol_name_hint: dict[str, str] = {}
        for p in pf_rows:
            symbol_source_tag[p.symbol] = "持仓"
            if p.name:
                symbol_name_hint[p.symbol] = p.name
        for w in wl_rows:
            if w.symbol not in symbol_source_tag:
                symbol_source_tag[w.symbol] = "自选"
            if w.name and w.symbol not in symbol_name_hint:
                symbol_name_hint[w.symbol] = w.name

        s_syms = list(symbol_source_tag.keys())[:24]
        cutoff_date = (dt_now.date() - timedelta(days=3)).isoformat()
        items: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        if s_syms:
            async with self._db.read_session() as sess:
                db_anns = (
                    (
                        await sess.execute(
                            select(CorporateAnnouncement)
                            .where(
                                CorporateAnnouncement.symbol.in_(s_syms),
                                CorporateAnnouncement.publish_date >= cutoff_date,
                            )
                            .order_by(CorporateAnnouncement.publish_date.desc())
                            .limit(40)
                        )
                    )
                    .scalars()
                    .all()
                )
            for a in db_anns:
                if a.ann_id in seen_ids:
                    continue
                seen_ids.add(a.ann_id)
                items.append(
                    {
                        "ann_id": a.ann_id,
                        "symbol": a.symbol,
                        "name": a.name or symbol_name_hint.get(a.symbol, a.symbol),
                        "source_tag": symbol_source_tag.get(a.symbol, "自选"),
                        "title": a.title,
                        "category": a.category,
                        "risk_level": a.risk_level,
                        "publish_date": a.publish_date,
                        "url": a.url,
                    }
                )

            covered_syms = {x["symbol"] for x in items}
            need_fetch = [s for s in s_syms if s not in covered_syms][:8]
            if need_fetch and self._risk is not None:
                sem = asyncio.Semaphore(6)

                async def _scan_one(sym: str) -> list[dict[str, Any]]:
                    async with sem:
                        try:
                            rows, _ = await asyncio.wait_for(
                                self._risk.fetch_cninfo_announcements(sym, limit=4),
                                timeout=2.2,
                            )
                            return rows
                        except Exception:  # noqa: BLE001
                            return []

                fetched_batches = await asyncio.gather(*[_scan_one(s) for s in need_fetch])
                for batch in fetched_batches:
                    for a in batch:
                        aid = str(a.get("ann_id") or "")
                        pub_d = str(a.get("publish_date") or "")[:10]
                        if not aid or aid in seen_ids or (pub_d and pub_d < cutoff_date):
                            continue
                        seen_ids.add(aid)
                        sym = str(a.get("symbol") or "")
                        items.append(
                            {
                                "ann_id": aid,
                                "symbol": sym,
                                "name": str(a.get("name") or symbol_name_hint.get(sym, sym)),
                                "source_tag": symbol_source_tag.get(sym, "自选"),
                                "title": str(a.get("title") or ""),
                                "category": str(a.get("category") or "常规公告"),
                                "risk_level": str(a.get("risk_level") or "green"),
                                "publish_date": pub_d,
                                "url": str(a.get("url") or ""),
                            }
                        )
        return s_syms, items
