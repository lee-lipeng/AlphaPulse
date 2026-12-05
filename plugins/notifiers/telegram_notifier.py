"""官方通知渠道插件：Telegram Bot API 推送。

支持配置项：
- `bot_token`: 从 @BotFather 获取的 Bot Token（必填）
- `chat_id`: 目标个人 / 群组 / 频道的 Chat ID（必填）
- `api_base`: 可选 API 根地址或自建反代（默认 `https://api.telegram.org`）
"""

from __future__ import annotations

import html
from typing import Any

import httpx

from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.notifiers.base import BaseNotifier, NotificationPayload, NotifyPriority

_PRIORITY_BADGE = {
    NotifyPriority.P0: "🔴 [P0 紧急]",
    NotifyPriority.P1: "🟠 [P1 重要]",
    NotifyPriority.P2: "🔵 [P2 常规]",
    NotifyPriority.P3: "⚪ [P3 汇总]",
}


def format_telegram_html(payload: NotificationPayload) -> str:
    """将统一推送载荷渲染为 Telegram 安全 HTML 文本。"""
    badge = _PRIORITY_BADGE.get(payload.priority, "[通知]")
    lines = [f"<b>{html.escape(badge)} {html.escape(payload.title)}</b>"]
    if payload.summary:
        lines.append(html.escape(payload.summary))
    if payload.metrics:
        lines.append("")
        for m in payload.metrics[:10]:
            lines.append(f"• <b>{html.escape(m.label)}</b>: <code>{html.escape(m.value)}</code>")
    if payload.markdown_body:
        lines.append("")
        lines.append(html.escape(payload.markdown_body[:2500]))
    if payload.action_url:
        lines.append(
            f'\n<a href="{html.escape(payload.action_url, quote=True)}">{html.escape(payload.action_label)}</a>'
        )
    if payload.disclaimer:
        lines.append(f"\n<i>{html.escape(payload.disclaimer)}</i>")
    return "\n".join(lines)[:4000]


class TelegramNotifier(BaseNotifier):
    """Telegram Bot API 推送渠道插件。"""

    channel_type = "telegram"
    display_name = "Telegram 机器人（插件）"
    description = "通过 Telegram Bot API 发送加密预警与复盘消息，支持自定义反代地址"
    config_schema = (
        {"key": "bot_token", "label": "Bot Token", "type": "password", "required": True, "secret": True, "placeholder": "123456:ABC-DEF..."},
        {"key": "chat_id", "label": "Chat ID", "type": "text", "required": True, "placeholder": "个人/群组/频道 ID（如 -1001234567890）"},
        {"key": "api_base", "label": "API 根地址（可选反代）", "type": "url", "required": False, "default": "https://api.telegram.org", "placeholder": "https://api.telegram.org"},
    )
    secret_fields = frozenset({"bot_token"})

    def validate_config(self, config: dict[str, Any]) -> None:
        token = str(config.get("bot_token") or "").strip()
        chat_id = str(config.get("chat_id") or "").strip()
        api_base = str(config.get("api_base") or "https://api.telegram.org").strip()
        if ":" not in token or len(token) < 12:
            raise ValueError("Telegram bot_token 格式无效（应为 123456:ABC...）")
        if not chat_id:
            raise ValueError("Telegram chat_id 不能为空")
        if not api_base.startswith(("http://", "https://")):
            raise ValueError("Telegram api_base 须以 http:// 或 https:// 开头")

    async def send(self, config: dict[str, Any], payload: NotificationPayload) -> None:
        self.validate_config(config)
        token = str(config["bot_token"]).strip()
        chat_id = str(config["chat_id"]).strip()
        api_base = str(config.get("api_base") or "https://api.telegram.org").strip().rstrip("/")
        url = f"{api_base}/bot{token}/sendMessage"
        body = {
            "chat_id": chat_id,
            "text": format_telegram_html(payload),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=body)
            if resp.status_code < 200 or resp.status_code >= 300:
                raise RuntimeError(f"Telegram HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            if isinstance(data, dict) and not data.get("ok", True):
                raise RuntimeError(f"Telegram API 错误: {data.get('description', 'unknown')}")


def register(manager: PluginManager) -> None:
    notifier = TelegramNotifier()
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
