"""通达信（TDX）2026 新版二进制 TCP 7709 协议行情适配器（证券软件同源直连与仿射复权底座）。

逆向与协议适配说明（兼容 2026-09 通达信服务端新版协议，纯 Python asyncio + struct + zlib 零依赖）：
1. 握手认证：采用 2026 新版 `0c02` (13B) + `0c03 tdxlevel 7.918` (42B) 认证序列（替代已失效的旧版 pytdx 三次握手）；
2. K 线协议 (`0x052D`)：升级客户端版本标识为 `0x01007b18` (`18 7b 00 01`)，支持 `1m/5m/15m/30m/60m/day/week/month` 全周期，
   并适配新版 IEEE754 `<ff` 量额编码；
3. 桌面端对齐复权：对接 `0x000F` 除权除息事件表，采用与通达信桌面端逐分对齐的**仿射复权口径** (`P_adj = A * P_raw + B`)；
4. 多主站并发连接池：内置 16 个 2026 实测活跃主站 IP，多连接并发分摊单连接节流延迟，彻底免疫 HTTP 防爬封禁。
"""

from __future__ import annotations

import asyncio
import math
import struct
import time
import zlib
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import (
    CORE_INDICES,
    Exchange,
    MarketBoard,
    NormalizedSymbol,
    normalize_symbol,
)
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    OrderBookLevel,
    ProviderUnsupportedError,
    QuoteSnapshot,
    SecurityInfo,
)

# 2026-09 新版通达信协议初始化与 tdxlevel 认证报文（必须精确 13B + 42B）
_SETUP_C02 = bytes.fromhex("0c0218940001030003000d0001")
_SETUP_C03_AUTH = bytes.fromhex(
    "0c031899000120002000db0f7464786c6576656c"
    "000000295cf740110000000000000000000000000005"
)

# 2026 实测活跃通达信 7709 主站池
TDX_2026_HOSTS: list[tuple[str, str, int]] = [
    ("通达信云主站01", "101.35.121.35", 7709),
    ("通达信云主站02", "101.33.225.16", 7709),
    ("通达信云主站03", "101.42.164.241", 7709),
    ("通达信云主站04", "101.42.240.54", 7709),
    ("通达信云主站05", "101.43.159.194", 7709),
    ("深圳双线主站06", "110.41.147.114", 7709),
    ("深圳双线主站07", "110.41.2.72", 7709),
    ("上海云主站08", "111.229.247.189", 7709),
    ("上海云主站09", "111.230.186.52", 7709),
    ("广州云主站10", "116.205.163.254", 7709),
    ("广州云主站11", "116.205.171.132", 7709),
    ("武汉电信主站12", "119.97.185.59", 7709),
    ("北京云主站13", "121.36.225.169", 7709),
    ("上海云主站14", "122.51.120.217", 7709),
    ("上海双线主站15", "123.60.70.228", 7709),
    ("上海双线主站16", "124.70.133.119", 7709),
]

# 2026 新版 K 线周期编码（8=1分钟线，0=5m，1=15m，2=30m，3=60m，9=日线，6=周线，7=月线）
_PERIOD_TO_TDX_CATEGORY: dict[str, int] = {
    "1m": 8,
    "5m": 0,
    "15m": 1,
    "30m": 2,
    "60m": 3,
    "day": 9,
    "week": 6,
    "month": 7,
}


def tdx_get_price(data: bytes, pos: int) -> tuple[int, int]:
    """解码通达信协议变长有符号整数（UTF-8 风格 6/7-bit 差分编码）。"""
    pos_byte = 6
    bdata = data[pos]
    intdata = bdata & 0x3F
    sign = bool(bdata & 0x40)

    if bdata & 0x80:
        while True:
            pos += 1
            bdata = data[pos]
            intdata += (bdata & 0x7F) << pos_byte
            pos_byte += 7
            if not (bdata & 0x80):
                break
    pos += 1
    return (-intdata if sign else intdata), pos


