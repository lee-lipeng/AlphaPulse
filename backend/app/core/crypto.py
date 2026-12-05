"""敏感凭据本地对称加密模块（AES-256-GCM）。

所有 API Key（同花顺扶摇 Key、LLM Key、飞书/钉钉/企微 Webhook Secret、邮箱密码等）
在写入本地 SQLite 或配置文件前均使用本模块加密，前端接口仅返回脱敏掩码。
"""

from __future__ import annotations

import base64
import binascii
import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_ENC_PREFIX = "enc:v1:"


class SecretKeyCorruptedError(RuntimeError):
    """本地主密钥文件损坏或长度异常时抛出，防止静默覆写导致历史密文永久不可解密。"""


class SecretCipher:
    """基于 AES-256-GCM 的轻量级本地凭据加解密器。"""

    def __init__(self, key_path: Path) -> None:
        self._key_path = key_path
        self._key = self._load_or_create_key()
        self._aesgcm = AESGCM(self._key)

    def _load_or_create_key(self) -> bytes:
        """加载本地 256-bit 主密钥；若不存在则自动生成并限制文件权限。"""
        self._key_path.parent.mkdir(parents=True, exist_ok=True)
        if self._key_path.exists():
            raw = self._key_path.read_text(encoding="utf-8").strip()
            if raw:
                try:
                    key = base64.urlsafe_b64decode(raw.encode("ascii"))
                except (ValueError, binascii.Error) as exc:
                    raise SecretKeyCorruptedError(
                        f"主密钥文件 {self._key_path} 内容损坏（非法 Base64），已拒绝覆写以保护历史加密凭据。"
                        "请检查备份恢复该文件，或手动移走后重新配置 API Key。"
                    ) from exc
                if len(key) != 32:
                    raise SecretKeyCorruptedError(
                        f"主密钥文件 {self._key_path} 长度异常（期望 32 字节，实际 {len(key)} 字节），"
                        "已拒绝自动覆盖以防历史密文报废。"
                    )
                return key

        key = os.urandom(32)
        encoded = base64.urlsafe_b64encode(key).decode("ascii")
        self._key_path.write_text(encoded, encoding="utf-8")
        try:
            os.chmod(self._key_path, 0o600)
        except OSError:
            # Windows 下 chmod 对 ACL 生效有限，此处忽略即可
            pass
        return key

    def encrypt(self, plaintext: str) -> str:
        """加密明文字符串，输出带版本前缀的密文。"""
        if not plaintext:
            return ""
        if plaintext.startswith(_ENC_PREFIX):
            return plaintext
        nonce = os.urandom(12)
        ciphertext = self._aesgcm.encrypt(nonce, plaintext.encode("utf-8"), None)
        token = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
        return f"{_ENC_PREFIX}{token}"

    def decrypt(self, token: str) -> str:
        """解密带前缀的密文；若传入未加密明文则原样返回以兼容平滑迁移。"""
        if not token:
            return ""
        if not token.startswith(_ENC_PREFIX):
            return token
        payload = base64.urlsafe_b64decode(token[len(_ENC_PREFIX) :].encode("ascii"))
        nonce, ciphertext = payload[:12], payload[12:]
        return self._aesgcm.decrypt(nonce, ciphertext, None).decode("utf-8")

    @staticmethod
    def mask(secret: str | None) -> str:
        """生成安全的脱敏展示掩码，避免明文泄露至前端或日志。"""
        if not secret:
            return ""
        if len(secret) <= 8:
            return "*" * len(secret)
        return f"{secret[:4]}{'*' * min(len(secret) - 8, 12)}{secret[-4:]}"
