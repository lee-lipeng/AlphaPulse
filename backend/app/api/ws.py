"""集中式 WebSocket 实时行情与站内告警广播枢纽（/ws/market）。

架构升级（v2.0 MarketBroadcastHub）：
1. 合并全部在线客户端订阅的去重标的并集，后台仅由单一协程节拍拉取并向各客户端扇出切片，
   彻底消除多标签页/多客户端各自独立轮询导致的上游流量放大；
2. 每个客户端持有独立有界发送队列（maxsize=32）与单一写协程，杜绝 `pong` 与 `quotes` 并发 `send_json` 竞态；
3. 自动桥接全局 `event_bus`（`alert.*`），盘中预警/异动命中后毫秒级直推至前端顶栏通知铃铛。
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from loguru import logger

from app.container import get_container
from app.core.calendar import MarketSession, trading_calendar
from app.core.event_bus import DomainEvent, event_bus
from app.core.symbol import CORE_INDICES, normalize_symbol
from app.providers.router import AllProvidersFailedError

router = APIRouter()

# 单实例最大并发 WebSocket 订阅连接上限
MAX_WS_CONNECTIONS = 100


@dataclass
class _ClientSub:
    websocket: WebSocket
    symbols: list[str] = field(default_factory=lambda: list(CORE_INDICES.keys()))
    queue: asyncio.Queue[dict[str, Any]] = field(default_factory=lambda: asyncio.Queue(maxsize=32))


class MarketBroadcastHub:
    """单拉多推实时行情与实时告警事件广播枢纽。"""

    def __init__(self) -> None:
        self._clients: dict[int, _ClientSub] = {}
        self._next_id = 1
        self._bound_loop: asyncio.AbstractEventLoop | None = None
        self._lock: asyncio.Lock | None = None
        self._wake_event: asyncio.Event | None = None
        self._poller_task: asyncio.Task[None] | None = None
        self._bus_subscribed = False
        self._last_broadcast_source = ""
        self._broadcast_count = 0

    def _ensure_loop_primitives(self) -> tuple[asyncio.Lock, asyncio.Event]:
        """按当前运行事件循环按需绑定 Lock 与 Event，避免跨事件循环/测试复用死锁。"""
        loop = asyncio.get_running_loop()
        if self._bound_loop is not loop or self._lock is None or self._wake_event is None:
            self._bound_loop = loop
            self._lock = asyncio.Lock()
            self._wake_event = asyncio.Event()
            if self._poller_task is not None and not self._poller_task.done():
                self._poller_task.cancel()
            self._poller_task = None
            self._clients.clear()
        return self._lock, self._wake_event

    def _enqueue_drop_oldest(self, sub: _ClientSub, payload: dict[str, Any]) -> None:
        """非阻塞入队；若慢客户端积压则丢弃最旧一帧避免拖垮全站广播。"""
        if sub.queue.full():
            try:
                sub.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            sub.queue.put_nowait(payload)
        except asyncio.QueueFull:
            pass

    async def _on_bus_alert(self, event: DomainEvent) -> None:
        """接收站内 EventBus 告警并实时扇出至全部在线 WebSocket 客户端。"""
        if not self._clients:
            return
        msg = {
            "type": "alert",
            "topic": event.topic,
            "data": event.payload,
        }
        for sub in list(self._clients.values()):
            self._enqueue_drop_oldest(sub, msg)

    def can_accept(self) -> bool:
        """只读预检连接池是否仍有余量。"""
        return len(self._clients) < MAX_WS_CONNECTIONS

    async def register(self, websocket: WebSocket) -> tuple[int, _ClientSub] | None:
        """原子校验上限并登记新连接；首个连接接入时按需拉起共享轮询与事件桥接。"""
        lock, wake_event = self._ensure_loop_primitives()
        async with lock:
            if len(self._clients) >= MAX_WS_CONNECTIONS:
                return None
            cid = self._next_id
            self._next_id += 1
            sub = _ClientSub(websocket=websocket)
            self._clients[cid] = sub
            if not self._bus_subscribed:
                event_bus.subscribe("alert.*", self._on_bus_alert)
                self._bus_subscribed = True
            if self._poller_task is None or self._poller_task.done():
                self._poller_task = asyncio.create_task(self._poll_loop(), name="ws-broadcast-hub")
            wake_event.set()
            return cid, sub

    async def update_symbols(self, cid: int, symbols: list[str]) -> None:
        lock, wake_event = self._ensure_loop_primitives()
        async with lock:
            sub = self._clients.get(cid)
            if sub is not None:
                sub.symbols = symbols or list(CORE_INDICES.keys())
                wake_event.set()

    async def unregister(self, cid: int) -> None:
        lock, _ = self._ensure_loop_primitives()
        async with lock:
            self._clients.pop(cid, None)
            if not self._clients and self._poller_task is not None and not self._poller_task.done():
                self._poller_task.cancel()
                self._poller_task = None

    def get_stats(self) -> dict[str, Any]:
        """导出供系统诊断面板查看的 WS 枢纽运行指标。"""
        union_syms: set[str] = set()
        for sub in list(self._clients.values()):
            union_syms.update(sub.symbols)
        return {
            "active_connections": len(self._clients),
            "max_connections": MAX_WS_CONNECTIONS,
            "unique_subscribed_symbols": len(union_syms),
            "last_source": self._last_broadcast_source,
            "broadcast_ticks": self._broadcast_count,
        }

    async def _poll_loop(self) -> None:
        c = get_container()
        _, wake_event = self._ensure_loop_primitives()
        try:
            while True:
                wake_event.clear()
                subs = list(self._clients.values())
                if not subs:
                    break
                union_set: set[str] = set()
                for sub in subs:
                    union_set.update(sub.symbols)
                union_syms = sorted(union_set)

                if union_syms:
                    try:
                        quotes, source = await c.data_router.fetch_spot_quotes(union_syms)
                        self._last_broadcast_source = source
                        self._broadcast_count += 1
                        quote_map = {q.symbol: q.model_dump(mode="json") for q in quotes}
                        session_val = trading_calendar.get_session().value
                        is_live_val = trading_calendar.is_market_live()
                        for sub in list(self._clients.values()):
                            picked = [quote_map[s] for s in sub.symbols if s in quote_map]
                            self._enqueue_drop_oldest(
                                sub,
                                {
                                    "type": "quotes",
                                    "source": source,
                                    "session": session_val,
                                    "is_live": is_live_val,
                                    "items": picked,
                                },
                            )
                    except AllProvidersFailedError as exc:
                        warn_msg = {"type": "warning", "message": f"行情源暂时不可用: {exc}"}
                        for sub in list(self._clients.values()):
                            self._enqueue_drop_oldest(sub, warn_msg)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"WS 广播枢纽拉取异常: {exc}")

                cur_sess = trading_calendar.get_session()
                if trading_calendar.is_market_live():
                    interval = 1.5
                elif cur_sess == MarketSession.LUNCH_BREAK:
                    interval = 10.0
                else:
                    interval = 20.0
                try:
                    await asyncio.wait_for(wake_event.wait(), timeout=interval)
                except TimeoutError:
                    continue
        except asyncio.CancelledError:
            pass


ws_hub = MarketBroadcastHub()


def get_ws_hub_stats() -> dict[str, Any]:
    """返回全局 WebSocket 广播枢纽状态。"""
    return ws_hub.get_stats()


@router.websocket("/ws/market")
async def market_websocket(websocket: WebSocket) -> None:
    """实时行情与站内告警 WebSocket 长连接处理端点。"""
    if not ws_hub.can_accept():
        await websocket.close(code=1013, reason="实时行情连接数已达服务端上限，请稍后重试")
        return
    await websocket.accept()
    reg = await ws_hub.register(websocket)
    if reg is None:
        await websocket.close(code=1013, reason="实时行情连接数已达服务端上限，请稍后重试")
        return
    cid, sub = reg
    stop_event = asyncio.Event()

    async def _receiver() -> None:
        try:
            while not stop_event.is_set():
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if msg.get("action") == "subscribe" and isinstance(msg.get("symbols"), list):
                    valid: list[str] = []
                    for s in msg["symbols"][:120]:
                        try:
                            s_up = str(s).strip().upper()
                            is_idx = s_up in CORE_INDICES or s_up.startswith(("399", "899"))
                            valid.append(normalize_symbol(str(s), is_index=is_idx).standard)
                        except ValueError:
                            continue
                    await ws_hub.update_symbols(cid, valid)
                elif msg.get("action") == "ping":
                    ws_hub._enqueue_drop_oldest(sub, {"type": "pong"})
        except WebSocketDisconnect:
            stop_event.set()
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"WebSocket 接收协程结束: {exc}")
            stop_event.set()

    async def _writer() -> None:
        try:
            while not stop_event.is_set():
                try:
                    payload = await asyncio.wait_for(sub.queue.get(), timeout=1.0)
                except TimeoutError:
                    continue
                await websocket.send_json(payload)
        except WebSocketDisconnect:
            stop_event.set()
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"WebSocket 写协程结束: {exc}")
            stop_event.set()

    recv_task: asyncio.Task[None] | None = None
    write_task: asyncio.Task[None] | None = None
    try:
        recv_task = asyncio.create_task(_receiver())
        write_task = asyncio.create_task(_writer())
        await asyncio.wait({recv_task, write_task}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        stop_event.set()
        active_tasks = [t for t in (recv_task, write_task) if t is not None]
        for task in active_tasks:
            if not task.done():
                task.cancel()
        if active_tasks:
            await asyncio.gather(*active_tasks, return_exceptions=True)
        await ws_hub.unregister(cid)
