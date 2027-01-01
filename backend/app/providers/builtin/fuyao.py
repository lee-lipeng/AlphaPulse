"""同花顺“扶摇”（fuyao.aicubes.cn / Hithink-Tech-Org/Financial-API）官方开发者 REST API 适配器。

架构定位（ADR-003 + 2026-12 Financial-API 全面升级）：
- 作为“可选一等优先源（priority=10）”，当用户填入免费申请的 X-api-key 时自动激活；
- 全资产行情覆盖：并发分流 A 股（`/a-share/prices/*`）、指数与同花顺板块（`/a-share-index/prices/*`）、场内 ETF/LOF（`/fund/market/*`）；
- 性能加速：原生批量历史 K 线（`historical-batch`，单次最多 10 只，5-10x 提速）、100 标的分块并发快照、
  请求单飞去重 + 热点短 TTL 缓存、估值快照并发富化（中文名 + PE/PB/PS/PCF）、`4001 daily_limited` 当日快速短融免重试等待；
- 数据增强：直连扶摇最新公开 REST 能力（涨停晋级统计、严重异动监控、短线风向标竞价基准、18 类竞价机会、
  龙虎榜机构明细、营业部战绩、财务指标五维能力、7x24 快讯增量刷新、热门深度专题、个股公告与结构化解读、
  个股分时新闻、全市场 Parquet Market Dumps 下载），未配置 Key 或额度耗尽时自动无感交由本地免费源接管。
"""
from __future__ import annotations

import asyncio
import time
from datetime import date, timedelta
from typing import Any

import httpx

from app.core.calendar import trading_calendar
from app.core.http import create_direct_async_client
from app.core.symbol import normalize_symbol
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    ProviderUnsupportedError,
    QuoteSnapshot,
)
from app.providers.circuit_breaker import AsyncTokenBucket

from .fuyao_common import _FINANCIAL_INDICATOR_MAP as _FINANCIAL_INDICATOR_MAP
from .fuyao_common import FUYAO_FLASH_TAGS as FUYAO_FLASH_TAGS
from .fuyao_common import _date_range_to_ms as _date_range_to_ms
from .fuyao_common import _normalize_volume_shares as _normalize_volume_shares
from .fuyao_common import _parse_daily_bar_rows as _parse_daily_bar_rows
from .fuyao_common import _parse_fuyao_bar_date as _parse_fuyao_bar_date
from .fuyao_common import _parse_snapshot_payload as _parse_snapshot_payload
from .fuyao_common import _parse_ts_ms as _parse_ts_ms
from .fuyao_common import _safe_float as _safe_float
from .fuyao_common import _safe_opt_float as _safe_opt_float
from .fuyao_common import parse_fuyao_financial_indicators as parse_fuyao_financial_indicators
from .fuyao_valuation import FuyaoProviderValuationMixin


