"""A 股每日股票期权、中金所机构多空单与个股衍生品联合分析引擎。

核心设计原则（100% 零付费公开数据源，透明制度口径）：
1. 明确披露市场制度边界：中国大陆 A 股目前尚未推出单只普通股票的场内期权（个股期权仅存在券商柜台私下报价的
   OTC 场外期权，无公开逐日机构多空明细）；交易所官方「股票期权」为 9 大宽基 ETF 期权，叠加中金所 3 大股指期权
   （HO/IO/MO）与 4 大股指期货（IH/IF/IC/IM）。
2. 全市场衍生品与机构多空双层架构：
   - 交易所官方日度统计：直连上交所 (`query.sse.com.cn`) 与深交所 (`investor.szse.cn`) 全部 9 大 ETF 股票期权
     每日认购/认沽成交量、未平仓量 (OI)、成交量 PCR、持仓量 PCR 与总成交额，持久化写入 DuckDB；
   - 中金所每日机构多空单：直连中金所官网 `ccpm` 每日会员成交及持仓排名 CSV（全覆盖 IF/IH/IC/IM/IO/MO/HO），
     跨合约聚合前 20 机构及中信/国泰/海通/东证/华泰等头部机构每日多单、空单、净多空单与日增减变动；
   - ETF 期权经营机构龙虎榜：直连东方财富 `RPT_IF_BILLBOARD_TD` 获取券商/期货机构每日认购/认沽持仓与交易排名；
   - 实时/收盘期权链与量化建模：直连新浪财经 `hq.sinajs.cn` 获取 9 大 ETF 期权 T 型报价 + 完整 Greeks/IV，
     本地精准计算 Max Pain（最大痛点）、Call 阻力墙、Put 支撑墙、IV Skew 偏度、估算净 Gamma 敞口 (Net GEX) 及异动合约；
   - 波动率恐慌指数：接入 optbbs QVIX 获取 9 大期权波动率历史序列与近 1 年分位；
3. 个股级「每日机构/两融多空单 + 锚定股票期权与期指机构」深度融合分析：
   - 拉取任意 A 股个股每日融资融券多空明细（杠杆多单融资净买入 vs 合规空单融券净卖出）+ 近 60 日机构龙虎榜净买卖
     + 本地数据湖主力资金流，结合自动匹配的锚定宽基股票期权（或自身 ETF 期权）与中金所机构多空变动及 20/60 日滚动 Beta，
     给出 0-100 综合多空共振/背离评分与实战风控提示。
"""
from __future__ import annotations

import asyncio
import csv
import io
import re
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx
from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.lazy_import import lazy_module
from app.operations.scope import observing

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
from app.core.http import create_direct_async_client
from app.engines.market_sync import MarketSyncService
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.lake import MarketDataLake

