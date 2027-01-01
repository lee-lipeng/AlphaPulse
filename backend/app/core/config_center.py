"""四层统一配置中心 · L1 业务规则、单源资产目录与全量调度配置（RuntimeConfigCenter）。

职责边界：
- L0 (`config.py` / `.env`)：静态基础设施（端口、目录、密钥、连接串）；
- L1 (本模块 + SQLite `SystemSetting` 持久化热覆盖)：单源资产目录、全部定时任务调度表、
  统一交易摩擦成本、宏观黑天鹅阈值、排雷红黄灯阈值与运行时并发/TTL Profile；
- L2 (`policy_registry.py`)：受控自进化量化策略域参数；
- L3 (前端 `settings` Store)：终端外观与个人工作台偏好。
"""

from __future__ import annotations

import asyncio
import json
import re
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select

from app.storage.db import DatabaseManager
from app.storage.models import SystemSetting

RUNTIME_CONFIG_SETTING_KEY = "runtime_config_overrides_v1"


class EtfCatalogItem(BaseModel):
    """宽基/风格 ETF 单源目录条目。"""

    symbol: str
    name: str
    index_name: str
    category: str = "broad"
    national_core: bool = False
    twenty_pct_limit: bool = False


class SchedulerJobConfig(BaseModel):
    """单个后台定时任务的可配置描述。"""

    enabled: bool = True
    trigger: str = "cron"  # "cron" | "interval"
    cron_expr: str | None = None  # 例如 "08:35" / "09:19:50" / "07:20,16:20"
    interval_seconds: int | None = Field(default=None, ge=1)
    batch_size: int | None = Field(default=None, ge=1)
    description: str = ""


class TradingCostConfig(BaseModel):
    """全站统一 A 股交易摩擦成本（同时服务于回测引擎与选股验证，消除口径分叉）。"""

    commission_rate: float = Field(default=0.00025, ge=0.0, le=0.003, description="双向佣金率（默认万2.5）")
    min_commission_yuan: float = Field(default=5.0, ge=0.0, le=20.0, description="单笔最低佣金(元)")
    stamp_tax_rate: float = Field(default=0.0005, ge=0.0, le=0.003, description="卖出印花税（股票万5，ETF免征）")
    default_slippage_bps: float = Field(default=10.0, ge=0.0, le=100.0, description="默认单边滑点(bps)")


class BlackSwanThresholdsConfig(BaseModel):
    """全球宏观 9 大黑天鹅预警统一阈值（消除 global_macro 与 automation 双份硬编码）。"""

    hy_oas_pct: float = Field(default=5.0, ge=3.0, le=12.0)
    hy_oas_jump_bp: float = Field(default=45.0, ge=15.0, le=200.0)
    sahm_rule_pp: float = Field(default=0.50, ge=0.30, le=1.50)
    real_10y_tips_pct: float = Field(default=2.40, ge=1.0, le=5.0)
    real_10y_tips_jump_bp: float = Field(default=28.0, ge=10.0, le=100.0)
    net_liquidity_drain_b: float = Field(default=-250.0, ge=-1000.0, le=-50.0)
    vix_warn: float = Field(default=28.0, ge=18.0, le=50.0)
    vix_danger: float = Field(default=35.0, ge=25.0, le=80.0)
    cnh_jump_pct: float = Field(default=0.80, ge=0.30, le=3.0)
    yen_carry_warn: float = Field(default=75.0, ge=50.0, le=95.0)
    yen_carry_danger: float = Field(default=85.0, ge=60.0, le=99.0)
    fedwatch_shift_bp: float = Field(default=25.0, ge=10.0, le=100.0)
    open_rai_extreme_abs: float = Field(default=1.5, ge=0.8, le=3.5)


class RiskRadarThresholdsConfig(BaseModel):
    """结构性排雷红黄灯与默认仓位参数。"""

    default_portfolio_capital: float = Field(default=500_000.0, ge=10_000.0, le=1e9)
    unlock_30d_red_pct: float = Field(default=10.0, ge=2.0, le=40.0)
    unlock_90d_warn_pct: float = Field(default=5.0, ge=1.0, le=30.0)
    pledge_red_pct: float = Field(default=65.0, ge=30.0, le=95.0)
    pledge_warn_pct: float = Field(default=50.0, ge=20.0, le=85.0)
    goodwill_warn_pct: float = Field(default=30.0, ge=10.0, le=80.0)


