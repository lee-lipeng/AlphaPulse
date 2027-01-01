"""声明式 LLM 配置与文件热重载管理器（兼容 Magpie 生态插件）。

工作机制（ADR-004）：
- 统一在 ~/.alphapulse-v1/llm-v1.json 保存模型网关配置；
- 当用户通过 Magpie 菜单栏/WebUI 切换 AlphaPulse 绑定的模型，或通过 AlphaPulse 前端保存配置时，
  本模块自动热重载内存配置，无需重启服务。
"""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any, Literal

from loguru import logger
from pydantic import BaseModel, Field
from watchfiles import awatch

from app.core.crypto import SecretCipher


class DirectProviderCredential(BaseModel):
    """LiteLLM 直连模式下的单供应商凭据配置。"""

    api_key: str = ""
    api_base: str | None = None


class LLMConfig(BaseModel):
    """`~/.alphapulse-v1/llm-v1.json` 标准结构（同时兼容 magpie-plugin-alphapulse 写入字段）。"""

    gateway_mode: Literal["magpie", "litellm_direct"] = "litellm_direct"
    # Magpie 网关模式下的本地 OpenAI 兼容基址与令牌（由 magpie-plugin-alphapulse 自动写入）
    api_base: str = "http://127.0.0.1:3425/v1"
    api_key: str = ""
    magpie_gateway_url: str = "http://127.0.0.1:3425"

    # 分级模型路由（支持 LiteLLM 全量模型格式，如 openai/deepseek-chat、anthropic/claude-3-7-sonnet、ollama/qwen2.5）
    default_model: str = "deepseek/deepseek-chat"
    fast_model: str = ""
    reasoning_model: str = ""

    # 直连模式下的多供应商凭据映射（api_key 字段在落盘时自动 AES-256-GCM 加密）
    direct_providers: dict[str, DirectProviderCredential] = Field(default_factory=dict)
    available_models_snapshot: list[str] = Field(default_factory=list)
    daily_token_budget: int = 2_000_000


class LLMConfigManager:
    """负责 `~/.alphapulse-v1/llm-v1.json` 的加密持久化与异步热重载。"""

    def __init__(self, config_path: Path, cipher: SecretCipher) -> None:
        self._path = config_path
        self._cipher = cipher
        self._config: LLMConfig = LLMConfig()
        self._watch_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    @property
    def path(self) -> Path:
        return self._path

    @property
    def current(self) -> LLMConfig:
        return self._config

    def resolve_model(self, tier: Literal["default", "fast", "reasoning"] = "default") -> str:
        """按任务分级返回实际将调用的模型名称。"""
        cfg = self._config
        if tier == "fast" and cfg.fast_model:
            return cfg.fast_model
        if tier == "reasoning" and cfg.reasoning_model:
            return cfg.reasoning_model
        return cfg.default_model

    def load(self) -> LLMConfig:
        """从磁盘加载配置；若文件不存在则初始化默认模板并落盘。"""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if not self._path.exists():
            self.save(self._config)
            return self._config

        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            cfg = LLMConfig.model_validate(raw)
            # 解密内存态的凭据供 LiteLLM 运行时使用
            if cfg.api_key:
                cfg.api_key = self._cipher.decrypt(cfg.api_key)
            for cred in cfg.direct_providers.values():
                if cred.api_key:
                    cred.api_key = self._cipher.decrypt(cred.api_key)
            self._config = cfg
            logger.info(
                f"LLM 配置加载成功 [mode={cfg.gateway_mode}, default_model={cfg.default_model}]"
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(f"解析 {self._path} 失败，保留当前内存配置: {exc}")
        return self._config

    def save(self, new_config: LLMConfig) -> LLMConfig:
        """原子写入配置文件，对敏感 Key 执行本地加密（Magpie 写入的明文令牌亦可平滑读取）。"""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        dump_data = new_config.model_dump()
        if dump_data.get("api_key"):
            dump_data["api_key"] = self._cipher.encrypt(str(dump_data["api_key"]))
        for prov_val in dump_data.get("direct_providers", {}).values():
            if prov_val.get("api_key"):
                prov_val["api_key"] = self._cipher.encrypt(str(prov_val["api_key"]))

        tmp_path = self._path.with_name(f".{self._path.name}.{uuid.uuid4().hex[:8]}.tmp")
        tmp_path.write_text(
            json.dumps(dump_data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(self._path)
        self._config = new_config
        return self._config

    def to_public_dict(self) -> dict[str, Any]:
        """导出脱敏后的配置供前端展示（所有 Key 仅返回掩码与是否已配置标记）。"""
        cfg = self._config
        masked_providers: dict[str, dict[str, Any]] = {}
        for prov_id, cred in cfg.direct_providers.items():
            masked_providers[prov_id] = {
                "api_base": cred.api_base or "",
                "has_api_key": bool(cred.api_key),
                "api_key_masked": SecretCipher.mask(cred.api_key),
            }
        return {
            "config_path": str(self._path),
            "gateway_mode": cfg.gateway_mode,
            "api_base": cfg.api_base,
            "has_api_key": bool(cfg.api_key),
            "api_key_masked": SecretCipher.mask(cfg.api_key),
            "magpie_gateway_url": cfg.magpie_gateway_url,
            "default_model": cfg.default_model,
            "fast_model": cfg.fast_model,
            "reasoning_model": cfg.reasoning_model,
            "direct_providers": masked_providers,
            "available_models_snapshot": cfg.available_models_snapshot,
            "daily_token_budget": cfg.daily_token_budget,
        }

    def start_watcher(self) -> None:
        """启动后台文件热监听，实时捕获 Magpie 插件对 `~/.alphapulse-v1/llm-v1.json` 的修改。"""
        if self._watch_task is not None and not self._watch_task.done():
            return
        self._stop_event.clear()
        self._watch_task = asyncio.create_task(self._watch_loop(), name="llm-config-watcher")

    async def stop_watcher(self) -> None:
        """停止后台文件监听任务。"""
        self._stop_event.set()
        if self._watch_task is not None:
            self._watch_task.cancel()
            try:
                await self._watch_task
            except asyncio.CancelledError:
                pass
            self._watch_task = None

    async def _watch_loop(self) -> None:
        watch_dir = self._path.parent
        target_name = self._path.name
        try:
            async for changes in awatch(watch_dir, stop_event=self._stop_event):
                if any(Path(changed_path).name == target_name for _, changed_path in changes):
                    logger.info("检测到 ~/.alphapulse-v1/llm-v1.json 变更，执行热重载...")
                    self.load()
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"LLM 配置文件监听异常退出: {exc}")
