"""官方数据工具插件：A 股可转债双低 / 强赎红灯 / 下修博弈 / 高弹性 T+0 雷达。

数据源：100% 免费东方财富公共数据中心 `RPT_BOND_CB_LIST`（免鉴权），
严格遵守 Zero-Fake 原则：若在线接口暂不可达，明确返回 `available=False` 而不生成任何占位假数据。
"""

from __future__ import annotations

import math
from datetime import datetime
from statistics import median
from typing import Any, ClassVar

import httpx
from pydantic import BaseModel, Field

from app.core.calendar import CN_TZ
from app.core.http import shared_http_pool
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.core.symbol import normalize_symbol
from app.operations import Input
from app.tools.base import BaseDataTool

_EM_DC_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_EM_HEADERS = {"Referer": "https://data.eastmoney.com/kzz/"}


def _to_float(val: Any) -> float | None:
    if val is None or val == "" or val == "-":
        return None
    try:
        v = float(val)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def parse_convertible_bond_rows(
    rows: list[dict[str, Any]],
    *,
    max_double_low: float = 135.0,
    limit: int = 20,
) -> dict[str, Any]:
    """解析可转债全市场原始列表，计算双低排行、强赎红灯预警、下修博弈与高弹性 T+0 联动榜。"""
    parsed: list[dict[str, Any]] = []
    for r in rows:
        code_raw = str(r.get("SECURITY_CODE") or "").strip()
        name = str(r.get("SECURITY_NAME_ABBR") or "").strip()
        if not code_raw or not name:
            continue
        price = _to_float(r.get("CURRENT_BOND_PRICE"))
        if price is None or price <= 0:
            continue
        # 跳过已退市/摘牌/未上市条目
        delist_date = str(r.get("DELIST_DATE") or "").strip()
        if delist_date and delist_date[:10] <= datetime.now(CN_TZ).strftime("%Y-%m-%d"):
            continue

        conv_value = _to_float(r.get("TRANSFER_VALUE") or r.get("CONVERT_VALUE"))
        prem = _to_float(r.get("TRANSFER_PREMIUM_RATIO"))
        if prem is None and conv_value and conv_value > 0:
            prem = (price / conv_value - 1.0) * 100.0
        if prem is None:
            continue

        double_low = round(price + prem, 2)
        stock_code_raw = str(r.get("CONVERT_STOCK_CODE") or "").strip()
        stock_name = str(r.get("SECURITY_SHORT_NAME") or "").strip()
        stock_price = _to_float(r.get("CONVERT_STOCK_PRICE"))
        conv_price = _to_float(r.get("TRANSFER_PRICE"))
        remain_yi = _to_float(
            r.get("REMAIN_SIZE") or r.get("ACTUAL_ISSUE_SCALE") or r.get("ISSUE_SCALE")
        )
        rating = str(r.get("RATING") or r.get("CREDIT_RATING") or "—").strip()
        expire_date = str(
            r.get("EXPIRE_DATE") or r.get("CEASE_DATE") or r.get("MATURITY_DATE") or ""
        )[:10]
        redeem_clause = str(r.get("REDEEM_TRIG_PRICE") or "")
        notice_title = str(r.get("NOTICE_TITLE") or r.get("REDEEM_STATUS") or "").strip()

        try:
            bond_symbol = normalize_symbol(code_raw).standard
        except ValueError:
            bond_symbol = code_raw
        try:
            stock_symbol = normalize_symbol(stock_code_raw).standard if stock_code_raw else ""
        except ValueError:
            stock_symbol = stock_code_raw

        # 强赎预警识别：转股价值 >= 130（即正股达到 130% 强赎触发线）或公告含“强赎/赎回”
        redeem_triggered = bool(
            (conv_value is not None and conv_value >= 130.0)
            or ("强赎" in notice_title)
            or ("提前赎回" in notice_title)
        )
        redeem_risk_level = "none"
        redeem_reason = ""
        if "强赎" in notice_title or "提前赎回" in notice_title:
            redeem_risk_level = "red"
            redeem_reason = f"强赎公告提示：{notice_title[:28]}"
        elif conv_value is not None and conv_value >= 130.0 and prem >= 8.0:
            redeem_risk_level = "red"
            redeem_reason = f"转股价值 {conv_value:.1f} ≥ 130 且溢价 {prem:.1f}%（强赎杀溢价高危）"
        elif conv_value is not None and conv_value >= 130.0:
            redeem_risk_level = "warn"
            redeem_reason = f"正股处于 130% 强赎计数触发区（转股价值 {conv_value:.1f}）"

        # 下修博弈特征：债价较低（<=114）且转股价值深度折价（<=80），下修转股价诉求强
        is_downward_watch = bool(
            price <= 114.0 and conv_value is not None and 25.0 <= conv_value <= 80.0 and prem >= 25.0
        )

        # 高弹性股性 T+0 特征：低溢价（<=15%）且价格未极端透支（<=145）且非红灯强赎
        is_high_beta_t0 = bool(
            -5.0 <= prem <= 15.0 and 100.0 <= price <= 145.0 and redeem_risk_level != "red"
        )

        parsed.append(
            {
                "symbol": bond_symbol,
                "name": name,
                "price": round(price, 3),
                "convert_value": round(conv_value, 2) if conv_value is not None else None,
                "premium_rate_pct": round(prem, 2),
                "double_low": double_low,
                "stock_symbol": stock_symbol,
                "stock_name": stock_name,
                "stock_price": round(stock_price, 2) if stock_price is not None else None,
                "convert_price": round(conv_price, 2) if conv_price is not None else None,
                "remain_scale_yi": round(remain_yi, 2) if remain_yi is not None else None,
                "rating": rating,
                "expire_date": expire_date,
                "redeem_triggered": redeem_triggered,
                "redeem_risk_level": redeem_risk_level,
                "redeem_reason": redeem_reason or (f"强赎触发价 {redeem_clause}" if redeem_triggered and redeem_clause else ""),
                "is_downward_watch": is_downward_watch,
                "is_high_beta_t0": is_high_beta_t0,
            }
        )

    if not parsed:
        return {
            "available": False,
            "total_bonds": 0,
            "median_price": None,
            "median_premium_pct": None,
            "median_double_low": None,
            "double_low_top": [],
            "redeem_alerts": [],
            "downward_revision_watch": [],
            "high_beta_t0": [],
        }

    prices = (x["price"] for x in parsed)
    prems = (x["premium_rate_pct"] for x in parsed)
    dls = (x["double_low"] for x in parsed)

    double_low_top = sorted(
        [x for x in parsed if x["double_low"] <= max_double_low and x["redeem_risk_level"] != "red"],
        key=lambda x: x["double_low"],
    )[:limit]

    redeem_alerts = sorted(
        [x for x in parsed if x["redeem_risk_level"] in ("red", "warn")],
        key=lambda x: (0 if x["redeem_risk_level"] == "red" else 1, -x["premium_rate_pct"]),
    )[:limit]

    downward_watch = sorted(
        [x for x in parsed if x["is_downward_watch"]],
        key=lambda x: (x["price"], x["convert_value"] or 999.0),
    )[:limit]

    high_beta_t0 = sorted(
        [x for x in parsed if x["is_high_beta_t0"]],
        key=lambda x: (abs(x["premium_rate_pct"]), x["price"]),
    )[:limit]

    return {
        "available": True,
        "total_bonds": len(parsed),
        "median_price": round(median(prices), 2),
        "median_premium_pct": round(median(prems), 2),
        "median_double_low": round(median(dls), 2),
        "double_low_top": double_low_top,
        "redeem_alerts": redeem_alerts,
        "downward_revision_watch": downward_watch,
        "high_beta_t0": high_beta_t0,
    }


