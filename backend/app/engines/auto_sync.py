"""全链路市场数据自动入库与断档追平编排引擎（AutoLakeSyncService · v5.2）。

解决痛点：
- 告别纯 Cron 固定时刻触发导致的“15:35 没开机就漏同步”及用户手动点按钮同步的复杂度；
- 在软件启动后静默自检、盘后 15:35 定时触发与每 30 分钟轻量巡检三路联动下，
  自动按依赖顺序完成：
  1. 10 大核心指数日线 (`index_daily_bars`)
  2. 全市场 5300+ A 股收盘 OHLCV 与估值截面 (`daily_bars` + `daily_valuation_snapshot`，盘中严禁误写半日 K 线)
  3. 纯 SQL 窗口极速重算全市场宽度 (`market_breadth_daily`，站上 MA20/60/120/250 占比与 20 日新高新低)
  4. 历史情绪周期与连板四池零虚构校准 (`sentiment_daily` + `limit_up_daily_records`)
  5. 宽基 ETF 官方份额与股票期权/中金所多空 (`etf_share_daily` + `option_daily_stats`)
- 提供轻量只读状态查询接口，让前端以无感状态徽标取代繁琐的手动同步按钮。
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import CORE_INDICES
from app.engines.sentiment_reconciler import reconcile_sentiment_history

if TYPE_CHECKING:
    from app.container import AppContainer


def latest_closed_trading_day(now: datetime | None = None) -> date:
    """返回日线总量可完整结算的最近交易日；部分板块盘后定价交易至 15:30。"""
    dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
    if trading_calendar.is_trading_day(dt.date()) and dt.time() < time(15, 30):
        return trading_calendar.previous_trading_day(dt.date())
    return trading_calendar.last_trading_day(dt.date())


def compute_market_breadth_from_lake(
    container: AppContainer,
    *,
    lookback_days: int = 35,
    min_stocks_per_day: int = 2500,
) -> dict[str, Any]:
    """用 DuckDB 单条 SQL 窗口函数直接基于全市场日 K 线极速重算近 N 日市场宽度并落库（~0.3s 零外网依赖）。"""
    with container.lake.read_cursor() as conn:
        valid_dates_rows = conn.execute(
            """
            SELECT trade_date
            FROM daily_bars
            GROUP BY trade_date
            HAVING COUNT(DISTINCT symbol) >= ?
            ORDER BY trade_date DESC
            LIMIT ?
            """,
            [min_stocks_per_day, lookback_days],
        ).fetchall()
        if not valid_dates_rows:
            return {"updated_days": 0, "latest_date": ""}

        target_dates = sorted(r[0] for r in valid_dates_rows)
        min_target = target_dates[0]
        max_target = target_dates[-1]
        # 往前预留约 400 个自然日用于准确计算 MA250
        preload_start = min_target - timedelta(days=430)

        rows = conn.execute(
            """
            WITH base AS (
                SELECT
                    symbol,
                    trade_date,
                    close,
                    high,
                    low,
                    COUNT(*) OVER (
                        PARTITION BY symbol ORDER BY trade_date
                        ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
                    ) AS cnt20,
                    COUNT(*) OVER (
                        PARTITION BY symbol ORDER BY trade_date
                        ROWS BETWEEN 59 PRECEDING AND CURRENT ROW
                    ) AS cnt60,
                    COUNT(*) OVER (
                        PARTITION BY symbol ORDER BY trade_date
                        ROWS BETWEEN 119 PRECEDING AND CURRENT ROW
                    ) AS cnt120,
                    COUNT(*) OVER (
                        PARTITION BY symbol ORDER BY trade_date
                        ROWS BETWEEN 249 PRECEDING AND CURRENT ROW
                    ) AS cnt250,
                    AVG(close) OVER (
                        PARTITION BY symbol ORDER BY trade_date
                        ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
                    ) AS ma20,
                    AVG(close) OVER (
                        PARTITION BY symbol ORDER BY trade_date
                        ROWS BETWEEN 59 PRECEDING AND CURRENT ROW
                    ) AS ma60,
                    AVG(close) OVER (
                        PARTITION BY symbol ORDER BY trade_date
                        ROWS BETWEEN 119 PRECEDING AND CURRENT ROW
                    ) AS ma120,
                    AVG(close) OVER (
                        PARTITION BY symbol ORDER BY trade_date
                        ROWS BETWEEN 249 PRECEDING AND CURRENT ROW
                    ) AS ma250,
                    MAX(high) OVER (
                        PARTITION BY symbol ORDER BY trade_date
                        ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
                    ) AS high20,
                    MIN(low) OVER (
                        PARTITION BY symbol ORDER BY trade_date
                        ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
                    ) AS low20
                FROM daily_bars
                WHERE trade_date >= ? AND trade_date <= ? AND close > 0
            )
            SELECT
                trade_date,
                SUM(CASE WHEN cnt20 >= 15 THEN 1 ELSE 0 END) AS n20,
                SUM(CASE WHEN cnt20 >= 15 AND close >= ma20 THEN 1 ELSE 0 END) AS a20,
                SUM(CASE WHEN cnt60 >= 50 THEN 1 ELSE 0 END) AS n60,
                SUM(CASE WHEN cnt60 >= 50 AND close >= ma60 THEN 1 ELSE 0 END) AS a60,
                SUM(CASE WHEN cnt120 >= 100 THEN 1 ELSE 0 END) AS n120,
                SUM(CASE WHEN cnt120 >= 100 AND close >= ma120 THEN 1 ELSE 0 END) AS a120,
                SUM(CASE WHEN cnt250 >= 200 THEN 1 ELSE 0 END) AS n250,
                SUM(CASE WHEN cnt250 >= 200 AND close >= ma250 THEN 1 ELSE 0 END) AS a250,
                SUM(CASE WHEN high >= high20 * 0.995 THEN 1 ELSE 0 END) AS nh,
                SUM(CASE WHEN low <= low20 * 1.005 THEN 1 ELSE 0 END) AS nl
            FROM base
            WHERE trade_date >= ? AND trade_date <= ? AND cnt20 >= 15
            GROUP BY trade_date
            HAVING COUNT(*) >= ?
            ORDER BY trade_date ASC
            """,
            [preload_start, max_target, min_target, max_target, int(min_stocks_per_day * 0.8)],
        ).fetchall()

    if not rows:
        return {"updated_days": 0, "latest_date": ""}

    upsert_payload: list[dict[str, Any]] = []
    for td, n20, a20, n60, a60, n120, a120, n250, a250, nh, nl in rows:
        n20_i = int(n20 or 0)
        n60_i = int(n60 or 0)
        n120_i = int(n120 or 0)
        n250_i = int(n250 or 0)
        p20 = round(int(a20 or 0) / n20_i * 100.0, 1) if n20_i > 0 else None
        p60 = round(int(a60 or 0) / n60_i * 100.0, 1) if n60_i > 0 else None
        p120 = round(int(a120 or 0) / n120_i * 100.0, 1) if n120_i > 0 else None
        p250 = round(int(a250 or 0) / n250_i * 100.0, 1) if n250_i > 0 else None
        nh_i = int(nh or 0)
        nl_i = int(nl or 0)
        regime = (
            "宽度过热警戒"
            if p20 is not None and p20 >= 82.0
            else "健康多头宽度"
            if p20 is not None and p20 >= 55.0
            else "宽度冰点机会区"
            if p20 is not None and p20 <= 22.0
            else "分化整固"
        )
        upsert_payload.append(
            {
                "trade_date": td if isinstance(td, date) else date.fromisoformat(str(td)[:10]),
                "pct_above_ma20": p20,
                "pct_above_ma60": p60,
                "pct_above_ma120": p120,
                "pct_above_ma250": p250,
                "nh_count": nh_i,
                "nl_count": nl_i,
                "nh_nl_diff": nh_i - nl_i,
                "regime": regime,
            }
        )

    container.lake.upsert_market_breadth(upsert_payload)
    return {
        "updated_days": len(upsert_payload),
        "latest_date": str(upsert_payload[-1]["trade_date"])[:10],
    }


class AutoLakeSyncService:
    """无感全链路市场数据自动入库服务（支持启动补齐、定时追平与实时状态查询）。"""

    def __init__(self, container: AppContainer) -> None:
        self._c = container
        self._lock = asyncio.Lock()
        self._state: str = "idle"
        self._current_step: str = ""
        self._last_sync_at: str = ""
        self._last_reason: str = ""
        self._last_error: str = ""
        self._last_actions: list[str] = []

    async def get_status(self) -> dict[str, Any]:
        """返回当前自动入库运行态与核心行情表的最新覆盖日期。"""
        target_dt = latest_closed_trading_day()
        cov = await self._c.lake.run_async(
            lambda: self._c.lake.get_lake_freshness_summary(target_dt)
        )
        t_str = target_dt.isoformat()
        core_fresh = (
            cov["indices_date"] >= t_str
            and cov["daily_bars_full_date"] >= t_str
            and cov["breadth_date"] >= t_str
            and cov["sentiment_date"] >= t_str
        )
        effective_state = (
            "syncing"
            if self._lock.locked() or self._state == "syncing"
            else "up_to_date"
            if core_fresh
            else self._state
        )
        return {
            "state": effective_state,
            "current_step": self._current_step if effective_state == "syncing" else "",
            "last_sync_at": self._last_sync_at,
            "last_reason": self._last_reason,
            "last_error": self._last_error,
            "last_actions": list(self._last_actions),
            "latest_closed_day": t_str,
            "all_fresh": core_fresh,
            "coverage": cov,
        }

    async def run_catchup_cycle(
        self,
        *,
        force: bool = False,
        reason: str = "auto",
        include_aux: bool = True,
    ) -> dict[str, Any]:
        """按依赖顺序自动检查并补齐所有落后的市场数据表（幂等、防并发重入、零手动操作）。"""
        now_cn = datetime.now(CN_TZ)
        # 非强制模式下避开 09:15–09:35 集合竞价带宽高峰
        if not force and time(9, 15) <= now_cn.time() <= time(9, 35):
            return await self.get_status()

        if self._lock.locked():
            return await self.get_status()

        async with self._lock:
            target_dt = latest_closed_trading_day(now_cn)
            t_str = target_dt.isoformat()
            can_settle = (
                not trading_calendar.is_trading_day(now_cn.date()) or target_dt == now_cn.date()
            )
            cov = await self._c.lake.run_async(
                lambda: self._c.lake.get_lake_freshness_summary(target_dt)
            )

            need_indices = force or (cov["indices_date"] < t_str)
            need_full_eod = can_settle and (
                force or cov["daily_bars_target_count"] < 3500
            )
            need_breadth = force or need_full_eod or (
                bool(cov["daily_bars_full_date"]) and cov["breadth_date"] < cov["daily_bars_full_date"]
            )
            need_sentiment = force or (cov["sentiment_date"] < t_str)
            need_etf = include_aux and (force or (cov["etf_date"] < t_str))
            need_options = include_aux and (force or (cov["options_date"] < t_str))
            need_macro = include_aux and (force or (cov.get("macro_date", "") < t_str))

            if not (
                need_indices
                or need_full_eod
                or need_breadth
                or need_sentiment
                or need_etf
                or need_options
                or need_macro
            ):
                self._state = "up_to_date"
                self._current_step = ""
                self._last_error = ""
                return await self.get_status()

            self._state = "syncing"
            self._last_reason = reason
            self._last_error = ""
            actions: list[str] = []
            errors: list[str] = []
            any_updated = False

            try:
                # 0. 若已配置同花顺扶摇，静默校准近一年官方休市节假日（不覆写跨年外推逻辑）
                await self._refresh_holiday_calendar(now_cn)

                # 1. 核心宽基指数日线追平（优先原生批量接口 1 次请求拉完，缺口回落单票并发）
                if need_indices:
                    self._current_step = "同步核心指数日线"
                    all_idx_syms = list(CORE_INDICES.keys())
                    batch_synced: set[str] = set()
                    try:
                        batch_synced, _ = await self._c.market_sync.ensure_daily_bars_batch(
                            all_idx_syms,
                            lookback_days=120,
                            is_index=True,
                            adjust="none",
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"[自动入库] 批量指数日线跳过，回落单票拉取: {exc}")

                    rem_idx = [s for s in all_idx_syms if s not in batch_synced]
                    ok_idx = len(batch_synced)
                    if rem_idx:
                        sem = asyncio.Semaphore(5)

                        async def _sync_idx(sym: str) -> bool:
                            async with sem:
                                try:
                                    await self._c.market_sync.ensure_daily_bars(
                                        sym,
                                        lookback_days=120,
                                        limit=90,
                                        adjust="none",
                                        force_refresh=True,
                                    )
                                    return True
                                except Exception as exc:  # noqa: BLE001
                                    logger.debug(f"[自动入库] 指数日线同步跳过 [{sym}]: {exc}")
                                    return False

                        idx_res = await asyncio.gather(*(_sync_idx(s) for s in rem_idx))
                        ok_idx += sum(1 for x in idx_res if x)
                    if ok_idx > 0:
                        actions.append(f"指数日线({ok_idx}只)")
                        any_updated = True

                # 2. 盘后全市场 5300+ 收盘行情与估值截面自动入库（绝不盘中误写）
                if need_full_eod:
                    self._current_step = "同步全市场收盘行情"
                    try:
                        eod_res = await self._c.universe_engine.persist_eod_snapshot_to_lake(
                            allow_intraday=False
                        )
                        if int(eod_res.get("synced_bars") or 0) > 0:
                            actions.append(f"全市场日线({eod_res['synced_bars']}只)")
                            any_updated = True
                            need_breadth = True
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"全市场收盘入库: {exc}")
                        logger.warning(f"[自动入库] 全市场收盘快照失败: {exc}")

                # 3. 纯 SQL 极速重算市场宽度（MA20/60/120/250 & 新高新低）
                if need_breadth:
                    self._current_step = "计算全市场宽度指标"
                    try:
                        b_res = await self._c.lake.run_async(
                            lambda: compute_market_breadth_from_lake(self._c, lookback_days=35)
                        )
                        if int(b_res.get("updated_days") or 0) > 0:
                            actions.append(f"市场宽度(至{b_res['latest_date']})")
                            any_updated = True
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"市场宽度重算: {exc}")
                        logger.warning(f"[自动入库] 市场宽度重算失败: {exc}")

                # 4. 历史情绪周期与连板四池零虚构校准
                if need_sentiment or any_updated:
                    self._current_step = "校准连板情绪周期"
                    try:
                        await self._c.cache.delete("sentiment_reconciler:checked")
                        s_res = await reconcile_sentiment_history(
                            self._c, lookback_days=60, force=force
                        )
                        if (
                            int(s_res.get("reconciled_official") or 0) > 0
                            or int(s_res.get("reconciled_lake") or 0) > 0
                            or int(s_res.get("purged_corrupt") or 0) > 0
                        ):
                            actions.append(
                                f"情绪周期(官方{s_res['reconciled_official']}日/日线{s_res['reconciled_lake']}日)"
                            )
                            any_updated = True
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"情绪校准: {exc}")
                        logger.warning(f"[自动入库] 情绪周期校准失败: {exc}")

                # 5. 辅助维度：宽基 ETF 官方份额 + 期权/中金所多空（非阻断）
                if need_etf:
                    self._current_step = "同步宽基ETF份额"
                    try:
                        await asyncio.wait_for(
                            self._c.national_etf_engine.get_overview(window_days=20),
                            timeout=25.0,
                        )
                        actions.append("宽基ETF份额")
                        any_updated = True
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"[自动入库] 宽基 ETF 同步跳过: {exc}")

                if need_options:
                    self._current_step = "同步期权与机构多空"
                    try:
                        await asyncio.wait_for(
                            self._c.options_engine.sync_daily_options_to_lake(backfill_days=2),
                            timeout=25.0,
                        )
                        actions.append("期权多空")
                        any_updated = True
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"[自动入库] 期权多空同步跳过: {exc}")

                if need_macro:
                    self._current_step = "同步宏观ERP与国债估值"
                    try:
                        await asyncio.wait_for(
                            self._c.macro_engine._compute_erp_valuation(),
                            timeout=18.0,
                        )
                        actions.append("宏观ERP")
                        any_updated = True
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"[自动入库] 宏观 ERP 同步跳过: {exc}")

                if any_updated:
                    from app.core.cache_keys import CacheKeys
                    from app.core.events import DomainTopics, make_domain_event

                    await CacheKeys.invalidate_eod_domains(self._c.cache)
                    ev_bus = getattr(self._c, "event_bus", None)
                    if ev_bus is not None:
                        await ev_bus.publish(
                            make_domain_event(
                                DomainTopics.LAKE_EOD_SYNCED,
                                {"reason": reason, "actions": list(actions)},
                                source="auto_sync",
                            )
                        )

                self._last_sync_at = datetime.now(CN_TZ).strftime("%H:%M:%S")
                self._last_actions = actions
                self._last_error = "；".join(errors)
                self._state = "degraded" if errors and not actions else "up_to_date"
                if actions:
                    logger.info(f"[自动入库完成 · {reason}] 同步项: {'、'.join(actions)}")
            finally:
                self._current_step = ""

        return await self.get_status()

    async def _refresh_holiday_calendar(self, now_cn) -> None:
        fuyao_prov = self._c.data_router.get_provider("fuyao")
        if fuyao_prov is not None and hasattr(fuyao_prov, "fetch_trading_days"):
            cal_flag_key = f"auto_sync:fuyao_calendar:{now_cn.date().isoformat()}"
            if (await self._c.cache.get(cal_flag_key)) is None:
                try:
                    td_list = await asyncio.wait_for(fuyao_prov.fetch_trading_days(), timeout=4.0)
                    if len(td_list) >= 100:
                        td_set = set(td_list)
                        min_d, max_d = td_list[0], td_list[-1]
                        inferred_holidays: set[date] = set()
                        cur_d = min_d
                        while cur_d <= max_d:
                            if cur_d.weekday() < 5 and cur_d not in td_set:
                                inferred_holidays.add(cur_d)
                            cur_d += timedelta(days=1)
                        if inferred_holidays:
                            trading_calendar.update_holidays(inferred_holidays)
                        await self._c.cache.set(cal_flag_key, True, ttl_seconds=43200.0)
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"[自动入库] 扶摇官方交易日历校准跳过: {exc}")
