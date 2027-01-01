"""A 股证券代码标准化与板块规则工具。

系统内部统一采用标准代码格式 `XXXXXX.SH` / `XXXXXX.SZ` / `XXXXXX.BJ`（与同花顺扶摇 thscode 一致），
由各数据源适配器通过本模块方法双向转换，彻底消除多源格式不一致引发的错配问题。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, time
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from enum import StrEnum
from functools import lru_cache
from typing import Any

from app.core.calendar import trading_calendar


class Exchange(StrEnum):
    """中国证券交易所代码枚举。"""

    SH = "SH"  # 上海证券交易所
    SZ = "SZ"  # 深圳证券交易所
    BJ = "BJ"  # 北京证券交易所


class MarketBoard(StrEnum):
    """A 股细分区块/品种类型。"""

    MAIN = "main"          # 主板 (10%；旧规风险警示股 5%)
    CHINEXT = "chinext"    # 创业板 (20%)
    STAR = "star"          # 科创板 (20%)
    BSE = "bse"            # 北交所 (30%)
    ETF = "etf"            # 场内 ETF (10% / 20%)
    INDEX = "index"        # 市场指数


# 核心宽基与风格指数标准码映射（OPT-09 补充中证红利与国证2000小微盘标尺）
CORE_INDICES: dict[str, str] = {
    "000001.SH": "上证指数",
    "399001.SZ": "深证成指",
    "399006.SZ": "创业板指",
    "000300.SH": "沪深300",
    "000905.SH": "中证500",
    "000852.SH": "中证1000",
    "399303.SZ": "国证2000",
    "000922.SH": "中证红利",
    "000688.SH": "科创50",
    "899050.BJ": "北证50",
}

# 深交所证券代码区间表中 30 涵盖创业板股票及存托凭证，包含 302 等新前缀。
CHINEXT_PREFIX = "30"
STAR_PREFIXES = ("688", "689")

_STD_RE = re.compile(r"^(\d{6})\.(SH|SZ|BJ)$", re.IGNORECASE)
_PREFIX_RE = re.compile(r"^(sh|sz|bj)\.?(\d{6})$", re.IGNORECASE)
_DIGITS_RE = re.compile(r"^(\d{6})$")


@dataclass(frozen=True, slots=True)
class NormalizedSymbol:
    """标准化证券标识。"""

    code: str
    exchange: Exchange
    is_index: bool = False

    @property
    def standard(self) -> str:
        """标准格式 / 扶摇 thscode 格式，例如 600519.SH。"""
        return f"{self.code}.{self.exchange.value}"

    @property
    def tencent_code(self) -> str:
        """腾讯/新浪行情前缀格式，例如 sh600519。"""
        return f"{self.exchange.value.lower()}{self.code}"

    @property
    def baostock_code(self) -> str:
        """Baostock 格式，例如 sh.600519。"""
        return f"{self.exchange.value.lower()}.{self.code}"

    @property
    def eastmoney_secid(self) -> str:
        """东方财富 secid 格式：沪市 1.xxxxxx，深市/北交所 0.xxxxxx。"""
        market_id = "1" if self.exchange == Exchange.SH else "0"
        return f"{market_id}.{self.code}"

    @property
    def is_a_share(self) -> bool:
        """A 股成交披露范围，排除同市场的指数、基金、B 股和债券。"""
        if self.is_index:
            return False
        if self.exchange == Exchange.SH:
            return self.code.startswith(("60", *STAR_PREFIXES))
        if self.exchange == Exchange.SZ:
            return self.code.startswith(("00", CHINEXT_PREFIX))
        return self.board == MarketBoard.BSE and self.code.startswith(("4", "8", "92"))

    @property
    def board(self) -> MarketBoard:
        """根据证券代码前缀推断所属板块。"""
        if self.is_index or self.standard in CORE_INDICES:
            return MarketBoard.INDEX
        if self.exchange == Exchange.BJ:
            if self.code.startswith("899"):
                return MarketBoard.INDEX
            return MarketBoard.BSE
        if self.exchange == Exchange.SH:
            if self.code.startswith("000"):
                return MarketBoard.INDEX
            if self.code.startswith(STAR_PREFIXES):
                return MarketBoard.STAR
            if self.code.startswith(("51", "56", "58")):
                return MarketBoard.ETF
            return MarketBoard.MAIN
        # 深交所
        if self.code.startswith(CHINEXT_PREFIX):
            return MarketBoard.CHINEXT
        if self.code.startswith(("15", "16")):
            return MarketBoard.ETF
        if self.code.startswith("399"):
            return MarketBoard.INDEX
        return MarketBoard.MAIN


def infer_exchange(code: str, is_index: bool = False) -> Exchange:
    """仅根据 6 位纯数字代码推断交易所。"""
    if is_index:
        if code.startswith("399"):
            return Exchange.SZ
        if code.startswith("899"):
            return Exchange.BJ
        return Exchange.SH

    if code.startswith(("60", "68", "51", "56", "58", "90", "11")):
        return Exchange.SH
    if code.startswith(("00", "30", "15", "16", "20", "39", "12")):
        return Exchange.SZ
    if code.startswith(("4", "8", "92")):
        return Exchange.BJ
    raise ValueError(f"无法从代码 {code!r} 自动推断交易所，请显式附带 .SH/.SZ/.BJ 后缀")


def daily_turnover_final_time(symbol: str, trade_date: date) -> time:
    """全天成交量/额晚于 15:00 收盘价定格；按交易日适用盘后交易规则。"""
    norm = normalize_symbol(symbol)
    # 北交所大宗交易 15:00 至 15:30 确认，成交量计入个股全天总量，不计入指数。
    if norm.board in (MarketBoard.STAR, MarketBoard.CHINEXT, MarketBoard.BSE):
        return time(15, 30)
    # 沪深交易所 2026 年修订规则：7 月 6 日起范围扩展到全部 A 股与 ETF。
    if (
        trade_date >= date(2026, 7, 6)
        and norm.exchange in (Exchange.SH, Exchange.SZ)
        and norm.board in (MarketBoard.MAIN, MarketBoard.ETF)
        and not norm.code.startswith(("900", "200"))  # 沪深 B 股不在扩展范围。
    ):
        return time(15, 30)
    return time(15, 0)


def safe_float(val: Any, default: float = 0.0) -> float:
    """安全转换为有限浮点数，自动拦截 None、空串、横杠及 NaN/Inf。"""
    if val in (None, "", "-"):
        return default
    try:
        v = float(val)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def safe_opt_float(val: Any, *, zero_as_none: bool = False) -> float | None:
    """安全转换为可选有限浮点数，遇 NaN/Inf 返回 None。"""
    if val in (None, "", "-"):
        return None
    try:
        v = float(val)
        if not math.isfinite(v):
            return None
        if zero_as_none and v == 0.0:
            return None
        return v
    except (TypeError, ValueError):
        return None


def normalize_mv_yi(raw: Any) -> float | None:
    """将上游可能为『元』(>1e6) 或已为『亿元』的市值统一折算为亿元。"""
    v = safe_opt_float(raw, zero_as_none=True)
    if v is None or v <= 0:
        return None
    return round(v / 1e8, 2) if v > 1e6 else round(v, 2)


def is_index_symbol(raw: str) -> bool:
    """统一判别证券代码是否属于 A 股宽基/行业指数（覆盖沪市 000xxx.SH、深市 399、北证 899）。"""
    s = (raw or "").strip().upper()
    if not s:
        return False
    if s in CORE_INDICES or s.startswith(("399", "899", "SH000", "SZ399", "BJ899", "SH.000", "SZ.399", "BJ.899")):
        return True
    if m := _STD_RE.match(s):
        code, exch = m.group(1), m.group(2)
        return (
            f"{code}.{exch}" in CORE_INDICES
            or code.startswith(("399", "899"))
            or (exch == "SH" and code.startswith("000"))
        )
    return False


@lru_cache(maxsize=16384)
def _normalize_symbol_cached(cleaned: str, is_index: bool) -> NormalizedSymbol:
    """内部 LRU 缓存版代码标准化，加速 5,300+ 全市场横截面每帧标准化。"""
    if m := _STD_RE.match(cleaned):
        code, exch = m.group(1), Exchange(m.group(2).upper())
        detected_index = (
            is_index
            or f"{code}.{exch.value}" in CORE_INDICES
            or code.startswith(("399", "899"))
            or (exch == Exchange.SH and code.startswith("000"))
        )
        return NormalizedSymbol(code=code, exchange=exch, is_index=detected_index)

    if m := _PREFIX_RE.match(cleaned):
        exch, code = Exchange(m.group(1).upper()), m.group(2)
        detected_index = (
            is_index
            or f"{code}.{exch.value}" in CORE_INDICES
            or code.startswith(("399", "899"))
            or (exch == Exchange.SH and code.startswith("000"))
        )
        return NormalizedSymbol(code=code, exchange=exch, is_index=detected_index)

    if m := _DIGITS_RE.match(cleaned):
        code = m.group(1)
        detected_index = is_index or code.startswith(("399", "899"))
        exch = infer_exchange(code, is_index=detected_index)
        return NormalizedSymbol(code=code, exchange=exch, is_index=detected_index)

    raise ValueError(f"不支持的证券代码格式: {cleaned!r}")


def normalize_symbol(raw: str, is_index: bool = False) -> NormalizedSymbol:
    """将任意常见格式的 A 股代码统一转换为 NormalizedSymbol（内置 16k LRU 缓存）。"""
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("证券代码不能为空")
    return _normalize_symbol_cached(cleaned, bool(is_index))


# 科创/创业板及双创主题 20% 涨跌幅 ETF 常见代码集合
_TWENTY_PCT_ETF_CODES: frozenset[str] = frozenset(
    {
        "159915", "159949", "159952", "159977", "159781", "159782", "159783", "159780",
        "159605", "159675", "159775",
    }
)


_MAINBOARD_ST_RULE_CHANGE = date(2026, 7, 6)

def get_limit_pct(symbol: str, name: str = "", *, trade_date: date | None = None) -> float:
    """获取个股或场内 ETF 当日涨跌幅限制比例（如 0.10 / 0.20 / 0.30 / 0.05）。"""
    norm = normalize_symbol(symbol)
    upper_name = name.upper()
    if norm.board == MarketBoard.BSE:
        return 0.30
    # 创业板存量股票于注册制首批新股上市当日同步切换至 20%。
    if norm.board == MarketBoard.CHINEXT and trade_date and trade_date < date(2020, 8, 24):
        return 0.05 if upper_name.lstrip().startswith(("ST", "*ST")) else 0.10
    if norm.board in (MarketBoard.STAR, MarketBoard.CHINEXT):
        return 0.20
    if norm.board == MarketBoard.ETF:
        if (
            norm.code.startswith(("588", "589"))
            or norm.code in _TWENTY_PCT_ETF_CODES
            or any(k in upper_name for k in ("科创", "创业", "双创"))
        ):
            return 0.20
        return 0.10
    # 上证发〔2014〕3号的未股改 S 前缀仍按 5%，与主板风险警示 ST 分开。
    if norm.exchange == Exchange.SH and re.match(r"^S(?:[\u4e00-\u9fff]|\*?ST)", upper_name.lstrip()):
        return 0.05
    if upper_name.lstrip().startswith(("ST", "*ST")) and (
        trade_date or trading_calendar.today_cn()
    ) < _MAINBOARD_ST_RULE_CHANGE:
        return 0.05
    return 0.10


def calc_limit_prices(
    prev_close: float, symbol: str, name: str = "", *, trade_date: date | None = None
) -> tuple[float, float]:
    """按交易所和最小变动价位计算当日涨停价与跌停价（自动跳过 N/C 无涨跌幅限制新股）。"""
    if prev_close <= 0 or not math.isfinite(prev_close):
        return 0.0, 0.0
    norm = normalize_symbol(symbol)
    if norm.board == MarketBoard.INDEX:
        return 0.0, 0.0
    clean_name = name.strip().upper()
    # 仅针对个股（排除 ETF 如 CS人工智/CS新能车）识别首日 Nxxx / 前五日 Cxxx 无涨跌幅新股（含英文/数字简称）
    if (
        norm.board != MarketBoard.ETF
        and len(clean_name) >= 2
        and (
            (
                clean_name[0] in ("N", "C")
                and (not clean_name[1].isascii() or clean_name[1] == " " or clean_name[1].isdigit())
            )
            or clean_name.startswith("退市")
        )
    ):
        return 0.0, 0.0
    digits = 3 if norm.board == MarketBoard.ETF else 2
    pct = get_limit_pct(symbol, name, trade_date=trade_date)
    if norm.board == MarketBoard.BSE:
        # 北交所交易规则 3.3.10–3.3.11，报价以分为单位，不能超出涨跌幅边界。
        base = Decimal(str(prev_close))
        ratio = Decimal(str(pct))
        tick = Decimal("0.01")
        upper = (base * (1 + ratio)).quantize(tick, rounding=ROUND_FLOOR)
        lower = (base * (1 - ratio)).quantize(tick, rounding=ROUND_CEILING)
        return float(upper), float(lower)
    # 加 1e-8 修正 IEEE 754 浮点半数截断（如 10.05 * 1.10 = 11.055 -> 11.06）
    up_limit = round(prev_close * (1.0 + pct) + 1e-8, digits)
    down_limit = round(prev_close * (1.0 - pct) + 1e-8, digits)
    return up_limit, down_limit


# 东方财富 push2ex / hybk 等接口常见 4 字截断行业名还原字典
_TRUNCATED_THEME_MAP: dict[str, str] = {
    "汽车零部": "汽车零部件",
    "计算机设": "计算机设备",
    "自动化设": "自动化设备",
    "互联网服": "互联网服务",
    "房地产开": "房地产开发",
    "房地产服": "房地产服务",
    "非金属材": "非金属材料",
    "电子化学": "电子化学品",
    "光学光电": "光学光电子",
    "工程咨询": "工程咨询服务",
    "生物制品": "生物制品",
    "其他电源": "其他电源设备",
    "家用轻工": "家用轻工",
    "商业百货": "商业百货",
    "化学制药": "化学制药",
    "中药Ⅱ": "中药",
    "白酒Ⅱ": "白酒",
    "IT服务Ⅱ": "IT服务",
    "软件开发": "软件开发",
}


def normalize_theme_name(raw: str) -> str:
    """还原上游 4 字截断行业简称并去除申万二级罗马数字后缀噪音。"""
    s = (raw or "").strip()
    if not s:
        return ""
    if s in _TRUNCATED_THEME_MAP:
        return _TRUNCATED_THEME_MAP[s]
    if s.endswith(("Ⅱ", "Ⅲ")) and len(s) >= 3:
        s = s[:-1].strip()
    return _TRUNCATED_THEME_MAP.get(s, s)


def get_regulatory_benchmark(symbol: str) -> str:
    """返回沪深北交易所严重异常波动官方对标的基准指数代码：
    - 科创板：科创50 (000688.SH)
    - 创业板：创业板综指 (399102.SZ，非创业板指 399006.SZ)
    - 深市主板：深证A指 (399107.SZ，非深证成指 399001.SZ)
    - 沪市主板：上证A指 (000002.SH)
    - 北交所：北证50 (899050.BJ)
    """
    norm = normalize_symbol(symbol)
    if norm.board == MarketBoard.STAR:
        return "000688.SH"
    if norm.board == MarketBoard.CHINEXT:
        return "399102.SZ"
    if norm.board == MarketBoard.BSE:
        return "899050.BJ"
    if norm.exchange == Exchange.SZ:
        return "399107.SZ"
    return "000002.SH"


def get_regulatory_benchmark_fallback(benchmark_symbol: str) -> str:
    """当本地数据湖暂无 399102/399107/000002 历史指数 K 线时的近似代理兜底指数。"""
    return {
        "399102.SZ": "399006.SZ",
        "399107.SZ": "399001.SZ",
        "000002.SH": "000001.SH",
    }.get(benchmark_symbol, benchmark_symbol)
