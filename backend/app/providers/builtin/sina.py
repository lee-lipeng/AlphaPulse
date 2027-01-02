"""新浪财经极速直连行情与基金实时估值适配器（爱盯盘 / LeekFund 核心同源底座）。

整合高稳定性的新浪公开 CDN 数据通道：
1. 新浪财经 `https://hq.sinajs.cn/list=...`：
   - 百只股票/ETF/指数五档盘口快照单次 20~50ms 极速响应，含竞价时段买一匹配参考价回退；
   - `CN_MarketDataService.getKLineData`：毫秒级返回 5m/15m/30m/60m/日/周 K 线 JSON；
2. 基金实时估值通道 `fu_{code}` / `f_{code}` / `s_sh|sz{code}`：
   - 单次 HTTP 请求批量获取数十只场外公募与场内 ETF/LOF 的盘中实时估算净值 (`gsz`) 与估算涨跌幅 (`gszzl`)。
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Any

from app.core.calendar import CN_TZ, trading_calendar
from app.core.http import create_direct_async_client
from app.core.symbol import (
    CORE_INDICES,
    MarketBoard,
    NormalizedSymbol,
    normalize_symbol,
    safe_opt_float,
)
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    OrderBookLevel,
    ProviderUnsupportedError,
    QuoteSnapshot,
    fixed_price_turnover,
    is_call_auction_unmatched_book,
)
from app.providers.builtin.market_batches import scan_batches
from app.providers.circuit_breaker import AsyncTokenBucket


class SinaQuoteProvider(BaseDataProvider):
    """新浪财经 + 天天基金高速免密直连适配器。"""

    provider_id = "sina"
    short_name = "新浪"
    has_exchange_time = True
    scan_markets = ("SH", "SZ", "BJ")
    precise_turnover_markets = ("SH", "SZ")
    display_name = "新浪财经极速直连 (hq.sinajs.cn)"
    description = "爱盯盘同款高速五档盘口、多周期K线与天天基金实时估值冗余底座"
    priority = 20
    requires_api_key = False
    capabilities = {
        DataCapability.SPOT_QUOTE,
        DataCapability.DAILY_BAR,
        DataCapability.INDEX_DAILY_BAR,
        DataCapability.PERIOD_BAR,
    }

    def __init__(self) -> None:
        self._bucket = AsyncTokenBucket(rate_per_sec=18.0, capacity=36, jitter_sec=0.01)
        self._client = create_direct_async_client(
            timeout_sec=5.0,
            connect_timeout_sec=2.0,
            max_connections=32,
            max_keepalive_connections=16,
            headers={"Referer": "https://finance.sina.com.cn"},
        )

    def _parse_hq_lines(
        self, text: str, norm_map: dict[str, NormalizedSymbol]
    ) -> list[QuoteSnapshot]:
        out: list[QuoteSnapshot] = []
        now_dt = datetime.now(CN_TZ)

        for line in text.strip().splitlines():
            if "=" not in line or '"' not in line:
                continue
            lhs, rhs = line.split("=", 1)
            s_code = lhs.split("hq_str_")[-1].strip()
            norm = norm_map.get(s_code)
            if norm is None:
                continue
            body = rhs.strip().strip(";").strip('"')
            if not body:
                continue
            fields = body.split(",")
            if len(fields) < 10:
                continue

            name = fields[0].strip() or norm.standard
            open_p = _to_f(fields[1])
            prev_close = _to_f(fields[2])
            raw_price_val = _to_f(fields[3])
            price = raw_price_val
            high_p = _to_f(fields[4])
            low_p = _to_f(fields[5])
            bid1_ref = _to_f(fields[6]) if len(fields) > 6 else 0.0

            # 09:15-09:25 集合竞价未撮合时段 price 为 0，取买一虚拟匹配参考价或昨收，对齐爱盯盘竞价体验
            if price <= 0:
                price = bid1_ref if bid1_ref > 0 else prev_close
            if price <= 0:
                continue

            raw_vol = _to_f(fields[8])
            # 上证指数(sh000xxx)在新浪接口中 fields[8] 单位为手(百股)，其余个股/深指均为股
            is_sh_idx = norm.is_index and norm.exchange.value == "SH"
            volume = raw_vol * 100.0 if is_sh_idx else raw_vol
            amount = _to_f(fields[9])

            bids: list[OrderBookLevel] = []
            asks: list[OrderBookLevel] = []
            bid_sum = 0.0
            ask_sum = 0.0
            cand_unmatched_bid: float | None = None
            cand_unmatched_ask: float | None = None
            if not norm.is_index and len(fields) >= 30:
                for i in range(5):
                    bv_shares = _to_f(fields[10 + i * 2])
                    bp = _to_f(fields[11 + i * 2])
                    if bp > 0 and bv_shares > 0:
                        lots = round(bv_shares / 100.0, 2)
                        bids.append(OrderBookLevel(price=bp, volume_lots=lots))
                        bid_sum += lots
                    elif i == 1 and bp <= 0 and bv_shares > 0:
                        cand_unmatched_bid = round(bv_shares / 100.0, 2)
                    av_shares = _to_f(fields[20 + i * 2])
                    ap = _to_f(fields[21 + i * 2])
                    if ap > 0 and av_shares > 0:
                        lots_a = round(av_shares / 100.0, 2)
                        asks.append(OrderBookLevel(price=ap, volume_lots=lots_a))
                        ask_sum += lots_a
                    elif i == 1 and ap <= 0 and av_shares > 0:
                        cand_unmatched_ask = round(av_shares / 100.0, 2)

            committee = (
                round((bid_sum - ask_sum) / (bid_sum + ask_sum) * 100.0, 2)
                if (bid_sum + ask_sum) > 0
                else None
            )
            change = round(price - prev_close, 4) if prev_close > 0 else 0.0
            pct_chg = round(change / prev_close * 100.0, 2) if prev_close > 0 else 0.0

            quote_dt = trading_calendar.effective_quote_datetime(now_dt)
            exchange_timestamp = None
            if len(fields) > 31 and len(fields[30].strip()) == 10 and len(fields[31].strip()) >= 8:
                try:
                    d_str = fields[30].strip()
                    t_str = fields[31].strip()[:8]
                    exchange_timestamp = datetime.fromisoformat(f"{d_str}T{t_str}").replace(tzinfo=CN_TZ)
                    if t_str > "15:00:00":
                        t_str = "15:00:00"
                    quote_dt = datetime.fromisoformat(f"{d_str}T{t_str}").replace(tzinfo=CN_TZ)
                except ValueError:
                    pass

            # D 记录按股、元单列。北交所相同位置另有含义，空串也不能解释为零。
            extra = fields[33].split("|") if len(fields) > 33 else []
            after_hours = None
            if len(extra) == 3 and extra[0] == "D":
                after_hours = fixed_price_turnover(
                    norm, exchange_timestamp, raw_price_val, volume=extra[1], amount=extra[2],
                    source=self.provider_id, volume_step=1, amount_step=0.01,
                )
            unmatched_bid_lots: float | None = None
            unmatched_ask_lots: float | None = None
            if (cand_unmatched_bid is not None or cand_unmatched_ask is not None) and (
                is_call_auction_unmatched_book(
                    raw_price=raw_price_val,
                    bids=bids,
                    asks=asks,
                    exchange_timestamp=exchange_timestamp,
                )
            ):
                unmatched_bid_lots = cand_unmatched_bid
                unmatched_ask_lots = cand_unmatched_ask

            out.append(
                QuoteSnapshot(
                    symbol=norm.standard,
                    name=name,
                    price=price,
                    prev_close=prev_close,
                    open=open_p,
                    high=high_p,
                    low=low_p,
                    change=change,
                    pct_chg=pct_chg,
                    volume=volume,
                    amount=amount,
                    bid1_price=bids[0].price if bids else (bid1_ref if bid1_ref > 0 else None),
                    ask1_price=asks[0].price if asks else (_to_f(fields[7]) or None),
                    committee_ratio=committee,
                    auction_unmatched_bid_lots=unmatched_bid_lots,
                    auction_unmatched_ask_lots=unmatched_ask_lots,
                    has_orderbook=bool(bids or asks),
                    bids=bids,
                    asks=asks,
                    source=self.provider_id,
                    updated_at=quote_dt,
                    exchange_timestamp=exchange_timestamp,
                    turnover_scope="auction_only" if norm.is_a_share else None,
                    volume_step=1 if norm.is_a_share else None,
                    amount_step=0.01 if norm.is_a_share else None,
                    after_hours=after_hours,
                )
            )
        return out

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

        codes = list(norm_map.keys())
        if not codes:
            return []

        if len(codes) <= 270:
            res: list[QuoteSnapshot] = []
            for i in range(0, len(codes), 90):
                ch = codes[i:i+90]
                await self._bucket.acquire()
                resp = await self._client.get(f"https://hq.sinajs.cn/list={','.join(ch)}")
                resp.raise_for_status()
                res.extend(self._parse_hq_lines(resp.content.decode("gbk", errors="ignore"), norm_map))
            return res

        async def fetch(ch: list[str]) -> str:
            await self._bucket.acquire()
            resp = await self._client.get(f"https://hq.sinajs.cn/list={','.join(ch)}", timeout=3.0)
            resp.raise_for_status()
            return resp.content.decode("gbk", errors="ignore")

        return await scan_batches(codes, fetch, lambda body: self._parse_hq_lines(body, norm_map))

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[DailyBar]:
        """获取新浪历史日 K 线（注：新浪 json_v2 默认返回不复权，qfq/hfq 请求优先由腾讯/东财/TDX承接，不复权与指数直出）。"""
        norm = normalize_symbol(symbol, is_index=is_index)
        eff_index = norm.is_index or is_index
        if norm.board == MarketBoard.BSE and not eff_index:
            raise ProviderUnsupportedError("新浪北交所个股日线未包含盘后大宗交易，交由全天口径日线源处理")
        if not eff_index and adjust in ("qfq", "hfq"):
            raise ProviderUnsupportedError("新浪 json_v2 仅提供原始价格，复权日线交由腾讯/东财/TDX处理")

        days_span = max(80, int((end_date - start_date).days * 0.78) + 40)
        await self._bucket.acquire()
        resp = await self._client.get(
            "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData",
            params={
                "symbol": norm.tencent_code,
                "scale": "240",
                "ma": "no",
                "datalen": str(min(1023, days_span)),
            },
        )
        resp.raise_for_status()
        rows = resp.json()
        if not isinstance(rows, list):
            return []

        bars: list[DailyBar] = []
        prev_c: float | None = None
        for r in rows:
            if not isinstance(r, dict):
                continue
            dt_str = str(r.get("day") or "")[:10]
            try:
                b_dt = date.fromisoformat(dt_str)
            except ValueError:
                continue
            c_p = _to_f(r.get("close"))
            o_p = _to_f(r.get("open"))
            if c_p <= 0 or o_p <= 0:
                continue
            if b_dt < start_date or b_dt > end_date:
                prev_c = c_p
                continue
            pct = round((c_p - prev_c) / prev_c * 100.0, 2) if prev_c and prev_c > 0 else None
            prev_c = c_p
            vol = _to_f(r.get("volume"))
            amt = safe_opt_float(r.get("amount"))
            bars.append(
                DailyBar(
                    symbol=norm.standard,
                    trade_date=b_dt,
                    open=o_p,
                    high=_to_f(r.get("high")),
                    low=_to_f(r.get("low")),
                    close=c_p,
                    volume=vol,
                    amount=amt if amt is not None and amt >= 0 else None,
                    pct_chg=pct,
                )
            )
        return bars

    async def fetch_period_bars(
        self,
        symbol: str,
        period: str = "5m",
        count: int = 240,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[dict[str, Any]]:
        norm = normalize_symbol(symbol, is_index=is_index)
        scale_map = {"5m": "5", "15m": "15", "30m": "30", "60m": "60", "week": "1200"}
        scale = scale_map.get(period)
        if scale is None:
            raise ProviderUnsupportedError(f"新浪 getKLineData 暂不支持周期 {period}")

        await self._bucket.acquire()
        resp = await self._client.get(
            "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData",
            params={
                "symbol": norm.tencent_code,
                "scale": scale,
                "ma": "no",
                "datalen": str(min(count, 500)),
            },
        )
        resp.raise_for_status()
        rows = resp.json()
        if not isinstance(rows, list):
            return []
        out: list[dict[str, Any]] = []
        for r in rows[-count:]:
            if not isinstance(r, dict):
                continue
            ts = str(r.get("day") or "").strip()
            ts_fmt = ts[:10] if period == "week" else ts[:16]
            o_p = _to_f(r.get("open"))
            c_p = _to_f(r.get("close"))
            if not ts_fmt or c_p <= 0:
                continue
            vol = _to_f(r.get("volume"))
            amt = safe_opt_float(r.get("amount"))
            out.append(
                {
                    "time": ts_fmt,
                    "open": o_p,
                    "high": _to_f(r.get("high")),
                    "low": _to_f(r.get("low")),
                    "close": c_p,
                    "volume": vol,
                    "amount": amt if amt is not None and amt >= 0 else None,
                }
            )
        return out

    @staticmethod
    def _parse_fund_hq_lines(text: str, clean_codes: list[str]) -> dict[str, dict[str, Any]]:
        """解析新浪 `fu_`/`f_`/`s_sh|sz` 混合基金估值文本行。"""
        raw_kv: dict[str, list[str]] = {}
        for line in text.strip().splitlines():
            if "=" not in line or '"' not in line:
                continue
            lhs, rhs = line.split("=", 1)
            key = lhs.split("hq_str_")[-1].strip()
            body = rhs.strip().strip(";").strip('"')
            if key and body:
                raw_kv[key] = body.split(",")

        out: dict[str, dict[str, Any]] = {}
        for code in clean_codes:
            fu = raw_kv.get(f"fu_{code}")
            if fu and len(fu) >= 8 and _to_f(fu[2]) > 0:
                out[code] = {
                    "code": code,
                    "name": fu[0].strip(),
                    "dwjz": _to_f(fu[3]),
                    "gsz": _to_f(fu[2]),
                    "gszzl": round(_to_f(fu[6]), 2),
                    "gztime": f"{fu[7].strip()} {fu[1].strip()}".strip(),
                }
                continue

            etf_s = raw_kv.get(f"s_sh{code}") or raw_kv.get(f"s_sz{code}")
            if etf_s and len(etf_s) >= 4 and _to_f(etf_s[1]) > 0:
                px = _to_f(etf_s[1])
                chg = _to_f(etf_s[2])
                out[code] = {
                    "code": code,
                    "name": etf_s[0].strip(),
                    "dwjz": round(px - chg, 4) if px > chg else px,
                    "gsz": px,
                    "gszzl": round(_to_f(etf_s[3]), 2),
                    "gztime": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                }
                continue

            f_nav = raw_kv.get(f"f_{code}")
            if f_nav and len(f_nav) >= 5 and _to_f(f_nav[1]) > 0:
                nav = _to_f(f_nav[1])
                prev_nav = _to_f(f_nav[3]) or nav
                pct = round((nav - prev_nav) / prev_nav * 100.0, 2) if prev_nav > 0 else 0.0
                out[code] = {
                    "code": code,
                    "name": f_nav[0].strip(),
                    "dwjz": prev_nav,
                    "gsz": nav,
                    "gszzl": pct,
                    "gztime": f_nav[4].strip(),
                }
        return out

    async def fetch_tiantian_fund_estimates(
        self, codes: list[str]
    ) -> dict[str, dict[str, Any]]:
        """单批极速拉取场外公募基金与场内 ETF/LOF 实时估算净值与涨跌幅（单请求 ~40ms）。"""
        clean_codes: list[str] = []
        query_keys: list[str] = []
        seen: set[str] = set()
        for raw_code in codes:
            clean = raw_code.split(".")[0].strip()
            if len(clean) == 6 and clean.isdigit() and clean not in seen:
                seen.add(clean)
                clean_codes.append(clean)
                query_keys.append(f"fu_{clean}")
                query_keys.append(f"f_{clean}")
                if clean.startswith("5"):
                    query_keys.append(f"s_sh{clean}")
                elif clean.startswith("1"):
                    query_keys.append(f"s_sz{clean}")

        if not query_keys:
            return {}

        merged: dict[str, dict[str, Any]] = {}
        for i in range(0, len(query_keys), 75):
            chunk = query_keys[i : i + 75]
            await self._bucket.acquire()
            resp = await self._client.get(f"https://hq.sinajs.cn/list={','.join(chunk)}", timeout=3.0)
            if resp.status_code == 200:
                txt = resp.content.decode("gbk", errors="ignore")
                merged.update(self._parse_fund_hq_lines(txt, clean_codes))
        return merged

    async def fetch_capital_flows_fast(
        self, ind_map: dict[str, str]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """调用新浪财经官方免反爬 MoneyFlow JSON 接口并发拉取实时行业资金流与个股主力净流入/净流出 Top 榜（~60ms）。"""
        bk_url = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/MoneyFlow.ssl_bkzj_bk"
        gg_url = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/MoneyFlow.ssl_bkzj_ssggzj"

        bk_task = self._client.get(
            bk_url,
            params={"page": "1", "num": "60", "sort": "netamount", "asc": "0", "fenlei": "0"},
            timeout=3.5,
        )
        gg_in_task = self._client.get(
            gg_url,
            params={"page": "1", "num": "60", "sort": "r0_net", "asc": "0", "bankuai": "", "shichang": ""},
            timeout=3.5,
        )
        gg_out_task = self._client.get(
            gg_url,
            params={"page": "1", "num": "60", "sort": "r0_net", "asc": "1", "bankuai": "", "shichang": ""},
            timeout=3.5,
        )
        bk_r, in_r, out_r = await asyncio.gather(bk_task, gg_in_task, gg_out_task, return_exceptions=True)

        sector_flows: list[dict[str, Any]] = []
        if not isinstance(bk_r, BaseException) and bk_r.status_code == 200:
            try:
                rows_bk = bk_r.json()
            except ValueError:
                rows_bk = None
            if isinstance(rows_bk, list):
                for r in rows_bk:
                    if not isinstance(r, dict):
                        continue
                    net_v = _to_f(r.get("netamount"))
                    in_v = _to_f(r.get("inamount"))
                    out_v = _to_f(r.get("outamount"))
                    tot_v = _to_f(r.get("turnover")) or max(1.0, in_v + out_v)
                    ratio_pct = round(_to_f(r.get("ratioamount")) * 100.0, 2)
                    raw_avg_chg = _to_opt_f(r.get("avg_changeratio"))
                    if raw_avg_chg is None:
                        raw_avg_chg = _to_opt_f(r.get("changeratio"))
                    raw_leader = str(r.get("ts_name") or "—").strip()
                    raw_leader_pct = round(_to_f(r.get("ts_changeratio")) * 100.0, 2)
                    # 过滤已退市标的混入领涨锚（如「退市新亿 0.00%」）
                    if "退市" in raw_leader or raw_leader.endswith("退"):
                        raw_leader = "—"
                        raw_leader_pct = 0.0
                    sector_flows.append(
                        {
                            "theme": str(r.get("name") or "").strip(),
                            "sector_type": "industry",
                            "sina_node": str(r.get("category") or ""),
                            "avg_pct_chg": round(raw_avg_chg * 100.0, 2) if raw_avg_chg is not None else None,
                            "main_net_inflow": round(net_v, 2),
                            "main_net_ratio": ratio_pct,
                            "total_amount": round(tot_v, 2),
                            "leader_name": raw_leader,
                            "leader_pct": raw_leader_pct,
                        }
                    )
                sector_flows.sort(key=lambda x: x["main_net_inflow"], reverse=True)

        seen_syms: set[str] = set()
        stock_flows: list[dict[str, Any]] = []
        for resp in (in_r, out_r):
            if isinstance(resp, BaseException) or resp.status_code != 200:
                continue
            try:
                rows_gg = resp.json()
            except ValueError:
                continue
            if not isinstance(rows_gg, list):
                continue
            for r in rows_gg:
                if not isinstance(r, dict):
                    continue
                raw_sym = str(r.get("symbol") or "").strip()
                try:
                    norm = normalize_symbol(raw_sym)
                except ValueError:
                    continue
                # W4-02：排除债券/货基等场内 ETF，避免污染 A 股个股主力资金流排行
                if norm.board == MarketBoard.ETF:
                    continue
                std = norm.standard
                if std in seen_syms:
                    continue
                seen_syms.add(std)
                super_net = _to_f(r.get("r0_net"))
                r1_net_opt = _to_opt_f(r.get("r1_net"))
                r1_in_opt = _to_opt_f(r.get("r1_in"))
                r1_out_opt = _to_opt_f(r.get("r1_out"))
                has_large_detail = (
                    r1_net_opt is not None or r1_in_opt is not None or r1_out_opt is not None
                )
                if r1_net_opt is not None:
                    large_net = r1_net_opt
                elif r1_in_opt is not None or r1_out_opt is not None:
                    large_net = (r1_in_opt or 0.0) - (r1_out_opt or 0.0)
                else:
                    large_net = 0.0
                mid_net = _to_f(r.get("r2_net"))
                small_net = _to_f(r.get("r3_net"))
                main_net = super_net + large_net
                amt = _to_f(r.get("amount"))
                # W1-19：成交额 <= 0 时净占比直接归零，严禁除以 1.0 制造天价百分比
                main_ratio = round(main_net / amt * 100.0, 2) if amt > 0 else 0.0
                pct = round(_to_f(r.get("changeratio")) * 100.0, 2)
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
                        "name": str(r.get("name") or std).strip(),
                        "theme": ind_map.get(std, "A股"),
                        "price": _to_f(r.get("trade")),
                        "pct_chg": pct,
                        "amount": round(amt, 2),
                        "main_net_inflow": round(main_net, 2),
                        "main_net_ratio": main_ratio,
                        "super_large_net": round(super_net, 2) if has_large_detail else None,
                        "large_net": round(large_net, 2),
                        "mid_net": round(mid_net, 2),
                        "retail_net": round(small_net, 2),
                        "divergence_tag": div_tag,
                    }
                )
        return sector_flows, stock_flows

    async def fetch_concept_capital_flows_fast(self, limit: int = 80) -> list[dict[str, Any]]:
        """调用新浪 MoneyFlow 概念板块接口（fenlei=1）作为东财冷却时的真实概念资金流备源。"""
        from app.engines.universe_common import is_noise_concept, select_sector_flow_extremes

        bk_url = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/MoneyFlow.ssl_bkzj_bk"
        in_r, out_r = await asyncio.gather(
            self._client.get(
                bk_url,
                params={"page": "1", "num": "60", "sort": "netamount", "asc": "0", "fenlei": "1"},
                timeout=3.5,
            ),
            self._client.get(
                bk_url,
                params={"page": "1", "num": "40", "sort": "netamount", "asc": "1", "fenlei": "1"},
                timeout=3.5,
            ),
            return_exceptions=True,
        )
        by_theme: dict[str, dict[str, Any]] = {}
        for resp in (in_r, out_r):
            if isinstance(resp, BaseException) or resp.status_code != 200:
                continue
            try:
                rows = resp.json()
            except ValueError:
                continue
            if not isinstance(rows, list):
                continue
            for r in rows:
                if not isinstance(r, dict):
                    continue
                name = str(r.get("name") or "").strip()
                if not name or is_noise_concept(name):
                    continue
                net_v = _to_f(r.get("netamount"))
                in_v = _to_f(r.get("inamount"))
                out_v = _to_f(r.get("outamount"))
                tot_v = _to_f(r.get("turnover")) or max(1.0, in_v + out_v)
                ratio_pct = round(_to_f(r.get("ratioamount")) * 100.0, 2)
                raw_avg_chg = _to_opt_f(r.get("avg_changeratio"))
                if raw_avg_chg is None:
                    raw_avg_chg = _to_opt_f(r.get("changeratio"))
                raw_leader = str(r.get("ts_name") or "—").strip()
                raw_leader_pct = round(_to_f(r.get("ts_changeratio")) * 100.0, 2)
                if "退市" in raw_leader or raw_leader.endswith("退"):
                    raw_leader = "—"
                    raw_leader_pct = 0.0
                row_cf = {
                    "theme": name,
                    "sector_type": "concept",
                    "sina_node": str(r.get("category") or ""),
                    "avg_pct_chg": round(raw_avg_chg * 100.0, 2) if raw_avg_chg is not None else None,
                    "main_net_inflow": round(net_v, 2),
                    "main_net_ratio": ratio_pct,
                    "total_amount": round(tot_v, 2),
                    "leader_name": raw_leader,
                    "leader_pct": raw_leader_pct,
                }
                prev = by_theme.get(name)
                if prev is None or abs(net_v) > abs(prev["main_net_inflow"]):
                    by_theme[name] = row_cf
        return select_sector_flow_extremes(list(by_theme.values()), max(limit, 60))

    async def fetch_sector_members(self, node: str) -> list[str]:
        """用资金榜返回的行业或概念节点取成交额靠前的成分股，避免按板块简称猜测代码。"""
        if not node.startswith(("new_", "gn_")) or not node.replace("_", "").isalnum():
            return []
        await self._bucket.acquire()
        response = await self._client.get(
            "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData",
            params={"node": node, "page": "1", "num": "12", "sort": "amount", "asc": "0", "symbol": "", "_s_r_a": "page"},
            timeout=3.5,
        )
        response.raise_for_status()
        rows = response.json()
        symbols: list[str] = []
        for row in rows if isinstance(rows, list) else ():
            if not isinstance(row, dict) or _to_f(row.get("amount")) <= 0:
                continue
            try:
                symbol = normalize_symbol(str(row.get("symbol") or ""))
            except ValueError:
                continue
            if symbol.is_a_share and symbol.standard not in symbols:
                symbols.append(symbol.standard)
        return symbols

    async def close(self) -> None:
        await self._client.aclose()


def _to_f(val: Any) -> float:
    try:
        return float(val) if val not in (None, "", "-", "--") else 0.0
    except (TypeError, ValueError):
        return 0.0


def _to_opt_f(val: Any) -> float | None:
    if val in (None, "", "-", "--"):
        return None
    try:
        v = float(val)
        return None if v != v else v
    except (TypeError, ValueError):
        return None
