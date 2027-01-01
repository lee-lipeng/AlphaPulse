"""全站标准领域事件主题常量与构造工具（EventBus 2.0）。

通过明确的领域事件替代模块间直接穿透调用与硬编码缓存清理，实现高内聚、低耦合的异步联动。
"""

from __future__ import annotations

from typing import Any

from app.core.event_bus import DomainEvent


class DomainTopics:
    """标准领域事件主题命名空间。"""

    # 数据采集与数据湖同步
    MARKET_SNAPSHOT_UPDATED = "market.snapshot_updated"
    LAKE_EOD_SYNCED = "lake.eod_synced"

    # 催化与预警
    NEWS_CATALYST_S = "news.catalyst_s"
    ALERT_TRIGGERED = "alert.triggered"

    # 决策、成交与复盘反馈（AEE v5.0 统一观测总线）
    DECISION_RECORDED = "decision.recorded"
    TRADE_EXECUTED = "trade.executed"
    ALERT_FEEDBACK = "alert.feedback"

    # 自进化与策略治理
    POLICY_ACTIVATED = "evolution.policy_activated"
    POLICY_ROLLED_BACK = "evolution.policy_rolled_back"
    REGIME_CHANGED = "evolution.regime_changed"
    LHB_TRAJECTORIES_UPDATED = "lhb.trajectories_updated"


def make_domain_event(topic: str, payload: dict[str, Any], *, source: str) -> DomainEvent:
    """构造标准领域事件。"""
    return DomainEvent(topic=topic, payload=payload, source=source)
