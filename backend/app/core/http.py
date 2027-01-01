"""高可用直连 HTTP 连接池与多 CDN 节点自动故障转移工具。

设计目标：
1. 默认强制 `trust_env=False`（可通过 `ALPHAPULSE_HTTP_TRUST_ENV=true` 覆盖），
   彻底根除本机 Clash/v2ray 等系统代理劫持国内财经接口导致的 TLS 握手黑洞超时与境外 IP 403 封禁；
2. 全局复用 HTTP/1.1 Keep-Alive 长连接池，消除每次请求重复 DNS 解析与 TCP/TLS 握手的百毫秒级开销；
3. 提供多子域名/多 CDN 节点健康打分与毫秒级自动轮换请求助手（对齐爱盯盘等稳定插件的多节点容灾实践）。
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx

from app.core.config import get_settings

# 全进程唯一 V8 / py_mini_racer 可重入互斥锁：
# 防止多线程并发初始化 V8 ConfigurablePool 触发 C++ FATAL 崩溃，
# 同时允许外层持锁调用与补丁后的 MiniRacer.__init__/eval/call 同线程重入，避免自锁死锁
GLOBAL_V8_LOCK = threading.RLock()
_MINI_RACER_PATCHED = False


def patch_mini_racer_thread_safety() -> None:
    """为 py_mini_racer (V8) 注入进程级串行初始化与调用保护，根治 Windows/Linux 多线程并发崩溃。"""
    global _MINI_RACER_PATCHED
    if _MINI_RACER_PATCHED:
        return
    with GLOBAL_V8_LOCK:
        if _MINI_RACER_PATCHED:
            return
        try:
            import py_mini_racer  # type: ignore[import-not-found]

            cls = getattr(py_mini_racer, "MiniRacer", None)
            if cls is not None and not getattr(cls, "_alphapulse_thread_safe", False):
                orig_init = cls.__init__
                orig_eval = cls.eval
                orig_call = getattr(cls, "call", None)

                def _safe_init(self: Any, *args: Any, **kwargs: Any) -> Any:
                    with GLOBAL_V8_LOCK:
                        return orig_init(self, *args, **kwargs)

                def _safe_eval(self: Any, *args: Any, **kwargs: Any) -> Any:
                    with GLOBAL_V8_LOCK:
                        return orig_eval(self, *args, **kwargs)

                cls.__init__ = _safe_init
                cls.eval = _safe_eval
                if callable(orig_call):

                    def _safe_call(self: Any, *args: Any, **kwargs: Any) -> Any:
                        with GLOBAL_V8_LOCK:
                            return orig_call(self, *args, **kwargs)

                    cls.call = _safe_call
                cls._alphapulse_thread_safe = True
        except Exception:  # noqa: BLE001
            pass
        _MINI_RACER_PATCHED = True

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def create_direct_async_client(
    *,
    timeout_sec: float = 6.0,
    connect_timeout_sec: float = 2.0,
    max_connections: int = 64,
    max_keepalive_connections: int = 32,
    headers: dict[str, str] | None = None,
    trust_env: bool | None = None,
) -> httpx.AsyncClient:
    """创建针对国内金融行情 CDN 优化的异步长连接 HTTP 客户端。"""
    effective_trust_env = (
        get_settings().http_trust_env if trust_env is None else trust_env
    )
    merged_headers = {
        "User-Agent": BROWSER_USER_AGENT,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Connection": "keep-alive",
    }
    if headers:
        merged_headers.update(headers)

    return httpx.AsyncClient(
        timeout=httpx.Timeout(timeout_sec, connect=connect_timeout_sec),
        limits=httpx.Limits(
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive_connections,
            keepalive_expiry=45.0,
        ),
        headers=merged_headers,
        follow_redirects=True,
        trust_env=effective_trust_env,
    )


class MultiHostRotator:
    """多子域名/CDN 节点健康优先路由器（失败节点自动降权冷却，最快可用节点置顶）。"""

    def __init__(self, hosts: list[str], cooldown_sec: float = 45.0) -> None:
        if not hosts:
            raise ValueError("hosts 列表不能为空")
        self._hosts = [h.rstrip("/") for h in hosts]
        self._cooldown_sec = cooldown_sec
        self._penalty_until: dict[str, float] = {}
        self._fail_counts: dict[str, int] = {}
        self._preferred_idx: int = 0

    def ordered_hosts(self) -> list[str]:
        """返回按当前健康度排序的候选主机列表（优先上次成功且未处于冷却期的节点）。"""
        now = time.monotonic()
        n = len(self._hosts)
        healthy: list[str] = []
        cooling: list[str] = []
        for offset in range(n):
            h = self._hosts[(self._preferred_idx + offset) % n]
            if self._penalty_until.get(h, 0.0) <= now:
                healthy.append(h)
            else:
                cooling.append(h)
        # 冷却期节点按剩余惩罚时间升序排列，确保短暂抖动的主节点优先于长期死节点重试
        cooling.sort(key=lambda h: self._penalty_until.get(h, 0.0))
        return healthy + cooling

    def mark_success(self, host: str) -> None:
        self._penalty_until.pop(host, None)
        self._fail_counts.pop(host, None)
        if host in self._hosts:
            self._preferred_idx = self._hosts.index(host)

    def mark_failure(self, host: str) -> None:
        cnt = self._fail_counts.get(host, 0) + 1
        self._fail_counts[host] = cnt
        # 首次偶发断连仅施加 2.0s 微冷却，连续失败才进入完整隔离期，防止高并发偶发 RST 误杀唯一活跃节点
        delay = min(2.0, self._cooldown_sec) if cnt == 1 else self._cooldown_sec
        self._penalty_until[host] = time.monotonic() + delay


class Push2RateLimitedError(RuntimeError):
    """东方财富 push2 / push2his 集群处于 IP 限流冷却期时快速短路抛出，避免反复撞墙延长封禁。"""


class Push2CooldownGuard:
    """全进程共享的东财 push2 / push2his 限流快速冷却哨兵。

    背景：2025-2026 年东财 push2/push2his 对单 IP 并发实施强风控，一旦断开连接（RemoteProtocolError /
    Push2RateLimitError），继续轮询多子域名或降级 akshare 重试不仅白白阻塞数秒，还会将封禁时间从 5 分钟
    延长至 40 分钟。命中明确断连后立刻全局冷却，冷却期内 0ms 快速跳过至稳定源（腾讯/通达信/新浪/扶摇）。
    """

    def __init__(self, base_cooldown_sec: float = 600.0, max_cooldown_sec: float = 1800.0) -> None:
        self._base_cooldown = base_cooldown_sec
        self._max_cooldown = max_cooldown_sec
        self._cooling_until: float = 0.0
        self._consecutive_trips: int = 0
        self._last_reason: str = ""

    @staticmethod
    def is_disconnect_error(exc: BaseException) -> bool:
        name = type(exc).__name__.lower()
        msg = str(exc).lower()
        return (
            isinstance(exc, (httpx.RemoteProtocolError, ConnectionResetError, BrokenPipeError))
            or "push2ratelimit" in name
            or "remotedisconnected" in name
            or "server disconnected" in msg
            or "connection reset" in msg
            or "429" in msg
            or "403" in msg
        )

    def is_cooling(self) -> bool:
        return time.monotonic() < self._cooling_until

    def remaining_seconds(self) -> float:
        return max(0.0, self._cooling_until - time.monotonic())

    def ensure_ready(self) -> None:
        if self.is_cooling():
            rem = int(self.remaining_seconds())
            raise Push2RateLimitedError(
                f"东财 push2 处于 IP 限流保护冷却期（剩余 {rem}s），已自动跳过至稳定直连源"
            )

    def mark_disconnected(self, reason: str = "") -> None:
        self._consecutive_trips += 1
        delay = min(self._max_cooldown, self._base_cooldown * (2 ** min(2, self._consecutive_trips - 1)))
        self._cooling_until = time.monotonic() + delay
        self._last_reason = reason[:200]

    def mark_success(self) -> None:
        self._cooling_until = 0.0
        self._consecutive_trips = 0
        self._last_reason = ""

    def reset(self) -> None:
        self.mark_success()

    def status_dict(self) -> dict[str, Any]:
        return {
            "cooling": self.is_cooling(),
            "remaining_sec": round(self.remaining_seconds(), 1),
            "consecutive_trips": self._consecutive_trips,
            "last_reason": self._last_reason,
        }


push2_cooldown_guard = Push2CooldownGuard()


async def get_json_with_host_failover(
    client: httpx.AsyncClient,
    rotator: MultiHostRotator,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    per_try_timeout: float = 3.2,
    max_attempts: int = 3,
    fail_fast_on_disconnect: bool = False,
    validate: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """在多个候选 CDN 域名上自动故障转移请求 JSON 数据（含偶发连接重置微退避自愈）。"""
    clean_path = "/" + path.lstrip("/")
    candidates = rotator.ordered_hosts()[: max(1, max_attempts)]
    last_exc: Exception | None = None

    for idx, host in enumerate(candidates):
        url = f"{host}{clean_path}"
        try:
            resp = await client.get(
                url,
                params=params,
                headers=headers,
                timeout=httpx.Timeout(per_try_timeout, connect=min(1.8, per_try_timeout)),
            )
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise ValueError("上游返回非字典 JSON")
            if validate:
                validate(data)
            rotator.mark_success(host)
            return data
        except Exception as exc:  # noqa: BLE001
            rotator.mark_failure(host)
            last_exc = exc
            if fail_fast_on_disconnect and Push2CooldownGuard.is_disconnect_error(exc):
                raise
            if idx + 1 < len(candidates):
                await asyncio.sleep(0.04)

    # 若首轮因瞬时并发限流全部断连，微退避 80ms 后对当前最优节点做最后一次兜底重试
    fallback_host = rotator.ordered_hosts()[0]
    try:
        await asyncio.sleep(0.08)
        resp = await client.get(
            f"{fallback_host}{clean_path}",
            params=params,
            headers=headers,
            timeout=httpx.Timeout(per_try_timeout, connect=min(1.8, per_try_timeout)),
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict):
            if validate:
                validate(data)
            rotator.mark_success(fallback_host)
            return data
    except Exception as exc:  # noqa: BLE001
        last_exc = exc

    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"多节点请求失败: {clean_path}")


class SharedHttpClientPool:
    """供各业务引擎复用的全局 HTTP 连接池单例（事件循环感知、支持安全关闭与重入）。"""

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._loop_id: int | None = None

    def get_client(self) -> httpx.AsyncClient:
        cur_loop_id: int | None = None
        try:
            cur_loop_id = id(asyncio.get_running_loop())
        except RuntimeError:
            cur_loop_id = None

        if (
            self._client is None
            or self._client.is_closed
            or (cur_loop_id is not None and self._loop_id is not None and self._loop_id != cur_loop_id)
        ):
            self._client = create_direct_async_client(
                timeout_sec=6.0,
                connect_timeout_sec=2.0,
                max_connections=80,
                max_keepalive_connections=40,
            )
            self._loop_id = cur_loop_id
        return self._client

    async def close(self) -> None:
        client = self._client
        self._client = None
        self._loop_id = None
        if client is not None and not client.is_closed:
            try:
                await client.aclose()
            except RuntimeError:
                # 跨事件循环（如单测切换独立 loop）时旧连接已随原 loop 释放，安全忽略
                pass


shared_http_pool = SharedHttpClientPool()


class GlobalMacroHttpPool:
    """全球宏观海外官方源双通道连接池（优先无代理直连，失败时按需回退独立海外代理）。

    设计原则：
    1. 默认严格优先无代理直连（`trust_env=False`），保障无 VPN 环境开箱即用；
    2. 仅当用户配置了独立 `global_macro_proxy` 且某海外域名直连失败时，自动切换代理重试并记忆该域名路由，
       绝不污染国内行情与东财/新浪/腾讯直连池；
    3. 支持运行时热更新代理地址（Web 设置保存后即时生效，自动释放旧连接池）。
    """

    def __init__(self) -> None:
        self._direct_client: httpx.AsyncClient | None = None
        self._proxy_client: httpx.AsyncClient | None = None
        self._proxy_url: str = ""
        self._proxy_explicit: bool = False
        self._direct_loop_id: int | None = None
        self._proxy_loop_id: int | None = None
        self._closing_tasks: set[asyncio.Task[Any]] = set()
        # 记录直连超时/阻断的海外主机冷却截止时刻（monotonic），冷却期内优先走独立代理避免每次双倍等待
        self._direct_failed_until: dict[str, float] = {}

    def _current_loop_id(self) -> int | None:
        try:
            return id(asyncio.get_running_loop())
        except RuntimeError:
            return None

    def _schedule_close_client(self, client: httpx.AsyncClient | None) -> None:
        if client is None or client.is_closed:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _safe_close() -> None:
            try:
                await client.aclose()
            except Exception:  # noqa: BLE001
                pass

        task = loop.create_task(_safe_close())
        self._closing_tasks.add(task)
        task.add_done_callback(self._closing_tasks.discard)

    def configure(self, proxy_url: str | None, *, explicit: bool = False) -> None:
        """热更新海外宏观独立代理地址（explicit=True 且传空时显式禁用代理，不再回退 .env）。"""
        clean = (proxy_url or "").strip()
        if explicit:
            self._proxy_explicit = True
        if clean != self._proxy_url:
            self._proxy_url = clean
            self._direct_failed_until.clear()
            old = self._proxy_client
            self._proxy_client = None
            self._proxy_loop_id = None
            self._schedule_close_client(old)

    @property
    def proxy_url(self) -> str:
        if self._proxy_url:
            return self._proxy_url
        if self._proxy_explicit:
            return ""
        return (get_settings().global_macro_proxy or "").strip()

    def _ensure_direct(self) -> httpx.AsyncClient:
        cur_loop = self._current_loop_id()
        if (
            self._direct_client is None
            or self._direct_client.is_closed
            or (cur_loop is not None and self._direct_loop_id is not None and self._direct_loop_id != cur_loop)
        ):
            self._direct_client = create_direct_async_client(
                timeout_sec=12.0,
                connect_timeout_sec=4.0,
                max_connections=32,
                max_keepalive_connections=16,
                trust_env=False,
                headers={"Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8"},
            )
            self._direct_loop_id = cur_loop
        return self._direct_client

    def _ensure_proxy(self) -> httpx.AsyncClient | None:
        p_url = self.proxy_url
        if not p_url:
            return None
        cur_loop = self._current_loop_id()
        if (
            self._proxy_client is None
            or self._proxy_client.is_closed
            or (cur_loop is not None and self._proxy_loop_id is not None and self._proxy_loop_id != cur_loop)
        ):
            try:
                self._proxy_client = httpx.AsyncClient(
                    proxy=p_url,
                    timeout=httpx.Timeout(15.0, connect=5.0),
                    limits=httpx.Limits(max_connections=24, max_keepalive_connections=12, keepalive_expiry=45.0),
                    headers={
                        "User-Agent": BROWSER_USER_AGENT,
                        "Accept": "*/*",
                        "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
                        "Connection": "keep-alive",
                    },
                    follow_redirects=True,
                    trust_env=False,
                )
                self._proxy_loop_id = cur_loop
            except Exception:  # noqa: BLE001
                self._proxy_client = None
                self._proxy_loop_id = None
        return self._proxy_client

    async def get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout_sec: float = 12.0,
        allow_proxy: bool = True,
    ) -> tuple[httpx.Response, str]:
        """发起海外宏观 HTTP GET 请求，返回 `(response, transport_mode)`（`direct` 或 `proxy`）。"""
        from urllib.parse import urlparse

        host = (urlparse(url).hostname or "").lower()
        now = time.monotonic()
        t_obj = httpx.Timeout(timeout_sec, connect=min(4.5, timeout_sec))

        # 若该主机近期直连失败且用户已配独立代理，直接优先走代理避免重复等待超时
        proxy_cli = self._ensure_proxy() if allow_proxy else None
        if proxy_cli is not None and self._direct_failed_until.get(host, 0.0) > now:
            try:
                resp = await proxy_cli.get(url, params=params, headers=headers, timeout=t_obj)
                resp.raise_for_status()
                return resp, "proxy"
            except Exception:  # noqa: BLE001
                # 代理偶发失败时回落试一次直连
                pass

        # 默认第一优先级：无代理直连
        direct_cli = self._ensure_direct()
        try:
            resp = await direct_cli.get(url, params=params, headers=headers, timeout=t_obj)
            resp.raise_for_status()
            self._direct_failed_until.pop(host, None)
            return resp, "direct"
        except Exception as direct_exc:  # noqa: BLE001
            if proxy_cli is None:
                raise
            # 直连受阻且存在独立代理配置：记录该域名 15 分钟优先走代理并立即重试
            self._direct_failed_until[host] = time.monotonic() + 900.0
            try:
                resp = await proxy_cli.get(url, params=params, headers=headers, timeout=t_obj)
                resp.raise_for_status()
                return resp, "proxy"
            except Exception:  # noqa: BLE001
                raise direct_exc from None

    async def close(self) -> None:
        for attr in ("_direct_client", "_proxy_client"):
            cli = getattr(self, attr, None)
            setattr(self, attr, None)
            if cli is not None and not cli.is_closed:
                try:
                    await cli.aclose()
                except RuntimeError:
                    pass
        self._loop_id = None


global_macro_http_pool = GlobalMacroHttpPool()