class Request(Input):
    max_double_low: float = Field(135, gt=0, description="现价与转股溢价率百分点之和的上限")
    limit: int = Field(20, ge=5, le=50, description="每个榜单返回条数")


class Bond(BaseModel):
    symbol: str
    name: str
    price: float
    convert_value: float | None
    premium_rate_pct: float
    double_low: float
    stock_symbol: str
    stock_name: str
    stock_price: float | None
    convert_price: float | None
    remain_scale_yi: float | None
    rating: str
    expire_date: str
    redeem_triggered: bool
    redeem_risk_level: str
    redeem_reason: str
    is_downward_watch: bool
    is_high_beta_t0: bool


class Result(BaseModel):
    as_of: str
    source: str
    source_status: str
    max_double_low: float
    available: bool
    total_bonds: int
    median_price: float | None
    median_premium_pct: float | None
    median_double_low: float | None
    double_low_top: list[Bond]
    redeem_alerts: list[Bond]
    downward_revision_watch: list[Bond]
    high_beta_t0: list[Bond]


class ConvertibleBondRadarTool(BaseDataTool):
    """A 股可转债双低排行、强赎预警、下修博弈与正股 T+0 联动工具插件。"""

    tool_name: ClassVar[str] = "get_convertible_bond_radar"
    label: ClassVar[str] = "可转债双低 / 强赎 / 下修博弈雷达"
    category: ClassVar[str] = "research"
    pages: ClassVar[tuple[str, ...]] = ("national", "screener", "trend")
    tags: ClassVar[tuple[str, ...]] = ("可转债", "双低", "强赎预警", "下修博弈", "T+0", "插件")
    description: ClassVar[str] = (
        "基于免费东方财富公共数据扫描全市场可转债，输出市场价格/溢价率中位数、"
        "双低排行、强赎杀溢价红灯预警、低价深度折价下修博弈池与低溢价 T+0 股性转债。"
    )
    publication = "shared"
    input_model = Request
    result_model = Result
    timeout_sec: ClassVar[float] = 15.0

    async def execute(self, container: Any, arguments: dict[str, Any]) -> dict[str, Any]:
        max_dl = float(arguments.get("max_double_low") or 135.0)
        limit = max(5, min(50, int(arguments.get("limit") or 20)))

        cache_obj = getattr(container, "cache", None)
        cache_key = f"plugin:cb_radar:{round(max_dl, 1)}:{limit}"
        if cache_obj is not None:
            cached = await cache_obj.get(cache_key)
            if cached is not None:
                return cached

        client = shared_http_pool.get_client()
        raw_rows: list[dict[str, Any]] = []
        source_status = "ok"
        try:
            # 按发行日期降序拉取前 2 页（1000 条）并联表实时行情 quoteColumns，完整覆盖全部存续可转债
            for page in (1, 2):
                resp = await client.get(
                    _EM_DC_URL,
                    params={
                        "reportName": "RPT_BOND_CB_LIST",
                        "columns": "ALL",
                        "quoteColumns": (
                            "f2~01~CONVERT_STOCK_CODE~CONVERT_STOCK_PRICE,"
                            "f235~10~SECURITY_CODE~TRANSFER_PRICE,"
                            "f236~10~SECURITY_CODE~TRANSFER_VALUE,"
                            "f2~10~SECURITY_CODE~CURRENT_BOND_PRICE,"
                            "f237~10~SECURITY_CODE~TRANSFER_PREMIUM_RATIO,"
                            "f239~10~SECURITY_CODE~RESALE_TRIG_PRICE,"
                            "f240~10~SECURITY_CODE~REDEEM_TRIG_PRICE"
                        ),
                        "pageNumber": str(page),
                        "pageSize": "500",
                        "sortTypes": "-1",
                        "sortColumns": "PUBLIC_START_DATE",
                        "source": "WEB",
                        "client": "WEB",
                    },
                    headers=_EM_HEADERS,
                    timeout=httpx.Timeout(6.5, connect=2.5),
                )
                if resp.status_code != 200:
                    source_status = f"http_{resp.status_code}"
                    break
                payload = resp.json()
                page_rows = ((payload.get("result") or {}).get("data")) if isinstance(payload, dict) else None
                if not isinstance(page_rows, list) or not page_rows:
                    break
                raw_rows.extend(page_rows)
                if len(page_rows) < 500:
                    break
        except Exception as exc:  # noqa: BLE001
            source_status = f"unavailable: {type(exc).__name__}"

        parsed = parse_convertible_bond_rows(raw_rows, max_double_low=max_dl, limit=limit)
        result = {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "source": "eastmoney_public_cb",
            "source_status": source_status if parsed["available"] else (source_status if source_status != "ok" else "empty"),
            "max_double_low": max_dl,
            **parsed,
        }
        if cache_obj is not None and parsed["available"]:
            await cache_obj.set(cache_key, result, ttl_seconds=300.0)
        return result

    def summarize(self, result: dict[str, Any]) -> str:
        if not result.get("available"):
            return "可转债雷达暂不可用（东财公共接口暂未返回有效行情）"
        return (
            f"全市场 {result.get('total_bonds', 0)} 只可转债：价格中位数 {result.get('median_price')} 元、"
            f"溢价率中位数 {result.get('median_premium_pct')}%、双低中位数 {result.get('median_double_low')}，"
            f"强赎触发/预警 {len(result.get('redeem_alerts') or [])} 只。"
        )


def register(manager: PluginManager) -> None:
    tool = ConvertibleBondRadarTool()
    manager.register(
        PluginDescriptor(
            plugin_id=tool.tool_name,
            name=tool.label,
            category=PluginCategory.TOOL,
            version="1.0.0",
            builtin=False,
            description=tool.description,
            author="AlphaPulse",
            instance=tool,
        )
    )
