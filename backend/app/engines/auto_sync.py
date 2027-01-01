"""全链路市场数据自动入库与断档追平编排引擎（AutoLakeSyncService · v5.2）。

解决痛点：
- 告别纯 Cron 固定时刻触发导致的“15:35 没开机就漏同步”及用户手动点按钮同步的复杂度；
- 在软件启动后静默自检、盘后 15:35 定时触发与每 30 分钟轻量巡检三路联动下，
  自动按依赖顺序完成：
  1. 10 大核心指数日线 (`index_daily_bars`)
  2. 全市场 5300+ A 股收盘 OHLCV 与估值截面 (`daily_bars` + `daily_valuation_snapshot`，盘中严禁误写半日 K 线)
  3. 手动更新时优先补足有效样本，再重算市场宽度 (`market_breadth_daily`)
  4. 历史情绪周期与连板四池零虚构校准 (`sentiment_daily` + `limit_up_daily_records`)
  5. 宽基 ETF 官方份额、股票期权/中金所多空及宏观 ERP 估值
- 提供轻量只读状态查询接口，让前端以无感状态徽标取代繁琐的手动同步按钮。
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from loguru import logger

from app.core.calendar import CN_TZ, latest_closed_trading_day, trading_calendar
from app.core.symbol import CORE_INDICES
from app.engines.sentiment_reconciler import reconcile_sentiment_history
from app.storage.lake_common import BREADTH_MIN_STOCKS, breadth_required_samples

if TYPE_CHECKING:
    from app.container import AppContainer


def compute_market_breadth_from_lake(
    container: AppContainer,
    *,
    lookback_days: int = 35,
    min_stocks_per_day: int = BREADTH_MIN_STOCKS,
) -> dict[str, Any]:
    """用与趋势分析相同的口径重算近 N 个完整交易日的 A 股市场宽度。"""
    rows, _ = container.lake.compute_market_breadth_sql(
        limit_days=lookback_days, min_stocks_per_day=min_stocks_per_day,
    )
    if not rows:
        return {"updated_days": 0, "latest_date": ""}
    container.lake.upsert_market_breadth(rows)
    return {"updated_days": len(rows), "latest_date": str(rows[-1]["trade_date"])}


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
        self._turnover_retry_at: datetime | None = None

    async def get_status(self) -> dict[str, Any]:
        """返回当前自动入库运行态与核心行情表的最新覆盖日期。"""
        target_dt = latest_closed_trading_day()
        cov = await self._c.lake.run_async(
            lambda: self._c.lake.get_lake_freshness_summary(target_dt)
        )
        t_str = target_dt.isoformat()
        core_fresh = (
            cov["indices_date"] == t_str
            and not cov["missing_indices"]
            and cov["daily_bars_target_count"] >= 3500
            and cov["daily_bars_full_date"] >= t_str
            and cov["breadth_date"] >= t_str
            and cov["sentiment_date"] >= t_str
        )
        effective_state = (
            "syncing"
            if self._state == "syncing"
            else "up_to_date"
            if core_fresh
            else "degraded" if self._state == "up_to_date" else self._state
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
        if reason != "manual" and not force and time(9, 15) <= now_cn.time() <= time(9, 35):
            return await self.get_status()

        # 定时触发可跳过重入，用户提交的作业必须等到本轮核验结束。
        if self._lock.locked() and reason != "manual":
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

            need_indices = force or bool(cov["missing_indices"])
            # 交易所日报、大宗交易明细可能晚于 15:35 的首次归档。只在当日可结算时
            # 低频补核，某个市场无大宗成交不等同于业务失败。
            pending_disclosure = (
                cov.get("turnover_target_count", cov["daily_bars_target_count"]) < cov["daily_bars_target_count"]
                or cov.get("szse_total_count") == 0 or cov.get("szse_missing_total_count", 0) > 0
                or cov.get("block_market_count", 3) < 3
            )
            retry_disclosure = pending_disclosure and (
                self._turnover_retry_at is None or now_cn >= self._turnover_retry_at
            )
            need_full_eod = can_settle and (
                force or cov["daily_bars_target_count"] < 3500 or retry_disclosure
            )
            need_breadth = force or need_full_eod or (
                cov["daily_bars_target_count"] >= BREADTH_MIN_STOCKS and cov["breadth_date"] < t_str
            ) or cov["breadth_date"] < cov["daily_bars_full_date"]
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
                self._last_actions = []
                self._last_reason = reason
                self._last_sync_at = now_cn.strftime("%H:%M:%S")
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
                    symbols = list(CORE_INDICES) if force else cov["missing_indices"]
                    # 首次入库保留足够的交易日供最长 60 日后验分析，日常只补有缺口的指数。
                    lookback = 420 if force or not cov["indices_date"] else 120
                    refreshed = await self._sync_indices(symbols, target_dt, lookback)
                    if refreshed:
                        actions.append(f"指数日线({len(refreshed)}只)")
                        any_updated = True
                    failed = [CORE_INDICES[s] for s in symbols if s not in refreshed]
                    if failed:
                        errors.append(f"未能刷新指数日线：{'、'.join(failed)}")

                # 2. 盘后全市场 5300+ 收盘行情与估值截面自动入库（绝不盘中误写）
                if need_full_eod:
                    self._current_step = "同步全市场收盘行情"
                    self._turnover_retry_at = now_cn + timedelta(hours=1 if target_dt == now_cn.date() else 6)
                    try:
                        eod_res = await self._c.universe_engine.persist_eod_snapshot_to_lake(
                            allow_intraday=False
                        )
                        if eod_res.get("source") == "unavailable":
                            errors.append("未取得时间和覆盖率可核验的终盘行情")
                        if eod_res.get("turnover_changes"):
                            actions.append(f"成交分项更新({eod_res['turnover_changes']}条)")
                            any_updated = True
                        if eod_res.get("rebased_count"):
                            actions.append(f"完成分红复权核验({eod_res['rebased_count']}只)")
                        if eod_res.get("reference_mismatch_count"):
                            actions.append(f"昨收待核验({eod_res['reference_mismatch_count']}只)")
                        if eod_res.get("invalid_bar_count"):
                            errors.append(f"日线行情无效({eod_res['invalid_bar_count']}只)")
                        if int(eod_res.get("synced_bars") or 0) > 0:
                            actions.append(f"全市场日线({eod_res['synced_bars']}只)")
                            any_updated = True
                            need_breadth = True
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"全市场收盘入库: {exc}")
                        logger.warning(f"[自动入库] 全市场收盘快照失败: {exc}")

                # 3. 手动复检先补足宽度历史。给后续校准和辅助数据留出作业时间。
                if need_breadth and reason == "manual":
                    if need_full_eod:
                        cov = await self._c.lake.run_async(self._c.lake.get_lake_freshness_summary, target_dt)
                    required = breadth_required_samples()
                    before = cov["breadth_sample_count"]
                    if cov["daily_bars_target_count"] < BREADTH_MIN_STOCKS:
                        errors.append(f"市场宽度所需当日日线不足 {BREADTH_MIN_STOCKS} 只")
                    elif before < required:
                        self._current_step = "补齐历史日线"
                        try:
                            async with asyncio.timeout(420):
                                await self._c.market_sync.hydrate_breadth_history(target_dt, required)
                        except TimeoutError:
                            errors.append("历史日线补齐超时，已保留进度，可继续补齐")
                        except Exception as exc:  # noqa: BLE001
                            errors.append("历史日线补齐失败，请检查行情源后重试")
                            logger.warning(f"[自动入库] 历史日线补齐失败: {exc}")
                        ready = await self._c.lake.run_async(self._c.lake.get_breadth_sample_count, target_dt)
                        if ready > before:
                            actions.append(f"宽度有效样本新增{ready - before}只")
                            any_updated = True
                        if ready < required:
                            errors.append(f"市场宽度有效样本不足（{ready}/{required} 只）")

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
                        actions.append("核验宽基ETF份额")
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
                        actions.append("核验期权多空")
                        any_updated = True
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"[自动入库] 期权多空同步跳过: {exc}")

                if need_macro:
                    self._current_step = "同步宏观ERP与国债估值"
                    try:
                        await asyncio.wait_for(
                            self._c.macro_engine._compute_erp_valuation(sync_target=target_dt),
                            timeout=35.0,
                        )
                        macro_date = await self._c.lake.run_async(self._c.lake.get_latest_erp_date, target_dt)
                        if macro_date == t_str:
                            actions.append("核验宏观ERP")
                            any_updated = True
                        elif macro_date:
                            errors.append(f"宏观估值已入库至 {macro_date}，{t_str} 数据待公布或补齐")
                            any_updated = any_updated or macro_date > cov.get("macro_date", "")
                        else:
                            errors.append("宏观估值未入库，请核查沪深300市盈率和国债收益率数据源")
                    except Exception as exc:  # noqa: BLE001
                        errors.append("宏观估值同步超时" if isinstance(exc, TimeoutError) else "宏观估值同步失败")
                        logger.warning(f"[自动入库] 宏观 ERP 同步失败: {exc}")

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
                if self._state == "syncing":
                    self._state = "degraded"
                self._current_step = ""

        return await self.get_status()

    async def _sync_indices(self, symbols: list[str], target: date, lookback: int) -> set[str]:
        """优先批量写入，只统计已核验到目标日的指数，不把回退本地数据计作刷新。"""
        try:
            synced, _ = await self._c.market_sync.ensure_daily_bars_batch(
                symbols, lookback_days=lookback, is_index=True, adjust="none",
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"[自动入库] 批量指数日线跳过，回落单票拉取: {exc}")
            synced = set()

        sem = asyncio.Semaphore(5)

        async def refresh(symbol: str) -> None:
            async with sem:
                try:
                    frame, source = await self._c.market_sync.ensure_daily_bars(
                        symbol, lookback_days=lookback, limit=lookback, adjust="none", force_refresh=True,
                    )
                    if (
                        source != "local_duckdb_fallback" and "(incomplete)" not in source
                        and not frame.is_empty() and target in frame["trade_date"]
                    ):
                        synced.add(symbol)
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"[自动入库] 指数日线同步跳过 [{symbol}]: {exc}")

        await asyncio.gather(*(refresh(symbol) for symbol in symbols if symbol not in synced))
        try:
            # 部分历史源只提供粗粒度成交量或遗漏指数。以同日终盘快照对齐最新一根。
            synced.update(await self._c.market_sync.sync_settled_indices(symbols, target))
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"[自动入库] 指数收盘快照不可用，保留已核验日线: {exc}")
        return synced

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
