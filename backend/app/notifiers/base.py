"""推送渠道插件抽象契约与统一消息载荷模型。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

from app.core.calendar import CN_TZ


class NotifyPriority(StrEnum):
    """四级消息权重（P0 最紧急）。"""

    P0 = "P0"  # 紧急强提醒（护盘突增 / 持仓暴跌 / 核按钮）
    P1 = "P1"  # 重要提醒（盘中异动 / 策略命中 / 竞价雷达）
    P2 = "P2"  # 常规提醒（定时盘面播报 / 每日复盘）
    P3 = "P3"  # 低优先级汇总


PRIORITY_ORDER: dict[NotifyPriority, int] = {
    NotifyPriority.P0: 0,
    NotifyPriority.P1: 1,
    NotifyPriority.P2: 2,
    NotifyPriority.P3: 3,
}


class MetricItem(BaseModel):
    """卡片结构化指标项（支持 A 股红涨绿跌语义色）。"""

    label: str
    value: str
    trend: Literal["up", "down", "neutral", "warn"] = "neutral"


class NotificationPayload(BaseModel):
    """跨平台统一推送载荷模型。"""

    topic: str = "system.general"
    priority: NotifyPriority = NotifyPriority.P2
    title: str
    summary: str = ""
    metrics: list[MetricItem] = Field(default_factory=list)
    markdown_body: str = ""
    tags: list[str] = Field(default_factory=list)
    action_url: str = ""
    action_label: str = "前往 AlphaPulse 看板查看"
    dedup_key: str | None = None
    cooldown_seconds: int = 180
    disclaimer: str = "以上数据由 AlphaPulse 基于公开免费接口自动计算，仅供研究参考，不构成任何投资建议。"
    created_at: datetime = Field(default_factory=lambda: datetime.now(CN_TZ))


class BaseNotifier(ABC):
    """社交推送渠道插件基类。"""

    channel_type: str = "base"
    display_name: str = "Base Notifier"
    description: str = ""
    # 声明式配置表单 Schema（供前端动态渲染内置与第三方推送插件表单）
    config_schema: ClassVar[tuple[dict[str, Any], ...]] = ()
    # 需要加密脱敏与编辑保留密文的字段名集合
    secret_fields: ClassVar[frozenset[str]] = frozenset()

    def get_config_schema(self) -> list[dict[str, Any]]:
        """返回前端可渲染的配置字段清单。"""
        return [dict(item) for item in self.config_schema]

    def get_secret_fields(self) -> set[str]:
        """返回需掩码脱敏保护的敏感字段名集合。"""
        fields = set(self.secret_fields)
        for item in self.config_schema:
            if item.get("secret") and item.get("key"):
                fields.add(str(item["key"]))
        return fields

    @abstractmethod
    def validate_config(self, config: dict[str, Any]) -> None:
        """校验渠道必填配置项，不合法时抛出 ValueError。"""

    @abstractmethod
    async def send(self, config: dict[str, Any], payload: NotificationPayload) -> None:
        """执行单次消息发送，失败时抛出明确异常以供调度器重试与记账。"""
