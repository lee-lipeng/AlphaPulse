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


async def get_json_with_host_failover(
    client: httpx.AsyncClient,
    rotator: MultiHostRotator,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    per_try_timeout: float = 3.2,
    max_attempts: int = 3,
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
            rotator.mark_success(host)
            return data
        except Exception as exc:  # noqa: BLE001
            rotator.mark_failure(host)
            last_exc = exc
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
