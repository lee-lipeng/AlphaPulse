"""AlphaPulse CLI 入口（支持后端 Web 服务启动与标准 MCP stdio 服务子命令）。

用法：
- `alphapulse [--host 127.0.0.1] [--port 18000] [--reload]`  —— 启动 FastAPI 后端服务
- `alphapulse mcp-stdio [--url http://127.0.0.1:18000/api/v1/mcp/rpc]` —— 以标准 MCP stdio 协议运行
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Callable

import uvicorn
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import get_settings


def _run_mcp_stdio_cli(argv: list[str]) -> None:
    settings = get_settings()
    default_url = settings.mcp_rpc_url
    parser = argparse.ArgumentParser(
        prog="alphapulse mcp-stdio",
        description="以标准 MCP stdio 协议对外暴露 AlphaPulse 全量投研数据工具",
    )
    parser.add_argument(
        "--url",
        default=default_url,
        help=f"已运行的 AlphaPulse HTTP MCP 端点地址（默认 {default_url}）",
    )
    parser.add_argument(
        "--api-key",
        default=settings.external_api_key or "",
        help="可选：外部访问密钥（当服务端配置了 ALPHAPULSE_EXTERNAL_API_KEY 时填写）",
    )
    args = parser.parse_args(argv)

    from app.mcp.stdio import run_mcp_stdio

    asyncio.run(
        run_mcp_stdio(
            rpc_url=args.url,
            api_key=args.api_key,
        )
    )


def _parent_pipe_open(fd: int) -> Callable[[], bool]:
    """宿主只持有写端，关闭或异常退出时子进程应检测到 EOF。"""
    if os.name != "nt":
        os.set_blocking(fd, False)

        def poll() -> bool:
            try:
                return bool(os.read(fd, 64))
            except BlockingIOError:
                return True

        return poll

    # Rust 创建的只读管道不一定授予 FILE_WRITE_ATTRIBUTES。用只读探测代替修改管道模式，
    # 避免在后台线程阻塞读取 stdin 影响 Windows 数值库初始化。
    import ctypes
    import msvcrt
    from ctypes import wintypes

    handle = msvcrt.get_osfhandle(fd)
    peek = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
    peek.argtypes = (
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
        wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD,
    )
    peek.restype = wintypes.BOOL

    def poll_windows() -> bool:
        available = wintypes.DWORD()
        if not peek(handle, None, 0, None, ctypes.byref(available), None):
            error = ctypes.get_last_error()
            if error in (109, 232, 233):  # 管道已断、正在关闭、对端已断开
                return False
            raise ctypes.WinError(error)
        return not available.value or bool(os.read(fd, min(64, available.value)))

    return poll_windows


class _ManagedApplication:
    """宿主退出时通知长连接收尾，仅中断未响应的只读请求，保留提交与作业。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._shutdown = asyncio.Event()
        self._pending: dict[asyncio.Task, Scope] = {}
        self._interrupted: set[asyncio.Task] = set()

    def stop(self) -> None:
        if self._shutdown.is_set():
            return
        self._shutdown.set()
        for task, scope in self._pending.items():
            extra = getattr(scope.get("route"), "openapi_extra", None) or {}
            if extra.get("x-effect") in {"query", "compute"} and not task.cancelling():
                self._interrupted.add(task)
                task.cancel()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in {"http", "websocket"}:
            # 每个托管服务独立发信号，不影响同进程中的其他 ASGI 应用。
            scope.setdefault("state", {})["managed_shutdown"] = self._shutdown
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def unavailable() -> None:
            response = JSONResponse(
                {"detail": "桌面服务正在关闭，请在启动后重试"},
                status_code=503, headers={"Retry-After": "1"},
            )
            await response(scope, receive, send)

        if self._shutdown.is_set():
            await unavailable()
            return
        task = asyncio.current_task()
        assert task is not None
        self._pending[task] = scope

        async def send_response(message: Message) -> None:
            if message["type"] == "http.response.start":
                self._pending.pop(task, None)
            await send(message)

        try:
            await self.app(scope, receive, send_response)
        except asyncio.CancelledError:
            if task not in self._interrupted or task not in self._pending:
                raise
            await unavailable()
        finally:
            self._pending.pop(task, None)
            self._interrupted.discard(task)


def main() -> None:
    """启动 AlphaPulse 后端服务或 MCP stdio 桥接器。"""
    if len(sys.argv) >= 2 and sys.argv[1] == "backfill-execution":
        from app.engines.execution_history import main as backfill_execution

        backfill_execution(sys.argv[2:])
        return
    if len(sys.argv) >= 2 and sys.argv[1] == "mcp-stdio":
        _run_mcp_stdio_cli(sys.argv[2:])
        return

    settings = get_settings()
    parser = argparse.ArgumentParser(prog="alphapulse", description="AlphaPulse A股智能投研工作台")
    parser.add_argument("--host", default=settings.host, help="监听主机地址")
    parser.add_argument("--port", type=int, default=settings.port, help="监听端口")
    parser.add_argument("--reload", action="store_true", help="开发模式自动热重载")
    parser.add_argument("--managed-stdin", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--log-level",
        default="info",
        choices=["critical", "error", "warning", "info", "debug"],
        help="Uvicorn 日志级别",
    )
    args = parser.parse_args()

    # 重载子进程会重新读取设置，保持 MCP 客户端示例与实际监听地址一致。
    if (args.host, args.port) != (settings.host, settings.port):
        os.environ["ALPHAPULSE_HOST"] = args.host
        os.environ["ALPHAPULSE_PORT"] = str(args.port)
        get_settings.cache_clear()

    if args.managed_stdin:
        if args.reload:
            parser.error("桌面托管模式不支持自动重载")
        from app.main import app

        managed = _ManagedApplication(app)
        server = uvicorn.Server(
            uvicorn.Config(
                managed, host=args.host, port=args.port,
                log_level=args.log_level, timeout_graceful_shutdown=5,
            )
        )

        async def serve_managed() -> None:
            parent_open = _parent_pipe_open(0)
            service = asyncio.create_task(server.serve())
            try:
                while not service.done() and parent_open():
                    await asyncio.sleep(0.25)
            finally:
                managed.stop()
                server.should_exit = True
                await service

        asyncio.run(serve_managed())
        return

    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level=args.log_level,
    )


if __name__ == "__main__":
    main()
