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


async def verify_settings(browser, qa, c, root):
    """由真实注册表和隔离的临时配置验证模型、密钥、调度和工具目录的联动。"""
    assert c.llm_config_mgr.path.resolve().is_relative_to(root.resolve())
    page = await qa.setup(browser, "/settings", width=1440)
    try:
        await page.get_by_text("AI 模型设置", exact=True).click()
        await expect(page.get_by_role("button", name="OpenRouter 聚合")).to_be_visible()
        await expect(page.get_by_role("button", name="Magpie 本地统一网关")).to_have_count(0)
        await page.get_by_role("button", name="OpenAI", exact=True).click()
        provider_key = page.get_by_placeholder("Ollama 本地模型可留空")
        await provider_key.fill("TEST_ONLY_OPENAI")
        await page.get_by_role("button", name="智谱 GLM").click()
        await expect(provider_key).to_have_value("")
        await page.get_by_placeholder("留空沿用主力").fill("zai/glm-4.7-flash")
        async with page.expect_response(lambda r: r.url.endswith("/ai/config") and r.request.method == "PUT") as saved:
            await page.get_by_role("button", name="保存配置 Ctrl+S", exact=True).click()
        response = await saved.value
        assert response.ok and "reasoning_model" not in (await response.json())["config"]
        assert "TEST_ONLY_OPENAI" not in response.request.post_data
        assert c.llm_config_mgr.resolve_model().startswith("zai/")
        assert c.llm_config_mgr.resolve_model("fast") == "zai/glm-4.7-flash"

        await page.get_by_text("数据源与本地数据", exact=True).click()
        await page.get_by_role("button", name="配置 同花顺").first.click()
        form = page.locator("form").filter(has_text="保存 Key")
        await form.locator("input").fill("TEST_ONLY_FUYAO_KEY")
        async with page.expect_response(lambda r: r.url.endswith("/system/providers/fuyao")) as key:
            await form.get_by_role("button", name="保存 Key").click()
        result = await key.value
        assert result.ok and "TEST_ONLY_FUYAO_KEY" not in await result.text()
        await expect(form).to_be_hidden()

        await page.get_by_text("插件与运行状态", exact=True).click()
        jobs = page.locator("table").filter(has_text="任务内容")
        await expect(jobs).to_be_visible()
        assert await jobs.locator("tbody tr").count() == len(c.scheduler.get_jobs()) > 0
        text = await jobs.inner_text()
        assert all(job.id not in text for job in c.scheduler.get_jobs())
        async with page.expect_response(lambda r: r.url.endswith("/mcp/status")) as directory:
            await page.get_by_role("tab", name="开放 API 与双向 MCP").click()
        status = await (await directory.value).json()
        groups = [status[k] for k in ("tools", "extension_tools", "local_tools")]
        assert status["fuyao_mcp"]["configured"] and "TEST_ONLY_FUYAO_KEY" not in json.dumps(status)
        names = [tool["name"] for group in groups for tool in group]
        assert len(set(names)) == len(names) == len(c.tool_registry.data_catalog(interactive=True, extension_access=True))
        shared = {item["name"] for item in status["tools"]}
        assert {"market_kline_with_indicators", "analysis_news", "get_convertible_bond_radar"} <= shared
        assert {"evaluate_factor_ic", "recall_trading_lessons"} <= {item["name"] for item in status["local_tools"]}
        await expect(page.get_by_text(f"({len(names)}/{len(names)})", exact=False).first).to_be_visible()
        selector = page.get_by_role("radiogroup", name="筛选调用通道")
        listing = page.get_by_role("region", name="数据工具列表")
        resources = page.get_by_role("region", name="MCP 只读资源列表")
        await expect(resources.get_by_role("button", name="读取", exact=True)).to_have_count(len(status["resources"]))
        search = page.get_by_placeholder("筛选工具名或关键词…")
        await search.fill("market_equity_directory")
        for channel in ("Open REST 试调", "MCP RPC 试调"):
            await selector.get_by_role("radio", name=channel).click()
            await expect(listing.get_by_text("market_equity_directory", exact=True)).to_be_visible()
            await expect(listing.get_by_role("button", name="调参")).to_have_count(1)
        await search.fill("evaluate_factor_ic")
        await expect(listing.get_by_role("button", name="调参")).to_have_count(0)
        await selector.get_by_role("radio", name="仅限终端").click()
        await expect(listing.get_by_text("查看终端参数")).to_be_visible()
        await expect(listing.get_by_role("button", name="试调")).to_have_count(0)
        await selector.get_by_role("radio", name="Open REST 试调").click()
        await search.fill("macro_catalog")
        await page.get_by_role("button", name="调参", exact=True).click()
        async with page.expect_response(lambda r: r.url.endswith("/extensions/macro_catalog/read")) as rest:
            await page.get_by_role("button", name="执行 Open REST").click()
        assert (await (await rest.value).json())["ok"]
        async with page.expect_response(lambda r: r.url.endswith("/mcp/rpc")) as mcp:
            await page.get_by_role("button", name="执行 MCP RPC").click()
        rpc = await (await mcp.value).json()
        assert "result" in rpc and not rpc["result"].get("isError")
        assert not qa.errors, qa.errors
        print("PASS 临时配置双模型、凭据隔离、调度与双通道实调", [len(group) for group in groups])
    finally:
        await page.close()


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
                    ("/api/v1/agents/copilot/", "/api/v1/actions", "/api/v1/jobs", "/api/v1/ai/config",
                     "/api/v1/system/providers", "/api/v1/system/diagnostics", "/api/v1/mcp/status",
                     "/api/v1/extensions/macro_catalog/read", "/api/v1/mcp/rpc")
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
            center = page.get_by_role("button", name="任务与审批中心")
            await expect(center).to_have_text("2")
            assert not c.market_sync.hydrate_lake_batch.await_count
            headers = {"x-ap-session": fake.session, "Origin": origin}
            assert (await api.get("/api/v1/watchlist/groups")).status_code == 403
            groups = (await api.get("/api/v1/watchlist/groups", headers=headers)).raise_for_status().json()["groups"]
            assert "确认组" not in groups and "新组" not in groups
            await buttons.first.click()
            await expect(buttons).to_have_count(1)
            await expect(center).to_have_text("1")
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
            await expect(page.get_by_text("已补齐数量", exact=True)).to_be_visible()
            await expect(page.get_by_text("hydrated_count", exact=False)).to_have_count(0)
            await expect(center).to_have_text("")
            await page.get_by_role("button", name="JSON", exact=True).click()
            await expect(page.get_by_text("hydrated_count", exact=False)).to_be_visible()
            assert not leaked_preview
            assert not fake.errors, fake.errors
            print("PASS browser → Copilot → draft → revise → approve → SQLite / worker → result")
            await page.close()
            await verify_settings(browser, Browser(), c, root)
        finally:
            await browser.close()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="alphapulse-stack-") as directory:
        asyncio.run(run(Path(directory)))
