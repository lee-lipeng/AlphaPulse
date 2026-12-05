"""钉钉群机器人推送适配器（支持 HMAC-SHA256 加签与 ActionCard）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
import urllib.parse
from typing import Any

import httpx

from app.notifiers.base import BaseNotifier, NotificationPayload


class DingTalkNotifier(BaseNotifier):
    """钉钉群机器人推送适配器。"""

    channel_type = "dingtalk"
    display_name = "钉钉机器人 (加签安全模式)"
    description = "支持钉钉自定义机器人 HMAC-SHA256 签名验证与 ActionCard 富文本消息"
    config_schema = (
        {"key": "webhook_url", "label": "Webhook URL", "type": "url", "required": True, "secret": True, "placeholder": "https://oapi.dingtalk.com/robot/send?access_token=..."},
        {"key": "secret", "label": "加签密钥 Secret", "type": "password", "required": False, "secret": True, "placeholder": "SEC..."},
    )
    secret_fields = frozenset({"webhook_url", "secret"})

    def validate_config(self, config: dict[str, Any]) -> None:
        webhook_url = str(config.get("webhook_url") or "").strip()
        if not webhook_url.startswith("https://"):
            raise ValueError("钉钉 webhook_url 必须以 https:// 开头")

    @staticmethod
    def build_signed_url(webhook_url: str, secret: str) -> str:
        """按钉钉规范生成带 timestamp 与 sign 参数的请求 URL。"""
        if not secret:
            return webhook_url
        ts = str(round(time.time() * 1000))
        string_to_sign = f"{ts}\n{secret}"
        digest = hmac.new(
            secret.encode("utf-8"),
            string_to_sign.encode("utf-8"),
            digestmod=hashlib.sha256,
        ).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(digest))
        sep = "&" if "?" in webhook_url else "?"
        return f"{webhook_url}{sep}timestamp={ts}&sign={sign}"

    async def send(self, config: dict[str, Any], payload: NotificationPayload) -> None:
        self.validate_config(config)
        url = self.build_signed_url(
            str(config["webhook_url"]).strip(),
            str(config.get("secret") or "").strip(),
        )
        lines = [f"### [{payload.priority.value}] {payload.title}"]
        if payload.summary:
            lines.append(f"> {payload.summary}")
        for m in payload.metrics:
            lines.append(f"- **{m.label}**：{m.value}")
        if payload.markdown_body:
            lines.extend(["", payload.markdown_body])
        lines.append(f"\n---\n_{payload.disclaimer}_")
        md_text = "\n".join(lines)

        if payload.action_url:
            body: dict[str, Any] = {
                "msgtype": "actionCard",
                "actionCard": {
                    "title": payload.title,
                    "text": md_text,
                    "singleTitle": payload.action_label,
                    "singleURL": payload.action_url,
                },
            }
        else:
            body = {
                "msgtype": "markdown",
                "markdown": {"title": payload.title, "text": md_text},
            }

        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            resp = await client.post(url, json=body)
            resp.raise_for_status()
            data = resp.json()
            if data.get("errcode", 0) != 0:
                raise RuntimeError(f"钉钉推送失败: {data}")
