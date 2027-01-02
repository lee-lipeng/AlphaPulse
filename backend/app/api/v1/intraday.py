"""盘中大盘总闸门与七大实战策略矩阵接口（/api/v1/intraday）。"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import HTTPException, Query
from pydantic import BaseModel, Field

from app.container import get_container
from app.core.calendar import trading_calendar
from app.domains import changes
from app.domains.fields import SESSION_COLUMNS
from app.operations import QueryRouter
from app.providers.router import AllProvidersFailedError
from app.schemas import intraday as responses

router = QueryRouter(prefix="/intraday", tags=["盘中实战策略台"])


class LiveOverrideRequest(BaseModel):
    """盘中临盘覆写总控条请求体（当日有效，收盘自动复位）。"""

    gate_mode_override: Literal["auto", "OFFENSIVE", "STRUCTURAL_DIVERGENCE", "DEFENSIVE_FREEZE"] = "auto"
    ignore_vix_discount: bool = False
    unlock_strategies: bool = False
    max_dist_vwap_override: float | None = Field(default=None, ge=1.5, le=8.0)
    min_confidence_override: float | None = Field(default=None, ge=30.0, le=90.0)
    note: str = Field(default="", max_length=200)


class SignalActionRequest(BaseModel):
    """盘中策略信号一键处置请求体（忽略 / 已上车 / 观察 / 清除 / 拉黑）。"""

    symbol: str = Field(..., min_length=4, max_length=16)
    action: Literal["ignored", "entered", "watching", "clear", "blacklisted"]
    note: str = Field(default="", max_length=200)
    name: str = Field(default="", max_length=64)
    blacklist_days: int = Field(default=5, ge=0, le=60)


class BlacklistAddRequest(BaseModel):
    """添加标的至全局黑名单请求体。"""

    symbol: str = Field(..., min_length=4, max_length=16)
    name: str = Field(default="", max_length=64)
    reason: str = Field(default="手动拉黑降噪", max_length=200)
    days: int = Field(default=5, ge=0, le=60)


class CompareGroupsSaveRequest(BaseModel):
    """保存跨板块多股分时同屏联盯分组预设。"""

    groups: list[dict[str, Any]] = Field(default_factory=list)


@router.query(
    "/overview",
    columns=SESSION_COLUMNS,
    response_model=responses.GetIntradayOverviewResponse,
    response_model_exclude_unset=True,
)
async def get_intraday_overview(
    strategy_id: str | None = Query(None, description="可选：仅过滤返回单项策略信号"),
    exclude_st: bool = Query(True, description="是否默认剔除 ST/*ST 标的"),
) -> dict[str, Any]:
    """获取盘中大盘红绿灯总闸门（GATE-01）+ 7 大盘中策略实时命中汇总 + 题材五维共振矩阵。"""
    c = get_container()
    try:
        return await c.intraday_strategy_engine.get_overview(
            strategy_id=strategy_id, exclude_st=exclude_st
        )
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.query(
    "/holding-t-signals",
    columns=SESSION_COLUMNS,
    response_model=responses.GetHoldingTSignalsResponse,
    response_model_exclude_unset=True,
)
async def get_holding_t_signals() -> dict[str, Any]:
    """获取本地模拟持仓股的盘中正 T / 倒 T 辅助信号与防守预警（STRAT-07）。"""
    c = get_container()
    try:
        return await c.intraday_strategy_engine.get_holding_t_signals()
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.query(
    "/seal-radar",
    columns=SESSION_COLUMNS,
    response_model=responses.GetSealRadarResponse,
    response_model_exclude_unset=True,
)
async def get_seal_radar(
    only_watch_and_held: bool = Query(False, description="是否仅筛选自选与持仓标的"),
) -> dict[str, Any]:
    """获取冲板封单质量榜与已涨停封单衰减防炸雷达（STRAT-06）。"""
    c = get_container()
    try:
        return await c.intraday_strategy_engine.get_seal_radar(
            only_watch_and_held=only_watch_and_held
        )
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.query(
    "/signal-history",
    columns=SESSION_COLUMNS,
    response_model=responses.GetSignalHistoryResponse,
    response_model_exclude_unset=True,
)
async def get_signal_history(
    strategy_id: str | None = Query(None, description="按策略 ID 过滤历史信号"),
    days: int = Query(20, ge=1, le=90, description="回溯天数"),
) -> dict[str, Any]:
    """查询盘中策略历史触发记录及 T+1 真实开盘/最高/收盘兑现胜率统计。"""
    c = get_container()
    return await c.intraday_strategy_engine.get_signal_history(strategy_id=strategy_id, days=days)


@router.query(
    "/linkage-compare",
    publish_tool=True,
    columns=SESSION_COLUMNS,
    response_model=responses.GetSectorLinkageCompareResponse,
    response_model_exclude_unset=True,
)
async def get_sector_linkage_compare(
    concept: str = Query("", description="目标概念或行业板块（留空则按 symbol 匹配，两者均无时优先选有成分股可比较的资金净流入领先板块）"),
    symbol: str = Query("", description="可选焦点个股代码或名称"),
    trade_date: str | None = Query(None, description="可选交易日 YYYY-MM-DD（盘后或历史日直读归档分时）"),
    include_bars: bool = Query(True, description="是否附带核心角色同步 1m 归一化分时曲线"),
) -> dict[str, Any]:
    """盘中/盘后板块联动与五类核心角色（前排/中军/20cm/低位补涨/拖累锚）分时对比舱与防诱多诊断。"""
    c = get_container()
    try:
        return await c.sector_linkage_engine.get_sector_compare_cockpit(
            concept=concept,
            symbol=symbol,
            trade_date=trade_date,
            include_bars=include_bars,
        )
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.query(
    "/sector-radar",
    publish_tool=True,
    columns=SESSION_COLUMNS,
    response_model=responses.GetSectorIntradayRadarResponse,
    response_model_exclude_unset=True,
)
async def get_sector_intraday_radar(
    trade_date: str | None = Query(None, description="可选交易日 YYYY-MM-DD，默认当前有效交易日"),
) -> dict[str, Any]:
    """获取盘中板块资金进攻/退潮双翼雷达、全天强度分时赛跑、跷跷板、电风扇轮动、情绪微观轨与负反馈墙。"""
    c = get_container()
    try:
        return await c.sector_linkage_engine.get_intraday_radar(trade_date=trade_date)
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.query(
    "/sector-minute-samples",
    publish_tool=True,
    columns=SESSION_COLUMNS,
    response_model=responses.SectorMinuteSamples,
    response_model_exclude_unset=True,
)
async def get_sector_minute_samples(trade_date: date | None = None) -> dict[str, Any]:
    """查询同一交易日的板块指数分时、成分股等权分时和样本红盘率，默认当前有效交易日。"""
    day = trade_date or trading_calendar.effective_data_trading_day()
    try:
        return await get_container().sector_linkage_engine.get_sector_minute_samples(day.isoformat())
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.job(
    "/capture-frame",
    columns=SESSION_COLUMNS,
    invalidates=["intraday-overview", "intraday-signal-history", "intraday-sector-radar", "sector-minute-samples", "sector-linkage-compare", "post-market-replay"],
    response_model=responses.TriggerIntradayTimelineCaptureResponse,
    response_model_exclude_unset=True,
)
async def trigger_intraday_timeline_capture() -> dict[str, Any]:
    """手动采集板块强度与情绪时间轴帧，交易时段同步归档策略信号。"""
    c = get_container()
    return await c.sector_linkage_engine.capture_intraday_timeline_frame(force=True)


@router.query(
    "/batch-1m",
    publish_tool=True,
    columns=SESSION_COLUMNS,
    response_model=responses.GetBatchIntraday1MResponse,
    response_model_exclude_unset=True,
)
async def get_batch_intraday_1m(
    symbols: str = Query(..., description="逗号分隔的证券代码列表（最多 32 只），如 000158.SZ,002261.SZ"),
    trade_date: str | None = Query(None, description="可选交易日 YYYY-MM-DD（历史日读取 DuckDB 归档分时）"),
    include_index: bool = Query(False, description="是否附带上证指数 1m 基准曲线"),
) -> dict[str, Any]:
    """批量返回多只个股的 1m 归一化分时曲线（含 VWAP 均价线、量能与关键节点），供联动卡片与复盘多股同屏对比使用。"""
    c = get_container()
    sym_list = [s.strip() for s in symbols.split(",") if s.strip()]
    return await c.sector_linkage_engine.get_batch_intraday_1m(
        sym_list,
        trade_date=trade_date,
        include_index=include_index,
    )


@router.query(
    "/override",
    columns=SESSION_COLUMNS,
    response_model=responses.GetIntradayLiveOverrideResponse,
    response_model_exclude_unset=True,
)
async def get_intraday_live_override() -> dict[str, Any]:
    """读取当日盘中临盘覆写状态（跨交易日自动复位）。"""
    return await get_container().intraday_strategy_engine.get_live_override()


@router.put("/override", response_model=responses.UpdateIntradayLiveOverrideResponse, response_model_exclude_unset=True)
async def update_intraday_live_override(req: LiveOverrideRequest) -> dict[str, Any]:
    """设置盘中临盘覆写（强制切换闸门模式、豁免 VIX 折扣、临时解锁策略或微调追高/置信度阈值）。"""
    return await get_container().intraday_strategy_engine.set_live_override(req.model_dump())


@router.delete("/override", response_model=responses.ResetIntradayLiveOverrideResponse, response_model_exclude_unset=True)
async def reset_intraday_live_override() -> dict[str, Any]:
    """一键复位盘中临盘覆写，恢复模型原始闸门与参数。"""
    return await get_container().intraday_strategy_engine.clear_live_override()


@router.command(
    "/signals/{signal_id}/action",
    preview=changes.signal,
    invalidates=["intraday-overview", "intraday-signal-history", "intraday-blacklist"],
    response_model=responses.ActOnIntradaySignalResponse,
    response_model_exclude_unset=True,
)
async def act_on_intraday_signal(signal_id: str, req: SignalActionRequest) -> dict[str, Any]:
    """处理盘中策略信号。可忽略、标记已上车、追踪、恢复或拉黑标的。"""
    c = get_container()
    try:
        if req.action == "blacklisted":
            bl = await c.intraday_strategy_engine.add_blacklist(
                req.symbol, name=req.name, reason=req.note or "盘中信号页一键拉黑", days=req.blacklist_days
            )
            await c.intraday_strategy_engine.set_signal_action(
                signal_id, symbol=req.symbol, action="ignored", note=req.note or "已拉黑"
            )
            return {"signal_id": signal_id, "action": "blacklisted", "blacklist": bl}
        return await c.intraday_strategy_engine.set_signal_action(
            signal_id, symbol=req.symbol, action=req.action, note=req.note
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.query(
    "/blacklist",
    columns=frozenset("symbol name expires_date".split()),
    response_model=responses.ListIntradayBlacklistResponse,
    response_model_exclude_unset=True,
)
async def list_intraday_blacklist() -> dict[str, Any]:
    """列出当前生效的全局屏蔽黑名单。"""
    items = await get_container().intraday_strategy_engine.list_blacklist()
    return {"count": len(items), "items": items}


@router.command(
    "/blacklist",
    method="POST",
    preview=changes.blacklist,
    invalidates=["intraday-blacklist", "intraday-overview"],
    response_model=responses.AddIntradayBlacklistResponse,
    response_model_exclude_unset=True,
)
async def add_intraday_blacklist(req: BlacklistAddRequest) -> dict[str, Any]:
    """添加标的至全局屏蔽黑名单。"""
    try:
        item = await get_container().intraday_strategy_engine.add_blacklist(
            req.symbol, name=req.name, days=req.days,
            reason=req.reason if "reason" in req.model_fields_set else None,
        )
        return {"saved": True, "item": item}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/blacklist/{symbol}", response_model=responses.RemoveIntradayBlacklistResponse, response_model_exclude_unset=True)
async def remove_intraday_blacklist(symbol: str) -> dict[str, Any]:
    """从全局黑名单移出指定标的。"""
    try:
        ok = await get_container().intraday_strategy_engine.remove_blacklist(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail="黑名单中未找到该标的")
    return {"deleted": True, "symbol": symbol}


@router.query(
    "/compare-groups",
    columns=SESSION_COLUMNS,
    response_model=responses.GetIntradayCompareGroupsResponse,
    response_model_exclude_unset=True,
)
async def get_intraday_compare_groups() -> dict[str, Any]:
    """获取跨板块多股分时同屏联盯分组预设。"""
    groups = await get_container().intraday_strategy_engine.get_compare_groups()
    return {"groups": groups}


@router.command(
    "/compare-groups",
    method="PUT",
    preview=changes.compare,
    invalidates=["compare-groups"],
    response_model=responses.SaveIntradayCompareGroupsResponse,
    response_model_exclude_unset=True,
)
async def save_intraday_compare_groups(req: CompareGroupsSaveRequest) -> dict[str, Any]:
    """持久化保存跨板块多股分时同屏联盯分组预设。"""
    groups = await get_container().intraday_strategy_engine.save_compare_groups(req.groups)
    return {"saved": True, "groups": groups}
