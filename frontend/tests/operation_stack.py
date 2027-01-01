"""已构建的浏览器页面通过 ASGI 调用真实的助手、审批、作业和存储。"""

import asyncio
import json
import os
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock
from urllib.parse import urlparse

import httpx
import offline_ui_regressions as offline
import uvicorn
from offline_ui_regressions import QA
from playwright.async_api import async_playwright, expect


@asynccontextmanager
async def serve(app):
    """真实浏览器发送同源请求，网络栈负责 Origin、Sec-Fetch-Site 与 SSE 流。"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(app, lifespan="off", access_log=False, log_level="error")
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("测试服务器未启动")
                    await asyncio.sleep(0.02)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            await task


async def run(root):
    backend = Path(__file__).resolve().parents[2] / "backend"
    sys.path.insert(0, str(backend))
    os.environ.update(
        ALPHAPULSE_ENV="test",
        ALPHAPULSE_AUTO_SYNC_ENABLED="false",
        ALPHAPULSE_V1_HOME_DIR=str(root),
        ALPHAPULSE_V1_DATA_DIR=str(root / "data"),
        ALPHAPULSE_V1_PLUGINS_DIR=str(root / "plugins"),
        ALPHAPULSE_V1_DATABASE_URL="",
        ALPHAPULSE_EXTERNAL_API_KEY="",
        ALPHAPULSE_UI_KEY="",
    )
    from app.container import get_container
    from app.main import app

    async with (
        app.router.lifespan_context(app),
        serve(app) as origin,
        httpx.AsyncClient(base_url=origin, trust_env=False) as api,
        async_playwright() as playwright,
    ):
        offline.BASE = origin
        c = get_container()
        c.market_sync.hydrate_lake_batch = AsyncMock(return_value=3)
        turns = 0
        leaked_preview = False

        async def offline_model(*args, **kwargs):
            nonlocal turns, leaked_preview
            if "fingerprint" in str((args, kwargs)) or "X-AP-Approval" in str((args, kwargs)):
                leaked_preview = True
            turns += 1
            calls = []
            if turns == 1:
                calls = [("watchlist_create_group", {"name": "新组"})]
            elif turns == 2:
                calls = [("search", {"query": "system_trigger_lake_hydrate"})]
            elif turns == 3:
                calls = [
                    (
                        "invoke",
                        {"name": "system_trigger_lake_hydrate", "arguments": {"batch_size": 20}},
                    )
                ]
            yield {
                "type": "round_end",
                "model": "offline",
                "content": "" if calls else "请分别核对两份草案",
                "tool_calls": [
                    {
                        "id": f"test-{turns}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(data)},
                    }
                    for name, data in calls
                ],
                "finish_reason": "tool_calls" if calls else "stop",
            }

        c.llm_gateway.stream_chat_round = offline_model
        c.agent_runtime.stream_chat_round = offline_model

        class Browser(QA):
            async def req(self, route):
                req = route.request
                path = urlparse(req.url).path
                if not path.startswith(
                    ("/api/v1/agents/copilot/", "/api/v1/actions", "/api/v1/jobs")
                ):
                    return await super().req(route)
                self.session = req.headers["x-ap-session"]
                await route.continue_()

        browser = await playwright.chromium.launch(
            headless=True, executable_path=os.getenv("CHROME_PATH")
        )
        try:
            fake = Browser()
            page = await fake.setup(browser, "/macro")
            page.set_default_timeout(20000)
            composer = page.locator('textarea[placeholder*="可问任意"]')
            if not await composer.is_visible():
                await page.keyboard.press("Control+j")
            await composer.fill("新建自选分组，然后补齐活跃股历史日线")
            await composer.press("Enter")
            await page.get_by_label("分组名称", exact=True).fill("确认组")
            await page.get_by_role("button", name="更新预览", exact=True).first.click()
            buttons = page.get_by_role("button", name="确认提交", exact=True)
            await expect(buttons).to_have_count(2, timeout=15000)
            assert not c.market_sync.hydrate_lake_batch.await_count
            headers = {"x-ap-session": fake.session, "Origin": origin}
            assert (await api.get("/api/v1/watchlist/groups")).status_code == 403
            groups = (await api.get("/api/v1/watchlist/groups", headers=headers)).raise_for_status().json()["groups"]
            assert "确认组" not in groups and "新组" not in groups
            await buttons.first.click()
            await expect(buttons).to_have_count(1)
            await buttons.first.click()
            await expect(buttons).to_have_count(0)
            history = (await api.get("/api/v1/actions", headers=headers)).raise_for_status().json()
            assert not history["items"] and any(e["status"] == "revised" for e in history["events"])
            groups = (await api.get("/api/v1/watchlist/groups", headers=headers)).raise_for_status().json()["groups"]
            assert groups.count("确认组") == 1 and "新组" not in groups
            for _ in range(80):
                jobs = (
                    (await api.get("/api/v1/jobs", headers=headers))
                    .raise_for_status()
                    .json()["items"]
                )
                if jobs and jobs[0]["status"] == "succeeded":
                    break
                await asyncio.sleep(0.2)
            assert len(jobs) == 1 and jobs[0]["status"] == "succeeded"
            c.market_sync.hydrate_lake_batch.assert_awaited_once_with(batch_size=20)
            assert "fingerprint" not in (await page.locator("body").inner_text())
            await page.keyboard.press("Escape")
            await page.get_by_role("button", name="任务与审批中心").click()
            await page.get_by_role("button", name="查看结果").click()
            await expect(page.get_by_text("hydrated_count", exact=False)).to_be_visible()
            assert not leaked_preview
            assert not fake.errors, fake.errors
            print("PASS browser → Copilot → draft → revise → approve → SQLite / worker → result")
        finally:
            await browser.close()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="alphapulse-stack-") as directory:
        asyncio.run(run(Path(directory)))
