"""国家队持仓多季度穿透、尾盘护盘+IOPV监测与 18 只核心宽基 ETF 交易所真实份额资金流引擎（OPT-04 & OPT-12 · v3.0）。

核心口径与数据对齐规范（与上交所/深交所/东方财富/同花顺完全一致）：
1. 份额来源：直接并发请求上交所官方 `COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L`（单位严格为万份 × 1e4）
   与深交所官方 `scsj_fund_jjgm`（支持按单只 ETF 一次拉取 6 个月日度官方份额，单位严格为份/万份），
   采用 `httpx.AsyncClient(trust_env=False)` 直连，彻底规避系统代理劫持与单位错位；
2. 净值口径：接入天天基金/东方财富官方历史单位净值 `pingzhongdata/{code}.js`（与同花顺 F10 净值四位小数一致），
   严格按 `NetFlow_t = (Shares_t - Shares_{t-1}) × NAV_t` 与 `AUM_t = Shares_t × NAV_t` 核算真实净申赎与规模；
3. 零脏数据与零平线污染：DuckDB `etf_share_daily` 引入 `source` 核验字段，自动隔离并清洗旧版 `legacy` 脏数据，
   严禁将缺失交易日的平线插值写回数据库；
4. 长周期时间线：支持 60 / 120 / 250 / 500 交易日（近 3 月至近 2 年）自由切换，首屏同步拉取近 65 日保证实时准确，
   更长历史自动后台分批回补入库并持久化；同步提供单品、同跟踪指数合并、18 大宽基全口径三条长周期资金流曲线；
5. 国家队季报穿透：直连东财数据中心 `RPT_F10_EH_FREEHOLDERS` 一次拉取近 8 个财报季（约 2 年）全历史十大流通股东，
   支持多季度报告期切换与国家队持仓演变趋势追踪，彻底告别单季度固定截面与错配变动文案。
"""

from __future__ import annotations

import contextvars
import io
import re
import warnings
from datetime import date, timedelta
from typing import Any

from app.core.calendar import trading_calendar

# 18 只核心宽基 ETF（覆盖沪深300四巨头、上证50、中证500、中证1000、中证A500、中证2000、创业板、科创50）
BROAD_ETF_CATALOG: list[dict[str, Any]] = [
    {"symbol": "510300.SH", "name": "华泰柏瑞沪深300ETF", "index_name": "沪深300", "style": "大盘核心", "national_core": True},
    {"symbol": "510310.SH", "name": "易方达沪深300ETF", "index_name": "沪深300", "style": "大盘核心", "national_core": True},
    {"symbol": "159919.SZ", "name": "嘉实沪深300ETF", "index_name": "沪深300", "style": "大盘核心", "national_core": True},
    {"symbol": "510330.SH", "name": "华夏沪深300ETF", "index_name": "沪深300", "style": "大盘核心", "national_core": True},
    {"symbol": "510050.SH", "name": "华夏上证50ETF", "index_name": "上证50", "style": "超大盘价值", "national_core": True},
    {"symbol": "510100.SH", "name": "易方达上证50ETF", "index_name": "上证50", "style": "超大盘价值", "national_core": False},
    {"symbol": "510500.SH", "name": "南方中证500ETF", "index_name": "中证500", "style": "中盘成长", "national_core": True},
    {"symbol": "510510.SH", "name": "广发中证500ETF", "index_name": "中证500", "style": "中盘成长", "national_core": False},
    {"symbol": "512100.SH", "name": "南方中证1000ETF", "index_name": "中证1000", "style": "小盘成长", "national_core": True},
    {"symbol": "159845.SZ", "name": "华夏中证1000ETF", "index_name": "中证1000", "style": "小盘成长", "national_core": True},
    {"symbol": "560010.SH", "name": "广发中证1000ETF", "index_name": "中证1000", "style": "小盘成长", "national_core": False},
    {"symbol": "512050.SH", "name": "华夏中证A500ETF", "index_name": "中证A500", "style": "新一代宽基", "national_core": False},
    {"symbol": "159338.SZ", "name": "国泰中证A500ETF", "index_name": "中证A500", "style": "新一代宽基", "national_core": False},
    {"symbol": "560530.SH", "name": "摩根中证A500ETF", "index_name": "中证A500", "style": "新一代宽基", "national_core": False},
    {"symbol": "563300.SH", "name": "华泰柏瑞中证2000ETF", "index_name": "中证2000", "style": "微盘弹性", "national_core": False},
    {"symbol": "159915.SZ", "name": "易方达创业板ETF", "index_name": "创业板指", "style": "双创成长", "national_core": False},
    {"symbol": "588000.SH", "name": "华夏科创50ETF", "index_name": "科创50", "style": "双创硬科技", "national_core": False},
    {"symbol": "588080.SH", "name": "易方达科创板50ETF", "index_name": "科创50", "style": "双创硬科技", "national_core": False},
]