class RuntimeProfilesConfig(BaseModel):
    """运行时并发配额、缓存容量与超时统一档位。"""

    cache_ttl_seconds: dict[str, float] = Field(default_factory=dict, max_length=128)

    @field_validator("cache_ttl_seconds")
    @classmethod
    def check_ttl(cls, values: dict[str, float]) -> dict[str, float]:
        if any(not key.strip() or not 0.1 <= ttl <= 86400 for key, ttl in values.items()):
            raise ValueError("缓存前缀不能为空，有效期须在 0.1 秒至 1 天之间")
        return values

    cache_max_items: int = Field(default=10_000, ge=500, le=100_000)
    cache_max_memory_mb: int = Field(default=256, ge=32, le=2048)
    duckdb_read_workers: int = Field(default=4, ge=1, le=12)
    ws_max_union_symbols: int = Field(default=400, ge=50, le=2000)
    sse_heartbeat_seconds: float = Field(default=15.0, ge=5.0, le=60.0)
    alert_quote_max_age_seconds: int = Field(default=45, ge=10, le=300)
    llm_reasoning_timeout_seconds: float = Field(default=75.0, ge=15.0, le=180.0)
    llm_standard_timeout_seconds: float = Field(default=35.0, ge=10.0, le=120.0)
    max_concurrent_network_io: int = Field(default=12, ge=2, le=48)


def _default_broad_etf_catalog() -> list[EtfCatalogItem]:
    """全站唯一权威宽基与风格 ETF 目录（取代原先 6 处重复硬编码）。"""
    return [
        EtfCatalogItem(symbol="510300.SH", name="沪深300ETF(华泰)", index_name="沪深300", category="large", national_core=True),
        EtfCatalogItem(symbol="510310.SH", name="沪深300ETF(易方达)", index_name="沪深300", category="large", national_core=True),
        EtfCatalogItem(symbol="159919.SZ", name="沪深300ETF(嘉实)", index_name="沪深300", category="large", national_core=True),
        EtfCatalogItem(symbol="510330.SH", name="沪深300ETF(华夏)", index_name="沪深300", category="large", national_core=True),
        EtfCatalogItem(symbol="510050.SH", name="上证50ETF(华夏)", index_name="上证50", category="large", national_core=True),
        EtfCatalogItem(symbol="510100.SH", name="上证50ETF(易方达)", index_name="上证50", category="large", national_core=True),
        EtfCatalogItem(symbol="510500.SH", name="中证500ETF(南方)", index_name="中证500", category="mid", national_core=True),
        EtfCatalogItem(symbol="510510.SH", name="中证500ETF(广发)", index_name="中证500", category="mid"),
        EtfCatalogItem(symbol="512100.SH", name="中证1000ETF(南方)", index_name="中证1000", category="small", national_core=True),
        EtfCatalogItem(symbol="159845.SZ", name="中证1000ETF(华夏)", index_name="中证1000", category="small"),
        EtfCatalogItem(symbol="560010.SH", name="中证1000ETF(广发)", index_name="中证1000", category="small"),
        EtfCatalogItem(symbol="512050.SH", name="中证A500ETF(华夏)", index_name="中证A500", category="broad"),
        EtfCatalogItem(symbol="159338.SZ", name="中证A500ETF(国泰)", index_name="中证A500", category="broad"),
        EtfCatalogItem(symbol="563300.SH", name="中证2000ETF(华泰)", index_name="中证2000", category="micro"),
        EtfCatalogItem(symbol="159915.SZ", name="创业板ETF(易方达)", index_name="创业板指", category="growth", twenty_pct_limit=True),
        EtfCatalogItem(symbol="588000.SH", name="科创50ETF(华夏)", index_name="科创50", category="tech", twenty_pct_limit=True),
        EtfCatalogItem(symbol="588800.SH", name="科创100ETF(华夏)", index_name="科创100", category="tech", twenty_pct_limit=True),
        EtfCatalogItem(symbol="510880.SH", name="红利ETF(华泰)", index_name="上证红利", category="dividend"),
    ]


