"""盘中 T+1 实时策略可扩展抽象基类（BaseIntradayStrategy）。

支持内置盘中策略与用户外部 `plugins/strategies/` 盘中策略以统一契约热插拔注册，
并自动纳入 `PolicyRegistry` 可靠度倍率与 AEE v5.0 自进化闭环。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable
from dataclasses import dataclass, field
from datetime import datetime
from inspect import isawaitable
from typing import Any


@dataclass(slots=True)
class IntradayStrategyContext:
    """盘中策略评估标准输入上下文（避免各策略直连内部引擎私有属性）。"""

    trade_date: str
    now: datetime
    regime: str
    gate_status: dict[str, Any]
    eligible_quotes: dict[str, Any]
    micro_map: dict[str, Any]
    ind_map: dict[str, str]
    concept_map: dict[str, list[str]]
    daily_ctx: dict[str, dict[str, Any]]
    theme_matrix: list[dict[str, Any]]
    inputs: dict[str, Any] = field(default_factory=dict, kw_only=True)
    outputs: dict[str, Any] = field(default_factory=dict, kw_only=True)
    policy_params: dict[str, Any] = field(default_factory=dict)


class BaseIntradayStrategy(ABC):
    """盘中实时 T+1 策略插件抽象基类。"""

    strategy_id: str = ""
    display_name: str = ""
    description: str = ""
    version: str = "1.0.0"

    @abstractmethod
    def evaluate(self, ctx: IntradayStrategyContext) -> list[dict[str, Any]] | Awaitable[list[dict[str, Any]]]:
        """基于盘中横截面与微结构上下文输出标准化候选信号列表。"""


class IntradayRegistry:
    """按稳定策略编号派发，同步与异步策略共用一个入口。"""

    def __init__(self) -> None:
        self._strategies: dict[str, BaseIntradayStrategy] = {}

    def register(self, strategy: BaseIntradayStrategy, *, replace: bool = False) -> None:
        key = strategy.strategy_id
        if not key or (not replace and key in self._strategies):
            raise ValueError(f"策略编号为空或重复: {key}")
        self._strategies[key] = strategy

    async def run(self, key: str, ctx: IntradayStrategyContext) -> list[dict[str, Any]]:
        result = self._strategies[key].evaluate(ctx)
        return await result if isawaitable(result) else result


def observe_candidate(
    samples: list[dict[str, Any]], quote: Any, micro: Any, theme: str, confidence: float, **features: float
) -> None:
    """仅记录被可回放阈值拦下的候选，不写入首次触发时间、触发价或通知队列。"""
    samples.append({
        "symbol": quote.symbol, "name": quote.name, "price": quote.price, "pct_chg": quote.pct_chg,
        "dist_vwap_pct": micro.dist_vwap_pct, "vwap": micro.vwap, "theme": theme,
        "confidence_score": round(confidence, 1), **features,
    })
