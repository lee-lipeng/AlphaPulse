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
