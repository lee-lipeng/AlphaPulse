"""微信生态推送适配器（企业微信群机器人 + 个人微信 PushPlus / Server酱）。

支持三种子模式（通过 config["mode"] 选择）：
- `wecom`：企业微信群机器人 Webhook（Markdown 卡片，红涨绿跌着色）；
- `pushplus`：PushPlus 个人微信服务号推送（HTML/Markdown）；
- `serverchan`：Server酱 Turbo 个人微信推送。
"""

from __future__ import annotations

from typing import Any

import httpx

from app.notifiers.base import BaseNotifier, NotificationPayload


class WeChatNotifier(BaseNotifier):
    """微信 / 企业微信多模式推送适配器。"""

    channel_type = "wechat"
    display_name = "微信推送 (企业微信 / PushPlus / Server酱)"
    description = "支持企业微信群机器人 Markdown 及个人微信服务号推送"
    config_schema = (
        {
            "key": "mode",
            "label": "微信子模式",
            "type": "select",
            "required": True,
            "default": "wecom",
            "options": [
                {"value": "wecom", "label": "企业微信群机器人 (wecom)"},
                {"value": "pushplus", "label": "PushPlus 个人微信 (pushplus)"},
                {"value": "serverchan", "label": "Server酱 Turbo (serverchan)"},
            ],
        },
        {"key": "webhook_url", "label": "企业微信 Webhook URL", "type": "url", "required": False, "secret": True, "when": {"mode": "wecom"}, "placeholder": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..."},
        {"key": "token", "label": "PushPlus / Server酱 Token", "type": "password", "required": False, "secret": True, "when": {"mode": ["pushplus", "serverchan"]}, "placeholder": "填入对应平台 Token / SendKey"},
    )
    secret_fields = frozenset({"webhook_url", "token"})

    def validate_config(self, config: dict[str, Any]) -> None:
        mode = str(config.get("mode") or "wecom").strip().lower()
        if mode == "wecom":
            if not str(config.get("webhook_url") or "").startswith("https://"):
                raise ValueError("企业微信模式需提供以 https:// 开头的 webhook_url")
        elif mode in ("pushplus", "serverchan"):
            if not str(config.get("token") or "").strip():
                raise ValueError(f"{mode} 模式需提供有效的 token / sendkey")
        else:
            raise ValueError(f"不支持的微信推送子模式: {mode}")

    @staticmethod
    def _render_markdown(payload: NotificationPayload, wecom_colors: bool = False) -> str:
        lines = [f"### [{payload.priority.value}] {payload.title}"]
        if payload.summary:
            lines.append(f"> {payload.summary}")
        if payload.metrics:
            lines.append("")
            for m in payload.metrics:
                if wecom_colors:
                    color = "warning" if m.trend in ("up", "warn") else ("info" if m.trend == "down" else "comment")
                    lines.append(f"- {m.label}：<font color=\"{color}\">{m.value}</font>")
                else:
                    lines.append(f"- **{m.label}**：{m.value}")
        if payload.markdown_body:
            lines.extend(["", payload.markdown_body])
        if payload.action_url:
            lines.append(f"\n[{payload.action_label}]({payload.action_url})")
        lines.append(f"\n---\n*{payload.disclaimer}*")
        return "\n".join(lines)

    async def send(self, config: dict[str, Any], payload: NotificationPayload) -> None:
        self.validate_config(config)
        mode = str(config.get("mode") or "wecom").strip().lower()

        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            if mode == "wecom":
                md = self._render_markdown(payload, wecom_colors=True)
                resp = await client.post(
                    str(config["webhook_url"]).strip(),
                    json={"msgtype": "markdown", "markdown": {"content": md}},
                )
                resp.raise_for_status()
                data = resp.json()
                if data.get("errcode", 0) != 0:
                    raise RuntimeError(f"企业微信推送失败: {data}")
            elif mode == "pushplus":
                md = self._render_markdown(payload, wecom_colors=False)
                resp = await client.post(
                    "https://www.pushplus.plus/send",
                    json={
                        "token": str(config["token"]).strip(),
                        "title": f"[{payload.priority.value}] {payload.title}",
                        "content": md,
                        "template": "markdown",
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                if data.get("code") != 200:
                    raise RuntimeError(f"PushPlus 推送失败: {data}")
            elif mode == "serverchan":
                md = self._render_markdown(payload, wecom_colors=False)
                sendkey = str(config["token"]).strip()
                resp = await client.post(
                    f"https://sctapi.ftqq.com/{sendkey}.send",
                    data={
                        "title": f"[{payload.priority.value}] {payload.title}",
                        "desp": md,
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                if data.get("code", 0) != 0:
                    raise RuntimeError(f"Server酱推送失败: {data}")
