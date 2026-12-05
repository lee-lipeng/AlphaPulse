"""官方通知渠道插件：iOS Bark 极速弹窗推送。

支持配置项：
- `device_key`: Bark App 中的个人设备 Key（必填）
- `server_url`: 可选自建 Bark 服务端地址（默认 `https://api.day.app`）
- `group`: 可选消息分组名（默认 `AlphaPulse`）
- `sound`: 可选推送铃声名（如 `alarm` / `bell`）
"""

from __future__ import annotations

from typing import Any

import httpx

from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.notifiers.base import BaseNotifier, NotificationPayload, NotifyPriority


def build_bark_payload(
    config: dict[str, Any], payload: NotificationPayload
) -> dict[str, Any]:
    """构造标准 Bark POST JSON 推送载荷（P0 紧急信号自动启用 timeSensitive 时效提醒）。"""
    lines: list[str] = []
    if payload.summary:
        lines.append(payload.summary)
    for m in payload.metrics[:6]:
        lines.append(f"{m.label}: {m.value}")
    if payload.markdown_body and not lines:
        lines.append(payload.markdown_body[:600])

    body_text = "\n".join(lines).strip() or payload.title
    data: dict[str, Any] = {
        "device_key": str(config["device_key"]).strip(),
        "title": f"[{payload.priority.value}] {payload.title}"[:120],
        "body": body_text[:1800],
        "group": str(config.get("group") or "AlphaPulse").strip() or "AlphaPulse",
    }
    if payload.priority == NotifyPriority.P0:
        data["level"] = "timeSensitive"
    sound = str(config.get("sound") or "").strip()
    if sound:
        data["sound"] = sound
    if payload.action_url:
        data["url"] = payload.action_url
    return data


class BarkNotifier(BaseNotifier):
    """iOS Bark 极速推送渠道插件。"""

    channel_type = "bark"
    display_name = "Bark iOS 推送（插件）"
    description = "通过 Bark 服务向 iPhone/iPad 发送低延迟盘中预警弹窗，P0 紧急预警自动启用时效提醒"
    config_schema = (
        {"key": "device_key", "label": "Bark Device Key", "type": "password", "required": True, "secret": True, "placeholder": "从 iOS Bark App 复制设备 Key"},
        {"key": "server_url", "label": "服务地址（可选自建）", "type": "url", "required": False, "default": "https://api.day.app", "placeholder": "https://api.day.app"},
        {"key": "group", "label": "消息分组", "type": "text", "required": False, "default": "AlphaPulse", "placeholder": "AlphaPulse"},
        {"key": "sound", "label": "推送铃声（可选）", "type": "text", "required": False, "placeholder": "如 alarm / bell"},
    )
    secret_fields = frozenset({"device_key"})

    def validate_config(self, config: dict[str, Any]) -> None:
        key = str(config.get("device_key") or "").strip()
        server = str(config.get("server_url") or "https://api.day.app").strip()
        if len(key) < 6:
            raise ValueError("Bark device_key 不能为空且长度需不少于 6 位")
        if not server.startswith(("http://", "https://")):
            raise ValueError("Bark server_url 须以 http:// 或 https:// 开头")

    async def send(self, config: dict[str, Any], payload: NotificationPayload) -> None:
        self.validate_config(config)
        server = str(config.get("server_url") or "https://api.day.app").strip().rstrip("/")
        url = f"{server}/push"
        body = build_bark_payload(config, payload)
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=body)
            if resp.status_code < 200 or resp.status_code >= 300:
                raise RuntimeError(f"Bark HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            if isinstance(data, dict) and data.get("code") not in (None, 200):
                raise RuntimeError(f"Bark API 错误: {data.get('message', 'unknown')}")


def register(manager: PluginManager) -> None:
    notifier = BarkNotifier()
    manager.register(
        PluginDescriptor(
            plugin_id=notifier.channel_type,
            name=notifier.display_name,
            category=PluginCategory.NOTIFIER,
            version="1.0.0",
            builtin=False,
            description=notifier.description,
            author="AlphaPulse",
            instance=notifier,
        )
    )
