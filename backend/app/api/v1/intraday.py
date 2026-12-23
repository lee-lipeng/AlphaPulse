"""盘中大盘总闸门与七大实战策略矩阵接口（/api/v1/intraday）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.container import get_container
from app.providers.router import AllProvidersFailedError

router = APIRouter(prefix="/intraday", tags=["盘中实战策略台"])


@router.get("/overview")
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


@router.get("/holding-t-signals")
async def get_holding_t_signals() -> dict[str, Any]:
    """获取本地模拟持仓股的盘中正 T / 倒 T 辅助信号与防守预警（STRAT-07）。"""
    c = get_container()
    try:
        return await c.intraday_strategy_engine.get_holding_t_signals()
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/seal-radar")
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


@router.get("/signal-history")
async def get_signal_history(
    strategy_id: str | None = Query(None, description="按策略 ID 过滤历史信号"),
    days: int = Query(20, ge=1, le=90, description="回溯天数"),
) -> dict[str, Any]:
    """查询盘中策略历史触发记录及 T+1 真实开盘/最高/收盘兑现胜率统计。"""
    c = get_container()
    return await c.intraday_strategy_engine.get_signal_history(strategy_id=strategy_id, days=days)


@router.get("/linkage-compare")
async def get_sector_linkage_compare(
    concept: str = Query("", description="目标细分概念或行业板块名称（留空则按 symbol 或最强主线自动匹配）"),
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


@router.get("/sector-radar")
async def get_sector_intraday_radar(
    trade_date: str | None = Query(None, description="可选交易日 YYYY-MM-DD，默认当前有效交易日"),
) -> dict[str, Any]:
    """获取盘中板块资金进攻/退潮双翼雷达、全天强度分时赛跑、跷跷板、电风扇轮动、情绪微观轨、负反馈墙与决策指引。"""
    c = get_container()
    try:
        return await c.sector_linkage_engine.get_intraday_radar(trade_date=trade_date)
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/capture-frame")
async def trigger_intraday_timeline_capture() -> dict[str, Any]:
    """手动触发采集当前盘中板块强度与情绪微观时间轴帧。"""
    c = get_container()
    return await c.sector_linkage_engine.capture_intraday_timeline_frame(force=True)
