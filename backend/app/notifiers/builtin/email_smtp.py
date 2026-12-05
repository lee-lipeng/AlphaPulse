"""邮箱（SMTP）响应式 HTML 投研简报推送适配器。"""

from __future__ import annotations

import asyncio
import html
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

from app.notifiers.base import BaseNotifier, NotificationPayload


class EmailSMTPNotifier(BaseNotifier):
    """SMTP 邮件推送适配器（适合每日复盘长文与深度研报归档）。"""

    channel_type = "email"
    display_name = "电子邮箱 (SMTP HTML 研报)"
    description = "支持 SSL/TLS SMTP 投递结构化 HTML 投研卡片，适配 QQ/163/企业邮箱/Gmail"
    config_schema = (
        {"key": "smtp_host", "label": "SMTP 服务器", "type": "text", "required": True, "placeholder": "smtp.qq.com"},
        {"key": "smtp_port", "label": "端口", "type": "number", "required": False, "default": 465, "placeholder": "465"},
        {"key": "username", "label": "发件邮箱账号", "type": "text", "required": True, "placeholder": "trader@qq.com"},
        {"key": "password", "label": "SMTP 授权码", "type": "password", "required": True, "secret": True, "placeholder": "应用专用授权码"},
        {"key": "to_addrs", "label": "收件邮箱（逗号分隔）", "type": "text", "required": True, "placeholder": "receiver@example.com"},
    )
    secret_fields = frozenset({"password"})

    def validate_config(self, config: dict[str, Any]) -> None:
        required = ("smtp_host", "username", "password", "to_addrs")
        for key in required:
            if not config.get(key):
                raise ValueError(f"邮箱配置缺少必填项: {key}")

    @staticmethod
    def _render_html(payload: NotificationPayload) -> str:
        color_map = {"up": "#ef4444", "down": "#10b981", "warn": "#f59e0b", "neutral": "#e2e8f0"}
        metric_cards = "".join(
            f"""
            <td style="padding:10px;background:#161d2b;border-radius:6px;border:1px solid #263147;">
              <div style="font-size:12px;color:#94a3b8;">{html.escape(m.label)}</div>
              <div style="font-size:16px;font-weight:700;color:{color_map.get(m.trend, '#e2e8f0')};margin-top:4px;">
                {html.escape(m.value)}
              </div>
            </td>
            """
            for m in payload.metrics
        )
        metrics_html = (
            f'<table width="100%" cellspacing="8" style="margin:12px 0;"><tr>{metric_cards}</tr></table>'
            if metric_cards
            else ""
        )
        body_html = html.escape(payload.markdown_body).replace("\n", "<br/>")
        action_html = (
            f'<p style="margin-top:16px;"><a href="{html.escape(payload.action_url)}" '
            f'style="display:inline-block;padding:10px 18px;background:#3b82f6;color:#fff;'
            f'text-decoration:none;border-radius:6px;font-weight:600;">{html.escape(payload.action_label)}</a></p>'
            if payload.action_url
            else ""
        )
        return f"""
        <html>
          <body style="margin:0;padding:24px;background:#0b0f17;color:#e2e8f0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
            <div style="max-width:680px;margin:0 auto;background:#111827;border:1px solid #1f2937;border-radius:12px;padding:24px;">
              <div style="font-size:12px;color:#60a5fa;font-weight:600;">AlphaPulse · {html.escape(payload.topic)} · {payload.priority.value}</div>
              <h2 style="margin:8px 0 12px;color:#f8fafc;">{html.escape(payload.title)}</h2>
              <p style="color:#cbd5e1;line-height:1.6;">{html.escape(payload.summary)}</p>
              {metrics_html}
              <div style="margin-top:12px;color:#cbd5e1;line-height:1.7;font-size:14px;">{body_html}</div>
              {action_html}
              <hr style="border:none;border-top:1px solid #1f2937;margin:20px 0;"/>
              <div style="font-size:12px;color:#64748b;">{html.escape(payload.disclaimer)}</div>
            </div>
          </body>
        </html>
        """

    def _send_sync(self, config: dict[str, Any], payload: NotificationPayload) -> None:
        host = str(config["smtp_host"]).strip()
        port = int(config.get("smtp_port") or 465)
        use_ssl = bool(config.get("use_ssl", True))
        username = str(config["username"]).strip()
        password = str(config["password"])
        from_addr = str(config.get("from_addr") or username).strip()
        raw_to = config["to_addrs"]
        to_list = [a.strip() for a in (raw_to.split(",") if isinstance(raw_to, str) else raw_to) if a.strip()]

        msg = MIMEMultipart("alternative")
        msg["Subject"] = f"[AlphaPulse {payload.priority.value}] {payload.title}"
        msg["From"] = from_addr
        msg["To"] = ", ".join(to_list)
        msg.attach(MIMEText(self._render_html(payload), "html", "utf-8"))

        if use_ssl:
            with smtplib.SMTP_SSL(host, port, timeout=15) as server:
                server.login(username, password)
                server.sendmail(from_addr, to_list, msg.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.starttls()
                server.login(username, password)
                server.sendmail(from_addr, to_list, msg.as_string())

    async def send(self, config: dict[str, Any], payload: NotificationPayload) -> None:
        self.validate_config(config)
        await asyncio.to_thread(self._send_sync, config, payload)
