"""FastAPI 应用主入口。"""

from __future__ import annotations

import time as _time
import uuid as _uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from sqlalchemy.exc import IntegrityError
from starlette.datastructures import MutableHeaders
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import __version__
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
from app.core.net_guard import check_external_api_key
from app.providers.router import AllProvidersFailedError


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """管理后端微内核启动与优雅关闭生命周期。"""
    container = get_container()
    await container.startup()
    try:
        yield
    finally:
        await container.shutdown()


def create_app() -> FastAPI:
    """构建并返回 FastAPI 实例（便于测试、单进程托管与容器化部署）。"""
    settings = get_settings()
    show_docs = settings.enable_docs or settings.debug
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

    # 配置 ALPHAPULSE_EXTERNAL_API_KEY 时：
    # 1. 所有写操作（POST/PUT/PATCH/DELETE）一律要求鉴权；
    # 2. 以下含敏感隐私/AI推理/外部集成/系统诊断的只读路由同样要求鉴权（保留 /api/v1/system/health 供探针检查）。
    _PUBLIC_GET_ALLOWLIST = ("/api/v1/system/health",)
    _PROTECTED_READ_PREFIXES = (
        "/api/v1/tools",
        "/api/v1/mcp",
        "/api/v1/system/plugins",
        "/api/v1/system/backup",
        "/api/v1/system/providers",
        "/api/v1/system/diagnostics",
        "/api/v1/system/runtime-config",
        "/api/v1/system/lake-health",
        "/api/v1/ai",
        "/api/v1/agents",
        "/api/v1/intraday",
        "/api/v1/notify",
        "/api/v1/research/portfolio",
        "/api/v1/research/trade-plan",
        "/api/v1/research/review",
        "/api/v1/short-term/review",
        "/api/v1/short-term/journal",
        "/api/v1/short-term/pre-market-plan",
        "/api/v1/short-term/battle-plan",
        "/api/v1/watchlist",
        "/api/v1/overview/personal",
        "/api/v1/market/command-deck",
        "/api/v1/global-macro/network-config",
        "/api/v1/global-macro/sync",
        "/api/v1/global-macro/alerts",
        "/api/v1/global-macro/ic-debate",
        "/api/v1/evolution",
    )

    def authorize(request: Request) -> Response | None:
        req_id = (request.headers.get("x-request-id") or "").strip() or _uuid.uuid4().hex[:12]
        request.state.request_id = req_id
        request.state.started_at = _time.perf_counter()

        expected_key = (settings.external_api_key or "").strip()
        if expected_key and request.method != "OPTIONS":
            path = request.url.path
            is_api = path.startswith("/api/")
            is_public_health = request.method == "GET" and path in _PUBLIC_GET_ALLOWLIST
            is_write = request.method in ("POST", "PUT", "PATCH", "DELETE")
            is_protected_read = any(
                path == p or path.startswith(f"{p}/") for p in _PROTECTED_READ_PREFIXES
            )
            if is_api and not is_public_health and (is_write or is_protected_read):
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

    async def wrap_envelope(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        req_id = request.state.request_id
        response = await call_next(request)
        elapsed_ms = int((_time.perf_counter() - request.state.started_at) * 1000)

        # 可选标准信封协商：携带 X-Api-Envelope: v2 时自动将标准 JSON 响应包装为 ApiResponse 信封
        if (
            request.headers.get("x-api-envelope", "").strip().lower() == "v2"
            and request.url.path.startswith("/api/v1/")
            and not request.url.path.startswith("/api/v1/mcp")
            and "application/json" in (response.headers.get("content-type") or "").lower()
            and not response.headers.get("content-encoding")
            and 200 <= response.status_code < 300
        ):
            import json as _json

            from app.schemas.common import make_response_meta

            original = response
            body_bytes = b"".join([chunk async for chunk in response.body_iterator])  # type: ignore[attr-defined]
            try:
                parsed = _json.loads(body_bytes.decode("utf-8"))
                if not (isinstance(parsed, dict) and "ok" in parsed and "meta" in parsed and "data" in parsed):
                    meta = make_response_meta(
                        request_id=req_id,
                        source=str(parsed.get("source")) if isinstance(parsed, dict) and parsed.get("source") else None,
                        degraded=bool(parsed.get("degraded")) if isinstance(parsed, dict) else False,
                        latency_ms=elapsed_ms,
                    )
                    wrapped = {
                        "ok": True,
                        "code": "OK",
                        "message": "",
                        "data": parsed,
                        "meta": meta.model_dump(),
                    }
                    response = SanitizedJSONResponse(status_code=response.status_code, content=wrapped)
                else:
                    response = SanitizedJSONResponse(status_code=response.status_code, content=parsed)
            except Exception:  # noqa: BLE001
                response = Response(
                    content=body_bytes,
                    status_code=response.status_code,
                    media_type=response.media_type,
                )
            # 保留跨域、缓存、重复 Set-Cookie 等响应头，内容长度由新响应重新计算。
            response.raw_headers = [
                (k, v) for k, v in original.raw_headers if k.lower() not in {b"content-length", b"etag"}
            ] + [(b"content-length", str(len(response.body)).encode())]
            response.headers.add_vary_header("X-Api-Envelope")

        return response

    def inject_headers(headers: MutableHeaders, req_id: str, elapsed_ms: int) -> None:
        headers.setdefault("X-Request-ID", req_id)
        headers.setdefault("X-Response-Time-Ms", str(elapsed_ms))
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )

    class RequestMiddleware:
        """普通请求仅拦截响应头。只为主动协商信封的请求建立响应体读取通道。"""

        def __init__(self, app: ASGIApp) -> None:
            self.app = app
            self.envelope = BaseHTTPMiddleware(app, dispatch=wrap_envelope)

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return

            request = Request(scope, receive)
            denied = authorize(request)
            if denied is not None:
                await denied(scope, receive, send)
                return

            async def send_response(message: Message) -> None:
                if message["type"] == "http.response.start":
                    elapsed = int((_time.perf_counter() - request.state.started_at) * 1000)
                    inject_headers(MutableHeaders(scope=message), request.state.request_id, elapsed)
                await send(message)

            wants_envelope = request.headers.get("x-api-envelope", "").strip().lower() == "v2"
            handler = self.envelope if wants_envelope else self.app
            await handler(scope, receive, send_response)

    app.add_middleware(RequestMiddleware)

    # 跨域客户端也需要读取鉴权失败的状态码与错误详情。
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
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
            content={"ok": False, "code": "PROVIDER_UNAVAILABLE", "detail": str(exc), "request_id": req_id},
        )

    @app.exception_handler(ValueError)
    async def value_error_handler(request: Request, exc: ValueError) -> JSONResponse:
        """参数校验或证券代码格式非法时统一返回 400（排除 JSON NaN/Inf 内部序列化错误）。"""
        req_id = getattr(request.state, "request_id", "")
        if "Out of range float" in str(exc):
            logger.exception(f"JSON 浮点序列化异常 [{request.method} {request.url.path}]: {exc}")
            detail = str(exc) if (settings.debug or settings.env != "production") else "服务内部数值序列化错误"
            return SanitizedJSONResponse(
                status_code=500,
                content={"ok": False, "code": "SERIALIZATION_ERROR", "detail": detail, "request_id": req_id},
            )
        return SanitizedJSONResponse(
            status_code=400,
            content={"ok": False, "code": "VALIDATION_ERROR", "detail": str(exc), "request_id": req_id},
        )

    @app.exception_handler(IntegrityError)
    async def integrity_error_handler(request: Request, exc: IntegrityError) -> JSONResponse:
        """数据库唯一约束冲突时统一返回 409。"""
        req_id = getattr(request.state, "request_id", "")
        logger.warning(f"数据唯一性冲突 [{request.method} {request.url.path}]: {exc}")
        return SanitizedJSONResponse(
            status_code=409,
            content={"ok": False, "code": "CONFLICT", "detail": "目标记录已存在或违反唯一性约束", "request_id": req_id},
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        """生产环境统一兜底未捕获异常，记录服务端日志并附带合法 CORS 头避免桌面端退化为 Failed to fetch。"""
        req_id = getattr(request.state, "request_id", "")
        logger.exception(f"未捕获服务端异常 [{request.method} {request.url.path}]: {exc}")
        detail = str(exc) if (settings.debug or settings.env != "production") else "服务内部错误，请查看服务端日志"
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

    api_prefix = "/api/v1"
    app.include_router(overview.router, prefix=api_prefix)
    app.include_router(market.router, prefix=api_prefix)
    app.include_router(intraday.router, prefix=api_prefix)
    app.include_router(short_term.router, prefix=api_prefix)
    app.include_router(research.router, prefix=api_prefix)
    app.include_router(global_macro.router, prefix=api_prefix)
    app.include_router(options.router, prefix=api_prefix)
    app.include_router(agents.router, prefix=api_prefix)
    app.include_router(evolution.router, prefix=api_prefix)
    app.include_router(mcp.router, prefix=api_prefix)
    app.include_router(tools.router, prefix=api_prefix)
    app.include_router(watchlist.router, prefix=api_prefix)
    app.include_router(ai.router, prefix=api_prefix)
    app.include_router(notify.router, prefix=api_prefix)
    app.include_router(system.router, prefix=api_prefix)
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
                if (
                    full_path
                    and candidate.is_file()
                    and candidate.is_relative_to(static_root)
                ):
                    return FileResponse(candidate)
                return FileResponse(index_html)

    return app


app = create_app()
