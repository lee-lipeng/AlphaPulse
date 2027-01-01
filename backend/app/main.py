"""FastAPI 应用主入口。"""

from __future__ import annotations

import time as _time
import uuid as _uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from sqlalchemy.exc import IntegrityError
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import API_PREFIX, __version__
from app.api.sse_utils import SanitizedJSONResponse
from app.api.v1 import (
    agents,
    ai,
    evolution,
    global_macro,
    intraday,
    market,
    mcp,
    notify,
    options,
    overview,
    research,
    short_term,
    system,
    tools,
    watchlist,
)
from app.api.ws import router as ws_router
from app.container import get_container
from app.core.config import get_settings
from app.core.instance import primary_instance
from app.core.net_guard import check_external_api_key
from app.providers.router import AllProvidersFailedError


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """管理后端微内核启动与优雅关闭生命周期。"""
    with primary_instance(get_settings().data_dir):
        container = get_container()
        from app.operations.jobs import Worker

        await container.startup()
        worker = Worker(container)
        try:
            await worker.start()
            yield
        finally:
            try:
                await worker.stop()
            finally:
                await container.shutdown()


def create_app() -> FastAPI:
    """构建并返回 FastAPI 实例（便于测试、单进程托管与容器化部署）。"""
    settings = get_settings()
    show_docs = settings.enable_docs or settings.debug

    async def require_access(request: Request) -> None:
        """仅显式发布的只读契约可使用外部凭据，其他入口默认要求交互身份。"""
        if request.state.access_error is None or is_health_probe(request):
            return
        metadata = getattr(request.scope["route"], "openapi_extra", None) or {}
        if metadata.get("x-external") and ((settings.external_api_key or "").strip() or not settings.ui_key):
            return
        raise request.state.access_error

    def is_health_probe(request: Request) -> bool:
        return request.method == "GET" and request.url.path == f"{API_PREFIX}/system/health"

    app = FastAPI(
        title="AlphaPulse API",
        version=__version__,
        description="全维度 A 股市场智能投研与交易决策工作台后端服务",
        docs_url="/docs" if show_docs else None,
        redoc_url="/redoc" if show_docs else None,
        openapi_url="/openapi.json" if show_docs else None,
        default_response_class=SanitizedJSONResponse,
        lifespan=lifespan,
    )

    # 配置外部密钥后，新增读写入口默认都需要验证。仅保留健康探针。
    def authorize(request: Request) -> Response | None:
        req_id = (request.headers.get("x-request-id") or "").strip() or _uuid.uuid4().hex[:12]
        request.state.request_id = req_id
        request.state.started_at = _time.perf_counter()

        expected_key = (settings.external_api_key or "").strip()
        if expected_key and request.method != "OPTIONS":
            path = request.url.path
            if path.startswith("/api/") and not is_health_probe(request):
                if not check_external_api_key(
                    expected_key,
                    authorization=request.headers.get("authorization"),
                    x_api_key=request.headers.get("x-api-key"),
                ):
                    return SanitizedJSONResponse(
                        status_code=401,
                        content={
                            "ok": False,
                            "code": "UNAUTHORIZED",
                            "detail": "未授权访问：请携带有效的 Authorization: Bearer 或 X-API-Key",
                            "request_id": req_id,
                        },
                        headers={"X-Request-ID": req_id},
                    )

        return None

    def inject_headers(headers: MutableHeaders, req_id: str, elapsed_ms: int) -> None:
        headers.setdefault("X-Request-ID", req_id)
        headers.setdefault("X-Response-Time-Ms", str(elapsed_ms))
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")

    class RequestMiddleware:
        """直接转发响应流，统一附加请求追踪头。"""

        def __init__(self, app: ASGIApp) -> None:
            self.app = app

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return

            request = Request(scope, receive)
            denied = authorize(request)
            if denied is not None:
                await denied(scope, receive, send)
                return

            from app.operations.results import reference

            async def send_response(message: Message) -> None:
                if message["type"] == "http.response.start":
                    elapsed = int((_time.perf_counter() - request.state.started_at) * 1000)
                    headers = MutableHeaders(scope=message)
                    inject_headers(headers, request.state.request_id, elapsed)
                    if request.url.path.startswith(f"{API_PREFIX}/"):
                        # 交互数据和公开结果可能共享路径，不能跨登录态复用浏览器缓存。
                        headers["Cache-Control"] = "private, no-store"
                        if request.headers.get("x-ap-session"):
                            headers["X-AP-Access"] = "interactive" if owner else "public"
                    if reference.get() and message["status"] == 200:
                        headers["X-AP-Result"] = reference.get()
                await send(message)

            from fastapi import HTTPException

            from app.operations.actions import current_owner, interactive_owner
            from app.operations.scope import public_only

            request.state.access_error = None
            try:
                owner = interactive_owner(request)
            except HTTPException as exc:
                request.state.access_error = exc
                owner = ""
            # SSE 心跳逐条创建子任务。由父请求管理上下文，避免跨任务重置令牌。
            token = current_owner.set(owner)
            policy = public_only.set(not owner)
            ref_token = reference.set("")
            try:
                await self.app(scope, receive, send_response)
            finally:
                reference.reset(ref_token)
                public_only.reset(policy)
                current_owner.reset(token)

    app.add_middleware(RequestMiddleware)

    # 跨域客户端也需要读取鉴权失败的状态码与错误详情。
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        expose_headers=["X-AP-Result", "X-AP-Access", "X-Request-ID"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AllProvidersFailedError)
    async def providers_failed_handler(
        request: Request, exc: AllProvidersFailedError
    ) -> JSONResponse:
        """数据源全链路降级失败时统一返回 503，避免暴露 500 内部错误。"""
        req_id = getattr(request.state, "request_id", "")
        logger.warning(f"上游数据源全部不可用 [{request.method} {request.url.path}]: {exc}")
        return SanitizedJSONResponse(
            status_code=503,
            content={
                "ok": False,
                "code": "PROVIDER_UNAVAILABLE",
                "detail": str(exc),
                "request_id": req_id,
            },
        )

    @app.exception_handler(ValueError)
    async def value_error_handler(request: Request, exc: ValueError) -> JSONResponse:
        """参数校验或证券代码格式非法时统一返回 400（排除 JSON NaN/Inf 内部序列化错误）。"""
        req_id = getattr(request.state, "request_id", "")
        if "Out of range float" in str(exc):
            logger.exception(f"JSON 浮点序列化异常 [{request.method} {request.url.path}]: {exc}")
            detail = (
                str(exc)
                if (settings.debug or settings.env != "production")
                else "服务内部数值序列化错误"
            )
            return SanitizedJSONResponse(
                status_code=500,
                content={
                    "ok": False,
                    "code": "SERIALIZATION_ERROR",
                    "detail": detail,
                    "request_id": req_id,
                },
            )
        return SanitizedJSONResponse(
            status_code=400,
            content={
                "ok": False,
                "code": "VALIDATION_ERROR",
                "detail": str(exc),
                "request_id": req_id,
            },
        )

    @app.exception_handler(IntegrityError)
    async def integrity_error_handler(request: Request, exc: IntegrityError) -> JSONResponse:
        """数据库唯一约束冲突时统一返回 409。"""
        req_id = getattr(request.state, "request_id", "")
        logger.warning(f"数据唯一性冲突 [{request.method} {request.url.path}]: {exc}")
        return SanitizedJSONResponse(
            status_code=409,
            content={
                "ok": False,
                "code": "CONFLICT",
                "detail": "目标记录已存在或违反唯一性约束",
                "request_id": req_id,
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        """生产环境统一兜底未捕获异常，记录服务端日志并附带合法 CORS 头避免桌面端退化为 Failed to fetch。"""
        req_id = getattr(request.state, "request_id", "")
        logger.exception(f"未捕获服务端异常 [{request.method} {request.url.path}]: {exc}")
        detail = (
            str(exc)
            if (settings.debug or settings.env != "production")
            else "服务内部错误，请查看服务端日志"
        )
        headers: dict[str, str] = {}
        origin = request.headers.get("origin")
        if origin and origin in settings.cors_origins:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Credentials"] = "true"
            headers["Vary"] = "Origin"
        return SanitizedJSONResponse(
            status_code=500,
            content={"ok": False, "code": "INTERNAL_ERROR", "detail": detail, "request_id": req_id},
            headers=headers,
        )

    from app.operations import routes

    # 交互权限只应用于 HTTP 业务路由。浏览器文档导航还没有会话头，
    # WebSocket 则由握手协议独立认证，不能依赖 HTTP Request 参数。
    for router in (
        routes(),
        overview.router,
        market.router,
        intraday.router,
        short_term.router,
        research.router,
        global_macro.router,
        options.router,
        agents.router,
        evolution.router,
        mcp.router,
        tools.router,
        watchlist.router,
        ai.router,
        notify.router,
        system.router,
    ):
        app.include_router(router, prefix=API_PREFIX, dependencies=[Depends(require_access)])
    app.include_router(ws_router)

    # 可选：若显式指定 ALPHAPULSE_STATIC_DIR（如前端构建产物 frontend/dist），支持单服务一体托管 SPA
    if settings.static_dir is not None:
        static_root = Path(settings.static_dir).resolve()
        assets_dir = static_root / "assets"
        index_html = static_root / "index.html"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")
        if index_html.is_file():

            @app.get("/{full_path:path}", include_in_schema=False)
            async def spa_fallback(full_path: str) -> Response:
                if full_path.startswith(("api/", "ws/")):
                    return JSONResponse(status_code=404, content={"detail": "Not Found"})
                candidate = (static_root / full_path).resolve()
                if full_path and candidate.is_file() and candidate.is_relative_to(static_root):
                    return FileResponse(candidate)
                return FileResponse(index_html)

    return app


app = create_app()
