"""桌面托管服务退出时，保护变更并收回共享行情查询和阻塞的备源会话。"""

from __future__ import annotations

import asyncio
import io
import json
import subprocess
import sys
from datetime import date
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, Request

from app.cli import _ManagedApplication
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.providers.base import BaseDataProvider, DataCapability
from app.providers.builtin._baostock_session import serve
from app.providers.builtin.baostock_provider import BaostockProvider
from app.providers.router import DataRouter


async def test_managed_stop_interrupts_only_observations():
    app = FastAPI()
    started = asyncio.Event()
    release = asyncio.Event()
    entered = 0

    async def handle():
        nonlocal entered
        entered += 1
        if entered == 5:
            started.set()
        await release.wait()
        return {"ok": True}

    for effect in ("query", "compute", "command", "job", "manual"):
        extra = {"x-effect": effect} if effect != "manual" else None
        app.add_api_route(f"/{effect}", handle, methods=["POST"], openapi_extra=extra)
    managed = _ManagedApplication(app)
    async with httpx.AsyncClient(
        base_url="http://localhost", transport=httpx.ASGITransport(app=managed)
    ) as client:
        calls = [
            asyncio.create_task(client.post("/" + effect))
            for effect in ("query", "compute", "command", "job", "manual")
        ]
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            managed.stop()
            managed.stop()
            for task in calls[:2]:
                result = await asyncio.wait_for(task, timeout=2)
                assert result.status_code == 503 and result.headers["Retry-After"] == "1"
            assert all(not task.done() for task in calls[2:])
            assert (await client.post("/command")).status_code == 503
            assert entered == 5
        finally:
            release.set()
            results = await asyncio.gather(*calls, return_exceptions=True)
        assert all(response.json() == {"ok": True} for response in results[2:])
    assert not managed._pending and not managed._interrupted


async def test_managed_stop_does_not_send_headers_twice():
    messages = []

    async def endpoint(scope, receive, send):
        scope["route"] = SimpleNamespace(openapi_extra={"x-effect": "query"})
        await send({"type": "http.response.start", "status": 200})
        managed.stop()
        await asyncio.sleep(0)
        await send({"type": "http.response.body", "body": b"ok"})

    async def send(message):
        messages.append(message["type"])

    managed = _ManagedApplication(endpoint)
    await managed({"type": "http"}, None, send)
    assert messages == ["http.response.start", "http.response.body"]


async def test_managed_stop_closes_market_socket_and_inflight_sse(monkeypatch):
    """通过 ASGI 握手与 SSE 首帧后通知退出，不能等到心跳周期结束。"""
    from unittest.mock import AsyncMock

    from fastapi.responses import StreamingResponse

    from app.api import ws
    from app.api.sse_utils import sse_stream_with_heartbeat

    app = FastAPI()
    app.include_router(ws.router)
    managed = _ManagedApplication(app)
    hub = ws.MarketBroadcastHub()
    monkeypatch.setattr(ws, "ws_hub", hub)
    monkeypatch.setattr(ws, "get_container", lambda: SimpleNamespace(settings=None))
    monkeypatch.setattr(hub, "_bus_subscribed", True)
    monkeypatch.setattr(hub, "_poll_loop", AsyncMock())
    accepted, streaming, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()
    messages = []

    async def source():
        try:
            yield "data: first\n\n"
            streaming.set()
            await asyncio.Event().wait()
        finally:
            closed.set()

    @app.get("/events")
    async def events(request: Request):
        return StreamingResponse(
            sse_stream_with_heartbeat(source(), request=request, heartbeat_interval=60),
            media_type="text/event-stream",
        )

    incoming = asyncio.Queue()
    incoming.put_nowait({"type": "websocket.connect"})

    async def record(message):
        messages.append(message)
        if message["type"] == "websocket.accept":
            accepted.set()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=managed), base_url="http://localhost"
    ) as client:
        socket = asyncio.create_task(managed({
            "type": "websocket", "path": "/ws/v1/market", "headers": [], "query_string": b"",
            "scheme": "ws", "server": ("localhost", 80),
        }, incoming.get, record))
        stream = asyncio.create_task(client.get("/events"))
        try:
            await asyncio.wait_for(asyncio.gather(accepted.wait(), streaming.wait()), 3)
            managed.stop()
            _, response = await asyncio.wait_for(asyncio.gather(socket, stream), 1.5)
            assert messages[-1]["type"] == "websocket.close" and messages[-1]["code"] == 1001
            assert hub.get_stats()["active_connections"] == 0
            assert response.text == "data: first\n\n"
            assert closed.is_set()
        finally:
            socket.cancel()
            stream.cancel()
            await asyncio.gather(socket, stream, return_exceptions=True)


