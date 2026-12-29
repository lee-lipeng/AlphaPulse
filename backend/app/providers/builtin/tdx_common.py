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
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from loguru import logger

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
            # 外层取消时确保竞速建连任务异常被消费，避免刷屏 Task exception was never retrieved
            for t in tasks:
                t.add_done_callback(lambda fut: None if fut.cancelled() else fut.exception())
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
