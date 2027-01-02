"""配置驱动的定时任务调度注册中心（SchedulerRegistry）。

将原先混杂在 `container.py` 的 400+ 行 APScheduler 定时任务编排与遥测监听彻底解耦：
- 统一消费 L1 `RuntimeConfigCenter.current.scheduler_jobs`，支持全部任务的动态启停、
  Cron 时刻修改、间隔调优与批大小配置；
- 保留对用户通知自动化时刻（`personal_brief_time`/`auction_brief_time`/`daily_review_time`）的兼容覆盖；
- 重新调用 `configure_and_start()`，修改运行时配置后无需重启后端即可实时重排调度任务。
"""

from __future__ import annotations

import os
import time as _time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED, EVENT_JOB_SUBMITTED
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.combining import OrTrigger
from apscheduler.triggers.cron import CronTrigger
from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.config_center import SchedulerJobConfig, default_scheduler_jobs, parse_auction_window

if TYPE_CHECKING:
    from app.container import AppContainer


def parse_hhmm(raw: Any, default_hour: int, default_minute: int) -> tuple[int, int]:
    """解析 HH:MM 格式时刻，非法时回退默认值。"""
    s = str(raw or "").strip()
    if len(s) == 5 and s[2] == ":":
        try:
            hh, mm = int(s[:2]), int(s[3:])
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                return hh, mm
        except ValueError:
            pass
    return default_hour, default_minute