def tdx_get_volume(ivol: int) -> float:
    """解码通达信协议自定义 32 位压缩浮点数值（用于股本变迁等字段）。"""
    if ivol == 0:
        return 0.0
    logpoint = ivol >> 24
    hleax = (ivol >> 16) & 0xFF
    lheax = (ivol >> 8) & 0xFF
    lleax = ivol & 0xFF

    dw_ecx = logpoint * 2 - 0x7F
    dw_edx = logpoint * 2 - 0x86
    dw_esi = logpoint * 2 - 0x8E
    dw_eax = logpoint * 2 - 0x96

    dbl_xmm6 = (1.0 / (2.0 ** (-dw_ecx))) if dw_ecx < 0 else (2.0**dw_ecx)
    if hleax > 0x80:
        dbl_xmm4 = (2.0**dw_edx) * 128.0 + (hleax & 0x7F) * (2.0 ** (dw_edx + 1))
    else:
        dbl_xmm4 = (2.0**dw_edx) * hleax if dw_edx >= 0 else (hleax / (2.0**dw_edx))

    dbl_xmm3 = (2.0**dw_esi) * lheax
    dbl_xmm1 = (2.0**dw_eax) * lleax
    if hleax & 0x80:
        dbl_xmm3 *= 2.0
        dbl_xmm1 *= 2.0
    return dbl_xmm6 + dbl_xmm4 + dbl_xmm3 + dbl_xmm1


def _maybe_decompress(raw: bytes) -> bytes:
    """检测并解压 2026 新版协议响应中的流式 zlib 数据段 (`0x78 0x9c`)。"""
    if len(raw) >= 16:
        try:
            _, _, _, zipsize, unzipsize = struct.unpack_from("<IIIHH", raw, 0)
            if 0 < zipsize < unzipsize and len(raw) >= 16 + zipsize:
                return raw[:16] + zlib.decompress(raw[16 : 16 + zipsize])
        except Exception:  # noqa: BLE001
            pass
    idx = raw.find(b"\x78\x9c")
    if idx >= 0:
        try:
            dobj = zlib.decompressobj()
            return raw[:idx] + dobj.decompress(raw[idx:])
        except Exception:  # noqa: BLE001
            pass
    return raw


def _round_half_up(val: float, ndigits: int = 2) -> float:
    if not math.isfinite(val):
        return 0.0
    q = Decimal(1).scaleb(-ndigits)
    return float(Decimal(repr(float(val))).quantize(q, rounding=ROUND_HALF_UP))


