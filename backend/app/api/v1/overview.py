"""首页首屏分组聚合。市场组包含本机同步诊断，与私人账本均需交互身份，单项失败时保留其他结果。"""

import asyncio
from collections.abc import Awaitable
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field, ValidationError

from app.api.v1 import global_macro, market, notify, research, short_term, watchlist
from app.container import get_container
from app.domains.fields import GLOBAL_MACRO_COLUMNS, RESEARCH_COLUMNS
from app.operations import QueryRouter
from app.schemas.global_macro import GetGlobalMacroOverviewResponse
from app.schemas.market import GetAutoSyncStatusResponse, GetCommandDeckResponse
from app.schemas.notify import ListNotifyLogsResponse
from app.schemas.research import GetMacroTimingOverviewResponse, GetSimulatedPortfolioResponse
from app.schemas.short_term import ListDailyBattlePlanResponse
from app.schemas.watchlist import ListWatchlistResponse

router = QueryRouter(prefix="/overview", tags=["首页"])


class MarketOverview(BaseModel):
    macro: GetMacroTimingOverviewResponse | None = None
    global_macro: GetGlobalMacroOverviewResponse | None = None
    sync: GetAutoSyncStatusResponse | None = None
    errors: list[str] = Field(default_factory=list)


class PersonalOverview(BaseModel):
    deck: GetCommandDeckResponse | None = None
    watchlist: ListWatchlistResponse | None = None
    portfolio: GetSimulatedPortfolioResponse | None = None
    logs: ListNotifyLogsResponse | None = None
    plan: ListDailyBattlePlanResponse | None = None
    errors: list[str] = Field(default_factory=list)


async def _collect(
    schema: type[BaseModel], *, defer: str | None = None, timeout: float = 3.0, **jobs: Awaitable[Any]
) -> dict[str, Any]:
    # 冷启动只取消本次等待。底层 singleflight 保留计算，前端单项补取可复用。
    pending = asyncio.gather(jobs.pop(defer), return_exceptions=True) if defer else None
    try:
        results = await asyncio.gather(
            *(asyncio.wait_for(job, timeout=timeout) for job in jobs.values()), return_exceptions=True
        )
        fields = dict(zip(jobs, results, strict=True))
        if defer and pending is not None and pending.done():
            fields[defer] = pending.result()[0]
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
    data: dict[str, Any] = {"errors": []}
    for key, result in fields.items():
        if isinstance(result, BaseException):
            logger.warning(f"首页分项 {key} 暂不可用 {type(result).__name__}")
            data["errors"].append(key)
        else:
            try:
                schema.model_validate({key: result})
            except ValidationError:
                logger.warning(f"首页分项 {key} 返回格式异常")
                data["errors"].append(key)
            else:
                data[key] = result
    return data


@router.query(
    "/market",
    columns=GLOBAL_MACRO_COLUMNS | RESEARCH_COLUMNS,
    response_model=MarketOverview,
    response_model_exclude_unset=True,
)
async def market_overview(defer_macro: bool = False) -> dict[str, Any]:
    """首页市场总览，汇总宏观、全球宏观、自动同步状态及各分项加载错误。"""
    return await get_container().cache.singleflight(
        f"overview:market:{defer_macro}", lambda: _market_snapshot(defer_macro)
    )


async def _market_snapshot(defer_macro: bool) -> dict[str, Any]:
    # 首屏并行补取慢项，完整查询给 ERP 的 15 秒冷启动留出时间。
    return await _collect(
        MarketOverview, defer="macro" if defer_macro else None,
        timeout=3.0 if defer_macro else 18.0, macro=research.get_macro_timing_overview(),
        global_macro=global_macro.get_global_macro_overview(False), sync=market.get_auto_sync_status(),
    )


@router.query(
    "/personal",
    columns=RESEARCH_COLUMNS,
    response_model=PersonalOverview,
    response_model_exclude_unset=True,
)
async def personal_overview(defer_deck: bool = False) -> dict[str, Any]:
    """首页个人总览，汇总自选股、模拟持仓、作战计划、消息记录与驾驶舱。"""
    return await _collect(
        PersonalOverview, defer="deck" if defer_deck else None,
        timeout=3.0 if defer_deck else 18.0, deck=market.get_command_deck(),
        watchlist=watchlist.list_watchlist(), portfolio=research.get_simulated_portfolio(),
        logs=notify.list_notify_logs(30, 1, None), plan=short_term.list_daily_battle_plan(None),
    )
