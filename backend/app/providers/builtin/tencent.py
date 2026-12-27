"""腾讯财经完全免费直连行情适配器（免 Key、高并发、全周期、五档微观盘口底座）。

提供四类完全免密的高可用原生异步接口：
1. `https://qt.gtimg.cn/q=...`：支持高并发分批拉取全市场 5300+ A 股/ETF/指数实时快照 + 完整五档盘口/内外盘；
2. `https://web.ifzq.gtimg.cn/appstock/app/fqkline/get`：日/周/月 K 线直连拉取（支持 qfq/hfq/none）；
3. `https://web.ifzq.gtimg.cn/appstock/app/kline/mkline`：5m / 15m / 30m / 60m 分钟级 K 线直连；
4. `https://web.ifzq.gtimg.cn/appstock/app/minute/query`：当日逐分钟分时与真实累计成交均价线 (VWAP)。
"""

from __future__ import annotations

import asyncio
import math
from datetime import date, datetime
from typing import Any

import httpx

from app.core.calendar import CN_TZ, trading_calendar
from app.core.http import MultiHostRotator, create_direct_async_client, get_json_with_host_failover
from app.core.symbol import (
    CORE_INDICES,
    MarketBoard,
    NormalizedSymbol,
    normalize_symbol,
    safe_float,
    safe_opt_float,
)
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    OrderBookLevel,
    QuoteSnapshot,
)
from app.providers.builtin.market_batches import scan_batches
from app.providers.circuit_breaker import AsyncTokenBucket


