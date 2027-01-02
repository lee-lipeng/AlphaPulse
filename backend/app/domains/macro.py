"""指标由目录驱动，历史值与可知日期一起返回。"""

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.operations import Domain, Input
from app.providers.macro.base import MACRO_SERIES_CATALOG

domain = Domain("macro")


class Filter(Input):
    keyword: str = ""


class Indicator(BaseModel):
    series_id: str
    name: str
    region: str
    category: str
    frequency: str
    unit: str
    description: str
    domestic_available: bool


class Catalog(BaseModel):
    count: int
    items: list[Indicator]


@domain.query("catalog", "搜索全球宏观指标目录、名称、地区和单位", external=True)
async def catalog(ctx, args: Filter) -> Catalog:
    items = [
        Indicator.model_validate(s, from_attributes=True)
        for s in MACRO_SERIES_CATALOG.values()
        if args.keyword.strip().casefold()
        in f"{s.series_id} {s.name} {s.region} {s.category} {s.description}".casefold()
    ]
    return Catalog(count=len(items), items=items)


class Window(Input):
    series_id: str = Field(min_length=1, max_length=100, examples=["US_10Y"], description="使用宏观目录返回的指标 ID")
    limit: int = Field(500, ge=10, le=5000)


class Point(BaseModel):
    obs_date: str
    release_date: str | None = None
    value: float | None
    source: str | None = None


class Series(BaseModel):
    series_id: str
    name: str
    unit: str
    frequency: str
    points: list[Point] = Field(json_schema_extra={"chronological": True})
    coverage: str
    sample_count: int


@domain.query("history", "读取宏观指标历史曲线、观测日、来源和发布日期", external=True)
async def history(ctx, args: Window) -> Series:
    key = args.series_id.strip().upper()
    if key not in MACRO_SERIES_CATALOG:
        raise HTTPException(404, "未登记的宏观指标")
    data = await ctx.global_macro_engine.get_series_history(key, limit=args.limit)
    n = len(data["points"])
    state = "cold_empty" if not n else "partial" if n < args.limit else "ready"
    return Series(**data, sample_count=n, coverage=state)
