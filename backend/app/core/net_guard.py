"""出站 URL 安全校验（SSRF 基础防护）。

针对用户可配置的外部 Webhook、数据源基址与本地网关探测地址：
- 阻断非 http/https 协议与云主机元数据/链路本地保留地址（如 169.254.169.254）；
- 默认禁止推送 Webhook 指向本机环回或私有内网地址，仅在显式 `allow_local=True`（如本地 Magpie/Ollama）时放行。
"""

from __future__ import annotations

import hmac
import ipaddress
from urllib.parse import urlparse

_BLOCKED_METADATA_HOSTS: frozenset[str] = frozenset(
    {
        "169.254.169.254",
        "metadata.google.internal",
        "metadata",
        "100.100.100.200",
    }
)


def validate_outbound_url(
    url: str,
    *,
    allow_http: bool = True,
    allow_local: bool = False,
    field_name: str = "url",
) -> str:
    """校验出站 URL 合法性与基本 SSRF 边界，返回规范去空白后的 URL。"""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError(f"{field_name} 不能为空")

    parsed = urlparse(cleaned)
    allowed_schemes = ("https", "http") if allow_http else ("https",)
    if parsed.scheme.lower() not in allowed_schemes:
        scheme_hint = "http:// 或 https://" if allow_http else "https://"
        raise ValueError(f"{field_name} 必须以 {scheme_hint} 开头")

    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError(f"{field_name} 缺少有效主机名")

    if host in _BLOCKED_METADATA_HOSTS:
        raise ValueError(f"{field_name} 禁止访问云元数据保留地址: {host}")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # 域名形式：检查本机别名
        if not allow_local and host in ("localhost", "localhost.localdomain"):
            raise ValueError(f"{field_name} 禁止指向本机地址: {host}") from None
        return cleaned

    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        raise ValueError(f"{field_name} 禁止访问链路本地或保留网段地址: {host}")
    if not allow_local and (ip.is_loopback or ip.is_private):
        raise ValueError(f"{field_name} 禁止指向本机或内网私有地址: {host}")
    return cleaned


def check_ui_key(ui_key: str | None, external_key: str | None, value: str | None) -> bool:
    """交互密钥必须独立设置，不能复用公开查询的凭据。"""
    expected = (ui_key or "").strip()
    return bool(expected) and expected != (external_key or "").strip() and hmac.compare_digest(
        expected.encode(), (value or "").encode()
    )


def check_external_api_key(
    expected_key: str | None,
    authorization: str | None = None,
    x_api_key: str | None = None,
) -> bool:
    """常量时间比对可选外部 API Key（未配置 expected_key 时默认放行）。"""
    expected = (expected_key or "").strip()
    if not expected:
        return True
    token = ""
    if x_api_key and x_api_key.strip():
        token = x_api_key.strip()
    elif authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    return bool(token) and hmac.compare_digest(token.encode(), expected.encode())