from .options_derivatives_chains import OptionsDerivativesEngineChainsMixin
from .options_derivatives_common import _BROKER_SUFFIX_RE as _BROKER_SUFFIX_RE
from .options_derivatives_common import _CODE_TO_UNDERLYING as _CODE_TO_UNDERLYING
from .options_derivatives_common import _CON_OP_RE as _CON_OP_RE
from .options_derivatives_common import _HQ_LINE_RE as _HQ_LINE_RE
from .options_derivatives_common import A_SHARE_OPTION_DISCLOSURE as A_SHARE_OPTION_DISCLOSURE
from .options_derivatives_common import CFFEX_PRODUCTS as CFFEX_PRODUCTS
from .options_derivatives_common import ETF_OPTION_UNDERLYINGS as ETF_OPTION_UNDERLYINGS
from .options_derivatives_common import KEY_INSTITUTIONS as KEY_INSTITUTIONS
from .options_derivatives_common import _bs_price as _bs_price
from .options_derivatives_common import _default_expiry_months as _default_expiry_months
from .options_derivatives_common import _norm_cdf as _norm_cdf
from .options_derivatives_common import _norm_pdf as _norm_pdf
from .options_derivatives_common import _standard_option_underlying as _standard_option_underlying
from .options_derivatives_common import _to_float as _to_float
from .options_derivatives_common import _to_opt_float as _to_opt_float
from .options_derivatives_common import analyze_option_chain as analyze_option_chain
from .options_derivatives_common import classify_capital_profile as classify_capital_profile
from .options_derivatives_common import compute_bs_iv_and_greeks as compute_bs_iv_and_greeks
from .options_derivatives_common import compute_max_pain as compute_max_pain
from .options_derivatives_common import compute_rolling_beta_corr as compute_rolling_beta_corr
from .options_derivatives_common import (
    evaluate_stock_derivatives_fusion as evaluate_stock_derivatives_fusion,
)
from .options_derivatives_common import map_stock_to_derivatives as map_stock_to_derivatives
from .options_derivatives_common import normalize_broker_name as normalize_broker_name
from .options_derivatives_common import parse_cffex_ccpm_csv as parse_cffex_ccpm_csv
from .options_derivatives_common import parse_em_option_lhb as parse_em_option_lhb
from .options_derivatives_common import parse_sina_option_quotes as parse_sina_option_quotes
from .options_derivatives_common import parse_sse_daily_stats as parse_sse_daily_stats
from .options_derivatives_common import parse_szse_daily_stats as parse_szse_daily_stats
from .options_derivatives_fusion import OptionsDerivativesEngineFusionMixin


