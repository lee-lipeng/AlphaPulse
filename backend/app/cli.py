"""AlphaPulse CLI 入口（同时供 magpie-plugin-alphapulse 检测 `bin: "alphapulse"`）。"""

from __future__ import annotations

import argparse

import uvicorn

from app.core.config import get_settings


def main() -> None:
    """启动 AlphaPulse 后端服务（因含 APScheduler 定时调度与内存微结构环形队列，生产建议保持单进程）。"""
    settings = get_settings()
    parser = argparse.ArgumentParser(prog="alphapulse", description="AlphaPulse A股智能投研工作台")
    parser.add_argument("--host", default=settings.host, help="监听主机地址")
    parser.add_argument("--port", type=int, default=settings.port, help="监听端口")
    parser.add_argument("--reload", action="store_true", help="开发模式自动热重载")
    parser.add_argument(
        "--log-level",
        default="info",
        choices=["critical", "error", "warning", "info", "debug"],
        help="Uvicorn 日志级别",
    )
    args = parser.parse_args()

    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level=args.log_level,
    )


if __name__ == "__main__":
    main()
