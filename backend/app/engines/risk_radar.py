"""上市公司公告排雷雷达（CNINFO）、以损定仓测算器与本地模拟持仓风控账本引擎（OPT-15 / OPT-18 / OPT-19）。

核心能力：
1. OPT-15 基本面与巨潮资讯（CNINFO）正式公告红黄绿排雷雷达：
   - 直连巨潮资讯官方公开检索接口拉取标的近期正式公告（自动剥离高亮标签并直链官方 PDF）；
   - 结合 ST/退市整理状态、面值退市红线（<1.50元）、亏损/极端估值、立案/处罚/预亏/减持/问询/质押解禁，输出红/黄/绿三级排雷信号；
2. OPT-19 「以损定仓」动态仓位与赔率测算器：
   - 基于账户本金、单笔最大容忍亏损比例、入场价、止损价、目标价与双边摩擦成本，精确计算建议股数；
   - 严格适配科创板（200股起购）与主板/创业板（100股整手）交易制度及单票最大仓位上限约束；
3. OPT-18 本地隐私优先模拟持仓与组合暴露体检（Local-First）：
   - 本地 SQLite 维护持仓成本、股数与止损/目标位，实时核算组合总仓位、主线集中度、止损破位预警及情绪周期仓位对齐度；
   - 严守合规边界：仅作本地投研风控辅助，绝不连接任何实盘交易通道。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
from loguru import logger
from sqlalchemy import delete, desc, select

from app.core.calendar import CN_TZ
from app.core.http import shared_http_pool
from app.core.symbol import MarketBoard, normalize_mv_yi, normalize_symbol
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import CorporateAnnouncement, PortfolioPosition, Security, SystemSetting

_HTML_RE = re.compile(r"<[^>]+>")
_PORTFOLIO_CAPITAL_KEY = "portfolio_total_capital"
DEFAULT_PORTFOLIO_CAPITAL = 500_000.0

CNINFO_QUERY_URL = "http://www.cninfo.com.cn/new/hisAnnouncement/query"
CNINFO_STOCK_LIST_URL = "http://www.cninfo.com.cn/new/data/szse_stock.json"
CNINFO_STATIC_BASE = "http://static.cninfo.com.cn/"
EASTMONEY_NOTICE_URL = "https://np-anotice-stock.eastmoney.com/api/security/ann"
_ORG_MAP_TTL_SEC = 7 * 86400

# 公告标题排雷分类词典（先判否定安全词，再判高危红灯与黄灯）
_SAFE_NEGATIONS = ("不减持", "未减持", "提前终止减持", "解除质押", "撤销退市风险警示", "撤销其他风险警示")
_RED_KEYWORDS = (
    "立案",
    "行政处罚",
    "重大违法",
    "退市风险警示",
    "终止上市",
    "暂停上市",
    "无法表示意见",
    "否定意见",
    "业绩预亏",
    "首亏",
    "续亏",
    "增亏",
    "被实施其他风险警示",
    "财务造假",
    "破产重整",
)
_YELLOW_KEYWORDS = (
    "问询函",
    "监管函",
    "关注函",
    "警示函",
    "质押",
    "冻结",
    "诉讼",
    "仲裁",
    "限售股上市流通",
    "解除限售",
    "延期披露",
    "保留意见",
    "业绩快报",
)
_GREEN_POSITIVE_KEYWORDS = (
    "回购",
    "增持",
    "不减持",
    "业绩预增",
    "扭亏",
    "中标",
    "签署重大合同",
    "分红",
    "权益分派",
    "获得政府补助",
)


def classify_announcement_title(title: str) -> tuple[str, str]:
    """根据巨潮正式公告标题识别业务分类与红/黄/绿排雷等级。"""
    t = title.strip()
    has_safe_neg = any(neg in t for neg in _SAFE_NEGATIONS)

    if any(k in t for k in _RED_KEYWORDS) and not has_safe_neg:
        if any(k in t for k in ("业绩预亏", "首亏", "续亏", "增亏")):
            return "业绩预亏风险", "red"
        return "立案/退市高危", "red"

    if "减持" in t and not has_safe_neg:
        # 控股股东/实控人减持或大比例减持升级为红灯，常规减持进展列为黄灯
        if any(k in t for k in ("控股股东", "实际控制人", "清仓", "预披露", "计划")):
            return "股东减持计划", "red"
        return "股东减持进展", "yellow"

    if any(k in t for k in _YELLOW_KEYWORDS) and not has_safe_neg:
        if any(k in t for k in ("问询函", "监管函", "关注函", "警示函")):
            return "监管问询", "yellow"
        if any(k in t for k in ("限售股上市流通", "解除限售")):
            return "限售解禁", "yellow"
        return "质押/诉讼关注", "yellow"

    if any(k in t for k in _GREEN_POSITIVE_KEYWORDS):
        return "回购/增持/催化", "green"

    return "常规公告", "green"


def evaluate_structural_risk_flags(
    structural: dict[str, Any],
    *,
    ref_date: date | None = None,
) -> tuple[list[str], list[str]]:
    """根据限售股解禁、股权质押、商誉占净资产与财报披露窗口生成确定性红/黄灯排雷条款。"""
    red: list[str] = []
    yellow: list[str] = []
    today = ref_date or datetime.now(CN_TZ).date()

    # 1. 限售股解禁预警（未来 30 天 ≥10% 红灯；未来 90 天 ≥5% 黄灯）
    for ul in structural.get("upcoming_unlocks") or []:
        days_away = int(ul.get("days_away", 999))
        ratio = float(ul.get("ratio_circ_pct") or 0.0)
        ul_date = str(ul.get("unlock_date") or "")
        if 0 <= days_away <= 30 and ratio >= 10.0:
            red.append(
                f"巨额限售股解禁高危：{ul_date}（{days_away}天后）拟解禁占流通盘 {ratio:.1f}%，谨防集中减持抛压"
            )
        elif 0 <= days_away <= 90 and ratio >= 5.0:
            yellow.append(
                f"大额解禁窗口：{ul_date}（{days_away}天后）拟解禁占流通盘 {ratio:.1f}%，留意阶段压制"
            )

    # 2. 股权质押率预警（>=65% 红灯；>=50% 黄灯）
    pledge = structural.get("pledge_ratio_pct")
    if pledge is not None:
        pv = float(pledge)
        if pv >= 65.0:
            red.append(f"高比例股权质押高危：全股本累计质押比例达 {pv:.1f}%（≥65% 强平风险区）")
        elif pv >= 50.0:
            yellow.append(f"股权质押偏高：累计质押比例达 {pv:.1f}%（≥50% 关注线）")

    # 3. 商誉占净资产比例（>=30% 黄灯）
    gw = structural.get("goodwill_ratio_pct")
    if gw is not None and float(gw) >= 30.0:
        yellow.append(f"商誉减值隐患：商誉占归母净资产比例达 {float(gw):.1f}%（≥30% 警戒线）")

    # 4. 定期财报披露前 5 天窗口期预警
    ear_days = structural.get("earnings_window_days")
    ear_date = str(structural.get("next_earnings_date") or "")
    if ear_days is not None and 0 <= int(ear_days) <= 5:
        yellow.append(
            f"财报披露窗口临近：预约 {ear_date}（{int(ear_days)}天后）披露定期报告，谨防业绩波动"
        )
    elif (
        (today.month == 4 and today.day >= 22)
        or (today.month == 8 and today.day >= 25)
        or (today.month == 10 and today.day >= 25)
        or (today.month == 1 and today.day >= 24)
    ):
        yellow.append("处于 A 股定期财报/业绩预告收官密集披露期，注意规避业绩不确定性")

    return red, yellow


class RiskRadarEngine:
    """上市公司公告排雷雷达、以损定仓测算与本地模拟组合风控引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        db: DatabaseManager,
        cache: MemoryTTLCache,
    ) -> None:
        self._router = router
        self._lake = lake
        self._db = db
        self._cache = cache
        self._org_map: dict[str, str] = {}
        self._org_map_loaded_at: float = 0.0

    # =========================================================================
    # 1. OPT-15 & FIX-05：巨潮资讯（CNINFO orgId 精准时间倒序）+ 东财免密公告备源
    # =========================================================================
    def _org_map_path(self) -> Path:
        base_dir = getattr(self._lake, "_db_path", None)
        parent = base_dir.parent if isinstance(base_dir, Path) else Path("data")
        return parent / "cninfo_org_map.json"

    async def _ensure_cninfo_org_map(self) -> dict[str, str]:
        """加载或刷新巨潮全市场 code -> orgId 映射并持久化本地缓存（TTL 7 天，FIX-05）。"""
        now_ts = time.time()
        if self._org_map and (now_ts - self._org_map_loaded_at) < _ORG_MAP_TTL_SEC:
            return self._org_map

        map_path = self._org_map_path()
        if map_path.exists() and (now_ts - map_path.stat().st_mtime) < _ORG_MAP_TTL_SEC:
            try:
                loaded = json.loads(map_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded:
                    self._org_map = {str(k): str(v) for k, v in loaded.items() if k and v}
                    self._org_map_loaded_at = now_ts
                    return self._org_map
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"读取本地巨潮 orgId 映射失败，准备重新拉取: {exc}")

        try:
            client = shared_http_pool.get_client()
            resp = await client.get(
                CNINFO_STOCK_LIST_URL,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                timeout=httpx.Timeout(4.5, connect=2.0),
            )
            resp.raise_for_status()
            data = resp.json()
            stock_list = data.get("stockList") or []
            parsed: dict[str, str] = {}
            for item in stock_list:
                c = str(item.get("code") or "").strip().zfill(6)
                oid = str(item.get("orgId") or "").strip()
                if c and oid:
                    parsed[c] = oid
            if parsed:
                self._org_map = parsed
                self._org_map_loaded_at = now_ts
                try:
                    map_path.parent.mkdir(parents=True, exist_ok=True)
                    map_path.write_text(json.dumps(parsed, ensure_ascii=False), encoding="utf-8")
                except Exception:  # noqa: BLE001
                    pass
                return self._org_map
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"拉取巨潮官方 orgId 列表跳过: {exc}")
        return self._org_map

    async def _fetch_eastmoney_announcements(
        self, symbol: str, code: str, limit: int
    ) -> list[dict[str, Any]]:
        """东财个股最新公告免密备源（按 notice_date 天然最新倒序，FIX-05）。"""
        rows: list[dict[str, Any]] = []
        try:
            client = shared_http_pool.get_client()
            resp = await client.get(
                EASTMONEY_NOTICE_URL,
                params={
                    "sr": "-1",
                    "page_size": str(max(20, limit)),
                    "page_index": "1",
                    "ann_type": "A",
                    "stock_list": code,
                },
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                    "Referer": "https://data.eastmoney.com/",
                },
                timeout=httpx.Timeout(3.5, connect=1.8),
            )
            resp.raise_for_status()
            payload = resp.json()
            raw_list = ((payload.get("data") or {}).get("list")) or []
            for item in raw_list:
                raw_title = _HTML_RE.sub(
                    "", str(item.get("title_ch") or item.get("title") or "")
                ).strip()
                if not raw_title:
                    continue
                art_code = str(item.get("art_code") or "").strip()
                ann_id = (
                    f"em_{art_code}"
                    if art_code
                    else hashlib.sha1(f"{symbol}|{raw_title}".encode()).hexdigest()[:24]
                )
                codes_info = item.get("codes") or []
                sec_name = (
                    str(codes_info[0].get("short_name") or "").strip()
                    if codes_info and isinstance(codes_info[0], dict)
                    else ""
                )
                pub_date = str(item.get("notice_date") or "")[:10]
                if not pub_date:
                    pub_date = datetime.now(CN_TZ).strftime("%Y-%m-%d")
                pdf_url = (
                    f"https://pdf.dfcfw.com/pdf/H2_{art_code}_1.pdf"
                    if art_code
                    else ""
                )
                cat, r_level = classify_announcement_title(raw_title)
                rows.append(
                    {
                        "ann_id": ann_id,
                        "symbol": symbol,
                        "name": sec_name,
                        "title": raw_title,
                        "category": cat,
                        "risk_level": r_level,
                        "publish_date": pub_date,
                        "url": pdf_url,
                    }
                )
                if len(rows) >= limit:
                    break
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"东财个股最新公告备源拉取跳过 [{symbol}]: {exc}")
        rows.sort(key=lambda x: x["publish_date"], reverse=True)
        return rows

    async def fetch_cninfo_announcements(
        self, raw_symbol: str, limit: int = 12
    ) -> tuple[list[dict[str, Any]], str]:
        """拉取指定 A 股标的近期正式公告（优先巨潮 orgId 时间倒序，失败切东财免密公告备源，FIX-05）。"""
        sym_info = normalize_symbol(raw_symbol)
        symbol = sym_info.standard
        if sym_info.is_index:
            return [], "not_applicable"

        cache_key = f"risk:cninfo_v2:{symbol}:{limit}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached, "live"

        code = sym_info.code
        column = (
            "sse"
            if sym_info.exchange.value == "SH"
            else ("third" if sym_info.exchange.value == "BJ" else "szse")
        )
        org_map = await self._ensure_cninfo_org_map()
        org_id = org_map.get(code, "")

        fetched_rows: list[dict[str, Any]] = []
        live_ok = False

        if org_id:
            form_data = {
                "pageNum": "1",
                "pageSize": str(max(20, limit * 2)),
                "column": column,
                "tabName": "fulltext",
                "plate": "",
                "stock": f"{code},{org_id}",
                "searchkey": "",
                "secid": "",
                "category": "",
                "trade": "",
                "seDate": "",
                "sortName": "time",
                "sortType": "desc",
                "isHLtitle": "false",
            }
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                "Referer": "http://www.cninfo.com.cn/new/disclosure/stock",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            }
            try:
                client = shared_http_pool.get_client()
                resp = await client.post(
                    CNINFO_QUERY_URL,
                    data=form_data,
                    headers=headers,
                    timeout=httpx.Timeout(3.5, connect=1.8),
                )
                resp.raise_for_status()
                payload = resp.json()
                raw_list = payload.get("announcements") or []
                live_ok = True
                for item in raw_list:
                    sec_code = str(item.get("secCode") or "").strip()
                    if sec_code and sec_code != code:
                        continue
                    raw_title = _HTML_RE.sub("", str(item.get("announcementTitle") or "")).strip()
                    if not raw_title:
                        continue
                    sec_name = _HTML_RE.sub("", str(item.get("secName") or "")).strip()
                    ann_id = str(
                        item.get("announcementId")
                        or hashlib.sha1(f"{symbol}|{raw_title}".encode()).hexdigest()[:24]
                    )
                    ts_ms = item.get("announcementTime")
                    if ts_ms:
                        pub_date = datetime.fromtimestamp(int(ts_ms) / 1000.0, tz=CN_TZ).strftime(
                            "%Y-%m-%d"
                        )
                    else:
                        pub_date = datetime.now(CN_TZ).strftime("%Y-%m-%d")
                    adjunct = str(item.get("adjunctUrl") or "").lstrip("/")
                    pdf_url = f"{CNINFO_STATIC_BASE}{adjunct}" if adjunct else ""
                    cat, r_level = classify_announcement_title(raw_title)
                    fetched_rows.append(
                        {
                            "ann_id": ann_id,
                            "symbol": symbol,
                            "name": sec_name,
                            "title": raw_title,
                            "category": cat,
                            "risk_level": r_level,
                            "publish_date": pub_date,
                            "url": pdf_url,
                        }
                    )
                    if len(fetched_rows) >= limit:
                        break
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"巨潮资讯公告实时拉取切换东财备源 [{symbol}]: {exc}")

        if not fetched_rows:
            em_rows = await self._fetch_eastmoney_announcements(symbol, code, limit)
            if em_rows:
                fetched_rows = em_rows
                live_ok = True

        if fetched_rows:
            fetched_rows.sort(key=lambda x: x["publish_date"], reverse=True)
            try:
                async with self._db.session() as sess:
                    # 清理该标的可能因旧版 searchkey 逻辑写入的乱序旧公告，保证本地库与最新公告严格一致
                    await sess.execute(
                        delete(CorporateAnnouncement).where(CorporateAnnouncement.symbol == symbol)
                    )
                    seen_ids: set[str] = set()
                    for r in fetched_rows:
                        if r["ann_id"] in seen_ids:
                            continue
                        seen_ids.add(r["ann_id"])
                        sess.add(
                            CorporateAnnouncement(
                                ann_id=r["ann_id"],
                                symbol=r["symbol"],
                                name=r["name"][:64],
                                title=r["title"][:300],
                                category=r["category"],
                                risk_level=r["risk_level"],
                                publish_date=r["publish_date"],
                                url=r["url"][:500],
                            )
                        )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"写入公告本地缓存跳过: {exc}")
            await self._cache.set(cache_key, fetched_rows, ttl_seconds=600.0)
            return fetched_rows, "live"

        # 回退读取本地已持久化的历史公告
        async with self._db.session() as sess:
            db_rows = (
                await sess.execute(
                    select(CorporateAnnouncement)
                    .where(CorporateAnnouncement.symbol == symbol)
                    .order_by(desc(CorporateAnnouncement.publish_date))
                    .limit(limit)
                )
            ).scalars().all()
        if db_rows:
            out = [
                {
                    "ann_id": x.ann_id,
                    "symbol": x.symbol,
                    "name": x.name,
                    "title": x.title,
                    "category": x.category,
                    "risk_level": x.risk_level,
                    "publish_date": x.publish_date,
                    "url": x.url,
                }
                for x in db_rows
            ]
            return out, "cached"

        return [], "live" if live_ok else "unavailable"

    async def _fetch_structural_risk_profile(self, symbol: str) -> dict[str, Any]:
        """并发免密拉取东财公开数据中心的解禁日历、股权质押、商誉占比与财报预约日期（12小时缓存）。"""
        cache_key = f"risk:structural:{symbol}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        code = symbol.split(".")[0]
        today = datetime.now(CN_TZ).date()
        client = shared_http_pool.get_client()
        em_url = "https://datacenter-web.eastmoney.com/api/data/v1/get"
        headers = {"Referer": "https://data.eastmoney.com/"}

        async def _query(params: dict[str, str]) -> list[dict[str, Any]]:
            try:
                resp = await client.get(
                    em_url,
                    params=params,
                    headers=headers,
                    timeout=httpx.Timeout(2.8, connect=1.4),
                )
                if resp.status_code != 200:
                    return []
                payload = resp.json()
                rows = ((payload.get("result") or {}).get("data")) if isinstance(payload, dict) else None
                return rows if isinstance(rows, list) else []
            except Exception:  # noqa: BLE001
                return []

        unlock_rows, pledge_rows, balance_rows, appoint_rows = await asyncio.gather(
            _query(
                {
                    "reportName": "RPT_LIFT_STAGE",
                    "columns": "FREE_DATE,FREE_RATIO,FREE_SHARES",
                    "filter": f'(SECURITY_CODE="{code}")(FREE_DATE>=\'{today.isoformat()}\')',
                    "pageNumber": "1",
                    "pageSize": "5",
                    "sortTypes": "1",
                    "sortColumns": "FREE_DATE",
                }
            ),
            _query(
                {
                    "reportName": "RPT_CSDC_LIST",
                    "columns": "TRADE_DATE,PLEDGE_RATIO",
                    "filter": f'(SECURITY_CODE="{code}")',
                    "pageNumber": "1",
                    "pageSize": "1",
                    "sortTypes": "-1",
                    "sortColumns": "TRADE_DATE",
                }
            ),
            _query(
                {
                    "reportName": "RPT_DMSK_FN_BALANCE",
                    "columns": "REPORT_DATE,GOODWILL,TOTAL_PARENT_EQUITY",
                    "filter": f'(SECURITY_CODE="{code}")',
                    "pageNumber": "1",
                    "pageSize": "1",
                    "sortTypes": "-1",
                    "sortColumns": "REPORT_DATE",
                }
            ),
            _query(
                {
                    "reportName": "RPT_PUBLIC_BS_APPOIN",
                    "columns": "FIRST_APPOINT_DATE,ACTUAL_PUBLISH_DATE,REPORT_DATE",
                    "filter": f'(SECURITY_CODE="{code}")',
                    "pageNumber": "1",
                    "pageSize": "2",
                    "sortTypes": "-1",
                    "sortColumns": "REPORT_DATE",
                }
            ),
        )

        upcoming_unlocks: list[dict[str, Any]] = []
        for r in unlock_rows:
            d_str = str(r.get("FREE_DATE") or "")[:10]
            try:
                ul_d = date.fromisoformat(d_str)
            except ValueError:
                continue
            days_away = (ul_d - today).days
            raw_ratio = r.get("FREE_RATIO")
            ratio_pct = float(raw_ratio) * 100.0 if (raw_ratio is not None and float(raw_ratio) <= 1.0) else float(raw_ratio or 0.0)
            if 0 <= days_away <= 120 and ratio_pct > 0:
                upcoming_unlocks.append(
                    {
                        "unlock_date": d_str,
                        "days_away": days_away,
                        "ratio_circ_pct": round(ratio_pct, 2),
                    }
                )

        pledge_ratio: float | None = None
        if pledge_rows and pledge_rows[0].get("PLEDGE_RATIO") is not None:
            try:
                pledge_ratio = round(float(pledge_rows[0]["PLEDGE_RATIO"]), 2)
            except (TypeError, ValueError):
                pledge_ratio = None

        goodwill_ratio: float | None = None
        if balance_rows:
            gw_raw = balance_rows[0].get("GOODWILL")
            eq_raw = balance_rows[0].get("TOTAL_PARENT_EQUITY")
            try:
                if gw_raw is not None and eq_raw is not None and float(eq_raw) > 0 and float(gw_raw) > 0:
                    goodwill_ratio = round(float(gw_raw) / float(eq_raw) * 100.0, 2)
            except (TypeError, ValueError):
                goodwill_ratio = None

        next_earnings_date: str | None = None
        earnings_window_days: int | None = None
        for r in appoint_rows:
            if r.get("ACTUAL_PUBLISH_DATE"):
                continue
            ap_str = str(r.get("FIRST_APPOINT_DATE") or "")[:10]
            try:
                ap_d = date.fromisoformat(ap_str)
            except ValueError:
                continue
            delta = (ap_d - today).days
            if 0 <= delta <= 30:
                next_earnings_date = ap_str
                earnings_window_days = delta
                break

        profile = {
            "upcoming_unlocks": upcoming_unlocks,
            "pledge_ratio_pct": pledge_ratio,
            "goodwill_ratio_pct": goodwill_ratio,
            "next_earnings_date": next_earnings_date,
            "earnings_window_days": earnings_window_days,
        }
        await self._cache.set(cache_key, profile, ttl_seconds=43200.0)
        return profile

    async def scan_stock_risk(
        self, raw_symbol: str, spot: QuoteSnapshot | None = None
    ) -> dict[str, Any]:
        """对单只标的执行基本面估值 + 交易制度状态 + 巨潮正式公告三级排雷扫描（OPT-15）。"""
        sym_info = normalize_symbol(raw_symbol)
        symbol = sym_info.standard
        is_idx = sym_info.is_index
        is_etf = sym_info.board == MarketBoard.ETF

        if spot is None:
            try:
                quotes, _ = await self._router.fetch_spot_quotes([symbol])
                spot = quotes[0] if quotes else None
            except Exception:  # noqa: BLE001
                spot = None

        async with self._db.read_session() as sess:
            sec = await sess.get(Security, symbol)

        name = (spot.name if spot and spot.name else "") or (sec.name if sec else "") or symbol
        is_st = bool((sec and sec.is_st) or ("ST" in name.upper()) or ("退" in name))
        price = float(spot.price) if (spot and spot.price > 0) else 0.0

        # 读取行情快照或 DuckDB 估值快照中的真实 PE(TTM) / PB / 总市值（自适应元/亿元折算）
        pe_ttm = spot.pe_ttm if (spot and spot.pe_ttm is not None) else None
        pb = spot.pb if (spot and spot.pb is not None) else None
        total_mv_yi = normalize_mv_yi(spot.total_mv) if spot else None

        if pe_ttm is None and not is_idx and not is_etf:
            try:
                val_map = await self._lake.run_async(
                    lambda: self._lake.get_latest_valuations([symbol])
                )
                if symbol in val_map:
                    v = val_map[symbol]
                    pe_ttm = v.get("pe_ttm")
                    pb = pb if pb is not None else v.get("pb")
                    if total_mv_yi is None and v.get("total_mv") is not None:
                        total_mv_yi = normalize_mv_yi(v["total_mv"])
            except Exception:  # noqa: BLE001
                pass

        announcements, ann_status = await self.fetch_cninfo_announcements(symbol, limit=10)
        structural_risks: dict[str, Any] = {}
        if not is_idx and not is_etf:
            try:
                structural_risks = await self._fetch_structural_risk_profile(symbol)
            except Exception:  # noqa: BLE001
                structural_risks = {}

        red_flags: list[str] = []
        yellow_flags: list[str] = []

        if not is_idx and not is_etf:
            if is_st:
                red_flags.append(f"交易风险警示：{name} 处于 ST/*ST 或退市整理状态")
            if 0 < price < 1.50:
                red_flags.append(f"面值退市高危：最新价 {price:.2f} 元逼近 1.00 元面值退市红线")

            s_red, s_yellow = evaluate_structural_risk_flags(structural_risks)
            red_flags.extend(s_red[:3])
            yellow_flags.extend(s_yellow[:3])

            for ann in announcements:
                if ann["risk_level"] == "red" and len(red_flags) < 6:
                    red_flags.append(f"[{ann['publish_date']} {ann['category']}] {ann['title']}")
                elif ann["risk_level"] == "yellow" and len(yellow_flags) < 6:
                    yellow_flags.append(f"[{ann['publish_date']} {ann['category']}] {ann['title']}")

            if pe_ttm is not None and pe_ttm < 0:
                yellow_flags.append("盈利警示：滚动市盈率 PE(TTM) 为负，最近滚动四季度处于亏损状态")
            elif pe_ttm is not None and pe_ttm > 160:
                yellow_flags.append(f"高估值波动关注：当前滚动 PE(TTM) 达 {pe_ttm:.1f} 倍，业绩兑现敏感度高")

            if (
                spot
                and spot.pct_chg <= -7.0
                and spot.turnover_rate is not None
                and spot.turnover_rate >= 12.0
            ):
                yellow_flags.append(
                    f"放量重挫警示：日内跌幅 {spot.pct_chg:.2f}% 且换手率 {spot.turnover_rate:.1f}%，短线筹码松动"
                )

        if red_flags:
            risk_level = "red"
            label = "红灯高危排雷"
            summary = f"检测到 {len(red_flags)} 项高危风险信号，左侧抄底自动熔断拦截，建议严格规避。"
        elif yellow_flags:
            risk_level = "yellow"
            label = "黄灯审慎关注"
            summary = f"未见退市/立案级硬伤，但存在 {len(yellow_flags)} 项估值或公告关注事项，建议控制单票仓位。"
        else:
            risk_level = "green"
            label = "绿灯常态安全"
            summary = "近期正式公告与交易状态未见明显排雷红黄灯异常。"

        positive_catalysts = [
            f"[{a['publish_date']}] {a['title']}"
            for a in announcements
            if a["category"] == "回购/增持/催化"
        ][:3]

        return {
            "symbol": symbol,
            "name": name,
            "risk_level": risk_level,
            "label": label,
            "summary": summary,
            "red_flags": red_flags,
            "yellow_flags": yellow_flags,
            "positive_catalysts": positive_catalysts,
            "valuation": {
                "pe_ttm": round(float(pe_ttm), 2) if pe_ttm is not None else None,
                "pb": round(float(pb), 2) if pb is not None else None,
                "total_mv_yi": total_mv_yi,
            },
            "structural_risks": structural_risks or None,
            "announcements": announcements,
            "data_status": ann_status,
        }

    # =========================================================================
    # 2. OPT-19：「以损定仓」动态头寸与赔率测算器
    # =========================================================================
    @staticmethod
    def calculate_position_size(
        capital: float,
        risk_pct: float,
        raw_symbol: str,
        entry_price: float,
        stop_loss_price: float,
        target_price: float | None = None,
        max_single_weight_pct: float = 35.0,
    ) -> dict[str, Any]:
        """根据账户本金、单笔最大可承受亏损比例与止损距离精确计算建议买入股数（OPT-19）。"""
        if capital <= 0:
            raise ValueError("账户总资金必须大于 0")
        if entry_price <= 0 or stop_loss_price <= 0:
            raise ValueError("计划买入价与止损价必须大于 0")
        if stop_loss_price >= entry_price:
            raise ValueError("多头开仓止损价必须低于计划买入价")

        risk_pct = max(0.1, min(10.0, float(risk_pct)))
        max_single_weight_pct = max(5.0, min(100.0, float(max_single_weight_pct)))

        sym_info = normalize_symbol(raw_symbol)
        is_etf = sym_info.board == MarketBoard.ETF
        is_star = sym_info.board == MarketBoard.STAR

        # 双边交易摩擦成本（股票含卖出印花税约 0.19%，场内 ETF 免印花税约 0.14%）
        friction_rate = 0.0014 if is_etf else 0.0019
        per_share_loss = (entry_price - stop_loss_price) + entry_price * friction_rate
        max_risk_budget = capital * (risk_pct / 100.0)

        raw_shares = max_risk_budget / per_share_loss
        max_weight_shares = (capital * (max_single_weight_pct / 100.0)) / entry_price
        capped_by_weight = raw_shares > max_weight_shares
        effective_raw_shares = min(raw_shares, max_weight_shares)

        warnings: list[str] = []
        if is_star:
            lot_rule = "科创板规则：单笔申报最低 200 股起（按百股整手取整）"
            if effective_raw_shares < 200:
                shares = 0
                warnings.append("当前风控预算或本金不足科创板最低 200 股起购门槛，建议收窄止损或放弃该笔交易")
            else:
                shares = max(200, (int(effective_raw_shares) // 100) * 100)
        else:
            lot_rule = "A股整手规则：按 100 股（1手）向下取整"
            shares = (int(effective_raw_shares) // 100) * 100
            if shares == 0:
                warnings.append("当前风控预算不足买入 1 手（100股），请检查股价与资金规模匹配度")

        if capped_by_weight and shares > 0:
            warnings.append(f"因止损距离较窄，仓位已自动受单票上限（{max_single_weight_pct:.0f}%）封顶保护")

        pos_value = round(shares * entry_price, 2)
        pos_weight_pct = round(pos_value / capital * 100.0, 2)
        actual_max_loss = round(shares * per_share_loss, 2)
        actual_risk_pct = round(actual_max_loss / capital * 100.0, 2)
        stop_dist_pct = round((entry_price - stop_loss_price) / entry_price * 100.0, 2)

        rr_ratio: float | None = None
        expected_profit_yuan: float | None = None
        if target_price is not None and target_price > entry_price:
            net_gain_per_share = max(0.0, (target_price - entry_price) - entry_price * friction_rate)
            rr_ratio = round(net_gain_per_share / per_share_loss, 2) if per_share_loss > 0 else 0.0
            expected_profit_yuan = round(shares * net_gain_per_share, 2)
            if rr_ratio < 2.0:
                warnings.append(f"扣费后净盈亏比仅 {rr_ratio:.2f}:1（低于 2.0:1 实战基准），赔率偏低需谨慎")

        return {
            "symbol": sym_info.standard,
            "capital": round(capital, 2),
            "risk_pct": risk_pct,
            "entry_price": round(entry_price, 3 if is_etf else 2),
            "stop_loss_price": round(stop_loss_price, 3 if is_etf else 2),
            "target_price": round(target_price, 3 if is_etf else 2) if target_price else None,
            "stop_distance_pct": stop_dist_pct,
            "friction_rate_pct": round(friction_rate * 100.0, 2),
            "suggested_shares": shares,
            "suggested_lots": shares // 100,
            "position_value": pos_value,
            "position_weight_pct": pos_weight_pct,
            "max_risk_budget_yuan": round(max_risk_budget, 2),
            "actual_max_loss_yuan": actual_max_loss,
            "actual_risk_pct": actual_risk_pct,
            "risk_reward_ratio": rr_ratio,
            "expected_profit_yuan": expected_profit_yuan,
            "capped_by_weight": capped_by_weight,
            "lot_rule": lot_rule,
            "warnings": warnings,
        }

    # =========================================================================
    # 3. OPT-18：本地隐私优先模拟持仓与组合风控体检（Local-First）
    # =========================================================================
    async def get_total_capital(self) -> float:
        """读取本地模拟账户总本金设置（默认 500,000 元）。"""
        async with self._db.session() as sess:
            row = await sess.get(SystemSetting, _PORTFOLIO_CAPITAL_KEY)
            if row and row.value:
                try:
                    val = float(row.value)
                    if val > 0:
                        return val
                except ValueError:
                    pass
        return DEFAULT_PORTFOLIO_CAPITAL

    async def set_total_capital(self, capital: float) -> float:
        """更新本地模拟账户总本金。"""
        if capital <= 0:
            raise ValueError("模拟账户总本金必须大于 0")
        val = round(float(capital), 2)
        async with self._db.session() as sess:
            row = await sess.get(SystemSetting, _PORTFOLIO_CAPITAL_KEY)
            if row is None:
                sess.add(SystemSetting(key=_PORTFOLIO_CAPITAL_KEY, value=str(val), updated_at=datetime.now(UTC)))
            else:
                row.value = str(val)
                row.updated_at = datetime.now(UTC)
        return val

    async def upsert_position(
        self,
        raw_symbol: str,
        shares: int,
        avg_cost: float,
        stop_loss: float | None = None,
        target_price: float | None = None,
        theme: str = "",
        thesis: str = "",
    ) -> dict[str, Any]:
        """新增或更新单笔本地模拟持仓。"""
        if shares <= 0:
            raise ValueError("持仓股数必须为正整数")
        if avg_cost <= 0:
            raise ValueError("持仓成本价必须大于 0")

        sym_info = normalize_symbol(raw_symbol)
        symbol = sym_info.standard

        sec_name = ""
        sec_theme = theme.strip()
        async with self._db.session() as sess:
            sec = await sess.get(Security, symbol)
            if sec:
                sec_name = sec.name
                if not sec_theme and sec.industry:
                    sec_theme = sec.industry

        if not sec_name:
            try:
                quotes, _ = await self._router.fetch_spot_quotes([symbol])
                if quotes and quotes[0].name:
                    sec_name = quotes[0].name
            except Exception:  # noqa: BLE001
                pass
        sec_name = sec_name or symbol
        sec_theme = sec_theme or ("场内ETF" if sym_info.board == MarketBoard.ETF else "A股自选")
        today_str = datetime.now(CN_TZ).strftime("%Y-%m-%d")

        async with self._db.session() as sess:
            existing = await sess.scalar(
                select(PortfolioPosition).where(PortfolioPosition.symbol == symbol)
            )
            if existing is None:
                pos = PortfolioPosition(
                    symbol=symbol,
                    name=sec_name[:64],
                    theme=sec_theme[:64],
                    shares=int(shares),
                    avg_cost=round(float(avg_cost), 3),
                    stop_loss=round(float(stop_loss), 3) if stop_loss else None,
                    target_price=round(float(target_price), 3) if target_price else None,
                    thesis=thesis.strip()[:255],
                    opened_at=today_str,
                    updated_at=datetime.now(UTC),
                )
                sess.add(pos)
            else:
                existing.name = sec_name[:64]
                existing.theme = sec_theme[:64]
                existing.shares = int(shares)
                existing.avg_cost = round(float(avg_cost), 3)
                existing.stop_loss = round(float(stop_loss), 3) if stop_loss else None
                existing.target_price = round(float(target_price), 3) if target_price else None
                if thesis.strip():
                    existing.thesis = thesis.strip()[:255]
                existing.updated_at = datetime.now(UTC)

        return await self.get_portfolio_overview()

    async def delete_position(self, raw_symbol: str) -> dict[str, Any]:
        """移除指定本地模拟持仓记录。"""
        symbol = normalize_symbol(raw_symbol).standard
        async with self._db.session() as sess:
            await sess.execute(delete(PortfolioPosition).where(PortfolioPosition.symbol == symbol))
        return await self.get_portfolio_overview()

    async def get_portfolio_overview(
        self, sentiment_score: float | None = None, sentiment_stage: str = ""
    ) -> dict[str, Any]:
        """获取本地模拟持仓实时盈亏、行业暴露集中度与止损/情绪纪律体检（OPT-18）。"""
        total_capital = await self.get_total_capital()
        async with self._db.session() as sess:
            rows = (
                await sess.execute(select(PortfolioPosition).order_by(PortfolioPosition.id))
            ).scalars().all()

        syms = [r.symbol for r in rows]
        q_map: dict[str, QuoteSnapshot] = {}
        if syms:
            try:
                quotes, _ = await self._router.fetch_spot_quotes(syms)
                q_map = {q.symbol: q for q in quotes}
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"模拟持仓实时行情刷新回退成本价: {exc}")

        positions_out: list[dict[str, Any]] = []
        total_mv = 0.0
        total_cost = 0.0
        theme_mv_map: dict[str, float] = {}
        discipline_warnings: list[str] = []

        for r in rows:
            q = q_map.get(r.symbol)
            mkt_price = float(q.price) if (q and q.price > 0) else float(r.avg_cost)
            today_pct = float(q.pct_chg) if q else 0.0
            mv = round(r.shares * mkt_price, 2)
            cost_val = round(r.shares * r.avg_cost, 2)
            pnl = round(mv - cost_val, 2)
            pnl_pct = round((mkt_price / r.avg_cost - 1.0) * 100.0, 2) if r.avg_cost > 0 else 0.0
            weight_pct = round(mv / total_capital * 100.0, 2) if total_capital > 0 else 0.0

            stop_breached = bool(r.stop_loss is not None and mkt_price <= r.stop_loss)
            target_reached = bool(r.target_price is not None and mkt_price >= r.target_price)
            dist_stop_pct = (
                round((mkt_price - r.stop_loss) / mkt_price * 100.0, 2)
                if (r.stop_loss and mkt_price > 0)
                else None
            )

            if stop_breached:
                discipline_warnings.append(
                    f"硬止损纪律触发：{r.name}({r.symbol}) 最新价 {mkt_price:.2f} 已触及/跌破止损位 {r.stop_loss:.2f}"
                )
            elif dist_stop_pct is not None and 0 < dist_stop_pct <= 1.8:
                discipline_warnings.append(
                    f"临近止损警戒：{r.name}({r.symbol}) 距止损位仅余 {dist_stop_pct:.2f}%"
                )

            total_mv += mv
            total_cost += cost_val
            theme_key = r.theme or "未分类"
            theme_mv_map[theme_key] = theme_mv_map.get(theme_key, 0.0) + mv

            positions_out.append(
                {
                    "symbol": r.symbol,
                    "name": r.name,
                    "theme": theme_key,
                    "shares": r.shares,
                    "avg_cost": r.avg_cost,
                    "market_price": round(mkt_price, 3),
                    "today_pct_chg": round(today_pct, 2),
                    "market_value": mv,
                    "unrealized_pnl": pnl,
                    "unrealized_pnl_pct": pnl_pct,
                    "weight_pct": weight_pct,
                    "stop_loss": r.stop_loss,
                    "target_price": r.target_price,
                    "dist_to_stop_pct": dist_stop_pct,
                    "stop_breached": stop_breached,
                    "target_reached": target_reached,
                    "thesis": r.thesis,
                    "opened_at": r.opened_at,
                }
            )

        positions_out.sort(key=lambda x: x["market_value"], reverse=True)
        exposure_pct = round(total_mv / total_capital * 100.0, 2) if total_capital > 0 else 0.0
        cash_available = round(max(0.0, total_capital - total_mv), 2)
        total_pnl = round(total_mv - total_cost, 2)
        total_pnl_pct = round(total_pnl / total_capital * 100.0, 2) if total_capital > 0 else 0.0

        # 情绪周期仓位上限对齐检测
        if sentiment_score is not None:
            if sentiment_score < 30:
                regime_cap = 20.0
            elif sentiment_score < 45:
                regime_cap = 45.0
            elif sentiment_score < 68:
                regime_cap = 70.0
            else:
                regime_cap = 85.0
        else:
            regime_cap = 70.0

        if exposure_pct > regime_cap + 5.0:
            stage_label = sentiment_stage or "当前大盘情绪"
            discipline_warnings.append(
                f"逆周期重仓警示：实持仓位 {exposure_pct:.1f}% 超出【{stage_label}】建议风控上限（{regime_cap:.0f}%）"
            )

        theme_exposure = [
            {
                "theme": th,
                "market_value": round(mv, 2),
                "weight_pct": round(mv / total_capital * 100.0, 2) if total_capital > 0 else 0.0,
                "share_of_invested_pct": round(mv / total_mv * 100.0, 1) if total_mv > 0 else 0.0,
            }
            for th, mv in sorted(theme_mv_map.items(), key=lambda kv: kv[1], reverse=True)
        ]
        if theme_exposure and theme_exposure[0]["weight_pct"] >= 40.0:
            top_th = theme_exposure[0]
            discipline_warnings.append(
                f"板块集中度偏高：【{top_th['theme']}】单方向占总资金 {top_th['weight_pct']:.1f}%，需防范主线集体退潮相关性风险"
            )

        return {
            "total_capital": total_capital,
            "total_market_value": round(total_mv, 2),
            "cash_available": cash_available,
            "total_exposure_pct": exposure_pct,
            "regime_cap_pct": regime_cap,
            "total_unrealized_pnl": total_pnl,
            "total_return_on_capital_pct": total_pnl_pct,
            "position_count": len(positions_out),
            "positions": positions_out,
            "theme_exposure": theme_exposure,
            "discipline_warnings": discipline_warnings,
            "compliance_note": "本地隐私模拟持仓账本：仅用于仓位暴露核算与止损纪律跟踪，绝不连接任何实盘交易接口。",
        }
