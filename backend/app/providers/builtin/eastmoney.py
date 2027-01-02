"""东方财富多子域名 CDN 轮换异步高速直连适配器（爱盯盘深度行情与专题数据底座）。

核心架构优化：
1. 彻底替换原阻塞式、串行翻 55 页的 AKShare 封装，使用异步 Keep-Alive 连接池 (`trust_env=False`)；
2. 内置 `push2` / `push2his` 多子域名健康度轮换器 (`MultiHostRotator`)，单节点拥堵或重置时毫秒级切备用节点；
3. 支持能力：
   - `SPOT_QUOTE`：小中批量走 `ulist.np/get`（单次 40ms），全市场 5300+ 走 `clist/get` 并发分片（~0.8s）；
   - `SECURITY_LIST`：1 秒内同步全市场沪深京 A 股目录，同时附带 `f100` **真实东财所属行业名称**；
   - `DAILY_BAR` / `INDEX_DAILY_BAR` / `PERIOD_BAR`：直连 `kline/get` 与 `trends2/get`（含真实分时 VWAP 均价）；
   - 专题高速通道：单请求毫秒级获取行业/个股主力资金流 (`clist/get`)、涨跌停四池 (`push2ex`) 与宽基 ETF 实时 `IOPV/份额`。
"""
from __future__ import annotations

import asyncio
import math
from datetime import date, datetime
from typing import Any

import httpx

from app.core.calendar import CN_TZ
from app.core.http import (
    MultiHostRotator,
    Push2CooldownGuard,
    create_direct_async_client,
    get_json_with_host_failover,
    push2_cooldown_guard,
)
from app.core.symbol import (
    CORE_INDICES,
    NormalizedSymbol,
    normalize_symbol,
    normalize_theme_name,
)
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    IntradayTape,
    QuoteSnapshot,
    SecurityInfo,
)
from app.providers.builtin.intraday_ticks import parse_eastmoney_ticks

from .eastmoney_common import _A_SHARE_FS as _A_SHARE_FS
from .eastmoney_common import _EM_UT_FLOW as _EM_UT_FLOW
from .eastmoney_common import _EM_UT_KLINE as _EM_UT_KLINE
from .eastmoney_common import _EM_UT_QUOTE as _EM_UT_QUOTE
from .eastmoney_common import _PUSH2_HOSTS as _PUSH2_HOSTS
from .eastmoney_common import _PUSH2EX_HOSTS as _PUSH2EX_HOSTS
from .eastmoney_common import _PUSH2HIS_HOSTS as _PUSH2HIS_HOSTS
from .eastmoney_common import _SPOT_FIELDS as _SPOT_FIELDS
from .eastmoney_common import _em_num as _em_num
from .eastmoney_common import _em_opt as _em_opt
from .eastmoney_common import _format_hhmmss as _format_hhmmss
from .eastmoney_pools import EastmoneyDirectProviderPoolsMixin


