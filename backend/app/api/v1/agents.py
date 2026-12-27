"""Phase 4 多角色投研辩论、AI 自然语言转 DSL 选股与全局上下文 Copilot API 路由。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.sse_utils import safe_json_dumps
from app.container import get_container
from app.schemas import agents as responses

router = APIRouter(prefix="/agents", tags=["Phase4 多智能体投研与 Copilot"])


class DebateStreamRequest(BaseModel):
    """多智能体多空辩论流式请求。"""

    symbol: str = Field(..., min_length=4, max_length=16, description="目标证券代码")
    tier: Literal["default", "fast", "reasoning"] = Field(default="default")
    use_llm: bool = Field(default=True, description="是否启用大模型推理（失败或关闭时自动使用量化专家引擎）")


class NaturalLanguageScreenRequest(BaseModel):
    """AI 自然语言转透明 JSON DSL 选股请求。"""

    prompt: str = Field(..., min_length=2, max_length=500, description="中文自然语言选股描述")
    use_llm: bool = Field(default=True)


class CopilotHistoryItem(BaseModel):
    """Copilot 多轮对话历史单条消息。"""

    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=6000)


class CopilotChatRequest(BaseModel):
    """全局上下文感知 + 全数据工具调用 Copilot 流式问答请求。"""

    question: str = Field(..., min_length=1, max_length=2000)
    page_context: str = Field(default="市场全景", max_length=64)
    focus_symbol: str = Field(default="", max_length=32)
    tier: Literal["default", "fast", "reasoning"] = Field(default="default")
    history: list[CopilotHistoryItem] = Field(default_factory=list, max_length=24)
    page_state: dict[str, Any] = Field(default_factory=dict, description="当前页面实时路由/筛选条件/视图状态")
    enable_tools: bool = Field(default=True, description="是否启用全量真实数据 Function Calling 工具集")


@router.post("/debate/stream")
async def stream_multi_agent_debate(req: DebateStreamRequest) -> StreamingResponse:
    """流式运行 7 节点多智能体投研 DAG（4 分析师 + Bull vs Bear + 首席策略官）。"""
    c = get_container()

    async def _event_stream() -> AsyncIterator[str]:
        try:
            async for evt in c.agent_service.stream_multi_agent_debate(
                raw_symbol=req.symbol,
                tier=req.tier,
                use_llm=req.use_llm,
            ):
                yield f"data: {safe_json_dumps(evt)}\n\n"
        except Exception as exc:  # noqa: BLE001
            yield f"data: {safe_json_dumps({'type': 'error', 'message': str(exc)})}\n\n"

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/reports", response_model=responses.ListArchivedReportsResponse, response_model_exclude_unset=True)
async def list_archived_reports(
    symbol: str = Query("", description="按证券代码过滤（可选）"),
    limit: int = Query(20, ge=1, le=60),
) -> dict[str, Any]:
    """获取已归档的 AI 多空辩论研报、T+3/5/10 真实收益回填记录与引擎胜率校准面板（OPT-22）。"""
    svc = get_container().agent_service
    items = await svc.list_research_reports(symbol=symbol, limit=limit)
    calibration = await svc.get_research_calibration_stats(limit=200)
    return {"items": items, "calibration": calibration}


@router.post("/reports/backfill", response_model=responses.TriggerReportsBackfillResponse, response_model_exclude_unset=True)
async def trigger_reports_backfill(
    force: bool = Query(default=True, description="是否按统一复权口径重算校验全部历史归档研报"),
) -> dict[str, Any]:
    """手动触发历史 AI 辩论研报 T+3/T+5/T+10 真实收益回填与复权口径校准重算，返回最新统计。"""
    svc = get_container().agent_service
    res = await svc.backfill_research_report_returns(limit=300, force_recalculate=force)
    calibration = await svc.get_research_calibration_stats(limit=200)
    return {"ok": True, **res, "calibration": calibration}


@router.post("/nl-screen", response_model=responses.ParseNlScreenResponse, response_model_exclude_unset=True)
async def parse_nl_screen(req: NaturalLanguageScreenRequest) -> dict[str, Any]:
    """将中文自然语言选股需求编译为透明、可编辑的 ScreenerEngine JSON DSL。"""
    try:
        return await get_container().agent_service.parse_natural_language_to_dsl(
            prompt=req.prompt,
            use_llm=req.use_llm,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/copilot/stream")
async def stream_copilot(req: CopilotChatRequest) -> StreamingResponse:
    """全局上下文感知 AI Copilot 副驾驶流式问答（支持原生 Function Calling 工具调用轨迹与多轮上下文）。"""
    c = get_container()

    async def _event_stream() -> AsyncIterator[str]:
        try:
            async for evt in c.copilot_service.stream_chat_events(
                question=req.question,
                page_context=req.page_context,
                focus_symbol=req.focus_symbol,
                tier=req.tier,
                history=[h.model_dump() for h in req.history],
                page_state=req.page_state,
                enable_tools=req.enable_tools,
            ):
                yield f"data: {safe_json_dumps(evt)}\n\n"
        except Exception as exc:  # noqa: BLE001
            yield f"data: {safe_json_dumps({'type': 'error', 'message': str(exc)})}\n\n"

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
