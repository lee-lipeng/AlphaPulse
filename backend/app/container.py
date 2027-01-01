"""应用依赖装配容器（AppContainer · Phase 2 瘦身重构版）。

职责聚焦：
- 管理核心基础设施与领域服务装配、插件热发现与优雅启停；
- 全部定时调度编排与任务遥测委托给 `SchedulerRegistry`（消费 L1 `RuntimeConfigCenter`）；
- 通过统一 `EventBus 2.0` 领域事件与显式协作绑定维持模块松耦合。
"""

from __future__ import annotations

import asyncio
import json
import os
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.ai.agents import MultiAgentResearchService
from app.ai.copilot import CopilotAgentService
from app.ai.gateway import LLMGatewayService
from app.ai.llm_config import LLMConfigManager
from app.ai.macro_ic import GlobalMacroICService
from app.ai.memory import ReflectiveMemoryService
from app.ai.runtime import AgentRuntime
from app.core.cache_keys import CacheKeys
from app.core.config import Settings, get_settings
from app.core.config_center import RuntimeConfigCenter
from app.core.crypto import SecretCipher
from app.core.event_bus import EventBus, event_bus
from app.core.events import DomainTopics
from app.core.http import global_macro_http_pool, patch_mini_racer_thread_safety, shared_http_pool
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.core.policy_registry import PolicyRegistry
from app.core.scheduler import SchedulerRegistry, parse_hhmm
from app.engines.auto_sync import AutoLakeSyncService
from app.engines.automation import AutomationAlertEngine
from app.engines.backtest import PortfolioBacktestEngine
from app.engines.cross_market_fusion import CrossMarketFusionEngine
from app.engines.etf_national import NationalEtfEngine
from app.engines.evolution import (
    DecisionPostMortemEngine,
    EvolutionEngine,
    IntradayReplayEvaluator,
    MarketCycleRegimeDetector,
)
from app.engines.evolution.ledger import DecisionLedger
from app.engines.evolution.market_pulse import MarketPulseService
from app.engines.global_macro import GlobalMacroEngine
from app.engines.intraday_strategy import IntradayStrategyEngine
from app.engines.lhb_dynamics import LhbDynamicsEngine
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
from app.providers.builtin.cninfo import CninfoOfficialProvider
from app.providers.builtin.eastmoney import EastmoneyDirectProvider
from app.providers.builtin.exchange_quotes import (
    BseQuoteProvider,
    SseQuoteProvider,
    SzseQuoteProvider,
)
from app.providers.builtin.fuyao import FuyaoProvider
from app.providers.builtin.index_history import CniIndexProvider, CsIndexProvider, SohuIndexProvider
from app.providers.builtin.sina import SinaQuoteProvider
from app.providers.builtin.sina_lhb import SinaLhbProvider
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
        self.plugin_manager: PluginManager = PluginManager(self.settings.trusted_plugin_hashes)
        self.cache: MemoryTTLCache = MemoryTTLCache(
            ttl_provider=lambda: self.runtime_config.current.runtime_profiles.cache_ttl_seconds
        )
        self.db = DatabaseManager(self.settings.sqlite_url)
        self.runtime_config = RuntimeConfigCenter(self.db)
        self.lake = MarketDataLake(self.settings.duckdb_path, self.settings.parquet_dir)
        self.data_router = DataRouter(self.plugin_manager)
        self.technical_engine = TechnicalEngine(self.plugin_manager)
        self.market_sync = MarketSyncService(self.data_router, self.lake, self.db, self.cache)
        self.llm_config_mgr = LLMConfigManager(self.settings.llm_config_path, self.cipher)
        self.llm_gateway = LLMGatewayService(self.llm_config_mgr)
        self.agent_runtime = AgentRuntime(self.llm_gateway, self.runtime_config)
        self.notifier_dispatcher = NotifierDispatcher(self.plugin_manager, self.db, self.cipher)
        self.fuyao_mcp = FuyaoMcpClient(api_key=self.settings.fuyao_api_key)

        # --- 领域量化与投研引擎装配 ---
        self.universe_engine = MarketUniverseEngine(
            self.data_router, self.lake, self.db, self.market_sync, self.cache
        )
        self.macro_engine = MacroTimingEngine(self.data_router, self.lake, self.cache)
        self.global_macro_engine = GlobalMacroEngine(
            self.lake,
            self.db,
            self.cache,
            self.cipher,
            macro_timing_engine=self.macro_engine,
            settings=self.settings,
            runtime_config=self.runtime_config,
        )
        self.macro_ic_service = GlobalMacroICService(
            self.agent_runtime, self.global_macro_engine, db=self.db
        )
        self.risk_engine = RiskRadarEngine(self.data_router, self.lake, self.db, self.cache, runtime_config=self.runtime_config)
        # --- 自进化与龙虎榜动力学底座 ---
        self.decision_ledger = DecisionLedger(self.lake)
        self.policy_registry = PolicyRegistry(self.db, event_bus=self.event_bus, ledger=self.decision_ledger)
        self.lhb_dynamics_engine = LhbDynamicsEngine(
            router=self.data_router,
            lake=self.lake,
            db=self.db,
            cache=self.cache,
            policy_registry=self.policy_registry,
            event_bus=self.event_bus,
        )
        self.market_pulse = MarketPulseService(self.data_router, self.cache, self.policy_registry)
        self.regime_detector = MarketCycleRegimeDetector(self.lake, self.policy_registry, self.market_pulse)
        self.postmortem_engine = DecisionPostMortemEngine(
            db=self.db,
            lake=self.lake,
            policy_registry=self.policy_registry,
            regime_detector=self.regime_detector,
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
            fusion_provider=lambda: self.fusion_engine,
        )
        self.options_engine = OptionsDerivativesEngine(
            self.data_router, self.lake, self.cache, market_sync=self.market_sync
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
            policy_registry=self.policy_registry,
            postmortem_engine=self.postmortem_engine,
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
            policy_registry=self.policy_registry,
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
            fusion_engine=self.fusion_engine,
            policy_registry=self.policy_registry,
            lhb_dynamics_engine=self.lhb_dynamics_engine,
            market_pulse=self.market_pulse,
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
            policy_registry=self.policy_registry,
            lhb_dynamics_engine=self.lhb_dynamics_engine,
            postmortem_engine=self.postmortem_engine,
        )
        self.national_etf_engine = NationalEtfEngine(
            self.data_router, self.lake, self.market_sync, self.cache, db=self.db
        )
        self.news_engine = NewsCatalystEngine(
            self.data_router, self.db, self.cache, self.fuyao_mcp, policy_registry=self.policy_registry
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
            policy_registry=self.policy_registry,
            lhb_dynamics_engine=self.lhb_dynamics_engine,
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
            fusion_engine=self.fusion_engine,
            policy_registry=self.policy_registry,
            runtime_config=self.runtime_config,
        )
        self.portfolio_analytics = PortfolioAnalyticsEngine(
            self.db, self.lake, self.risk_engine, self.data_router
        )
        self.backtest_engine = PortfolioBacktestEngine(self.lake, self.screener_engine)

        async def _fetch_fundamentals_for_agent(sym: str) -> dict[str, Any]:
            from app.tools.facade import query_stock_fundamentals

            return await query_stock_fundamentals(self, sym)

        self.agent_service = MultiAgentResearchService(
            self.agent_runtime,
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
            policy_registry=self.policy_registry,
            lhb_dynamics_engine=self.lhb_dynamics_engine,
            runtime_config=self.runtime_config,
            market_pulse=self.market_pulse,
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
            fusion_engine=self.fusion_engine,
            policy_registry=self.policy_registry,
            runtime_config=self.runtime_config,
        )
        self.replay_evaluator = IntradayReplayEvaluator(
            lake=self.lake,
            db=self.db,
            policy_registry=self.policy_registry,
            backtest_engine=self.backtest_engine,
            runtime_config=self.runtime_config,
        )
        self.evolution_engine = EvolutionEngine(
            db=self.db,
            lake=self.lake,
            policy_registry=self.policy_registry,
            regime_detector=self.regime_detector,
            replay_evaluator=self.replay_evaluator,
            lhb_dynamics=self.lhb_dynamics_engine,
            postmortem_engine=self.postmortem_engine,
            intraday_engine=self.intraday_strategy_engine,
            sentiment_replay_engine=self.sentiment_replay_engine,
            agent_service=self.agent_service,
            llm_gateway=self.agent_runtime,
            event_bus=self.event_bus,
        )
        self._register_domain_event_handlers()

        # --- 工具、AI 副驾驶、MCP 与配置化调度中心 ---
        self.tool_registry = AlphaPulseToolRegistry(self)
        register_builtin_tools(self.tool_registry)
        self.copilot_service = CopilotAgentService(
            container=self,
            llm_gateway=self.agent_runtime,
            tool_registry=self.tool_registry,
        )
        self.mcp_server = AlphaPulseMcpServer(self, registry=self.tool_registry)
        self.auto_sync = AutoLakeSyncService(self)
        self._home_warmup_task: asyncio.Task[None] | None = None
        self._startup_sync_task: asyncio.Task[Any] | None = None
        self.scheduler_registry = SchedulerRegistry(self)
        self.scheduler = self.scheduler_registry.scheduler
        self.scheduler_job_stats = self.scheduler_registry.job_stats
        self._started = False

    def _register_domain_event_handlers(self) -> None:
        """激活 EventBus 2.0 领域事件监听：策略变更与盘后落湖自动驱动下游缓存刷新。"""

        async def _on_policy_changed(ev: Any) -> None:
            try:
                await CacheKeys.invalidate_policy_domains(self.cache)
                logger.info(f"EventBus 响应策略变更 [{ev.topic}]：已刷新相关引擎热缓存")
            except Exception:  # noqa: BLE001
                pass

        async def _on_lake_eod_synced(ev: Any) -> None:
            try:
                await CacheKeys.invalidate_eod_domains(self.cache)
                logger.debug(f"EventBus 响应数据湖同步 [{ev.topic}]：已统一失效衍生缓存")
            except Exception:  # noqa: BLE001
                pass

        self.event_bus.subscribe(DomainTopics.POLICY_ACTIVATED, _on_policy_changed)
        self.event_bus.subscribe(DomainTopics.POLICY_ROLLED_BACK, _on_policy_changed)
        self.event_bus.subscribe(DomainTopics.REGIME_CHANGED, _on_policy_changed)
        self.event_bus.subscribe(DomainTopics.LAKE_EOD_SYNCED, _on_lake_eod_synced)

    async def _warm_home_market(self) -> None:
        """与首屏共用单飞缓存，提前拉取公开行情，不等待私人账户或后台补库。"""
        from app.tools.security_search import query_core_indices

        results = await asyncio.gather(
            query_core_indices(self),
            self.universe_engine.get_market_breadth_distribution(exclude_st=True),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, Exception):
                logger.debug(f"首页行情预热跳过: {result}")

    async def _run_startup_auto_sync(self) -> None:
        """启动后短暂延迟 3 秒静默追平所有落后行情表，不阻塞首屏响应。"""
        try:
            await asyncio.sleep(3.0)
            # 避开首轮全市场批量报价，弱网下也不能无限推迟自动补库。
            if self._home_warmup_task is not None:
                await asyncio.wait({self._home_warmup_task}, timeout=12.0)
            # 海外源首次全量拉取涉及数十个连接，先让首屏行情获取网络和解析资源。
            self.global_macro_engine.trigger_background_sync_if_needed()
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
        await self.db.initialize()
        self.lake.initialize()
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
        profiles = (await self.runtime_config.hydrate_from_db()).runtime_profiles
        self.cache.configure_limits(profiles.cache_max_items, profiles.cache_max_memory_mb)
        self.lake.configure_read_workers(profiles.duckdb_read_workers)
        self.data_router.configure_network_limit(profiles.max_concurrent_network_io)
        await self.policy_registry.hydrate_from_db()
        try:
            await self.regime_detector.detect_and_sync(persist=False)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"启动初始顺指数周期检测跳过: {exc}")
        await self.global_macro_engine.load_network_config()
        self.llm_config_mgr.load()
        self.llm_config_mgr.start_watcher()
        try:
            await self.automation_engine.list_alert_rules()
            auto_cfg = await self.automation_engine.get_config()
        except Exception:  # noqa: BLE001
            auto_cfg = None
        self._configure_scheduler(auto_cfg)
        if (
            self.settings.auto_sync_enabled
            and self.settings.env != "test"
            and not os.environ.get("PYTEST_CURRENT_TEST")
        ):
            self._home_warmup_task = asyncio.create_task(self._warm_home_market())
            self._startup_sync_task = asyncio.create_task(self._run_startup_auto_sync())
        self._started = True
        logger.info("AlphaPulse 后端微内核启动完成")

    async def shutdown(self) -> None:
        """优雅释放所有后台任务与连接池。"""
        if not self._started:
            return
        if self._home_warmup_task is not None:
            self._home_warmup_task.cancel()
            await asyncio.gather(self._home_warmup_task, return_exceptions=True)
            self._home_warmup_task = None
        if self._startup_sync_task is not None and not self._startup_sync_task.done():
            self._startup_sync_task.cancel()
            try:
                await self._startup_sync_task
            except asyncio.CancelledError:
                pass
            self._startup_sync_task = None
        self.scheduler_registry.shutdown()
        await self.national_etf_engine.close()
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
            CninfoOfficialProvider(),
            TencentQuoteProvider(),
            TdxNativeProvider(),
            SinaQuoteProvider(),
            SseQuoteProvider(),
            SzseQuoteProvider(),
            BseQuoteProvider(),
            CniIndexProvider(),
            CsIndexProvider(),
            SohuIndexProvider(),
            BaostockProvider(),
            AkShareProvider(),
            EastmoneyDirectProvider(),
            SinaLhbProvider(),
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

    async def persist_plugin_state(
        self, category: PluginCategory, plugin_id: str, enabled: bool
    ) -> None:
        """将单个插件的启停状态持久化至 SQLite SystemSetting。"""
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
        return parse_hhmm(raw, default_hour, default_minute)

    def _configure_scheduler(self, automation_cfg: dict[str, Any] | None = None) -> None:
        """委托配置化调度注册中心注册并启动全量定时任务（兼容测试桩直接调用）。"""
        reg = getattr(self, "scheduler_registry", None)
        if reg is None:
            reg = SchedulerRegistry(self)
            if getattr(self, "scheduler", None) is not None:
                reg.scheduler = self.scheduler
        reg.configure_and_start(automation_cfg)


_container: AppContainer | None = None
operation_context: ContextVar[AppContainer | None] = ContextVar("operation_context", default=None)


def get_container() -> AppContainer:
    """获取全局应用容器实例。"""
    global _container
    if (bound := operation_context.get()) is not None:
        return bound
    if _container is None:
        _container = AppContainer()
    return _container
