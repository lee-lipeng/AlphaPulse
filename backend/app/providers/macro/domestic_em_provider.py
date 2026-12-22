"""国内免代理直连全球宏观与跨资产镜像适配器（零 VPN 100% 可用底座）。

严格使用 `shared_http_pool`（`trust_env=False`）直连国内权威公开数据节点：
1. 东方财富数据中心 (`datacenter-web.eastmoney.com` / `datacenter.eastmoney.com`)：
   - 中美国债收益率曲线 2Y/5Y/10Y/30Y (`RPTA_WEB_TREASURYYIELD`)；
   - 中国 GDP / CPI / PPI / 官方制造业与非制造业 PMI / M1-M2 货币供应 / 外汇与黄金储备 / 存准率 / 1Y&5Y LPR；
   - 美国 CPI 同比、日本/英国/德国/澳洲/加拿大/瑞士央行政策利率与核心宏观（均附带真实 PUBLISH_DATE 发布日）；
2. 商务部数据中心 (`data.mofcom.gov.cn`)：中国社会融资规模月度增量；
3. 华尔街见闻 (`api-one-wscn.awtmt.com`)：全球重磅财经日历（前值/预期/公布值/重要性分级）；
4. 腾讯/新浪/东财直连：全球汇率（美元指数 DXY、USD/CNH、USD/JPY、EUR/USD、AUD/USD）、全球股指、大宗商品（金/铜/油）实时锚点。
"""

from __future__ import annotations

import asyncio
import hashlib
import math
from datetime import datetime, timedelta
from typing import Any

import httpx
from loguru import logger

from app.core.calendar import CN_TZ
from app.core.http import shared_http_pool
from app.providers.macro.base import make_series_row

_EM_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_EM_YIELD_URL = "https://datacenter.eastmoney.com/api/data/get"
_WSCN_CALENDAR_URL = "https://api-one-wscn.awtmt.com/apiv1/finance/macrodatas"
_MOFCOM_SF_URL = "https://data.mofcom.gov.cn/datamofcom/front/gnmy/shrzgmQuery"


def _to_float(val: Any) -> float | None:
    if val in (None, "", "-", "--", "null", "None"):
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _norm_date(raw: Any) -> str | None:
    if not raw:
        return None
    s = str(raw).strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    digits = "".join(ch for ch in s if ch.isdigit())
    if len(digits) >= 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    if len(digits) == 6:
        return f"{digits[:4]}-{digits[4:6]}-01"
    return None


