"""WebSocket 实时行情与事件推送枢纽（/ws/market）。

前端连接后可随时发送 JSON 订阅消息：
`{"action": "subscribe", "symbols": ["000001.SH", "600519.SH", "300750.SZ"]}`
后端以盘中 4 秒 / 休市 20 秒的自适应节拍，通过 DataRouter 批量拉取并增量推送给订阅客户端。
"""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from loguru import logger

from app.container import get_container
from app.core.calendar import MarketSession, trading_calendar
from app.core.symbol import CORE_INDICES, normalize_symbol
from app.providers.router import AllProvidersFailedError

router = APIRouter()

# 单实例最大并发 WebSocket 订阅连接上限（防异常客户端重连风暴耗尽连接/行情源配额）
MAX_WS_CONNECTIONS = 100
_active_ws_connections = 0


@router.websocket("/ws/market")
async def market_websocket(websocket: WebSocket) -> None:
    """实时行情 WebSocket 长连接处理端点。"""
    global _active_ws_connections
    if _active_ws_connections >= MAX_WS_CONNECTIONS:
        await websocket.close(code=1013, reason="实时行情连接数已达服务端上限，请稍后重试")
        return
    await websocket.accept()
    _active_ws_connections += 1
    c = get_container()
    subscribed_symbols: list[str] = list(CORE_INDICES.keys())
    stop_event = asyncio.Event()
    wake_event = asyncio.Event()

    async def _receiver() -> None:
        nonlocal subscribed_symbols
        try:
            while not stop_event.is_set():
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if msg.get("action") == "subscribe" and isinstance(msg.get("symbols"), list):
                    valid: list[str] = []
                    for s in msg["symbols"][:100]:
                        try:
                            s_up = str(s).strip().upper()
                            is_idx = s_up in CORE_INDICES or s_up.startswith("399")
                            valid.append(normalize_symbol(str(s), is_index=is_idx).standard)
                        except ValueError:
                            continue
                    subscribed_symbols = valid or list(CORE_INDICES.keys())
                    # 收到新订阅列表后立即唤醒推送协程，避免休市时段等待 20 秒
                    wake_event.set()
                elif msg.get("action") == "ping":
                    await websocket.send_json({"type": "pong"})
        except WebSocketDisconnect:
            stop_event.set()
            wake_event.set()
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"WebSocket 接收协程结束: {exc}")
            stop_event.set()
            wake_event.set()

    async def _sender() -> None:
        try:
            while not stop_event.is_set():
                wake_event.clear()
                if subscribed_symbols:
                    try:
                        quotes, source = await c.data_router.fetch_spot_quotes(subscribed_symbols)
                        await websocket.send_json(
                            {
                                "type": "quotes",
                                "source": source,
                                "session": trading_calendar.get_session().value,
                                "is_live": trading_calendar.is_market_live(),
                                "items": [q.model_dump(mode="json") for q in quotes],
                            }
                        )
                    except AllProvidersFailedError as exc:
                        await websocket.send_json(
                            {"type": "warning", "message": f"行情源暂时不可用: {exc}"}
                        )
                cur_sess = trading_calendar.get_session()
                if trading_calendar.is_market_live():
                    # 集合竞价与连续交易时段采用 1.5s 极速节拍，对齐证券软件与盯盘插件实时跳价体验
                    interval = 1.5
                elif cur_sess == MarketSession.LUNCH_BREAK:
                    interval = 10.0
                else:
                    interval = 20.0
                try:
                    await asyncio.wait_for(wake_event.wait(), timeout=interval)
                except TimeoutError:
                    continue
        except WebSocketDisconnect:
            stop_event.set()
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"WebSocket 推送协程结束: {exc}")
            stop_event.set()

    recv_task = asyncio.create_task(_receiver())
    send_task = asyncio.create_task(_sender())
    try:
        await asyncio.gather(recv_task, send_task)
    finally:
        _active_ws_connections = max(0, _active_ws_connections - 1)
        stop_event.set()
        for task in (recv_task, send_task):
            if not task.done():
                task.cancel()
