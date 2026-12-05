"""飞书（Feishu / Lark）富交互卡片推送适配器（P0 首选核心渠道）。

特性：
- 完整支持飞书自定义群机器人 Webhook + HMAC-SHA256 签名安全校验；
- 采用飞书 Card JSON 2.0 富交互卡片：
  - 按告警级别自动匹配色带抬头（P0 红色、P1 橙色、P2 蓝色、P3 灰色）；
  - 双列结构化指标网格，红涨绿跌金融语义色高亮；
  - 支持 Markdown 详情正文、标签徽章、看板一键跳转按钮及合规免责脚注。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from typing import Any

import httpx

from app.notifiers.base import BaseNotifier, NotificationPayload, NotifyPriority

# 按告警级别映射飞书卡片头模板色
_HEADER_TEMPLATE_MAP: dict[NotifyPriority, str] = {
    NotifyPriority.P0: "red",
    NotifyPriority.P1: "orange",
    NotifyPriority.P2: "blue",
    NotifyPriority.P3: "grey",
}

# 按指标涨跌语义映射飞书 Markdown 字体颜色标签
_TREND_COLOR_MAP: dict[str, str] = {
    "up": "red",
    "down": "green",
    "warn": "orange",
    "neutral": "grey",
}


class FeishuNotifier(BaseNotifier):
    """飞书交互卡片推送适配器（首选渠道）。"""

    channel_type = "feishu"
    display_name = "飞书机器人 (Card 2.0 首选)"
    description = "支持飞书群机器人加签校验与高信息密度交互卡片（红涨绿跌指标网格 + 一键跳转）"
    config_schema = (
        {"key": "webhook_url", "label": "Webhook URL", "type": "url", "required": True, "secret": True, "placeholder": "https://open.feishu.cn/open-apis/bot/v2/hook/..."},
        {"key": "secret", "label": "签名密钥 Secret", "type": "password", "required": False, "secret": True, "placeholder": "可选，开启签名校验时填写"},
    )
    secret_fields = frozenset({"webhook_url", "secret"})

    def validate_config(self, config: dict[str, Any]) -> None:
        webhook_url = str(config.get("webhook_url") or "").strip()
        if not webhook_url.startswith("https://"):
            raise ValueError("飞书 webhook_url 必须以 https:// 开头")

    @staticmethod
    def build_signature(secret: str, timestamp: int) -> str:
        """按飞书官方文档计算自定义机器人签名：HMAC-SHA256(key=f'{ts}\\n{secret}', msg=b'')。"""
        string_to_sign = f"{timestamp}\n{secret}"
        digest = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        return base64.b64encode(digest).decode("utf-8")

    def build_card_payload(self, payload: NotificationPayload) -> dict[str, Any]:
        """将通用 NotificationPayload 渲染为飞书 Card JSON 2.0 交互卡片结构。"""
        elements: list[dict[str, Any]] = []

        if payload.summary:
            elements.append(
                {
                    "tag": "markdown",
                    "content": f"**摘要**：{payload.summary}",
                }
            )

        # 双列指标网格：按每行 2 项排布，兼顾移动端与桌面端飞书阅读体验
        if payload.metrics:
            for idx in range(0, len(payload.metrics), 2):
                pair = payload.metrics[idx : idx + 2]
                columns: list[dict[str, Any]] = []
                for item in pair:
                    color = _TREND_COLOR_MAP.get(item.trend, "grey")
                    columns.append(
                        {
                            "tag": "column",
                            "width": "weighted",
                            "weight": 1,
                            "elements": [
                                {
                                    "tag": "markdown",
                                    "content": (
                                        f"<font color='grey'>{item.label}</font>\n"
                                        f"**<font color='{color}'>{item.value}</font>**"
                                    ),
                                }
                            ],
                        }
                    )
                elements.append(
                    {
                        "tag": "column_set",
                        "flex_mode": "bisect",
                        "background_style": "grey",
                        "columns": columns,
                    }
                )

        if payload.markdown_body:
            elements.append({"tag": "hr"})
            elements.append(
                {
                    "tag": "markdown",
                    "content": payload.markdown_body,
                }
            )

        if payload.action_url:
            elements.append(
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": payload.action_label},
                    "type": "primary",
                    "behaviors": [
                        {
                            "type": "open_url",
                            "default_url": payload.action_url,
                        }
                    ],
                }
            )

        time_str = payload.created_at.strftime("%Y-%m-%d %H:%M:%S")
        elements.append({"tag": "hr"})
        elements.append(
            {
                "tag": "markdown",
                "content": (
                    f"<font color='grey'>AlphaPulse · {payload.topic} · {time_str}\n"
                    f"{payload.disclaimer}</font>"
                ),
            }
        )

        tags_objs = [
            {"tag": "text_tag", "text": {"tag": "plain_text", "content": t}, "color": "blue"}
            for t in payload.tags[:3]
        ]

        return {
            "schema": "2.0",
            "config": {"wide_screen_mode": True, "enable_forward": True},
            "header": {
                "template": _HEADER_TEMPLATE_MAP.get(payload.priority, "blue"),
                "title": {
                    "tag": "plain_text",
                    "content": f"[{payload.priority.value}] {payload.title}",
                },
                **({"text_tag_list": tags_objs} if tags_objs else {}),
            },
            "body": {"elements": elements},
        }

    async def send(self, config: dict[str, Any], payload: NotificationPayload) -> None:
        self.validate_config(config)
        webhook_url = str(config["webhook_url"]).strip()
        secret = str(config.get("secret") or "").strip()

        body: dict[str, Any] = {
            "msg_type": "interactive",
            "card": self.build_card_payload(payload),
        }
        if secret:
            ts = int(time.time())
            body["timestamp"] = str(ts)
            body["sign"] = self.build_signature(secret, ts)

        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            resp = await client.post(webhook_url, json=body)
            resp.raise_for_status()
            data = resp.json()
            code = data.get("code", data.get("StatusCode", 0))
            if code != 0:
                raise RuntimeError(f"飞书推送返回错误 code={code}: {data.get('msg') or data}")