class OptionsDerivativesEngine(
    OptionsDerivativesEngineChainsMixin,
    OptionsDerivativesEngineFusionMixin,
):
    """每日股票期权、中金所机构多空单与个股衍生品联合分析引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        cache: MemoryTTLCache,
        market_sync: MarketSyncService | None = None,
    ) -> None:
        self._router = router
        self._lake = lake
        self._cache = cache
        self._market_sync = market_sync
        self._sync_lock = asyncio.Lock()
        self._bg_hydration_tasks: set[asyncio.Task[Any]] = set()
        self._bg_hydration_running: set[str] = set()
        self._client = create_direct_async_client(
            timeout_sec=8.0,
            connect_timeout_sec=3.0,
            max_connections=32,
            max_keepalive_connections=8,
        )

    async def close(self) -> None:
        """关闭底层 HTTP 连接池。"""
        tasks = tuple(self._bg_hydration_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self._client.aclose()

    # -------------------------------------------------------------------------
    # 底层官方/公开数据抓取（并发 + 超时安全降级）
    # -------------------------------------------------------------------------
    def _recent_trading_days(self, count: int, end_date: date | None = None) -> list[date]:
        """按收盘日期倒排，盘中回补一天时也应取到最近已收盘的日统计。"""
        cursor = end_date or trading_calendar.latest_completed_trading_day()
        days: list[date] = []
        guard = 0
        while len(days) < count and guard < count * 4 + 20:
            if trading_calendar.is_trading_day(cursor):
                days.append(cursor)
            cursor -= timedelta(days=1)
            guard += 1
        return days

    async def _fetch_sse_stats_for_date(self, trade_date: date) -> list[dict[str, Any]]:
        url = "https://query.sse.com.cn/commonQuery.do"
        params = {
            "isPagination": "false",
            "sqlId": "COMMON_SSE_ZQPZ_YSP_QQ_SJTJ_MRTJ_CX",
            "tradeDate": trade_date.strftime("%Y%m%d"),
        }
        try:
            resp = await self._client.get(
                url,
                params=params,
                headers={"Referer": "https://www.sse.com.cn/"},
                timeout=6.5,
            )
            if resp.status_code != 200:
                return []
            payload = resp.json()
            rows = payload.get("result") or []
            return parse_sse_daily_stats(rows, trade_date)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"上交所期权日度统计抓取失败 [{trade_date}]: {exc}")
            return []

    async def _fetch_szse_stats_for_date(self, trade_date: date) -> list[dict[str, Any]]:
        url = "https://investor.szse.cn/api/report/ShowReport/data"
        params = {
            "SHOWTYPE": "JSON",
            "CATALOGID": "ysprdzb",
            "TABKEY": "tab1",
            "txtQueryDate": trade_date.isoformat(),
        }
        try:
            resp = await self._client.get(
                url,
                params=params,
                headers={"Referer": "https://investor.szse.cn/"},
                timeout=6.5,
            )
            if resp.status_code != 200:
                return []
            payload = resp.json()
            rows = (payload[0].get("data") or []) if isinstance(payload, list) and payload else []
            return parse_szse_daily_stats(rows, trade_date)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"深交所期权日度统计抓取失败 [{trade_date}]: {exc}")
            return []

    async def _fetch_cffex_ccpm_for_date(
        self, product: str, trade_date: date
    ) -> tuple[list[dict[str, Any]], list[str]]:
        prod = product.strip().upper()
        url = (
            f"http://www.cffex.com.cn/sj/ccpm/"
            f"{trade_date.strftime('%Y%m')}/{trade_date.strftime('%d')}/{prod}_1.csv"
        )
        try:
            resp = await self._client.get(
                url,
                headers={"Referer": "http://www.cffex.com.cn/ccpm/"},
                timeout=6.5,
            )
            if resp.status_code != 200:
                return [], []
            return parse_cffex_ccpm_csv(resp.content, prod, trade_date)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"中金所 {prod} 机构持仓抓取失败 [{trade_date}]: {exc}")
            return [], []

    async def _fetch_em_option_lhb(
        self,
        trade_date: date | None = None,
        underlying: str | None = None,
    ) -> list[dict[str, Any]]:
        url = "https://datacenter-web.eastmoney.com/api/data/get"
        filters: list[str] = []
        if underlying:
            std = _standard_option_underlying(underlying)
            if std:
                filters.append(f'(SECURITY_CODE="{ETF_OPTION_UNDERLYINGS[std]["code"]}")')
        if trade_date is not None:
            filters.append(f"(TRADE_DATE='{trade_date.isoformat()}')")
        params: dict[str, str] = {
            "type": "RPT_IF_BILLBOARD_TD",
            "sty": "ALL",
            "p": "1",
            "pss": "240",
            "sr": "-1",
            "st": "TRADE_DATE",
            "source": "IFBILLBOARD",
            "client": "WEB",
            "ut": "b2884a393a59ad64002292a3e90d46a5",
        }
        if filters:
            params["filter"] = "".join(filters)
        try:
            resp = await self._client.get(url, params=params, timeout=7.0)
            if resp.status_code != 200:
                return []
            rows = (resp.json().get("result") or {}).get("data") or []
            return parse_em_option_lhb(rows)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"东财期权龙虎榜抓取失败: {exc}")
            return []

    async def _fetch_qvix_map(self) -> dict[str, list[dict[str, Any]]]:
        """抓取 optbbs 全品种日线 QVIX 波动率指数（SWR 单飞 + 失败冷却，杜绝重复阻塞衍生品融合）。"""
        empty_map: dict[str, list[dict[str, Any]]] = {k: [] for k in ETF_OPTION_UNDERLYINGS}
        if await self._cache.get("options:qvix_fail_cooldown"):
            stale = await self._cache.get_stale("options:qvix_map_v1")
            return stale if isinstance(stale, dict) else empty_map
        ttl = 1800.0 if trading_calendar.is_market_live() else 7200.0
        res = await self._cache.get_or_swr(
            "options:qvix_map_v1",
            self._fetch_qvix_map_core,
            ttl_seconds=ttl,
            stale_ttl_seconds=86400.0,
            validator=lambda d: isinstance(d, dict) and any(bool(v) for v in d.values()),
        )
        if not (isinstance(res, dict) and any(bool(v) for v in res.values())):
            await self._cache.set("options:qvix_fail_cooldown", True, ttl_seconds=120.0)
        return res

    async def _fetch_qvix_map_core(self) -> dict[str, list[dict[str, Any]]]:
        result: dict[str, list[dict[str, Any]]] = {k: [] for k in ETF_OPTION_UNDERLYINGS}
        try:
            resp = await self._client.get(
                "http://1.optbbs.com/d/csv/d/k.csv",
                timeout=httpx.Timeout(2.2, connect=1.2),
            )
            if resp.status_code != 200:
                return result
            text = resp.content.decode("gbk", errors="replace")
            reader = csv.reader(io.StringIO(text))
            next(reader, None)  # skip header
            rows = list(reader)[-320:]  # 仅取近约 1.3 年用于趋势与 1 年历史分位
            for row in rows:
                if not row or not row[0].strip():
                    continue
                raw_d = row[0].strip().replace("/", "-")
                try:
                    parts = raw_d.split("-")
                    td_str = f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
                except Exception:  # noqa: BLE001
                    continue
                for sym, meta in ETF_OPTION_UNDERLYINGS.items():
                    c_open, c_high, c_low, c_close = meta["qvix_cols"]
                    if len(row) <= c_close:
                        continue
                    close_v = _to_opt_float(row[c_close])
                    if close_v is None or close_v <= 0:
                        continue
                    result[sym].append(
                        {
                            "trade_date": td_str,
                            "open": _to_opt_float(row[c_open]) or close_v,
                            "high": _to_opt_float(row[c_high]) or close_v,
                            "low": _to_opt_float(row[c_low]) or close_v,
                            "close": round(close_v, 2),
                        }
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"optbbs QVIX 抓取失败: {exc}")

        return result

    async def _fetch_sina_expiry_months(self, underlying: str) -> list[str]:
        meta = ETF_OPTION_UNDERLYINGS[underlying]
        cached_key = f"options:expiry_months:{underlying}"
        cached = await self._cache.get(cached_key)
        if cached is not None:
            return cached

        months: list[str] = []
        try:
            resp = await self._client.get(
                "https://stock.finance.sina.com.cn/futures/api/openapi.php/StockOptionService.getStockName",
                params={"exchange": "null", "cate": meta["sina_cate"]},
                headers={"Referer": "https://stock.finance.sina.com.cn/"},
                timeout=5.0,
            )
            if resp.status_code == 200:
                raw_list = (
                    ((resp.json().get("result") or {}).get("data") or {}).get("contractMonth")
                    or []
                )
                seen: set[str] = set()
                for m in raw_list:
                    ms = str(m).strip()
                    if re.match(r"^\d{4}-\d{2}$", ms) and ms not in seen:
                        seen.add(ms)
                        months.append(ms)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"新浪期权到期月查询失败 [{underlying}]: {exc}")

        if not months:
            months = _default_expiry_months(datetime.now(CN_TZ).date())
        await self._cache.set(cached_key, months, ttl_seconds=1800.0)
        return months

    async def fetch_stock_margin_history(
        self, symbol: str, limit: int = 3
    ) -> dict[str, Any]:
        """公开两融历史明细查询接口（供自动化预警与外部调用方复用，W1-08）。"""
        rows = await self._fetch_stock_margin_history(symbol, limit=limit)
        return {
            "symbol": symbol,
            "items": rows,
            "latest": rows[-1] if rows else None,
        }

    async def _fetch_stock_margin_history(
        self, symbol: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """拉取单只 A 股个股每日融资融券多空明细（东方财富公开接口）。"""
        code6 = symbol.split(".")[0]
        url = "https://datacenter-web.eastmoney.com/api/data/get"
        params = {
            "type": "RPTA_WEB_RZRQ_GGMX",
            "sty": "ALL",
            "source": "WEB",
            "p": "1",
            "ps": str(limit),
            "st": "DATE",
            "sr": "-1",
            "filter": f'(SCODE="{code6}")',
        }
        try:
            resp = await self._client.get(url, params=params, timeout=6.0)
            if resp.status_code != 200:
                return []
            rows = (resp.json().get("result") or {}).get("data") or []
            out: list[dict[str, Any]] = []
            for r in rows:
                td = str(r.get("DATE") or "")[:10]
                if not td:
                    continue
                rz_bal = _to_float(r.get("RZYE"))
                rz_buy = _to_float(r.get("RZMRE"))
                rz_repay = _to_float(r.get("RZCHE"))
                rz_net = _to_float(r.get("RZJME"))
                rq_vol = _to_float(r.get("RQYL"))
                rq_bal = _to_float(r.get("RQYE"))
                rq_sell = _to_float(r.get("RQMCL"))
                rq_repay = _to_float(r.get("RQCHL"))
                rq_net = _to_float(r.get("RQJMG"))
                out.append(
                    {
                        "trade_date": td,
                        "close": _to_opt_float(r.get("SPJ")),
                        "pct_chg": _to_opt_float(r.get("ZDF")),
                        "rz_balance_yi": round(rz_bal / 1e8, 3),
                        "rz_buy_wan": round(rz_buy / 1e4, 2),
                        "rz_repay_wan": round(rz_repay / 1e4, 2),
                        "rz_net_buy_wan": round(rz_net / 1e4, 2),
                        "rz_net_buy_3d_wan": round(_to_float(r.get("RZJME3D")) / 1e4, 2),
                        "rz_net_buy_5d_wan": round(_to_float(r.get("RZJME5D")) / 1e4, 2),
                        "rz_net_buy_10d_wan": round(_to_float(r.get("RZJME10D")) / 1e4, 2),
                        "rz_balance_ratio_pct": round(_to_float(r.get("RZYEZB")), 2),
                        "rq_balance_wan": round(rq_bal / 1e4, 2),
                        "rq_remain_shares": round(rq_vol, 0),
                        "rq_sell_shares": round(rq_sell, 0),
                        "rq_repay_shares": round(rq_repay, 0),
                        "rq_net_sell_shares": round(rq_net, 0),
                        "rq_net_sell_5d_shares": round(_to_float(r.get("RQJMG5D")), 0),
                        "rz_rq_diff_yi": round(_to_float(r.get("RZRQYECZ")) / 1e8, 3),
                    }
                )
            out.reverse()  # 按日期升序
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"个股融资融券明细抓取失败 [{symbol}]: {exc}")
            return []

    async def _fetch_stock_org_lhb_recent(
        self, symbol: str, limit: int = 12
    ) -> list[dict[str, Any]]:
        """拉取单只个股近期龙虎榜机构专用席位买卖记录（东方财富公开接口）。"""
        code6 = symbol.split(".")[0]
        url = "https://datacenter-web.eastmoney.com/api/data/get"
        params = {
            "type": "RPT_ORGANIZATION_TRADE_DETAILS",
            "sty": "ALL",
            "source": "WEB",
            "p": "1",
            "ps": str(limit),
            "st": "TRADE_DATE",
            "sr": "-1",
            "filter": f'(SECURITY_CODE="{code6}")',
        }
        try:
            resp = await self._client.get(url, params=params, timeout=6.0)
            if resp.status_code != 200:
                return []
            rows = (resp.json().get("result") or {}).get("data") or []
            cutoff = (datetime.now(CN_TZ).date() - timedelta(days=90)).isoformat()
            out: list[dict[str, Any]] = []
            for r in rows:
                td = str(r.get("TRADE_DATE") or "")[:10]
                if not td or td < cutoff:
                    continue
                out.append(
                    {
                        "trade_date": td,
                        "close": _to_opt_float(r.get("CLOSE_PRICE")),
                        "pct_chg": _to_opt_float(r.get("CHANGE_RATE")),
                        "buy_count": int(_to_float(r.get("BUY_TIMES") or r.get("BUY_COUNT"))),
                        "sell_count": int(_to_float(r.get("SELL_TIMES") or r.get("SELL_COUNT"))),
                        "buy_amt_wan": round(_to_float(r.get("BUY_AMT")) / 1e4, 2),
                        "sell_amt_wan": round(_to_float(r.get("SELL_AMT")) / 1e4, 2),
                        "net_buy_wan": round(_to_float(r.get("NET_BUY_AMT")) / 1e4, 2),
                        "net_ratio_pct": round(_to_float(r.get("RATIO")), 2),
                        "reason": str(r.get("EXPLANATION") or ""),
                    }
                )
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"个股龙虎榜机构明细抓取失败 [{symbol}]: {exc}")
            return []

    # -------------------------------------------------------------------------
    # 落湖同步（支持定时任务 + 一键回补历史）
    # -------------------------------------------------------------------------
    async def sync_daily_options_to_lake(
        self,
        backfill_days: int = 5,
        products: list[str] | None = None,
    ) -> dict[str, Any]:
        """并发同步近 N 个交易日的 9 大股票期权统计、中金所机构多空持仓与期权龙虎榜至 DuckDB。"""
        days = max(1, min(int(backfill_days), 30))
        target_products = list(dict.fromkeys(p.upper() for p in (products or CFFEX_PRODUCTS)))
        if any(p not in CFFEX_PRODUCTS for p in target_products):
            raise ValueError("不支持的中金所品种")
        trade_days = self._recent_trading_days(days)

        async with self._sync_lock:
            qvix_map = await self._fetch_qvix_map()
            qvix_lookup: dict[tuple[str, str], float] = {}
            for sym, pts in qvix_map.items():
                for pt in pts:
                    qvix_lookup[(sym, pt["trade_date"])] = float(pt["close"])

            sem = asyncio.Semaphore(8)

            async def _sync_day_stats(d: date) -> list[dict[str, Any]]:
                async with sem:
                    sse_rows, szse_rows = await asyncio.gather(
                        self._fetch_sse_stats_for_date(d),
                        self._fetch_szse_stats_for_date(d),
                    )
                    merged = sse_rows + szse_rows
                    d_iso = d.isoformat()
                    for r in merged:
                        r["qvix"] = qvix_lookup.get((r["underlying"], d_iso))
                    return merged

            async def _sync_cffex_one(prod: str, d: date) -> list[dict[str, Any]]:
                async with sem:
                    rows, _ = await self._fetch_cffex_ccpm_for_date(prod, d)
                    return rows

            stat_batches = await asyncio.gather(*[_sync_day_stats(d) for d in trade_days])
            all_stats = [r for b in stat_batches for r in b]
            stats_written = await self._lake.run_async(
                self._lake.upsert_option_daily_stats, all_stats
            )

            cffex_tasks = [_sync_cffex_one(prod, d) for prod in target_products for d in trade_days]
            cffex_batches = await asyncio.gather(*cffex_tasks)
            all_cffex = [r for b in cffex_batches for r in b]
            cffex_written = await self._lake.run_async(
                self._lake.upsert_cffex_inst_positions, all_cffex
            )

            # 东财期权龙虎榜：先不带日期拉最近一页获取最新披露日，再按日期补齐最近最多 5 日
            lhb_latest = await self._fetch_em_option_lhb()
            lhb_rows = list(lhb_latest)
            for d in trade_days[: min(days, 5)]:
                day_lhb = await self._fetch_em_option_lhb(trade_date=d)
                lhb_rows.extend(day_lhb)
            lhb_written = await self._lake.run_async(
                self._lake.upsert_option_lhb_daily, lhb_rows
            )

            # 清除概览缓存使最新落湖立即生效
            await self._cache.invalidate_prefix("options:")

            latest_opt_dt, latest_cffex_dt = await self._lake.run_async(
                lambda: (
                    self._lake.get_option_daily_stats_by_date()[0],
                    max(
                        (self._lake.get_cffex_inst_positions_by_date(p)[0] or "" for p in target_products),
                        default="",
                    ) or None,
                )
            )
            return {
                "synced": True,
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "backfill_days": days,
                "option_stats_rows": stats_written,
                "cffex_position_rows": cffex_written,
                "option_lhb_rows": lhb_written,
                "latest_option_date": latest_opt_dt,
                "latest_cffex_date": latest_cffex_dt,
            }

    def _schedule_background_hydration(self, key: str, coro_factory: Any) -> None:
        """在后台静默补齐滞后的期权/中金所日线统计，绝不阻塞前端 HTTP 首屏渲染。"""
        if key in self._bg_hydration_running:
            return
        self._bg_hydration_running.add(key)

        async def _runner() -> None:
            try:
                await coro_factory()
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"期权数据湖后台静默补齐跳过 [{key}]: {exc}")
            finally:
                self._bg_hydration_running.discard(key)

        task = asyncio.create_task(_runner())
        self._bg_hydration_tasks.add(task)
        task.add_done_callback(self._bg_hydration_tasks.discard)

    async def _ensure_minimal_lake_hydrated(self, cffex_var: str) -> None:
        """已有本地历史统计时采用后台非阻塞静默热补；仅纯空湖首次冷启动时限时同步。"""
        if observing.get():
            return
        (latest_opt_date, opt_rows), (latest_cffex_date, cffex_rows) = await self._lake.run_async(
            lambda: (
                self._lake.get_option_daily_stats_by_date(),
                self._lake.get_cffex_inst_positions_by_date(cffex_var),
            )
        )
        expected_min_date = trading_calendar.latest_completed_trading_day().isoformat()

        has_opt_base = len(opt_rows) >= 5
        has_cffex_base = bool(cffex_rows)
        need_opt = not has_opt_base or (
            latest_opt_date is not None and latest_opt_date < expected_min_date
        )
        need_cffex = not has_cffex_base or (
            latest_cffex_date is not None and latest_cffex_date < expected_min_date
        )
        if not need_opt and not need_cffex:
            return

        # 已有可用历史底座但最新日期滞后（例如交易所盘后尚未披露或刚跨日）：后台静默补齐，立即返回！
        if has_opt_base and has_cffex_base:
            if not need_opt and need_cffex:
                async def _bg_cffex() -> None:
                    trade_days = self._recent_trading_days(5)
                    batches = await asyncio.wait_for(
                        asyncio.gather(
                            *[self._fetch_cffex_ccpm_for_date(cffex_var, d) for d in trade_days]
                        ),
                        timeout=8.0,
                    )
                    rows_to_write = [r for rows, _ in batches for r in rows]
                    if rows_to_write:
                        await self._lake.run_async(
                            self._lake.upsert_cffex_inst_positions, rows_to_write
                        )

                self._schedule_background_hydration(f"cffex:{cffex_var}", _bg_cffex)
            else:
                all_products = list(CFFEX_PRODUCTS.keys())
                self._schedule_background_hydration(
                    "full_sync",
                    lambda: asyncio.wait_for(
                        self.sync_daily_options_to_lake(backfill_days=3, products=all_products),
                        timeout=16.0,
                    ),
                )
            return

        # 仅缺单个中金所品种且期权日统计已齐全时，定向只拉该品种近 5 日（限时 4.5s）
        if has_opt_base and not has_cffex_base:
            trade_days = self._recent_trading_days(5)
            try:
                batches = await asyncio.wait_for(
                    asyncio.gather(
                        *[self._fetch_cffex_ccpm_for_date(cffex_var, d) for d in trade_days]
                    ),
                    timeout=4.5,
                )
                rows_to_write = [r for rows, _ in batches for r in rows]
                if rows_to_write:
                    await self._lake.run_async(
                        self._lake.upsert_cffex_inst_positions, rows_to_write
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"中金所 {cffex_var} 定向热补跳过: {exc}")
            return

        # 纯空湖冷启动：并发一次性热补（限时 6.5s，超时不阻塞主请求）
        all_products = list(CFFEX_PRODUCTS.keys())
        try:
            await asyncio.wait_for(
                self.sync_daily_options_to_lake(backfill_days=3, products=all_products),
                timeout=6.5,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"期权数据湖冷启动限时补齐部分降级（后台继续）: {exc}")
