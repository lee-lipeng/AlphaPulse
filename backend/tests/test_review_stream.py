"""模型中断、心跳和复盘落库边界。"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import Request

from app.ai.gateway import LLMGatewayService, ModelOutputError, stream_error_message
from app.ai.runtime import AgentRuntime
from app.api.v1 import short_term


def _gateway(monkeypatch, text, finish):
    async def reply():
        yield SimpleNamespace(choices=[])
        yield SimpleNamespace(choices=[SimpleNamespace(
            delta=SimpleNamespace(content=text), finish_reason=None,
        )])
        if finish:
            yield SimpleNamespace(choices=[SimpleNamespace(delta=None, finish_reason=finish)])
        yield SimpleNamespace(choices=[])

    gateway = LLMGatewayService(SimpleNamespace(current=SimpleNamespace(
        daily_token_budget=0, gateway_mode="test",
    )))
    monkeypatch.setattr(gateway, "_load_client", AsyncMock(return_value=SimpleNamespace(
        acompletion=AsyncMock(side_effect=lambda **_: reply()),
    )))
    monkeypatch.setattr(gateway, "_resolve_call_kwargs", Mock(return_value={"model": "test"}))
    return gateway


@pytest.mark.parametrize(("text", "finish"), [
    ("  ", "stop"), ("半篇", "length"), ("半篇", None), ("半篇", "content_filter"),
])
async def test_diagnosis_requires_complete_text(monkeypatch, text, finish):
    gateway = _gateway(monkeypatch, text, finish)
    with pytest.raises(ModelOutputError, match="正文|未完整"):
        _ = [chunk async for chunk in gateway.stream_stock_diagnosis({})]


@pytest.mark.parametrize(("timeout", "first"), [(35, 75), (3, 3), (90, 90)])
async def test_diagnosis_only_extends_first_chunk(monkeypatch, timeout, first):
    async def output(**kwargs):
        yield "段一"
        yield "段二"

    runtime = AgentRuntime(SimpleNamespace(stream_stock_diagnosis=output), None)
    monkeypatch.setattr(runtime, "timeout", lambda tier: timeout)
    timer = Mock(wraps=asyncio.timeout)
    monkeypatch.setattr(asyncio, "timeout", timer)
    assert [s async for s in runtime.stream_stock_diagnosis()] == ["段一", "段二"]
    assert [call.args[0] for call in timer.call_args_list] == [first, timeout, timeout]


@pytest.mark.parametrize("finish", ["stop", "length", None, "shutdown"])
async def test_daily_review_saves_only_on_success(monkeypatch, finish):
    day = "2026-12-30"
    data = dict(trade_date=day, indices=[], liquidity={}, sentiment={}, top_sectors=[],
                ladder_summary=[], next_day_watch_pool=[])
    save = AsyncMock()
    config = SimpleNamespace(current=SimpleNamespace(runtime_profiles=SimpleNamespace(
        sse_heartbeat_seconds=3, llm_standard_timeout_seconds=35,
    )))
    c = SimpleNamespace(
        short_term_engine=SimpleNamespace(get_daily_review=AsyncMock(return_value=data), save_review_note=save),
        runtime_config=config,
        llm_config_mgr=SimpleNamespace(resolve_model=lambda _: "model", current=SimpleNamespace(gateway_mode="test")),
        agent_runtime=AgentRuntime(_gateway(monkeypatch, "新复盘", finish), config),
    )
    monkeypatch.setattr(short_term, "get_container", lambda: c)
    monkeypatch.setattr(short_term, "build_deep_market_insight", AsyncMock(return_value=None))
    request = Request({"type": "http"})
    request.is_disconnected = AsyncMock(return_value=False)

    async def generate():
        response = await short_term.stream_ai_daily_review(
            short_term.ReviewAIStreamRequest(trade_date=day), request,
        )
        return [json.loads(s.removeprefix("data: ")) async for s in response.body_iterator if s.startswith("data: ")]

    if finish == "shutdown":
        request.state.managed_shutdown = asyncio.Event()
        waiting, released = asyncio.Event(), asyncio.Event()

        async def partial(**kwargs):
            try:
                yield "半篇"
                waiting.set()
                await asyncio.Event().wait()
            finally:
                released.set()

        monkeypatch.setattr(c.agent_runtime, "stream_stock_diagnosis", partial)
        stream = asyncio.create_task(generate())
        async with asyncio.timeout(2):
            await waiting.wait()
            request.state.managed_shutdown.set()
            assert [e["type"] for e in await stream] == ["meta", "delta"]
            assert released.is_set()
            assert await generate() == []
        save.assert_not_awaited()
        return

    events = await generate()
    assert [e["type"] for e in events[:2]] == ["meta", "delta"]
    if finish == "stop":
        assert events[-1] == {"type": "done"}
        save.assert_awaited_once_with(day, user_note=None, ai_summary="新复盘")
    else:
        assert events[-1]["type"] == "error" and "未完整" in events[-1]["message"]
        save.assert_not_awaited()
    save.reset_mock()
    request.is_disconnected = AsyncMock(side_effect=[False, False, True])
    assert [e["type"] for e in await generate()] == ["meta", "delta"]
    save.assert_not_awaited()


def test_stream_error_is_safe_and_not_blank():
    assert "超时" in stream_error_message(TimeoutError())
    assert "完整" in stream_error_message(ModelOutputError("内容不完整"))
    assert "sensitive" not in stream_error_message(RuntimeError("sensitive"))
