from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger
from sqlalchemy import delete, select

from app.core.calendar import MarketSession, trading_calendar
from app.engines.sentiment_reconciler import (
    is_corrupt_sentiment_row,
)
from app.operations.scope import observing
from app.storage.models import (
    LimitUpDailyRecord,
)


class ShortTermEngineHistoryMixin:
    async def _load_prev_trading_day_limit_ups(
        self, ind_map: dict[str, str] | None = None
    ) -> dict[str, dict[str, Any]]:
        """从 业务库 读取上一交易日已固化涨停名单；若缺日则自动通过东财历史池回补（FIX-03）。"""
        eff_td = trading_calendar.effective_data_trading_day()
        expected_prev_td = trading_calendar.previous_trading_day(eff_td)
        eff_str = eff_td.isoformat()
        expected_prev_str = expected_prev_td.isoformat()

        async with self._db.read_session() as sess:
            prev_dt = await sess.scalar(
                select(LimitUpDailyRecord.trade_date)
                .where(
                    LimitUpDailyRecord.trade_date < eff_str,
                    LimitUpDailyRecord.pool_type == "limit_up",
                )
                .order_by(LimitUpDailyRecord.trade_date.desc())
                .limit(1)
            )

        # FIX-03：若缺失上一交易日（例如跳过某交易日未启动软件），自动通过东财历史池回补该日涨停/炸板/跌停池
        if not observing.get() and prev_dt != expected_prev_str:
            backfill_flag = f"short_term:backfill_attempted:{expected_prev_str}"
            if not await self._cache.get(backfill_flag):
                await self._cache.set(backfill_flag, True, ttl_seconds=600.0)
                get_prov = getattr(self._router, "get_provider", None)
                em_prov = get_prov("eastmoney") if callable(get_prov) else None
                if em_prov is not None and hasattr(em_prov, "fetch_four_pools_fast"):
                    try:
                        hist_res = await asyncio.wait_for(
                            em_prov.fetch_four_pools_fast(
                                expected_prev_td.strftime("%Y%m%d"), ind_map or {}
                            ),
                            timeout=4.0,
                        )
                        if hist_res.get("limit_up"):
                            await self.persist_limit_records_for_date(
                                expected_prev_str,
                                hist_res["limit_up"],
                                hist_res.get("broken") or [],
                                hist_res.get("limit_down") or [],
                            )
                            prev_dt = expected_prev_str
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"自动回补 {expected_prev_str} 涨停池跳过: {exc}")

        if prev_dt != expected_prev_str:
            return {}

        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(
                    select(LimitUpDailyRecord).where(
                        LimitUpDailyRecord.trade_date == prev_dt,
                        LimitUpDailyRecord.pool_type == "limit_up",
                    )
                )
            ).scalars().all()
        return {
            r.symbol: {
                "symbol": r.symbol,
                "name": r.name,
                "theme": r.theme,
                "continuous_boards": r.continuous_boards,
                "price": r.price,
                "amount": r.amount,
                "turnover_rate": r.turnover_rate,
            }
            for r in rows
        }

    async def persist_limit_records_for_date(
        self,
        td_str: str,
        limit_up: list[dict[str, Any]],
        broken: list[dict[str, Any]],
        limit_down: list[dict[str, Any]],
    ) -> None:
        """用完整的历史专题池校准指定日期，允许当日成分变化或数量减少。"""
        if not limit_up and not broken and not limit_down:
            return
        async with self._pool_write_lock:
            await self._replace_limit_records(td_str, limit_up, broken, limit_down)
            # 校准器会在全部日期写完后批量更新数据湖，期间也要挡住同日盘面刷新。
            self._verified_pool_day = max(self._verified_pool_day, td_str)

    async def _replace_limit_records(
        self,
        td_str: str,
        limit_up: list[dict[str, Any]],
        broken: list[dict[str, Any]],
        limit_down: list[dict[str, Any]],
    ) -> None:
        async with self._db.session() as sess:
            await sess.execute(
                delete(LimitUpDailyRecord).where(LimitUpDailyRecord.trade_date == td_str)
            )
            seen_keys: set[tuple[str, str]] = set()
            for r in limit_up:
                k = (r["symbol"], "limit_up")
                if k in seen_keys:
                    continue
                seen_keys.add(k)
                sess.add(
                    LimitUpDailyRecord(
                        trade_date=td_str,
                        symbol=r["symbol"],
                        name=r["name"],
                        theme=r.get("theme") or "",
                        pool_type="limit_up",
                        continuous_boards=int(r.get("continuous_boards") or 1),
                        first_seal_time=str(r.get("first_seal_time") or ""),
                        last_seal_time=str(r.get("last_seal_time") or r.get("first_seal_time") or ""),
                        broken_count=int(r.get("broken_count") or 0),
                        board_type=str(r.get("board_type") or ""),
                        limit_up_reason=str(r.get("limit_up_reason") or r.get("theme") or "")[:200],
                        circ_mv=float(r.get("circ_mv_yi") or r.get("circ_mv") or 0.0),
                        seal_amount=float(r.get("seal_amount") or 0.0),
                        price=float(r.get("price") or 0.0),
                        pct_chg=float(r.get("pct_chg") or 0.0),
                        turnover_rate=float(r.get("turnover_rate") or 0.0),
                        amount=float(r.get("amount") or 0.0),
                        dev_10d_pct=r.get("dev_10d_pct"),
                        dev_30d_pct=r.get("dev_30d_pct"),
                    )
                )
            for r in broken:
                k = (r["symbol"], "broken")
                if k in seen_keys:
                    continue
                seen_keys.add(k)
                sess.add(
                    LimitUpDailyRecord(
                        trade_date=td_str,
                        symbol=r["symbol"],
                        name=r["name"],
                        theme=r.get("theme") or "",
                        pool_type="broken",
                        continuous_boards=0,
                        first_seal_time=str(r.get("first_seal_time") or ""),
                        price=float(r.get("price") or 0.0),
                        pct_chg=float(r.get("pct_chg") or 0.0),
                        turnover_rate=float(r.get("turnover_rate") or 0.0),
                        amount=float(r.get("amount") or 0.0),
                    )
                )
            for r in limit_down:
                k = (r["symbol"], "limit_down")
                if k in seen_keys:
                    continue
                seen_keys.add(k)
                sess.add(
                    LimitUpDailyRecord(
                        trade_date=td_str,
                        symbol=r["symbol"],
                        name=r["name"],
                        theme=r.get("theme") or "",
                        pool_type="limit_down",
                        continuous_boards=0,
                        first_seal_time=str(r.get("first_seal_time") or ""),
                        price=float(r.get("price") or 0.0),
                        pct_chg=float(r.get("pct_chg") or 0.0),
                        turnover_rate=float(r.get("turnover_rate") or 0.0),
                        amount=float(r.get("amount") or 0.0),
                    )
                )

    async def _persist_today_limit_records(
        self,
        limit_up: list[dict[str, Any]],
        broken: list[dict[str, Any]],
        limit_down: list[dict[str, Any]],
    ) -> None:
        """幂等固化当日真实涨停/炸板/跌停记录至 业务库 `limit_up_daily_records`（OPT-05 & FIX-03）。"""
        if not limit_up and not broken and not limit_down:
            return
        td = trading_calendar.effective_data_trading_day()
        td_str = td.isoformat()
        final = trading_calendar.is_post_close_of_day()
        cache_flag = f"short_term:lu_persisted:{td_str}:{final}:{len(limit_up)}"
        async with self._pool_write_lock:
            if self._verified_pool_day == td_str or await self._cache.get(cache_flag):
                return
            existing = self._lake.get_sentiment_by_date(td)
            if existing and existing["source"] == "official_eod" and not is_corrupt_sentiment_row(existing):
                return
            await self._replace_limit_records(td_str, limit_up, broken, limit_down)
            await self._cache.set(cache_flag, True, ttl_seconds=120.0)

    def _persist_and_load_real_sentiment_history(
        self,
        today_score: float,
        today_stage: str,
        zt_cnt: int,
        dt_cnt: int,
        broken_rate: float,
        max_board: int,
        prev_zt_premium: float,
        promo_rate: float,
        up_ratio: float,
        total_amt_yi: float,
        sh_pct: float,
    ) -> list[dict[str, Any]]:
        """持久化并返回真实每日情绪记录（v5.1 严守零污染守卫：拒写空池全零行与盘前未开盘行，且不降级已终盘记录）。"""
        eff_td = trading_calendar.effective_data_trading_day()
        session = trading_calendar.get_session()
        is_pre_open = session in (
            MarketSession.PRE_MARKET,
            MarketSession.AUCTION_CANCEL,
            MarketSession.AUCTION_LOCKED,
            MarketSession.AUCTION_MATCH,
        )
        is_empty_pool = zt_cnt == 0 and dt_cnt == 0 and max_board == 0
        is_final = trading_calendar.is_post_close_of_day()
        write_source = "live_eod" if is_final else "live_intraday"

        should_write = not observing.get() and (not is_empty_pool) and (not is_pre_open)
        if should_write:
            existing = self._lake.get_sentiment_by_date(eff_td)
            existing_src = str((existing or {}).get("source") or "legacy")
            # 普通盘面刷新不能覆盖已校准的专题池和全市场日线记录。
            if existing and not is_corrupt_sentiment_row(existing):
                if existing_src in {"official_eod", "lake_ohlcv"} or (existing_src == "live_eod" and not is_final):
                    should_write = False

        if should_write:
            final_sh_pct = round(sh_pct, 2)
            final_amt_yi = round(total_amt_yi, 2)
            # 当实时指数快照瞬时缺失时，自动回补 DuckDB 指数日线真实涨跌与三市成交额
            if final_sh_pct == 0.0 or final_amt_yi <= 0.0:
                sh_df = self._lake.get_daily_bars(
                    "000001.SH", limit=3, end_date=eff_td, is_index=True, adjust="none"
                )
                if not sh_df.is_empty():
                    last_r = sh_df.to_dicts()[-1]
                    if str(last_r.get("trade_date", ""))[:10] == eff_td.isoformat():
                        if final_sh_pct == 0.0:
                            final_sh_pct = round(float(last_r.get("pct_chg") or 0.0), 2)
                        if final_amt_yi <= 0.0:
                            with self._lake.read_cursor() as conn:
                                amt_row = conn.execute(
                                    """
                                    SELECT SUM(amount) / 1e8 FROM index_daily_bars
                                    WHERE symbol IN ('000001.SH', '399001.SZ', '899050.BJ')
                                      AND trade_date = ?
                                    """,
                                    [eff_td],
                                ).fetchone()
                                if amt_row and amt_row[0]:
                                    final_amt_yi = round(float(amt_row[0]), 2)

            self._lake.upsert_sentiment_daily(
                [
                    {
                        "trade_date": eff_td,
                        "score": today_score,
                        "stage": today_stage,
                        "limit_up_count": zt_cnt,
                        "limit_down_count": dt_cnt,
                        "broken_board_rate": broken_rate,
                        "max_continuous": max_board,
                        "prev_zt_premium": prev_zt_premium,
                        "promotion_rate": promo_rate,
                        "up_ratio": up_ratio,
                        "total_amount_yi": final_amt_yi,
                        "index_pct_chg": final_sh_pct,
                        "source": write_source,
                    }
                ]
            )

        raw_hist = self._lake.get_sentiment_history(limit=60)
        return [r for r in raw_hist if not is_corrupt_sentiment_row(r)]

    @staticmethod
    def _classify_sentiment_stage(
        score: float, broken_rate: float, prev_zt_premium: float, max_board: int
    ) -> tuple[str, str, str]:
        if score < 28.0:
            return (
                "冰点期",
                "建议轻仓或空仓试错（≤ 20%）",
                "亏钱效应集中释放，耐心等待空间压制解除后的首板破局先锋",
            )
        if score < 44.0:
            if prev_zt_premium >= 0.0:
                return (
                    "启动试错期",
                    "适度分仓试错（20% ~ 40%）",
                    "情绪自冰点温和修复，聚焦新题材首板与 1 进 2 卡位龙头",
                )
            return (
                "退潮期",
                "严格防守控仓（≤ 20%）",
                "高位股补跌与核按钮频发，规避中高位接力与跟风后排",
            )
        if score >= 78.0:
            return (
                "高潮亢奋期",
                "持筹逢高兑现，忌新开后排（50% ~ 70%）",
                "涨停潮一致性过高，次日极易出现强分歧，仅保留主线核心前排",
            )
        if broken_rate >= 35.0 or (score >= 52.0 and prev_zt_premium < -0.5):
            return (
                "分歧期",
                "去弱留强，聚焦弱转强（40% ~ 60%）",
                "盘面炸板率抬升、高低切换加剧，观察主线核心能否分歧转一致",
            )
        if score >= 56.0 and max_board >= 3:
            return (
                "发酵主升期",
                "积极围绕主线进攻（60% ~ 80%）",
                "连板晋级顺畅、赚钱效应扩散，优先锁定主线龙头与容量中军",
            )
        return (
            "混沌轮动期",
            "中等仓位快进快出（30% ~ 50%）",
            "题材高速轮动、持续性偏弱，宜买在分歧低吸、卖在脉冲一致",
        )