class FuyaoProvider(
    FuyaoProviderValuationMixin,
    BaseDataProvider,
):
    """同花顺扶摇 Financial-API 高性能 REST 适配器（https://fuyao.aicubes.cn）。"""

    provider_id = "fuyao"
    short_name = "扶摇"
    has_exchange_time = False
    scan_limit = 0
    display_name = "同花顺·扶摇 (fuyao.aicubes.cn)"
    description = (
        "同花顺官方免费开发者 REST/MCP 数据源，支持 A 股/指数/ETF 批量行情与历史 K 线、"
        "估值财务、涨停晋级统计、竞价机会、严重异动监控及 7x24 快讯公告解读"
    )
    priority = 10
    requires_api_key = True
    api_key_placeholder = "输入 fuyao.aicubes.cn 免费 API Key"
    api_key_hint = "免费开发者 Key，采用本地 AES-256 加密保存并即时热生效，同时用于 REST 行情与扶摇六域 MCP。"
    capabilities = {
        DataCapability.SPOT_QUOTE,
        DataCapability.DAILY_BAR,
        DataCapability.INDEX_DAILY_BAR,
        DataCapability.PERIOD_BAR,
        DataCapability.AUCTION,
        DataCapability.ANOMALY,
        DataCapability.LIMIT_UP_POOL,
        DataCapability.DRAGON_TIGER,
        DataCapability.NEWS,
    }

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = "https://fuyao.aicubes.cn/api",
    ) -> None:
        self._api_key = (api_key or "").strip()
        self._base_url = base_url.rstrip("/")
        # 提升并发平滑吞吐（10 req/s, 突发 20），同时避免触发秒级限流
        self._bucket = AsyncTokenBucket(rate_per_sec=10.0, capacity=20, jitter_sec=0.01)
        self._client = create_direct_async_client(
            timeout_sec=5.5,
            connect_timeout_sec=2.0,
            max_connections=48,
            max_keepalive_connections=24,
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "gzip, deflate",
            },
        )
        # 触发 daily_limited（当日额度耗尽）时按北京时间自然日短路跳过，次日自动恢复
        self._daily_limited_date: date | None = None
        # 轻量内存 TTL 缓存与并发单飞表（减少重复网络往返）
        self._mem_cache: dict[str, tuple[float, Any]] = {}
        self._inflight: dict[str, asyncio.Task[Any]] = {}
        # A 股估值快照缓存：symbol -> (monotonic_ts, valuation_dict)
        self._valuation_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    @property
    def is_daily_limited(self) -> bool:
        return self._daily_limited_date == trading_calendar.today_cn()

    def is_available(self) -> bool:
        return bool(self._api_key) and not self.is_daily_limited

    def configure(self, config: dict[str, Any]) -> None:
        if "api_key" in config:
            self._api_key = str(config["api_key"] or "").strip()
            self._daily_limited_date = None
        if "base_url" in config and config["base_url"]:
            self._base_url = str(config["base_url"]).rstrip("/")
        self._mem_cache.clear()
        self._valuation_cache.clear()

    def _cache_get(self, key: str) -> tuple[bool, Any]:
        entry = self._mem_cache.get(key)
        if entry is None:
            return False, None
        expires_at, val = entry
        if time.monotonic() <= expires_at:
            return True, val
        self._mem_cache.pop(key, None)
        return False, None

    def _cache_set(self, key: str, value: Any, ttl_sec: float) -> None:
        if ttl_sec <= 0:
            return
        now = time.monotonic()
        self._mem_cache[key] = (now + ttl_sec, value)
        if len(self._mem_cache) > 512:
            expired = [k for k, (exp, _) in self._mem_cache.items() if exp <= now]
            for k in expired:
                self._mem_cache.pop(k, None)

    async def _request(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if not self._api_key:
            raise RuntimeError("未配置同花顺扶摇 API Key")
        if self.is_daily_limited:
            raise RuntimeError("同花顺扶摇今日调用额度已达上限 (daily_limited)，当日已自动降级免费源")

        clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        url = f"{self._base_url}{path}"
        headers = {"X-api-key": self._api_key}
        last_exc: Exception | None = None
        payload: Any = None

        for attempt in range(2):
            await self._bucket.acquire()
            try:
                resp = await self._client.get(url, params=clean_params, headers=headers)
                status_code = getattr(resp, "status_code", 200)
                if status_code == 429:
                    # 按最新 2026-12 协议解析 HTTP 429 的 code=4001 与 message（rate_limited vs daily_limited）
                    err_body: dict[str, Any] = {}
                    try:
                        parsed = resp.json()
                        if isinstance(parsed, dict):
                            err_body = parsed
                    except Exception:  # noqa: BLE001
                        err_body = {}
                    err_msg = str(err_body.get("message") or "")
                    if "daily_limited" in err_msg.lower():
                        self._daily_limited_date = trading_calendar.today_cn()
                        raise RuntimeError(
                            f"同花顺扶摇今日调用额度已达上限 (code={err_body.get('code', 4001)}): {err_msg}"
                        )
                    if attempt == 0:
                        await asyncio.sleep(0.35)
                        continue
                    resp.raise_for_status()
                if status_code in (502, 503, 504) and attempt == 0:
                    await asyncio.sleep(0.25)
                    continue
                resp.raise_for_status()
                try:
                    payload = resp.json()
                except ValueError as exc:
                    raise RuntimeError(f"扶摇返回非 JSON 响应 (HTTP {status_code})") from exc
                break
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt == 0:
                    await asyncio.sleep(0.20)
                    continue
                raise
        else:
            raise last_exc or RuntimeError("扶摇请求重试失败")

        # 扶摇统一信封格式：{"code": 0, "message": "success", "request_id": "...", "data": ...}
        if isinstance(payload, dict) and payload.get("code", 0) != 0:
            code_val = payload.get("code")
            msg_val = str(payload.get("message") or "")
            low_msg = msg_val.lower()
            if code_val == 4001 and "daily_limited" in low_msg:
                self._daily_limited_date = trading_calendar.today_cn()
                raise RuntimeError(f"同花顺扶摇今日调用额度已达上限 (code=4001): {msg_val}")
            # 2004(未授权该能力) / 3001(标的不存在) / 3002(数据尚未准备) / 3004(资产类型不支持) / 1002 unknown thscode
            # 静默移交降级源，不计入熔断器故障扣分
            if (
                code_val in (2004, 3001, 3002, 3004)
                or "target not found" in low_msg
                or (code_val == 1002 and "unknown thscode" in low_msg)
                or (code_val == 1001 and "interval" in low_msg)
            ):
                raise ProviderUnsupportedError(
                    f"扶摇不支持当前查询标的/路径或数据暂未就绪 (code={code_val}): {msg_val}"
                )
            raise RuntimeError(f"扶摇接口返回业务错误 code={code_val}: {msg_val}")
        return payload.get("data", payload) if isinstance(payload, dict) else payload

    async def _request_cached(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        ttl_sec: float = 30.0,
    ) -> Any:
        """带短 TTL 缓存与并发单飞去重的扶摇 REST GET 封装。"""
        clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        cache_key = f"{path}?{sorted(clean_params.items())}"
        if ttl_sec > 0:
            hit, val = self._cache_get(cache_key)
            if hit:
                return val

        inflight = self._inflight.get(cache_key)
        if inflight is not None and not inflight.done():
            return await asyncio.shield(inflight)

        async def _run() -> Any:
            try:
                data = await self._request(path, clean_params)
                if ttl_sec > 0:
                    self._cache_set(cache_key, data, ttl_sec)
                return data
            finally:
                self._inflight.pop(cache_key, None)

        task = asyncio.create_task(_run())
        # 外层 wait_for 取消 shield 包装后，后台单飞任务异常须被显式消费，避免刷屏 Task exception was never retrieved
        task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
        self._inflight[cache_key] = task
        return await asyncio.shield(task)

    # =========================================================================
    # 1. 全资产行情快照（A 股 + 指数/同花顺板块 + 场内 ETF/LOF 并发分流 + 估值富化）
    # =========================================================================
    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        """并发分流拉取 A 股、指数与场内 ETF/LOF 实时快照，并按需并行富化中文简称与 PE/PB 估值。"""
        if not symbols:
            return []

        a_share_codes: list[str] = []
        index_codes: list[str] = []
        etf_codes: list[str] = []
        seen: set[str] = set()

        for raw in symbols:
            raw_up = str(raw or "").strip().upper()
            if not raw_up:
                continue
            if raw_up.endswith(".TI"):
                if raw_up not in seen:
                    seen.add(raw_up)
                    index_codes.append(raw_up)
                continue
            try:
                norm = normalize_symbol(raw_up)
            except ValueError:
                continue
            std = norm.standard
            if std in seen:
                continue
            seen.add(std)
            if norm.is_index or norm.board.value == "index":
                index_codes.append(std)
            elif norm.board.value == "etf":
                etf_codes.append(std)
            else:
                a_share_codes.append(std)

        sem = asyncio.Semaphore(4)

        async def _fetch_chunk(path: str, param_name: str, chunk: list[str], asset_kind: str) -> list[QuoteSnapshot]:
            async with sem:
                try:
                    data = await self._request(path, {param_name: ",".join(chunk)})
                except ProviderUnsupportedError:
                    return []
                return _parse_snapshot_payload(data, source=self.provider_id, asset_kind=asset_kind)

        tasks: list[asyncio.Future[Any]] = []
        for idx in range(0, len(a_share_codes), 100):
            tasks.append(
                asyncio.ensure_future(
                    _fetch_chunk("/a-share/prices/snapshot", "thscodes", a_share_codes[idx : idx + 100], "a_share")
                )
            )
        for idx in range(0, len(index_codes), 100):
            tasks.append(
                asyncio.ensure_future(
                    _fetch_chunk("/a-share-index/prices/snapshot", "thscodes", index_codes[idx : idx + 100], "index")
                )
            )
        for idx in range(0, len(etf_codes), 100):
            # 官方契约：/fund/market/snapshot 查询参数为单数 thscode（逗号分隔，最多 100 个）
            tasks.append(
                asyncio.ensure_future(
                    _fetch_chunk("/fund/market/snapshot", "thscode", etf_codes[idx : idx + 100], "etf")
                )
            )

        # 小批量 A 股（<=100）并行富化估值与中文简称（缓存 10 分钟，失败静默忽略，零额外串行耗时）
        val_task: asyncio.Task[dict[str, dict[str, Any]]] | None = None
        if a_share_codes and len(a_share_codes) <= 100:
            val_task = asyncio.create_task(self._fetch_valuations_best_effort(a_share_codes))

        chunk_lists = await asyncio.gather(*tasks, return_exceptions=True) if tasks else []
        results: list[QuoteSnapshot] = []
        first_exc: Exception | None = None
        for res in chunk_lists:
            if isinstance(res, Exception):
                if first_exc is None:
                    first_exc = res
            else:
                results.extend(res)

        if not results and first_exc is not None:
            if val_task is not None and not val_task.done():
                val_task.cancel()
            raise first_exc

        if val_task is not None:
            val_map = await val_task
            if val_map:
                for q in results:
                    v = val_map.get(q.symbol)
                    if not v:
                        continue
                    if (not q.name or q.name == q.symbol) and v.get("name"):
                        q.name = str(v["name"]).strip()
                    if q.pe_ttm is None and v.get("pe_ttm") is not None:
                        q.pe_ttm = _safe_opt_float(v.get("pe_ttm"))
                    if q.pb is None and v.get("pb_mrq") is not None:
                        q.pb = _safe_opt_float(v.get("pb_mrq"))

        return results

    async def _fetch_valuations_best_effort(
        self, a_share_codes: list[str]
    ) -> dict[str, dict[str, Any]]:
        """优先读取 10 分钟内存估值缓存，仅对缺口股票静默并发拉取 `/a-share/valuations/snapshot`。"""
        now = time.monotonic()
        out: dict[str, dict[str, Any]] = {}
        missing: list[str] = []
        for sym in a_share_codes:
            cached = self._valuation_cache.get(sym)
            if cached is not None and (now - cached[0]) < 600.0:
                out[sym] = cached[1]
            else:
                missing.append(sym)
        if not missing:
            return out
        try:
            fetched = await self.fetch_valuations_snapshot(missing[:100])
            out.update(fetched)
        except Exception:  # noqa: BLE001
            pass
        return out

    # =========================================================================
    # 2. 历史日 K 线、原生批量历史 K 线（10 标/次）与周/月 K 线
    # =========================================================================
    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[DailyBar]:
        """获取 A 股、指数或 ETF 历史日 K 线，严格遵循官方毫秒时间戳与时间窗契约。"""
        raw_up = str(symbol or "").strip().upper()
        is_ti_index = raw_up.endswith(".TI")
        if is_ti_index:
            std_sym = raw_up
            asset_kind = "index"
        else:
            norm = normalize_symbol(raw_up, is_index=is_index)
            std_sym = norm.standard
            if is_index or norm.is_index or norm.board.value == "index":
                asset_kind = "index"
            elif norm.board.value == "etf":
                asset_kind = "etf"
            else:
                asset_kind = "a_share"

        today_cn = trading_calendar.today_cn()
        eff_start = start_date
        if asset_kind in ("index", "etf"):
            # 官方指数与 ETF 历史日线查询窗口为近 5 个自然年
            min_5y = today_cn - timedelta(days=365 * 5 - 3)
            if end_date < min_5y:
                raise ProviderUnsupportedError("扶摇指数/ETF 历史日线仅覆盖近 5 个自然年")
            eff_start = max(start_date, min_5y)
        else:
            min_10y = end_date - timedelta(days=365 * 10 - 3)
            eff_start = max(start_date, min_10y)

        if asset_kind == "etf" and adjust != "qfq":
            raise ProviderUnsupportedError("扶摇 ETF 历史日线仅提供前复权口径，其余复权交由备源")

        start_ms, end_ms = _date_range_to_ms(eff_start, end_date)
        if asset_kind == "index":
            data = await self._request(
                "/a-share-index/prices/historical",
                {"thscode": std_sym, "interval": "1d", "start": start_ms, "end": end_ms},
            )
            eff_adj = "none"
        elif asset_kind == "etf":
            data = await self._request(
                "/fund/market/historical",
                {"thscode": std_sym, "interval": "1d", "start": start_ms, "end": end_ms},
            )
            eff_adj = "qfq"
        else:
            adj_map = {"qfq": "forward", "hfq": "backward", "none": "none"}
            data = await self._request(
                "/a-share/prices/historical",
                {
                    "thscode": std_sym,
                    "start": start_ms,
                    "end": end_ms,
                    "interval": "1d",
                    "adjust": adj_map.get(adjust, "forward"),
                },
            )
            eff_adj = adjust

        rows = (
            data
            if isinstance(data, list)
            else (data.get("item") or data.get("items") or [])
            if isinstance(data, dict)
            else []
        )
        return _parse_daily_bar_rows(
            std_sym, rows, start_date=eff_start, end_date=end_date, adjust=eff_adj
        )

    async def fetch_daily_bars_batch(
        self,
        symbols: list[str],
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> dict[str, list[DailyBar]]:
        """调用扶摇原生批量历史 K 线接口（10 只/次并发分块），将多股日线拉取提速 5-10x。"""
        if not symbols:
            return {}

        a_shares: list[str] = []
        indices: list[str] = []
        etfs: list[str] = []
        seen: set[str] = set()
        for raw in symbols:
            raw_up = str(raw or "").strip().upper()
            if not raw_up:
                continue
            if raw_up.endswith(".TI"):
                if raw_up not in seen:
                    seen.add(raw_up)
                    indices.append(raw_up)
                continue
            norm = normalize_symbol(raw_up, is_index=is_index)
            std = norm.standard
            if std in seen:
                continue
            seen.add(std)
            if is_index or norm.is_index or norm.board.value == "index":
                indices.append(std)
            elif norm.board.value == "etf":
                if adjust == "qfq":
                    etfs.append(std)
            else:
                a_shares.append(std)

        today_cn = trading_calendar.today_cn()
        min_5y = today_cn - timedelta(days=365 * 5 - 3)
        a_start = max(start_date, end_date - timedelta(days=365 * 10 - 3))
        idx_etf_start = max(start_date, min_5y)
        adj_map = {"qfq": "forward", "hfq": "backward", "none": "none"}
        sem = asyncio.Semaphore(4)

        async def _fetch_batch_chunk(
            path: str,
            chunk: list[str],
            eff_start: date,
            eff_adj: str,
            include_adjust: bool,
        ) -> dict[str, list[DailyBar]]:
            async with sem:
                s_ms, e_ms = _date_range_to_ms(eff_start, end_date)
                params: dict[str, Any] = {
                    "thscodes": ",".join(chunk),
                    "interval": "1d",
                    "start": s_ms,
                    "end": e_ms,
                }
                if include_adjust:
                    params["adjust"] = adj_map.get(eff_adj, "forward")
                try:
                    data = await self._request(path, params)
                except ProviderUnsupportedError:
                    return {}
                groups = (data.get("item") or []) if isinstance(data, dict) else []
                chunk_out: dict[str, list[DailyBar]] = {}
                for grp in groups:
                    if not isinstance(grp, dict):
                        continue
                    g_code = str(grp.get("thscode") or "").strip().upper()
                    if not g_code:
                        continue
                    std_code = g_code if g_code.endswith(".TI") else normalize_symbol(g_code, is_index=(path == "/a-share-index/prices/historical-batch")).standard
                    g_rows = grp.get("item") or []
                    bars = _parse_daily_bar_rows(
                        std_code, g_rows, start_date=eff_start, end_date=end_date, adjust=eff_adj
                    )
                    if bars:
                        chunk_out[std_code] = bars
                return chunk_out

        tasks: list[asyncio.Future[dict[str, list[DailyBar]]]] = []
        for idx in range(0, len(a_shares), 10):
            tasks.append(
                asyncio.ensure_future(
                    _fetch_batch_chunk(
                        "/a-share/prices/historical-batch",
                        a_shares[idx : idx + 10],
                        a_start,
                        adjust,
                        True,
                    )
                )
            )
        if end_date >= min_5y:
            for idx in range(0, len(indices), 10):
                tasks.append(
                    asyncio.ensure_future(
                        _fetch_batch_chunk(
                            "/a-share-index/prices/historical-batch",
                            indices[idx : idx + 10],
                            idx_etf_start,
                            "none",
                            False,
                        )
                    )
                )
            for idx in range(0, len(etfs), 10):
                tasks.append(
                    asyncio.ensure_future(
                        _fetch_batch_chunk(
                            "/fund/market/historical-batch",
                            etfs[idx : idx + 10],
                            idx_etf_start,
                            "qfq",
                            False,
                        )
                    )
                )

        if not tasks:
            return {}

        parts = await asyncio.gather(*tasks, return_exceptions=True)
        merged: dict[str, list[DailyBar]] = {}
        first_exc: Exception | None = None
        for part in parts:
            if isinstance(part, Exception):
                if first_exc is None:
                    first_exc = part
            else:
                merged.update(part)

        if not merged and first_exc is not None:
            raise first_exc
        return merged

    async def fetch_period_bars(
        self,
        symbol: str,
        period: str = "5m",
        count: int = 240,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[dict[str, Any]]:
        """利用扶摇 `/a-share/prices/historical-batch` 原生支持 A 股周线 (`1w`) 与月线 (`1mo`)；分钟级静默移交备源。"""
        period_map = {"week": "1w", "month": "1mo"}
        fuyao_interval = period_map.get(period)
        if fuyao_interval is None:
            raise ProviderUnsupportedError(f"扶摇不提供 {period} 周期 K 线，交由分钟线直连源处理")

        norm = normalize_symbol(symbol, is_index=is_index)
        if is_index or norm.is_index or norm.board.value in ("index", "etf"):
            raise ProviderUnsupportedError("扶摇指数/ETF 周月线交由备源或日线重采样处理")

        today_cn = trading_calendar.today_cn()
        span_days = min(365 * 10 - 5, max(365, count * (9 if period == "week" else 35)))
        start_dt = today_cn - timedelta(days=span_days)
        start_ms, end_ms = _date_range_to_ms(start_dt, today_cn)
        adj_map = {"qfq": "forward", "hfq": "backward", "none": "none"}

        data = await self._request(
            "/a-share/prices/historical-batch",
            {
                "thscodes": norm.standard,
                "interval": fuyao_interval,
                "start": start_ms,
                "end": end_ms,
                "adjust": adj_map.get(adjust, "forward"),
            },
        )
        groups = (data.get("item") or []) if isinstance(data, dict) else []
        rows: list[dict[str, Any]] = []
        for grp in groups:
            if isinstance(grp, dict) and grp.get("item"):
                rows = grp["item"]
                break
        out: list[dict[str, Any]] = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            bar_dt = _parse_fuyao_bar_date(r)
            close_p = _safe_float(r.get("close_price") or r.get("close"))
            if bar_dt is None or close_p <= 0:
                continue
            open_p = _safe_float(r.get("open_price") or r.get("open")) or close_p
            high_p = max(_safe_float(r.get("high_price") or r.get("high")), open_p, close_p)
            raw_low = _safe_float(r.get("low_price") or r.get("low"))
            low_p = min(raw_low, open_p, close_p) if raw_low > 0 else min(open_p, close_p)
            raw_vol = _safe_float(r.get("volume"))
            raw_amt = _safe_float(r.get("turnover") or r.get("amount"))
            out.append(
                {
                    "time": bar_dt.isoformat(),
                    "open": round(open_p, 4),
                    "high": round(high_p, 4),
                    "low": round(low_p, 4),
                    "close": round(close_p, 4),
                    "volume": _normalize_volume_shares(raw_vol, raw_amt, close_p, adjust=adjust),
                    "amount": round(raw_amt, 2),
                }
            )
        out.sort(key=lambda x: x["time"])
        return out[-count:]
