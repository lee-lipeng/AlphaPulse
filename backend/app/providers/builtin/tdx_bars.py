from __future__ import annotations

import math
import struct
from datetime import date
from itertools import product
from typing import Any

from app.core.symbol import (
    Exchange,
    MarketBoard,
    normalize_symbol,
)
from app.providers.base import (
    DailyBar,
    ProviderUnsupportedError,
)

from .tdx_common import (
    _PERIOD_TO_TDX_CATEGORY,
    _round_half_up,
    tdx_get_price,
)


class TdxNativeProviderBarsMixin:
    @staticmethod
    def _build_bars_pkg(category: int, market: int, code: str, start: int, count: int) -> bytes:
        # 2026-09 新版核心变更：版本标识由 0x01016408 升级为 0x01007b18 (18 7b 00 01)
        return struct.pack(
            "<HIHHHH6sHHHHIIH",
            0x10C,
            0x01007B18,
            0x1C,
            0x1C,
            0x052D,
            market,
            code.encode("ascii")[:6],
            category,
            1,
            start,
            count,
            0,
            0,
            0,
        )

    @staticmethod
    def _parse_bars_resp(resp: bytes, category: int, is_index: bool) -> list[dict[str, Any]]:
        # 指数涨跌家数也可能形似 YYYYMMDD。按整批固定布局解析，失败才尝试无家数格式。
        for head_len, has_counts in product((16, 18, 20, 0), (True, False) if is_index else (False,)):
            if len(resp) <= head_len + 2:
                continue
            body = resp[head_len:]
            (ret_count,) = struct.unpack_from("<H", body, 0)
            if ret_count <= 0 or ret_count > 800:
                continue
            pos = 2
            pre = 0
            out: list[dict[str, Any]] = []
            ok = True
            for _ in range(ret_count):
                if pos + 4 > len(body):
                    ok = False
                    break
                if category < 4 or category in (7, 8) and category != 7:
                    # 注：在 2026 新版中 category 0/1/2/3/8 为分钟级压缩时间，6=周, 7=月, 9=日 为 YYYYMMDD
                    zipday, tminutes = struct.unpack_from("<HH", body, pos)
                    pos += 4
                    year = (zipday >> 11) + 2004
                    month = (zipday % 2048) // 100
                    day = (zipday % 2048) % 100
                    hour = tminutes // 60
                    minute = tminutes % 60
                else:
                    (d_int,) = struct.unpack_from("<I", body, pos)
                    pos += 4
                    year, month, day = d_int // 10000, (d_int // 100) % 100, d_int % 100
                    hour = 15
                    minute = 0

                if not (1990 <= year <= 2035 and 1 <= month <= 12 and 1 <= day <= 31):
                    ok = False
                    break

                try:
                    od, pos = tdx_get_price(body, pos)
                    cd, pos = tdx_get_price(body, pos)
                    hd, pos = tdx_get_price(body, pos)
                    ld, pos = tdx_get_price(body, pos)
                    if pos + 8 > len(body):
                        ok = False
                        break
                    vol_f32, amt_f32 = struct.unpack_from("<ff", body, pos)
                    pos += 8
                    if has_counts:
                        if pos + 4 > len(body):
                            ok = False
                            break
                        pos += 4
                except IndexError:
                    ok = False
                    break

                o_p = (od + pre) / 1000.0
                c_p = (od + pre + cd) / 1000.0
                h_p = (od + pre + hd) / 1000.0
                l_p = (od + pre + ld) / 1000.0
                pre = od + cd + pre
                if c_p <= 0 or o_p <= 0:
                    continue
                # 通达信指数日线以万股报量。个股日线及分时沿用各自的单位。
                unit = 10_000 if is_index and category == 9 else 100
                vol_shares = vol_f32 * unit if math.isfinite(vol_f32) and vol_f32 > 0 else 0.0
                amt_yuan = float(amt_f32) if (amt_f32 == amt_f32 and amt_f32 > 0) else 0.0
                out.append(
                    {
                        "year": year,
                        "month": month,
                        "day": day,
                        "hour": hour,
                        "minute": minute,
                        "date_int": year * 10000 + month * 100 + day,
                        "open": round(o_p, 4),
                        "high": round(h_p, 4),
                        "low": round(l_p, 4),
                        "close": round(c_p, 4),
                        "volume": round(vol_shares, 2),
                        "amount": round(amt_yuan, 2),
                    }
                )
            if ok and out:
                return out
        return []

    async def _fetch_xdxr_events(self, market: int, code: str) -> list[dict[str, Any]]:
        """拉取 0x000F 除权除息事件（无需 0c01 身份，用于通达信桌面端仿射复权计算）。"""
        pkg = bytearray.fromhex("0c1f187600010b000b000f000100")
        pkg.extend(struct.pack("<B6s", market, code.encode("ascii")[:6]))
        resp = await self._pool.execute(bytes(pkg), timeout=3.5)
        for head_len in (16, 18, 0):
            body = resp[head_len:]
            if len(body) < 11:
                continue
            pos = 9
            (num,) = struct.unpack_from("<H", body, pos)
            pos += 2
            if num == 0 or pos + num * 29 > len(body) + 4:
                continue
            events: list[dict[str, Any]] = []
            for _ in range(num):
                if pos + 29 > len(body):
                    break
                pos += 8
                (d_int,) = struct.unpack_from("<I", body, pos)
                pos += 4
                (cat,) = struct.unpack_from("<B", body, pos)
                pos += 1
                if cat == 1 and 19900101 <= d_int <= 20351231:
                    fh, pgj, sg, pg = struct.unpack_from("<ffff", body, pos)
                    events.append(
                        {
                            "date_int": d_int,
                            "fenhong": float(fh) if (fh and math.isfinite(fh)) else 0.0,
                            "peigujia": float(pgj) if (pgj and math.isfinite(pgj)) else 0.0,
                            "songzhuangu": float(sg) if (sg and math.isfinite(sg)) else 0.0,
                            "peigu": float(pg) if (pg and math.isfinite(pg)) else 0.0,
                        }
                    )
                pos += 16
            if events:
                events.sort(key=lambda x: x["date_int"])
                return events
        return []

    @staticmethod
    def _apply_affine_adjust(
        bars: list[dict[str, Any]], events: list[dict[str, Any]], adjust: str, ndigits: int = 2
    ) -> list[dict[str, Any]]:
        """执行与通达信桌面端对齐的仿射复权：`P_adj = round_half_up(A * P_raw + B)`。"""
        if adjust == "none" or not bars or not events:
            return bars

        latest_d = bars[-1]["date_int"]
        evs: list[tuple[int, float, float]] = []
        for e in events:
            if e["date_int"] > latest_d:
                continue
            m = (10.0 + e["songzhuangu"] + e["peigu"]) / 10.0
            c = (e["fenhong"] - e["peigu"] * e["peigujia"]) / 10.0
            evs.append((e["date_int"], m if m else 1.0, c))
        if not evs:
            return bars

        n = len(bars)
        qfq_coeffs: list[tuple[float, float]] = [(1.0, 0.0)] * n
        a, b = 1.0, 0.0
        ei = len(evs) - 1
        for i in range(n - 1, -1, -1):
            cur_d = bars[i]["date_int"]
            for j in range(ei, -1, -1):
                if evs[j][0] > cur_d:
                    m, c = evs[j][1], evs[j][2]
                    a = a / m
                    b = b - a * c
                    ei = j - 1
                else:
                    break
            qfq_coeffs[i] = (a, b)

        a0, b0 = qfq_coeffs[0]
        out: list[dict[str, Any]] = []
        for bar, (qa, qb) in zip(bars, qfq_coeffs, strict=False):
            if adjust == "qfq":
                mul, add = qa, qb
            else:
                mul = (qa / a0) if a0 else 1.0
                add = ((qb - b0) / a0) if a0 else 0.0
            out.append(
                {
                    **bar,
                    "open": _round_half_up(mul * bar["open"] + add, ndigits),
                    "high": _round_half_up(mul * bar["high"] + add, ndigits),
                    "low": _round_half_up(mul * bar["low"] + add, ndigits),
                    "close": _round_half_up(mul * bar["close"] + add, ndigits),
                }
            )
        return out

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[DailyBar]:
        norm = normalize_symbol(symbol, is_index=is_index)
        if norm.exchange == Exchange.BJ:
            raise ProviderUnsupportedError("北交所历史日线交由全品种 HTTP 直连源获取")
        market = self._to_tdx_market(norm)
        eff_index = norm.is_index or is_index

        span_days = max(80, int((end_date - start_date).days * 0.75) + 50)
        total_need = min(span_days, 800)
        resp = await self._pool.execute(
            self._build_bars_pkg(9, market, norm.code, 0, total_need), timeout=4.0
        )
        raw_rows = self._parse_bars_resp(resp, category=9, is_index=eff_index)
        if not raw_rows:
            return []

        digits = 3 if norm.board == MarketBoard.ETF else 2
        if not eff_index and adjust in ("qfq", "hfq"):
            events = await self._fetch_xdxr_events(market, norm.code)
            raw_rows = self._apply_affine_adjust(raw_rows, events, adjust, ndigits=digits)

        bars: list[DailyBar] = []
        prev_close: float | None = None
        for r in raw_rows:
            try:
                b_dt = date(r["year"], r["month"], r["day"])
            except ValueError:
                continue
            if b_dt < start_date or b_dt > end_date:
                prev_close = r["close"]
                continue
            c_p = r["close"]
            pct = (
                round((c_p - prev_close) / prev_close * 100.0, 2)
                if prev_close and prev_close > 0
                else None
            )
            prev_close = c_p
            bars.append(
                DailyBar(
                    symbol=norm.standard,
                    trade_date=b_dt,
                    open=r["open"],
                    high=r["high"],
                    low=r["low"],
                    close=c_p,
                    volume=r["volume"],
                    amount=r["amount"],
                    pct_chg=pct,
                    adj_factor=1.0,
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
        if norm.exchange == Exchange.BJ:
            raise ProviderUnsupportedError("北交所多周期 K 线交由全品种 HTTP 直连源获取")
        cat = _PERIOD_TO_TDX_CATEGORY.get(period)
        if cat is None:
            raise ProviderUnsupportedError(f"不支持的 TDX K 线周期: {period}")

        market = self._to_tdx_market(norm)
        eff_index = norm.is_index or is_index
        req_cnt = min(500, max(60, count))
        resp = await self._pool.execute(
            self._build_bars_pkg(cat, market, norm.code, 0, req_cnt), timeout=4.0
        )
        rows = self._parse_bars_resp(resp, category=cat, is_index=eff_index)
        if not rows:
            if eff_index and period == "1m":
                raise ProviderUnsupportedError("TDX 暂不支持该指数 1m 分时")
            return []

        if period == "1m":
            latest_d = rows[-1]["date_int"]
            day_rows = [
                r
                for r in rows
                if r["date_int"] == latest_d
                and (
                    (9, 30) <= (r["hour"], r["minute"]) <= (11, 30)
                    or (13, 0) <= (r["hour"], r["minute"]) <= (15, 0)
                )
            ]
            if not day_rows:
                day_rows = [r for r in rows if r["date_int"] == latest_d] or rows[-240:]
            day_low = min((r["low"] for r in day_rows if r["low"] > 0), default=0.0)
            day_high = max((r["high"] for r in day_rows if r["high"] > 0), default=0.0)
            cum_vol = 0.0
            cum_amt = 0.0
            out_1m: list[dict[str, Any]] = []
            first_r = day_rows[0]
            if (first_r["hour"], first_r["minute"]) == (9, 31) and first_r["open"] > 0:
                anchor_px = first_r["open"]
                anchor_row: dict[str, Any] = {
                    "time": f"{first_r['year']:04d}-{first_r['month']:02d}-{first_r['day']:02d} 09:30",
                    "open": anchor_px,
                    "high": anchor_px,
                    "low": anchor_px,
                    "close": anchor_px,
                    "volume": 0.0,
                    "amount": 0.0,
                }
                if not eff_index:
                    anchor_row["vwap"] = anchor_px
                out_1m.append(anchor_row)
            for r in day_rows:
                bar_vol = float(r["volume"] or 0.0)
                bar_amt = float(r["amount"] or 0.0)
                bar_px = float(r["close"] or 0.0)
                # 校准科创板 688 等品种手/股量纲（_parse_bars_resp 已乘 100，若原值已是股则回调 /100）
                if not eff_index and bar_vol > 0 and bar_amt > 0 and bar_px > 0:
                    est_vwap = bar_amt / bar_vol
                    if est_vwap < bar_px * 0.05 and (bar_px * 0.5 <= est_vwap * 100.0 <= bar_px * 1.5):
                        bar_vol = bar_vol / 100.0
                cum_vol += bar_vol
                cum_amt += bar_amt
                row_1m: dict[str, Any] = {
                    "time": f"{r['year']:04d}-{r['month']:02d}-{r['day']:02d} {r['hour']:02d}:{r['minute']:02d}",
                    "open": r["open"],
                    "high": r["high"],
                    "low": r["low"],
                    "close": bar_px,
                    "volume": bar_vol,
                    "amount": bar_amt,
                }
                if not eff_index:
                    if cum_vol > 0 and cum_amt > 0:
                        raw_vwap = cum_amt / cum_vol
                        lo_b = (day_low if day_low > 0 else bar_px) * 0.85
                        hi_b = (day_high if day_high > 0 else bar_px) * 1.15
                        vwap = round(raw_vwap, 4) if lo_b <= raw_vwap <= hi_b else bar_px
                    else:
                        vwap = bar_px
                    row_1m["vwap"] = vwap
                out_1m.append(row_1m)
            return out_1m

        out_p: list[dict[str, Any]] = []
        for r in rows[-count:]:
            ts = (
                f"{r['year']:04d}-{r['month']:02d}-{r['day']:02d}"
                if period in ("week", "month")
                else f"{r['year']:04d}-{r['month']:02d}-{r['day']:02d} {r['hour']:02d}:{r['minute']:02d}"
            )
            out_p.append(
                {
                    "time": ts,
                    "open": r["open"],
                    "high": r["high"],
                    "low": r["low"],
                    "close": r["close"],
                    "volume": r["volume"],
                    "amount": r["amount"],
                }
            )
        return out_p
