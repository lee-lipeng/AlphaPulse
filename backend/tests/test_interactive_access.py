"""验证生产装配中的交互边界及跨标签页流控制，不连接行情源或模型。"""

import hashlib
from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.ai.copilot import CopilotAgentService
from app.api.v1 import agents, market, watchlist
from app.core.config import get_settings
from app.main import create_app
from app.operations import _SENSITIVE, discover
from app.operations.actions import current_owner

UI = {"Origin": "http://test", "X-AP-UI-Key": "test-ui", "X-AP-Session": "a" * 48}


def test_http_operation_visibility_follows_domain_contract():
    specs = discover()
    routes = create_app().openapi()["paths"]
    checked = set()
    for methods in routes.values():
        for metadata in methods.values():
            if "x-effect" not in metadata:
                continue
            spec = specs[metadata["operationId"]]
            assert metadata["x-external"] is spec.external
            assert not spec.external or metadata["x-effect"] == "query"
            checked.add(spec.name)
    assert checked == specs.keys()


def test_external_http_contracts_do_not_declare_private_fields():
    # REST 直接返回业务模型。检查嵌套模型，防止仅在助手投影中隐藏敏感字段。
    def check_fields(schema, path):
        if isinstance(schema, list):
            for value in schema:
                check_fields(value, path)
        if not isinstance(schema, dict):
            return
        assert not schema.get("private"), path
        for name in schema.get("properties", {}):
            assert not _SENSITIVE.search(name), f"{path}.{name}"
        for name, child in schema.items():
            check_fields(child, f"{path}.{name}")

    for spec in discover().values():
        if spec.external:
            for model in (spec.inputs, spec.output):
                check_fields(model.model_json_schema(), spec.name)


@pytest.mark.parametrize("external", ["test-ext", ""])
@pytest.mark.asyncio
async def test_only_published_queries_allow_external_credentials(external, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "external_api_key", external)
    monkeypatch.setattr(settings, "ui_key", UI["X-AP-UI-Key"])
    for module in (market, watchlist):
        monkeypatch.setattr(module, "get_container", lambda: SimpleNamespace())
    monkeypatch.setattr(market, "query_core_indices", AsyncMock(return_value={"items": []}))
    monkeypatch.setattr(watchlist, "query_watchlist", AsyncMock(return_value={"items": []}))
    monkeypatch.setattr("app.container.get_container", lambda: SimpleNamespace())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()),
        base_url="http://test/api/v1/",
        headers={"X-API-Key": external} if external else {},
    ) as client:
        for path in (
            "overview/personal",
            "overview/market",
            "watchlist",
            "research/portfolio",
            "notify/logs",
            "short-term/review",
            "mcp/fuyao/probe",
        ):
            assert (await client.get(path)).status_code == 403, path
        for path, body in (
            ("operations/work_jobs", {}),
            ("agents/nl-screen", {"prompt": "连板", "use_llm": True}),
            ("agents/copilot/stream", {"question": "test"}),
            ("agents/copilot/runs/r1/stop", {}),
            ("agents/copilot/runs/r1/steer", {"message": "test"}),
            ("system/shutdown-prepare", {}),
        ):
            assert (await client.post(path, json=body)).status_code == 403, path
        for headers in (
            {**UI, "X-AP-Session": ""},
            {**UI, "Origin": "https://untrusted.invalid"},
            {**UI, "X-AP-UI-Key": external},
        ):
            assert (await client.get("watchlist", headers=headers)).status_code == 403
        private = await client.get("watchlist", headers=UI)
        assert private.status_code == 200
        assert private.headers["cache-control"] == "private, no-store"
        assert (await client.get("market/indices")).status_code == (200 if external else 403)
        assert (await client.post("operations/macro_catalog", json={})).status_code == (
            200 if external else 403
        )
        if not external:
            assert (await client.post("mcp/rpc", json={})).status_code == 403
            assert (await client.post("extensions/batch", json={"calls": []})).status_code == 403
            assert (await client.get("mcp/status")).status_code == 403
    watchlist.query_watchlist.assert_awaited_once()


@pytest.mark.asyncio
async def test_stream_controls_scoped_to_run_owner_and_lifetime(monkeypatch):
    monkeypatch.setattr(get_settings(), "ui_key", UI["X-AP-UI-Key"])
    service = CopilotAgentService(SimpleNamespace(), None, None)
    monkeypatch.setattr(agents, "get_container", lambda: SimpleNamespace(copilot_service=service))
    owner = hashlib.sha256(UI["X-AP-Session"].encode()).hexdigest()
    token = current_owner.set(owner)
    payload = {"question": "test", "run_id": "r1", "enable_tools": False}
    try:
        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app()),
                base_url="http://test/api/v1/agents/copilot/",
            ) as client,
            aclosing(service.stream_chat_events(**payload)) as stream,
        ):
            assert (await anext(stream))["type"] == "meta"
            original = service._active_runs[owner, "r1"]
            assert (await client.post("stream", headers=UI, json=payload)).status_code == 409
            other = {**UI, "X-AP-Session": "b" * 48}
            # 会话外部与不存在的任务返回相同的结果，不能用编号探测其他页面。
            steer = await client.post("runs/r1/steer", headers=other, json={"message": "unrelated"})
            assert steer.json()["accepted"] is False
            assert (await client.post("runs/r1/stop", headers=other)).json()["stopped"] is False
            assert original.steer_queue.empty() and not original.cancel_event.is_set()
            second = current_owner.set(hashlib.sha256(other["X-AP-Session"].encode()).hexdigest())
            try:
                async with aclosing(service.stream_chat_events(**payload)) as other_stream:
                    await anext(other_stream)
                    assert (await client.post("runs/r1/stop", headers=other)).json()["stopped"]
            finally:
                current_owner.reset(second)
            assert not original.cancel_event.is_set()
            steer = await client.post("runs/r1/steer", headers=UI, json={"message": "mine"})
            assert steer.json()["accepted"] and original.steer_queue.get_nowait() == "mine"
            assert (await client.post("runs/r1/stop", headers=UI)).json()["stopped"]
            assert original.cancel_event.is_set()
        assert not service._active_runs
        async with aclosing(service.stream_chat_events(**payload)) as retry:
            await anext(retry)
        assert not service._active_runs
    finally:
        current_owner.reset(token)
