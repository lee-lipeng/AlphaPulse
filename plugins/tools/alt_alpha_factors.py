"""官方数据工具插件：A 股另类预期差因子雷达（股东户数筹码沉淀 / 机构调研频次 / PEAD 业绩预告超预期）。

通过 `PluginCategory.TOOL` 注册后，自动同步暴露给：
1. AlphaPulse AI 副驾驶 Function Calling（回答个股筹码沉淀、机构调研与业绩预期差问题）；
2. 外部 MCP Server（Claude Desktop / Cursor 等直接调用 `get_alt_alpha_factors`）；
3. Open REST Tool Gateway（`POST /api/v1/tools/get_alt_alpha_factors/invoke`）。
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.core.calendar import CN_TZ
from app.core.http import shared_http_pool
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.core.symbol import normalize_symbol
from app.operations import Input
from app.tools.base import BaseDataTool

_EM_DC_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_EM_HEADERS = {"Referer": "https://data.eastmoney.com/"}


def parse_holder_count_trend(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """解析多期股东户数记录（按截止日期降序），识别连续筹码集中/发散趋势。"""
    cleaned: list[dict[str, Any]] = []
    for r in rows[:6]:
        num = r.get("HOLDER_NUM")
        if num is None:
            continue
        try:
            n_val = float(num)
        except (TypeError, ValueError):
            continue
        chg = r.get("HOLDER_NUM_RATIO")
        cleaned.append(
            {
                "end_date": str(r.get("END_DATE") or "")[:10],
                "holder_num": round(n_val),
                "change_pct": round(float(chg), 2) if chg is not None else None,
            }
        )
    if not cleaned:
        return {"available": False, "consecutive_decline_periods": 0, "signal": "暂无股东户数数据", "history": []}

    decline_streak = 0
    for i in range(len(cleaned) - 1):
        if cleaned[i]["holder_num"] < cleaned[i + 1]["holder_num"]:
            decline_streak += 1
        else:
            break

    latest_chg = cleaned[0]["change_pct"]
    if decline_streak >= 2:
        signal = f"筹码连续 {decline_streak} 期沉淀（最新 {cleaned[0]['holder_num']:,} 户）"
    elif latest_chg is not None and latest_chg <= -5.0:
        signal = f"单期股东户数锐减 {latest_chg:.1f}%（主力锁仓关注）"
    elif latest_chg is not None and latest_chg >= 10.0:
        signal = f"股东户数骤增 +{latest_chg:.1f}%（筹码趋于发散）"
    else:
        signal = f"最新股东户数 {cleaned[0]['holder_num']:,} 户（变化平稳）"

    return {
        "available": True,
        "latest_end_date": cleaned[0]["end_date"],
        "latest_holder_num": cleaned[0]["holder_num"],
        "latest_change_pct": latest_chg,
        "consecutive_decline_periods": decline_streak,
        "signal": signal,
        "history": cleaned[:4],
    }


def parse_inst_research_trend(
    rows: list[dict[str, Any]], *, ref_date: date | None = None
) -> dict[str, Any]:
    """统计近 30 / 90 日机构调研频次与参与机构总数，捕捉聪明钱提前潜伏。"""
    today = ref_date or datetime.now(CN_TZ).date()
    cnt_30d = 0
    org_30d = 0
    cnt_90d = 0
    org_90d = 0
    latest_date = ""
    for r in rows:
        d_str = str(r.get("RECEIVE_START_DATE") or r.get("NOTICE_DATE") or "")[:10]
        try:
            rd = date.fromisoformat(d_str)
        except ValueError:
            continue
        delta = (today - rd).days
        if delta < 0 or delta > 90:
            continue
        if not latest_date:
            latest_date = d_str
        org_n = int(r.get("SUM") or r.get("ORG_NUM") or 1)
        cnt_90d += 1
        org_90d += org_n
        if delta <= 30:
            cnt_30d += 1
            org_30d += org_n

    if cnt_90d == 0:
        return {
            "available": False,
            "visits_30d": 0,
            "orgs_30d": 0,
            "visits_90d": 0,
            "orgs_90d": 0,
            "signal": "近 90 日暂无公开机构调研记录",
        }

    if org_30d >= 30 or cnt_30d >= 3:
        signal = f"机构密集扎堆调研：近 30 日 {cnt_30d} 次 / 合计 {org_30d} 家机构"
    elif org_30d >= 8:
        signal = f"机构活跃跟踪：近 30 日 {cnt_30d} 次 / {org_30d} 家机构"
    else:
        signal = f"近 90 日调研 {cnt_90d} 次（合计 {org_90d} 家机构，最近 {latest_date}）"

    return {
        "available": True,
        "latest_date": latest_date,
        "visits_30d": cnt_30d,
        "orgs_30d": org_30d,
        "visits_90d": cnt_90d,
        "orgs_90d": org_90d,
        "signal": signal,
    }


def parse_pead_forecast(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """解析最新业绩预告/快报（PEAD 盈余漂移催化），提取预增/扭亏/预亏类型与增速中值。"""
    if not rows:
        return {"available": False, "signal": "近期无业绩预告"}
    r0 = rows[0]
    p_type = str(r0.get("PREDICT_TYPE") or "").strip()
    report_date = str(r0.get("REPORT_DATE") or "")[:10]
    notice_date = str(r0.get("NOTICE_DATE") or "")[:10]
    chg_min = r0.get("ADD_AMP_LOWER")
    chg_max = r0.get("ADD_AMP_UPPER")
    mid_yoy: float | None = None
    vals = []
    for raw in (chg_min, chg_max):
        if raw is not None:
            try:
                vals.append(float(raw))
            except (TypeError, ValueError):
                pass
    if vals:
        mid_yoy = round(sum(vals) / len(vals), 1)

    positive_types = ("预增", "扭亏", "略增", "续盈")
    negative_types = ("预减", "略减", "首亏", "续亏", "增亏")
    bias = (
        "bullish"
        if any(k in p_type for k in positive_types)
        else ("bearish" if any(k in p_type for k in negative_types) else "neutral")
    )
    yoy_str = f"（预计净利同比 {mid_yoy:+.1f}%）" if mid_yoy is not None else ""
    return {
        "available": True,
        "notice_date": notice_date,
        "report_date": report_date,
        "predict_type": p_type or "业绩预告",
        "profit_yoy_mid_pct": mid_yoy,
        "bias": bias,
        "signal": f"{report_date} 业绩预告【{p_type or '公告'}】{yoy_str}",
    }


def compute_alt_alpha_score(
    holder: dict[str, Any], research: dict[str, Any], pead: dict[str, Any]
) -> tuple[float, list[str]]:
    """合成 0~100 A 股另类预期差综合评分与标签列表。"""
    score = 50.0
    tags: list[str] = []

    if holder.get("available"):
        streak = int(holder.get("consecutive_decline_periods") or 0)
        chg = holder.get("latest_change_pct")
        if streak >= 3:
            score += 18.0
            tags.append(f"股东户数连降{streak}期(强锁仓)")
        elif streak == 2:
            score += 12.0
            tags.append("股东户数连降2期(筹码沉淀)")
        elif chg is not None and float(chg) <= -5.0:
            score += 8.0
            tags.append(f"户数锐减{float(chg):.1f}%")
        elif chg is not None and float(chg) >= 12.0:
            score -= 10.0
            tags.append("股东户数大幅发散")

    if research.get("available"):
        orgs_30 = int(research.get("orgs_30d") or 0)
        if orgs_30 >= 30:
            score += 15.0
            tags.append(f"30日机构扎堆调研({orgs_30}家)")
        elif orgs_30 >= 10:
            score += 8.0
            tags.append(f"30日机构活跃调研({orgs_30}家)")

    if pead.get("available"):
        bias = pead.get("bias")
        mid = pead.get("profit_yoy_mid_pct")
        if bias == "bullish":
            bonus = 18.0 if (mid is not None and float(mid) >= 50.0) else 10.0
            score += bonus
            tags.append(f"PEAD业绩{pead.get('predict_type', '预增')}")
        elif bias == "bearish":
            score -= 22.0
            tags.append(f"业绩{pead.get('predict_type', '预警')}风险")

    return round(max(0.0, min(100.0, score)), 1), tags


class Request(Input):
    symbol: str = Field(min_length=1, max_length=32, description="A 股证券代码或中文简称")


class HolderPeriod(BaseModel):
    end_date: str
    holder_num: int
    change_pct: float | None


class HolderCount(BaseModel):
    available: bool
    latest_end_date: str | None = None
    latest_holder_num: int | None = None
    latest_change_pct: float | None = None
    consecutive_decline_periods: int
    signal: str
    history: list[HolderPeriod]


class Research(BaseModel):
    available: bool
    latest_date: str | None = None
    visits_30d: int
    orgs_30d: int
    visits_90d: int
    orgs_90d: int
    signal: str


class Forecast(BaseModel):
    available: bool
    notice_date: str | None = None
    report_date: str | None = None
    predict_type: str | None = None
    profit_yoy_mid_pct: float | None = None
    bias: str | None = None
    signal: str


class Result(BaseModel):
    symbol: str
    alt_alpha_score: float
    tags: list[str]
    holder_count: HolderCount
    inst_research: Research
    pead_forecast: Forecast
    data_status: str


class AltAlphaFactorsTool(BaseDataTool):
    """获取个股股东户数筹码沉淀、近 30/90 日机构调研与 PEAD 业绩预告超预期因子。"""

    tool_name = "get_alt_alpha_factors"
    label = "另类预期差因子（户数/调研/PEAD）"
    category = "stock"
    description = (
        "免密获取个股近 6 期股东户数变化（识别主力筹码沉淀）、近 30/90 日机构调研频次与"
        "最新业绩预告 PEAD 预期差信号，并输出 0~100 另类预期差综合分。"
    )
    input_model = Request
    result_model = Result
    pages = ("technical", "agents", "screener")
    tags = ("alt_alpha", "holders", "research", "pead", "plugin")

    async def execute(self, container: Any, arguments: dict[str, Any]) -> dict[str, Any]:

        raw_sym = str(arguments.get("symbol") or "").strip()
        resolved, _ = await container.resolve_symbol(raw_sym)
        norm = normalize_symbol(resolved)
        symbol = norm.standard
        code = norm.code

        cache_obj = getattr(container, "cache", None)
        cache_key = f"plugin:alt_alpha:{symbol}"
        if cache_obj is not None:
            cached = await cache_obj.get(cache_key)
            if cached is not None:
                return cached

        client = shared_http_pool.get_client()

        async def _query(params: dict[str, str]) -> list[dict[str, Any]]:
            try:
                resp = await client.get(
                    _EM_DC_URL,
                    params=params,
                    headers=_EM_HEADERS,
                    timeout=httpx.Timeout(3.2, connect=1.5),
                )
                if resp.status_code != 200:
                    return []
                data = resp.json()
                rows = ((data.get("result") or {}).get("data")) if isinstance(data, dict) else None
                return rows if isinstance(rows, list) else []
            except Exception:  # noqa: BLE001
                return []

        holder_rows, research_rows, predict_rows = await asyncio.gather(
            _query(
                {
                    "reportName": "RPT_HOLDERNUM_DET",
                    "columns": "END_DATE,HOLDER_NUM,HOLDER_NUM_RATIO",
                    "filter": f'(SECURITY_CODE="{code}")',
                    "pageNumber": "1",
                    "pageSize": "6",
                    "sortTypes": "-1",
                    "sortColumns": "END_DATE",
                }
            ),
            _query(
                {
                    "reportName": "RPT_ORG_SURVEYNEW",
                    "columns": "RECEIVE_START_DATE,NOTICE_DATE,SUM",
                    "filter": f'(SECURITY_CODE="{code}")',
                    "pageNumber": "1",
                    "pageSize": "12",
                    "sortTypes": "-1",
                    "sortColumns": "RECEIVE_START_DATE",
                }
            ),
            _query(
                {
                    "reportName": "RPT_PUBLIC_OP_NEWPREDICT",
                    "columns": "REPORT_DATE,NOTICE_DATE,PREDICT_TYPE,ADD_AMP_LOWER,ADD_AMP_UPPER",
                    "filter": f'(SECURITY_CODE="{code}")',
                    "pageNumber": "1",
                    "pageSize": "2",
                    "sortTypes": "-1",
                    "sortColumns": "NOTICE_DATE",
                }
            ),
        )

        holder = parse_holder_count_trend(holder_rows)
        research = parse_inst_research_trend(research_rows)
        pead = parse_pead_forecast(predict_rows)
        score, tags = compute_alt_alpha_score(holder, research, pead)

        result = {
            "symbol": symbol,
            "alt_alpha_score": score,
            "tags": tags,
            "holder_count": holder,
            "inst_research": research,
            "pead_forecast": pead,
            "data_status": (
                "ok"
                if (holder.get("available") or research.get("available") or pead.get("available"))
                else "unavailable"
            ),
        }
        if cache_obj is not None and result["data_status"] == "ok":
            await cache_obj.set(cache_key, result, ttl_seconds=21600.0)
        return result

    def summarize(self, result: dict[str, Any]) -> str:
        tags = " / ".join(result.get("tags") or []) or "无显著另类异动"
        return f"{result.get('symbol')} 另类预期差评分 {result.get('alt_alpha_score', 50)} 分（{tags}）"


def register(manager: PluginManager) -> None:
    tool = AltAlphaFactorsTool()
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
