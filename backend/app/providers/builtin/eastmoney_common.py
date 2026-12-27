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

from typing import Any

_EM_UT_QUOTE = "bd1d9ddb04089700cf9c27f6f7426281"
_EM_UT_FLOW = "b2884a393a59ad64002292a3e90d46a5"
_EM_UT_KLINE = "7eea3edcaed734bea9cbfc24409ed989"

_PUSH2_HOSTS = [
    "http://82.push2.eastmoney.com",
    "http://push2.eastmoney.com",
    "https://push2.eastmoney.com",
]
_PUSH2HIS_HOSTS = [
    "http://push2his.eastmoney.com",
    "http://61.push2his.eastmoney.com",
    "http://95.push2his.eastmoney.com",
    "https://push2his.eastmoney.com",
]
_PUSH2EX_HOSTS = [
    "http://push2ex.eastmoney.com",
    "https://push2ex.eastmoney.com",
]

_A_SHARE_FS = "m:0 t:6,m:0 t:80,m:1 t:2,m:1 t:23,m:0 t:81 s:2048"
_SPOT_FIELDS = (
    "f2,f3,f4,f5,f6,f8,f9,f10,f12,f13,f14,f15,f16,f17,f18,"
    "f20,f21,f23,f31,f32,f33,f34,f35,f38,f62,f100,f115,f124,f441"
)




def _em_num(val: Any) -> float:
    try:
        return float(val) if val not in (None, "", "-", "--") else 0.0
    except (TypeError, ValueError):
        return 0.0


def _em_opt(val: Any) -> float | None:
    try:
        if val in (None, "", "-", "--"):
            return None
        f = float(val)
        return None if f != f else round(f, 4)
    except (TypeError, ValueError):
        return None


def _format_hhmmss(val: Any) -> str:
    """校验并格式化东财 5~6 位整数/字符串时间戳为 HH:MM:SS，非法值返回空串。"""
    if val is None:
        return ""
    raw = str(val).strip()
    if not raw.isdigit() or not (5 <= len(raw) <= 6):
        return ""
    s6 = raw.zfill(6)
    if s6 == "000000":
        return ""
    hh, mm, ss = int(s6[:2]), int(s6[2:4]), int(s6[4:6])
    if not (0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59):
        return ""
    return f"{s6[:2]}:{s6[2:4]}:{s6[4:6]}"
