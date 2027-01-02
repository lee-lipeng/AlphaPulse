from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.core.symbol import (
    calc_limit_prices,
    get_limit_pct,
    normalize_symbol,
)
from app.operations.scope import observing, public_only
from app.providers.base import QuoteSnapshot
from app.storage.models import (
    LimitUpDailyRecord,
    PortfolioPosition,
    WatchlistItem,
)

from .short_term_common import UNIVERSE_THEME_MAP


class ShortTermEngineAuctionMixin:
    # =========================================================================
    # FR-01 & FIX-01: 全市场集合竞价三时点定格与零伪造两阶段分析雷达
    # =========================================================================
    async def capture_auction_phase(
        self, phase: str, quotes: list[QuoteSnapshot] | None = None, now: datetime | None = None
    ) -> dict[str, Any]:
        """定格全市场集合竞价指定时点快照并幂等写入 DuckDB `auction_ticks`（FIX-01）。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        td = dt.date()
        tick_time = dt.strftime("%H:%M:%S")

        if quotes is None:
            if self._universe is None:
                return {"phase": phase, "saved": 0, "trade_date": td.isoformat()}
            quotes, _ = await self._universe.get_market_snapshot(force_refresh=True)

        rows: list[dict[str, Any]] = []
        for q in quotes:
            if q.prev_close <= 0:
                continue
            ref_price = (
                q.open
                if (phase == "0925_final" and q.open > 0)
                else (
                    q.price
                    if q.price > 0
                    else (q.bids[0].price if q.bids and q.bids[0].price > 0 else q.open)
                )
            )
            if ref_price <= 0:
                continue
            open_pct = round((ref_price - q.prev_close) / q.prev_close * 100.0, 2)
            bid1_vol = float(q.bids[0].volume_lots * 100.0) if q.bids else 0.0
            ask1_vol = float(q.asks[0].volume_lots * 100.0) if q.asks else 0.0
            unmatched_bid = float(getattr(q, "auction_unmatched_bid_lots", None) or 0.0) * 100.0
            unmatched_ask = float(getattr(q, "auction_unmatched_ask_lots", None) or 0.0) * 100.0
            rows.append(
                {
                    "symbol": q.symbol,
                    "trade_date": td,
                    "phase": phase,
                    "tick_time": tick_time,
                    "price": round(ref_price, 4),
                    "prev_close": round(q.prev_close, 4),
                    "open_pct": open_pct,
                    "matched_vol": float(q.volume) if phase == "0925_final" else 0.0,
                    "matched_amount": float(q.amount) if phase == "0925_final" else 0.0,
                    "bid1_vol": bid1_vol,
                    "ask1_vol": ask1_vol,
                    "unmatched_bid_vol": unmatched_bid,
                    "unmatched_ask_vol": unmatched_ask,
                }
            )

        saved = await self._lake.run_async(lambda: self._lake.upsert_auction_ticks(rows))
        logger.info(f"[FIX-01 竞价定格] {td.isoformat()} {phase} ({tick_time}): 落库 {saved} 只")
        return {"phase": phase, "saved": saved, "trade_date": td.isoformat(), "tick_time": tick_time}

    async def capture_auction_curve_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """09:15–09:25 竞价微结构分秒切片采集（前 120 只核心池：昨涨停/炸板/高标/自选/持仓，供竞价双轴曲线与 9:20 撤单透视）。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        session = trading_calendar.get_session(dt)
        if session not in (MarketSession.AUCTION_CANCEL, MarketSession.AUCTION_LOCKED):
            return {"skipped": True, "session": session.value}
        td = dt.date()
        tick_time = dt.strftime("%H:%M:%S")
        prev_lu_map, prev_broken_set, prev_ld_set, recent_5d_lu_syms, user_focus_syms = (
            await self._load_auction_prev_context(td)
        )
        priority = list(
            set(prev_lu_map.keys()) | prev_broken_set | prev_ld_set | recent_5d_lu_syms | user_focus_syms
        )[:120]
        if not priority:
            return {"saved": 0, "trade_date": td.isoformat(), "tick_time": tick_time}
        try:
            quotes, _ = await self._router.fetch_spot_quotes(priority)
        except Exception:  # noqa: BLE001
            return {"saved": 0, "trade_date": td.isoformat(), "tick_time": tick_time}

        rows: list[dict[str, Any]] = []
        for q in quotes:
            if q.prev_close <= 0:
                continue
            ref_p = q.price if q.price > 0 else (q.bids[0].price if q.bids and q.bids[0].price > 0 else q.prev_close)
            if ref_p <= 0:
                continue
            rows.append(
                {
                    "symbol": q.symbol,
                    "trade_date": td,
                    "tick_time": tick_time,
                    "price": round(ref_p, 4),
                    "prev_close": round(q.prev_close, 4),
                    "open_pct": round((ref_p - q.prev_close) / q.prev_close * 100.0, 2),
                    "bid1_vol": float(q.bids[0].volume_lots * 100.0) if q.bids else 0.0,
                    "ask1_vol": float(q.asks[0].volume_lots * 100.0) if q.asks else 0.0,
                    "unmatched_bid_vol": float(getattr(q, "auction_unmatched_bid_lots", None) or 0.0) * 100.0,
                    "unmatched_ask_vol": float(getattr(q, "auction_unmatched_ask_lots", None) or 0.0) * 100.0,
                }
            )
        saved = await self._lake.run_async(lambda: self._lake.upsert_auction_curve_ticks(rows))
        return {"saved": saved, "trade_date": td.isoformat(), "tick_time": tick_time}

    async def get_auction_curve(self, raw_symbol: str, trade_date_str: str | None = None) -> dict[str, Any]:
        """获取单只标的 09:15–09:25 竞价微结构曲线及 09:19:55→09:20:05 撤单率、尾盘 30 秒偷袭/砸盘差。"""
        sym = normalize_symbol(raw_symbol).standard
        dt_now = datetime.now(CN_TZ)
        session = trading_calendar.get_session(dt_now)
        if trade_date_str:
            td = date.fromisoformat(trade_date_str[:10])
        elif session in (MarketSession.AUCTION_CANCEL, MarketSession.AUCTION_LOCKED):
            td = dt_now.date()
        else:
            td = trading_calendar.effective_data_trading_day(dt_now)

        # 高频曲线只对含自选与持仓的重点池采集，外部仅可查全市场定时切片。
        points = [] if public_only.get() else await self._lake.run_async(
            lambda: self._lake.get_auction_curve_ticks(sym, td)
        )
        ticks_by_phase = await self._lake.run_async(lambda: self._lake.get_auction_ticks(td, symbol=sym))
        # 若分秒点不足，用三时点定格切片补齐关键锚点
        if not points:
            for ph in ("0919_trial", "0920_locked", "0925_final"):
                row = (ticks_by_phase.get(ph) or {}).get(sym)
                if row:
                    points.append(
                        {
                            "symbol": sym,
                            "trade_date": td.isoformat(),
                            "tick_time": str(row.get("tick_time") or ph[:4]),
                            "price": float(row.get("price") or 0.0),
                            "prev_close": float(row.get("prev_close") or 0.0),
                            "open_pct": float(row.get("open_pct") or 0.0),
                            "bid1_vol": float(row.get("bid1_vol") or 0.0),
                            "ask1_vol": float(row.get("ask1_vol") or 0.0),
                            "unmatched_bid_vol": float(row.get("unmatched_bid_vol") or 0.0),
                            "unmatched_ask_vol": float(row.get("unmatched_ask_vol") or 0.0),
                        }
                    )

        # 计算 9:20 鬼门关撤单率与 9:24:30→9:25:00 尾秒异动
        t19 = (ticks_by_phase.get("0919_trial") or {}).get(sym)
        t20 = (ticks_by_phase.get("0920_locked") or {}).get(sym)
        t25 = (ticks_by_phase.get("0925_final") or {}).get(sym)
        cancel_rate_pct: float | None = None
        if t19 and t20 and float(t19.get("bid1_vol") or 0.0) > 0:
            b19 = float(t19["bid1_vol"])
            b20 = float(t20.get("bid1_vol") or 0.0)
            cancel_rate_pct = round((b20 - b19) / b19 * 100.0, 1)
        elif points:
            pre_20 = [p for p in points if str(p["tick_time"]) < "09:20:00" and float(p.get("bid1_vol") or 0.0) > 0]
            post_20 = [p for p in points if str(p["tick_time"]) >= "09:20:00"]
            if pre_20 and post_20:
                b19 = float(pre_20[-1]["bid1_vol"])
                b20 = float(post_20[0].get("bid1_vol") or 0.0)
                cancel_rate_pct = round((b20 - b19) / b19 * 100.0, 1)
        last_30s_delta: float | None = None
        pre_2430 = [p for p in points if "09:24:00" <= str(p["tick_time"]) <= "09:24:35"]
        if pre_2430 and points:
            end_pct = float(t25["open_pct"]) if t25 else float(points[-1]["open_pct"])
            last_30s_delta = round(end_pct - float(pre_2430[-1]["open_pct"]), 2)

        return {
            "symbol": sym,
            "trade_date": td.isoformat(),
            "points": points,
            "cancel_rate_pct": cancel_rate_pct,
            "last_30s_delta_pct": last_30s_delta,
            "has_fine_curve": len(points) >= 4,
        }

    async def _load_auction_prev_context(
        self, eff_td: date
    ) -> tuple[dict[str, dict[str, Any]], set[str], set[str], set[str], set[str]]:
        """加载昨日涨停/炸板/跌停记录、近5日曾涨停人气池以及用户自选/持仓代码集合（FIX-01）。"""
        eff_str = eff_td.isoformat()
        prev_lu_map: dict[str, dict[str, Any]] = {}
        prev_broken_set: set[str] = set()
        prev_ld_set: set[str] = set()
        recent_5d_lu_syms: set[str] = set()
        user_focus_syms: set[str] = set()

        async with self._db.read_session() as sess:
            recent_dates = (
                await sess.execute(
                    select(LimitUpDailyRecord.trade_date)
                    .where(LimitUpDailyRecord.trade_date < eff_str)
                    .distinct()
                    .order_by(LimitUpDailyRecord.trade_date.desc())
                    .limit(5)
                )
            ).scalars().all()
            if recent_dates:
                prev_dt_str = recent_dates[0]
                prev_rows = (
                    await sess.execute(
                        select(LimitUpDailyRecord).where(
                            LimitUpDailyRecord.trade_date == prev_dt_str
                        )
                    )
                ).scalars().all()
                for r in prev_rows:
                    if r.pool_type == "limit_up":
                        prev_lu_map[r.symbol] = {
                            "symbol": r.symbol,
                            "name": r.name,
                            "theme": r.theme,
                            "continuous_boards": int(r.continuous_boards or 1),
                            "broken_count": int(getattr(r, "broken_count", 0) or 0),
                            "amount": float(r.amount or 0.0),
                            "turnover_rate": float(r.turnover_rate or 0.0),
                        }
                    elif r.pool_type == "broken":
                        prev_broken_set.add(r.symbol)
                    elif r.pool_type == "limit_down":
                        prev_ld_set.add(r.symbol)

                rec5_rows = (
                    await sess.execute(
                        select(LimitUpDailyRecord.symbol).where(
                            LimitUpDailyRecord.trade_date.in_(list(recent_dates)),
                            LimitUpDailyRecord.pool_type == "limit_up",
                        )
                    )
                ).scalars().all()
                recent_5d_lu_syms.update(str(s) for s in rec5_rows)

            if not public_only.get():
                wl_syms = (await sess.execute(select(WatchlistItem.symbol))).scalars().all()
                pf_syms = (await sess.execute(select(PortfolioPosition.symbol))).scalars().all()
                user_focus_syms.update(str(s) for s in wl_syms)
                user_focus_syms.update(str(s) for s in pf_syms)

        return prev_lu_map, prev_broken_set, prev_ld_set, recent_5d_lu_syms, user_focus_syms

    async def get_auction_analysis(self, now: datetime | None = None) -> dict[str, Any]:
        """基于 DuckDB 三时点竞价定格切片 + 扶摇官方竞价快照计算零伪造集合竞价雷达（FIX-01）。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        session = trading_calendar.get_session(dt_now)
        # P0 修复：交易日 09:15–09:24:59 集合竞价实时窗口必须归属当日（读取今日 0919/0920 切片及昨日涨停背景），绝不能回退读昨日切片！
        is_live_auction_window = session in (MarketSession.AUCTION_CANCEL, MarketSession.AUCTION_LOCKED)
        eff_td = dt_now.date() if is_live_auction_window else trading_calendar.effective_data_trading_day(dt_now)

        # 并发拉取全市场快照、行业映射、昨涨停上下文与扶摇竞价风向标/机会（隐藏风向标往返延迟）
        (
            (_, stock_quotes, _, source),
            (_, ind_map),
            (prev_lu_map, prev_broken_set, prev_ld_set, recent_5d_lu_syms, user_focus_syms),
            (fuyao_benchmark, fuyao_opportunities),
        ) = await asyncio.gather(
            self._fetch_active_pool_quotes(),
            self._get_name_industry_maps(),
            self._load_auction_prev_context(eff_td),
            self._try_fetch_fuyao_auction_insights(
                None if is_live_auction_window else eff_td.isoformat()
            ),
        )

        # 若正处于 09:25:00-09:29:59 撮合定盘窗口且尚未落库 0925_final，利用当前单次全市场快照自动定格
        ticks_by_phase = await self._lake.run_async(lambda: self._lake.get_auction_ticks(eff_td))
        if (
            not observing.get()
            and session == MarketSession.AUCTION_MATCH
            and "0925_final" not in ticks_by_phase
            and stock_quotes
        ):
            await self.capture_auction_phase("0925_final", quotes=stock_quotes, now=dt_now)
            ticks_by_phase = await self._lake.run_async(lambda: self._lake.get_auction_ticks(eff_td))

        ticks_0919: dict[str, dict[str, Any]] = ticks_by_phase.get("0919_trial") or {}
        ticks_0920: dict[str, dict[str, Any]] = ticks_by_phase.get("0920_locked") or {}
        ticks_0925: dict[str, dict[str, Any]] = ticks_by_phase.get("0925_final") or {}

        non_st_stocks = [
            q
            for q in stock_quotes
            if q.prev_close > 0
            and (q.open > 0 or q.price > 0 or q.bids or q.asks)
            and "ST" not in q.name.upper()
        ]
        priority_syms = (
            set(prev_lu_map.keys())
            | prev_broken_set
            | prev_ld_set
            | recent_5d_lu_syms
            | user_focus_syms
        )

        # 分时段候选池构建：09:15-09:24 未撮合期严禁按 q.amount==0 截取导致漏标
        focus_candidates = _auction_candidates(non_st_stocks, priority_syms, session, ticks_0925)

        # 批量读取候选标的近 3 日本地日 K 线，精准计算昨日全天成交额、上影线幅度与昨日涨跌幅
        cand_syms = [q.symbol for q in focus_candidates]
        prev_bars_map = (
            await self._lake.run_async(
                lambda: self._lake.get_daily_bars_batch(cand_syms, limit_per_symbol=4)
            )
            if cand_syms
            else {}
        )

        # 对头部 100 只焦点股叠加扶摇竞价快照（盘中自动 live / 盘后 final）
        auc_stage = "live" if is_live_auction_window else "final"
        fuyao_auc_map = await self._try_fetch_fuyao_auction_snapshots(
            cand_syms[:100], stage=auc_stage
        )
        if fuyao_auc_map:
            source = f"fuyao+{source}"
        elif ticks_0925:
            source = f"auction_ticks+{source}"

        items: list[dict[str, Any]] = []
        sector_agg: dict[str, list[dict[str, Any]]] = {}
        has_exact_auction_amt = False
        is_post_open_missing_0925 = (
            session not in (MarketSession.AUCTION_CANCEL, MarketSession.AUCTION_LOCKED, MarketSession.AUCTION_MATCH)
            and not ticks_0925
            and not fuyao_auc_map
        )

        for q in focus_candidates:
            fa = fuyao_auc_map.get(q.symbol)
            t19 = ticks_0919.get(q.symbol)
            t20 = ticks_0920.get(q.symbol)
            t25 = ticks_0925.get(q.symbol)

            prev = (
                float(fa["pre_close_price"])
                if fa and fa.get("pre_close_price")
                else (float(t25["prev_close"]) if t25 and t25.get("prev_close") else q.prev_close)
            )
            open_p = (
                float(fa.get("auction_price") or fa.get("open_price") or 0.0)
                if fa and (fa.get("auction_price") or fa.get("open_price"))
                else (
                    float(t25["price"])
                    if t25 and t25.get("price")
                    else (q.open if q.open > 0 else q.price)
                )
            )
            if prev <= 0 or open_p <= 0:
                continue
            open_pct = (
                round(float(fa["auction_pct"]), 2)
                if fa and fa.get("auction_pct") is not None
                else round((open_p - prev) / prev * 100.0, 2)
            )

            # 09:19 试盘价与 09:20 不可撤单斜率（DATA-FIX-07 & W1-20：按交易日隔离试盘缓存防跨日泄漏）
            trial_snap = None if public_only.get() else self._trial_auction_cache.get((dt_now.date().isoformat(), q.symbol))
            trial_pct: float | None = None
            phase2_delta: float | None = None
            if t19 and t19.get("open_pct") is not None:
                trial_pct = round(float(t19["open_pct"]), 2)
                phase2_delta = round(open_pct - trial_pct, 2)
            elif trial_snap and trial_snap.price > 0:
                trial_pct = round((trial_snap.price - prev) / prev * 100.0, 2)
                phase2_delta = round(open_pct - trial_pct, 2)

            locked_drop: float | None = (
                round(float(t20["open_pct"]) - trial_pct, 2)
                if (t19 and t20 and trial_pct is not None and t20.get("open_pct") is not None)
                else phase2_delta
            )

            # 解析昨日 K 线特征（昨日成交额 / 上影线 / 昨日跌幅）
            prev_day_amt, y_pct_chg, y_upper_shadow_pct = _previous_auction_bar(
                q, eff_td, prev, prev_bars_map, prev_lu_map
            )

            vol_ratio = (
                float(fa["auction_volume_ratio"])
                if fa and fa.get("auction_volume_ratio") is not None
                else float(q.volume_ratio or 1.0)
            )

            # 严守 Zero-Fake 红线（FIX-01）：严禁在 09:30 后用盘中累计成交额 * 0.18 或 vol_ratio * 1.6 伪造竞价数据！
            auction_amount, auction_ratio_prev = _auction_turnover(
                fa, t25, q, session, prev_day_amt
            )
            has_exact_auction_amt = has_exact_auction_amt or auction_amount is not None

            # 校准竞价信号分类（FIX-01 item 4）
            bid1_vol = (
                float(t25["bid1_vol"])
                if t25 and t25.get("bid1_vol")
                else (float(q.bids[0].volume_lots * 100.0) if q.bids else 0.0)
            )
            ask1_vol = (
                float(t25["ask1_vol"])
                if t25 and t25.get("ask1_vol")
                else (float(q.asks[0].volume_lots * 100.0) if q.asks else 0.0)
            )
            unmatched_bid_vol = (
                float(getattr(q, "auction_unmatched_bid_lots", None) or 0.0) * 100.0
                if is_live_auction_window
                else float((t25 or t20 or {}).get("unmatched_bid_vol") or 0.0)
            )
            unmatched_ask_vol = (
                float(getattr(q, "auction_unmatched_ask_lots", None) or 0.0) * 100.0
                if is_live_auction_window
                else float((t25 or t20 or {}).get("unmatched_ask_vol") or 0.0)
            )
            # 补充扶摇官方 auction_unmatched（正值归买未匹配、负值归卖未匹配，单位：股）
            if unmatched_bid_vol <= 0 and unmatched_ask_vol <= 0 and fa and fa.get("auction_unmatched") is not None:
                fa_unmatched = float(fa.get("auction_unmatched") or 0.0)
                if fa_unmatched > 0:
                    unmatched_bid_vol = fa_unmatched
                elif fa_unmatched < 0:
                    unmatched_ask_vol = abs(fa_unmatched)
            cancel_rate_pct: float | None = None
            if t19 and float(t19.get("bid1_vol") or 0.0) > 0:
                ref_b20 = float(t20["bid1_vol"]) if t20 else bid1_vol
                cancel_rate_pct = round((ref_b20 - float(t19["bid1_vol"])) / float(t19["bid1_vol"]) * 100.0, 1)

            up_lim, _ = calc_limit_prices(prev, q.symbol, q.name)
            lim_pct_100 = get_limit_pct(q.symbol, q.name) * 100.0
            w2s_min_open = round(max(1.0, lim_pct_100 * 0.12), 2)
            w2s_max_open = round(lim_pct_100 * 0.72, 2)
            nuclear_open_th = round(-lim_pct_100 * 0.45, 2)

            prev_lu_rec = prev_lu_map.get(q.symbol)
            prev_broken_cnt = int((prev_lu_rec or {}).get("broken_count") or 0)
            is_prev_hard_lu = prev_lu_rec is not None and prev_broken_cnt == 0
            has_prev_divergence = (
                q.symbol in prev_broken_set
                or (prev_lu_rec is not None and prev_broken_cnt >= 2)
                or y_upper_shadow_pct >= 4.0
                or (
                    q.symbol in recent_5d_lu_syms
                    and q.symbol not in prev_lu_map
                    and q.symbol not in prev_ld_set
                    and y_pct_chg > -9.5
                )
            )

            signal = "常规竞价"
            signal_type = "neutral"
            is_cancel_trap = (
                (trial_pct is not None and locked_drop is not None and trial_pct >= 5.0 and locked_drop <= -3.0)
                or (trial_pct is not None and trial_pct >= lim_pct_100 * 0.75 and cancel_rate_pct is not None and cancel_rate_pct <= -55.0)
            )
            if is_cancel_trap:
                signal = "09:20诱多撤单警示"
                signal_type = "warning"
            elif open_pct <= nuclear_open_th and (
                q.symbol in prev_lu_map
                or q.symbol in prev_broken_set
                or q.symbol in recent_5d_lu_syms
                or ask1_vol * open_p >= 15_000_000
                or unmatched_ask_vol * open_p >= 10_000_000
            ):
                signal = "核按钮抢跑"
                signal_type = "bearish"
            elif (
                has_prev_divergence
                and w2s_min_open <= open_pct <= w2s_max_open
                and (
                    (auction_ratio_prev is not None and auction_ratio_prev >= 5.5)
                    or (is_live_auction_window and (bid1_vol + unmatched_bid_vol) * open_p >= 15_000_000)
                )
                and (phase2_delta is None or phase2_delta >= -0.5)
            ):
                signal = "真·弱转强抢筹"
                signal_type = "bullish"
            elif is_prev_hard_lu and (
                open_pct >= lim_pct_100 * 0.75
                or (up_lim > 0 and open_p >= up_lim - 0.004 and bid1_vol > 0 and ask1_vol == 0)
            ):
                signal = "一字/巨量加速"
                signal_type = "bullish"
            elif phase2_delta is not None and phase2_delta >= 0.8 and open_pct > 0:
                signal = "9:20后抢筹"
                signal_type = "bullish"
            elif auction_ratio_prev is not None and auction_ratio_prev >= 4.0 and open_pct >= 1.0:
                signal = "竞价放量高开"
                signal_type = "bullish"

            theme = (
                ind_map.get(q.symbol)
                or str((prev_lu_rec or {}).get("theme") or "").strip()
                or UNIVERSE_THEME_MAP.get(q.symbol)
                or "活跃标的"
            )
            clean_nm = (q.name or "").strip().upper()
            is_new_unlimited = clean_nm.startswith(("N", "C")) or abs(open_pct) > 30.5
            row = {
                "symbol": q.symbol,
                "name": q.name,
                "theme": theme,
                "prev_close": prev,
                "trial_pct_0919": trial_pct,
                "open_price_0925": open_p,
                "open_pct_0925": open_pct,
                "phase2_slope": phase2_delta,
                "current_price": q.price,
                "current_pct": q.pct_chg,
                "auction_ratio_prev": auction_ratio_prev,
                "auction_amount": auction_amount,
                "volume_ratio": round(vol_ratio, 2),
                "unmatched_bid_wan": round(unmatched_bid_vol * open_p / 1e4, 1) if unmatched_bid_vol > 0 else 0.0,
                "unmatched_ask_wan": round(unmatched_ask_vol * open_p / 1e4, 1) if unmatched_ask_vol > 0 else 0.0,
                "cancel_rate_pct": cancel_rate_pct,
                "signal": signal,
                "signal_type": signal_type,
                "has_prev_divergence": has_prev_divergence,
                "is_new_unlimited": is_new_unlimited,
            }
            items.append(row)
            if theme != "活跃标的" and not is_new_unlimited:
                sector_agg.setdefault(theme, []).append(row)

        # 严格过滤准入，杜绝巨量核按钮低开股污染爆量榜、无核按钮日硬塞普通股
        burst_pool = [x for x in items if x["open_pct_0925"] > 0]
        if not burst_pool:
            burst_pool = list(items)
        volume_burst = sorted(
            burst_pool,
            key=lambda x: (
                x["auction_ratio_prev"] is not None,
                x["auction_ratio_prev"] if x["auction_ratio_prev"] is not None else -1.0,
                x["open_pct_0925"],
            ),
            reverse=True,
        )[:20]
        weak_to_strong = sorted(
            [x for x in items if x["signal"] == "真·弱转强抢筹"],
            key=lambda x: (x["auction_ratio_prev"] or 0.0, x["open_pct_0925"]),
            reverse=True,
        )[:20]
        rush_pool = [
            x for x in items
            if (x["phase2_slope"] is not None and x["phase2_slope"] >= 0.3 and x["open_pct_0925"] > -1.0)
            or x["signal"] in ("9:20后抢筹", "真·弱转强抢筹")
            or x.get("unmatched_bid_wan", 0.0) >= 1000.0
        ]
        rush_buy = sorted(
            rush_pool,
            key=lambda x: (
                x["phase2_slope"] is not None,
                x["phase2_slope"] if x["phase2_slope"] is not None else -999.0,
                x.get("unmatched_bid_wan", 0.0),
                x["open_pct_0925"],
            ),
            reverse=True,
        )[:20]
        nuclear_pool = [
            x for x in items
            if x["signal"] in ("核按钮抢跑", "09:20诱多撤单警示")
            or x["open_pct_0925"] <= -3.5
            or x.get("unmatched_ask_wan", 0.0) >= 1000.0
        ]
        nuclear_drop = sorted(
            nuclear_pool,
            key=lambda x: (
                0 if x["signal"] == "核按钮抢跑" else 1,
                x["open_pct_0925"],
                x["phase2_slope"] if x["phase2_slope"] is not None else 0.0,
            ),
        )[:20]

        sectors: list[dict[str, Any]] = []
        for theme, members in sector_agg.items():
            if len(members) < 2:
                continue
            avg_open = round(sum(m["open_pct_0925"] for m in members) / len(members), 2)
            up_cnt = sum(1 for m in members if m["open_pct_0925"] > 0)
            leader = max(members, key=lambda m: m["open_pct_0925"])
            total_auc = sum(
                float(m["auction_amount"]) for m in members if m["auction_amount"] is not None
            )
            sectors.append(
                {
                    "theme": theme,
                    "stock_count": len(members),
                    "avg_open_pct": avg_open,
                    "high_open_ratio": round(up_cnt / len(members) * 100.0, 1),
                    "total_auction_amount": round(total_auc, 2),
                    "leader_symbol": leader["symbol"],
                    "leader_name": leader["name"],
                    "leader_open_pct": leader["open_pct_0925"],
                }
            )
        sectors.sort(key=lambda s: s["avg_open_pct"], reverse=True)

        # W4-03：全池均开与高开率剔除上市前 5 日无涨跌幅限制新股（N/C 或 |open_pct| > 30.5%），防单票扭曲早盘定调
        bench_items = [x for x in items if not x.get("is_new_unlimited")]
        bench_pool = bench_items if bench_items else items
        avg_open_all = round(
            sum(x["open_pct_0925"] for x in bench_pool) / max(1, len(bench_pool)), 2
        )
        high_open_ratio = round(
            sum(1 for x in bench_pool if x["open_pct_0925"] > 0) / max(1, len(bench_pool)) * 100.0,
            1,
        )
        burst_count = sum(
            1
            for x in items
            if x["auction_ratio_prev"] is not None
            and x["auction_ratio_prev"] >= 4.0
            and x["open_pct_0925"] > 0
        )
        nuclear_count = sum(1 for x in items if x["signal"] == "核按钮抢跑" or x["open_pct_0925"] <= -5.0)

        verdict = (
            "竞价超预期偏强"
            if avg_open_all >= 0.45 and high_open_ratio >= 58
            else "竞价温和分化"
            if avg_open_all >= -0.35
            else "竞价承压谨慎"
        )

        if not items:
            data_status = "unavailable"
            status_note = "暂无可用竞价行情快照"
        elif is_post_open_missing_0925 or not has_exact_auction_amt:
            data_status = "partial"
            status_note = (
                "当日 09:25 集合竞价定格切片未捕获（开盘后启动或未配置扶摇），已严格保留精确开盘幅度并置空估算竞价额（Zero-Fake）。"
                if session not in (MarketSession.AUCTION_CANCEL, MarketSession.AUCTION_LOCKED)
                else "当前处于 09:15-09:24 模拟撮合阶段，成交额将在 09:25:05 自动定格落库。"
            )
        else:
            data_status = "live"
            status_note = f"已对齐 {eff_td.isoformat()} 真实 09:25 竞价定格切片"

        if public_only.get() and data_status == "partial":
            status_note = "当日竞价披露不完整，缺失成交额不作估算。"

        # 将扶摇短线风向标标签与 18 类官方竞价机会信号挂载至对应标的
        _annotate_auction_signals(
            fuyao_benchmark,
            fuyao_opportunities,
            nuclear_drop,
            rush_buy,
            volume_burst,
            weak_to_strong,
        )

        return {
            "data_status": data_status,
            "status_note": status_note,
            "as_of": dt_now.strftime("%Y-%m-%d %H:%M:%S"),
            "trade_date": eff_td.isoformat(),
            "sample_count": len(items),
            "session": session.value,
            "source": source,
            "benchmark": {
                "avg_open_pct": avg_open_all,
                "high_open_ratio": high_open_ratio,
                "burst_count": burst_count,
                "weak_to_strong_count": sum(1 for x in items if x["signal"] == "真·弱转强抢筹"),
                "nuclear_count": nuclear_count,
                "verdict": verdict,
            },
            "tabs": {
                "volume_burst": volume_burst,
                "weak_to_strong": weak_to_strong,
                "rush_buy": rush_buy,
                "nuclear_drop": nuclear_drop,
            },
            "sectors": sectors[:15],
            "fuyao_benchmark": fuyao_benchmark[:20],
            "fuyao_opportunities": fuyao_opportunities[:25],
        }


def _auction_candidates(
    non_st_stocks, priority_syms, session, ticks_0925: dict[str, dict[str, Any]]
):
    if session in (MarketSession.AUCTION_CANCEL, MarketSession.AUCTION_LOCKED):

        def _trial_score(q: QuoteSnapshot) -> tuple[bool, float, float]:
            ref_p = q.price if q.price > 0 else (q.bids[0].price if q.bids else q.prev_close)
            abs_gap = (
                abs((ref_p - q.prev_close) / q.prev_close * 100.0) if q.prev_close > 0 else 0.0
            )
            b1 = q.bids[0].volume_lots * 100.0 if q.bids else 0.0
            a1 = q.asks[0].volume_lots * 100.0 if q.asks else 0.0
            book_val = max(b1, a1) * ref_p
            return (q.symbol in priority_syms, abs_gap, book_val)

        non_st_stocks.sort(key=_trial_score, reverse=True)
        focus_candidates = non_st_stocks[:300]
    else:
        # 09:25 之后优先纳入昨日核心池 + 自选持仓 + 当日成交额/竞价额活跃前 260 只
        q_by_sym = {q.symbol: q for q in non_st_stocks}
        picked: dict[str, QuoteSnapshot] = {}
        for s in priority_syms:
            if s in q_by_sym:
                picked[s] = q_by_sym[s]
        by_activity = sorted(
            non_st_stocks,
            key=lambda q: (
                float((ticks_0925.get(q.symbol) or {}).get("matched_amount") or 0.0),
                q.amount,
            ),
            reverse=True,
        )
        for q in by_activity:
            if len(picked) >= 280:
                break
            picked.setdefault(q.symbol, q)
        focus_candidates = list(picked.values())
    return focus_candidates


def _previous_auction_bar(q, eff_td, prev, prev_bars_map, prev_lu_map):
    prev_day_amt = float((prev_lu_map.get(q.symbol) or {}).get("amount") or 0.0)
    y_upper_shadow_pct = 0.0
    y_pct_chg = 0.0
    bar_df = prev_bars_map.get(q.symbol)
    if bar_df is not None and not bar_df.is_empty():
        # 排除今日 K 线（若已存在），严格取上一交易日数据
        b_rows = [r for r in bar_df.to_dicts() if str(r["trade_date"])[:10] < eff_td.isoformat()]
        if b_rows:
            y_bar = b_rows[-1]
            if prev_day_amt <= 0:
                prev_day_amt = float(y_bar.get("amount") or 0.0)
            y_prev_c = (
                float(b_rows[-2]["close"])
                if len(b_rows) >= 2 and float(b_rows[-2]["close"]) > 0
                else float(y_bar.get("open") or prev)
            )
            y_hi = float(y_bar.get("high") or 0.0)
            y_cl = float(y_bar.get("close") or 0.0)
            if y_prev_c > 0 and y_hi > y_cl:
                y_upper_shadow_pct = (y_hi - y_cl) / y_prev_c * 100.0
            y_pct_chg = float(y_bar.get("pct_chg") or 0.0)
    return prev_day_amt, y_pct_chg, y_upper_shadow_pct


def _auction_turnover(
    fa: dict[str, Any] | None,
    t25: dict[str, Any] | None,
    q: QuoteSnapshot,
    session: MarketSession,
    prev_day_amt: float,
) -> tuple[float | None, float | None]:
    """依次取竞价源、09:25 快照与撮合时的行情，不用开盘后累计额替代竞价额。"""
    if fa and fa.get("auction_amount") is not None:
        amount = round(float(fa["auction_amount"]), 2)
        if fa.get("auction_yesterday_ratio_pct") is not None:
            return amount, round(float(fa["auction_yesterday_ratio_pct"]), 2)
    elif t25 and float(t25.get("matched_amount") or 0.0) > 0:
        amount = round(float(t25["matched_amount"]), 2)
    elif session == MarketSession.AUCTION_MATCH and q.amount > 0:
        amount = round(float(q.amount), 2)
    else:
        return None, None
    return amount, round(amount / prev_day_amt * 100.0, 2) if prev_day_amt > 0 else None


def _annotate_auction_signals(
    fuyao_benchmark, fuyao_opportunities, nuclear_drop, rush_buy, volume_burst, weak_to_strong
) -> None:
    if fuyao_benchmark or fuyao_opportunities:
        bench_tags_by_sym = {
            str(b.get("symbol") or ""): list(b.get("tags") or [])
            for b in fuyao_benchmark
            if b.get("symbol")
        }
        opp_by_sym: dict[str, list[str]] = {}
        for op in fuyao_opportunities:
            s_op = str(op.get("symbol") or "")
            w_name = str(op.get("warn_name") or op.get("warn_type") or "").strip()
            if s_op and w_name and w_name not in opp_by_sym.setdefault(s_op, []):
                opp_by_sym[s_op].append(w_name)
        for tab_list in (volume_burst, weak_to_strong, rush_buy, nuclear_drop):
            for row_it in tab_list:
                s_k = row_it.get("symbol")
                if s_k in bench_tags_by_sym and bench_tags_by_sym[s_k]:
                    row_it["fuyao_tags"] = bench_tags_by_sym[s_k]
                if s_k in opp_by_sym and opp_by_sym[s_k]:
                    row_it["fuyao_opportunities"] = opp_by_sym[s_k]