def default_scheduler_jobs() -> dict[str, SchedulerJobConfig]:
    """后台定时任务的声明式默认配置（支持线上启停与改频次）。"""
    return {
        "daily_security_directory_sync": SchedulerJobConfig(trigger="cron", cron_expr="08:35", description="沪深北交易所在市证券目录刷新"),
        "auction_capture_0919_trial": SchedulerJobConfig(trigger="cron", cron_expr="09:19:50", description="集合竞价 09:19 试盘切片定格"),
        "auction_capture_0920_locked": SchedulerJobConfig(trigger="cron", cron_expr="09:20:08", description="集合竞价 09:20 不可撤单定格"),
        "auction_capture_0925_final": SchedulerJobConfig(trigger="cron", cron_expr="09:25:05", description="集合竞价 09:25 最终开盘定格"),
        "auto_personal_tactical_brief_push": SchedulerJobConfig(trigger="cron", cron_expr="08:45", description="盘前个人战术简报推送"),
        "auto_auction_brief_push": SchedulerJobConfig(trigger="cron", cron_expr="09:26", description="集合竞价雷达简报推送"),
        "auto_intraday_alerts_poll": SchedulerJobConfig(trigger="interval", interval_seconds=60, description="盘中综合结构风控巡检"),
        "dynamic_watchlist_refresh": SchedulerJobConfig(trigger="interval", interval_seconds=15, description="交易时段按订阅间隔重算动态自选分组"),
        "auto_watchlist_price_alerts_poll": SchedulerJobConfig(trigger="interval", interval_seconds=15, description="自选股目标价格触达检测"),
        "auto_fast_micro_alerts_poll": SchedulerJobConfig(trigger="interval", interval_seconds=10, description="盘中高频微观防炸/止损预警"),
        "auto_auction_curve_capture": SchedulerJobConfig(trigger="cron", cron_expr="09:15-09:25/10s", description="竞价微结构 10s 曲线采集"),
        "auto_intraday_news_sync_poll": SchedulerJobConfig(trigger="interval", interval_seconds=30, description="四源电报与 S 级催化同步推送"),
        "intraday_sector_sentiment_timeline_poll": SchedulerJobConfig(trigger="interval", interval_seconds=60, description="盘中板块强度与情绪微观采样"),
        "intraday_tail_t1_signal_archive": SchedulerJobConfig(trigger="cron", cron_expr="14:45", description="尾盘 T+1 信号归档"),
        "daily_eod_focus_replay_archive": SchedulerJobConfig(trigger="cron", cron_expr="15:08", description="核心梯队 1m 分时与股性基因落湖"),
        "daily_ai_report_tn_backfill": SchedulerJobConfig(trigger="cron", cron_expr="15:40", description="AI 研报 T+3/5/10 胜率回填"),
        "daily_security_concepts_sync": SchedulerJobConfig(trigger="cron", cron_expr="15:25", description="细分题材概念映射同步"),
        "daily_eod_full_market_lake_sync": SchedulerJobConfig(trigger="cron", cron_expr="15:35", description="全市场数据湖收盘追赶落湖"),
        "auto_daily_review_push": SchedulerJobConfig(trigger="cron", cron_expr="15:35", description="每日收盘复盘简报推送"),
        "daily_evolution_fast_adaptation": SchedulerJobConfig(trigger="cron", cron_expr="15:42", description="快环在线自进化与 Watchdog 巡检"),
        "daily_options_derivatives_sync": SchedulerJobConfig(trigger="cron", cron_expr="16:05", description="期权与中金所机构持仓落湖"),
        "daily_review_post_lhb_sync": SchedulerJobConfig(trigger="cron", cron_expr="18:30", description="龙虎榜全量落湖与五态动力学重算"),
        "daily_evolution_slow_cycle": SchedulerJobConfig(trigger="cron", cron_expr="19:00", description="慢环深度进化与反思演化"),
        "periodic_market_auto_sync_guard": SchedulerJobConfig(trigger="interval", interval_seconds=1800, description="每 30 分钟数据湖追赶巡检"),
        "background_lake_history_hydrator": SchedulerJobConfig(trigger="interval", interval_seconds=120, batch_size=60, description="历史日线静默水合"),
        "background_lhb_history_hydrator": SchedulerJobConfig(trigger="interval", interval_seconds=1200, batch_size=2, description="近 90 日龙虎榜断点水合"),
        "global_macro_daily_sync": SchedulerJobConfig(trigger="cron", cron_expr="07:20,16:20", description="全球宏观双时点增量同步"),
        "global_macro_black_swan_guard": SchedulerJobConfig(trigger="interval", interval_seconds=7200, description="全球宏观黑天鹅预警巡检"),
    }


class RuntimeConfigBundle(BaseModel):
    """L1 运行时业务配置总集（支持局部补丁热更新与持久化）。"""

    broad_etf_catalog: list[EtfCatalogItem] = Field(default_factory=_default_broad_etf_catalog)
    trading_cost: TradingCostConfig = Field(default_factory=TradingCostConfig)
    black_swan: BlackSwanThresholdsConfig = Field(default_factory=BlackSwanThresholdsConfig)
    risk_radar: RiskRadarThresholdsConfig = Field(default_factory=RiskRadarThresholdsConfig)
    runtime_profiles: RuntimeProfilesConfig = Field(default_factory=RuntimeProfilesConfig)
    scheduler_jobs: dict[str, SchedulerJobConfig] = Field(default_factory=default_scheduler_jobs)

    @model_validator(mode="after")
    def validate_schedule(self) -> RuntimeConfigBundle:
        """拒绝调度器无法执行的配置，避免保存成功后悄悄使用默认时刻。"""
        if self.risk_radar.pledge_warn_pct >= self.risk_radar.pledge_red_pct:
            raise ValueError("质押预警阈值必须低于红灯阈值")
        defaults = default_scheduler_jobs()
        clock = r"(?:[01]\d|2[0-3]):[0-5]\d"
        for name, job in self.scheduler_jobs.items():
            default = defaults.get(name)
            if default is None or job.trigger != default.trigger:
                raise ValueError(f"未知任务或不支持的触发方式 {name}")
            if job.trigger == "interval":
                if not job.interval_seconds:
                    raise ValueError(f"{name} 需要有效间隔秒数")
                continue
            expr = job.cron_expr or ""
            if name == "auto_auction_curve_capture":
                parse_auction_window(expr)
            elif name == "global_macro_daily_sync":
                if not all(re.fullmatch(clock, t) for t in expr.split(",")):
                    raise ValueError("全球宏观同步时刻应为逗号分隔的 HH:MM")
            elif not re.fullmatch(clock + (r"(?::[0-5]\d)?" if name.startswith("auction_capture_") else ""), expr):
                raise ValueError(f"{name} 调度时间格式无效")
        return self


