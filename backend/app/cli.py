"""AlphaPulse CLI 入口（支持后端 Web 服务启动与标准 MCP stdio 服务子命令）。

用法：
- `alphapulse [--host 127.0.0.1] [--port 18000] [--reload]`  —— 启动 FastAPI 后端服务
- `alphapulse mcp-stdio [--url http://127.0.0.1:18000/api/v1/mcp/rpc] [--standalone]` —— 以标准 MCP stdio 协议运行
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

import uvicorn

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
    parser.add_argument(
        "--standalone",
        action="store_true",
        help="独立进程模式：直接在当前进程内启动 AlphaPulse 后端容器，无需额外运行 HTTP 服务",
    )
    args = parser.parse_args(argv)

    from app.mcp.stdio import run_mcp_stdio

    asyncio.run(
        run_mcp_stdio(
            rpc_url=args.url,
            api_key=args.api_key,
            standalone=args.standalone,
        )
    )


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

    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level=args.log_level,
    )


if __name__ == "__main__":
    main()