class TencentQuoteProvider(BaseDataProvider):
    """腾讯财经免费直连适配器。"""

    provider_id = "tencent"
    short_name = "腾讯"
    has_exchange_time = True
    scan_markets = ("SH", "SZ", "BJ")
    display_name = "腾讯财经高速直连 (qt.gtimg.cn)"
    description = "完全免密的全市场高并发快照、五档盘口、分时VWAP与多周期K线底座"
    priority = 15
    requires_api_key = False
    capabilities = {
        DataCapability.SPOT_QUOTE,
        DataCapability.DAILY_BAR,
        DataCapability.INDEX_DAILY_BAR,
        DataCapability.PERIOD_BAR,
    }

    def __init__(self) -> None:
        self._bucket = AsyncTokenBucket(rate_per_sec=24.0, capacity=48, jitter_sec=0.005)
        # 多节点健康轮换：ifzq.gtimg.cn 无 web.ifzq 501 JS 拦截，sqt.gtimg.cn 作为 qt 镜像备援
        self._spot_rotator = MultiHostRotator(
            ["https://qt.gtimg.cn", "https://sqt.gtimg.cn"],
            cooldown_sec=60.0,
        )
        self._ifzq_rotator = MultiHostRotator(
            ["https://ifzq.gtimg.cn", "https://web.ifzq.gtimg.cn"],
            cooldown_sec=180.0,
        )
        self._client = create_direct_async_client(
            timeout_sec=4.5,
            connect_timeout_sec=1.8,
            max_connections=36,
            max_keepalive_connections=20,
            headers={"Referer": "https://gu.qq.com/"},
        )

    async def _fetch_spot_chunk_text(
        self, chunk_codes: list[str], *, timeout_sec: float = 3.2
    ) -> str:
        """在 qt.gtimg.cn 与 sqt.gtimg.cn 之间自动故障转移拉取腾讯盘口原文。"""
        query_path = f"/q={','.join(chunk_codes)}"
        last_exc: Exception | None = None
        for idx, host in enumerate(self._spot_rotator.ordered_hosts()):
            try:
                resp = await self._client.get(
                    f"{host}{query_path}",
                    timeout=httpx.Timeout(timeout_sec, connect=1.5),
                )
                resp.raise_for_status()
                text = resp.content.decode("gbk", errors="ignore")
                if "=" not in text:
                    raise ValueError(f"腾讯盘口返回空或非法正文 ({host})")
                self._spot_rotator.mark_success(host)
                return text
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                self._spot_rotator.mark_failure(host)
                if idx == 0:
                    await asyncio.sleep(0.06)
        raise last_exc or RuntimeError("腾讯实时行情全部镜像节点不可用")

    def _parse_quote_chunk(
        self, text: str, norm_map: dict[str, NormalizedSymbol]
    ) -> list[QuoteSnapshot]:
        snapshots: list[QuoteSnapshot] = []
        now_dt = datetime.now(CN_TZ)
        for line in text.strip().splitlines():
            if "=" not in line or '"' not in line:
                continue
            lhs, rhs = line.split("=", 1)
            t_code = lhs.replace("v_", "").strip()
            norm = norm_map.get(t_code)
            if norm is None:
                continue
            body = rhs.strip().strip(";").strip('"')
            parts = body.split("~")
            if len(parts) < 36:
                continue

            name = parts[1].strip()
            raw_price = _to_float(parts[3])
            prev_close = _to_float(parts[4])

            open_p = _to_float(parts[5])
            vol_raw = _to_float(parts[6])
            # 腾讯个股科创板快照的成交量/内外盘以股计，其他已验证股票和 ETF 以手计。
            is_star = norm.board == MarketBoard.STAR
            volume = vol_raw if is_star else vol_raw * 100.0
            outer_vol = _to_opt_float(parts[7]) if len(parts) > 7 else None
            inner_vol = _to_opt_float(parts[8]) if len(parts) > 8 else None

            if is_star:
                outer_vol = outer_vol / 100.0 if outer_vol is not None else None
                inner_vol = inner_vol / 100.0 if inner_vol is not None else None

            # 解析完整买一至买五 (parts[9..18]) 与卖一至卖五 (parts[19..28])，并提取集合竞价二档未匹配量
            bids: list[OrderBookLevel] = []
            asks: list[OrderBookLevel] = []
            bid_sum = 0.0
            ask_sum = 0.0
            unmatched_bid_lots: float | None = None
            unmatched_ask_lots: float | None = None
            if len(parts) > 28 and not norm.is_index:
                for i in range(5):
                    bp = _to_float(parts[9 + i * 2])
                    bv_raw = _to_float(parts[10 + i * 2])
                    bv = round(bv_raw / 100.0, 2) if (is_star and bv_raw > 0) else bv_raw
                    if bp > 0:
                        bids.append(OrderBookLevel(price=bp, volume_lots=bv))
                        bid_sum += bv
                    elif i == 1 and bv > 0 and raw_price <= 0:
                        unmatched_bid_lots = bv
                    ap = _to_float(parts[19 + i * 2])
                    av_raw = _to_float(parts[20 + i * 2])
                    av = round(av_raw / 100.0, 2) if (is_star and av_raw > 0) else av_raw
                    if ap > 0:
                        asks.append(OrderBookLevel(price=ap, volume_lots=av))
                        ask_sum += av
                    elif i == 1 and av > 0 and raw_price <= 0:
                        unmatched_ask_lots = av

            # 09:15-09:25 集合竞价未撮合期 raw_price 为 0，优先回退买一/卖一虚拟撮合价，绝不直接覆写为昨收导致涨跌幅归零
            price = raw_price
            substituted_auction_px = False
            if price <= 0:
                if bids and bids[0].price > 0:
                    price = bids[0].price
                    substituted_auction_px = True
                elif asks and asks[0].price > 0:
                    price = asks[0].price
                    substituted_auction_px = True
                elif open_p > 0:
                    price = open_p
                    substituted_auction_px = True
                elif prev_close > 0:
                    price = prev_close
            if price <= 0:
                continue

            committee_ratio: float | None = None
            if bid_sum + ask_sum > 0:
                committee_ratio = round((bid_sum - ask_sum) / (bid_sum + ask_sum) * 100.0, 2)

            amount = 0.0
            if len(parts) > 35 and "/" in parts[35]:
                seg = parts[35].split("/")
                if len(seg) >= 3:
                    amount = _to_float(seg[2])
            if amount <= 0 and len(parts) > 37:
                amount = _to_float(parts[37]) * 10_000.0

            high_p = _to_float(parts[33]) if len(parts) > 33 else 0.0
            low_p = _to_float(parts[34]) if len(parts) > 34 else 0.0
            if substituted_auction_px and prev_close > 0:
                change = round(price - prev_close, 4)
                pct_chg = round(change / prev_close * 100.0, 2)
            else:
                change = _to_float(parts[31]) if len(parts) > 31 else round(price - prev_close, 4)
                pct_chg = (
                    _to_float(parts[32])
                    if len(parts) > 32
                    else (round((price - prev_close) / prev_close * 100.0, 2) if prev_close > 0 else 0.0)
                )

            quote_dt = trading_calendar.effective_quote_datetime(now_dt)
            exchange_timestamp = None
            if len(parts) > 30:
                raw_ts = parts[30].strip()
                digits_ts = "".join(ch for ch in raw_ts if ch.isdigit())
                if len(digits_ts) >= 14:
                    try:
                        y_i = int(digits_ts[:4])
                        m_i = int(digits_ts[4:6])
                        d_i = int(digits_ts[6:8])
                        hh_s = digits_ts[8:10]
                        mm_s = digits_ts[10:12]
                        ss_s = digits_ts[12:14]
                        exchange_timestamp = datetime(
                            y_i, m_i, d_i, int(hh_s), int(mm_s), int(ss_s), tzinfo=CN_TZ
                        )
                        quote_dt = (
                            exchange_timestamp.replace(hour=15, minute=0, second=0)
                            if f"{hh_s}{mm_s}{ss_s}" > "150000"
                            else exchange_timestamp
                        )
                    except ValueError:
                        pass

            # Tencent qt.gtimg.cn 字段规范：parts[39] 为滚动市盈率 PE(TTM)，与同花顺扶摇 pe_ttm 一致
            pe_val = (
                (_to_opt_float(parts[39]) if len(parts) > 39 else None)
                or (_to_opt_float(parts[52]) if len(parts) > 52 else None)
            )

            snapshots.append(
                QuoteSnapshot(
                    symbol=norm.standard,
                    name=name or norm.standard,
                    price=price,
                    prev_close=prev_close,
                    open=open_p,
                    high=high_p,
                    low=low_p,
                    change=change,
                    pct_chg=pct_chg,
                    volume=volume,
                    amount=amount,
                    turnover_rate=_to_opt_float(parts[38]) if len(parts) > 38 else None,
                    pe_ttm=pe_val,
                    circ_mv=_to_opt_float(parts[44]) if len(parts) > 44 else None,
                    total_mv=_to_opt_float(parts[45]) if len(parts) > 45 else None,
                    pb=_to_opt_float(parts[46]) if len(parts) > 46 else None,
                    volume_ratio=_to_opt_float(parts[49]) if len(parts) > 49 else None,
                    bid1_price=bids[0].price if bids else (_to_opt_float(parts[9]) if len(parts) > 9 else None),
                    ask1_price=asks[0].price if asks else (_to_opt_float(parts[19]) if len(parts) > 19 else None),
                    outer_vol=outer_vol,
                    inner_vol=inner_vol,
                    committee_ratio=committee_ratio,
                    up_limit=_to_opt_float(parts[47]) if len(parts) > 47 else None,
                    down_limit=_to_opt_float(parts[48]) if len(parts) > 48 else None,
                    auction_unmatched_bid_lots=unmatched_bid_lots,
                    auction_unmatched_ask_lots=unmatched_ask_lots,
                    has_orderbook=bool(bids or asks),
                    bids=bids,
                    asks=asks,
                    source=self.provider_id,
                    updated_at=quote_dt,
                    exchange_timestamp=exchange_timestamp,
                )
            )
        return snapshots

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        """小批量保留原盘口路径，大批量走受控并发扫描。"""
        norm_map: dict[str, NormalizedSymbol] = {}
        for s in symbols:
            try:
                is_idx = s.strip().upper() in CORE_INDICES or s.strip().startswith("399")
                n = normalize_symbol(s, is_index=is_idx)
                norm_map[n.tencent_code] = n
            except ValueError:
                continue

        t_codes = list(norm_map.keys())
        if not t_codes:
            return []

        if len(t_codes) <= 240:
            results: list[QuoteSnapshot] = []
            for i in range(0, len(t_codes), 80):
                ch = t_codes[i:i+80]
                await self._bucket.acquire()
                text = await self._fetch_spot_chunk_text(ch, timeout_sec=3.5)
                results.extend(self._parse_quote_chunk(text, norm_map))
            return results

        async def fetch(ch: list[str]) -> str:
            await self._bucket.acquire()
            return await self._fetch_spot_chunk_text(ch, timeout_sec=3.0)

        return await scan_batches(t_codes, fetch, lambda body: self._parse_quote_chunk(body, norm_map))

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[DailyBar]:
        """从腾讯免费 K 线端点拉取历史日 K（支持 qfq/hfq/none 三种复权模式）。"""
        norm = normalize_symbol(symbol, is_index=is_index)
        t_code = norm.tencent_code
        days_span = max(60, int((end_date - start_date).days * 0.75) + 40)
        count = min(days_span, 640)

        await self._bucket.acquire()
        adjust_mode = "" if (is_index or adjust == "none") else adjust
        params = {"param": f"{t_code},day,{start_date.isoformat()},{end_date.isoformat()},{count},{adjust_mode}"}
        payload = await get_json_with_host_failover(
            self._client,
            self._ifzq_rotator,
            "/appstock/app/fqkline/get",
            params=params,
            per_try_timeout=3.8,
            max_attempts=2,
        )

        stock_node = (payload.get("data") or {}).get(t_code) or {}
        key_pref = f"{adjust_mode}day" if adjust_mode else "day"
        raw_rows = stock_node.get(key_pref) or stock_node.get("day") or []
        return self._parse_kline_rows(
            norm.standard,
            raw_rows,
            start_date=start_date,
            end_date=end_date,
            adjust=adjust_mode or "none",
        )

    async def fetch_period_bars(
        self,
        symbol: str,
        period: str = "5m",
        count: int = 240,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[dict[str, Any]]:
        """获取分时(1m含VWAP均价线)、分钟线(5m/15m/30m/60m)或周/月线数据（OPT-13）。"""
        norm = normalize_symbol(symbol, is_index=is_index)
        t_code = norm.tencent_code
        await self._bucket.acquire()

        # 1. 当日分时 + 真实累计 VWAP 均价线（优先走 ifzq.gtimg.cn 避开 web.ifzq 501 JS 拦截）
        if period == "1m":
            payload = await get_json_with_host_failover(
                self._client,
                self._ifzq_rotator,
                "/appstock/app/minute/query",
                params={"code": t_code},
                per_try_timeout=3.5,
                max_attempts=2,
            )
            node = (payload.get("data") or {}).get(t_code) or {}
            min_data = (node.get("data") or {}).get("data") or []
            today_cn = trading_calendar.effective_data_trading_day()
            trade_dt = str((node.get("data") or {}).get("date") or today_cn.strftime("%Y%m%d"))
            fmt_dt = (
                f"{trade_dt[:4]}-{trade_dt[4:6]}-{trade_dt[6:8]}"
                if len(trade_dt) == 8
                else today_cn.isoformat()
            )

            out: list[dict[str, Any]] = []
            prev_cum_shares = 0.0
            prev_cum_amt = 0.0
            prev_px: float | None = None
            is_star_sym = norm.standard.startswith(("688", "689"))
            for raw_line in min_data:
                # 格式: "0930 1510.00 1234 186334000.00" (主板 seg[2] 为累计手数，科创板 688 seg[2] 为累计股数)
                seg = str(raw_line).strip().split()
                if len(seg) < 3:
                    continue
                hhmm = seg[0].zfill(4)
                if not (("0930" <= hhmm <= "1130") or ("1300" <= hhmm <= "1500")):
                    continue
                px = _to_float(seg[1])
                cum_raw = _to_float(seg[2])
                if px <= 0:
                    continue
                vol_mult = 1.0 if is_star_sym else 100.0
                if not norm.is_index and len(seg) >= 4 and _to_float(seg[3]) > 0 and cum_raw > 0:
                    cum_amt = _to_float(seg[3])
                    cand_shares_vwap = cum_amt / cum_raw
                    cand_lots_vwap = cum_amt / (cum_raw * 100.0)
                    vol_mult = (
                        1.0
                        if abs(cand_shares_vwap / px - 1.0) < abs(cand_lots_vwap / px - 1.0)
                        else 100.0
                    )
                elif len(seg) >= 4 and _to_float(seg[3]) > 0:
                    cum_amt = _to_float(seg[3])
                else:
                    cum_amt = 0.0 if norm.is_index else (cum_raw * vol_mult * px)
                cum_shares = cum_raw * vol_mult
                delta_vol = max(0.0, cum_shares - prev_cum_shares)
                delta_amt = max(0.0, cum_amt - prev_cum_amt)
                o_px = prev_px if prev_px is not None else px
                row_item: dict[str, Any] = {
                    "time": f"{fmt_dt} {hhmm[:2]}:{hhmm[2:]}",
                    "open": o_px,
                    "high": max(o_px, px),
                    "low": min(o_px, px),
                    "close": px,
                    "volume": delta_vol,
                    "amount": delta_amt,
                }
                if not norm.is_index:
                    raw_vwap = (
                        cum_amt / cum_shares
                        if cum_shares > 0 and cum_amt > 0
                        else px
                    )
                    row_item["vwap"] = round(
                        raw_vwap if (0.70 * px <= raw_vwap <= 1.30 * px) else px, 4
                    )
                out.append(row_item)
                prev_cum_shares = cum_shares
                prev_cum_amt = cum_amt
                prev_px = px
            return out

        # 2. 分钟级 K 线 (5m / 15m / 30m / 60m)：优先直连新浪 json_v2 分钟线通道（免重定向、百毫秒级 JSON），腾讯 mkline 作备源
        if period in ("5m", "15m", "30m", "60m"):
            scale_num = period.replace("m", "")
            sina_url = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
            try:
                resp_s = await self._client.get(
                    sina_url,
                    params={
                        "symbol": t_code,
                        "scale": scale_num,
                        "ma": "no",
                        "datalen": str(min(count, 320)),
                    },
                    headers={"Referer": "https://finance.sina.com.cn"},
                    timeout=httpx.Timeout(2.2, connect=1.2),
                )
                resp_s.raise_for_status()
                s_rows = resp_s.json()
                if isinstance(s_rows, list) and s_rows:
                    out_sina: list[dict[str, Any]] = []
                    for sr in s_rows:
                        if not isinstance(sr, dict):
                            continue
                        day_str = str(sr.get("day") or "").strip()[:16]
                        o_p = _to_float(sr.get("open"))
                        h_p = _to_float(sr.get("high"))
                        l_p = _to_float(sr.get("low"))
                        c_p = _to_float(sr.get("close"))
                        vol_sh = _to_float(sr.get("volume"))
                        if not day_str or c_p <= 0:
                            continue
                        out_sina.append(
                            {
                                "time": day_str,
                                "open": o_p,
                                "high": h_p,
                                "low": l_p,
                                "close": c_p,
                                "volume": vol_sh,
                                "amount": safe_opt_float(sr.get("amount")),
                            }
                        )
                    if out_sina:
                        return out_sina
            except Exception:  # noqa: BLE001
                pass

            m_code = f"m{scale_num}"
            payload = await get_json_with_host_failover(
                self._client,
                self._ifzq_rotator,
                "/appstock/app/kline/mkline",
                params={"param": f"{t_code},{m_code},,{min(count, 320)}"},
                per_try_timeout=3.5,
                max_attempts=2,
            )
            node = (payload.get("data") or {}).get(t_code) or {}
            rows = node.get(m_code) or []
            out_min: list[dict[str, Any]] = []
            for r in rows:
                if not isinstance(r, list) or len(r) < 6:
                    continue
                raw_ts = str(r[0]).strip()
                # 格式: "202611241030" -> "2026-11-24 10:30"
                fmt_ts = (
                    f"{raw_ts[:4]}-{raw_ts[4:6]}-{raw_ts[6:8]} {raw_ts[8:10]}:{raw_ts[10:12]}"
                    if len(raw_ts) >= 12
                    else raw_ts
                )
                o_p, c_p, h_p, l_p = _to_float(r[1]), _to_float(r[2]), _to_float(r[3]), _to_float(r[4])
                vol_sh = _to_float(r[5]) if norm.standard.startswith(("688", "689")) else _to_float(r[5]) * 100.0
                if c_p <= 0:
                    continue
                out_min.append(
                    {
                        "time": fmt_ts,
                        "open": o_p,
                        "high": h_p,
                        "low": l_p,
                        "close": c_p,
                        "volume": vol_sh,
                        "amount": None,
                    }
                )
            return out_min

        # 3. 周线 / 月线 (week / month)
        if period in ("week", "month"):
            adjust_mode = "" if (is_index or adjust == "none") else adjust
            payload = await get_json_with_host_failover(
                self._client,
                self._ifzq_rotator,
                "/appstock/app/fqkline/get",
                params={"param": f"{t_code},{period},,,{min(count, 260)},{adjust_mode}"},
                per_try_timeout=3.8,
                max_attempts=2,
            )
            node = (payload.get("data") or {}).get(t_code) or {}
            key_pref = f"{adjust_mode}{period}" if adjust_mode else period
            raw_rows = node.get(key_pref) or node.get(period) or []
            daily_like = self._parse_kline_rows(norm.standard, raw_rows, adjust=adjust_mode or "none")
            return [
                {
                    "time": b.trade_date.isoformat(),
                    "open": b.open,
                    "high": b.high,
                    "low": b.low,
                    "close": b.close,
                    "volume": b.volume,
                    "amount": b.amount,
                }
                for b in daily_like
            ]

        raise ValueError(f"不支持的 K 线周期: {period}")

    @staticmethod
    def _parse_kline_rows(
        std_symbol: str,
        raw_rows: list[Any],
        start_date: date | None = None,
        end_date: date | None = None,
        adjust: str = "qfq",
    ) -> list[DailyBar]:
        bars: list[DailyBar] = []
        prev_close: float | None = None
        for row in raw_rows:
            if not isinstance(row, list) or len(row) < 6:
                continue
            dt_str = str(row[0])[:10]
            try:
                bar_date = date.fromisoformat(dt_str)
            except ValueError:
                continue
            if (start_date and bar_date < start_date) or (end_date and bar_date > end_date):
                prev_close = _to_float(row[2])
                continue
            open_p = _to_float(row[1])
            close_p = _to_float(row[2])
            high_p = _to_float(row[3])
            low_p = _to_float(row[4])
            vol_hands = _to_float(row[5])
            if close_p <= 0 or open_p <= 0:
                continue
            pct = (
                round((close_p - prev_close) / prev_close * 100.0, 2)
                if prev_close and prev_close > 0
                else None
            )
            prev_close = close_p
            is_star = std_symbol.startswith(("688", "689"))
            is_idx = std_symbol in CORE_INDICES
            # W1-04：腾讯 fqkline row[8] 为不复权真实成交额（万元）；科创板(688/689) row[5] 固定为股数，普通 A 股为手数
            raw_amt_wan = _to_float(row[8]) if len(row) > 8 else 0.0
            if raw_amt_wan > 0:
                real_amount = round(raw_amt_wan * 10_000.0, 2)
                if is_star:
                    # 科创板腾讯日K固定为股数，前复权因子 >1.99 时严禁误乘 100
                    volume_shares = vol_hands
                elif is_idx or adjust == "hfq":
                    # 指数与后复权场景下 close_p 与成交额量纲失真，严格按源规则处理
                    volume_shares = vol_hands * 100.0
                elif vol_hands > 0 and close_p > 0:
                    est_shares = real_amount / close_p
                    if est_shares > 0:
                        log_1 = abs(math.log10(est_shares / vol_hands))
                        log_100 = abs(math.log10(est_shares / (vol_hands * 100.0)))
                        volume_shares = vol_hands if log_1 < log_100 else vol_hands * 100.0
                    else:
                        volume_shares = vol_hands * 100.0
                else:
                    volume_shares = vol_hands * 100.0
            else:
                volume_shares = vol_hands if is_star else vol_hands * 100.0
                real_amount = None
            bars.append(
                DailyBar(
                    symbol=std_symbol,
                    trade_date=bar_date,
                    open=open_p,
                    high=high_p,
                    low=low_p,
                    close=close_p,
                    volume=volume_shares,
                    amount=real_amount,
                    pct_chg=pct,
                    turnover_rate=None,
                    adj_factor=1.0,
                )
            )
        return bars

    async def fetch_intraday_ticks(
        self, symbol: str, limit: int = 50
    ) -> tuple[list[dict[str, Any]], str]:
        """拉取当日最新分时逐笔成交明细（东财 push2ex 优先 + 腾讯 detail 备源，零付费零伪造，DATA-COMP-02）。"""
        norm = normalize_symbol(symbol)
        if norm.is_index:
            return [], "index_no_ticks"

        # 通道 1：东方财富免费公开分笔成交 JSON（按时间倒序取最新 N 笔）
        em_market = 1 if norm.exchange == "SH" else 0
        em_id = f"{norm.code}{1 if norm.exchange == 'SH' else 2}"
        try:
            await self._bucket.acquire()
            resp = await self._client.get(
                "https://push2ex.eastmoney.com/getStockFenShi",
                params={
                    "pagesize": str(min(max(limit, 20), 100)),
                    "ut": "7eea3edcaed734bea9cbfc24409ed989",
                    "dpt": "wzfscj",
                    "pageindex": "0",
                    "id": em_id,
                    "sort": "2",
                    "ft": "1",
                    "code": norm.code,
                    "market": str(em_market),
                },
                headers={"Referer": "https://quote.eastmoney.com/"},
                timeout=httpx.Timeout(3.2, connect=1.5),
            )
            if resp.status_code == 200 and resp.text.startswith("{"):
                data_node = resp.json().get("data") or {}
                raw_list = data_node.get("data") or []
                ticks: list[dict[str, Any]] = []
                is_star_board = norm.standard.startswith(("688", "689"))
                for row in raw_list[:limit]:
                    t_raw = str(row.get("t") or "").zfill(6)
                    t_fmt = f"{t_raw[:2]}:{t_raw[2:4]}:{t_raw[4:6]}" if len(t_raw) >= 6 else t_raw
                    px = _to_float(row.get("p")) / 1000.0
                    raw_v = _to_float(row.get("v"))
                    bs_code = int(row.get("bs") or 4)
                    side = "B" if bs_code == 2 else ("S" if bs_code == 1 else "N")
                    if px <= 0 or raw_v <= 0:
                        continue
                    # 东财 getStockFenShi 对科创板 688 返回股数，其余板块返回手数
                    if is_star_board:
                        vol_lots = max(1, int(round(raw_v / 100.0)))
                        amt = round(px * raw_v, 2)
                    else:
                        vol_lots = int(round(raw_v))
                        amt = round(px * raw_v * 100.0, 2)
                    ticks.append(
                        {
                            "time": t_fmt,
                            "price": round(px, 3),
                            "volume_lots": vol_lots,
                            "amount": amt,
                            "side": side,
                            "is_after_hours": t_fmt >= "15:01:00",
                            "is_large": amt >= 1_000_000.0,
                            "is_super_large": amt >= 5_000_000.0,
                        }
                    )
                if ticks:
                    return ticks, "eastmoney_tick"
        except Exception:  # noqa: BLE001
            pass

        # 通道 2：腾讯财经分笔明细公开端点
        try:
            await self._bucket.acquire()
            resp_t = await self._client.get(
                "https://stock.gtimg.cn/data/index.php",
                params={"appn": "detail", "action": "data", "c": norm.tencent_code, "p": "0"},
                timeout=httpx.Timeout(3.2, connect=1.5),
            )
            if resp_t.status_code == 200:
                text = resp_t.content.decode("gbk", errors="ignore")
                if '"' in text:
                    inner = text.split('"', 1)[1].rsplit('"', 1)[0]
                    rows = [r for r in inner.split("|") if "/" in r]
                    ticks_t: list[dict[str, Any]] = []
                    for r in reversed(rows[-limit:]):
                        parts = r.split("/")
                        if len(parts) < 7:
                            continue
                        t_fmt = parts[1].strip()
                        px = _to_float(parts[2])
                        vol_lots = int(_to_float(parts[4]))
                        amt = _to_float(parts[5])
                        if amt <= 0 and px > 0 and vol_lots > 0:
                            amt = round(px * vol_lots * 100.0, 2)
                        raw_side = parts[6].strip().upper()
                        side = "B" if raw_side == "B" else ("S" if raw_side == "S" else "N")
                        if px <= 0 or vol_lots <= 0:
                            continue
                        ticks_t.append(
                            {
                                "time": t_fmt,
                                "price": round(px, 3),
                                "volume_lots": vol_lots,
                                "amount": round(amt, 2),
                                "side": side,
                                "is_large": amt >= 1_000_000.0,
                                "is_super_large": amt >= 5_000_000.0,
                            }
                        )
                    if ticks_t:
                        return ticks_t, "tencent_tick"
        except Exception:  # noqa: BLE001
            pass

        return [], "unavailable"

    async def close(self) -> None:
        await self._client.aclose()


def _to_float(val: Any) -> float:
    return safe_float(val, 0.0)


def _to_opt_float(val: Any) -> float | None:
    return safe_opt_float(val, zero_as_none=True)
