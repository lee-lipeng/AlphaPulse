"""全球宏观经济分析、AI 投委会流式辩论、黑天鹅预警与独立代理配置 API 路由（/api/v1/global-macro）。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.sse_utils import safe_json_dumps
from app.container import get_container
from app.providers.macro.base import MACRO_SERIES_CATALOG
from app.schemas import global_macro as responses

router = APIRouter(prefix="/global-macro", tags=["全球宏观经济分析"])


class GlobalMacroSyncRequest(BaseModel):
    """手动触发全球宏观数据同步请求。"""

    scope: Literal["all", "domestic", "overseas"] = Field(
        default="all",
        description="all=国内+海外全量 / domestic=仅国内免代理底座 / overseas=仅海外官方源",
    )
    lookback_years: int = Field(default=5, ge=1, le=10)


class GlobalMacroNetworkConfigRequest(BaseModel):
    """更新全球宏观独立海外代理与可选免费 FRED API Key（绝不影响国内行情连接池）。"""

    proxy_url: str | None = Field(
        default=None,
        max_length=256,
        description="可选海外代理地址（如 http://127.0.0.1:7890）；传空字符串清除，含 * 掩码保持原值",
    )
    fred_api_key: str | None = Field(
        default=None,
        max_length=128,
        description="可选免费 FRED API Key（留空照常使用免密 fredgraph.csv 通道）",
    )


class MacroICDebateRequest(BaseModel):
    """华尔街全球宏观 AI 投委会流式辩论请求。"""

    focus_question: str = Field(
        default="",
        max_length=500,
        description="可选焦点议题（如：美联储降息推迟对纳指与恒生科技的影响）",
    )
    tier: Literal["default", "fast", "reasoning"] = Field(default="default")
    use_llm: bool = Field(
        default=True,
        description="是否调用大模型推理（关闭或无 Key 时自动无缝使用确定性量化策略合成）",
    )


class MacroBlackSwanCheckRequest(BaseModel):
    """手动触发全球宏观黑天鹅巡检与可选推送。"""

    push: bool = Field(default=False, description="是否同步推送至已启用的飞书/钉钉/企微/TG/Bark 通道")
    force: bool = Field(default=False, description="是否忽略冷却期强制推送")


@router.get("/overview", response_model=responses.GetGlobalMacroOverviewResponse, response_model_exclude_unset=True)
async def get_global_macro_overview(
    include_live_anchors: bool = Query(default=True, description="是否包含实时全球股指/汇率/大宗锚点"),
) -> dict[str, Any]:
    """获取华尔街五层全球宏观经济全景驾驶舱数据（亚秒级本地数据湖聚合）。"""
    return await get_container().global_macro_engine.get_overview(
        include_live_anchors=include_live_anchors,
        auto_bootstrap=True,
    )


@router.get("/catalog", response_model=responses.ListGlobalMacroCatalogResponse, response_model_exclude_unset=True)
async def list_global_macro_catalog() -> dict[str, Any]:
    """返回全球宏观标准指标目录、量纲与国内无代理直连可用性标识。"""
    items = [
        {
            "series_id": s.series_id,
            "name": s.name,
            "region": s.region,
            "category": s.category,
            "frequency": s.frequency,
            "unit": s.unit,
            "description": s.description,
            "domestic_available": s.domestic_available,
        }
        for s in MACRO_SERIES_CATALOG.values()
    ]
    return {"count": len(items), "items": items}


@router.get("/series/{series_id}", response_model=responses.GetGlobalMacroSeriesResponse, response_model_exclude_unset=True)
async def get_global_macro_series(
    series_id: str,
    limit: int = Query(default=500, ge=10, le=5000),
) -> dict[str, Any]:
    """查询单条全球宏观指标的历史时间序列（含 Point-in-Time 发布日）。"""
    clean_id = series_id.strip().upper()
    return await get_container().global_macro_engine.get_series_history(clean_id, limit=limit)


@router.get("/calendar", response_model=responses.GetGlobalMacroCalendarResponse, response_model_exclude_unset=True)
async def get_global_macro_calendar(
    limit: int = Query(default=80, ge=10, le=300),
) -> dict[str, Any]:
    """读取全球重磅宏观财经日历（S/A/B 级事件、预期值与超预期 Surprise）。"""
    c = get_container()
    items = await c.lake.run_async(c.lake.get_global_economic_calendar, limit=limit)
    return {"count": len(items), "items": items}


@router.get("/cot", response_model=responses.GetGlobalMacroCotResponse, response_model_exclude_unset=True)
async def get_global_macro_cot() -> dict[str, Any]:
    """读取 11 大全球宏观期货最新一期 CFTC COT 聪明钱持仓与拥挤度。"""
    ov = await get_container().global_macro_engine.get_overview(
        include_live_anchors=True,
        auto_bootstrap=False,
    )
    fp = ov.get("flows_positioning") or {}
    return {
        "as_of": fp.get("cot_as_of"),
        "available": fp.get("cot_available", False),
        "items": fp.get("cot_positioning") or [],
        "yen_carry_fragility": fp.get("yen_carry_fragility") or {},
    }


@router.get("/cot/{market_code}", response_model=responses.GetGlobalMacroCotHistoryResponse, response_model_exclude_unset=True)
async def get_global_macro_cot_history(
    market_code: str,
    limit: int = Query(default=156, ge=10, le=520),
) -> dict[str, Any]:
    """钻取单个 CFTC 期货合约近 3 年周度机构持仓与 52W/156W 分位序列。"""
    return await get_container().global_macro_engine.get_cot_detail(market_code.strip(), limit=limit)


@router.get("/fedwatch", response_model=responses.GetGlobalMacroFedwatchResponse, response_model_exclude_unset=True)
async def get_global_macro_fedwatch() -> dict[str, Any]:
    """获取自研免密 FedWatch 美联储隐含利率路径与 7D/30D 鹰鸽再定价偏移。"""
    ov = await get_container().global_macro_engine.get_overview(
        include_live_anchors=False,
        auto_bootstrap=False,
    )
    return {
        "as_of": ov.get("as_of"),
        "fedwatch": (ov.get("rates") or {}).get("fedwatch") or {},
    }


@router.post("/sync", response_model=responses.SyncGlobalMacroResponse, response_model_exclude_unset=True)
async def sync_global_macro(req: GlobalMacroSyncRequest) -> dict[str, Any]:
    """手动触发全球宏观数据湖增量同步（国内免代理底座 + 海外官方源）。"""
    return await get_container().global_macro_engine.sync_data(
        scope=req.scope,
        lookback_years=req.lookback_years,
    )


@router.get("/network-config", response_model=responses.GetGlobalMacroNetworkConfigResponse, response_model_exclude_unset=True)
async def get_global_macro_network_config() -> dict[str, Any]:
    """读取全球宏观网络策略与脱敏配置（默认无代理直连优先）。"""
    return get_container().global_macro_engine.get_network_config_masked()


@router.put("/network-config", response_model=responses.UpdateGlobalMacroNetworkConfigResponse, response_model_exclude_unset=True)
async def update_global_macro_network_config(req: GlobalMacroNetworkConfigRequest) -> dict[str, Any]:
    """加密保存可选海外宏观代理或 FRED Key 并热生效（绝不影响国内行情池）。"""
    try:
        return await get_container().global_macro_engine.update_network_config(
            proxy_url=req.proxy_url,
            fred_api_key=req.fred_api_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/alerts/check", response_model=responses.CheckGlobalMacroBlackSwanAlertsResponse, response_model_exclude_unset=True)
async def check_global_macro_black_swan_alerts(req: MacroBlackSwanCheckRequest) -> dict[str, Any]:
    """执行 6 项全球宏观黑天鹅红线巡检，可选通过社交推送通道立即告警。"""
    c = get_container()
    return await c.automation_engine.run_global_macro_black_swan_alerts(
        push=req.push,
        force=req.force,
    )


@router.post("/ic-debate/stream")
async def stream_global_macro_ic_debate(req: MacroICDebateRequest) -> StreamingResponse:
    """流式运行 7 节点「华尔街全球宏观 AI 投委会」多空辩论并签发配置策略书。"""
    c = get_container()

    async def _event_stream() -> AsyncIterator[str]:
        try:
            async for evt in c.macro_ic_service.stream_macro_ic_debate(
                focus_question=req.focus_question,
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


@router.get("/ic-debate/reports", response_model=responses.ListGlobalMacroIcReportsResponse, response_model_exclude_unset=True)
async def list_global_macro_ic_reports(
    limit: int = Query(default=20, ge=1, le=60),
) -> dict[str, Any]:
    """列出已归档的华尔街全球宏观 AI 投委会历史策略书。"""
    items = await get_container().macro_ic_service.list_archived_reports(limit=limit)
    return {"count": len(items), "items": items}


@router.get("/ic-debate/reports/{report_id}", response_model=responses.GetGlobalMacroIcReportResponse, response_model_exclude_unset=True)
async def get_global_macro_ic_report(report_id: int) -> dict[str, Any]:
    """读取单篇已归档全球宏观 AI 投委会完整 7 节点策略纪要。"""
    item = await get_container().macro_ic_service.get_archived_report(report_id)
    if item is None:
        raise HTTPException(status_code=404, detail="未找到对应的全球宏观投委会归档研报")
    return item


@router.delete("/ic-debate/reports/{report_id}", response_model=responses.DeleteGlobalMacroIcReportResponse, response_model_exclude_unset=True)
async def delete_global_macro_ic_report(report_id: int) -> dict[str, Any]:
    """删除单篇已归档全球宏观 AI 投委会研报。"""
    ok = await get_container().macro_ic_service.delete_archived_report(report_id)
    if not ok:
        raise HTTPException(status_code=404, detail="未找到对应的全球宏观投委会归档研报")
    return {"ok": True, "deleted_id": report_id}
