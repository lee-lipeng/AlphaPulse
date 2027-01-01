"""数据覆盖只返回数值，不暴露磁盘路径、密钥或异常正文。"""

from pydantic import BaseModel

from app.operations import Domain, Input

domain = Domain("system")


class Coverage(BaseModel):
    total_symbols: int
    mature_symbols_120d: int
    status: str


@domain.query("coverage", "查询本地行情覆盖范围和可用于回测的成熟样本数量")
async def coverage(ctx, args: Input) -> Coverage:
    stats = await ctx.lake.run_async(ctx.lake.get_stats_cached)
    state = await ctx.lake.run_async(ctx.lake.get_health_dashboard)
    n = state.get("total_symbols") or stats.get("total_symbols") or 0
    mature = state.get("mature_symbols_120d") or 0
    return Coverage(
        total_symbols=n,
        mature_symbols_120d=mature,
        status="cold_empty" if not n else "partial" if mature < n else "ready",
    )


class SourceHealth(BaseModel):
    provider_id: str
    enabled: bool
    available: bool
    state: str


class Health(BaseModel):
    providers: list[SourceHealth]
    plugins: int
    load_failures: int
    channels: int
    channels_enabled: int


@domain.query("availability", "查看数据源可用性、熔断状态、插件与通知渠道启用统计")
async def availability(ctx, args: Input) -> Health:
    from sqlalchemy import func, select

    from app.storage.models import NotifyChannel

    async with ctx.db.read_session() as session:
        total, enabled = (
            await session.execute(
                select(
                    func.count(NotifyChannel.id),
                    func.count(NotifyChannel.id).filter(NotifyChannel.enabled.is_(True)),
                )
            )
        ).one()
    return Health(
        providers=[
            SourceHealth(
                provider_id=r["provider_id"],
                enabled=r["enabled"],
                available=r["available"],
                state=r["health"]["state"],
            )
            for r in ctx.data_router.get_health_snapshot()
        ],
        plugins=len(ctx.plugin_manager.list_all()),
        load_failures=len(ctx.plugin_manager.get_load_errors()),
        channels=total,
        channels_enabled=enabled,
    )
