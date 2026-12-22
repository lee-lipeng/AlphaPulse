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

import asyncio
import contextvars
import io
import json
import re
import warnings
from bisect import bisect_right
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import httpx
from loguru import logger
from sqlalchemy import delete, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import MarketBoard, normalize_symbol
from app.engines.market_sync import MarketSyncService
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import NationalTeamHolding, PortfolioPosition, WatchlistItem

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
_NAV_TREND_RE = re.compile(r"Data_netWorthTrend\s*=\s*(\[.*?\]);", re.S)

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


class NationalEtfEngine:
    """国家队多季度持仓穿透与 18 大宽基 ETF 交易所真实份额长周期资金流引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        market_sync: MarketSyncService,
        cache: MemoryTTLCache,
        db: DatabaseManager | None = None,
    ) -> None:
        self._router = router
        self._lake = lake
        self._market_sync = market_sync
        self._cache = cache
        self._db = db
        self._holder_lock = asyncio.Lock()
        self._sync_lock = asyncio.Lock()
        self._backfill_task: asyncio.Task[None] | None = None
        self._backfill_target_days: int = 0
        self._sse_empty_dates: set[date] = set()
        self._legacy_checked: bool = False

    def _has_live_market_provider(self) -> bool:
        """判断路由是否挂载真实行情源（离线单测桩未挂载 eastmoney 时跳过外网请求）。"""
        get_prov = getattr(self._router, "get_provider", None)
        return callable(get_prov) and get_prov("eastmoney") is not None

    async def get_overview(
        self,
        focus_symbol: str = "510300.SH",
        holder_category: str = "ALL",
        window_days: int = 250,
        report_period: str = "LATEST",
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """聚合 18 只宽基 ETF 交易所真实份额矩阵、长周期历史曲线、尾盘+IOPV 护盘监测与多季度国家队持仓。"""
        syms = [item["symbol"] for item in BROAD_ETF_CATALOG]
        if focus_symbol not in syms:
            focus_symbol = "510300.SH"
        eff_window = max(20, min(600, int(window_days or 250)))

        # 协程隔离传参（保持 `_fetch_official_exchange_shares(syms)` 单参签名兼容单测 monkeypatch）
        tok_win = _CTX_WINDOW_DAYS.set(eff_window)
        tok_ref = _CTX_FORCE_REFRESH.set(bool(force_refresh))
        try:
            return await self._get_overview_impl(
                syms=syms,
                focus_symbol=focus_symbol,
                holder_category=holder_category,
                eff_window=eff_window,
                report_period=report_period,
                force_refresh=force_refresh,
            )
        finally:
            _CTX_WINDOW_DAYS.reset(tok_win)
            _CTX_FORCE_REFRESH.reset(tok_ref)

    async def _get_overview_impl(
        self,
        syms: list[str],
        focus_symbol: str,
        holder_category: str,
        eff_window: int,
        report_period: str,
        force_refresh: bool,
    ) -> dict[str, Any]:

        if force_refresh:
            await self._cache.delete("etf:official_exchange_shares")
            await self._cache.delete("etf:official_nav_history")
            await self._cache.delete("etf:live_iopv_map")
            await self._cache.delete("etf:tail_surge_map")

        quotes_task = self._router.fetch_spot_quotes(syms + ["000001.SH", "000300.SH"])
        exchange_shares_task = self._fetch_official_exchange_shares(syms)
        nav_history_task = self._fetch_official_nav_history(syms)
        iopv_task = self._fetch_live_etf_iopv_map(syms)
        bars_task = asyncio.gather(*[self._load_etf_bars(s, eff_window) for s in syms])

        (quotes, source), official_shares, nav_history, iopv_map, bars_list = await asyncio.gather(
            quotes_task, exchange_shares_task, nav_history_task, iopv_task, bars_task
        )
        quote_map: dict[str, QuoteSnapshot] = {q.symbol: q for q in quotes}
        sh_quote = quote_map.get("000001.SH")

        # 针对核心护盘锚 ETF 计算 14:00-15:00 尾盘放量倍数（OPT-12）
        core_syms = [m["symbol"] for m in BROAD_ETF_CATALOG if m["national_core"]][:5]
        tail_surge_map = await self._compute_late_session_surge(core_syms)

        etf_rows: list[dict[str, Any]] = []
        series_by_symbol: dict[str, list[dict[str, Any]]] = {}
        national_core_factors: list[dict[str, Any]] = []
        index_agg_map: dict[str, dict[str, Any]] = {}
        latest_shares_as_of = ""

        for meta, df in zip(BROAD_ETF_CATALOG, bars_list, strict=False):
            sym = meta["symbol"]
            q = quote_map.get(sym)
            iopv_info = iopv_map.get(sym) or {}
            sym_nav_map = nav_history.get(sym) or {}
            series, sym_shares_as_of = self._sync_real_share_series(
                sym=sym,
                df=df,
                spot=q,
                official_history=official_shares.get(sym) or [],
                nav_map=sym_nav_map,
                window_days=eff_window,
            )
            series_by_symbol[sym] = series
            if sym_shares_as_of and sym_shares_as_of > latest_shares_as_of:
                latest_shares_as_of = sym_shares_as_of

            latest = series[-1] if series else None
            prev = series[-2] if len(series) >= 2 else None
            flow_1d = float(latest["net_flow_yuan"]) if latest else 0.0
            flow_5d = sum(float(x["net_flow_yuan"]) for x in series[-5:])
            flow_20d = sum(float(x["net_flow_yuan"]) for x in series[-20:])
            flow_60d = sum(float(x["net_flow_yuan"]) for x in series[-60:])

            cur_shares = float(latest["shares"]) if latest else 0.0
            cur_shares_yi = round(cur_shares / 1e8, 2)
            shares_chg_1d_yi = (
                round((cur_shares - float(prev["shares"])) / 1e8, 2)
                if (latest and prev and float(prev["shares"]) > 0)
                else 0.0
            )
            shares_chg_5d_yi = (
                round((cur_shares - float(series[-6]["shares"])) / 1e8, 2)
                if len(series) >= 6 and float(series[-6]["shares"]) > 0
                else (
                    round((cur_shares - float(series[0]["shares"])) / 1e8, 2)
                    if len(series) >= 2 and float(series[0]["shares"]) > 0
                    else 0.0
                )
            )
            shares_chg_20d_yi = (
                round((cur_shares - float(series[-21]["shares"])) / 1e8, 2)
                if len(series) >= 21 and float(series[-21]["shares"]) > 0
                else (
                    round((cur_shares - float(series[0]["shares"])) / 1e8, 2)
                    if len(series) >= 2 and float(series[0]["shares"]) > 0
                    else 0.0
                )
            )

            eff_td_iso = trading_calendar.effective_data_trading_day().isoformat()
            hist_amts = (
                [
                    float(r["amount"])
                    for r in df.tail(22).to_dicts()
                    if str(r.get("trade_date", ""))[:10] < eff_td_iso and float(r.get("amount") or 0.0) > 0
                ][-20:]
                if not df.is_empty()
                else []
            )
            bar_amts = [float(x) for x in df["amount"].tail(20).to_list() if x is not None and x > 0] if not df.is_empty() else []
            base_amts = hist_amts or bar_amts
            avg_amt_20d = sum(base_amts) / len(base_amts) if base_amts else 1.0
            today_amt = q.amount if (q and q.amount > 0) else (float(df["amount"][-1] or 0.0) if not df.is_empty() else 0.0)
            elapsed_min = trading_calendar.elapsed_trading_minutes()
            proj_today_amt = (
                today_amt * (240.0 / max(5, elapsed_min))
                if 0 < elapsed_min < 240 and q is not None and q.amount > 0
                else today_amt
            )
            vol_multiple = round(proj_today_amt / max(1.0, avg_amt_20d), 2) if avg_amt_20d > 1.0 else 1.0
            today_price = q.price if (q and q.price > 0) else (float(latest["close"]) if latest else 0.0)
            today_pct = q.pct_chg if q else (float(latest["pct_chg"]) if latest else 0.0)
            latest_nav = float(latest["nav"]) if (latest and float(latest.get("nav") or 0.0) > 0) else today_price

            # 规模严格按官方份额 × 单位净值核算（与东方财富/同花顺/Choice 一致）
            aum_yi = round(cur_shares * latest_nav / 1e8, 1) if (cur_shares > 0 and latest_nav > 0) else 0.0
            iopv_val = iopv_info.get("iopv")
            iopv_prem = iopv_info.get("premium_pct")
            exchange_label = "上交所官方" if sym.endswith(".SH") else "深交所官方"

            row = {
                "symbol": sym,
                "name": meta["name"],
                "index_name": meta["index_name"],
                "style": meta["style"],
                "national_core": meta["national_core"],
                "price": round(today_price, 3),
                "nav": round(latest_nav, 4),
                "pct_chg": round(today_pct, 2),
                "amount": round(today_amt, 2),
                "vol_multiple_20d": vol_multiple,
                "tail_surge_multiple": tail_surge_map.get(sym),
                "iopv": round(float(iopv_val), 4) if iopv_val else None,
                "premium_rate_pct": iopv_prem,
                "iopv_premium_pct": iopv_prem,
                "shares_yi": cur_shares_yi,
                "shares_change_1d_yi": shares_chg_1d_yi,
                "shares_change_5d_yi": shares_chg_5d_yi,
                "shares_change_20d_yi": shares_chg_20d_yi,
                "shares_as_of": sym_shares_as_of,
                "aum_yi": aum_yi,
                "net_flow_1d": round(flow_1d, 2),
                "net_flow_5d": round(flow_5d, 2),
                "net_flow_20d": round(flow_20d, 2),
                "net_flow_60d": round(flow_60d, 2),
                "share_source": exchange_label,
            }
            etf_rows.append(row)

            # 同跟踪指数多只 ETF 合并统计（并记录规模最大的龙头 ETF 作为 lead_symbol）
            idx_bucket = index_agg_map.setdefault(
                meta["index_name"],
                {
                    "index_name": meta["index_name"],
                    "style": meta["style"],
                    "etf_count": 0,
                    "total_shares_yi": 0.0,
                    "shares_change_1d_yi": 0.0,
                    "total_aum_yi": 0.0,
                    "total_amount": 0.0,
                    "net_flow_1d": 0.0,
                    "net_flow_5d": 0.0,
                    "net_flow_20d": 0.0,
                    "net_flow_60d": 0.0,
                    "lead_symbol": sym,
                    "_lead_aum": -1.0,
                },
            )
            idx_bucket["etf_count"] += 1
            idx_bucket["total_shares_yi"] = round(idx_bucket["total_shares_yi"] + cur_shares_yi, 2)
            idx_bucket["shares_change_1d_yi"] = round(
                idx_bucket["shares_change_1d_yi"] + shares_chg_1d_yi, 2
            )
            idx_bucket["total_aum_yi"] = round(idx_bucket["total_aum_yi"] + aum_yi, 1)
            idx_bucket["total_amount"] = round(idx_bucket["total_amount"] + today_amt, 2)
            idx_bucket["net_flow_1d"] = round(idx_bucket["net_flow_1d"] + flow_1d, 2)
            idx_bucket["net_flow_5d"] = round(idx_bucket["net_flow_5d"] + flow_5d, 2)
            idx_bucket["net_flow_20d"] = round(idx_bucket["net_flow_20d"] + flow_20d, 2)
            idx_bucket["net_flow_60d"] = round(idx_bucket["net_flow_60d"] + flow_60d, 2)
            if aum_yi > idx_bucket["_lead_aum"]:
                idx_bucket["_lead_aum"] = aum_yi
                idx_bucket["lead_symbol"] = sym

            if meta["national_core"] and sym in core_syms:
                tail_mult = tail_surge_map.get(sym, 1.0)
                eff_vol_mult = max(vol_multiple, tail_mult * 0.9)
                vol_score = min(100.0, max(0.0, (eff_vol_mult - 0.85) / 1.75 * 100.0))

                sh_pct = sh_quote.pct_chg if sh_quote else 0.0
                dir_score = 20.0
                if sh_pct <= 0 and today_pct > sh_pct:
                    dir_score = min(100.0, 55.0 + (today_pct - sh_pct) * 35.0)
                elif (
                    q
                    and q.low > 0
                    and q.prev_close > 0
                    and ((q.price - q.low) / q.prev_close * 100.0) >= 0.75
                ):
                    dir_score = 70.0
                if iopv_prem is not None and iopv_prem >= 0.08:
                    dir_score = min(100.0, dir_score + 20.0)

                share_surge_pct = (
                    (flow_1d / max(1.0, aum_yi * 1e8)) * 100.0 if aum_yi > 0 else 0.0
                )
                share_score = min(100.0, max(0.0, 20.0 + share_surge_pct * 45.0))
                composite = round(vol_score * 0.50 + dir_score * 0.20 + share_score * 0.30, 1)

                national_core_factors.append(
                    {
                        "symbol": sym,
                        "name": meta["name"],
                        "index_name": meta["index_name"],
                        "vol_multiple_20d": vol_multiple,
                        "tail_surge_multiple": tail_mult,
                        "premium_rate_pct": iopv_prem,
                        "iopv_premium_pct": iopv_prem,
                        "pct_chg": round(today_pct, 2),
                        "net_flow_1d": round(flow_1d, 2),
                        "volume_factor": round(vol_score, 1),
                        "direction_factor": round(dir_score, 1),
                        "share_factor": round(share_score, 1),
                        "composite_score": composite,
                    }
                )

        # 清理内部排序辅助键
        index_aggregates = [
            {k: v for k, v in bucket.items() if not k.startswith("_")}
            for bucket in index_agg_map.values()
        ]

        # 构造焦点单品、同指数合并、18宽基全口径长周期时间线
        focus_meta = next((m for m in BROAD_ETF_CATALOG if m["symbol"] == focus_symbol), BROAD_ETF_CATALOG[0])
        focus_series = self._build_single_series_payload(
            series_by_symbol.get(focus_symbol) or [], eff_window
        )
        same_index_syms = [
            m["symbol"] for m in BROAD_ETF_CATALOG if m["index_name"] == focus_meta["index_name"]
        ]
        focus_index_series = self._build_aggregate_series_payload(
            [series_by_symbol.get(s) or [] for s in same_index_syms],
            eff_window,
            ref_series=series_by_symbol.get(focus_symbol) or [],
        )
        all_broad_series = self._build_aggregate_series_payload(
            [series_by_symbol.get(s) or [] for s in syms],
            eff_window,
            ref_series=series_by_symbol.get("510300.SH") or [],
        )

        # 若用户请求长周期而本地尚未回补完成，触发后台非阻塞深历史回补
        focus_avail = len(focus_series)
        if (
            self._has_live_market_provider()
            and eff_window > 65
            and focus_avail < min(eff_window - 5, 240 if eff_window <= 260 else eff_window - 10)
        ):
            self._trigger_background_backfill(max(eff_window, 260))

        backfill_running = self._backfill_task is not None and not self._backfill_task.done()

        overall_intervention_score = round(
            sum(x["composite_score"] for x in national_core_factors)
            / max(1, len(national_core_factors)),
            1,
        )
        max_tail = max((x["tail_surge_multiple"] for x in national_core_factors), default=1.0)
        if overall_intervention_score >= 70.0 or max_tail >= 2.8:
            alert_level = "高度疑似护盘"
            alert_summary = (
                f"核心宽基 ETF 出现显著放量托底（尾盘放量峰值 {max_tail:.2f}x），重点关注大盘探底企稳信号。"
            )
        elif overall_intervention_score >= 48.0:
            alert_level = "温和托底信号"
            alert_summary = "核心宽基 ETF 量能温和放大且存在承接买盘，处于稳盘观测区间。"
        else:
            alert_level = "常态监测"
            alert_summary = "当前宽基 ETF 量能、尾盘成交与份额变化处于常态自然波动范围。"

        large_cap_5d = sum(
            r["net_flow_5d"]
            for r in etf_rows
            if r["index_name"] in ("沪深300", "上证50", "中证A500")
        )
        mid_small_5d = sum(
            r["net_flow_5d"]
            for r in etf_rows
            if r["index_name"] in ("中证500", "中证1000", "中证2000")
        )
        growth_5d = sum(
            r["net_flow_5d"] for r in etf_rows if r["index_name"] in ("创业板指", "科创50")
        )
        total_1d = sum(r["net_flow_1d"] for r in etf_rows)
        total_5d = sum(r["net_flow_5d"] for r in etf_rows)
        total_20d = sum(r["net_flow_20d"] for r in etf_rows)
        total_60d = sum(r["net_flow_60d"] for r in etf_rows)
        total_aum_yi = sum(r["aum_yi"] for r in etf_rows)

        # 加载多季度国家队持仓（保持 `_load_real_national_holdings(holder_category)` 签名兼容）
        holdings_raw, holdings_status = await self._load_real_national_holdings(holder_category)
        holdings, report_periods, active_period, holdings_timeline = (
            await self._enrich_holdings_multi_quarter(
                holdings_raw=holdings_raw,
                holder_category=holder_category,
                requested_period=report_period,
            )
        )

        # 深度推演国家队持仓周期、波段估算成本线、异常大额出手事件与大小盘风格偏好
        deep_analysis = self._build_national_team_deep_analysis(
            etf_rows=etf_rows,
            series_by_symbol=series_by_symbol,
            window_days=eff_window,
            holdings_latest=holdings,
            holdings_timeline=holdings_timeline,
            intervention_score=overall_intervention_score,
        )

        return {
            "data_status": "live" if any(r["shares_yi"] > 0 for r in etf_rows) else "partial",
            "holdings_status": holdings_status,
            "as_of": trading_calendar.effective_data_trading_day().isoformat(),
            "shares_as_of": latest_shares_as_of or trading_calendar.latest_completed_trading_day().isoformat(),
            "source": source,
            "focus_symbol": focus_symbol,
            "focus_index_name": focus_meta["index_name"],
            "window_days": eff_window,
            "history_coverage": {
                "available_days": focus_avail,
                "requested_days": eff_window,
                "earliest_date": focus_series[0]["trade_date"] if focus_series else "",
                "latest_date": focus_series[-1]["trade_date"] if focus_series else "",
                "backfill_in_progress": backfill_running,
            },
            "formula_note": (
                "沪深交易所 T-1 官方真实份额 × 天天基金/同花顺官方单位净值："
                "NetFlow_t = (Shares_t - Shares_{t-1}) × NAV_t"
            ),
            "summary": {
                "total_aum_yi": round(total_aum_yi, 1),
                "total_net_flow_1d": round(total_1d, 2),
                "total_net_flow_5d": round(total_5d, 2),
                "total_net_flow_20d": round(total_20d, 2),
                "total_net_flow_60d": round(total_60d, 2),
                "large_cap_5d": round(large_cap_5d, 2),
                "mid_small_5d": round(mid_small_5d, 2),
                "growth_5d": round(growth_5d, 2),
            },
            "index_aggregates": index_aggregates,
            "etf_matrix": etf_rows,
            "focus_series": focus_series,
            "focus_index_series": focus_index_series,
            "all_broad_series": all_broad_series,
            "intervention_monitor": {
                "overall_score": overall_intervention_score,
                "alert_level": alert_level,
                "summary": alert_summary,
                "weights": {"volume_and_tail": 50, "direction_and_iopv": 20, "share": 30},
                "disclaimer": (
                    "合规披露：监测指标基于公开宽基 ETF 全日/尾盘量能、IOPV 折溢价与交易所官方披露份额统计计算，"
                    "非官方指令披露。"
                ),
                "core_etfs": national_core_factors,
            },
            "deep_analysis": deep_analysis,
            "national_holdings": holdings,
            "report_periods": report_periods,
            "active_report_period": active_period,
            "holdings_timeline": holdings_timeline,
            "holder_categories": ["ALL", "中央汇金", "中国证金", "社保基金", "养老金", "国新/诚通"],
        }

    # =========================================================================
    # 1. 行情 K 线与官方单位净值加载
    # =========================================================================
    async def _load_etf_bars(self, symbol: str, window_days: int = 250):
        lookback_cal = max(120, int(window_days * 1.65))
        bar_limit = max(60, window_days + 20)
        try:
            df, _ = await asyncio.wait_for(
                self._market_sync.ensure_daily_bars(
                    symbol=symbol, lookback_days=lookback_cal, limit=bar_limit, adjust="qfq"
                ),
                timeout=8.0,
            )
            return df
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"拉取宽基 ETF {symbol} 日线跳过: {exc}")
            return self._lake.get_daily_bars(symbol, limit=bar_limit, is_index=False, adjust="qfq")

    async def _fetch_official_nav_history(
        self, target_syms: list[str]
    ) -> dict[str, dict[date, float]]:
        """并发拉取天天基金/东方财富官方历史单位净值（与同花顺 F10 净值精确一致）。"""
        if not self._has_live_market_provider():
            return {}

        cached = await self._cache.get("etf:official_nav_history")
        if cached is not None:
            return cached

        sem = asyncio.Semaphore(8)

        async def _fetch_one(
            client: httpx.AsyncClient, sym: str
        ) -> tuple[str, dict[date, float]]:
            code = normalize_symbol(sym).code
            async with sem:
                try:
                    resp = await client.get(
                        _EM_NAV_URL_TMPL.format(code=code),
                        headers={
                            "Referer": "https://fund.eastmoney.com/",
                            "User-Agent": _SSE_HEADERS["User-Agent"],
                        },
                    )
                    if resp.status_code != 200 or not resp.text:
                        return sym, {}
                    match = _NAV_TREND_RE.search(resp.text)
                    if not match:
                        return sym, {}
                    arr = json.loads(match.group(1))
                    nav_map: dict[date, float] = {}
                    for item in arr:
                        ts_ms = item.get("x")
                        val = _safe_f(item.get("y"))
                        if ts_ms is None or val <= 0:
                            continue
                        dt = datetime.fromtimestamp(float(ts_ms) / 1000.0, CN_TZ).date()
                        nav_map[dt] = val
                    return sym, nav_map
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"拉取 {sym} 官方历史单位净值跳过: {exc}")
                    return sym, {}

        try:
            async with httpx.AsyncClient(timeout=8.0, trust_env=False) as client:
                pairs = await asyncio.wait_for(
                    asyncio.gather(*[_fetch_one(client, s) for s in target_syms]),
                    timeout=10.0,
                )
            out = {sym: mp for sym, mp in pairs if mp}
            if out:
                await self._cache.set(
                    "etf:official_nav_history", out, ttl_seconds=14400.0, stale_ttl_seconds=86400.0
                )
                return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"批量拉取宽基 ETF 官方净值异常: {exc}")

        stale = await self._cache.get_stale("etf:official_nav_history")
        return stale if stale is not None else {}

    # =========================================================================
    # 2. 上交所 & 深交所官方日度份额直连引擎（零单位错位、增量同步 + 后台长周期回补）
    # =========================================================================
    async def _fetch_official_exchange_shares(
        self, target_syms: list[str]
    ) -> dict[str, list[tuple[date, float]]]:
        """直连上交所与深交所官方日度接口同步宽基 ETF 真实份额。

        策略：
        - 首次运行自动隔离旧版 `legacy` 脏数据；
        - 深交所按单只 ETF 一次拉取 6~12 个月官方日度份额（约 1~4 秒）；
        - 上交所按缺失交易日增量并发拉取（每次同步最多 65 个缺失日以保证首屏 < 4s），
          若用户请求 1 年/2 年长周期，超出部分自动由后台分批回补并入库持久化。
        """
        if not self._has_live_market_provider():
            return {}

        if not self._legacy_checked:
            self._legacy_checked = True
            purged = self._lake.purge_legacy_etf_shares()
            if purged > 0:
                logger.info(f"[ETF份额校准] 自动清理旧版未核验 legacy 份额记录 {purged} 条")

        force_refresh = _CTX_FORCE_REFRESH.get()
        requested_window = _CTX_WINDOW_DAYS.get()

        if force_refresh:
            self._lake.purge_legacy_etf_shares()

        cached = await self._cache.get("etf:official_exchange_shares")
        if cached is not None and not force_refresh:
            return cached

        t1_day = trading_calendar.latest_completed_trading_day()
        # 至少需要 window_days + 5 天（保证窗口边界与 20 日净流无缺口）
        needed_days = max(65, requested_window + 5)
        candidate_days = _recent_trading_days(t1_day, needed_days)

        sse_syms = [s for s in target_syms if s.endswith(".SH")]
        szse_syms = [s for s in target_syms if s.endswith(".SZ")]

        # 统计本地已入库核验日期（取代表性 ETF 交集，确保全部目标 ETF 均有该日数据）
        sse_existing_dates = self._get_common_verified_dates(sse_syms, limit=650)
        missing_sse_dates = [
            d for d in candidate_days if d not in sse_existing_dates and d not in self._sse_empty_dates
        ]
        # 强制刷新时额外重拉最近 5 个交易日以校准 T-1 晚间清算修正
        if force_refresh:
            for d in candidate_days[:5]:
                if d not in missing_sse_dates:
                    missing_sse_dates.insert(0, d)

        # 首屏同步最多拉取最近 65 个缺失交易日（并发 12 约 3s），保证 1D/5D/20D/60D 立即精确
        sync_sse_dates = missing_sse_dates[:65]

        # 深交所按缺失范围拉取（单只 6 个月约 0.4s，1 年约 0.8s）
        sz_oldest_needed = candidate_days[-1] if candidate_days else (t1_day - timedelta(days=365))
        sz_missing_syms: list[tuple[str, date, date]] = []
        for sym in szse_syms:
            hist = self._lake.get_etf_share_history(sym, limit=650, verified_only=True)
            if not hist or force_refresh:
                # 首次拉取覆盖最多 370 天（约 1 年），更长区间交给后台回补
                start_d = max(sz_oldest_needed, t1_day - timedelta(days=370))
                sz_missing_syms.append((sym, start_d, t1_day))
            else:
                dates_have = [date.fromisoformat(str(r["trade_date"])[:10]) for r in hist]
                max_have, min_have = max(dates_have), min(dates_have)
                if max_have < t1_day:
                    sz_missing_syms.append((sym, max_have - timedelta(days=3), t1_day))
                if min_have > sz_oldest_needed + timedelta(days=10):
                    # 补齐更早历史段（首屏最多补 370 天，超出交给后台）
                    earlier_start = max(sz_oldest_needed, min_have - timedelta(days=370))
                    sz_missing_syms.append((sym, earlier_start, min_have))

        out: dict[str, list[tuple[date, float]]] = {}
        try:
            async with self._sync_lock:
                sse_res, sz_res = await asyncio.gather(
                    self._fetch_sse_dates_batch(sse_syms, sync_sse_dates),
                    self._fetch_szse_ranges_batch(sz_missing_syms),
                )
            for sym, pairs in sse_res.items():
                out.setdefault(sym, []).extend(pairs)
            for sym, pairs in sz_res.items():
                out.setdefault(sym, []).extend(pairs)
            for sym in out:
                dedup = {d: v for d, v in out[sym] if v > 0}
                out[sym] = sorted(dedup.items(), key=lambda x: x[0])

            # 仅在拉到数据或本地已齐全时缓存（30 分钟）
            if out or (not sync_sse_dates and not sz_missing_syms):
                await self._cache.set(
                    "etf:official_exchange_shares", out, ttl_seconds=1800.0, stale_ttl_seconds=14400.0
                )
            return out
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"拉取沪深交易所官方 ETF 份额异常: {exc}")
            stale = await self._cache.get_stale("etf:official_exchange_shares")
            return stale if stale is not None else {}

    def _get_common_verified_dates(self, syms: list[str], limit: int = 650) -> set[date]:
        """返回所选 ETF 均已有已核验份额记录的公共日期集合（排除新上市 ETF 干扰）。"""
        if not syms:
            return set()
        # 以长期存续的核心锚 ETF 作为上交所日期覆盖基准（510300 / 510050 / 510500 / 588000）
        anchor_syms = [s for s in ("510300.SH", "510050.SH", "510500.SH", "588000.SH") if s in syms]
        check_syms = anchor_syms or syms[:3]
        common: set[date] | None = None
        for sym in check_syms:
            hist = self._lake.get_etf_share_history(sym, limit=limit, verified_only=True)
            dset = {date.fromisoformat(str(r["trade_date"])[:10]) for r in hist}
            common = dset if common is None else (common & dset)
        return common or set()

    async def _fetch_sse_dates_batch(
        self, sse_syms: list[str], target_dates: list[date]
    ) -> dict[str, list[tuple[date, float]]]:
        """并发直连上交所官网查询指定交易日列表的全部上交所宽基 ETF 官方份额（单位：万份 -> 份）。"""
        if not sse_syms or not target_dates:
            return {}

        code_to_std = {normalize_symbol(s).code: s for s in sse_syms}
        sem = asyncio.Semaphore(12)
        out: dict[str, list[tuple[date, float]]] = {}

        async def _fetch_day(
            client: httpx.AsyncClient, dt: date
        ) -> tuple[date, list[tuple[str, float]], bool]:
            async with sem:
                try:
                    resp = await client.get(
                        _SSE_URL,
                        params={
                            "isPagination": "true",
                            "pageHelp.pageSize": "2000",
                            "pageHelp.pageNo": "1",
                            "pageHelp.beginPage": "1",
                            "pageHelp.cacheSize": "1",
                            "pageHelp.endPage": "1",
                            "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L",
                            "STAT_DATE": dt.isoformat(),
                        },
                        headers=_SSE_HEADERS,
                    )
                    if resp.status_code != 200:
                        return dt, [], False
                    payload = resp.json()
                    rows = payload.get("result") or []
                    if not rows:
                        # 上交所无当日记录（法定节假日或尚未清算）
                        return dt, [], True
                    day_hits: list[tuple[str, float]] = []
                    for r in rows:
                        code = str(r.get("SEC_CODE") or "").strip()
                        std = code_to_std.get(code)
                        if not std:
                            continue
                        # 上交所 TOT_VOL 字段固定单位为「万份」，严格 × 10000 换算为「份」
                        tot_vol_wan = _safe_f(r.get("TOT_VOL"))
                        if tot_vol_wan > 0:
                            day_hits.append((std, tot_vol_wan * 10_000.0))
                    return dt, day_hits, False
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"上交所 ETF 份额 {dt} 拉取失败: {exc}")
                    return dt, [], False

        today_dt = datetime.now(CN_TZ).date()
        async with httpx.AsyncClient(timeout=12.0, trust_env=False) as client:
            results = await asyncio.gather(*[_fetch_day(client, d) for d in target_dates])

        for dt, hits, is_empty in results:
            if is_empty and dt < today_dt - timedelta(days=2):
                # 确认属于历史非交易日/节假日，缓存避免重复探测
                self._sse_empty_dates.add(dt)
            for std, shares in hits:
                out.setdefault(std, []).append((dt, shares))
        return out

    async def _fetch_szse_ranges_batch(
        self, requests: list[tuple[str, date, date]]
    ) -> dict[str, list[tuple[date, float]]]:
        """并发直连深交所官方 `scsj_fund_jjgm` 拉取指定区间日度份额（自动拆分为 <= 175 天窗口）。"""
        if not requests:
            return {}

        # 拆分超过 175 天的区间（深交所接口单次最大允许 6 个月）
        chunks: list[tuple[str, date, date]] = []
        for sym, start_d, end_d in requests:
            if start_d > end_d:
                continue
            cur_end = end_d
            while cur_end >= start_d:
                cur_start = max(start_d, cur_end - timedelta(days=175))
                chunks.append((sym, cur_start, cur_end))
                cur_end = cur_start - timedelta(days=1)

        sem = asyncio.Semaphore(6)
        out: dict[str, list[tuple[date, float]]] = {}

        async def _fetch_chunk(
            client: httpx.AsyncClient, sym: str, s_dt: date, e_dt: date
        ) -> tuple[str, list[tuple[date, float]]]:
            code = normalize_symbol(sym).code
            async with sem:
                # 优先深交所官方 xlsx（单只 6 个月仅 6KB、1 次请求拿全量，列名明确为「基金规模(份)」）
                try:
                    resp = await client.get(
                        _SZSE_XLSX_URL,
                        params={
                            "SHOWTYPE": "xlsx",
                            "CATALOGID": "scsj_fund_jjgm",
                            "TABKEY": "tab1",
                            "txtStart": s_dt.isoformat(),
                            "txtEnd": e_dt.isoformat(),
                            "txtDm": code,
                            "jjlb": "ETF",
                        },
                        headers=_SZSE_HEADERS,
                    )
                    if resp.status_code == 200 and len(resp.content) > 500:
                        parsed = await asyncio.to_thread(_parse_szse_xlsx_bytes, resp.content, code)
                        if parsed:
                            return sym, parsed
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"深交所 xlsx 拉取 {sym} ({s_dt}~{e_dt}) 降级 JSON: {exc}")

                # 兜底深交所官方 JSON 分页接口（current_size 字段固定单位为「万份」）
                try:
                    pairs = await self._fetch_szse_json_chunk(client, code, s_dt, e_dt)
                    return sym, pairs
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"深交所 JSON 拉取 {sym} ({s_dt}~{e_dt}) 失败: {exc}")
                    return sym, []

        async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
            results = await asyncio.gather(*[_fetch_chunk(client, s, sd, ed) for s, sd, ed in chunks])

        for sym, pairs in results:
            if pairs:
                out.setdefault(sym, []).extend(pairs)
        return out

    async def _fetch_szse_json_chunk(
        self, client: httpx.AsyncClient, code: str, s_dt: date, e_dt: date
    ) -> list[tuple[date, float]]:
        """深交所官方 JSON 接口分页拉取（字段 `current_size` 严格为万份 × 10000）。"""
        pairs: list[tuple[date, float]] = []
        page = 1
        max_pages = 10
        while page <= max_pages:
            resp = await client.get(
                _SZSE_JSON_URL,
                params={
                    "SHOWTYPE": "JSON",
                    "CATALOGID": "scsj_fund_jjgm",
                    "TABKEY": "tab1",
                    "txtStart": s_dt.isoformat(),
                    "txtEnd": e_dt.isoformat(),
                    "txtDm": code,
                    "jjlb": "ETF",
                    "PAGENO": str(page),
                    "PAGESIZE": "20",
                },
                headers=_SZSE_HEADERS,
            )
            if resp.status_code != 200:
                break
            payload = resp.json()
            if not isinstance(payload, list) or not payload:
                break
            meta = payload[0].get("metadata") or {}
            max_pages = min(15, int(meta.get("pagecount") or 1))
            rows = payload[0].get("data") or []
            for r in rows:
                f_code = str(r.get("fund_code") or "").strip()
                if f_code != code:
                    continue
                d_str = str(r.get("size_date") or "").strip()[:10]
                sz_wan = _safe_f(r.get("current_size"))
                if len(d_str) == 10 and sz_wan > 0:
                    try:
                        pairs.append((date.fromisoformat(d_str), sz_wan * 10_000.0))
                    except ValueError:
                        continue
            page += 1
        return pairs

    def _trigger_background_backfill(self, target_days: int) -> None:
        """启动单实例去重后台长周期回补任务（最多补齐 1~2 年交易所官方真实日度份额）。"""
        eff_target = min(520, max(target_days + 10, 260))
        if self._backfill_task is not None and not self._backfill_task.done():
            if eff_target <= self._backfill_target_days:
                return
            # 已有任务在跑但需要更长窗口，记录更大目标待续补
            self._backfill_target_days = eff_target
            return
        self._backfill_target_days = eff_target
        self._backfill_task = asyncio.create_task(self._run_background_backfill(eff_target))

    async def _run_background_backfill(self, target_days: int) -> None:
        """后台分批拉取深历史交易所官方份额与官方净值，并逐批幂等落库 DuckDB。"""
        syms = [item["symbol"] for item in BROAD_ETF_CATALOG]
        sse_syms = [s for s in syms if s.endswith(".SH")]
        szse_syms = [s for s in syms if s.endswith(".SZ")]
        t1_day = trading_calendar.latest_completed_trading_day()

        try:
            nav_history = await self._fetch_official_nav_history(syms)
            cur_target = target_days
            while True:
                candidate_days = _recent_trading_days(t1_day, cur_target)
                if not candidate_days:
                    break

                # 1) 深交所回补全部缺失区间
                oldest_needed = candidate_days[-1]
                sz_reqs: list[tuple[str, date, date]] = []
                for sym in szse_syms:
                    hist = self._lake.get_etf_share_history(sym, limit=650, verified_only=True)
                    if not hist:
                        sz_reqs.append((sym, oldest_needed, t1_day))
                    else:
                        min_have = min(date.fromisoformat(str(r["trade_date"])[:10]) for r in hist)
                        if min_have > oldest_needed + timedelta(days=7):
                            sz_reqs.append((sym, oldest_needed, min_have))
                if sz_reqs:
                    sz_fetched = await self._fetch_szse_ranges_batch(sz_reqs)
                    await self._persist_backfill_batch(sz_fetched, nav_history)

                # 2) 上交所按每批 25 个缺失日增量回补并立即持久化，前端轮询即可实时看到时间线延伸
                existing_sse = self._get_common_verified_dates(sse_syms, limit=650)
                missing_sse = [
                    d for d in candidate_days if d not in existing_sse and d not in self._sse_empty_dates
                ]
                batch_size = 25
                for idx in range(0, len(missing_sse), batch_size):
                    batch_dates = missing_sse[idx : idx + batch_size]
                    sse_fetched = await self._fetch_sse_dates_batch(sse_syms, batch_dates)
                    if sse_fetched:
                        await self._persist_backfill_batch(sse_fetched, nav_history)
                    await asyncio.sleep(0.15)

                await self._cache.delete("etf:official_exchange_shares")
                logger.info(
                    f"[ETF长周期回补完成] 目标 {cur_target} 个交易日（上交所补齐 {len(missing_sse)} 日，深交所补齐 {len(sz_reqs)} 段）"
                )
                # 若运行期间用户切换了更长周期（如 250 日 -> 500 日），自动无缝续补至更大目标
                if self._backfill_target_days > cur_target:
                    cur_target = self._backfill_target_days
                else:
                    break
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[ETF长周期回补异常] {exc}")

    async def _persist_backfill_batch(
        self,
        fetched_shares: dict[str, list[tuple[date, float]]],
        nav_history: dict[str, dict[date, float]],
    ) -> None:
        """将后台回补批次与本地已核验历史合并，重新按官方净值精确核算每日净申赎并落库。"""
        for sym, pairs in fetched_shares.items():
            if not pairs:
                continue
            df = self._lake.get_daily_bars(sym, limit=650, is_index=False, adjust="qfq")
            self._sync_real_share_series(
                sym=sym,
                df=df,
                spot=None,
                official_history=pairs,
                nav_map=nav_history.get(sym) or {},
                window_days=600,
            )

    # =========================================================================
    # 3. 实时 IOPV 与严格份额序列融合（零平线伪造）
    # =========================================================================
    async def _fetch_live_etf_iopv_map(self, target_syms: list[str]) -> dict[str, dict[str, Any]]:
        """获取场内 ETF 实时 IOPV 估值、折溢价率与流通参考份额。"""
        cached = await self._cache.get("etf:live_iopv_map")
        if cached is not None:
            return cached

        get_prov = getattr(self._router, "get_provider", None)
        em_prov = get_prov("eastmoney") if callable(get_prov) else None
        sina_prov = get_prov("sina") if callable(get_prov) else None
        if em_prov is None and sina_prov is None:
            return {}

        out: dict[str, dict[str, Any]] = {}
        if em_prov is not None and hasattr(em_prov, "fetch_etf_iopv_batch"):
            try:
                out = await asyncio.wait_for(
                    em_prov.fetch_etf_iopv_batch(target_syms), timeout=3.5
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"东财 ulist 批量拉取 ETF IOPV 降级: {exc}")

        missing_syms = [s for s in target_syms if s not in out or not out[s].get("iopv")]
        if missing_syms and sina_prov is not None and hasattr(sina_prov, "fetch_tiantian_fund_estimates"):
            try:
                gz_map = await asyncio.wait_for(
                    sina_prov.fetch_tiantian_fund_estimates(missing_syms), timeout=2.8
                )
                for sym in missing_syms:
                    code = normalize_symbol(sym).code
                    gz = gz_map.get(code)
                    if gz and gz.get("gsz", 0.0) > 0:
                        existing_entry = out.get(sym) or {}
                        out[sym] = {
                            "iopv": float(gz["gsz"]),
                            "premium_pct": existing_entry.get("premium_pct"),
                            "shares": float(existing_entry.get("shares") or 0.0),
                        }
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"天天基金实时估值补充跳过: {exc}")

        if out:
            await self._cache.set(
                "etf:live_iopv_map", out, ttl_seconds=25.0, stale_ttl_seconds=600.0
            )
            return out

        stale = await self._cache.get_stale("etf:live_iopv_map")
        return stale if stale is not None else {}

    def _sync_real_share_series(
        self,
        sym: str,
        df: Any,
        spot: QuoteSnapshot | None,
        official_history: list[tuple[date, float]],
        nav_map: dict[date, float],
        window_days: int = 250,
    ) -> tuple[list[dict[str, Any]], str]:
        """严格合并本地已核验历史与交易所最新官方份额，严禁写入平线插值或估算份额。"""
        query_limit = max(650, window_days + 40)
        existing = self._lake.get_etf_share_history(sym, limit=query_limit, verified_only=True)
        t1_cutoff = trading_calendar.latest_completed_trading_day()

        known_shares: dict[date, float] = {}
        existing_meta: dict[date, dict[str, float]] = {}
        for row in existing:
            dt_val = date.fromisoformat(str(row["trade_date"])[:10])
            sh_v = float(row.get("shares") or 0.0)
            if dt_val <= t1_cutoff and sh_v > 0:
                known_shares[dt_val] = sh_v
                existing_meta[dt_val] = {
                    "nav": float(row.get("nav") or 0.0),
                    "close": float(row.get("close") or 0.0),
                    "amount": float(row.get("amount") or 0.0),
                    "pct_chg": float(row.get("pct_chg") or 0.0),
                }

        has_new_official = False
        for dt_val, sh_val in official_history:
            if dt_val <= t1_cutoff and sh_val > 0:
                known_shares[dt_val] = sh_val
                has_new_official = True

        if has_new_official:
            self._lake.purge_legacy_etf_shares(sym)

        bar_map: dict[date, dict[str, float]] = {}
        if df is not None and not df.is_empty():
            for r in df.to_dicts():
                if r.get("close") is None:
                    continue
                d_obj = (
                    r["trade_date"]
                    if isinstance(r["trade_date"], date)
                    else date.fromisoformat(str(r["trade_date"])[:10])
                )
                bar_map[d_obj] = {
                    "close": float(r["close"]),
                    "amount": float(r.get("amount") or 0.0),
                    "pct_chg": float(r.get("pct_chg") or 0.0),
                }

        if not known_shares:
            return [], ""

        # 严格只遍历交易所真实披露的日期，绝不向缺失交易日平线填充并落库
        official_dates = sorted(known_shares.keys())
        latest_official_dt = official_dates[-1]
        source_tag = "sse" if sym.endswith(".SH") else "szse"

        upsert_rows: list[dict[str, Any]] = []
        prev_real_shares: float | None = None
        last_known_nav: float = 0.0

        for d_obj in official_dates:
            cur_sh = known_shares[d_obj]
            b_info = bar_map.get(d_obj)
            e_info = existing_meta.get(d_obj)

            official_nav = nav_map.get(d_obj, 0.0)
            px = (
                b_info["close"]
                if (b_info and b_info["close"] > 0)
                else (
                    e_info["close"]
                    if (e_info and e_info["close"] > 0)
                    else (
                        official_nav
                        if official_nav > 0
                        else (spot.price if spot and spot.price > 0 else last_known_nav or 1.0)
                    )
                )
            )
            amt = b_info["amount"] if b_info else (e_info["amount"] if e_info else 0.0)

            # 净值优先级：官方单位净值(天天基金/同花顺) > 本地已存净值 > 收盘价
            if official_nav > 0:
                nav = official_nav
            elif e_info and e_info["nav"] > 0 and not b_info:
                nav = e_info["nav"]
            else:
                nav = px

            # 深历史无日 K 线时，按连续两日官方单位净值推算当日真实涨跌幅，保证长周期事件归类准确
            if b_info:
                pct = b_info["pct_chg"]
            elif e_info and e_info["pct_chg"] != 0.0:
                pct = e_info["pct_chg"]
            elif last_known_nav > 0 and nav > 0:
                pct = round((nav - last_known_nav) / last_known_nav * 100.0, 2)
            else:
                pct = 0.0

            if nav > 0:
                last_known_nav = nav

            net_flow = (
                (cur_sh - prev_real_shares) * nav
                if (prev_real_shares is not None and prev_real_shares > 0 and nav > 0)
                else 0.0
            )
            prev_real_shares = cur_sh

            upsert_rows.append(
                {
                    "symbol": sym,
                    "trade_date": d_obj,
                    "shares": round(cur_sh, 2),
                    "nav": round(nav, 4),
                    "net_flow_yuan": round(net_flow, 2),
                    "close": round(px, 4),
                    "amount": round(amt, 2),
                    "pct_chg": round(pct, 2),
                    "source": source_tag if has_new_official or not e_info else "official",
                }
            )

        if upsert_rows and (has_new_official or nav_map or bar_map):
            self._lake.upsert_etf_shares(upsert_rows)

        hist = [
            pt
            for pt in self._lake.get_etf_share_history(sym, limit=query_limit, verified_only=True)
            if str(pt["trade_date"])[:10] <= latest_official_dt.isoformat()
        ]
        return hist, latest_official_dt.isoformat()

    def _build_single_series_payload(
        self, series: list[dict[str, Any]], window_days: int
    ) -> list[dict[str, Any]]:
        """构造单只 ETF 长周期前端绘图序列（含每日份额变动与窗口累计净申赎）。"""
        sliced = series[-window_days:] if len(series) > window_days else series
        out: list[dict[str, Any]] = []
        cum_flow_yi = 0.0
        prev_shares: float | None = None
        # 若窗口截断，取截断前一日份额计算窗口首日变动
        if len(series) > window_days:
            prev_shares = float(series[-window_days - 1]["shares"])

        for pt in sliced:
            cur_sh = float(pt["shares"])
            sh_chg_yi = (
                round((cur_sh - prev_shares) / 1e8, 2)
                if (prev_shares is not None and prev_shares > 0)
                else 0.0
            )
            prev_shares = cur_sh
            nf_yi = float(pt["net_flow_yuan"]) / 1e8
            cum_flow_yi += nf_yi
            nav_v = float(pt.get("nav") or pt["close"])
            out.append(
                {
                    "trade_date": str(pt["trade_date"])[:10],
                    "close": round(float(pt["close"]), 3),
                    "nav": round(nav_v, 4),
                    "shares_yi": round(cur_sh / 1e8, 2),
                    "shares_change_yi": sh_chg_yi,
                    "net_flow_yi": round(nf_yi, 2),
                    "cum_net_flow_yi": round(cum_flow_yi, 2),
                    "aum_yi": round(cur_sh * nav_v / 1e8, 1),
                    "amount_yi": round(float(pt["amount"]) / 1e8, 2),
                }
            )
        return out

    def _build_aggregate_series_payload(
        self,
        series_list: list[list[dict[str, Any]]],
        window_days: int,
        ref_series: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """按交易日对齐合并多只 ETF 的份额、规模、每日净申赎与累计净流曲线。"""
        ref_px_by_date: dict[str, tuple[float, float]] = {
            str(pt["trade_date"])[:10]: (float(pt["close"]), float(pt.get("nav") or pt["close"]))
            for pt in ref_series
        }
        # 仅保留有效非空序列
        valid_series = [s for s in series_list if s]
        if not valid_series:
            return []

        by_date: dict[str, dict[str, float]] = {}
        for s in valid_series:
            prev_sh: float | None = None
            for pt in s:
                dt = str(pt["trade_date"])[:10]
                sh = float(pt["shares"])
                nav = float(pt.get("nav") or pt["close"])
                nf = float(pt["net_flow_yuan"])
                amt = float(pt["amount"])
                sh_chg = (sh - prev_sh) if (prev_sh is not None and prev_sh > 0) else 0.0
                prev_sh = sh

                bucket = by_date.setdefault(
                    dt,
                    {
                        "shares": 0.0,
                        "shares_chg": 0.0,
                        "net_flow": 0.0,
                        "aum": 0.0,
                        "amount": 0.0,
                        "count": 0.0,
                    },
                )
                bucket["shares"] += sh
                bucket["shares_chg"] += sh_chg
                bucket["net_flow"] += nf
                bucket["aum"] += sh * nav
                bucket["amount"] += amt
                bucket["count"] += 1.0

        # 过滤掉仅个别成分有数据的稀疏日期（避免合并份额曲线因缺口跳变）
        min_required = max(1, int(len(valid_series) * 0.6))
        sorted_dates = [d for d in sorted(by_date.keys()) if by_date[d]["count"] >= min_required]
        sorted_dates = sorted_dates[-window_days:]

        out: list[dict[str, Any]] = []
        cum_flow_yi = 0.0
        for dt in sorted_dates:
            b = by_date[dt]
            nf_yi = b["net_flow"] / 1e8
            cum_flow_yi += nf_yi
            ref_close, ref_nav = ref_px_by_date.get(dt, (0.0, 0.0))
            out.append(
                {
                    "trade_date": dt,
                    "close": round(ref_close, 3),
                    "nav": round(ref_nav, 4),
                    "shares_yi": round(b["shares"] / 1e8, 2),
                    "shares_change_yi": round(b["shares_chg"] / 1e8, 2),
                    "net_flow_yi": round(nf_yi, 2),
                    "cum_net_flow_yi": round(cum_flow_yi, 2),
                    "aum_yi": round(b["aum"] / 1e8, 1),
                    "amount_yi": round(b["amount"] / 1e8, 2),
                }
            )
        return out

    # =========================================================================
    # 4. 国家队深度动向推演模型（阶段识别 · 波段成本锚 · 异常出手时间轴 · 风格结构）
    # =========================================================================
    def _build_national_team_deep_analysis(
        self,
        etf_rows: list[dict[str, Any]],
        series_by_symbol: dict[str, list[dict[str, Any]]],
        window_days: int,
        holdings_latest: list[dict[str, Any]],
        holdings_timeline: list[dict[str, Any]],
        intervention_score: float,
    ) -> dict[str, Any]:
        """基于交易所真实份额序列与多季度季报，推演模拟国家队真实仓位水位、成本锚、阶段动向与风格偏好。"""
        core_metas = [m for m in BROAD_ETF_CATALOG if m["national_core"]]
        row_map = {r["symbol"]: r for r in etf_rows}

        # 1) 核心护盘锚 ETF 逐只仓位水位与波段增持估算成本线
        cost_anchors: list[dict[str, Any]] = []
        core_flow_5d_yi = 0.0
        core_flow_20d_yi = 0.0
        core_flow_60d_yi = 0.0
        core_aum_yi = 0.0

        # 按日期汇总核心护盘锚 8 只 ETF 的每日净申赎与同步方向（用于识别疑似集体出手动向）
        core_daily: dict[str, dict[str, Any]] = {}

        for meta in core_metas:
            sym = meta["symbol"]
            row = row_map.get(sym)
            raw_series = series_by_symbol.get(sym) or []
            sliced = raw_series[-window_days:] if len(raw_series) > window_days else raw_series
            if not sliced or not row:
                continue

            core_flow_5d_yi += float(row["net_flow_5d"]) / 1e8
            core_flow_20d_yi += float(row["net_flow_20d"]) / 1e8
            core_flow_60d_yi += float(row["net_flow_60d"]) / 1e8
            core_aum_yi += float(row["aum_yi"])

            shares_list = [float(p["shares"]) for p in sliced]
            cur_sh = shares_list[-1]
            min_sh = min(shares_list)
            max_sh = max(shares_list)
            min_idx = shares_list.index(min_sh)
            max_idx = shares_list.index(max_sh)
            min_date = str(sliced[min_idx]["trade_date"])[:10]
            max_date = str(sliced[max_idx]["trade_date"])[:10]

            span = max_sh - min_sh
            pos_pct = round(((cur_sh - min_sh) / span) * 100.0, 1) if span > 1e5 else 50.0
            rebound_from_low_yi = round((cur_sh - min_sh) / 1e8, 2)
            drawdown_from_high_yi = round((cur_sh - max_sh) / 1e8, 2)

            # 本轮低点回补期（从窗口份额谷底日至今）所有净申购日的净值加权平均成本
            wave_slice = sliced[min_idx:] if min_idx < len(sliced) - 1 else sliced[-20:]
            buy_yuan = 0.0
            buy_shares = 0.0
            wave_net_yuan = 0.0
            prev_sh_w: float | None = float(sliced[min_idx]["shares"]) if min_idx < len(sliced) - 1 else None
            for pt in wave_slice[1:] if min_idx < len(sliced) - 1 else wave_slice:
                sh_v = float(pt["shares"])
                nav_v = float(pt.get("nav") or pt["close"])
                nf_v = float(pt["net_flow_yuan"])
                wave_net_yuan += nf_v
                if prev_sh_w is not None and sh_v > prev_sh_w and nav_v > 0:
                    d_sh = sh_v - prev_sh_w
                    buy_shares += d_sh
                    buy_yuan += d_sh * nav_v
                prev_sh_w = sh_v

            # 若谷底就在最新日（持续减持），退回全窗口正净申购日加权成本
            if buy_shares <= 0:
                prev_sh_all: float | None = None
                for pt in sliced:
                    sh_v = float(pt["shares"])
                    nav_v = float(pt.get("nav") or pt["close"])
                    if prev_sh_all is not None and sh_v > prev_sh_all and nav_v > 0:
                        d_sh = sh_v - prev_sh_all
                        buy_shares += d_sh
                        buy_yuan += d_sh * nav_v
                    prev_sh_all = sh_v

            cur_nav = float(row.get("nav") or row["price"] or 0.0)
            est_cost = round(buy_yuan / buy_shares, 4) if buy_shares > 0 else round(cur_nav, 4)
            floating_pnl_pct = (
                round(((cur_nav - est_cost) / est_cost) * 100.0, 2)
                if (est_cost > 0 and cur_nav > 0)
                else 0.0
            )

            # 判定单只核心锚当前动向标签
            f5 = float(row["net_flow_5d"]) / 1e8
            f20 = float(row["net_flow_20d"]) / 1e8
            if f20 >= 25.0 and f5 >= 5.0:
                action_tag = "持续回补"
            elif f20 <= -25.0 and f5 <= -5.0:
                action_tag = "有序减仓"
            elif f5 >= 10.0:
                action_tag = "近期增持"
            elif f5 <= -10.0:
                action_tag = "近期流出"
            else:
                action_tag = "横盘锁仓"

            cost_anchors.append(
                {
                    "symbol": sym,
                    "name": meta["name"],
                    "index_name": meta["index_name"],
                    "current_shares_yi": round(cur_sh / 1e8, 2),
                    "min_shares_yi": round(min_sh / 1e8, 2),
                    "max_shares_yi": round(max_sh / 1e8, 2),
                    "min_date": min_date,
                    "max_date": max_date,
                    "position_pct": pos_pct,
                    "rebound_from_low_yi": rebound_from_low_yi,
                    "drawdown_from_high_yi": drawdown_from_high_yi,
                    "wave_net_flow_yi": round(wave_net_yuan / 1e8, 1),
                    "current_nav": round(cur_nav, 4),
                    "est_cost_nav": est_cost,
                    "floating_pnl_pct": floating_pnl_pct,
                    "action_tag": action_tag,
                }
            )

            # 累加至核心锚日度行为面板
            for pt in sliced:
                dt = str(pt["trade_date"])[:10]
                nf_yi = float(pt["net_flow_yuan"]) / 1e8
                pct_v = float(pt.get("pct_chg") or 0.0)
                b = core_daily.setdefault(
                    dt,
                    {
                        "net_flow_yi": 0.0,
                        "buy_count": 0,
                        "sell_count": 0,
                        "total_count": 0,
                        "pct_sum": 0.0,
                        "top_sym": "",
                        "top_symbol": "",
                        "top_flow_yi": 0.0,
                    },
                )
                b["net_flow_yi"] += nf_yi
                b["total_count"] += 1
                b["pct_sum"] += pct_v
                if nf_yi >= 1.5:
                    b["buy_count"] += 1
                elif nf_yi <= -1.5:
                    b["sell_count"] += 1
                if abs(nf_yi) > abs(b["top_flow_yi"]):
                    b["top_flow_yi"] = nf_yi
                    b["top_sym"] = meta["name"]
                    b["top_symbol"] = sym

        # 2) 风格结构偏好拆解（5日 / 20日 / 60日）
        style_buckets = [
            ("大盘托底(300/50)", ("沪深300", "上证50")),
            ("新一代宽基(A500)", ("中证A500",)),
            ("中小盘承接(500/1000/2000)", ("中证500", "中证1000", "中证2000")),
            ("双创成长(创业板/科创50)", ("创业板指", "科创50")),
        ]
        style_preference: list[dict[str, Any]] = []
        for label, idx_tuple in style_buckets:
            matched = [r for r in etf_rows if r["index_name"] in idx_tuple]
            style_preference.append(
                {
                    "group": label,
                    "aum_yi": round(sum(float(r["aum_yi"]) for r in matched), 1),
                    "flow_1d_yi": round(sum(float(r["net_flow_1d"]) for r in matched) / 1e8, 2),
                    "flow_5d_yi": round(sum(float(r["net_flow_5d"]) for r in matched) / 1e8, 2),
                    "flow_20d_yi": round(sum(float(r["net_flow_20d"]) for r in matched) / 1e8, 2),
                    "flow_60d_yi": round(sum(float(r["net_flow_60d"]) for r in matched) / 1e8, 2),
                }
            )

        large_20d = style_preference[0]["flow_20d_yi"]
        midsmall_20d = style_preference[2]["flow_20d_yi"]
        growth_20d = style_preference[3]["flow_20d_yi"]

        # 3) 国家队核心行为阶段识别
        avg_pos_pct = (
            round(sum(x["position_pct"] for x in cost_anchors) / len(cost_anchors), 1)
            if cost_anchors
            else 50.0
        )
        avg_pnl_pct = (
            round(sum(x["floating_pnl_pct"] for x in cost_anchors) / len(cost_anchors), 2)
            if cost_anchors
            else 0.0
        )
        if core_flow_20d_yi >= 150.0 and core_flow_5d_yi >= 30.0:
            regime_phase = "大规模逆势回补期"
            regime_tone = "bullish"
            regime_desc = (
                f"8只核心护盘锚近20日合计净申购 {core_flow_20d_yi:+.1f} 亿元（近5日 {core_flow_5d_yi:+.1f} 亿元），"
                f"份额从窗口低点显著扩张，呈现典型机构左侧大规模托底建仓特征。"
            )
        elif core_flow_20d_yi >= 40.0:
            regime_phase = "稳步吸筹建仓期"
            regime_tone = "bullish"
            regime_desc = (
                f"核心宽基近20日持续净申购 {core_flow_20d_yi:+.1f} 亿元，当前仓位水位处于窗口 {avg_pos_pct:.0f}% 分位，"
                "托底资金温和承接。"
            )
        elif core_flow_20d_yi <= -150.0:
            regime_phase = "高位顺势减持期"
            regime_tone = "bearish"
            regime_desc = (
                f"核心宽基近20日净赎回 {core_flow_20d_yi:+.1f} 亿元（近60日 {core_flow_60d_yi:+.1f} 亿元），"
                "呈现典型的市场走强或阶段高点有序派发、回收弹药特征。"
            )
        elif core_flow_20d_yi <= -40.0:
            regime_phase = "温和派发降温期"
            regime_tone = "bearish"
            regime_desc = (
                f"核心宽基近20日净流出 {core_flow_20d_yi:+.1f} 亿元，护盘资金边际退出，市场交由自然流动性博弈。"
            )
        elif (large_20d > 30.0 and midsmall_20d < -20.0) or (large_20d < -30.0 and midsmall_20d > 20.0):
            regime_phase = "大小盘结构调仓期"
            regime_tone = "neutral"
            regime_desc = (
                f"大盘核心(300/50) 20日净流 {large_20d:+.1f} 亿 vs 中小盘(500/1000/2000) {midsmall_20d:+.1f} 亿，"
                "宽基资金出现明显风格再平衡。"
            )
        else:
            regime_phase = "锁仓静默观测期"
            regime_tone = "neutral"
            regime_desc = (
                f"核心宽基近20日净流 {core_flow_20d_yi:+.1f} 亿元，整体份额稳定在窗口 {avg_pos_pct:.0f}% 水位，"
                "暂未出现持续单边大幅进出。"
            )

        # 护盘风格定性
        if large_20d >= 30.0 and midsmall_20d >= 30.0:
            style_verdict = "全谱系联动托底（大盘权重 + 中小盘500/1000同步放量增持）"
        elif large_20d >= 30.0 and midsmall_20d < 15.0:
            style_verdict = "大盘权重单核稳盘（重心集中在沪深300/上证50）"
        elif midsmall_20d >= 30.0 and large_20d < 15.0:
            style_verdict = "中小盘流动性救助（中证500/1000/2000显著获资金承接）"
        elif growth_20d >= 30.0 and large_20d <= 0:
            style_verdict = "资金偏向双创弹性（创业板/科创50净申购占优）"
        elif large_20d <= -30.0 and midsmall_20d <= -20.0:
            style_verdict = "全宽基同步降温减仓（大盘与中小盘均呈净赎回）"
        else:
            style_verdict = "宽基风格均衡拉锯（大盘与中小盘暂未形成极端剪刀差）"

        # 4) 异常大额集体出手事件识别（基于中位数自适应阈值，同时保证 >= 60 亿元单日必入时间轴）
        sorted_core_dates = sorted(core_daily.keys())
        daily_abs = sorted(abs(core_daily[d]["net_flow_yi"]) for d in sorted_core_dates)
        median_abs = daily_abs[len(daily_abs) // 2] if daily_abs else 15.0
        threshold_yi = min(60.0, max(25.0, median_abs * 1.8))

        intervention_events: list[dict[str, Any]] = []
        for dt in reversed(sorted_core_dates):
            info = core_daily[dt]
            nf = info["net_flow_yi"]
            if abs(nf) < threshold_yi:
                continue
            avg_pct = info["pct_sum"] / max(1, info["total_count"])
            sync_cnt = info["buy_count"] if nf > 0 else info["sell_count"]
            if nf > 0:
                if avg_pct <= -0.3:
                    ev_type = "疑似逆势强托底"
                elif sync_cnt >= 4:
                    ev_type = "疑似集体大额回补"
                else:
                    ev_type = "单品大额净申购"
            else:
                if avg_pct >= 0.5:
                    ev_type = "疑似逢高有序派发"
                elif sync_cnt >= 4:
                    ev_type = "疑似集体净赎回"
                else:
                    ev_type = "单品大额净赎回"

            intervention_events.append(
                {
                    "trade_date": dt,
                    "core_net_flow_yi": round(nf, 1),
                    "direction": "inflow" if nf > 0 else "outflow",
                    "sync_etf_count": sync_cnt,
                    "total_core_count": info["total_count"],
                    "avg_etf_pct": round(avg_pct, 2),
                    "lead_etf": info["top_sym"],
                    "lead_symbol": info["top_symbol"],
                    "lead_flow_yi": round(info["top_flow_yi"], 1),
                    "event_type": ev_type,
                }
            )
            if len(intervention_events) >= 12:
                break

        # 5) 多季度持仓动向总结（将低频季报与高频 ETF 串联）
        q_summary = "暂未获取到多季度国家队公开股东数据。"
        if holdings_timeline:
            latest_q = holdings_timeline[-1]
            prev_q = holdings_timeline[-2] if len(holdings_timeline) >= 2 else None
            mv_delta_txt = ""
            if prev_q and prev_q["total_mv_yi"] > 0:
                delta_mv = latest_q["total_mv_yi"] - prev_q["total_mv_yi"]
                mv_delta_txt = f"，较上季({prev_q['period_short']})市值变动 {delta_mv:+.1f} 亿元"
            q_summary = (
                f"最新季报({latest_q['period_short']})覆盖核心标的 {latest_q['stock_count']} 只、"
                f"参考持仓市值 {latest_q['total_mv_yi']:.1f} 亿元{mv_delta_txt}；"
                f"本期新进 {latest_q['new_count']} 次、增持 {latest_q['increase_count']} 次、"
                f"减持 {latest_q['decrease_count']} 次、持股不变 {latest_q['unchanged_count']} 次。"
            )

        # 生成可执行的深度研判要点
        insights: list[str] = [
            f"【阶段定性】{regime_phase}：{regime_desc}",
            (
                f"【成本与水位】8只核心护盘锚当前总规模 {core_aum_yi:.0f} 亿元，平均份额水位 {avg_pos_pct:.1f}%，"
                f"本轮波段净申购估算均价相对现净值浮盈约 {avg_pnl_pct:+.2f}%（负值或微盈区间通常托底意愿更强）。"
            ),
            f"【风格结构】{style_verdict}。",
            f"【季报交叉验证】{q_summary}",
        ]
        if intervention_score >= 60.0:
            insights.append(
                f"【盘面共振】当前三因子护盘监测分为 {intervention_score:.1f}，盘面量能与份额动向出现共振信号。"
            )

        return {
            "regime_phase": regime_phase,
            "regime_tone": regime_tone,
            "regime_desc": regime_desc,
            "style_verdict": style_verdict,
            "core_aum_yi": round(core_aum_yi, 1),
            "core_flow_5d_yi": round(core_flow_5d_yi, 1),
            "core_flow_20d_yi": round(core_flow_20d_yi, 1),
            "core_flow_60d_yi": round(core_flow_60d_yi, 1),
            "avg_position_pct": avg_pos_pct,
            "avg_floating_pnl_pct": avg_pnl_pct,
            "insights": insights,
            "cost_anchors": cost_anchors,
            "style_preference": style_preference,
            "intervention_events": intervention_events,
            "methodology_note": (
                "量化推演口径：基于上交所/深交所官方日度真实份额、官方单位净值及多季度公开十大流通股东数据计算。"
                "估算成本为本轮谷底回补期正净申购日的净值加权均价，反映机构增持成本锚参考，非官方持仓指令披露。"
            ),
        }

    # =========================================================================
    # 5. 尾盘放量监测（OPT-12）
    # =========================================================================
    async def _compute_late_session_surge(self, symbols: list[str]) -> dict[str, float]:
        """计算核心宽基 ETF 在 14:00–15:00 尾盘一小时成交额占近 20 日同时段均值的放量倍数（W1-15）。"""
        dt_cn = datetime.now(CN_TZ)
        # 交易日 14:00 之前尚未进入尾盘窗口，直接返回 1.0，避免把昨日尾盘放量误计入今日早盘护盘分
        if trading_calendar.is_trading_day(dt_cn.date()) and dt_cn.time() < time(14, 0):
            return {sym: 1.0 for sym in symbols}

        target_day = trading_calendar.effective_data_trading_day(dt_cn).isoformat()
        cache_key = f"etf:tail_surge_map:{target_day}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        out: dict[str, float] = {}
        for sym in symbols:
            try:
                rows, _ = await self._router.fetch_period_bars(sym, period="30m", count=180)
                tail_by_day: dict[str, float] = {}
                for r in rows:
                    ts = str(r.get("time") or "")
                    if len(ts) >= 16 and ts[11:16] in ("14:30", "15:00"):
                        d_key = ts[:10]
                        tail_by_day[d_key] = tail_by_day.get(d_key, 0.0) + float(r.get("amount") or 0.0)
                days = sorted(tail_by_day.keys())
                if len(days) >= 3 and days[-1] == target_day:
                    latest_tail = tail_by_day[days[-1]]
                    hist_vals = [tail_by_day[d] for d in days[:-1][-20:]]
                    avg_hist = sum(hist_vals) / max(1, len(hist_vals))
                    out[sym] = round(latest_tail / avg_hist, 2) if avg_hist > 0 else 1.0
                else:
                    out[sym] = 1.0
            except Exception:  # noqa: BLE001
                out[sym] = 1.0

        await self._cache.set(cache_key, out, ttl_seconds=60.0)
        return out

    # =========================================================================
    # 5. 国家队多季度十大流通股东真实穿透（覆盖近 8 个财报季，彻底告别单季截面）
    # =========================================================================
    async def _load_real_national_holdings(
        self, holder_category: str = "ALL"
    ) -> tuple[list[dict[str, Any]], str]:
        """从 SQLite 读取或直连东财数据中心同步近 8 个财报季的国家队真实持仓。"""
        if self._db is None:
            return [], "unavailable"

        async with self._db.session() as sess:
            rows = (
                await sess.execute(
                    select(NationalTeamHolding).order_by(
                        NationalTeamHolding.announce_date.desc(),
                        NationalTeamHolding.est_market_value_yi.desc(),
                    )
                )
            ).scalars().all()

        needs_resync = _CTX_FORCE_REFRESH.get() or not rows
        if not needs_resync and rows:
            distinct_periods = {r.report_period for r in rows}
            has_legacy_desc = any(str(r.change_desc or "").startswith("变动股数:") for r in rows)
            latest_upd = max((r.updated_at for r in rows if r.updated_at is not None), default=None)
            is_stale = (
                latest_upd is None
                or (datetime.now(UTC) - latest_upd.replace(tzinfo=UTC)).total_seconds() > 86400
            )
            # 若旧库仅存 1 个季度或含旧错配变动文案或超过 24h，自动触发多季度全量校准
            if len(distinct_periods) < 2 or has_legacy_desc or is_stale:
                needs_resync = True

        if needs_resync and self._has_live_market_provider():
            async with self._holder_lock:
                synced_cnt = await self._sync_real_top10_national_holders()
                if synced_cnt > 0:
                    async with self._db.session() as sess:
                        rows = (
                            await sess.execute(
                                select(NationalTeamHolding).order_by(
                                    NationalTeamHolding.announce_date.desc(),
                                    NationalTeamHolding.est_market_value_yi.desc(),
                                )
                            )
                        ).scalars().all()

        if not rows:
            return [], "unavailable"

        filtered = [
            {
                "symbol": r.symbol,
                "name": r.name,
                "holder_name": r.holder_name,
                "holder_category": r.holder_category,
                "report_period": r.report_period,
                "announce_date": r.announce_date,
                "holding_shares_wan": round(float(r.holding_shares or 0.0) / 1e4, 2),
                "holding_ratio_pct": round(r.holding_ratio_pct, 2),
                "est_market_value_yi": round(r.est_market_value_yi, 2),
                "change_type": r.change_type,
                "change_desc": r.change_desc,
            }
            for r in rows
            if holder_category == "ALL" or r.holder_category == holder_category
        ]
        return filtered, "disclosed_quarterly"

    async def _enrich_holdings_multi_quarter(
        self,
        holdings_raw: list[dict[str, Any]],
        holder_category: str,
        requested_period: str,
    ) -> tuple[list[dict[str, Any]], list[str], str, list[dict[str, Any]]]:
        """按报告期组织多季度国家队持仓明细与跨季度持仓演变时间线。"""
        if not holdings_raw:
            return [], [], "", []

        # 汇总所有可用报告期（按时间倒序，最新在前）
        period_sort_key: dict[str, str] = {}
        for h in holdings_raw:
            rp = str(h.get("report_period") or "")
            ann = str(h.get("announce_date") or "")
            if rp:
                period_sort_key[rp] = max(period_sort_key.get(rp, ""), ann or rp)
        report_periods = sorted(
            period_sort_key.keys(), key=lambda p: period_sort_key[p], reverse=True
        )

        # 构造跨季度时间线（升序，方便时间轴展示）
        timeline_map: dict[str, dict[str, Any]] = {}
        for h in holdings_raw:
            rp = str(h.get("report_period") or "")
            if not rp:
                continue
            ann = str(h.get("announce_date") or "")
            short_lbl = rp.split(" ")[0]
            bucket = timeline_map.setdefault(
                rp,
                {
                    "report_period": rp,
                    "period_short": short_lbl,
                    "announce_date": ann,
                    "total_mv_yi": 0.0,
                    "record_count": 0,
                    "_syms": set(),
                    "increase_count": 0,
                    "decrease_count": 0,
                    "new_count": 0,
                    "unchanged_count": 0,
                    "by_category_mv_yi": {},
                },
            )
            mv = float(h.get("est_market_value_yi") or 0.0)
            bucket["total_mv_yi"] = round(bucket["total_mv_yi"] + mv, 1)
            bucket["record_count"] += 1
            bucket["_syms"].add(h.get("symbol"))
            ct = str(h.get("change_type") or "不变")
            if ct == "增持":
                bucket["increase_count"] += 1
            elif ct == "减持":
                bucket["decrease_count"] += 1
            elif ct == "新进":
                bucket["new_count"] += 1
            else:
                bucket["unchanged_count"] += 1
            cat = str(h.get("holder_category") or "其他")
            bucket["by_category_mv_yi"][cat] = round(
                float(bucket["by_category_mv_yi"].get(cat, 0.0)) + mv, 1
            )

        holdings_timeline = [
            {
                "report_period": b["report_period"],
                "period_short": b["period_short"],
                "announce_date": b["announce_date"],
                "total_mv_yi": b["total_mv_yi"],
                "record_count": b["record_count"],
                "stock_count": len(b["_syms"]),
                "increase_count": b["increase_count"],
                "decrease_count": b["decrease_count"],
                "new_count": b["new_count"],
                "unchanged_count": b["unchanged_count"],
                "by_category_mv_yi": b["by_category_mv_yi"],
            }
            for rp in reversed(report_periods)
            if (b := timeline_map.get(rp)) is not None
        ]

        # 按用户请求的报告期筛选明细
        if requested_period == "ALL":
            active_period = "ALL"
            selected = holdings_raw
        elif requested_period in report_periods:
            active_period = requested_period
            selected = [h for h in holdings_raw if h.get("report_period") == active_period]
        else:
            active_period = report_periods[0] if report_periods else ""
            selected = (
                [h for h in holdings_raw if h.get("report_period") == active_period]
                if active_period
                else holdings_raw
            )

        # 保底类别过滤（单测或直接调用时一致）
        if holder_category != "ALL":
            selected = [h for h in selected if h.get("holder_category") == holder_category]

        return selected, report_periods, active_period, holdings_timeline

    async def _sync_real_top10_national_holders(self) -> int:
        """并发直连东财数据中心 `RPT_F10_EH_FREEHOLDERS` 同步近 8 个财报季国家队持仓。"""
        if self._db is None:
            return 0

        scan_map: dict[str, str] = {sym: nm for sym, nm in _SHAREHOLDER_SCAN_TARGETS}
        try:
            async with self._db.session() as sess:
                wl_rows = (await sess.execute(select(WatchlistItem))).scalars().all()
                pf_rows = (await sess.execute(select(PortfolioPosition))).scalars().all()
            for item in [*wl_rows, *pf_rows]:
                try:
                    n_sym = normalize_symbol(item.symbol)
                except ValueError:
                    continue
                if n_sym.is_index or n_sym.board == MarketBoard.ETF:
                    continue
                scan_map.setdefault(n_sym.standard, item.name or n_sym.standard)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"合并自选与持仓至国家队扫描池跳过: {exc}")

        scan_targets = list(scan_map.items())[:36]
        quotes, _ = await self._router.fetch_spot_quotes([s for s, _ in scan_targets])
        px_map = {q.symbol: q.price for q in quotes}

        # W1-15：预载本地数据湖不复权历史日线，按各财报季 END_DATE 附近真实收盘价估算历史持仓市值
        hist_close_series: dict[str, tuple[list[str], list[float]]] = {}
        if self._lake is not None:
            for std_s, _ in scan_targets:
                try:
                    df_h = self._lake.get_daily_bars(std_s, limit=600, adjust="none")
                    if df_h is not None and not df_h.is_empty():
                        h_dates: list[str] = []
                        h_closes: list[float] = []
                        for row_h in df_h.select(["trade_date", "close"]).to_dicts():
                            c_h = float(row_h.get("close") or 0.0)
                            if c_h > 0:
                                h_dates.append(str(row_h["trade_date"])[:10])
                                h_closes.append(c_h)
                        if h_dates:
                            hist_close_series[std_s] = (h_dates, h_closes)
                except Exception:  # noqa: BLE001
                    continue

        def _estimate_quarter_price(std_s: str, end_dt_str: str, fallback_px: float) -> float:
            series = hist_close_series.get(std_s)
            if series and end_dt_str:
                h_dates, h_closes = series
                pos = bisect_right(h_dates, end_dt_str) - 1
                if pos >= 0:
                    try:
                        delta_days = (
                            date.fromisoformat(end_dt_str) - date.fromisoformat(h_dates[pos])
                        ).days
                        if 0 <= delta_days <= 20 and h_closes[pos] > 0:
                            return h_closes[pos]
                    except ValueError:
                        pass
            return fallback_px

        sem = asyncio.Semaphore(8)

        async def _fetch_stock_quarters(
            client: httpx.AsyncClient, std_sym: str, cn_name: str
        ) -> list[dict[str, Any]]:
            async with sem:
                try:
                    resp = await client.get(
                        _EM_DATACENTER_URL,
                        params={
                            "reportName": "RPT_F10_EH_FREEHOLDERS",
                            "columns": (
                                "SECUCODE,SECURITY_NAME_ABBR,END_DATE,HOLDER_RANK,HOLDER_NAME,"
                                "HOLD_NUM,FREE_HOLDNUM_RATIO,HOLD_NUM_CHANGE,CHANGE_RATIO"
                            ),
                            "filter": f'(SECUCODE="{std_sym}")',
                            "sortColumns": "END_DATE,HOLDER_RANK",
                            "sortTypes": "-1,1",
                            "pageNumber": "1",
                            "pageSize": "80",
                        },
                        headers={"User-Agent": _SSE_HEADERS["User-Agent"]},
                    )
                    if resp.status_code != 200:
                        return []
                    rows = ((resp.json().get("result") or {}).get("data")) or []
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"东财数据中心拉取 {std_sym} 十大流通股东跳过: {exc}")
                    return []

            px = px_map.get(std_sym, 0.0)
            discovered: list[dict[str, Any]] = []
            seen_periods: set[str] = set()
            # 仅保留标准定期报告期（一季报0331/中报0630/三季报0930/年报1231），剔除个股回购/可转债临时披露日干扰
            standard_q_ends = {"0331", "0630", "0930", "1231"}
            for r in rows:
                end_dt_raw = str(r.get("END_DATE") or "")[:10]
                if not end_dt_raw:
                    continue
                period_label, ann_code = _format_report_period(end_dt_raw)
                if len(ann_code) != 8 or ann_code[4:8] not in standard_q_ends:
                    continue
                seen_periods.add(ann_code)
                # 每只标的最多保留近 8 个标准财报季（约 2 年）
                if len(seen_periods) > 8 and ann_code not in sorted(seen_periods, reverse=True)[:8]:
                    continue

                h_name = str(r.get("HOLDER_NAME") or "").strip()
                cat = _classify_national_holder(h_name)
                if not cat:
                    continue

                shares = _safe_f(r.get("HOLD_NUM"))
                ratio = _safe_f(r.get("FREE_HOLDNUM_RATIO"))
                raw_chg = r.get("HOLD_NUM_CHANGE")
                raw_chg_str = str(raw_chg or "").strip()
                chg_ratio = r.get("CHANGE_RATIO")
                chg_ratio_val = _safe_f(chg_ratio) if chg_ratio not in (None, "", "-", "--") else None

                if "新进" in raw_chg_str:
                    chg_type = "新进"
                    change_desc = "本期新进"
                elif "不变" in raw_chg_str or raw_chg_str in ("", "-", "--", "0"):
                    chg_type = "不变"
                    change_desc = "持股不变"
                else:
                    chg_num = _safe_f(raw_chg_str)
                    if chg_num > 0:
                        chg_type = "增持"
                    elif chg_num < 0:
                        chg_type = "减持"
                    else:
                        chg_type = "不变"
                    if chg_type == "不变":
                        change_desc = "持股不变"
                    else:
                        val_txt = (
                            f"{chg_num / 1e4:+.2f}万股"
                            if abs(chg_num) >= 1e4
                            else f"{chg_num:+.0f}股"
                        )
                        ratio_txt = (
                            f" ({chg_ratio_val:+.2f}%)" if chg_ratio_val is not None else ""
                        )
                        change_desc = f"{chg_type} {val_txt}{ratio_txt}"

                est_px = _estimate_quarter_price(std_sym, end_dt_raw, px)
                mv_yi = round((shares * est_px) / 1e8, 2) if (shares > 0 and est_px > 0) else 0.0
                discovered.append(
                    {
                        "symbol": std_sym,
                        "name": str(r.get("SECURITY_NAME_ABBR") or cn_name).strip(),
                        "report_period": period_label,
                        "announce_date": ann_code,
                        "holder_name": h_name,
                        "holder_category": cat,
                        "holding_shares": shares,
                        "holding_ratio_pct": ratio,
                        "est_market_value_yi": mv_yi,
                        "change_type": chg_type,
                        "change_desc": change_desc,
                    }
                )
            return discovered

        try:
            async with httpx.AsyncClient(timeout=12.0, trust_env=False) as client:
                nested = await asyncio.wait_for(
                    asyncio.gather(
                        *[_fetch_stock_quarters(client, sym, nm) for sym, nm in scan_targets]
                    ),
                    timeout=15.0,
                )
            records = [rec for sub in nested for rec in sub]
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"同步多季度国家队十大流通股东超时或受限: {exc}")
            return 0

        if not records:
            return 0

        now_utc = datetime.now(UTC)
        async with self._db.session() as sess:
            # 清理旧版本残余的错配文案记录及非标准季末临时披露记录
            await sess.execute(
                delete(NationalTeamHolding).where(
                    NationalTeamHolding.change_desc.like("变动股数:%")
                )
            )
            all_existing = (await sess.execute(select(NationalTeamHolding))).scalars().all()
            for old_row in all_existing:
                ann = str(old_row.announce_date or "").strip()
                if len(ann) == 8 and ann[4:8] not in ("0331", "0630", "0930", "1231"):
                    await sess.delete(old_row)
            for rec in records:
                existing = await sess.scalar(
                    select(NationalTeamHolding).where(
                        NationalTeamHolding.symbol == rec["symbol"],
                        NationalTeamHolding.report_period == rec["report_period"],
                        NationalTeamHolding.holder_name == rec["holder_name"],
                    )
                )
                if existing is None:
                    sess.add(NationalTeamHolding(**rec, updated_at=now_utc))
                else:
                    existing.name = rec["name"]
                    existing.announce_date = rec["announce_date"]
                    existing.holding_shares = rec["holding_shares"]
                    existing.holding_ratio_pct = rec["holding_ratio_pct"]
                    existing.est_market_value_yi = rec["est_market_value_yi"]
                    existing.change_type = rec["change_type"]
                    existing.change_desc = rec["change_desc"]
                    existing.updated_at = now_utc

        logger.info(
            f"[国家队持仓同步] 已入库 {len(records)} 条多季度公开持仓（覆盖 {len({r['report_period'] for r in records})} 个报告期）"
        )
        return len(records)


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
