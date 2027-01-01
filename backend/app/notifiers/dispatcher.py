"""多渠道推送调度中心（NotifierDispatcher）。

职责：
1. 主题匹配（支持 `*` 与 `prefix.*`）与最低优先级过滤；
2. 冷却去重（Cooldown Deduplication），防止盘中异动刷屏轰炸；
3. 失败指数退避重试（最多 3 次），单渠道异常绝不阻塞其他渠道；
4. 全量发送结果写入 SQLite `notify_logs` 审计表。
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.crypto import SecretCipher
from app.core.event_bus import DomainEvent, EventBus, event_bus
from app.core.plugin_manager import PluginCategory, PluginManager
from app.notifiers.base import (
    PRIORITY_ORDER,
    BaseNotifier,
    NotificationPayload,
    NotifyPriority,
)
from app.storage.db import DatabaseManager
from app.storage.models import NotifyChannel, NotifyLog


class NotifierDispatcher:
    """社交推送统一分发引擎。"""

    @staticmethod
    def _serialize_payload_detail(payload: NotificationPayload) -> dict[str, Any]:
        """提取告警完整结构化详情（供站内 WS 广播与审计日志落库复用）。"""
        return {
            "summary": (payload.summary or "")[:1000],
            "markdown_body": (payload.markdown_body or "")[:8000],
            "metrics": [
                {"label": m.label, "value": m.value, "trend": m.trend}
                for m in (payload.metrics or [])[:12]
            ],
            "tags": [str(t) for t in (payload.tags or [])[:12]],
            "action_url": payload.action_url or "",
            "action_label": payload.action_label or "",
        }

    def __init__(
        self,
        plugin_mgr: PluginManager,
        db: DatabaseManager,
        cipher: SecretCipher,
    ) -> None:
        self._plugin_mgr = plugin_mgr
        self._db = db
        self._cipher = cipher
        self._cooldown_cache: dict[str, float] = {}

    def get_notifier(self, channel_type: str) -> BaseNotifier | None:
        """从插件管理器获取指定类型的推送器实例。"""
        desc = self._plugin_mgr.get(PluginCategory.NOTIFIER, channel_type)
        if desc and desc.enabled and isinstance(desc.instance, BaseNotifier):
            return desc.instance
        return None

    def list_supported_channel_types(self) -> list[dict[str, Any]]:
        """列出全部已注册的推送渠道类型元数据及声明式配置表单 Schema。"""
        items: list[dict[str, Any]] = []
        for desc in self._plugin_mgr.list_by_category(PluginCategory.NOTIFIER, enabled_only=True):
            inst = desc.instance
            if isinstance(inst, BaseNotifier):
                items.append(
                    {
                        "channel_type": inst.channel_type,
                        "display_name": inst.display_name,
                        "description": inst.description,
                        "builtin": desc.builtin,
                        "config_schema": inst.get_config_schema(),
                        "secret_fields": sorted(inst.get_secret_fields()),
                    }
                )
        return items

    def _decrypt_config(self, raw_encrypted: str) -> dict[str, Any]:
        if not raw_encrypted:
            return {}
        plaintext = self._cipher.decrypt(raw_encrypted)
        return json.loads(plaintext)

    def encrypt_config(self, config: dict[str, Any]) -> str:
        """将明文渠道配置字典加密为密文字符串以便落库。"""
        return self._cipher.encrypt(json.dumps(config, ensure_ascii=False))

    def _is_in_cooldown(self, channel_id: int, payload: NotificationPayload) -> bool:
        """检查是否仍处于冷却窗口内（仅检查不提前占位，防止发送失败锁死重试窗口）。"""
        if not payload.dedup_key or payload.cooldown_seconds <= 0:
            return False
        key = f"{channel_id}:{payload.dedup_key}"
        now = time.monotonic()
        until = self._cooldown_cache.get(key, 0.0)
        return now < until

    def _mark_cooldown(self, channel_id: int, payload: NotificationPayload) -> None:
        """发送成功后记录冷却窗口并惰性清理过期键，防止长驻内存无限增长。"""
        if not payload.dedup_key or payload.cooldown_seconds <= 0:
            return
        now = time.monotonic()
        if len(self._cooldown_cache) > 2000:
            expired = [k for k, ts in self._cooldown_cache.items() if ts <= now]
            for k in expired:
                self._cooldown_cache.pop(k, None)
            if len(self._cooldown_cache) > 2000:
                for k in list(self._cooldown_cache.keys())[:500]:
                    self._cooldown_cache.pop(k, None)
        key = f"{channel_id}:{payload.dedup_key}"
        self._cooldown_cache[key] = now + payload.cooldown_seconds

    async def send_to_channel(
        self,
        channel: NotifyChannel,
        payload: NotificationPayload,
        bypass_cooldown: bool = False,
        max_retries: int = 3,
    ) -> dict[str, Any]:
        """向单个已配置渠道发送消息（带指数退避重试与日志落库）。"""
        notifier = self.get_notifier(channel.channel_type)
        if notifier is None:
            err = f"未找到已启用的推送插件: {channel.channel_type}"
            await self._record_log(channel, payload, "failed", err)
            return {"channel_id": channel.id, "status": "failed", "error": err}

        if not bypass_cooldown and self._is_in_cooldown(channel.id, payload):
            await self._record_log(channel, payload, "skipped", "命中冷却去重窗口")
            return {"channel_id": channel.id, "status": "skipped", "error": "冷却去重"}

        config = self._decrypt_config(channel.encrypted_config)
        last_err = ""
        for attempt in range(1, max_retries + 1):
            try:
                await notifier.send(config, payload)
                if not bypass_cooldown:
                    self._mark_cooldown(channel.id, payload)
                await self._record_log(channel, payload, "success", "")
                logger.info(
                    f"推送发送成功 [channel={channel.name}({channel.channel_type}), topic={payload.topic}]"
                )
                return {"channel_id": channel.id, "status": "success", "error": ""}
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"
                if attempt < max_retries:
                    await asyncio.sleep(0.5 * (2 ** (attempt - 1)))

        await self._record_log(channel, payload, "failed", last_err)
        logger.error(
            f"推送发送失败 [channel={channel.name}({channel.channel_type}), err={last_err}]"
        )
        return {"channel_id": channel.id, "status": "failed", "error": last_err}

    async def dispatch(self, payload: NotificationPayload) -> list[dict[str, Any]]:
        """按主题与优先级自动匹配所有已启用渠道并并发分发。"""
        async with self._db.session() as sess:
            rows = (
                await sess.execute(select(NotifyChannel).where(NotifyChannel.enabled.is_(True)))
            ).scalars().all()

        matched: list[NotifyChannel] = []
        payload_rank = PRIORITY_ORDER.get(payload.priority, 2)
        for ch in rows:
            try:
                min_rank = PRIORITY_ORDER.get(NotifyPriority(ch.min_priority), 2)
            except ValueError:
                min_rank = 2
            if payload_rank > min_rank:
                continue
            try:
                topics: list[str] = json.loads(ch.topics_json or '["*"]')
            except json.JSONDecodeError:
                topics = ["*"]
            if any(EventBus._matches(pat, payload.topic) for pat in topics):
                matched.append(ch)

        detail = self._serialize_payload_detail(payload)

        # 同步向站内 EventBus 广播实时告警事件（供 WebSocket 顶栏通知铃铛即时展示与查看全文）
        try:
            await event_bus.publish(
                DomainEvent(
                    topic="alert.triggered",
                    source="notifier_dispatcher",
                    payload={
                        "topic": payload.topic,
                        "priority": payload.priority.value,
                        "title": payload.title,
                        "created_at": payload.created_at.isoformat(),
                        **detail,
                    },
                )
            )
        except Exception:  # noqa: BLE001
            pass

        if not matched:
            # 即使未配置外部社交通道，依然为站内实时提醒落库审计日志，确保告警中心有账可查
            try:
                async with self._db.session() as sess:
                    sess.add(
                        NotifyLog(
                            channel_id=None,
                            channel_name="站内实时提醒",
                            channel_type="in_app",
                            topic=payload.topic,
                            priority=payload.priority.value,
                            title=payload.title[:200],
                            status="success",
                            error_message="",
                            detail_json=json.dumps(detail, ensure_ascii=False),
                        )
                    )
            except Exception:  # noqa: BLE001
                pass
            return []

        return list(
            await asyncio.gather(*(self.send_to_channel(ch, payload) for ch in matched))
        )

    async def _record_log(
        self,
        channel: NotifyChannel,
        payload: NotificationPayload,
        status: str,
        error_message: str,
    ) -> None:
        detail = self._serialize_payload_detail(payload)
        async with self._db.session() as sess:
            sess.add(
                NotifyLog(
                    channel_id=channel.id,
                    channel_name=channel.name,
                    channel_type=channel.channel_type,
                    topic=payload.topic,
                    priority=payload.priority.value,
                    title=payload.title[:200],
                    status=status,
                    error_message=error_message[:1000],
                    detail_json=json.dumps(detail, ensure_ascii=False),
                )
            )
