"""应用依赖装配容器（AppContainer）。

集中管理微内核生命周期：
- 初始化配置、加密器、SQLite 业务库与 DuckDB 数据湖；
- 注册内置零付费数据源与社交推送适配器，并扫描 `plugins/` 加载用户外部扩展；
- 恢复持久化的数据源凭据（如加密保存的同花顺扶摇免费 Key）；
- 启动 `~/.alphapulse/llm.json` 文件热监听与定时同步任务调度器。
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from loguru import logger
from sqlalchemy import select

from app.ai.agents import MultiAgentResearchService
from app.ai.copilot import CopilotAgentService
from app.ai.gateway import LLMGatewayService
from app.ai.llm_config import LLMConfigManager
from app.ai.macro_ic import GlobalMacroICService
from app.ai.memory import ReflectiveMemoryService
from app.core.calendar import CN_TZ, trading_calendar
from app.core.config import Settings, get_settings
from app.core.crypto import SecretCipher
from app.core.event_bus import EventBus, event_bus
from app.core.http import global_macro_http_pool, patch_mini_racer_thread_safety, shared_http_pool
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.engines.auto_sync import AutoLakeSyncService
from app.engines.automation import AutomationAlertEngine
from app.engines.backtest import PortfolioBacktestEngine
from app.engines.cross_market_fusion import CrossMarketFusionEngine
from app.engines.etf_national import NationalEtfEngine
from app.engines.global_macro import GlobalMacroEngine
from app.engines.intraday_strategy import IntradayStrategyEngine
from app.engines.macro_timing import MacroTimingEngine
from app.engines.market_sync import MarketSyncService
from app.engines.news_catalyst import NewsCatalystEngine
from app.engines.options_derivatives import OptionsDerivativesEngine
from app.engines.portfolio_analytics import PortfolioAnalyticsEngine
from app.engines.risk_radar import RiskRadarEngine
from app.engines.screener import ScreenerEngine
from app.engines.sector_linkage import SectorLinkageEngine
from app.engines.sentiment_replay import SentimentReplayEngine
from app.engines.short_term import ShortTermEngine
from app.engines.technical import TechnicalEngine
from app.engines.trade_advisor import TradeAdvisorEngine
from app.engines.trend_sides import TrendAndSidesEngine
from app.engines.universe import MarketUniverseEngine
from app.mcp.fuyao_client import FuyaoMcpClient
from app.mcp.server import AlphaPulseMcpServer
from app.notifiers.builtin.dingtalk import DingTalkNotifier
from app.notifiers.builtin.email_smtp import EmailSMTPNotifier
from app.notifiers.builtin.feishu import FeishuNotifier
from app.notifiers.builtin.wechat import WeChatNotifier
from app.notifiers.dispatcher import NotifierDispatcher
from app.providers.builtin.akshare_provider import AkShareProvider
from app.providers.builtin.baostock_provider import BaostockProvider
from app.providers.builtin.eastmoney import EastmoneyDirectProvider
from app.providers.builtin.fuyao import FuyaoProvider
from app.providers.builtin.sina import SinaQuoteProvider
from app.providers.builtin.tdx import TdxNativeProvider
from app.providers.builtin.tencent import TencentQuoteProvider
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import ProviderConfig, SystemSetting
from app.tools.builtin import register_builtin_tools
from app.tools.registry import AlphaPulseToolRegistry


class AppContainer:
    """AlphaPulse 全局服务容器。"""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.cipher = SecretCipher(self.settings.master_key_path)
        self.event_bus: EventBus = event_bus
        self.plugin_manager: PluginManager = PluginManager()
        self.cache: MemoryTTLCache = MemoryTTLCache()
        self.db = DatabaseManager(self.settings.sqlite_url)
        self.lake = MarketDataLake(self.settings.duckdb_path, self.settings.parquet_dir)
        self.data_router = DataRouter(self.plugin_manager)
        self.technical_engine = TechnicalEngine(self.plugin_manager)
        self.market_sync = MarketSyncService(self.data_router, self.lake, self.db, self.cache)
        self.llm_config_mgr = LLMConfigManager(self.settings.llm_config_path, self.cipher)
        self.llm_gateway = LLMGatewayService(self.llm_config_mgr)
        self.notifier_dispatcher = NotifierDispatcher(self.plugin_manager, self.db, self.cipher)
        self.fuyao_mcp = FuyaoMcpClient(api_key=self.settings.fuyao_api_key)
        self.universe_engine = MarketUniverseEngine(
            self.data_router,
            self.lake,
            self.db,
            self.market_sync,
            self.cache,
        )
        self.macro_engine = MacroTimingEngine(
            self.data_router,
            self.lake,
            self.cache,
        )
        self.global_macro_engine = GlobalMacroEngine(
            self.lake,
            self.db,
            self.cache,
            self.cipher,
            macro_timing_engine=self.macro_engine,
            settings=self.settings,
        )
        self.macro_ic_service = GlobalMacroICService(
            self.llm_gateway,
            self.global_macro_engine,
            db=self.db,
        )
        self.risk_engine = RiskRadarEngine(
            self.data_router,
            self.lake,
            self.db,
            self.cache,
        )
        self.short_term_engine = ShortTermEngine(
            self.data_router,
            self.lake,
            self.db,
            self.cache,
            self.notifier_dispatcher,
            self.fuyao_mcp,
            universe_engine=self.universe_engine,
            market_sync=self.market_sync,
            macro_engine=self.macro_engine,
            risk_engine=self.risk_engine,
        )
        self.options_engine = OptionsDerivativesEngine(
            self.data_router,
            self.lake,
            self.cache,
            market_sync=self.market_sync,
        )
        self.intraday_strategy_engine = IntradayStrategyEngine(
            self.data_router,
            self.lake,
            self.db,
            self.cache,
            universe_engine=self.universe_engine,
            short_term_engine=self.short_term_engine,
            macro_engine=self.macro_engine,
            risk_engine=self.risk_engine,
            options_engine=self.options_engine,
        )
        self.memory_service = ReflectiveMemoryService(self.db)
        self.trade_advisor = TradeAdvisorEngine(
            db=self.db,
            lake=self.lake,
            cache=self.cache,
            market_sync=self.market_sync,
            technical_engine=self.technical_engine,
            data_router=self.data_router,
            risk_engine=self.risk_engine,
            short_term_engine=self.short_term_engine,
            intraday_engine=self.intraday_strategy_engine,
            options_engine=self.options_engine,
            memory_service=self.memory_service,
        )
        self.trend_sides_engine = TrendAndSidesEngine(
            self.data_router,
            self.lake,
            self.market_sync,
            self.technical_engine,
            self.cache,
            universe_engine=self.universe_engine,
            macro_engine=self.macro_engine,
            risk_engine=self.risk_engine,
        )
        self.national_etf_engine = NationalEtfEngine(
            self.data_router,
            self.lake,
            self.market_sync,
            self.cache,
            db=self.db,
        )
        self.news_engine = NewsCatalystEngine(
            self.data_router,
            self.db,
            self.cache,
            self.fuyao_mcp,
        )
        self.sector_linkage_engine = SectorLinkageEngine(
            self.data_router,
            self.lake,
            self.db,
            self.cache,
            universe_engine=self.universe_engine,
            short_term_engine=self.short_term_engine,
            intraday_strategy_engine=self.intraday_strategy_engine,
        )
        self.sentiment_replay_engine = SentimentReplayEngine(
            self.data_router,
            self.lake,
            self.db,
            self.cache,
            universe_engine=self.universe_engine,
            sector_linkage_engine=self.sector_linkage_engine,
            short_term_engine=self.short_term_engine,
            news_engine=self.news_engine,
            risk_engine=self.risk_engine,
        )
        self.screener_engine = ScreenerEngine(
            self.data_router,
            self.lake,
            self.db,
            self.market_sync,
            self.technical_engine,
            self.plugin_manager,
            self.cache,
            universe_engine=self.universe_engine,
        )
        self.portfolio_analytics = PortfolioAnalyticsEngine(
            self.db,
            self.lake,
            self.risk_engine,
            self.data_router,
        )
        self.backtest_engine = PortfolioBacktestEngine(
            self.lake,
            self.screener_engine,
        )
        async def _fetch_fundamentals_for_agent(sym: str) -> dict[str, Any]:
            from app.tools.facade import query_stock_fundamentals

            return await query_stock_fundamentals(self, sym)

        self.agent_service = MultiAgentResearchService(
            self.llm_gateway,
            self.short_term_engine,
            self.trend_sides_engine,
            self.national_etf_engine,
            self.news_engine,
            self.screener_engine,
            db=self.db,
            router=self.data_router,
            options_engine=self.options_engine,
            plugin_manager=self.plugin_manager,
            lake=self.lake,
            fundamentals_fetcher=_fetch_fundamentals_for_agent,
            memory_service=self.memory_service,
            global_macro_engine=self.global_macro_engine,
        )
        self.automation_engine = AutomationAlertEngine(
            self.data_router,
            self.db,
            self.short_term_engine,
            self.national_etf_engine,
            self.notifier_dispatcher,
            web_base_url=self.settings.web_base_url,
            risk_engine=self.risk_engine,
            macro_engine=self.macro_engine,
            universe_engine=self.universe_engine,
            intraday_engine=self.intraday_strategy_engine,
            options_engine=self.options_engine,
            trade_advisor=self.trade_advisor,
            global_macro_engine=self.global_macro_engine,
        )
        self.fusion_engine = CrossMarketFusionEngine(
            lake=self.lake,
            db=self.db,
            cache=self.cache,
            global_macro_engine=self.global_macro_engine,
            macro_engine=self.macro_engine,
            options_engine=self.options_engine,
            trend_sides_engine=self.trend_sides_engine,
            short_term_engine=self.short_term_engine,
            universe_engine=self.universe_engine,
            risk_engine=self.risk_engine,
            technical_engine=self.technical_engine,
            market_sync=self.market_sync,
        )
        # 延迟注入融合引擎以避免构造顺序循环依赖，同时保持旧单测构造签名 100% 兼容
        self.intraday_strategy_engine._fusion = self.fusion_engine
        self.short_term_engine._fusion = self.fusion_engine
        self.automation_engine._fusion = self.fusion_engine
        self.screener_engine._fusion = self.fusion_engine
        self.tool_registry = AlphaPulseToolRegistry(self)
        register_builtin_tools(self.tool_registry)
        self.copilot_service = CopilotAgentService(
            container=self,
            llm_gateway=self.llm_gateway,
            tool_registry=self.tool_registry,
        )
        self.mcp_server = AlphaPulseMcpServer(self, registry=self.tool_registry)
        self.auto_sync = AutoLakeSyncService(self)
        self._startup_sync_task: asyncio.Task[Any] | None = None
        self.scheduler = AsyncIOScheduler(
            timezone=CN_TZ,
            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 120},
        )
        self._started = False

    async def _run_startup_auto_sync(self) -> None:
        """启动后短暂延迟 3 秒静默追平所有落后行情表，不阻塞首屏响应。"""
        try:
            await asyncio.sleep(3.0)
            await self.auto_sync.run_catchup_cycle(reason="startup")
        except asyncio.CancelledError:
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"启动自动入库自检异常: {exc}")

    async def startup(self) -> None:
        """执行全链路启动初始化。"""
        if self._started:
            return

        patch_mini_racer_thread_safety()
        self.settings.ensure_directories()
        self.lake.initialize()
        await self.db.initialize()
        self._register_builtin_plugins()
        fallback_roots = (
            (self.settings.bundled_plugins_dir,)
            if self.settings.bundled_plugins_dir is not None
            else ()
        )
        ext_count = self.plugin_manager.discover_external_plugins(
            self.settings.plugins_dir,
            fallback_roots=fallback_roots,
        )
        if ext_count > 0:
            logger.info(f"已动态加载 {ext_count} 个外部扩展插件")

        await self._restore_provider_configs()
        await self.restore_plugin_states()
        await self.global_macro_engine.load_network_config()
        self.llm_config_mgr.load()
        self.llm_config_mgr.start_watcher()
        try:
            auto_cfg = await self.automation_engine.get_config()
        except Exception:  # noqa: BLE001
            auto_cfg = None
        self._configure_scheduler(auto_cfg)
        if (
            self.settings.auto_sync_enabled
            and self.settings.env != "test"
            and not os.environ.get("PYTEST_CURRENT_TEST")
        ):
            self._startup_sync_task = asyncio.create_task(self._run_startup_auto_sync())
            self.global_macro_engine.trigger_background_sync_if_needed()
        self._started = True
        logger.info("AlphaPulse 后端微内核启动完成")

    async def shutdown(self) -> None:
        """优雅释放所有后台任务与连接池。"""
        if not self._started:
            return
        if self._startup_sync_task is not None and not self._startup_sync_task.done():
            self._startup_sync_task.cancel()
            try:
                await self._startup_sync_task
            except asyncio.CancelledError:
                pass
            self._startup_sync_task = None
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        backfill_task = getattr(self.national_etf_engine, "_backfill_task", None)
        if backfill_task is not None and not backfill_task.done():
            backfill_task.cancel()
        await self.llm_config_mgr.stop_watcher()
        await self.cache.clear()
        await self.options_engine.close()
        await self.global_macro_engine.close()
        await self.data_router.close_all()
        await global_macro_http_pool.close()
        await shared_http_pool.close()
        await self.db.close()
        self.lake.close()
        self._started = False
        logger.info("AlphaPulse 后端微内核已优雅关闭")

    def _register_builtin_plugins(self) -> None:
        """注册所有内置零付费数据源与社交推送适配器。"""
        providers = [
            FuyaoProvider(
                api_key=self.settings.fuyao_api_key,
                base_url=self.settings.fuyao_base_url,
            ),
            TencentQuoteProvider(),
            TdxNativeProvider(),
            SinaQuoteProvider(),
            EastmoneyDirectProvider(),
            AkShareProvider(),
            BaostockProvider(),
        ]
        for prov in providers:
            self.plugin_manager.register(
                PluginDescriptor(
                    plugin_id=prov.provider_id,
                    name=prov.display_name,
                    category=PluginCategory.PROVIDER,
                    builtin=True,
                    enabled=True,
                    description=prov.description,
                    instance=prov,
                )
            )

        # 按 ADR-005：飞书优先，其次微信、钉钉、邮箱
        notifiers = [
            FeishuNotifier(),
            WeChatNotifier(),
            DingTalkNotifier(),
            EmailSMTPNotifier(),
        ]
        for notif in notifiers:
            self.plugin_manager.register(
                PluginDescriptor(
                    plugin_id=notif.channel_type,
                    name=notif.display_name,
                    category=PluginCategory.NOTIFIER,
                    builtin=True,
                    enabled=True,
                    description=notif.description,
                    instance=notif,
                )
            )

    async def _restore_provider_configs(self) -> None:
        """从 SQLite 恢复用户已保存的加密数据源配置与自定义优先级。"""
        async with self.db.read_session() as sess:
            rows = (await sess.execute(select(ProviderConfig))).scalars().all()
        for row in rows:
            try:
                raw_cfg = json.loads(row.config_json or "{}")
                if raw_cfg.get("api_key"):
                    raw_cfg["api_key"] = self.cipher.decrypt(str(raw_cfg["api_key"]))
                    if row.provider_id == "fuyao":
                        self.fuyao_mcp.configure(api_key=str(raw_cfg["api_key"]))
                desc = self.plugin_manager.get(PluginCategory.PROVIDER, row.provider_id)
                if desc is not None and desc.instance is not None and row.priority is not None:
                    desc.instance.priority = int(row.priority)
                self.data_router.configure_provider(row.provider_id, raw_cfg)
                self.plugin_manager.set_enabled(PluginCategory.PROVIDER, row.provider_id, row.enabled)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"恢复数据源配置失败 [{row.provider_id}]: {exc}")

    async def restore_plugin_states(self) -> None:
        """从 SQLite 恢复全部插件的持久化启停状态。"""
        try:
            async with self.db.read_session() as sess:
                row = await sess.scalar(
                    select(SystemSetting).where(SystemSetting.key == "plugin_enabled_map")
                )
            if row is None or not row.value:
                return
            state_map = json.loads(row.value)
            if not isinstance(state_map, dict):
                return
            for key, enabled in state_map.items():
                if ":" not in str(key):
                    continue
                cat_str, pid = str(key).split(":", 1)
                try:
                    cat = PluginCategory(cat_str)
                except ValueError:
                    continue
                self.plugin_manager.set_enabled(cat, pid, bool(enabled))
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"恢复插件启停状态失败: {exc}")

    async def persist_plugin_state(self, category: PluginCategory, plugin_id: str, enabled: bool) -> None:
        """将单个插件的启停状态持久化至 SQLite SystemSetting。"""
        from datetime import UTC, datetime

        async with self.db.session() as sess:
            row = await sess.scalar(
                select(SystemSetting).where(SystemSetting.key == "plugin_enabled_map")
            )
            state_map: dict[str, bool] = {}
            if row is not None and row.value:
                try:
                    loaded = json.loads(row.value)
                    if isinstance(loaded, dict):
                        state_map = {str(k): bool(v) for k, v in loaded.items()}
                except json.JSONDecodeError:
                    state_map = {}
            state_map[f"{category.value}:{plugin_id}"] = bool(enabled)
            encoded = json.dumps(state_map, ensure_ascii=False)
            if row is None:
                sess.add(
                    SystemSetting(
                        key="plugin_enabled_map",
                        value=encoded,
                        updated_at=datetime.now(UTC),
                    )
                )
            else:
                row.value = encoded
                row.updated_at = datetime.now(UTC)

    @staticmethod
    def _parse_hhmm(raw: Any, default_hour: int, default_minute: int) -> tuple[int, int]:
        s = str(raw or "").strip()
        if len(s) == 5 and s[2] == ":":
            try:
                hh, mm = int(s[:2]), int(s[3:])
                if 0 <= hh <= 23 and 0 <= mm <= 59:
                    return hh, mm
            except ValueError:
                pass
        return default_hour, default_minute

    def _configure_scheduler(self, automation_cfg: dict[str, Any] | None = None) -> None:
        """配置交易日历感知的定时同步任务（盘前证券目录刷新与可配时刻自动推送）。"""
        cfg = automation_cfg or {}
        pb_h, pb_m = self._parse_hhmm(cfg.get("personal_brief_time"), 8, 45)
        ab_h, ab_m = self._parse_hhmm(cfg.get("auction_brief_time"), 9, 26)
        dr_h, dr_m = self._parse_hhmm(cfg.get("daily_review_time"), 15, 35)
        async def _daily_directory_job() -> None:
            if not trading_calendar.is_trading_day():
                return
            try:
                await self.market_sync.sync_security_directory()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"定时同步证券目录失败: {exc}")

        self.scheduler.add_job(
            _daily_directory_job,
            trigger="cron",
            hour=8,
            minute=35,
            id="daily_security_directory_sync",
            replace_existing=True,
        )
        # FIX-01：交易日集合竞价三时点自动定格（单次全市场快照落 DuckDB auction_ticks，零额外逐票请求）
        self.scheduler.add_job(
            self.automation_engine.run_auction_tick_capture,
            trigger="cron",
            hour=9,
            minute=19,
            second=50,
            args=["0919_trial"],
            id="auction_capture_0919_trial",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.automation_engine.run_auction_tick_capture,
            trigger="cron",
            hour=9,
            minute=20,
            second=8,
            args=["0920_locked"],
            id="auction_capture_0920_locked",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.automation_engine.run_auction_tick_capture,
            trigger="cron",
            hour=9,
            minute=25,
            second=5,
            args=["0925_final"],
            id="auction_capture_0925_final",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.automation_engine.run_personal_brief,
            trigger="cron",
            hour=pb_h,
            minute=pb_m,
            kwargs={"push": True, "force": False},
            id="auto_personal_tactical_brief_push",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.automation_engine.run_auction_brief,
            trigger="cron",
            hour=ab_h,
            minute=ab_m,
            id="auto_auction_brief_push",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.automation_engine.run_intraday_alerts,
            trigger="interval",
            seconds=60,
            kwargs={"include_price_alerts": False},
            id="auto_intraday_alerts_poll",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.automation_engine.run_watchlist_price_alerts,
            trigger="interval",
            seconds=15,
            id="auto_watchlist_price_alerts_poll",
            replace_existing=True,
        )

        async def _daily_eod_lake_persist() -> None:
            if not self.settings.auto_sync_enabled or not trading_calendar.is_trading_day():
                return
            try:
                await self.auto_sync.run_catchup_cycle(force=False, reason="eod_1535")
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"盘后全链路自动入库失败: {exc}")

        async def _periodic_auto_sync_guard() -> None:
            if not self.settings.auto_sync_enabled or os.environ.get("PYTEST_CURRENT_TEST"):
                return
            try:
                await self.auto_sync.run_catchup_cycle(force=False, reason="periodic_30m")
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"周期自动入库巡检异常: {exc}")

        self.scheduler.add_job(
            _periodic_auto_sync_guard,
            trigger="interval",
            minutes=30,
            id="periodic_market_auto_sync_guard",
            replace_existing=True,
        )

        self.scheduler.add_job(
            self.intraday_strategy_engine.record_tail_t1_signals,
            trigger="cron",
            hour=14,
            minute=45,
            id="intraday_tail_t1_signal_archive",
            replace_existing=True,
        )
        self.scheduler.add_job(
            _daily_eod_lake_persist,
            trigger="cron",
            hour=15,
            minute=35,
            id="daily_eod_full_market_lake_sync",
            replace_existing=True,
        )

        async def _daily_ai_report_tn_backfill() -> None:
            if not trading_calendar.is_trading_day():
                return
            try:
                res = await self.agent_service.backfill_research_report_returns(limit=200)
                if res.get("updated", 0) > 0:
                    logger.info(f"盘后 AI 研报 T+3/5/10 胜率回填完成: {res}")
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"盘后 AI 研报 T+N 回填失败: {exc}")

        self.scheduler.add_job(
            _daily_ai_report_tn_backfill,
            trigger="cron",
            hour=15,
            minute=20,
            id="daily_ai_report_tn_backfill",
            replace_existing=True,
        )
        async def _daily_concepts_sync() -> None:
            if not trading_calendar.is_trading_day():
                return
            try:
                await self.universe_engine.sync_security_concepts()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"盘后细分题材概念映射同步失败: {exc}")

        self.scheduler.add_job(
            _daily_concepts_sync,
            trigger="cron",
            hour=15,
            minute=25,
            id="daily_security_concepts_sync",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.automation_engine.run_daily_review_push,
            trigger="cron",
            hour=dr_h,
            minute=dr_m,
            id="auto_daily_review_push",
            replace_existing=True,
        )

        # 盘中每 60 秒静默采集一次板块强度与情绪微观分时轨（仅在实盘连续交易时段触发，零额外轮询风暴）
        async def _intraday_timeline_sampler() -> None:
            if not self.settings.auto_sync_enabled or self.settings.env == "test":
                return
            linkage_eng = getattr(self, "sector_linkage_engine", None)
            if linkage_eng is None:
                return
            try:
                await linkage_eng.capture_intraday_timeline_frame(force=False)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"盘中板块/情绪时间轴定时采样跳过: {exc}")

        self.scheduler.add_job(
            _intraday_timeline_sampler,
            trigger="interval",
            seconds=60,
            id="intraday_sector_sentiment_timeline_poll",
            replace_existing=True,
        )

        # 盘后 15:08 自动归档当日核心梯队 1m 分时与全市场历史涨停股性基因宽表
        async def _daily_eod_focus_replay_archive() -> None:
            if not trading_calendar.is_trading_day():
                return
            replay_eng = getattr(self, "sentiment_replay_engine", None)
            if replay_eng is None:
                return
            try:
                await replay_eng.archive_eod_focus_1m_bars()
                await replay_eng.compute_and_persist_stock_genes()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"盘后核心分时归档与股性基因更新失败: {exc}")

        self.scheduler.add_job(
            _daily_eod_focus_replay_archive,
            trigger="cron",
            hour=15,
            minute=8,
            id="daily_eod_focus_replay_archive",
            replace_existing=True,
        )

        # 18:30 龙虎榜与盘后公告披露完毕后自动刷新当日完整版复盘快照与活跃营业部胜率库（OPT-21 二次固化）
        async def _daily_post_lhb_review_refresh() -> None:
            if not trading_calendar.is_trading_day():
                return
            replay_eng = getattr(self, "sentiment_replay_engine", None)
            if replay_eng is not None:
                try:
                    await replay_eng.sync_active_branch_stats(period="近一月")
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"18:30 动态活跃营业部胜率同步跳过: {exc}")
            try:
                await self.short_term_engine.get_daily_review(force_refresh=True)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"18:30 龙虎榜完整版复盘快照固化失败: {exc}")
            if replay_eng is not None:
                try:
                    await replay_eng.get_post_market_replay()
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"18:30 盘后分时复盘快照预热跳过: {exc}")

        self.scheduler.add_job(
            _daily_post_lhb_review_refresh,
            trigger="cron",
            hour=18,
            minute=30,
            id="daily_review_post_lhb_sync",
            replace_existing=True,
        )

        async def _daily_options_eod_sync() -> None:
            if not trading_calendar.is_trading_day():
                return
            try:
                await self.options_engine.sync_daily_options_to_lake(backfill_days=2)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"盘后每日股票期权与中金所机构多空落湖失败: {exc}")

        self.scheduler.add_job(
            _daily_options_eod_sync,
            trigger="cron",
            hour=16,
            minute=5,
            id="daily_options_derivatives_sync",
            replace_existing=True,
        )
        # DATA-FIX-02：后台渐进式历史日线水合（每 2 分钟静默补齐 60 只活跃股完整历史日线，扩展数据湖成熟池）
        async def _background_history_hydrator() -> None:
            if self.settings.auto_sync_enabled and self.settings.env != "test":
                await self.market_sync.hydrate_lake_batch(batch_size=60)

        self.scheduler.add_job(
            _background_history_hydrator,
            trigger="interval",
            minutes=2,
            id="background_lake_history_hydrator",
            replace_existing=True,
        )

        # 全球宏观经济每日双时点增量同步（07:20 美股收盘后 + 16:20 亚欧盘中）与每 2 小时黑天鹅巡检
        async def _global_macro_scheduled_sync() -> None:
            if not self.settings.auto_sync_enabled or self.settings.env == "test":
                return
            try:
                await self.global_macro_engine.sync_data(scope="all")
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"定时同步全球宏观数据湖跳过: {exc}")

        async def _global_macro_black_swan_guard() -> None:
            if not self.settings.auto_sync_enabled or self.settings.env == "test":
                return
            try:
                await self.automation_engine.run_global_macro_black_swan_alerts(push=True, force=False)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"定时全球宏观黑天鹅巡检跳过: {exc}")

        self.scheduler.add_job(
            _global_macro_scheduled_sync,
            trigger="cron",
            hour="7,16",
            minute=20,
            id="global_macro_daily_sync",
            replace_existing=True,
        )
        self.scheduler.add_job(
            _global_macro_black_swan_guard,
            trigger="interval",
            hours=2,
            id="global_macro_black_swan_guard",
            replace_existing=True,
        )
        self.scheduler.start()


_container: AppContainer | None = None


def get_container() -> AppContainer:
    """获取全局应用容器实例。"""
    global _container
    if _container is None:
        _container = AppContainer()
    return _container