class SchedulerRegistry:
    """配置驱动的 APScheduler 任务调度与运行遥测中心。"""

    def __init__(self, container: AppContainer) -> None:
        self._c = container
        self._defaults = default_scheduler_jobs()
        self.scheduler = AsyncIOScheduler(
            timezone=CN_TZ,
            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 120},
        )
        self.job_stats: dict[str, dict[str, Any]] = {}
        self._job_start_mono: dict[str, float] = {}
        self._register_listeners()

    def _register_listeners(self) -> None:
        def _on_job_event(event: Any) -> None:
            jid = str(getattr(event, "job_id", "") or "")
            if not jid:
                return
            now_str = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
            if event.code == EVENT_JOB_SUBMITTED:
                self._job_start_mono[jid] = _time.perf_counter()
                return
            started = self._job_start_mono.pop(jid, None)
            dur_ms = int((_time.perf_counter() - started) * 1000) if started is not None else None
            prev = self.job_stats.get(jid) or {}
            run_cnt = int(prev.get("run_count") or 0) + 1
            if event.code == EVENT_JOB_EXECUTED:
                self.job_stats[jid] = {
                    "last_run_at": now_str,
                    "last_status": "ok",
                    "last_duration_ms": dur_ms,
                    "last_error": None,
                    "run_count": run_cnt,
                }
            elif event.code == EVENT_JOB_ERROR:
                exc = getattr(event, "exception", None)
                self.job_stats[jid] = {
                    "last_run_at": now_str,
                    "last_status": "error",
                    "last_duration_ms": dur_ms,
                    "last_error": str(exc)[:240] if exc else "执行失败",
                    "run_count": run_cnt,
                }

        self.scheduler.add_listener(
            _on_job_event,
            EVENT_JOB_SUBMITTED | EVENT_JOB_EXECUTED | EVENT_JOB_ERROR,
        )

    def _job_cfg(self, job_id: str) -> SchedulerJobConfig:
        rc = getattr(self._c, "runtime_config", None)
        if rc is None:
            return self._defaults[job_id]
        return rc.current.scheduler_jobs.get(job_id, self._defaults[job_id])

    def _batch_size(self, job_id: str) -> int:
        size = self._job_cfg(job_id).batch_size or self._defaults[job_id].batch_size
        if size is None:
            raise ValueError(f"任务 {job_id} 缺少批量大小")
        return size

    def _trigger_options(
        self, job_id: str, job: SchedulerJobConfig, override: Any
    ) -> dict[str, Any]:
        """配置中心已验证表达式，简报允许用个人推送时刻覆盖。"""
        if job.trigger == "interval":
            return {"trigger": "interval", "seconds": job.interval_seconds}
        expr = job.cron_expr
        if not expr:
            raise ValueError(f"任务 {job_id} 缺少调度时刻")
        if job_id == "auto_auction_curve_capture":
            h, m, s = parse_auction_window(expr)
            return {"trigger": "cron", "hour": h, "minute": m, "second": s}
        if job_id == "global_macro_daily_sync":
            # 分别注册完整时分，避免组合出配置外的同步时刻。
            times = [datetime.strptime(t, "%H:%M") for t in expr.split(",")]
            return {
                "trigger": OrTrigger(
                    [CronTrigger(hour=t.hour, minute=t.minute, timezone=CN_TZ) for t in times]
                )
            }
        hour, minute, *seconds = map(int, expr.split(":"))
        if override:
            hour, minute = parse_hhmm(override, hour, minute)
        options = {"trigger": "cron", "hour": hour, "minute": minute}
        if seconds:
            options["second"] = seconds[0]
        elif job_id.startswith("auction_capture_"):
            # 兼容只覆盖时分的旧配置，保留该竞价阶段默认的秒偏移。
            default = self._defaults[job_id].cron_expr
            if default:
                options["second"] = datetime.strptime(default, "%H:%M:%S").second
        return options

    def _register_or_remove(
        self,
        job_id: str,
        func: Callable[..., Awaitable[Any]],
        *,
        override: Any = None,
        **job_kwargs: Any,
    ) -> None:
        job = self._job_cfg(job_id)
        if not job.enabled:
            if self.scheduler.get_job(job_id) is not None:
                self.scheduler.remove_job(job_id)
            return
        self.scheduler.add_job(
            func,
            id=job_id,
            name=job.description.strip() or self._defaults[job_id].description,
            replace_existing=True,
            **self._trigger_options(job_id, job, override),
            **job_kwargs,
        )

    def configure_and_start(self, automation_cfg: dict[str, Any] | None = None) -> None:
        """从统一的任务配置注册回调，支持热更新与可选能力。"""
        cfg = automation_cfg or {}
        engine = self._c.automation_engine
        register = self._register_or_remove
        register("daily_security_directory_sync", self._daily_directory_job)
        for phase in ("0919_trial", "0920_locked", "0925_final"):
            register(f"auction_capture_{phase}", engine.run_auction_tick_capture, args=[phase])
        register(
            "auto_personal_tactical_brief_push",
            engine.run_personal_brief,
            override=cfg.get("personal_brief_time"),
            kwargs={"push": True, "force": False},
        )
        register(
            "auto_auction_brief_push",
            engine.run_auction_brief,
            override=cfg.get("auction_brief_time"),
        )
        register(
            "auto_intraday_alerts_poll",
            engine.run_intraday_alerts,
            kwargs={"include_price_alerts": False},
        )
        register("auto_watchlist_price_alerts_poll", engine.run_watchlist_price_alerts)
        fast_micro_fn = getattr(engine, "run_fast_micro_alerts", None)
        if callable(fast_micro_fn):
            register("auto_fast_micro_alerts_poll", fast_micro_fn)
        auction_curve_fn = getattr(engine, "run_auction_curve_tick", None)
        if callable(auction_curve_fn):
            register("auto_auction_curve_capture", auction_curve_fn)
        news_sync_fn = getattr(engine, "run_intraday_news_sync", None)
        if callable(news_sync_fn):
            register("auto_intraday_news_sync_poll", news_sync_fn, args=[self._c.news_engine])
        register("periodic_market_auto_sync_guard", self._periodic_auto_sync_guard)
        register(
            "intraday_tail_t1_signal_archive",
            self._c.intraday_strategy_engine.record_tail_t1_signals,
        )
        register("daily_eod_full_market_lake_sync", self._daily_eod_lake_persist)
        register("daily_ai_report_tn_backfill", self._daily_ai_report_tn_backfill)
        register("daily_security_concepts_sync", self._daily_concepts_sync)
        register(
            "auto_daily_review_push",
            engine.run_daily_review_push,
            override=cfg.get("daily_review_time"),
        )
        register("dynamic_watchlist_refresh", self._refresh_dynamic_watchlists)
        register("intraday_sector_sentiment_timeline_poll", self._intraday_timeline_sampler)
        register("daily_eod_focus_replay_archive", self._daily_eod_focus_replay_archive)
        register("daily_review_post_lhb_sync", self._daily_post_lhb_review_refresh)
        register("daily_evolution_fast_adaptation", self._daily_evolution_fast_loop)
        register("daily_evolution_slow_cycle", self._daily_evolution_slow_loop)
        register("background_lhb_history_hydrator", self._background_lhb_history_hydrator)
        register("daily_options_derivatives_sync", self._daily_options_eod_sync)
        register("background_lake_history_hydrator", self._background_history_hydrator)
        register("global_macro_daily_sync", self._global_macro_scheduled_sync)
        register("global_macro_black_swan_guard", self._global_macro_black_swan_guard)
        if not self.scheduler.running:
            self.scheduler.start()

    async def _daily_directory_job(self) -> None:
        if not trading_calendar.is_trading_day():
            return
        try:
            await self._c.market_sync.sync_security_directory()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"定时同步证券目录失败: {exc}")

    async def _daily_eod_lake_persist(self) -> None:
        if not self._c.settings.auto_sync_enabled or not trading_calendar.is_trading_day():
            return
        try:
            await self._c.auto_sync.run_catchup_cycle(force=False, reason="eod_1535")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"盘后全链路自动入库失败: {exc}")

    async def _periodic_auto_sync_guard(self) -> None:
        if not self._c.settings.auto_sync_enabled or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        try:
            await self._c.auto_sync.run_catchup_cycle(force=False, reason="periodic_30m")
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"周期自动入库巡检异常: {exc}")

    async def _daily_ai_report_tn_backfill(self) -> None:
        if not trading_calendar.is_trading_day():
            return
        try:
            res = await self._c.agent_service.backfill_research_report_returns(limit=200)
            if res.get("updated", 0) > 0:
                logger.info(f"盘后 AI 研报 T+3/5/10 胜率回填完成: {res}")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"盘后 AI 研报 T+N 回填失败: {exc}")

    async def _daily_concepts_sync(self) -> None:
        if not trading_calendar.is_trading_day():
            return
        try:
            await self._c.universe_engine.sync_security_concepts()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"盘后细分题材概念映射同步失败: {exc}")

    async def _refresh_dynamic_watchlists(self) -> None:
        if not self._c.settings.auto_sync_enabled or self._c.settings.env == "test":
            return
        if trading_calendar.is_market_live():
            from app.engines.dynamic_watchlist import refresh_due_groups

            await refresh_due_groups(self._c)

    async def _intraday_timeline_sampler(self) -> None:
        if not self._c.settings.auto_sync_enabled or self._c.settings.env == "test":
            return
        linkage_eng = getattr(self._c, "sector_linkage_engine", None)
        if linkage_eng is None:
            return
        try:
            await linkage_eng.capture_intraday_timeline_frame(force=False)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"盘中板块/情绪时间轴定时采样跳过: {exc}")

    async def _daily_eod_focus_replay_archive(self) -> None:
        if not trading_calendar.is_trading_day():
            return
        replay_eng = getattr(self._c, "sentiment_replay_engine", None)
        if replay_eng is None:
            return
        try:
            await replay_eng.archive_eod_focus_1m_bars()
            await replay_eng.compute_and_persist_stock_genes()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"盘后核心分时归档与股性基因更新失败: {exc}")

    async def _daily_post_lhb_review_refresh(self) -> None:
        if not trading_calendar.is_trading_day():
            return
        replay_eng = getattr(self._c, "sentiment_replay_engine", None)
        if replay_eng is not None:
            try:
                await replay_eng.sync_active_branch_stats(period="近一月")
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"动态活跃营业部胜率同步跳过: {exc}")
        lhb_dyn = getattr(self._c, "lhb_dynamics_engine", None)
        if lhb_dyn is not None:
            try:
                await lhb_dyn.sync_daily_lhb_full()
                await lhb_dyn.rebuild_trajectories_and_profiles()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"龙虎榜全量落湖与五态席位动力学重算跳过: {exc}")
        try:
            await self._c.short_term_engine.get_daily_review(force_refresh=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"龙虎榜完整版复盘快照固化失败: {exc}")
        if replay_eng is not None:
            try:
                await replay_eng.get_post_market_replay()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"盘后分时复盘快照预热跳过: {exc}")

    async def _daily_evolution_fast_loop(self) -> None:
        if not trading_calendar.is_trading_day():
            return
        evo_eng = getattr(self._c, "evolution_engine", None)
        if evo_eng is None:
            return
        try:
            res = await evo_eng.run_fast_adaptation_cycle(actor="scheduler_fast_loop")
            logger.info(
                f"快环自进化完成: 周期={res['regime']['regime']} · 健康分={res['health_score']}"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"快环自进化执行失败: {exc}")

    async def _daily_evolution_slow_loop(self) -> None:
        if not trading_calendar.is_trading_day():
            return
        evo_eng = getattr(self._c, "evolution_engine", None)
        if evo_eng is None:
            return
        try:
            res = await evo_eng.run_slow_evolution_cycle(use_llm=True, actor="scheduler_slow_agent")
            logger.info(
                f"慢环深度进化完成: 提案={len(res['created_proposals'])} · 漂移席位={res['lhb_drift_count']}"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"慢环深度进化执行失败: {exc}")

    async def _background_lhb_history_hydrator(self) -> None:
        if (
            not self._c.settings.auto_sync_enabled
            or self._c.settings.env == "test"
            or os.environ.get("PYTEST_CURRENT_TEST")
            or trading_calendar.is_market_live()
        ):
            return
        lhb_dyn = getattr(self._c, "lhb_dynamics_engine", None)
        if lhb_dyn is None:
            return
        batch_days = self._batch_size("background_lhb_history_hydrator")
        try:
            await lhb_dyn.hydrate_history_batch(target_days=90, batch_days=batch_days)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"后台龙虎榜历史水合跳过: {exc}")

    async def _daily_options_eod_sync(self) -> None:
        if not trading_calendar.is_trading_day():
            return
        try:
            await self._c.options_engine.sync_daily_options_to_lake(backfill_days=2)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"盘后每日股票期权与中金所机构多空落湖失败: {exc}")

    async def _background_history_hydrator(self) -> None:
        if self._c.settings.auto_sync_enabled and self._c.settings.env != "test":
            batch_sz = self._batch_size("background_lake_history_hydrator")
            await self._c.market_sync.hydrate_lake_batch(batch_size=batch_sz)

    async def _global_macro_scheduled_sync(self) -> None:
        if not self._c.settings.auto_sync_enabled or self._c.settings.env == "test":
            return
        try:
            await self._c.global_macro_engine.sync_data(scope="all")
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"定时同步全球宏观数据湖跳过: {exc}")

    async def _global_macro_black_swan_guard(self) -> None:
        if not self._c.settings.auto_sync_enabled or self._c.settings.env == "test":
            return
        try:
            await self._c.automation_engine.run_global_macro_black_swan_alerts(
                push=True, force=False
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"定时全球宏观黑天鹅巡检跳过: {exc}")

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
