from __future__ import annotations

import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from app.core.symbol import normalize_symbol

from .fuyao_common import (
    _parse_fuyao_bar_date,
    _safe_opt_float,
    parse_fuyao_financial_indicators,
)


class FuyaoProviderValuationMixin:
    # =========================================================================
    # 3. 估值、财务指标、交易日历与元数据（直连 REST 零 MCP 封包开销）
    # =========================================================================
    async def fetch_valuations_snapshot(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        """批量拉取 A 股估值快照（PE TTM/MRQ、PB MRQ、PS TTM、PCF TTM 与简称，每次最多 100 只）。"""
        if not symbols:
            return {}
        std_codes = list(dict.fromkeys(normalize_symbol(s).standard for s in symbols))
        now = time.monotonic()
        out: dict[str, dict[str, Any]] = {}
        for idx in range(0, len(std_codes), 100):
            chunk = std_codes[idx : idx + 100]
            data = await self._request(
                "/a-share/valuations/snapshot",
                {"thscodes": ",".join(chunk)},
            )
            items = (data.get("item") or []) if isinstance(data, dict) else []
            for it in items:
                if not isinstance(it, dict) or not it.get("thscode"):
                    continue
                sym = normalize_symbol(str(it["thscode"])).standard
                entry = {
                    "thscode": sym,
                    "name": str(it.get("name") or "").strip(),
                    "pe_ttm": _safe_opt_float(it.get("pe_ttm")),
                    "pe_mrq": _safe_opt_float(it.get("pe_mrq")),
                    "pb_mrq": _safe_opt_float(it.get("pb_mrq")),
                    "ps_ttm": _safe_opt_float(it.get("ps_ttm")),
                    "pcf_ttm": _safe_opt_float(it.get("pcf_ttm")),
                }
                out[sym] = entry
                self._valuation_cache[sym] = (now, entry)
        return out

    async def fetch_financial_indicators(self, symbol: str, report: str) -> dict[str, Any] | None:
        """获取单只 A 股指定报告期（YYYY-1..4）五维财务指标，按官方 `data.abilities` 结构精确解析。"""
        norm = normalize_symbol(symbol)
        data = await self._request_cached(
            "/a-share/financials/indicators",
            {"thscode": norm.standard, "report": report},
            ttl_sec=3600.0,
        )
        return parse_fuyao_financial_indicators(data, report=report)

    async def fetch_trading_days(self) -> list[date]:
        """获取同花顺官方近一年 A 股交易日序列（GET /api/a-share/calendar/trading-days）。"""
        data = await self._request_cached("/a-share/calendar/trading-days", ttl_sec=21600.0)
        items = (data.get("item") or []) if isinstance(data, dict) else []
        days: list[date] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            d = _parse_fuyao_bar_date(it)
            if d is not None:
                days.append(d)
        return sorted(set(days))

    async def fetch_ticker_directory(
        self, asset_types: str = "a-share,fund-etf,a-share-index"
    ) -> list[dict[str, Any]]:
        """分页拉取扶摇元信息代码表（单页上限 10000 条）。"""
        out: list[dict[str, Any]] = []
        offset = 0
        limit = 10000
        for _ in range(5):
            data = await self._request(
                "/meta/tickers/list",
                {"asset_type": asset_types, "limit": limit, "offset": offset},
            )
            items = (data.get("item") or []) if isinstance(data, dict) else []
            out.extend(items)
            if len(items) < limit:
                break
            offset += limit
        return out

    async def fetch_index_catalog(self, tag: str = "cn_concept") -> list[dict[str, Any]]:
        """获取同花顺概念/行业/特色/区域板块指数清单。"""
        data = await self._request_cached(
            "/a-share-index/catalog/ths-index-list",
            {"tag": tag},
            ttl_sec=1800.0,
        )
        return list((data.get("item") or []) if isinstance(data, dict) else [])

    async def fetch_index_constituents(self, thscode: str) -> list[dict[str, Any]]:
        """获取指定指数或同花顺板块（如 `886042.TI`、`000300.SH`）当前成分股清单。"""
        data = await self._request_cached(
            "/a-share-index/constituents/ths-stock-list",
            {"thscode": str(thscode).strip().upper()},
            ttl_sec=1800.0,
        )
        return list((data.get("item") or []) if isinstance(data, dict) else [])

    # =========================================================================
    # 4. 短线特色数据：集合竞价、涨跌停与晋级统计、异动监控、龙虎榜与热榜
    # =========================================================================
    async def fetch_auction_snapshot(
        self, symbols: list[str], *, stage: str = "final"
    ) -> dict[str, dict[str, Any]]:
        """批量拉取集合竞价实时(`live`)或终态(`final`)快照（单次最多 100 只）。"""
        if not symbols:
            return {}
        clean = list(dict.fromkeys(normalize_symbol(s).standard for s in symbols))[:100]
        eff_stage = "live" if stage == "live" else "final"
        ttl = 8.0 if eff_stage == "live" else 45.0
        data = await self._request_cached(
            "/a-share/auction/snapshot",
            {"thscodes": ",".join(clean), "stage": eff_stage},
            ttl_sec=ttl,
        )
        items = (data.get("item") or []) if isinstance(data, dict) else []
        return {
            normalize_symbol(str(it["thscode"])).standard: it
            for it in items
            if isinstance(it, dict) and it.get("thscode")
        }

    async def fetch_auction_benchmark(self, trade_date: str | None = None) -> dict[str, Any]:
        """获取短线风向标竞价基准（`GET /api/a-share/auction/short-term-benchmark`）。"""
        params = {"date": trade_date} if trade_date else {}
        data = await self._request_cached(
            "/a-share/auction/short-term-benchmark", params, ttl_sec=45.0
        )
        return data if isinstance(data, dict) else {}

    async def fetch_auction_opportunities(
        self,
        *,
        trade_date: str | None = None,
        market: str = "a_share",
        exclude_st: bool = True,
        size: int = 20,
        page: int = 1,
        warn_types: str | None = None,
    ) -> dict[str, Any]:
        """获取集合竞价个股机会筛选（涨停试盘、竞价抢筹等 18 类官方信号）。"""
        params: dict[str, Any] = {
            "market": market,
            "exclude_st": "true" if exclude_st else "false",
            "page": max(1, page),
            "size": max(1, min(20, size)),
            "sort_by": "warn_time",
            "sort_order": "desc",
        }
        if trade_date:
            params["date"] = trade_date
        if warn_types:
            params["warn_types"] = warn_types
        data = await self._request_cached(
            "/a-share/special-data/auction-stock-opportunities", params, ttl_sec=30.0
        )
        return data if isinstance(data, dict) else {}

    async def fetch_limit_up_pool(
        self,
        *,
        page: int = 1,
        size: int = 200,
        sort_field: str = "continue_day_cnt",
        sort_dir: str = "desc",
        date_ms: int | None = None,
    ) -> dict[str, Any]:
        """拉取涨停股票池（支持单页最大 200 条 + 按连板数降序，减少分页往返）。"""
        params: dict[str, Any] = {
            "page": max(1, page),
            "size": max(1, min(200, size)),
            "sort_field": sort_field,
            "sort_dir": sort_dir,
        }
        if date_ms is not None:
            params["date_ms"] = date_ms
        data = await self._request_cached(
            "/a-share/special-data/limit-up-pool", params, ttl_sec=30.0
        )
        return data if isinstance(data, dict) else {}

    async def fetch_limit_break_pool(
        self, *, page: int = 1, size: int = 200, date_ms: int | None = None
    ) -> dict[str, Any]:
        """拉取炸板股票池（单页最大 200 条）。"""
        params: dict[str, Any] = {
            "page": max(1, page),
            "size": max(1, min(200, size)),
            "sort_field": "open_times",
            "sort_dir": "desc",
        }
        if date_ms is not None:
            params["date_ms"] = date_ms
        data = await self._request_cached(
            "/a-share/special-data/limit-break-pool", params, ttl_sec=30.0
        )
        return data if isinstance(data, dict) else {}

    async def fetch_limit_down_pool(
        self, *, page: int = 1, size: int = 200, date_ms: int | None = None
    ) -> dict[str, Any]:
        """拉取跌停股票池（单页最大 200 条）。"""
        params: dict[str, Any] = {
            "page": max(1, page),
            "size": max(1, min(200, size)),
            "sort_field": "last_limit_time",
            "sort_dir": "desc",
        }
        if date_ms is not None:
            params["date_ms"] = date_ms
        data = await self._request_cached(
            "/a-share/special-data/limit-down-pool", params, ttl_sec=30.0
        )
        return data if isinstance(data, dict) else {}

    async def fetch_limit_up_statistics(self, trade_date: str | None = None) -> dict[str, Any]:
        """拉取官方涨停强度与连板晋级统计（封板率、炸板家数、2/3/4/5+板晋级率与精确连板分布）。"""
        params = {"date": trade_date} if trade_date else {}
        data = await self._request_cached(
            "/a-share/special-data/limit-up-statistics", params, ttl_sec=45.0
        )
        return data if isinstance(data, dict) else {}

    async def fetch_limit_up_ladder(self) -> dict[str, Any]:
        """拉取近 30 个交易日官方连板天梯矩阵。"""
        data = await self._request_cached(
            "/a-share/special-data/limit-up-ladder", ttl_sec=120.0
        )
        return data if isinstance(data, dict) else {}

    async def fetch_abnormal_monitor_list(
        self, *, state: str = "current", page: int = 1, size: int = 30
    ) -> dict[str, Any]:
        """拉取交易所官方严重异动/重点监控股票列表（`state=current|history`）。"""
        data = await self._request_cached(
            "/a-share/special-data/abnormal-monitor-list",
            {"state": state, "page": max(1, page), "size": max(1, min(30, size))},
            ttl_sec=300.0,
        )
        return data if isinstance(data, dict) else {}

    async def fetch_dragon_tiger_list(
        self, *, board_type: str = "all", trade_date: str | None = None
    ) -> dict[str, Any]:
        """拉取官方龙虎榜榜单（`board_type=all|org|hot_money`，严格不传无效 size 参数）。"""
        params: dict[str, Any] = {"board_type": board_type}
        if trade_date:
            params["date"] = trade_date
        data = await self._request_cached(
            "/a-share/special-data/dragon-tiger-list", params, ttl_sec=120.0
        )
        return data if isinstance(data, dict) else {}

    async def fetch_dragon_tiger_stock_institution(
        self, symbol: str, *, trade_date: str | None = None, range_days: int | None = None
    ) -> dict[str, Any]:
        """拉取单股龙虎榜机构买卖金额、净买入占比与买卖前五营业部身份。"""
        params: dict[str, Any] = {"thscode": normalize_symbol(symbol).standard}
        if trade_date:
            params["date"] = trade_date
        if range_days in (1, 3):
            params["range_days"] = range_days
        data = await self._request_cached(
            "/a-share/special-data/dragon-tiger-stock-institution", params, ttl_sec=180.0
        )
        return data if isinstance(data, dict) else {}

    async def fetch_dragon_tiger_department_classic(self, department_id: str) -> dict[str, Any]:
        """查询营业部经典代表战绩。"""
        data = await self._request_cached(
            "/a-share/special-data/dragon-tiger-department-classic-record",
            {"department_id": department_id},
            ttl_sec=1800.0,
        )
        return data if isinstance(data, dict) else {}

    async def fetch_dragon_tiger_department_history(
        self, department_id: str, *, page: int = 1, size: int = 30
    ) -> dict[str, Any]:
        """查询营业部历史上榜记录。"""
        data = await self._request_cached(
            "/a-share/special-data/dragon-tiger-department-history",
            {"department_id": department_id, "page": max(1, page), "size": max(1, min(30, size))},
            ttl_sec=600.0,
        )
        return data if isinstance(data, dict) else {}

    async def fetch_hot_stock_list(self, *, period: str = "day", limit: int = 30) -> list[dict[str, Any]]:
        """拉取同花顺 A 股热股榜单（支持 1..100 条，`day` / `hour`）。"""
        data = await self._request_cached(
            "/a-share/special-data/hot-stock-list",
            {"period": period, "limit": max(1, min(100, limit))},
            ttl_sec=90.0,
        )
        return list((data.get("item") or []) if isinstance(data, dict) else [])

    async def fetch_skyrocket_list(self, *, period: str = "day", limit: int = 30) -> list[dict[str, Any]]:
        """拉取同花顺 A 股飙升榜（支持 1..100 条，`day` / `hour`）。"""
        data = await self._request_cached(
            "/a-share/special-data/skyrocket-list",
            {"period": period, "limit": max(1, min(100, limit))},
            ttl_sec=90.0,
        )
        return list((data.get("item") or []) if isinstance(data, dict) else [])

    async def fetch_anomaly_analysis_list(self, tag_codes: str | None = None) -> list[dict[str, Any]]:
        """拉取当日个股异动原因列表（REST 独占能力，支持按 LIMIT_UP/SHARP_RISE 等过滤）。"""
        params = {"tag_codes": tag_codes} if tag_codes else {}
        data = await self._request_cached(
            "/a-share/special-data/anomaly-analysis-list", params, ttl_sec=60.0
        )
        return list((data.get("item") or []) if isinstance(data, dict) else [])

    async def fetch_anomaly_analysis_stock(self, symbols: list[str]) -> list[dict[str, Any]]:
        """按股票代码批量查询当日异动原因解读（最多 50 只）。"""
        if not symbols:
            return []
        clean = list(dict.fromkeys(normalize_symbol(s).standard for s in symbols))[:50]
        data = await self._request_cached(
            "/a-share/special-data/anomaly-analysis-stock",
            {"thscodes": ",".join(clean)},
            ttl_sec=60.0,
        )
        return list((data.get("item") or []) if isinstance(data, dict) else [])

    # =========================================================================
    # 5. 资讯与公告域（2026-10/12 新增，REST 独占，不走 MCP）
    # =========================================================================
    async def fetch_news_flash_list(self, *, tag_id: int = 21103, seq: str = "0") -> list[dict[str, Any]]:
        """拉取指定栏目快讯首屏或历史页（A股=21103 / 公告=34843 / 期货=33775 / 异动=21111 / 港股=21105 / 美股=21107）。"""
        data = await self._request_cached(
            "/news/flash/list",
            {"tag_id": int(tag_id), "seq": str(seq)},
            ttl_sec=20.0,
        )
        return list((data.get("items") or []) if isinstance(data, dict) else [])

    async def fetch_news_flash_refresh(
        self, *, tag_id: int, seq: str, create_time_ms: int
    ) -> list[dict[str, Any]]:
        """按最新已知记录游标极速增量拉取新快讯（要求 create_time_ms 可被 1000 整除）。"""
        aligned_ms = (int(create_time_ms) // 1000) * 1000
        data = await self._request(
            "/news/flash/refresh",
            {"tag_id": int(tag_id), "seq": str(seq), "create_time_ms": aligned_ms},
        )
        return list((data.get("items") or []) if isinstance(data, dict) else [])

    async def fetch_news_hot_topics(
        self, *, limit: int = 10, important_only: bool = False, cursor: str | None = None
    ) -> dict[str, Any]:
        """拉取同花顺热门深度专题（含产业传导链 `propagation_chain` 与置顶标签）。"""
        params: dict[str, Any] = {
            "limit": max(1, min(10, limit)),
            "important_only": "true" if important_only else "false",
        }
        if cursor:
            params["cursor"] = cursor
        data = await self._request_cached("/news/topic/hot-list", params, ttl_sec=180.0)
        return data if isinstance(data, dict) else {}

    async def fetch_stock_notices(
        self,
        symbol: str,
        *,
        limit: int = 20,
        ctime: str = "0",
        classify: str = "all",
    ) -> dict[str, Any]:
        """拉取个股公告列表（支持 `next_ctime` 不透明游标分页与分类过滤）。"""
        norm = normalize_symbol(symbol)
        data = await self._request_cached(
            "/news/notice/list",
            {
                "thscode": norm.standard,
                "ctime": str(ctime),
                "limit": max(1, min(100, limit)),
                "classify": classify,
            },
            ttl_sec=300.0,
        )
        return data if isinstance(data, dict) else {}

    async def fetch_notice_detail(self, seq: str) -> dict[str, Any]:
        """获取单条公告结构化摘要解读（`GET /api/news/notice/detail`）。"""
        data = await self._request_cached(
            "/news/notice/detail",
            {"seq": str(seq).strip()},
            ttl_sec=1800.0,
        )
        return data if isinstance(data, dict) else {}

    async def fetch_stock_timeline_news(
        self, symbol: str, *, size: int = 20, offset: str = "first"
    ) -> dict[str, Any]:
        """获取个股分时新闻流（`GET /api/news/stock/timeline-list`）。"""
        norm = normalize_symbol(symbol)
        data = await self._request_cached(
            "/news/stock/timeline-list",
            {"thscode": norm.standard, "offset": str(offset), "size": max(1, min(100, size))},
            ttl_sec=120.0,
        )
        return data if isinstance(data, dict) else {}

    async def fetch_news_anomaly_analysis(
        self, begin_date: str, end_date: str, *, symbol: str | None = None
    ) -> dict[str, Any]:
        """按日期范围查询异动深度解读（可选限定单股，建议窗口 1-3 天）。"""
        params: dict[str, Any] = {"begin_date": begin_date, "end_date": end_date}
        if symbol:
            params["thscode"] = normalize_symbol(symbol).standard
        data = await self._request_cached("/news/anomaly/analysis", params, ttl_sec=120.0)
        return data if isinstance(data, dict) else {}

    # =========================================================================
    # 6. 全市场 Parquet Market Dumps 极速下载（预签名 URL 严禁落日志/落盘）
    # =========================================================================
    async def download_market_dump_parquet(
        self, dump_type: str, dest_path: Path
    ) -> Path:
        """下载同花顺扶摇全市场 Parquet 导出包（`daily-k-10d` / `daily-k` / `adjustment-factors`）。

        安全契约：预签名 URL 仅在进程内存短期使用，不写入日志、异常消息或磁盘。
        """
        allowed = {"daily-k", "daily-k-10d", "adjustment-factors"}
        if dump_type not in allowed:
            raise ValueError(f"不支持的 Market Dump 类型: {dump_type}")
        data = await self._request(f"/dump/market-dumps/{dump_type}/download-url", {})
        presigned_url = str((data or {}).get("presigned_url") or "").strip() if isinstance(data, dict) else ""
        if not presigned_url:
            raise RuntimeError(f"扶摇未返回 {dump_type} 预签名下载链接")

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest_path.with_suffix(dest_path.suffix + ".part")
        try:
            async with self._client.stream(
                "GET",
                presigned_url,
                timeout=httpx.Timeout(180.0, connect=10.0),
            ) as resp:
                if resp.status_code >= 400:
                    raise RuntimeError(f"下载 {dump_type} Parquet 失败 (HTTP {resp.status_code})")
                with tmp_path.open("wb") as fp:
                    async for chunk in resp.aiter_bytes(chunk_size=131072):
                        fp.write(chunk)
            tmp_path.replace(dest_path)
            return dest_path
        except Exception as exc:  # noqa: BLE001
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            # 脱敏异常，杜绝预签名 URL 泄露到日志或调用栈
            raise RuntimeError(f"下载扶摇 Market Dump ({dump_type}) 失败: {type(exc).__name__}") from None

    async def close(self) -> None:
        self._mem_cache.clear()
        self._valuation_cache.clear()
        await self._client.aclose()
