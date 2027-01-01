"""第三方社交推送中心接口（/api/v1/notify）：飞书优先、微信、钉钉、邮箱管理与测试。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from app.container import get_container
from app.core.crypto import SecretCipher
from app.core.net_guard import validate_outbound_url
from app.domains import changes
from app.domains.fields import NOTIFICATION_COLUMNS, READ_COLUMNS
from app.notifiers.base import BaseNotifier, MetricItem, NotificationPayload, NotifyPriority
from app.operations import QueryRouter
from app.schemas import notify as responses
from app.storage.models import NotifyChannel, NotifyLog

router = QueryRouter(prefix="/notify", tags=["社交推送中心"])

# 需做前端脱敏掩码展示的基础敏感字段（并与各推送插件声明的 secret_fields 合并）
_SENSITIVE_FIELDS: frozenset[str] = frozenset(
    {"webhook_url", "secret", "token", "password", "bot_token", "device_key", "api_key", "auth_token"}
)
_URL_FIELDS: frozenset[str] = frozenset({"webhook_url", "api_base", "server_url"})


def _collect_secret_fields(notifier: BaseNotifier | None) -> set[str]:
    fields = set(_SENSITIVE_FIELDS)
    if notifier is not None:
        fields.update(notifier.get_secret_fields())
    return fields


def _validate_channel_urls(config: dict[str, Any]) -> None:
    for field in _URL_FIELDS:
        val = str(config.get(field) or "").strip()
        if val:
            validate_outbound_url(val, allow_http=(field != "webhook_url"), allow_local=False, field_name=field)


class NotifyChannelUpsertRequest(BaseModel):
    """新增或更新推送渠道请求体。"""

    name: str = Field(..., min_length=1, max_length=64)
    channel_type: str = Field(..., description="feishu / wechat / dingtalk / email 或外部插件类型")
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    topics: list[str] = Field(default_factory=lambda: ["*"])
    min_priority: NotifyPriority = NotifyPriority.P2


def _mask_channel_config(raw: dict[str, Any], secret_fields: set[str] | None = None) -> dict[str, Any]:
    sensitive = secret_fields or set(_SENSITIVE_FIELDS)
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if k.startswith("has_"):
            continue
        if k in sensitive and isinstance(v, str) and v:
            out[k] = SecretCipher.mask(v)
        else:
            out[k] = v
    return out


@router.query(
    "/types",
    columns=NOTIFICATION_COLUMNS,
    response_model=responses.ListChannelTypesResponse,
    response_model_exclude_unset=True,
)
async def list_channel_types() -> dict[str, Any]:
    """列出当前支持的消息推送渠道及类型。"""
    c = get_container()
    return {"items": c.notifier_dispatcher.list_supported_channel_types()}


@router.get("/channels", response_model=responses.ListChannelsResponse, response_model_exclude_unset=True)
async def list_channels() -> dict[str, Any]:
    """查询全部已配置的推送渠道（敏感字段已脱敏）。"""
    c = get_container()
    async with c.db.read_session() as sess:
        rows = (await sess.execute(select(NotifyChannel).order_by(NotifyChannel.id.asc()))).scalars().all()

    items = []
    for r in rows:
        decrypted = json.loads(c.cipher.decrypt(r.encrypted_config) or "{}") if r.encrypted_config else {}
        notifier = c.notifier_dispatcher.get_notifier(r.channel_type)
        secret_fields = _collect_secret_fields(notifier)
        items.append(
            {
                "id": r.id,
                "name": r.name,
                "channel_type": r.channel_type,
                "enabled": r.enabled,
                "config": _mask_channel_config(decrypted, secret_fields),
                "configured_secrets": sorted(
                    k for k in secret_fields if isinstance(decrypted.get(k), str) and decrypted.get(k)
                ),
                "topics": json.loads(r.topics_json or '["*"]'),
                "min_priority": r.min_priority,
                "updated_at": r.updated_at.isoformat(),
            }
        )
    return {"items": items}


@router.post("/channels", response_model=responses.CreateChannelResponse, response_model_exclude_unset=True)
async def create_channel(req: NotifyChannelUpsertRequest) -> dict[str, Any]:
    """创建新的社交推送渠道并加密落库。"""
    c = get_container()
    notifier = c.notifier_dispatcher.get_notifier(req.channel_type)
    if notifier is None:
        raise HTTPException(status_code=400, detail=f"不支持的推送渠道类型: {req.channel_type}")
    try:
        notifier.validate_config(req.config)
        _validate_channel_urls(req.config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    clean_name = req.name.strip()
    async with c.db.session() as sess:
        exists = await sess.scalar(select(NotifyChannel).where(NotifyChannel.name == clean_name))
        if exists:
            raise HTTPException(status_code=409, detail=f"渠道名称 [{clean_name}] 已存在")
        ch = NotifyChannel(
            name=clean_name,
            channel_type=req.channel_type,
            enabled=req.enabled,
            encrypted_config=c.notifier_dispatcher.encrypt_config(req.config),
            topics_json=json.dumps(req.topics, ensure_ascii=False),
            min_priority=req.min_priority.value,
            updated_at=datetime.now(UTC),
        )
        sess.add(ch)
        await sess.flush()
        return {"id": ch.id, "name": ch.name, "channel_type": ch.channel_type}


@router.put("/channels/{channel_id}", response_model=responses.UpdateChannelResponse, response_model_exclude_unset=True)
async def update_channel(channel_id: int, req: NotifyChannelUpsertRequest) -> dict[str, Any]:
    """更新推送渠道（若敏感字段留空，则自动保留既有密文值）。"""
    c = get_container()
    notifier = c.notifier_dispatcher.get_notifier(req.channel_type)
    if notifier is None:
        raise HTTPException(status_code=400, detail=f"不支持的推送渠道类型: {req.channel_type}")

    secret_fields = _collect_secret_fields(notifier)
    clean_name = req.name.strip()
    async with c.db.session() as sess:
        ch = await sess.scalar(select(NotifyChannel).where(NotifyChannel.id == channel_id))
        if ch is None:
            raise HTTPException(status_code=404, detail="推送渠道不存在")

        dup = await sess.scalar(
            select(NotifyChannel).where(
                NotifyChannel.name == clean_name, NotifyChannel.id != channel_id
            )
        )
        if dup is not None:
            raise HTTPException(status_code=409, detail=f"渠道名称 [{clean_name}] 已存在")

        old_cfg = json.loads(c.cipher.decrypt(ch.encrypted_config) or "{}") if ch.encrypted_config else {}
        merged = {k: v for k, v in old_cfg.items() if not k.startswith("has_")}
        for k, v in req.config.items():
            if k.startswith("has_"):
                continue
            if k in secret_fields and (
                v is None
                or v == ""
                or "*" in str(v)
                or str(v) == SecretCipher.mask(str(old_cfg.get(k, "")))
            ):
                continue
            merged[k] = v

        try:
            notifier.validate_config(merged)
            _validate_channel_urls(merged)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        ch.name = clean_name
        ch.channel_type = req.channel_type
        ch.enabled = req.enabled
        ch.encrypted_config = c.notifier_dispatcher.encrypt_config(merged)
        ch.topics_json = json.dumps(req.topics, ensure_ascii=False)
        ch.min_priority = req.min_priority.value
        ch.updated_at = datetime.now(UTC)
        return {"updated": True, "id": ch.id}


@router.delete("/channels/{channel_id}", response_model=responses.DeleteChannelResponse, response_model_exclude_unset=True)
async def delete_channel(channel_id: int) -> dict[str, Any]:
    """删除推送渠道。"""
    c = get_container()
    async with c.db.session() as sess:
        res = await sess.execute(delete(NotifyChannel).where(NotifyChannel.id == channel_id))
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail="推送渠道不存在")
    return {"deleted": True, "id": channel_id}


@router.post("/channels/{channel_id}/test", response_model=responses.TestChannelResponse, response_model_exclude_unset=True)
async def test_channel(channel_id: int) -> dict[str, Any]:
    """向指定渠道发送一条高颜值示例金融卡片消息，即时验证连通性与排版效果。"""
    c = get_container()
    async with c.db.read_session() as sess:
        ch = await sess.scalar(select(NotifyChannel).where(NotifyChannel.id == channel_id))
    if ch is None:
        raise HTTPException(status_code=404, detail="推送渠道不存在")

    sample_payload = NotificationPayload(
        topic="system.test",
        priority=NotifyPriority.P1,
        title="AlphaPulse 推送通道连通性测试",
        summary="飞书 / 微信 / 钉钉 / 邮箱多渠道推送中心已就绪，支持盘中异动、集合竞价与每日 AI 复盘卡片。",
        metrics=[
            MetricItem(label="上证指数 (示例)", value="+0.86%", trend="up"),
            MetricItem(label="沪深300ETF 净申购", value="+18.4 亿", trend="up"),
            MetricItem(label="市场情绪温度", value="68 / 发酵期", trend="warn"),
            MetricItem(label="数据源路由", value="全免费双轨正常", trend="neutral"),
        ],
        markdown_body="**测试说明**：若您看到此条格式化卡片，说明该渠道签名、网络与模板渲染均配置成功。",
        tags=["测试消息", "AlphaPulse"],
        action_url=c.settings.web_base_url,
    )
    result = await c.notifier_dispatcher.send_to_channel(
        ch, sample_payload, bypass_cooldown=True, max_retries=1
    )
    if result["status"] != "success":
        raise HTTPException(status_code=502, detail=f"测试推送失败: {result['error']}")
    return result


def _parse_notify_log_detail(raw: str | None) -> dict[str, Any]:
    """安全解析推送日志中归档的完整告警结构化详情，兼容旧记录空值。"""
    parsed: dict[str, Any] = {}
    if raw:
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                parsed = obj
        except json.JSONDecodeError:
            parsed = {}
    metrics = parsed.get("metrics")
    tags = parsed.get("tags")
    return {
        "summary": str(parsed.get("summary") or ""),
        "markdown_body": str(parsed.get("markdown_body") or ""),
        "metrics": metrics if isinstance(metrics, list) else [],
        "tags": tags if isinstance(tags, list) else [],
        "action_url": str(parsed.get("action_url") or ""),
        "action_label": str(parsed.get("action_label") or ""),
    }


@router.query(
    "/logs",
    columns=NOTIFICATION_COLUMNS,
    response_model=responses.ListNotifyLogsResponse,
    response_model_exclude_unset=True,
)
async def list_notify_logs(
    limit: int = Query(50, ge=1, le=200),
    page: int = Query(1, ge=1, le=1000000),
    page_size: int | None = Query(None, ge=1, le=200),
) -> dict[str, Any]:
    """查询最近推送审计日志（含归档的完整告警正文与结构化指标）。"""
    c = get_container()
    async with c.db.read_session() as sess:
        size = page_size or limit
        total = await sess.scalar(select(func.count()).select_from(NotifyLog)) or 0
        rows = (await sess.scalars(
            select(NotifyLog).order_by(NotifyLog.id.desc()).offset((page - 1) * size).limit(size)
        )).all()
    items: list[dict[str, Any]] = []
    for r in rows:
        detail = _parse_notify_log_detail(getattr(r, "detail_json", ""))
        items.append(
            {
                "id": r.id,
                "channel_name": r.channel_name,
                "channel_type": r.channel_type,
                "topic": r.topic,
                "priority": r.priority,
                "title": r.title,
                "status": r.status,
                "error_message": r.error_message,
                "created_at": r.created_at.isoformat(),
                **detail,
            }
        )
    return {
        "pagination": {"page": page, "page_size": size, "total": total, "has_more": page * size < total},
        "items": items,
    }


_HHMM_PATTERN = r"^(?:[01]\d|2[0-3]):[0-5]\d$"
_AUTOMATION_TIME_JOBS: tuple[tuple[str, str], ...] = (
    ("auction_brief_time", "auto_auction_brief_push"),
    ("personal_brief_time", "auto_personal_tactical_brief_push"),
    ("daily_review_time", "auto_daily_review_push"),
)


class AutomationConfigPatch(BaseModel):
    """定时自动推送与预警规则配置更新。"""

    auction_brief_enabled: bool | None = None
    auction_brief_time: str | None = Field(default=None, pattern=_HHMM_PATTERN)
    personal_brief_enabled: bool | None = None
    personal_brief_time: str | None = Field(default=None, pattern=_HHMM_PATTERN)
    intraday_alert_enabled: bool | None = None
    intervention_threshold: float | None = Field(default=None, ge=40.0, le=95.0)
    daily_review_enabled: bool | None = None
    daily_review_time: str | None = Field(default=None, pattern=_HHMM_PATTERN)
    macro_black_swan_enabled: bool | None = None


class AlertRuleUpsertRequest(BaseModel):
    """新增或更新复合结构/衍生品预警规则请求体。"""

    rule_type: str = Field(..., min_length=2, max_length=64)
    symbol: str = Field(default="*", max_length=24)
    threshold: float = Field(default=0.0)
    enabled: bool = True
    cooldown_minutes: int = Field(default=30, ge=1, le=1440)
    note: str = Field(default="", max_length=600)


@router.query(
    "/automation",
    columns=NOTIFICATION_COLUMNS,
    response_model=responses.GetAutomationStatusResponse,
    response_model_exclude_unset=True,
)
async def get_automation_status() -> dict[str, Any]:
    """获取定时自动推送任务状态、开关配置与当前生效的自选股价格预警列表。"""
    return await get_container().automation_engine.get_status()


@router.put("/automation", response_model=responses.UpdateAutomationConfigResponse, response_model_exclude_unset=True)
async def update_automation_config(req: AutomationConfigPatch) -> dict[str, Any]:
    """保存定时推送任务开关、执行时刻与护盘监测预警阈值。"""
    c = get_container()
    patch = req.model_dump(exclude_none=True)
    cfg = await c.automation_engine.save_config(patch)
    sched = getattr(c, "scheduler", None)
    if sched is not None:
        for time_key, job_id in _AUTOMATION_TIME_JOBS:
            if time_key in patch and isinstance(cfg.get(time_key), str):
                hh, mm = (int(x) for x in cfg[time_key].split(":", 1))
                if sched.get_job(job_id) is not None:
                    sched.reschedule_job(job_id, trigger="cron", hour=hh, minute=mm)
    return {"saved": True, "config": cfg}


@router.query(
    "/alert-rules",
    columns=READ_COLUMNS,
    response_model=responses.ListAlertRulesResponse,
    response_model_exclude_unset=True,
)
async def list_alert_rules() -> dict[str, Any]:
    """查询全部复合结构与衍生品预警规则（含 10 类全局内置规则与自定义标的规则）。"""
    items = await get_container().automation_engine.list_alert_rules()
    return {"items": items, "count": len(items)}


@router.command(
    "/alert-rules",
    method="POST",
    preview=changes.alert_rule,
    invalidates=["notify-alert-rules", "notify-automation"],
    response_model=responses.UpsertAlertRuleResponse,
    response_model_exclude_unset=True,
)
async def upsert_alert_rule(req: AlertRuleUpsertRequest) -> dict[str, Any]:
    """保存/修改/启停复合结构预警规则阈值与冷却期。"""
    try:
        item = await get_container().automation_engine.upsert_alert_rule(**req.model_dump(exclude_unset=True))
        return {"saved": True, "rule": item}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/alert-rules/{rule_id}", response_model=responses.DeleteAlertRuleResponse, response_model_exclude_unset=True)
async def delete_alert_rule(rule_id: int) -> dict[str, Any]:
    """删除自定义预警规则（内置全局规则自动转为禁用）。"""
    ok = await get_container().automation_engine.delete_alert_rule(rule_id)
    if not ok:
        raise HTTPException(status_code=404, detail="预警规则不存在")
    return {"deleted": True, "id": rule_id}


@router.query(
    "/personal-brief",
    columns=READ_COLUMNS,
    response_model=responses.PreviewPersonalBriefResponse,
    response_model_exclude_unset=True,
)
async def preview_personal_brief() -> dict[str, Any]:
    """实时预览个人专属自选+持仓战术作战简报（不触发外部推送）。"""
    return await get_container().automation_engine.run_personal_brief(push=False, force=True)


@router.post("/automation/trigger/{job_name}", response_model=responses.TriggerAutomationJobResponse, response_model_exclude_unset=True)
async def trigger_automation_job(job_name: str) -> dict[str, Any]:
    """手动立即演练执行指定自动推送/预警任务（auction_brief / personal_brief / intraday_alerts / daily_review）。"""
    eng = get_container().automation_engine
    if job_name == "auction_brief":
        return await eng.run_auction_brief(force=True)
    if job_name == "personal_brief":
        return await eng.run_personal_brief(push=True, force=True)
    if job_name == "intraday_alerts":
        return await eng.run_intraday_alerts(force=True)
    if job_name == "daily_review":
        return await eng.run_daily_review_push(force=True)
    if job_name == "global_macro_black_swan":
        return await eng.run_global_macro_black_swan_alerts(push=True, force=True)
    raise HTTPException(status_code=400, detail=f"未知的自动化任务名: {job_name}")
