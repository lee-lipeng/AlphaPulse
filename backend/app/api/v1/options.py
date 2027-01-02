"""A 股每日股票期权、中金所机构多空单与个股衍生品联合分析路由（/api/v1/options）。"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Path, Query
from pydantic import BaseModel, Field, field_validator

from app.container import get_container
from app.domains.fields import OPTION_COLUMNS, QUOTE_COLUMNS, READ_COLUMNS
from app.engines.options_parsers import CFFEX_PRODUCTS
from app.operations import QueryRouter
from app.schemas import options as responses

router = QueryRouter(prefix="/options", tags=["股票期权与机构多空"])


class OptionsSyncRequest(BaseModel):
    """手动触发期权与中金所机构多空数据落湖回补请求体。"""

    backfill_days: int = Field(default=10, ge=1, le=30, description="回补最近 N 个已收盘交易日")
    products: list[str] | None = Field(
        default=None,
        description="可选：限定同步的中金所品种列表（默认全量 IF/IH/IC/IM/IO/MO/HO）",
    )

    @field_validator("products")
    @classmethod
    def supported_products(cls, products: list[str] | None) -> list[str] | None:
        if products is None:
            return None
        codes = list(dict.fromkeys(value.strip().upper() for value in products))
        if not codes or any(code not in CFFEX_PRODUCTS for code in codes):
            raise ValueError("请选择有效的中金所品种")
        return codes


@router.query(
    "/overview",
    publish_tool=True,
    columns=OPTION_COLUMNS,
    response_model=responses.GetOptionsOverviewResponse,
    response_model_exclude_unset=True,
)
async def get_options_overview(
    underlying: str = Query(default="510300.SH", description="焦点 ETF 股票期权标的"),
    cffex_var: str = Query(default="IF", description="焦点中金所品种 IF/IH/IC/IM/IO/MO/HO"),
    expiry_month: str | None = Query(default=None, description="期权链到期月份，如 2026-12"),
    window_days: int = Query(default=30, ge=5, le=120, description="历史趋势窗口天数"),
    focus_broker: str = Query(default="中信期货", description="重点追踪的机构会员简称"),
) -> dict[str, Any]:
    """全市场 9 大股票期权每日统计、QVIX、期权链量化分析、中金所机构多空单与期权龙虎榜总览。"""
    c = get_container()
    return await c.options_engine.get_options_overview(
        underlying=underlying,
        cffex_var=cffex_var,
        expiry_month=expiry_month,
        window_days=window_days,
        focus_broker=focus_broker,
    )


@router.query(
    "/chain/{underlying}",
    columns=OPTION_COLUMNS,
    external=True,
    response_model=responses.GetOptionChainResponse,
    response_model_exclude_unset=True,
)
async def get_option_chain(
    underlying: str = Path(examples=["510300.SH"]),
    expiry_month: str | None = Query(default=None, description="期权到期月份，如 2026-12"),
) -> dict[str, Any]:
    """查询上证50、沪深300等标的的期权链，支持按 ETF 和月份筛选，返回 T 型报价、Greeks、Max Pain、持仓墙与净 Gamma 敞口。"""
    c = get_container()
    return await c.options_engine.get_option_chain(
        underlying=underlying,
        expiry_month=expiry_month,
    )


@router.query(
    "/institutions",
    publish_tool=True,
    columns=QUOTE_COLUMNS,
    response_model=responses.GetCffexInstitutionsResponse,
    response_model_exclude_unset=True,
)
async def get_cffex_institutions(
    product: str = Query(default="IF", description="中金所品种代码 IF/IH/IC/IM/IO/MO/HO"),
    trade_date: str | None = Query(default=None, description="指定交易日 YYYY-MM-DD（默认最新）"),
    window_days: int = Query(default=30, ge=5, le=120),
    focus_broker: str = Query(default="中信期货", description="单机构历史曲线焦点会员"),
) -> dict[str, Any]:
    """获取中金所每日机构会员多空单排行榜与前20机构/重点席位历史净持仓曲线。"""
    c = get_container()
    return await c.options_engine.get_institution_positions(
        product=product,
        trade_date=trade_date,
        window_days=window_days,
        focus_broker=focus_broker,
    )


@router.query(
    "/stock/{symbol}",
    publish_tool=True,
    columns=OPTION_COLUMNS,
    response_model=responses.GetStockDerivativesFusionResponse,
    response_model_exclude_unset=True,
)
async def get_stock_derivatives_fusion(symbol: str) -> dict[str, Any]:
    """单只 A 股个股的每日两融多空单、龙虎榜机构买卖与锚定股票期权/期指机构联合深度分析。"""
    c = get_container()
    try:
        return await c.options_engine.get_stock_derivatives_fusion(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.job(
    "/sync",
    columns=READ_COLUMNS,
    invalidates=["options-overview", "options-chain", "options-cffex-inst"],
    response_model=responses.SyncDailyOptionsDataResponse,
    response_model_exclude_unset=True,
)
async def sync_daily_options_data(req: OptionsSyncRequest) -> dict[str, Any]:
    """同步股票期权、机构持仓和期权龙虎榜。将每日股票期权统计和中金所机构多空持仓等数据写入本地行情库。"""
    c = get_container()
    body = req
    return await c.options_engine.sync_daily_options_to_lake(
        backfill_days=body.backfill_days,
        products=body.products,
    )