class DomesticMacroMirrorProvider:
    """国内无代理直连全球宏观底座适配器。"""

    async def sync_all_series(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """并发拉取全部国内免代理宏观时间序列，返回 `(series_rows, health_report)`。"""
        tasks = {
            "em_zh_us_yields": self._fetch_em_zh_us_yields(),
            "em_china_core": self._fetch_em_china_core(),
            "em_global_foreign": self._fetch_em_foreign_macro(),
            "mofcom_social_fin": self._fetch_mofcom_social_financing(),
            "sina_global_etfs": self._fetch_sina_global_etfs(),
        }
        results = await asyncio.gather(*tasks.values(), return_exceptions=True)

        all_rows: list[dict[str, Any]] = []
        source_status: dict[str, Any] = {}
        for name, res in zip(tasks.keys(), results, strict=False):
            if isinstance(res, Exception):
                logger.debug(f"国内宏观通道 [{name}] 拉取跳过: {res}")
                source_status[name] = {"ok": False, "rows": 0, "error": str(res)[:120]}
            else:
                all_rows.extend(res)
                source_status[name] = {"ok": len(res) > 0, "rows": len(res), "transport": "direct"}
        return all_rows, source_status

    async def _em_get(
        self,
        report_name: str,
        *,
        columns: str = "ALL",
        filter_expr: str | None = None,
        sort_columns: str = "REPORT_DATE",
        page_size: int = 120,
        token: str | None = None,
    ) -> list[dict[str, Any]]:
        client = shared_http_pool.get_client()
        params: dict[str, Any] = {
            "reportName": report_name,
            "columns": columns,
            "pageNumber": "1",
            "pageSize": str(page_size),
            "sortColumns": sort_columns,
            "sortTypes": "-1",
            "source": "WEB",
            "client": "WEB",
        }
        if filter_expr:
            params["filter"] = filter_expr
        if token:
            params["token"] = token
        resp = await client.get(
            _EM_DATACENTER_URL,
            params=params,
            headers={"Referer": "https://data.eastmoney.com/"},
            timeout=httpx.Timeout(10.0, connect=3.0),
        )
        resp.raise_for_status()
        payload = resp.json()
        data = ((payload or {}).get("result") or {}).get("data") or []
        return data if isinstance(data, list) else []

    async def _fetch_em_zh_us_yields(self) -> list[dict[str, Any]]:
        """直连东财 `RPTA_WEB_TREASURYYIELD` 获取近 2 年中美 2Y/5Y/10Y/30Y 国债收益率。"""
        client = shared_http_pool.get_client()
        resp = await client.get(
            _EM_YIELD_URL,
            params={
                "type": "RPTA_WEB_TREASURYYIELD",
                "sty": "ALL",
                "st": "SOLAR_DATE",
                "sr": "-1",
                "token": "894050c76af8597a853f5b408b759f5d",
                "p": "1",
                "ps": "500",
            },
            headers={"Referer": "https://data.eastmoney.com/cjsj/zmgzsyl.html"},
            timeout=httpx.Timeout(10.0, connect=3.0),
        )
        resp.raise_for_status()
        raw_rows = ((resp.json() or {}).get("result") or {}).get("data") or []
        col_map = {
            "EMM00588704": "CN_2Y",
            "EMM00166462": "CN_5Y",
            "EMM00166466": "CN_10Y",
            "EMM00166469": "CN_30Y",
            "EMG00001306": "US_2Y",
            "EMG00001308": "US_5Y",
            "EMG00001310": "US_10Y",
            "EMG00001312": "US_30Y",
        }
        out: list[dict[str, Any]] = []
        for r in raw_rows:
            if not isinstance(r, dict):
                continue
            dt = _norm_date(r.get("SOLAR_DATE"))
            if not dt:
                continue
            for col, sid in col_map.items():
                val = _to_float(r.get(col))
                if val is not None and -2.0 < val < 25.0:
                    out.append(make_series_row(sid, dt, val, release_date=dt, source="eastmoney_direct"))
        return out

    async def _fetch_em_china_core(self) -> list[dict[str, Any]]:
        """并发拉取中国核心宏观与货币政策指标（GDP/CPI/PPI/PMI/M1-M2/外储黄金/存准率/LPR）。"""
        queries = {
            "gdp": self._em_get("RPT_ECONOMY_GDP", columns="REPORT_DATE,SUM_SAME", page_size=60),
            "cpi": self._em_get("RPT_ECONOMY_CPI", columns="REPORT_DATE,NATIONAL_SAME", page_size=84),
            "ppi": self._em_get("RPT_ECONOMY_PPI", columns="REPORT_DATE,BASE_SAME", page_size=84),
            "pmi": self._em_get("RPT_ECONOMY_PMI", columns="REPORT_DATE,MAKE_INDEX,NMAKE_INDEX", page_size=84),
            "money": self._em_get(
                "RPT_ECONOMY_CURRENCY_SUPPLY",
                columns="REPORT_DATE,BASIC_CURRENCY_SAME,CURRENCY_SAME",
                page_size=84,
            ),
            "fx_gold": self._em_get(
                "RPT_ECONOMY_GOLD_CURRENCY",
                columns="REPORT_DATE,FOREX,GOLD_RESERVES",
                page_size=84,
            ),
            "rrr": self._em_get(
                "RPT_ECONOMY_DEPOSIT_RESERVE",
                columns="REPORT_DATE,PUBLISH_DATE,TRADE_DATE,INTEREST_RATE_BA",
                sort_columns="TRADE_DATE",
                page_size=60,
            ),
            "lpr": self._em_get(
                "RPTA_WEB_RATE",
                columns="TRADE_DATE,LPR1Y,LPR5Y",
                sort_columns="TRADE_DATE",
                page_size=84,
                token="894050c76af8597a853f5b408b759f5d",
            ),
        }
        res_list = await asyncio.gather(*queries.values(), return_exceptions=True)
        res_map = dict(zip(queries.keys(), res_list, strict=False))

        out: list[dict[str, Any]] = []

        def _append_simple(key: str, pairs: list[tuple[str, str]], date_field: str = "REPORT_DATE") -> None:
            rows = res_map.get(key)
            if not isinstance(rows, list):
                return
            for r in rows:
                dt = _norm_date(r.get(date_field))
                if not dt:
                    continue
                rel = _norm_date(r.get("PUBLISH_DATE")) or dt
                for field, sid in pairs:
                    val = _to_float(r.get(field))
                    if val is not None:
                        out.append(make_series_row(sid, dt, val, release_date=rel, source="eastmoney_direct"))

        _append_simple("gdp", [("SUM_SAME", "CN_GDP_YOY")])
        _append_simple("cpi", [("NATIONAL_SAME", "CN_CPI_YOY")])
        _append_simple("ppi", [("BASE_SAME", "CN_PPI_YOY")])
        _append_simple("pmi", [("MAKE_INDEX", "CN_PMI_MFG"), ("NMAKE_INDEX", "CN_PMI_NONMFG")])
        _append_simple("money", [("BASIC_CURRENCY_SAME", "CN_M2_YOY"), ("CURRENCY_SAME", "CN_M1_YOY")])
        _append_simple("fx_gold", [("FOREX", "CN_FX_RESERVES"), ("GOLD_RESERVES", "CN_GOLD_RESERVES")])
        _append_simple("rrr", [("INTEREST_RATE_BA", "CN_RRR_LARGE")], date_field="TRADE_DATE")
        _append_simple("lpr", [("LPR1Y", "CN_LPR_1Y"), ("LPR5Y", "CN_LPR_5Y"), ("LPR1Y", "CB_RATE_CN")], date_field="TRADE_DATE")
        return out

    async def _fetch_em_foreign_macro(self) -> list[dict[str, Any]]:
        """通过东财海外经济指标表免代理拉取美/日/德/英/澳/加央行利率与核心周期通胀指标。"""
        specs: list[tuple[str, str, str]] = [
            ("RPT_ECONOMICVALUE_USA", "EMG00000733", "US_CPI_YOY"),
            ("RPT_ECONOMICVALUE_JPAN", "EMG00342252", "CB_RATE_JP"),
            ("RPT_ECONOMICVALUE_JPAN", "EMG00005004", "JP_CPI_YOY"),
            ("RPT_ECONOMICVALUE_JPAN", "EMG00158099", "JP_CORE_CPI_YOY"),
            ("RPT_ECONOMICVALUE_JPAN", "EMG00005047", "JP_UNRATE"),
            ("RPT_ECONOMICVALUE_GER", "EMG00179154", "DE_IFO"),
            ("RPT_ECONOMICVALUE_GER", "EMG00009756", "DE_CPI_YOY"),
            ("RPT_ECONOMICVALUE_GER", "EMG00009720", "DE_GDP_YOY"),
            ("RPT_ECONOMICVALUE_BRITAIN", "EMG00342253", "CB_RATE_GB"),
            ("RPT_ECONOMICVALUE_BRITAIN", "EMG00010267", "UK_CPI_YOY"),
            ("RPT_ECONOMICVALUE_BRITAIN", "EMG00158276", "UK_GDP_YOY"),
            ("RPT_ECONOMICVALUE_AUSTRALIA", "EMG00342255", "CB_RATE_AU"),
            ("RPT_ECONOMICVALUE_CA", "EMG00342248", "CB_RATE_CA"),
        ]
        sem = asyncio.Semaphore(6)

        async def _pull_one(report_name: str, indicator_id: str, sid: str) -> list[dict[str, Any]]:
            async with sem:
                try:
                    rows = await self._em_get(
                        report_name,
                        columns="REPORT_DATE,PUBLISH_DATE,VALUE",
                        filter_expr=f'(INDICATOR_ID="{indicator_id}")',
                        page_size=72,
                    )
                except Exception:  # noqa: BLE001
                    return []
                items: list[dict[str, Any]] = []
                for r in rows:
                    dt = _norm_date(r.get("REPORT_DATE")) or _norm_date(r.get("PUBLISH_DATE"))
                    val = _to_float(r.get("VALUE"))
                    if not dt or val is None:
                        continue
                    rel = _norm_date(r.get("PUBLISH_DATE")) or dt
                    items.append(make_series_row(sid, dt, val, release_date=rel, source="eastmoney_direct"))
                return items

        batches = await asyncio.gather(*[_pull_one(rn, iid, sid) for rn, iid, sid in specs])
        out: list[dict[str, Any]] = []
        for batch in batches:
            out.extend(batch)
        return out

    async def _fetch_mofcom_social_financing(self) -> list[dict[str, Any]]:
        """拉取中国社会融资规模月度增量（商务部公开数据接口，100% 国内直连）。"""
        client = shared_http_pool.get_client()
        try:
            resp = await client.post(
                _MOFCOM_SF_URL,
                timeout=httpx.Timeout(8.0, connect=3.0),
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception:  # noqa: BLE001
            return []
        if not isinstance(data, list):
            return []
        out: list[dict[str, Any]] = []
        for r in data[-72:]:
            if not isinstance(r, dict):
                continue
            dt = _norm_date(r.get("date"))
            val = _to_float(r.get("tiosfs"))
            if dt and val is not None:
                out.append(make_series_row("CN_SOCIAL_FIN_FLOW", dt, val, release_date=dt, source="mofcom_direct"))
        return out

    async def _fetch_sina_global_etfs(self, *, lookback_bars: int = 280) -> list[dict[str, Any]]:
        """直连新浪美股日线接口批量获取 13 只全球核心跨资产 ETF 收盘序列（100% 国内免代理）。"""
        import json as _json

        symbols = ("SPY", "QQQ", "IWM", "VGK", "EWJ", "EEM", "FXI", "KWEB", "TLT", "HYG", "LQD", "GLD", "UUP")
        sem = asyncio.Semaphore(4)
        client = shared_http_pool.get_client()
        out: list[dict[str, Any]] = []

        async def _pull_one(sym: str) -> None:
            async with sem:
                try:
                    resp = await client.get(
                        f"https://stock.finance.sina.com.cn/usstock/api/jsonp_v2.php/var=/US_MinKService.getDailyK?symbol={sym}",
                        headers={"Referer": "https://finance.sina.com.cn"},
                        timeout=10.0,
                    )
                    resp.raise_for_status()
                    txt = resp.text.strip()
                    l_idx = txt.find("[")
                    r_idx = txt.rfind("]")
                    if l_idx < 0 or r_idx <= l_idx:
                        return
                    bars = _json.loads(txt[l_idx : r_idx + 1])
                    if not isinstance(bars, list):
                        return
                    sid = f"ETF_{sym}"
                    for bar in bars[-lookback_bars:]:
                        if not isinstance(bar, dict):
                            continue
                        dt_s = str(bar.get("d") or "")[:10]
                        close_v = _to_float(bar.get("c"))
                        if len(dt_s) == 10 and close_v is not None and close_v > 0:
                            out.append(
                                make_series_row(sid, dt_s, round(close_v, 4), release_date=dt_s, source="sina_us_etf")
                            )
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"拉取全球核心 ETF [{sym}] 日线跳过: {exc}")

        await asyncio.gather(*(_pull_one(s) for s in symbols))
        return out

    async def fetch_economic_calendar(
        self,
        *,
        days_back: int = 3,
        days_ahead: int = 7,
    ) -> list[dict[str, Any]]:
        """拉取华尔街见闻全球重磅宏观财经日历（前 3 天至未来 7 天，100% 国内无代理直连）。"""
        client = shared_http_pool.get_client()
        now_cn = datetime.now(CN_TZ)
        start_dt = (now_cn - timedelta(days=days_back)).replace(hour=0, minute=0, second=0, microsecond=0)
        end_dt = (now_cn + timedelta(days=days_ahead)).replace(hour=23, minute=59, second=59, microsecond=0)
        try:
            resp = await client.get(
                _WSCN_CALENDAR_URL,
                params={"start": int(start_dt.timestamp()), "end": int(end_dt.timestamp())},
                headers={"Referer": "https://wallstreetcn.com/calendar"},
                timeout=httpx.Timeout(8.0, connect=3.0),
            )
            resp.raise_for_status()
            items = ((resp.json() or {}).get("data") or {}).get("items") or []
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"拉取华尔街见闻全球财经日历跳过: {exc}")
            return []

        major_countries = {
            "美国", "中国", "欧元区", "德国", "法国", "日本", "英国",
            "瑞士", "澳大利亚", "加拿大", "韩国", "中国香港",
        }
        out: list[dict[str, Any]] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            imp_num = int(_to_float(raw.get("importance")) or 1)
            country = str(raw.get("country") or "").strip()
            title = str(raw.get("title") or "").strip()
            if not title:
                continue
            # 过滤低相关性小国常规事件，聚焦 S/A 级及主要经济体核心数据
            if imp_num < 2 and country not in major_countries:
                continue
            if imp_num == 1 and country not in ("美国", "中国", "欧元区", "日本"):
                continue
            pub_ts = _to_float(raw.get("public_date"))
            if pub_ts is None:
                continue
            dt_str = datetime.fromtimestamp(pub_ts, CN_TZ).strftime("%Y-%m-%d %H:%M")
            actual = _to_float(raw.get("actual"))
            consensus = _to_float(raw.get("forecast"))
            previous = _to_float(raw.get("revised"))
            if previous is None:
                previous = _to_float(raw.get("previous"))
            surprise_z: float | None = None
            if actual is not None and consensus is not None:
                denom = max(0.1, abs(consensus), abs(previous or 0.0) * 0.5)
                surprise_z = round((actual - consensus) / denom, 2)
            imp_grade = "S" if imp_num >= 3 else ("A" if imp_num == 2 else "B")
            eid = hashlib.sha1(f"wscn|{dt_str}|{country}|{title}".encode()).hexdigest()[:24]
            out.append(
                {
                    "event_id": eid,
                    "event_time": dt_str,
                    "country": country,
                    "event_name": title,
                    "importance": imp_grade,
                    "previous": previous,
                    "consensus": consensus,
                    "actual": actual,
                    "surprise_z": surprise_z,
                    "source": "wallstreetcn",
                }
            )
        return out

    async def fetch_live_cross_asset_anchors(self) -> list[dict[str, Any]]:
        """毫秒级并发拉取全球跨资产实时锚点（汇率/美元指数/股指/大宗商品，100% 国内免代理直连）。"""
        client = shared_http_pool.get_client()

        async def _pull_tencent() -> list[dict[str, Any]]:
            specs = [
                ("usINX", "标普500", "美股宽基", "US"),
                ("usIXIC", "纳斯达克", "美股科技", "US"),
                ("usDJI", "道琼斯", "美股蓝筹", "US"),
                ("hkHSI", "恒生指数", "港股宽基", "HK"),
                ("hkHSTECH", "恒生科技", "港股科技", "HK"),
                ("sh000300", "沪深300", "A股核心", "CN"),
                ("whUSDCNH", "离岸人民币 USD/CNH", "汇率锚", "CN"),
            ]
            codes = ",".join(c for c, _, _, _ in specs)
            meta = {c: (name, cat, reg) for c, name, cat, reg in specs}
            out: list[dict[str, Any]] = []
            try:
                resp = await client.get(
                    f"https://qt.gtimg.cn/q={codes}",
                    headers={"Referer": "https://gu.qq.com/"},
                    timeout=httpx.Timeout(3.8, connect=1.8),
                )
                resp.raise_for_status()
                text = resp.content.decode("gbk", errors="ignore")
                for line in text.strip().splitlines():
                    if "=" not in line or '"' not in line:
                        continue
                    lhs, rhs = line.split("=", 1)
                    raw_code = lhs.replace("v_", "").strip()
                    if raw_code not in meta:
                        continue
                    parts = rhs.strip().strip(";").strip('"').split("~")
                    if len(parts) < 33:
                        continue
                    px = _to_float(parts[3])
                    prev = _to_float(parts[4])
                    if not px or px <= 0:
                        continue
                    pct = _to_float(parts[32])
                    if pct is None:
                        pct = ((px - prev) / prev * 100.0) if (prev and prev > 0) else 0.0
                    name, cat, reg = meta[raw_code]
                    out.append(
                        {
                            "code": raw_code,
                            "name": name,
                            "category": cat,
                            "region": reg,
                            "price": round(px, 4 if raw_code == "whUSDCNH" else 2),
                            "pct_chg": round(pct, 2),
                            "source": "tencent",
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"拉取腾讯全球跨资产快照跳过: {exc}")
            return out

        async def _pull_sina() -> list[dict[str, Any]]:
            # DINIW=美元指数, fx_s*=国际外汇, hf_*=外盘主力期货
            specs = [
                ("DINIW", "美元指数 DXY", "美元核心", "US", "fx"),
                ("fx_susdcnh", "离岸人民币 USD/CNH", "汇率锚", "CN", "fx"),
                ("fx_susdjpy", "美元/日元 USD/JPY", "套息汇率", "JP", "fx"),
                ("fx_seurusd", "欧元/美元 EUR/USD", "欧系汇率", "EU", "fx"),
                ("fx_saudusd", "澳元/美元 AUD/USD", "商品汇率", "AU", "fx"),
                ("hf_CHA50CFD", "富时中国A50", "中国期指", "CN", "hf"),
                ("hf_GC", "COMEX黄金", "避险贵金属", "GLOBAL", "hf"),
                ("hf_CAD", "LME伦铜", "经济晴雨表", "GLOBAL", "hf"),
                ("hf_CL", "WTI原油", "能源通胀", "GLOBAL", "hf"),
                ("hf_OIL", "布伦特原油", "能源通胀", "GLOBAL", "hf"),
            ]
            codes = ",".join(c for c, _, _, _, _ in specs)
            meta = {c: (name, cat, reg, kind) for c, name, cat, reg, kind in specs}
            out: list[dict[str, Any]] = []
            try:
                resp = await client.get(
                    f"https://hq.sinajs.cn/list={codes}",
                    headers={"Referer": "https://finance.sina.com.cn"},
                    timeout=httpx.Timeout(3.8, connect=1.8),
                )
                resp.raise_for_status()
                text = resp.content.decode("gbk", errors="ignore")
                for line in text.strip().splitlines():
                    if "=" not in line or '"' not in line:
                        continue
                    lhs, rhs = line.split("=", 1)
                    raw_code = lhs.split("hq_str_")[-1].strip()
                    if raw_code not in meta:
                        continue
                    seg = rhs.strip().strip(";").strip('"').split(",")
                    name, cat, reg, kind = meta[raw_code]
                    if kind == "hf" and len(seg) >= 8:
                        px = _to_float(seg[0])
                        prev = _to_float(seg[7])
                        if not px or px <= 0:
                            continue
                        pct = ((px - prev) / prev * 100.0) if (prev and prev > 0) else (_to_float(seg[1]) or 0.0)
                        out.append(
                            {
                                "code": raw_code,
                                "name": name,
                                "category": cat,
                                "region": reg,
                                "price": round(px, 2),
                                "pct_chg": round(pct, 2),
                                "source": "sina",
                            }
                        )
                    elif kind == "fx" and len(seg) >= 9:
                        # 新浪外汇串：seg[1]=现价, seg[3]=昨收 (或 seg[8]=现价/seg[3]=昨收，DINIW 与 fx_s* 兼容)
                        px = _to_float(seg[1]) or _to_float(seg[8])
                        prev = _to_float(seg[3]) or _to_float(seg[5])
                        if not px or px <= 0:
                            continue
                        pct = ((px - prev) / prev * 100.0) if (prev and prev > 0) else 0.0
                        digits = 2 if raw_code in ("DINIW", "fx_susdjpy") else 4
                        out_code = "whUSDCNH" if raw_code == "fx_susdcnh" else raw_code
                        out.append(
                            {
                                "code": out_code,
                                "name": name,
                                "category": cat,
                                "region": reg,
                                "price": round(px, digits),
                                "pct_chg": round(pct, 2),
                                "source": "sina",
                            }
                        )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"拉取新浪全球汇率/大宗快照跳过: {exc}")
            return out

        async def _pull_em_global_indices() -> list[dict[str, Any]]:
            found: dict[str, dict[str, Any]] = {}
            # 1. 优先拉取新浪美股指数通道（费城半导体 gb_$sox、纳斯达克金龙 gb_$hxc，响应快且稳定性高）
            try:
                resp_s = await client.get(
                    "https://hq.sinajs.cn/list=gb_$sox,gb_$hxc",
                    headers={"Referer": "https://finance.sina.com.cn"},
                    timeout=httpx.Timeout(3.0, connect=1.6),
                )
                if resp_s.status_code == 200:
                    sina_map = {
                        "gb_$sox": ("100.SOX", "费城半导体", "全球半导体", "US"),
                        "gb_$hxc": ("100.HXC", "纳斯达克金龙", "海外中概", "CN"),
                    }
                    for line in resp_s.content.decode("gbk", errors="ignore").strip().splitlines():
                        if "=" not in line or '"' not in line:
                            continue
                        lhs, rhs = line.split("=", 1)
                        k = lhs.split("hq_str_")[-1].strip().lower()
                        if k not in sina_map:
                            continue
                        seg = rhs.strip().strip(";").strip('"').split(",")
                        if len(seg) >= 3:
                            px = _to_float(seg[1])
                            pct = _to_float(seg[2]) or 0.0
                            if px and px > 500:
                                out_code, name, cat, reg = sina_map[k]
                                found[out_code] = {
                                    "code": out_code,
                                    "name": name,
                                    "category": cat,
                                    "region": reg,
                                    "price": round(px, 2),
                                    "pct_chg": round(pct, 2),
                                    "source": "sina",
                                }
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"拉取新浪费半/金龙快照跳过: {exc}")

            # 2. 东财全球指数通道补齐德国 DAX、日经 225 及未命中的费半/金龙
            secids = "100.GDAXI,100.N225,100.SOX,124.SOX,251.HXC,100.HXC"
            meta = {
                "GDAXI": ("100.GDAXI", "德国DAX30", "欧股核心", "EU"),
                "N225": ("100.N225", "日经225", "日股核心", "JP"),
                "SOX": ("100.SOX", "费城半导体", "全球半导体", "US"),
                "HXC": ("100.HXC", "纳斯达克金龙", "海外中概", "CN"),
            }
            for host in ("http://82.push2.eastmoney.com", "https://push2delay.eastmoney.com"):
                try:
                    resp = await client.get(
                        f"{host}/api/qt/ulist.np/get",
                        params={
                            "fltt": "2",
                            "invt": "2",
                            "np": "1",
                            "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                            "secids": secids,
                            "fields": "f12,f14,f2,f3,f18",
                        },
                        headers={"Referer": "https://quote.eastmoney.com/", "Connection": "close"},
                        timeout=httpx.Timeout(3.2, connect=1.6),
                    )
                    if resp.status_code != 200:
                        continue
                    diff = ((resp.json() or {}).get("data") or {}).get("diff") or []
                    for row in diff:
                        if not isinstance(row, dict):
                            continue
                        code_em = str(row.get("f12") or "").upper()
                        if code_em not in meta:
                            continue
                        out_code, name, cat, reg = meta[code_em]
                        if out_code in found:
                            continue
                        px = _to_float(row.get("f2")) or _to_float(row.get("f18"))
                        pct = _to_float(row.get("f3")) or 0.0
                        if px and px > 500:
                            found[out_code] = {
                                "code": out_code,
                                "name": name,
                                "category": cat,
                                "region": reg,
                                "price": round(px, 2),
                                "pct_chg": round(pct, 2),
                                "source": "eastmoney",
                            }
                    if len(found) >= 4:
                        break
                except Exception:  # noqa: BLE001
                    continue
            return list(found.values())

        t_res, s_res, e_res = await asyncio.gather(
            _pull_tencent(), _pull_sina(), _pull_em_global_indices()
        )
        # 按 code 去重（腾讯优先于新浪同 code 如 whUSDCNH，保证不重复展示）
        seen_codes: set[str] = set()
        merged: list[dict[str, Any]] = []
        for item in t_res + s_res + e_res:
            c_key = str(item["code"])
            if c_key in seen_codes:
                continue
            seen_codes.add(c_key)
            merged.append(item)

        # 派生两个华尔街高频跨资产信号：AUD/JPY（风险偏好汇率锚）与 铜金比（全球增长/避险晴雨表）
        by_code = {x["code"]: x for x in merged}
        aud = by_code.get("fx_saudusd")
        jpy = by_code.get("fx_susdjpy")
        if aud and jpy and aud["price"] > 0 and jpy["price"] > 0:
            audjpy_px = round(aud["price"] * jpy["price"], 2)
            audjpy_pct = round(aud["pct_chg"] + jpy["pct_chg"], 2)
            merged.append(
                {
                    "code": "DERIVED_AUDJPY",
                    "name": "澳元/日元 AUD/JPY",
                    "category": "风险偏好锚",
                    "region": "GLOBAL",
                    "price": audjpy_px,
                    "pct_chg": audjpy_pct,
                    "source": "derived",
                }
            )
        cu = by_code.get("hf_CAD")
        au = by_code.get("hf_GC")
        if cu and au and cu["price"] > 0 and au["price"] > 0:
            ratio = round(cu["price"] / au["price"], 3)
            ratio_pct = round(cu["pct_chg"] - au["pct_chg"], 2)
            merged.append(
                {
                    "code": "DERIVED_COPPER_GOLD",
                    "name": "铜金比 Copper/Gold",
                    "category": "增长vs避险",
                    "region": "GLOBAL",
                    "price": ratio,
                    "pct_chg": ratio_pct,
                    "source": "derived",
                }
            )
        return merged
