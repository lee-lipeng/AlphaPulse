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
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
from loguru import logger
from sqlalchemy import delete, desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.config_center import RuntimeConfigCenter, runtime_config_center
from app.core.http import shared_http_pool
from app.core.symbol import normalize_symbol
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import CorporateAnnouncement

from .risk_radar_common import _GREEN_POSITIVE_KEYWORDS as _GREEN_POSITIVE_KEYWORDS
from .risk_radar_common import _HTML_RE as _HTML_RE
from .risk_radar_common import _ORG_MAP_TTL_SEC as _ORG_MAP_TTL_SEC
from .risk_radar_common import _PORTFOLIO_CAPITAL_KEY as _PORTFOLIO_CAPITAL_KEY
from .risk_radar_common import _RED_KEYWORDS as _RED_KEYWORDS
from .risk_radar_common import _SAFE_NEGATIONS as _SAFE_NEGATIONS
from .risk_radar_common import _YELLOW_KEYWORDS as _YELLOW_KEYWORDS
from .risk_radar_common import CNINFO_QUERY_URL as CNINFO_QUERY_URL
from .risk_radar_common import CNINFO_STATIC_BASE as CNINFO_STATIC_BASE
from .risk_radar_common import CNINFO_STOCK_LIST_URL as CNINFO_STOCK_LIST_URL
from .risk_radar_common import DEFAULT_PORTFOLIO_CAPITAL as DEFAULT_PORTFOLIO_CAPITAL
from .risk_radar_common import EASTMONEY_NOTICE_URL as EASTMONEY_NOTICE_URL
from .risk_radar_common import classify_announcement_title as classify_announcement_title
from .risk_radar_common import evaluate_structural_risk_flags as evaluate_structural_risk_flags
from .risk_radar_scan import RiskRadarEngineScanMixin


