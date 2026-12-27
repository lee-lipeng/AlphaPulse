"""v5 本地接口并发验收。在 backend 目录执行 python -m tests.benchmark_v5。

使用临时数据库，不启动定时同步。请求耗时包括应用中间件，不包括代理或网络传输。
"""

import asyncio
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient
from loguru import logger

import app.container
from app.core.config import Settings
from app.main import create_app


async def sample_delay(delays: list[float]) -> None:
    """Windows 定时器可能提前唤醒，按单调时钟计算逾期时间。"""
    while True:
        target = time.perf_counter() + 0.025
        while (remaining := target - time.perf_counter()) > 0:
            await asyncio.sleep(remaining)
        delays.append((time.perf_counter() - target) * 1000)


async def measure(root: Path) -> None:
    settings = Settings(
        env="test", auto_sync_enabled=False, home_dir=root / "home",
        data_dir=root / "data", plugins_dir=root / "plugins",
    )
    container = app.container.AppContainer(settings=settings)
    delays: list[float] = []
    times: list[float] = []
    await container.startup()
    try:
        with patch.object(app.container, "_container", container):
            transport = ASGITransport(app=create_app())
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                async def request(index: int) -> float:
                    start = time.perf_counter()
                    path = "/api/v1/market/search?q=600519" if index % 2 else "/api/v1/system/health"
                    response = await client.get(path)
                    response.raise_for_status()
                    data = response.json()
                    if not (data.get("items") if index % 2 else data.get("status") == "ok"):
                        raise RuntimeError(f"响应异常 {path}")
                    return (time.perf_counter() - start) * 1000

                await request(0)
                await request(1)
                monitor = asyncio.create_task(sample_delay(delays))
                try:
                    for _ in range(20):
                        times.extend(await asyncio.gather(*(request(i) for i in range(10))))
                    await asyncio.sleep(0.02)
                finally:
                    monitor.cancel()
                    await asyncio.gather(monitor, return_exceptions=True)
    finally:
        await container.shutdown()

    for name, values in [("请求", times), ("事件循环迟延", delays)]:
        median = statistics.median(values)
        # 小样本使用区间内插值，避免百分位外推超过最大实测值。
        p95 = statistics.quantiles(values, n=100, method="inclusive")[94]
        print(f"{name} n={len(values)} median={median:.2f}ms P95={p95:.2f}ms max={max(values):.2f}ms")


if __name__ == "__main__":
    logger.remove()
    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(measure(Path(directory)))
