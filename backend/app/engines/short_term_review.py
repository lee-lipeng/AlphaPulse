from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, time
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.core.symbol import (
    normalize_theme_name,
)
from app.engines.universe import compute_adaptive_vwap
from app.operations.scope import observing
from app.providers.base import QuoteSnapshot
from app.storage.models import (
    DailyReviewSnapshot,
    TradeJournalEntry,
)

from .short_term_common import UNIVERSE_NAME_MAP, ReviewUnavailableError


class ShortTermEngineReviewMixin:
    # =========================================================================
    # FR-12 & OPT-21 & FIX-04: 每日自动化复盘快照写保护、历史时空回放与错题本归因
    # =========================================================================
    async def get_daily_review(
        self,
        trade_date_str: str | None = None,
        now: datetime | None = None,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """今日生成，历史只读；仅在收盘缓冲期结束后归档今日。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        today = dt_now.date().isoformat()
        latest_completed = trading_calendar.latest_completed_trading_day(dt_now).isoformat()
        can_build_today = (
            trading_calendar.is_trading_day(dt_now.date()) and dt_now.time() >= time(9, 25)
        )
        target_date = (
            trade_date_str if trade_date_str is not None
            else (today if can_build_today else latest_completed)
        )
        try:
            parsed_date = date.fromisoformat(target_date)
            if parsed_date.isoformat() != target_date:
                raise ValueError
        except ValueError as exc:
            raise ReviewUnavailableError("请选择有效的交易日期（YYYY-MM-DD）。") from exc
        if target_date > today or not trading_calendar.is_trading_day(parsed_date):
            raise ReviewUnavailableError(f"{target_date} 不是可用的复盘交易日。")
        is_today = target_date == today and can_build_today
        is_intraday_preview = is_today and dt_now.time() < time(15, 30)

        async with self._db.read_session() as sess:
            snap = await sess.scalar(
                select(DailyReviewSnapshot).where(DailyReviewSnapshot.trade_date == target_date)
            )
            all_dates_rows = (
                await sess.execute(
                    select(DailyReviewSnapshot.trade_date)
                    .where(DailyReviewSnapshot.summary_json != "{}")
                    .order_by(DailyReviewSnapshot.trade_date.desc())
                    .limit(120)
                )
            ).scalars().all()
            journals = (
                await sess.execute(
                    select(TradeJournalEntry)
                    .where(TradeJournalEntry.trade_date == target_date)
                    .order_by(TradeJournalEntry.id.desc())
                )
            ).scalars().all()
            all_journals = (
                await sess.execute(
                    select(TradeJournalEntry).where(TradeJournalEntry.trade_date <= target_date)
                )
            ).scalars().all()

        available_dates = sorted({target_date, *all_dates_rows}, reverse=True)
        journal_attribution = self._compute_journal_attribution(all_journals)
        journal_items = [
            {
                "id": j.id,
                "trade_date": j.trade_date,
                "symbol": j.symbol,
                "name": j.name,
                "direction": j.direction,
                "mistake_tag": j.mistake_tag,
                "pnl_pct": j.pnl_pct,
                "reflection": j.reflection,
                "next_plan": j.next_plan,
                "created_at": j.created_at.isoformat(),
            }
            for j in journals
        ]

        saved_summary = None
        if snap and snap.summary_json:
            try:
                parsed_summary = json.loads(snap.summary_json)
            except json.JSONDecodeError:
                parsed_summary = None
            if isinstance(parsed_summary, dict) and parsed_summary.get("trade_date") == target_date:
                saved_summary = parsed_summary
        if not is_intraday_preview and saved_summary is not None and (not is_today or not force_refresh):
            try:
                watch_pool = json.loads(snap.watch_pool_json or "[]")
            except json.JSONDecodeError:
                watch_pool = []
            saved_watch = [
                {**w, "theme": normalize_theme_name(str(w.get("theme") or ""))}
                if isinstance(w, dict)
                else w
                for w in (watch_pool if isinstance(watch_pool, list) else [])
            ]
            prev_realization = await self._evaluate_prev_watch_pool_realization(
                target_td=target_date,
                dt_now=dt_now,
            )
            saved_summary.update(
                {
                    "trade_date": target_date,
                    "is_historical_replay": not is_today,
                    "is_intraday_preview": False,
                    "available_dates": available_dates,
                    "next_day_watch_pool": saved_watch,
                    "prev_watch_pool_realization": prev_realization,
                    "user_note": snap.user_note,
                    "ai_summary": snap.ai_summary,
                    "journals": journal_items,
                    "journal_attribution": journal_attribution,
                }
            )
            return saved_summary

        if not is_today:
            raise ReviewUnavailableError(f"{target_date} 尚无已归档的复盘快照。")

        auction_data, anom_cap_data, sent_ladder_data, active_quotes_bundle = await asyncio.gather(
            self.get_auction_analysis(now=dt_now),
            self.get_anomaly_and_capital_flow(now=dt_now),
            self.get_sentiment_and_ladder(),
            self._fetch_active_pool_quotes(),
        )
        idx_quotes, _, etf_quotes, _ = active_quotes_bundle

        watch_candidates: list[dict[str, Any]] = []
        seen_syms: set[str] = set()
        for item in sent_ladder_data["pools"]["limit_up"][:4]:
            seen_syms.add(item["symbol"])
            reg_warn = f"（{item['reg_status']}）" if item.get("reg_status") else ""
            watch_candidates.append(
                {
                    "symbol": item["symbol"],
                    "name": item["name"],
                    "theme": item["theme"],
                    "role": f"{item['continuous_boards']}板空间高标{reg_warn}",
                    "price": item["price"],
                    "pct_chg": item["pct_chg"],
                    "anchor_rule": "次日竞价高开 >2% 且不破分时 VWAP 均价线视为弱转强/晋级确认；低开核按钮放弃",
                }
            )
        for item in anom_cap_data["stock_inflow_top"][:4]:
            if item["symbol"] in seen_syms:
                continue
            seen_syms.add(item["symbol"])
            watch_candidates.append(
                {
                    "symbol": item["symbol"],
                    "name": item["name"],
                    "theme": item["theme"],
                    "role": "真实主力净买核心",
                    "price": item["price"],
                    "pct_chg": item["pct_chg"],
                    "anchor_rule": "趋势容量中军，仅考虑缩量回踩 MA5/MA10 分歧低吸，忌缩量加速追高",
                }
            )

        core_payload = {
            "trade_date": target_date,
            "is_historical_replay": False,
            "is_intraday_preview": is_intraday_preview,
            "available_dates": available_dates,
            "session": trading_calendar.get_session(dt_now).value,
            "auction_benchmark": auction_data["benchmark"],
            "indices": [q.model_dump(mode="json") for q in idx_quotes],
            "liquidity": anom_cap_data["liquidity_overview"],
            "post_northbound": anom_cap_data["post_northbound_macro"],
            "sentiment": sent_ladder_data["sentiment"],
            "top_sectors": anom_cap_data["sector_flows"][:6],
            "ladder_summary": sent_ladder_data["ladder"],
            "dragon_tiger": sent_ladder_data["dragon_tiger"][:8],
            "broad_etfs": [q.model_dump(mode="json") for q in etf_quotes],
        }

        # 往日不得用当前行情补写；15:30 前的今日数据也只作预览。
        if not observing.get() and not is_intraday_preview:
            await self._upsert_review_snapshot(target_date, core_payload, watch_candidates)

        prev_realization = await self._evaluate_prev_watch_pool_realization(
            target_td=target_date,
            dt_now=dt_now,
        )

        return {
            **core_payload,
            "next_day_watch_pool": watch_candidates,
            "prev_watch_pool_realization": prev_realization,
            "user_note": snap.user_note if snap else "",
            "ai_summary": snap.ai_summary if snap else "",
            "journals": journal_items,
            "journal_attribution": journal_attribution,
        }

    # =========================================================================
    # OPT-25：盘前作战图（08:45–09:25）与昨日复盘观察池实时竞价/盘中兑现追踪
    # =========================================================================
    async def _evaluate_prev_watch_pool_realization(
        self,
        *,
        target_td: str,
        dt_now: datetime,
        quotes_map: dict[str, QuoteSnapshot] | None = None,
    ) -> dict[str, Any]:
        """读取上一已归档交易日复盘观察池，关联当日实时开盘、09:25 竞价与盘中高低点核算胜率与溢价（OPT-25）。"""
        target_day = date.fromisoformat(target_td)
        previous_day = trading_calendar.previous_trading_day(target_day)
        async with self._db.read_session() as sess:
            prev_snap = await sess.get(DailyReviewSnapshot, previous_day.isoformat())
        if prev_snap is None:
            return {
                "source_trade_date": None,
                "total_count": 0,
                "tracked_count": 0,
                "matched_count": 0,
                "win_rate_pct": 0.0,
                "avg_open_pct": 0.0,
                "avg_high_pct": 0.0,
                "avg_current_pct": 0.0,
                "items": [],
            }

        try:
            raw_pool = json.loads(prev_snap.watch_pool_json or "[]")
        except json.JSONDecodeError:
            raw_pool = []
        if not isinstance(raw_pool, list) or not raw_pool:
            return {
                "source_trade_date": prev_snap.trade_date,
                "total_count": 0,
                "tracked_count": 0,
                "matched_count": 0,
                "win_rate_pct": 0.0,
                "avg_open_pct": 0.0,
                "avg_high_pct": 0.0,
                "avg_current_pct": 0.0,
                "items": [],
            }

        watch_syms = [str(x.get("symbol") or "").strip() for x in raw_pool if x.get("symbol")]
        cur_sess = trading_calendar.get_session(dt_now)
        in_live_auction = cur_sess in (MarketSession.AUCTION_CANCEL, MarketSession.AUCTION_LOCKED)
        eff_quote_td = (
            dt_now.date().isoformat()
            if in_live_auction
            else trading_calendar.effective_data_trading_day(dt_now).isoformat()
        )
        # 09:15 集合竞价启动后即可追踪昨日观察池的实时虚拟撮合/开盘兑现；09:15 前仍严禁拿昨日收盘价冒充次日兑现
        has_next_td_realization = eff_quote_td > prev_snap.trade_date and (
            target_td > prev_snap.trade_date or in_live_auction
        )

        q_map = await self._resolve_watch_quotes(
            eff_quote_td,
            has_next_td_realization,
            previous_day,
            quotes_map,
            target_day,
            target_td,
            watch_syms,
        )

        # 读取目标兑现日真实 09:25 竞价定格切片（若存在）
        auction_0925: dict[str, dict[str, Any]] = {}
        if has_next_td_realization:
            try:
                td_obj = date.fromisoformat(target_td)
                auction_0925 = await self._lake.run_async(
                    lambda: self._lake.get_auction_ticks(td_obj, "0925_final")
                )
            except Exception:  # noqa: BLE001
                auction_0925 = {}

        is_after_auction = has_next_td_realization
        items: list[dict[str, Any]] = []
        open_vals: list[float] = []
        high_vals: list[float] = []
        cur_vals: list[float] = []
        matched_cnt = 0

        for w in raw_pool:
            sym = str(w.get("symbol") or "").strip()
            if not sym:
                continue
            role = str(w.get("role") or "")
            anchor_rule = str(w.get("anchor_rule") or "")
            q = q_map.get(sym)
            a_tick = auction_0925.get(sym)

            open_pct: float | None = None
            auc_pct: float | None = None
            high_pct: float | None = None
            cur_px: float | None = None
            cur_pct: float | None = None
            vwap_val: float | None = None

            if a_tick is not None:
                raw_auc = a_tick.get("open_pct") if a_tick.get("open_pct") is not None else a_tick.get("pct_chg")
                if raw_auc is not None:
                    auc_pct = round(float(raw_auc), 2)
                    open_pct = auc_pct

            if q is not None and q.prev_close > 0 and q.price > 0:
                cur_px = round(q.price, 3)
                cur_pct = round(q.pct_chg, 2)
                if q.open > 0:
                    op_calc = round((q.open - q.prev_close) / q.prev_close * 100.0, 2)
                    if open_pct is None:
                        open_pct = op_calc
                if q.high > 0:
                    high_pct = round((q.high - q.prev_close) / q.prev_close * 100.0, 2)
                vwap_val = round(compute_adaptive_vwap(q.price, q.volume, q.amount, q.low, q.high), 3)

            rule_matched: bool | None = None
            verdict_tag = "待下个交易日竞价确认" if not has_next_td_realization else "待竞价确认"
            if has_next_td_realization and open_pct is not None and (is_after_auction or cur_pct is not None):
                is_high_board = "空间高标" in role or "板" in role
                if is_high_board:
                    # 高标锚定：高开 > 2% 且站稳 VWAP 均价线（竞价阶段只需高开 > 2%）
                    above_vwap = True if (cur_px is None or vwap_val is None or vwap_val <= 0) else (cur_px >= vwap_val * 0.996)
                    if open_pct > 2.0 and above_vwap:
                        rule_matched = True
                        verdict_tag = "竞价达标·强承接"
                    elif open_pct <= -3.0:
                        rule_matched = False
                        verdict_tag = "低开核按钮·放弃"
                    else:
                        rule_matched = False
                        verdict_tag = "竞价弱于预期"
                else:
                    # 趋势容量中军：不大幅低开破位且未失守均线
                    if open_pct >= -1.5 and (cur_pct is None or cur_pct >= -2.0):
                        rule_matched = True
                        verdict_tag = "趋势承接达标"
                    else:
                        rule_matched = False
                        verdict_tag = "承接走弱·观察"

                if rule_matched:
                    matched_cnt += 1

            if open_pct is not None:
                open_vals.append(open_pct)
            if high_pct is not None:
                high_vals.append(high_pct)
            if cur_pct is not None:
                cur_vals.append(cur_pct)

            items.append(
                {
                    "symbol": sym,
                    "name": str(w.get("name") or (q.name if q else sym)),
                    "theme": normalize_theme_name(str(w.get("theme") or "")),
                    "role": role,
                    "prev_close": round(float(w.get("price") or (q.prev_close if q else 0.0)), 3),
                    "prev_pct_chg": round(float(w.get("pct_chg") or 0.0), 2),
                    "anchor_rule": anchor_rule,
                    "open_pct": open_pct,
                    "auction_0925_pct": auc_pct,
                    "high_pct": high_pct,
                    "current_price": cur_px,
                    "current_pct": cur_pct,
                    "vwap": vwap_val,
                    "rule_matched": rule_matched,
                    "verdict_tag": verdict_tag,
                }
            )

        tracked_n = len(cur_vals) if cur_vals else len(open_vals)
        win_base = cur_vals if cur_vals else open_vals
        win_cnt = sum(1 for v in win_base if v > 0)

        return {
            "source_trade_date": prev_snap.trade_date,
            "total_count": len(items),
            "tracked_count": tracked_n,
            "matched_count": matched_cnt,
            "win_rate_pct": round(win_cnt / len(win_base) * 100.0, 1) if win_base else 0.0,
            "avg_open_pct": round(sum(open_vals) / len(open_vals), 2) if open_vals else 0.0,
            "avg_high_pct": round(sum(high_vals) / len(high_vals), 2) if high_vals else 0.0,
            "avg_current_pct": round(sum(cur_vals) / len(cur_vals), 2) if cur_vals else 0.0,
            "items": items,
        }

    async def _resolve_watch_quotes(
        self,
        eff_quote_td,
        has_next_td_realization,
        previous_day,
        quotes_map: dict[str, QuoteSnapshot] | None,
        target_day,
        target_td: str,
        watch_syms,
    ):
        q_map: dict[str, QuoteSnapshot] = {}
        if has_next_td_realization:
            if target_td == eff_quote_td:
                q_map = dict(quotes_map or {})
                missing_syms = [s for s in watch_syms if s not in q_map]
                if missing_syms:
                    if self._universe is not None:
                        latest_map = self._universe.get_latest_quotes_map()
                        for s in list(missing_syms):
                            if s in latest_map:
                                q_map[s] = latest_map[s]
                                missing_syms.remove(s)
                    if missing_syms:
                        try:
                            fetched, _ = await self._router.fetch_spot_quotes(missing_syms)
                            for q in fetched:
                                q_map[q.symbol] = q
                        except Exception:  # noqa: BLE001
                            pass
            else:
                # 截止目标日计算前复权；避免未来拆股改变历史报价或只查最近 30 天而漏掉旧复盘。
                def load_historical_quotes() -> dict[str, QuoteSnapshot]:
                    historical: dict[str, QuoteSnapshot] = {}
                    for symbol in watch_syms:
                        bars = self._lake.get_daily_bars(
                            symbol,
                            limit=2,
                            start_date=previous_day,
                            end_date=target_day,
                        )
                        if bars.height != 2:
                            continue
                        previous, current = bars.to_dicts()
                        if (
                            previous["trade_date"] != previous_day
                            or current["trade_date"] != target_day
                        ):
                            continue
                        prev_close = float(previous["close"] or 0)
                        price = float(current["close"] or 0)
                        if prev_close <= 0 or price <= 0:
                            continue
                        historical[symbol] = QuoteSnapshot(
                            symbol=symbol,
                            name=UNIVERSE_NAME_MAP.get(symbol, symbol),
                            price=price,
                            open=float(current["open"] or 0),
                            high=float(current["high"] or 0),
                            low=float(current["low"] or 0),
                            prev_close=prev_close,
                            volume=float(current["volume"] or 0),
                            amount=float(current["amount"] or 0),
                            pct_chg=round((price / prev_close - 1) * 100, 4),
                        )
                    return historical

                try:
                    q_map = await asyncio.to_thread(load_historical_quotes)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("读取历史观察池兑现行情失败: {}", exc)
        return q_map
