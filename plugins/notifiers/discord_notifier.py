"""官方通知渠道插件：Discord Webhook Embed 富卡片推送。

支持配置项：
- `webhook_url`: Discord 频道 Webhook URL（必填，须以 `https://` 开头）
- `username`: 可选机器人显示名（默认 `AlphaPulse`）
"""

from __future__ import annotations

from typing import Any

import httpx

from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.notifiers.base import BaseNotifier, NotificationPayload, NotifyPriority

_PRIORITY_COLOR = {
    NotifyPriority.P0: 0xEF4444,
    NotifyPriority.P1: 0xF59E0B,
    NotifyPriority.P2: 0x3B82F6,
    NotifyPriority.P3: 0x64748B,
}


def build_discord_embed_payload(
    payload: NotificationPayload, *, username: str = "AlphaPulse"
) -> dict[str, Any]:
    """构造标准 Discord Webhook Embed JSON 载荷。"""
    desc_parts: list[str] = []
    if payload.summary:
        desc_parts.append(payload.summary)
    if payload.markdown_body:
        desc_parts.append(payload.markdown_body[:3200])
    embed: dict[str, Any] = {
        "title": f"[{payload.priority.value}] {payload.title}"[:250],
        "description": "\n\n".join(desc_parts)[:4000],
        "color": _PRIORITY_COLOR.get(payload.priority, 0x3B82F6),
        "fields": [
            {"name": m.label[:256], "value": m.value[:1024], "inline": True}
            for m in payload.metrics[:12]
        ],
        "footer": {"text": payload.disclaimer[:2048]},
    }
    if payload.action_url:
        embed["url"] = payload.action_url
    return {
        "username": username or "AlphaPulse",
        "embeds": [embed],
    }


class DiscordNotifier(BaseNotifier):
    """Discord Webhook Embed 富卡片推送渠道插件。"""

    channel_type = "discord"
    display_name = "Discord Webhook（插件）"
    description = "将行情预警、早晚简报与每日复盘以富卡片 Embed 推送至 Discord 频道"
    config_schema = (
        {"key": "webhook_url", "label": "Discord Webhook URL", "type": "url", "required": True, "secret": True, "placeholder": "https://discord.com/api/webhooks/..."},
        {"key": "username", "label": "机器人显示名", "type": "text", "required": False, "default": "AlphaPulse", "placeholder": "AlphaPulse"},
    )
    secret_fields = frozenset({"webhook_url"})

    def validate_config(self, config: dict[str, Any]) -> None:
        url = str(config.get("webhook_url") or "").strip()
        if not url.startswith("https://"):
            raise ValueError("Discord webhook_url 须以 https:// 开头")

    async def send(self, config: dict[str, Any], payload: NotificationPayload) -> None:
        self.validate_config(config)
        url = str(config["webhook_url"]).strip()
        username = str(config.get("username") or "AlphaPulse").strip()
        body = build_discord_embed_payload(payload, username=username)
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=body)
            if resp.status_code < 200 or resp.status_code >= 300:
                raise RuntimeError(f"Discord HTTP {resp.status_code}: {resp.text[:200]}")


def register(manager: PluginManager) -> None:
    notifier = DiscordNotifier()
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
