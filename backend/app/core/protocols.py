"""后端核心领域协作 Protocol 契约（依赖反转接口层）。

取代原有的构造后私有属性猴补丁（`._fusion` / `._policy` / `._lhb_dynamics` / `._postmortem`），
让业务引擎面向显式、静态可校验的 Protocol 协作，消除隐式循环依赖与 `getattr` 掩盖拼写错误的风险。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class PolicyProvider(Protocol):
    """策略参数治理平面只读访问契约。"""

    @property
    def current_regime(self) -> str: ...

    def get_policy(self, domain: str, regime: str | None = None) -> Any: ...


@runtime_checkable
class LhbDynamicsProvider(Protocol):
    """龙虎榜五态席位动力学推演协作契约。"""

    async def forecast_stock_next_day(self, symbol: str, *, as_of: str | None = None) -> dict[str, Any]: ...


@runtime_checkable
class FusionSignalProvider(Protocol):
    """跨市场六层融合信号协作契约。"""

    async def get_cross_layer_resonance(self, force_refresh: bool = False) -> dict[str, Any]: ...

    async def get_event_risk_guard(self) -> dict[str, Any]: ...


@runtime_checkable
class DecisionRecorder(Protocol):
    """统一决策台账记录契约（AEE v5.0 全模块观测入口）。"""

    async def record_decision(self, **kwargs: Any) -> Any: ...
