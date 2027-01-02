"""系统健康监控、数据源凭据配置（扶摇 API Key）、插件管理与同步触发接口（/api/v1/system）。"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app import SCHEMA_EPOCH, __version__
from app.api.v1.market import sync_close_snapshot
from app.api.ws import get_ws_hub_stats
from app.container import get_container
from app.core.backup import export_encrypted_backup, restore_encrypted_backup
from app.core.calendar import trading_calendar
from app.core.config_center import RuntimeConfigBundle
from app.core.net_guard import validate_outbound_url
from app.core.plugin_manager import PluginCategory
from app.domains.fields import READ_COLUMNS
from app.operations import QueryRouter
from app.schemas import system as responses
from app.storage.models import ProviderConfig

router = QueryRouter(prefix="/system", tags=["系统与插件治理"])


class ProviderConfigUpdateRequest(BaseModel):
    """更新数据源适配器配置（如保存同花顺扶摇免费 API Key、调整启停状态）。"""

    enabled: bool = True
    priority: int | None = None
    api_key: str | None = None
    base_url: str | None = None


class PluginToggleRequest(BaseModel):
    """动态启用/禁用插件请求体。"""

    enabled: bool


class EncryptedBackupExportRequest(BaseModel):
    """本地隐私数据加密备份导出请求体。"""

    passphrase: str = Field(..., min_length=6, max_length=128, description="用于派生 AES-256-GCM 密钥的备份口令（至少 6 位）")


class EncryptedBackupRestoreRequest(BaseModel):
    """本地加密备份还原请求体。"""

    raw_text: str = Field(..., min_length=20, description=".apbak 加密备份文件内容")
    passphrase: str = Field(..., min_length=6, max_length=128, description="导出时设置的加密口令")
    mode: str = Field(default="merge", pattern="^(merge|replace)$", description="merge=幂等合并 / replace=清空后全量还原")


class SystemHealthResponse(BaseModel):
    schema_epoch: int = SCHEMA_EPOCH
    status: str
    app: str
    version: str
    session: str
    is_trading_day: bool
    is_market_live: bool
    lake_stats: dict[str, int]
    llm_mode: str
    llm_default_model: str | None
    providers: list[dict[str, Any]]


class RuntimeConfigResponse(BaseModel):
    effective: RuntimeConfigBundle
    overrides: dict[str, Any]
    override_keys: list[str]


class RuntimeConfigUpdateResponse(RuntimeConfigResponse):
    ok: bool


@router.get("/health", response_model=SystemHealthResponse)
async def system_health() -> dict[str, Any]:
    """系统综合健康探针（O(1) 非阻塞缓存统计，供 Docker、前端状态栏与 Tauri 探测）。"""
    c = get_container()
    lake_stats = await c.cache.singleflight("lake:stats", lambda: c.lake.run_read_async(c.lake.get_stats_cached))
    return {
        "status": "ok",
        "schema_epoch": SCHEMA_EPOCH,
        "app": c.settings.app_name,
        "version": __version__,
        "session": trading_calendar.get_session().value,
        "is_trading_day": trading_calendar.is_trading_day(),
        "is_market_live": trading_calendar.is_market_live(),
        "lake_stats": lake_stats,
        "llm_mode": c.llm_config_mgr.current.gateway_mode,
        "llm_default_model": c.llm_config_mgr.current.default_model,
        "providers": c.data_router.get_health_snapshot(),
    }


@router.get("/diagnostics", response_model=responses.SystemDiagnosticsResponse, response_model_exclude_unset=True)
async def system_diagnostics() -> dict[str, Any]:
    """系统深度运行诊断：缓存命中率、WS 枢纽指标、定时任务状态、AI 日耗预算与插件异常。"""
    c = get_container()
    lake_stats = await c.cache.singleflight("lake:stats", lambda: c.lake.run_read_async(c.lake.get_stats_cached))
    jobs = []
    if c.scheduler.running:
        stats_map = getattr(c, "scheduler_job_stats", {}) or {}
        for job in c.scheduler.get_jobs():
            st = stats_map.get(job.id) or {}
            cfg = c.runtime_config.current.scheduler_jobs.get(job.id)
            expr = cfg.cron_expr if cfg else None
            # 简报可覆盖默认时刻，竞价也可能沿用默认秒数。单次调度按实际触发时刻展示。
            if expr and "," not in expr and "/" not in expr and job.next_run_time:
                expr = job.next_run_time.strftime("%H:%M:%S" if job.next_run_time.second else "%H:%M")
            jobs.append(
                {
                    "id": job.id,
                    "description": job.name if cfg else "后台定时任务",
                    "interval_seconds": cfg.interval_seconds if cfg and cfg.trigger == "interval" else None,
                    "cron_expr": expr,
                    "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
                    "trigger": str(job.trigger),
                    "last_run_at": st.get("last_run_at"),
                    "last_status": st.get("last_status"),
                    "last_duration_ms": st.get("last_duration_ms"),
                    "last_error": st.get("last_error"),
                    "run_count": int(st.get("run_count") or 0),
                }
            )
    return {
        "status": "ok",
        "version": __version__,
        "session": trading_calendar.get_session().value,
        "today_cn": trading_calendar.today_cn().isoformat(),
        "is_trading_day": trading_calendar.is_trading_day(),
        "cache": c.cache.stats(),
        "websocket_hub": get_ws_hub_stats(),
        "llm_usage": c.llm_gateway.get_usage_stats(),
        "agent_traces": [asdict(span) for span in list(c.agent_runtime.traces)[-40:]],
        "lake_stats": lake_stats,
        "scheduler_running": c.scheduler.running,
        "scheduler_jobs": jobs,
        "plugin_load_errors": c.plugin_manager.get_load_errors(),
    }


@router.post("/shutdown-prepare", response_model=responses.PrepareGracefulShutdownResponse, response_model_exclude_unset=True)
async def prepare_graceful_shutdown() -> dict[str, Any]:
    """供桌面客户端退出前触发的轻量刷盘接口，确保 DuckDB CHECKPOINT 落盘无锁残留。"""
    c = get_container()
    flushed = await c.lake.run_async(c.lake.checkpoint)
    return {"ready": True, "duckdb_checkpoint": flushed}


@router.get("/providers", response_model=responses.ListProvidersResponse, response_model_exclude_unset=True)
async def list_providers() -> dict[str, Any]:
    """获取全部零付费数据源适配器健康状态、凭据脱敏状态与能力矩阵。"""
    c = get_container()
    return {"items": c.data_router.get_health_snapshot(include_key_meta=True)}


@router.put("/providers/{provider_id}", response_model=responses.UpdateProviderConfigResponse, response_model_exclude_unset=True)
async def update_provider_config(
    provider_id: str, req: ProviderConfigUpdateRequest
) -> dict[str, Any]:
    """加密保存数据源配置（如扶摇免费 API Key）并热生效、重置熔断状态。"""
    c = get_container()
    desc = c.plugin_manager.get(PluginCategory.PROVIDER, provider_id)
    if desc is None:
        raise HTTPException(status_code=404, detail=f"未找到数据源适配器: {provider_id}")

    async with c.db.session() as sess:
        row = await sess.scalar(
            select(ProviderConfig).where(ProviderConfig.provider_id == provider_id)
        )
        old_cfg = json.loads(row.config_json or "{}") if row else {}
        if old_cfg.get("api_key"):
            old_cfg["api_key"] = c.cipher.decrypt(str(old_cfg["api_key"]))

        merged_plain = dict(old_cfg)
        if req.api_key is not None:
            stripped_key = req.api_key.strip()
            if stripped_key == "":
                merged_plain.pop("api_key", None)
            elif "*" not in stripped_key:
                merged_plain["api_key"] = stripped_key
        if req.base_url:
            clean_base = validate_outbound_url(
                req.base_url, allow_http=True, allow_local=True, field_name="base_url"
            )
            merged_plain["base_url"] = clean_base

        # 持久化前对敏感 Key 加密
        persisted_cfg = dict(merged_plain)
        if persisted_cfg.get("api_key"):
            persisted_cfg["api_key"] = c.cipher.encrypt(str(persisted_cfg["api_key"]))

        if row is None:
            row = ProviderConfig(
                provider_id=provider_id,
                enabled=req.enabled,
                priority=req.priority if req.priority is not None else desc.instance.priority,
                config_json=json.dumps(persisted_cfg, ensure_ascii=False),
                updated_at=datetime.now(UTC),
            )
            sess.add(row)
        else:
            row.enabled = req.enabled
            if req.priority is not None:
                row.priority = req.priority
            row.config_json = json.dumps(persisted_cfg, ensure_ascii=False)
            row.updated_at = datetime.now(UTC)

    if req.priority is not None:
        desc.instance.priority = req.priority
    c.plugin_manager.set_enabled(PluginCategory.PROVIDER, provider_id, req.enabled)
    # 若显式传入空串清除 Key，同步下发空 api_key 确保内存中的旧 Key 即时失效
    runtime_cfg = dict(merged_plain)
    if req.api_key is not None and req.api_key.strip() == "":
        runtime_cfg["api_key"] = ""
    c.data_router.configure_provider(provider_id, runtime_cfg)
    if provider_id == "fuyao":
        c.fuyao_mcp.configure(api_key=str(merged_plain.get("api_key") or ""))
    return {"saved": True, "providers": c.data_router.get_health_snapshot(include_key_meta=True)}


@router.post("/providers/{provider_id}/reset-breaker", response_model=responses.ResetProviderBreakerResponse, response_model_exclude_unset=True)
async def reset_provider_breaker(provider_id: str) -> dict[str, Any]:
    """手动重置指定数据源熔断器。"""
    c = get_container()
    c.data_router.reset_breaker(provider_id)
    return {"reset": True, "provider_id": provider_id}


@router.get("/plugins", response_model=responses.ListPluginsResponse, response_model_exclude_unset=True)
async def list_plugins() -> dict[str, Any]:
    """返回六大扩展点已注册的全部内置与外部插件清单及加载告警。"""
    c = get_container()
    return {
        "plugins_dir": str(c.settings.plugins_dir),
        "items": c.plugin_manager.list_all(),
        "load_errors": c.plugin_manager.get_load_errors(),
    }


@router.post("/plugins/reload", response_model=responses.ReloadPluginsResponse, response_model_exclude_unset=True)
async def reload_plugins() -> dict[str, Any]:
    """热重载外部插件目录（释放旧连接、恢复持久化配置与启停态，并暴露加载异常）。"""
    c = get_container()
    fallback_roots = (
        (c.settings.bundled_plugins_dir,)
        if c.settings.bundled_plugins_dir is not None
        else ()
    )
    stats = c.plugin_manager.reload_external_plugins(
        c.settings.plugins_dir,
        fallback_roots=fallback_roots,
    )
    old_instances = stats.pop("_old_instances", [])
    for inst in old_instances:
        close_fn = getattr(inst, "close", None)
        if callable(close_fn):
            try:
                res = close_fn()
                if hasattr(res, "__await__"):
                    await res
            except Exception:  # noqa: BLE001
                pass
    await c._restore_provider_configs()
    await c.restore_plugin_states()
    return {
        "reloaded": True,
        **stats,
        "plugins_dir": str(c.settings.plugins_dir),
        "items": c.plugin_manager.list_all(),
    }


@router.patch("/plugins/{category}/{plugin_id}", response_model=responses.TogglePluginResponse, response_model_exclude_unset=True)
async def toggle_plugin(
    category: PluginCategory, plugin_id: str, req: PluginToggleRequest
) -> dict[str, Any]:
    """动态启用或禁用插件并持久化至 SQLite，重启自动保持。"""
    c = get_container()
    ok = c.plugin_manager.set_enabled(category, plugin_id, req.enabled)
    if not ok:
        raise HTTPException(status_code=404, detail="插件不存在")
    await c.persist_plugin_state(category, plugin_id, req.enabled)
    return {"updated": True, "category": category.value, "plugin_id": plugin_id, "enabled": req.enabled}


@router.job(
    "/sync/securities",
    columns=READ_COLUMNS,
    invalidates=["security-search"],
    response_model=responses.TriggerSecuritySyncResponse,
    response_model_exclude_unset=True,
)
async def trigger_security_sync() -> dict[str, Any]:
    """手动触发全市场 A 股证券代码目录同步。"""
    c = get_container()
    try:
        return await c.market_sync.sync_security_directory()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=f"证券目录同步失败: {exc}") from exc


@router.query(
    "/lake-health",
    columns=READ_COLUMNS,
    response_model=responses.GetDataLakeHealthResponse,
    response_model_exclude_unset=True,
)
async def get_data_lake_health() -> dict[str, Any]:
    """获取 DuckDB 本地数据湖全部数据表的行数、覆盖周期、成熟度比例与断档体检报告。"""
    c = get_container()
    return await c.lake.run_read_async(c.lake.get_health_dashboard)


async def _apply_runtime_config(*, reschedule: bool) -> None:
    c = get_container()
    profiles = c.runtime_config.current.runtime_profiles
    c.cache.configure_limits(profiles.cache_max_items, profiles.cache_max_memory_mb)
    c.lake.configure_read_workers(profiles.duckdb_read_workers)
    c.data_router.configure_network_limit(profiles.max_concurrent_network_io)
    if reschedule and c.scheduler.running:
        c.scheduler_registry.configure_and_start(await c.automation_engine.get_config())


@router.get("/runtime-config", response_model=RuntimeConfigResponse)
async def get_runtime_config() -> dict[str, Any]:
    """查询 L1 统一运行时配置中心（单源资产目录、交易摩擦成本、黑天鹅阈值、调度表与并发档位）。"""
    c = get_container()
    return c.runtime_config.export_view()


@router.put("/runtime-config", response_model=RuntimeConfigUpdateResponse)
async def update_runtime_config(patch: dict[str, Any]) -> dict[str, Any]:
    """热更新并持久化 L1 运行时配置补丁（强类型 Pydantic 校验，并按需实时热重排调度器）。"""
    c = get_container()
    try:
        await c.runtime_config.update_overrides(patch)
        await _apply_runtime_config(reschedule="scheduler_jobs" in patch)
        return {"ok": True, **c.runtime_config.export_view()}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"配置校验失败: {exc}") from exc


@router.delete("/runtime-config", response_model=RuntimeConfigUpdateResponse)
async def reset_runtime_config() -> dict[str, Any]:
    """将 L1 运行时配置重置为出厂默认基线。"""
    c = get_container()
    await c.runtime_config.reset_to_defaults()
    await _apply_runtime_config(reschedule=True)
    return {"ok": True, **c.runtime_config.export_view()}


@router.job(
    "/lake-hydrate",
    columns=READ_COLUMNS,
    invalidates=["system-lake-health"],
    response_model=responses.TriggerLakeHydrateResponse,
    response_model_exclude_unset=True,
)
async def trigger_lake_hydrate(batch_size: int = Query(80, ge=10, le=200)) -> dict[str, Any]:
    """分批补齐活跃股历史日线。"""
    c = get_container()
    safe_batch = batch_size
    hydrated = await c.market_sync.hydrate_lake_batch(batch_size=safe_batch)
    health = await c.lake.run_async(c.lake.get_health_dashboard)
    return {
        "ok": True,
        "result": {"hydrated_count": int(hydrated), "batch_size": safe_batch},
        "health": health,
    }


@router.job(
    "/lake-sync-eod",
    columns=READ_COLUMNS,
    invalidates=["system-lake-health", "equity-turnovers"],
    response_model=responses.TriggerLakeSyncEodResponse,
    response_model_exclude_unset=True,
)
async def trigger_lake_sync_eod() -> dict[str, Any]:
    """系统维护同步当日收盘日线和估值快照，返回数据湖健康概览。"""
    c = get_container()
    res = await sync_close_snapshot(c)
    health = await c.lake.run_async(c.lake.get_health_dashboard)
    return {"ok": True, "result": res, "health": health}


@router.post("/backup/export", response_model=responses.ExportLocalEncryptedBackupResponse, response_model_exclude_unset=True)
async def export_local_encrypted_backup(req: EncryptedBackupExportRequest) -> dict[str, Any]:
    """按业务字段清单导出 .apbak 加密备份，排除密钥、会话与后台任务。"""
    c = get_container()
    try:
        return await export_encrypted_backup(c.db, req.passphrase)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/backup/restore", response_model=responses.RestoreLocalEncryptedBackupResponse, response_model_exclude_unset=True)
async def restore_local_encrypted_backup(req: EncryptedBackupRestoreRequest) -> dict[str, Any]:
    """校验口令并还原 .apbak 本地加密备份文件（支持幂等合并或覆盖还原）。"""
    c = get_container()
    try:
        return await restore_encrypted_backup(c.db, req.raw_text, req.passphrase, mode=req.mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