class RiskRadarEngine(
    RiskRadarEngineScanMixin,
):
    """上市公司公告排雷雷达、以损定仓测算与本地模拟组合风控引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        db: DatabaseManager,
        cache: MemoryTTLCache,
        runtime_config: RuntimeConfigCenter | None = None,
    ) -> None:
        self._runtime_config = runtime_config or runtime_config_center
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
        def _read_cached_org_map() -> dict[str, str] | None:
            if map_path.exists() and (now_ts - map_path.stat().st_mtime) < _ORG_MAP_TTL_SEC:
                loaded = json.loads(map_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded:
                    return {str(k): str(v) for k, v in loaded.items() if k and v}
            return None

        try:
            cached_map = await asyncio.to_thread(_read_cached_org_map)
            if cached_map:
                self._org_map = cached_map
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
                def _write_cached_org_map(data_map: dict[str, str]) -> None:
                    map_path.parent.mkdir(parents=True, exist_ok=True)
                    map_path.write_text(json.dumps(data_map, ensure_ascii=False), encoding="utf-8")

                try:
                    await asyncio.to_thread(_write_cached_org_map, parsed)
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
                timeout=httpx.Timeout(2.2, connect=1.1),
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
        """拉取指定 A 股标的近期正式公告（单飞保护：扶摇官方 → 东财直连 → 巨潮兜底 → 本地缓存）。"""
        sym_info = normalize_symbol(raw_symbol)
        symbol = sym_info.standard
        if sym_info.is_index:
            return [], "not_applicable"

        cache_key = f"risk:cninfo_v2:{symbol}:{limit}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached, "live"

        return await self._cache.singleflight(
            f"sf:{cache_key}",
            lambda: self._fetch_announcements_unlocked(sym_info, cache_key, limit),
        )

    async def _fetch_announcements_unlocked(
        self, sym_info: Any, cache_key: str, limit: int
    ) -> tuple[list[dict[str, Any]], str]:
        symbol = sym_info.standard
        code = sym_info.code
        column = (
            "sse"
            if sym_info.exchange.value == "SH"
            else ("third" if sym_info.exchange.value == "BJ" else "szse")
        )
        fetched_rows: list[dict[str, Any]] = []
        live_ok = False

        # 1. 优先同花顺扶摇高速官方公告（~150ms，附带 seq 供结构化解读；1.6s 快速超时防慢阻塞）
        fuyao_prov = self._router.get_provider("fuyao")
        if (
            fuyao_prov is not None
            and fuyao_prov.is_available()
            and hasattr(fuyao_prov, "fetch_stock_notices")
        ):
            try:
                notice_data = await asyncio.wait_for(
                    fuyao_prov.fetch_stock_notices(symbol, limit=max(20, limit)),
                    timeout=1.6,
                )
                n_items = (notice_data.get("items") or []) if isinstance(notice_data, dict) else []
                if n_items:
                    live_ok = True
                    for item in n_items:
                        if not isinstance(item, dict):
                            continue
                        raw_title = _HTML_RE.sub("", str(item.get("title") or "")).strip()
                        if not raw_title:
                            continue
                        seq_str = str(item.get("seq") or "").strip()
                        ann_id = (
                            f"fuyao_{seq_str}"
                            if seq_str
                            else hashlib.sha1(f"{symbol}|{raw_title}".encode()).hexdigest()[:24]
                        )
                        pub_date = str(item.get("date") or "").strip()[:10] or datetime.now(CN_TZ).strftime("%Y-%m-%d")
                        cat, r_level = classify_announcement_title(raw_title)
                        fetched_rows.append(
                            {
                                "ann_id": ann_id,
                                "notice_seq": seq_str or None,
                                "symbol": symbol,
                                "name": "",
                                "title": raw_title,
                                "category": cat,
                                "risk_level": r_level,
                                "publish_date": pub_date,
                                "url": str(item.get("pc_url") or ""),
                            }
                        )
                        if len(fetched_rows) >= limit:
                            break
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"扶摇官方公告拉取回落东财/巨潮 [{symbol}]: {exc}")

        # 2. 次选东财 np-anotice-stock 免密公告接口（实测 ~250ms、免 push2 限流、无需 orgId 冷启动）
        if not fetched_rows:
            em_rows = await self._fetch_eastmoney_announcements(symbol, code, limit)
            if em_rows:
                fetched_rows = em_rows
                live_ok = True

        # 3. 仅当扶摇与东财均空且巨潮近期未报 5xx 时再查巨潮全文检索接口
        cninfo_cool_until = float(getattr(self, "_cninfo_fail_until", 0.0))
        if not fetched_rows and time.monotonic() >= cninfo_cool_until:
            org_map = await self._ensure_cninfo_org_map()
            org_id = org_map.get(code, "")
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
                        timeout=httpx.Timeout(2.2, connect=1.2),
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
                    self._cninfo_fail_until = time.monotonic() + 300.0
                    logger.debug(f"巨潮资讯公告兜底跳过（冷却 5 分钟）[{symbol}]: {exc}")

        if fetched_rows:
            fetched_rows.sort(key=lambda x: x["publish_date"], reverse=True)
            try:
                async with self._db.session() as sess:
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
            ttl = 600.0 if trading_calendar.is_market_live() else 3600.0
            await self._cache.set(cache_key, fetched_rows, ttl_seconds=ttl, stale_ttl_seconds=86400.0)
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
        """并发免密拉取东财公开数据中心的解禁日历、股权质押、商誉占比与财报预约日期（12小时 SWR 单飞缓存）。"""
        cache_key = f"risk:structural:{symbol}"
        return await self._cache.get_or_swr(
            cache_key,
            lambda: self._fetch_structural_risk_profile_core(symbol),
            ttl_seconds=43200.0,
            stale_ttl_seconds=86400.0,
        )

    async def _fetch_structural_risk_profile_core(self, symbol: str) -> dict[str, Any]:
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
                    timeout=httpx.Timeout(2.0, connect=1.0),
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
        return profile

    async def _get_fuyao_abnormal_monitor_map(self) -> dict[str, dict[str, Any]]:
        """拉取并缓存同花顺扶摇交易所官方严重异动/重点监控名单（SWR 单飞保护）。"""
        fuyao_prov = self._router.get_provider("fuyao")
        if (
            fuyao_prov is None
            or not fuyao_prov.is_available()
            or not hasattr(fuyao_prov, "fetch_abnormal_monitor_list")
        ):
            return {}
        ttl = 300.0 if trading_calendar.is_market_live() else 1800.0
        return await self._cache.get_or_swr(
            "risk:fuyao_abnormal_monitors",
            lambda: self._fetch_fuyao_abnormal_monitor_core(fuyao_prov),
            ttl_seconds=ttl,
            stale_ttl_seconds=7200.0,
        )

    async def _fetch_fuyao_abnormal_monitor_core(
        self, fuyao_prov: Any
    ) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        try:
            p1 = await asyncio.wait_for(
                fuyao_prov.fetch_abnormal_monitor_list(state="current", page=1, size=30),
                timeout=1.8,
            )
            raw_items = list((p1.get("item") or []) if isinstance(p1, dict) else [])
            if isinstance(p1, dict) and (p1.get("pagination") or {}).get("has_next"):
                try:
                    p2 = await asyncio.wait_for(
                        fuyao_prov.fetch_abnormal_monitor_list(state="current", page=2, size=30),
                        timeout=1.5,
                    )
                    raw_items.extend((p2.get("item") or []) if isinstance(p2, dict) else [])
                except Exception:  # noqa: BLE001
                    pass
            for it in raw_items:
                if not isinstance(it, dict):
                    continue
                raw_code = str(it.get("thscode") or "").strip().upper()
                if not raw_code:
                    continue
                try:
                    sym = normalize_symbol(raw_code).standard
                except ValueError:
                    continue
                s_ms = it.get("start_date_ms")
                e_ms = it.get("end_date_ms")
                s_str = (
                    datetime.fromtimestamp(float(s_ms) / 1000.0, tz=CN_TZ).strftime("%Y-%m-%d")
                    if s_ms
                    else ""
                )
                e_str = (
                    datetime.fromtimestamp(float(e_ms) / 1000.0, tz=CN_TZ).strftime("%Y-%m-%d")
                    if e_ms
                    else "持续中"
                )
                m_type = int(it.get("monitor_type") or 0)
                out[sym] = {
                    "symbol": sym,
                    "name": str(it.get("name") or "").strip(),
                    "monitor_type": m_type,
                    "monitor_label": str(it.get("monitor_label") or ("严重异动" if m_type in (1, 2) else "重点监控")),
                    "is_severe": m_type in (1, 2),
                    "start_date": s_str,
                    "end_date": e_str,
                }
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"扶摇官方异动监控名单获取跳过: {exc}")
        return out
