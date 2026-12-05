"""数据源熔断器（Circuit Breaker）与异步令牌桶限流器。

升级特性：
- 自适应阶梯冷却恢复（默认首次冷却 30s 快速半开探测，连续熔断按指数退避递增至上限 120s），
  消除原固定 180s 长冷却导致的瞬时网络波动后长时间降级；
- 冷却结束后进入 HALF_OPEN 探测态，成功一次即清零惩罚恢复 CLOSED；
- 令牌桶配合轻微随机抖动，礼貌控制请求频率防止触发反爬限流。
"""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from enum import StrEnum


class CircuitState(StrEnum):
    """熔断器三态。"""

    CLOSED = "closed"        # 正常放行
    OPEN = "open"            # 熔断拒绝（冷却中）
    HALF_OPEN = "half_open"  # 半开探测


@dataclass(slots=True)
class ProviderMetrics:
    """单数据源运行时健康统计指标。"""

    total_calls: int = 0
    success_calls: int = 0
    failure_calls: int = 0
    consecutive_failures: int = 0
    trip_count: int = 0
    avg_latency_ms: float = 0.0
    last_error: str = ""
    last_success_ts: float | None = None
    last_failure_ts: float | None = None


class CircuitBreaker:
    """支持阶梯退避快速自愈的轻量级三态熔断器。"""

    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_timeout_sec: float = 30.0,
        max_recovery_timeout_sec: float = 120.0,
    ) -> None:
        self._failure_threshold = failure_threshold
        self._base_recovery_timeout = recovery_timeout_sec
        self._max_recovery_timeout = max_recovery_timeout_sec
        self._current_timeout = recovery_timeout_sec
        self._state = CircuitState.CLOSED
        self._opened_at: float = 0.0
        self._half_open_probe_inflight: bool = False
        self.metrics = ProviderMetrics()

    @property
    def state(self) -> CircuitState:
        """动态计算当前熔断状态（冷却到期自动转入 HALF_OPEN）。"""
        if self._state == CircuitState.OPEN:
            if time.monotonic() - self._opened_at >= self._current_timeout:
                self._state = CircuitState.HALF_OPEN
                self._half_open_probe_inflight = False
        return self._state

    def can_attempt(self) -> bool:
        """只读判断当前熔断器是否可作为候选（不抢占 HALF_OPEN 探针槽位）。"""
        st = self.state
        if st == CircuitState.OPEN:
            return False
        if st == CircuitState.HALF_OPEN and self._half_open_probe_inflight:
            return False
        return True

    def allow_request(self) -> bool:
        """判断是否允许本次请求通过（HALF_OPEN 态仅放行单一探针，防恢复瞬间惊群击穿）。"""
        st = self.state
        if st == CircuitState.OPEN:
            return False
        if st == CircuitState.HALF_OPEN:
            if self._half_open_probe_inflight:
                return False
            self._half_open_probe_inflight = True
            return True
        return True

    def release_half_open_probe(self) -> None:
        """当半开探针因对冲竞速被取消或能力不支持而未完成判定时，安全归还探针槽位。"""
        if self._state == CircuitState.HALF_OPEN:
            self._half_open_probe_inflight = False

    def record_success(self, latency_ms: float) -> None:
        """记录成功调用并重置连续失败与阶梯退避。"""
        m = self.metrics
        m.total_calls += 1
        m.success_calls += 1
        m.consecutive_failures = 0
        m.trip_count = 0
        m.last_error = ""
        m.last_success_ts = time.time()
        m.avg_latency_ms = (
            latency_ms if m.avg_latency_ms == 0 else m.avg_latency_ms * 0.7 + latency_ms * 0.3
        )
        self._current_timeout = self._base_recovery_timeout
        self._state = CircuitState.CLOSED
        self._half_open_probe_inflight = False

    def record_failure(self, error: str) -> None:
        """记录失败调用，达到阈值或半开探测失败后触发阶梯熔断。"""
        m = self.metrics
        was_half_open = self._state == CircuitState.HALF_OPEN
        m.total_calls += 1
        m.failure_calls += 1
        m.consecutive_failures += 1
        m.last_error = error[:300]
        m.last_failure_ts = time.time()
        self._half_open_probe_inflight = False
        if was_half_open or m.consecutive_failures >= self._failure_threshold:
            m.trip_count += 1
            self._current_timeout = min(
                self._max_recovery_timeout,
                self._base_recovery_timeout * (2.0 ** min(3, m.trip_count - 1)),
            )
            self._state = CircuitState.OPEN
            self._opened_at = time.monotonic()

    def reset(self) -> None:
        """手动重置熔断器（例如用户更新 API Key 或点击重置按钮后立即恢复探测）。"""
        self._state = CircuitState.CLOSED
        self._half_open_probe_inflight = False
        self._current_timeout = self._base_recovery_timeout
        self.metrics.consecutive_failures = 0
        self.metrics.trip_count = 0
        self.metrics.last_error = ""

    def to_status_dict(self) -> dict[str, object]:
        """导出健康监控面板所需的序列化字典。"""
        m = self.metrics
        success_rate = (m.success_calls / m.total_calls * 100.0) if m.total_calls > 0 else 100.0
        return {
            "state": self.state.value,
            "total_calls": m.total_calls,
            "success_calls": m.success_calls,
            "failure_calls": m.failure_calls,
            "success_rate": round(success_rate, 1),
            "avg_latency_ms": round(m.avg_latency_ms, 1),
            "last_error": m.last_error,
        }


class AsyncTokenBucket:
    """异步令牌桶限流器（附带轻微随机抖动以平滑外部请求脉冲）。"""

    def __init__(self, rate_per_sec: float = 5.0, capacity: int = 10, jitter_sec: float = 0.05) -> None:
        self._rate = max(0.1, rate_per_sec)
        self._capacity = float(max(1, capacity))
        self._tokens = float(capacity)
        self._jitter = max(0.0, jitter_sec)
        self._updated_at = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """阻塞等待直至获取到 1 枚可用令牌。"""
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._updated_at
            self._tokens = min(self._capacity, self._tokens + elapsed * self._rate)
            self._updated_at = now

            if self._tokens < 1.0:
                wait_sec = (1.0 - self._tokens) / self._rate
                if self._jitter > 0:
                    wait_sec += random.uniform(0.0, self._jitter)
                await asyncio.sleep(wait_sec)
                self._tokens = 0.0
                self._updated_at = time.monotonic()
            else:
                self._tokens -= 1.0