class EastmoneyDirectProvider(
    EastmoneyDirectProviderPoolsMixin,
    BaseDataProvider,
):
    """东方财富专题数据中心与低风控集群直连适配器（push2ex 四池 + datacenter-web 龙虎榜/营业部）。

    架构演进（2026）：
    - 东财 `push2` / `push2his` 行情集群已实施严苛单 IP 封禁，不再作为通用实时盘口/K 线/代码表路由候选，
      通用行情与 K 线全面交由扶摇、腾讯、通达信 7709、新浪、巨潮资讯与 Baostock 稳定承载；
    - 保留并专精东财低风控独立集群：`push2ex.eastmoney.com`（涨跌停四池）、`datacenter-web.eastmoney.com`
      （龙虎榜明细与营业部排行）及 `emappdata.eastmoney.com`（人气榜）；
    - 对历史遗留的 `push2` 专题调用受全局 `push2_cooldown_guard` 保护，遇断连立刻冷却 10 分钟 0ms 跳过。
    """

    provider_id = "eastmoney"
    short_name = "东财专题"
    display_name = "东方财富专题中心 (push2ex / datacenter)"
    description = "聚焦低风控 push2ex 涨跌停四池与 datacenter 龙虎榜/营业部专题，隔离高危 push2 行情限流"
    priority = 80
    requires_api_key = False
    capabilities = {
        DataCapability.LIMIT_UP_POOL,
        DataCapability.INTRADAY_TICKS,
        DataCapability.DRAGON_TIGER,
        DataCapability.CAPITAL_FLOW,
    }

    def __init__(self) -> None:
        self._quote_rotator = MultiHostRotator(_PUSH2_HOSTS, cooldown_sec=30.0)
        self._his_rotator = MultiHostRotator(_PUSH2HIS_HOSTS, cooldown_sec=30.0)
        self._ex_rotator = MultiHostRotator(_PUSH2EX_HOSTS, cooldown_sec=30.0)
        # 限制单 IP 对东财 clist/get 的瞬时并发连接峰值，兼顾 55 页全量拉取速度 (~1.2s) 与防网关重置
        self._clist_sem = asyncio.Semaphore(8)
        # 东财网关对长连接复用会概率性发送 TCP FIN/RST 断连，使用短连接 (`Connection: close`, keepalive=0) 搭配多节点切换最稳
        self._client = create_direct_async_client(
            timeout_sec=5.5,
            connect_timeout_sec=2.0,
            max_connections=48,
            max_keepalive_connections=0,
            headers={
                "Referer": "https://quote.eastmoney.com/",
                "Connection": "close",
            },
        )

    async def fetch_intraday_ticks(self, symbol: str, limit: int = 50) -> IntradayTape:
        """东财返回分笔行情的价格与手数，使用本站短连接，避免闲置连接被重置。"""
        norm = normalize_symbol(symbol)
        shanghai = norm.exchange == "SH"
        response = await self._client.get(
            "https://push2ex.eastmoney.com/getStockFenShi",
            params={
                "pagesize": max(limit, 20), "ut": _EM_UT_KLINE,
                "dpt": "wzfscj", "pageindex": 0, "id": f"{norm.code}{1 if shanghai else 2}",
                "sort": 2, "ft": 1, "code": norm.code, "market": int(shanghai),
            },
            timeout=httpx.Timeout(3.2, connect=1.5),
        )
        response.raise_for_status()
        return parse_eastmoney_ticks(norm, response.json(), limit)

    def _row_to_snapshot(
        self, row: dict[str, Any], norm: NormalizedSymbol, now_dt: datetime
    ) -> QuoteSnapshot | None:
        price = _em_num(row.get("f2"))
        prev_close = _em_num(row.get("f18"))
        bid1 = _em_num(row.get("f31"))
        ask1 = _em_num(row.get("f32"))
        if price <= 0:
            price = bid1 if bid1 > 0 else prev_close
        if price <= 0:
            return None

        vol_lots = _em_num(row.get("f5"))
        # 东财接口中股票/ETF/指数 f5 均为手(100股)
        volume = vol_lots * 100.0
        amount = _em_num(row.get("f6"))
        change = _em_num(row.get("f4")) if row.get("f4") not in (None, "-") else round(price - prev_close, 4)
        pct_chg = (
            _em_num(row.get("f3"))
            if row.get("f3") not in (None, "-")
            else (round(change / prev_close * 100.0, 2) if prev_close > 0 else 0.0)
        )

        total_mv_yuan = _em_opt(row.get("f20"))
        circ_mv_yuan = _em_opt(row.get("f21"))
        # W1-03：东财快照不含买一/卖一挂单量，严禁伪造 volume_lots=0.0 占位盘口导致下游误判涨停炸板
        bids = []
        asks = []

        quote_dt = now_dt
        exchange_timestamp = None
        raw_epoch = _em_opt(row.get("f124"))
        if isinstance(raw_epoch, (int, float)) and raw_epoch > 1_000_000_000:
            try:
                dt_cand = datetime.fromtimestamp(float(raw_epoch), tz=CN_TZ)
                exchange_timestamp = dt_cand
                if dt_cand.time() > datetime.strptime("15:00:00", "%H:%M:%S").time():
                    dt_cand = dt_cand.replace(hour=15, minute=0, second=0, microsecond=0)
                quote_dt = dt_cand
            except (ValueError, OSError, OverflowError):
                quote_dt = now_dt

        return QuoteSnapshot(
            symbol=norm.standard,
            name=str(row.get("f14") or norm.standard).strip(),
            price=price,
            prev_close=prev_close if prev_close > 0 else price,
            open=_em_num(row.get("f17")),
            high=_em_num(row.get("f15")),
            low=_em_num(row.get("f16")),
            change=change,
            pct_chg=pct_chg,
            volume=volume,
            amount=amount,
            turnover_rate=_em_opt(row.get("f8")),
            pe_ttm=_em_opt(row.get("f115")) or _em_opt(row.get("f9")),
            volume_ratio=_em_opt(row.get("f10")),
            pb=_em_opt(row.get("f23")),
            total_mv=round(total_mv_yuan / 1e8, 4) if total_mv_yuan else None,
            circ_mv=round(circ_mv_yuan / 1e8, 4) if circ_mv_yuan else None,
            bid1_price=bid1 if bid1 > 0 else None,
            ask1_price=ask1 if ask1 > 0 else None,
            committee_ratio=_em_opt(row.get("f33")),
            outer_vol=_em_opt(row.get("f34")),
            inner_vol=_em_opt(row.get("f35")),
            bids=bids,
            asks=asks,
            source=self.provider_id,
            updated_at=quote_dt,
            exchange_timestamp=exchange_timestamp,
        )

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        """批量获取实时行情：<=400 只走 ulist.np 单批精确拉取，>400 只走 clist 并发全市场截面。"""
        secid_map: dict[str, NormalizedSymbol] = {}
        code_map: dict[str, NormalizedSymbol] = {}
        for s in symbols:
            try:
                is_idx = s.strip().upper() in CORE_INDICES or s.strip().startswith("399")
                n = normalize_symbol(s, is_index=is_idx)
                secid_map[n.eastmoney_secid] = n
                code_map[n.code] = n
            except ValueError:
                continue

        if not secid_map:
            return []

        now_dt = datetime.now(CN_TZ)
        if len(secid_map) <= 400:
            secids = list(secid_map.keys())
            chunks = [secids[i : i + 90] for i in range(0, len(secids), 90)]
            sem = asyncio.Semaphore(6)

            async def _pull_ulist(ch: list[str]) -> list[QuoteSnapshot]:
                async with sem:
                    payload = await self._push2_get_json(
                        self._quote_rotator,
                        "/api/qt/ulist.np/get",
                        params={
                            "fltt": "2",
                            "invt": "2",
                            "np": "1",
                            "ut": _EM_UT_QUOTE,
                            "fields": _SPOT_FIELDS,
                            "secids": ",".join(ch),
                        },
                        per_try_timeout=3.0,
                    )
                    diff = ((payload.get("data") or {}).get("diff")) or []
                    out_chunk: list[QuoteSnapshot] = []
                    for r in diff:
                        if not isinstance(r, dict):
                            continue
                        key = f"{r.get('f13')}.{str(r.get('f12') or '').zfill(6)}"
                        norm = secid_map.get(key) or code_map.get(str(r.get("f12") or "").zfill(6))
                        if norm is None:
                            continue
                        snap = self._row_to_snapshot(r, norm, now_dt)
                        if snap is not None:
                            out_chunk.append(snap)
                    return out_chunk

            batches = await asyncio.gather(*[_pull_ulist(c) for c in chunks], return_exceptions=True)
            merged: list[QuoteSnapshot] = []
            for b in batches:
                if isinstance(b, list):
                    merged.extend(b)
            return merged

        # 大规模全市场并发分页拉取（优先使用 f13.f12 交易所精准匹配，防止 000001.SH 与 000001.SZ 撞码）
        raw_rows = await self._fetch_full_market_clist_rows(fields=_SPOT_FIELDS)
        results: list[QuoteSnapshot] = []
        for r in raw_rows:
            code = str(r.get("f12") or "").strip().zfill(6)
            mkt = r.get("f13")
            secid_key = f"{mkt}.{code}" if mkt is not None else ""
            norm = secid_map.get(secid_key)
            if norm is None:
                cand = code_map.get(code)
                if cand is not None and not cand.is_index:
                    norm = cand
            if norm is None:
                continue
            snap = self._row_to_snapshot(r, norm, now_dt)
            if snap is not None:
                results.append(snap)
        return results

    async def _push2_get_json(
        self,
        rotator: MultiHostRotator,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        per_try_timeout: float = 3.0,
    ) -> dict[str, Any]:
        """受全局 push2 冷却哨兵保护的东财 push2/push2his 请求（遇断连立即冷却，拒绝反复撞墙）。"""
        push2_cooldown_guard.ensure_ready()
        try:
            data = await get_json_with_host_failover(
                self._client,
                rotator,
                path,
                params=params,
                per_try_timeout=per_try_timeout,
                max_attempts=1,
                fail_fast_on_disconnect=True,
            )
            push2_cooldown_guard.mark_success()
            return data
        except Exception as exc:
            if Push2CooldownGuard.is_disconnect_error(exc):
                push2_cooldown_guard.mark_disconnected(f"{type(exc).__name__}: {exc}")
            raise

    async def _clist_get(self, params: dict[str, Any], per_try_timeout: float = 3.5) -> dict[str, Any]:
        """受并发信号量与全局 push2 冷却哨兵保护的 `clist/get` 调用。"""
        async with self._clist_sem:
            return await self._push2_get_json(
                self._quote_rotator,
                "/api/qt/clist/get",
                params=params,
                per_try_timeout=per_try_timeout,
            )

    async def _fetch_full_market_clist_rows(self, fields: str = _SPOT_FIELDS) -> list[dict[str, Any]]:
        """并发分片拉取东财全市场沪深京 A 股截面原始字典行（东财 clist 单页上限 100 条，55 页全覆盖沪深京）。"""
        page_size = 100
        base_params = {
            "pn": "1",
            "pz": str(page_size),
            "po": "1",
            "np": "1",
            "ut": _EM_UT_QUOTE,
            "fltt": "2",
            "invt": "2",
            "fid": "f12",
            "fs": _A_SHARE_FS,
            "fields": fields,
        }
        first = await self._clist_get(base_params, per_try_timeout=3.5)
        data = first.get("data") or {}
        total = int(data.get("total") or 0)
        first_diff = data.get("diff") or []
        if not first_diff:
            return []

        rows: list[dict[str, Any]] = [r for r in first_diff if isinstance(r, dict)]
        total_pages = min(80, math.ceil(total / page_size))
        if total_pages <= 1:
            return rows

        async def _page(pn: int) -> list[dict[str, Any]]:
            p_data = await self._clist_get({**base_params, "pn": str(pn)}, per_try_timeout=3.5)
            diff = ((p_data.get("data") or {}).get("diff")) or []
            return [r for r in diff if isinstance(r, dict)]

        rest = await asyncio.gather(*[_page(p) for p in range(2, total_pages + 1)], return_exceptions=True)
        for chunk in rest:
            if isinstance(chunk, list):
                rows.extend(chunk)
        return rows

    async def fetch_security_list(self) -> list[SecurityInfo]:
        """高速同步全市场沪深京 A 股证券目录（包含 f100 真实所属行业名称）。"""
        raw_rows = await self._fetch_full_market_clist_rows(fields="f12,f13,f14,f100")
        items: list[SecurityInfo] = []
        seen: set[str] = set()
        for r in raw_rows:
            code = str(r.get("f12") or "").strip().zfill(6)
            name = str(r.get("f14") or "").strip()
            if not code or not name:
                continue
            try:
                norm = normalize_symbol(code)
            except ValueError:
                continue
            if norm.standard in seen:
                continue
            seen.add(norm.standard)
            raw_ind = str(r.get("f100") or "").strip()
            industry = "" if raw_ind in ("-", "--", "None") else raw_ind
            items.append(
                SecurityInfo(
                    symbol=norm.standard,
                    code=norm.code,
                    name=name,
                    exchange=norm.exchange.value,
                    board=norm.board.value,
                    industry=industry,
                    is_st="ST" in name.upper(),
                    is_index=False,
                )
            )
        return items

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[DailyBar]:
        norm = normalize_symbol(symbol, is_index=is_index)
        eff_index = norm.is_index or is_index
        fqt = "0" if (eff_index or adjust == "none") else ("1" if adjust == "qfq" else "2")
        payload = await self._push2_get_json(
            self._his_rotator,
            "/api/qt/stock/kline/get",
            params={
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
                "ut": _EM_UT_KLINE,
                "klt": "101",
                "fqt": fqt,
                "secid": norm.eastmoney_secid,
                "beg": start_date.strftime("%Y%m%d"),
                "end": end_date.strftime("%Y%m%d"),
            },
            per_try_timeout=3.8,
        )
        klines = ((payload.get("data") or {}).get("klines")) or []
        bars: list[DailyBar] = []
        for item in klines:
            seg = str(item).split(",")
            if len(seg) < 9:
                continue
            try:
                b_dt = date.fromisoformat(seg[0][:10])
            except ValueError:
                continue
            o_p, c_p, h_p, l_p = _em_num(seg[1]), _em_num(seg[2]), _em_num(seg[3]), _em_num(seg[4])
            if c_p <= 0 or o_p <= 0:
                continue
            bars.append(
                DailyBar(
                    symbol=norm.standard,
                    trade_date=b_dt,
                    open=o_p,
                    high=h_p,
                    low=l_p,
                    close=c_p,
                    volume=_em_num(seg[5]) * 100.0,
                    amount=_em_num(seg[6]),
                    pct_chg=_em_opt(seg[8]),
                    turnover_rate=_em_opt(seg[10]) if len(seg) > 10 else None,
                    adj_factor=1.0,
                )
            )
        return bars

    async def _fetch_minute_payload(self, secid: str) -> dict[str, Any]:
        payload = await self._push2_get_json(
            self._his_rotator,
            "/api/qt/stock/trends2/get",
            params={
                "fields1": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
                "ut": _EM_UT_KLINE,
                "ndays": "1",
                "iscr": "0",
                "secid": secid,
            },
            per_try_timeout=3.2,
        )
        return payload

    async def fetch_sector_minutes(self, code: str, trade_date: str) -> list[dict[str, Any]]:
        """板块分时与昨收必须同源，且响应代码、日期都要和资金榜匹配。"""
        if not code.startswith("BK") or not code[2:].isdigit():
            return []
        payload = await self._fetch_minute_payload(f"90.{code}")
        data = payload.get("data") or {}
        reference = _em_num(data.get("preClose"))
        if data.get("code") != code or not math.isfinite(reference) or reference <= 0:
            return []
        points = {}
        for raw in data.get("trends") or ():
            fields = str(raw).split(",")
            if len(fields) < 3 or not fields[0].startswith(trade_date + " "):
                continue
            tick, close = fields[0][11:16], _em_num(fields[2])
            if not ("09:30" <= tick <= "11:30" or "13:00" <= tick <= "15:00"):
                continue
            if close > 0 and math.isfinite(close):
                points[tick] = round((close / reference - 1) * 100, 2)
        return [{"tick_time": tick, "avg_pct": pct} for tick, pct in sorted(points.items())]

    async def fetch_sector_members(self, code: str) -> list[str]:
        """按成交额查询资金榜中同一板块的成分，沿用专题通道的限流保护。"""
        if not code.startswith("BK") or not code[2:].isdigit():
            return []
        payload = await self._clist_get({
            "fs": f"b:{code}", "pn": "1", "pz": "12", "po": "1", "np": "1", "ut": _EM_UT_FLOW,
            "fltt": "2", "invt": "2", "fid": "f6", "fields": "f12,f13,f14,f6",
        })
        symbols = []
        for row in (payload.get("data") or {}).get("diff") or ():
            if not isinstance(row, dict) or _em_num(row.get("f6")) <= 0:
                continue
            try:
                norm = normalize_symbol(str(row.get("f12") or ""))
            except ValueError:
                continue
            if norm.is_a_share and norm.standard not in symbols:
                symbols.append(norm.standard)
        return symbols

    async def fetch_period_bars(
        self,
        symbol: str,
        period: str = "5m",
        count: int = 240,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[dict[str, Any]]:
        norm = normalize_symbol(symbol, is_index=is_index)
        eff_index = norm.is_index or is_index

        if period == "1m":
            payload = await self._fetch_minute_payload(norm.eastmoney_secid)
            trends = ((payload.get("data") or {}).get("trends")) or []
            out_1m: list[dict[str, Any]] = []
            for item in trends:
                seg = str(item).split(",")
                if len(seg) < 8:
                    continue
                t_str = seg[0][:16]
                hhmm = t_str[11:16] if len(t_str) >= 16 else ""
                if hhmm and not (("09:30" <= hhmm <= "11:30") or ("13:00" <= hhmm <= "15:00")):
                    continue
                c_p = _em_num(seg[2])
                if c_p <= 0:
                    continue
                vwap = c_p if eff_index else (_em_num(seg[7]) or c_p)
                out_1m.append(
                    {
                        "time": t_str,
                        "open": _em_num(seg[1]) or c_p,
                        "high": _em_num(seg[3]) or c_p,
                        "low": _em_num(seg[4]) or c_p,
                        "close": c_p,
                        "volume": _em_num(seg[5]) * 100.0,
                        "amount": _em_num(seg[6]),
                        "vwap": vwap,
                    }
                )
            return out_1m

        klt_map = {"5m": "5", "15m": "15", "30m": "30", "60m": "60", "week": "102", "month": "103"}
        klt = klt_map.get(period)
        if klt is None:
            raise ValueError(f"不支持的东财周期: {period}")

        fqt = "0" if (eff_index or adjust == "none") else ("1" if adjust == "qfq" else "2")
        payload = await self._push2_get_json(
            self._his_rotator,
            "/api/qt/stock/kline/get",
            params={
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
                "ut": _EM_UT_KLINE,
                "klt": klt,
                "fqt": fqt,
                "secid": norm.eastmoney_secid,
                "lmt": str(min(500, max(60, count))),
                "end": "20500101",
            },
            per_try_timeout=3.5,
        )
        klines = ((payload.get("data") or {}).get("klines")) or []
        out_p: list[dict[str, Any]] = []
        for item in klines[-count:]:
            seg = str(item).split(",")
            if len(seg) < 7:
                continue
            c_p = _em_num(seg[2])
            if c_p <= 0:
                continue
            ts = seg[0][:10] if period in ("week", "month") else seg[0][:16]
            out_p.append(
                {
                    "time": ts,
                    "open": _em_num(seg[1]),
                    "high": _em_num(seg[3]),
                    "low": _em_num(seg[4]),
                    "close": c_p,
                    "volume": _em_num(seg[5]) * 100.0,
                    "amount": _em_num(seg[6]),
                }
            )
        return out_p

    # =========================================================================
    # 业务专题毫秒级异步直连方法（供 ShortTermEngine / NationalEtfEngine 调用）
    # =========================================================================
    async def fetch_etf_iopv_batch(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        """单次 HTTP 请求批量获取宽基 ETF 实时 IOPV(`f441`)、最新份额(`f38`) 与总市值(`f20`)，耗时 ~40ms。"""
        secid_map = {normalize_symbol(s).eastmoney_secid: normalize_symbol(s).standard for s in symbols}
        if not secid_map:
            return {}
        payload = await self._push2_get_json(
            self._quote_rotator,
            "/api/qt/ulist.np/get",
            params={
                "fltt": "2",
                "invt": "2",
                "np": "1",
                "ut": _EM_UT_QUOTE,
                "fields": "f2,f12,f13,f14,f20,f38,f402,f441",
                "secids": ",".join(secid_map.keys()),
            },
            per_try_timeout=3.0,
        )
        diff = ((payload.get("data") or {}).get("diff")) or []
        out: dict[str, dict[str, Any]] = {}
        for r in diff:
            if not isinstance(r, dict):
                continue
            key = f"{r.get('f13')}.{str(r.get('f12') or '').zfill(6)}"
            std = secid_map.get(key)
            if not std:
                continue
            px = _em_num(r.get("f2"))
            iopv = _em_num(r.get("f441")) or px
            prem_pct = round((px - iopv) / iopv * 100.0, 3) if (px > 0 and iopv > 0) else None
            shares = _em_num(r.get("f38"))
            if shares <= 0:
                mv_yuan = _em_num(r.get("f20"))
                shares = (mv_yuan / px) if (mv_yuan > 1e7 and px > 0) else 0.0
            out[std] = {"iopv": iopv, "premium_pct": prem_pct, "shares": shares}
        return out

    async def fetch_capital_flows_fast(
        self, ind_map: dict[str, str]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """3 个单页并发请求（~80ms）直取行业资金流 + 个股主力净流入前100 & 净流出前100，彻底告别 55 页翻页超时。"""
        sec_params = {
            "pn": "1",
            "pz": "100",
            "po": "1",
            "np": "1",
            "ut": _EM_UT_FLOW,
            "fltt": "2",
            "invt": "2",
            "fid": "f62",
            "fs": "m:90 t:2",
            "fields": "f12,f14,f2,f3,f6,f62,f184,f66,f72,f78,f84,f128,f136,f204",
        }
        stk_fields = "f12,f14,f2,f3,f6,f62,f184,f66,f72,f78,f84,f100"
        stk_base = {
            "pn": "1",
            "pz": "100",
            "np": "1",
            "ut": _EM_UT_FLOW,
            "fltt": "2",
            "invt": "2",
            "fid": "f62",
            "fs": _A_SHARE_FS,
            "fields": stk_fields,
        }

        sec_res, stk_in_res, stk_out_res = await asyncio.gather(
            self._clist_get(sec_params, per_try_timeout=3.5),
            self._clist_get({**stk_base, "po": "1"}, per_try_timeout=3.5),
            self._clist_get({**stk_base, "po": "0"}, per_try_timeout=3.5),
            return_exceptions=True,
        )

        sector_by_theme: dict[str, dict[str, Any]] = {}
        if isinstance(sec_res, dict):
            for r in ((sec_res.get("data") or {}).get("diff")) or []:
                if not isinstance(r, dict):
                    continue
                th_clean = normalize_theme_name(str(r.get("f14") or "").strip())
                if not th_clean:
                    continue
                net_v = _em_num(r.get("f62"))
                ratio_v = _em_num(r.get("f184"))
                amt_v = _em_num(r.get("f6")) or (
                    round(abs(net_v) / max(0.01, abs(ratio_v) / 100.0), 2) if ratio_v != 0 else 0.0
                )
                raw_f204 = str(r.get("f204") or "").strip()
                raw_f128 = str(r.get("f128") or "").strip()
                leader_name = raw_f204 or raw_f128 or "—"
                avg_pct = _em_opt(r.get("f3"))
                raw_leader_pct = _em_opt(r.get("f136"))
                if raw_f204 and raw_f128 and raw_f204 != raw_f128:
                    raw_leader_pct = None
                row_sf = {
                    "concept_code": str(r.get("f12") or "").strip(),
                    "theme": th_clean,
                    "avg_pct_chg": round(avg_pct, 2) if avg_pct is not None else None,
                    "main_net_inflow": round(net_v, 2),
                    "main_net_ratio": round(ratio_v, 2),
                    "total_amount": round(amt_v, 2),
                    "leader_name": leader_name,
                    "leader_pct": round(raw_leader_pct, 2) if raw_leader_pct is not None else None,
                }
                prev_sf = sector_by_theme.get(th_clean)
                if prev_sf is None or abs(net_v) > abs(prev_sf["main_net_inflow"]):
                    sector_by_theme[th_clean] = row_sf
        sector_flows = sorted(sector_by_theme.values(), key=lambda x: x["main_net_inflow"], reverse=True)

        seen_syms: set[str] = set()
        stock_flows: list[dict[str, Any]] = []
        for resp_obj in (stk_in_res, stk_out_res):
            if not isinstance(resp_obj, dict):
                continue
            for r in ((resp_obj.get("data") or {}).get("diff")) or []:
                if not isinstance(r, dict):
                    continue
                code = str(r.get("f12") or "").strip().zfill(6)
                if not code:
                    continue
                try:
                    std = normalize_symbol(code).standard
                except ValueError:
                    continue
                if std in seen_syms:
                    continue
                seen_syms.add(std)
                main_net = _em_num(r.get("f62"))
                main_ratio = _em_num(r.get("f184"))
                pct = round(_em_num(r.get("f3")), 2)
                raw_ind = normalize_theme_name(str(r.get("f100") or "").strip())
                theme = (
                    raw_ind
                    if raw_ind and raw_ind not in ("-", "--")
                    else normalize_theme_name(ind_map.get(std, "A股"))
                )
                div_tag = (
                    "涨价出货警示"
                    if pct >= 2.5 and main_net < -2e7 and main_ratio <= -4.0
                    else "逆势吸筹观察"
                    if pct <= -0.8 and main_net > 2e7 and main_ratio >= 5.0
                    else ""
                )
                stock_flows.append(
                    {
                        "symbol": std,
                        "name": str(r.get("f14") or std).strip(),
                        "theme": theme,
                        "price": _em_num(r.get("f2")),
                        "pct_chg": pct,
                        "amount": _em_num(r.get("f6")),
                        "main_net_inflow": round(main_net, 2),
                        "main_net_ratio": round(main_ratio, 2),
                        "super_large_net": round(_em_num(r.get("f66")), 2),
                        "large_net": round(_em_num(r.get("f72")), 2),
                        "mid_net": round(_em_num(r.get("f78")), 2),
                        "retail_net": round(_em_num(r.get("f84")), 2),
                        "divergence_tag": div_tag,
                    }
                )
        return sector_flows, stock_flows