# 国家队多季度十大流通股东代表性核心权重与战略科技龙头池
_SHAREHOLDER_SCAN_TARGETS: list[tuple[str, str]] = [
    ("601398.SH", "工商银行"),
    ("601939.SH", "建设银行"),
    ("601288.SH", "农业银行"),
    ("601988.SH", "中国银行"),
    ("601318.SH", "中国平安"),
    ("601628.SH", "中国人寿"),
    ("600036.SH", "招商银行"),
    ("600030.SH", "中信证券"),
    ("600519.SH", "贵州茅台"),
    ("600900.SH", "长江电力"),
    ("601857.SH", "中国石油"),
    ("601088.SH", "中国神华"),
    ("600941.SH", "中国移动"),
    ("601899.SH", "紫金矿业"),
    ("000333.SZ", "美的集团"),
    ("600276.SH", "恒瑞医药"),
    ("688981.SH", "中芯国际"),
    ("002371.SZ", "北方华创"),
    ("600150.SH", "中国船舶"),
    ("300750.SZ", "宁德时代"),
]

_SSE_URL = "https://query.sse.com.cn/commonQuery.do"
_SSE_HEADERS = {
    "Referer": "https://www.sse.com.cn/",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    ),
}
_SZSE_XLSX_URL = "https://www.szse.cn/api/report/ShowReport"
_SZSE_JSON_URL = "https://www.szse.cn/api/report/ShowReport/data"
_SZSE_HEADERS = {
    "Referer": "https://www.szse.cn/market/fund/volume/etf/index.html",
    "User-Agent": _SSE_HEADERS["User-Agent"],
}
_EM_NAV_URL_TMPL = "https://fund.eastmoney.com/pingzhongdata/{code}.js"
_EM_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_NAV_TREND_RE = re.compile(r"Data_netWorthTrend\s*=\s*(\[.*?\]);", re.DOTALL)

# 按协程隔离的请求上下文，避免并发请求互相覆盖窗口长度与强制刷新标志
_CTX_WINDOW_DAYS: contextvars.ContextVar[int] = contextvars.ContextVar("etf_window_days", default=250)
_CTX_FORCE_REFRESH: contextvars.ContextVar[bool] = contextvars.ContextVar("etf_force_refresh", default=False)


def _classify_national_holder(holder_name: str) -> str | None:
    """根据股东全称精准匹配国家队及长线社保/养老金归属类别。"""
    h = holder_name.strip()
    if "中央汇金" in h:
        return "中央汇金"
    if "中国证券金融" in h or "中证金融" in h:
        return "中国证金"
    if "全国社保基金" in h or "社保基金理事会" in h:
        return "社保基金"
    if "基本养老保险" in h:
        return "养老金"
    if (
        "国新投资" in h
        or "中国国新" in h
        or "诚通" in h
        or "国家集成电路产业投资基金" in h
        or "梧桐树" in h
    ):
        return "国新/诚通"
    return None


def _format_report_period(end_date_str: str) -> tuple[str, str]:
    """将 YYYY-MM-DD / YYYYMMDD 财报截止日标准化为 `(2026Q3 (20260930), 20260930)`。"""
    clean = str(end_date_str or "").replace("-", "").strip()[:8]
    if len(clean) != 8 or not clean.isdigit():
        return str(end_date_str or ""), clean
    year = clean[:4]
    month = int(clean[4:6])
    quarter = max(1, min(4, (month - 1) // 3 + 1))
    return f"{year}Q{quarter} ({clean})", clean


def _recent_trading_days(end_dt: date, count: int) -> list[date]:
    """生成不晚于 `end_dt` 的最近 `count` 个候选交易日（降序，最新在前）。"""
    days: list[date] = []
    cursor = end_dt
    max_scan = max(count * 2 + 40, 120)
    for _ in range(max_scan):
        if len(days) >= count:
            break
        if trading_calendar.is_trading_day(cursor):
            days.append(cursor)
        cursor -= timedelta(days=1)
    return days




def _parse_szse_xlsx_bytes(raw_bytes: bytes, target_code: str) -> list[tuple[date, float]]:
    """解析深交所官方 `scsj_fund_jjgm` Excel 字节流（列名明确为 `基金规模(份)`，零单位歧义）。"""
    import pandas as pd

    with warnings.catch_warnings(record=True):
        warnings.simplefilter("always")
        df = pd.read_excel(io.BytesIO(raw_bytes), engine="openpyxl")

    if df is None or df.empty:
        return []

    df = df.dropna(how="all")
    share_col = next(
        (c for c in df.columns if "规模" in str(c) or "份额" in str(c)),
        None,
    )
    if share_col is None or "日期" not in df.columns:
        return []
    is_wan_unit = "万份" in str(share_col)

    out: list[tuple[date, float]] = []
    for r in df.to_dict(orient="records"):
        if "基金代码" in r:
            code_raw = str(r.get("基金代码") or "").split(".")[0].strip().zfill(6)
            if code_raw != target_code:
                continue
        d_raw = r.get("日期")
        if d_raw is None:
            continue
        try:
            dt = d_raw.date() if hasattr(d_raw, "date") else date.fromisoformat(str(d_raw)[:10])
        except (ValueError, TypeError):
            continue
        sh_v = _safe_f(r.get(share_col))
        if sh_v <= 0:
            continue
        out.append((dt, sh_v * 10_000.0 if is_wan_unit else sh_v))
    return out


def _safe_f(val: Any) -> float:
    try:
        if val in (None, "", "-", "--"):
            return 0.0
        s = str(val).replace(",", "").replace("%", "").strip()
        f = float(s)
        return 0.0 if f != f else f
    except (TypeError, ValueError):
        return 0.0