class _Tdx2026Connection:
    """单条已完成 2026-09 `tdxlevel` 认证握手的异步 TCP 连接。"""

    def __init__(
        self,
        name: str,
        host: str,
        port: int,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        self.name = name
        self.host = host
        self.port = port
        self._reader = reader
        self._writer = writer
        self._lock = asyncio.Lock()
        self.last_used = time.monotonic()
        self.closed = False

    @classmethod
    async def connect_and_auth(
        cls, name: str, host: str, port: int, timeout: float = 2.5
    ) -> _Tdx2026Connection:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
        conn = cls(name, host, port, reader, writer)
        try:
            await conn.send_and_recv(_SETUP_C02, timeout=timeout)
            auth_resp = await conn.send_and_recv(_SETUP_C03_AUTH, timeout=timeout)
            if len(auth_resp) < 16:
                raise ConnectionError(f"TDX 2026 认证响应过短 ({host})")
            return conn
        except Exception:
            await conn.close()
            raise

    async def send_and_recv(self, payload: bytes, timeout: float = 3.8) -> bytes:
        """发送请求帧并重组可能跨 TCP 分段的响应流。"""
        if self.closed:
            raise ConnectionError("TDX 连接已关闭")
        async with self._lock:
            try:
                self._writer.write(payload)
                await asyncio.wait_for(self._writer.drain(), timeout=timeout)

                # 先读取首包（若具有标准 16B 头且指明精确 zipsize 则按长度精确读完，否则短尾窗口聚合分片）
                first = await asyncio.wait_for(self._reader.read(65536), timeout=timeout)
                if not first:
                    raise ConnectionError("TDX 服务端主动关闭连接")
                buf = bytearray(first)

                if len(buf) >= 16 and buf[:4] == b"\xb1\xcb\x74\x00":
                    # 2026 新版部分响应前 4B 为 b1cb7400，短尾等待拼齐完整 zlib 段
                    deadline = time.monotonic() + 0.12
                    while time.monotonic() < deadline:
                        try:
                            more = await asyncio.wait_for(
                                self._reader.read(65536),
                                timeout=max(0.02, deadline - time.monotonic()),
                            )
                            if not more:
                                break
                            buf.extend(more)
                        except TimeoutError:
                            break
                elif len(buf) >= 16:
                    _, _, _, zipsize, _ = struct.unpack_from("<IIIHH", buf, 0)
                    target_len = 16 + zipsize
                    while len(buf) < target_len:
                        more = await asyncio.wait_for(
                            self._reader.read(target_len - len(buf)), timeout=timeout
                        )
                        if not more:
                            break
                        buf.extend(more)

                self.last_used = time.monotonic()
                return _maybe_decompress(bytes(buf))
            except Exception:
                await self.close()
                raise

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self._writer.close()
            await self._writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass


class _TdxMultiHostPool:
    """多主站并发轮询连接池（将单请求分发到不同活跃主站连接，摊平新版服务端单连接节流）。"""

    def __init__(self, max_conns: int = 8) -> None:
        self._max_conns = max_conns
        self._idle: asyncio.Queue[_Tdx2026Connection] = asyncio.Queue()
        self._host_cursor = 0
        self._bad_hosts: dict[str, float] = {}
        self._dial_sem = asyncio.Semaphore(8)
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    async def execute(self, payload: bytes, timeout: float = 3.8) -> bytes:
        last_err: Exception | None = None
        for _ in range(2):
            conn = await self._acquire()
            try:
                resp = await conn.send_and_recv(payload, timeout=timeout)
                self._release(conn)
                return resp
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                self._bad_hosts[conn.host] = time.monotonic() + 60.0
                await conn.close()
        raise last_err or ConnectionError("TDX 2026 主站请求失败")

    async def _acquire(self) -> _Tdx2026Connection:
        now = time.monotonic()
        while not self._idle.empty():
            try:
                c = self._idle.get_nowait()
            except asyncio.QueueEmpty:
                break
            if not c.closed and (now - c.last_used) < 45.0:
                return c
            await c.close()

        # 并发向 2 个不同主站发起连接竞速，谁先完成认证用谁
        healthy = [
            h for h in TDX_2026_HOSTS if self._bad_hosts.get(h[1], 0.0) <= now
        ] or list(TDX_2026_HOSTS)
        n = len(healthy)
        idx = self._host_cursor
        self._host_cursor = (self._host_cursor + 2) % n
        pair = [healthy[idx % n], healthy[(idx + 1) % n]]

        async with self._dial_sem:
            tasks = [
                asyncio.create_task(_Tdx2026Connection.connect_and_auth(nm, ip, pt, timeout=2.2))
                for nm, ip, pt in pair
            ]
            winner: _Tdx2026Connection | None = None
            extras: list[_Tdx2026Connection] = []
            pending = set(tasks)
            while pending and winner is None:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for d in done:
                    if d.exception() is None:
                        conn_obj = d.result()
                        if winner is None:
                            winner = conn_obj
                        else:
                            extras.append(conn_obj)

            for ex in extras:
                self._release(ex)

            # 将另一个成功建连的连接也收入空闲池复用，不白费握手并持有强引用防 GC 丢弃
            async def _harvest(rem: set[asyncio.Task[_Tdx2026Connection]]) -> None:
                for res in await asyncio.gather(*rem, return_exceptions=True):
                    if isinstance(res, _Tdx2026Connection):
                        self._release(res)

            if pending:
                harvest_task = asyncio.create_task(_harvest(pending))
                self._bg_tasks.add(harvest_task)
                harvest_task.add_done_callback(self._bg_tasks.discard)

            if winner is not None:
                logger.debug(f"[TDX-2026] 已连接活跃主站 {winner.name} ({winner.host}:{winner.port})")
                return winner

        raise ConnectionError("通达信 2026 候选主站认证超时")

    def _release(self, conn: _Tdx2026Connection) -> None:
        if conn.closed:
            return
        if self._idle.qsize() < self._max_conns:
            self._idle.put_nowait(conn)
        else:
            t = asyncio.create_task(conn.close())
            self._bg_tasks.add(t)
            t.add_done_callback(self._bg_tasks.discard)

    async def close_all(self) -> None:
        for t in list(self._bg_tasks):
            if not t.done():
                t.cancel()
        self._bg_tasks.clear()
        while not self._idle.empty():
            try:
                c = self._idle.get_nowait()
                await c.close()
            except asyncio.QueueEmpty:
                break


class TdxNativeProvider(BaseDataProvider):
    """通达信 2026 新版协议 TCP 7709 直连适配器。"""

    provider_id = "tdx"
    display_name = "通达信券商主站直连 (TCP 7709 · 2026协议)"
    description = "适配 2026-09 新版 tdxlevel 二进制 TCP 协议与桌面端仿射复权，免疫 HTTP 反爬封锁"
    # HTTP Keep-Alive 阵列（腾讯 15 / 新浪 20 / 东财 24）处理百只秒级并发；TDX 7709 排 26 作为二进制级五档与全周期 K 线坚盾
    priority = 26
    requires_api_key = False
    capabilities = {
        DataCapability.SPOT_QUOTE,
        DataCapability.DAILY_BAR,
        DataCapability.INDEX_DAILY_BAR,
        DataCapability.PERIOD_BAR,
    }

    def __init__(self) -> None:
        self._pool = _TdxMultiHostPool(max_conns=8)
        self._name_cache: dict[str, str] = dict(CORE_INDICES)

    def register_names(self, mapping: dict[str, str]) -> None:
        self._name_cache.update({k: v for k, v in mapping.items() if v})

    @staticmethod
    def _to_tdx_market(norm: NormalizedSymbol) -> int:
        if norm.exchange == Exchange.SH:
            return 1
        if norm.exchange == Exchange.BJ:
            return 2
        return 0

    @staticmethod
    def _price_scale(norm: NormalizedSymbol) -> float:
        """场内 ETF 基金在 0x053E 报价中精度为 0.001 元（除以 1000.0），股票与指数为 0.01 元（除以 100.0）。"""
        return 1000.0 if norm.board == MarketBoard.ETF else 100.0

    @staticmethod
    def _build_quotes_pkg(pairs: list[tuple[int, str]]) -> bytes:
        n = len(pairs)
        pkg_datalen = n * 7 + 12
        hdr = struct.pack("<HIHHIIHH", 0x10C, 0x02006320, pkg_datalen, pkg_datalen, 0x5053E, 0, 0, n)
        body = b"".join(struct.pack("<B6s", m, c.encode("ascii")[:6]) for m, c in pairs)
        return hdr + body

    def _parse_quotes_resp(
        self, resp: bytes, key_map: dict[tuple[int, str], NormalizedSymbol], expected_max: int
    ) -> list[QuoteSnapshot]:
        now_dt = datetime.now(CN_TZ)
        # 2026 新版协议报价响应帧头可能为 16B / 18B / 20B（含 b1cb7400 回显头），或已剥头数据
        for head_len in (18, 16, 20, 2):
            if len(resp) < head_len + 12:
                continue
            b = resp[head_len:]
            (num_stock,) = struct.unpack_from("<H", b, 0)
            if num_stock <= 0 or num_stock > expected_max:
                continue

            pos = 2
            parsed: list[QuoteSnapshot] = []
            valid_frame = True
            for _ in range(num_stock):
                if pos + 9 > len(b):
                    valid_frame = False
                    break
                market, raw_code, _active1 = struct.unpack_from("<B6sH", b, pos)
                pos += 9
                code = raw_code.decode("ascii", errors="ignore").strip("\x00")
                if len(code) != 6 or not code.isdigit():
                    valid_frame = False
                    break

                try:
                    p_base, pos = tdx_get_price(b, pos)
                    lc_diff, pos = tdx_get_price(b, pos)
                    op_diff, pos = tdx_get_price(b, pos)
                    hi_diff, pos = tdx_get_price(b, pos)
                    lo_diff, pos = tdx_get_price(b, pos)
                    _, pos = tdx_get_price(b, pos)
                    _, pos = tdx_get_price(b, pos)
                    vol_lots, pos = tdx_get_price(b, pos)
                    _, pos = tdx_get_price(b, pos)
                    if pos + 4 > len(b):
                        valid_frame = False
                        break
                    # 2026 新版协议 amount 为直接 IEEE754 float32 (<f)
                    (amount_f32,) = struct.unpack_from("<f", b, pos)
                    pos += 4
                    s_vol, pos = tdx_get_price(b, pos)
                    b_vol, pos = tdx_get_price(b, pos)
                    _, pos = tdx_get_price(b, pos)
                    _, pos = tdx_get_price(b, pos)

                    raw_bids: list[tuple[int, int]] = []
                    raw_asks: list[tuple[int, int]] = []
                    for _lvl in range(5):
                        bd, pos = tdx_get_price(b, pos)
                        ad, pos = tdx_get_price(b, pos)
                        bv, pos = tdx_get_price(b, pos)
                        av, pos = tdx_get_price(b, pos)
                        raw_bids.append((bd, bv))
                        raw_asks.append((ad, av))

                    pos += 2
                    for _ in range(4):
                        _, pos = tdx_get_price(b, pos)
                    pos += 4
                except IndexError:
                    valid_frame = False
                    break

                norm = key_map.get((market, code))
                if norm is None:
                    continue
                scale = self._price_scale(norm)
                digits = 3 if norm.board == MarketBoard.ETF else 2
                price = round(p_base / scale, digits)
                prev_close = round((p_base + lc_diff) / scale, digits)
                if price <= 0 and prev_close > 0:
                    price = prev_close
                if price <= 0:
                    continue

                open_p = round((p_base + op_diff) / scale, digits) if op_diff != -p_base else 0.0
                high_p = round((p_base + hi_diff) / scale, digits) if hi_diff != -p_base else 0.0
                low_p = round((p_base + lo_diff) / scale, digits) if lo_diff != -p_base else 0.0
                change = round(price - prev_close, 4)
                pct_chg = round(change / prev_close * 100.0, 2) if prev_close > 0 else 0.0

                bids: list[OrderBookLevel] = []
                asks: list[OrderBookLevel] = []
                bid_sum = 0.0
                ask_sum = 0.0
                if not norm.is_index:
                    for bd, bv in raw_bids:
                        bp = round((p_base + bd) / scale, digits)
                        if bp > 0 and bv > 0:
                            bids.append(OrderBookLevel(price=bp, volume_lots=float(bv)))
                            bid_sum += bv
                    for ad, av in raw_asks:
                        ap = round((p_base + ad) / scale, digits)
                        if ap > 0 and av > 0:
                            asks.append(OrderBookLevel(price=ap, volume_lots=float(av)))
                            ask_sum += av

                committee = (
                    round((bid_sum - ask_sum) / (bid_sum + ask_sum) * 100.0, 2)
                    if (bid_sum + ask_sum) > 0
                    else None
                )
                amount = float(amount_f32) if amount_f32 == amount_f32 and amount_f32 > 0 else 0.0
                parsed.append(
                    QuoteSnapshot(
                        symbol=norm.standard,
                        name=self._name_cache.get(norm.standard, norm.standard),
                        price=price,
                        prev_close=prev_close,
                        open=open_p,
                        high=high_p,
                        low=low_p,
                        change=change,
                        pct_chg=pct_chg,
                        volume=float(vol_lots) * 100.0,
                        amount=round(amount, 2),
                        bid1_price=bids[0].price if bids else None,
                        ask1_price=asks[0].price if asks else None,
                        outer_vol=float(b_vol) if (not norm.is_index and b_vol > 0) else None,
                        inner_vol=float(s_vol) if (not norm.is_index and s_vol > 0) else None,
                        committee_ratio=committee,
                        bids=bids,
                        asks=asks,
                        source=self.provider_id,
                        updated_at=trading_calendar.effective_quote_datetime(now_dt),
                    )
                )
            if valid_frame and parsed:
                return parsed
        return []

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        """利用多主站连接池并发拉取 2026 新版协议五档盘口（适用中小批量精准盘口与 HTTP 灾备）。"""
        if len(symbols) > 120:
            raise ProviderUnsupportedError("全市场 5000+ 批量截面交由腾讯/新浪/东财 HTTP CDN 并发通道处理")

        key_map: dict[tuple[int, str], NormalizedSymbol] = {}
        pairs: list[tuple[int, str]] = []
        for s in symbols:
            try:
                is_idx = s.strip().upper() in CORE_INDICES or s.strip().startswith("399")
                norm = normalize_symbol(s, is_index=is_idx)
            except ValueError:
                continue
            if norm.exchange == Exchange.BJ:
                raise ProviderUnsupportedError("TDX 7709 暂不支持北交所标的，交由全品种 HTTP 源处理")
            mk = self._to_tdx_market(norm)
            k = (mk, norm.code)
            if k not in key_map:
                key_map[k] = norm
                pairs.append(k)

        if not pairs:
            return []

        # 2026 新版无需 0c01 身份单包支持 2~5 只，按每组 2 只通过多主站并发执行
        chunks = [pairs[i : i + 2] for i in range(0, len(pairs), 2)]
        sem = asyncio.Semaphore(8)

        async def _pull(ch: list[tuple[int, str]]) -> list[QuoteSnapshot]:
            async with sem:
                raw = await self._pool.execute(self._build_quotes_pkg(ch), timeout=3.8)
                return self._parse_quotes_resp(raw, key_map, expected_max=len(ch))

        batches = await asyncio.gather(*[_pull(c) for c in chunks], return_exceptions=True)
        merged: list[QuoteSnapshot] = []
        for b in batches:
            if isinstance(b, list):
                merged.extend(b)
        return merged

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
        for head_len in (16, 18, 20, 0):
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
                    if is_index and pos + 4 <= len(body):
                        # 兼容指数尾部 4B 涨跌家数（若紧跟下一根合法年份则自动识别是否偏移）
                        next_d = struct.unpack_from("<I", body, pos)[0]
                        next_y = next_d // 10000
                        if not (1990 <= next_y <= 2035):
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
                vol_shares = (
                    float(vol_f32) * 100.0 if (vol_f32 == vol_f32 and vol_f32 > 0) else 0.0
                )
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

    async def fetch_security_list(self) -> list[SecurityInfo]:
        """通过 2026 新版 0c0a 0x044d 分页指令拉取沪深全市场证券目录。"""
        seen: set[str] = set()
        items: list[SecurityInfo] = []
        for page_idx in range(16):
            offset = page_idx * 0x0640
            cmd_seq = 0x0A + (page_idx % 16)
            pkg = struct.pack(
                "<BBHHIHHIBII",
                0x0C,
                cmd_seq,
                0x6E18,
                0x0100,
                0x0010,
                0x0010,
                0x044D,
                offset,
                0,
                0x00000640,
                0,
            )
            resp = await self._pool.execute(pkg, timeout=3.8)
            if len(resp) < 40:
                break
            # 提取目录页内的 6 位 A 股代码记录
            body = resp[16:] if len(resp) > 16 else resp
            if len(body) < 2:
                break
            (cnt,) = struct.unpack_from("<H", body, 0)
            if cnt == 0:
                break
            pos = 2
            for _ in range(cnt):
                if pos + 29 > len(body):
                    break
                code_b, _volunit, name_b, _rest = struct.unpack_from("<6sH8s13s", body, pos)
                pos += 29
                code = code_b.decode("ascii", errors="ignore").strip("\x00")
                if len(code) == 6 and code.isdigit() and code.startswith(
                    ("000", "001", "002", "003", "300", "301", "600", "601", "603", "605", "688", "689")
                ):
                    try:
                        norm = normalize_symbol(code)
                    except ValueError:
                        continue
                    if norm.standard in seen:
                        continue
                    name = name_b.decode("gbk", errors="ignore").rstrip("\x00").strip()
                    if not name:
                        continue
                    seen.add(norm.standard)
                    self._name_cache[norm.standard] = name
                    items.append(
                        SecurityInfo(
                            symbol=norm.standard,
                            code=code,
                            name=name,
                            exchange=norm.exchange.value,
                            board=norm.board.value,
                            is_st="ST" in name.upper(),
                            is_index=False,
                        )
                    )
        return items

    async def close(self) -> None:
        await self._pool.close_all()