async def test_router_closes_shared_reads_only_when_service_stops(monkeypatch):
    router = DataRouter(PluginManager())
    started, stopped = asyncio.Event(), asyncio.Event()

    async def pending(*args, **kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(router, "_execute_with_failover", pending)
    day = date(2026, 12, 31)
    caller = asyncio.create_task(router.fetch_daily_bars("600519.SH", day, day))
    await asyncio.wait_for(started.wait(), timeout=2)
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    assert not stopped.is_set()
    assert len(router._daily_inflight) == 1
    await router.close_all()
    assert stopped.is_set()
    assert not router._daily_inflight


def test_baostock_worker_reuses_login_and_discards_partial_pages():
    calls = []

    def query(code):
        state = SimpleNamespace(error_code="0", error_msg="")
        page = iter([True, False])

        def advance():
            if next(page):
                return True
            if code == "partial":
                state.error_code, state.error_msg = "1", "分页中断"
            return False

        state.next = advance
        state.get_row_data = lambda: [code]
        return state

    def login():
        calls.append("login")
        return SimpleNamespace(error_code="0")

    client = SimpleNamespace(
        login=login, logout=lambda: calls.append("logout"), query_history_k_data_plus=query
    )
    requests = io.BytesIO(b'{"code":"ok"}\n{"code":"partial"}\n')
    responses = io.BytesIO()
    serve(client, requests, responses)
    assert calls == ["login", "logout"]
    success, error = map(json.loads, responses.getvalue().splitlines())
    assert success == {"rows": [["ok"]]}
    assert "分页中断" in error["error"] and "rows" not in error


@pytest.mark.parametrize("code,denied", [("10001011", True), ("10001006", True), ("10002007", False)])
async def test_baostock_login_failure_routes_queued_requests_by_scope(monkeypatch, code, denied):
    """账号被拒时整批只登录一次。普通网络错误保留后续请求重新登录的机会。"""
    client = SimpleNamespace(login=lambda: SimpleNamespace(error_code=code, error_msg="模拟登录失败"))
    output = io.BytesIO()
    serve(client, io.BytesIO(b"{}\n"), output)
    reply = output.getvalue()
    assert json.loads(reply)["access_denied"] is denied

    class Fallback(BaseDataProvider):
        provider_id = "fallback"
        capabilities = BaostockProvider.capabilities

    manager = PluginManager()
    provider = BaostockProvider()
    fallback = Fallback()
    for item in (provider, fallback):
        manager.register(PluginDescriptor(
            plugin_id=item.provider_id, name=item.provider_id, category=PluginCategory.PROVIDER, instance=item
        ))
    router = DataRouter(manager)
    sessions = []

    async def start():
        reader = asyncio.StreamReader()
        reader.feed_data(reply)
        writer = SimpleNamespace(write=lambda _: None, drain=lambda: asyncio.sleep(0), close=lambda: None)
        session = SimpleNamespace(stdin=writer, stdout=reader, returncode=0)
        sessions.append(session)
        return session

    monkeypatch.setattr(provider, "_start_session", start)
    day = date(2026, 12, 31)

    async def query(source):
        if source is fallback:
            return "ok"
        await source.fetch_daily_bars("600519.SH", day, day)
        pytest.fail("被拒的登录不能返回行情")

    results = await asyncio.gather(*(
        router._execute_with_failover(cap, query) for cap in (DataCapability.DAILY_BAR, DataCapability.INDEX_DAILY_BAR)
    ))
    assert results == [("ok", "fallback")] * 2
    assert len(sessions) == (1 if denied else 2)
    assert (router.get_provider(provider.provider_id) is None) is denied
    for cap in provider.capabilities:
        assert (provider not in router.get_candidates(cap)) is denied
    health = router.get_health_snapshot()[0]["health"]
    assert code in health["last_error"]
    assert health["state"] == ("open" if denied else "closed")
    assert set(health["capability_states"].values()) == {health["state"]}
    router.reset_breaker(provider.provider_id)
    assert router.get_provider(provider.provider_id) is provider
    assert router.get_health_snapshot()[0]["health"]["state"] == "closed"
    await provider.close()


async def test_baostock_cancellation_reaps_blocked_session_and_allows_retry(monkeypatch):
    provider = BaostockProvider()
    processes = []
    started = asyncio.Event()
    script = """
import json, sys, time
for line in sys.stdin:
    params = json.loads(line)
    if params["code"] == "sh.600519":
        time.sleep(30)
    row = ["2026-12-31", "10", "12", "9", "11", "100", "1100", "1", "2.5"]
    print(json.dumps({"rows": [row]}))
"""

    async def launch():
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-B", "-u", "-c", script,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        processes.append(child)
        started.set()
        return child

    monkeypatch.setattr(provider, "_start_session", launch)
    day = date(2026, 12, 31)
    first = asyncio.create_task(provider.fetch_daily_bars("600519.SH", day, day))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        queued = asyncio.create_task(provider.fetch_daily_bars("000001.SZ", day, day))
        await asyncio.sleep(0)
        assert len(processes) == 1
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(first, timeout=3)
        assert processes[0].returncode is not None
        result = await asyncio.wait_for(queued, timeout=5)
        assert result[0].symbol == "000001.SZ" and result[0].turnover_rate == 2.5
        index = await provider.fetch_daily_bars("000300.SH", day, day, is_index=True)
        assert index[0].symbol == "000300.SH" and index[0].turnover_rate is None
        assert len(processes) == 2
    finally:
        await provider.close()
    assert processes[-1].returncode == 0


async def test_sqlite_duplicate_cancel_does_not_lose_connection_shutdown(tmp_path):
    """在 SQL 尚未返回、驱动正在异步关闭时再次取消，两个清理路径必须都能退出。"""
    import threading

    from sqlalchemy import text

    from app.storage.db import DatabaseManager

    db = DatabaseManager("sqlite+aiosqlite:///" + (tmp_path / "interrupt.db").as_posix())
    await db.initialize()
    loop = asyncio.get_running_loop()
    executing = asyncio.Event()
    closing = asyncio.Event()
    release = threading.Event()
    cleanup = None

    def slow_sql():
        loop.call_soon_threadsafe(executing.set)
        release.wait(5)
        return 1

    def configure(connection):
        driver = connection.connection.driver_connection
        close = driver.close

        async def watch_close():
            nonlocal cleanup
            cleanup = asyncio.current_task()
            closing.set()
            await close()

        driver.close = watch_close
        connection.connection.create_function("slow_sql", 0, slow_sql)

    async def read():
        async with db.session() as session:
            await (await session.connection()).run_sync(configure)
            await session.scalar(text("SELECT slow_sql()"))

    task = asyncio.create_task(read())
    try:
        await asyncio.wait_for(executing.wait(), timeout=3)
        task.cancel()
        await asyncio.wait_for(closing.wait(), timeout=3)
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=3)
        assert cleanup is not None
        if cleanup is not task:
            await asyncio.wait_for(cleanup, timeout=3)
        async with db.session() as session:
            await session.execute(text("CREATE TABLE reopened (v INTEGER)"))
            await session.execute(text("INSERT INTO reopened VALUES (7)"))
        async with db.session() as session:
            assert await session.scalar(text("SELECT v FROM reopened")) == 7
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await db.close()