def parse_auction_window(expr: str) -> tuple[int, str, str]:
    """解析同一小时内的竞价采样窗口和秒间隔。"""
    match = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)-\1:([0-5]\d)/([1-9]\d?)s", expr)
    if match:
        hour, start, end, seconds = map(int, match.groups())
        if start <= end and seconds <= 59:
            return hour, f"{start}-{end}", f"*/{seconds}"
    raise ValueError("竞价采样窗口应为同小时的 HH:MM-HH:MM/Ns")


def _deep_merge_dict(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge_dict(out[k], v)
        else:
            out[k] = deepcopy(v)
    return out


class RuntimeConfigCenter:
    """L1 统一运行时配置中心：提供零 I/O 同步热读与 SQLite 持久化热更新。"""

    def __init__(self, db: DatabaseManager | None = None) -> None:
        self._db = db
        self._write_lock = asyncio.Lock()
        self._bundle: RuntimeConfigBundle = RuntimeConfigBundle()
        self._overrides: dict[str, Any] = {}

    @property
    def current(self) -> RuntimeConfigBundle:
        return self._bundle

    async def hydrate_from_db(self) -> RuntimeConfigBundle:
        """从 SQLite SystemSetting 恢复用户已保存的 L1 配置覆盖项。"""
        if self._db is None:
            return self._bundle
        try:
            async with self._db.read_session() as sess:
                row = await sess.scalar(
                    select(SystemSetting).where(SystemSetting.key == RUNTIME_CONFIG_SETTING_KEY)
                )
            if row is not None and row.value:
                loaded = json.loads(row.value)
                if isinstance(loaded, dict):
                    merged = _deep_merge_dict(RuntimeConfigBundle().model_dump(), loaded)
                    self._bundle = RuntimeConfigBundle.model_validate(merged)
                    self._overrides = loaded
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"恢复 L1 运行时配置失败，使用默认基线: {exc}")
        return self._bundle

    async def update_overrides(self, patch: dict[str, Any]) -> RuntimeConfigBundle:
        """校验并持久化局部配置覆盖，即时生效。"""
        if not isinstance(patch, dict):
            raise ValueError("配置补丁必须是 JSON 对象")
        async with self._write_lock:
            return await self._persist(_deep_merge_dict(self._overrides, patch))

    async def _persist(self, next_overrides: dict[str, Any]) -> RuntimeConfigBundle:
        """写库成功后才发布新快照，避免并发补丁丢失或失败后内存与磁盘不一致。"""
        merged = _deep_merge_dict(RuntimeConfigBundle().model_dump(), next_overrides)
        validated = RuntimeConfigBundle.model_validate(merged)

        if self._db is not None:
            encoded = json.dumps(next_overrides, ensure_ascii=False)
            now_utc = datetime.now(UTC)
            async with self._db.session() as sess:
                row = await sess.scalar(
                    select(SystemSetting).where(SystemSetting.key == RUNTIME_CONFIG_SETTING_KEY)
                )
                if row is None:
                    sess.add(
                        SystemSetting(
                            key=RUNTIME_CONFIG_SETTING_KEY,
                            value=encoded,
                            updated_at=now_utc,
                        )
                    )
                else:
                    row.value = encoded
                    row.updated_at = now_utc
        self._bundle = validated
        self._overrides = next_overrides
        return self._bundle

    async def reset_to_defaults(self) -> RuntimeConfigBundle:
        """重置 L1 配置为出厂默认值。"""
        async with self._write_lock:
            return await self._persist({})

    def export_view(self) -> dict[str, Any]:
        """导出当前生效配置、用户覆盖项与默认结构。"""
        return {
            "effective": self._bundle.model_dump(),
            "overrides": deepcopy(self._overrides),
            "override_keys": sorted(self._overrides.keys()),
        }


runtime_config_center = RuntimeConfigCenter()
