"""FastAPI 应用主入口。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

from app import __version__
from app.api.v1 import (
    agents,
    ai,
    intraday,
    market,
    mcp,
    notify,
    options,
    research,
    short_term,
    system,
    tools,
    watchlist,
)
from app.api.ws import router as ws_router
from app.container import get_container
from app.core.config import get_settings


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
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_headers_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """为所有 HTTP 响应注入生产级安全响应头，防止 MIME 嗅探与点击劫持。"""
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        """生产环境统一兜底未捕获异常，记录服务端日志并避免向客户端泄露内部堆栈。"""
        logger.exception(f"未捕获服务端异常 [{request.method} {request.url.path}]: {exc}")
        detail = str(exc) if (settings.debug or settings.env != "production") else "服务内部错误，请查看服务端日志"
        return JSONResponse(status_code=500, content={"detail": detail})

    api_prefix = "/api/v1"
    app.include_router(market.router, prefix=api_prefix)
    app.include_router(intraday.router, prefix=api_prefix)
    app.include_router(short_term.router, prefix=api_prefix)
    app.include_router(research.router, prefix=api_prefix)
    app.include_router(options.router, prefix=api_prefix)
    app.include_router(agents.router, prefix=api_prefix)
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
                    and str(candidate).startswith(str(static_root))
                ):
                    return FileResponse(candidate)
                return FileResponse(index_html)

    return app


app = create_app()
